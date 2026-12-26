"""
Helps speech-to-text hear people correctly.

Whisper guesses between sound-alikes ("hate lions" / "hit lines"). Two things tip it the right way:
  - the bigger model (whisper-large-v3) instead of the turbo one: fewer mishearings, especially with
    an accent or a far-away laptop microphone, for about 0.1-0.3 s more;
  - context: the names in the room and the last thing Luna said, passed as Whisper's "prompt". If
    she just talked about a lion, "lions" beats "lines".
    Her line is only passed as finished sentences: handed half a sentence ("...but honestly
    he's j"), Whisper finishes it by itself on any scrap of sound ("n't.", "and I'm not sure.").
    (VRCHAT_SPEECH_CHECK=false passes it cut off wherever it was, as before.)

When Groq is rate limited she listens through the backup recogniser (Google) for a while.
BackupSpell says so once when that starts and once when Groq is back (two answers in a row), so a
spell of worse hearing is explained in the console without a line every 30 seconds.

A refusal from Groq says which limit was hit and when it ends ("on requests per day (RPD): Limit
100, ... Please try again in 14m24s"). Limits reads that (read_limit()), says it once per model and
kind of limit, and leaves a model alone that asked for more than a minute (asked again after a
quarter of an hour at most), instead of asking it again for every clip. The text itself is never
printed: it carries the account's id.

On the backup recogniser a line often arrives short ("who is", "can you", "the one in"): Google
writes down the part it is sure of. cut_short() spots the ones that stop on a word needing more
after it, and they are passed on ending in "..." so she can tell the line trailed off
(VRCHAT_BACKUP_MARK_CUT=false: passed on as they come). Nothing is dropped for it.

Settings: LUNA_STT_MODEL (default whisper-large-v3; whisper-large-v3-turbo = the old, faster one),
LUNA_STT_CONTEXT=false to send no context. Pure logic, no audio or API calls.
"""
from __future__ import annotations

import os
import re
from typing import Callable

from platforms.vrchat.flags import env_flag

DEFAULT_MODEL = "whisper-large-v3"
FAST_MODEL = "whisper-large-v3-turbo"
MAX_PROMPT_CHARS = 220


class BackupSpell:
    """A stretch of time on the backup recogniser: limited() / answered() as Groq refuses or answers."""

    BACK_AFTER = 2   # Groq answers in a row before it counts as back (one can slip through a limit)

    def __init__(self, out: Callable[[str], None] = print):
        self.out = out
        self.active = False
        self.since = 0.0
        self._answers = 0

    def limited(self, now: float, retry_s: float = 30.0, backup: str = ""):
        """backup: what she listens with meanwhile, when it is not Google (e.g. her own recogniser)."""
        self._answers = 0
        if self.active:
            return
        self.active, self.since = True, now
        if backup:
            self.out(f"[ears] Groq speech-to-text is rate limited: she is listening with {backup} until "
                     f"Groq answers again (tried every {retry_s:.0f} s).")
            return
        self.out("[ears] Groq speech-to-text is rate limited: she is on the backup recogniser (Google) until "
                 f"Groq answers again (tried every {retry_s:.0f} s). It hears less well, and far-away or "
                 "quiet sound is ignored meanwhile.")

    def answered(self, now: float):
        if not self.active:
            return
        self._answers += 1
        if self._answers < self.BACK_AFTER:
            return
        self.active = False
        spent = max(0.0, now - self.since)
        took = f"{spent / 60:.0f} min" if spent >= 90 else f"{spent:.0f} s"
        self.out(f"[ears] back on Groq speech-to-text after {took} on the backup recogniser")


_WHICH = re.compile(r"on ([a-z ]+?)\s*\((\w+)\): Limit (\d+)", re.I)
_AGAIN = re.compile(r"try again in\s+(?:(\d+)h)?(?:(\d+)m(?!s))?(?:([\d.]+)(ms|s))?", re.I)


def read_limit(message: str) -> tuple[str, int | None, float | None]:
    """From Groq's refusal: which limit ("requests per minute"), its size, and the seconds until it
    ends. What the text does not say comes back as "" / None."""
    which, again = _WHICH.search(message or ""), _AGAIN.search(message or "")
    wait = None
    if again and any(again.group(i) for i in (1, 2, 3)):
        tail = float(again.group(3) or 0.0) * (0.001 if again.group(4) == "ms" else 1.0)
        wait = round(int(again.group(1) or 0) * 3600 + int(again.group(2) or 0) * 60 + tail, 3)
    return (which.group(1).strip().lower() if which else "", int(which.group(3)) if which else None, wait)


