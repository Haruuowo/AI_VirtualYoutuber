"""Motion-capture clips (platforms/vrchat/motion_clips.py): loading, Unity -> stream conversion, cross-fades. No VRChat."""
import contextlib
import io
import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("VRCHAT_UNITY_CLIPS", None)
os.environ.pop("VRCHAT_CLIP_HAND_PITCH", None)
from platforms.vrchat import motion_clips as mc  # noqa: E402
from platforms.vrchat.vr_tracker import euler_deg_to_quat  # noqa: E402

T0 = 500.0
HZ = 60.0
IDENT = (1.0, 0.0, 0.0, 0.0)
HEAD_Q, L_Q, R_Q = slice(3, 7), slice(10, 14), slice(17, 21)
POS = (0, 1, 2, 7, 8, 9, 14, 15, 16)
L_Y, R_Y = 8, 15


def sind(deg):
    return math.sin(math.radians(deg))


def cosd(deg):
    return math.cos(math.radians(deg))


def frame(eye=(0.0, 1.6, 0.0), fwd=(0, 0, 1), up=(0, 1, 0), lw=(-0.25, 1.0, 0.2), lf=(0, 0, 1), lp=(1, 0, 0),
          rw=(0.25, 1.0, 0.2), rf=(0, 0, 1), rp=(-1, 0, 0)):
    """One exported frame in UNITY space (+z forward): a character standing straight, hands in front."""
    return [float(v) for part in (eye, fwd, up, lw, lf, lp, rw, rf, rp) for v in part]


def write(folder, stem, frames, fps=60.0, eye_height=1.6, drop=(), **over):
    data = {"name": stem.replace("_", " ").title(), "source": "synthetic", "fps": fps,
            "length": (len(frames) - 1) / fps if fps else 0.0, "eye_height": eye_height, "top_height": eye_height + 0.11,
            "arm_length": 0.52, "shoulder_half_width": 0.17, "shoulder_height": 1.42,
            "layout": "eye, head_forward, head_up, l wrist, l finger, l palm, r wrist, r finger, r palm",
            "frames": frames}
    data.update(over)
    for key in drop:
        del data[key]
    path = Path(folder) / f"{stem}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def pose(head_q=IDENT, l_q=euler_deg_to_quat(20, 10, -5), r_q=euler_deg_to_quat(15, -12, 8)):
    """What the procedural code would stream: head at 1.5 m, hands low in front, hands not at identity."""
    return [0.0, 1.5, 0.0, *head_q, -0.22, 1.05, -0.18, *l_q, 0.22, 1.05, -0.18, *r_q]


def step(player, floats, t, action="idle", started=0.0, until=0.0, calm=False, eye=1.5):
    return player.apply(floats, t, action=action, action_started=started, action_until=until,
                        calm=calm, eye_height=eye)


def run(player, floats, t, seconds, **kw):
    """Steps at 60 Hz from t for `seconds`; returns (last output, time of that last frame)."""
    out = None
    for k in range(int(round(seconds * HZ)) + 1):
        now = t + k / HZ
        out = step(player, floats, now, **kw)
    return out, now


def same_rot(a, b, tol=1e-6):
    """Two quaternions are the same rotation (q and -q are)."""
    return min(max(abs(x - y) for x, y in zip(a, b)), max(abs(x + y) for x, y in zip(a, b))) < tol


def qlen(q):
    return math.sqrt(sum(v * v for v in q))


def turn_deg(a, b):
    """The angle between two rotations."""
    return 2 * math.degrees(math.acos(min(1.0, abs(sum(x * y for x, y in zip(a, b))))))


def finite(out, n=21):
    return len(out) == n and all(math.isfinite(v) for v in out)


tmp = tempfile.TemporaryDirectory()
ROOT = Path(tmp.name)

# ── 1. The switch: off unless asked for ──────────────────────────────────────────────────────────
assert mc.enabled() is False
os.environ["VRCHAT_UNITY_CLIPS"] = "true"
assert mc.enabled() is True
os.environ["VRCHAT_UNITY_CLIPS"] = "false"
assert mc.enabled() is False
os.environ.pop("VRCHAT_UNITY_CLIPS")
assert mc.CLIP_DIR == Path(__file__).resolve().parents[1] / "data" / "motion_clips"
print("switch OK")

# ── 2. Loading: key = file stem, a missing folder is empty, a bad file is skipped and says so once ──
std = ROOT / "std"
std.mkdir()
# idle: hands a bit higher than her procedural pose, a slow sway of the left wrist, a small nod
write(std, "happy_idle", [frame(lw=(-0.3, 1.3, 0.3), rw=(0.3, 1.3, 0.3)),
                          frame(lw=(-0.3, 1.5, 0.3), rw=(0.3, 1.3, 0.3),
                                fwd=(0, sind(6), cosd(6)), up=(0, cosd(6), -sind(6)))], fps=1.0)
