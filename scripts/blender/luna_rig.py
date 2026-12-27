# Shared by the make_*.py scripts. Runs inside Blender with her model open (yumeka.blend):
# her skeleton, the axes, small maths, a solver that turns "local rotations + where her feet and hands
# are" into what a tracks file holds, hand shapes, and the writer.
#
# Axes (Blender, her rest pose is a T-pose facing -Y): X = her LEFT, Y = her BACK, Z = up. Metres.
# Her rest: hips 0.756 m up, wrists about 1.06 m up and 0.42 m out, palms down, fingers along +-X.
# A tracks frame = hips offset from rest + for every bone the WORLD rotation away from its rest pose
# ("delta": bone.rotation = delta @ rest). Identity for every bone = the T-pose.
import json, math
import bpy
from mathutils import Matrix, Quaternion, Vector

arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
B = arm.data.bones
head = {b.name: b.head_local.copy() for b in B}          # where every joint is at rest
X, Y, Z = Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))      # her left, her back, up
ID = Quaternion()
FPS = 30
FINGERS = ("Index", "Middle", "Ring", "Little")
SIDES = (("_L", 1.0), ("_R", -1.0))                      # bone suffix, sign (her left is +X)

def rot(axis, deg): return Quaternion(axis, math.radians(deg))
def from_to(a, b): return a.normalized().rotation_difference(b.normalized())

def frame_rot(a1, b1, a2, b2):
    """The rotation that takes direction a1 to a2, and b1 (not parallel to a1) as near to b2 as that allows."""
    def basis(a, b):
        e1 = a.normalized(); e3 = e1.cross(b).normalized(); e2 = e3.cross(e1)
        return Matrix((e1, e2, e3)).transposed()
    return (basis(a2, b2) @ basis(a1, b1).transposed()).to_quaternion()

order = []
def _walk(b):
    order.append(b)
    for c in b.children: _walk(c)
for _b in B:
    if _b.parent is None: _walk(_b)
