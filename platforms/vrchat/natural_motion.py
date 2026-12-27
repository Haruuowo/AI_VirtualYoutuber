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
from collections.abc import Sequence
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
REACH_ACTIONS = ("point", "stick", "finger_gun", "boop", "high_five", "hug",
                 "rps_ready", "rps_rock", "rps_paper", "rps_scissors")          # hands aim at a person: never resized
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


# ── A living idle ────────────────────────────────────────────────────────────────────────────────
MAX_GLANCE_DEG = 14.0      # a glance away never turns her head (her camera) further than this
RESUME_QUIET_S = 2.5       # after talking, walking or a gesture she first just stands for this long
FIDGETS = ("touch_cheek", "fix_hair", "look_at_hand", "stretch", "neck_roll")
REST_POSES = ("sides", "hand_on_hip", "hands_front", "hands_behind")
HEAD_TURN_FIDGETS = ("look_at_hand", "stretch")   # these turn her head (her camera), like a glance does
TOUCH_MAX_S = 30.0         # a touch with no "let go" message is taken to have ended after this long
AWAY_TAIL_S = 0.8          # after a glance the gaze loop waits this long before trusting what it sees
_REST_WEIGHTS = {"sides": 0.40, "hand_on_hip": 0.25, "hands_front": 0.20, "hands_behind": 0.15}
_SHIFT_GAP, _REST_GAP, _GLANCE_GAP, _FIDGET_GAP = (5.0, 14.0), (20.0, 50.0), (6.0, 14.0), (25.0, 70.0)
_GLANCE_HOLD, _FIDGET_HOLD = (0.45, 1.3), (1.8, 3.2)

# Her hands hang at (-0.23, 1.19, -0.16) and (0.23, 1.19, -0.16) (authored coordinates: x right, y up,
# -z forward). Everything below is a delta from there. Channel indices:
_HX, _HY, _HZ, _HPITCH, _HYAW, _HROLL = 0, 1, 2, 3, 4, 5
_L, _R = 6, 12             # first channel of each hand: x y z pitch yaw roll


def _smooth(p: float) -> float:
    p = max(0.0, min(1.0, p))
    return p * p * (3.0 - 2.0 * p)


def _envelope(p: float) -> float:
    """0 -> 1 over the first quarter, held, 1 -> 0 over the last quarter."""
    return _smooth(p / 0.25) if p < 0.5 else _smooth((1.0 - p) / 0.25)


