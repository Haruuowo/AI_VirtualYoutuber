# Blender, headless: author an idle for her own skeleton and write it as tracks JSON (the format
# LunaAnimSetup bakes from). Motion is layered: her hips lead, her chest and head follow late, she
# breathes on a rhythm of her own, and her feet stay planted (two-bone IK).
#   blender -b yumeka.blend --python make_idle.py -- main_idle out.json
#   blender -b yumeka.blend --python make_idle.py -- hip_idle out.json pose_source.json 1.95
#   blender -b yumeka.blend --python make_idle.py -- cute_idle out.json pose_source.json 0
#   blender -b yumeka.blend --python make_idle.py -- smug_idle out.json pose_source.json 1.95
#       (a pose taken from another tracks file at that second and HELD, with a sway on top: STYLES)
import sys, os, json, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from luna_rig import *        # her skeleton, the axes, the solver, the writer

args = sys.argv[sys.argv.index("--") + 1:]
which, out_path = args[:2]


# ── her everyday stand: hands down, weight settling from one leg to the other (luna_rig.stand) ──
def main_idle():
    return fluid(lambda t: rig(*stand(t)), STAND_S, loop=True)       # with follow-through: her arms swing a little behind her hips


# ── a pose from another clip, HELD: her hips sway left and right, a hand that rests on her stays there ──
STYLES = {
    # hand on her hip: a clear sway of her hips, her upper body leaning the other way to balance
    "hip_idle": dict(seconds=6.4, sways=2, reach=0.032, roll=4.2, counter=(2.2, 3.4), hips_yaw=1.4, chest_yaw=-1.5, head_roll=1.6, planted="high", curl=None),
    # hands behind her back: a smaller sway, her shoulders rocking a little and her head tilting with it
    "cute_idle": dict(seconds=6.0, sways=2, reach=0.017, roll=2.4, counter=(1.2, 1.9), hips_yaw=2.2, chest_yaw=-4.0, head_roll=3.2, planted="both", curl=22.0),
    # smug: BOTH hands on her hips (the arm that is on her hip, mirrored to the other side), chest out,
    # a slow weight shift that rests on each side
    "smug_idle": dict(seconds=6.4, sways=1, shape="settle", reach=0.022, roll=3.2, counter=(1.6, 2.4), hips_yaw=1.5, chest_yaw=-1.5, head_roll=1.5,
                      planted="both", curl=None, mirror_arm=True, chest_out=3.5, chin_up=6.0),
}
ARM = ["Shoulder", "UpperArm", "LowerArm", "Hand"] + [f + j for f in ("Thumb",) + FINGERS for j in ("Proximal", "Intermediate", "Distal")]
def mirror_q(q): return Quaternion((q.w, q.x, -q.y, -q.z))      # the same turn seen in a mirror (her left <-> her right)
def mirror_v(v): return Vector((-v.x, v.y, v.z))

