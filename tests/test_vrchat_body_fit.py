"""Body fit (platforms/vrchat/body_fit.py): her hand positions adapted to the arms of the avatar she wears.
Uses the real measurements of the short-armed avatar "Yumeka" (from the Unity bench report) and her real
pose code. No VRChat, no SteamVR, nothing streamed."""
import json
import math
import os
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["VRCHAT_UNITY_CLIPS"] = "false"
os.environ.pop("VRCHAT_BODY_FIT", None)
from platforms.vrchat import body_fit as bf  # noqa: E402
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402
import luna.brain as brain  # noqa: E402

EYE = 1.568                      # the height her poses are streamed at on this machine's settings
T0 = 500.0
# What the Unity bench measured on Yumeka (metres; x right, y up, z forward)
REPORT = {
    "name": "Yumeka",
    "view_position": [0, 1.187, 0.0292],
    "bones": {"LeftUpperArm": [-0.0928, 1.0631, -0.0281], "RightUpperArm": [0.0928, 1.0631, -0.0281],
              "LeftLowerArm": [-0.2483, 1.057, -0.0356], "LeftHand": [-0.4157, 1.0584, -0.033]},
    "arm_length": 0.3232,
    "shoulder_half_width": 0.0928,
}
HEAD, LEFT, RIGHT = 0, 7, 14


def near(a, b, tol=1e-9):
    return abs(a - b) <= tol


def reach(pose, body, eye=EYE):
    """How far each hand is from its shoulder, as a fraction of the arm, worked out the way VRChat sees it:
    the streamed pose is shrunk to the avatar's eye height, then measured in the avatar's own metres."""
    s = body.eye_height / eye
    out = []
    for off, side in ((LEFT, -1.0), (RIGHT, 1.0)):
        rel = [(pose[off + i] - pose[HEAD + i]) * s for i in range(3)]
        rel[2] = -rel[2]                                           # stream -z forward -> avatar +z forward
        shoulder = (side * body.shoulder_half_width, -body.shoulder_drop, -body.shoulder_back)
        out.append(math.dist(rel, shoulder) / body.arm_length)
    return out


# ── the body her poses were written for, and the switch ────────────────────
R = bf.REFERENCE
assert (R.eye_height, R.arm_length, R.shoulder_half_width, R.shoulder_drop, R.shoulder_back) == (1.568, 0.52, 0.17, 0.20, 0.03)
assert bf.enabled()
os.environ["VRCHAT_BODY_FIT"] = "false"
assert not bf.enabled()
os.environ.pop("VRCHAT_BODY_FIT")
print("reference body OK")

# ── the Unity report becomes a fit file, and comes back the same ───────────
Y = bf.from_unity_report(REPORT)
assert Y.name == "Yumeka" and near(Y.eye_height, 1.187) and near(Y.arm_length, 0.3232)
assert near(Y.shoulder_half_width, 0.0928) and near(Y.shoulder_drop, 1.187 - 1.0631) and near(Y.shoulder_back, 0.0292 + 0.0281)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    path = bf.save(Y, "avtr_test-1", root)
    assert path == root / "avtr_test-1.json" and path.is_file()
    assert bf.load("avtr_test-1", root) == Y
    assert bf.load("avtr_someone-else", root) is None                # an avatar nobody measured
    assert bf.load("", root) is None and bf.load(None, root) is None
    assert bf.load("../avtr_test-1", root) is None                   # only plain avatar ids
    good = json.loads(path.read_text(encoding="utf-8"))
    for i, junk in enumerate(["not json {", "[1, 2, 3]", "null", json.dumps({"name": "x"}),
                              json.dumps({**good, "arm_length": 0}), json.dumps({**good, "arm_length": -0.3}),
                              json.dumps({**good, "eye_height": "tall"}), json.dumps({**good, "eye_height": float("nan")}),
                              json.dumps({**good, "shoulder_half_width": 1e9}), json.dumps({**good, "arm_length": True}),
                              json.dumps({**good, "eye_height": float("inf")})]):
        (root / f"avtr_junk-{i}.json").write_text(junk, encoding="utf-8")
        assert bf.load(f"avtr_junk-{i}", root) is None, junk         # never raises, never half a body
    (root / "avtr_dir.json").mkdir()
    assert bf.load("avtr_dir", root) is None
