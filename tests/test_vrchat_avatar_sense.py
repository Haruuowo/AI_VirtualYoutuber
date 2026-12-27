"""Feel touch: real OSC packets into AvatarSense, then Luna's touch reactions (no VRChat, no network)."""
import asyncio
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pythonosc.udp_client import SimpleUDPClient  # noqa: E402

import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat.avatar_sense import AvatarSense, contact_active  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, load_avatar_data, touch_sensors  # noqa: E402
from platforms.vrchat.face import Face, FaceMap  # noqa: E402
from platforms.vrchat.touch import TOUCHES, TouchReactor, split_kind  # noqa: E402

PORT = 19473

# 0. Contact thresholds: bools as-is, float proximity with hysteresis
assert contact_active(True, False) and not contact_active(0, True)
assert not contact_active(0.2, False) and contact_active(0.4, False)
assert contact_active(0.2, True) and not contact_active(0.05, True)
print("contact thresholds OK")


async def wait_for(cond, timeout=1.5):
    t0 = time.monotonic()
    while not cond():
        if time.monotonic() - t0 > timeout:
            return False
        await asyncio.sleep(0.01)
    return True


async def sense_checks():
    self_sets = {}
    sense = AvatarSense(port=PORT, self_set_ts=self_sets, debug=False)
    got = []
    sense.on_change("Contact/Head", lambda n, v, o: got.append((n, v, o)))
    assert sense.start(asyncio.get_running_loop())
    assert not AvatarSense(port=PORT).start(asyncio.get_running_loop()), "busy port must fail softly"
    tx = SimpleUDPClient("127.0.0.1", PORT)
    try:
        # 1. Params stored, callbacks fire once per change (repeats ignored)
        tx.send_message("/avatar/parameters/VelocityMagnitude", 2.5)
        tx.send_message("/avatar/parameters/Seated", True)
        tx.send_message("/avatar/parameters/Grounded", False)
        for _ in range(3):
            tx.send_message("/avatar/parameters/Contact/Head", True)
        tx.send_message("/chatbox/input", ["not a param", True])
        assert await wait_for(lambda: sense.get("Grounded") is False and got)
        await asyncio.sleep(0.1)
        assert got == [("Contact/Head", True, None)], got
        assert sense.alive() and abs(sense.speed() - 2.5) < 1e-6 and sense.seated() and not sense.grounded()
        print("params + single edge callback OK")

        # 2. Luna's own set echoing back is ignored
        self_sets["Contact/Head"] = time.time()
        tx.send_message("/avatar/parameters/Contact/Head", False)
        assert await wait_for(lambda: sense.get("Contact/Head") is False)
        await asyncio.sleep(0.1)
        assert len(got) == 1 and sense.ignored_self == 1, (got, sense.ignored_self)
        print("self-trigger guard OK")
    finally:
        sense.stop()


asyncio.run(sense_checks())


# Stub Luna for the reactor
class OSC:
    def __init__(self):
        self.faces = []
        self._move_lock = asyncio.Lock()
        self.vr_tracker = types.SimpleNamespace(poses=[], touched=[])
        self.vr_tracker.trigger_pose = lambda a, d=2.8: self.vr_tracker.poses.append(a)
        self.vr_tracker.set_touched = lambda active, now=None: self.vr_tracker.touched.append(active)
    def apply_emotion_face(self, emotion, hold_s=None, force=False):
        self.faces.append((emotion, hold_s, force))


# Which avatar parameter is which kind of touch comes from the avatar's own file, not from code
SENSORS = {"Contact/Head": "headpat", "Contact/Nose": "boop", "Contact/Cheek": "slap"}
HEAD, NOSE, CHEEK = SENSORS


def reactor(luna, **kw):
    r = TouchReactor(luna, **kw)
    r.set_sensors(SENSORS)
    return r


