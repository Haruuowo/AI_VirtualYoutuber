"""
Offline checks for eyes that focus on the person in front of her (platforms/vrchat/eye_focus.py).
Run: python tests/test_vrchat_eye_focus.py     (no VRChat, no OSC, no API calls)
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
for key in [k for k in os.environ if k.startswith("VRCHAT_")]:
    os.environ.pop(key)

from platforms.vrchat import eye_focus as ef
from platforms.vrchat import radar_face as rf
from platforms.vrchat import vrchat_luna as vl
from platforms.vrchat.osc import VRChatOSC

T0 = 1000.0
PAIR, FOCUS, LIDS = "/tracking/eye/LeftRightPitchYaw", "/tracking/eye/CenterPitchYawDist", "/tracking/eye/EyesClosedAmount"


def flag(on):
    os.environ.pop("VRCHAT_EYE_FOCUS", None)
    if on is not None:
        os.environ["VRCHAT_EYE_FOCUS"] = on


class Sender:
    def __init__(self): self.sent = []
    def send_message(self, address, value): self.sent.append((address, value))


def osc():
    o = object.__new__(VRChatOSC)
    o.client = Sender()
    return o


def sent(**k):
    o = osc()
    o.set_eyes(**k)
    return o.client.sent


# ── 1. Switched off (the default): the very messages she sends today ─────────────────────────────
old = [(PAIR, [6.0, -7.5, 6.0, -7.5]), (LIDS, 0.12)]
for value in (None, "false", "nonsense"):
    flag(value)
    assert not ef.enabled()
    assert sent(pitch=6.0, yaw=-7.5, closed=0.12) == old
    assert sent(pitch=6.0, yaw=-7.5, closed=0.12, dist=0.8) == old, "off: a distance changes nothing"
    assert ef.focus(0.8) == {}
print("off = today's messages OK")

# ── 2. Switched on: one centre direction plus metres, in VRChat's own signs ──────────────────────
flag("true")
assert sent(pitch=6.0, yaw=-7.5, closed=0.12) == old, "no distance: today's messages"
for bad in (None, float("nan"), float("inf"), 0.0, -1.0, True, "1"):
    assert sent(pitch=6.0, yaw=-7.5, closed=0.12, dist=bad) == old, bad
    assert ef.focus(bad) == {}, bad
got = sent(pitch=6.0, yaw=-7.5, closed=0.12, dist=1.4)
# set_eyes callers mean + = up; VRChat's documentation: positive pitch is down, positive yaw is right
assert got == [(FOCUS, [-6.0, -7.5, 1.4]), (LIDS, 0.12)], got
assert all(type(v) is float for v in got[0][1])
assert sent(pitch=0.0, yaw=0.0, dist=0.2)[0][1][2] == 0.5, "never closer than half a metre: no crossed eyes"
assert sent(dist=2)[0][1][2] == 2.0
for d in (None, 1.0):
    assert sum(a.startswith("/tracking/eye/") and a != LIDS for a, _v in sent(dist=d)) == 1, "one eye address per update"
print("on: the focused message OK")


# ── 3. How far away is the person she looks at? ─────────────────────────────────────────────────
def fix(dist, yaw=0.0, sure=True):
    return types.SimpleNamespace(distance=dist, yaw_deg=yaw, sure=sure)


def luna(radar=None, look=None, tape=None, bearing=0.0, glancing=False, who=1):
    me = types.SimpleNamespace(use_vr=True, _look=look, _target_bearing=lambda: bearing / rf.UNITS_DEG)
    me.osc = types.SimpleNamespace(vr_tracker=types.SimpleNamespace(head_yaw=lambda: 0.0))
    me.radar_face = types.SimpleNamespace(read=lambda: radar)
    me.personal_space = types.SimpleNamespace(distance=lambda now: tape)
    me.group_gaze = types.SimpleNamespace(glancing=glancing)
    me.person_tracker = types.SimpleNamespace(locked_id=who)
    return me


whole = types.SimpleNamespace(whole=True, floor_m=3.0)
part = types.SimpleNamespace(whole=False, floor_m=9.0)
assert ef.person(luna(radar=fix(0.9), look=whole, tape=2.0), T0) == {"dist": 0.9}, "her head sensors know best"
assert ef.person(luna(radar=fix(0.9, yaw=60.0), look=whole), T0) == {"dist": 3.0}, "that head is not who she looks at"
assert ef.person(luna(radar=fix(0.9, yaw=60.0), bearing=55.0), T0) == {"dist": 0.9}
assert ef.person(luna(radar=fix(0.9, sure=False), tape=2.0), T0) == {"dist": 2.0}
assert ef.person(luna(look=part, tape=2.0), T0) == {"dist": 2.0}, "half a body says nothing by the floor line"
assert ef.person(luna(), T0) == {} and ef.person(luna(look=part), T0) == {}
assert ef.person(luna(radar=fix(0.9), glancing=True), T0) == {}, "a glance at somebody else"
bare = types.SimpleNamespace(use_vr=False, _target_bearing=lambda: 0.0, osc=None)
assert ef.person(bare, T0) == {}, "nothing to go by"
broken = luna(radar=fix(0.9))
broken._target_bearing = lambda: 1 / 0
assert ef.person(broken, T0) == {}, "never breaks her gaze"

# one missed reading does not flip her eyes between the two messages; another person or a glance does
me = luna(radar=fix(0.9))
assert ef.person(me, T0) == {"dist": 0.9}
me.radar_face = None
assert ef.person(me, T0 + 1.0) == {"dist": 0.9}
assert ef.person(me, T0 + ef.HOLD_S + 0.1) == {}, "held from the reading, not from the last use"
me = luna(radar=fix(0.9))
ef.person(me, T0)
me.radar_face, me.person_tracker.locked_id = None, 2
assert ef.person(me, T0 + 0.3) == {}
flag(None)
touched = luna(radar=fix(0.9))
touched._target_bearing = lambda: 1 / 0
assert ef.person(touched, T0) == {} and not hasattr(touched, "_eye_focus"), "off: nothing is even read"
print("the distance she uses OK")


# ── 4. The two places that aim her eyes at a person ──────────────────────────────────────────────
def seen(on):
    """Her real _on_target_seen up to the eyes, with the real set_eyes."""
    flag(on)
    me = luna(radar=fix(1.2), bearing=10.0)
    o = osc()
    o.vr_tracker = types.SimpleNamespace(head_yaw=lambda: 0.0, looking_away=lambda: False,
                                         nudge_gaze=lambda *a, **k: None)
    o.stop_drive = lambda: None
    me.osc, me.thinking, me._cap_head_extra = o, False, (0.0, 0.0)
    me._ema_ox, me._ema_oy, me._ema_hr = 0.3, -0.5, 0.6
    me._approaching, me._approach_goal, me.group_gaze = True, None, None

    class Done(Exception):
        pass

    def stop(*a):
        raise Done
    o.vr_tracker.set_reach_target = stop            # the next thing after the eyes and neck
    try:
        vl.LunaInVRChat._on_target_seen(me, T0)
    except Done:
        pass
    return o.client.sent


assert seen(None) == [(PAIR, [6.0, 4.5, 6.0, 4.5]), (LIDS, 0.12)]
assert seen("true") == [(FOCUS, [-6.0, 4.5, 1.2]), (LIDS, 0.12)], "someone above her: up is minus for VRChat"


def steering(on):
    """Her real radar_face.steer while her sensors turn her to a head on her right."""
    flag(on)
    near = types.SimpleNamespace(distance=0.3, yaw_deg=90.0, pitch_deg=10.0, sure=True)
    o = osc()
    o.stop_drive = lambda: None
    o._move_lock = types.SimpleNamespace(locked=lambda: False)
    o.vr_tracker = types.SimpleNamespace(head_yaw=lambda: 0.0, looking_away=lambda: False,
                                         set_gaze_target=lambda *a: None)
    face = types.SimpleNamespace(read=lambda: near, update=lambda *a, **k: None, news=lambda: [],
                                 steering=lambda: True, bearing_deg=90.0, pitch_deg=10.0)
    me = types.SimpleNamespace(radar_face=face, osc=o, use_vr=True, thinking=False,
                               world=types.SimpleNamespace(snapshot=lambda: {"players": ["A"]}))
    assert rf.steer(me, T0, False) is True
    return o.client.sent


assert steering(None) == [(PAIR, [5.0, 18.0, 5.0, 18.0]), (LIDS, 0.12)]
assert steering("true") == [(FOCUS, [-5.0, 18.0, 0.5]), (LIDS, 0.12)]


# looking at nobody (thinking, nobody there): today's messages even when it is on
def thinking():
    o = osc()
    o.vr_tracker = types.SimpleNamespace(set_thinking=lambda on: None, think_side=1.0)
    vl.LunaInVRChat._set_thinking(types.SimpleNamespace(thinking=False, osc=o), True)
    return o.client.sent


flag("true")
assert thinking() == [(PAIR, [9.0, -12.0, 9.0, -12.0]), (LIDS, 0.10)]
flag(None)
print("wired into her gaze OK")
print("ALL EYE FOCUS TESTS PASSED")
