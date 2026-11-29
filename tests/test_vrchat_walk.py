"""Fluid body: walk cycle (arm swing, bob, lean), hands that reach for the person, new moves (no VRChat)."""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna.brain import VALID_ACTIONS  # noqa: E402
from platforms.vrchat.osc import EMOTION_GESTURE, NEW_BODY_MOVES, POSE_SECONDS  # noqa: E402
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402

HEAD_Y, HEAD_PITCH, HEAD_ROLL = 1, 3, 5      # indices into _smooth_state
L_Z, R_X, R_Y, R_Z = 8, 12, 13, 14
T0 = 100.0


def simulate(forward=0.0, turn=0.0, seconds=4.0, start_after=0.0, stop_after=None):
    vr = VirtualVRPoseController()
    rows, feet = [], []
    for k in range(int(seconds * 60)):
        el = k / 60.0
        on = el >= start_after and (stop_after is None or el < stop_after)
        vr.set_locomotion(forward=forward if on else 0.0, turn=turn if on else 0.0)
        vr._compute_poses(T0 + el)
        rows.append(list(vr._smooth_state))
        feet.append(vr._compute_fbt_poses(T0 + el))
    return np.array(rows), np.array(feet)


# 1. Walking: arms swing opposite each other and opposite the same-side foot; faster = bigger swing
still, _ = simulate(0.0)
walk, feet = simulate(0.8)
slow, _ = simulate(0.3)
w = slice(120, None)  # after she's up to speed
lz, rz = walk[w, L_Z] - walk[w, L_Z].mean(), walk[w, R_Z] - walk[w, R_Z].mean()
left_foot_z = feet[w, 9]  # - = forward
assert np.corrcoef(lz, rz)[0, 1] < -0.8, "arms swing opposite each other"
assert np.corrcoef(lz, left_foot_z)[0, 1] < -0.5, "left hand is back while the left foot is forward"
swing = {name: float(np.ptp(d[w, L_Z])) for name, d in (("still", still), ("slow", slow), ("walk", walk))}
print("arm swing (m):", {k: round(v, 3) for k, v in swing.items()})
assert swing["walk"] > swing["slow"] * 1.6 > swing["still"] * 1.6 and swing["walk"] > 0.10, swing
bob = float(np.ptp((walk - still)[w, HEAD_Y]))
assert 0.004 < bob < 0.03, bob
print(f"head bob {bob * 100:.1f} cm OK")

# 2. Lean: forward when speeding up, back when braking, banks into turns (vs the same moment standing)
accel, _ = simulate(0.85, start_after=1.0, stop_after=2.5, seconds=4.0)
d_pitch = (accel - still[:len(accel)])[:, HEAD_PITCH]
speeding_up, braking = d_pitch[60:90].min(), d_pitch[150:185].max()
print(f"lean: speeding up {speeding_up:+.1f} deg, braking {braking:+.1f} deg")
assert speeding_up < -2.0 and braking > 0.8, (speeding_up, braking)
right, _ = simulate(0.6, turn=0.6)
left, _ = simulate(0.6, turn=-0.6)
assert (right - left)[w, HEAD_ROLL].mean() > 3.0, "banks toward the turn"
print("lean + banking OK")


# 3. Hands reach for where the person actually is
def pose(action, bearing=None, hr=0.5, at=0.9, dur=None):
    vr = VirtualVRPoseController()
    for k in range(60):
        vr._compute_poses(T0 + k / 60.0)
    if bearing is not None:
        vr.set_reach_target(bearing, hr)
    start = T0 + 1.0
    vr.current_action, vr.action_started = action, start
    vr.action_until = start + (dur or POSE_SECONDS.get(action, 2.6))
    for k in range(int(at * 60) + 1):
        vr._compute_poses(start + k / 60.0)
    return np.array(vr._smooth_state)


for act in ("point", "boop", "high_five"):
    r, mid, l_ = pose(act, 0.8), pose(act, 0.0), pose(act, -0.8)
    assert r[R_X] > mid[R_X] + 0.08 and l_[R_X] < mid[R_X] - 0.08, (act, l_[R_X], mid[R_X], r[R_X])
    none = pose(act, None)
    assert abs(none[R_X] - mid[R_X]) < 0.02, "nobody tracked -> straight ahead"
    reach = float(np.hypot(r[R_X] - 0.12, r[R_Z]))
    assert reach < 0.75, f"{act} stays within arm's length ({reach:.2f} m)"
far, close = pose("point", 0.0, hr=0.3), pose("point", 0.0, hr=0.95)
assert abs(close[R_Z]) < abs(far[R_Z]) - 0.05, "shorter reach when they're right in front of her"
print("reaches aim at the person OK")

