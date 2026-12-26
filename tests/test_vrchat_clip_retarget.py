"""Motion clips on HER body: a clip's resting head height is her own standing height (no bent knees), and
a clip that carries the recorded arm's shape gets that shape rebuilt from her own shoulder with her own
arm length, with the recorded wrist waggle on top (motion_clips.py + body_fit.py + vr_tracker.py).
Clips here are made up on the spot: no pack file, no VRChat, nothing streamed."""
import json
import math
import os
import random
import statistics
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["VRCHAT_UNITY_CLIPS"] = "false"       # whatever the machine's .env says while the modules load
from platforms.vrchat import body_fit as bf  # noqa: E402
from platforms.vrchat import motion_clips as mc  # noqa: E402
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402

for key in [k for k in os.environ if k.startswith("VRCHAT_CLIP_")] + ["VRCHAT_UNITY_CLIPS", "VRCHAT_BODY_FIT"]:
    os.environ.pop(key, None)

EYE, T0, HZ = 1.568, 500.0, 60.0
HEAD, LEFT, RIGHT = 0, 7, 14
CLIP_EYE = 1.6
S = EYE / CLIP_EYE


def frame(eye_y=1.6, rw=(0.22, 1.3, 0.05), lw=(-0.25, 0.9, 0.05)):
    return [0, eye_y, 0, 0, 0, 1, 0, 1, 0, *lw, 0, -1, 0, 1, 0, 0, *rw, 0, -1, 0, -1, 0, 0]


def controller(player=None, fit=None, seed=5):
    vr = VirtualVRPoseController(natural=True, rng=random.Random(seed), clips=player)
    vr.eye_height = EYE
    if fit is not None:
        vr.set_body_fit(fit)
    return vr


def run(vr, seconds, t=T0, act=None, hold=2.0):
    rows = []
    for k in range(int(round(seconds * HZ))):
        now = t + k / HZ
        if k == 0 and act:
            vr.current_action, vr.action_started, vr.action_until = act, now, now + hold
        rows.append(vr._poses_or_fallback(now))
    return rows


# ── a clip's resting head height is her own standing height ────────────────
# The recorded character stands 10 cm lower than its own standing height for the whole clip (knees a
# little bent, as actors do), with a small bounce on top. Her right wrist rides 20 cm under her eyes.
low = [frame(1.5 + 0.01 * math.sin(2 * math.pi * k / 60), rw=(0.22, 1.3 + 0.01 * math.sin(2 * math.pi * k / 60), 0.05))
       for k in range(121)]
idle = mc.Clip("low", 60, None, CLIP_EYE, low)
assert abs(idle.rest_eye - 1.5) < 1e-9, "where the clip's head rests"

code_made = [r[HEAD + 1] for r in run(controller(), 4.0)]
standing = statistics.median(code_made)
assert abs(standing - EYE) < 0.005, standing                    # her code-made standing height IS her eye height

body = controller(mc.ClipPlayer({"low": idle}, idle="low", actions={}))
rows = run(body, 5.5)[90:]                                      # past the cross-fade into the clip: two whole loops
assert body._clips.playing == "low"
heads = [r[HEAD + 1] for r in rows]
assert abs(statistics.median(heads) - EYE) < 0.001, (statistics.median(heads), EYE)  # not 10 cm down any more
assert abs(statistics.median(heads) - standing) < 0.005, "the clip rests at her code-made standing height"
assert max(heads) <= EYE + 1e-9, "she never rises above her standing height"
assert 0.0 < mc.DIP_KEPT <= 1.0
assert abs((EYE - min(heads)) - 0.01 * S * mc.DIP_KEPT) < 1e-4, "a small bounce is still there, and it returns to standing"
for r in rows:
    assert abs((r[RIGHT + 1] - r[HEAD + 1]) - (-0.2 * S)) < 1e-6, "her hands come up with her head"
    assert abs(r[HEAD]) < 1e-9 and abs(r[HEAD + 2]) < 1e-9

# the squat is the one action whose whole point is going down: its clip keeps its own height
down = [frame(1.6 - 0.3 * math.sin(math.pi * k / 120) ** 2) for k in range(121)]
squat = mc.Clip("down", 60, None, CLIP_EYE, down)
assert "squat_bounce" in mc.KEEP_HEIGHT_ACTIONS
body = controller(mc.ClipPlayer({"down": squat}, idle="-", actions={"squat_bounce": "down"}))
run(body, 1.0)
heads = [r[HEAD + 1] for r in run(body, 2.0, T0 + 1.0, act="squat_bounce")]
assert min(heads) < EYE - 0.25 * S, "her squat still goes all the way down"
# the same clip as anything else is levelled like any other clip
body = controller(mc.ClipPlayer({"down": squat}, idle="-", actions={"wave": "down"}))
run(body, 1.0)
heads = [r[HEAD + 1] for r in run(body, 2.0, T0 + 1.0, act="wave")]
assert max(heads) <= EYE + 1e-9 and min(heads) > EYE - 0.2 * S
print("resting height OK")


