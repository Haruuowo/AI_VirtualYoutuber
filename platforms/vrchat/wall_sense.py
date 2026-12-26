"""
She feels walls: four rays on her avatar say how far the world is in front of her.

Her avatar carries VRChat raycasts against the world only (not players), built in Unity by
Assets/Editor/LunaSensorSetup.cs: F straight ahead, L and R 40 degrees to each side (3 m, chest
height) and D ahead-and-down to the floor 0.6 m in front of her (2 m). Each reports
<name>_Ratio: 0..1 of its length, 1 = nothing hit. They hang on the avatar's root, so they point
the way her body stands, not where her head looks. Which parameter is which ray, and how long,
is in our notes on the avatar, platforms/vrchat/avatars/<avatar id>.json, section "walls".

SENSING is on whenever the avatar she wears has the rays: a few `[walls] ...` console lines
(filed as detail), and nothing else changes.

STEERING is behind VRCHAT_WALLS=true (default OFF until it has been seen live). With it on:
  - her forward stick is cut at a wall closer than STOP_M and eased from SLOW_M (the same last
    check personal_space.py uses, chained after it), and at a drop: floor that was under the
    floor ray a moment ago and is gone now;
  - a forward step (walk_forward, curious_approach, wander_step) at a wall becomes a turn to
    the freer side (turn_size), a wander picks the open side, and backing off from something
    she is stuck against turns to the open side.

She must never freeze because of this module, so a ray is only obeyed when it makes sense:
  - no number, or a number outside 0..1: unknown;
  - a "wall" within NONSENSE_M (inside her own body: what a parameter that is never driven
    reads, 0): unknown;
  - a ray whose number does not change while she walks is lying: ignored for DISTRUST_S;
  - and whatever the rays say, she is held at most MAX_BLOCK_S in a row, then let through.
Unknown never stops or turns her.

VRCHAT_WALLS=false (or unset) -> she walks exactly as she did without this module.
Pure logic: time comes in through `now`. attach() / tick() / loop() at the bottom are the only
parts that touch her.
"""
from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from dataclasses import dataclass
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

log = logging.getLogger(__name__)

STOP_M = 0.5            # no step forward into a wall closer than this
SLOW_M = 1.0            # she eases off from here
NONSENSE_M = 0.08       # a "wall" this close is inside her own body: not obeyed
CLEAR = 0.999           # a ratio from here up: nothing hit
MAX_BLOCK_S = 8.0       # held this long in a row at most ...
FREE_S = 4.0            # ... then let through for this long
LIE_WALK_S = 1.5        # walking this long with a reading that does not move: the ray is lying
LIE_M = 0.03
LIE_SPEED = 0.3         # m/s: she is really moving
DISTRUST_S = 120.0
DROP_M = 0.6            # the floor ray this much longer than level ground: a drop (about 0.5 m down)
STEP_M = 0.25           # this much shorter: something low in front of her feet
FLOOR_TOL_M = 0.2       # "level ground" for the floor ray
FLOOR_FRESH_S = 3.0     # a drop is floor seen this recently that is gone now
TURN_DEG = 60.0         # the turn she makes instead of a step into a wall
SIDE_EDGE_M = 0.2       # the sides differ by less than this: neither is freer
NEWS_GAP_S = 3.0

NAMES = {"F": "front", "L": "front-left", "R": "front-right", "D": "floor"}


def steering() -> bool:
    return env_flag("VRCHAT_WALLS", False)


@dataclass(frozen=True)
class Ray:
    key: str            # F, L, R or D
    param: str
    max_m: float
    deg: float = 0.0    # off straight ahead, + to her right
    floor_m: float = 0.0   # the floor ray: its length to level ground


def rays_from(data) -> dict[str, Ray]:
    """The wall rays our notes on this avatar list (empty: it has none)."""
    sec = data.get("walls") if isinstance(data, dict) else None
    listed = sec.get("rays") if isinstance(sec, dict) else None
    rays: dict[str, Ray] = {}
    for key, row in (listed.items() if isinstance(listed, dict) else ()):
        try:
            ray = Ray(str(key), str(row["param"]), float(row["max_m"]), float(row.get("deg") or 0.0), float(row.get("floor_m") or 0.0))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if ray.key in NAMES and ray.param and ray.max_m > 0:
            rays[ray.key] = ray
    return rays


def params(data) -> list[str]:
    return [r.param for r in rays_from(data).values()]


class _Seen:
    __slots__ = ("ratio", "ref", "still_s", "distrust_until")

    def __init__(self):
        self.ratio: float | None = None
        self.ref: float | None = None     # the reading her walking is compared with
        self.still_s = 0.0
        self.distrust_until = 0.0


