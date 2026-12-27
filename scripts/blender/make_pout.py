# Luna's "pout" emote, a one-shot that starts and ends in her everyday stand: a cute sulk, "hmph!".
#   blender -b yumeka.blend --python make_pout.py -- <out.json>
#
# What she does (seconds):
#   0.00  a sharp little breath in, her weight goes onto her left leg, her right heel kicks up behind her
#   0.37  the foot stamps back on the same spot; she drops a little through her knees, her hands clench into
#         fists pushed straight down beside her skirt, shoulders up, and she leans in at whoever teased her
#   0.62  "hmph!": her head (then a little of her chest) turns away to her left, chin up
#   0.95  she holds the sulk; at 1.45 one more small huff (shoulders, a tiny bounce, nose a bit higher)
#   2.10  she lets it go: head back first, shoulders down with a breath out, fists open, arms hang again
#   3.20  her everyday stand
# Her left foot never moves; her right foot is off the floor only between STAMP_UP and STAMP_DOWN.
#
# Two things about her body shape this clip is built around:
#   - Her skirt hangs from her hips and its pleats are 6 to 12 mm in front of her thighs, so a thigh that
#     swings forward comes through it. Every drop here is small and her hips tuck under by as much as her
#     thighs swing (TUCK_PER_M), and the stamping foot goes up BEHIND her, so her thighs stay where the
#     stand has them. The last line this script prints says how far they swing past the stand.
#   - Her wings sit right behind her upper arms and turn with her chest, so her arms are angles on top
#     of her chest and never further back than the stand holds them.
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from luna_rig import *

out = sys.argv[sys.argv.index("--") + 1]
NAME, SECONDS = "pout", 3.2
s_off, s_D, s_pos = stand_frame(0.0)                      # every emote starts and ends exactly here

STAMP_UP, STAMP_TOP, STAMP_DOWN = 0.12, 0.27, 0.37        # her right foot leaves the floor, is highest, lands
STAMP_HEIGHT, STAMP_BACK = 0.030, 0.080                   # how far up, and back, her ankle goes
TURN, LET_GO = 0.62, 2.10                                 # the head turn starts; she starts to relax
TUCK_PER_M = 600.0                                        # degrees her hips tuck under per metre they drop
HIP_X = head["UpperLeg_L"].x                              # her hip joints are this far from her middle

def stamp(t):
    """How high her right foot is, 0..1: eased up, then falling faster and faster so it lands with a thud."""
    if t <= STAMP_UP or t >= STAMP_DOWN: return 0.0
    if t < STAMP_TOP: return ease((t - STAMP_UP) / (STAMP_TOP - STAMP_UP))
    x = (t - STAMP_TOP) / (STAMP_DOWN - STAMP_TOP)
    return 1.0 - x * x

def snap(t, t0, t1, over=0.10, back=0.24):
    """0 -> 1 between t0 and t1, a little too far as it arrives, settled by t1 + back."""
    return span(t, t0, t1) + over * bump(t, t1 - 0.45 * (t1 - t0), t1 + 0.02, t1 + 0.02, t1 + back)