# wave: 0.5 s long, the right wrist rises 1.2 -> 1.6
write(std, "waving", [frame(rw=(0.3, 1.2, 0.2)), frame(rw=(0.3, 1.6, 0.2))], fps=2.0)
clips = mc.load_clips(std)
assert sorted(clips) == ["happy_idle", "waving"], sorted(clips)
idle = clips["happy_idle"]
assert (idle.name, idle.fps, idle.length, idle.eye_height) == ("Happy Idle", 1.0, 1.0, 1.6)
assert clips["waving"].length == 0.5
assert mc.load_clips(ROOT / "no_such_folder") == {}
assert mc.load_clips(std / "happy_idle.json") == {}, "a file is not a folder of clips"

bad = ROOT / "bad"
bad.mkdir()
two = [frame(), frame()]
broken = [
    write(bad, "no_frames", two, drop=("frames",)),
    write(bad, "no_fps", two, drop=("fps",)),
    write(bad, "no_eye", two, drop=("eye_height",)),
    write(bad, "short_frame", [frame(), frame()[:26]]),
    write(bad, "one_frame", [frame()]),
    write(bad, "eye_zero", two, eye_height=0.0),
    write(bad, "eye_negative", two, eye_height=-1.6),
    write(bad, "fps_zero", two, fps=0.0),
    write(bad, "text_value", [frame(), ["x"] * 27]),
    bad / "a_list.json", bad / "not_json.json", bad / "nan_value.json",
]
(bad / "a_list.json").write_text("[1, 2, 3]", encoding="utf-8")
(bad / "not_json.json").write_text("{ this is not json", encoding="utf-8")
(bad / "nan_value.json").write_text(
    json.dumps({"fps": 60.0, "eye_height": 1.6, "frames": [frame(), [float("nan")] * 27]}), encoding="utf-8")
for path in broken:
    try:
        mc.load_clip(path)
    except ValueError:
        pass
    else:
        raise AssertionError(f"{path.name} should not load")
write(bad, "good_neighbour", two)
said = io.StringIO()
with contextlib.redirect_stdout(said):
    mixed = mc.load_clips(bad)
assert list(mixed) == ["good_neighbour"], list(mixed)
lines = said.getvalue().splitlines()
assert len(lines) == len(broken) and all(ln.startswith("[body] skipped motion clip ") for ln in lines), lines
assert sum("short_frame.json: " in ln for ln in lines) == 1, lines
# Unity's File.WriteAllText can put a byte-order mark first; that is still a good file
(bad / "good_neighbour.json").write_bytes(b"\xef\xbb\xbf" + (bad / "good_neighbour.json").read_bytes())
assert mc.load_clip(bad / "good_neighbour.json").fps == 60.0
print("loading OK")

# ── 3. Conversion: +z forward becomes -z, the eye is centred, sample() blends frames and loops ──
conv = ROOT / "conv"
conv.mkdir()
write(conv, "walkoff", [
    frame(eye=(0.1, 1.6, 0.05), lw=(-0.2, 1.0, 0.35), rw=(0.4, 1.1, 0.35), lf=(1, 0, 0), rf=(0, 0, 1)),
    frame(eye=(0.3, 1.7, 0.05), lw=(0.0, 1.2, 0.35), rw=(0.6, 1.1, 0.35), lf=(0, 1, 0), rf=(0, 0, 1)),
    frame(eye=(0.2, 1.6, 0.05), lw=(-0.1, 1.0, 0.35), rw=(0.5, 1.1, 0.35), lf=(1, 0, 0), rf=(0, 0, 1)),
], fps=10.0)
walk = mc.load_clip(conv / "walkoff.json")
s0 = walk.sample(0.0)
assert len(s0) == 27
assert abs(s0[mc.L_WRIST + 2] - (-0.30)) < 1e-9, "a wrist 0.30 m in FRONT of the eye has negative z"
assert s0[mc.HEAD_FWD:mc.HEAD_FWD + 3] == [0.0, 0.0, -1.0] and s0[mc.R_FINGER + 2] == -1.0, "directions flip z too"
assert s0[mc.HEAD_UP:mc.HEAD_UP + 3] == [0.0, 1.0, 0.0] and s0[mc.L_PALM] == 1.0, "x and y are untouched"
# mean eye x = 0.2 and mean eye z = 0.05 are removed from the eye AND both wrists; y is untouched
assert abs(s0[0] - (-0.1)) < 1e-9 and abs(s0[2]) < 1e-9 and s0[1] == 1.6
assert abs(s0[mc.L_WRIST] - (-0.4)) < 1e-9 and abs(s0[mc.R_WRIST] - 0.2) < 1e-9 and s0[mc.R_WRIST + 1] == 1.1
# halfway between frame 0 and frame 1
mid = walk.sample(0.05)
assert abs(mid[0] - 0.0) < 1e-9 and abs(mid[1] - 1.65) < 1e-9 and abs(mid[mc.L_WRIST + 1] - 1.1) < 1e-9
lf = mid[mc.L_FINGER:mc.L_FINGER + 3]
assert abs(lf[0] - math.sqrt(0.5)) < 1e-9 and abs(lf[1] - math.sqrt(0.5)) < 1e-9, "directions are unit length again"
# a quarter into the second segment, and the loop: period = (3 - 1) / 10 = 0.2 s
assert abs(walk.sample(0.125)[1] - 1.675) < 1e-9
assert walk.period == 0.2
for t in (0.03, 0.125, 0.19):
    for other in (t + 0.2, t + 0.2 * 7, t - 0.2):
        assert all(abs(a - b) < 1e-9 for a, b in zip(walk.sample(t), walk.sample(other))), (t, other)