# ── a clip can carry the recorded arm's shape ──────────────────────────────
def arm_row(l_dir=(-1, 0, 0), l_ext=1.0, r_dir=(1, 0, 0), r_ext=1.0, r_finger=(1, 0, 0), r_thumb=(0, 1, 0)):
    return [*l_dir, l_ext, 1, 0, 0, 0, 1, 0, *r_dir, r_ext, *r_finger, *r_thumb]


UP_OUT = (0.8, 0.2, math.sqrt(1 - 0.68))                        # out to her right, a little up, forward
plain = mc.Clip("plain", 60, None, CLIP_EYE, [frame()] * 121)
assert not plain.has_arms and plain.arms_at(0.3) is None
shaped = mc.Clip("shaped", 60, None, CLIP_EYE, [frame()] * 121, arms=[arm_row(r_dir=UP_OUT, r_ext=0.6)] * 121)
assert shaped.has_arms
left, right = shaped.arms_at(0.3)
assert all(abs(a - b) < 1e-9 for a, b in zip(right[0], UP_OUT)) and abs(right[1] - 0.6) < 1e-9
assert left[0] == (-1.0, 0.0, 0.0) and left[1] == 1.0 and right[2] == (1.0, 0.0, 0.0) and right[3] == (0.0, 1.0, 0.0)
for bad in ([arm_row()] * 120, [arm_row()[:19]] * 121, [[float("nan")] * 20] * 121, "arms"):
    try:
        mc.Clip("bad", 60, None, CLIP_EYE, [frame()] * 121, arms=bad)
        raise AssertionError("a broken arms block must be refused")
    except ValueError:
        pass
with tempfile.TemporaryDirectory() as tmp:
    Path(tmp, "shaped.json").write_text(json.dumps({"name": "shaped", "fps": 60, "eye_height": CLIP_EYE, "frames": [frame()] * 121,
                                                   "arms": [arm_row(r_dir=UP_OUT, r_ext=0.6)] * 121}), encoding="utf-8")
    Path(tmp, "plain.json").write_text(json.dumps({"name": "plain", "fps": 60, "eye_height": CLIP_EYE, "frames": [frame()] * 121}), encoding="utf-8")
    found = mc.load_clips(tmp)
    assert found["shaped"].has_arms and not found["plain"].has_arms

# the player hands the shape on with how much of it is in the pose: None unless such a clip is playing
player = mc.ClipPlayer({"shaped": shaped, "plain": plain}, idle="plain", actions={"wave": "shaped"})
assert player.shape is None
base = [0.0, EYE, 0.0, 1.0, 0.0, 0.0, 0.0, -0.2, 1.1, -0.2, 1.0, 0.0, 0.0, 0.0, 0.2, 1.1, -0.2, 1.0, 0.0, 0.0, 0.0]
t = T0
for _ in range(60):
    t += 1 / HZ
    player.apply(base, t, action="", action_started=0.0, action_until=0.0, calm=True, eye_height=EYE)
assert player.playing == "plain" and player.shape is None, "a clip without the block gives no shape"
weights, start = [], t
for _ in range(60):
    t += 1 / HZ
    player.apply(base, t, action="wave", action_started=start, action_until=start + 2.0, calm=False, eye_height=EYE)
    weights.append(player.shape[0])
assert 0.0 < weights[0] < 0.1 and weights == sorted(weights) and weights[-1] == 1.0, "the shape fades in with the clip"
assert player.shape[1][1][1] == 0.6
weights = []
for _ in range(60):
    t += 1 / HZ
    player.apply(base, t, action="", action_started=0.0, action_until=0.0, calm=False, eye_height=EYE)
    weights.append(0.0 if player.shape is None else player.shape[0])
assert 0.9 < weights[0] < 1.0 and weights == sorted(weights, reverse=True) and weights[-1] == 0.0, "and fades out with it"
assert player.shape is None
print("arm shape in a clip OK")