def make_luna(players=("leafygreeens",), wrong=False):
    luna = types.SimpleNamespace(use_vr=True, osc=OSC(), prompts=[], notes=[])
    state = {"players": list(players), "world": "The Black Cat"}
    luna.world = types.SimpleNamespace(
        snapshot=lambda: dict(state), is_self=lambda n: n.lower() == "kairu!",
        wrong_account=lambda: wrong, is_host_account=lambda n: n == "DumAlcoholicPa3",
        display_name=lambda n: "Kai" if n == "DumAlcoholicPa3" else n)
    luna.enqueue_prompt = lambda text, ttl=6.0, tag="luna": luna.prompts.append((text, ttl, tag))
    luna.ai = types.SimpleNamespace(long_term_memory=types.SimpleNamespace(
        remember_friend=lambda name, world="", note="": luna.notes.append((name, note))))
    return luna


async def reactor_checks():
    # 3. Headpat: instant soft face (a moment that ends by itself) + pose, one spoken prompt, cooldown
    luna = make_luna()
    r = reactor(luna, face_hold_s=0.05, hold_escalate_s=10)
    r._on_param(HEAD, True, None)
    assert luna.osc.faces[-1] == ("soft", 0.05, True) and luna.osc.vr_tracker.poses == ["blush"]
    assert len(luna.prompts) == 1 and "leafygreeens is patting your head" in luna.prompts[0][0]
    assert luna.prompts[0][1] <= 6.0
    assert luna.osc.vr_tracker.touched == [True], "her body knows the hand is still on her head"
    r._on_param(HEAD, False, None)
    assert luna.osc.vr_tracker.touched == [True, False], "and knows when it lets go"
    r._on_param(HEAD, True, None)
    assert len(luna.prompts) == 1, "20 s cooldown per touch type"
    assert len(luna.osc.faces) == 2, "but the face still reacts every time"
    two = make_luna()                                      # two contacts at once: touched until both end
    r2 = reactor(two, face_hold_s=0.05, hold_escalate_s=10)
    r2._on_param(HEAD, True, None)
    r2._on_param(NOSE, True, None)
    r2._on_param(HEAD, False, None)
    assert two.osc.vr_tracker.touched[-1] is True, "one hand left, the other is still there"
    r2._on_param(NOSE, False, None)
    assert two.osc.vr_tracker.touched[-1] is False
    wrong = make_luna(wrong=True)                          # the wrong account is logged in: hands off her body
    reactor(wrong, face_hold_s=0.05, hold_escalate_s=10)._on_param(HEAD, True, None)
    assert wrong.osc.vr_tracker.touched == []
    assert luna.notes == [("leafygreeens", "gave Luna headpats")], luna.notes
    print("headpat reaction + cooldown + memory OK")

    # 3b. The touch face on her real avatar: it shows every time and goes back to the normal face
    fmap = FaceMap.from_data(load_avatar_data(LUNA_AVATAR_ID))
    sent, clock = [], [50.0]
    face = Face(lambda n, v: sent.append((n, v)), clock=lambda: clock[0])
    face.use(fmap)
    luna = make_luna()
    luna.osc.apply_emotion_face = lambda e, hold_s=None, force=False: face.show(e, hold_s=hold_s, force=force)
    luna.osc.apply_touch_face = lambda names, hold_s=None: any(face.gesture(n, hold_s=hold_s, firm=True) for n in names)
    r = reactor(luna, face_hold_s=3.0)
    soft = {look.face for look in fmap.actions["touch_headpat"]}      # her own faces for a head pat (28 Dec)
    assert soft and 0 not in soft and fmap.faces["Pat_Happy"] in soft, "the touch face is never her plain normal face"
    assert 0 not in {look.face for look in fmap.emotions["soft"]}, "nor is the face of an avatar that names no touch face"
    for _ in range(2):                                     # patted twice in a row
        r._on_param(HEAD, True, None)
        r._on_param(HEAD, False, None)
        assert face._face in soft and not face._on, "a soft face at every pat, and no blush (Kai, 28 Dec)"
        clock[0] += 1.0
    clock[0] += 1.5
    face.tick()
    assert face._face in soft, "the moment lasts face_hold_s from the LAST pat"
    clock[0] += 1.0
    face.tick()
    assert face._face == 0 and not face._on and ("Face/Cheek", True) not in sent, "back to her normal face"
    for kind in TOUCHES.values():
        assert kind.emotion in fmap.emotions, f"touch '{kind.name}' asks for a face she has"
    print("touch face is a moment OK")

    # 3b2. A gentle pat on a cheek (28 Dec): it has to rest there, a slap or a boop goes first, and the eye on
    #      that side squeezes shut. Her real avatar: two cheek sensors that name their side.
    assert split_kind("cheek_l") == ("cheek", "l") and split_kind("Cheek_R") == ("cheek", "r")
    assert split_kind("headpat") == ("headpat", "") and split_kind("tickle_l") == ("tickle_l", "")
    hers = touch_sensors(load_avatar_data(LUNA_AVATAR_ID))
    CL, CR = "Touch/CheekL", "Touch/CheekR"
    assert hers[CL] == "cheek_l" and hers[CR] == "cheek_r"
    sent, clock = [], [80.0]
    face = Face(lambda n, v: sent.append((n, v)), clock=lambda: clock[0])
    face.use(fmap)
    luna = make_luna()
    luna.osc.apply_emotion_face = lambda e, hold_s=None, force=False: face.show(e, hold_s=hold_s, force=force)
    luna.osc.apply_touch_face = lambda names, hold_s=None: any(face.gesture(n, hold_s=hold_s, firm=True) for n in names)
    r = TouchReactor(luna, face_hold_s=3.0, min_gap_s=0.0)
    r.set_sensors(hers)
    r._on_param(CL, True, None)
    assert luna.prompts == [] and face._face == 0, "a hand that only just arrived is not a pat yet"
    started = r._active_since[CL]
    r.settle(CL, started, now=started + 0.4)
    assert face._face == fmap.faces["Cheek_L"], "her left eye squeezes shut"
    assert len(luna.prompts) == 1 and "patting your cheek" in luna.prompts[0][0], luna.prompts
    assert luna.osc.vr_tracker.poses == [], "no arm pose: the hand is at her face"
    assert luna.notes == [("leafygreeens", "patted Luna's cheek")], luna.notes
    r._on_param(CR, True, None)                            # the other hand joins: both cheeks squished
    r.settle(CR, r._active_since[CR], now=started + 1.0)
    assert face._face == fmap.faces["><_Hau"], "both cheeks at once"
    r._on_param(CL, False, None); r._on_param(CR, False, None)
    r._on_param(CR, True, None)
    r.settle(CR, r._active_since[CR], now=started + 3.0)
    assert face._face == fmap.faces["Cheek_R"], "and her right eye for her right cheek"
    r._on_param(CR, False, None)
    # a brush: the hand is gone before it settled
    luna2 = make_luna()
    r2 = TouchReactor(luna2, min_gap_s=0.0)
    r2.set_sensors(hers)
    r2._on_param(CL, True, None)
    t0 = r2._active_since[CL]
    r2._on_param(CL, False, None)
    r2.settle(CL, t0, now=t0 + 0.4)
    assert luna2.prompts == [] and luna2.osc.faces == [], "a brush past her cheek is nothing"
    # a slap passes her cheek sensor too: the slap is the reaction, the cheek stays out of it
    r2._on_param(CL, True, None)
    t1 = r2._active_since[CL]
    r2._on_param("Touch/Slap", True, None)
    r2.settle(CL, t1, now=time.time() + 0.4)
    assert [f[0] for f in luna2.osc.faces] == ["annoyed"] and len(luna2.prompts) == 1 and "slapped" in luna2.prompts[0][0]
    # an avatar file that names no face for the touch: the touch's emotion, as before
    luna3 = make_luna()
    r3 = TouchReactor(luna3, min_gap_s=0.0)
    r3.set_sensors({"Contact/Cheek": "cheek"})
    r3._on_param("Contact/Cheek", True, None)
    r3.settle("Contact/Cheek", r3._active_since["Contact/Cheek"])
    assert luna3.osc.faces[-1][0] == "soft" and luna3.osc.vr_tracker.poses == []
    print("cheek pat OK")

    # 3c. Sensors come from the avatar file: hers has four, each a kind she knows a reaction for,
    #     and a reactor that was given none does nothing
    hers = touch_sensors(load_avatar_data(LUNA_AVATAR_ID))
    assert {split_kind(v)[0] for v in hers.values()} == {"headpat", "boop", "slap", "hug", "cheek"} <= set(TOUCHES), hers
    luna = make_luna()
    bare = TouchReactor(luna)
    for name in ("Headpat", "Boop", "Slap", HEAD):
        bare._on_param(name, True, None)
        bare.on_start(name)
    assert not luna.prompts and not luna.osc.faces and luna.osc.vr_tracker.touched == []

    class Sense:
        def __init__(self):
            self.hooks = []

        def on_change(self, name, cb):
            self.hooks.append(name)

    sense = Sense()
    bare.attach(sense)
    assert sense.hooks == [], "no sensors on this avatar: nothing to listen for"
    bare.set_sensors(SENSORS)                              # she switches to an avatar that has them
    assert sorted(sense.hooks) == sorted(SENSORS)
    bare.set_sensors(SENSORS)
    assert len(sense.hooks) == 3, "the same sensor is never hooked twice"
    bare._on_param(HEAD, True, None)
    assert len(luna.prompts) == 1
    bare.set_sensors({"Contact/Hair": "headpat", "Contact/Odd": "tickle"})   # and to another avatar
    assert bare.sensors == {"Contact/Hair": "headpat"}, "an unknown kind of touch is ignored"
    bare._on_param(NOSE, True, None)                        # the previous avatar's sensor: ignored
    assert len(luna.prompts) == 1 and "Contact/Hair" in sense.hooks
    print("touch sensors from the avatar file OK")

    # 4. Naming only when unambiguous; Kai is named but never saved as a friend note
    luna = make_luna(players=("leafygreeens", "sea biscuit"))
    reactor(luna).on_start(NOSE)
    assert "Someone (you can't tell who) just booped" in luna.prompts[0][0] and not luna.notes
    luna = make_luna(players=("DumAlcoholicPa3", "kairu!"))
    reactor(luna).on_start(CHEEK)
    assert luna.prompts[0][0].startswith("[System: Kai just playfully slapped") and not luna.notes
    print("who-did-it OK")

    # 5. Wrong account: nothing at all
    luna = make_luna(wrong=True)
    reactor(luna).on_start(HEAD)
    assert not luna.prompts and not luna.osc.faces
    print("wrong account silent OK")

    # 6. Long pat escalates once; quick pat doesn't
    luna = make_luna()
    r = reactor(luna, hold_escalate_s=0.05, min_gap_s=0.0)
    r._on_param(HEAD, True, None)
    await asyncio.sleep(0.1)
    assert len(luna.prompts) == 2 and "for a while" in luna.prompts[1][0], luna.prompts
    luna = make_luna()
    r = reactor(luna, hold_escalate_s=0.05, min_gap_s=0.0)
    r._on_param(HEAD, 1.0, None)
    r._on_param(HEAD, 0.0, None)
    await asyncio.sleep(0.1)
    assert len(luna.prompts) == 1
    print("long pat escalation OK")

    # 7. Three boops in 5 s -> "keeps booping" line
    luna = make_luna()
    r = reactor(luna, min_gap_s=0.0)
    t = time.time()
    for k in range(3):
        r.on_start(NOSE, now=t + k)
    assert len(luna.prompts) == 2 and "keeps booping" in luna.prompts[1][0], luna.prompts
    print("repeat boop escalation OK")

    # 8. Real agent: enqueue_prompt builds a P_EVENT prompt; the will stays put after a touch
    agent = object.__new__(vl.LunaInVRChat)
    agent.events = asyncio.PriorityQueue()
    agent.enqueue_prompt("[System: hi]", ttl=6.0, tag="luna (touch:boop)")
    ev = agent.events.get_nowait()
    assert ev.priority == vl.P_EVENT and ev.kind == "prompt" and ev.ttl == 6.0
    agent.touch = types.SimpleNamespace(last_touch_ts=time.time())
    agent.autonomy_enabled, agent._last_join = True, ("", 0.0)
    assert await agent._will_step() is None
    print("agent wiring OK")


asyncio.run(reactor_checks())
print("\nALL AVATAR SENSE CHECKS PASSED")