assert abs(walk.sample(0.2 + 1e-9)[1] - 1.6) < 1e-6, "past the end it is back at frame 0"
print("conversion OK")

# ── 4. Scaling: the clip's eye lands at HER eye height, and everything else shrinks with it ─────
scale = ROOT / "scale"
scale.mkdir()
tall = [frame(eye=(0.0, 1.8, 0.0), lw=(-0.4, 0.9, 0.2), rw=(0.4, 0.9, 0.2))] * 2
write(scale, "happy_idle", tall, eye_height=1.8)
p = mc.ClipPlayer(mc.load_clips(scale))
low = pose()
low[0], low[1], low[2] = 0.04, 1.42, -0.03      # her own head is somewhere else: mid-breath, leaning
out, _ = run(p, low, T0, 1.0, calm=True, eye=1.5)
assert p.weight == 1.0 and p.playing == "happy_idle"
assert abs(out[1] - 1.5) < 1e-6, out[1]
assert abs(out[0]) < 1e-6 and abs(out[2]) < 1e-6, "and the clip puts her head back over her feet"
assert abs(out[L_Y] - 0.75) < 1e-6 and abs(out[R_Y] - 0.75) < 1e-6, (out[L_Y], out[R_Y])
assert abs(out[7] - (-0.4 * 1.5 / 1.8)) < 1e-6 and abs(out[9] - (-0.2 * 1.5 / 1.8)) < 1e-6, "x and z scale too"
print("scaling OK")

# ── 5. Nothing wanted: the frame passes through untouched ───────────────────────────────────────
p = mc.ClipPlayer(clips)
base = pose(head_q=euler_deg_to_quat(5, 15, 0))
keep = list(base)
for k in range(90):
    out = step(p, base, T0 + k / HZ, action="idle", calm=False)
    assert out == base and out is not base
    assert p.weight == 0.0 and p.playing is None
assert base == keep
# no clips at all (the folder was missing) is the same thing, even when she is calm and waving
p = mc.ClipPlayer({})
for k in range(30):
    assert step(p, base, T0 + k / HZ, action="wave", started=T0, until=T0 + 9, calm=True) == base
    assert p.playing is None
print("pass-through OK")

# ── 6. Fade in: the weight eases 0 -> 1 in about BLEND_S and nothing jumps on the way ───────────
p = mc.ClipPlayer(clips)
weights, prev, biggest, twist = [], list(base), 0.0, 0.0
for k in range(60):
    out = step(p, base, T0 + k / HZ, calm=True)
    weights.append(p.weight)
    assert len(out) == 21 and base == keep, "a new list every time; the input is never changed"
    for i in POS:
        biggest = max(biggest, abs(out[i] - prev[i]))
    for q in (HEAD_Q, L_Q, R_Q):
        assert abs(qlen(out[q]) - 1.0) < 1e-6, (k, q)
        twist = max(twist, turn_deg(out[q], prev[q]))
    prev = out
assert turn_deg(out[L_Q], base[L_Q]) > 15.0 and twist < 3.0, f"hands turn gradually too ({twist:.1f} deg in a frame)"
assert weights[0] == 0.0 and weights[-1] == 1.0
assert all(b >= a for a, b in zip(weights, weights[1:])), "the weight only rises"
full_at = weights.index(1.0) / HZ
assert mc.BLEND_S - 1e-9 <= full_at <= mc.BLEND_S + 3 / HZ, full_at
assert step(mc.ClipPlayer(clips), base, T0, calm=True) == base, "the very first frame is still her own"
raw = (5 / HZ) / mc.BLEND_S     # frame 0 only picks the clip (no time has passed); frames 1..5 fade
assert abs(weights[5] - raw * raw * (3 - 2 * raw)) < 1e-6, "eased (smoothstep), not a straight ramp"
assert biggest < 0.03, biggest
assert abs(out[L_Y] - base[L_Y]) > 0.15, "and the clip really did move her hand"
assert p.playing == "happy_idle"
# the idle clip's time starts when it starts fading in, not at stream time 0 (T0 is a whole number of loops)
p = mc.ClipPlayer(clips)
out, now = run(p, base, T0 + 0.3, 0.7, calm=True, eye=1.6)
phase = (now - (T0 + 0.3)) % 1.0
assert abs(out[L_Y] - (1.3 + 0.2 * phase)) < 1e-6, (out[L_Y], phase)
print("fade in OK")

# ── 7. Fade out: she is back on exactly the procedural pose a moment after the clip is unwanted ──
t_off = now + 1 / HZ
seen = []
for k in range(int(mc.BLEND_S * HZ) + 3):
    out = step(p, base, t_off + k / HZ, calm=False)
    seen.append(p.weight)
    if p.weight > 0:
        assert p.playing == "happy_idle", "the clip that fades out is still the one that is in"
