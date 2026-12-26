"""Luna's will: goal picking, skill running, interruption and gates (no VRChat, no network)."""
import asyncio
import os
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from luna.brain import AIHandler  # noqa: E402
from platforms.vrchat import skills as sk  # noqa: E402

os.environ["VRCHAT_WILL_LLM"] = "true"      # this suite is about the LLM goal pick (default: initiative.py)
for _key in ("VRCHAT_INITIATIVE_BUDGET", "VRCHAT_INITIATIVE_PER_HOUR", "VRCHAT_INITIATIVE_GAP_S"):
    os.environ.pop(_key, None)

# 1. pick_goal parses the model's JSON and rejects anything unusable
ai = object.__new__(AIHandler)
ai.session_mood = "bouncy, witty, and cheeky"
choices = {"chill": "stay", "explore": "wander"}
for raw, want in [
    ('{"goal": "explore", "talk": true}', ("explore", True)),
    ('<think>hmm</think> sure! {"goal":"chill","talk":false}', ("chill", False)),
    ('{"goal": "fly_to_the_moon", "talk": true}', (None, False)),
    ("I think she should explore", (None, False)),
]:
    ai._call_llm = lambda messages, max_tokens=60, temperature=0.8, r=raw: r
    assert ai.pick_goal("ctx", choices) == want, (raw, ai.pick_goal("ctx", choices))


def boom(*a, **k):
    raise RuntimeError("429 rate_limit")


ai._call_llm = boom
assert ai.pick_goal("ctx", choices) == (None, False)
print("pick_goal parsing OK")


# Stub agent
class OSC:
    def __init__(self, slow=0.0):
        self.done = []; self.stops = 0; self.slow = slow
    async def perform(self, action):
        await asyncio.sleep(self.slow)
        self.done.append(action)
    async def turn(self, speed, duration):
        await asyncio.sleep(self.slow)
        self.done.append("turn")
    def stop_drive(self):
        self.stops += 1


def make_luna(goal=None, talk=False, mode="roam", slow=0.0):
    luna = object.__new__(vl.LunaInVRChat)
    luna.autonomy_enabled, luna.speaking, luna.busy = True, False, False
    luna.events = asyncio.PriorityQueue()
    luna.last_user_activity = 0.0
    luna.last_activity = time.time() - 60
    luna._last_join, luna._recent_goals, luna._will_spoke_ts = ("", 0.0), [], 0.0
    luna._last_person_seen_ts = time.time()
    luna.osc = OSC(slow)
    luna.approached = []
    async def approach_until(stop_hr, timeout=4.0):
        luna.approached.append(stop_hr)
    luna.approach_until = approach_until
    async def facing_wall():
        return False
    luna.facing_wall = facing_wall
    state = {"mode": mode, "last_action": None}
    luna.world = types.SimpleNamespace(
        wrong_account=lambda: False, snapshot=lambda: dict(state), other_players=lambda: ["leafygreeens"],
        fresh_scene=lambda: None, record_action=lambda a: None,
        set_behavior=lambda m, a=None: state.update(mode=m))
    luna.picker_calls = []
    def pick_goal(ctx, ch):
        luna.picker_calls.append((ctx, dict(ch)))
        return goal, talk
    luna.ai = types.SimpleNamespace(pick_goal=pick_goal, session_mood="bouncy, witty, and cheeky")
    return luna


