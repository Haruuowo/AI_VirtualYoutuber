# Blender, headless: her hand gestures, authored for her own skeleton and written as tracks JSON (the
# format LunaAnimSetup bakes from). Each one starts and ends in her everyday stand (luna_rig.stand at
# second 0, the first frame of main_idle), so it can cut in on that idle and hand back to it without a jump.
# A gesture is written here as where things should be (a rig frame); the loop at the bottom plays it
# through luna_rig.fluid, which is what makes it move like a person and not like a machine.
#   talk_*            small arm and hand movements for while she talks. "pose" animations in her avatar:
#                     her head stays tracked, so the head in these clips only matters for the preview.
#   idle_*            little things she does in a quiet moment of her main idle (a peace sign with a foot pop,
#                     fingertips tapping together, two little "yes!" fists). "pose" animations too.
#   absolute_cinema   the meme: both hands up beside her head, palms out, held. An "emote" (her whole body);
#                     the words are a sign on her avatar that shows while it plays (Unity: LunaPropSetup.cs).
#   luna_wave, luna_cheer   her own hello and "yay!" (28 Dec: the Mixamo and stock ones looked stiff and the
#                     VRoid greeting snapped in). "pose" animations: they start and end in her stand and
#                     her head stays tracked, so she keeps looking at whoever she greets.
#   luna_dance        a looping dance on the spot, two beats a second: paws at her chest, then arms up.
#   blender -b yumeka.blend --python make_gestures.py -- <name> <out.json>      (names: GESTURES below)
#   blender -b yumeka.blend --python make_gestures.py -- all <out folder>       (every one, <name>.json each)
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from luna_rig import *        # her skeleton, the axes, the solver, hand shapes, the writer

args = sys.argv[sys.argv.index("--") + 1:]
which, out = args[:2]
s_off, s_D, s_pos = stand_frame(0.0)
V = Vector

def pulse(t, at, half):       # a soft bell around `at`: 0 -> 1 -> 0, no corners
    x = (t - at) / half
    return math.cos(0.5 * math.pi * x) ** 2 if abs(x) < 1.0 else 0.0

RISE = 0.82                   # her hand goes up a little quicker than the times below say (and settles: luna_rig.fluid)
def raise_hand(t, L, hands, W, side, when, target, fingers_dir, palm_dir, shape, arc=(0.0, 0.0, 0.0), nudge=None, turn=None, k=0.0, elbow=None):
    """One hand leaves her side for `target` (a wrist position) and comes back: when = (leaves, there, stays
    until, back). It travels on an arc with a soft start and stop; her hand turns a little after her wrist
    moves and her fingers take their shape after that (they drag behind), and while it is up it never
    stops dead: it keeps drifting a few millimetres. nudge: an offset while it is up (the beats).
    turn: a rotation on top (a wag). k: makes the drift of two hands differ. elbow: which way it points."""
    when = (when[0], when[0] + RISE * (when[1] - when[0]), when[2], when[3])
    w = lift(t, *when)
    late = lambda dt: lift(t - dt, when[0], when[1], when[2] - dt * 0.5, when[3] - dt)      # leaves later, is back in time
    drift = V((0.004 * math.sin(2.1 * t + k), 0.003 * math.sin(1.7 * t + 1.0 + k), 0.005 * math.sin(2.6 * t + 2.0 + k))) * w
    wrist = mix(s_pos["Hand" + side], V(target), w) + V(arc) * math.sin(math.pi * w) + drift
    if nudge is not None: wrist = wrist + nudge * w
    face = s_D["Hand" + side].slerp(hand_facing(side, fingers_dir, palm_dir), late(0.06))
    W["Hand" + side] = (turn @ face) if turn is not None else face
    hands[side] = wrist if elbow is None else (wrist, mix(ELBOW_HINT[side], V(elbow), w))
    fingers(L, side, shape, late(0.14))
    return w

