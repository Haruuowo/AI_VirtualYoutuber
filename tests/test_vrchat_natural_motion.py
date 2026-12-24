"""Natural movement (platforms/vrchat/natural_motion.py): springs, living idle, talking strokes. No VRChat."""
import math
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("VRCHAT_NATURAL_MOTION", None)
from platforms.vrchat import natural_motion as nm  # noqa: E402
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402

T0 = 500.0
SAMPLE = (59, 150, 300, 420, 500, 600, 719)

# What the pose code streamed before natural movement existed (captured from commit 1f76ecc with scripted()).
GOLDEN = {
    59: [-0.014, 1.56331, -0.00451, 0.99978, -0.01415, 0.00627, 0.0138, -0.23183, 1.07956, -0.17432, 0.96431, 0.2054, 0.07751, 0.14802, 0.21807, 1.07251, -0.16019, 0.97188, 0.15238, -0.0898, -0.15543],
    150: [-0.019, 1.56066, 0.00373, 0.98683, 0.02206, -0.12299, 0.10269, -0.23028, 1.05104, -0.07726, 0.9667, 0.19512, 0.06596, 0.15192, 0.22663, 1.53181, -0.28862, 0.86006, 0.50892, -0.0216, 0.02885],
    300: [-0.00977, 1.57024, -0.03992, 0.99236, 0.01763, -0.1219, 0.0075, -0.25567, 1.06174, -0.25241, 0.9773, 0.11621, 0.06933, 0.16304, 0.23483, 1.08819, -0.06982, 0.96264, 0.21521, -0.07809, -0.14462],
    420: [0.00825, 1.57569, 0.02131, 0.99273, 0.05021, -0.10927, 0.0059, -0.23822, 1.07281, -0.15779, 0.97354, 0.14717, 0.07423, 0.15825, 0.24235, 1.08797, -0.15748, 0.97287, 0.1536, -0.07119, -0.15769],
    500: [-0.00296, 1.58388, 0.00754, 0.99344, 0.11332, 0.0056, 0.01416, -0.23576, 1.09217, -0.15711, 0.97255, 0.15425, 0.07545, 0.15702, 0.24085, 1.09697, -0.16317, 0.97072, 0.17173, -0.06125, -0.15641],
    600: [0.00407, 1.56205, -0.00482, 0.98875, 0.08718, -0.12132, 0.0078, -0.24954, 1.18591, -0.22642, 0.94598, 0.28955, 0.03709, 0.14111, 0.26333, 1.23182, -0.27927, 0.93565, 0.32396, -0.02377, -0.13803],
    719: [0.01097, 1.57259, -0.01313, 0.98494, 0.01073, -0.1358, 0.10645, -0.33755, 1.35255, -0.25987, 0.97264, 0.19398, 0.12724, -0.01266, 0.34383, 1.35138, -0.26027, 0.97261, 0.19415, -0.12717, 0.01267],
}


def scripted(vr):
    """Twelve seconds of everything she does (gaze, wave, walk, listen, think, talk, hug) on a fixed clock."""
    vr.eye_height, rows = 1.57, {}
    for k in range(720):
        t = T0 + k / 60.0
        if k == 60:
            vr.set_gaze_target(0.4, -0.2)
        if k == 120:
            vr.current_action, vr.action_started, vr.action_until = "wave", t, t + 2.0
        if k == 270:
            vr.set_locomotion(forward=0.8, turn=0.3)
        if k == 390:
            vr.reset_locomotion()
            vr.set_listening(True)
        if k == 480:
            vr.set_listening(False)
            vr.set_thinking(True)
            vr.think_side = 1.0
        if k == 540:
            vr.set_thinking(False)
            vr.set_emotion("excited")
            vr.speaking = True
        if k == 660:
            vr.speaking = False
            vr.current_action, vr.action_started, vr.action_until = "hug", t, t + 3.0
        out = vr._compute_poses(t)
        if k in SAMPLE:
            rows[k] = [round(x, 5) for x in out]
    return rows


