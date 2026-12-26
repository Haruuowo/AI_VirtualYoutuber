"""
Body fit: her arm poses adapted to the body of the avatar she is wearing.

Her poses (vr_tracker.py) are three tracked points written by hand for her old avatar: head and two
controllers, positions and rotations. VRChat's own IK fills in the elbows from those, so what a pose looks
like depends on the avatar, and on what VRChat does with a controller:

  - it measures an avatar by its ARM SPAN, so everything she streams around her head is shrunk by about
    avatar wrist-to-wrist / player wrist-to-wrist (0.60 for the short "Yumeka"), not by eye height (0.76);
  - her WRIST is not where the controller is: it sits about 22 cm behind it along the controller's own
    axis, and her fingers point about 65 degrees below that axis (as if she held a wand);
  - it pushes the ELBOW away from where the fingers and the thumb point.

Written for another body and without those three facts, her resting pose on Yumeka pulled both elbows up
behind her shoulder blades with the hands on the back of her hips. For an avatar that has been measured,
this module therefore rewrites both hand targets (never the head, never the sticks) as the last step before
the pose is streamed. Each hand is worked out from HER shoulder in HER metres:

  1. Where the wrist should be: the written hand position, scaled around her head.
  2. Resting arms hang. Near the written resting pose the wrist is moved to a natural hang on her
     skeleton: a little away from her side, a little forward, the elbow softly bent. The further a
     gesture takes the hand from the resting pose, the less of this is applied (none beyond REST_RADIUS),
     so gestures keep their shape and blend in and out of the hang without a jump.
  3. Never inside her. The wrist is kept `clearance` outside her torso with its clothes (the measured
     slices, taken as an ellipse per height). A hand held low behind her shoulder is lowered until the
     arm is nearly straight (it could only fold the elbow out behind her back). A hand raised to her
     head is moved out to the side by as much as her head is wider than the one the poses were written
     around, so a wave is beside a big head and not in front of the face.
  4. A hand that belongs to the arm: it continues the forearm of a natural arm (elbow down, out and back;
     out when the hand is up) with the thumb on the inside of the elbow, so palms face her thighs when
     her arms hang and face forward when a hand is up. The written hand rotations are not used: they were
     made for an avatar without fingers.
  5. The controller is then put where VRChat will find that wrist and that hand.

A motion clip that carries the recorded ARM SHAPE (motion_clips.py, the "arms" block) skips steps 1 and 2
for as much of that clip as is in the pose: the wrist is put along the recorded arm's direction from HER
shoulder at the recorded share of HER arm's length, so an arm that was half bent beside the recorded head
is half bent beside hers, whatever the two bodies' proportions. The clip's hand position is then not
used, so nothing is scaled twice. Her wrist is kept beside her face (her measured head width plus
`clearance`) and out of her torso as in step 3, and the recorded wobble of the hand on the forearm is
added to the hand of step 4, at most WAGGLE_MAX_DEG, so a wave still waggles. Code-made poses and clips
without the block never take this path.

What VRChat does with her controllers was measured from screenshots, so it is only roughly known. The
numbers are data in the fit file and can be corrected after a look in VRChat without touching code:
    tracking_scale   her metres per streamed metre (0 = work it out from her arm span)
    hand_pitch_deg   how far her fingers point below the controller's forward axis
    wrist_back       metres (in the tracking space) her wrist sits behind the controller

An avatar's file comes from the Unity bench reports:
    python scripts/avatar_fit_from_unity.py <report.json> <avatar_id> [--torso <torso.json>]
which writes data/avatar_fit/<avatar_id>.json (git-ignored: it names the owner's own avatar). Luna loads
the file for the avatar VRChat says she is wearing; an avatar without a file gets her poses unchanged.
The poses can be looked at on the real model without VRChat: scripts/pose_bench.py.

VRCHAT_BODY_FIT=false   turn this off (her poses go out exactly as written)
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Callable, Sequence

from platforms.vrchat.flags import env_flag

FIT_DIR = Path(__file__).resolve().parents[2] / "data" / "avatar_fit"
_AVATAR_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_HANDS = ((7, -1.0), (14, 1.0))     # where each hand's x, y, z start in the pose, and which side it is on

# Her written resting hand, from her eyes, in streamed metres: sideways, up, forward (vr_tracker.py holds
# her hands at (+-0.23, 1.19, -0.16) under eyes at 1.68).
REST_HAND = (0.23, -0.49, 0.16)
REF_HEAD_HALF = 0.07                # half the width of the face the poses were written around, streamed metres
REST_RADIUS = 0.27                  # streamed metres from the resting pose within which the hang is blended in
# VRChat sizes her tracking by arm span: avatar wrist-to-wrist / (2 x ARM_SPAN_SHARE x the player height
# setting). VRChat's own "arm ratio" setting says 0.4537; 0.414 is what her screenshots show.
ARM_SPAN_SHARE = 0.414
EYE_SHARE_OF_HEIGHT = 0.936         # vr_tracker.py streams her eyes at this share of the player height


@dataclass(frozen=True)
class Fit:
    """One body, in its own metres. The shoulder is the upper-arm joint, measured from the eyes."""
    eye_height: float
    arm_length: float              # shoulder to wrist
    shoulder_half_width: float     # sideways from the middle
    shoulder_drop: float           # below the eyes
    shoulder_back: float           # behind the eyes
    name: str = ""
    upper_arm: float = 0.0         # shoulder to elbow (0 = 48% of the arm)
    eye_forward: float = 0.0       # the eyes in front of the avatar's root
    head_half_width: float = 0.0   # half the width of her face, without hair (0 = not measured: hands at her head stay)
    torso: tuple = ()              # ((height, front, back, half width), ...) from the root, low to high, with clothes
    clearance: float = 0.045       # the wrist stays this far outside the torso
    hang_out_deg: float = 13.0     # resting arm: away from her side,
    hang_forward_deg: float = 8.0  # forward of straight down,
    hang_reach: float = 0.97       # and this share of the arm's length (0.97 = an elbow bent about 30 degrees)
    tracking_scale: float = 0.0    # her metres per streamed metre (0 = from her arm span)
    hand_pitch_deg: float = 65.0   # her fingers point this far below the controller's forward axis
    wrist_back: float = 0.22       # her wrist behind the controller along that axis, metres in the tracking space


_LIMITS = {"eye_height": (0.2, 5.0), "arm_length": (0.05, 3.0), "shoulder_half_width": (0.01, 1.5),
           "shoulder_drop": (-0.5, 2.0), "shoulder_back": (-1.0, 1.0)}
_OPTIONAL = {"upper_arm": (0.0, 2.0), "eye_forward": (-1.0, 1.0), "head_half_width": (0.0, 2.0), "clearance": (0.0, 0.3),
             "hang_out_deg": (0.0, 60.0), "hang_forward_deg": (-30.0, 45.0), "hang_reach": (0.5, 1.2),
             "tracking_scale": (0.0, 10.0), "hand_pitch_deg": (-90.0, 90.0), "wrist_back": (-0.5, 0.5)}
_DEFAULTS = {f.name: f.default for f in fields(Fit) if f.name in _OPTIONAL}


def enabled() -> bool:
    return env_flag("VRCHAT_BODY_FIT", True)


def _number(value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    value = float(value)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError("out of range")
    return value


def _torso(rows: Any) -> tuple:
    """Slices of her torso as ((height, front, back, half width), ...), low to high."""
    if rows is None:
        return ()
    if not isinstance(rows, (list, tuple)) or len(rows) > 200:
        raise ValueError("not torso slices")
    out = []
    for row in rows:
        if isinstance(row, dict):
            row = (row.get("y"), row.get("front"), row.get("back"), row.get("half_width"))
        if not isinstance(row, (list, tuple)) or len(row) != 4:
            raise ValueError("not a torso slice")
        y, front, back, half = (_number(v, -5.0, 5.0) for v in row)
        if front <= back or half <= 0.0:
            raise ValueError("a torso slice with no size")
        out.append((y, front, back, half))
    return tuple(sorted(out))


def _make(data: Any) -> Fit:
    if not isinstance(data, dict):
        raise ValueError("not a body")
    values = {k: _number(data.get(k), lo, hi) for k, (lo, hi) in _LIMITS.items()}
    for k, (lo, hi) in _OPTIONAL.items():
        values[k] = _number(data[k], lo, hi) if data.get(k) is not None else _DEFAULTS[k]
    if values["upper_arm"] >= values["arm_length"]:
        raise ValueError("an upper arm longer than the arm")
    return Fit(name=str(data.get("name") or ""), torso=_torso(data.get("torso")), **values)


_BY_HAND = ("tracking_scale", "hand_pitch_deg", "wrist_back", "clearance", "hang_forward_deg", "hang_reach")


def hand_corrections(avatar_id: Any, root: Path | None = None) -> dict:
    """The numbers in this avatar's existing file that somebody corrected by hand (they differ from the
    defaults), so that measuring the avatar again does not throw them away."""
    old = load(avatar_id, root)
    return {} if old is None else {k: getattr(old, k) for k in _BY_HAND if getattr(old, k) != _DEFAULTS[k]}


def from_unity_report(report: Any, torso: Any = None, keep: dict | None = None, head_half_width: float = 0.0) -> Fit:
    """The measurements the Unity bench (LunaAvatarSetup.cs) wrote for one avatar, with the torso slices of
    its second report if there are any, the head width the pose bench measured, and `keep`
    (hand_corrections) on top. ValueError if the measurements are missing."""
    try:
        eye = report["view_position"]
        bones = report["bones"]
        shoulder = bones["LeftUpperArm"]
        data = {"name": report.get("name") or "", "eye_height": eye[1], "arm_length": report["arm_length"],
                "shoulder_half_width": abs(shoulder[0] - eye[0]),
                "shoulder_drop": eye[1] - shoulder[1], "shoulder_back": eye[2] - shoulder[2],
                "eye_forward": eye[2], "head_half_width": head_half_width}
        elbow = bones.get("LeftLowerArm")
        if elbow is not None:
            data["upper_arm"] = round(math.dist(shoulder, elbow), 4)
        if torso is not None:
            data["torso"] = torso["slices"] if isinstance(torso, dict) else torso
        data.update({k: v for k, v in (keep or {}).items() if k in _BY_HAND})
        fit = _make(data)
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise ValueError(f"the report has no usable measurements ({type(e).__name__})") from None
    return _with_hang(fit)


def _with_hang(fit: Fit) -> Fit:
    """How far from her side her arm has to hang for the wrist to clear her hips and what she wears there."""
    if not fit.torso:
        return fit
    reach = fit.arm_length * fit.hang_reach
    wrist_height = fit.eye_height - fit.shoulder_drop - reach
    half = _slice_at(fit.torso, wrist_height)[3]
    out = math.degrees(math.asin(max(-1.0, min(1.0, (half + fit.clearance - fit.shoulder_half_width) / reach))))
    return Fit(**{**asdict(fit), "torso": fit.torso, "hang_out_deg": round(max(8.0, min(30.0, out)), 1)})


def save(fit: Fit, avatar_id: str, root: Path | None = None) -> Path:
    if not _AVATAR_ID.match(avatar_id or ""):
        raise ValueError("not an avatar id")
    root = Path(root) if root is not None else FIT_DIR
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{avatar_id}.json"
    path.write_text(json.dumps(asdict(fit), indent=2) + "\n", encoding="utf-8")
    return path


def load(avatar_id: Any, root: Path | None = None) -> Fit | None:
    """The fit measured for this avatar, or None (no file, or a file that is not a body). Never raises."""
    try:
        if not isinstance(avatar_id, str) or not _AVATAR_ID.match(avatar_id):
            return None
        path = (Path(root) if root is not None else FIT_DIR) / f"{avatar_id}.json"
        if not path.is_file():
            return None
        return _make(json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, TypeError):
        return None


# ── the geometry ─────────────────────────────────────────────────────────────────────────────────
# "Her metres": x to her right, y up, z FORWARD. The stream has -z forward; only fit_hands knows that.
def tracking_scale(fit: Fit, stream_eye: float) -> float:
    """Her metres per streamed metre: what VRChat multiplies her tracked points by, around her head."""
    if fit.tracking_scale > 0.0:
        return fit.tracking_scale
    player_height = stream_eye / EYE_SHARE_OF_HEIGHT
    return (fit.shoulder_half_width + fit.arm_length) / (ARM_SPAN_SHARE * player_height)


def hang(fit: Fit, side: float) -> tuple[float, float, float]:
    """Her resting wrist, from her shoulder."""
    reach = fit.arm_length * fit.hang_reach
    out, fwd = math.radians(fit.hang_out_deg), math.radians(fit.hang_forward_deg)
    return (side * reach * math.sin(out), -reach * math.cos(out) * math.cos(fwd), reach * math.cos(out) * math.sin(fwd))


def _slice_at(torso: tuple, y: float) -> tuple:
    if y <= torso[0][0]:
        return torso[0]
    for low, high in zip(torso, torso[1:]):
        if y <= high[0]:
            t = (y - low[0]) / max(1e-9, high[0] - low[0])
            return tuple(a + (b - a) * t for a, b in zip(low, high))
    return torso[-1]


_TORSO_FADE = 0.06      # the torso's edge is this soft above its top slice and below its bottom one


def clear_of_torso(fit: Fit, point: Sequence[float], side: float) -> tuple[float, float, float]:
    """`point` (from her eyes) moved straight out from the middle of her torso until it is `clearance`
    outside it. Points already outside, or above and below the measured part, come back unchanged."""
    x, y, z = point
    if not fit.torso:
        return (x, y, z)
    height = fit.eye_height + y
    over = max(fit.torso[0][0] - height, height - fit.torso[-1][0], 0.0)
    edge = 1.0 - over / _TORSO_FADE
    if edge <= 0.0:
        return (x, y, z)
    _, front, back, half = _slice_at(fit.torso, height)
    a = half + fit.clearance
    b = (front - back) / 2.0 + fit.clearance
    mid = (front + back) / 2.0 - fit.eye_forward
    u = math.hypot(x / a, (z - mid) / b)
    if u >= edge:
        return (x, y, z)
    if u < 1e-6:
        return (side * a * edge, y, mid)
    k = edge / u
    return (x * k, y, mid + (z - mid) * k)


def _unit(v: Sequence[float], fallback: tuple) -> tuple:
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return fallback if n < 1e-9 else (v[0] / n, v[1] / n, v[2] / n)


def _off(v: Sequence[float], axis: Sequence[float]) -> tuple:
    """`v` without its part along the unit vector `axis`."""
    d = v[0] * axis[0] + v[1] * axis[1] + v[2] * axis[2]
    return (v[0] - axis[0] * d, v[1] - axis[1] * d, v[2] - axis[2] * d)


def natural_arm(fit: Fit, wrist: Sequence[float], side: float) -> tuple:
    """A natural arm for a wrist at `wrist` (from her shoulder): (where the elbow points, the forearm's
    direction). The elbow hangs below the arm and a little out; back when the arm itself hangs, and out
    to the side when the hand is above her."""
    to_wrist = _unit(wrist, (0.0, -1.0, 0.0))
    up = max(0.0, to_wrist[1])
    goal = (side * (0.35 + 0.4 * up), -0.9, -(1.0 - 0.9 * up))
    pole = _unit(_off(goal, to_wrist), (side, 0.0, 0.0))
    upper = fit.upper_arm if 0.0 < fit.upper_arm < fit.arm_length else fit.arm_length * 0.48
    fore = fit.arm_length - upper
    length = math.sqrt(wrist[0] ** 2 + wrist[1] ** 2 + wrist[2] ** 2)
    if length >= upper + fore or length < 1e-6:
        return pole, to_wrist
    along = (length * length + upper * upper - fore * fore) / (2.0 * length)
    aside = math.sqrt(max(0.0, upper * upper - along * along))
    elbow = tuple(to_wrist[i] * along + pole[i] * aside for i in range(3))
    return pole, _unit(tuple(wrist[i] - elbow[i] for i in range(3)), to_wrist)


def controller_for(fingers: Sequence[float], thumb: Sequence[float], pitch_deg: float) -> tuple:
    """The controller that makes her fingers point along `fingers` with her thumb toward `thumb` (her
    metres), her fingers being `pitch_deg` below its axis: (rotation as w, x, y, z in stream space, the
    controller's forward axis in her metres)."""
    f = _unit(fingers, (0.0, 0.0, 1.0))
    t = _unit(_off(thumb, f), (0.0, 1.0, 0.0))
    c, s = math.cos(math.radians(pitch_deg)), math.sin(math.radians(pitch_deg))
    forward = tuple(f[i] * c + t[i] * s for i in range(3))       # the controller points above her fingers
    upward = tuple(t[i] * c - f[i] * s for i in range(3))
    # stream space has -z forward: the controller's own axes there are x right, y up, z back
    zc = (-forward[0], -forward[1], forward[2])
    yc = (upward[0], upward[1], -upward[2])
    xc = (yc[1] * zc[2] - yc[2] * zc[1], yc[2] * zc[0] - yc[0] * zc[2], yc[0] * zc[1] - yc[1] * zc[0])
    m00, m10, m20 = xc
    m01, m11, m21 = yc
    m02, m12, m22 = zc
    trace = m00 + m11 + m22
    if trace > 0.0:
        k = math.sqrt(trace + 1.0) * 2.0
        q = (0.25 * k, (m21 - m12) / k, (m02 - m20) / k, (m10 - m01) / k)
    elif m00 > m11 and m00 > m22:
        k = math.sqrt(1.0 + m00 - m11 - m22) * 2.0
        q = ((m21 - m12) / k, 0.25 * k, (m01 + m10) / k, (m02 + m20) / k)
    elif m11 > m22:
        k = math.sqrt(1.0 + m11 - m00 - m22) * 2.0
        q = ((m02 - m20) / k, (m01 + m10) / k, 0.25 * k, (m12 + m21) / k)
    else:
        k = math.sqrt(1.0 + m22 - m00 - m11) * 2.0
        q = ((m10 - m01) / k, (m02 + m20) / k, (m12 + m21) / k, 0.25 * k)
    return q, forward


WAGGLE_MAX_DEG = 35.0   # a clip's recorded hand wobble may turn her hand this far from where the fit points it
_FACE_REACH = 0.98      # a wrist moved out beside her face stays within this share of her arm's length


def clear_of_face(fit: Fit, wrist: Sequence[float], side: float) -> tuple:
    """A wrist (from her eyes) kept beside her face: at the height of her head it is at least her head's
    half width plus `clearance` out to its own side. Nothing at or below her shoulders, above her head or
    well in front of her face moves, and the wrist stays within her reach."""
    half, drop = fit.head_half_width, fit.shoulder_drop
    if half <= 0.0 or drop <= 0.0:
        return tuple(wrist)
    x, y, z = wrist

    def ramp(v: float, a: float, b: float) -> float:          # 0 at a, 1 at b, smooth
        u = max(0.0, min(1.0, (v - a) / (b - a)))
        return u * u * (3.0 - 2.0 * u)

    # from her shoulders up to her chin, all of her head, and gone a head's half width above it
    high = ramp(y, -drop, -0.5 * drop) * (1.0 - ramp(y, 1.2 * half, 2.0 * half))
    face = fit.eye_forward + half                             # about where her face ends in front
    near = 1.0 - ramp(z, face, face + 0.10)
    out = (half + fit.clearance) * high * near
    if side * x >= out:
        return tuple(wrist)
    shoulder = (side * fit.shoulder_half_width, -drop, -fit.shoulder_back)
    dx, dy, dz = side * out - shoulder[0], y - shoulder[1], z - shoulder[2]
    rest = math.hypot(dy, dz)
    room = math.sqrt(max(0.0, (_FACE_REACH * fit.arm_length) ** 2 - dx * dx))
    k = room / rest if rest > room else 1.0
    return (side * out, shoulder[1] + dy * k, shoulder[2] + dz * k)


def shaped_wrist(fit: Fit, direction: Sequence[float], extension: float, side: float) -> tuple:
    """Where her wrist is (from her eyes, her metres) for an arm of the recorded shape: `direction` from
    her shoulder, `extension` as a share of her arm's length. Beside her face, never inside her torso,
    never folded behind her."""
    reach = max(0.0, min(1.0, extension)) * fit.arm_length
    to = _unit(direction, (0.0, -1.0, 0.0))
    shoulder = (side * fit.shoulder_half_width, -fit.shoulder_drop, -fit.shoulder_back)
    wrist = clear_of_face(fit, tuple(shoulder[i] + to[i] * reach for i in range(3)), side)
    return clear_of_torso(fit, unfold(fit, clear_of_torso(fit, wrist, side), side), side)


def _toward(a: Sequence[float], b: Sequence[float], k: float) -> tuple:
    """The unit vector a turned the share k of the way to the unit vector b."""
    angle = math.acos(max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1] + a[2] * b[2])))
    if angle < 1e-6 or math.pi - angle < 1e-6:
        return tuple(a)
    p, q = math.sin((1.0 - k) * angle) / math.sin(angle), math.sin(k * angle) / math.sin(angle)
    return (a[0] * p + b[0] * q, a[1] * p + b[1] * q, a[2] * p + b[2] * q)


