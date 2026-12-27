# Luna's happy clap, authored for her own skeleton (a one-shot emote that starts and ends in her everyday stand).
#   blender -b yumeka.blend --python make_luna_clap.py -- <out.json>
#
# Her hands come up from the stand on arcs, she claps five times in front of her chest (3.75 claps a
# second; every clap lands exactly on a frame and is held for one more), keeps her hands together for a
# moment after the last one, then they drop, swing a little past her sides and she settles. A small knee
# bounce on the beat, shoulders a little raised, a slight lean to the front and a head tilt. Her right
# hand does a little more of the travel, sits a touch higher and is tipped up a little more, so it is
# not a mirror.
#
# Her hands are placed in her CHEST's frame (CLAP_AT is written in rest-pose coordinates), so they keep
# their distance from her chest whatever her body does.
#
# About her palms meeting: palm() in luna_rig measures between BONES, and the skin of her palm is about
# 20 mm from that line at the heel of her hand (5 mm at her fingers). So skin touches skin when her palm
# centres are about 40 mm apart, not 25: at 25 mm each palm would sit 7 mm inside the other. TOUCH = 36 mm
# presses the heels of her hands 4 mm into each other and MEET turns her hands in until her fingertips
# touch as well. The script prints the palm-centre gap at every clap; LUNA_CLAP_CHECK=1 also poses her
# real mesh at the key frames and prints the gap between the SKIN of her two hands (negative = pressed
# into each other) and how far her hands, cuffs and sleeves are from her chest.
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from luna_rig import *

NAME, SECONDS = "luna_clap", 2.8
BEAT = 8 / FPS                                            # one clap every 8 frames
HITS = [(17 + 8 * k) / FPS for k in range(5)]             # 0.567, 0.833, 1.100, 1.367, 1.633 s
OPENS = [0.160, 0.158, 0.142, 0.156, 0.138]               # palm gap (m) on arrival, then after claps 1 to 4
T_HOLD = HITS[-1] + 5 / FPS                               # after the last clap her hands stay together until here
T_END = 2.36                                              # her hands are back at her sides
RISE = {"_R": (0.06, 0.45), "_L": (0.09, 0.48)}           # her right hand leads on the way up
DROP = {"_R": (T_HOLD + 0.03, T_END - 0.04), "_L": (T_HOLD, T_END)}

CLAP_AT = Vector((0.004, -0.222, 1.005))                  # where her palms meet (rest-pose coordinates, carried by her chest)
TOUCH = 0.036                                             # her palm centres (bones) at a clap: skin pressed on skin, see the note at the top
WIDEST = 0.160                                            # the palm gap at which her hands are fully fanned open
SHARE = {"_L": 0.44, "_R": 0.56}                          # how much of the travel each hand does
RAISE = {"_L": 45.0, "_R": 48.0}                          # fingers this many degrees above straight ahead
HIGHER = {"_L": Vector((0, 0, 0)), "_R": Vector((0.0, -0.002, 0.004))}      # her right hand a touch higher and further out
MEET = 12.0                                               # her hand is thick at the heel and thin at the fingers: turned in this far, heels and fingertips both touch
FAN = 8.0                                                 # fully open, her fingers fan this far outward instead
THUMB = 32.0                                              # her thumbs at the clap: lifted this far back into the plane of her hand, so they lie side by side
ELBOW = (1.4, 0.1)                                        # her elbows while clapping: out, back (down is 1)
ARC = (0.015, 0.03)                                       # on the way up and down her wrists swing out and to the front
TUCK = 4.5                                                # degrees her hips tuck under at the bottom of each bounce
FLAT = ((0, 0, -1, -3), (0, 4), 3)                        # her hand at the clap: flat
LOOSE = ((7, 9, 12, 15), (0, 0), 7)                       # and between claps: open, fingers a little relaxed
PALM_OFF = {s: (head["MiddleProximal" + s] - head["Hand" + s]) * 0.5 for s, _ in SIDES}

s_off, s_D, s_pos = stand_frame(0.0)

def swing(u):
    """Within one beat (u = 0 at a clap, 1 at the next): together for one frame, then out and back in."""
    hold = 1.0 / 8.0
    return 0.0 if u <= hold else math.sin(math.pi * (u - hold) / (1.0 - hold))