assert all(b <= a for a, b in zip(seen, seen[1:])) and 0.0 < seen[1] < 1.0, seen[:4]
assert seen[-1] == 0.0 and (seen.index(0.0) + 1) / HZ <= mc.BLEND_S + 2 / HZ, seen
assert out == base and p.playing is None
print("fade out OK")

# ── 8. Actions: a wave plays its clip (looping, timed from the action), and beats the idle clip ─
p = mc.ClipPlayer(clips)
started, until = T0 - 0.2, T0 + 3.0
out, now = run(p, base, T0, 1.0, action="wave", started=started, until=until, calm=False, eye=1.6)
assert p.playing == "waving" and p.weight == 1.0, "plays while she is NOT calm"
phase = ((now - started) % 0.5) / 0.5      # 1.2 s into a 0.5 s clip: it has looped twice
assert abs(out[R_Y] - (1.2 + 0.4 * phase)) < 1e-6, (out[R_Y], phase)
out, now = run(p, base, now + 1 / HZ, 1.5, action="wave", started=started, until=until, calm=False, eye=1.6)
assert p.playing == "waving" and p.weight == 1.0, "a 0.5 s clip lasts the whole 3 s action"
# after action_until the wave is over, even if the action name is still set
out, now = run(p, base, until + 1 / HZ, mc.BLEND_S + 2 / HZ, action="wave", started=started, until=until, calm=False)
assert out == base and p.playing is None and p.weight == 0.0
# an action without a clip, or whose clip is not loaded, wants nothing
out, now = run(p, base, now + 1 / HZ, 0.5, action="hug", started=now, until=now + 9, calm=False)
assert out == base and p.playing is None
p = mc.ClipPlayer({"happy_idle": clips["happy_idle"]})
out, now = run(p, base, T0, 0.5, action="wave", started=T0, until=T0 + 9, calm=False)
assert out == base and p.playing is None
# idle is in; a wave starts while she is still calm: the wave is what plays, at once, and stays a clip
p = mc.ClipPlayer(clips)
out, now = run(p, base, T0, 1.0, calm=True)
assert p.playing == "happy_idle" and p.weight == 1.0
names, ws = [], []
for k in range(1, 61):
    step(p, base, now + k / HZ, action="wave", started=now, until=now + 5, calm=True)
    names.append(p.playing)
    ws.append(p.weight)
assert set(names) == {"waving"}, "the wave beats the idle clip from its first frame"
assert set(ws) == {1.0}, "clip to clip never goes through her own pose"
# the wave ends while she is calm: back to the idle clip
now += 1.0
out, now = run(p, base, now + 5.0, 1.5, action="wave", started=now, until=now + 5, calm=True)
assert p.playing == "happy_idle" and p.weight == 1.0
# other names for the idle clip and the action map
p = mc.ClipPlayer(clips, idle="waving", actions={"cheer": "happy_idle"})
run(p, base, T0, 1.0, calm=True)
assert p.playing == "waving"
p = mc.ClipPlayer(clips, idle="nope", actions={"cheer": "happy_idle"})
run(p, base, T0, 1.0, action="wave", started=T0, until=T0 + 9, calm=True)
assert p.playing is None, "wave is not in this map, and this idle clip does not exist"
run(p, base, T0 + 2, 1.0, action="cheer", started=T0, until=T0 + 9, calm=False)
assert p.playing == "happy_idle"
print("actions OK")

# ── 8b. Cross-fade: from wherever she is straight to the new target, never via her own pose ─────
cross = ROOT / "cross"
cross.mkdir()
write(cross, "happy_idle", [frame(lw=(-0.25, 0.80, 0.1), rw=(0.25, 0.80, 0.1))] * 3)           # hands low: y 0.75 on her
write(cross, "waving", [frame(lw=(-0.25, 0.80, 0.1), rw=(0.30, 1.56, 0.30))] * 3)              # hand up: y 1.4625 on her
# a wave that really moves and loops cleanly: the hand swings out and back once a second
write(cross, "swing", [frame(rw=(0.25, 1.56, 0.30)), frame(rw=(0.45, 1.56, 0.30)), frame(rw=(0.25, 1.56, 0.30))], fps=2.0)
cc = mc.load_clips(cross)
LOW, HIGH = 0.80 * 1.5 / 1.6, 1.56 * 1.5 / 1.6
far = pose()
far[R_Y], far[L_Y] = 0.2, 0.2           # her procedural hands are somewhere else entirely
p = mc.ClipPlayer(cc)
out, now = run(p, far, T0, 1.0, calm=True)
assert p.weight == 1.0 and abs(out[R_Y] - LOW) < 1e-9
ys, prev, jump = [out[R_Y]], out, 0.0
for k in range(1, 41):
    out = step(p, far, now + k / HZ, action="wave", started=now + 1 / HZ, until=now + 9, calm=True)
    assert p.playing == "waving" and p.weight == 1.0, k
    ys.append(out[R_Y])
    jump = max(jump, max(abs(out[i] - prev[i]) for i in POS))
    for q in (HEAD_Q, L_Q, R_Q):
        assert abs(qlen(out[q]) - 1.0) < 1e-6, (k, q)
    prev = out