def waggle(fingers: Sequence[float], thumb: Sequence[float], side: float, finger_to: Sequence[float],
           thumb_to: Sequence[float], weight: float = 1.0) -> tuple:
    """Her hand (where its fingers and thumb point, her metres) with a clip's recorded wobble on top:
    `finger_to` and `thumb_to` say where the recorded fingers and thumb point as (along the fingers,
    toward the thumb, out of the palm) of the hand at rest on its forearm. At most WAGGLE_MAX_DEG."""
    f = _unit(fingers, (0.0, 0.0, 1.0))
    t = _unit(_off(thumb, f), (0.0, 1.0, 0.0))
    n = tuple(side * c for c in (f[1] * t[2] - f[2] * t[1], f[2] * t[0] - f[0] * t[2], f[0] * t[1] - f[1] * t[0]))
    turned = []
    for to in (finger_to, thumb_to):
        turned.append(_unit(tuple(to[0] * f[i] + to[1] * t[i] + to[2] * n[i] for i in range(3)), (0.0, 0.0, 0.0)))
    if turned[0] == (0.0, 0.0, 0.0) or turned[1] == (0.0, 0.0, 0.0):
        return f, t
    most = max(math.degrees(math.acos(max(-1.0, min(1.0, sum(a[i] * b[i] for i in range(3))))))
               for a, b in ((f, turned[0]), (t, turned[1])))
    if most < 1e-6:
        return f, t
    k = max(0.0, min(1.0, weight)) * min(1.0, WAGGLE_MAX_DEG / most)
    return _toward(f, turned[0], k), _toward(t, turned[1], k)


