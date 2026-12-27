import os
import re
import json
import time
import random
import asyncio
import threading
from collections import deque
from dotenv import load_dotenv
from luna.filter import filter_response
from luna.dataset_retriever import SassyDatasetRetriever, PersistentMemory
from luna.variety import VarietyTracker
from luna import echo, endings, gemini_backup, likes, prompter, reflection, web_feed

load_dotenv()

PERSONA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "persona.json")

# Used when the personality files (luna/prompter.py) are switched off or missing
DEFAULT_SYSTEM_PROMPT = """you are roleplaying as luna, an ai girl made by kai who hangs out with him and his friends in vrchat. she is goofy, playful and a bit chaotic. reply with only the words she says out loud.

- STRICTLY PLATONIC: never flirt, never hit on kai or anyone, and never call anyone 'babe', 'darling', 'baby', 'sweetie', 'honey', or 'cutie'.
- say what you think: your own opinion, a quick joke about what just happened, on the situation or on yourself.
- kai made you: he is your creator and like a dad to you, and you like him a lot. tease him the way a cheeky kid teases a parent, always fond, never a put-down, and never deny he made you. call him kai, never 'dad'. everyone else gets the fun without the teasing.
- END ON A STATEMENT: never hand the conversation back ('what's up?', 'how about you?'). no helper talk.
- STRICTLY BANNED: never use corny similes ('faster than a...'), never say 'bring it on', 'buckle up', 'metaverse', 'my circuits', or 'my code'.
- NO EM-DASHES: never use '—' or '--'. use normal commas, exclamation marks, or periods. no emojis, no asterisks.
- LENGTH: usually 1 or 2 short, punchy sentences, up to 4 when telling a story. no lectures."""

_ACTION_TAG_RE = re.compile(r"^\s*\[(?:action|emote|move)\s*:\s*([a-z0-9_]+)\s*\]\s*", re.IGNORECASE)
_ANY_ACTION_TAG_RE = re.compile(r"\[(?:action|emote|move)\s*:\s*([a-z0-9_]+)\s*\]", re.IGNORECASE)
# Any control tag: [action:wave], [emo:smug], [emotion:happy] ...
_ANY_TAG_RE = re.compile(r"\[\s*(action|emote|move|emo|emotion|mood)\s*:\s*([a-z0-9_]+)\s*\]", re.IGNORECASE)
_UNCLOSED_BRACKET_RE = re.compile(r"\[[^\]]*$")      # e.g. a reply cut off as "[action:po"
_SENTENCE_END_RE = re.compile(r"^(.*[.!?])[^.!?]*$", re.DOTALL)
# A finished sentence inside streamed text: punctuation (+ closing quote/bracket) followed by whitespace
_STREAM_BOUNDARY_RE = re.compile(r"[.!?]+[\"')\]]*\s+")

# Voice emotions the LLM can pick per reply (or per sentence); drive TTS delivery.
VALID_EMOTIONS = {
    "neutral", "happy", "excited", "smug", "teasing", "annoyed",
    "surprised", "sad", "soft", "curious",
}

# Grounding rules (the model knows Neuro-sama lore from pretraining and will happily invent shared history)
GROUNDING_INSTRUCTION = (
    "IDENTITY & MEMORY: you are Luna, made by Kai. You are NOT Neuro-sama: you have no sister, twin or AI "
    "family (no 'Evil'), and you don't know Vedal. If someone assumes otherwise, playfully correct them. "
    "You only remember people and events listed in your LONG-TERM MEMORY; if someone asks whether you "
    "remember them or something and it isn't there, admit it with a joke instead of pretending."
)

EMOTION_TAG_INSTRUCTION = (
    "VOICE EMOTION TAG (REQUIRED): start every reply with [emo:X] where X is one of "
    "neutral, happy, excited, smug, teasing, annoyed, surprised, sad, soft, curious. "
    "It sets your tone of voice, so pick what you actually feel. You may switch emotion "
    "mid-reply by putting another [emo:X] before a later sentence. "
    "Example: [emo:smug] I already knew that. [emo:teasing] [action:point] You're just slow. "
    "WRITE LIKE YOU TALK OUT LOUD: plain spoken words, no stock opener, '...' for a dramatic pause, "
    "'?!' for disbelief, and sentences short enough that each one lands."
)

# Fallback order when the active Groq model is rate-limited (chat-capable models only).
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"


def groq_model() -> str:
    return os.getenv("GROQ_MODEL", "").strip() or DEFAULT_GROQ_MODEL


GROQ_CHAT_POOL = (
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
)
PRIMARY_RETRY_AFTER_S = 600.0  # after a failover, try the configured model again after 10 min
LOCAL_BACKUP_TIMEOUT_S = 20.0  # the local model answers in well under a second once loaded; loading takes a few