def held_pose(name, src_path, at_s):
    st = STYLES[name]
    seconds, sways = st["seconds"], st["sways"]
    src = json.load(open(src_path, encoding="utf-8-sig"))
    f = min(src["frames"] - 1, round(at_s * src["fps"]))
    o = f * src["stride"]
    col = {her_bone(b): i for i, b in enumerate(src["bones"])}
    scale = head["Hips"].z / src["hips_height"] if src.get("hips_height", 0) > 0.01 else 1.0
    D0 = {}
    for b in order:
        if b.name in col:
            i = o + 3 + 4 * col[b.name]
            x, y, z, w = src["data"][i:i + 4]
            D0[b.name] = Quaternion((w, x, z, -y))
        else:
            D0[b.name] = D0[b.parent.name] if b.parent else ID
    hips0 = head["Hips"] + Vector((0.0, 0.0, src["data"][o + 1] * scale))
    pos0 = positions(hips0, D0)
    wrists = {s: pos0["Hand" + s] - hips0 for s in ("_L", "_R")}
    high = max(wrists, key=lambda s: wrists[s].z)                   # the higher hand is the one on her hip
    other = "_R" if high == "_L" else "_L"
    H = D0["Hips"]
    if st.get("mirror_arm"):                                        # her other arm does the same, mirrored across her own hips
        for part in ARM:
            if part + high in D0 and part + other in D0:
                D0[part + other] = H @ mirror_q(H.inverted() @ D0[part + high])
        pos0 = positions(hips0, D0)
    L0 = {b.name: (D0[b.parent.name].inverted() @ D0[b.name]) if b.parent else D0[b.name] for b in order}
    if st["curl"] is not None:                                      # relaxed fingers instead of flat ones
        for side, sg in (("_L", 1.0), ("_R", -1.0)):
            for i, fg in enumerate(FINGERS):
                c = st["curl"] + 4.0 * i
                L0[fg + "Proximal" + side], L0[fg + "Intermediate" + side], L0[fg + "Distal" + side] = rot(Y, sg * c), rot(Y, sg * (c + 6.0)), rot(Y, sg * c * 0.7)
    planted = ("_L", "_R") if st["planted"] == "both" else (high,)
    targets = {s: pos0["Hand" + s] - hips0 for s in ("_L", "_R")}   # where a planted wrist sits, from her hips
    if st.get("mirror_arm"):
        targets[other] = H @ mirror_v(H.inverted() @ targets[high])
    print("LUNA-BL held pose from %.2f s: planted hands %s; wrists from her hips: left %s, right %s" % (
        at_s, planted, tuple(round(v, 3) for v in wrists["_L"]), tuple(round(v, 3) for v in wrists["_R"])))
    report = {"foot": 0.0, "hand": 0.0, "drop": 0.0}

    def frame(t):
        w = 2 * math.pi / seconds
        wave = (lambda ph: settle(ph, 1.4)) if st.get("shape") == "settle" else math.sin
        s = wave(sways * w * t)                           # +1 = hips toward her left
        lag = lambda dt: wave(sways * w * (t - dt))
        breath = math.sin(3 * w * t - 0.4)
        look = math.sin(w * t + 0.8)
        E = {
            "Spine": rot(Y, st["counter"][0] * lag(0.12)),
            "Chest": rot(Y, st["counter"][1] * lag(0.22)) @ rot(Z, st["chest_yaw"] * lag(0.25)) @ rot(X, -0.8 * breath - st.get("chest_out", 0.0)),
            "Neck": rot(Y, 0.6 * lag(0.35)),
            "Head": rot(Y, st["head_roll"] * lag(0.45)) @ rot(Z, 3.0 * look) @ rot(X, 1.0 * math.sin(2 * w * t + 0.5) - st.get("chin_up", 0.0)),
        }
        for side in ("_L", "_R"):
            if side not in planted:
                E["UpperArm" + side] = rot(X, 1.8 * lag(0.4)) @ rot(Y, 1.0 * lag(0.3))
        R = rot(Y, -st["roll"] * s) @ rot(Z, st["hips_yaw"] * lag(0.1))     # what her hips do on top of the held pose
        hips_pos = hips0 + Vector((st["reach"] * s, -0.004 * lag(0.2), -0.003 * s * s + 0.001 * breath))
        D_hips = R @ D0["Hips"]
        with_hips = D_hips @ D0["Hips"].inverted()
        for _ in range(4):                                # never ask a leg to be longer than it is
            over = 0.0
            for side in ("_L", "_R"):
                up, lo, ft = "UpperLeg" + side, "LowerLeg" + side, "Foot" + side
                hip = hips_pos + D_hips @ (head[up] - head["Hips"])
                over = max(over, (pos0[ft] - hip).length - ((head[lo] - head[up]).length + (head[ft] - head[lo]).length) * 0.999)
            if over <= 0.0: break
            hips_pos = hips_pos - Z * (over * 1.3 + 0.0005)
        report["drop"] = max(report["drop"], hips0.z - hips_pos.z)
        D = {"Hips": D_hips}
        for side in ("_L", "_R"):                         # legs: feet stay where the pose put them
            up, lo, ft = "UpperLeg" + side, "LowerLeg" + side, "Foot" + side
            hip = hips_pos + D_hips @ (head[up] - head["Hips"])
            knee, end = two_bone(hip, pos0[ft], (head[lo] - head[up]).length, (head[ft] - head[lo]).length, pos0[lo] - hip)
            D[up] = from_to(pos0[lo] - pos0[up], knee - hip) @ D0[up]
            D[lo] = from_to(pos0[ft] - pos0[lo], end - knee) @ D0[lo]
            D[ft], D["Toe" + side] = D0[ft], D0["Toe" + side]
            report["foot"] = max(report["foot"], (end - pos0[ft]).length)
        skip = {part + side for side in planted for part in ("UpperArm", "LowerArm")}
        for b in order:                                   # everything else follows its parent, plus the extras
            if b.name in D or b.name in skip: continue
            if b.name[:-2] == "Hand" and b.name[-2:] in planted:
                D[b.name] = with_hips @ D0[b.name]        # a planted hand turns with her hips
                continue
            parent = D[b.parent.name] if b.parent else ID
            D[b.name] = parent @ E.get(b.name, ID) @ L0[b.name]
            if b.name[:-2] == "Shoulder" and b.name[-2:] in planted:     # its arm is solved as soon as the shoulder is known
                side = b.name[-2:]
                up, lo, hd = "UpperArm" + side, "LowerArm" + side, "Hand" + side
                sh = positions(hips_pos, {**{x.name: ID for x in order}, **D})[up]
                target = hips_pos + with_hips @ targets[side]
                elbow, end = two_bone(sh, target, (head[lo] - head[up]).length, (head[hd] - head[lo]).length, pos0[lo] - sh)
                D[up] = from_to(pos0[lo] - pos0[up], elbow - sh) @ D0[up]
                D[lo] = from_to(pos0[hd] - pos0[lo], end - elbow) @ D0[lo]
                report["hand"] = max(report["hand"], (end - target).length)
        return hips_pos - head["Hips"], D
    return seconds, frame, report


if which == "main_idle":
    seconds, frame = main_idle(); report = None
else:
    seconds, frame, report = held_pose(which, args[2], float(args[3]))
write_tracks(out_path, which, seconds, frame, loop=True, source="Blender, authored for her skeleton (make_idle.py)")
if report:
    print("LUNA-BL her feet move at most %.1f mm, the hand on her hip %.1f mm, her hips dip at most %.1f mm" % (report["foot"] * 1000, report["hand"] * 1000, report["drop"] * 1000))