def _shape_in(arms: Any) -> tuple:
    """(how much of a clip's arm shape is in the pose, the shape per hand), or (0, None) for anything else."""
    try:
        weight, hands = arms
        weight = float(weight)
        if not 0.0 < weight or not math.isfinite(weight) or len(hands) != 2:
            return 0.0, None
        for direction, extension, finger, thumb in hands:
            if not all(math.isfinite(v) for v in (*direction, extension, *finger, *thumb)):
                return 0.0, None
            if len(direction) != 3 or len(finger) != 3 or len(thumb) != 3:
                return 0.0, None
        return min(1.0, weight), hands
    except (TypeError, ValueError):
        return 0.0, None


_UNFOLDED = 0.93        # a hand low behind her shoulder keeps at least this share of her arm's length


def unfold(fit: Fit, wrist: Sequence[float], side: float) -> tuple:
    """A hand held low and behind her shoulder can only fold the elbow out behind her back. Such a wrist
    (from her eyes) is lowered until the arm is nearly straight: her hand ends up behind her hip with the
    arm hanging back, instead of on her back with the elbow in the air."""
    shoulder = (side * fit.shoulder_half_width, -fit.shoulder_drop, -fit.shoulder_back)
    rel = [wrist[i] - shoulder[i] for i in range(3)]
    arm = fit.arm_length
    behind = max(0.0, min(1.0, (0.05 - rel[2] / arm) / 0.2))      # 0 in front of the shoulder, 1 well behind it
    low = max(0.0, min(1.0, -rel[1] / arm / 0.5))                 # 0 at shoulder height, 1 half an arm below
    need = _UNFOLDED * arm * behind * low
    flat = math.hypot(rel[0], rel[2])
    if need <= flat or math.sqrt(rel[0] ** 2 + rel[1] ** 2 + rel[2] ** 2) >= need:
        return tuple(wrist)
    return (wrist[0], shoulder[1] - math.sqrt(need * need - flat * flat), wrist[2])