def body(t, L, lean=0.0, turn=0.0, tilt=0.0, lift=None):
    """Her chest on top of the stand: lean = forward (deg), turn = toward her left (deg), tilt = toward her left."""
    L["Spine"] = rot(X, 0.4 * lean) @ rot(Z, 0.3 * turn) @ L["Spine"]
    L["Chest"] = rot(X, 0.6 * lean) @ rot(Z, 0.7 * turn) @ rot(Y, -tilt) @ L["Chest"]
    L["Head"] = rot(Z, -0.5 * turn) @ rot(Y, 0.6 * tilt) @ L["Head"]            # her eyes stay on who she talks to
    for side, sg in SIDES:
        up = (lift or {}).get(side, 0.0)
        if up: L["Shoulder" + side] = rot(Y, -sg * up) @ L["Shoulder" + side]   # that shoulder rises a little

def finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.0, shift=0.0, feet=None):
    """dip: her hips sink this far (a little bounce). shift: her weight goes this far onto her LEFT leg
    (metres; her hips tip with it). feet: an ankle that leaves its spot ({"_R": position})."""
    hips_off = hips_off + V((shift, 0.0, -dip - 0.15 * abs(shift)))
    hips_rot = rot(Y, -140.0 * shift) @ hips_rot
    return rig(hips_off, hips_rot, L, feet, hands, W)         # as written; the loop at the bottom adds the follow-through

# Every gesture: she stands on the spot (the stand's sway held at its first frame, so it joins her main idle)
# but keeps BREATHING, her chest moves a moment before her arm does, and the arm takes about 0.8 s each way.
# The girly part (asked for on 27 Dec): her elbows stay tucked in at her ribs (TUCK), her hands work at chest
# height, not at her waist, her chest tilts toward the hand, her weight goes onto the other leg (shift) and
# every beat is a small bounce.
def TUCK(sg): return (sg * 0.19, 0.45, -1.0)          # an elbow pointing down, barely out, a little back

# ── "you know?": her right hand opens out beside her, palm up, one soft beat ──
def talk_open():
    seconds = 3.2
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        beat = pulse(t, 1.50, 0.42)
        w = raise_hand(t, L, hands, W, "_R", (0.18, 1.00, 1.95, 2.95), (-0.192, -0.135, 0.990), (-0.72, -0.66, 0.20), (0.22, -0.05, 1.0), "open",
                       arc=(-0.035, -0.03, 0.0), nudge=V((-0.010, -0.008, -0.013)) * beat, elbow=TUCK(-1.0))
        lead = swell(t, 0.06, 0.90, 1.85, 2.90)
        body(t, L, lean=1.2 * lead, turn=-3.0 * lead, tilt=-3.5 * lead, lift={"_R": 4.0 * w})
        L["UpperArm_L"] = rot(X, 2.5 * lead) @ L["UpperArm_L"]                  # her other arm drifts back a touch
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.006 * beat, shift=0.012 * lead)
    return seconds, frame

# ── "so, like...": both hands come up in front of her, palms up, two soft beats ──
def talk_both():
    seconds = 3.4
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        b1, b2 = pulse(t, 1.35, 0.36), pulse(t, 1.95, 0.36)
        wl = raise_hand(t, L, hands, W, "_L", (0.24, 1.06, 2.20, 3.16), (0.130, -0.155, 0.985), (0.30, -0.93, 0.18), (-0.50, 0.0, 0.87), "open",
                        arc=(0.03, -0.03, 0.0), nudge=V((0.008, -0.005, -0.012)) * b1 + V((0.012, -0.004, -0.009)) * b2, k=1.3, elbow=TUCK(1.0))
        wr = raise_hand(t, L, hands, W, "_R", (0.16, 0.98, 2.12, 3.08), (-0.136, -0.150, 0.998), (-0.34, -0.92, 0.20), (0.50, 0.0, 0.87), "open",
                        arc=(-0.03, -0.03, 0.0), nudge=V((-0.010, -0.005, -0.013)) * b1 + V((-0.011, -0.004, -0.008)) * b2, elbow=TUCK(-1.0))
        lead = swell(t, 0.06, 0.90, 2.05, 3.05)
        body(t, L, lean=2.2 * lead + 0.6 * (b1 + b2), tilt=3.0 * lead, lift={"_L": 3.5 * wl, "_R": 4.0 * wr})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.006 * (b1 + b2), shift=-0.008 * lead)
    return seconds, frame