# ── the body fit rebuilds that shape on her own arm ────────────────────────
REPORT = {
    "name": "Yumeka",
    "view_position": [0, 1.187, 0.0292],
    "bones": {"LeftUpperArm": [-0.0928, 1.0631, -0.0281], "RightUpperArm": [0.0928, 1.0631, -0.0281],
              "LeftLowerArm": [-0.2483, 1.057, -0.0356], "LeftHand": [-0.4157, 1.0584, -0.033]},
    "arm_length": 0.3232,
    "shoulder_half_width": 0.0928,
}
TORSO = {"slices": [{"y": y, "front": f, "back": b, "half_width": h, "points": 400} for y, f, b, h in (
    (0.603, 0.106, -0.076, 0.123), (0.65, 0.105, -0.144, 0.123), (0.698, 0.104, -0.134, 0.122),
    (0.745, 0.101, -0.125, 0.122), (0.793, 0.103, -0.12, 0.123), (0.84, 0.102, -0.091, 0.12),
    (0.888, 0.101, -0.059, 0.108), (0.935, 0.106, -0.066, 0.107), (0.982, 0.106, -0.084, 0.118),
    (1.03, 0.08, -0.092, 0.122), (1.077, 0.049, -0.09, 0.123))]}
YUMEKA = bf.from_unity_report(REPORT, torso=TORSO, head_half_width=0.0818)
HANDS = ((LEFT, -1.0), (RIGHT, 1.0))


def turn(q, v):
    w, x, y, z = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx)


def seen(pose, body, eye=EYE):
    """What VRChat makes of a streamed pose on `body`, per hand: (wrist from her shoulder, where her
    fingers point, where her thumb points), in her metres with z forward (as in test_vrchat_body_fit.py)."""
    s = bf.tracking_scale(body, eye)
    c, k = math.cos(math.radians(body.hand_pitch_deg)), math.sin(math.radians(body.hand_pitch_deg))
    out = []
    for off, side in HANDS:
        q = pose[off + 3:off + 7]
        forward, up = turn(q, (0.0, 0.0, -1.0)), turn(q, (0.0, 1.0, 0.0))
        wrist = [(pose[off + i] - pose[HEAD + i] - forward[i] * body.wrist_back) * s for i in range(3)]
        flip = lambda v: (v[0], v[1], -v[2])                          # noqa: E731
        wrist, forward, up = flip(wrist), flip(forward), flip(up)
        shoulder = (side * body.shoulder_half_width, -body.shoulder_drop, -body.shoulder_back)
        out.append((tuple(wrist[i] - shoulder[i] for i in range(3)),
                    tuple(forward[i] * c - up[i] * k for i in range(3)),
                    tuple(up[i] * c + forward[i] * k for i in range(3))))
    return out


def angle(a, b):
    d = sum(x * y for x, y in zip(a, b)) / (math.hypot(*a) * math.hypot(*b))
    return math.degrees(math.acos(max(-1.0, min(1.0, d))))


def hand(direction, ext, finger=(1, 0, 0), thumb=(0, 1, 0)):
    return (tuple(direction), ext, tuple(finger), tuple(thumb))


REST = hand((0.1, -0.99, 0.1), 0.97)
ARM = YUMEKA.arm_length
pose = list(base)

# no shape, or none of it in the pose: exactly what the fit does today
today = bf.fit_hands(pose, YUMEKA, EYE)
assert bf.fit_hands(pose, YUMEKA, EYE, arms=None) == today
assert bf.fit_hands(pose, YUMEKA, EYE, arms=(0.0, (REST, hand(UP_OUT, 0.6)))) == today

# her wrist goes where the recorded arm's shape puts it from HER shoulder, at the same share of HER arm
for ext in (0.5, 0.6, 0.9):
    got = seen(bf.fit_hands(pose, YUMEKA, EYE, arms=(1.0, (REST, hand(UP_OUT, ext)))), YUMEKA)[1][0]
    assert math.dist(got, [c * ext * ARM for c in UP_OUT]) < 1e-6, (ext, got)
    assert abs(math.hypot(*got) / ARM - ext) < 1e-6, "an arm that was half bent stays half bent"
# ... wherever the clip wrote the hand: its position is not scaled into the pose a second time
moved = list(pose)
moved[RIGHT:RIGHT + 3] = [0.5, 1.9, -0.6]
a = bf.fit_hands(pose, YUMEKA, EYE, arms=(1.0, (REST, hand(UP_OUT, 0.6))))
b = bf.fit_hands(moved, YUMEKA, EYE, arms=(1.0, (REST, hand(UP_OUT, 0.6))))
assert max(abs(x - y) for x, y in zip(a[RIGHT:RIGHT + 7], b[RIGHT:RIGHT + 7])) < 1e-9
# the left arm is the mirror image
mirror = hand((-UP_OUT[0], UP_OUT[1], UP_OUT[2]), 0.6, finger=(1, 0, 0), thumb=(0, 1, 0))
both = seen(bf.fit_hands(pose, YUMEKA, EYE, arms=(1.0, (mirror, hand(UP_OUT, 0.6)))), YUMEKA)
assert math.dist(both[0][0], (-both[1][0][0], both[1][0][1], both[1][0][2])) < 1e-6
# half of it in the pose: on the way between the two
half = seen(bf.fit_hands(pose, YUMEKA, EYE, arms=(0.5, (REST, hand(UP_OUT, 0.6)))), YUMEKA)[1][0]
full, none = seen(a, YUMEKA)[1][0], seen(today, YUMEKA)[1][0]
assert math.dist(half, [(x + y) / 2 for x, y in zip(full, none)]) < 1e-6

