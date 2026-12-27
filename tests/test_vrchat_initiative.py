"""Her initiative on scraps: goals picked without an LLM request, and one small budget for every line
she says on her own (the will's comment, the idle thought, the game offer).
Offline: no VRChat, audio or API calls."""
import asyncio
import contextlib
import io
import os
import random
import sys
import time
import types
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import luna  # noqa: E402,F401  (loads the owner's .env: the keys under test are popped AFTER this)
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from luna import console_view, gemini_backup  # noqa: E402
from luna.brain import AIHandler  # noqa: E402
from platforms.vrchat import initiative as ini  # noqa: E402
from platforms.vrchat import skills as sk  # noqa: E402

KEYS = ("VRCHAT_WILL_LLM", "VRCHAT_INITIATIVE_BUDGET", "VRCHAT_INITIATIVE_PER_HOUR",
        "VRCHAT_INITIATIVE_GAP_S", "VRCHAT_INITIATIVE_BACKUP_REST_S", "VRCHAT_STAY_ENGAGED",
        "LUNA_GEMINI_BACKUP", "GEMINI_CHAT_MODEL")
for key in KEYS:
    os.environ.pop(key, None)

T0 = 1_000_000.0
S = ini.Situation


def said(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = fn()
    return out, buf.getvalue()


# ── 1. defaults: her own pick, a budget of 6 lines an hour at least 4 minutes apart ──
assert ini.llm_pick_enabled() is False, "the LLM goal pick must be opt-in"
assert ini.budget_enabled() is True
b = ini.Budget()
assert (b.per_hour, b.min_gap_s) == (6, 240.0), (b.per_hour, b.min_gap_s)
os.environ["VRCHAT_WILL_LLM"] = "true"
assert ini.llm_pick_enabled() is True
os.environ.pop("VRCHAT_WILL_LLM")
print("defaults OK")

# ── 2. the goal picker: pure, only from what is allowed, fits the situation ──
ALONE = ["approach_person", "follow_for_a_while", "look_for_people", "explore", "chill", "show_off"]
WITH = ["follow_for_a_while", "chill", "show_off", "offer_game", "approach_person"]


def share(names, sit, goal):
    w = ini.weights(names, sit)
    return w[goal] / sum(w.values())


w = ini.weights(ALONE, S())
assert set(w) == set(ALONE) and all(v > 0 for v in w.values()), w
assert ini.pick_goal([], S()) is None
assert ini.pick_goal(["chill"], S(recent=("chill", "chill", "chill"))) == "chill", "the only goal left is still done"
assert ini.pick_goal(["some_new_skill"], S()) == "some_new_skill", "a skill this module has never heard of"
for seed in range(20):
    assert ini.pick_goal(ALONE, S(), random.Random(seed)) in ALONE
# she does not repeat herself: what she just did is unlikely, what she did a while ago less so
fresh = ini.weights(ALONE, S())["explore"]
just = ini.weights(ALONE, S(recent=("chill", "explore")))["explore"]
older = ini.weights(ALONE, S(recent=("explore", "chill", "show_off")))["explore"]
assert just < fresh * 0.3 and just < older < fresh, (just, older, fresh)
# company gets a show, an empty room does not
alone = S(seen_ago_s=600.0, quiet_s=600.0)
company = S(near=True, seen_ago_s=0.2, quiet_s=200.0)
assert share(ALONE, company, "show_off") > 2 * share(ALONE, alone, "show_off")
assert share(ALONE, alone, "follow_for_a_while") < 0.03, "tagging along behind nobody"
# someone was here a moment ago: she looks for them first
w = ini.weights(ALONE, S(seen_ago_s=20.0, quiet_s=60.0))
assert max(w, key=w.get) == "look_for_people", w
# her session mood colours it
assert (share(WITH, S(near=True, mood="bouncy and a bit chaotic"), "show_off")
        > share(WITH, S(near=True, mood="chill and a little sarcastic"), "show_off"))
assert (share(WITH, S(near=True, mood="chill and a little sarcastic"), "chill")
        > share(WITH, S(near=True, mood="bouncy and a bit chaotic"), "chill"))
# the longer nothing has happened, the more restless she gets
assert (share(ALONE, S(seen_ago_s=900.0, quiet_s=900.0), "explore")
        > share(ALONE, S(seen_ago_s=900.0, quiet_s=10.0), "explore"))
# told to chill: staying put is the favourite
assert share(["chill", "show_off"], S(mode="chill"), "chill") > 0.5
# the stare prank: a surprise, not a habit, and never announced
PRANK = WITH + ["stare_prank"]
assert 0.03 < share(PRANK, company, "stare_prank") < 0.2, share(PRANK, company, "stare_prank")
assert (share(PRANK, S(near=True, mood="playful and teasing"), "stare_prank")
        > share(PRANK, S(near=True, mood="chill and a little sarcastic"), "stare_prank"))
assert (share(PRANK, S(near=True, recent=("stare_prank",)), "stare_prank")
        < 0.3 * share(PRANK, S(near=True), "stare_prank"))
assert not any(ini.wants_to_comment("stare_prank", company, random.Random(i)) for i in range(200))
assert {k: v for k, v in ini.weights(PRANK, company).items() if k != "stare_prank"} == ini.weights(WITH, company), \
    "her other goals weigh what they did"
print("goal weights OK")

# varied and natural, not a fixed cycle
rng, recent, seq = random.Random(7), (), []
for _ in range(400):
    goal = ini.pick_goal(ALONE, S(seen_ago_s=600.0, quiet_s=300.0, recent=recent), rng)
    seq.append(goal)
    recent = (recent + (goal,))[-3:]
counts = Counter(seq)
assert len(counts) >= 4 and max(counts.values()) < 0.5 * len(seq), counts
assert sum(a == c for a, c in zip(seq, seq[1:])) < 0.1 * len(seq), "she repeats herself"
after = defaultdict(set)
for a, c in zip(seq, seq[1:]):
    after[a].add(c)
assert all(len(after[g]) >= 3 for g, n in counts.items() if n >= 10), dict(after)   # no A -> B -> A -> B
rng2 = random.Random(7)
assert ini.pick_goal(ALONE, S(seen_ago_s=600.0, quiet_s=300.0), rng2) == seq[0], "same dice, same pick"
print("goal variety OK")

# whether she would like to say something about it (the budget decides whether she may)
rng = random.Random(3)


def rate(goal, sit, n=3000):
    return sum(ini.wants_to_comment(goal, sit, rng) for _ in range(n)) / n


assert 0.05 < rate("explore", S()) < 0.5
assert rate("chill", S()) < rate("show_off", S(near=True))
assert rate("offer_game", S()) == 0.0 and rate("greet_newcomer", S()) == 0.0, "those speak for themselves"
assert rate("explore", S(recent=("chill", "explore"))) < rate("explore", S(recent=("chill",)))
print("wish to comment OK")

# ── 3. the budget ──
b = ini.Budget()
assert b.refusal(T0) is None and b.used(T0) == 0
b.spend(T0, random.Random(1))
assert b.used(T0 + 1) == 1
assert b.refusal(T0 + 239) == ini.TOO_SOON, "two lines of her own less than 4 minutes apart"
assert b.used(T0 + 3601) == 0, "a line is forgotten after an hour"

# asked every 30 s for three hours: never more than 6 in any hour, never closer than 4 minutes,
# spread out rather than six in a row and then nothing
for seed in range(6):
    b, rng, spent, t = ini.Budget(), random.Random(seed), [], T0
    while t < T0 + 3 * 3600:
        if b.refusal(t) is None:
            b.spend(t, rng)
            spent.append(t)
        t += 30.0
    gaps = [c - a for a, c in zip(spent, spent[1:])]
    assert min(gaps) >= 240.0, (seed, min(gaps))
    for s in spent:
        assert sum(1 for x in spent if s <= x < s + 3600.0) <= 6, (seed, "more than 6 lines in an hour")
    assert 12 <= len(spent) <= 18, (seed, len(spent))
    assert max(gaps) <= 3600.0 - 5 * 240.0 + 30.0, (seed, max(gaps))
    assert len(set(round(g) for g in gaps)) > len(gaps) // 2, "evenly ticking, not natural"
print("6 an hour, 4 minutes apart OK")

# her own numbers, and nonsense keeps the defaults
os.environ["VRCHAT_INITIATIVE_PER_HOUR"] = "2"
os.environ["VRCHAT_INITIATIVE_GAP_S"] = "60"
b = ini.Budget()
assert (b.per_hour, b.min_gap_s) == (2, 60.0)
b.spend(T0, random.Random(1))
b.spend(T0 + 1000, random.Random(1))
assert b.refusal(T0 + 3000) == ini.HOUR_FULL
assert b.refusal(T0 + 1000 + 3541) is None, "the first line is over an hour old and the pause has passed"
os.environ["VRCHAT_INITIATIVE_PER_HOUR"] = "lots"
os.environ["VRCHAT_INITIATIVE_GAP_S"] = "-5"
b = ini.Budget()
assert (b.per_hour, b.min_gap_s) == (6, 240.0), (b.per_hour, b.min_gap_s)
# 0 lines an hour: she never speaks unprompted
os.environ["VRCHAT_INITIATIVE_PER_HOUR"] = "0"
os.environ.pop("VRCHAT_INITIATIVE_GAP_S")
b = ini.Budget()
assert b.refusal(T0) == ini.OFF and b.refusal(T0 + 99999) == ini.OFF
os.environ.pop("VRCHAT_INITIATIVE_PER_HOUR")
# a brain with nothing to spare: no line, and nothing counted
b = ini.Budget()
assert b.refusal(T0, low=ini.BACKUP) == ini.BACKUP and b.used(T0) == 0
assert b.refusal(T0, low=ini.SPARE) == ini.SPARE
# the off switch: as before this module (every wish is a request)
os.environ["VRCHAT_INITIATIVE_BUDGET"] = "false"
b = ini.Budget()
for i in range(20):
    assert b.refusal(T0 + i, low=ini.BACKUP) is None
    b.spend(T0 + i)
os.environ.pop("VRCHAT_INITIATIVE_BUDGET")
print("budget switches OK")

# ── 4. is her brain on a backup? ──
ai = types.SimpleNamespace(provider="groq", model="a", primary_model="a", _primary_retry_at=0.0, groq_out_at=0.0)
assert ini.brain_low(ai, T0) is None
ai.groq_out_at = T0 - 10
assert ini.brain_low(ai, T0) == ini.BACKUP
ai.groq_out_at = T0 - 3601
assert ini.brain_low(ai, T0) is None, "after an hour without news she may try Groq once"
os.environ["VRCHAT_INITIATIVE_BACKUP_REST_S"] = "0"
assert ini.brain_low(ai, T0) == ini.BACKUP, "0: quiet until Groq has answered somebody again"
os.environ.pop("VRCHAT_INITIATIVE_BACKUP_REST_S")
ai.groq_out_at = 0.0
ai.model, ai._primary_retry_at = "b", T0 + 300
assert ini.brain_low(ai, T0) == ini.SPARE, "her main model is used up: the spare ones are for people"
assert ini.brain_low(ai, T0 + 301) is None
assert ini.brain_low(types.SimpleNamespace(provider="ollama", model="x"), T0) is None
assert ini.brain_low(object(), T0) is None and ini.brain_low(None, T0) is None


# the real brain says so itself: all Groq pools refuse -> out; Groq answers again -> back
class RateLimited(Exception):
    def __str__(self):
        return "Error code: 429 - rate_limit reached"


class FakeGroq:
    def __init__(self):
        self.down = True
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, stream=False, **kw):
        if self.down:
            raise RateLimited()
        ns = types.SimpleNamespace
        if stream:
            return iter([ns(choices=[ns(delta=ns(content="[emo:happy] Back again."), finish_reason=None)]),
                         ns(choices=[ns(delta=ns(content=""), finish_reason="stop")])])
        return ns(choices=[ns(message=ns(content="plain answer"), finish_reason="stop")])