for bad in ({}, {"view_position": [0, 1.2, 0]}, {**REPORT, "arm_length": 0}, {**REPORT, "bones": {}}, None, []):
    try:
        bf.from_unity_report(bad)
        raise AssertionError(f"a report without the measurements must be refused: {bad!r}")
    except ValueError:
        pass
print("fit files OK")

# ── fit_hands: what moves and what never does ──────────────────────────────
rng = random.Random(4)


def random_pose(n=25):
    p = [rng.uniform(-1, 1) for _ in range(n)]
    p[1] = EYE + rng.uniform(-0.3, 0.05)
    return p


for n in (21, 25):
    for _ in range(50):
        p = random_pose(n)
        same = bf.fit_hands(p, R, EYE)
        assert len(same) == n and all(near(a, b) for a, b in zip(same, p)), "the reference body changes nothing"
        other_height = bf.fit_hands(p, R, 1.40)
        assert all(near(a, b) for a, b in zip(other_height, p)), "nor at another streamed height"
        before = list(p)
        q = bf.fit_hands(p, Y, EYE)
        assert p == before, "the pose handed in is not changed"
        assert len(q) == n
        for i in list(range(0, 7)) + list(range(10, 14)) + list(range(17, n)):
            assert q[i] == p[i], f"float {i} (head, a rotation or a stick) must pass through untouched"
        assert q[LEFT:LEFT + 3] != p[LEFT:LEFT + 3] and q[RIGHT:RIGHT + 3] != p[RIGHT:RIGHT + 3]
assert bf.fit_hands([0.0] * 6, Y, EYE) == [0.0] * 6                   # not a pose: handed back as it is
for bad_eye in (0.0, -1.0, float("nan"), float("inf")):
    p = random_pose()
    assert bf.fit_hands(p, Y, bad_eye) == p                           # no height to scale by: leave the pose alone
print("pass-through OK")

# ── by hand: shoulder goes to shoulder, full reach goes to full reach ──────
head = [0.1, EYE - 0.02, -0.05]
pose = head + [1, 0, 0, 0] + [0.0] * 14
ref_scale = EYE / R.eye_height
for off, side in ((LEFT, -1.0), (RIGHT, 1.0)):
    pose[off + 0] = head[0] + side * R.shoulder_half_width * ref_scale    # a hand exactly on the reference shoulder
    pose[off + 1] = head[1] - R.shoulder_drop * ref_scale
    pose[off + 2] = head[2] + R.shoulder_back * ref_scale
fitted = bf.fit_hands(pose, Y, EYE)
assert all(near(v, 0.0, 1e-9) for v in reach(fitted, Y)), reach(fitted, Y)
for off in (LEFT, RIGHT):
    pose[off + 2] -= R.arm_length * ref_scale                         # ... now straight forward at full reach
fitted = bf.fit_hands(pose, Y, EYE)
assert all(near(v, 1.0, 1e-9) for v in reach(pose, R)) and all(near(v, 1.0, 1e-9) for v in reach(fitted, Y))
assert all(v > 1.2 for v in reach(pose, Y)), "without the fit the same hand is far past her wrist"
# her shoulders are narrower: a hand resting on a shoulder ends up closer to the middle, and stays in front or behind
assert abs(fitted[RIGHT] - head[0]) < abs(pose[RIGHT] - head[0])
print("geometry OK")

# ── mirror images stay mirror images ───────────────────────────────────────
for _ in range(50):
    p = random_pose()
    for i, sign in ((0, -1.0), (1, 1.0), (2, 1.0)):
        p[RIGHT + i] = p[HEAD + i] + sign * (p[LEFT + i] - p[HEAD + i])
    q = bf.fit_hands(p, Y, EYE)
    assert near(q[RIGHT] - q[HEAD], -(q[LEFT] - q[HEAD]), 1e-9)
    assert near(q[RIGHT + 1], q[LEFT + 1], 1e-9) and near(q[RIGHT + 2], q[LEFT + 2], 1e-9)
print("mirror OK")


