"""
Luna's fingers: a hand shape for each gesture, and a little life while she is idle.

Her arms are moved by the pose stream (vr_tracker.py), but that carries no fingers. Her avatar has
two synced Int parameters, one per hand, that pick a finger shape in VRChat's own numbering
(0 relaxed, 1 fist, 2 open, 3 point, 4 peace, 5 rock, 6 finger gun, 7 thumbs up). Which gesture
gets which shape on which hand is data: platforms/vrchat/avatars/<avatar id>.json, section
"hands". An avatar without that section gets no hand messages at all.

  start(action, hold_s)  the gesture begins: its shape goes on the hand(s) that make it
  tick()                 a few times a second: relaxes the hand when the gesture is over, and now
                         and then (every 20-45 s) opens one hand loosely for a few seconds so her
                         fingers are not frozen. Idle shapes are never a fist, rock or finger gun.
  "throws" in the same section: shapes for the rps_... body moves (rock-paper-scissors, rps.py), which are
                         no action tags
  relax()                she stopped talking / a held pose ended: both hands relaxed now

Only changes are sent. Everything is pure: the sender, the clock and the dice are passed in
(tests/test_vrchat_hands.py). osc.py owns the Hands object and sends through set_param.

VRCHAT_HANDS=false  turns all of this off (nothing is sent).
"""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

log = logging.getLogger("luna.hands")

IDLE_NEVER = frozenset(("fist", "rock", "gun"))   # not something a relaxed girl's hand does by itself


def enabled() -> bool:
    return env_flag("VRCHAT_HANDS")


def _span(value, default: tuple[float, float]) -> tuple[float, float]:
    try:
        lo, hi = float(value[0]), float(value[1])
    except (TypeError, ValueError, IndexError):
        return default
    return (min(lo, hi), max(lo, hi))


@dataclass
class HandMap:
    """One avatar's finger controls and which shape goes with which gesture."""
    left: str
    right: str
    shapes: dict[str, int] = field(default_factory=dict)                 # shape name -> number
    relaxed: int = 0
    actions: dict[str, tuple[int, int]] = field(default_factory=dict)    # action -> (left, right)
    throws: dict[str, tuple[int, int]] = field(default_factory=dict)     # the same for rps.py's body moves
    idle: tuple[int, ...] = ()                                           # shapes for idle moments
    idle_every_s: tuple[float, float] = (20.0, 45.0)
    idle_hold_s: tuple[float, float] = (2.0, 4.5)

    @classmethod
    def from_data(cls, data: dict | None) -> "HandMap | None":
        """The "hands" section of an avatar file, or None when there is nothing usable in it."""
        sec = (data or {}).get("hands")
        if not isinstance(sec, dict) or not sec.get("left") or not sec.get("right"):
            return None
        try:
            shapes = {str(k): int(v) for k, v in (sec.get("shapes") or {}).items()}
        except (TypeError, ValueError) as e:
            log.warning("Avatar hands section unusable (%s)", e)
            return None
        hmap = cls(left=str(sec["left"]), right=str(sec["right"]), shapes=shapes,
                   relaxed=shapes.get("relaxed", 0))
        for part, into in (("actions", hmap.actions), ("throws", hmap.throws)):
            for action, sides in (sec.get(part) or {}).items():
                if str(action).startswith("_") or not isinstance(sides, dict):
                    continue
                pair = tuple(shapes.get(str(sides.get(side, "relaxed"))) for side in ("left", "right"))
                if None in pair:
                    log.warning("Avatar file gives '%s' a hand shape that is not in its list; skipped", action)
                    continue
                into[str(action).lower()] = pair
        idle = sec.get("idle") or {}
        hmap.idle = tuple(shapes[s] for s in idle.get("shapes") or ()
                          if s in shapes and s not in IDLE_NEVER and shapes[s] != hmap.relaxed)
        hmap.idle_every_s = _span(idle.get("every_s"), hmap.idle_every_s)
        hmap.idle_hold_s = _span(idle.get("hold_s"), hmap.idle_hold_s)
        return hmap

    def params(self) -> list[str]:
        return [self.left, self.right]


class Hands:
    """Keeps both hands' shapes. send(name, value) does the talking."""

    def __init__(self, send: Callable[[str, Any], None], rng=None, clock: Callable[[], float] = time.monotonic):
        self._send = send
        self._rng = rng if rng is not None else random.Random()
        self._clock = clock
        self.map: HandMap | None = None
        self._now: list[int | None] = [None, None]   # (left, right) as last sent
        self._until: float | None = None             # when the current gesture / idle moment ends
        self._next_idle = 0.0

    def use(self, hand_map: HandMap | None):
        """Switch to an avatar's hand map (None = an avatar without finger controls)."""
        self.map = hand_map
        self._now = [None, None]
        self._until = None
        if hand_map is not None and enabled():
            self._put(hand_map.relaxed, hand_map.relaxed)   # a shape left on by a crashed brain
            self._plan_idle(self._clock())

    def start(self, action: str | None, hold_s: float = 2.6) -> bool:
        """A gesture begins. One without a hand shape relaxes her hands (False)."""
        hmap = self.map
        if hmap is None or not enabled():
            return False
        now = self._clock()
        act = (action or "").lower()
        pair = hmap.actions.get(act) or hmap.throws.get(act)
        if pair is None:
            if self._until is not None:    # a shape from the gesture (or idle moment) before this one
                self._rest(now)
            return False
        self._put(*pair)
        self._until = now + max(0.1, float(hold_s))
        return True

    def relax(self):
        """Both hands relaxed now (the gesture or her reply is over)."""
        if self.map is not None and enabled():
            self._rest(self._clock())

    def tick(self, calm: bool = True):
        """Call a few times a second. calm = she is not talking or gesturing: idle life may play."""
        hmap = self.map
        if hmap is None or not enabled():
            return
        now = self._clock()
        if self._until is not None:
            if now >= self._until:
                self._rest(now)
            return
        if not calm or not hmap.idle:
            return
        if now >= self._next_idle:
            shape = self._rng.choice(hmap.idle)
            if self._rng.random() < 0.5:
                self._put(shape, hmap.relaxed)
            else:
                self._put(hmap.relaxed, shape)
            self._until = now + self._rng.uniform(*hmap.idle_hold_s)

    # ── internals ──────────────────────────────────────────────────────────

    def _rest(self, now: float):
        self._put(self.map.relaxed, self.map.relaxed)
        self._until = None
        self._plan_idle(now)

    def _plan_idle(self, now: float):
        self._next_idle = now + self._rng.uniform(*self.map.idle_every_s)

    def _put(self, left: int, right: int):
        """Sends only the hand whose shape changes."""
        for i, (name, value) in enumerate(((self.map.left, left), (self.map.right, right))):
            if self._now[i] != value:
                self._now[i] = value
                self._send(name, int(value))