BODY = ["Hips", "Spine", "Chest", "Neck", "Head"]
for _sfx, _ in SIDES:
    BODY += [p + _sfx for p in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toe")]
    BODY += [f + j + _sfx for f in ("Thumb",) + FINGERS for j in ("Proximal", "Intermediate", "Distal")]
BODY = [b for b in BODY if b in B]                       # the bones a tracks file holds, in this order

def vrm_name(bone):
    side = {"_L": "left", "_R": "right"}.get(bone[-2:])
    if not side: return bone[0].lower() + bone[1:]
    part = {"ThumbProximal": "ThumbMetacarpal", "ThumbIntermediate": "ThumbProximal", "Toe": "Toes"}.get(bone[:-2], bone[:-2])
    return side + part

def her_bone(vrm):
    for side, tag in (("left", "_L"), ("right", "_R")):
        if vrm.startswith(side):
            part = vrm[len(side):]
            return {"ThumbMetacarpal": "ThumbProximal", "ThumbProximal": "ThumbIntermediate", "Toes": "Toe"}.get(part, part) + tag
    return vrm[0].upper() + vrm[1:]

# ── timing ──
def settle(phase, k=1.7):   # a weight shift: quick through the middle, resting on each side
    return math.tanh(k * math.sin(phase)) / math.tanh(k)

def ease(x):                # 0..1, slow out and slow in
    x = min(1.0, max(0.0, x))
    return x * x * (3.0 - 2.0 * x)

def smoother(x):            # 0..1, softer still: no jolt where the move starts or stops
    x = min(1.0, max(0.0, x))
    return x * x * x * (x * (6.0 * x - 15.0) + 10.0)

def swell(t, t0, t1, t2, t3):   # like bump(), with the softer ease: up between t0 and t1, held to t2, down by t3
    return smoother((t - t0) / (t1 - t0)) * (1.0 - smoother((t - t2) / (t3 - t2)))

def lift(t, t0, t1, t2, t3):    # swell() for a limb: off quickly and a long ease into place; on the way back it lets go slowly, then falls
    up, down = min(1.0, max(0.0, (t - t0) / (t1 - t0))), min(1.0, max(0.0, (t - t2) / (t3 - t2)))
    return smoother(1.0 - (1.0 - up) ** 1.45) * (1.0 - smoother(down ** 1.35))

def span(t, t0, t1):        # 0 before t0, 1 after t1, eased in between
    return ease((t - t0) / (t1 - t0)) if t1 > t0 else float(t >= t1)

def bump(t, t0, t1, t2=None, t3=None):   # 0, up between t0 and t1, held to t2, down by t3 (no t2/t3: straight back down by 2*t1 - t0)
    if t2 is None: t2 = t1
    if t3 is None: t3 = t2 + (t1 - t0)
    return span(t, t0, t1) * (1.0 - span(t, t2, t3))

def mix(a, b, w):           # between two rotations, positions or numbers
    return a.slerp(b, w) if isinstance(a, Quaternion) else a + (b - a) * w

def mix_pose(La, Lb, w):    # between two sets of local rotations
    return {b: mix(La.get(b, ID), Lb.get(b, ID), w) for b in set(La) | set(Lb)}

# ── joints ──
def two_bone(root, target, l1, l2, hint):
    """The middle joint of a two-bone chain from root to target, bending toward `hint`. Returns (joint, end)."""
    v = target - root
    d = min(v.length, (l1 + l2) * 0.9995)
    n = v.normalized()
    a = (l1 * l1 - l2 * l2 + d * d) / (2 * d)
    h = math.sqrt(max(0.0, l1 * l1 - a * a))
    side = hint - n * hint.dot(n)
    side = side.normalized() if side.length > 1e-5 else (-Y - n * (-Y).dot(n)).normalized()
    return root + n * a + side * h, root + n * d

def positions(hips_pos, D):
    """Where every joint is, with those world rotations (hips_pos = head["Hips"] + hips offset)."""
    pos = {}
    for b in order:
        pos[b.name] = hips_pos if b.name == "Hips" else (pos[b.parent.name] + D[b.parent.name] @ (head[b.name] - head[b.parent.name]) if b.parent else head[b.name].copy())
    return pos

def palm(pos, side):
    """About the middle of her palm (between her wrist and the root of her middle finger)."""
    return (pos["Hand" + side] + pos["MiddleProximal" + side]) * 0.5

def hand_facing(side, fingers_dir, palm_dir):
    """World rotation for a hand whose fingers point along fingers_dir and whose palm faces palm_dir
    (at rest her fingers point along +X on her left hand, -X on her right, palms down)."""
    sg = 1.0 if side == "_L" else -1.0
    return frame_rot(X * sg, -Z, Vector(fingers_dir), Vector(palm_dir))

ELBOW_HINT = {"_L": Vector((0.45, 0.35, -1.0)), "_R": Vector((-0.45, 0.35, -1.0))}   # elbows down, a little out and back

# ── how she stands (asked for on 27 Dec: "more girly"): her feet a touch closer, toes turned in a little,
#    knees leaning toward each other. solve() uses these wherever a clip does not place a foot itself ──
FEET_IN = 0.003      # each ankle this far toward the other, metres (more, and her leg warmers run into each other)
TOE_IN = 10.0        # each foot turned in by this many degrees
KNEE_IN = 0.15       # how far her knees lean toward each other (0 = straight ahead)
def foot_rest(side):
    """Where that ankle stands."""
    return head["Foot" + side] - X * ((1.0 if side == "_L" else -1.0) * FEET_IN)
def foot_turn(side):
    """How that foot is turned while it stands flat."""
    return rot(Z, -(1.0 if side == "_L" else -1.0) * TOE_IN)

def solve(hips_off, hips_rot, L, feet=None, hands=None, W=None):
    """The world rotation of every bone (what a tracks frame holds), from:
      hips_off, hips_rot  her hips: offset from rest (metres) and world rotation
      L      {bone: rotation ON TOP OF ITS PARENT, in her rest axes}; a bone not named follows its parent
      feet   {"_L": ankle position, "_R": ...}: her legs are bent to reach them (default: foot_rest(), where
             her ankles stand, so her feet stay planted). A foot stays flat and turned in (foot_turn())
             unless W names it.
      hands  {"_L": wrist position or (wrist position, elbow direction), ...}: that arm is bent to reach it,
             its elbow toward the hint (default: down, a little out and back). Hands not named: arm from L.
      W      {bone: WORLD rotation}: overrides L for that bone (a hand from hand_facing(), a lifted foot).
    """
    feet, hands, W = feet or {}, hands or {}, W or {}
    hips_pos = head["Hips"] + hips_off
    D, pos = {}, {}
    for side, sg in SIDES:
        up, lo, ft = "UpperLeg" + side, "LowerLeg" + side, "Foot" + side
        hip = hips_pos + hips_rot @ (head[up] - head["Hips"])
        knee, end = two_bone(hip, feet.get(side, foot_rest(side)), (head[lo] - head[up]).length, (head[ft] - head[lo]).length,
                             Vector((-sg * KNEE_IN, -1.0, 0.0)))
        D[up], D[lo] = from_to(head[lo] - head[up], knee - hip), from_to(head[ft] - head[lo], end - knee)
        D[ft] = W.get(ft, foot_turn(side))
        D["Toe" + side] = W.get("Toe" + side, D[ft])
    for b in order:
        n, p = b.name, b.parent
        pos[n] = hips_pos if n == "Hips" else (pos[p.name] + D[p.name] @ (head[n] - head[p.name]) if p else head[n].copy())
        if n == "Hips":
            D[n] = hips_rot
        elif n in D:
            pass
        elif n in W:
            D[n] = W[n]
        elif n[:-2] == "UpperArm" and n[-2:] in hands:
            side = n[-2:]; sg = 1.0 if side == "_L" else -1.0
            lo, hd = "LowerArm" + side, "Hand" + side
            want = hands[side]
            target, hint = want if isinstance(want, (tuple, list)) else (want, ELBOW_HINT[side])
            u0, f0 = (head[lo] - head[n]).normalized(), (head[hd] - head[lo]).normalized()
            elbow, end = two_bone(pos[n], Vector(target), (head[lo] - head[n]).length, (head[hd] - head[lo]).length, Vector(hint))
            reach = (end - pos[n]).normalized()
            out = (elbow - pos[n]) - reach * (elbow - pos[n]).dot(reach)          # which way the elbow sticks out
            hinge = out.cross(reach)                                               # the axis her elbow bends around
            if hinge.length < 1e-6: hinge = -sg * Z
            D[n] = frame_rot(u0, -sg * Z, elbow - pos[n], hinge)
            D[lo] = frame_rot(f0, -sg * Z, end - elbow, hinge)
        else:
            parent = D[p.name] if p else ID
            D[n] = parent @ L[n] if n in L else parent
    return D

# ── her hands ──
# Finger curl in degrees at the knuckle: index, middle, ring, little. Then her thumb, then the spread.
# Her thumb is either two angles (swing AWAY from her fingers, bend the same way: only for a hand that is
# open or nearly so) or, for a hand that closes, three numbers: where her thumb TIP rests (thumb_reach).
# The two angles cannot fold a thumb over her palm: with big numbers it swings back toward her wrist and
# comes out through her cuff, which is how her first peace sign looked.
HAND_SHAPES = {
    "relaxed": ((14, 19, 24, 29), (10, 8), 0),
    "open":    ((2, 3, 4, 6), (0, 0), 6),
    "fist":    ((82, 86, 88, 90), (52, -6, -29), 0),   # her thumb across her index and middle fingers
    "point":   ((3, 84, 87, 90), (52, -4, -29), 0),    # ... across her middle finger
    "peace":   ((2, 3, 86, 90), (50, 4, -29), 9),      # ... holding her ring finger down
    "soft":    ((40, 46, 52, 58), (66, -30, -16), 0),  # loosely curled, a hand held near her mouth: thumb beside her index
}
THUMB = ("ThumbProximal", "ThumbIntermediate", "ThumbDistal")

def thumb_reach(side, tip_mm, bulge=(0.0, -0.5, -1.0)):
    """The rotations (on top of her hand, like L) that put her thumb tip at tip_mm: millimetres from her
    wrist in her LEFT hand's rest axes (x along her fingers, -y toward her thumb's side, -z out of her
    palm), mirrored for her right hand. Her thumb's two joints bend by the same amount and bulge toward
    `bulge` (out of her palm and to her thumb's side), like a thumb laid over curled fingers."""
    sg = 1.0 if side == "_L" else -1.0
    mirror = lambda v: Vector((sg * v[0], v[1], v[2]))
    names = [part + side for part in THUMB]
    joints = [head[n] for n in names] + [B[names[-1]].tail_local.copy()]
    segs = [joints[i + 1] - joints[i] for i in range(3)]
    l1, l2, l3 = (seg.length for seg in segs)
    to = head["Hand" + side] + mirror(Vector(tip_mm) / 1000.0) - joints[0]
    reach = min(to.length, (l1 + l2 + l3) * 0.999)
    span_of = lambda th: math.hypot(l1 + l2 * math.cos(th) + l3 * math.cos(2 * th), l2 * math.sin(th) + l3 * math.sin(2 * th))
    lo, hi = 0.0, math.radians(110.0)                    # the bend at each joint that makes her thumb span `reach`
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if span_of(mid) > reach else (lo, mid)
    th = (lo + hi) / 2
    lift = math.atan2(l2 * math.sin(th) + l3 * math.sin(2 * th), l1 + l2 * math.cos(th) + l3 * math.cos(2 * th))
    n = to.normalized()
    b = mirror(Vector(bulge)); b = (b - n * b.dot(n)).normalized()
    out, prev = {}, ID
    for i in range(3):
        a = i * th - lift                                # this segment's angle from the line to her thumb tip
        D = from_to(prev @ segs[i], n * math.cos(a) - b * math.sin(a)) @ prev
        out[names[i]] = prev.inverted() @ D
        prev = D
    return out

def fingers(L, side, shape="relaxed", amount=1.0):
    """Puts a hand shape into L (local rotations) for that side. amount 0..1: 0 leaves the hand as L has it
    (the stand's relaxed hand), 1 is the full shape, so a hand can open or close over time without a pop."""
    sg = 1.0 if side == "_L" else -1.0
    curls, thumb, spread = HAND_SHAPES[shape] if isinstance(shape, str) else shape
    def put(bone, q): L[bone] = mix(L.get(bone, ID), q, min(1.0, max(0.0, amount)))
    for i, f in enumerate(FINGERS):
        c = curls[i]
        fan = spread * (i - 1.2)                         # index away from the little finger
        put(f + "Proximal" + side, rot(Z, sg * fan) @ rot(Y, sg * c))
        put(f + "Intermediate" + side, rot(Y, sg * min(c * 1.15 + 4.0, 100.0)))
        put(f + "Distal" + side, rot(Y, sg * c * 0.75))
    if len(thumb) == 3:                                  # where her thumb tip rests
        for bone, q in thumb_reach(side, thumb).items(): put(bone, q)
        return L
    fold, bend = thumb
    put("ThumbProximal" + side, rot(Z, -sg * fold) @ rot(Y, sg * fold * 0.6))
    put("ThumbIntermediate" + side, rot(Z, -sg * bend))
    put("ThumbDistal" + side, rot(Z, -sg * bend * 0.6))
    return L

# ── her body's surface (rest pose), to keep hands out of her chest, face and skirt ──
_VERTS = None
def front_at(z, x=0.0, half=0.03, back=False):
    """The Y of her front-most surface (most negative Y; back=True: her back-most) near height z and
    side offset x, within `half` metres, in her REST pose. None when nothing is there."""
    global _VERTS
    if _VERTS is None:
        _VERTS = [o.matrix_world @ v.co for o in bpy.data.objects if o.type == "MESH" for v in o.data.vertices]
    ys = [v.y for v in _VERTS if abs(v.z - z) <= half and abs(v.x - x) <= half]
    return (max(ys) if back else min(ys)) if ys else None

# ── her everyday stand (the main idle): emotes start and end here, so they blend with it ──
STAND_S = 8.0
def stand(t=0.0, breath_t=None):
    """Her main idle at second t of its 8 s loop: (hips_off, hips_rot, L). Weight settling from leg to leg,
    her chest and head following late, three breaths a loop. Her arms hang close to her with her elbows in,
    her forearms a little out and her wrists bent back, so her hands flare out beside her skirt.
    breath_t: her breathing at this second instead (stand(0.0, breath_t=t) = standing still on the spot,
    but breathing on)."""
    w = 2 * math.pi / STAND_S
    s = settle(w * t)                       # +1 = weight on her left leg
    s_chest, s_head, s_arm = settle(w * (t - 0.30)), settle(w * (t - 0.65)), settle(w * (t - 0.45))
    breath = math.sin(3 * w * (t if breath_t is None else breath_t) - 0.4)
    look = math.sin(w * t + 1.1)
    hips_off = Vector((0.021 * s, -0.004 * math.sin(w * t + 0.6), -0.004 - 0.003 * s * s + 0.001 * breath))   # no lower: her thighs come forward under her skirt
    hips_rot = rot(Y, -3.4 * s) @ rot(Z, 1.8 * settle(w * (t - 0.15))) @ rot(X, 1.0)
    L = {
        "Spine": rot(Y, 1.4 * s_chest) @ rot(X, -0.6 + 0.3 * breath),
        "Chest": rot(Y, 2.6 * s_chest) @ rot(Z, -2.2 * s_chest) @ rot(X, -1.0 - 0.9 * breath),
        "Neck": rot(Y, 0.8 * s_head) @ rot(X, 0.4 * breath),
        "Head": rot(Y, 2.4 * s_head) @ rot(Z, 3.5 * look) @ rot(X, 1.5 + 1.2 * math.sin(2 * w * t + 0.5)),
    }
    for side, sg in SIDES:
        swing = 2.2 * s_arm * sg                                   # the arm on the weight side drifts back
        L["Shoulder" + side] = rot(Y, sg * (1.5 - 1.1 * breath))
        L["UpperArm" + side] = rot(X, -3.0 + swing + 0.6 * breath) @ rot(Y, sg * (79.0 - 0.8 * breath + 1.2 * s_arm * sg))
        L["LowerArm" + side] = rot(Y, -sg * 13.0) @ rot(Z, -sg * (15.0 + 2.0 * settle(w * (t - 0.7)) * sg))     # out a little, and forward
        L["Hand" + side] = rot(Z, -sg * 6.0) @ rot(Y, -sg * (30.0 + 2.5 * settle(w * (t - 0.9)) * sg))          # wrist bent back: her hand flares out
        for i, f in enumerate(FINGERS):
            curl = (9.0, 14.0, 17.0, 11.0)[i] + 1.5 * breath        # soft and nearly straight, her little finger lifted
            L[f + "Proximal" + side] = rot(Y, sg * curl)
            L[f + "Intermediate" + side] = rot(Y, sg * (curl + 6.0))
            L[f + "Distal" + side] = rot(Y, sg * (curl * 0.7))
        L["ThumbProximal" + side] = rot(Z, -sg * 10.0)
        L["ThumbIntermediate" + side] = rot(Z, -sg * 8.0)
    return hips_off, hips_rot, L

def stand_frame(t=0.0):
    """Her everyday stand, solved: (hips_off, D, pos). pos = where every joint is (pos["Hand_L"] = her left wrist)."""
    hips_off, hips_rot, L = stand(t)
    D = solve(hips_off, hips_rot, L)
    return hips_off, D, positions(head["Hips"] + hips_off, D)

def blend(a, b, w, bones=None):
    """Between two solved frames (hips_off, D): w = 0 gives a, 1 gives b. bones: only these come from b."""
    (oa, Da), (ob, Db) = a, b
    w = min(1.0, max(0.0, w))
    D = {n: (Da[n].slerp(Db[n], w) if bones is None or n in bones else Da[n]) for n in Da}
    return (mix(oa, ob, w) if bones is None or "Hips" in bones else oa), D

# ── follow-through: what keeps a clip from looking driven by a machine ──
# A clip says where her hands, chest and hips should be at every moment. Played back as written, every part
# of her starts and stops on the same frame and stands dead still in between. fluid() puts a soft spring
# between what the clip asks for and what she does:
#   - a hand the clip places arrives a touch too far and settles, instead of stopping dead
#   - how that hand is turned, and her fingers, trail her wrist (they drag behind and catch up)
#   - an arm that only hangs swings a little in the room's axes when her body moves (upper arm, then
#     forearm, then hand: each looser than the one before)
#   - her hips and chest ease into every lean, and a lifted foot never goes past the floor
# "ahead" channels look a moment into the clip, so the spring does not make them late (a beat stays on
# its beat); the trailing ones are meant to be late.
def rig(hips_off, hips_rot, L, feet=None, hands=None, W=None):
    """What solve() takes, as one bundle: a clip's frame before it is solved."""
    return {"hips_off": hips_off, "hips_rot": hips_rot, "L": L, "feet": dict(feet or {}), "hands": dict(hands or {}), "W": dict(W or {})}

FLUID = {              # how fast it follows (Hz), damping (under 1: a little too far, then settles), ahead?
    "hips":   (3.0, 0.85, True),
    "body":   (2.4, 0.65, True),       # spine, chest, neck, head, shoulders
    "wrist":  (2.4, 0.45, True),       # where a placed hand is: one small bounce as it arrives
    "hand":   (2.2, 0.50, False),      # how a placed hand is turned
    "finger": (2.8, 0.60, False),
    "foot":   (3.5, 1.00, True),
    "arm":    ((1.5, 0.50), (1.7, 0.50), (1.9, 0.45)),     # a hanging arm: upper arm, forearm, hand
}
_SOFT = ["Spine", "Chest", "Neck", "Head", "Shoulder_L", "Shoulder_R"]
_DIGITS = [f + j + s for s, _ in SIDES for f in ("Thumb",) + FINGERS for j in ("Proximal", "Intermediate", "Distal")]

def _spring_vec(xs, hz, zeta, dt, x0=None):
    w = 2.0 * math.pi * hz
    x, v, out = (xs[0] if x0 is None else x0).copy(), Vector((0.0, 0.0, 0.0)), []
    for target in xs:
        v = v + ((target - x) * (w * w) - v * (2.0 * zeta * w)) * dt
        x = x + v * dt
        out.append(x.copy())
    return out

def _spring_rot(qs, hz, zeta, dt, q0=None):
    w = 2.0 * math.pi * hz
    q, av, out = (qs[0] if q0 is None else q0).copy(), Vector((0.0, 0.0, 0.0)), []
    for target in qs:
        d = target @ q.inverted()
        if d.w < 0.0: d.negate()
        axis, angle = d.to_axis_angle()
        av = av + (Vector(axis) * (angle * w * w) - av * (2.0 * zeta * w)) * dt
        if av.length > 1e-9:
            q = Quaternion(av.normalized(), av.length * dt) @ q
            q.normalize()
        out.append(q.copy())
    return out

def fluid(rig_at, seconds, loop=False, tail=0.0, tune=None):
    """rig_at(t) -> rig(...), the clip as written. Returns (seconds, frame): frame(t) -> (hips_off, D) with
    follow-through. loop: an idle (it is run three times over and the last round kept, so it still joins
    itself). tail: seconds added after a one-shot for her to settle in (rig_at is asked past its end, where
    it should be standing). tune: {channel: values} instead of FLUID's, for a clip that must be crisper."""
    P = dict(FLUID); P.update(tune or {})
    SUB = 4
    dt = 1.0 / (FPS * SUB)
    total = seconds if loop else seconds + tail
    frames = int(round(total * FPS))                      # output frames 0..frames (a loop: `frames` is 0 again)
    N = frames * SUB + (0 if loop else 1)
    laps = 3 if loop else 1
    raw = [rig_at(i * dt) for i in range(N)]
    r0 = raw[0]
    def run(get, key):
        hz, zeta, lead = P[key]
        xs = [get(r) for r in raw]
        first = xs[0]
        k = int(round(2.0 * zeta / (2.0 * math.pi * hz) / dt)) if lead else 0
        if k: xs = (xs[k:] + xs[:k]) if loop else (xs[k:] + [xs[-1]] * k)
        spring = _spring_rot if isinstance(first, Quaternion) else _spring_vec
        return spring(xs * laps, hz, zeta, dt, None if loop else first)[-N:]
    placed = lambda r, s: (lambda v: Vector(v[0]) if isinstance(v, (tuple, list)) else Vector(v))(r["hands"][s])
    hips_off, hips_rot = run(lambda r: r["hips_off"], "hips"), run(lambda r: r["hips_rot"], "hips")
    Lf = {b: run(lambda r, b=b: r["L"][b], "body") for b in _SOFT if b in r0["L"]}
    Lf.update({b: run(lambda r, b=b: r["L"][b], "finger") for b in _DIGITS if b in r0["L"]})
    wrist = {s: run(lambda r, s=s: placed(r, s), "wrist") for s in r0["hands"]}
    Wf = {"Hand" + s: run(lambda r, s=s: r["W"]["Hand" + s], "hand") for s in r0["hands"] if "Hand" + s in r0["W"]}
    Wf.update({b: run(lambda r, b=b: r["W"][b], "foot") for b in r0["W"] if b[:-2] in ("Foot", "Toe")})
    feet = {s: run(lambda r, s=s: Vector(r["feet"][s]), "foot") for s in r0["feet"]}
    def at(i):
        r = raw[i]
        L, W = dict(r["L"]), dict(r["W"])
        for b, ys in Lf.items(): L[b] = ys[i]
        for b, ys in Wf.items(): W[b] = ys[i]
        hands = {s: ((wrist[s][i], v[1]) if isinstance(v, (tuple, list)) else wrist[s][i]) for s, v in r["hands"].items()}
        return hips_off[i], hips_rot[i], L, {s: feet[s][i] for s in feet}, hands, W
    swing, say = {}, []
    hanging = [s for s, _ in SIDES if s not in r0["hands"]]
    if hanging:
        solved = [solve(*at(i)) for i in range(N)]
        for s in hanging:
            for part, (hz, zeta) in zip(("UpperArm", "LowerArm", "Hand"), P["arm"]):
                b = part + s
                if b in r0["W"]: continue
                xs = [D[b] for D in solved]
                swing[b] = _spring_rot(xs * laps, hz, zeta, dt, None if loop else xs[0])[-N:]
            b = "LowerArm" + s
            if b in swing: say.append("her hanging %s forearm swings up to %.1f deg off the clip" % (
                "left" if s == "_L" else "right", max(_turn(swing[b][i], solved[i][b]) for i in range(N))))
    for s in wrist:
        say.append("her %s wrist is up to %.0f mm off the clip" % ("left" if s == "_L" else "right", max((wrist[s][i] - placed(raw[i], s)).length for i in range(N)) * 1000.0))
        if "Hand" + s in Wf: say.append("that hand trails by up to %.0f deg" % max(_turn(Wf["Hand" + s][i], raw[i]["W"]["Hand" + s]) for i in range(N)))
    out = []
    for f in range(frames + (0 if loop else 1)):
        ho, hr, L, ft, hands, W = at(f * SUB)
        for b, ys in swing.items(): W[b] = ys[f * SUB]
        out.append((ho, solve(ho, hr, L, ft, hands, W)))
    print("LUNA-BL fluid: " + "; ".join(say))
    def frame(t):
        f = int(round(t * FPS))
        return out[f % frames] if loop else out[min(max(f, 0), frames)]
    return total, frame

# ── checking a clip before anyone looks at it ──
def _turn(a, b):            # degrees between two rotations (q and -q are the same rotation)
    d = abs(a.dot(b))
    return 0.0 if d > 0.999998 else math.degrees(2.0 * math.acos(d))       # under a fifth of a degree: rounding

def check_clip(frame, seconds, loop=False, planted=("_L", "_R")):
    """Prints and returns the numbers that catch the usual faults: how far the first and last frame are
    from her everyday stand, how far a planted ankle slides, the fastest turn of any bone in one frame
    (a pop), and the smallest gap between her palms."""
    n = int(round(seconds * FPS)) + 1
    s_off, s_D, s_pos = stand_frame(0.0)
    def away(off, D):
        deg = max(_turn(D[b], s_D[b]) for b in BODY)
        return deg, (off - s_off).length * 1000.0
    out = {"slip_mm": 0.0, "pop_deg": 0.0, "pop_at": "", "palms_mm": 1e9, "palms_at": 0.0}
    prev = None
    for f in range(n):
        t = f / FPS
        off, D = frame(t % seconds if loop else t)
        pos = positions(head["Hips"] + off, D)
        for side in planted:
            out["slip_mm"] = max(out["slip_mm"], (pos["Foot" + side] - foot_rest(side)).length * 1000.0)
        gap = (palm(pos, "_L") - palm(pos, "_R")).length * 1000.0
        if gap < out["palms_mm"]: out["palms_mm"], out["palms_at"] = gap, t
        if prev is not None:
            for b in BODY:
                turn = _turn(D[b], prev[b])
                if turn > out["pop_deg"]: out["pop_deg"], out["pop_at"] = turn, "%s at %.2f s" % (b, t)
        prev = D
        if f == 0: out["start_deg"], out["start_mm"] = away(off, D)
        if f == n - 1: out["end_deg"], out["end_mm"] = away(off, D)
    print("LUNA-BL check: first frame %.1f deg / %.1f mm from her stand, last frame %.1f deg / %.1f mm; planted ankles slide %.1f mm at most; "
          "fastest turn %.1f deg in one frame (%s); palms nearest %.0f mm apart at %.2f s" % (
              out["start_deg"], out["start_mm"], out["end_deg"], out["end_mm"], out["slip_mm"], out["pop_deg"], out["pop_at"], out["palms_mm"], out["palms_at"]))
    return out

# ── writing a tracks file ──
def write_tracks(out_path, name, seconds, frame, loop=True, source="Blender, authored for her skeleton"):
    """frame(t) -> (hips_off, D) with D from solve(). loop: the last frame is the first again (an idle);
    not loop: a one-shot that runs from 0 to `seconds`."""
    n = int(round(seconds * FPS)) + 1
    data = []
    for f in range(n):
        hips_off, D = frame((f % (n - 1)) / FPS if loop else f / FPS)
        data += [-hips_off.x, hips_off.z, -hips_off.y]
        for b in BODY:
            q = D[b]
            data += [q.x, -q.z, q.y, q.w]
    tr = {"name": name, "source": source, "fps": float(FPS), "seconds": seconds, "hips_height": 0.0,
          "bones": [vrm_name(b) for b in BODY], "stride": 3 + 4 * len(BODY), "frames": n, "data": [round(v, 5) for v in data]}
    json.dump(tr, open(out_path, "w", encoding="utf-8"))
    print("LUNA-BL wrote", out_path, n, "frames,", len(BODY), "bones")
    return tr