# 4. Every new move really moves her, and is known everywhere
idle = pose("idle")
for act in NEW_BODY_MOVES:
    assert act in VALID_ACTIONS and act in POSE_SECONDS, act
    assert float(np.abs(pose(act, at=1.0) - idle).max()) > 0.08, f"{act} has no pose"
assert all(g in VALID_ACTIONS for opts in EMOTION_GESTURE.values() for g in opts)
persona = json.loads((Path(__file__).resolve().parents[1] / "luna" / "persona.json").read_text(encoding="utf-8"))
import re  # noqa: E402
told = set(re.findall(r"\[action:(\w+)\]", persona["system_prompt"]))
assert told <= VALID_ACTIONS and {"high_five", "crouch"} <= told, told - VALID_ACTIONS
print("new moves registered OK")

# 5. Crouch / sit lower her head smoothly and bring her back up
for act, depth in (("crouch", 0.42), ("sit_floor", 0.72)):
    dur = POSE_SECONDS[act]
    down = idle[HEAD_Y] - pose(act, at=dur * 0.5)[HEAD_Y]
    back = idle[HEAD_Y] - pose(act, at=dur + 1.2)[HEAD_Y]
    assert abs(down - depth) < 0.06 and abs(back) < 0.04, (act, down, back)
print("crouch + sit OK")
# 6. Full-body tracking: calibration T-pose + triggers, leg moves, packet size, driver settings
import os  # noqa: E402
import struct  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from platforms.vrchat import vr_tracker as vt  # noqa: E402
from platforms.vrchat.openvr_driver.install_driver import luna_driver_settings  # noqa: E402


def run_action(action, seconds):
    vr = VirtualVRPoseController()
    vr.fbt = True
    for k in range(60):
        vr._compute_poses(T0 + k / 60.0)
    start = T0 + 1.0
    vr.current_action, vr.action_started, vr.action_until = action, start, start + POSE_SECONDS[action]
    out = []
    for k in range(int(seconds * 60) + 1):
        t = start + k / 60.0
        vr._compute_poses(t)
        out.append((k / 60.0, list(vr._smooth_state), vr._compute_fbt_poses(t), vr._trigger))
    return out


cal = run_action("calibrate", 4.5)
pulled = [el for el, _, _, trig in cal if trig > 0.5]
assert pulled and 1.7 < pulled[0] < 2.0 and 2.7 < pulled[-1] < 2.9, (pulled[:1], pulled[-1:])
el, st, feet, _ = next(c for c in cal if c[0] >= 2.0)   # the moment the triggers are held
assert abs(st[6] + 0.58) < 0.03 and abs(st[12] - 0.58) < 0.03 and abs(st[7] - st[13]) < 0.01, "T-pose, level hands"
assert max(abs(st[3]), abs(st[4]), abs(st[5])) < 1.0, "head straight"
assert feet[7:10] == [-0.10, 0.06, 0.0] and feet[14:17] == [0.10, 0.06, 0.0] and feet[0] == 0.0, feet[:17]
assert cal[-1][3] == 0.0, "triggers released afterwards"
print("FBT calibration pose + triggers OK")

kick = max(run_action("kick", 1.0), key=lambda c: c[2][15])
assert kick[2][15] > 0.30 and kick[2][16] < -0.30, "right foot up and forward"
assert max(c[2][15] for c in run_action("stomp", 1.5)) > 0.18
for act in ("kick", "stomp", "tap_foot"):
    assert act in VALID_ACTIONS and act in POSE_SECONDS
print("leg moves OK")

for fbt, n in ((False, 46), (True, 48)):
    vr = VirtualVRPoseController()
    vr.fbt = fbt
    sent = []
    vr.sock = type("S", (), {"sendto": lambda self, pkt, addr: sent.append(pkt)})()
    vr._running = True
    th = threading.Thread(target=vr._loop, daemon=True)
    th.start()
    deadline = time.time() + 2.0
    while not sent and time.time() < deadline:
        time.sleep(0.005)
    vr._running = False
    th.join(1.0)
    assert sent and len(sent[0]) == n * 4 and len(struct.unpack(f"<{n}f", sent[0])) == n, (fbt, len(sent[0]))
print("packet: 46 floats normally, 48 with FBT OK")

os.environ["VRCHAT_FBT"] = "true"
assert vt.fbt_enabled() and luna_driver_settings()["enableFBT"] is True
os.environ.pop("VRCHAT_FBT")
cfg = luna_driver_settings()
assert cfg["enableFBT"] is False and 1.2 < cfg["eyeHeight"] < 1.8, cfg
print("driver settings OK", cfg)
print("\nALL WALK/BODY CHECKS PASSED")