# ── "actually!": her left index finger up beside her, two little wags ──
def talk_point():
    seconds = 3.3
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        wag = pulse(t, 1.35, 0.30) + pulse(t, 1.90, 0.30)
        w = raise_hand(t, L, hands, W, "_L", (0.18, 1.00, 2.15, 3.08), (0.170, -0.150, 1.060), (0.0, -0.22, 1.0), (-0.75, -0.66, 0.0), "point",
                       arc=(0.05, -0.04, 0.0), nudge=V((0.0, -0.018, -0.006)) * wag, turn=rot(X, 11.0 * wag), elbow=TUCK(1.0))
        lead = swell(t, 0.06, 0.90, 2.05, 3.00)
        body(t, L, lean=1.5 * lead, turn=2.5 * lead, tilt=4.0 * lead, lift={"_L": 4.5 * w})
        L["UpperArm_R"] = rot(X, 2.0 * lead) @ L["UpperArm_R"]
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.005 * wag, shift=-0.012 * lead)
    return seconds, frame

# ── "me?": her right hand on her upper chest, a small lean ──
def talk_chest():
    seconds = 3.3
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        press = pulse(t, 1.55, 0.45)
        w = raise_hand(t, L, hands, W, "_R", (0.18, 1.05, 2.10, 3.08), (-0.075, -0.150, 1.035), (0.86, -0.10, 0.50), (0.10, 0.99, -0.10), "relaxed",
                       arc=(-0.06, -0.07, 0.0), nudge=V((0.0, 0.006, 0.0)) * press)
        lead = swell(t, 0.06, 0.95, 2.00, 3.00)
        body(t, L, lean=1.8 * lead, turn=-1.5 * lead, tilt=-4.0 * lead, lift={"_R": 5.0 * w})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.005 * press, shift=0.010 * lead)
    return seconds, frame

# ── a peace sign beside her face, a little tilt ──
def talk_peace():
    seconds = 3.3
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        tilt = pulse(t, 1.35, 0.32) - 0.6 * pulse(t, 1.90, 0.32)
        w = raise_hand(t, L, hands, W, "_R", (0.16, 0.98, 2.15, 3.08), (-0.180, -0.160, 1.085), (-0.28, -0.12, 1.0), (0.10, -1.0, 0.0), "peace",
                       arc=(-0.06, -0.04, 0.0), nudge=V((-0.008, 0.0, 0.006)) * tilt, turn=rot(Y, 8.0 * tilt), elbow=TUCK(-1.0))
        lead = swell(t, 0.05, 0.88, 2.05, 3.00)
        body(t, L, lean=1.0 * lead, turn=-2.0 * lead, tilt=-5.0 * lead, lift={"_R": 5.0 * w})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.007 * pulse(t, 0.95, 0.4), shift=0.014 * lead)
    return seconds, frame

# ── "let's go!": both fists up in front of her shoulders, two small pumps ──
def talk_fist():
    seconds = 3.2
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        p1, p2 = pulse(t, 1.30, 0.28), pulse(t, 1.82, 0.28)
        pump = V((0.0, -0.005, -0.020))
        wl = raise_hand(t, L, hands, W, "_L", (0.22, 1.02, 2.05, 3.00), (0.135, -0.150, 1.020), (-0.18, -0.10, 1.0), (-0.95, 0.30, 0.0), "fist",
                        arc=(0.05, -0.05, 0.0), nudge=pump * (p1 + 0.8 * p2), k=1.3, elbow=TUCK(1.0))
        wr = raise_hand(t, L, hands, W, "_R", (0.16, 0.96, 1.99, 2.94), (-0.140, -0.145, 1.030), (0.18, -0.10, 1.0), (0.95, 0.30, 0.0), "fist",
                        arc=(-0.05, -0.05, 0.0), nudge=pump * (p1 + 0.8 * p2), elbow=TUCK(-1.0))
        lead = swell(t, 0.06, 0.90, 1.95, 2.90)
        body(t, L, lean=2.0 * lead + 1.2 * (p1 + p2), lift={"_L": 4.0 * wl, "_R": 4.0 * wr})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.008 * (p1 + 0.8 * p2))
    return seconds, frame


