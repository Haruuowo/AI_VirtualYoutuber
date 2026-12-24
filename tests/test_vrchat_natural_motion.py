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

# ── 2. Springs: ease in, overshoot a little, settle; the lead hand arrives first; a stalled loop is safe ──
H_PITCH, H_YAW, H_ROLL, L_Y, R_X, R_Y, R_Z = 3, 4, 5, 7, 12, 13, 14   # indices into the 18 pose channels

bank, s = nm.SpringBank(), [0.0] * 18
tgt = [0.0] * 18
tgt[R_Y] = 0.5                                              # right hand jumps 50 cm up
ys = []
for _ in range(120):
    bank.step(s, tgt, 1 / 60)
    ys.append(s[R_Y])
assert ys[2] - ys[1] > ys[1] - ys[0] > 0, "eases in: speeds up at the start"
assert 0.505 < max(ys) < 0.55 and abs(ys[-1] - 0.5) < 0.004, ("small overshoot, then settles", max(ys), ys[-1])
bank3, s3 = nm.SpringBank(), [0.0] * 18
bank3.set_lead_hand(1)
t3 = [0.0] * 18
t3[L_Y] = t3[R_Y] = 0.5
for _ in range(12):
    bank3.step(s3, t3, 1 / 60)
assert s3[R_Y] > s3[L_Y] + 0.01, "the lead hand arrives first"
bank3.set_lead_hand(0)
for _ in range(240):
    bank3.step(s3, t3, 1 / 60)
assert abs(s3[R_Y] - s3[L_Y]) < 1e-3, "both hands end in the same place"
bank.step(s, tgt, 3.0)                                      # the 60 Hz loop stalls for seconds...
bank.step(s, [9.9] * 18, 0.5)                               # ...then gets a wild target
assert all(math.isfinite(x) and abs(x) < 12 for x in s), s
print("springs OK")

# ── 3. Wind-up and variation ─────────────────────────────────────────────────────────────────────
v = [nm.draw_variation(random.Random(i)) for i in range(50)]
assert len({x.size for x in v}) > 40 and all(0.92 <= x.size <= 1.08 and x.lead in (-1, 1) for x in v)
assert all(abs(o) <= 0.015 for x in v for o in x.l_offset + x.r_offset)
assert {x.lead for x in v} == {-1, 1}
start, goal = [0.0] * 18, [0.0] * 18
goal[R_Y], goal[L_Y], goal[H_ROLL] = 0.5, 0.05, 12.0
w = nm.wind_up(start, goal, 0.05)
assert abs(w[R_Y] + 0.035) < 1e-9, "a big move first goes 7% the other way"
assert w[L_Y] == 0.05 and w[H_ROLL] == 12.0, "small moves and the head do not wind up"
assert nm.wind_up(start, goal, 0.2) == goal, "after 0.14 s the real move starts"


def run_action(seed, act="wave", frames=150, then=None):
    """Idle for a second, then a gesture (optionally a second one a few frames in). Rows of the smoothed pose."""
    vr = VirtualVRPoseController(natural=True, rng=random.Random(seed))
    vr.eye_height = 1.57
    for k in range(60):
        vr._compute_poses(T0 + k / 60.0)
    begin = T0 + 1.0
    vr.trigger_pose(act, duration=10.0)
    vr.action_started, vr.action_until = begin, begin + 10.0   # trigger_pose stamps the real clock; use ours
    rows = []
    for k in range(frames):
        t = begin + k / 60.0
        if then and k == then[1]:
            vr.trigger_pose(then[0], duration=10.0)
            vr.action_started, vr.action_until = t, t + 10.0
        vr._compute_poses(t)
        rows.append(list(vr._smooth_state))
    return rows


a, b = run_action(1), run_action(2)
assert max(abs(x - y) for x, y in zip(a[60], b[60])) > 0.005, "no two waves are the same"
assert a == run_action(1), "the same seed replays exactly"
assert a[4][R_Y] < a[0][R_Y] - 0.002, "her hand dips back before it rises (wind-up)"
roll_done = (a[9][H_ROLL] - a[0][H_ROLL]) / (a[90][H_ROLL] - a[0][H_ROLL])
hand_done = (a[9][R_Y] - a[0][R_Y]) / (a[90][R_Y] - a[0][R_Y])
assert roll_done > 0.3 and roll_done > hand_done + 0.25, ("her head leads, her hands follow", roll_done, hand_done)
c, d = run_action(1, act="high_five"), run_action(2, act="high_five")
assert max(abs(c[110][i] - d[110][i]) for i in (R_X, R_Y, R_Z)) < 0.02, "reaches still aim at the person"
e = run_action(3, act="crouch", frames=120)
f = run_action(4, act="crouch", frames=120)
assert abs(e[110][1] - f[110][1]) < 0.01, "crouch depth is not varied"
# A second gesture three frames into the first (a touch reaction can arrive at any time)
g = run_action(5, act="wave", frames=90, then=("cheer", 3))
assert g[3 + 4][L_Y] < g[3][L_Y], "the wind-up restarts from where her hands are"
step = max(abs(g[k + 1][i] - g[k][i]) for k in range(len(g) - 1) for i in (0, 1, 2, 6, 7, 8, 12, 13, 14))
assert step <= nm.MAX_HAND_SPEED / 60 + 1e-6, ("no snap, and never faster than a quick human gesture", step)
jerk = max(abs(g[k + 2][i] - 2 * g[k + 1][i] + g[k][i]) for k in range(len(g) - 2) for i in (6, 7, 8, 12, 13, 14))
assert jerk < 0.03, ("her hands speed up and slow down, they never jump to full speed", jerk)
print("wind-up + variation OK")

# ── 4. Walking keeps the look it was tuned for: the springs must not inflate her arm swing ────────
def arm_swing(natural):
    vr = VirtualVRPoseController(natural=natural, rng=random.Random(7))
    vr.eye_height = 1.57
    vr.set_locomotion(forward=1.0)
    zs = []
    for k in range(60 * 5):
        vr._compute_poses(T0 + k / 60.0)
        zs.append(vr._smooth_state[8])
    return max(zs[-120:]) - min(zs[-120:])


was, now = arm_swing(False), arm_swing(True)
assert abs(now - was) < 0.03, ("arm swing while walking is about what it was", was, now)
print(f"walk swing kept OK ({was * 100:.0f} cm before, {now * 100:.0f} cm now)")

print("\nALL NATURAL MOTION CHECKS PASSED")
