"""Body fit (platforms/vrchat/body_fit.py): her hand targets rewritten for the avatar she wears.
Uses the real measurements of the short, big-headed avatar "Yumeka" (from the Unity bench reports) and her
real pose code, and looks at every pose the way VRChat does: the wrist sits behind the controller, the
fingers point below its axis, everything is scaled by arm span. No VRChat, no SteamVR, nothing streamed."""
import json
import math
import os
import random
import sys
import tempfile
from dataclasses import replace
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
TORSO = {"slices": [{"y": y, "front": f, "back": b, "half_width": h, "points": 400} for y, f, b, h in (
    (0.603, 0.106, -0.076, 0.123), (0.65, 0.105, -0.144, 0.123), (0.698, 0.104, -0.134, 0.122),
    (0.745, 0.101, -0.125, 0.122), (0.793, 0.103, -0.12, 0.123), (0.84, 0.102, -0.091, 0.12),
    (0.888, 0.101, -0.059, 0.108), (0.935, 0.106, -0.066, 0.107), (0.982, 0.106, -0.084, 0.118),
    (1.03, 0.08, -0.092, 0.122), (1.077, 0.049, -0.09, 0.123))]}
FACE_HALF = 0.0818
HEAD, LEFT, RIGHT = 0, 7, 14
HANDS = ((LEFT, -1.0), (RIGHT, 1.0))


def near(a, b, tol=1e-9):
    return abs(a - b) <= tol


def turn(q, v):
    """The vector v turned by the quaternion q = (w, x, y, z)."""
    w, x, y, z = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx)


def seen(pose, body, eye=EYE):
    """What VRChat makes of a streamed pose on `body`, per hand: (wrist from her shoulder, where her
    fingers point, where her thumb points), in her metres with z forward. The wrist is `wrist_back`
    behind the controller along its own axis, the fingers `hand_pitch_deg` below that axis, and
    everything around her head is scaled by her arm span."""
    s = bf.tracking_scale(body, eye)
    c, k = math.cos(math.radians(body.hand_pitch_deg)), math.sin(math.radians(body.hand_pitch_deg))
    out = []
    for off, side in HANDS:
        q = pose[off + 3:off + 7]
        forward, up = turn(q, (0.0, 0.0, -1.0)), turn(q, (0.0, 1.0, 0.0))
        wrist = [(pose[off + i] - pose[HEAD + i] - forward[i] * body.wrist_back) * s for i in range(3)]
        flip = lambda v: (v[0], v[1], -v[2])                          # stream -z forward -> her +z forward
        wrist, forward, up = flip(wrist), flip(forward), flip(up)
        shoulder = (side * body.shoulder_half_width, -body.shoulder_drop, -body.shoulder_back)
        out.append((tuple(wrist[i] - shoulder[i] for i in range(3)),
                    tuple(forward[i] * c - up[i] * k for i in range(3)),
                    tuple(up[i] * c + forward[i] * k for i in range(3))))
    return out


def reach(rel, body):
    return math.sqrt(sum(v * v for v in rel)) / body.arm_length


def in_torso(rel, body, side, margin):
    """Is this wrist (from her shoulder) closer than `margin` to her torso with clothes?"""
    y = body.eye_height - body.shoulder_drop + rel[1]
    rows = body.torso
    if not rows[0][0] <= y <= rows[-1][0]:
        return False
    low = max(r for r in rows if r[0] <= y)
    high = min(r for r in rows if r[0] >= y)
    t = 0.0 if high[0] == low[0] else (y - low[0]) / (high[0] - low[0])
    _, front, back, half = (a + (b - a) * t for a, b in zip(low, high))
    x = side * body.shoulder_half_width + rel[0]
    z = -body.shoulder_back + body.eye_forward + rel[2]               # from her root, like the slices
    return math.hypot(x / (half + margin), (z - (front + back) / 2.0) / ((front - back) / 2.0 + margin)) < 1.0 - 1e-6


