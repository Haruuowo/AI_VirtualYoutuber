"""
She picks a gesture herself: her body offers a short menu ("giggle: something is funny ...") and the
small model on this PC picks one name from it, or nothing.

One pick is two questions, one after the other in the same background task and the same time limit:
  1. the gate      "does this line call for a little reaction gesture?" yes or no, with example lines
  2. the gesture   only after a clear yes: which name on the menu
The gate is there because the model (llama3.2:3b) never leaves a plain line alone when it is shown a menu:
"The capital of Australia is Canberra" got a gesture. Asked yes or no first, it can.
Sad or worried lines are a "no" at the gate too (it made little "yes!" fists at "I'm sorry, that sounds
really hard"), and a sentence of her own that the brain marked sad is never put to the picker at all.

The menu is data, in our notes on the avatar (platforms/vrchat/avatars/<id>.json, "anims" > "choices"):
name -> "when" (one plain line) and "moments" ("reply": with a line of her own; "listen": while she
listens, listen_react.py). Only one-shot animations the worn avatar really holds are offered; an avatar
file without "choices" has no menu and this does nothing.

With a reply: when the brain wrote no [action:x], nobody asked for a gesture and no word cue matched
(emotes.py), her first sentence goes to the picker while her voice is being made.
  a name in time       played the way an emote is, in place of the gesture her mood suggested
  "no", or "none"      her own choice: the plain gesture of her mood, and no dice emote on top
  no usable answer     (junk to either question, too slow, an error) emotes.swap() decides by dice, exactly as without this module
Her voice never waits for it: only the gesture does, until VRCHAT_BODY_PICK_TIMEOUT_S after the question.

Only the model on this PC is ever asked (luna/local_model.py): a heard line holds other people's words.
Not in memory, busy with a line of hers, or writing her replies itself right now: no question.
The limits are here, not in the prompt: one pick at a time (a second is dropped, never queued), a gap
between picked gestures, the emote gap shared with emotes.py, and nothing while she walks, plays a game,
or is already making a gesture.

VRCHAT_BODY_PICK=true            turn it on (default OFF). Off = every gesture is decided as before.
                                 Also needs VRCHAT_AVATAR_ANIMS=true and her local model (LUNA_LOCAL_BACKUP).
VRCHAT_BODY_PICK_GAP_S=12        at least this long between two picked gestures
VRCHAT_BODY_PICK_TIMEOUT_S=1.5   both questions together; a slower answer is no answer (0.1 to 5)

The model and the clock are passed in (tests/test_vrchat_body_pick.py).
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time

from platforms.vrchat import avatar_anims, emotes, lean_stare
from platforms.vrchat.flags import env_flag

log = logging.getLogger("luna.vrchat")

NONE = "none"
LINE_CHARS = 160            # of the line she says or heard: enough to tell the mood of it
WHO_CHARS = 24
ANSWER_TOKENS = 8           # one name
TEMPERATURE = 0.4


def enabled() -> bool:
    return env_flag("VRCHAT_BODY_PICK", False)


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def gap_s() -> float:
    return max(0.0, _num("VRCHAT_BODY_PICK_GAP_S", 12.0))


def timeout_s() -> float:
    return min(5.0, max(0.1, _num("VRCHAT_BODY_PICK_TIMEOUT_S", 1.5)))


# ── What she can do right now ─────────────────────────────────────────────

def held(anims, name: str):
    """The one-shot animation behind a name (an action of hers, else an animation), or None."""
    if anims is None or not anims.active:
        return None
    anim = anims.map.actions.get(name) or anims.map.by_name.get(name)
    return anim if anim is not None and not anim.loop else None


def allowed(anims, name: str, seen: bool = True) -> bool:
    """She holds it, it is not switched off, and she has not just made it. seen: someone is in front of her."""
    if held(anims, name) is None or emotes.recent(name) or (name in emotes.EMOTES and not emotes.enabled()):
        return False
    return name != lean_stare.ACTION or (seen and lean_stare.enabled() and not lean_stare.recent())


def menu(anims, moment: str, seen: bool = True) -> list[tuple[str, str]]:
    """What is offered at this moment: (name, when) from the avatar's notes."""
    if anims is None or not anims.active:
        return []
    return [(name, when) for name, (when, moments) in anims.map.choices.items()
            if moment in moments and allowed(anims, name, seen)]


def seen(luna) -> bool:
    return time.time() - getattr(luna, "_last_person_seen_ts", 0.0) <= lean_stare.SEEN_WITHIN_S


