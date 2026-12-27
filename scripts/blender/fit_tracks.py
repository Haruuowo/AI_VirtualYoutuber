# Blender, headless: fit a motion made for another body (a VRoid preset) to HER body, and say what was off.
#   blender -b yumeka.blend --python fit_tracks.py -- <in tracks.json>                    measure only
#   blender -b yumeka.blend --python fit_tracks.py -- <in tracks.json> <out tracks.json>  fit, then measure again
# A preset copies joint ANGLES. Her legs and arms are shorter and her head is bigger than the body the
# motion was made on, so the same angles put her feet and hands somewhere else:
#   feet   they end up a few centimetres under the floor, and a foot that stood still drifts;
#   hands  a hand that passed near her head or chest ends up inside it.
# What the fit does (each can be switched off):
#   feet   her whole body is raised until neither foot is under the floor; a foot that is down stays where
#          it came down, flat, and her leg is bent again to reach it       (--no-feet)
#   hands  a hand closer than --margin (metres, default 0.03) to her head or torso is moved straight out
#          to that distance and her arm bent again to reach it; the push is spread over neighbouring
#          frames so it never pops                                          (--no-hands)
# Limbs are turned by the smallest amount that reaches the new spot, so the twist of an arm or leg, her
# fingers, her head and the timing all stay as made. Her skirt is not looked at: in VRChat it swings on
# its own. The result is a tracks file in her own metres (hips_height 0), like make_*.py write.
# Motion presets and anything derived from them stay out of git (their terms forbid passing them on).
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from luna_rig import *
from luna_rig import _turn
from mathutils.bvhtree import BVHTree

args = sys.argv[sys.argv.index("--") + 1:]
def opt(name, default=None, flag=False):
    if name not in args: return default
    i = args.index(name)
    if flag: del args[i]; return True
    v = args[i + 1]; del args[i:i + 2]; return v
MARGIN = float(opt("--margin", 0.03))
NO_FEET, NO_HANDS = opt("--no-feet", flag=True), opt("--no-hands", flag=True)
src_path = args[0]
out_path = args[1] if len(args) > 1 else None

# ── the motion as made ──
tr = json.load(open(src_path, encoding="utf-8-sig"))
col = {n: i for i, n in enumerate(her_bone(v) for v in tr["bones"]) if n in B}
stride, N, data = tr["stride"], tr["frames"], tr["data"]
fps = float(tr["fps"])
scale = head["Hips"].z / tr["hips_height"] if tr.get("hips_height", 0) > 0.01 else 1.0
mean_x = sum(data[f * stride] for f in range(N)) / N
mean_z = sum(data[f * stride + 2] for f in range(N)) / N

def source(f):
    """(hips offset in her metres, {bone: world rotation away from rest}) as the preset has it."""
    o = f * stride
    D = {}
    for b in order:
        if b.name in col:
            x, y, z, w = data[o + 3 + 4 * col[b.name]: o + 7 + 4 * col[b.name]]
            D[b.name] = Quaternion((w, x, z, -y))
        else:
            D[b.name] = D[b.parent.name].copy() if b.parent else ID.copy()
    return Vector((-(data[o] - mean_x), -(data[o + 2] - mean_z), data[o + 1])) * scale, D

def where(off, D): return positions(head["Hips"] + off, D)

# ── her surface at rest: skin and clothes. Not her arms (a hand is never "inside" its own sleeve) and
#    not hair, wings or tail (a hand may brush those) ──
SOFT = ("hair", "wing", "tail", "ear", "ribbon", "horn")
ARM = ("UpperArm", "LowerArm", "Hand", "Thumb", "Index", "Middle", "Ring", "Little", "Sleeve")
verts, polys, used = [], [], []
for o in bpy.data.objects:
    if o.type != "MESH" or any(s in o.name.lower() for s in SOFT): continue
    arm_group = {g.index for g in o.vertex_groups if any(a in g.name for a in ARM)}
    on_arm = set()
    for v in o.data.vertices:
        top = max(v.groups, key=lambda g: g.weight, default=None)
        if top is not None and top.group in arm_group: on_arm.add(v.index)
    base = len(verts)
    verts += [o.matrix_world @ v.co for v in o.data.vertices]
    polys += [tuple(base + i for i in p.vertices) for p in o.data.polygons if not any(i in on_arm for i in p.vertices)]
    used.append(o.name)
SKIN = BVHTree.FromPolygons(verts, polys)

# The parts a hand must stay out of: (bone it moves with, lowest z, highest z, widest |x|, shape) at rest.
# Her head is looked at from its middle (a ball), her torso from its middle line (a pillar).
HEAD_C = Vector((0.0, head["Head"].y - 0.01, head["Head"].z + 0.10))
PARTS = (("Head", head["Head"].z + 0.005, 9.0, 0.16, "ball"),
         ("Chest", head["Chest"].z, head["Neck"].z + 0.01, 0.125, "pillar"),
         ("Spine", head["Spine"].z, head["Chest"].z, 0.125, "pillar"),
         ("Hips", head["Hips"].z - 0.11, head["Spine"].z, 0.15, "pillar"))

