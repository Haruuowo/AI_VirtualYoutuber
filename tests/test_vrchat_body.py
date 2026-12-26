"""Phase 4 body checks (no VRChat): gaze settles, smooth drive, nods/thinking, follow logic, no walking off."""
import asyncio
import math
import sys
import time
import types

import numpy as np

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402
import platforms.vrchat.vrchat_luna as vl  # noqa: E402


# ── 1. Gaze: camera is the head. Target fixed at 20 deg to the left. ─────────
def simulate(update):
    vr = VirtualVRPoseController()
    target_deg = 20.0                       # left = positive yaw
    smoothed = 0.0                          # the 60 Hz pose smoothing (a_head_rot ~ 5.6/s)
    history = []
    ema = None
    for step in range(60):                  # 60 perception ticks = 12 s at 5 Hz
        cam_offset = -(target_deg - smoothed) / 34.0   # what the camera (head) sees
        ema = cam_offset if ema is None else ema * 0.55 + cam_offset * 0.45
        gx = 0.0 if abs(ema) < 0.06 else ema
        update(vr, gx)
        for _ in range(12):                 # 0.2 s of 60 Hz head smoothing toward commanded yaw
            smoothed += (vr.gaze_yaw_deg - smoothed) * (1.0 - math.exp(-(1 / 60) * 5.6))
        history.append(smoothed)
    return np.array(history)

old = simulate(lambda vr, gx: vr.set_gaze_target(gx, 0.0))   # previous behaviour
new = simulate(lambda vr, gx: vr.nudge_gaze(gx, 0.0))        # Phase 4
def swing(h): return float(np.ptp(h[-25:]))                 # movement once it "should" be settled
print(f"old: final head yaw {old[-1]:5.1f} deg, still swinging {swing(old):4.1f} deg")
print(f"new: final head yaw {new[-1]:5.1f} deg, still swinging {swing(new):4.1f} deg")
assert abs(new[-1] - 20.0) < 3.5, "new gaze should settle on the target"
assert swing(new) < 1.0, "new gaze should be steady"
assert abs(old[-1] - 20.0) > 7.0, "old absolute method stalls about halfway (never looks straight at you)"
print("gaze settles OK")

# ── 2. Smooth drive: gentle ramp, decay when stale, yields to discrete moves ──
async def drive_test():
    sent = []
    osc = object.__new__(VRChatOSC)
    osc.use_vr = False
    osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
    osc.vr_tracker = types.SimpleNamespace(set_locomotion=lambda **k: None)
    osc._move_lock = asyncio.Lock()
    osc._drive_target, osc._drive_target_ts, osc._drive_task, osc.drive_state = (0.0, 0.0), 0.0, None, (0.0, 0.0)
    osc.start_drive()
    osc.set_drive(0.8, 0.0)
    await asyncio.sleep(0.15)
    f_early = osc.drive_state[0]
    for _ in range(6):                      # keep refreshing like perception does
        osc.set_drive(0.8, 0.0)
        await asyncio.sleep(0.1)
    f_full = osc.drive_state[0]
    await asyncio.sleep(1.6)                # stop refreshing -> stale -> eases to zero
    f_stale = osc.drive_state[0]
    osc.set_drive(0.6, 0.0)
    async with osc._move_lock:              # a discrete move owns the sticks
        await asyncio.sleep(0.2)
        f_locked = osc.drive_state[0]
    print(f"drive: 0.15s {f_early:.2f} -> refreshed {f_full:.2f} -> stale {f_stale:.2f}, during move {f_locked:.2f}")
    assert 0.1 < f_early < 0.5, "should ramp gently, not jump"
    assert f_full > 0.75 and f_stale == 0.0 and f_locked == 0.0
    assert ("/input/Vertical", 0.0) in sent, "lands exactly on zero"
    osc._drive_task.cancel()
asyncio.run(drive_test())
print("smooth drive OK")