assert all(LOW - 1e-9 <= y <= HIGH + 1e-9 for y in ys), "it never heads for the procedural hand at 0.2"
assert all(b >= a for a, b in zip(ys, ys[1:])), "idle hand -> wave hand rises all the way"
assert abs(ys[-1] - HIGH) < 1e-9 and abs(out[L_Y] - LOW) < 1e-9
arrived = next(k for k, y in enumerate(ys) if abs(y - HIGH) < 1e-9)
assert mc.BLEND_S * HZ - 1 <= arrived <= mc.BLEND_S * HZ + 1, f"one fade, not two: {arrived} frames"
peak = max(b - a for a, b in zip(ys, ys[1:])) * HZ
assert 1.5 < peak < 2.6, f"peak hand speed {peak:.2f} m/s over {HIGH - LOW:.2f} m"
assert jump < 0.045, jump
# ...and back down to the idle clip the same way when the wave is over
ys = [step(p, far, now + 10 + k / HZ, calm=True)[R_Y] for k in range(41)]
assert p.playing == "happy_idle" and p.weight == 1.0
assert all(LOW - 1e-9 <= y <= HIGH + 1e-9 for y in ys) and all(b <= a for a, b in zip(ys, ys[1:]))
assert abs(ys[-1] - LOW) < 1e-9
# asked to wave again mid-wave: the clip restarts with the new action, and her hand eases there
R_X = 14
p = mc.ClipPlayer(cc, actions={"wave": "swing"})
first = T0
out, now = run(p, far, T0, 1.5, action="wave", started=first, until=T0 + 60, eye=1.6)
assert p.weight == 1.0 and abs(out[R_X] - 0.45) < 1e-9, "1.5 s in: the hand is at the far end of its swing"
again, prev, jump = now + 1 / HZ, out, 0.0
for k in range(1, 61):
    out = step(p, far, now + k / HZ, action="wave", started=again, until=T0 + 60, eye=1.6)
    assert p.playing == "swing" and p.weight == 1.0, k
    jump = max(jump, max(abs(out[i] - prev[i]) for i in POS))
    prev = out
assert jump < 0.03, f"a wave asked for again must not jump: {jump:.3f} m in one frame"
clip_t = (now + 60 / HZ - again) % 1.0
assert abs(out[R_X] - (0.25 + 0.2 * (1 - abs(2 * clip_t - 1)))) < 1e-9, "and it now keeps time with the NEW wave"
# a change in the middle of a cross-fade starts from where she has got to, not from either end
p = mc.ClipPlayer(cc)
out, now = run(p, far, T0, 1.0, calm=True)
for k in range(1, 13):
    mid = step(p, far, now + k / HZ, action="wave", started=now, until=now + 9, calm=True)
assert LOW + 0.1 < mid[R_Y] < HIGH - 0.1
now += 12 / HZ
ys, ws = [mid[R_Y]], [p.weight]
for k in range(1, 41):
    out = step(p, far, now + k / HZ, calm=False)        # nothing wanted any more: down to her own hand at 0.2
    ys.append(out[R_Y])
    ws.append(p.weight)
    assert (p.playing == "waving") == (p.weight > 0.0), "the clip she is leaving, until she has left"
assert abs(ys[1] - ys[0]) < 0.03 and all(b <= a for a, b in zip(ys, ys[1:])), ys[:3]
assert ws[0] == 1.0 and all(b <= a for a, b in zip(ws, ws[1:])) and ws[-1] == 0.0
assert out == far and p.playing is None
print("cross-fade OK")

# ── 9. Hand rotation: fingers = controller forward (-z), palms face inward at identity ──────────
hands = ROOT / "hands"
hands.mkdir()
write(hands, "up65", [frame(rf=(0, sind(65), cosd(65)), rp=(-1, 0, 0), lf=(0, 0, 1), lp=(1, 0, 0))] * 2)
# right hand pointing to her right with the palm forward; left hand pointing up with the palm forward
write(hands, "side", [frame(rf=(1, 0, 0), rp=(0, 0, 1), lf=(0, 1, 0), lp=(0, 0, 1))] * 2)
# a palm that says nothing (zero, or along the fingers): world up finishes the hand, so it stays level
write(hands, "no_palm", [frame(rf=(0, 0, 1), rp=(0, 0, 0), lf=(0, 0, 1), lp=(0, 0, 1))] * 2)
hclips = mc.load_clips(hands)


def hands_at_full(name):
    player = mc.ClipPlayer(hclips, idle=name)
    result, _ = run(player, pose(), T0, 1.0, calm=True)
    assert player.weight == 1.0 and player.playing == name
    return result


