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

from platforms.vrchat.flags import env_flag


def enabled() -> bool:
    return env_flag("VRCHAT_NATURAL_MOTION")