def frame(t):
    hips_off, hips_rot, L = stand(0.0)                    # the stand's local rotations; the emote is added on top
    # ── the beats, each 0..1 ──
    breath_in = bump(t, 0.0, 0.18, 0.22, 0.40)            # the breath before the stamp
    lift = stamp(t)
    onto_left = bump(t, 0.02, 0.18, 0.28, 0.48)           # her weight on her left leg while the right foot is up
    hip_up = bump(t, 0.06, 0.24, 0.28, 0.44)              # her right hip rides up with the lifted foot
    drop = bump(t, 0.27, 0.44, 0.44, 0.74)                # the landing goes through her knees
    lean = bump(t, 0.26, 0.48, 0.60, 0.92)                # leaning in at them...
    nod = bump(t, 0.30, 0.52, 0.60, 0.86)                 # ...chin down, a few frames after her chest
    away = snap(t, TURN, 0.90) * (1.0 - span(t, LET_GO, 2.74))                    # her head turned away, chin up
    away_c = snap(t, TURN + 0.05, 1.00, 0.08, 0.26) * (1.0 - span(t, LET_GO + 0.07, 2.82))   # her chest, late
    sulk = span(t, 0.16, 0.42) * (1.0 - span(t, LET_GO + 0.12, 2.88))             # arms stiff at her sides
    clench = span(t, 0.12, 0.40) * (1.0 - span(t, LET_GO + 0.14, 2.80))
    push = bump(t, 0.30, 0.42, 0.46, 0.68)                # the arms lock straight as the foot lands
    shrug = ((span(t, 0.10, 0.42) + 0.25 * bump(t, 0.30, 0.44, 0.46, 0.68)) * (1.0 - span(t, LET_GO + 0.02, 2.62))
             - 0.06 * bump(t, 2.50, 2.72, 2.76, 3.06))    # shoulders up; they sink a touch low as she lets go
    huff = bump(t, 1.38, 1.50, 1.54, 1.82)                # one more small "hmph" inside the hold
    huff_dip = bump(t, 1.40, 1.51, 1.51, 1.70)
    sigh = bump(t, 2.28, 2.60, 2.64, 3.06)                # the breath out as she relaxes

    down = 0.008 * drop + 0.004 * huff_dip + 0.003 * sigh                # metres her hips drop below the stand
    tuck = TUCK_PER_M * down                                             # ...and tuck under, rounding her back
    roll = 4.0 * hip_up                                                  # turning about her LEFT hip joint: that leg keeps its length
    hips_off = hips_off + Vector((0.012 * onto_left - 0.003 * away_c, 0.004 * lean,
                                  HIP_X * math.sin(math.radians(roll)) - down))
    hips_rot = rot(Y, roll) @ hips_rot @ rot(X, -tuck)
    L["Spine"] = rot(Z, 4.0 * away_c) @ L["Spine"] @ rot(X, 3.5 * lean + 0.6 * tuck - 1.5 * away_c)
    L["Chest"] = rot(Z, 6.0 * away_c) @ L["Chest"] @ rot(X, -2.5 * breath_in + 4.5 * lean + 0.4 * tuck - 4.0 * away_c - 2.5 * huff + 1.5 * sigh)
    L["Neck"] = rot(Z, 11.0 * away - 1.5 * nod) @ L["Neck"] @ rot(X, 3.0 * nod - 3.0 * away - 0.8 * huff)
    L["Head"] = (rot(Z, 15.0 * away - 4.0 * nod + 2.5 * huff) @ L["Head"]
                 @ rot(X, 6.0 * nod - 9.0 * away - 3.0 * huff) @ rot(Y, 3.0 * away))
    for side, sg in SIDES:
        up = 14.0 if side == "_R" else 12.0               # the shoulder she turns away from a little higher
        stand_shoulder = L["Shoulder" + side]
        L["Shoulder" + side] = rot(Z, -sg * 2.0 * sulk) @ rot(Y, -sg * (up * shrug + 5.0 * huff)) @ stand_shoulder
        # Her arms: as the stand hangs them, a few degrees further out and forward, all but straight. Angles on
        # top of her chest, so they turn with it (and with her wings). A raised shoulder would swing the whole
        # arm out with it; the arm takes only a quarter of that.
        carried = ID.slerp(L["Shoulder" + side].inverted() @ stand_shoulder, 0.75)
        out_deg = (5.5 if side == "_L" else 4.5) * sulk
        L["UpperArm" + side] = carried @ rot(X, -1.3 * sulk) @ L["UpperArm" + side] @ rot(Y, -sg * out_deg)
        L["LowerArm" + side] = L["LowerArm" + side].slerp(ID, min(1.0, 0.78 * sulk + 0.20 * push + 0.07 * huff * sulk))   # elbows all but straight, locked as the foot lands
        L["Hand" + side] = L["Hand" + side] @ rot(Y, -sg * 20.0 * sulk)       # wrists cocked back: fists flare out
        fingers(L, side, "fist", clench)

    feet = {"_R": foot_rest("_R") + Z * (STAMP_HEIGHT * lift) + Y * (STAMP_BACK * ease(lift))}
    W = {"Foot_R": rot(X, 12.0 * bump(t, STAMP_UP, 0.24, 0.27, STAMP_DOWN - 0.01)) @ foot_turn("_R")}   # heel first off the floor, toes hanging
    act = (hips_off, solve(hips_off, hips_rot, L, feet=feet, W=W))
    w = span(t, 0.0, 0.10) * (1.0 - span(t, SECONDS - 0.14, SECONDS))
    return blend((s_off, s_D), act, w) if w > 0.0 else (s_off, s_D)                # first and last frame ARE the stand

