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
    rows, strides = [], []
    for k in range(int(seconds * 60)):
        el = k / 60.0
        on = el >= start_after and (stop_after is None or el < stop_after)
        vr.set_locomotion(forward=forward if on else 0.0, turn=turn if on else 0.0)
        vr._compute_poses(T0 + el)
        rows.append(list(vr._smooth_state))
        strides.append(vr._stride_phase)
    return np.array(rows), np.array(strides)


# 1. Walking: arms swing opposite each other and opposite the same-side foot; faster = bigger swing
still, _ = simulate(0.0)
walk, strides = simulate(0.8)
slow, _ = simulate(0.3)
w = slice(120, None)  # after she's up to speed
lz, rz = walk[w, L_Z] - walk[w, L_Z].mean(), walk[w, R_Z] - walk[w, R_Z].mean()
left_foot_z = -np.cos(strides[w])  # where her left leg is in the walk cycle (- = forward)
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
# 6. No leg trackers: the packet is head + hands + locomotion only, and the driver is told so
import os  # noqa: E402
import struct  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from platforms.vrchat import vr_tracker as vt  # noqa: E402
from platforms.vrchat.openvr_driver.install_driver import luna_driver_settings  # noqa: E402

vr = VirtualVRPoseController()
sent = []
vr.sock = type("S", (), {"sendto": lambda self, pkt, addr: sent.append(pkt)})()
vr._running = True
vr.set_locomotion(forward=0.5, turn=-0.25)
th = threading.Thread(target=vr._loop, daemon=True)
th.start()
deadline = time.time() + 2.0
while not sent and time.time() < deadline:
    time.sleep(0.005)
vr._running = False
th.join(1.0)
assert sent and len(sent[0]) == 25 * 4, len(sent[0]) if sent else "nothing sent"
pkt = struct.unpack("<25f", sent[0])
assert abs(sum(q * q for q in pkt[3:7]) - 1.0) < 1e-3, "head rotation is a unit quaternion"
assert pkt[22] == 0.5 and pkt[23] == -0.25, pkt[21:25]
print("packet: 25 floats (head, hands, sticks) OK")

for act in ("kick", "stomp", "tap_foot", "calibrate"):
    assert act not in VALID_ACTIONS and act not in POSE_SECONDS, act
assert not hasattr(vt, "fbt_enabled")
os.environ["VRCHAT_FBT"] = "true"          # an old .env line changes nothing now
cfg = luna_driver_settings()
os.environ.pop("VRCHAT_FBT")
assert cfg["enableFBT"] is False and 1.2 < cfg["eyeHeight"] < 1.8, cfg
print("driver settings OK", cfg)
print("\nALL WALK/BODY CHECKS PASSED")