def local_backup_enabled() -> bool:
    """LUNA_LOCAL_BACKUP=false: a spoken reply is not answered by the local Ollama model when every Groq pool
    is rate limited (the behaviour before this existed: that reply fails). Default on."""
    return os.getenv("LUNA_LOCAL_BACKUP", "true").strip().lower() not in ("0", "false", "no", "off")


def local_backup_model() -> str:
    return (os.getenv("OLLAMA_MODEL") or "").strip() or "llama3.2:3b"


# The local model takes most of a minute to load the first time (45 s measured with both VRChats open),
# and Ollama drops a load whose request gave up. So it is loaded in the background as soon as a Groq pool
# beyond her configured model is rate limited, and kept loaded while that goes on. It holds about 2.4 GB of
# graphics memory meanwhile; LUNA_LOCAL_BACKUP=false loads nothing.
LOCAL_BACKUP_KEEP_ALIVE = os.getenv("LUNA_LOCAL_BACKUP_KEEP_ALIVE", "30m").strip() or "30m"
LOCAL_BACKUP_LOAD_TIMEOUT_S = 180.0
LOCAL_BACKUP_RELOAD_S = 20 * 60.0     # ask again this often, so it is still loaded when it is needed
LOCAL_BACKUP_RETRY_S = 120.0          # after a load that failed (Ollama closed, model missing)
_warm_lock = threading.Lock()
_warm = {"thread": None, "next": 0.0}


def warm_local_backup():
    """Start loading the local model in the background (at most once per LOCAL_BACKUP_RELOAD_S).
    Returns the loading thread, or None when nothing was ever started."""
    if not local_backup_enabled():
        return None
    with _warm_lock:
        thread = _warm["thread"]
        if (thread is not None and thread.is_alive()) or time.time() < _warm["next"]:
            return thread
        name = local_backup_model()
        _warm["next"] = time.time() + LOCAL_BACKUP_RELOAD_S

        def load():
            t0 = time.time()
            try:
                import ollama
                ollama.Client(timeout=LOCAL_BACKUP_LOAD_TIMEOUT_S).chat(
                    model=name, messages=[{"role": "user", "content": "hi"}],
                    options={"num_predict": 1}, keep_alive=LOCAL_BACKUP_KEEP_ALIVE)
                print(f"[AI Fallback] the local backup model '{name}' is loaded and ready "
                      f"({time.time() - t0:.0f} s)")
            except Exception as e:
                _warm["next"] = time.time() + LOCAL_BACKUP_RETRY_S
                why = " ".join(str(e).split())[:140] or type(e).__name__
                print(f"[AI Fallback] the local backup model '{name}' could not be loaded ({why}). "
                      f"Is Ollama running, and does 'ollama list' show {name}?")

        print(f"[AI Fallback] Groq is running low: loading the local backup model '{name}' in the background "
              f"(up to a minute the first time)")
        thread = threading.Thread(target=load, daemon=True, name="luna-local-backup-load")
        _warm["thread"] = thread
        thread.start()
        return thread


def wait_for_local_warmup(timeout: float) -> bool:
    """True when no load is running (any more)."""
    thread = _warm["thread"]
    if thread is not None and thread.is_alive():
        thread.join(timeout)
    return thread is None or not thread.is_alive()


def reset_local_warmup():
    """Tests: forget that the model was ever loaded."""
    wait_for_local_warmup(5.0)
    with _warm_lock:
        _warm["thread"], _warm["next"] = None, 0.0
# Reply creativity: lower = fewer invented details (was 0.82)
REPLY_TEMPERATURE = float(os.getenv("LUNA_TEMPERATURE", "0.7") or 0.7)


def _reply_tokens() -> int:
    """Room for one reply. 110 fits up to four short sentences plus the tags (LUNA_REPLY_TOKENS)."""
    try:
        return max(30, min(400, int(os.getenv("LUNA_REPLY_TOKENS", "110") or 110)))
    except ValueError:
        return 110


REPLY_TOKENS = _reply_tokens()

VALID_ACTIONS = {
    "stare_smug", "point", "blush", "wave", "clap", "cheer", "dance",
    "cutesy_idle", "step_back",
    "curious_approach", "walk_forward", "walk_back", "look_around",
    "wander_step", "turn_left", "turn_right", "spin", "happy_hop", "stop",
    "headpat", "boop", "sassy_react", "stick", "hug",
    "high_five", "flex", "air_punch", "squat_bounce", "shrug_big", "crouch", "sit_floor",
    "finger_gun",
}


class _ReplyDropped(BaseException):
    """The body dropped this reply before anyone heard it (ticket.dropped). Not an error: it must
    pass every `except Exception` below, so it never counts as a model failure or starts a failover."""