out = hands_at_full("up65")
assert same_rot(out[R_Q], euler_deg_to_quat(65, 0, 0)), out[R_Q]
assert same_rot(out[L_Q], IDENT), out[L_Q]
out = hands_at_full("side")
assert same_rot(out[R_Q], euler_deg_to_quat(0, -90, 0)), out[R_Q]
assert same_rot(out[L_Q], euler_deg_to_quat(90, 0, -90)), out[L_Q]
out = hands_at_full("no_palm")
assert same_rot(out[R_Q], IDENT) and same_rot(out[L_Q], IDENT), (out[R_Q], out[L_Q])
# q and -q are the same rotation: the fade takes the short way round from either
neg = [-v for v in euler_deg_to_quat(20, 10, -5)]
pa, pb = mc.ClipPlayer(hclips, idle="side"), mc.ClipPlayer(hclips, idle="side")
for k in range(12):
    a = step(pa, pose(), T0 + k / HZ, calm=True)
    b = step(pb, pose(l_q=neg), T0 + k / HZ, calm=True)
assert 0.3 < pa.weight < 0.9 and same_rot(a[L_Q], b[L_Q]), (pa.weight, a[L_Q], b[L_Q])
# the correction knob tilts both hands about their OWN x axis
assert mc.hand_pitch_offset_deg() == 0.0
os.environ["VRCHAT_CLIP_HAND_PITCH"] = "10"
assert mc.hand_pitch_offset_deg() == 10.0
out = hands_at_full("up65")
assert same_rot(out[L_Q], euler_deg_to_quat(10, 0, 0)), out[L_Q]
assert same_rot(out[R_Q], euler_deg_to_quat(75, 0, 0)), out[R_Q]
out = hands_at_full("side")
assert same_rot(out[R_Q], euler_deg_to_quat(10, -90, 0)), "local: yaw first, then the tilt"
for junk in ("ten", "", "nan", "inf"):
    os.environ["VRCHAT_CLIP_HAND_PITCH"] = junk
    assert mc.hand_pitch_offset_deg() == 0.0, junk
os.environ.pop("VRCHAT_CLIP_HAND_PITCH")
print("hand rotation OK")

# ── 10. Head: the clip adds a small turn on top of her gaze; it never takes her gaze away ───────
heads = ROOT / "heads"
heads.mkdir()
write(heads, "turn60", [frame(fwd=(sind(60), 0, cosd(60)))] * 2)       # Unity: looking 60° to her right
write(heads, "turn12", [frame(fwd=(sind(12), 0, cosd(12)))] * 2)
write(heads, "level", [frame()] * 2)
write(heads, "nod10", [frame(fwd=(0, sind(10), cosd(10)), up=(0, cosd(10), -sind(10)))] * 2)   # looking up
write(heads, "tilt8", [frame(up=(sind(8), cosd(8), 0))] * 2)           # top of the head toward her right
hd = mc.load_clips(heads)


def head_at_full(name, head_q):
    player = mc.ClipPlayer(hd, idle=name)
    result, _ = run(player, pose(head_q=head_q), T0, 1.0, calm=True)
    assert player.weight == 1.0
    return result[HEAD_Q]


assert mc.MAX_HEAD_DEG == 20.0
assert same_rot(head_at_full("turn60", IDENT), euler_deg_to_quat(0, -20, 0)), "60° is cut to 20°, same way round"
assert same_rot(head_at_full("turn12", IDENT), euler_deg_to_quat(0, -12, 0)), "a small turn is not touched"
assert same_rot(head_at_full("tilt8", IDENT), euler_deg_to_quat(0, 0, -8))
yaw15 = euler_deg_to_quat(0, 15, 0)
assert same_rot(head_at_full("level", yaw15), yaw15), "an upright clip head leaves her gaze alone"
got = head_at_full("nod10", yaw15)
assert same_rot(got, mc.quat_mul(yaw15, euler_deg_to_quat(10, 0, 0)))
assert same_rot(got, euler_deg_to_quat(10, 15, 0)), "yaw then pitch, the tracker's own order"
assert not same_rot(got, mc.quat_mul(euler_deg_to_quat(10, 0, 0), yaw15)), "the clip is applied in HER frame"
print("head OK")

# ── 11. Robustness: odd clips and odd clocks never raise and never give a broken number ─────────
odd = ROOT / "odd"
odd.mkdir()
Z = (0, 0, 0)
write(odd, "happy_idle", [frame(fwd=Z, up=Z, lf=Z, lp=Z, rf=Z, rp=Z)] * 2)
write(odd, "waving", [frame(fwd=(0, 0, 1), up=(0, 0, 1), lf=(0, 1, 0), lp=(0, 1, 0), rf=(0, -1, 0), rp=Z),
                      frame(fwd=(0, 0, -1), up=(0, 0, -1), lf=(0, -1, 0), lp=(0, -1, 0), rf=(0, 1, 0), rp=Z)], fps=4.0)