# ── the switch ─────────────────────────────────────────────────────────────
assert bf.enabled()
os.environ["VRCHAT_BODY_FIT"] = "false"
assert not bf.enabled()
os.environ.pop("VRCHAT_BODY_FIT")
print("switch OK")

# ── the Unity reports become a fit file, and come back the same ────────────
Y = bf.from_unity_report(REPORT, TORSO, head_half_width=FACE_HALF)
assert Y.name == "Yumeka" and near(Y.eye_height, 1.187) and near(Y.arm_length, 0.3232)
assert near(Y.shoulder_half_width, 0.0928) and near(Y.shoulder_drop, 1.187 - 1.0631) and near(Y.shoulder_back, 0.0292 + 0.0281)
assert near(Y.upper_arm, 0.1558, 1e-4) and near(Y.eye_forward, 0.0292) and near(Y.head_half_width, FACE_HALF)
assert len(Y.torso) == 11 and Y.torso[0] == (0.603, 0.106, -0.076, 0.123) and Y.torso == tuple(sorted(Y.torso))
assert 8.0 <= Y.hang_out_deg <= 30.0
# VRChat sizes her by arm span, not by eye height: what she streams is shrunk more than her height suggests
assert 0.55 < bf.tracking_scale(Y, EYE) < 0.66 < Y.eye_height / EYE
assert near(bf.tracking_scale(replace(Y, tracking_scale=0.7), EYE), 0.7)          # ... unless the file says otherwise
BARE = bf.from_unity_report(REPORT)                                               # measured before torso and head were
assert BARE.torso == () and BARE.head_half_width == 0.0
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    path = bf.save(Y, "avtr_test-1", root)
    assert path == root / "avtr_test-1.json" and path.is_file()
    assert bf.load("avtr_test-1", root) == Y
    assert bf.load("avtr_someone-else", root) is None                # an avatar nobody measured
    assert bf.load("", root) is None and bf.load(None, root) is None
    assert bf.load("../avtr_test-1", root) is None                   # only plain avatar ids
    good = json.loads(path.read_text(encoding="utf-8"))
    # yesterday's file (five numbers and a name) still loads, with the defaults for everything new
    old = {k: good[k] for k in ("eye_height", "arm_length", "shoulder_half_width", "shoulder_drop", "shoulder_back", "name")}
    (root / "avtr_old.json").write_text(json.dumps(old), encoding="utf-8")
    assert bf.load("avtr_old", root) == replace(BARE, upper_arm=0.0, eye_forward=0.0)
    for i, junk in enumerate(["not json {", "[1, 2, 3]", "null", json.dumps({"name": "x"}),
                              json.dumps({**good, "arm_length": 0}), json.dumps({**good, "arm_length": -0.3}),
                              json.dumps({**good, "eye_height": "tall"}), json.dumps({**good, "eye_height": float("nan")}),
                              json.dumps({**good, "shoulder_half_width": 1e9}), json.dumps({**good, "arm_length": True}),
                              json.dumps({**good, "eye_height": float("inf")}), json.dumps({**good, "torso": [[1, 2, 3]]}),
                              json.dumps({**good, "torso": "wide"}), json.dumps({**good, "wrist_back": 9}),
                              json.dumps({**good, "upper_arm": 0.5}), json.dumps({**good, "hand_pitch_deg": "steep"})]):
        (root / f"avtr_junk-{i}.json").write_text(junk, encoding="utf-8")
        assert bf.load(f"avtr_junk-{i}", root) is None, junk         # never raises, never half a body
    (root / "avtr_dir.json").mkdir()
    assert bf.load("avtr_dir", root) is None
    # numbers corrected by hand after a look in VRChat survive measuring the avatar again
    assert bf.hand_corrections("avtr_test-1", root) == {} and bf.hand_corrections("avtr_nobody", root) == {}
    bf.save(replace(Y, wrist_back=0.18, tracking_scale=0.64), "avtr_test-1", root)
    kept = bf.hand_corrections("avtr_test-1", root)
    assert kept == {"wrist_back": 0.18, "tracking_scale": 0.64}
    again = bf.from_unity_report(REPORT, TORSO, kept, FACE_HALF)
    assert again == replace(Y, wrist_back=0.18, tracking_scale=0.64)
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
        before = list(p)
        for body in (Y, BARE):
            q = bf.fit_hands(p, body, EYE)
            assert p == before, "the pose handed in is not changed"
            assert len(q) == n and all(math.isfinite(v) for v in q)
            for i in list(range(0, 7)) + list(range(21, n)):
                assert q[i] == p[i], f"float {i} (her head or a stick) must pass through untouched"
            for off in (LEFT, RIGHT):
                assert q[off:off + 3] != p[off:off + 3]
                assert near(sum(v * v for v in q[off + 3:off + 7]), 1.0, 1e-9), "a hand rotation is a unit quaternion"
