"""
"Stop talking" works.

In every session so far she answered "stop talking", "shut up" or "you're not in this
conversation" with another line, because to the brain it is just one more thing said to her.
QuietMode sits in front of the conductor (the one place that makes her speak):

  * told to be quiet -> one short fixed line (no LLM), then silence
  * while quiet      -> nothing of her own (idle thoughts, greetings, reactions), and no reply to
                        anything that doesn't say her name
  * her name, or "you can talk again" -> back to normal, and that line is answered
  * nobody calls her back -> she comes back by herself after VRCHAT_QUIET_MIN minutes (default 3)

Her body is not affected: she still looks at people, follows, and so on.
Pure logic: all time comes in through `now`. Off: VRCHAT_QUIET_MODE=false.
"""
from __future__ import annotations

import os
import random
import re

_HUSH_RE = re.compile(
    r"\b(stop (talking|speaking|yapping|chatting|it luna)|be quiet|quiet (please|down|luna)|shut up|shush|"
    r"hush|zip it|pipe down|mute yourself|(that'?s|that is) enough(,)? luna|"
    r"give (us|me) a (minute|min|second|sec|moment)|hold on(,)? luna|"
    r"(you'?re|you are) not (in|part of) (this|the (conversation|chat))|not you(,)? luna|"
    r"(i'?m|i am|we'?re|we are|i was|we were) not talking to you|(wasn'?t|weren'?t) talking to you|"
    r"(no ?one|nobody) (asked|was talking to) you|stay out of (this|it))\b", re.IGNORECASE)
# "I can't stop talking about it", "he won't shut up": about talking, not an order to her
_NOT_HUSH_RE = re.compile(
    r"\b(can'?t|cannot|won'?t|don'?t|doesn'?t|didn'?t|never|wouldn'?t|couldn'?t) "
    r"(stop (talking|speaking|yapping|chatting)|shut up|be quiet)\b", re.IGNORECASE)
_WAKE_RE = re.compile(
    r"\b(you can (talk|speak)|you may (talk|speak)|(talk|speak) again|unmute|okay,? you can|"
    r"come back(,)? luna|(i'?m|we'?re) (done|back)(,)? luna)\b", re.IGNORECASE)
_NAME_RE = re.compile(r"\bluna\b", re.IGNORECASE)
ACKS = ("Fine.", "Okay, okay.", "Rude. Fine.", "Going quiet.")


def enabled() -> bool:
    return os.getenv("VRCHAT_QUIET_MODE", "true").strip().lower() not in ("0", "false", "no", "off")


def quiet_seconds() -> float:
    try:
        return max(0.25, float(os.getenv("VRCHAT_QUIET_MIN", "") or 3.0)) * 60.0
    except ValueError:
        return 180.0


def is_hush(text: str) -> bool:
    """Someone is telling her to stop talking or that the conversation isn't hers."""
    text = text or ""
    return bool(_HUSH_RE.search(text)) and not _NOT_HUSH_RE.search(text)


def is_wake(text: str) -> bool:
    return bool(_WAKE_RE.search(text or ""))


class QuietMode:
    def __init__(self, rng=random.random):
        self.until = 0.0                  # quiet until this moment (0 = not quiet)
        self.rng = rng

    def quiet(self, now: float) -> bool:
        return now < self.until

    def gate(self, kind: str, text: str, now: float) -> str:
        """
        What the conductor does with the next thing she would say.
        kind: 'chat' (someone said `text`) or anything else (a line of her own).
          'ok'    carry on as normal
          'hush'  she was just told to be quiet: say ack(), nothing else
          'skip'  she is being quiet: drop it
        """
        if not enabled():
            return "ok"
        if kind != "chat":
            return "skip" if self.quiet(now) else "ok"
        if is_hush(text):
            was_quiet = self.quiet(now)
            self.until = now + quiet_seconds()
            return "skip" if was_quiet else "hush"   # told twice: she is already quiet, no second ack
        if not self.quiet(now):
            return "ok"
        if is_wake(text) or _NAME_RE.search(text or ""):
            self.until = 0.0
            return "ok"
        return "skip"

    def ack(self) -> str:
        return ACKS[int(self.rng() * len(ACKS)) % len(ACKS)]
