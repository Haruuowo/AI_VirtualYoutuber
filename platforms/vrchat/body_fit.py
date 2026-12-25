"""
Body fit: her hand positions adapted to the arms of the avatar she is wearing.

Her poses (vr_tracker.py) are written in metres for one body. VRChat then shrinks or stretches her whole
tracking space so her eyes land at the avatar's eye height, but it cannot change the avatar's proportions:
on a short-armed avatar (the chibi-proportioned "Yumeka": arm 0.32 m at a 1.19 m eye height) most of her
gestures ask for a hand further away than the wrist can go, so the arm locks straight and the elbow snaps.

The fit keeps each hand at the SAME SHARE of the arm's reach, from the avatar's own shoulder:

    vector  = hand - reference shoulder            (the body the pose was written for)
    hand'   = avatar shoulder + vector * (avatar arm / reference arm)

with every length taken as a share of that body's eye height, because that is how VRChat scales her.
Only the two hand positions change. Head, all rotations and the sticks pass through untouched.

REFERENCE is an estimate: the old public avatar her poses were tuned on has no source files, so the
numbers are ordinary adult proportions chosen so her hand-written poses sit inside reach (only the poses
that reach out on purpose, like boop and high_five, go past it).

An avatar's measurements come from the Unity bench report:
    python scripts/avatar_fit_from_unity.py <report.json> <avatar_id>
which writes data/avatar_fit/<avatar_id>.json (git-ignored: it names the owner's own avatar). Luna loads
the file for the avatar VRChat says she is wearing; an avatar without a file gets her poses unchanged.

VRCHAT_BODY_FIT=false   turn this off (her poses go out exactly as written)
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from platforms.vrchat.flags import env_flag

FIT_DIR = Path(__file__).resolve().parents[2] / "data" / "avatar_fit"
_AVATAR_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_HANDS = ((7, -1.0), (14, 1.0))     # where each hand's x, y, z start in the pose, and which side it is on


@dataclass(frozen=True)
class Fit:
    """One body, in its own metres. The shoulder is the upper-arm joint, measured from the eyes."""
    eye_height: float
    arm_length: float              # shoulder to wrist
    shoulder_half_width: float     # sideways from the middle
    shoulder_drop: float           # below the eyes
    shoulder_back: float           # behind the eyes
    name: str = ""


REFERENCE = Fit(eye_height=1.568, arm_length=0.52, shoulder_half_width=0.17, shoulder_drop=0.20,
                shoulder_back=0.03, name="reference")

_LIMITS = {"eye_height": (0.2, 5.0), "arm_length": (0.05, 3.0), "shoulder_half_width": (0.01, 1.5),
           "shoulder_drop": (-0.5, 2.0), "shoulder_back": (-1.0, 1.0)}


def enabled() -> bool:
    return env_flag("VRCHAT_BODY_FIT", True)


def _number(value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    value = float(value)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError("out of range")
    return value


def _make(data: Any) -> Fit:
    if not isinstance(data, dict):
        raise ValueError("not a body")
    return Fit(name=str(data.get("name") or ""), **{k: _number(data.get(k), lo, hi) for k, (lo, hi) in _LIMITS.items()})


def from_unity_report(report: Any) -> Fit:
    """The measurements the Unity bench (LunaAvatarSetup.cs) wrote for one avatar. ValueError if they are missing."""
    try:
        eye = report["view_position"]
        shoulder = report["bones"]["LeftUpperArm"]
        return _make({"name": report.get("name") or "", "eye_height": eye[1], "arm_length": report["arm_length"],
                      "shoulder_half_width": abs(shoulder[0] - eye[0]),
                      "shoulder_drop": eye[1] - shoulder[1], "shoulder_back": eye[2] - shoulder[2]})
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise ValueError(f"the report has no usable measurements ({type(e).__name__})") from None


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


def fit_hands(floats: Sequence[float], fit: Fit, stream_eye: float) -> list[float]:
    """The pose (head 0-6, left hand 7-13, right hand 14-20, then anything else) with both hand positions
    moved to the same share of `fit`'s arm that they had of the reference arm. `stream_eye` is the eye
    height the pose is streamed at. Stream space: x right, y up, -z forward. Her torso is taken to face
    forward under her head. Returns a new list; anything that is not a pose is handed back as it is."""
    out = list(floats)
    if len(out) < 21 or not isinstance(stream_eye, (int, float)) or not math.isfinite(stream_eye) or stream_eye <= 0.0:
        return out
    ref = REFERENCE
    ref_m = stream_eye / ref.eye_height          # one reference-body metre, in streamed metres
    fit_m = stream_eye / fit.eye_height          # one avatar metre, in streamed metres (1 / VRChat's world scale)
    arm = (fit.arm_length * fit_m) / (ref.arm_length * ref_m)
    for at, side in _HANDS:
        ref_shoulder = (side * ref.shoulder_half_width * ref_m, -ref.shoulder_drop * ref_m, ref.shoulder_back * ref_m)
        fit_shoulder = (side * fit.shoulder_half_width * fit_m, -fit.shoulder_drop * fit_m, fit.shoulder_back * fit_m)
        for i in range(3):
            from_shoulder = out[at + i] - out[i] - ref_shoulder[i]
            out[at + i] = out[i] + fit_shoulder[i] + from_shoulder * arm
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
