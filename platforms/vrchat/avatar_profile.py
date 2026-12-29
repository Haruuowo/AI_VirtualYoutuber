"""
Luna knows her own avatar: reads the OSC config VRChat writes for every avatar it loads.

VRChat saves one file per avatar at
    %LocalAppData%Low/VRChat/VRChat/OSC/usr_<user>/Avatars/<avatar_id>.json
listing every parameter, its type (Int / Float / Bool) and whether OSC can set it ("input") or
only read it ("output", e.g. VelocityMagnitude, Seated). From that, Luna:
  * skips parameters her avatar doesn't have (logged once each) instead of sending them for nothing
  * sends each value as the right type (an Int param never gets a float)

When VRChat reports an avatar change (/avatar/change on her OSC out-port) the profile reloads, so
swapping avatars in-game just works. With no config file found everything is sent as before.

What Luna's own code needs from an avatar (which number is which face, which parameter is which
hand, which contacts mean a touch) is in our own file per avatar, platforms/vrchat/avatars/<avatar
id>.json, read by load_avatar_data(). A new avatar is a new file there. An avatar without one
simply gets no face, finger or touch messages.

VRChat only writes its OSC config when none exists, so after an avatar is re-published with new
parameters the saved list is stale and VRChat ignores the new ones. ConfigWatch says so once,
names the fix (her VRChat: Action Menu > Options > OSC > Reset Config) and reloads by itself when
the file changes. Parameters named in our own avatar file are sent even while the list is stale.
Luna never deletes anything in VRChat's OSC folder herself.

VRCHAT_AVATAR_PROFILE=false   turn all of this off (also her face, fingers and touch, which load with it)
VRCHAT_LUNA_AVATAR_ID         avatar to load at startup (default: her own avatar, LUNA)
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from platforms.vrchat import avatar_anims, wall_sense
from platforms.vrchat.face import FaceMap
from platforms.vrchat.flags import env_flag
from platforms.vrchat.hands import HandMap
from platforms.vrchat.manga_marks import MarkMap
from platforms.vrchat.world_watcher import default_vrc_log_dir

log = logging.getLogger("luna.avatar_profile")

LUNA_AVATAR_ID = "avtr_83698850-8939-4a3d-8eaf-ac3c710f950c"   # her own upload, named LUNA
AVATARS_DIR = Path(__file__).resolve().parent / "avatars"      # our notes per avatar: <avatar id>.json


def avatar_profile_enabled() -> bool:
    return env_flag("VRCHAT_AVATAR_PROFILE")


def startup_avatar_id() -> str:
    return (os.getenv("VRCHAT_LUNA_AVATAR_ID", "") or LUNA_AVATAR_ID).strip()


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

    def missing(self, names) -> list[str]:
        """Which of these parameters OSC cannot set on this avatar."""
        return [n for n in names if n not in self.inputs]

    def summary(self, names=()) -> str:
        """One line for the console. names = the parameters Luna sets on this avatar (luna_params)."""
        names = list(names)
        if not names:
            tail = "no notes of ours on this avatar (no face, finger or touch control)"
        else:
            miss = self.missing(names)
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


# ── Our own notes per avatar (platforms/vrchat/avatars/<avatar id>.json) ──────────────────────────

def load_avatar_data(avatar_id: str, root: Path | None = None) -> dict | None:
    """Our notes on this avatar (face numbers, hand parameters, touch sensors), or None when we
    have none: then she simply sends no face, finger or touch messages."""
    avatar_id = (avatar_id or "").strip()
    if not avatar_id or any(c in avatar_id for c in "/\\.:"):   # an id, never a path
        return None
    path = (Path(root) if root is not None else AVATARS_DIR) / f"{avatar_id}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        log.warning("Could not read avatar notes %s (%s)", path, e)
        return None
    return data if isinstance(data, dict) else None


def touch_sensors(data: dict | None) -> dict[str, str]:
    """Contact parameters on the avatar that mean a touch: parameter name -> headpat | boop | slap | hug."""
    sensors = ((data or {}).get("touch") or {}).get("sensors") or {}
    return {str(k): str(v).lower() for k, v in sensors.items() if not str(k).startswith("_")}


def luna_params(data: dict | None) -> tuple[list[str], list[str]]:
    """(parameters Luna sets, parameters Luna reads) on this avatar, from our notes on it."""
    sets: list[str] = []
    for part in (FaceMap.from_data(data), HandMap.from_data(data), MarkMap.from_data(data)):
        if part is not None:
            sets += [n for n in part.params() if n not in sets]
    anim_param = avatar_anims.param_for(data)      # only with VRCHAT_AVATAR_ANIMS on
    if anim_param and anim_param not in sets:
        sets.append(anim_param)
    reads = list(touch_sensors(data)) + wall_sense.params(data) + [str(n) for n in (data or {}).get("reads") or ()]
    return sets, list(dict.fromkeys(reads))


class ConfigWatch:
    """Notices when VRChat's saved OSC list for her avatar is older than the avatar itself.

    loaded() is called after every (re)load of the profile: it says ONCE which of Luna's
    parameters the list lacks and how to renew it, and once more when the list is complete.
    due() is polled from a loop: True when something was missing (or there was no list at all)
    and the file has changed on disk since, so the caller reloads without a restart.
    """

    def __init__(self, say=print, root: Path | None = None, every_s: float = 5.0):
        self._say = say
        self._root = root
        self.every_s = every_s
        self.avatar_id = ""
        self.missing: list[str] = []
        self._waiting = False              # something to wait for: a stale list, or no list yet
        self._mtime: float | None = None
        self._said: set[tuple] = set()
        self._next_look = 0.0

    def _disk_mtime(self) -> float | None:
        path = find_avatar_json(self.avatar_id, self._root)
        try:
            return path.stat().st_mtime if path is not None else None
        except OSError:
            return None

    def loaded(self, avatar_id: str, profile: AvatarProfile | None, data: dict | None) -> list[str]:
        """Her avatar's profile was (re)loaded. Returns what VRChat's list lacks (empty = fine)."""
        self.avatar_id = avatar_id or ""
        self._mtime = self._disk_mtime()
        sets, reads = luna_params(data)
        if profile is None or data is None:
            # No list at all: everything is sent anyway; just notice when VRChat writes one
            self.missing = []
            self._waiting = data is not None
            return []
        known = set(profile.inputs) | set(profile.outputs)
        self.missing = profile.missing(sets) + [n for n in reads if n not in known]
        self._waiting = bool(self.missing)
        key = (self.avatar_id, tuple(self.missing))
        if self.missing and key not in self._said:
            self._said.add(key)
            self._say(
                f"[avatar] VRChat's saved OSC list for '{profile.name}' is older than the avatar and lacks: "
                f"{', '.join(self.missing)}. Until it is renewed her face, fingers and head sensors may not "
                f"respond. In LUNA's VRChat window (not yours): Action Menu > Options > OSC > Reset Config, "
                f"then pick the avatar again. She notices by herself, no restart needed.")
        elif not self.missing and any(k[0] == self.avatar_id for k in self._said) and key not in self._said:
            self._said.add(key)
            self._say(f"[avatar] VRChat's OSC list for '{profile.name}' is up to date now: "
                      f"her face, fingers and head sensors are live.")
        return list(self.missing)

    def due(self, now: float) -> bool:
        """True when the caller should reload the profile: we are waiting and the file changed."""
        if not self._waiting or now < self._next_look:
            return False
        self._next_look = now + self.every_s
        return self._disk_mtime() != self._mtime