# ── quiet moments of her main idle: her hands do something small, then hang again ──

# a peace sign beside her face (her LEFT hand; the talking one is her right): her weight goes onto her left
# leg, her right foot pops up behind her, and she bounces twice while she holds it. The pop is her lower leg
# only: her knee stays beside the other one (a thigh swinging forward comes out through her skirt).
SHIN_R = s_pos["Foot_R"] - s_pos["LowerLeg_R"]            # knee -> ankle as she stands
def idle_peace():
    seconds = 3.6
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        b1, b2 = pulse(t, 1.28, 0.27), pulse(t, 1.80, 0.27)
        w = raise_hand(t, L, hands, W, "_L", (0.16, 0.96, 2.45, 3.40), (0.195, -0.160, 1.110), (0.30, -0.10, 1.0), (-0.12, -1.0, 0.0), "peace",
                       arc=(0.07, -0.05, 0.0), nudge=V((0.006, 0.0, 0.010)) * (b1 + b2), turn=rot(Y, -7.0 * (b1 - b2)),
                       elbow=TUCK(1.0))
        lead = swell(t, 0.05, 0.86, 2.35, 3.30)
        pop = swell(t, 0.30, 0.98, 2.30, 3.18)                                 # her right foot, up behind her
        kick = 56.0 * pop + 5.0 * (b1 + b2)
        knee = s_pos["LowerLeg_R"] + V((0.034, 0.004, -0.004)) * pop           # going with her hips, toward her other knee
        feet = {"_R": knee + rot(X, kick) @ SHIN_R}
        W["Foot_R"] = rot(X, kick + 16.0 * pop) @ foot_turn("_R")              # toes pointed
        body(t, L, lean=1.0 * lead, turn=2.5 * lead, tilt=5.0 * lead, lift={"_L": 5.0 * w})
        L["UpperArm_R"] = rot(X, 4.0 * lead) @ L["UpperArm_R"]                  # her other arm drifts back a touch
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.006 * (b1 + b2), shift=0.028 * pop, feet=feet)
    return seconds, frame

# her index fingertips tapping together in front of her chest, three taps, a small rock from side to side
TIP = {side: B["IndexDistal" + side].tail_local - head["Hand" + side] for side, _ in SIDES}     # wrist -> index fingertip at rest
def idle_tap():
    seconds = 4.0
    front = front_at(0.99, 0.0, 0.05)
    tip_y = (front if front is not None else -0.10) - 0.075          # that far in front of her chest
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        taps = pulse(t, 1.32, 0.23) + pulse(t, 1.82, 0.23) + pulse(t, 2.32, 0.23)
        gap = 0.040 - 0.034 * min(1.0, taps)                         # between her fingertips: apart, touching, apart
        rock = math.sin(2.6 * (t - 1.0)) * swell(t, 0.7, 1.3, 2.5, 3.3)
        ws = {}
        for side, sg in SIDES:
            fdir, pdir = V((-sg, -0.12, 0.10)), V((0.0, 0.50, -0.87))          # fingers toward her other hand, palm to her and down
            wrist = V((sg * gap / 2, tip_y, 0.985 + 0.004 * sg * rock)) - hand_facing(side, fdir, pdir) @ TIP[side]
            ws[side] = raise_hand(t, L, hands, W, side, (0.20 + 0.03 * sg, 1.02 + 0.03 * sg, 2.80, 3.78), wrist, fdir, pdir, "point",
                                  arc=(sg * 0.04, -0.05, 0.0), k=0.65 + 0.65 * sg)
        lead = swell(t, 0.06, 0.92, 2.70, 3.65)
        body(t, L, lean=2.4 * lead, tilt=2.6 * rock, lift={"_L": 5.0 * ws["_L"], "_R": 5.0 * ws["_R"]})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.003 * min(1.0, taps), shift=0.009 * rock)   # a shy sway
    return seconds, frame