# ── her real poses: every one that fitted the reference body now fits Yumeka ──
def sample(act, frames=180, seed=3):
    """Rows of the raw pose for one gesture (or her idle), after a second of standing."""
    vr = VirtualVRPoseController(natural=True, rng=random.Random(seed))
    vr.eye_height = EYE
    for k in range(60):
        vr._compute_poses(T0 + k / 60.0)
    begin = T0 + 1.0
    if act != "idle":
        vr.current_action, vr.action_started, vr.action_until = act, begin, begin + 3.0
    return [vr._compute_poses(begin + k / 60.0) for k in range(frames)]


ACTIONS = ["idle"] + sorted(brain.VALID_ACTIONS)
assert len(ACTIONS) >= 30
k_arm = (Y.arm_length / Y.eye_height) / (R.arm_length / R.eye_height)
assert 0.7 < k_arm < 0.9
over_ref, over_raw, over_fit = set(), set(), set()
for act in ACTIONS:
    rows = sample(act)
    fitted_rows = [bf.fit_hands(p, Y, EYE) for p in rows]
    n = len(rows) * 2
    out_ref = out_raw = out_fit = 0
    for p, q in zip(rows, fitted_rows):
        on_ref, raw_on_y, fit_on_y = reach(p, R), reach(p, Y), reach(q, Y)
        for a, b in zip(on_ref, fit_on_y):
            assert near(a, b, 1e-6), (act, a, b)                      # the same share of her arm, hand by hand
        out_ref += sum(v > 1.0 for v in on_ref)
        out_raw += sum(v > 1.0 for v in raw_on_y)
        out_fit += sum(v > 1.0 for v in fit_on_y)
    if out_ref / n > 0.05:
        over_ref.add(act)
    if out_raw / n > 0.05:
        over_raw.add(act)
    if out_fit / n > 0.05:
        over_fit.add(act)
    # nothing jerks: a hand moves no more per frame than her hand and head did between them
    for (p0, q0), (p1, q1) in zip(zip(rows, fitted_rows), zip(rows[1:], fitted_rows[1:])):
        d_head = math.dist(p0[HEAD:HEAD + 3], p1[HEAD:HEAD + 3])
        for off in (LEFT, RIGHT):
            d_hand = math.dist(p0[off:off + 3], p1[off:off + 3])
            d_new = math.dist(q0[off:off + 3], q1[off:off + 3])
            assert d_new <= k_arm * d_hand + (1.0 - k_arm) * d_head + 1e-9, (act, d_new, d_hand, d_head)
assert len(over_raw) >= 12, f"the problem this fixes: unfitted, {len(over_raw)} poses overstretch her arms"
assert {"wave", "cheer", "hug", "sassy_react", "shrug_big"} <= over_raw, sorted(over_raw)   # everyday gestures, not just reaching ones
assert over_fit == over_ref, (sorted(over_fit - over_ref), sorted(over_ref - over_fit))
assert over_ref <= {"boop", "high_five", "point", "stick"}, sorted(over_ref)   # only the poses that reach out on purpose
print(f"real poses OK ({len(over_raw)} of {len(ACTIONS)} overstretched before, {len(over_fit)} after: {sorted(over_fit)})")


# ── the controller: fitted last, and exactly as before when there is no fit ──
def stream(setup, frames=240, act="wave"):
    vr = VirtualVRPoseController(natural=True, rng=random.Random(9))
    vr.eye_height = EYE
    setup(vr)
    rows = []
    for k in range(frames):
        t = T0 + k / 60.0
        if k == 60:
            vr.current_action, vr.action_started, vr.action_until = act, t, t + 2.0
        rows.append(vr._poses_or_fallback(t))
    return rows, vr