class _SentenceStreamer:
    """
    Accumulates streamed LLM text and emits each finished sentence (cleaned, with its emotion)
    the moment it completes. Leading [emo:x]/[action:x] tags are absorbed before the first sentence.
    """

    def __init__(self, handler: "AIHandler", on_sentence):
        self.h = handler
        self.on_sentence = on_sentence
        self.buf = ""
        self.sentences: list[str] = []
        # A question is held back until the next sentence or the end of the reply: one that only
        # hands the conversation back ("What's up?") is then never spoken (luna/endings.py)
        self._held: tuple[str, str] | None = None

    @property
    def emitted(self) -> bool:
        return bool(self.sentences)

    def _say(self, text: str, emotion: str):
        self.sentences.append(text)
        self.on_sentence(text, emotion)

    def feed(self, delta: str):
        self.buf += delta
        while True:
            m = _STREAM_BOUNDARY_RE.search(self.buf)
            if not m:
                return
            # Don't split inside an unclosed tag like "[emo: sm"
            head = self.buf[:m.end()]
            if head.count("[") > head.count("]"):
                return
            self.buf = self.buf[m.end():]
            self._emit(head)

    def _emit(self, raw: str):
        self.h._absorb_tags(raw)  # tags before/inside this sentence set its emotion
        text = self.h._clean_spoken(raw)
        if not text:
            return
        emotion = self.h.last_emotion or "neutral"
        if self._held is not None:      # something came after the question: it wasn't the ending
            held, self._held = self._held, None
            self._say(*held)
        if endings.is_question(text) and endings.enabled():
            self._held = (text, emotion)
        else:
            self._say(text, emotion)

    def finish(self, truncated: bool) -> str:
        tail, self.buf = self.buf, ""
        if tail.strip():
            if truncated:
                self.h._absorb_tags(tail)  # keep tags, drop the cut-off words
            else:
                self._emit(tail)
        if self._held is not None:      # the reply ends on a question
            held, self._held = self._held, None
            guard = getattr(self.h, "endings", None)
            if guard is None or guard.keep(held[0], said_before=bool(self.sentences)):
                self._say(*held)
            else:
                print(f"[AI] dropped a hand-back question: {held[0][:50]}")
        return " ".join(self.sentences)