# ── 3. Listening nods + thinking glance change the head pose ──────────────────
def head(**flags):
    # The old steady one-nod-a-second rhythm (a nod in every 2 s window). With natural movement she nods
    # in irregular clusters instead; that is checked in test_vrchat_natural_motion.py.
    vr = VirtualVRPoseController(natural=False)
    for k, v in flags.items():
        setattr(vr, k, v)
    pitches, yaws = [], []
    for k in range(240):
        vr._compute_poses(k / 60.0)
        pitches.append(vr._smooth_state[3]); yaws.append(vr._smooth_state[4])
    return np.array(pitches[-120:]), np.array(yaws[-120:])
p_idle, y_idle = head()
p_listen, _ = head(listening=True)
p_think, y_think = head(thinking=True, think_side=1.0)
print(f"pitch swing idle {np.ptp(p_idle):.1f}, listening {np.ptp(p_listen):.1f}; "
      f"thinking yaw {y_think.mean():.1f} vs idle {y_idle.mean():.1f}, pitch {p_think.mean():.1f} vs {p_idle.mean():.1f}")
assert np.ptp(p_listen) > np.ptp(p_idle) + 1.5, "listening adds visible nods"
assert y_think.mean() > y_idle.mean() + 8 and p_think.mean() > p_idle.mean() + 5, "thinking glances up/aside"
print("nods + thinking OK")

# ── 4. Hold pose lasts while speaking, ends after ────────────────────────────
vr = VirtualVRPoseController()
vr.speaking = True
vr.trigger_pose("stare_smug", duration=60.0)
vr.end_hold_pose()
assert vr.action_until - time.monotonic() < 0.5
print("hold pose OK")

# ── 5. Follow logic: approach with hysteresis, idle body-turn only when far off ─
class FakeOSC:
    def __init__(self):
        self.drive = None; self.turns = []; self.eyes = None; self.nudges = []; self.away = False
        self.vr_tracker = types.SimpleNamespace(gaze_yaw_deg=0.0, nudge_gaze=lambda *a, **k: self.nudges.append(a),
                                                set_reach_target=lambda *a, **k: None,
                                                looking_away=lambda: self.away)
        self._move_lock = asyncio.Lock()
    def set_drive(self, f, t): self.drive = (f, t)
    def stop_drive(self): self.drive = (0.0, 0.0)
    def set_eyes(self, **k): self.eyes = k
    async def turn(self, speed, duration): self.turns.append(speed)

async def follow_test():
    luna = object.__new__(vl.LunaInVRChat)
    luna.osc, luna.use_vr, luna.thinking, luna.speaking = FakeOSC(), True, False, False
    luna._bg_tasks = set()
    mode = {"m": "follow"}
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": mode["m"]})
    luna.last_user_activity = time.time()
    luna._approaching, luna._last_turn_ts = False, 0.0
    luna.motion = vl.MotionLearner(path=None, enabled=False)
    luna._approach_goal, luna._hr_rate = None, 0.0
    luna._cap_head_yaw, luna._cap_head_extra = 0.0, (0.0, 0.0)
    def see(ox, hr):
        luna._ema_ox, luna._ema_oy, luna._ema_hr = ox, 0.0, hr
        luna._on_target_seen(time.time())
        return luna.osc.drive
    far = see(0.0, 0.30); mid = see(0.0, 0.45); near = see(0.0, 0.55); mid2 = see(0.0, 0.45)
    print(f"follow: far {far}, mid(approaching) {mid}, arrived {near}, mid after arriving {mid2}")
    assert far[0] > 0.3 and mid[0] > 0 and near[0] == 0.0 and mid2[0] == 0.0, "hysteresis"
    side = see(0.7, 0.30)
    assert side[1] > 0.3 and side[0] < far[0], "turns toward someone off to the right, slower forward"
    mode["m"] = "chill"
    luna.last_user_activity = 0
    see(0.2, 0.5); await asyncio.sleep(0)
    assert luna.osc.turns == [], "idle: small offsets are neck-only"
    see(0.7, 0.5); await asyncio.sleep(0.01)
    assert luna.osc.turns == [], "idle: not for one look, the bearing must hold (turn_size.steady)"
    await asyncio.sleep(0.7)
    see(0.7, 0.5); await asyncio.sleep(0.01)
    assert luna.osc.turns and luna.osc.turns[0] > 0, "idle: big offset turns body toward them"
    # While she glances away on purpose (natural movement) the person only SEEMS far off to the side:
    # no neck correction and no body turn for that moment; her eyes still follow them
    luna.osc.turns.clear(); luna.osc.nudges.clear(); luna._last_turn_ts = 0.0
    luna.osc.away = True
    see(0.7, 0.5); await asyncio.sleep(0.01)
    assert luna.osc.turns == [] and luna.osc.nudges == [], "a glance away is not corrected or turned for"
    assert luna.osc.eyes is not None
    luna.osc.away = False
    see(0.7, 0.5); await asyncio.sleep(0.01)
    assert luna.osc.turns and len(luna.osc.nudges) == 1, "and afterwards everything works as before"
    print("follow logic OK")

    # Hug walk-up never walks blind, and doesn't walk when already close
    luna.PERCEPTION_PERIOD_S = 0.01
    luna.osc.drive = None
    luna._last_person_seen_ts = 0.0
    t0 = time.time(); await luna.approach_until(0.70)
    assert time.time() - t0 < 0.05 and luna.osc.drive is None, "nobody visible -> no walk"
    luna._last_person_seen_ts, luna._ema_hr = time.time(), 0.68
    await luna.approach_until(0.70)
    assert luna.osc.drive is None and luna._approach_goal is None, "already close -> no walk"
    print("hug approach guards OK")