# "yes!" the cute way: both little fists up in front of her chest, elbows tucked in, two quick bounces
def idle_yes():
    seconds = 3.2
    front = front_at(1.04, 0.08, 0.04)
    wrist_y = (front if front is not None else -0.10) - 0.085     # her wrists that far in front of her chest
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        bounce = pulse(t, 1.22, 0.24) + 0.8 * pulse(t, 1.70, 0.24)
        ws = {}
        for side, sg in SIDES:
            ws[side] = raise_hand(t, L, hands, W, side, (0.16 + 0.03 * sg, 0.92 + 0.03 * sg, 2.15, 3.05), (sg * 0.088, wrist_y, 1.035),
                                  (-sg * 0.12, -0.10, 1.0), (-sg * 0.90, 0.40, 0.0), "fist", arc=(sg * 0.05, -0.05, 0.0),
                                  nudge=V((0.0, -0.004, -0.016)) * bounce, k=0.65 + 0.65 * sg, elbow=TUCK(sg))
        lead = swell(t, 0.05, 0.85, 2.05, 2.95)
        body(t, L, lean=2.0 * lead + 1.0 * bounce, lift={"_L": 6.0 * ws["_L"], "_R": 6.0 * ws["_R"]})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.010 * bounce)
    return seconds, frame


# ── "absolute cinema": both hands up beside her head, palms out, fingers spread, and she holds it ──
WIDE = ((1, 0, 1, 3), (-12, -4), 13)       # a hand spread wide: fingers straight and fanned, thumb out
def absolute_cinema():
    seconds = 4.4
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        hold = swell(t, 0.05, 0.85, 3.45, 4.20)
        settle_in = pulse(t, 0.98, 0.30)                       # her hands arrive a touch high and sink into place
        raise_hand(t, L, hands, W, "_L", (0.14, 0.92, 3.50, 4.25), (0.268, -0.040, 1.200), (0.10, -0.06, 1.0), (0.0, -1.0, 0.06), WIDE,
                   arc=(0.07, -0.07, 0.0), nudge=V((0.0, 0.0, 0.012)) * settle_in, k=1.3, elbow=(1.0, 0.30, -0.45))
        raise_hand(t, L, hands, W, "_R", (0.10, 0.88, 3.46, 4.21), (-0.262, -0.036, 1.208), (-0.10, -0.06, 1.0), (0.0, -1.0, 0.06), WIDE,
                   arc=(-0.07, -0.07, 0.0), nudge=V((0.0, 0.0, 0.012)) * settle_in, elbow=(-1.0, 0.30, -0.45))
        body(t, L, lean=-2.2 * hold, lift={"_L": 5.0 * hold, "_R": 5.0 * hold})          # sat back a little, sure of herself
        L["Neck"] = rot(X, 1.5 * hold) @ L["Neck"]
        L["Head"] = rot(X, 3.0 * hold) @ L["Head"]             # chin level, looking straight at you
        return finish(t, seconds, hips_off, hips_rot, L, hands, W)
    return seconds, frame


# ── her own hello, "yay!" and dance ──

# "hiii!": her right hand up beside her head, palm out, a quick little wave from her elbow; she leans in as it
# arrives, tilts toward her hand and bounces with it. Her other arm hangs and swings along.
def luna_wave():
    seconds = 3.7
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        going = swell(t, 0.78, 1.08, 2.50, 2.82)                               # while she waves
        wag = math.sin(2.0 * math.pi * 2.1 * (t - 0.80)) * going               # + = toward her left
        w = raise_hand(t, L, hands, W, "_R", (0.14, 0.90, 2.72, 3.52), (-0.208, -0.112, 1.150), (-0.14, -0.06, 1.0), (0.0, -1.0, 0.06), "open",
                       arc=(-0.07, -0.06, 0.0), nudge=V((0.030, 0.0, 0.004)) * wag, turn=rot(Y, 18.0 * wag), elbow=(-0.55, 0.30, -1.0))
        lead = swell(t, 0.05, 0.85, 2.62, 3.45)
        hello = pulse(t, 0.95, 0.50)                                           # the little lean in
        body(t, L, lean=1.2 * lead + 2.6 * hello, turn=-3.0 * lead, tilt=-7.0 * lead - 1.5 * wag, lift={"_R": 7.0 * w})
        L["UpperArm_L"] = rot(X, 4.0 * lead) @ L["UpperArm_L"]                  # her other arm drifts back a touch
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.008 * hello + 0.004 * abs(wag), shift=0.020 * lead)
    return seconds, frame