class IdleLife:
    """What she does when nothing is asked of her. `update` returns 18 deltas to add to the idle pose.

    Weight shifts and resting arm poses persist; glances and fidgets are short. Nothing new starts unless
    the caller says she is calm, and after any busy stretch (or a stalled clock) she stands still for
    RESUME_QUIET_S before the next glance or fidget, so events never queue up and burst out.

    Her posture outlives calm: while she listens or thinks she keeps her weight where it is and her arms
    where they rest (`lean` and `arms`); while she talks her arms are busy but the lean stays. A gesture
    or a walk owns her whole body: all zeros."""

    def __init__(self, rng: random.Random):
        self._rng = rng
        self._last_t: float | None = None
        self._calm = False
        self._next_shift = self._next_rest = self._next_glance = self._next_fidget = 0.0
        self._shift = (0.0, 0.0)                    # head x, z
        self.rest_pose = "sides"
        self._rest_side = 1.0
        self._glance: tuple[float, float, float] | None = None   # yaw, pitch, until
        self.fidget: str | None = None
        self._fidget_side, self._fidget_t0, self._fidget_len = 1.0, 0.0, 1.0
        self._bag: list[str] = []

    @property
    def glancing(self) -> bool:
        return self._glance is not None

    @property
    def looking_away(self) -> bool:
        """Her head is turned off the person on purpose: the gaze loop must not correct for it."""
        return self._glance is not None or self.fidget in HEAD_TURN_FIDGETS

    def update(self, t: float, calm: bool, lean: bool | None = None, arms: bool | None = None) -> list[float]:
        """calm: nothing else is going on. lean: she is standing in place. arms: her hands are free.
        `lean` and `arms` default to `calm` and are always true when she is calm."""
        lean, arms = calm or bool(lean), calm or bool(arms)
        rnd = self._rng.uniform
        if self._last_t is None:                    # her first moments: nothing yet
            self._next_shift, self._next_rest = t + rnd(*_SHIFT_GAP), t + rnd(*_REST_GAP)
            self._next_glance, self._next_fidget = t + rnd(*_GLANCE_GAP), t + rnd(*_FIDGET_GAP)
        stalled = self._last_t is not None and t - self._last_t > 1.0
        self._last_t = t
        if not calm:
            self._calm, self._glance, self.fidget = False, None, None
            return self._posture(lean, arms)
        if not self._calm or stalled:               # back from a busy stretch: stand still first
            self._calm, self._glance, self.fidget = True, None, None
            floor = t + RESUME_QUIET_S
            self._next_shift = max(self._next_shift, floor + rnd(0.0, 3.0))
            self._next_rest = max(self._next_rest, floor + rnd(0.0, 4.0))
            self._next_glance = max(self._next_glance, floor + rnd(0.0, 3.0))
            self._next_fidget = max(self._next_fidget, floor + rnd(4.0, 12.0))

        if t >= self._next_shift:
            side = -1.0 if self._shift[0] > 0 else 1.0 if self._shift[0] < 0 else self._rng.choice((-1.0, 1.0))
            if self._rng.random() < 0.2:
                side = -side                        # now and then she settles further onto the same leg
            self._shift = (side * rnd(0.018, 0.040), rnd(-0.012, 0.012))
            self._next_shift = t + rnd(*_SHIFT_GAP)
        if t >= self._next_rest:
            others = [p for p in REST_POSES if p != self.rest_pose]
            self.rest_pose = self._rng.choices(others, [_REST_WEIGHTS[p] for p in others])[0]
            self._rest_side = self._rng.choice((-1.0, 1.0))
            self._next_rest = t + rnd(*_REST_GAP)
        if self.fidget and t >= self._fidget_t0 + self._fidget_len:
            self.fidget = None
        if self._glance and t >= self._glance[2]:
            self._glance = None
        if t >= self._next_fidget and not self._glance and not self.fidget:
            if not self._bag:                       # every fidget once before any repeats
                self._bag = list(FIDGETS)
                self._rng.shuffle(self._bag)
            self.fidget = self._bag.pop()
            self._fidget_side = self._rng.choice((-1.0, 1.0))
            self._fidget_t0, self._fidget_len = t, rnd(*_FIDGET_HOLD)
            self._next_fidget = t + self._fidget_len + rnd(*_FIDGET_GAP)
            self._next_glance = max(self._next_glance, t + self._fidget_len + rnd(1.5, 4.0))
        if t >= self._next_glance and not self.fidget and not self._glance:
            yaw = self._rng.choice((-1.0, 1.0)) * rnd(7.0, MAX_GLANCE_DEG)
            hold = rnd(*_GLANCE_HOLD)
            self._glance = (yaw, rnd(-4.0, 5.0), t + hold)
            self._next_glance = t + hold + rnd(*_GLANCE_GAP)

        d = self._posture(True, True)
        if self._glance:
            d[_HYAW] += self._glance[0]
            d[_HPITCH] += self._glance[1]
        if self.fidget:
            self._add_fidget(d, (t - self._fidget_t0) / self._fidget_len)
        return d

    def _posture(self, lean: bool, arms: bool) -> list[float]:
        """The part that persists: her weight on one leg, and where her arms rest."""
        d = [0.0] * N_CHANNELS
        if lean:
            x, z = self._shift                      # head and hands drift toward the leg she stands on
            d[_HX], d[_HZ], d[_HROLL] = x, z, x * 55.0
            d[_L] += x * 0.6
            d[_R] += x * 0.6
        if arms:
            self._add_rest_pose(d)
        return d

    def _add_rest_pose(self, d: list[float]) -> None:
        side = self._rest_side
        if self.rest_pose == "hand_on_hip":         # one hand on her hip
            hand = _R if side > 0 else _L
            d[hand] += side * 0.01
            d[hand + 1] += -0.03
            d[hand + 2] += 0.10
            d[hand + 5] += -side * 15.0
        elif self.rest_pose == "hands_front":       # hands loosely together in front of her
            for hand, s in ((_L, -1.0), (_R, 1.0)):
                d[hand] += -s * 0.18
                d[hand + 1] += -0.09
                d[hand + 2] += -0.06
        elif self.rest_pose == "hands_behind":      # hands behind her back
            for hand, s in ((_L, -1.0), (_R, 1.0)):
                d[hand] += -s * 0.15
                d[hand + 1] += -0.07
                d[hand + 2] += 0.24

    def _add_fidget(self, d: list[float], p: float) -> None:
        """One small human habit, eased in and out. p = 0..1 through the fidget."""
        e, side = _envelope(p), self._fidget_side
        hand = _R if side > 0 else _L
        # The fidgeting hand leaves its rest pose first (its rest-pose delta fades out as the fidget fades in)
        if self.fidget != "neck_roll":
            for h in ((_L, _R) if self.fidget == "stretch" else (hand,)):
                for i in range(h, h + 6):
                    d[i] *= 1.0 - e
        if self.fidget == "touch_cheek":            # hand to her cheek, head leaning into it
            d[hand] += -side * 0.13 * e
            d[hand + 1] += 0.37 * e
            d[hand + 3] += 40.0 * e
            d[_HROLL] += side * 6.0 * e
        elif self.fidget == "fix_hair":             # hand up to the side of her head, a small stroke
            d[hand] += -side * 0.07 * e
            d[hand + 1] += (0.51 + 0.02 * math.sin(p * 2.0 * math.pi * 3.0)) * e
            d[hand + 2] += 0.10 * e
            d[hand + 3] += 70.0 * e
            d[_HROLL] += -side * 5.0 * e
        elif self.fidget == "look_at_hand":         # brings a hand up and looks down at it
            d[hand] += -side * 0.13 * e
            d[hand + 1] += 0.19 * e
            d[hand + 2] += -0.14 * e
            d[hand + 3] += -30.0 * e
            d[_HPITCH] += -12.0 * e
            d[_HYAW] += -side * 6.0 * e
        elif self.fidget == "stretch":              # both arms up and out, head back
            for h, s in ((_L, -1.0), (_R, 1.0)):
                d[h] += s * 0.07 * e
                d[h + 1] += 0.67 * e
                d[h + 2] += 0.06 * e
                d[h + 3] += 70.0 * e
            d[_HPITCH] += 8.0 * e
        elif self.fidget == "neck_roll":            # head tips to one side, then the other
            d[_HROLL] += -12.0 * side * math.sin(p * 2.0 * math.pi)


