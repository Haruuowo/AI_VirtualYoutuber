# Blender, headless: her hand gestures, authored for her own skeleton and written as tracks JSON (the
# format LunaAnimSetup bakes from). Each one starts and ends in her everyday stand (luna_rig.stand at
# second 0, the first frame of main_idle), so it can cut in on that idle and hand back to it without a jump.
#   talk_*            small arm and hand movements for while she talks. "pose" animations in her avatar:
#                     her head stays tracked, so the head in these clips only matters for the preview.
#   idle_*            little things her hands do in a quiet moment of her main idle (a peace sign, fingertips
#                     tapping together, a small "yes!" fist). "pose" animations too.
#   absolute_cinema   the meme: both hands up beside her head, palms out, held. An "emote" (her whole body);
#                     the words are a sign on her avatar that shows while it plays (Unity: LunaPropSetup.cs).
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

def raise_hand(t, L, hands, W, side, when, target, fingers_dir, palm_dir, shape, arc=(0.0, 0.0, 0.0), nudge=None, turn=None, k=0.0, elbow=None):
    """One hand leaves her side for `target` (a wrist position) and comes back: when = (leaves, there, stays
    until, back). It travels on an arc with a soft start and stop; her hand turns a little after her wrist
    moves and her fingers take their shape after that (they drag behind), and while it is up it never
    stops dead: it keeps drifting a few millimetres. nudge: an offset while it is up (the beats).
    turn: a rotation on top (a wag). k: makes the drift of two hands differ. elbow: which way it points."""
    w = swell(t, *when)
    late = lambda dt: swell(t - dt, when[0], when[1], when[2] - dt * 0.5, when[3] - dt)     # leaves later, is back in time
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

def finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.0):
    hips_off = hips_off + V((0.0, 0.0, -dip))
    act = (hips_off, solve(hips_off, hips_rot, L, hands=hands, W=W))
    return blend((s_off, s_D), act, smoother(t / 0.2) * (1.0 - smoother((t - (seconds - 0.4)) / 0.4)))

# Every gesture: she stands on the spot (the stand's sway held at its first frame, so it joins her main idle)
# but keeps BREATHING, her chest moves a moment before her arm does, and the arm takes about 0.8 s each way.

# ── "you know?": her right hand opens out beside her, palm up, one soft beat ──
def talk_open():
    seconds = 3.2
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        beat = pulse(t, 1.50, 0.42)
        w = raise_hand(t, L, hands, W, "_R", (0.18, 1.00, 1.95, 2.95), (-0.205, -0.125, 0.935), (-0.45, -0.88, 0.12), (0.30, -0.05, 1.0), "open",
                       arc=(-0.035, -0.03, 0.0), nudge=V((-0.010, -0.008, -0.013)) * beat)
        lead = swell(t, 0.06, 0.90, 1.85, 2.90)
        body(t, L, lean=1.2 * lead, turn=-3.0 * lead, tilt=-1.5 * lead, lift={"_R": 3.0 * w})
        L["UpperArm_L"] = rot(X, 2.5 * lead) @ L["UpperArm_L"]                  # her other arm drifts back a touch
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.003 * beat)
    return seconds, frame

# ── "so, like...": both hands come up in front of her, palms up, two soft beats ──
def talk_both():
    seconds = 3.4
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        b1, b2 = pulse(t, 1.35, 0.36), pulse(t, 1.95, 0.36)
        wl = raise_hand(t, L, hands, W, "_L", (0.24, 1.06, 2.20, 3.16), (0.150, -0.150, 0.925), (0.30, -0.93, 0.18), (-0.50, 0.0, 0.87), "open",
                        arc=(0.03, -0.03, 0.0), nudge=V((0.008, -0.005, -0.012)) * b1 + V((0.012, -0.004, -0.009)) * b2, k=1.3)
        wr = raise_hand(t, L, hands, W, "_R", (0.16, 0.98, 2.12, 3.08), (-0.158, -0.145, 0.940), (-0.34, -0.92, 0.20), (0.50, 0.0, 0.87), "open",
                        arc=(-0.03, -0.03, 0.0), nudge=V((-0.010, -0.005, -0.013)) * b1 + V((-0.011, -0.004, -0.008)) * b2)
        lead = swell(t, 0.06, 0.90, 2.05, 3.05)
        body(t, L, lean=2.2 * lead + 0.6 * (b1 + b2), tilt=1.2 * lead, lift={"_L": 2.5 * wl, "_R": 3.0 * wr})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.003 * (b1 + b2))
    return seconds, frame

# ── "actually!": her left index finger up beside her, two little wags ──
def talk_point():
    seconds = 3.3
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        wag = pulse(t, 1.35, 0.30) + pulse(t, 1.90, 0.30)
        w = raise_hand(t, L, hands, W, "_L", (0.18, 1.00, 2.15, 3.08), (0.170, -0.150, 1.060), (0.0, -0.22, 1.0), (-0.75, -0.66, 0.0), "point",
                       arc=(0.05, -0.04, 0.0), nudge=V((0.0, -0.018, -0.006)) * wag, turn=rot(X, 11.0 * wag))
        lead = swell(t, 0.06, 0.90, 2.05, 3.00)
        body(t, L, lean=1.5 * lead, turn=2.5 * lead, tilt=2.0 * lead, lift={"_L": 3.5 * w})
        L["UpperArm_R"] = rot(X, 2.0 * lead) @ L["UpperArm_R"]
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.002 * wag)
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
        body(t, L, lean=1.8 * lead, turn=-1.5 * lead, tilt=-2.5 * lead, lift={"_R": 4.0 * w})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.003 * press)
    return seconds, frame