def palm_gap(t):
    """How far apart her palm centres are (m) while her hands are up."""
    if t <= HITS[0]:
        u = 1.0 - (HITS[0] - t) / BEAT
        return TOUCH + (OPENS[0] - TOUCH) * (1.0 if u < 0.5625 else swing(u))
    if t >= HITS[-1]:
        return TOUCH + 0.10 * span(t, T_HOLD, T_HOLD + 0.25)
    k = min(len(HITS) - 2, int((t - HITS[0]) / BEAT + 1e-6))
    return TOUCH + (OPENS[k + 1] - TOUCH) * swing((t - HITS[k]) / BEAT)

def beat(t, late=0.0):
    """1 at every clap, 0 half way between; late (in frames) for the parts of her that follow."""
    return 0.5 + 0.5 * math.cos(2 * math.pi * (t - HITS[0] - late / FPS) / BEAT)

def up(t, side):
    """0 = her hand hangs at her side, 1 = it is up in front of her chest."""
    (a, b), (c, d) = RISE[side], DROP[side]
    return swell(t, a, b, c, d)

def act(t):
    hips_off, hips_rot, L = stand(0.0, breath_t=t)                   # standing on the spot, breathing on
    env = swell(t, 0.06, 0.44, T_HOLD - 0.04, T_END)                  # 1 while she claps
    half = math.sin(math.pi * (t - HITS[0]) / BEAT)                   # one side per clap
    # her body: a knee bounce on the beat, a lean to the front, chest and head a few frames behind her hips
    dip = env * beat(t, 0.5)
    hips_off = hips_off + Vector((0.004 * half * env, 0.006 * env, -0.0095 * dip))
    hips_rot = rot(X, -TUCK * dip) @ hips_rot                         # her hips tuck under a little as her knees bend, so her skirt stays in front of her thighs
    L["Spine"] = rot(X, (2.0 + 0.5 * beat(t, 1.5)) * env + TUCK * env * beat(t, 1.5)) @ L["Spine"]
    after = bump(t, T_END - 0.26, T_END, T_END, T_END + 0.30)        # her hands land: she straightens a touch past upright, then settles
    hips_off = hips_off + Vector((0.0, 0.0, 0.003 * after))
    L["Chest"] = rot(X, (3.0 + 0.8 * beat(t, 2.5)) * env - 1.2 * after) @ L["Chest"]
    L["Neck"] = rot(Y, 2.0 * env) @ rot(X, -1.5 * env) @ L["Neck"]
    late_half = math.sin(math.pi * (t - HITS[0] - 3 / FPS) / BEAT)
    L["Head"] = rot(Y, (6.0 + 2.0 * late_half) * env - 1.5 * bump(t, T_END - 0.16, T_END + 0.06, T_END + 0.06, T_END + 0.34)) @ rot(X, (-5.5 + 1.8 * beat(t, 3.5)) * env) @ L["Head"]
    for side, sg in SIDES:
        L["Shoulder" + side] = rot(Y, -sg * (8.0 if side == "_L" else 7.0) * env) @ L["Shoulder" + side]
        land = T_END + (0.0 if side == "_L" else -0.04)               # her arms swing a little past her sides (and a little out, clear of her skirt) and back
        back, fore = bump(t, land - 0.30, land, land, land + 0.20), bump(t, land + 0.06, land + 0.22, land + 0.22, land + 0.38)
        L["UpperArm" + side] = rot(X, 4.5 * back - 1.8 * fore) @ rot(Y, -sg * 3.0 * back) @ L["UpperArm" + side]
    # her body with her arms still hanging: where her chest is, and where her hands come from and go back to
    D0 = solve(hips_off, hips_rot, L)
    pos0 = positions(head["Hips"] + hips_off, D0)
    Dc, chest = D0["Chest"], pos0["Chest"]
    gap = palm_gap(t)
    wide = (gap - TOUCH) / (WIDEST - TOUCH)                          # 0 at a clap, 1 fully open
    hands, W = {}, {}
    for side, sg in SIDES:
        e = up(t, side)
        el = math.radians(RAISE[side])
        thumb_side = Vector((0.0, math.sin(el), math.cos(el)))                       # up and back, toward her face
        Dh = rot(thumb_side, -sg * (MEET - (MEET + FAN) * wide)) @ hand_facing(side, Vector((0.0, -math.cos(el), math.sin(el))), -sg * X)   # fingers up and to the front, palm to her other hand
        palm_at = CLAP_AT + HIGHER[side] + Vector((sg * (TOUCH * 0.5 + (gap - TOUCH) * SHARE[side]), 0.012 * wide * wide, 0.0))
        wrist = chest + Dc @ (palm_at - Dh @ PALM_OFF[side] - head["Chest"])
        wrist = mix(pos0["Hand" + side], wrist, e) + Dc @ Vector((sg * ARC[0], -ARC[1], 0.0)) * math.sin(math.pi * e)
        hang = (pos0["LowerArm" + side] - pos0["UpperArm" + side]).normalized()      # keeps her hanging arm exactly as the stand has it
        hint = mix(hang, (Dc @ Vector((sg * ELBOW[0], ELBOW[1], -1.0))).normalized(), e)
        hands[side] = (wrist, hint)
        W["Hand" + side] = D0["Hand" + side].slerp(Dc @ Dh, e)
        thumb0 = L["ThumbProximal" + side]
        fingers(L, side, tuple(tuple(mix(a, b, wide) for a, b in zip(p, q)) if isinstance(p, tuple) else mix(p, q, wide) for p, q in zip(FLAT, LOOSE)), e)
        L["ThumbProximal" + side] = mix(thumb0, rot(X, -THUMB * (1.0 - 0.4 * wide)), e)
    return hips_off, solve(hips_off, hips_rot, L, hands=hands, W=W)