# ── 1. The off switch: on by default, and off gives exactly the motion she had before ────────────
assert nm.enabled() is True
os.environ["VRCHAT_NATURAL_MOTION"] = "false"
assert nm.enabled() is False and VirtualVRPoseController().natural is False
os.environ.pop("VRCHAT_NATURAL_MOTION")
assert VirtualVRPoseController().natural is True
got = scripted(VirtualVRPoseController(natural=False))
assert all(abs(a - b) < 1e-4 for k in SAMPLE for a, b in zip(got[k], GOLDEN[k])), "off switch = today's motion"
print("off switch OK")

# ── 2. Springs: ease in, overshoot a little, settle; the lead hand arrives first; a stalled loop is safe ──
H_PITCH, H_YAW, H_ROLL, L_Y, R_X, R_Y, R_Z = 3, 4, 5, 7, 12, 13, 14   # indices into the 18 pose channels

bank, s = nm.SpringBank(), [0.0] * 18
tgt = [0.0] * 18
tgt[R_Y] = 0.5                                              # right hand jumps 50 cm up
ys = []
for _ in range(120):
    bank.step(s, tgt, 1 / 60)
    ys.append(s[R_Y])
assert ys[2] - ys[1] > ys[1] - ys[0] > 0, "eases in: speeds up at the start"
assert 0.505 < max(ys) < 0.55 and abs(ys[-1] - 0.5) < 0.004, ("small overshoot, then settles", max(ys), ys[-1])
bank3, s3 = nm.SpringBank(), [0.0] * 18
bank3.set_lead_hand(1)
t3 = [0.0] * 18
t3[L_Y] = t3[R_Y] = 0.5
for _ in range(12):
    bank3.step(s3, t3, 1 / 60)
assert s3[R_Y] > s3[L_Y] + 0.01, "the lead hand arrives first"
bank3.set_lead_hand(0)
for _ in range(240):
    bank3.step(s3, t3, 1 / 60)
assert abs(s3[R_Y] - s3[L_Y]) < 1e-3, "both hands end in the same place"
bank.step(s, tgt, 3.0)                                      # the 60 Hz loop stalls for seconds...
bank.step(s, [9.9] * 18, 0.5)                               # ...then gets a wild target
assert all(math.isfinite(x) and abs(x) < 12 for x in s), s
print("springs OK")

# ── 3. Wind-up and variation ─────────────────────────────────────────────────────────────────────
v = [nm.draw_variation(random.Random(i)) for i in range(50)]
assert len({x.size for x in v}) > 40 and all(0.92 <= x.size <= 1.08 and x.lead in (-1, 1) for x in v)
assert all(abs(o) <= 0.015 for x in v for o in x.l_offset + x.r_offset)
assert {x.lead for x in v} == {-1, 1}
start, goal = [0.0] * 18, [0.0] * 18
goal[R_Y], goal[L_Y], goal[H_ROLL] = 0.5, 0.05, 12.0
w = nm.wind_up(start, goal, 0.05)
assert abs(w[R_Y] + 0.035) < 1e-9, "a big move first goes 7% the other way"
assert w[L_Y] == 0.05 and w[H_ROLL] == 12.0, "small moves and the head do not wind up"
assert nm.wind_up(start, goal, 0.2) == goal, "after 0.14 s the real move starts"


def run_action(seed, act="wave", frames=150, then=None):
    """Idle for a second, then a gesture (optionally a second one a few frames in). Rows of the smoothed pose."""
    vr = VirtualVRPoseController(natural=True, rng=random.Random(seed))
    vr.eye_height = 1.57
    for k in range(60):
        vr._compute_poses(T0 + k / 60.0)
    begin = T0 + 1.0
    vr.trigger_pose(act, duration=10.0)
    vr.action_started, vr.action_until = begin, begin + 10.0   # trigger_pose stamps the real clock; use ours
    rows = []
    for k in range(frames):
        t = begin + k / 60.0
        if then and k == then[1]:
            vr.trigger_pose(then[0], duration=10.0)
            vr.action_started, vr.action_until = t, t + 10.0
        vr._compute_poses(t)
        rows.append(list(vr._smooth_state))
    return rows