class WallSense:
    def __init__(self, read: Callable[[str], Any] | None = None, speed: Callable[[], float] | None = None, rng=random):
        self._read = read
        self._speed = speed
        self._rng = rng
        self.rays: dict[str, Ray] = {}
        self._seen: dict[str, _Seen] = {}
        self._now = 0.0
        self._pushed_at = -1e9          # when she last wanted to go forward
        self._block_since: float | None = None
        self._free_until = 0.0
        self._floor_at = -1e9           # when the floor ray last read level ground
        self._drop = False
        self._news: list[str] = []
        self._said = ""                 # what the console was last told about what is ahead
        self._said_at = -1e9
        self._hello = False

    def use(self, rays: dict[str, Ray] | None):
        """She wears this avatar now."""
        self.__init__(self._read, self._speed, self._rng)
        self.rays = dict(rays or {})
        self._seen = {k: _Seen() for k in self.rays}

    @property
    def has_sensors(self) -> bool:
        return bool(self.rays)

    # ── reading ────────────────────────────────────────────────────────────

    def update(self, now: float):
        dt = min(0.5, max(0.0, now - self._now)) if self._now else 0.0
        self._now = now
        try:
            walking = (self._speed is not None and now - self._pushed_at < 0.5 and float(self._speed() or 0.0) > LIE_SPEED)
        except (TypeError, ValueError):
            walking = False
        for key, ray in self.rays.items():
            seen = self._seen[key]
            try:
                value = self._read(ray.param) if self._read is not None else None
                ratio = None if value is None or isinstance(value, bool) else float(value)
            except (TypeError, ValueError):
                ratio = None
            seen.ratio = ratio if ratio is not None and math.isfinite(ratio) and 0.0 <= ratio <= 1.0001 else None
            if seen.ratio is None:
                seen.ref, seen.still_s = None, 0.0
                continue
            # a level ray that keeps reading the same wall while she walks is not looking at the world
            if seen.ref is None or abs(seen.ratio - seen.ref) * ray.max_m > LIE_M or seen.ratio >= CLEAR or key == "D":
                seen.ref, seen.still_s = seen.ratio, 0.0
            elif walking:
                seen.still_s += dt
                if seen.still_s >= LIE_WALK_S and now >= seen.distrust_until:
                    seen.distrust_until = now + DISTRUST_S
                    seen.still_s = 0.0
                    self._news.append(f"[walls] her {NAMES[key]} ray has read {seen.ratio * ray.max_m:.1f} m all the while she walked: "
                                      f"ignoring it for {DISTRUST_S / 60:.0f} minutes")
        self._floor(now)
        self._tell(now)

    def metres(self, key: str) -> float | None:
        """How far the world is along this ray (its full length when it hit nothing); None = unknown."""
        seen, ray = self._seen.get(key), self.rays.get(key)
        if seen is None or ray is None or seen.ratio is None or self._now < seen.distrust_until:
            return None
        if seen.ratio >= CLEAR:
            return ray.max_m
        d = seen.ratio * ray.max_m
        return d if d > NONSENSE_M else None

    def _floor(self, now: float):
        ray, d = self.rays.get("D"), self.metres("D")
        if ray is None or d is None or ray.floor_m <= 0:
            self._drop = False
        elif abs(d - ray.floor_m) <= FLOOR_TOL_M:
            self._floor_at, self._drop = now, False
        else:
            self._drop = d > ray.floor_m + DROP_M and (self._drop or now - self._floor_at <= FLOOR_FRESH_S)

    def drop(self) -> bool:
        return self._drop

    def step(self) -> bool:
        ray, d = self.rays.get("D"), self.metres("D")
        return ray is not None and d is not None and ray.floor_m > 0 and d < ray.floor_m - STEP_M

    def _fresh(self, now: float):
        self.update(now)            # four dictionary reads: cheap enough for every look

    def blocked(self, now: float) -> str:
        """"wall" / "drop" when a step forward would go into one, else "". Sensing only: no switch."""
        self._fresh(now)
        ahead = self.metres("F")
        if ahead is not None and ahead < STOP_M:
            return "wall"
        return "drop" if self._drop else ""

    def open_side(self) -> float:
        """+1 = more room to her right, -1 = to her left, 0 = no telling."""
        left, right = self.metres("L"), self.metres("R")
        if left is None and right is None:
            return 0.0
        if left is None or right is None:
            known, away = (right, -1.0) if left is None else (left, 1.0)
            return away if known < SLOW_M else 0.0
        if abs(left - right) < SIDE_EDGE_M:
            return 0.0
        return 1.0 if right > left else -1.0

    # ── steering (VRCHAT_WALLS) ────────────────────────────────────────────

    def _held(self, now: float) -> str:
        why = self.blocked(now) if steering() and self.rays else ""
        return "" if now < self._free_until else why

    def gate(self, forward: float, now: float, by_sight: bool = True) -> float:
        """The last check on her forward stick: the stick she may push."""
        if forward <= 0.0:
            self._block_since = None
            return forward
        self._pushed_at = now
        why = self._held(now)
        if not why:
            self._block_since = None
            ahead = self.metres("F") if steering() and now >= self._free_until else None
            if ahead is not None and ahead < SLOW_M:
                return forward * max(0.4, (ahead - STOP_M) / (SLOW_M - STOP_M))
            return forward
        if self._block_since is None:
            self._block_since = now
        if now - self._block_since >= MAX_BLOCK_S:
            self._block_since, self._free_until = None, now + FREE_S
            self._news.append(f"[walls] held at a {why} for {MAX_BLOCK_S:.0f} s while something kept sending her forward: "
                              f"let through for {FREE_S:.0f} s (she is never held for good)")
            return forward
        return 0.0

    def turn_instead(self, now: float) -> float:
        """Degrees to turn (+ = right) instead of a step forward into a wall or off an edge; 0 = step."""
        if not self._held(now):
            return 0.0
        return TURN_DEG * (self.open_side() or self._rng.choice((-1.0, 1.0)))

    def wander_side(self, now: float | None = None) -> float:
        """The side a wander or a way out should take: +1 right, -1 left, 0 = any (or steering is off)."""
        if not steering():
            return 0.0
        if now is not None:
            self.update(now)
        return self.open_side()

    # ── console ────────────────────────────────────────────────────────────

    def _tell(self, now: float):
        ahead = self.metres("F")
        if not self._hello and any(self.metres(k) is not None for k in self.rays):
            self._hello = True
            switch = ("steering ON (VRCHAT_WALLS=true): she stops and turns at walls" if steering()
                      else "steering is OFF: VRCHAT_WALLS=true lets them stop and turn her")
            self._news.append(f"[walls] her wall rays are reporting ({self._line()}); {switch}")
            return
        zone = "drop" if self._drop else "" if ahead is None or ahead >= SLOW_M else "at" if ahead < STOP_M else "near"
        if zone == self._said or now - self._said_at < NEWS_GAP_S:
            return
        was, self._said, self._said_at = self._said, zone, now
        if zone == "drop":
            self._news.append("[walls] the floor ends just in front of her (a drop)")
        elif zone:
            side = self.open_side()
            room = ", more room on her right" if side > 0 else ", more room on her left" if side < 0 else ""
            self._news.append(f"[walls] wall {ahead:.1f} m ahead ({self._line()}){room}")
        elif was in ("at", "drop"):
            self._news.append("[walls] clear ahead again")

    def _line(self) -> str:
        parts = []
        for key in self.rays:
            d = self.metres(key)
            parts.append(f"{NAMES[key]} " + ("?" if d is None else f"{d:.1f} m"))
        return ", ".join(parts)

    def news(self) -> list[str]:
        out, self._news = self._news, []
        return out