# a hand the recording holds in front of the face stays beside HER (much wider) face, within her reach
face = hand(bf._unit((-0.3, 0.9, 0.3), (0, 1, 0)), 0.7)
raw = [YUMEKA.shoulder_half_width + face[0][0] * 0.7 * ARM, -YUMEKA.shoulder_drop + face[0][1] * 0.7 * ARM]
assert abs(raw[0]) < YUMEKA.head_half_width and 0.0 < raw[1] < 0.1, "as recorded it would be over her eye"
got = seen(bf.fit_hands(pose, YUMEKA, EYE, arms=(1.0, (REST, face))), YUMEKA)[1][0]
assert YUMEKA.shoulder_half_width + got[0] >= YUMEKA.head_half_width + YUMEKA.clearance - 1e-6, got
assert math.hypot(*got) <= ARM + 1e-6 and got[1] > 0.1, "still a raised hand, and one she can reach"
print("arm shape on her body OK")

# ── the wrist waggle comes through, within a limit ─────────────────────────
still = seen(bf.fit_hands(pose, YUMEKA, EYE, arms=(1.0, (REST, hand(UP_OUT, 0.6)))), YUMEKA)[1]


def waggled(deg, weight=1.0):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    arms = (weight, (REST, hand(UP_OUT, 0.6, finger=(c, s, 0), thumb=(-s, c, 0))))     # fingers toward her thumb
    return seen(bf.fit_hands(pose, YUMEKA, EYE, arms=arms), YUMEKA)[1]


w20 = waggled(20)
assert abs(angle(w20[1], still[1]) - 20.0) < 0.5, angle(w20[1], still[1])
assert sum(a * b for a, b in zip(w20[1], still[2])) > 0.3, "toward her thumb, as recorded"
assert math.dist(w20[0], still[0]) < 1e-6, "her wrist stays where it is: only the hand turns"
assert abs(angle(waggled(-20)[1], w20[1]) - 40.0) < 1.0
assert angle(waggled(80)[1], still[1]) <= bf.WAGGLE_MAX_DEG + 0.5, "a wild wrist is held to the limit"
assert abs(angle(waggled(20, 0.5)[1], seen(bf.fit_hands(pose, YUMEKA, EYE, arms=(0.5, (REST, hand(UP_OUT, 0.6)))), YUMEKA)[1][1]) - 10.0) < 0.5
print("waggle OK")

# ── in her body ────────────────────────────────────────────────────────────
wave = mc.Clip("fitwave", 60, None, CLIP_EYE, [frame(rw=(0.2, 1.45, 0.1))] * 181, arms=[arm_row(r_dir=UP_OUT, r_ext=0.6)] * 181)
same = mc.Clip("oldwave", 60, None, CLIP_EYE, [frame(rw=(0.2, 1.45, 0.1))] * 181)


def waving(clip, fit, seed=5):
    vr = controller(mc.ClipPlayer({"w": clip}, idle="-", actions={"wave": "w"}) if clip else None, fit, seed)
    return run(vr, 1.0) + run(vr, 2.0, T0 + 1.0, act="wave", hold=3.0)


rows = waving(wave, YUMEKA)
got = seen(rows[-1], YUMEKA)[1][0]
assert math.dist(got, [c * 0.6 * ARM for c in UP_OUT]) < 1e-6, got           # her arm, the recorded shape
old = seen(waving(same, YUMEKA)[-1], YUMEKA)[1][0]
assert math.dist(old, got) > 0.03, "without the block the clip is fitted by position, as before"
assert waving(wave, None) == waving(same, None), "an avatar nobody measured: the clip plays as any other clip"
assert waving(wave, YUMEKA)[:60] == waving(None, YUMEKA)[:60], "nothing changes before the wave starts"
def biggest_step(rows):
    wrists = [seen(r, YUMEKA)[1][0] for r in rows]
    return max(math.dist(p, q) for p, q in zip(wrists, wrists[1:]))


print("  biggest wrist step per frame, her metres: with the shape", round(biggest_step(rows), 4),
      "| same clip without", round(biggest_step(waving(same, YUMEKA)), 4))
assert biggest_step(rows) < 1.2 * biggest_step(waving(same, YUMEKA)), "the cross-fade into and out of the shape does not jump"
print("in her body OK")

print("\nALL CLIP RETARGET CHECKS PASSED")