check_clip(frame, SECONDS, planted=("_L",))

# What check_clip does not look at: her right foot outside the stamp, how far her head turns, how far her
# thighs swing forward under her skirt, how far back her elbows go toward her wings, where her fists are.
def thigh_swing(D, side):                                 # degrees her thigh points forward of her hips' own "down"
    v = D["Hips"].inverted() @ D["UpperLeg" + side] @ (head["LowerLeg" + side] - head["UpperLeg" + side])
    return math.degrees(math.atan2(-v.y, -v.z))
def elbow_back(D, pos, side):                             # metres her elbow is behind her shoulder joint, in her chest's axes
    return (D["Chest"].inverted() @ (pos["LowerArm" + side] - pos["UpperArm" + side])).y
_wing = bpy.data.objects.get("Yumeka_Wing")
WING = [_wing.matrix_world @ v.co for v in _wing.data.vertices] if _wing else []
def wing_gap(D, pos):                                     # metres from the middle of an arm to the nearest point of a wing (they turn with her chest)
    inv, best = D["Chest"].inverted(), 9.0
    for side, _ in SIDES:
        j = [head["Chest"] + inv @ (pos[b + side] - pos["Chest"]) for b in ("UpperArm", "LowerArm", "Hand")]
        for a, b in ((j[0], j[1]), (j[1], j[2])):
            ab = b - a
            for v in WING:
                k = min(1.0, max(0.0, (v - a).dot(ab) / ab.length_squared))
                best = min(best, (v - a - ab * k).length)
    return best
worst = {"slip": 0.0, "turn": (0.0, 0.0), "thigh_L": (-99.0, 0.0), "thigh_R": (-99.0, 0.0), "elbow": (-99.0, 0.0), "wing": (1e9, 0.0)}
for f in range(int(round(SECONDS * FPS)) + 1):
    t = f / FPS
    off, D = frame(t)
    pos = positions(head["Hips"] + off, D)
    if not STAMP_UP < t < STAMP_DOWN:
        worst["slip"] = max(worst["slip"], (pos["Foot_R"] - foot_rest("_R")).length * 1000.0)
    a, b = D["Head"] @ -Y, D["Hips"] @ -Y
    worst["turn"] = max(worst["turn"], (abs(math.degrees(math.atan2(a.x, -a.y) - math.atan2(b.x, -b.y))), t))
    for side, _ in SIDES:
        worst["thigh" + side] = max(worst["thigh" + side], (thigh_swing(D, side) - thigh_swing(s_D, side), t))
        worst["elbow"] = max(worst["elbow"], ((elbow_back(D, pos, side) - elbow_back(s_D, s_pos, side)) * 1000.0, t))
    worst["wing"] = min(worst["wing"], (wing_gap(D, pos) * 1000.0, t))
off, D = frame(1.2)
pos = positions(head["Hips"] + off, D)
print("LUNA-BL pout: right ankle off its spot outside the stamp %.2f mm; head turned %.1f deg from her hips at most (%.2f s); "
      "thighs forward of the stand's under her skirt: left %.1f deg (%.2f s), right %.1f deg (%.2f s); "
      "an elbow at most %.0f mm further back than the stand's (%.2f s); the middle of an arm comes within %.0f mm of a wing (%.2f s; "
      "%.0f mm in the stand); at 1.2 s wrists %s %s" % (
      worst["slip"], *worst["turn"], *worst["thigh_L"], *worst["thigh_R"], *worst["elbow"], *worst["wing"], wing_gap(s_D, s_pos) * 1000.0,
      *(tuple(round(v, 3) for v in pos[b]) for b in ("Hand_L", "Hand_R"))))
write_tracks(out, NAME, SECONDS, frame, loop=False)