assert bf.fit_hands([0.0] * 6, Y, EYE) == [0.0] * 6                   # not a pose: handed back as it is
for bad_eye in (0.0, -1.0, float("nan"), float("inf")):
    p = random_pose()
    assert bf.fit_hands(p, Y, bad_eye) == p                           # no height to scale by: leave the pose alone
print("pass-through OK")

# ── mirror images stay mirror images ───────────────────────────────────────
for _ in range(50):
    p = random_pose()
    for i, sign in ((0, -1.0), (1, 1.0), (2, 1.0)):
        p[RIGHT + i] = p[HEAD + i] + sign * (p[LEFT + i] - p[HEAD + i])
    q = bf.fit_hands(p, Y, EYE)
    assert near(q[RIGHT] - q[HEAD], -(q[LEFT] - q[HEAD]), 1e-9)
    assert near(q[RIGHT + 1], q[LEFT + 1], 1e-9) and near(q[RIGHT + 2], q[LEFT + 2], 1e-9)
    (lw, lf, lt), (rw, rf, rt) = seen(q, Y)
    for left, right in ((lw, rw), (lf, rf), (lt, rt)):                # wrist, fingers and thumb, as VRChat sees them
        assert near(left[0], -right[0], 1e-9) and near(left[1], right[1], 1e-9) and near(left[2], right[2], 1e-9)
print("mirror OK")

# ── what VRChat does with a controller is data: correcting it moves the controller, not her hand ──
for _ in range(50):
    p = random_pose()
    base = seen(bf.fit_hands(p, Y, EYE), Y)
    for other in (replace(Y, wrist_back=0.05), replace(Y, hand_pitch_deg=30.0), replace(Y, wrist_back=0.3, hand_pitch_deg=80.0)):
        q = bf.fit_hands(p, other, EYE)
        assert q[LEFT:LEFT + 7] != bf.fit_hands(p, Y, EYE)[LEFT:LEFT + 7]
        for (w0, f0, t0), (w1, f1, t1) in zip(base, seen(q, other)):
            assert all(near(a, b, 1e-9) for a, b in zip(w0 + f0 + t0, w1 + f1 + t1))
print("controller model OK")


# ── her real poses, as VRChat shows them on Yumeka ─────────────────────────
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
ARM = Y.arm_length

# her idle: as written, the arms are folded up with the elbows behind her; fitted, they hang
written = sample("idle")
for row in written[::20]:
    for (rel, fingers, thumb), (_, side) in zip(seen(row, Y), HANDS):
        assert reach(rel, Y) < 0.75 and in_torso(rel, Y, side, 0.02), "the problem this fixes: her resting arm is folded, the wrist in her side"
        assert fingers[1] > -0.75, "... and the hand does not hang with it"
