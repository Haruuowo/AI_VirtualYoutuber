"""Eye contact survives gestures: deliberate head turns must not be 'corrected' away (no VRChat)."""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vision as vision  # noqa: E402
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402

PERSON_YAW, PERSON_PITCH = -20.0, 4.0  # person stands still, to her right and a bit up


def run(compensate: bool):
    """60 Hz pose loop, camera = her smoothed head, 5 Hz 'YOLO' nudges. Returns head error after each phase."""
    vr = VirtualVRPoseController()
    errs, t, cap = {}, 100.0, None  # fixed clock: deterministic
    phases = [("settle", 3.0, None), ("thinking", 3.0, "think"), ("after_think", 1.6, None),
              ("look_around", 2.5, "look_around"), ("after_look", 1.6, None)]
    for name, dur, what in phases:
        vr.set_thinking(what == "think")
        if what == "look_around":
            vr.current_action, vr.action_started, vr.action_until = "look_around", t, t + dur
        worst, start, end = 0.0, t, t + dur
        while t < end:
            vr._compute_poses(t)
            s = vr._smooth_state
            if int(t * 60) % 12 == 0:  # frame captured now, nudge lands one frame later
                cap = ((s[4] - PERSON_YAW) / 34.0, (s[3] - PERSON_PITCH) / 24.0,
                       vr.head_extra() if compensate else (0.0, 0.0))
            elif cap is not None and int(t * 60) % 12 == 1:
                ox, oy, extra = cap
                vr.nudge_gaze(ox if abs(ox) > 0.06 else 0.0, oy if abs(oy) > 0.06 else 0.0, head_extra=extra)
            if what is None and t - start > 0.7:  # after the head has glided back
                worst = max(worst, abs(s[4] - PERSON_YAW))
            t += 1 / 60
        errs[name] = worst
    return errs, vr


new, vr = run(True)
old, _ = run(False)
print("worst yaw error after gesture  new:", {k: round(v, 1) for k, v in new.items()})
print("                               old:", {k: round(v, 1) for k, v in old.items()})
assert old["after_think"] > 4.0, "old loop: looks past the person after the thinking glance"
assert new["after_think"] < 2.5 and new["after_look"] < 2.5, new
assert abs(vr.gaze_yaw_deg - PERSON_YAW) < 4.0
print("eye contact kept through gestures OK")

# Multiple people: keep tracking the one she was looking at, not whoever is biggest
orig = vision.detect_avatars_yolo
vision.detect_avatars_yolo = lambda img: [(400, 40, 560, 340, 0.9), (60, 80, 180, 320, 0.8)]  # big right, left
try:
    img = Image.fromarray(np.zeros((360, 640, 3), dtype=np.uint8))
    _, ox_big, _, _ = vision.track_target_person_2d(img)
    _, ox_kept, _, _ = vision.track_target_person_2d(img, prefer_x=-0.6)
    assert ox_big > 0.3 and ox_kept < -0.3, (ox_big, ox_kept)
    vision.detect_avatars_yolo = lambda img: [(400, 40, 560, 340, 0.9), (60, 300, 90, 330, 0.8)]  # far tiny
    _, ox_far, _, _ = vision.track_target_person_2d(img, prefer_x=-0.75)
    assert ox_far > 0.3, "a tiny far-away box doesn't steal focus from someone right in front of her"
finally:
    vision.detect_avatars_yolo = orig
print("target continuity OK")
print("\nALL GAZE CHECKS PASSED")
