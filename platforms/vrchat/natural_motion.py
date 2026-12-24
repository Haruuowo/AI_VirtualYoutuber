"""
Natural, human-like movement for Luna's VR body (head + two hands).

The pose code in vr_tracker.py decides WHERE her head and hands should be. This module decides HOW they
get there and what she does when nothing is asked of her:

  - springs: gestures ease in, overshoot a little and settle; the head leads and one hand arrives first
  - a short wind-up before a big move, and a slightly different size and timing every time
  - a living idle: weight shifts, changes of resting arm pose, short glances away, small fidgets
  - while talking, hand strokes that land on stressed syllables and rest in between
  - listening nods in small irregular clusters

Pure logic: no sockets, no clock, no global random. Time and the random source are passed in, so
tests/test_vrchat_natural_motion.py runs it without VRChat.

Off: VRCHAT_NATURAL_MOTION=false gives the old one-speed poses exactly. VR mode only (Desktop mode has
no pose stream).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from platforms.vrchat.flags import env_flag

# The 18 pose channels, in the order of VirtualVRPoseController._smooth_state:
#   head x y z pitch yaw roll | left hand x y z pitch yaw roll | right hand x y z pitch yaw roll
N_CHANNELS = 18
L_POS, R_POS = (6, 7, 8), (12, 13, 14)
L_ALL, R_ALL = range(6, 12), range(12, 18)


def enabled() -> bool:
    return env_flag("VRCHAT_NATURAL_MOTION")


# ── Springs ──────────────────────────────────────────────────────────────────────────────────────
# (stiffness w in rad/s, damping ratio z) per channel. Under-damped hands overshoot ~5% and settle in
# about half a second; the head is a little calmer (it is also her camera). Hand z is stiff enough that
# her arm swing stays in step with her walk.
_HEAD_POS, _HEAD_ROT = (9.0, 0.85), (12.0, 0.80)
_HAND_XZ, _HAND_Y, _HAND_ROT = (12.0, 0.68), (13.0, 0.68), (11.0, 0.75)
_SPRINGS = (
    _HEAD_POS, _HEAD_POS, _HEAD_POS, _HEAD_ROT, _HEAD_ROT, _HEAD_ROT,
    _HAND_XZ, _HAND_Y, _HAND_XZ, _HAND_ROT, _HAND_ROT, _HAND_ROT,
    _HAND_XZ, _HAND_Y, _HAND_XZ, _HAND_ROT, _HAND_ROT, _HAND_ROT,
)
LAG_STIFFNESS = 0.86      # the hand that is not leading a gesture is this much slower
MAX_HAND_SPEED = 3.0      # m/s: a long reach takes longer instead of whipping across (a fast human gesture)
MAX_DT, SUB_STEP = 0.1, 1.0 / 120.0


class SpringBank:
    """Moves each pose channel toward its target like a damped spring (it keeps the velocities)."""

    def __init__(self):
        self._vel = [0.0] * N_CHANNELS
        self._lead = 0

    def reset(self) -> None:
        self._vel = [0.0] * N_CHANNELS

    def set_lead_hand(self, lead: int) -> None:
        """-1 = left hand leads, +1 = right hand leads, 0 = neither (both at full speed)."""
        self._lead = max(-1, min(1, int(lead)))

    def step(self, state: list[float], target: list[float], dt: float) -> None:
        """Advances `state` in place. A stalled frame loop (large dt) is clamped, so nothing flies off."""
        dt = max(0.0, min(MAX_DT, dt))
        steps = max(1, math.ceil(dt / SUB_STEP))
        h = dt / steps
        for i in range(N_CHANNELS):
            w, z = _SPRINGS[i]
            if (self._lead > 0 and i in L_ALL) or (self._lead < 0 and i in R_ALL):
                w *= LAG_STIFFNESS
            x, v, goal = state[i], self._vel[i], target[i]
            hand_pos = i in L_POS or i in R_POS
            for _ in range(steps):
                v += (w * w * (goal - x) - 2.0 * z * w * v) * h
                if hand_pos:
                    v = max(-MAX_HAND_SPEED, min(MAX_HAND_SPEED, v))
                x += v * h
            state[i], self._vel[i] = x, v


# ── A different performance each time ────────────────────────────────────────────────────────────
WINDUP_S = 0.14            # how long her hands hold back before a big move
WINDUP_BACK = 0.07         # ...and how far they go the other way (share of the move)
WINDUP_MIN_TRAVEL = 0.12   # metres; smaller moves just start
REACH_ACTIONS = ("point", "stick", "boop", "high_five", "hug")   # hands aim at a person: never resized
HEIGHT_ACTIONS = ("crouch", "sit_floor")                         # depth is exact: never resized


@dataclass(frozen=True)
class Variation:
    size: float                             # scale of the gesture, measured from her resting hands
    lead: int                               # -1 left hand leads, +1 right hand leads
    l_offset: tuple[float, float, float]    # metres added to the left hand's target
    r_offset: tuple[float, float, float]


NEUTRAL = Variation(1.0, 0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))


def draw_variation(rng: random.Random) -> Variation:
    def offset():
        return tuple(rng.uniform(-0.015, 0.015) for _ in range(3))
    return Variation(rng.uniform(0.92, 1.08), rng.choice((-1, 1)), offset(), offset())


def wind_up(start: list[float], goal: list[float], elapsed: float) -> list[float]:
    """The target for the first moments of a gesture: a hand that has far to go first moves a little
    the opposite way. Head and hand rotations go straight to the goal (so her head leads)."""
    out = list(goal)
    if elapsed >= WINDUP_S:
        return out
    for pos in (L_POS, R_POS):
        travel = math.sqrt(sum((goal[i] - start[i]) ** 2 for i in pos))
        if travel > WINDUP_MIN_TRAVEL:
            for i in pos:
                out[i] = start[i] + (goal[i] - start[i]) * -WINDUP_BACK
    return out
