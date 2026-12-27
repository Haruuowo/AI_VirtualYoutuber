"""
Her lingering mood: how the last minute or two went, from her own sentences.

Every sentence she speaks has an emotion; her body used it for that sentence and forgot it. Here the
emotions add up to one of four moods that fades by itself:

    happy    happy and excited lines (a sad line lowers it)
    smug     smug and teasing lines: playful
    shy      soft lines, and headpats (touch.py)
    grumpy   annoyed lines: a pretend sulk

One sentence is not a mood, two or three in the same direction are. Happy and grumpy pull each other
down, and a new mood has to be clearly stronger than the one she is in, so she does not change her mind
at every line.

It only tilts dice her body throws anyway: which idle she changes to when a change is due, which fidget
she does (avatar_anims.py; her avatar file's "anims" > "moods" names what goes with which mood), and
whether a neutral line may bring a giggle or a pout (emotes.py, by its usual chance and gap). Idles and
fidgets never come earlier or more often because of it.

VRCHAT_MOOD=false            off: now() is always None and every choice is made as before
VRCHAT_MOOD_FADE_S=90        a mood has faded to half after this many seconds (never under 5)

Pure: the clock and where the console line goes (say) are passed in. Kept in memory only, and only her
own mood: nothing is saved and nothing about other people is in it. feel() is called from the voice
player's thread, hence the lock.
"""
from __future__ import annotations

import os
import threading
import time

from platforms.vrchat.flags import env_flag

MOODS = ("happy", "smug", "shy", "grumpy")
# a sentence's emotion -> the mood it feeds, and how much. Not listed (neutral, curious, surprised) = nothing
FEEDS = {
    "happy": ("happy", 1.0), "excited": ("happy", 1.0),
    "smug": ("smug", 1.0), "teasing": ("smug", 1.0),
    "soft": ("shy", 1.0),
    "annoyed": ("grumpy", 1.0),
    "sad": ("happy", -1.0),
}
OPPOSITE = {"happy": "grumpy", "grumpy": "happy"}
OPPOSITE_PULL = 0.6     # a happy line takes this much of itself off grumpy, and the other way round
OTHER_PULL = 0.25       # ... and this much off the moods that are no opposites: the newest one wins in the end
FELT = 1.2              # a level this high is a mood: more than one sentence (1.0), less than two
FULL = 3.0              # no higher than this, so a long happy evening fades as fast as three happy lines
LEAD = 0.5              # another mood takes over when it is this much stronger than the one she is in


def enabled() -> bool:
    return env_flag("VRCHAT_MOOD", True)


def fade_s() -> float:
    try:
        return max(5.0, float(os.getenv("VRCHAT_MOOD_FADE_S") or 90.0))
    except ValueError:
        return 90.0


class Mood:
    def __init__(self, clock=time.monotonic, say=None):
        self._clock = clock
        self._say = say                     # gets one line whenever her mood changes
        self._levels = dict.fromkeys(MOODS, 0.0)
        self._at = clock()
        self._mood: str | None = None
        self._lock = threading.Lock()

    def feel(self, emotion: str | None, weight: float = 1.0):
        """She says a sentence with this emotion."""
        mood, amount = FEEDS.get((emotion or "").lower(), (None, 0.0))
        if mood is not None:
            self.nudge(mood, amount * weight)

    def nudge(self, mood: str, amount: float):
        """Something that is not a sentence moves her mood (a headpat); a negative amount lowers it."""
        if mood not in MOODS or not enabled():
            return
        with self._lock:
            self._settle()                  # what has faded since is noticed before the new feeling counts
            for name, level in self._levels.items():
                if name == mood:
                    level += amount
                elif amount > 0:
                    level -= amount * (OPPOSITE_PULL if name == OPPOSITE.get(mood) else OTHER_PULL)
                self._levels[name] = min(FULL, max(0.0, level))
            self._settle()

    def now(self) -> str | None:
        """The mood that lingers, or None when she is calm."""
        if not enabled():
            return None
        with self._lock:
            self._settle()
            return self._mood

    def levels(self) -> dict[str, float]:
        with self._lock:
            self._fade()
            return dict(self._levels)

    def _fade(self):
        now = self._clock()
        keep = 0.5 ** (max(0.0, now - self._at) / fade_s())
        self._at = now
        for name in self._levels:
            self._levels[name] *= keep

    def _settle(self):
        self._fade()
        best = max(self._levels, key=self._levels.get)
        held = self._levels[self._mood] if self._mood is not None else 0.0
        if held >= FELT and self._levels[best] - held < LEAD:
            return
        mood = best if self._levels[best] >= FELT else None
        if mood != self._mood:
            self._mood = mood
            if self._say is not None:
                self._say(f"[mood] {mood}" if mood else "[mood] calm again")
