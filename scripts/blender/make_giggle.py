# Her GIGGLE emote (a one-shot, 2.7 s, from her everyday stand and back to it): she giggles behind her hand.
#   blender -b yumeka.blend --python make_giggle.py -- <out.json>
# Her right hand comes up on an arc to just in front of her mouth, loosely curled, its cuff under her chin; her
# shoulders bob about five times a second, fading out; she leans in a little, forward and to her right, her head
# tilts toward the hand and dips, her knees give a little; her left arm hangs a little out and back, hand flared.
# Then the hand comes down on a wider arc, swings a touch past her side, and she settles into the stand.
# It prints the usual check_clip line, plus the hand's gap to her face and how far her thighs point into her skirt.
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from luna_rig import *

out = sys.argv[sys.argv.index("--") + 1]
SECONDS = 2.7
s_off, s_D, s_pos = stand_frame(0.0)                      # her everyday stand: the clip starts and ends exactly here

# ── when things happen (seconds) ──
UP0, UP1 = 0.10, 0.62                                     # her hand goes up
G0, G1 = 0.58, 1.74                                       # the giggle
DN0, DN1 = 1.70, 2.28                                     # her hand comes down

# ── her mouth and the hand in front of it, in her head's rest axes (they follow her head) ──
MOUTH = Vector((0.0, -0.050, 1.148))                      # her lips in the rest pose (measured from her mouth shape keys)
KNUCKLE = MOUTH + Vector((0.004, -0.074, 0.006))          # where the root of her middle finger is held
FINGERS_DIR = Vector((0.50, 0.28, 0.90))                  # fingers up, leaning across her mouth and back toward it (keeps the cuff off her chest)
PALM_DIR = Vector((-0.3, 1.0, -0.30))                     # palm to her face
MID_FACING = hand_facing("_R", (0.25, -0.9, 0.35), (0.9, 0.1, -0.3))    # half way up: fingers forward, palm inward
SOFT = (HAND_SHAPES["soft"][0], (-8, 12), 0)              # the "soft" curl, with her thumb kept in beside her fingers (spread out, it comes through her cuff)
KNUCKLE_REST = head["MiddleProximal_R"] - head["Hand_R"]
_reach = (s_pos["Hand_R"] - s_pos["UpperArm_R"]).normalized()
_elbow = s_pos["LowerArm_R"] - s_pos["UpperArm_R"]
ELBOW_STAND = (_elbow - _reach * _elbow.dot(_reach)).normalized()      # which way her elbow sticks out in the stand, so the arm starts as it hangs
ELBOW_UP = Vector((-0.78, -0.26, -0.57)).normalized()     # at her mouth: elbow out to her side, so her sleeve stays off her chest
ARC_UP, ARC_DOWN = Vector((-0.215, -0.245, 0.90)), Vector((-0.240, -0.220, 0.95))   # the wrist's path bends toward these

def giggle(t):
    """How strong the giggle is (0..1) and where in a bob it is: about 5.5 bobs a second, slowing and fading."""
    tau = min(max(t - G0, 0.0), G1 - G0)
    amp = span(t, G0, G0 + 0.10) * (1.0 - 0.55 * span(t, G0 + 0.25, G1)) * (1.0 - span(t, G1 - 0.20, G1))
    return amp, 2 * math.pi * (5.5 * tau - 0.5 * tau * tau)

def follow_hand(D, side, share=0.5):
    """Rolls her forearm part of the way round to her hand, so the turn is not all taken at her wrist."""
    lo, hd = "LowerArm" + side, "Hand" + side
    axis = (head[hd] - head[lo]).normalized()
    q = D[lo].inverted() @ D[hd]                          # her hand against her forearm, in rest axes
    along = axis * Vector((q.x, q.y, q.z)).dot(axis)
    twist = Quaternion((q.w, along.x, along.y, along.z))
    if twist.magnitude < 1e-6: return
    twist.normalize()
    D[lo] = D[lo] @ ID.slerp(twist, share)

def tip(pos, D, bone):
    return pos[bone] + D[bone] @ (B[bone].tail_local - B[bone].head_local)