def frame(t):
    return blend((s_off, s_D), act(t), span(t, 0.0, 0.15) * (1.0 - span(t, SECONDS - 0.15, SECONDS)))   # first and last frame ARE the stand

def report():
    """Her palms at every clap and at their widest in between, and how far her arms have to reach."""
    arm_len = (head["LowerArm_L"] - head["UpperArm_L"]).length + (head["Hand_L"] - head["LowerArm_L"]).length
    for k, t in enumerate(HITS):
        for label, at in (("clap %d" % (k + 1), t), ("  widest after", t + 4.5 / FPS if k < len(HITS) - 1 else None)):
            if at is None: continue
            f = int(round(at * FPS - 0.01))
            off, D = frame(f / FPS)
            pos = positions(head["Hips"] + off, D)
            l, r = palm(pos, "_L"), palm(pos, "_R")
            reach = max((pos["Hand" + s] - pos["UpperArm" + s]).length for s, _ in SIDES)
            print("LUNA-BL %-15s frame %2d (%.3f s): palm centres %5.1f mm apart (left %s, right %s), wrist %.3f m from her shoulder joint (arm %.3f m)" % (
                label, f + 1, f / FPS, (l - r).length * 1000.0, tuple(round(v, 3) for v in l), tuple(round(v, 3) for v in r), reach, arm_len))