for row in written[::5]:
    for (rel, fingers, thumb), (_, side) in zip(seen(bf.fit_hands(row, Y, EYE), Y), HANDS):
        assert 0.90 <= reach(rel, Y) <= 1.0, reach(rel, Y)                       # an elbow bent softly, not folded, not locked
        assert rel[1] < -0.85 * ARM, "her hand is down by her thigh"
        assert side * rel[0] > 0.03 and rel[2] > 0.0, "a little out from her side and a little forward"
        assert not in_torso(rel, Y, side, Y.clearance)
        assert fingers[1] < -0.8, "the hand hangs with the arm"
        assert side * thumb[0] < 0.0 and thumb[2] > 0.5, "thumb forward: palms face her thighs"
print("idle OK")

worst_turn = 0.0
beside = {"fitted": [], "bare": []}
for act in ACTIONS:
    rows = sample(act)
    fitted_rows = [bf.fit_hands(p, Y, EYE) for p in rows]
    views = [seen(q, Y) for q in fitted_rows]
    for q, view in zip(fitted_rows, views):
        for (rel, fingers, thumb), (_, side) in zip(view, HANDS):
            assert not in_torso(rel, Y, side, Y.clearance), (act, rel)           # never in her body or her clothes
            # a hand low behind her shoulder never folds the elbow out behind her back
            if rel[2] < -0.15 * ARM and rel[1] < -0.5 * ARM:
                assert reach(rel, Y) > 0.92, (act, rel)
            # her hand continues the forearm of an arm whose elbow is below it, never above
            pole, forearm = bf.natural_arm(Y, rel, side)
            assert sum(a * b for a, b in zip(fingers, forearm)) > 0.9999, (act, fingers, forearm)
            assert sum(a * b for a, b in zip(thumb, pole)) < -0.3, (act, thumb, pole)            # thumb on the inside of the elbow
            assert pole[1] < 0.05 and side * pole[0] > -0.05, (act, pole)        # ... and never across her body
            if rel[1] < -0.8 * ARM:
                assert pole[2] < -0.5, (act, pole)                               # a hanging arm bends backward, like a person's
    # nothing jerks: frame to frame her hand moves and turns only a little
    for (p0, q0), (p1, q1) in zip(zip(rows, fitted_rows), zip(rows[1:], fitted_rows[1:])):
        d_head = math.dist(p0[HEAD:HEAD + 3], p1[HEAD:HEAD + 3])
        for off in (LEFT, RIGHT):
            d_hand = math.dist(p0[off:off + 3], p1[off:off + 3])
            d_new = math.dist(q0[off:off + 3], q1[off:off + 3])
            assert d_new <= 4.0 * (d_hand + d_head) + 0.02, (act, d_new, d_hand, d_head)
            dot = abs(sum(a * b for a, b in zip(q0[off + 3:off + 7], q1[off + 3:off + 7])))
            worst_turn = max(worst_turn, math.degrees(2.0 * math.acos(min(1.0, dot))))
    if act == "wave":
        for p in rows[60:]:
            beside["fitted"].append(seen(bf.fit_hands(p, Y, EYE), Y)[1][0][0] + Y.shoulder_half_width)
            beside["bare"].append(seen(bf.fit_hands(p, replace(Y, head_half_width=0.0), EYE), Y)[1][0][0] + Y.shoulder_half_width)
assert worst_turn < 30.0, worst_turn
# a wave is beside her big head, not in front of her face
assert min(beside["fitted"]) > FACE_HALF + 0.03 > min(beside["bare"]), (min(beside["fitted"]), min(beside["bare"]))
print(f"real poses OK ({len(ACTIONS)} poses; the fastest a hand turns is {worst_turn:.1f} degrees a frame)")

# her other resting poses: hands in front stay in front of her, hands behind hang behind her hips
front = seen(bf.fit_hands([0.0, EYE, 0.0, 1, 0, 0, 0,
                           -0.05, EYE - 0.58, -0.22, 1, 0, 0, 0, 0.05, EYE - 0.58, -0.22, 1, 0, 0, 0], Y, EYE), Y)