def pose(t):
    hips_off, hips_rot, L = stand(0.0)
    ant = bump(t, 0.0, 0.15, 0.15, 0.36)                  # a small breath in before she folds into it
    def lean_at(x): return span(x, 0.16, 0.62) * (1.0 - span(x, 1.74, 2.30))
    lean, lean_c, lean_h = lean_at(t), lean_at(t - 0.04), lean_at(t - 0.08)     # hips first, chest and head a little late
    rec = bump(t, 2.00, 2.30, 2.30, 2.64)                 # coming back up: a touch taller, then down into the stand
    amp, ph = giggle(t)
    b_sh, b_shl, b_ch, b_hd = amp * math.sin(ph), amp * math.sin(ph - 0.35), amp * math.sin(ph - 0.8), amp * math.sin(ph - 1.5)

    # Her knees give only a little, her hips come forward as they do without tipping, and each bob lifts her from
    # there rather than dropping her further: her skirt hangs from her hips, and once her thighs point about 3 degrees
    # further forward than in the stand they come through its front (the last check prints the angle).
    hips_off = hips_off + Vector((-0.003 * lean, -0.018 * lean, -0.004 * lean + 0.002 * ant + 0.002 * rec + 0.002 * (amp + b_sh)))
    hips_rot = rot(Y, -0.6 * lean) @ rot(X, -0.5 * ant) @ hips_rot
    L["Spine"] = rot(X, 2.2 * lean_c - 1.0 * ant + 1.0 * b_ch) @ rot(Y, -1.2 * lean_c) @ L["Spine"]
    L["Chest"] = rot(X, 2.8 * lean_c - 1.5 * ant - 1.0 * rec + 1.8 * b_ch) @ rot(Y, -1.6 * lean_c) @ rot(Z, 3.5 * lean_c) @ L["Chest"]
    L["Neck"] = rot(X, 1.2 * lean_h - 1.0 * ant) @ rot(Y, -2.0 * lean_h) @ L["Neck"]
    L["Head"] = rot(X, 3.5 * lean_h - 2.0 * ant + 1.8 * b_hd) @ rot(Y, -6.5 * lean_h + 0.8 * b_hd) @ rot(Z, 3.0 * lean_h) @ L["Head"]
    up_r = 9.0 * lean + 3.0 * ant + 9.0 * b_sh            # her shoulders scrunch up and bob (degrees)
    up_l = 6.0 * lean + 3.0 * ant + 8.5 * b_shl
    L["Shoulder_R"] = rot(Y, up_r) @ L["Shoulder_R"]
    L["Shoulder_L"] = rot(Y, -up_l) @ L["Shoulder_L"]

    # her left arm: still hangs when its shoulder lifts (a touch late, so it shakes a little), a little out from her
    # skirt and back with the lean, elbow bent a bit more, hand flared out
    hang = 6.0 * lean_c + 3.0 * ant + 8.0 * amp * math.sin(ph - 0.55)
    L["UpperArm_L"] = rot(X, 2.0 * lean_c) @ rot(Y, hang - 2.0 * lean_c) @ L["UpperArm_L"]
    L["LowerArm_L"] = rot(Z, -12.0 * lean_h) @ L["LowerArm_L"]
    L["Hand_L"] = rot(Y, -24.0 * lean_h) @ L["Hand_L"]
    fingers(L, "_L", "open", 0.45 * lean_h)

    # her right hand: to her mouth on an arc, and down again on a wider one
    u = span(t, UP0, UP1) * (1.0 - span(t, DN0, DN1))
    fingers(L, "_R", SOFT, span(t, UP0 + 0.10, UP1 - 0.06) * (1.0 - span(t, DN0 + 0.08, DN1 - 0.06)))
    D0 = solve(hips_off, hips_rot, L)                     # once without the hand, to know where her head is
    pos0 = positions(head["Hips"] + hips_off, D0)
    at_mouth = D0["Head"] @ hand_facing("_R", FINGERS_DIR, PALM_DIR)
    knuckle = pos0["Head"] + D0["Head"] @ (KNUCKLE - head["Head"]) + Vector((0.0, 0.0, 0.004 * b_sh))
    end = knuckle - at_mouth @ KNUCKLE_REST                # her wrist when the hand is at her mouth
    arc = mix(ARC_UP, ARC_DOWN, span(t, 0.9, 1.4))
    wrist = s_pos["Hand_R"] * (1 - u) ** 2 + arc * 2 * u * (1 - u) + end * u ** 2
    wrist += Vector((-0.005, 0.024, 0.003)) * bump(t, DN1 - 0.16, DN1 + 0.05, DN1 + 0.05, DN1 + 0.34)    # it swings a little past her side, then hangs
    hand = s_D["Hand_R"].slerp(MID_FACING, u).slerp(MID_FACING.slerp(at_mouth, u), u)
    D = solve(hips_off, hips_rot, L, hands={"_R": (wrist, mix(ELBOW_STAND, ELBOW_UP, u))}, W={"Hand_R": hand})
    follow_hand(D, "_R")
    return hips_off, D

def frame(t):
    return blend((s_off, s_D), pose(t), span(t, 0.0, 0.10) * (1.0 - span(t, SECONDS - 0.10, SECONDS)))   # first and last frame ARE the stand

def checks():
    """Prints what is hard to judge on a render: her hand's gap to her face while it is up (measured in her head's
    rest axes against her rest surface), how bent that arm is, and her thighs against her skirt."""
    gap, bend, thigh = (1e9, 0.0, ""), (0.0, 0.0), (0.0, 0.0)
    for f in range(int(round(SECONDS * FPS)) + 1):
        t = f / FPS
        off, D = frame(t)
        pos = positions(head["Hips"] + off, D)
        if UP1 <= t <= DN0:
            for b in BODY:
                if b.endswith("_R") and b[:-2] not in ("Shoulder", "UpperArm", "LowerArm", "UpperLeg", "LowerLeg", "Foot", "Toe"):
                    for p in (pos[b], tip(pos, D, b)):
                        h = D["Head"].inverted() @ (p - pos["Head"]) + head["Head"]
                        face = front_at(h.z, h.x, half=0.012)
                        if face is not None: gap = min(gap, ((face - h.y) * 1000.0, t, b))
            fore = pos["Hand_R"] - pos["LowerArm_R"]
            bend = max(bend, (math.degrees(fore.angle(pos["LowerArm_R"] - pos["UpperArm_R"])), math.degrees(fore.angle(pos["MiddleProximal_R"] - pos["Hand_R"]))))
        for side, _ in SIDES:
            v = D["Hips"].inverted() @ D["UpperLeg" + side] @ (head["LowerLeg" + side] - head["UpperLeg" + side])
            thigh = max(thigh, (math.degrees(math.atan2(-v.y, -v.z)), t))
    print("LUNA-BL giggle: hand at her mouth %.2f to %.2f s, nearest %.0f mm in front of her face (%s at %.2f s); elbow bent up to %.0f deg, wrist %.0f deg; "
          "her thighs point at most %.1f deg forward of her hips (at %.2f s; past about 10 they show through her skirt)" % (
              UP1, DN0, gap[0], gap[2], gap[1], bend[0], bend[1], thigh[0], thigh[1]))

checks()
check_clip(frame, SECONDS)
write_tracks(out, "giggle", SECONDS, frame, loop=False)