asyncio.run(follow_test())

# ── 6. Speech never attaches a walk-away move unless asked ───────────────────
events = []
class Tracker:
    speaking = False
    def set_speaking(self, s, voiced=False): self.speaking = s
    def set_speech_envelope(self, *a): pass
    def set_emotion(self, e): pass
    def set_thinking(self, t): pass
    def end_hold_pose(self): pass
    think_side = 1.0
class SOSC:
    def __init__(self):
        self.client = types.SimpleNamespace(send_message=lambda a, v: None)
        self.vr_tracker = Tracker()
    def typing(self, on): pass
    def send_chatbox(self, t): pass
    def apply_emotion_face(self, e): pass
    def settle_look(self): pass
    def set_eyes(self, **k): pass
    async def perform(self, a): events.append(a)
    async def say(self, t): pass

async def no_walk_off(action, allow):
    events.clear()
    luna = object.__new__(vl.LunaInVRChat)
    luna.ai = types.SimpleNamespace(last_action=None)
    luna.voice, luna.osc = None, SOSC()
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": "roam"}, record_action=lambda a: None)
    luna.use_ptt, luna._recent_self, luna.speaking, luna.thinking = False, [], False, False
    async def s():
        yield ("Look over there!", "excited")
    await luna._speak_stream(s(), action=action, allow_roam_action=allow)
    return list(events)
got = asyncio.run(no_walk_off("turn_left", False))
from platforms.vrchat.osc import EMOTION_GESTURE  # noqa: E402
assert len(got) == 1 and got[0] in EMOTION_GESTURE["excited"], got  # vision steer replaced by the emotion's gesture
got = asyncio.run(no_walk_off("turn_left", True))
assert got == ["turn_left"], got        # explicitly requested ("turn left") still works
print("no walking off OK")
print("\nALL BODY CHECKS PASSED")

# ── 6. Standing height: head at her eye height (not her body height) so she isn't on tiptoes ─
import os as _os  # noqa: E402
from platforms.vrchat import vr_tracker as _vt  # noqa: E402
_os.environ["VRCHAT_EYE_HEIGHT"] = "1.568"
_vr = _vt.VirtualVRPoseController()
for _k in range(300):
    _p = _vr._compute_poses(_k / 60.0)
assert abs(_p[1] - 1.568) < 0.03, _p[1]
assert 0.35 < _p[1] - _p[8] < 0.65, "hands keep their place relative to her head"
_os.environ.pop("VRCHAT_EYE_HEIGHT")
assert _vt.default_eye_height() < 1.62, "PlayerHeight is a body height; eyes sit lower"
print("standing height OK")