def depth_at(p, pos, D):
    """How deep point p is under her surface (metres; negative = that far outside), and the way out.
    Checked against her head and torso, each where it is in this frame."""
    worst, way = -9.0, None
    for bone, z0, z1, wide, kind in PARTS:
        q = head[bone] + D[bone].inverted() @ (p - pos[bone])          # p, seen from that part at rest
        if not (z0 - 0.04 <= q.z <= z1 + 0.04): continue
        c = HEAD_C if kind == "ball" else Vector((0.0, head[bone].y, min(max(q.z, z0), z1)))
        r = q - c
        if r.length < 1e-5: r = -Y * 1e-3
        n = r.normalized()
        hit = SKIN.ray_cast(c + n * 0.6, -n, 0.6)[0]                    # from outside inward: her outermost surface
        if hit is None: continue
        if kind == "ball" and hit.z < z0 - 0.015: continue               # that was her shoulder, not her head
        if kind == "pillar" and abs(hit.x) > wide: continue
        d = (hit - c).length - r.length
        if d > worst: worst, way = d, D[bone] @ n
    return worst, way

def hand_points(side, pos, D):
    """(point, how far it must stay from her surface): wrist, knuckle, fingertip."""
    tip = B["MiddleDistal" + side]
    return ((pos["Hand" + side], MARGIN + 0.005), (pos["MiddleProximal" + side], MARGIN - 0.005),
            (pos["MiddleDistal" + side] + D["MiddleDistal" + side] @ (tip.tail_local - tip.head_local), MARGIN - 0.018))

# ── feet ──
REST_ANKLE = {s: head["Foot" + s].z for s, _ in SIDES}
def planted(P, side):
    """Runs of frames [(first, last)] in which that foot is down and not travelling."""
    a = [p["Foot" + side] for p in P]
    low = min(v.z for v in a)
    down = [a[f].z <= low + 0.012 and (a[min(f + 1, N - 1)] - a[max(f - 1, 0)]).to_2d().length * fps / 2 <= 0.12 for f in range(N)]
    runs, f = [], 0
    while f < N:
        if down[f]:
            g = f
            while g + 1 < N and down[g + 1]: g += 1
            if g - f >= 3: runs.append((f, g))
            f = g + 1
        else:
            f += 1
    return runs

def smooth(values, zero, half=3):
    return [sum((values[min(max(g, 0), N - 1)] for g in range(f - half, f + half + 1)), zero) / (2 * half + 1) for f in range(N)]

def reach(D, pos, root, mid, end, target, bias):
    """Bend a two-bone limb so `end` is at `target`, its middle joint on the side it was on (bias: the
    side to use when the limb was straight). Smallest turn of each bone: twist stays as made."""
    hint = (pos[mid] - pos[root]) + bias.normalized() * 0.02
    joint, tip = two_bone(pos[root], target, (head[mid] - head[root]).length, (head[end] - head[mid]).length, hint)
    D[root] = from_to(pos[mid] - pos[root], joint - pos[root]) @ D[root]
    D[mid] = from_to(pos[end] - pos[mid], tip - joint) @ D[mid]

def yaw_only(q):
    """The same heading, with no tip or roll: a foot flat on the floor, toes pointing where they pointed."""
    fwd = q @ -Y
    return ID.copy() if fwd.to_2d().length < 1e-4 else Quaternion(Z, math.atan2(fwd.x, -fwd.y))

def measure(frames, label):
    P = [where(off, D) for off, D in frames]
    for s, _ in SIDES:
        z = [p["Foot" + s].z - REST_ANKLE[s] for p in P]
        wander = 0.0
        for a, b in planted(P, s):
            mid = sum((P[f]["Foot" + s] for f in range(a, b + 1)), Vector()) / (b - a + 1)
            wander = max(wander, max((P[f]["Foot" + s] - mid).to_2d().length for f in range(a, b + 1)))
        toe = min((p["Toe" + s].z - head["Toe" + s].z) for p in P)
        best = (-9.0, 0, "")
        for f, ((off, D), p) in enumerate(zip(frames, P)):
            for (pt, _), nm in zip(hand_points(s, p, D), ("wrist", "knuckles", "fingertips")):
                d = depth_at(pt, p, D)[0]
                if d > best[0]: best = (d, f, nm)
        d, f, nm = best
        print("LUNA-FIT %s, %s: ankle lowest %+.0f mm, toes lowest %+.0f mm (0 = on the floor); drifts %.0f mm while down; hand nearest her body: %s %s at %.2f s" % (
            label, "left " if s == "_L" else "right", min(z) * 1000, toe * 1000, wander * 1000, nm,
            ("%.0f mm INSIDE" % (d * 1000)) if d > 0 else ("%.0f mm clear" % (-d * 1000)), f / fps))
    return P

frames = [source(f) for f in range(N)]
print("LUNA-FIT %s: %d frames at %.0f fps, hips scaled x%.3f; her surface from %d meshes, %d faces" % (tr["name"], N, fps, scale, len(used), len(polys)))
P = measure(frames, "as made")
if out_path is None:
    raise SystemExit