class ListenNods:
    """Small clusters of one to three nods at irregular gaps while someone talks to her (0..1)."""
    NOD_S = 0.42

    def __init__(self, rng: random.Random):
        self._rng = rng
        self._on = False
        self._next = 0.0
        self._nods: list[tuple[float, float]] = []      # (start, height)

    def value(self, t: float, listening: bool) -> float:
        if not listening:
            self._on, self._nods = False, []
            return 0.0
        if not self._on:
            self._on, self._nods = True, []
            self._next = t + self._rng.uniform(0.4, 1.2)
        if t >= self._next and (not self._nods or t >= self._nods[-1][0] + self.NOD_S):
            count = self._rng.choices((1, 2, 3), (0.45, 0.40, 0.15))[0]
            height = self._rng.uniform(0.6, 1.0)
            self._nods = [(t + i * self.NOD_S, height * (0.7 ** i)) for i in range(count)]
            self._next = t + count * self.NOD_S + self._rng.uniform(1.6, 4.5)
        for start, height in self._nods:
            if start <= t < start + self.NOD_S:
                return height * math.sin(math.pi * (t - start) / self.NOD_S) ** 2
        return 0.0


# ── Talking: a hand stroke on each stressed syllable ─────────────────────────────────────────────
BEAT_MIN_LEVEL = 0.55      # loudness (0..1) a syllable needs to count as stressed
BEAT_MIN_GAP_S = 0.70      # strokes are never closer together than this (measured on real speech:
                           # closer than this puts a stroke on nearly every word, like conducting)