a, b = run_action(1), run_action(2)
assert max(abs(x - y) for x, y in zip(a[60], b[60])) > 0.005, "no two waves are the same"
assert a == run_action(1), "the same seed replays exactly"
assert a[4][R_Y] < a[0][R_Y] - 0.002, "her hand dips back before it rises (wind-up)"
roll_done = (a[9][H_ROLL] - a[0][H_ROLL]) / (a[90][H_ROLL] - a[0][H_ROLL])
hand_done = (a[9][R_Y] - a[0][R_Y]) / (a[90][R_Y] - a[0][R_Y])
assert roll_done > 0.3 and roll_done > hand_done + 0.25, ("her head leads, her hands follow", roll_done, hand_done)
c, d = run_action(1, act="high_five"), run_action(2, act="high_five")
assert max(abs(c[110][i] - d[110][i]) for i in (R_X, R_Y, R_Z)) < 0.02, "reaches still aim at the person"
e = run_action(3, act="crouch", frames=120)
f = run_action(4, act="crouch", frames=120)
assert abs(e[110][1] - f[110][1]) < 0.01, "crouch depth is not varied"
# A second gesture three frames into the first (a touch reaction can arrive at any time)
g = run_action(5, act="wave", frames=90, then=("cheer", 3))
assert g[3 + 4][L_Y] < g[3][L_Y], "the wind-up restarts from where her hands are"
step = max(abs(g[k + 1][i] - g[k][i]) for k in range(len(g) - 1) for i in (0, 1, 2, 6, 7, 8, 12, 13, 14))
assert step <= nm.MAX_HAND_SPEED / 60 + 1e-6, ("no snap, and never faster than a quick human gesture", step)
jerk = max(abs(g[k + 2][i] - 2 * g[k + 1][i] + g[k][i]) for k in range(len(g) - 2) for i in (6, 7, 8, 12, 13, 14))
assert jerk < 0.03, ("her hands speed up and slow down, they never jump to full speed", jerk)
print("wind-up + variation OK")

# ── 4. Walking keeps the look it was tuned for: the springs must not inflate her arm swing ────────
def arm_swing(natural):
    vr = VirtualVRPoseController(natural=natural, rng=random.Random(7))
    vr.eye_height = 1.57
    vr.set_locomotion(forward=1.0)
    zs = []
    for k in range(60 * 5):
        vr._compute_poses(T0 + k / 60.0)
        zs.append(vr._smooth_state[8])
    return max(zs[-120:]) - min(zs[-120:])


was, now = arm_swing(False), arm_swing(True)
assert abs(now - was) < 0.03, ("arm swing while walking is about what it was", was, now)
print(f"walk swing kept OK ({was * 100:.0f} cm before, {now * 100:.0f} cm now)")

# ── 5. A living idle: weight shifts, rest poses, glances and fidgets at irregular times ─────────────
life = nm.IdleLife(random.Random(3))
seen_f, seen_r, glances, shifts, prev_yaw, prev_x = set(), set(), 0, 0, 0.0, 0.0
for k in range(60 * 600):                                   # ten calm minutes
    d = life.update(1000.0 + k / 60, calm=True)
    assert len(d) == 18 and abs(d[H_YAW]) <= nm.MAX_GLANCE_DEG and abs(d[0]) <= 0.041, d
    if k < 60 * 5:
        assert d == [0.0] * 18, "nothing happens in her first five seconds"
    seen_f.add(life.fidget)
    seen_r.add(life.rest_pose)
    glances += (prev_yaw == 0.0 and d[H_YAW] != 0.0 and life.fidget is None)
    shifts += (d[0] != prev_x)
    assert not (life.glancing and life.fidget), "she does not glance away in the middle of a fidget"
    prev_yaw, prev_x = d[H_YAW], d[0]