# ── fit: feet ──
if not NO_FEET:
    need = {}
    for s, _ in SIDES:
        low = min(p["Foot" + s].z for p in P) - REST_ANKLE[s]
        need[s] = -low if abs(low) <= 0.06 else None          # further off than that: the foot is held up on purpose
    lifts = [v for v in need.values() if v is not None]
    body = min(lifts) if lifts else 0.0
    frames = [(off + Z * body, D) for off, D in frames]
    P = [where(off, D) for off, D in frames]
    print("LUNA-FIT feet: her body moves %+.0f mm; then left foot %+.0f mm, right foot %+.0f mm" % (
        body * 1000, ((need["_L"] or body) - body) * 1000, ((need["_R"] or body) - body) * 1000))
    for s, _ in SIDES:
        extra = (need[s] - body) if need[s] is not None else 0.0
        runs = planted(P, s)
        w, pull = [0.0] * N, [Vector((0, 0, 0)) for _ in range(N)]
        for a, b in runs:
            mid = sum((P[f]["Foot" + s] for f in range(a, b + 1)), Vector()) / (b - a + 1)
            for f in range(a, b + 1):
                w[f] = 1.0
                pull[f] = Vector((mid.x - P[f]["Foot" + s].x, mid.y - P[f]["Foot" + s].y, 0.0))
        w, pull = smooth(w, 0.0), smooth(pull, Vector((0, 0, 0)))
        up, lo, ft, toe = "UpperLeg" + s, "LowerLeg" + s, "Foot" + s, "Toe" + s
        flattened = 0.0
        for f, (off, D) in enumerate(frames):
            p = P[f]
            target = p[ft] + pull[f] + Z * extra
            target.z = max(target.z, REST_ANKLE[s])
            reach(D, p, up, lo, ft, target, -Y)
            flat = D[ft].slerp(yaw_only(D[ft]), w[f])
            flattened = max(flattened, _turn(D[ft], flat))
            D[toe] = flat @ (D[ft].inverted() @ D[toe]) if w[f] < 0.999 else flat.copy()
            D[ft] = flat
        print("LUNA-FIT feet, %s: down in %d of %d frames, turned by up to %.1f deg to lie flat" % (
            "left " if s == "_L" else "right", sum(b - a + 1 for a, b in runs), N, flattened))
    P = [where(off, D) for off, D in frames]

# ── fit: hands ──
for again in range(0 if NO_HANDS else 2):          # the second go tidies what the smoothing of the first left
    for s, _ in SIDES:
        raw = []
        for f, (off, D) in enumerate(frames):
            c = Vector((0, 0, 0))
            for _ in range(5):
                worst, way = 0.0, None
                for pt, keep in hand_points(s, P[f], D):
                    d, n = depth_at(pt + c, P[f], D)
                    if n is not None and d + keep > worst: worst, way = d + keep, n
                if way is None: break
                c += way * worst
            raw.append(c)
        wide = [max((raw[min(max(g, 0), N - 1)] for g in range(f - 2, f + 3)), key=lambda v: v.length) for f in range(N)]
        push = smooth(wide, Vector((0, 0, 0)))
        if not again:
            print("LUNA-FIT hands, %s: moved out by up to %.0f mm, in %d of %d frames" % ("left " if s == "_L" else "right",
                  max(v.length for v in push) * 1000, sum(1 for v in push if v.length > 0.002), N))
        for f, (off, D) in enumerate(frames):
            if push[f].length > 0.0005:
                reach(D, P[f], "UpperArm" + s, "LowerArm" + s, "Hand" + s, P[f]["Hand" + s] + push[f], ELBOW_HINT[s])
    P = [where(off, D) for off, D in frames]
measure(frames, "fitted ")

# ── how far the fit moved things, and how fast anything now turns ──
worst_turn = max((_turn(frames[f][1][b], frames[f + 1][1][b]), b, f) for f in range(N - 1) for b in BODY)
made_turn = max((_turn(source(f)[1][b], source(f + 1)[1][b]), b, f) for f in range(N - 1) for b in BODY)
print("LUNA-FIT fastest turn in one frame: %.1f deg (%s at %.2f s); as made it was %.1f deg (%s)" % (
    worst_turn[0], worst_turn[1], worst_turn[2] / fps, made_turn[0], made_turn[1]))
out = []
for off, D in frames:
    out += [-off.x, off.z, -off.y]
    for b in BODY:
        q = D[b]
        out += [q.x, -q.z, q.y, q.w]
json.dump({"name": tr["name"], "source": str(tr.get("source", "")) + " | fitted to her body (fit_tracks.py)", "fps": fps, "seconds": tr["seconds"],
           "hips_height": 0.0, "bones": [vrm_name(b) for b in BODY], "stride": 3 + 4 * len(BODY), "frames": N,
           "data": [round(v, 5) for v in out]}, open(out_path, "w", encoding="utf-8"))
print("LUNA-FIT wrote", out_path)
