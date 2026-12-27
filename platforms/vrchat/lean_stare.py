"""
Her lean-in stare: now and then, when someone is right there and nothing else is going on, she bends
forward with her hands behind her back and looks up at them with a face from her avatar.

The pose is an animation INSIDE her avatar ("lean_stare", built for her own body by Unity's
LunaMadeClips.cs), so this only ever happens when the avatar she wears holds it, avatar animations
are on (VRCHAT_AVATAR_ANIMS) and VRChat reports the parameter. It is not a tag the brain can write:
her body decides. body_loop() asks swap() each time it is about to make a small idle gesture; when
swap() says "lean_stare", osc.perform() plays the animation and wears the face the avatar file names
for it (platforms/vrchat/avatars/<id>.json: "anims" > "actions" and "face" > "actions").

VRCHAT_LEAN_STARE=false        off: she never leans in on her own (console `anim lean_stare` still works)
VRCHAT_LEAN_STARE_GAP_S=90     at least this long between two leans
VRCHAT_LEAN_STARE_CHANCE=0.25  how often an idle gesture becomes a lean once the gap has passed (0..1)

Walking up to someone for it is stare_prank.py; a prank counts toward the gap here (note).

Pure: the clock and the dice are passed in (tests/test_vrchat_lean_stare.py).
"""
from __future__ import annotations

import os
import random
import time

from platforms.vrchat.flags import env_flag

ACTION = "lean_stare"
IDLE_GESTURES = ("cutesy_idle", "stare_smug")     # only these small standing gestures are swapped
SEEN_WITHIN_S = 4.0                               # someone was in front of her this recently


def enabled() -> bool:
    return env_flag("VRCHAT_LEAN_STARE", True)


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def gap_s() -> float:
    return max(5.0, _num("VRCHAT_LEAN_STARE_GAP_S", 90.0))


def chance() -> float:
    return min(1.0, max(0.0, _num("VRCHAT_LEAN_STARE_CHANCE", 0.25)))


def available(anims) -> bool:
    """Her avatar holds the animation and is able to play it right now."""
    return bool(anims is not None and anims.active and ACTION in anims.map.actions)


class LeanStare:
    def __init__(self, clock=time.monotonic, rng=random):
        self._clock = clock
        self._rng = rng
        self._last: float | None = None

    def recent(self) -> bool:
        return self._last is not None and self._clock() - self._last < gap_s()

    def note(self) -> None:
        """She leans in now, chosen elsewhere (body_pick.py, stare_prank.py): the gap starts now."""
        self._last = self._clock()

    def since_s(self) -> float:
        return float("inf") if self._last is None else self._clock() - self._last

    def swap(self, action: str, anims, seen_s: float) -> str:
        """The gesture she makes: `action`, or the lean in its place."""
        if action not in IDLE_GESTURES or seen_s > SEEN_WITHIN_S or not enabled() or not available(anims):
            return action
        if self.recent():
            return action
        if self._rng.random() >= chance():
            return action
        self.note()
        return ACTION


_default = LeanStare()


def note() -> None:
    _default.note()


def since_s() -> float:
    return _default.since_s()


def swap(action: str, anims, seen_s: float) -> str:
    return _default.swap(action, anims, seen_s)


def recent() -> bool:
    return _default.recent()