class Limits:
    """Which speech-to-text model is resting after a refusal, and until when."""

    LONG_S = 60.0     # asked to wait longer than this: not a busy minute, the model is out for now
    MAX_S = 900.0     # ... but it is asked once more after this long at most

    def __init__(self, out: Callable[[str], None] = print):
        self.out = out
        self._until: dict[str, float] = {}
        self._said: set[tuple[str, str]] = set()

    def models(self, now: float) -> list[str]:
        """stt_models() without the ones that are resting."""
        return [m for m in stt_models() if now >= self._until.get(m, 0.0)]

    def hit(self, model: str, message: str, now: float) -> int | None:
        """A refusal (429) for this model. Returns Groq's requests-per-minute limit if that was it."""
        which, limit, wait = read_limit(message)
        if which and (model, which) not in self._said:
            self._said.add((model, which))
            ends = "" if wait is None else (f", free again in {wait / 60:.0f} min" if wait >= 90
                                            else f", free again in {wait:.0f} s")
            self.out(f"[ears] Groq's limit for {model} was reached: {limit} {which}{ends}")
        if wait is not None and wait > self.LONG_S:
            self._until[model] = now + min(wait, self.MAX_S)
        return limit if which == "requests per minute" else None


_NEEDS_MORE = frozenset(
    "and or but so because if when while which the a an to of in on at for with from by about than "
    "is are was were am has have had can could will would should my your their our very really just "
    "only also not mean i'm you're we're they're he's she's it's what's who's where's that's there's "
    "i'll you'll i've you've don't doesn't can't".split())
_ASKS = frozenset("can could do did does are were will would should have".split())


def cut_short(text: str) -> bool:
    """A line from the backup recogniser that is plainly not all of what was said."""
    if not env_flag("VRCHAT_BACKUP_MARK_CUT"):
        return False
    words = re.findall(r"[a-z']+", (text or "").lower())
    if not words or (text or "").rstrip().endswith(("?", "!", "...", "\u2026")):
        return False
    return words[-1] in _NEEDS_MORE or (len(words) == 2 and words[0] in _ASKS and words[1] == "you")


def stt_models() -> list[str]:
    """Models to try in order: the configured one, then the fast one if that's rate limited."""
    first = os.getenv("LUNA_STT_MODEL", "").strip() or DEFAULT_MODEL
    return [first] if first == FAST_MODEL else [first, FAST_MODEL]


def context_enabled() -> bool:
    return env_flag("LUNA_STT_CONTEXT")


def _finished(line: str) -> str:
    """The line cut back to where a sentence (or at least a clause) ends; "" if it has no such place.
    Her remembered lines are cut at 70 letters (luna/variety.py), so most long ones arrive unfinished."""
    line = " ".join((line or "").split())
    if not line or line[-1] in ".?!":
        return line
    end = max(line.rfind(ch) for ch in ".?!")
    if end >= 0:
        return line[:end + 1]
    end = max(line.rfind(ch) for ch in ",;:")
    return line[:end].rstrip() + "." if end > 0 else ""


def stt_prompt(names, last_line: str | None = None) -> str:
    """Whisper reads this as 'what was said just before': names first, then Luna's last line."""
    if not context_enabled():
        return ""
    seen, keep = set(), []
    for n in ["Luna", *names]:
        n = (n or "").strip()
        if n and n.lower() not in seen and len(n) <= 24:
            seen.add(n.lower())
            keep.append(n)
    prompt = ", ".join(keep[:8]) + "."
    line = " ".join((last_line or "").split())
    if env_flag("VRCHAT_SPEECH_CHECK"):   # speech_check.py's off switch brings the old hint back too
        line = _finished(line)
    room = MAX_PROMPT_CHARS - len(prompt) - 1
    if len(line) > room and env_flag("VRCHAT_SPEECH_CHECK"):
        line = _finished(line[:max(0, room)])
    if line:
        prompt = f"{prompt} {line}"
    return prompt[:MAX_PROMPT_CHARS]


def _norm(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def is_prompt_echo(text: str, prompt: str) -> bool:
    """On silence or noise Whisper sometimes just recites the prompt back: that's not speech."""
    t, p = _norm(text), _norm(prompt)
    return bool(t) and bool(p) and len(t) >= 6 and t in p
