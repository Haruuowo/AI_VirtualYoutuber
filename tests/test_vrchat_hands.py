"""Her fingers on her own avatar (platforms/vrchat/hands.py + platforms/vrchat/avatars/<id>.json).

A hand shape per gesture on the hand that makes it, relaxed again when the gesture ends, a little
idle life that is never a fist, messages only when a shape changes, and nothing at all for an
avatar without a hand section or with VRCHAT_HANDS=false. No VRChat, no OSC.
"""
import asyncio
import copy
import os
import random
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("VRCHAT_HANDS", None)
os.environ.pop("VRCHAT_FACE", None)

from luna.brain import VALID_ACTIONS  # noqa: E402
from platforms.vrchat import hands  # noqa: E402
import platforms.vrchat.osc as osc_mod  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, ConfigWatch, AvatarProfile, load_avatar_data, luna_params  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402

L, R = "Luna/HandL", "Luna/HandR"
RELAXED, FIST, OPEN, POINT, PEACE, ROCK, GUN, THUMB = range(8)     # VRChat's own gesture numbers

# 1. The avatar file
data = load_avatar_data(LUNA_AVATAR_ID)
hmap = hands.HandMap.from_data(data)
assert hmap is not None and (hmap.left, hmap.right) == (L, R) and hmap.relaxed == RELAXED
assert hmap.shapes == {"relaxed": 0, "fist": 1, "open": 2, "point": 3, "peace": 4, "rock": 5, "gun": 6,
                       "thumbs_up": 7}, hmap.shapes
assert set(hmap.actions) <= VALID_ACTIONS, set(hmap.actions) - VALID_ACTIONS
assert all(0 <= v <= 7 for pair in hmap.actions.values() for v in pair)
print(f"avatar file OK ({len(hmap.actions)} actions have a hand shape)")

# 2. The shape is on the hand that makes the gesture (which hand: the poses in vr_tracker.py)
assert hmap.actions["wave"] == (RELAXED, OPEN), "she waves with her right hand only"
assert hmap.actions["point"] == (RELAXED, POINT) and hmap.actions["boop"] == (RELAXED, POINT)
assert hmap.actions["high_five"] == (RELAXED, OPEN)
assert hmap.actions["flex"] == (FIST, FIST) and hmap.actions["air_punch"][1] == FIST
assert hmap.actions["clap"] == (OPEN, OPEN) and hmap.actions["hug"] == (OPEN, OPEN)
assert hmap.actions["cheer"][0] in (OPEN, FIST) and hmap.actions["cheer"][1] in (OPEN, FIST)
for walking in ("walk_forward", "turn_left", "wander_step", "stop", "cutesy_idle"):
    assert walking not in hmap.actions, f"{walking} is not a hand gesture"
print("right hand for each gesture OK")


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make_hands(hand_map=hmap, seed=5):
    sent, clock = [], Clock()
    h = hands.Hands(lambda name, value: sent.append((name, value)), rng=random.Random(seed), clock=clock)
    h.use(hand_map)
    return h, sent, clock


# 3. Set when the gesture starts, relaxed when it ends, and only changes are sent
h, sent, clock = make_hands()
assert sorted(sent) == [(L, 0), (R, 0)], "a fresh avatar starts with relaxed hands"
sent.clear()
assert h.start("wave", hold_s=2.4) is True
assert sent == [(R, OPEN)], "only the waving hand changes; the left is already relaxed"
assert type(sent[0][1]) is int
h.tick()
clock.t += 1.0
h.tick()
assert sent == [(R, OPEN)], "nothing re-sent while the gesture lasts"
clock.t += 1.5
h.tick()
assert sent == [(R, OPEN), (R, RELAXED)], "relaxed again when the gesture ends"
sent.clear()
h.start("flex", hold_s=2.8)
assert sorted(sent) == [(L, FIST), (R, FIST)]
h.start("point", hold_s=2.6)                              # a new gesture replaces the old one at once
assert sorted(sent[-2:]) == [(L, RELAXED), (R, POINT)], sent
h.relax()                                                 # she stopped talking: a held pose lets go
assert sent[-1] == (R, RELAXED)
n = len(sent)
h.relax()
h.tick()
assert len(sent) == n, "already relaxed: nothing sent"
# a gesture with no hand shape relaxes whatever was there, and is not an error
h.start("flex", hold_s=5.0)
assert h.start("crouch", hold_s=3.4) is False and h.start("teleport") is False and h.start(None) is False
assert sorted(sent[-2:]) == [(L, RELAXED), (R, RELAXED)]
# ... and does not push her next idle moment away (her idle pose runs every few seconds)
h, sent, clock = make_hands(seed=11)
sent.clear()
for _ in range(600):
    clock.t += 1.0
    if int(clock.t) % 7 == 0:
        h.start("cutesy_idle", hold_s=2.6)
    h.tick()
assert any(v == OPEN for _, v in sent), "idle life survives her idle pose"
print("set on start, relaxed on end, only changes sent OK")

# 4. Idle life: mostly relaxed, now and then one loose open hand for a few seconds. Never a fist.
h, sent, clock = make_hands(seed=11)
sent.clear()
open_time = total = 0.0
moments = []
STEP = 0.1
state = {L: 0, R: 0}
for _ in range(int(600 / STEP)):                           # ten idle minutes at 10 Hz
    clock.t += STEP
    before = len(sent)
    h.tick()
    for name, value in sent[before:]:
        if value != RELAXED:
            moments.append((clock.t, name, value))
        state[name] = value
    total += STEP
    if any(state.values()):
        open_time += STEP
