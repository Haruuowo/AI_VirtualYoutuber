"""
The model on this PC, asked on purpose: a line that costs no cloud request.

Her brain keeps a local Ollama model (OLLAMA_MODEL) as its last backup, asked only when every cloud
pool has refused (luna/brain.py). This module lets a caller ask that same model FIRST, for lines
nobody is waiting for (her own remarks in a silence: platforms/vrchat/solo_talk.py), so the free
cloud requests stay with the people talking to her.

  LocalModel.look(now)    what Ollama says about it: READY (in memory), ASLEEP (pulled, not loaded),
                          LOADING, or MISSING (Ollama not running, model not pulled; `why` says
                          which). Two small requests to 127.0.0.1: call it off the event loop.
  LocalModel.warm()       loads it in the background (most of a minute the first time)
  LocalModel.ask(...)     one answer, or None. Never raises, never asks a cloud model.
  on_this_pc(ai, model)   her AIHandler in every respect (prompt, history, tags, repeats, endings,
                          memory) except that generate_response_stream asks this model.

While loaded it holds about 2.4 GB of graphics memory (llama3.2:3b); Ollama drops it
LUNA_LOCAL_BACKUP_KEEP_ALIVE (30 m) after its last use. Nothing is ever downloaded from here: the
owner gets the model once with `ollama pull <name>`.

Off: LUNA_LOCAL_BACKUP=false (the brain's own switch for this model). Then it is never looked for,
loaded or asked, and look() says MISSING.
"""
from __future__ import annotations

import threading
import time

from luna import brain

READY, ASLEEP, LOADING, MISSING = "ready", "asleep", "loading", "missing"
ASK_TIMEOUT_S = 8.0       # a line nobody is waiting for is not worth holding her up longer
LOOK_TIMEOUT_S = 2.0
LOOK_EVERY_S = {READY: 20.0, ASLEEP: 20.0, LOADING: 3.0, MISSING: 120.0}
LINE_TOKENS = 80          # room for two short spoken sentences and their tags


def _names(resp) -> set[str]:
    """Model names in an Ollama `ps` / `list` answer (a dict, or the client's own object)."""
    models = resp.get("models") if isinstance(resp, dict) else getattr(resp, "models", None)
    out: set[str] = set()
    for item in models or []:
        for key in ("model", "name"):
            value = item.get(key) if isinstance(item, dict) else getattr(item, key, None)
            if value:
                out.add(_tagged(str(value)))
    return out


def _tagged(name: str) -> str:
    name = name.strip().lower()
    return name if ":" in name else f"{name}:latest"


def _short(e: Exception) -> str:
    return " ".join(str(e).split())[:120] or type(e).__name__


class LocalModel:
    def __init__(self, name: str | None = None, client=None):
        self.name = (name or brain.local_backup_model()).strip()
        self._client = client              # tests: a stand-in for ollama.Client
        self.state, self.why = MISSING, "not looked for yet"
        self.asking = 0                    # questions being answered right now (body_pick.py stays out of the way)
        self._looked_at = float("-inf")
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _ollama(self, timeout: float):
        if self._client is not None:
            return self._client
        import ollama
        return ollama.Client(timeout=timeout)

    def stale(self, now: float) -> bool:
        """Time to look() again."""
        return now - self._looked_at >= LOOK_EVERY_S[self.state]

    def look(self, now: float | None = None) -> str:
        """Asks Ollama whether the model is in memory, pulled, or not there. Returns the state."""
        self._looked_at = time.time() if now is None else now
        if not brain.local_backup_enabled():
            self.state, self.why = MISSING, "LUNA_LOCAL_BACKUP=false"
            return self.state
        if self._thread is not None and self._thread.is_alive():
            self.state = LOADING
            return self.state
        want = _tagged(self.name)
        try:
            client = self._ollama(LOOK_TIMEOUT_S)
            if want in _names(client.ps()):
                self.state, self.why = READY, ""
            elif want in _names(client.list()):
                self.state, self.why = ASLEEP, ""
            else:
                self.state = MISSING
                self.why = f"Ollama has no '{self.name}' (get it once with: ollama pull {self.name})"
        except Exception as e:
            self.state, self.why = MISSING, f"Ollama is not running or not answering ({_short(e)})"
        return self.state

    def warm(self) -> bool:
        """Starts loading a pulled model in the background. True = a load was started just now."""
        with self._lock:
            if self.state != ASLEEP or (self._thread is not None and self._thread.is_alive()):
                return False
            self.state = LOADING

            def load():
                t0 = time.time()
                try:
                    self._ollama(brain.LOCAL_BACKUP_LOAD_TIMEOUT_S).chat(
                        model=self.name, messages=[{"role": "user", "content": "hi"}],
                        options={"num_predict": 1}, keep_alive=brain.LOCAL_BACKUP_KEEP_ALIVE)
                    self.state, self.why = READY, ""
                    print(f"[AI] the local model '{self.name}' is loaded ({time.time() - t0:.0f} s): her own "
                          f"lines come from it, no cloud request")
                except Exception as e:
                    self.state, self.why = MISSING, f"'{self.name}' could not be loaded ({_short(e)})"
                    print(f"[AI] the local model {self.why}. Is Ollama running, and does 'ollama list' show it?")
                self._looked_at = time.time()

            self._thread = threading.Thread(target=load, daemon=True, name="luna-local-model-load")
            self._thread.start()
            return True

    def wait(self, timeout: float) -> bool:
        """True when no load is running (any more)."""
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def ask(self, messages, max_tokens: int, temperature: float, timeout: float = ASK_TIMEOUT_S) -> str | None:
        """One answer from the model in memory, or None (`why` says why). Blocking: a worker thread."""
        if self.state != READY:
            return None
        with self._lock:
            self.asking += 1
        try:
            resp = self._ollama(timeout).chat(
                model=self.name, messages=messages,
                options={"temperature": temperature, "num_predict": max_tokens},
                keep_alive=brain.LOCAL_BACKUP_KEEP_ALIVE)
            text = (resp["message"]["content"] or "").strip()
            if text:
                return text
            self.why = "it gave an empty answer"
        except Exception as e:
            self.why = f"it did not answer ({_short(e)})"
        finally:
            with self._lock:
                self.asking -= 1
        self._looked_at = float("-inf")     # unloaded, busy, gone? look before the next try
        return None


class _OnThisPC:
    """Her AIHandler, except for where the words come from. Everything else is passed straight on:
    reading and setting attributes, the prompt, the history, what she remembers of the line."""

    def __init__(self, handler, model: LocalModel):
        object.__setattr__(self, "_handler", handler)
        object.__setattr__(self, "_model", model)

    def __getattr__(self, name):
        return getattr(self._handler, name)

    def __setattr__(self, name, value):
        setattr(self._handler, name, value)

    def _stream_llm(self, messages, on_sentence, max_tokens=LINE_TOKENS, temperature=brain.REPLY_TEMPERATURE,
                    ticket=None) -> str:
        if ticket is not None and ticket.dropped:
            return ""
        raw = self._model.ask(messages, min(int(max_tokens), LINE_TOKENS), temperature)
        if raw is None or (ticket is not None and ticket.dropped):
            return ""
        streamer = brain._SentenceStreamer(self._handler, on_sentence)
        streamer.feed(raw)
        return streamer.finish(truncated=False)

    def generate_response_stream(self, *args, **kwargs):
        return brain.AIHandler.generate_response_stream(self, *args, **kwargs)


def on_this_pc(handler, model: LocalModel):
    """`handler` (a brain.AIHandler) with `model` as the one that writes: no cloud request is made."""
    return _OnThisPC(handler, model)