oc = mc.load_clips(odd)
assert sorted(oc) == ["happy_idle", "waving"]
p = mc.ClipPlayer(oc)
base = pose(head_q=euler_deg_to_quat(-8, 25, 3))
out, now = run(p, base, T0, 1.0, calm=True)
assert p.weight == 1.0 and finite(out)
assert same_rot(out[HEAD_Q], base[HEAD_Q]), "no head direction in the clip = her own"
assert same_rot(out[L_Q], base[L_Q]) and same_rot(out[R_Q], base[R_Q]), "no finger direction = her own hand rotation"
assert abs(out[L_Y] - 1.0 * 1.5 / 1.6) < 1e-6, "positions still come from the clip"
# a wave whose directions flip through zero between frames (and up == forward, palm == fingers)
for k in range(1, 240):
    out = step(p, base, now + k / HZ, action="wave", started=now, until=now + 9, calm=False)
    assert finite(out), (k, out)
    for q in (HEAD_Q, L_Q, R_Q):
        assert abs(qlen(out[q]) - 1.0) < 1e-6, (k, q)
assert p.playing == "waving"
now += 4.0
assert p.weight == 1.0
assert finite(step(p, base, now - 5.0)) and p.weight == 1.0, "the clock went backwards: nothing fades"
assert finite(step(p, base, now + 1e9)), "a huge jump"
raw = 0.1 / mc.BLEND_S
assert p.playing == "waving" and abs(p.weight - (1 - raw * raw * (3 - 2 * raw))) < 1e-9, "a stalled loop fades, it does not snap"
for k in range(1, 61):
    out = step(p, base, now + 1e9 + k / HZ, action="moonwalk", started=now, until=now + 2e9, calm=True)
    assert finite(out)
assert p.playing == "happy_idle" and p.weight == 1.0, "an unknown action is just 'no action'"
late = now + 1e9 + 1.0
for kw in ({"action": None}, {"action": 7}, {"eye": 0.0}, {"eye": float("nan")}, {"eye": -1.5},
           {"until": float("nan"), "action": "wave"}):
    late += 1 / HZ
    assert finite(step(p, base, late, **{"calm": True, **kw})), kw
    assert p.playing == "happy_idle", kw
for when in ("nan", "inf", "-inf"):     # an action with no usable start time still plays (a fresh NaN each frame)
    q = mc.ClipPlayer(oc)
    for k in range(61):
        out = step(q, base, T0 + k / HZ, action="wave", started=float(when), until=float("inf"))
    assert finite(out) and q.playing == "waving" and q.weight == 1.0, when
for bad_t in (float("nan"), float("inf"), float("-inf")):
    assert finite(step(p, base, bad_t, calm=True)), bad_t
assert finite(step(p, base, late + 1 / HZ, calm=True)), "and it carries on after a broken clock"
out, _ = run(p, base, late + 2 / HZ, 0.5, calm=False)
assert out == base and p.playing is None, "the fade still runs afterwards"
out, late = run(p, base, late + 1.0, 0.5, calm=True)
assert p.playing == "happy_idle" and p.weight == 1.0
# a clip asked for on a frame with a broken clock still runs (its time counts from the last good frame)
q = mc.ClipPlayer(clips)
step(q, base, T0)
step(q, base, float("nan"), calm=True, eye=1.6)
out, at = run(q, base, T0 + 1 / HZ, 0.75, calm=True, eye=1.6)
assert q.weight == 1.0 and abs(out[L_Y] - (1.3 + 0.2 * ((at - T0) % 1.0))) < 1e-6, out[L_Y]
# one broken frame from the pose code is not something to cross-fade from
q = mc.ClipPlayer(clips)
step(q, base, T0)
hole = list(base)
hole[R_Y] = float("nan")
assert step(q, hole, T0 + 1 / HZ)[:R_Y] == base[:R_Y]
for k in range(2, 40):
    assert finite(step(q, base, T0 + k / HZ, calm=True)), k
assert q.weight == 1.0
# the 4 locomotion floats (or anything else after the 21) pass through; a short frame is left alone
long_frame = base + [0.1, 0.2, 0.3, 1.0]
out = step(p, long_frame, late + 2 / HZ, calm=True)
assert finite(out, 25) and out[21:] == [0.1, 0.2, 0.3, 1.0] and out[:21] != base
assert step(p, base[:10], late + 3 / HZ, calm=True) == base[:10]
print("robustness OK")

# ── 11b. Loop seam: a clip that does not end where it starts must not jump when it repeats ──────
sdir = Path(tmp.name) / "seam"
sdir.mkdir()
N = 121                                             # 2 s; the right hand drifts 6 cm and never comes back
open_frames = [frame(rw=(0.25 + 0.06 * k / (N - 1), 1.0, 0.2)) for k in range(N)]
closed_frames = [frame(rw=(0.25 + 0.03 * math.sin(2 * math.pi * k / (N - 1)), 1.0, 0.2)) for k in range(N)]
write(sdir, "open", open_frames)
write(sdir, "closed", closed_frames)
seam = mc.load_clips(sdir)
RWX = mc.R_WRIST
xs = [seam["open"].sample(k / 240.0)[RWX] for k in range(0, 4 * 240 + 1)]      # two full loops, finely
assert max(abs(b - a) for a, b in zip(xs, xs[1:])) < 0.002, "no jump where it loops (it was 6 cm in one step)"
assert abs(seam["open"].sample(1.0)[RWX] - seam["open"].sample(0.0)[RWX] - 0.03) < 1e-6, "the middle of the clip is untouched"
assert max(xs) - min(xs) > 0.04, "and the motion is still there"
for k in range(N):                                  # a clip that already loops is left exactly as it was
    assert abs(seam["closed"].sample(k / 60.0)[RWX] - (closed_frames[k][18] - 0.0)) < 1e-9, k
