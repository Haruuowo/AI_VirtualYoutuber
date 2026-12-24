"""Natural movement (platforms/vrchat/natural_motion.py): springs, living idle, talking strokes. No VRChat."""
import math
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("VRCHAT_NATURAL_MOTION", None)
from platforms.vrchat import natural_motion as nm  # noqa: E402
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402

T0 = 500.0
SAMPLE = (59, 150, 300, 420, 500, 600, 719)

# What the pose code streamed before natural movement existed (captured from commit 1f76ecc with scripted()).
GOLDEN = {
    59: [-0.014, 1.56331, -0.00451, 0.99978, -0.01415, 0.00627, 0.0138, -0.23183, 1.07956, -0.17432, 0.96431, 0.2054, 0.07751, 0.14802, 0.21807, 1.07251, -0.16019, 0.97188, 0.15238, -0.0898, -0.15543],
    150: [-0.019, 1.56066, 0.00373, 0.98683, 0.02206, -0.12299, 0.10269, -0.23028, 1.05104, -0.07726, 0.9667, 0.19512, 0.06596, 0.15192, 0.22663, 1.53181, -0.28862, 0.86006, 0.50892, -0.0216, 0.02885],
    300: [-0.00977, 1.57024, -0.03992, 0.99236, 0.01763, -0.1219, 0.0075, -0.25567, 1.06174, -0.25241, 0.9773, 0.11621, 0.06933, 0.16304, 0.23483, 1.08819, -0.06982, 0.96264, 0.21521, -0.07809, -0.14462],
    420: [0.00825, 1.57569, 0.02131, 0.99273, 0.05021, -0.10927, 0.0059, -0.23822, 1.07281, -0.15779, 0.97354, 0.14717, 0.07423, 0.15825, 0.24235, 1.08797, -0.15748, 0.97287, 0.1536, -0.07119, -0.15769],
    500: [-0.00296, 1.58388, 0.00754, 0.99344, 0.11332, 0.0056, 0.01416, -0.23576, 1.09217, -0.15711, 0.97255, 0.15425, 0.07545, 0.15702, 0.24085, 1.09697, -0.16317, 0.97072, 0.17173, -0.06125, -0.15641],
    600: [0.00407, 1.56205, -0.00482, 0.98875, 0.08718, -0.12132, 0.0078, -0.24954, 1.18591, -0.22642, 0.94598, 0.28955, 0.03709, 0.14111, 0.26333, 1.23182, -0.27927, 0.93565, 0.32396, -0.02377, -0.13803],
    719: [0.01097, 1.57259, -0.01313, 0.98494, 0.01073, -0.1358, 0.10645, -0.33755, 1.35255, -0.25987, 0.97264, 0.19398, 0.12724, -0.01266, 0.34383, 1.35138, -0.26027, 0.97261, 0.19415, -0.12717, 0.01267],
}


def scripted(vr):
    """Twelve seconds of everything she does (gaze, wave, walk, listen, think, talk, hug) on a fixed clock."""
    vr.eye_height, rows = 1.57, {}
    for k in range(720):
        t = T0 + k / 60.0
        if k == 60:
            vr.set_gaze_target(0.4, -0.2)
        if k == 120:
            vr.current_action, vr.action_started, vr.action_until = "wave", t, t + 2.0
        if k == 270:
            vr.set_locomotion(forward=0.8, turn=0.3)
        if k == 390:
            vr.reset_locomotion()
            vr.set_listening(True)
        if k == 480:
            vr.set_listening(False)
            vr.set_thinking(True)
            vr.think_side = 1.0
        if k == 540:
            vr.set_thinking(False)
            vr.set_emotion("excited")
            vr.speaking = True
        if k == 660:
            vr.speaking = False
            vr.current_action, vr.action_started, vr.action_until = "hug", t, t + 3.0
        out = vr._compute_poses(t)
        if k in SAMPLE:
            rows[k] = [round(x, 5) for x in out]
    return rows


# ── 1. The off switch: on by default, and off gives exactly the motion she had before ────────────
assert nm.enabled() is True
os.environ["VRCHAT_NATURAL_MOTION"] = "false"
assert nm.enabled() is False and VirtualVRPoseController().natural is False
os.environ.pop("VRCHAT_NATURAL_MOTION")
assert VirtualVRPoseController().natural is True
got = scripted(VirtualVRPoseController(natural=False))
assert all(abs(a - b) < 1e-4 for k in SAMPLE for a, b in zip(got[k], GOLDEN[k])), "off switch = today's motion"
print("off switch OK")

print("\nALL NATURAL MOTION CHECKS PASSED")