for (rel, fingers, thumb), (_, side) in zip(front, HANDS):
    assert side * rel[0] < -0.03 and rel[2] > 0.12 and 0.8 < reach(rel, Y) < 0.99, (rel, reach(rel, Y))
behind = seen(bf.fit_hands([0.0, EYE, 0.0, 1, 0, 0, 0,
                            -0.08, EYE - 0.56, 0.08, 1, 0, 0, 0, 0.08, EYE - 0.56, 0.08, 1, 0, 0, 0], Y, EYE), Y)
for (rel, fingers, thumb), (_, side) in zip(behind, HANDS):
    assert rel[2] < 0.0 and reach(rel, Y) > 0.8 and not in_torso(rel, Y, side, Y.clearance), (rel, reach(rel, Y))
print("resting poses OK")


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
assert all(w[:7] == p[:7] and w[21:] == p[21:] for w, p in zip(worn, plain)), "her head and her walking are never touched"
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

# ── the command that makes a fit file from the Unity reports ───────────────
import importlib.util  # noqa: E402
spec = importlib.util.spec_from_file_location("avatar_fit_from_unity", Path(__file__).resolve().parents[1] / "scripts" / "avatar_fit_from_unity.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
with tempfile.TemporaryDirectory() as tmp:
    report_path = Path(tmp) / "Yumeka_report.json"
    report_path.write_text("\ufeff" + json.dumps(REPORT), encoding="utf-8")       # Unity writes a byte-order mark
    torso_path = Path(tmp) / "Yumeka_torso.json"
    torso_path.write_text("\ufeff" + json.dumps(TORSO), encoding="utf-8")
    head_path = Path(tmp) / "solved.json"
    head_path.write_text("\ufeff" + json.dumps({"head_half_width": FACE_HALF, "poses": []}), encoding="utf-8")
    builtins.print = lambda *a, **k: None
    try:
        assert tool.main([str(report_path), "avtr_bare", "--out", tmp]) == 0
        assert tool.main([str(report_path), "avtr_from-tool", "--torso", str(torso_path), "--head", str(head_path), "--out", tmp]) == 0
        assert tool.main([str(Path(tmp) / "missing.json"), "avtr_from-tool", "--out", tmp]) == 1
        assert tool.main([str(report_path), "avtr_from-tool", "--torso", str(Path(tmp) / "missing.json"), "--out", tmp]) == 1
        assert tool.main([str(report_path), "not an id!", "--out", tmp]) == 1
        assert bf.load("avtr_bare", Path(tmp)) == BARE and bf.load("avtr_from-tool", Path(tmp)) == Y
        # measuring her again keeps what was corrected by hand, unless told to start over
        bf.save(replace(Y, hand_pitch_deg=50.0), "avtr_from-tool", Path(tmp))
        assert tool.main([str(report_path), "avtr_from-tool", "--torso", str(torso_path), "--head", str(head_path), "--out", tmp]) == 0
        assert bf.load("avtr_from-tool", Path(tmp)) == replace(Y, hand_pitch_deg=50.0)
        assert tool.main([str(report_path), "avtr_from-tool", "--torso", str(torso_path), "--head", str(head_path), "--out", tmp, "--fresh"]) == 0
        assert bf.load("avtr_from-tool", Path(tmp)) == Y
    finally:
        builtins.print = real_print
print("fit tool OK")

# ── she asks for the fit at start-up and every time VRChat reports a new avatar ──
source = (Path(__file__).resolve().parents[1] / "platforms" / "vrchat" / "vrchat_luna.py").read_text(encoding="utf-8")
assert "body_fit.wear(avatar_id" in source and "self.avatar.on_avatar_change(fit_body)" in source
assert "fit_body(startup_avatar_id())" in source
print("wiring OK")

print("ALL BODY FIT CHECKS PASSED")
