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
from platforms.vrchat.touch import TouchReactor  # noqa: E402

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
    sense.on_change("Headpat", lambda n, v, o: got.append((n, v, o)))
    assert sense.start(asyncio.get_running_loop())
    assert not AvatarSense(port=PORT).start(asyncio.get_running_loop()), "busy port must fail softly"
    tx = SimpleUDPClient("127.0.0.1", PORT)
    try:
        # 1. Params stored, callbacks fire once per change (repeats ignored)
        tx.send_message("/avatar/parameters/VelocityMagnitude", 2.5)
        tx.send_message("/avatar/parameters/Seated", True)
        tx.send_message("/avatar/parameters/Grounded", False)
        for _ in range(3):
            tx.send_message("/avatar/parameters/Headpat", True)
        tx.send_message("/chatbox/input", ["not a param", True])
        assert await wait_for(lambda: sense.get("Grounded") is False and got)
        await asyncio.sleep(0.1)
        assert got == [("Headpat", True, None)], got
        assert sense.alive() and abs(sense.speed() - 2.5) < 1e-6 and sense.seated() and not sense.grounded()
        print("params + single edge callback OK")

        # 2. Luna's own set echoing back is ignored
        self_sets["Headpat"] = time.time()
        tx.send_message("/avatar/parameters/Headpat", False)
        assert await wait_for(lambda: sense.get("Headpat") is False)
        await asyncio.sleep(0.1)
        assert len(got) == 1 and sense.ignored_self == 1, (got, sense.ignored_self)
        print("self-trigger guard OK")
    finally:
        sense.stop()


asyncio.run(sense_checks())


# Stub Luna for the reactor
class OSC:
    def __init__(self):
        self.faces, self.restores = [], 0
        self._move_lock = asyncio.Lock()
        self.vr_tracker = types.SimpleNamespace(poses=[], touched=[])
        self.vr_tracker.trigger_pose = lambda a, d=2.8: self.vr_tracker.poses.append(a)
        self.vr_tracker.set_touched = lambda active, now=None: self.vr_tracker.touched.append(active)
    def apply_cutesy_smug_face(self, **face):
        self.faces.append(face)
    def restore_face(self):
        self.restores += 1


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
    # 3. Headpat: instant blush face + pose, one spoken prompt, cooldown, face restores
    luna = make_luna()
    r = TouchReactor(luna, face_hold_s=0.05, hold_escalate_s=10)
    r._on_param("Headpat", True, None)
    assert luna.osc.faces[-1]["blush"] == 1.0 and luna.osc.vr_tracker.poses == ["blush"]
    assert len(luna.prompts) == 1 and "leafygreeens is patting your head" in luna.prompts[0][0]
    assert luna.prompts[0][1] <= 6.0
    assert luna.osc.vr_tracker.touched == [True], "her body knows the hand is still on her head"
    r._on_param("Headpat", False, None)
    assert luna.osc.vr_tracker.touched == [True, False], "and knows when it lets go"
    r._on_param("Headpat", True, None)
    assert len(luna.prompts) == 1, "20 s cooldown per touch type"
    assert len(luna.osc.faces) == 2, "but the face still reacts every time"
    await asyncio.sleep(0.12)
    assert luna.osc.restores == 1, "face goes back once after the last touch"
    two = make_luna()                                      # two contacts at once: touched until both end
    r2 = TouchReactor(two, face_hold_s=0.05, hold_escalate_s=10)
    r2._on_param("Headpat", True, None)
    r2._on_param("Boop", True, None)
    r2._on_param("Headpat", False, None)
    assert two.osc.vr_tracker.touched[-1] is True, "one hand left, the other is still there"
    r2._on_param("Boop", False, None)
    assert two.osc.vr_tracker.touched[-1] is False
    wrong = make_luna(wrong=True)                          # the wrong account is logged in: hands off her body
    TouchReactor(wrong, face_hold_s=0.05, hold_escalate_s=10)._on_param("Headpat", True, None)
    assert wrong.osc.vr_tracker.touched == []
    assert luna.notes == [("leafygreeens", "gave Luna headpats")], luna.notes
    print("headpat reaction + cooldown + memory OK")

    # 4. Naming only when unambiguous; Kai is named but never saved as a friend note
    luna = make_luna(players=("leafygreeens", "sea biscuit"))
    TouchReactor(luna).on_start("Boop")
    assert "Someone (you can't tell who) just booped" in luna.prompts[0][0] and not luna.notes
    luna = make_luna(players=("DumAlcoholicPa3", "kairu!"))
    TouchReactor(luna).on_start("Slap")
    assert luna.prompts[0][0].startswith("[System: Kai just playfully slapped") and not luna.notes
    print("who-did-it OK")

    # 5. Wrong account: nothing at all
    luna = make_luna(wrong=True)
    TouchReactor(luna).on_start("Headpat")
    assert not luna.prompts and not luna.osc.faces
    print("wrong account silent OK")

    # 6. Long pat escalates once; quick pat doesn't
    luna = make_luna()
    r = TouchReactor(luna, hold_escalate_s=0.05, min_gap_s=0.0)
    r._on_param("Headpat", True, None)
    await asyncio.sleep(0.1)
    assert len(luna.prompts) == 2 and "for a while" in luna.prompts[1][0], luna.prompts
    luna = make_luna()
    r = TouchReactor(luna, hold_escalate_s=0.05, min_gap_s=0.0)
    r._on_param("Headpat", 1.0, None)
    r._on_param("Headpat", 0.0, None)
    await asyncio.sleep(0.1)
    assert len(luna.prompts) == 1
    print("long pat escalation OK")

    # 7. Three boops in 5 s -> "keeps booping" line
    luna = make_luna()
    r = TouchReactor(luna, min_gap_s=0.0)
    t = time.time()
    for k in range(3):
        r.on_start("Boop", now=t + k)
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
