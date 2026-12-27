# Blender, headless: author an idle for her own skeleton and write it as tracks JSON (the format
# LunaAnimSetup bakes from). Motion is layered: a weight shift that settles on each side, her chest and
# head following late, breathing on its own rhythm, arms hanging with a little drag, feet planted (IK).
#   blender -b yumeka.blend --python make_idle.py -- main_idle out.json
import sys, json, math
import bpy
from mathutils import Quaternion, Vector

which, out_path = sys.argv[sys.argv.index("--") + 1:][:2]
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
B = arm.data.bones
head = {b.name: b.head_local.copy() for b in B}
X, Y, Z = Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))      # her left, her back, up
def rot(axis, deg): return Quaternion(axis, math.radians(deg))
def from_to(a, b): return a.normalized().rotation_difference(b.normalized())

FPS, SECONDS = 30, 8.0
N = int(SECONDS * FPS) + 1
FINGERS = ("Index", "Middle", "Ring", "Little")

def settle(phase):          # a weight shift: quick through the middle, resting on each side
    return math.tanh(1.7 * math.sin(phase)) / math.tanh(1.7)

def main_idle(t):
    """t in seconds -> (hips offset, hips rotation, {bone: local rotation in rest axes}, finger curl)"""
    w = 2 * math.pi / SECONDS
    s = settle(w * t)                       # +1 = weight on her left leg
    s_chest = settle(w * (t - 0.30))
    s_head = settle(w * (t - 0.65))
    s_arm = settle(w * (t - 0.45))
    breath = math.sin(3 * w * t - 0.4)      # three breaths a loop
    look = math.sin(w * t + 1.1)
    hips_off = Vector((0.017 * s, -0.004 * math.sin(w * t + 0.6), -0.004 - 0.003 * s * s + 0.001 * breath))
    hips_rot = rot(Y, -2.6 * s) @ rot(Z, 1.6 * settle(w * (t - 0.15))) @ rot(X, 1.0)
    L = {
        "Spine": rot(Y, 1.4 * s_chest) @ rot(X, -0.6 + 0.3 * breath),
        "Chest": rot(Y, 2.6 * s_chest) @ rot(Z, -2.2 * s_chest) @ rot(X, -1.0 - 0.9 * breath),
        "Neck": rot(Y, 0.8 * s_head) @ rot(X, 0.4 * breath),
        "Head": rot(Y, 2.4 * s_head) @ rot(Z, 3.5 * look) @ rot(X, 1.5 + 1.2 * math.sin(2 * w * t + 0.5)),
    }
    for side, sg in (("_L", 1.0), ("_R", -1.0)):
        swing = 2.2 * s_arm * sg                                   # the arm on the weight side drifts back
        L["Shoulder" + side] = rot(Y, sg * (3.0 - 1.1 * breath))
        L["UpperArm" + side] = rot(X, -5.0 + swing + 0.6 * breath) @ rot(Y, sg * (73.0 - 0.8 * breath + 1.2 * s_arm * sg))
        L["LowerArm" + side] = rot(Z, -sg * (13.0 + 2.0 * settle(w * (t - 0.7)) * sg))
        L["Hand" + side] = rot(Z, -sg * 4.0) @ rot(Y, sg * 6.0)
        for i, f in enumerate(FINGERS):
            curl = 14.0 + 5.0 * i + 1.5 * breath
            L[f + "Proximal" + side] = rot(Y, sg * curl)
            L[f + "Intermediate" + side] = rot(Y, sg * (curl + 6.0))
            L[f + "Distal" + side] = rot(Y, sg * (curl * 0.7))
        L["ThumbProximal" + side] = rot(Z, -sg * 10.0)
        L["ThumbIntermediate" + side] = rot(Z, -sg * 8.0)
    return hips_off, hips_rot, L

MAKERS = {"main_idle": main_idle}
make = MAKERS[which]

order = []
def walk(b):
    order.append(b)
    for c in b.children: walk(c)
for b in B:
    if b.parent is None: walk(b)
BODY = ["Hips", "Spine", "Chest", "Neck", "Head"]
for sfx in ("_L", "_R"):
    BODY += [p + sfx for p in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toe")]
    BODY += [f + j + sfx for f in ("Thumb",) + FINGERS for j in ("Proximal", "Intermediate", "Distal")]
BODY = [b for b in BODY if b in B]

def vrm_name(bone):
    side = {"_L": "left", "_R": "right"}.get(bone[-2:])
    if not side: return bone[0].lower() + bone[1:]
    part = {"ThumbProximal": "ThumbMetacarpal", "ThumbIntermediate": "ThumbProximal", "Toe": "Toes"}.get(bone[:-2], bone[:-2])
    return side + part

def leg(side, hips_pos, hips_rot):
    """Feet stay where they stand: two-bone IK, knee forward. Returns world rotations for the leg bones."""
    up, lo, ft = "UpperLeg" + side, "LowerLeg" + side, "Foot" + side
    hip = hips_pos + hips_rot @ (head[up] - head["Hips"])
    ankle = head[ft]
    l1, l2 = (head[lo] - head[up]).length, (head[ft] - head[lo]).length
    v = ankle - hip
    d = min(v.length, (l1 + l2) * 0.9995)
    n = v.normalized()
    a = (l1 * l1 - l2 * l2 + d * d) / (2 * d)
    h = math.sqrt(max(0.0, l1 * l1 - a * a))
    fwd = (-Y - n * (-Y).dot(n)).normalized()
    knee = hip + n * a + fwd * h
    d_up = from_to(head[lo] - head[up], knee - hip)
    d_lo = from_to(head[ft] - head[lo], (hip + n * d) - knee)
    return {up: d_up, lo: d_lo, ft: Quaternion(), "Toe" + side: Quaternion()}, h

data, worst_knee = [], 0.0
for f in range(N):
    t = (f % (N - 1)) / FPS                 # the last frame is the first again
    hips_off, hips_rot, L = make(t)
    D = {}
    legs = {}
    for side in ("_L", "_R"):
        rots, h = leg(side, head["Hips"] + hips_off, hips_rot)
        legs.update(rots); worst_knee = max(worst_knee, h)
    for b in order:
        if b.name == "Hips": D[b.name] = hips_rot
        elif b.name in legs: D[b.name] = legs[b.name]
        else:
            parent = D[b.parent.name] if b.parent else Quaternion()
            D[b.name] = parent @ L[b.name] if b.name in L else parent
    data += [-hips_off.x, hips_off.z, -hips_off.y]
    for b in BODY:
        q = D[b]
        data += [q.x, -q.z, q.y, q.w]
stride = 3 + 4 * len(BODY)
tr = {"name": which, "source": "Blender, authored for her skeleton (make_idle.py)", "fps": float(FPS), "seconds": SECONDS, "hips_height": 0.0,
      "bones": [vrm_name(b) for b in BODY], "stride": stride, "frames": N, "data": [round(v, 5) for v in data]}
json.dump(tr, open(out_path, "w", encoding="utf-8"))
print("LUNA-BL wrote", out_path, N, "frames,", len(BODY), "bones; knees come forward at most %.1f cm" % (worst_knee * 100))
