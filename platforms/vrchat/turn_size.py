"""
Her body turns are sized from how fast she really turns.

Every turn pulse used to be a guess in seconds ("0.4 s is a small turn"). A live recording of her
head sensors (data/logs/radar_2026-12-26_01-53-12.jsonl) shows VRChat turns her about 150 degrees a
second: that "small" turn was 60 degrees, a search for people (8 steps of 0.45 s) was one and a half
circles, and with someone standing 0.8 m in front of her she swung 60 to 90 degrees at a time (66
such swings in five minutes, median 66 degrees). That is what looked like jitter and spinning.

Now a turn is asked for in DEGREES and pulse() turns it into (stick, seconds):

- it covers SHARE of the angle, never all of it, so she does not swing past and come back;
- inside DEAD_DEG there is no turn at all (her neck and eyes cover that);
- every pulse uses the same stick (STICK), so one measured speed holds for all of them;
- the speed starts at DEG_S and follows what radar_face.py measures from her own pulses (learn);
- steady(): her camera's bearing must stay on one side for HOLD_S before her body follows it
  (close up it jumps between an arm at the left edge and a shoulder at the right). The same holds
  for the follow drive's turn stick once she stands in front of them (standing_turn).

VRCHAT_TURN_SIZE=false     -> off: every turn uses its old fixed seconds again.
VRCHAT_TURN_DEG_S=<number> -> her turn speed in degrees a second, fixed (nothing is learned).
Pure logic; the only state is the learned speed.
"""
from __future__ import annotations

import os

from platforms.vrchat.flags import env_flag

STICK = 0.5            # the turn stick of every sized pulse
DEG_S = 150.0          # degrees a second at that stick, until her own pulses say otherwise (live recording)
LO_DEG_S, HI_DEG_S = 40.0, 400.0
SHARE = 0.8            # a pulse covers this share of the angle asked for
DEAD_DEG = 12.0        # smaller than this: no body turn
MIN_S, MAX_S = 0.06, 1.2
HOLD_S = 0.6           # her camera's bearing must stay on one side this long before her body follows
LOOK_S = 0.3           # about how long until her camera looks again
MIN_STICK = 0.2        # a turn stick below this may not turn her at all
UNITS_DEG = 34.0       # the body code measures bearings in units of 34 degrees
STEP_DEG = 56.0        # asked for in one step of a look round for people: 45 really turned, 8 steps = one circle

_learned: float | None = None


def enabled() -> bool:
    return env_flag("VRCHAT_TURN_SIZE")


def deg_per_s() -> float:
    """How fast a turn pulse turns her."""
    try:
        fixed = float((os.getenv("VRCHAT_TURN_DEG_S") or "").strip() or 0.0)
    except ValueError:
        fixed = 0.0
    if fixed > 0.0:
        return max(LO_DEG_S, min(HI_DEG_S, fixed))
    return DEG_S if _learned is None else _learned


def learn(seen_deg_s: float) -> None:
    """radar_face.py measured one of her pulses: `seen_deg_s` degrees a second."""
    global _learned
    seen = max(LO_DEG_S, min(HI_DEG_S, float(seen_deg_s)))
    _learned = seen if _learned is None else 0.6 * _learned + 0.4 * seen


def forget() -> None:
    global _learned
    _learned = None


def seconds(angle_deg: float) -> float:
    """How long to turn for `angle_deg` (0.0 inside the dead zone)."""
    off = abs(angle_deg)
    if off <= DEAD_DEG:
        return 0.0
    return max(MIN_S, min(MAX_S, off * SHARE / deg_per_s()))


def pulse(angle_deg: float, old: tuple[float, float]) -> tuple[float, float]:
    """(speed, duration) for VRChatOSC.turn to turn her `angle_deg` (+ = right). `old`: what the
    caller used before, returned untouched when this is switched off. (0.0, 0.0) = no turn."""
    if not enabled():
        return old
    took = seconds(angle_deg)
    if took <= 0.0:
        return 0.0, 0.0
    return (STICK if angle_deg > 0 else -STICK), took


def standing_turn(owner, now: float, forward: float, turn: float, angle_deg: float) -> float:
    """The follow drive's turn stick. While she walks it steers her as before; once she stands in
    front of them it only turns her for a bearing that is outside the dead zone and steady (it used
    to chase every 4 degrees of a jumping box)."""
    if not enabled() or forward > 0.0:
        return turn
    if not steady(owner, now, angle_deg):
        return 0.0
    # ... and no faster than covers SHARE of the angle before her next look (LOOK_S away)
    cap = max(MIN_STICK, abs(angle_deg) * SHARE / (deg_per_s() / STICK * LOOK_S))
    return max(-cap, min(cap, turn))


def steady(owner, now: float, angle_deg: float) -> bool:
    """Has her camera had the person on this side, outside the dead zone, for HOLD_S? State is kept
    on `owner` (her body object). Always True when switched off."""
    if not enabled():
        return True
    side = 0 if abs(angle_deg) <= DEAD_DEG else (1 if angle_deg > 0 else -1)
    was, since = getattr(owner, "_turn_steady", (0, now))
    if side != was:
        since = now
    owner._turn_steady = (side, since)
    return side != 0 and now - since >= HOLD_S