class Resp:
    status_code, text = 200, ""

    def json(self):
        return {"candidates": [{"content": {"parts": [{"text": "[emo:happy] From the backup."}]},
                                "finishReason": "STOP"}]}


os.environ["GEMINI_API_KEY"] = "test-key-123456"
MESSAGES = [{"role": "system", "content": "be Luna"}, {"role": "user", "content": "[Kai]: hi"}]
for call in (lambda a: a._call_llm(MESSAGES, max_tokens=60),
             lambda a: a._stream_llm(MESSAGES, lambda text, emo: None)):
    gemini_backup.reset()
    gemini_backup.set_transport(lambda url, json=None, headers=None, timeout=None: Resp())
    real = object.__new__(AIHandler)
    real.provider, real.model, real.primary_model, real._primary_retry_at = "groq", "model-a", "model-a", 0.0
    real.client = FakeGroq()
    assert ini.brain_low(real, time.time()) is None
    out, _ = said(lambda: call(real))
    assert out and "backup" in out, out
    assert ini.brain_low(real, time.time()) == ini.BACKUP, "every Groq pool refused: she is on a backup"
    real.client.down = False
    out, _ = said(lambda: call(real))
    assert out and "backup" not in out, out
    assert ini.brain_low(real, time.time()) is None, "Groq answered again"