async def main():
    # 2. A valid goal runs the right skill
    luna = make_luna("show_off")
    assert await luna._will_step() == "show_off"
    assert luna.osc.done and luna.osc.done[0] in sk._SHOW_OFF_BY_MOOD["bouncy"], luna.osc.done
    ctx = luna.picker_calls[0][0]
    assert "leafygreeens" in ctx and "Someone is in view" in ctx, ctx
    print("valid goal runs skill OK")

    # 3. Unusable answer -> random fallback from the allowed skills
    luna = make_luna(None)
    goal = await luna._will_step()
    assert goal in sk.SKILLS and goal != "greet_newcomer", goal
    print("fallback OK")

    # 4. Gates: speaking, busy queue, someone talked recently, wrong account
    for setup in (lambda l: setattr(l, "speaking", True),
                  lambda l: l.events.put_nowait(vl.LunaEvent(priority=vl.P_CHAT, text="hi")),
                  lambda l: setattr(l, "last_user_activity", time.time() - 5),
                  lambda l: setattr(l.world, "wrong_account", lambda: True)):
        luna = make_luna("explore")
        setup(luna)
        assert await luna._will_step() is None and not luna.picker_calls
    assert await make_luna("explore", mode="follow")._will_step() is None
    print("gates OK")

    # 5. Chill mode only offers stay-in-place skills
    luna = make_luna("chill", mode="chill")
    await luna._will_step()
    offered = set(luna.picker_calls[0][1])
    assert offered == {n for n, s in sk.SKILLS.items() if not s.moves} - {"greet_newcomer", "offer_game"}, offered
    print("chill limits goals OK")

    # 6. Someone talking mid-skill cancels it fast and stops the sticks
    luna = make_luna("explore", slow=5.0)
    task = asyncio.create_task(luna._will_step())
    await asyncio.sleep(0.15)
    t0 = time.monotonic()
    luna.events.put_nowait(vl.LunaEvent(priority=vl.P_CHAT, text="luna come here"))
    goal = await task
    assert goal == "explore" and time.monotonic() - t0 < 0.3, time.monotonic() - t0
    assert luna.osc.stops >= 1 and luna.osc.done == []
    print("interrupt OK")

    # 7. A join -> greet_newcomer without asking the LLM
    luna = make_luna("explore")
    luna._last_join = ("sea biscuit", time.time())
    assert await luna._will_step() == "greet_newcomer"
    assert not luna.picker_calls and luna.approached and "wave" in luna.osc.done
    assert luna._last_join[0] == ""
    print("join -> greet_newcomer OK")

    # 8. talk=true queues one short idle line; mind_loop then stays quiet for a while
    luna = make_luna("chill", talk=True)
    await luna._will_step()
    ev = luna.events.get_nowait()
    assert ev.priority == vl.P_IDLE and ev.ttl <= 6.0 and "decided on your own" in ev.text
    assert time.time() - luna._will_spoke_ts < 1.0
    print("talk OK")

    # 9. follow_for_a_while restores the previous mode afterwards
    luna = make_luna()
    orig = sk.asyncio.sleep
    async def fast_sleep(s):
        await orig(0)
    sk.asyncio.sleep = fast_sleep
    try:
        await sk._follow_for_a_while(luna)
    finally:
        sk.asyncio.sleep = orig
    assert luna.world.snapshot()["mode"] == "roam"
    print("follow_for_a_while restores mode OK")

asyncio.run(main())
print("\nALL AUTONOMY CHECKS PASSED")


# ── Stay engaged: no wandering off / looking around while someone is hanging out with her ──
import os  # noqa: E402
from platforms.vrchat.skills import engaged_skills  # noqa: E402

ALL = ["approach_person", "follow_for_a_while", "look_for_people", "explore", "chill", "show_off"]
assert engaged_skills(ALL, seen_ago_s=0.5, talked_ago_s=20) == ["chill", "show_off"], \
    "person in view, in a conversation: stay, and no walking up to them either (she is with them)"
assert engaged_skills(ALL, seen_ago_s=0.5, talked_ago_s=600) == \
    ["approach_person", "follow_for_a_while", "chill", "show_off"], "someone in view, nobody talking: she may walk up"
assert "explore" not in engaged_skills(ALL, seen_ago_s=60, talked_ago_s=30) and \
    "look_for_people" in engaged_skills(ALL, seen_ago_s=60, talked_ago_s=30), "talked recently, out of view: may look"
assert engaged_skills(ALL, seen_ago_s=60, talked_ago_s=600) == ALL, "alone and quiet: free to wander"
WALKS = ("approach_person", "follow_for_a_while", "greet_newcomer")
MORE = ALL + ["greet_newcomer"]
talking = engaged_skills(MORE, seen_ago_s=60, talked_ago_s=30)
assert not any(w in talking for w in WALKS), "in a conversation she does not start walking up to / following people"
close = engaged_skills(MORE, seen_ago_s=60, talked_ago_s=600, near_m=1.1)
assert close == ["chill", "show_off"], f"someone's head within reach of her sensors: she is with them already ({close})"
assert engaged_skills(MORE, seen_ago_s=60, talked_ago_s=600, near_m=None) == MORE
assert engaged_skills(MORE, seen_ago_s=60, talked_ago_s=600, near_m=2.9) == MORE, "nobody close: free to go and find people"

luna2 = object.__new__(vl.LunaInVRChat)
luna2._last_join, luna2.games, luna2.is_seated = ("", 0.0), None, False
now2 = time.time()
luna2._last_person_seen_ts, luna2.last_user_activity = now2 - 0.5, now2 - 20
assert "explore" not in luna2._allowed_skills("roam", now2) and "look_for_people" not in luna2._allowed_skills("roam", now2)
os.environ["VRCHAT_STAY_ENGAGED"] = "false"
assert "explore" in luna2._allowed_skills("roam", now2), "flag off: old behaviour"
os.environ.pop("VRCHAT_STAY_ENGAGED")
print("stay engaged OK")