def beside_head(fit: Fit, wrist: Sequence[float], side: float, scale: float) -> tuple:
    """A wrist (from her eyes) at the height of her head, moved out to the side by as much as her head is
    wider than the head the poses were written around. Nothing below her shoulders moves."""
    wider = fit.head_half_width - REF_HEAD_HALF * scale
    if wider <= 0.0 or fit.shoulder_drop <= 0.0:
        return tuple(wrist)
    t = max(0.0, min(1.0, (wrist[1] + fit.shoulder_drop) / fit.shoulder_drop))     # 0 at her shoulders, 1 at her eyes
    return (wrist[0] + side * wider * t * t * (3.0 - 2.0 * t), wrist[1], wrist[2])


def wrist_target(fit: Fit, hand: Sequence[float], side: float, scale: float) -> tuple:
    """Where her wrist should be (from her eyes, her metres) for a hand written at `hand` (the same,
    scaled): hanging near the written resting pose, never inside her torso, never folded behind her."""
    shoulder = (side * fit.shoulder_half_width, -fit.shoulder_drop, -fit.shoulder_back)
    rest = (side * REST_HAND[0] * scale, REST_HAND[1] * scale, REST_HAND[2] * scale)
    t = math.dist(hand, rest) / (REST_RADIUS * scale)
    if t < 1.0:
        w = (1.0 - t * t) ** 2
        own = hang(fit, side)
        hand = tuple(hand[i] + w * (shoulder[i] + own[i] - rest[i]) for i in range(3))
    hand = beside_head(fit, hand, side, scale)
    return clear_of_torso(fit, unfold(fit, clear_of_torso(fit, hand, side), side), side)