assert seen_f >= set(nm.FIDGETS), seen_f
assert seen_r >= set(nm.REST_POSES), seen_r
assert 30 <= glances <= 110, glances                       # one every 6 to 14 s
assert 40 <= shifts <= 125, shifts                         # one every 5 to 14 s
assert life.update(1700.0, calm=False) == [0.0] * 18 and life.fidget is None and not life.glancing

busy = nm.IdleLife(random.Random(4))                       # ten busy minutes, then calm
for k in range(600):
    assert busy.update(5000.0 + k, calm=False) == [0.0] * 18
for k in range(149):                                        # the first 2.5 s
    d = busy.update(5600.0 + k / 60, calm=True)
    assert d[H_YAW] == 0.0 and busy.fidget is None, "nothing starts right after a busy stretch"
started = set()
for k in range(149, 149 + 60 * 3):                          # and then not everything at once
    d = busy.update(5600.0 + k / 60, calm=True)
    started |= {name for name, on in (("glance", busy.glancing), ("fidget", busy.fidget)) if on}
assert len(started) <= 1, ("no burst of queued-up events", started)

stall = nm.IdleLife(random.Random(8))                      # the frame loop itself stops for ten minutes
stall.update(100.0, calm=True)
for k in range(149):
    d = stall.update(700.0 + k / 60, calm=True)
    assert d[H_YAW] == 0.0 and stall.fidget is None, "a stalled loop does not release a queue of events"

far = nm.IdleLife(random.Random(5))                        # a clock in the millions of seconds
assert any(far.update(3.0e6 + k / 60, True)[0] != 0.0 for k in range(60 * 20))
print("living idle OK")

# ── 6. Listening nods come in small irregular clusters ───────────────────────────────────────────
nods = nm.ListenNods(random.Random(6))
vals = [nods.value(10 + k / 60, True) for k in range(60 * 60)]
quiet = [k for k in range(1, len(vals)) if vals[k - 1] == 0.0 < vals[k]]   # a nod (cluster) begins
gaps = [b - a for a, b in zip(quiet, quiet[1:])]
assert 0.0 <= min(vals) and 0.55 < max(vals) <= 1.0, (min(vals), max(vals))
assert quiet[0] <= 72, "the first nod comes within 1.2 s of them starting to talk"
assert len(quiet) >= 10 and max(gaps) - min(gaps) > 30, ("nods are not a metronome", len(quiet), gaps)
assert nods.value(80.0, False) == 0.0 and nods.value(80.1, False) == 0.0
print("listening nods OK")

# ── 7. In her body: eye contact survives a long idle, gestures cut fidgets short ─────────────────
PERSON_YAW, PERSON_PITCH = -20.0, 4.0


def idle_with_person(seconds, seed=11):
    """60 Hz pose loop, camera = her head, 5 Hz gaze corrections (as in test_vrchat_gaze.py)."""
    vr = VirtualVRPoseController(natural=True, rng=random.Random(seed))
    vr.eye_height = 1.57
    t, cap, worst, quiet_for, worst_settled, events = 100.0, None, 0.0, 0.0, 0.0, set()
    for k in range(int(seconds * 60)):
        vr._compute_poses(t)
        s = vr._smooth_state
        if k % 12 == 0:
            cap = ((s[H_YAW] - PERSON_YAW) / 34.0, (s[H_PITCH] - PERSON_PITCH) / 24.0, vr.head_extra())
        elif cap is not None and k % 12 == 1:
            ox, oy, extra = cap
            vr.nudge_gaze(ox if abs(ox) > 0.06 else 0.0, oy if abs(oy) > 0.06 else 0.0, head_extra=extra)
        moving = vr._idle.glancing or vr._idle.fidget is not None
        events |= {"glance"} if vr._idle.glancing else set()
        events |= {vr._idle.fidget} if vr._idle.fidget else set()
        quiet_for = 0.0 if moving else quiet_for + 1 / 60
        err = abs(s[H_YAW] - PERSON_YAW)
        if k > 180:
            worst = max(worst, err)
            if quiet_for > 1.5:
                worst_settled = max(worst_settled, err)
        t += 1 / 60
    return vr, worst, worst_settled, events