values = {v for _, _, v in moments}
assert moments, "her fingers are not frozen"
assert values <= {OPEN}, f"idle shapes: {values}"
assert not values & {FIST, ROCK, GUN}
assert 6 <= len(moments) <= 40, f"{len(moments)} idle moments in ten minutes (small and rare)"
assert open_time / total < 0.25, f"mostly relaxed ({open_time / total:.0%} of the time not)"
assert {n for _, n, _ in moments} == {L, R}, "either hand"
assert len(sent) in (2 * len(moments), 2 * len(moments) - 1), "one message to open, one to relax: no chatter"
# the same seed gives the same life (the clock and the dice are passed in)
h2, sent2, clock2 = make_hands(seed=11)
sent2.clear()
for _ in range(int(600 / STEP)):
    clock2.t += STEP
    h2.tick()
assert sent2 == sent, "deterministic"
print(f"idle life OK ({len(moments)} moments in 10 min, {open_time / total:.0%} of the time)")

# 4b. Not while she is busy, and a file cannot make her idle with a fist
h, sent, clock = make_hands(seed=11)
sent.clear()
for _ in range(3000):
    clock.t += STEP
    h.tick(calm=False)
assert sent == [], "no finger fidgets while she talks or gestures"
rude = copy.deepcopy(data)
rude["hands"]["idle"]["shapes"] = ["fist", "gun", "rock", "open"]
assert hands.HandMap.from_data(rude).idle == (OPEN,)
rude["hands"]["idle"]["shapes"] = ["fist", "gun"]
h, sent, clock = make_hands(hands.HandMap.from_data(rude))
sent.clear()
for _ in range(3000):
    clock.t += STEP
    h.tick()
assert sent == [], "nothing allowed to idle with: she just stays relaxed"
# idle never interrupts a gesture
h, sent, clock = make_hands(seed=11)
sent.clear()
h.start("flex", hold_s=120.0)
for _ in range(1000):
    clock.t += STEP
    h.tick()
assert sorted(sent) == [(L, FIST), (R, FIST)], sent
print("idle rules OK")

# 5. No hand section / unknown avatar / flag off: nothing sent, no errors
no_hands = {k: v for k, v in data.items() if k != "hands"}
assert hands.HandMap.from_data(no_hands) is None and hands.HandMap.from_data(None) is None
assert hands.HandMap.from_data({"hands": {"shapes": {"relaxed": 0}}}) is None
h, sent, clock = make_hands(hand_map=None)
assert h.start("wave") is False
for _ in range(2000):
    clock.t += STEP
    h.tick()
h.relax()
assert sent == []
for word in ("false", "off", "0"):
    os.environ["VRCHAT_HANDS"] = word
    assert hands.enabled() is False
    h, sent, clock = make_hands()
    assert h.start("wave") is False
    for _ in range(2000):
        clock.t += STEP
        h.tick()
    h.relax()
    assert sent == [], (word, sent)
os.environ.pop("VRCHAT_HANDS")
assert hands.enabled() is True, "on by default"
print("no hand section and flag off send nothing OK")

# 6. Through osc.perform -> osc.set_param, VR and Desktop alike; never the old avatar's controls
_real_asyncio = asyncio


class _FastAsyncio:
    def __getattr__(self, name):
        return getattr(_real_asyncio, name)

    @staticmethod
    async def sleep(_s):
        await _real_asyncio.sleep(0)


osc_mod.asyncio = _FastAsyncio()


def make_osc(use_vr):
    sent = []
    osc = VRChatOSC(port=59999, use_vr=False)            # an unused local port; the client is replaced anyway
    osc.use_vr = use_vr
    osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
    osc.vr_tracker = types.SimpleNamespace(speaking=False, HOLD_POSES=("stare_smug", "blush", "headpat"),
                                           trigger_pose=lambda *a, **k: None, set_locomotion=lambda **k: None,
                                           reset_locomotion=lambda: None, end_hold_pose=lambda *a, **k: None)
    osc.set_avatar(None, data)
    sent.clear()
    return osc, sent


def hand_msgs(sent):
    return [(a.rsplit("/", 1)[-1], v) for a, v in sent if "/Luna/Hand" in a]


for use_vr in (True, False):
    osc, sent = make_osc(use_vr)
    asyncio.run(osc.perform("point"))
    assert hand_msgs(sent) == [("HandR", POINT)], hand_msgs(sent)
    osc.hands._clock = lambda: 1e9                       # long after the pose ended
    osc.tick_look()
    assert hand_msgs(sent)[-1] == ("HandR", RELAXED)
    osc, sent = make_osc(use_vr)
    asyncio.run(osc.perform("clap"))
    assert sorted(hand_msgs(sent)) == [("HandL", OPEN), ("HandR", OPEN)]
    osc.settle_look()                                     # the end of her reply lets a held pose go
    assert sorted(hand_msgs(sent)[-2:]) == [("HandL", RELAXED), ("HandR", RELAXED)]
print("through osc.perform OK")

# 7. Covered by the same stale-OSC-list notice as her face
sets, reads = luna_params(data)
assert L in sets and R in sets and "Luna/Face" in sets
lines = []
stale = AvatarProfile(avatar_id=LUNA_AVATAR_ID, name="LUNA", inputs={"Face/Cheek": "Bool"})
missing = ConfigWatch(say=lines.append, root=Path(tempfile.mkdtemp())).loaded(LUNA_AVATAR_ID, stale, data)
assert L in missing and R in missing and len(lines) == 1 and L in lines[0] and R in lines[0], lines
osc, sent = make_osc(True)
osc.set_avatar(stale, data)
sent.clear()
asyncio.run(osc.perform("wave"))
assert hand_msgs(sent) == [("HandR", OPEN)], "still sent while VRChat's list is stale"
print("stale OSC list covers her hands OK")

print("\nALL HAND TESTS PASSED")
