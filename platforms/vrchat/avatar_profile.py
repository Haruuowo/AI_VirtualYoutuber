"""
Luna knows her own avatar: reads the OSC config VRChat writes for every avatar it loads.

VRChat saves one file per avatar at
    %LocalAppData%Low/VRChat/VRChat/OSC/usr_<user>/Avatars/<avatar_id>.json
listing every parameter, its type (Int / Float / Bool) and whether OSC can set it ("input") or
only read it ("output", e.g. VelocityMagnitude, Seated). From that, Luna:
  * skips parameters her avatar doesn't have (logged once each) instead of sending them for nothing
  * sends each value as the right type (an Int param never gets a float)
  * picks up per-avatar overrides from data/avatars/<avatar_id>.json (optional, see AvatarMapping)

When VRChat reports an avatar change (/avatar/change on her OSC out-port) the profile reloads, so
swapping avatars in-game just works. With no config file found everything is sent as before.

VRCHAT_AVATAR_PROFILE=false   turn all of this off
VRCHAT_LUNA_AVATAR_ID         avatar to load at startup (default: Colibri Blind)
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from platforms.vrchat.world_watcher import default_vrc_log_dir

log = logging.getLogger("luna.avatar_profile")

COLIBRI_BLIND_ID = "avtr_9b48413e-07f7-493e-9e34-85a3ce1f4079"
MAPPING_DIR = Path(__file__).resolve().parents[2] / "data" / "avatars"

# Parameters Luna's own code sets (osc.py faces/emotes, touch.py); used for the startup report
LUNA_PARAMS = ("VRCEmote", "DoingEmote", "Blush", "BlushLock", "Happy", "Sleepy", "BlinkEnabled", "Blink",
               "ExpModL", "ExpModR", "Emotion", "VRCFaceBlendH", "VRCFaceBlendV", "Headpat", "Boop", "Slap", "Sticc")


def avatar_profile_enabled() -> bool:
    return os.getenv("VRCHAT_AVATAR_PROFILE", "true").lower() not in ("false", "0", "no")


def startup_avatar_id() -> str:
    return (os.getenv("VRCHAT_LUNA_AVATAR_ID", "") or COLIBRI_BLIND_ID).strip()


def osc_config_dir() -> Path:
    return default_vrc_log_dir() / "OSC"


def find_avatar_json(avatar_id: str, root: Path | None = None) -> Path | None:
    """Newest <avatar_id>.json under any usr_*/Avatars folder (both accounts can have one)."""
    root = Path(root) if root is not None else osc_config_dir()
    if not avatar_id or not root.is_dir():
        return None
    hits = [p for p in root.glob(f"usr_*/Avatars/{avatar_id}.json") if p.is_file()]
    return max(hits, key=lambda p: p.stat().st_mtime) if hits else None


@dataclass
class AvatarProfile:
    avatar_id: str
    name: str
    inputs: dict[str, str] = field(default_factory=dict)   # settable over OSC: name -> Int/Float/Bool
    outputs: dict[str, str] = field(default_factory=dict)  # readable only

    def has(self, name: str) -> bool:
        return name in self.inputs

    def type_of(self, name: str) -> str | None:
        return self.inputs.get(name) or self.outputs.get(name)

    def coerce(self, name: str, value: Any) -> Any:
        """The value as the type VRChat expects for this parameter (unknown names unchanged)."""
        t = self.inputs.get(name)
        try:
            if t == "Bool":
                return bool(value)
            if t == "Int":
                return int(round(float(value)))
            if t == "Float":
                return float(value)
        except (TypeError, ValueError):
            pass
        return value

    def missing(self, names=LUNA_PARAMS) -> list[str]:
        return [n for n in names if n not in self.inputs]

    def summary(self) -> str:
        miss = self.missing()
        tail = "all of Luna's parameters present" if not miss else "missing: " + ", ".join(miss)
        return f"Avatar '{self.name}': {len(self.inputs)} settable params, {tail}"


def load_profile(path: Path) -> AvatarProfile | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        log.warning("Could not read avatar OSC config %s (%s)", path, e)
        return None
    prof = AvatarProfile(avatar_id=str(data.get("id", "")), name=str(data.get("name", "") or "unknown"))
    for p in data.get("parameters", []) or []:
        name = p.get("name")
        if not name:
            continue
        if p.get("input"):
            prof.inputs[name] = p["input"].get("type", "")
        elif p.get("output"):
            prof.outputs[name] = p["output"].get("type", "")
    return prof


def load_avatar(avatar_id: str, root: Path | None = None) -> AvatarProfile | None:
    path = find_avatar_json(avatar_id, root)
    return load_profile(path) if path else None


@dataclass
class AvatarMapping:
    """
    Optional per-avatar overrides in data/avatars/<avatar_id>.json:
        {"faces":  {"happy": {"Smile": true, "Blush": 0.4}, ...},   emotion -> params to set
         "emotes": {"wave": 1, "boop": 3, ...}}                      action  -> VRCEmote id (desktop mode)
    """
    faces: dict[str, dict[str, Any]] = field(default_factory=dict)
    emotes: dict[str, int] = field(default_factory=dict)


def load_mapping(avatar_id: str, folder: Path | None = None) -> AvatarMapping:
    path = Path(folder or MAPPING_DIR) / f"{avatar_id}.json"
    if not avatar_id or not path.is_file():
        return AvatarMapping()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        log.warning("Ignoring avatar mapping %s (%s)", path, e)
        return AvatarMapping()
    faces = {str(k).lower(): dict(v) for k, v in (data.get("faces") or {}).items() if isinstance(v, dict)}
    emotes = {}
    for k, v in (data.get("emotes") or {}).items():
        try:
            emotes[str(k).lower()] = int(v)
        except (TypeError, ValueError):
            pass
    return AvatarMapping(faces=faces, emotes=emotes)
