r"""
Motion-capture clips replayed on Luna's VR body (head + two hands). A TRIAL, off by default.

Unity exports where a motion-capture character's head and two hands go during a clip (a wave, a standing
idle). This module replays those paths on top of the 60 Hz pose stream vr_tracker.py already produces, so
the result can be compared with her procedural movement (natural_motion.py):

  - while she does an action that has a clip ("wave" -> waving.json), that clip drives her head and hands
  - while she is calm, the idle clip (happy_idle.json) does
  - a clip fades in and out over BLEND_S seconds and is scaled to her eye height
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
BLEND_S = 0.35            # seconds to fade a clip in or out
MAX_HEAD_DEG = 20.0       # the clip may turn her head at most this far from where she is already looking
DEFAULT_ACTIONS = {"wave": "waving"}    # [action:x] -> clip key
DEFAULT_IDLE = "happy_idle"

# One exported frame: nine xyz triples (Unity space in the file, stream space once loaded).
FRAME_FLOATS = 27
EYE, HEAD_FWD, HEAD_UP, L_WRIST, L_FINGER, L_PALM, R_WRIST, R_FINGER, R_PALM = range(0, FRAME_FLOATS, 3)
_POSITIONS = (EYE, L_WRIST, R_WRIST)
_DIRECTIONS = (HEAD_FWD, HEAD_UP, L_FINGER, L_PALM, R_FINGER, R_PALM)

# The pose stream frame: head x y z qw qx qy qz | left hand 7 | right hand 7.
STREAM_FLOATS = 21
_HEAD, _LEFT, _RIGHT = 0, 7, 14

_IDENTITY = (1.0, 0.0, 0.0, 0.0)
_UP, _BACK = (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)


def enabled() -> bool:
    return env_flag("VRCHAT_UNITY_CLIPS", False)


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

    def __init__(self, name: str, fps, length, eye_height, frames):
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
        # Centre: her head stays over her feet however far the source character stood from its origin.
        mean_x = sum(r[EYE] for r in rows) / len(rows)
        mean_z = sum(r[EYE + 2] for r in rows) / len(rows)
        for r in rows:
            for p in _POSITIONS:
                r[p] -= mean_x
                r[p + 2] -= mean_z
        self._frames = [tuple(r) for r in rows]
        self.period = (len(rows) - 1) / self.fps    # seconds until it loops
        if not self.period > 0.0:
            raise ValueError("fps is too high for the number of frames")
        self.length = self.period if length is None else _number(length, "length")

    def sample(self, t: float) -> list[float]:
        """The 27 floats at clip time t: stream space, centred, unscaled, looping, blended between frames."""
        if not math.isfinite(t):
            t = 0.0
        u = (t % self.period) * self.fps
        i = max(0, min(int(u), len(self._frames) - 2))
        f = max(0.0, min(1.0, u - i))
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
    return Clip(data.get("name") or path.stem, data["fps"], data.get("length"), data["eye_height"], data["frames"])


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
class ClipPlayer:
    """Blends the wanted clip over the procedural pose. One instance per pose controller; it keeps which
    clip is in, how far it has faded, and when that clip started."""

    def __init__(self, clips: dict[str, Clip], idle: str = DEFAULT_IDLE, actions: dict[str, str] | None = None):
        self._clips = dict(clips or {})
        self._idle = idle
        self._actions = dict(DEFAULT_ACTIONS if actions is None else actions)
        self._current: str | None = None    # the clip that is faded in (or fading)
        self._origin = 0.0                  # stream time at which the current clip's time is 0
        self._w = 0.0                       # raw fade 0..1, before easing
        self._last_t: float | None = None

    @property
    def weight(self) -> float:
        """How much of the clip is in the pose right now, 0..1 (eased)."""
        w = self._w
        return w * w * (3.0 - 2.0 * w)

    @property
    def playing(self) -> str | None:
        """Key of the clip currently blended in; None while the pose is fully procedural."""
        return self._current if self._w > 0.0 else None

    def _wanted(self, t: float, action, action_started: float, action_until: float, calm: bool):
        """(clip key, stream time of its time 0); the second is None for 'counted from its fade-in'."""
        if isinstance(action, str) and t < action_until:
            key = self._actions.get(action)
            if key in self._clips:
                return key, action_started
        if calm and self._idle in self._clips:
            return self._idle, None
        return None, None

    def _advance(self, wanted: str | None, origin: float | None, t: float) -> None:
        dt = 0.0 if self._last_t is None else min(0.1, max(0.0, t - self._last_t))
        self._last_t = t
        step = dt / BLEND_S if BLEND_S > 0.0 else 1.0
        if wanted is not None and wanted == self._current:
            self._w = min(1.0, self._w + step)
            if origin is not None:
                self._origin = origin       # an action clip keeps time with its action
        else:
            self._w = max(0.0, self._w - step)
            if self._w <= 0.0:              # fully out: the next clip (or none) can come in
                self._current = wanted
                self._origin = t if origin is None else origin

    def apply(self, floats: list[float], t: float, *, action: str, action_started: float,
              action_until: float, calm: bool, eye_height: float) -> list[float]:
        """The 21-float frame with the wanted clip blended in. Returns a new list; equal to the input
        while no clip is in. Never raises on a loaded clip."""
        out = list(floats)
        if not math.isfinite(t):            # a broken clock: stand still in time
            t = self._last_t if self._last_t is not None else 0.0
        wanted, origin = self._wanted(t, action, action_started, action_until, calm)
        self._advance(wanted, origin, t)
        k = self.weight
        clip = self._clips.get(self._current) if self._current is not None else None
        if k <= 0.0 or clip is None or len(out) < STREAM_FLOATS:
            return out

        c = clip.sample(t - self._origin)
        s = eye_height / clip.eye_height if math.isfinite(eye_height) and eye_height > 0.0 else 1.0

        def move(base: int, src: int) -> None:
            for i in range(3):
                out[base + i] += (c[src + i] * s - out[base + i]) * k

        # Head: the clip's turn is added on top of where she is already looking, and kept small.
        move(_HEAD, EYE)
        q_in = _q_unit(out[_HEAD + 3:_HEAD + 7])
        q_clip = _limit_angle(_look_quat(c[HEAD_FWD:HEAD_FWD + 3], c[HEAD_UP:HEAD_UP + 3]), MAX_HEAD_DEG)
        out[_HEAD + 3:_HEAD + 7] = _slerp(q_in, _q_unit(quat_mul(q_in, q_clip)), k)

        # Hands: wrist path from the clip; rotation from finger direction + palm normal (palms face inward).
        tilt = _rot_x(hand_pitch_offset_deg())
        for base, wrist, finger, palm, palm_x in ((_LEFT, L_WRIST, L_FINGER, L_PALM, 1.0),
                                                  (_RIGHT, R_WRIST, R_FINGER, R_PALM, -1.0)):
            move(base, wrist)
            q_in = _q_unit(out[base + 3:base + 7])
            q_hand = _hand_quat(c[finger:finger + 3], c[palm:palm + 3], palm_x)
            target = q_in if q_hand is None else _q_unit(quat_mul(q_hand, tilt))
            out[base + 3:base + 7] = _slerp(q_in, target, k)

        if not all(math.isfinite(v) for v in out[:STREAM_FLOATS]):
            return list(floats)             # never hand a broken number to the driver
        return out
