"""
Finding audio devices by name, including VB-Audio Virtual Cable after Windows renames it.

Windows sometimes re-enumerates VB-Cable (driver update, USB/audio change) and the endpoints come back
as "Speakers (2- VB-Audio Virtual Cable)" / "CABLE Output (2- VB-Audio Virtual Cable)" instead of
"CABLE Input (VB-Audio Virtual Cable)" / "CABLE Output (VB-Audio Virtual Cable)". A plain substring
search for "CABLE Input" then finds nothing, Luna's voice falls back to the default output (your
headphones), and her VRChat, told to use a mic that no longer exists, falls back to your real mic.

Pure functions over a sounddevice-style device list, so they're testable without audio hardware.
"""
from __future__ import annotations

from typing import Any, Sequence

# Playback side of VB-Cable, best first: the classic name, Windows' rename of it, the 16-channel variant
_VB_PLAYBACK_PREFIXES = ("cable input", "speakers", "cable in 16 ch")
# Matches "VB-Audio Virtual Cable" even when MME cuts names at 31 chars ("...VB-Audio Vir"),
# but not "VB-Audio Point" or "VB-Audio VoiceMeeter"
_VB_MARK = "vb-audio vir"


def _is_vb_cable(name: str) -> bool:
    return _VB_MARK in name.lower()


def is_vb_cable_mic(name: str) -> bool:
    """True for VB-Cable's recording side ('CABLE Output (...VB-Audio Virtual Cable)')."""
    return name.lower().startswith("cable output") and _is_vb_cable(name)


def find_output_device(query: str, devices: Sequence[dict[str, Any]]) -> tuple[int | None, str | None]:
    """First output device whose name contains `query`; for 'CABLE Input', any VB-Cable playback endpoint."""
    if not query:
        return None, None
    q = query.lower()
    for i, d in enumerate(devices):
        if q in d["name"].lower() and d.get("max_output_channels", 0) > 0:
            return i, d["name"]
    if "cable input" in q:
        for prefix in _VB_PLAYBACK_PREFIXES:
            for i, d in enumerate(devices):
                name = d["name"]
                if (_is_vb_cable(name) and name.lower().startswith(prefix)
                        and d.get("max_output_channels", 0) > 0):
                    return i, name
    return None, None


def vb_cable_mic_name(devices: Sequence[dict[str, Any]]) -> str | None:
    """Full name of VB-Cable's recording endpoint ('CABLE Output (...)'), as VRChat lists microphones."""
    names = [d["name"] for d in devices
             if d.get("max_input_channels", 0) > 0 and d["name"].lower().startswith("cable output")
             and _is_vb_cable(d["name"])]
    return max(names, key=len) if names else None  # longest = not truncated by MME


def query_devices() -> list[dict[str, Any]]:
    import sounddevice as sd
    return list(sd.query_devices())
