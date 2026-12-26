"""
Keeps her under Groq's speech-to-text limit, instead of running into it.

Why: on 26 Dec, with music in the room and VRChat's microphone open, the microphone sent Whisper 13
clips in the first minute of each of two sessions. Of the 62 answers Whisper gave, 16 were Kai's
own name and 22 a stock phrase ("Thank you."), written for noise. Groq refused six times, each
time after 9 to 12 answers from one model inside a minute (her VRChat ears draw on the same
allowance and are not in her notes). After a refusal she is on the backup recogniser (Google) for
30 s, which hears half of what Kai says. So noise spent the requests and his real lines paid.

The limit assumed: 10 requests a minute for each Whisper model on Groq's free plan (the table at
console.groq.com/docs/rate-limits, read 26 Dec, and the count above). She keeps one under it:
VRCHAT_STT_PER_MIN=9 by default. If Groq names a lower limit in a refusal, she goes one under that
for the rest of the session (learn()). The same table lists limits per day and per hour of audio;
no budget here can stretch those, only sending less can.

One budget for the microphone and her VRChat ears, over the last 60 seconds. Every clip has a grade
(grade()), and the weaker the grade the sooner it is told "not now":
  sure   his avatar's voice meter showed him talking, or he held the talk key     all 9
  fair   anything else with 0.4 s of sound or more; her VRChat ears               the first 7
  weak   shorter than that, or sent only for a second opinion (talk_gate.py)      the first 4
         (all 8 clips under a fifth of a second that Whisper answered in those sessions came back
         as "Kai." or "Thank you."; they are not refused outright, because a clipped "no" is that
         short too)
A clip told "not now" is not lost: it goes the way clips go while Groq is rate limited, to the
backup recogniser, under that path's stricter rules (speech_check.py). So a noisy room costs worse
hearing of the noise, not a 30 second spell of worse hearing of him. Said in the console at most
once a minute:  [ears] more sound than Groq's speech-to-text takes in a minute (9): ...

VRCHAT_STT_BUDGET=false   everything as before: every clip is sent until Groq refuses
VRCHAT_STT_PER_MIN=<n>    requests a minute she allows herself (0 = no budget either)

Pure logic: no audio and no API call in here.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

DEFAULT_PER_MIN = 9     # one under Groq's 10 a minute per Whisper model
WINDOW_S = 60.0
KEEP_FOR_HIM = 2        # requests a minute that only a "sure" clip may use
FAIR_S = 0.4            # an unvouched clip with less sound than this is "weak"
SAY_EVERY_S = 60.0


def enabled() -> bool:
    return env_flag("VRCHAT_STT_BUDGET")


def per_minute() -> int:
    try:
        return max(0, int(float(os.getenv("VRCHAT_STT_PER_MIN", "") or DEFAULT_PER_MIN)))
    except ValueError:
        return DEFAULT_PER_MIN


def grade(source: str, clip: Any, evidence: dict | None) -> str:
    """How much a clip deserves a Whisper request: "sure", "fair" or "weak" (see the module docstring)."""
    evidence = evidence or {}
    if evidence.get("meter_ok") or evidence.get("gate") == "talk key":
        return "sure"
    if evidence.get("gate") == "probe":
        return "weak"
    if source == "mic" and clip is not None and clip.sound_s < FAIR_S:
        return "weak"
    return "fair"


class Budget:
    """take(grade) before every request to Groq speech-to-text: False = not now."""

    def __init__(self, per_min: int | None = None, clock: Callable[[], float] = time.time,
                 out: Callable[[str], None] = print):
        self.per_min = per_minute() if per_min is None else per_min
        self.clock, self.out = clock, out
        self._sent: deque[float] = deque()
        self._said, self._held_back = float("-inf"), 0
        self._lock = threading.Lock()   # the microphone and her VRChat ears ask from their own threads

    def room(self, grade: str) -> int:
        """How many requests in a minute a clip of this grade may find already used."""
        if grade == "sure":
            return self.per_min
        if grade == "fair":
            return max(1, self.per_min - KEEP_FOR_HIM)
        return max(1, self.per_min // 2)

    def take(self, grade: str = "fair", now: float | None = None) -> bool:
        if self.per_min <= 0 or not enabled():
            return True
        now = self.clock() if now is None else now
        with self._lock:
            while self._sent and now - self._sent[0] >= WINDOW_S:
                self._sent.popleft()
            if len(self._sent) < self.room(grade):
                self._sent.append(now)
                return True
            self._held_back += 1
            say = now - self._said >= SAY_EVERY_S
        if say:
            self.out(f"[ears] more sound than Groq's speech-to-text takes in a minute ({self.per_min}): "
                     f"{self._held_back} of the weakest clips went to the backup recogniser instead, so your "
                     "own lines still get through (VRCHAT_STT_PER_MIN)")
            self._said, self._held_back = now, 0
        return False

    def learn(self, limit: int | None):
        """Groq named its limit per minute in a refusal: stay one under it."""
        if limit and limit - 1 < self.per_min:
            self.per_min = max(1, limit - 1)