def fit_hands(floats: Sequence[float], fit: Fit, stream_eye: float, arms: Any = None) -> list[float]:
    """The pose (head 0-6, left hand 7-13, right hand 14-20, then anything else) with both hand targets
    rewritten for `fit` (see the top of this file). `stream_eye` is the eye height the pose is streamed
    at. Her torso is taken to face forward under her head. `arms` is a playing clip's recorded arm shape,
    as motion_clips.ClipPlayer.shape gives it (None for her code-made poses). Returns a new list; the
    head, the sticks and anything that is not a pose are handed back as they are."""
    out = list(floats)
    if len(out) < 21 or not isinstance(stream_eye, (int, float)) or not math.isfinite(stream_eye) or stream_eye <= 0.0:
        return out
    scale = tracking_scale(fit, stream_eye)
    if not math.isfinite(scale) or scale <= 0.0:
        return out
    weight, shapes = _shape_in(arms)
    for index, (at, side) in enumerate(_HANDS):
        shoulder = (side * fit.shoulder_half_width, -fit.shoulder_drop, -fit.shoulder_back)
        written = ((out[at] - out[0]) * scale, (out[at + 1] - out[1]) * scale, -(out[at + 2] - out[2]) * scale)
        wrist = wrist_target(fit, written, side, scale)
        shape = shapes[index] if shapes is not None else None
        if shape is not None:               # the recorded arm, rebuilt on hers
            own = shaped_wrist(fit, shape[0], shape[1], side)
            wrist = tuple(wrist[i] + (own[i] - wrist[i]) * weight for i in range(3))
        pole, forearm = natural_arm(fit, tuple(wrist[i] - shoulder[i] for i in range(3)), side)
        fingers, thumb = forearm, (-pole[0], -pole[1], -pole[2])
        if shape is not None:
            fingers, thumb = waggle(fingers, thumb, side, shape[2], shape[3], weight)
        q, forward = controller_for(fingers, thumb, fit.hand_pitch_deg)
        out[at] = out[0] + wrist[0] / scale + forward[0] * fit.wrist_back
        out[at + 1] = out[1] + wrist[1] / scale + forward[1] * fit.wrist_back
        out[at + 2] = out[2] - wrist[2] / scale - forward[2] * fit.wrist_back
        out[at + 3:at + 7] = q
    return out


def wear(avatar_id: Any, tracker: Any, root: Path | None = None, out: Callable[[str], None] = print) -> Fit | None:
    """She is now wearing `avatar_id`: hand her pose stream that avatar's fit (or none). Never raises."""
    try:
        if tracker is None:
            return None
        fit = load(avatar_id, root) if enabled() else None
        tracker.set_body_fit(fit)
        if fit is not None:
            out(f"[body] fitted her poses to '{fit.name or avatar_id}' (arms {fit.arm_length:.2f} m)")
        return fit
    except Exception:
        return None