def free(luna) -> bool:
    """Her body has nothing else to do: standing, no game, no gesture running but her idle and its talking hands."""
    osc = luna.osc
    anims = getattr(osc, "anims", None)
    if anims is None or not anims.active or luna.world.wrong_account():
        return False
    if osc._walking() or getattr(luna, "_approach_goal", None) is not None:
        return False
    if getattr(getattr(luna, "games", None), "active", False):
        return False
    if anims.playing is not None and anims._by not in (avatar_anims._IDLE, avatar_anims._TALK):
        return False
    tracker = osc.vr_tracker                    # a streamed gesture (touch, a request) that is still going
    return (time.monotonic() >= getattr(tracker, "action_until", 0.0)
            or getattr(tracker, "current_action", "") in avatar_anims.IDLE_KEEPS)


async def play(luna, name: str):
    """One gesture from the menu, the way her body makes it today; back when it is over."""
    osc = luna.osc
    luna.world.record_action(name)
    if name in osc.anims.map.actions:
        await osc.perform(name)
        return
    # An animation with no action of its own (the fidgets): like a fidget, it hands back to her idle by itself
    anim = osc.anims.play(name, by=avatar_anims._FIDGET)
    if anim is None:
        return
    if not osc.vr_tracker.speaking and osc.anims.on_idle is not None and env_flag("VRCHAT_IDLE_FACE", True):
        osc.anims.on_idle(anim, True)           # its face; while she talks her sentence's emotion has it
    await asyncio.sleep(anim.seconds)


# ── The questions and the answers ─────────────────────────────────────────

GATE = ("You read one line of talk and decide if it calls for a little reaction gesture.\n"
        "yes: it is funny, a laugh, good news, a win, a compliment, teasing, sulking, a hello or a goodbye.\n"
        "no: plain facts, questions, plans, instructions, small talk, technical talk.\n"
        "no: sad or worried news, bad luck, complaints, apologies, comforting someone.\n"
        "Answer with exactly yes or no.")
GATE_EXAMPLES = (           # (moment, line, answer)
    ("reply", "It is about three in the afternoon.", "no"),
    ("listen", "Hahaha that was hilarious!", "yes"),
    ("listen", "I need to update my drivers later.", "no"),
    ("reply", "Yay, we did it!", "yes"),
    ("reply", "The door is on the other side of the room.", "no"),
    ("listen", "Bye, see you tomorrow!", "yes"),
    ("listen", "What time does the shop open?", "no"),
    ("listen", "my dog has been sick since monday and the vet is not sure why", "no"),
    ("reply", "That sounds rough, I hope it gets easier soon.", "no"),
    ("listen", "can you wait a sec i need to find my charger", "no"),
)

def _one_line(text: str, most: int) -> str:
    return " ".join(str(text or "").replace('"', "'").split())[:most]


def _said(moment: str, who: str, line: str) -> str:
    start = "Luna says" if moment == "reply" else f"Luna listens. {_one_line(who, WHO_CHARS)} says"
    return f'{start}: "{_one_line(line, LINE_CHARS)}"'


def gate_prompt(moment: str, who: str, line: str) -> list[dict]:
    messages = [{"role": "system", "content": GATE}]
    for when, example, answer in GATE_EXAMPLES:
        messages += [{"role": "user", "content": _said(when, "Sam", example)}, {"role": "assistant", "content": answer}]
    return messages + [{"role": "user", "content": _said(moment, who, line)}]


def prompt(moment: str, who: str, line: str, choices: list[tuple[str, str]], mood: str | None) -> list[dict]:
    listing = "\n".join(f"{name}: {when}" for name, when in choices)
    system = ("You choose a small gesture for Luna, a goofy, cheerful anime girl in VRChat.\n"
              f"Gestures:\n{listing}\n{NONE}: no gesture. Right for most lines.\n"
              f"Answer with exactly one name from the list, or {NONE}. No other words.")
    feels = f"Luna's mood: {_one_line(mood, WHO_CHARS)}\n" if mood else ""
    return [{"role": "system", "content": system},
            {"role": "user", "content": f"{feels}{_said(moment, who, line)}\nGesture:"}]


def _word(raw) -> str:
    """The answer with only case, quotes and a full stop forgiven."""
    return raw.strip().strip("\"'`*.").lower() if isinstance(raw, str) else ""


def parse(raw, names) -> str | None:
    """A name that was offered, NONE, or None for anything else."""
    word = _word(raw)
    return word if word == NONE or word in names else None