gemini_backup.reset()
print("brain on a backup OK")

# ── 5. what the console shows ──
KIND = console_view.kind
assert KIND("[will] goal=explore (her own pick)") == "detail", "goal lines are chatter"
assert KIND("[will] explore -> interrupted") == "detail"
b = ini.Budget()
b.spend(T0, random.Random(1))
line = b.spent_line(T0, "an idle thought")
assert line.startswith("[initiative]") and "1 of 6" in line and "idle thought" in line, line
assert KIND(line) == "other", "what a line of her own costs is shown"
# the everyday reason (too soon) is chatter, and not on every try
soon = b.skip_line(T0 + 30, "an idle thought", ini.TOO_SOON)
assert soon and KIND(soon) == "detail" and "1 of 6" in soon, soon
assert b.skip_line(T0 + 60, "an idle thought", ini.TOO_SOON) is None
assert b.skip_line(T0 + 30 + 601, "an idle thought", ini.TOO_SOON)
# the rare reasons are shown, once in a while
low = b.skip_line(T0 + 60, "a word about what she is doing", ini.BACKUP)
assert low and KIND(low) == "other" and "backup" in low.lower() and "1 of 6" in low, low
assert b.skip_line(T0 + 600, "an idle thought", ini.BACKUP) is None
assert b.skip_line(T0 + 60 + 1801, "an idle thought", ini.BACKUP)
full = b.skip_line(T0 + 90, "an idle thought", ini.HOUR_FULL)
assert full and KIND(full) == "other" and "hour" in full, full
spare = b.skip_line(T0 + 90, "an idle thought", ini.SPARE)
assert spare and KIND(spare) == "other", spare
off = b.skip_line(T0 + 90, "an idle thought", ini.OFF)
assert off and "VRCHAT_INITIATIVE_PER_HOUR" in off
assert b.skip_line(T0 + 90 + 99999, "an idle thought", ini.OFF) is None, "her owner's own choice: said once"
print("console lines OK")