vr, worst, worst_settled, events = idle_with_person(120)
assert "glance" in events and len(events) >= 3, events
assert worst <= nm.MAX_GLANCE_DEG + 4, ("she never looks far from the person", worst)
assert worst_settled < 3.0, ("and is back on them 1.5 s after every glance or fidget", worst_settled)
assert abs(vr.gaze_yaw_deg - PERSON_YAW) < 4.0, "her gaze target did not drift"


def wave_height(after_fidget):
    vr = VirtualVRPoseController(natural=True, rng=random.Random(12))
    vr.eye_height = 1.57
    t = 200.0
    for _ in range(60 * 90):
        vr._compute_poses(t)
        t += 1 / 60
        if after_fidget and vr._idle.fidget in ("stretch", "fix_hair", "touch_cheek", "look_at_hand"):
            break
        if not after_fidget and t > 202.0:
            break
    assert (vr._idle.fidget is not None) == after_fidget
    vr.trigger_pose("wave", duration=5.0)
    vr._variation = nm.NEUTRAL                              # same performance in both runs
    vr.action_started, vr.action_until = t, t + 5.0
    vr._compute_poses(t)
    assert vr._idle.fidget is None, "a gesture ends the fidget at once"
    for k in range(1, 61):
        vr._compute_poses(t + k / 60)
    return vr._smooth_state[R_Y]


assert abs(wave_height(True) - wave_height(False)) < 0.03, "nothing from the fidget is stacked on the wave"

vr = VirtualVRPoseController(natural=True, rng=random.Random(13))
calm_seen = []
_update = vr._idle.update
vr._idle.update = lambda t, calm: (calm_seen.append(calm), _update(t, calm))[1]
t = 300.0


def calm_after(**change):
    """Is she free to fidget one second after this change?"""
    global t
    vr.speaking, vr.listening, vr.thinking = False, False, False
    vr.reset_locomotion()
    for name, value in change.items():
        if name in ("forward", "turn"):
            vr.set_locomotion(**{name: value})
        else:
            setattr(vr, name, value)
    for _ in range(60):
        vr._compute_poses(t)
        t += 1 / 60
    return calm_seen[-1]


assert calm_after() is True
for change in ({"speaking": True}, {"listening": True}, {"thinking": True}, {"forward": 0.8}, {"turn": 0.5}):
    assert calm_after(**change) is False, f"no idle life while {change}"
# Each time someone starts talking to her, the first nod waits a moment (it does not fire on the first frame)
nod_log = []
_value = vr._nods.value
vr._nods.value = lambda tt, on: (nod_log.append((on, _value(tt, on))), nod_log[-1][1])[1]
calm_after(listening=True)
calm_after(listening=True)
calm_after()                                                 # they stop talking for a second
mark = len(nod_log)
calm_after(listening=True)
assert any(not on for on, _ in nod_log[:mark]), "the nod clock is told when nobody is talking"
assert all(v == 0.0 for _, v in nod_log[mark:mark + 23]), "no nod in the first 0.4 s of listening again"
assert any(v > 0.3 for _, v in nod_log), "and she does nod"
# ...and the nods are visible on her head, not just on the clock: it dips at least 2 degrees each cluster
vr.listening, pitches, begins = True, [], []
for k in range(60 * 30):
    before = len(nod_log)
    vr._compute_poses(t)
    t += 1 / 60
    pitches.append(vr._smooth_state[H_PITCH])
    if k and nod_log[before][1] > 0.0 == nod_log[before - 1][1]:
        begins.append(k)