BEAT_MIN_RISE = 0.18       # the loudness must have risen this much...
BEAT_RISE_WINDOW_S = 0.25  # ...within this long before the peak (a held loud vowel is one stroke)
MIN_SPEECH_S = 0.30        # anything shorter is over before a hand could move
STROKE_LEAD_S, STROKE_TAIL_S = 0.16, 0.32   # her hand starts before the syllable and relaxes after it
VOICE_FLOOR, VOICE_QUIET_S = 0.12, 0.4      # quieter than this for this long = a pause: hands go down
HAND_LAG_S = 0.14          # the hand springs trail a quick target by about this much; strokes are sent
                           # this early so the hand itself (not its target) peaks on the syllable


@dataclass(frozen=True)
class Beat:
    t: float               # seconds from the start of the audio
    strength: float        # 0..1


def plan_beats(env: Sequence[float], fps: float) -> list[Beat]:
    """Where her hands should land: the stressed syllables in one sentence's loudness curve."""
    n = len(env)
    if fps <= 0 or n < MIN_SPEECH_S * fps:
        return []
    window = max(1, int(round(BEAT_RISE_WINDOW_S * fps)))
    peaks: list[tuple[float, int]] = []
    for i in range(1, n):
        v = env[i]
        if v < BEAT_MIN_LEVEL or v <= env[i - 1] or (i + 1 < n and env[i + 1] > v):
            continue                                    # not loud, or not the top of a rise
        if v - min(env[max(0, i - window):i]) >= BEAT_MIN_RISE:
            peaks.append((v, i))
    beats: list[Beat] = []
    for v, i in sorted(peaks, key=lambda p: (-p[0], p[1])):     # the loudest words get their stroke first
        t = i / fps
        if all(abs(t - b.t) >= BEAT_MIN_GAP_S for b in beats):
            beats.append(Beat(t, min(1.0, v)))
    return sorted(beats, key=lambda b: b.t)


def stroke(beats: Sequence[Beat], t_rel: float) -> float:
    """How far into a stroke her hand is, t_rel seconds into the audio: 0 at rest, `strength` on the beat.
    Where two strokes overlap the larger one wins, so the level never jumps."""
    level = 0.0
    for b in beats:
        d = t_rel - b.t
        if -STROKE_LEAD_S < d <= 0.0:
            level = max(level, b.strength * _smooth(1.0 + d / STROKE_LEAD_S))
        elif 0.0 < d < STROKE_TAIL_S:
            level = max(level, b.strength * (1.0 - _smooth(d / STROKE_TAIL_S)))
    return level


def pick_lead(rng: random.Random) -> int:
    """Which hand does the talking this sentence: +1 right (most often), -1 left, 0 both."""
    return rng.choices((1, -1, 0), (0.55, 0.20, 0.25))[0]


def voiced_recently(env: Sequence[float], t_rel: float, fps: float) -> bool:
    """False in a pause (and before or after the audio): her hands go back down."""
    if not env or t_rel < 0.0:
        return False
    lo, hi = max(0, int((t_rel - VOICE_QUIET_S) * fps)), int(t_rel * fps)
    return any(v >= VOICE_FLOOR for v in env[lo:hi + 1])