# ── 6. wired into her loops (a stand-in body: no VRChat) ──
class OSC:
    def __init__(self):
        self.done, self.stops = [], 0

    async def perform(self, action):
        self.done.append(action)

    async def turn(self, speed, duration):
        self.done.append("turn")

    def stop_drive(self):
        self.stops += 1


def make_luna(goal="show_off", talk=True, mode="roam"):
    me = object.__new__(vl.LunaInVRChat)
    me.autonomy_enabled, me.speaking, me.busy = True, False, False
    me.events = asyncio.PriorityQueue()
    me.last_user_activity = 0.0
    me.last_activity = time.time() - 600
    me._last_join, me._recent_goals, me._will_spoke_ts = ("", 0.0), [], 0.0
    me._last_person_seen_ts = time.time()
    me.osc = OSC()

    async def approach_until(stop_hr, timeout=4.0):
        me.osc.done.append("approach")
    me.approach_until = approach_until

    async def facing_wall():
        return False
    me.facing_wall = facing_wall
    state = {"mode": mode, "last_action": None}
    me.world = types.SimpleNamespace(
        wrong_account=lambda: False, snapshot=lambda: dict(state), other_players=lambda: ["leafygreeens"],
        fresh_scene=lambda: None, record_action=lambda a: None,
        set_behavior=lambda m, a=None: state.update(mode=m))
    me.picker_calls = []

    def pick_goal(ctx, ch):
        me.picker_calls.append((ctx, dict(ch)))
        return goal, talk
    me.ai = types.SimpleNamespace(pick_goal=pick_goal, session_mood="bouncy and a bit chaotic", provider="groq",
                                  model="a", primary_model="a", _primary_retry_at=0.0, groq_out_at=0.0)
    me.args = types.SimpleNamespace(think_every=30)
    me.looks = 0

    async def make_thought():
        me.looks += 1
        return "[System: Things went quiet. Say one thing.]", None
    me._make_autonomous_prompt = make_thought
    return me


async def run_mind_loop(me, spins=12):
    """Lets her mind loop go round a few times, then stops it."""
    orig, n = asyncio.sleep, [0]

    async def counted(_s):
        n[0] += 1
        if n[0] > spins:
            raise asyncio.CancelledError()
        await orig(0)
    asyncio.sleep = counted
    try:
        await me.mind_loop()
    except asyncio.CancelledError:
        pass
    finally:
        asyncio.sleep = orig