dips = [pitches[k] - min(pitches[k:k + 30]) for k in begins if k + 30 < len(pitches)]
assert len(dips) >= 4 and sum(dips) / len(dips) > 2.0, ("her head really nods", dips)
vr.reset_locomotion()
vr.speaking = vr.listening = False
vr.current_action, vr.action_started, vr.action_until = "hug", t, t + 3.0
vr._compute_poses(t)
assert calm_seen[-1] is False, "no idle life during a hug"
print("idle in her body OK")

# ── 8. Talking: one hand stroke per stressed syllable, planned from the loudness curve ───────────
fps = 60.0
env = [0.05] * 240
for centre in (30, 75, 150):                                # three stressed syllables
    for i in range(-6, 7):
        env[centre + i] = max(env[centre + i], 0.95 - abs(i) * 0.1)
beats = nm.plan_beats(env, fps)
assert [round(b.t * fps) for b in beats] == [30, 75, 150], beats
assert all(0.9 < b.strength <= 1.0 for b in beats)
assert nm.stroke(beats, 30 / fps) > 0.9 and nm.stroke(beats, 110 / fps) == 0.0
assert 0.0 < nm.stroke(beats, (30 - 5) / fps) < nm.stroke(beats, 30 / fps), "her hand is already moving before the beat"
assert nm.stroke(beats, (30 + 25) / fps) == 0.0 and nm.stroke([], 1.0) == 0.0
held = [0.05] * 30 + [0.9] * 120                            # one long loud vowel: one stroke, at its start
assert [round(b.t * fps) for b in nm.plan_beats(held, fps)] == [30]
crowded = [0.05] * 240
for centre in range(30, 200, 12):                           # even syllables 0.2 s apart, as in fast speech
    for i in range(-4, 5):
        crowded[centre + i] = max(crowded[centre + i], 0.95 - abs(i) * 0.2)
times = [b.t for b in nm.plan_beats(crowded, fps)]
assert 3 <= len(times) <= 4 and min(b - a for a, b in zip(times, times[1:])) >= nm.BEAT_MIN_GAP_S, times
uneven = [0.05] * 240                                       # real speech: some syllables stand out
for centre, peak in ((30, 0.70), (48, 0.95), (120, 0.95), (150, 0.62)):
    for i in range(-4, 5):
        uneven[centre + i] = max(uneven[centre + i], peak - abs(i) * 0.15)
assert [round(b.t * fps) for b in nm.plan_beats(uneven, fps)] == [48, 120], "the stroke goes to the louder word"
# a silent, flat or very short curve: no strokes, no error
assert nm.plan_beats([], fps) == [] and nm.plan_beats([0.0] * 300, fps) == []
assert nm.plan_beats([0.8] * 300, fps) == [] and nm.plan_beats([0.9] * 5, fps) == []
assert nm.plan_beats([0.05, 0.9, 0.9, 0.9, 0.05, 0.05], fps) == [], "a 0.1 s blip is too short for a stroke"
overlap = [nm.Beat(1.0, 1.0), nm.Beat(1.38, 1.0)]         # two strokes closer than they are ever planned
levels = [nm.stroke(overlap, 0.8 + k / 600) for k in range(600)]
assert max(abs(b - a) for a, b in zip(levels, levels[1:])) < 0.03, "one stroke runs into the next without a jump"
leads = [nm.pick_lead(random.Random(i)) for i in range(400)]
assert leads.count(1) > leads.count(0) > 0 and leads.count(1) > leads.count(-1) > 0, "mostly the right hand"
assert nm.voiced_recently(env, 35 / fps, fps) and not nm.voiced_recently(env, 120 / fps, fps)
assert not nm.voiced_recently([], 1.0, fps) and not nm.voiced_recently(env, 99.0, fps)
print("stress beats OK")

import numpy as np  # noqa: E402

SR, STRESSED = 48000, (0.58, 1.33, 2.58)                    # middles of three loud syllables in 4 s of speech
audio = (np.random.default_rng(0).standard_normal(SR * 4) * 0.003).astype(np.float32)
for mid in STRESSED:
    i, n = int((mid - 0.08) * SR), int(0.16 * SR)
    audio[i:i + n] += (0.5 * np.sin(2 * np.pi * 220 * np.arange(n) / SR) * np.hanning(n)).astype(np.float32)


