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

Settings: LUNA_STT_MODEL (default whisper-large-v3; whisper-large-v3-turbo = the old, faster one),
LUNA_STT_CONTEXT=false to send no context. Pure logic, no audio or API calls.
"""
from __future__ import annotations

import os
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

    def limited(self, now: float, retry_s: float = 30.0):
        self._answers = 0
        if self.active:
            return
        self.active, self.since = True, now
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