# ── a peace sign beside her face, a little tilt ──
def talk_peace():
    seconds = 3.3
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        tilt = pulse(t, 1.35, 0.32) - 0.6 * pulse(t, 1.90, 0.32)
        w = raise_hand(t, L, hands, W, "_R", (0.16, 0.98, 2.15, 3.08), (-0.180, -0.160, 1.085), (-0.28, -0.12, 1.0), (0.10, -1.0, 0.0), "peace",
                       arc=(-0.06, -0.04, 0.0), nudge=V((-0.008, 0.0, 0.006)) * tilt, turn=rot(Y, 8.0 * tilt))
        lead = swell(t, 0.05, 0.88, 2.05, 3.00)
        body(t, L, lean=1.0 * lead, turn=-2.0 * lead, tilt=-3.0 * lead, lift={"_R": 4.0 * w})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.004 * pulse(t, 0.95, 0.4))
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
                        arc=(0.05, -0.05, 0.0), nudge=pump * (p1 + 0.8 * p2), k=1.3)
        wr = raise_hand(t, L, hands, W, "_R", (0.16, 0.96, 1.99, 2.94), (-0.140, -0.145, 1.030), (0.18, -0.10, 1.0), (0.95, 0.30, 0.0), "fist",
                        arc=(-0.05, -0.05, 0.0), nudge=pump * (p1 + 0.8 * p2))
        lead = swell(t, 0.06, 0.90, 1.95, 2.90)
        body(t, L, lean=2.0 * lead + 1.2 * (p1 + p2), lift={"_L": 4.0 * wl, "_R": 4.0 * wr})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.008 * (p1 + 0.8 * p2))
    return seconds, frame


# ── quiet moments of her main idle: her hands do something small, then hang again ──

# a peace sign beside her face (her LEFT hand; the talking one is her right), two little bounces
def idle_peace():
    seconds = 3.6
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        b1, b2 = pulse(t, 1.28, 0.27), pulse(t, 1.80, 0.27)
        w = raise_hand(t, L, hands, W, "_L", (0.16, 0.96, 2.45, 3.40), (0.200, -0.155, 1.105), (0.30, -0.10, 1.0), (-0.12, -1.0, 0.0), "peace",
                       arc=(0.07, -0.05, 0.0), nudge=V((0.006, 0.0, 0.010)) * (b1 + b2), turn=rot(Y, -7.0 * (b1 - b2)))
        lead = swell(t, 0.05, 0.86, 2.35, 3.30)
        body(t, L, lean=1.0 * lead, turn=2.5 * lead, tilt=3.5 * lead, lift={"_L": 4.5 * w})
        L["UpperArm_R"] = rot(X, 3.0 * lead) @ L["UpperArm_R"]                  # her other arm drifts back a touch
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.008 * (b1 + b2))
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
        body(t, L, lean=2.4 * lead, tilt=1.6 * rock, lift={"_L": 4.0 * ws["_L"], "_R": 4.0 * ws["_R"]})
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.002 * min(1.0, taps))
    return seconds, frame

# "yes!": her right fist comes up beside her shoulder and pulls down once, her knees dip with it
def idle_yes():
    seconds = 3.0
    def frame(t):
        hips_off, hips_rot, L = stand(0.0, breath_t=t)
        hands, W = {}, {}
        pull = pulse(t, 1.30, 0.30)
        w = raise_hand(t, L, hands, W, "_R", (0.14, 0.90, 1.95, 2.85), (-0.165, -0.140, 1.080), (0.10, -0.12, 1.0), (0.97, 0.25, 0.0), "fist",
                       arc=(-0.06, -0.05, 0.0), nudge=V((0.0, 0.004, -0.045)) * pull)
        lead = swell(t, 0.05, 0.82, 1.85, 2.75)
        body(t, L, lean=1.5 * lead + 2.0 * pull, turn=-2.0 * lead, tilt=-2.0 * lead, lift={"_R": 5.0 * w})
        L["UpperArm_L"] = rot(X, 3.0 * lead) @ L["UpperArm_L"]
        return finish(t, seconds, hips_off, hips_rot, L, hands, W, dip=0.013 * pull)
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
            "idle_peace": idle_peace, "idle_tap": idle_tap, "idle_yes": idle_yes}
for name in (GESTURES if which == "all" else [which]):
    seconds, frame = GESTURES[name]()
    print("LUNA-BL", name)
    check_clip(frame, seconds)
    if os.environ.get("LUNA_CLEAR"): clearance(frame, seconds)
    write_tracks(os.path.join(out, name + ".json") if which == "all" else out, name, seconds, frame, loop=False,
                 source="Blender, authored for her skeleton (make_gestures.py)")