# ── LUNA_CLAP_CHECK=1: the same frames on her real mesh ──
_MESH = None
def mesh_check(frames, quiet=False):
    """Poses her model and measures, on her skin and clothes as the armature deforms them: the gap between
    the skin of her two hands (negative = one inside the other), and how far her hands, cuffs (the part
    of her sleeves that follows her hands), forearms and forearm sleeves are from her chest (skin and
    vest; negative = inside). frames: 0-based. Returns {frame: {what: metres}}."""
    global _MESH
    from mathutils.bvhtree import BVHTree
    if _MESH is None:
        hidden = os.environ.get("LUNA_HIDE", "Yumeka_Cos_Jacket").split(",")        # as preview_clip.py: she does not wear the jacket
        def part(g):
            if g is None: return None
            base, side = (g[:-2], g[-2:]) if g[-2:] in ("_L", "_R") else (g, "")
            if base in ("Hips", "Spine", "Chest", "Neck") or base.startswith("Breast"): return "torso"
            if base == "Hand": return "palm" + side
            if base.startswith(("Thumb", "Index", "Middle", "Ring", "Little")): return "finger" + side
            if base.startswith("LowerArm"): return "forearm" + side
            return None
        _MESH = []
        for o in bpy.data.objects:
            if o.type != "MESH" or o.name in hidden or o.name.startswith("Yumeka_Hair"): continue
            names = [g.name for g in o.vertex_groups]
            parts = []
            for v in o.data.vertices:
                best = max(v.groups, key=lambda g: g.weight, default=None)
                parts.append(part(names[best.group]) if best else None)
            if any(parts): _MESH.append((o, parts, [tuple(p.vertices) for p in o.data.polygons]))
    rest_q = {b.name: b.matrix_local.to_quaternion() for b in B}
    out = {}
    for f in frames:
        off, D = frame(f / FPS)
        for b in order:
            pb = arm.pose.bones[b.name]
            pb.rotation_mode = "QUATERNION"
            dp = D[b.parent.name] if b.parent else ID
            pb.rotation_quaternion = rest_q[b.name].inverted() @ dp.inverted() @ D[b.name] @ rest_q[b.name]
        arm.pose.bones["Hips"].location = rest_q["Hips"].inverted() @ off
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get()
        pts = {}                                           # (skin or cloth, part) -> points
        surf = {"torso": ([], []), "arm_R": ([], [])}      # verts, polygons
        for o, parts, polys in _MESH:
            eo = o.evaluated_get(dg)
            me = eo.to_mesh()
            co = [eo.matrix_world @ v.co for v in me.vertices]
            eo.to_mesh_clear()
            if len(co) != len(parts): continue
            skin = o.name == "Yumeka_Body"
            for c, p in zip(co, parts):
                if p: pts.setdefault(("skin" if skin else "cloth", p), []).append(c)
            for key, (vs, ps) in surf.items():
                if key != "torso" and not skin: continue
                want = (lambda p: p == "torso") if key == "torso" else (lambda p: p in ("palm_R", "finger_R", "forearm_R"))
                base = len(vs)
                vs.extend(co)
                ps.extend([tuple(base + i for i in poly) for poly in polys if all(want(parts[i]) for i in poly)])
        tree, rim = {}, {}
        for k, (vs, ps) in surf.items():
            tree[k] = BVHTree.FromPolygons(vs, ps)
            used = {}
            for poly in ps:
                for i in range(len(poly)):
                    e = (min(poly[i], poly[i - 1]), max(poly[i], poly[i - 1]))
                    used[e] = used.get(e, 0) + 1
            rim[k] = {n for n, poly in enumerate(ps) if any(used[(min(poly[i], poly[i - 1]), max(poly[i], poly[i - 1]))] == 1 for i in range(len(poly)))}
        def nearest(points, k):
            """Smallest distance to that surface, negative when a point is under it (an open edge of the surface does not count as under)."""
            best, at, under = 9.9, None, 0
            for c in points:
                loc, nor, idx, dist = tree[k].find_nearest(c)
                if loc is None: continue
                d = (c - loc).dot(nor)
                if d < 0.0 and (idx in rim[k] or dist > 0.04): d = dist
                elif d >= 0.0: d = dist
                under += d < 0.0
                if d < best: best, at = d, c
            return best, (at, under, len(points))
        res, where = {}, {}
        res["palms skin"], where["palms skin"] = nearest(pts.get(("skin", "palm_L"), []), "arm_R")
        res["fingers skin"], where["fingers skin"] = nearest(pts.get(("skin", "finger_L"), []), "arm_R")
        for side in ("_L", "_R"):
            res["hand%s to chest" % side], _ = nearest(pts.get(("skin", "palm" + side), []) + pts.get(("skin", "finger" + side), []), "torso")
            res["cuff%s to chest" % side], _ = nearest(pts.get(("cloth", "palm" + side), []), "torso")
            res["forearm%s to chest" % side], _ = nearest(pts.get(("skin", "forearm" + side), []), "torso")
            res["sleeve%s to chest" % side], _ = nearest(pts.get(("cloth", "forearm" + side), []), "torso")
        pos = positions(head["Hips"] + off, D)
        res["_where"] = {k: (tuple(round(v, 3) for v in head["Hand_L"] + D["Hand_L"].inverted() @ (c - pos["Hand_L"])), "%d of %d under" % (n, m)) for k, (c, n, m) in where.items() if c is not None}   # on her left hand, as rest-pose coordinates
        out[f] = res
        if not quiet:
            print("LUNA-BL mesh frame %2d (%.3f s): " % (f + 1, f / FPS) + ", ".join("%s %.0f mm" % (k, v * 1000.0) for k, v in res.items() if k[0] != "_"))
    return out

if __name__ == "__main__":
    out_path = sys.argv[sys.argv.index("--") + 1]
    check_clip(frame, SECONDS)
    report()
    write_tracks(out_path, NAME, SECONDS, frame, loop=False)
    if os.environ.get("LUNA_CLAP_CHECK", "0") == "1":
        hit = [int(round(t * FPS)) for t in HITS]
        mesh_check([0, 6, 9, 12, 14] + sorted(hit + [h + 1 for h in hit] + [h + 4 for h in hit[:-1]]) + [56, 60, 64, 68, 70, 72, 76])
