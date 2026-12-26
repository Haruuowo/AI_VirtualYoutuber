r"""
Motion-capture clips replayed on Luna's VR body (head + two hands). A TRIAL, off by default.

Unity exports where a motion-capture character's head and two hands go during a clip (a wave, a standing
idle). This module replays those paths on top of the 60 Hz pose stream vr_tracker.py already produces, so
the result can be compared with her procedural movement (natural_motion.py):

  - while she does an action that has a clip ("wave" -> waving.json), that clip drives her head and hands.
    Which clip an action uses: DEFAULT_ACTIONS, or VRCHAT_CLIP_<ACTION>=<file name without .json> in .env
    (VRCHAT_CLIP_WAVE=vroid_wave; VRCHAT_CLIP_WAVE=none = her own code-made wave). An action whose clip
    file is not in the folder moves exactly as it does with clips off
  - while she is calm, the idle clip (happy_idle.json) does
  - every change (into a clip, from one clip to another, the same wave asked for again, back to her own
    pose) is one cross-fade of BLEND_S seconds that starts from wherever her head and hands are
  - a clip is scaled to her eye height, and the height its head rests at becomes HER standing height:
    recorded characters often stand a few centimetres low for a whole clip, which on her is bent knees
    for as long as it plays. The steady drop goes completely, what dips below the resting height stays
    as a small bounce (DIP_KEPT of its size: every centimetre of it is knee bend on her), and she never
    rises above standing. Only an action in KEEP_HEIGHT_ACTIONS (her squat) keeps the clip's own height
  - a clip may also carry the recorded ARM SHAPE per frame ("arms": which way each arm reaches from its
    own shoulder, how far it is extended as a share of its length, and how the hand wobbles on the
    forearm; written by scripts/vrma_to_motion_clip.py --arms). The player hands that on as `shape` and
    body_fit.py rebuilds the arm from her own shoulder with her own arm length, so a clip recorded on a
    long-armed character is not squeezed onto a short one. Without a measured avatar (or with
    VRCHAT_BODY_FIT=false) such a clip plays like any other
  - a clip may only turn her head MAX_HEAD_DEG away from where she is already looking: her gaze stays hers

Clips are JSON files in data/motion_clips/, exported by the Unity project D:\Unity\Projects\LunaMotionTrial
(menu Luna > Export motion paths). One file per clip; the file name without .json is the clip's key.

The hand-rotation mapping (controller forward = finger direction, palm facing inward) is a first guess
and needs a live look in VRChat. VRCHAT_CLIP_HAND_PITCH=<degrees> tilts both hands about their own x axis
to correct it without a code change.

Pure logic: no sockets, no clock. Time is passed in, so tests/test_vrchat_motion_clips.py runs it without
VRChat or Unity.

Switch: VRCHAT_UNITY_CLIPS, default OFF. Set VRCHAT_UNITY_CLIPS=true in .env to try it; remove that line to
turn it off again. VR mode only (Desktop mode has no pose stream).
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

from platforms.vrchat.flags import env_flag

CLIP_DIR = Path(__file__).resolve().parents[2] / "data" / "motion_clips"
BLEND_S = 0.45            # seconds to cross-fade into a clip, between clips, or back out
MAX_HEAD_DEG = 20.0       # the clip may turn her head at most this far from where she is already looking
SEAM_S = 0.4              # a clip that ends away from where it began is eased back over its last SEAM_S
DEFAULT_ACTIONS = {"wave": "waving", "squat_bounce": "vroid_squat", "finger_gun": "vroid_gun"}   # [action:x] -> clip key
DEFAULT_IDLE = "happy_idle"
DIP_KEPT = 0.5            # how much of a dip below a clip's resting head height is kept (0 = her head never dips)
KEEP_HEIGHT_ACTIONS = ("squat_bounce",)   # going down is the point of these: their clip keeps its own head height

# One exported frame: nine xyz triples (Unity space in the file, stream space once loaded).
FRAME_FLOATS = 27
EYE, HEAD_FWD, HEAD_UP, L_WRIST, L_FINGER, L_PALM, R_WRIST, R_FINGER, R_PALM = range(0, FRAME_FLOATS, 3)
_POSITIONS = (EYE, L_WRIST, R_WRIST)
_DIRECTIONS = (HEAD_FWD, HEAD_UP, L_FINGER, L_PALM, R_FINGER, R_PALM)

# One frame of the optional "arms" block, per hand (left, then right): the direction from the recorded
# shoulder to the wrist (x her right, y up, z FORWARD: body_fit.py's space, in the file and once loaded),
# the arm's extension (wrist distance over arm length), then where the fingers and the thumb point as
# (along the hand's average finger direction, toward its average thumb, out of its average palm).
ARM_FLOATS = 20
_ARM_HAND = 10

# The pose stream frame: head x y z qw qx qy qz | left hand 7 | right hand 7.
STREAM_FLOATS = 21
_HEAD, _LEFT, _RIGHT = 0, 7, 14

_IDENTITY = (1.0, 0.0, 0.0, 0.0)
_UP, _BACK = (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)


def enabled() -> bool:
    return env_flag("VRCHAT_UNITY_CLIPS", False)


def action_clips(env=None) -> dict[str, str]:
    """Which clip each action plays: DEFAULT_ACTIONS, each replaceable by VRCHAT_CLIP_<ACTION> (a clip
    file's name without .json; "none" or "off" = no clip for that action)."""
    env = os.environ if env is None else env
    out = {}
    for action, default in DEFAULT_ACTIONS.items():
        key = (env.get("VRCHAT_CLIP_" + action.upper()) or "").strip() or default
        if key.lower() not in ("none", "off"):
            out[action] = key
    return out


def hand_pitch_offset_deg() -> float:
    """VRCHAT_CLIP_HAND_PITCH: degrees added to both clip hands about their own x axis (0 on a bad value)."""
    try:
        value = float(os.getenv("VRCHAT_CLIP_HAND_PITCH", "0"))
    except ValueError:
        return 0.0
    return value if math.isfinite(value) else 0.0


# ── Vectors and quaternions (qw, qx, qy, qz), right-handed, -z forward ──────────────────────────
def _unit(v):
    """v at length 1, or None when it has no direction (zero length or not a number)."""
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if not n > 1e-9 or not math.isfinite(n):
        return None
    return (v[0] / n, v[1] / n, v[2] / n)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _perp(v, axis):
    """The part of v at right angles to the unit vector `axis`, at length 1; None when v is along it."""
    d = v[0] * axis[0] + v[1] * axis[1] + v[2] * axis[2]
    p = (v[0] - d * axis[0], v[1] - d * axis[1], v[2] - d * axis[2])
    n = math.sqrt(p[0] * p[0] + p[1] * p[1] + p[2] * p[2])
    if not n > 1e-6:
        return None
    return (p[0] / n, p[1] / n, p[2] / n)


def _q_unit(q):
    n = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
    if not n > 1e-9 or not math.isfinite(n):
        return _IDENTITY
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def quat_mul(a, b):
    """a ⊗ b: rotate by b first (in a's local frame), then by a."""
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    )