print("loop seam OK")

# ── 12. In her body (vr_tracker.py): off by default, her wave and her idle play their clips ──────
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402

wdir = Path(tmp.name) / "wired"
wdir.mkdir()
write(wdir, "happy_idle", [frame(lw=(-0.25, 0.80, 0.0), rw=(0.25, 0.80, 0.0))] * 3)
write(wdir, "waving", [frame(rw=(0.30, 1.56, 0.30))] * 3)
write(wdir, "greeting", [frame(rw=(0.30, 1.28, 0.30))] * 3)
wired = mc.load_clips(wdir)
SCALE = 1.5 / 1.6                                  # her eye height over the clip's
assert VirtualVRPoseController()._clips is None, "no clips unless VRCHAT_UNITY_CLIPS=true"


def pair(player):
    """The same body twice, with and without clips, so the difference is the clip alone."""
    a, b = VirtualVRPoseController(natural=False), VirtualVRPoseController(natural=False, clips=player)
    a.eye_height = b.eye_height = 1.5
    return a, b


def both(a, b, t, seconds):
    for k in range(int(round(seconds * HZ)) + 1):
        now = t + k / HZ
        oa, ob = a._compute_poses(now), b._compute_poses(now)
    return oa, ob, now


plain, body = pair(mc.ClipPlayer(wired))
oa, ob, now = both(plain, body, T0, 1.5)
assert body._clips.playing == "happy_idle" and body._clips.weight == 1.0, "standing calm: the idle clip"
assert abs(ob[L_Y] - 0.80 * SCALE) < 1e-6 and abs(ob[R_Y] - 0.80 * SCALE) < 1e-6, "hands where the clip has them"
assert oa[L_Y] > 0.95, "without clips her hands rest higher (the procedural pose)"
for vr in (plain, body):
    vr.set_speaking(True)
oa, ob, now = both(plain, body, now + 1 / HZ, 1.0)
assert body._clips.playing is None and ob == oa, "while she talks the clip is out of the way entirely"
for vr in (plain, body):
    vr.set_speaking(False)
    vr.current_action, vr.action_started, vr.action_until = "wave", now, now + 2.0
oa, ob, now2 = both(plain, body, now, 1.0)
assert body._clips.playing == "waving" and abs(ob[R_Y] - 1.56 * SCALE) < 1e-6, "her wave is the clip's wave"
oa, ob, now2 = both(plain, body, now + 2.0, 1.5)
assert body._clips.playing == "happy_idle", "and afterwards she is back in the idle clip"
for flag in ("listening", "thinking"):
    setattr(body, flag, True)
    setattr(plain, flag, True)
    oa, ob, now2 = both(plain, body, now2 + 1 / HZ, 1.0)
    assert body._clips.playing is None and ob == oa, f"no idle clip while {flag}"
    setattr(body, flag, False)
    setattr(plain, flag, False)
plain.set_locomotion(forward=1.0)
body.set_locomotion(forward=1.0)
oa, ob, now2 = both(plain, body, now2 + 1 / HZ, 1.5)
assert body._clips.playing is None and ob == oa, "no idle clip while she walks"


class Boom:
    def apply(self, *a, **k):
        raise RuntimeError("broken clip")


broken = VirtualVRPoseController(natural=False, clips=Boom())
out = broken._compute_poses(T0)
assert finite(out) and len(out) == 21 and broken._clips is None, "a failing clip is dropped, her body carries on"
assert finite(broken._compute_poses(T0 + 1 / HZ))

# The switch loads the folder, and the settings choose which clip is the wave
real_dir = mc.CLIP_DIR
try:
    mc.CLIP_DIR = wdir
    os.environ["VRCHAT_UNITY_CLIPS"] = "true"
    os.environ["VRCHAT_CLIP_WAVE"] = "greeting"
    on = VirtualVRPoseController(natural=False)
    on.eye_height = 1.5
    on.current_action, on.action_started, on.action_until = "wave", T0, T0 + 2.0
    for k in range(61):
        out = on._compute_poses(T0 + k / HZ)
    assert on._clips.playing == "greeting" and abs(out[R_Y] - 1.28 * SCALE) < 1e-6
    mc.CLIP_DIR = wdir / "nothing_here"
    assert VirtualVRPoseController(natural=False)._clips is None, "switch on but no clips: nothing happens"
finally:
    mc.CLIP_DIR = real_dir
    os.environ.pop("VRCHAT_UNITY_CLIPS", None)
    os.environ.pop("VRCHAT_CLIP_WAVE", None)
print("in her body OK")

tmp.cleanup()
print("\nALL MOTION CLIP CHECKS PASSED")
