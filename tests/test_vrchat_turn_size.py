"""Her body turns are sized from how fast she really turns (turn_size.py): a turn is asked for in
degrees, never overshoots, and small angles do not turn her at all. No VRChat."""
import asyncio
import os
import random
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import skills, turn_size as ts  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402

OLD = (0.42, 0.4)


def swept(pulse, deg_s=None):
    """Degrees a pulse really turns her (VRChat turns her at one speed while the turn is held)."""
    return (deg_s or ts.deg_per_s()) * pulse[1]


# 1. Never past the angle, most of the way there, nothing inside the dead zone
for angle in (13.0, 20.0, 34.0, 45.0, 66.0, 90.0, 135.0, 180.0):
    for sign in (1.0, -1.0):
        speed, took = ts.pulse(angle * sign, OLD)
        assert (speed > 0) == (sign > 0) and abs(speed) == ts.STICK, "right is right, and always the same stick"
        assert 0.6 * angle <= swept((speed, took)) <= angle, f"{angle} deg: turned {swept((speed, took)):.0f}"
for angle in (0.0, 5.0, -11.0, 12.0):
    assert ts.pulse(angle, OLD) == (0.0, 0.0), "inside the dead zone her neck and eyes do it"
assert swept(ts.pulse(34.0, OLD)) < 30.0 < 60.0 <= 150.0 * OLD[1], "the old 0.4 s 'small' turn was 60 degrees"
print("pulses never overshoot OK")

# 2. Her real speed: measured by radar_face, or fixed by hand
ts.forget()
assert ts.deg_per_s() == ts.DEG_S == 150.0
for _ in range(8):
    ts.learn(240.0)                                    # she turns faster than assumed: pulses get shorter
assert 225.0 < ts.deg_per_s() <= 240.0 and swept(ts.pulse(90.0, OLD), 240.0) <= 90.0
ts.learn(5000.0)
assert ts.deg_per_s() <= ts.HI_DEG_S, "one wild measurement cannot make her turns vanish"
os.environ["VRCHAT_TURN_DEG_S"] = "100"
assert ts.deg_per_s() == 100.0 and abs(swept(ts.pulse(50.0, OLD)) - 40.0) < 0.01, "a fixed speed wins over the learned one"
os.environ["VRCHAT_TURN_DEG_S"] = "banana"
assert ts.deg_per_s() > 200.0
os.environ.pop("VRCHAT_TURN_DEG_S")
ts.forget()
print("turn speed learned / fixed OK")

# 3. Her camera's bearing must hold still before her body follows it
me = types.SimpleNamespace()
assert not ts.steady(me, 10.0, 30.0) and not ts.steady(me, 10.3, 28.0) and ts.steady(me, 10.7, 31.0)
assert not ts.steady(me, 11.0, -30.0), "it jumped to the other side: count again"
assert not ts.steady(me, 11.3, 5.0) and not ts.steady(me, 11.6, -30.0) and not ts.steady(me, 12.1, -25.0)
assert ts.steady(me, 12.3, -25.0)
# ... and so must the follow drive's turn stick once she stands in front of them
me = types.SimpleNamespace()
assert ts.standing_turn(me, 20.0, 0.5, 0.6, 30.0) == 0.6, "while she walks it steers her as before"
assert ts.standing_turn(me, 20.0, 0.0, 0.6, 30.0) == 0.0 and ts.standing_turn(me, 20.3, 0.0, 0.6, 30.0) == 0.0
got = ts.standing_turn(me, 20.7, 0.0, 0.6, 30.0)
assert 0.0 < got < 0.6 and got * (ts.deg_per_s() / ts.STICK) * ts.LOOK_S <= 30.0, f"steady: a turn that cannot pass them ({got:.2f})"
assert ts.standing_turn(me, 21.0, 0.0, -0.3, -8.0) == 0.0, "8 degrees: her neck's job"
print("steady bearing OK")


# 4. The turns themselves: a look round for people is one circle, a glance comes back, a stroll is not a U-turn
class Osc(VRChatOSC):
    def __init__(self):
        self.turns, self.use_vr = [], False
        self.vr_tracker = types.SimpleNamespace(speaking=False, HOLD_POSES=(), trigger_pose=lambda *a, **k: None)
    def _look_for(self, *a, **k): pass
    async def turn(self, speed=0.5, duration=0.6): self.turns.append((speed, duration))
    async def move(self, *a, **k): pass


def degrees(turns):
    return [150.0 * d * (1 if s > 0 else -1) for s, d in turns if s]


async def _no_sleep(*a, **k):
    return None


real_sleep = asyncio.sleep
for flag, lo, hi in (("true", 330.0, 360.0), ("false", 500.0, 600.0)):
    os.environ["VRCHAT_TURN_SIZE"] = flag
    luna = types.SimpleNamespace(osc=Osc(), _last_person_seen_ts=0.0)
    asyncio.sleep = _no_sleep
    try:
        asyncio.run(skills._look_for_people(luna))
    finally:
        asyncio.sleep = real_sleep
    total = abs(sum(degrees(luna.osc.turns)))
    assert len(luna.osc.turns) == 8 and lo <= total <= hi, f"looking for people ({flag}): {total:.0f} degrees"
    print(f"  look for people, VRCHAT_TURN_SIZE={flag}: {total:.0f} degrees in 8 steps")
os.environ.pop("VRCHAT_TURN_SIZE")
random.seed(4)
for _ in range(20):
    osc = Osc()
    asyncio.sleep = _no_sleep
    try:
        asyncio.run(VRChatOSC.perform(osc, "look_around"))
        glance = degrees(osc.turns)
        osc.turns = []
        asyncio.run(VRChatOSC.perform(osc, "wander_step"))
    finally:
        asyncio.sleep = real_sleep
    assert len(glance) == 2 and abs(sum(glance)) < 1.0 and 20.0 <= abs(glance[0]) <= 50.0, f"a glance and back: {glance}"
    stroll = degrees(osc.turns)
    assert len(stroll) == 1 and 20.0 <= abs(stroll[0]) <= 90.0, f"a stroll turns her {stroll}"
print("look round = one circle; a glance comes back; a stroll is at most 90 degrees OK")

# 5. Off switch: the old seconds, untouched
os.environ["VRCHAT_TURN_SIZE"] = "false"
assert ts.pulse(34.0, OLD) == OLD and ts.pulse(3.0, OLD) == OLD and ts.steady(types.SimpleNamespace(), 0.0, 0.0)
os.environ.pop("VRCHAT_TURN_SIZE")
print("off switch OK")

print("\nALL TURN-SIZE CHECKS PASSED")
