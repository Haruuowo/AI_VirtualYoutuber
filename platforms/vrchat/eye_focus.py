"""
Her eyes focus on the person in front of her instead of looking through them.

osc.set_eyes() sends the same angles to both eyes (/tracking/eye/LeftRightPitchYaw), so they stay
parallel at any distance and close up she looks past people. VRChat also takes one direction for
both eyes plus how far away the thing she looks at is, and turns the eyes inward itself
(https://docs.vrchat.com/docs/osc-eye-tracking):

    /tracking/eye/CenterPitchYawDist   pitch, yaw (degrees), distance (metres)

Only one eye-look address may be used at a time: each update sends one of the two, never both.
The page also says positive pitch looks DOWN (positive yaw: right). Everything that calls set_eyes
means + = up, so the focused message turns the pitch round. The old message is left as it is.

Where the distance comes from (person()), best first:
- her head sensors (radar_face.py), when the head they feel is in the direction she looks;
- the floor line of a whole standing person in her picture (personal_space.read_box);
- her tape measure (personal_space.PersonalSpace.distance).
None of them, a glance at somebody else, or looking at nobody: the old message. A distance is kept
for HOLD_S after its last reading, so one missed look does not flip her eyes back and forth.

VRCHAT_EYE_FOCUS=true -> on. Default OFF (nobody has seen it on her avatar yet): unset it or set it
to false and every message is exactly the old one.
"""
from __future__ import annotations

import logging
import math
from typing import Any

from platforms.vrchat.flags import env_flag

PARALLEL = "/tracking/eye/LeftRightPitchYaw"
FOCUSED = "/tracking/eye/CenterPitchYawDist"
MIN_M = 0.5             # never focused nearer than this, or she goes cross-eyed
HOLD_S = 1.5            # a distance still counts this long after it was read
SAME_WAY_DEG = 25.0     # a head her sensors feel within this of where she looks is the one she looks at

log = logging.getLogger("luna.eyes")


def enabled() -> bool:
    return env_flag("VRCHAT_EYE_FOCUS", False)


def _metres(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0.0:
        return None
    return float(value)


def message(pitch: float, yaw: float, dist: float | None = None) -> tuple[str, list[float]]:
    """(address, arguments) for where her eyes point; pitch + = up as set_eyes' callers mean it."""
    metres = _metres(dist)
    if metres is None or not enabled():
        return PARALLEL, [pitch, yaw, pitch, yaw]
    return FOCUSED, [-pitch, yaw, max(MIN_M, metres)]


def focus(dist: float | None) -> dict:
    """The extra argument for osc.set_eyes: {"dist": metres}, or nothing (off / not known)."""
    metres = _metres(dist)
    return {"dist": metres} if metres is not None and enabled() else {}


def person(luna, now: float) -> dict:
    """The same for the person her camera has her looking at (vrchat_luna._on_target_seen)."""
    if not enabled():
        return {}
    try:
        if getattr(getattr(luna, "group_gaze", None), "glancing", False):
            luna._eye_focus = None
            return {}
        who = getattr(getattr(luna, "person_tracker", None), "locked_id", None)
        metres = _metres(_measure(luna, now))
        if metres is not None:
            luna._eye_focus = (metres, now, who)
        else:
            held = getattr(luna, "_eye_focus", None)
            if held is not None and held[2] == who and now - held[1] <= HOLD_S:
                metres = held[0]
        return focus(metres)
    except Exception:
        log.debug("eye_focus.person failed", exc_info=True)
        return {}


def _measure(luna, now: float) -> float | None:
    from platforms.vrchat import radar_face      # it imports this module for its own set_eyes call

    near = radar_face._fix_near(luna)
    if near is not None:
        looking = luna._target_bearing() * radar_face.UNITS_DEG
        if abs(radar_face.wrap(near[2] - looking)) <= SAME_WAY_DEG:
            return near[1].distance
    look = getattr(luna, "_look", None)
    if look is not None and look.whole and look.floor_m is not None:
        return look.floor_m
    space = getattr(luna, "personal_space", None)
    return space.distance(now) if space is not None else None