plain, _ = stream(lambda vr: None)
none_set, _ = stream(lambda vr: vr.set_body_fit(None))
assert none_set == plain, "no fit: the stream is exactly what it was"
os.environ["VRCHAT_BODY_FIT"] = "false"
switched_off, vr_off = stream(lambda vr: vr.set_body_fit(Y))
os.environ.pop("VRCHAT_BODY_FIT")
assert switched_off == plain and vr_off.body_fit is None, "VRCHAT_BODY_FIT=false: exactly the old stream"
worn, vr_on = stream(lambda vr: vr.set_body_fit(Y))
assert vr_on.body_fit == Y
assert worn != plain
assert worn == [bf.fit_hands(p, Y, EYE) for p in plain], "the fit is the last step, on top of the same movement"
reference_worn, _ = stream(lambda vr: vr.set_body_fit(R))
assert all(near(a, b) for p, q in zip(reference_worn, plain) for a, b in zip(p, q))
taken_off, vr_swap = stream(lambda vr: vr.set_body_fit(Y))
vr_swap.set_body_fit(None)                                           # she switched to an avatar nobody measured
assert vr_swap.body_fit is None

# a fault in the fit never freezes her body: it is switched off and the pose goes out unfitted
real_fit_hands, said = bf.fit_hands, []


def broken(*a, **k):
    raise ZeroDivisionError("boom")


import builtins  # noqa: E402
real_print = builtins.print
builtins.print = lambda *a, **k: said.append(" ".join(str(x) for x in a))
bf.fit_hands = broken
try:
    faulty, vr_faulty = stream(lambda vr: vr.set_body_fit(Y))
finally:
    bf.fit_hands = real_fit_hands
    builtins.print = real_print
assert faulty == plain and vr_faulty.body_fit is None
assert sum("body fit" in s for s in said) == 1, said
print("controller OK")


# ── wearing an avatar: the fit follows the avatar she switches to ───────────
class Tracker:
    def __init__(self):
        self.fits = []

    def set_body_fit(self, fit):
        self.fits.append(fit)


with tempfile.TemporaryDirectory() as tmp:
    root, tr, said = Path(tmp), Tracker(), []
    bf.save(Y, "avtr_yumeka", root)
    assert bf.wear("avtr_yumeka", tr, root=root, out=said.append) == Y
    assert tr.fits == [Y] and len(said) == 1 and "Yumeka" in said[0] and "0.32" in said[0], said
    assert bf.wear("avtr_public-one", tr, root=root, out=said.append) is None
    assert tr.fits == [Y, None] and len(said) == 1, "an avatar nobody measured: her standard poses, and no line"
    assert bf.wear("avtr_yumeka", None, root=root, out=said.append) is None      # Desktop mode: no pose stream
    os.environ["VRCHAT_BODY_FIT"] = "false"
    assert bf.wear("avtr_yumeka", tr, root=root, out=said.append) is None and tr.fits[-1] is None
    os.environ.pop("VRCHAT_BODY_FIT")

    class Broken:
        def set_body_fit(self, fit):
            raise RuntimeError("gone")

    assert bf.wear("avtr_yumeka", Broken(), root=root, out=said.append) is None   # never raises into her main loop
print("wearing OK")

# ── the command that makes a fit file from the Unity report ────────────────
import importlib.util  # noqa: E402
spec = importlib.util.spec_from_file_location("avatar_fit_from_unity", Path(__file__).resolve().parents[1] / "scripts" / "avatar_fit_from_unity.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
with tempfile.TemporaryDirectory() as tmp:
    report_path = Path(tmp) / "Yumeka_report.json"
    report_path.write_text("\ufeff" + json.dumps(REPORT), encoding="utf-8")       # Unity writes a byte-order mark
    builtins.print = lambda *a, **k: None
    try:
        assert tool.main([str(report_path), "avtr_from-tool", "--out", tmp]) == 0
        assert tool.main([str(Path(tmp) / "missing.json"), "avtr_from-tool", "--out", tmp]) == 1
        assert tool.main([str(report_path), "not an id!", "--out", tmp]) == 1
    finally:
        builtins.print = real_print
    assert bf.load("avtr_from-tool", Path(tmp)) == Y
print("fit tool OK")

# ── she asks for the fit at start-up and every time VRChat reports a new avatar ──
source = (Path(__file__).resolve().parents[1] / "platforms" / "vrchat" / "vrchat_luna.py").read_text(encoding="utf-8")
assert "body_fit.wear(avatar_id" in source and "self.avatar.on_avatar_change(fit_body)" in source
assert "fit_body(startup_avatar_id())" in source
print("wiring OK")

print("ALL BODY FIT CHECKS PASSED")