# her heel lifted: the joint of her toes stays where it stands and her toes stay flat on the floor
BALL = {side: head["Toe" + side] - head["Foot" + side] for side, _ in SIDES}       # ankle -> the joint of her toes, at rest
def tiptoe(side, up):
    """(where her ankle is, how her foot is turned) with her heel lifted by `up` degrees."""
    turn = foot_turn(side)
    foot = turn @ rot(X, up)
    return foot_rest(side) + turn @ BALL[side] - foot @ BALL[side], foot

# "yay!": a little dip first, then both arms fly up in a V and she bounces three times on her toes, each
# bounce smaller than the one before
def luna_cheer():
    seconds = 3.5
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        crouch = pulse(t, 0.42, 0.34)
        hop = min(1.0, pulse(t, 0.98, 0.30) + 0.75 * pulse(t, 1.52, 0.28) + 0.5 * pulse(t, 2.02, 0.26))
        ws = {}
        for side, sg in SIDES:
            ws[side] = raise_hand(t, L, hands, W, side, (0.28 + 0.03 * sg, 1.02 + 0.03 * sg, 2.30, 3.25), (sg * 0.262, -0.035, 1.300),
                                  (sg * 0.30, -0.05, 1.0), (0.0, -1.0, 0.10), "open", arc=(sg * 0.06, -0.09, 0.0),
                                  nudge=V((sg * 0.006, 0.0, 0.016)) * hop, turn=rot(Y, sg * 6.0 * hop), k=0.65 + 0.65 * sg,
                                  elbow=(sg * 1.0, 0.30, -0.35))
        lead = swell(t, 0.25, 0.95, 2.20, 3.15)
        body(t, L, lean=3.0 * crouch - 2.5 * lead, lift={"_L": 9.0 * ws["_L"], "_R": 9.0 * ws["_R"]})
        feet = {}
        for side, _ in SIDES:
            feet[side], W["Foot" + side] = tiptoe(side, 20.0 * hop)
            W["Toe" + side] = foot_turn(side)
        return finish(t, seconds, hips_off + V((0.0, -0.012 * hop, 0.0)), hips_rot, L, hands, W, dip=0.020 * crouch - 0.026 * hop, feet=feet)
    return seconds, frame

# a dance on the spot that loops: her hips go left and right once a second and she sinks into each side.
# First half: little paws in front of her chest, one up while the other is down. Second half: both arms up,
# swaying over her head. Her feet stay where they are (her skirt and VRChat's floor like that best).
def luna_dance():
    seconds = 8.0
    def frame(t):
        t = t % seconds
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        ph = 2.0 * math.pi * t                                # one sway left and right a second
        sway = settle(ph, 1.2)                                # +1 = her weight on her left leg
        sink = 0.5 - 0.5 * math.cos(2.0 * ph)                 # down as her weight arrives on a side
        up = smoother((t - 3.3) / 0.9) * (1.0 - smoother((t - 7.1) / 0.9))
        for side, sg in SIDES:
            bob = math.sin(ph + (0.0 if sg > 0 else math.pi))
            paw = V((sg * 0.100 - 0.018 * sway, -0.168, 1.015 + 0.022 * bob))
            high = V((sg * 0.225 + 0.050 * sway, -0.050, 1.265 + 0.010 * sink))
            wrist = mix(paw, high, up) + V((sg * 0.05, -0.04, 0.0)) * math.sin(math.pi * up)
            drooping = hand_facing(side, (-sg * 0.05, -0.85, -0.50), (0.0, 0.50, -0.85))        # a paw: her hand hangs from her wrist
            waving = hand_facing(side, (sg * 0.12 + 0.20 * sway, -0.05, 1.0), (0.0, -1.0, 0.08))
            W["Hand" + side] = drooping.slerp(waving, up)
            hands[side] = (wrist, mix(V(TUCK(sg)), V((sg * 1.0, 0.30, -0.40)), up))
            fingers(L, side, "soft", 1.0)
            fingers(L, side, "open", up)
        body(t, L, lean=1.5 + 1.0 * sink - 2.0 * up, turn=3.0 * sway * (1.0 - up), tilt=-5.5 * sway, lift={"_L": 3.0 + 5.0 * up, "_R": 3.0 + 5.0 * up})
        L["Head"] = rot(Y, 7.0 * settle(ph - 0.5, 1.2)) @ L["Head"]            # her head tips with the beat, a moment late
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.014 * sink, shift=0.030 * sway)
    return seconds, frame