def talk(emotion="neutral", sound=audio, seed=21, seconds=4.0, natural=True):
    """She says one sentence. Returns the controller and rows of (time into the audio, left y, right y)."""
    vr = VirtualVRPoseController(natural=natural, rng=random.Random(seed))
    vr.eye_height = 1.57
    for k in range(60):
        vr._compute_poses(T0 + k / 60.0)
    begin = T0 + 1.0
    vr.set_emotion(emotion)
    vr.set_speaking(True)
    if sound is not None:
        vr.set_speech_envelope(sound, SR)
        vr._speech_start_ts = begin                         # it stamps the real clock; use ours
    rows = []
    for k in range(int(seconds * 60)):
        vr._compute_poses(begin + k / 60.0)
        rows.append((k / 60.0, vr._smooth_state[L_Y], vr._smooth_state[R_Y]))
    return vr, rows


vr, rows = talk()
assert vr._beats is not None and len(vr._beats) == 3, vr._beats
assert all(abs(b.t - mid) < 0.12 for b, mid in zip(vr._beats, STRESSED)), vr._beats
lead = 1 if vr._talk_lead <= 0 else 2                       # column of the hand that strokes (left when it leads)
other = 2 if lead == 1 else 1
idle_y = rows[0][lead]
for b in vr._beats:
    near = [r for r in rows if b.t - 0.1 <= r[0] <= b.t + 0.35]
    top = max(near, key=lambda r: r[lead])
    assert abs(top[0] - b.t) <= 0.08, ("her hand peaks on the stressed syllable, not after it", b.t, top[0])
    assert top[lead] > idle_y + 0.10, ("and the stroke is visible", top[lead] - idle_y)
pause = [r for r in rows if 2.0 <= r[0] <= 2.3]             # nothing loud since 1.4 s: hands are back down
assert all(abs(r[1] - idle_y) < 0.05 and abs(r[2] - idle_y) < 0.05 for r in pause), "her hands rest in a pause"
if vr._talk_lead != 0:
    first = [r for r in rows if STRESSED[0] - 0.1 <= r[0] <= STRESSED[0] + 0.35]
    assert max(r[lead] for r in first) > max(r[other] for r in first) + 0.04, "one hand leads, the other follows small"


def lift(emotion):
    vr, rows = talk(emotion, seed=22)
    col = 1 if vr._talk_lead <= 0 else 2
    return max(r[col] for r in rows if 0.4 <= r[0] <= 1.0) - rows[0][col]


assert lift("excited") > lift("sad") + 0.04, "excited strokes are bigger than sad ones"
vr, rows = talk(sound=np.zeros(SR * 2, dtype=np.float32), seconds=2.0)       # the voice came back silent
assert vr._beats == [] and all(abs(r[1] - rows[0][1]) < 0.04 and abs(r[2] - rows[0][2]) < 0.04 for r in rows)
vr, rows = talk(sound=audio[:int(SR * 0.1)], seconds=1.0)                    # a 0.1 s blip
assert vr._beats == []
vr.set_speaking(False)
assert vr._beats is None, "the plan ends with the sentence"
_, with_curve_missing = talk(sound=None, seconds=3.0)                        # speaking with no loudness curve at all
_, old_way = talk(sound=None, seconds=3.0, natural=False)
mean_new = sum(r[2] for r in with_curve_missing[60:]) / len(with_curve_missing[60:])
mean_old = sum(r[2] for r in old_way[60:]) / len(old_way[60:])
assert abs(mean_new - mean_old) < 0.03 and mean_new > with_curve_missing[0][2] + 0.03, "then she talks the old way"
a_lead = {talk(seed=s, seconds=0.1)[0]._talk_lead for s in range(30, 45)}
assert a_lead == {-1, 0, 1}, "different replies lead with different hands"
print("talking strokes OK")

print("\nALL NATURAL MOTION CHECKS PASSED")