async def wiring():
    orig_sleep, orig_wants = asyncio.sleep, ini.wants_to_comment

    async def fast(_s):
        await orig_sleep(0)
    asyncio.sleep = fast            # skills wait between moves; none of that needs real time here
    try:
        # a) by default the goal is her own pick: the LLM is never asked, and she varies
        ini.wants_to_comment = lambda *a, **k: False
        me, seen = make_luna(), []
        for _ in range(12):
            me._last_person_seen_ts = time.time()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                seen.append(await me._will_step())
        assert not me.picker_calls, "a goal cost an LLM request"
        assert set(seen) <= set(sk.SKILLS) - {"greet_newcomer", "offer_game"} and len(set(seen)) >= 2, seen
        assert me.osc.done and me.events.empty()
        assert "[will] goal=" in buf.getvalue()
        print("her own goal pick, no LLM request OK")

        # b) VRCHAT_WILL_LLM=true brings the LLM pick back
        os.environ["VRCHAT_WILL_LLM"] = "true"
        me = make_luna("show_off", talk=False)
        with contextlib.redirect_stdout(io.StringIO()):
            assert await me._will_step() == "show_off"
        assert len(me.picker_calls) == 1
        os.environ.pop("VRCHAT_WILL_LLM")
        print("LLM pick on request OK")

        # c) a word about her goal: queued, and counted only when the LLM is about to be asked
        ini.wants_to_comment = lambda *a, **k: True
        me = make_luna()
        with contextlib.redirect_stdout(io.StringIO()):
            goal = await me._will_step()
        ev = me.events.get_nowait()
        assert ev.priority == vl.P_IDLE and ev.ttl <= 6.0 and ev.make is not None
        assert "decided on your own" in ev.text and sk.SKILLS[goal].description in ev.text
        budget = ini.budget_of(me)
        assert budget.used(time.time()) == 0, "a line nobody has asked the LLM for yet"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            text, action = await ev.make()
        assert text == ev.text and action is None and budget.used(time.time()) == 1
        assert "[initiative]" in buf.getvalue() and "1 of 6" in buf.getvalue(), buf.getvalue()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            assert await ev.make() == (None, None), "the same slot spent twice"
        assert buf.getvalue().startswith("[will] kept") and "[initiative]" not in buf.getvalue(), buf.getvalue()
        # too soon for another one: she still does the goal, silently
        done_before = len(me.osc.done)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            for _ in range(3):
                assert await me._will_step() in sk.SKILLS
        assert me.events.empty() and len(me.osc.done) > done_before and budget.used(time.time()) == 1
        assert "[initiative]" not in buf.getvalue(), "the everyday skip is not shown in her console"
        assert "to herself" not in buf.getvalue(), "the same reason on every try"
        print("comment within the budget OK")

        # d) her brain is on a backup: the body goal happens, not a word, one visible notice
        me = make_luna()
        me.ai.groq_out_at = time.time() - 5
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            goals = [await me._will_step() for _ in range(3)]
            await run_mind_loop(me)
        assert all(g in sk.SKILLS for g in goals) and me.osc.done
        assert me.events.empty() and me.looks == 0 and ini.budget_of(me).used(time.time()) == 0
        notices = [ln for ln in buf.getvalue().splitlines() if ln.startswith("[initiative]")]
        assert len(notices) == 1 and "backup" in notices[0].lower(), buf.getvalue()
        print("silent on a backup OK")

        # e) the idle thought draws on the same budget
        me = make_luna()
        with contextlib.redirect_stdout(io.StringIO()):
            await run_mind_loop(me)
        ev = me.events.get_nowait()
        assert me.events.empty() and ev.priority == vl.P_IDLE and ev.make is not None
        assert me.looks == 0 and ini.budget_of(me).used(time.time()) == 0
        with contextlib.redirect_stdout(io.StringIO()):
            text, _ = await ev.make()
        assert text and me.looks == 1 and ini.budget_of(me).used(time.time()) == 1
        with contextlib.redirect_stdout(io.StringIO()):
            await run_mind_loop(me)             # the hour's pause is on: no thought is even queued
            assert await me._will_step() in sk.SKILLS   # and no comment on her goal either
        assert me.events.empty() and me.looks == 1
        # a thought that comes to nothing costs nothing
        me = make_luna()

        async def nothing():
            return None, None
        make = ini.charged(me, "an idle thought", make=nothing)
        assert await make() == (None, None) and ini.budget_of(me).used(time.time()) == 0
        print("idle thought on the same budget OK")

        # f) the game offer is a line of her own too
        me = make_luna()
        me.games = types.SimpleNamespace(may_offer=lambda now, every_s=600.0: True, last_offer_ts=0.0)
        assert "offer_game" in me._allowed_skills("roam", time.time())
        with contextlib.redirect_stdout(io.StringIO()):
            await sk._offer_game(me)
        assert not me.events.empty() and ini.budget_of(me).used(time.time()) == 1
        assert "offer_game" not in me._allowed_skills("roam", time.time()), "an offer she cannot afford"
        print("game offer on the same budget OK")
    finally:
        asyncio.sleep, ini.wants_to_comment = orig_sleep, orig_wants


asyncio.run(wiring())
print("\nALL INITIATIVE TESTS PASSED")