def clearance(frame, seconds, step=2):
    """How near her hands come to her front (rest-pose surface): the smallest gap in mm, and when. LUNA_CLEAR=1."""
    worst = (1e9, "", 0.0)
    for f in range(0, int(round(seconds * FPS)) + 1, step):
        off, D = frame(f / FPS)
        pos = positions(head["Hips"] + off, D)
        for side, _ in SIDES:
            for joint in ("Hand", "MiddleProximal", "MiddleDistal", "IndexDistal", "LittleProximal"):
                p = pos[joint + side]
                if p.z < 0.84 or abs(p.x) > 0.13: continue          # hanging beside her, or out past her sides
                surface = front_at(p.z, p.x, 0.025)
                if surface is not None and (surface - p.y) * 1000.0 < worst[0]:
                    worst = ((surface - p.y) * 1000.0, joint + side, f / FPS)
    print("LUNA-BL clearance: nearest her front %.0f mm (%s at %.2f s); negative = inside her" % worst)

GESTURES = {"talk_open": talk_open, "talk_both": talk_both, "talk_point": talk_point,
            "talk_chest": talk_chest, "talk_peace": talk_peace, "talk_fist": talk_fist, "absolute_cinema": absolute_cinema,
            "idle_peace": idle_peace, "idle_tap": idle_tap, "idle_yes": idle_yes,
            "luna_wave": luna_wave, "luna_cheer": luna_cheer, "luna_dance": luna_dance}
LOOPS = ("luna_dance",)                    # these go round and round: no stand at the start or the end
LIFTS = {"idle_peace": ("_L",), "luna_cheer": ()}     # a clip where a foot leaves the floor: only the others are checked for sliding
TAIL = 0.35                                # seconds after a gesture for her arm to settle at her side
TUNE = {"idle_tap": {"wrist": (3.4, 0.70, True)}}      # {name: {channel: values}}: her fingertips have to meet, so no bounce there
def with_follow_through(name):
    """The gesture as written, with follow-through (luna_rig.fluid), starting and ending exactly in her stand."""
    written, rig_at = GESTURES[name]()
    seconds, moved = fluid(rig_at, written, tail=TAIL, tune=TUNE.get(name))
    env = lambda t: smoother(t / 0.2) * (1.0 - smoother((t - (seconds - 0.4)) / 0.4))
    return seconds, lambda t: blend((s_off, s_D), moved(t), env(t))
for name in (GESTURES if which == "all" else [which]):
    print("LUNA-BL", name)
    if name in LOOPS:
        written, rig_at = GESTURES[name]()
        seconds, frame = fluid(rig_at, written, loop=True, tune=TUNE.get(name))
    else:
        seconds, frame = with_follow_through(name)
    check_clip(frame, seconds, loop=name in LOOPS, planted=LIFTS.get(name, ("_L", "_R")))
    if name == "idle_tap":
        tips = []
        for f in range(int(round(seconds * FPS)) + 1):
            off, D = frame(f / FPS)
            pos = positions(head["Hips"] + off, D)
            tips.append(((pos["IndexDistal_L"] + D["IndexDistal_L"] @ (B["IndexDistal_L"].tail_local - head["IndexDistal_L"]))
                         - (pos["IndexDistal_R"] + D["IndexDistal_R"] @ (B["IndexDistal_R"].tail_local - head["IndexDistal_R"]))).x * 1000.0)
        print("LUNA-BL her index fingertips: nearest %.0f mm apart (under 0 = crossed)" % min(tips[30:-30]))
    if os.environ.get("LUNA_CLEAR"): clearance(frame, seconds)
    write_tracks(os.path.join(out, name + ".json") if which == "all" else out, name, seconds, frame, loop=name in LOOPS,
                 source="Blender, authored for her skeleton (make_gestures.py)")