def _rot_x(deg: float):
    half = math.radians(deg) * 0.5
    return (math.cos(half), math.sin(half), 0.0, 0.0)


def _slerp(a, b, k: float):
    """From unit quaternion a to b along the shortest path; always returns a unit quaternion."""
    d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
    if d < 0.0:
        b, d = (-b[0], -b[1], -b[2], -b[3]), -d
    if d > 0.9995:      # nearly the same rotation: a straight blend is exact enough and never divides by ~0
        wa, wb = 1.0 - k, k
    else:
        theta = math.acos(min(1.0, d))
        s = math.sin(theta)
        wa, wb = math.sin((1.0 - k) * theta) / s, math.sin(k * theta) / s
    return _q_unit(tuple(wa * x + wb * y for x, y in zip(a, b)))


def _basis_quat(x, y, z):
    """The rotation that takes the axes +x, +y, +z to the orthonormal vectors x, y, z."""
    m00, m10, m20 = x
    m01, m11, m21 = y
    m02, m12, m22 = z
    trace = m00 + m11 + m22
    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        q = (0.25 * s, (m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s)
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(max(1e-12, 1.0 + m00 - m11 - m22)) * 2.0
        q = ((m21 - m12) / s, 0.25 * s, (m01 + m10) / s, (m02 + m20) / s)
    elif m11 > m22:
        s = math.sqrt(max(1e-12, 1.0 + m11 - m00 - m22)) * 2.0
        q = ((m02 - m20) / s, (m01 + m10) / s, 0.25 * s, (m12 + m21) / s)
    else:
        s = math.sqrt(max(1e-12, 1.0 + m22 - m00 - m11)) * 2.0
        q = ((m10 - m01) / s, (m02 + m20) / s, (m12 + m21) / s, 0.25 * s)
    return _q_unit(q)


def _look_quat(forward, up):
    """Head rotation from where -z should point and where +y should point. No direction = no rotation."""
    f = _unit(forward)
    if f is None:
        return _IDENTITY
    z = (-f[0], -f[1], -f[2])
    y = _perp(up, z) or _perp(_UP, z) or _perp(_BACK, z)
    return _basis_quat(_cross(y, z), y, z)


def _hand_quat(finger, palm, palm_x: float):
    """Controller rotation for a hand: -z along the fingers, the palm on +x (left, palm_x=1) or -x (right,
    palm_x=-1). None when the fingers have no direction (the caller keeps the hand's own rotation)."""
    f = _unit(finger)
    if f is None:
        return None
    z = (-f[0], -f[1], -f[2])
    x = _perp((palm[0] * palm_x, palm[1] * palm_x, palm[2] * palm_x), z)
    if x is None:       # no usable palm direction: finish the basis with world up
        y = _perp(_UP, z) or _perp(_BACK, z)
        x = _cross(y, z)
    else:
        y = _cross(z, x)
    return _basis_quat(x, y, z)


def _limit_angle(q, max_deg: float):
    """The same rotation axis, turned at most max_deg."""
    w, x, y, z = q
    if w < 0.0:
        w, x, y, z = -w, -x, -y, -z
    n = math.sqrt(x * x + y * y + z * z)
    limit = math.radians(max_deg)
    if n < 1e-12 or 2.0 * math.atan2(n, w) <= limit:
        return (w, x, y, z)
    k = math.sin(limit * 0.5) / n
    return (math.cos(limit * 0.5), x * k, y * k, z * k)


# ── Clips ────────────────────────────────────────────────────────────────────────────────────────
def _number(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{what} is not a number")
    return float(value)


class Clip:
    """One exported clip, held in stream space (x right, y up, -z forward) and centred over her feet.

    `frames` are the file's frames (Unity space, 27 floats each). Raises ValueError on bad data."""

    def __init__(self, name: str, fps, length, eye_height, frames, arms=None):
        self.name = str(name)
        self.fps = _number(fps, "fps")
        self.eye_height = _number(eye_height, "eye_height")     # the source character's, metres
        if self.fps <= 0.0:
            raise ValueError("fps must be above 0")
        if self.eye_height <= 0.0:
            raise ValueError("eye_height must be above 0")
        if not isinstance(frames, (list, tuple)) or len(frames) < 2:
            raise ValueError("needs at least 2 frames")
        rows = []
        for i, frame in enumerate(frames):
            if not isinstance(frame, (list, tuple)) or len(frame) != FRAME_FLOATS:
                raise ValueError(f"frame {i} is not {FRAME_FLOATS} numbers long")
            row = [_number(v, f"frame {i} value {k}") for k, v in enumerate(frame)]
            for k in range(2, FRAME_FLOATS, 3):     # Unity +z forward -> stream -z forward
                row[k] = -row[k]
            rows.append(row)
        arm_rows = None
        if arms is not None:
            if not isinstance(arms, (list, tuple)) or len(arms) != len(rows):
                raise ValueError("arms must have one row per frame")
            arm_rows = []
            for i, row in enumerate(arms):
                if not isinstance(row, (list, tuple)) or len(row) != ARM_FLOATS:
                    raise ValueError(f"arms row {i} is not {ARM_FLOATS} numbers long")
                arm_rows.append([_number(v, f"arms row {i} value {k}") for k, v in enumerate(row)])
        # Centre: her head stays over her feet however far the source character stood from its origin.
        mean_x = sum(r[EYE] for r in rows) / len(rows)
        mean_z = sum(r[EYE + 2] for r in rows) / len(rows)
        for r in rows:
            for p in _POSITIONS:
                r[p] -= mean_x
                r[p + 2] -= mean_z
        # Loop seam: a clip that does not end where it began would jump every time it repeats. The
        # difference is spread over its last SEAM_S, so the last frame lands exactly on the first.
        # (Not for a clip shorter than two seams: there would be nothing left of it.)
        gap = [a - b for a, b in zip(rows[0], rows[-1])]
        n = max(1, int(round(SEAM_S * self.fps)))
        arm_gap = [a - b for a, b in zip(arm_rows[0], arm_rows[-1])] if arm_rows is not None else []
        if max(abs(g) for g in gap + arm_gap) > 1e-9 and len(rows) - 1 >= 2 * n:
            for j in range(1, n + 1):
                k = _smooth(j / n)
                r = rows[len(rows) - 1 - n + j]
                for c in range(FRAME_FLOATS):
                    r[c] += gap[c] * k
                if arm_rows is not None:
                    a = arm_rows[len(rows) - 1 - n + j]
                    for c in range(ARM_FLOATS):
                        a[c] += arm_gap[c] * k
        self._frames = [tuple(r) for r in rows]
        self._arms = None if arm_rows is None else [tuple(a) for a in arm_rows]
        # Where its head rests: the middle of all its head heights. Playback puts that at her standing height.
        heights = sorted(r[EYE + 1] for r in rows)
        mid = len(heights) // 2
        self.rest_eye = heights[mid] if len(heights) % 2 else 0.5 * (heights[mid - 1] + heights[mid])
        self.period = (len(rows) - 1) / self.fps    # seconds until it loops
        if not self.period > 0.0:
            raise ValueError("fps is too high for the number of frames")
        self.length = self.period if length is None else _number(length, "length")

    @property
    def has_arms(self) -> bool:
        return self._arms is not None

    def _between(self, t: float):
        if not math.isfinite(t):
            t = 0.0
        u = (t % self.period) * self.fps
        i = max(0, min(int(u), len(self._frames) - 2))
        return i, max(0.0, min(1.0, u - i))

    def arms_at(self, t: float):
        """The recorded arm shape at clip time t, per hand (left, right): (direction from the shoulder,
        extension, finger direction, thumb direction); see ARM_FLOATS. None for a clip without it."""
        if self._arms is None:
            return None
        i, f = self._between(t)
        row = [x + (y - x) * f for x, y in zip(self._arms[i], self._arms[i + 1])]
        return tuple(_arm_hand(row[at:at + _ARM_HAND]) for at in (0, _ARM_HAND))

    def sample(self, t: float) -> list[float]:
        """The 27 floats at clip time t: stream space, centred, unscaled, looping, blended between frames."""
        i, f = self._between(t)
        a, b = self._frames[i], self._frames[i + 1]
        out = [x + (y - x) * f for x, y in zip(a, b)]
        for k in _DIRECTIONS:
            out[k:k + 3] = _unit(out[k:k + 3]) or (0.0, 0.0, 0.0)
        return out


def load_clip(path) -> Clip:
    """Reads one exported clip. Raises ValueError when the file is not a usable clip."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8-sig"))     # JSONDecodeError is a ValueError
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    missing = [key for key in ("fps", "eye_height", "frames") if key not in data]
    if missing:
        raise ValueError("missing " + ", ".join(missing))
    return Clip(data.get("name") or path.stem, data["fps"], data.get("length"), data["eye_height"], data["frames"],
                data.get("arms"))


def load_clips(folder=None) -> dict[str, Clip]:
    """Every clip in the folder (default data/motion_clips), keyed by file name without .json.
    No folder = no clips. A bad file is skipped with one line; this never raises."""
    clips: dict[str, Clip] = {}
    try:
        folder = CLIP_DIR if folder is None else Path(folder)
        files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    except (OSError, TypeError, ValueError):
        return clips
    for path in files:
        try:
            clips[path.stem] = load_clip(path)
        except Exception as e:      # one broken export must never stop her from starting
            line = f"[body] skipped motion clip {path.name}: {e}"
            try:
                print(line)
            except UnicodeEncodeError:
                print(line.encode("ascii", "backslashreplace").decode("ascii"))
    return clips


# ── Playback ─────────────────────────────────────────────────────────────────────────────────────
_HANDS = ((_LEFT, L_WRIST, L_FINGER, L_PALM, 1.0), (_RIGHT, R_WRIST, R_FINGER, R_PALM, -1.0))


def _smooth(u: float) -> float:
    return u * u * (3.0 - 2.0 * u)


def _arm_hand(v) -> tuple:
    """One hand of an arms row, with its directions made unit length."""
    return (_unit(v[0:3]) or (0.0, -1.0, 0.0), max(0.0, min(1.0, v[3])),
            _unit(v[4:7]) or (1.0, 0.0, 0.0), _unit(v[7:10]) or (0.0, 1.0, 0.0))


def _mix_arms(a, b, k: float) -> tuple:
    """From one arm shape to another, both hands."""
    return tuple(_arm_hand([x + (y - x) * k for x, y in zip((*p[0], p[1], *p[2], *p[3]), (*q[0], q[1], *q[2], *q[3]))])
                 for p, q in zip(a, b))


def _clip_pose(clip: Clip, frame, clip_t: float, eye_height: float, level: bool = True) -> list[float]:
    """Where the clip puts her head and hands at clip_t, as 21 stream floats. `frame` is the procedural
    frame: the clip's head turn is added on top of its gaze, and a hand the clip gives no direction keeps
    its rotation. `level`: the height the clip's head rests at is her standing height (see the top)."""
    c = clip.sample(clip_t)
    if level:
        # her whole upper body comes up by the same amount, so her hands stay where they are from her head
        lift = clip.eye_height - DIP_KEPT * max(0.0, clip.rest_eye - c[EYE + 1]) - c[EYE + 1]
        for p in _POSITIONS:
            c[p + 1] += lift
    s = eye_height / clip.eye_height if math.isfinite(eye_height) and eye_height > 0.0 else 1.0
    pose = [0.0] * STREAM_FLOATS

    # Head: the clip's turn is added on top of where she is already looking, and kept small.
    pose[_HEAD:_HEAD + 3] = [c[EYE + i] * s for i in range(3)]
    q_in = _q_unit(frame[_HEAD + 3:_HEAD + 7])
    q_clip = _limit_angle(_look_quat(c[HEAD_FWD:HEAD_FWD + 3], c[HEAD_UP:HEAD_UP + 3]), MAX_HEAD_DEG)
    pose[_HEAD + 3:_HEAD + 7] = _q_unit(quat_mul(q_in, q_clip))

    # Hands: wrist path from the clip; rotation from finger direction + palm normal (palms face inward).
    tilt = _rot_x(hand_pitch_offset_deg())
    for base, wrist, finger, palm, palm_x in _HANDS:
        pose[base:base + 3] = [c[wrist + i] * s for i in range(3)]
        q_hand = _hand_quat(c[finger:finger + 3], c[palm:palm + 3], palm_x)
        pose[base + 3:base + 7] = (_q_unit(frame[base + 3:base + 7]) if q_hand is None
                                   else _q_unit(quat_mul(q_hand, tilt)))
    return pose


def _blend(a, b, k: float) -> list[float]:
    """From stream frame a to b: positions in a straight line, rotations the short way round."""
    out = [x + (y - x) * k for x, y in zip(a, b)]
    for q in (_HEAD + 3, _LEFT + 3, _RIGHT + 3):
        out[q:q + 4] = _slerp(_q_unit(a[q:q + 4]), _q_unit(b[q:q + 4]), k)
    return out


class ClipPlayer:
    """Cross-fades her head and hands to the wanted clip, or back to the procedural pose. One instance
    per pose controller. Each frame has a target (the wanted clip's pose, or the incoming frame when
    nothing is wanted); whenever what is wanted changes, the frame she was last given is kept and she
    eases from it to the target over BLEND_S, so nothing ever jumps and nothing passes through a third
    pose on the way."""

    def __init__(self, clips: dict[str, Clip], idle: str = DEFAULT_IDLE, actions: dict[str, str] | None = None):
        self._clips = dict(clips or {})
        self._idle = idle
        self._actions = dict(DEFAULT_ACTIONS if actions is None else actions)
        self._keep_height = {key for act, key in self._actions.items() if act in KEEP_HEIGHT_ACTIONS}
        self.shape = None                   # (how much of it is in the pose, the arm shape per hand) or None
        self._shape_from = None             # `shape` when this cross-fade began
        self._want: str | None = None       # the clip she is heading to or sitting on
        self._request = (None, None)        # (clip, start of its action): a change of either is a new cross-fade
        self._origin = 0.0                  # stream time at which the wanted clip's time is 0
        self._from: list[float] | None = None   # the frame she was in when this cross-fade began
        self._u = 1.0                       # cross-fade progress 0..1, before easing; 1 = arrived
        self._w0 = 0.0                      # `weight` when this cross-fade began
        self._leaving: str | None = None    # the clip she is easing out of, on the way to her own pose
        self._last_out: list[float] | None = None
        self._last_t: float | None = None

    @property
    def weight(self) -> float:
        """How much clip is in the pose: 1 on a clip (and between two clips), 0 when the output is the
        incoming frame, the eased progress in between."""
        end = 1.0 if self._want is not None else 0.0
        if self._u >= 1.0:
            return end
        return self._w0 + (end - self._w0) * _smooth(self._u)

    @property
    def playing(self) -> str | None:
        """Key of the clip she is heading to or on (while easing back out: the one she is leaving);
        None once the output is exactly the incoming frame."""
        if self._want is not None:
            return self._want
        return self._leaving if self._u < 1.0 else None

    def _wanted(self, t: float, action, action_started: float, action_until: float, calm: bool):
        """(clip key, start of its action). The second is None when the clip's time counts from the
        moment it is asked for (the idle clip, or an action with no usable start time)."""
        if isinstance(action, str) and t < action_until:
            key = self._actions.get(action)
            if key in self._clips:
                return key, (action_started if math.isfinite(action_started) else None)
        if calm and self._idle in self._clips:
            return self._idle, None
        return None, None

    def apply(self, floats: list[float], t: float, *, action: str, action_started: float,
              action_until: float, calm: bool, eye_height: float) -> list[float]:
        """The 21-float frame with the wanted clip cross-faded in. Returns a new list; equal to the input
        while no clip is in. Never raises on a loaded clip."""
        out = list(floats)
        if len(out) < STREAM_FLOATS:
            return out
        if not math.isfinite(t):            # a broken clock: stand still in time
            t = self._last_t if self._last_t is not None else 0.0
        dt = 0.0 if self._last_t is None else min(0.1, max(0.0, t - self._last_t))
        self._last_t = t

        request = self._wanted(t, action, action_started, action_until, calm)
        if request != self._request:        # another clip, none, or the same action asked for again
            self._w0 = self.weight
            if self._want is not None:
                self._leaving = self._want
            self._request, self._want = request, request[0]
            self._origin = t if request[1] is None else request[1]
            self._from = self._last_out if self._last_out is not None else out[:STREAM_FLOATS]
            self._shape_from = self.shape
            self._u = 0.0
        if self._u < 1.0:
            self._u = min(1.0, self._u + dt / BLEND_S) if BLEND_S > 0.0 else 1.0
            if _smooth(self._u) >= 1.0:     # close enough that the blend would round to the target
                self._u = 1.0
        if self._u >= 1.0:
            self._from = None

        clip = self._clips.get(self._want) if self._want is not None else None
        if clip is not None:
            target = _clip_pose(clip, out, t - self._origin, eye_height, self._want not in self._keep_height)
        else:
            target = out[:STREAM_FLOATS]
        self._shape(clip.arms_at(t - self._origin) if clip is not None else None)
        if self._from is not None:
            k = _smooth(self._u)
            target = _blend(self._from, target, k) if k > 0.0 else list(self._from)
        if all(math.isfinite(v) for v in target):
            out[:STREAM_FLOATS] = target
            self._last_out = target
        else:
            self._last_out = None           # never hand a broken number to the driver, or blend from one
        return out

    def _shape(self, now) -> None:
        """Sets `shape` for this frame: the wanted clip's arm shape, cross-faded like the pose itself."""
        fading = self._from is not None
        k = _smooth(self._u) if fading else 1.0
        was = self._shape_from if fading else None
        if now is None:
            left = was[0] * (1.0 - k) if was is not None else 0.0
            self.shape = (left, was[1]) if left > 0.0 else None
        elif was is None:
            self.shape = (k, now) if k > 0.0 else None
        else:
            self.shape = (was[0] + (1.0 - was[0]) * k, _mix_arms(was[1], now, k))