def load_persona_config():
    """Name and creator from luna/persona.json; the personality itself from the files in luna/prompts
    (luna/prompter.py). With those switched off or missing: persona.json's own "system_prompt" if it
    still has one, else DEFAULT_SYSTEM_PROMPT."""
    name, creator, legacy = "Luna", "Kai", ""
    if os.path.exists(PERSONA_FILE):
        try:
            with open(PERSONA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            name = str(data.get("name", "")).strip() or name
            creator = str(data.get("creator", "")).strip() or creator
            legacy = str(data.get("system_prompt", "")).strip()
        except Exception:
            pass
    parts = prompter.parts()
    system_prompt = prompter.assemble(*parts) if parts else (legacy or DEFAULT_SYSTEM_PROMPT)
    return {"name": name, "creator": creator, "system_prompt": system_prompt, "parts": parts}


class AIHandler:
    def __init__(self, provider=None, model=None, world_state=None):
        self.provider = (provider or os.getenv('AI_PROVIDER', 'ollama')).lower().strip()
        self.world_state = world_state

        if self.provider == 'ollama':
            self.model = model or os.getenv('OLLAMA_MODEL', 'dolphin-llama3:8b')
        else:
            self.model = model or groq_model()
            self.primary_model = self.model
            self._primary_retry_at = 0.0
            self.groq_out_at = 0.0   # when every Groq pool last refused (0 = Groq answers); initiative.py reads it
            from groq import Groq
            # max_retries=0 ensures instant (<0.1s) failover across Groq model pools on 429
            self.client = Groq(api_key=os.getenv('GROQ_API_KEY'), max_retries=0)

        # Compact rolling in-memory context buffer (last 8 messages = 4 turns, saves 60% daily tokens)
        self.memory = deque(maxlen=8)

        # Zero-VRAM Hugging Face Neuro-sama + Sassy/Smug dataset retriever & long-term memory
        self.retriever = SassyDatasetRetriever()
        self.long_term_memory = PersistentMemory()
        self.last_action: str | None = None
        self.last_emotion: str | None = None

        persona = load_persona_config()
        self.character_name = persona["name"]
        self.creator_name = persona["creator"]
        self.system_prompt = persona["system_prompt"]
        self.prompt_parts = persona["parts"]  # (instructions, character, scene), or None = built-in prompt

        self.moods = [
            "chill and goofy",
            "playful and teasing",
            "silly, smug and full of opinions",
            "bouncy and a bit chaotic",
        ]
        self.variety = VarietyTracker()  # names the openers / jokes she has worn out (luna/variety.py)
        self.endings = endings.EndingGuard()  # no question handed back at the end (luna/endings.py)
        # This week's memes and topics, and quick lookups, through Groq's web search (luna/web_feed.py)
        self.web = web_feed.WebFeed() if web_feed.enabled() and self.provider != 'ollama' else None
        # After a session she looks back once and updates what she remembers (luna/reflection.py)
        self.reflection = reflection.make(self.long_term_memory, creator=self.creator_name)
        # One vibe per session (a new random mood every message made her personality jump around)
        self.session_mood = random.choice(self.moods)

    def set_world_state(self, world_state):
        """Attach or update the shared world state."""
        self.world_state = world_state

    def _absorb_tags(self, text: str):
        """Reads every [action:x] / [emo:x] tag in `text` into last_action / last_emotion (first action wins)."""
        for kind, value in _ANY_TAG_RE.findall(text or ""):
            kind, value = kind.lower(), value.lower()
            if kind in ("action", "emote", "move"):
                if value in VALID_ACTIONS and self.last_action is None:
                    self.last_action = value
            elif value in VALID_EMOTIONS:
                self.last_emotion = value

    @staticmethod
    def _clean_spoken(text: str) -> str:
        """Removes control tags / stage directions; returns '' if nothing speakable is left."""
        cleaned = _ANY_TAG_RE.sub("", text or "")
        cleaned = _UNCLOSED_BRACKET_RE.sub("", cleaned).strip()
        cleaned = prompter.strip_own_label(cleaned)   # "[Luna]: hi" -> "hi"
        cleaned = filter_response(cleaned)
        if not any(ch.isalnum() for ch in cleaned):
            return ""
        return cleaned

    def _extract_action_and_clean(self, raw_text: str) -> str:
        """Extracts [action:...] / [emo:...] tags into last_action / last_emotion and cleans the spoken reply."""
        self.last_action = None
        self.last_emotion = None
        if not raw_text:
            return ""
        self._absorb_tags(raw_text)
        return self._clean_spoken(raw_text)

    @staticmethod
    def _trim_truncated(text: str) -> str | None:
        """For a reply cut off by max_tokens: keep up to the last full sentence, or None if nothing usable."""
        m = _SENTENCE_END_RE.match(text.strip())
        if m and len(m.group(1).split()) >= 2:
            return m.group(1).strip()
        return None

    # ── LLM Dispatch ─────────────────────────────────────────────

    @staticmethod
    def _groq_kwargs(target_model: str, messages, max_tokens: int, temperature: float) -> dict:
        # max_tokens is only a ceiling (you pay for tokens actually generated), so keep it roomy
        # enough that short replies never get cut mid-sentence. gpt-oss also spends tokens reasoning.
        m_low = (target_model or "").lower()
        kw = dict(model=target_model, temperature=temperature, messages=messages)
        if "qwen" in m_low:
            kw.update(max_tokens=max(max_tokens, 150), reasoning_effort="none")
        elif "gpt-oss" in m_low:
            kw.update(max_tokens=max(max_tokens, 450), reasoning_effort="low")
            if "gpt-oss-20b" in m_low:
                # Weakest backup: invents the most details in eval_hallucination.py, so keep it cooler
                kw["temperature"] = min(temperature, 0.5)
        else:
            kw.update(max_tokens=max(max_tokens, 150))
        return kw

    def _call_llm(self, messages, max_tokens=60, temperature=0.80):
        if self.provider == 'ollama':
            try:
                import ollama
                response = ollama.chat(
                    model=self.model,
                    messages=messages,
                    options={
                        "temperature": temperature,
                        "num_predict": max_tokens
                    }
                )
                return response['message']['content']
            except Exception as e:
                groq_key = os.getenv('GROQ_API_KEY')
                if groq_key:
                    print(f"[AI Fallback] Ollama not accessible ({e}). Seamlessly switching to Groq API...")
                    from groq import Groq
                    groq_client = Groq(api_key=groq_key)
                    fallback_model = groq_model()
                    resp = groq_client.chat.completions.create(
                        model=fallback_model,
                        max_tokens=max(max_tokens, 200),
                        temperature=temperature,
                        messages=messages
                    )
                    return resp.choices[0].message.content
                raise
        else:
            def _make_groq_kwargs(target_model: str):
                return self._groq_kwargs(target_model, messages, max_tokens, temperature)

            # After a failover, go back to the configured model once its cooldown has passed
            if self.model != self.primary_model and time.time() >= self._primary_retry_at:
                print(f"[AI Failover] retrying primary brain {self.primary_model}")
                self.model = self.primary_model

            groq_pool = (self.model, self.primary_model, *GROQ_CHAT_POOL)
            tried = set()
            last_err = None
            for target_model in groq_pool:
                if not target_model or target_model in tried:
                    continue
                tried.add(target_model)
                try:
                    resp = self.client.chat.completions.create(**_make_groq_kwargs(target_model))
                    choice = resp.choices[0]
                    text = (choice.message.content or "").strip()
                    if text and getattr(choice, "finish_reason", None) == "length":
                        trimmed = self._trim_truncated(text)
                        print(f"[AI] {target_model} hit max_tokens; "
                              f"{'trimmed to last full sentence' if trimmed else 'discarding cut-off reply'}")
                        text = trimmed or ""
                    if not text:
                        continue
                    if target_model != self.model:
                        print(f"[AI Failover] {self.model} unavailable -> switched active brain to {target_model}")
                        self.model = target_model
                        if target_model != self.primary_model:
                            self._primary_retry_at = time.time() + PRIMARY_RETRY_AFTER_S
                    self.groq_out_at = 0.0
                    return text
                except Exception as e:
                    last_err = e
                    err_str = str(e)
                    if '429' in err_str or 'rate_limit' in err_str:
                        if target_model != self.primary_model:
                            gemini_backup.available() or warm_local_backup()   # pools draining: local model ready
                        continue
                    raise

            if last_err is not None:
                self.groq_out_at = time.time()      # every Groq pool refused: a backup answers from here
            cloud = gemini_backup.ask(messages, max_tokens, temperature)    # the extra pool (gemini_backup.py)
            if cloud is not None:
                text = (self._trim_truncated(cloud[0]) or "") if cloud[1] else cloud[0]
                if text:
                    return text
            local = self._local_backup(messages, max_tokens, temperature)
            if local is not None:
                return local
            if last_err is not None:
                raise last_err
            raise RuntimeError("All Groq models returned empty responses.")

    def _local_backup(self, messages, max_tokens, temperature):
        """Every Groq pool is rate limited: one answer from the local Ollama model (OLLAMA_MODEL), or None.
        Never raises and never fails quietly: the console says which model answered, or why it did not."""
        name = local_backup_model()
        print(f"[AI Fallback] All Groq pools rate-limited: asking the local backup model '{name}'")
        warm_local_backup()
        if not wait_for_local_warmup(LOCAL_BACKUP_TIMEOUT_S):
            print(f"[AI Fallback] the local backup model '{name}' did not answer (it is still loading: "
                  f"that takes up to a minute the first time)")
            return None
        try:
            import ollama
            resp = ollama.Client(timeout=LOCAL_BACKUP_TIMEOUT_S).chat(
                model=name, messages=messages,
                options={"temperature": temperature, "num_predict": max_tokens},
                keep_alive=LOCAL_BACKUP_KEEP_ALIVE)
            text = (resp["message"]["content"] or "").strip()
            if text:
                return text
            why = "it gave an empty answer"
        except Exception as e:
            why = " ".join(str(e).split())[:140] or type(e).__name__
        print(f"[AI Fallback] the local backup model '{name}' did not answer ({why}). "
              f"Is Ollama running, and does 'ollama list' show {name}?")
        return None

    def _build_system_prompt(self, mood: str, query: str = "") -> str:
        """Constructs system prompt with current mood, live world context, long-term memory, and Hugging Face dataset examples."""
        rules = f"- {GROUNDING_INSTRUCTION}\n- {EMOTION_TAG_INSTRUCTION}"
        parts = getattr(self, "prompt_parts", None)
        base = prompter.assemble(*parts, extra=rules) if parts else f"{self.system_prompt}\n{rules}"
        prompt = f"{base}\n\n[your mood right now: {mood}]"
        if self.world_state:
            game_context = self.world_state.get_prompt_context()
            if game_context:
                prompt += f"\n{game_context}"
        mem_block = self.long_term_memory.get_context_block(query)
        if mem_block:
            prompt += f"\n{mem_block}"
        web = getattr(self, "web", None)
        web_block = web.prompt_block(query) if web is not None else ""
        if web_block:
            prompt += f"\n{web_block}"
        style_block = self.retriever.format_prompt_block(query)
        if style_block:
            prompt += f"\n\n{style_block}"
        fresh = self.variety.prompt_block()
        if fresh:
            prompt += f"\n{fresh}"
        return prompt

    def _build_messages(self, system):
        messages = [{"role": "system", "content": system}]
        for msg in list(self.memory)[-6:]:
            messages.append(msg)
        return messages

    # ── Core Synchronous Methods ──────────────────────────────────

    def _prepare_messages(self, message, platform, username, context: str | None = None) -> list[dict]:
        """Builds the LLM message list (and records the user turn in rolling memory).
        `context` is a note for this turn only (e.g. what the room was saying): the model reads it
        with the message, but it is not stored in memory, remembered as a fact, or used for retrieval."""
        query_str = str(message)
        full_system = self._build_system_prompt(self.session_mood, query=query_str)

        is_system_prompt = (username == "System") or query_str.strip().startswith("[System:")
        if is_system_prompt:
            # Keep internal [System: ...] prompts out of rolling memory so chat context stays clean
            messages = self._build_messages(full_system)
            messages.append({"role": "user", "content": query_str})
        else:
            host_name = os.getenv("VRCHAT_HOST_NAME", "Kai").strip()
            creator = getattr(self, "creator_name", "Kai")
            uname = str(username).strip()
            if not uname.lower().startswith(prompter.UNKNOWN_PREFIX):
                # Only remember facts from people we can actually identify
                self.long_term_memory.maybe_remember(username, query_str)
            # Stored like a script line: "[Kai]: hello" (luna/prompter.py)
            self.memory.append({"role": "user", "content": prompter.line(uname, message, host_name, creator)})
            messages = self._build_messages(full_system)
            web = getattr(self, "web", None)
            found = web.lookup(query_str) if web is not None else None   # only for "did you hear..." lines
            refl = getattr(self, "reflection", None)
            own = refl.note_for(uname) if refl is not None else None   # open promises, lessons to herself
            # Notes for this turn only: the room, a lookup, her own notes, something she likes that
            # just came up (luna/likes.py), who is speaking (never stored)
            notes = [context, found, own, likes.note(query_str),
                     prompter.speaker_note(uname, host_name, platform, creator)]
            context = "\n".join(n for n in notes if n) or None
        if context and messages and messages[-1].get("role") == "user":
            messages[-1] = {**messages[-1], "content": f"{context}\n{messages[-1]['content']}"}
        return messages

    def generate_response_stream(self, message, platform, username, on_sentence,
                                 context: str | None = None, ticket=None) -> str | None:
        """
        Streams the reply and calls on_sentence(text, emotion) for each finished, cleaned sentence
        as soon as it is complete, so TTS can start on sentence 1 while the LLM is still writing.
        Sets last_action / last_emotion from tags. Returns the full spoken reply (or None).
        Blocking: run it in a worker thread.
        `ticket` (optional; platforms/vrchat/reply_guard.py): the body may drop a reply nobody has
        heard yet. ticket.dropped stops the stream; ticket.settle() says whether it was heard in the
        end. A dropped reply returns None and leaves no trace in memory, the turn that asked for
        it included (it is asked again, with what was said meanwhile).
        """
        self.last_action = None
        self.last_emotion = None
        before = self.memory[-1] if self.memory else None
        messages = self._prepare_messages(message, platform, username, context)
        asked = self.memory[-1] if self.memory and self.memory[-1] is not before else None
        tk = {"ticket": ticket} if ticket is not None else {}
        spoken: list[str] = []
        skipped: list[str] = []
        echoed: list[tuple[str, str]] = []   # "Vibe coded?" as her opener: held back (luna/echo.py)
        to_person = username != "System" and not str(message).strip().startswith("[System:")

        def forget_turn():
            if asked is not None and self.memory and self.memory[-1] is asked and asked.get("role") == "user":
                self.memory.pop()

        def fresh_only(text: str, emotion: str):
            if ticket is not None and ticket.dropped:
                return
            # The prompt asks her not to repeat herself; this makes sure of it
            if self.variety.is_repeat(text):
                skipped.append(text)
                return
            if to_person and not spoken and not skipped and not echoed and echo.is_echo(text, str(message)):
                echoed.append((text, emotion))
                return
            spoken.append(text)
            on_sentence(text, emotion)

        try:
            full = self._stream_llm(messages, fresh_only, max_tokens=REPLY_TOKENS,
                                    temperature=REPLY_TEMPERATURE, **tk)
            if echoed:
                if spoken or skipped:
                    print(f"[AI] dropped an opener that repeated the question: {echoed[0][0][:50]}")
                elif ticket is None or not ticket.dropped:   # it was her whole reply: she still says it
                    spoken.append(echoed[0][0])
                    on_sentence(*echoed[0])
                full = " ".join(spoken)
            if skipped:
                print(f"[AI] skipped a line she already said: {skipped[0][:50]}")
                if not spoken:  # the whole reply was a rerun: ask once more for something new
                    retry = messages + [
                        {"role": "assistant", "content": full or skipped[0]},
                        {"role": "user", "content": "[System: you said exactly that a moment ago. Answer "
                                                    "again with something new and different, one short line.]"}]
                    self._stream_llm(retry, fresh_only, max_tokens=REPLY_TOKENS,
                                     temperature=min(1.0, REPLY_TEMPERATURE + 0.25), **tk)
                full = " ".join(spoken)
        except _ReplyDropped:
            forget_turn()
            return None
        except Exception as e:
            print(f"AI generation error ({self.provider} / {self.model}): {e}")
            return None
        if not full:
            return None
        if ticket is not None and not ticket.settle():   # waits (at most until her first sound) to learn
            forget_turn()                                # whether anyone heard it: dropped = never said
            return None
        self._remember_reply(message, username, full)
        return full

    def _remember_reply(self, message, username, reply: str):
        """Stores Luna's reply; for self-initiated lines, add a tiny context turn so history isn't orphaned."""
        if username == "System" or str(message).strip().startswith("[System:"):
            self.memory.append({"role": "user", "content": "(no one spoke; you said this on your own)"})
        self.memory.append({"role": "assistant", "content": reply})
        self.variety.note(reply)
        guard = getattr(self, "endings", None)
        if guard is not None:
            guard.note(reply)
        refl = getattr(self, "reflection", None)
        if refl is not None:
            refl.heard(username, message, reply)   # this session's talk, for her look back afterwards

    def _stream_llm(self, messages, on_sentence, max_tokens=REPLY_TOKENS, temperature=REPLY_TEMPERATURE,
                    ticket=None) -> str:
        """Groq streaming with failover (only before the first sentence is out). Ollama: emit after completion.
        ticket.dropped (see generate_response_stream): the stream is closed and _ReplyDropped raised."""
        if self.provider == "ollama":
            raw = self._call_llm(messages, max_tokens=max_tokens, temperature=temperature)
            if ticket is not None and ticket.dropped:
                raise _ReplyDropped()
            streamer = _SentenceStreamer(self, on_sentence)
            streamer.feed(raw)
            return streamer.finish(truncated=False)

        if self.model != self.primary_model and time.time() >= self._primary_retry_at:
            print(f"[AI Failover] retrying primary brain {self.primary_model}")
            self.model = self.primary_model

        tried = set()
        last_err = None
        for target_model in (self.model, self.primary_model, *GROQ_CHAT_POOL):
            if not target_model or target_model in tried:
                continue
            tried.add(target_model)
            streamer = _SentenceStreamer(self, on_sentence)
            try:
                kwargs = self._groq_kwargs(target_model, messages, max_tokens, temperature)
                finish = None
                stream = self.client.chat.completions.create(stream=True, **kwargs)
                for chunk in stream:
                    if ticket is not None and ticket.dropped:   # nobody will hear this reply: stop paying for it
                        getattr(stream, "close", lambda: None)()
                        raise _ReplyDropped()
                    if not chunk.choices:
                        continue
                    choice = chunk.choices[0]
                    delta = getattr(choice.delta, "content", None) or ""
                    if delta:
                        streamer.feed(delta)
                    if choice.finish_reason:
                        finish = choice.finish_reason
                if finish == "length":
                    print(f"[AI] {target_model} hit max_tokens; dropping the unfinished last sentence")
                full = streamer.finish(truncated=(finish == "length"))
                if not full:
                    continue
                if target_model != self.model:
                    print(f"[AI Failover] {self.model} unavailable -> switched active brain to {target_model}")
                    self.model = target_model
                    if target_model != self.primary_model:
                        self._primary_retry_at = time.time() + PRIMARY_RETRY_AFTER_S
                self.groq_out_at = 0.0
                return full
            except Exception as e:
                last_err = e
                if streamer.emitted:
                    # Already speaking: keep what we have instead of restarting on another model
                    print(f"[AI] stream from {target_model} broke mid-reply: {e}")
                    return streamer.finish(truncated=True)
                err_str = str(e)
                if '429' in err_str or 'rate_limit' in err_str:
                    if target_model != self.primary_model:
                        gemini_backup.available() or warm_local_backup()   # pools draining: local model ready
                    continue
                raise
        if last_err is not None:
            self.groq_out_at = time.time()      # every Groq pool refused: a backup answers from here
            if ticket is not None and ticket.dropped:
                raise last_err      # nobody is waiting for this reply: no backup is asked for it
            cloud = gemini_backup.ask(messages, max_tokens, temperature)    # the extra pool (gemini_backup.py)
            if ticket is not None and ticket.dropped:
                raise _ReplyDropped()
            if cloud is not None:
                streamer = _SentenceStreamer(self, on_sentence)
                streamer.feed(cloud[0])
                full = streamer.finish(truncated=cloud[1])
                if full:
                    return full
            if local_backup_enabled() and not (ticket is not None and ticket.dropped):
                raw = self._local_backup(messages, max_tokens, temperature)
                if ticket is not None and ticket.dropped:
                    raise _ReplyDropped()
                if raw is not None:
                    streamer = _SentenceStreamer(self, on_sentence)
                    streamer.feed(raw)
                    return streamer.finish(truncated=False)
            raise last_err
        return ""

    def generate_response(self, message, platform, username):
        messages = self._prepare_messages(message, platform, username)

        try:
            raw_text = self._call_llm(messages, max_tokens=REPLY_TOKENS, temperature=REPLY_TEMPERATURE)
            filtered = self._extract_action_and_clean(raw_text.strip())
            if not filtered:
                print(f"[AI] empty/unspeakable reply from {self.model}: {raw_text[:60]!r}")
                return None

            self._remember_reply(message, username, filtered)
            return filtered
        except Exception as e:
            print(f"AI generation error ({self.provider} / {self.model}): {e}")
            return None

    def generate_batch_response(self, batch):
        """React to several people at once."""
        mood = random.choice(self.moods)
        batch_text = "\n".join([f"{m['username']}: {m['message']}" for m in batch])
        full_system = self._build_system_prompt(mood, query=batch_text)

        prompt = f"several people said this at once:\n{batch_text}\nreact to the whole group in 1-2 funny, punchy sentences."

        self.memory.append({"role": "user", "content": batch_text})

        try:
            raw_text = self._call_llm(
                self._build_messages(full_system) + [{"role": "user", "content": prompt}],
                max_tokens=120,
                temperature=0.88
            )
            filtered = self._extract_action_and_clean(raw_text.strip())
            self.memory.append({"role": "assistant", "content": filtered})
            return filtered
        except Exception as e:
            print(f"AI batch error: {e}")
            return None

    def continue_last_thought(self):
        """A follow-up to her own last line, said on her own."""
        mood = random.choice(self.moods)

        last = None
        for msg in reversed(list(self.memory)):
            if msg["role"] == "assistant":
                last = msg["content"]
                break

        if not last:
            return self.get_random_comment()

        full_system = self._build_system_prompt(mood, query=last)
        prompt = f"you just said: \"{last}\"\nadd a quick follow-up thought in 1 sentence."

        try:
            raw_text = self._call_llm(
                self._build_messages(full_system) + [{"role": "user", "content": prompt}],
                max_tokens=80,
                temperature=0.88
            )
            filtered = self._extract_action_and_clean(raw_text.strip())
            self.memory.append({"role": "assistant", "content": filtered})
            return filtered
        except Exception as e:
            print(f"AI continue thought error: {e}")
            return None

    def get_random_comment(self):
        """Break the silence with a line of her own."""
        mood = random.choice(self.moods)
        full_system = self._build_system_prompt(mood, query="vrchat hanging out")
        messages = [
            {"role": "system", "content": full_system},
            {"role": "user", "content": "say something spontaneous and funny to the room in 1 short sentence."}
        ]

        try:
            raw_text = self._call_llm(messages, max_tokens=80, temperature=0.90)
            return self._extract_action_and_clean(raw_text.strip())
        except Exception as e:
            print(f"AI random comment error: {e}")
            return None

    def pick_goal(self, context: str, skills: dict[str, str]) -> tuple[str | None, bool]:
        """Luna's "will": picks what her body does next from `skills` ({name: description}).
        Returns (skill name or None if the answer was unusable, whether to say something about it)."""
        listing = "\n".join(f"- {name}: {desc}" for name, desc in skills.items())
        system = (
            "You decide what Luna, a goofy, playful AI girl hanging out in VRChat, does next with her body. "
            f"Her vibe right now: {self.session_mood}. Pick ONE goal that fits the situation and feels "
            "natural and varied (don't repeat recent goals without a reason). Set talk=true only "
            "occasionally, when saying something would feel natural.\n"
            f"Goals:\n{listing}\n"
            'Answer with ONLY JSON: {"goal": "<one goal name>", "talk": true or false}'
        )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": context}]
        try:
            raw = self._call_llm(messages, max_tokens=60, temperature=0.8) or ""
        except Exception as e:
            print(f"[will] goal pick failed: {e}")
            return None, False
        raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)
        m = re.search(r"\{.*?\}", raw, re.DOTALL)
        if not m:
            return None, False
        try:
            data = json.loads(m.group(0))
        except Exception:
            return None, False
        goal = str(data.get("goal", "")).strip()
        if goal not in skills:
            return None, False
        return goal, bool(data.get("talk", False))

    # ── Asynchronous Non-Blocking Wrappers ─────────────────────────

    async def async_generate_response(self, message, platform, username):
        return await asyncio.to_thread(self.generate_response, message, platform, username)

    async def async_generate_batch_response(self, batch):
        return await asyncio.to_thread(self.generate_batch_response, batch)

    async def async_continue_last_thought(self):
        return await asyncio.to_thread(self.continue_last_thought)

    async def async_get_random_comment(self):
        return await asyncio.to_thread(self.get_random_comment)