# ── her body ───────────────────────────────────────────────────────────────

def attach(luna) -> WallSense:
    """Wire the rays into her: readings from her avatar's parameters, the forward stick's last
    check (after the one already there), and the hooks osc.perform() asks."""
    walls = WallSense(read=luna.avatar.get, speed=getattr(luna.avatar, "speed", None))
    inner = luna.osc.forward_gate

    def gate(forward: float, now: float, by_sight: bool = True) -> float:
        return walls.gate(inner(forward, now, by_sight) if inner is not None else forward, now, by_sight)

    luna.osc.forward_gate = gate
    luna.osc.walls = luna.walls = walls
    return walls


def wear(luna, data) -> None:
    """She wears this avatar now: the rays our notes on it list (none: nothing is sensed)."""
    walls = getattr(luna, "walls", None)
    if walls is not None:
        walls.use(rays_from(data))


def unstick_side(luna, side: float) -> float:
    """Backing off from something she is stuck against: the open side when the rays know one."""
    walls = getattr(luna, "walls", None)
    return (walls.wander_side(time.time()) or side) if walls is not None else side


def tick(luna, now: float):
    walls = getattr(luna, "walls", None)
    if walls is None or not walls.has_sensors:
        return
    walls.update(now)
    for line in walls.news():
        print(line)


async def loop(luna, every_s: float = 0.2):
    while True:
        await asyncio.sleep(every_s)
        try:
            tick(luna, time.time())
        except Exception:
            log.debug("wall sense tick failed", exc_info=True)