class BodyPick:
    """ask(messages, timeout) -> text | None: one blocking question to the model, run in a worker thread."""

    def __init__(self, ask, clock=time.time):
        self._ask = ask
        self._clock = clock
        self._last = float("-inf")
        self._running = False

    def gap_ok(self) -> bool:
        return self._clock() - self._last >= gap_s()

    def note(self, name: str):
        """She makes this gesture now: it counts for every gap."""
        self._last = self._clock()
        emotes.note(name)
        if name == lean_stare.ACTION:
            lean_stare.note()

    def _think(self, moment, who, line, choices, mood) -> str | None:
        """Both questions, blocking (worker thread): a name, NONE or None."""
        until = time.monotonic() + timeout_s()
        gate = _word(self._ask(gate_prompt(moment, who, line), timeout_s()))
        if gate == "no":
            return NONE
        left = until - time.monotonic()
        if gate != "yes" or left <= 0:
            return None
        return parse(self._ask(prompt(moment, who, line, choices, mood), left), [name for name, _when in choices])

    def start(self, moment: str, who: str, line: str, choices: list[tuple[str, str]], mood: str | None):
        """Asks in the background. A task giving a name, NONE or None (no usable answer in time); or None
        when the model is still on the last pick: this one is dropped."""
        if self._running or not choices:
            return None
        self._running = True                    # until the model is really done, also after a timeout
        question = asyncio.ensure_future(asyncio.to_thread(self._think, moment, who, line, choices, mood))

        def over(fut):
            self._running = False
            if not fut.cancelled() and fut.exception() is not None:
                log.debug("body pick: the model failed: %s", fut.exception())
        question.add_done_callback(over)
        return asyncio.ensure_future(self._answer(question))

    @staticmethod
    async def _answer(question) -> str | None:
        try:
            return await asyncio.wait_for(asyncio.shield(question), timeout_s())
        except Exception:                       # too slow, or the model failed
            return None


# ── Wiring for the body (vrchat_luna.py, listen_react.py) ─────────────────

def ready(luna):
    """The model on this PC when it can answer right now, else None (and it is looked for or loaded in the
    background, for next time). It is the one that writes her idle lines (solo_talk.py): one object, one load."""
    if getattr(luna.ai, "provider", "") == "ollama":
        return None                             # that model writes her replies: a question would hold her voice up
    model = getattr(luna, "local_model", None)
    if model is None:
        from luna import local_model
        model = luna.local_model = local_model.LocalModel()
    if model.name.lower().endswith("cloud"):    # Ollama's "...-cloud" models do not run on this PC
        return None
    if getattr(model, "asking", 0):
        return None                             # busy with one of her idle lines
    if model.stale(time.time()):
        threading.Thread(target=model.look, daemon=True, name="luna-body-pick-look").start()
    elif model.state == "asleep":
        model.warm()
    return model if model.state == "ready" else None


def of(luna) -> BodyPick:
    picker = getattr(luna, "body_pick", None)
    if picker is None:
        def ask(messages, timeout):
            return luna.local_model.ask(messages, ANSWER_TOKENS, TEMPERATURE, timeout=timeout)
        picker = luna.body_pick = BodyPick(ask)
    return picker


def ask_for(luna, moment: str, who: str, line: str):
    """The running question for this moment, or None when a limit says no."""
    picker = of(luna)
    if not picker.gap_ok() or not free(luna):
        return None
    choices = menu(luna.osc.anims, moment, seen(luna))
    if not choices or ready(luna) is None:
        return None
    mood = getattr(luna, "mood", None)          # her lingering mood (mood.py), when she has one
    return picker.start(moment, who, line, choices, mood.now() if mood is not None else None)


def take(luna, name: str | None) -> bool:
    """The answer is in: may she still make it? True = yes, and it counts from now."""
    if name is None or name == NONE or not of(luna).gap_ok() or not free(luna) \
            or not allowed(luna.osc.anims, name, seen(luna)):
        return False
    of(luna).note(name)
    return True


class ReplyPick:
    """The gesture of one reply while the picker is thinking. perform() is started with her voice."""

    def __init__(self, luna, base: str, text: str, emotion: str | None, answer):
        self.luna, self.base, self.text, self.emotion, self.answer = luna, base, text, emotion, answer

    async def perform(self):
        luna, name = self.luna, await self.answer
        if luna.speaking and take(luna, name):
            print(f"[body] her own pick for this line: {name}")
            await play(luna, name)
            return
        action = self.base
        if name != NONE:
            action = emotes.swap(self.base, self.emotion, self.text, getattr(luna.osc, "anims", None))
        luna.world.record_action(action)
        await luna.osc.perform(action)


def for_reply(luna, base: str, text: str, emotion: str | None, asked: bool) -> ReplyPick | None:
    """Asked once per reply with the gesture already chosen for it. None = decide it as before (switched
    off, the gesture was asked for, a word cue has it, a sad line, or the picker can not be asked now)."""
    if asked or not enabled() or emotes.cue(text) is not None:
        return None
    if emotion == "sad":
        return None                             # no menu gesture fits comfort or bad news: none is picked
    try:
        if getattr(luna.ai, "groq_out_at", 0.0):
            return None                         # a backup writes her replies, perhaps this same model
        answer = ask_for(luna, "reply", "Luna", text)
        return ReplyPick(luna, base, text, emotion, answer) if answer is not None else None
    except Exception:
        log.exception("body pick failed: this gesture is decided as before")
        return None
