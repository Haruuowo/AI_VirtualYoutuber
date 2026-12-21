"""Mini-games (state kept in code, not the LLM) and body awareness: stuck / seated / falling (no VRChat)."""
import asyncio
import random
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat import games as g  # noqa: E402
from platforms.vrchat.skills import SKILLS  # noqa: E402

# 1. Requests
for text, want in [("let's play 20 questions", "20q"), ("Twenty Questions?", "20q"),
                   ("can we play would you rather", "wyr"), ("quiz me", "trivia"), ("let's do some trivia", "trivia"),
                   ("wanna play a game", "any"), ("stop the game", "stop"), ("ugh I give up", "stop"),
                   ("would you rather be a cat", None), ("that's a good question", None), ("nice game", None)]:
    assert g.detect_game_request(text) == want, (text, g.detect_game_request(text))
print("game requests OK")

# 2. 20 Questions: secret stays fixed, questions counted, a correct guess ends it
gm = g.GameManager(random.Random(3))
assert gm.note_for("how are you") is None and not gm.active
note = gm.note_for("let's play 20 questions")
secret = gm.session.secret
assert secret in g.SECRETS and secret in note and "NEVER say it" in note
n1, n2 = gm.note_for("is it alive?"), gm.note_for("is it bigger than a car?")
assert "question 1 of 20" in n1 and "question 2 of 20" in n2 and secret in n2
win = gm.note_for(f"hmm is it {secret}?")
assert "guessed it" in win and "after 2 questions" in win and not gm.active
print(f"20 questions OK (secret was {secret})")

# ...runs out after 20, gives up, or is abandoned
gm = g.GameManager(random.Random(1))
gm.note_for("twenty questions")
secret = gm.session.secret
notes = [gm.note_for("is it blue?") for _ in range(20)]
assert "Reveal it was" in notes[-1] and secret in notes[-1] and not gm.active
gm.note_for("twenty questions")
assert "tell them" in gm.note_for("i give up") and not gm.active
gm.note_for("twenty questions", now=1000.0)
assert gm.note_for("so anyway, nice weather", now=1000.0 + g.IDLE_TIMEOUT_S + 1) is None and not gm.active
print("20 questions endings OK")

# 3. Would You Rather: fixed number of rounds
gm = g.GameManager()
assert "first silly" in gm.note_for("let's play would you rather")
rounds = [gm.note_for("the first one") for _ in range(g.WYR_ROUNDS)]
assert "round 2 of 5" in rounds[0] and "last" in rounds[-1] and not gm.active
print("would you rather OK")

# 4. Trivia: answers are checked in code, score is exact, questions don't repeat
gm = g.GameManager(random.Random(7))
start = gm.note_for("quiz me")
score = 0
for k in range(g.TRIVIA_ROUNDS):
    q, answers = gm.session.question
    right = k % 2 == 0
    note = gm.note_for(f"uhh {answers[0]}" if right else "a banana")
    score += right
    assert ("RIGHT" in note) == right and (right or answers[0] in note), note
assert f"Final score {score} out of {g.TRIVIA_ROUNDS}" in note and not gm.active
print(f"trivia OK ({score}/{g.TRIVIA_ROUNDS})")

# 5. Switching games mid-way, and "wants a game" with none named
gm = g.GameManager()
gm.note_for("twenty questions")
assert "trivia" in gm.note_for("actually let's do some trivia") and gm.session.kind == "trivia"
assert "let them pick" in g.GameManager().note_for("wanna play a game?")
print("switching OK")


# ── Agent wiring ────────────────────────────────────────────────────────────
class Avatar:
    def __init__(self, **params):
        self.params = dict(params)
        self.live = True
    def alive(self, *_): return self.live
    def speed(self): return float(self.params.get("VelocityMagnitude", 0.0))
    def grounded(self): return bool(self.params.get("Grounded", True))
    def seated(self): return bool(self.params.get("Seated", False))


def make_luna(**params):
    luna = object.__new__(vl.LunaInVRChat)
    luna.use_vr, luna.avatar = True, Avatar(**params)
    luna.osc = types.SimpleNamespace(vr_tracker=types.SimpleNamespace(_loco_forward=0.0), drive_state=(0.0, 0.0))
    luna.is_seated, luna._stuck_until = False, 0.0
    luna._push_since = luna._air_since = None
    luna._last_unstick_ts = luna._last_fall_ts = 0.0
    luna._last_join, luna._last_person_seen_ts = ("", 0.0), time.time()
    luna.games = g.GameManager()
    luna.last_user_activity = time.time()
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": "roam"})
    return luna


# 6. Stuck: pushing forward but not moving for 0.8 s -> one 'stuck', then a cooldown
luna = make_luna(VelocityMagnitude=0.02, Grounded=True)
luna.osc.vr_tracker._loco_forward = 0.6
t0 = 1000.0
assert luna._body_sense_tick(t0) is None and luna._body_sense_tick(t0 + 0.5) is None
assert luna._body_sense_tick(t0 + 0.9) == "stuck"
assert luna._body_sense_tick(t0 + 2.0) is None and luna._body_sense_tick(t0 + 3.5) is None, "cooldown"
luna = make_luna(VelocityMagnitude=1.4)
luna.osc.vr_tracker._loco_forward = 0.6
assert all(luna._body_sense_tick(t0 + k * 0.2) is None for k in range(10)), "walking normally is not stuck"
luna = make_luna()  # no speed ever reported -> can't tell, so never claims stuck
luna.osc.vr_tracker._loco_forward = 0.6
assert all(luna._body_sense_tick(t0 + k * 0.2) is None for k in range(10))
print("stuck detection OK")

# 7. Seated: no walking skills, no following, the will knows
luna = make_luna(Seated=True, VelocityMagnitude=0.0)
luna._body_sense_tick(t0)
assert luna.is_seated and not luna._should_follow(time.time())
allowed = luna._allowed_skills("roam", time.time())
assert allowed and all(not SKILLS[n].moves for n in allowed), allowed
luna._recent_goals, luna.last_activity = [], time.time()
luna.world.other_players, luna.world.fresh_scene = (lambda: []), (lambda: None)
assert "sitting down" in luna._will_context("roam", time.time())
print("seated OK")

# 8. Falling: one reaction after 1.2 s in the air; a short hop doesn't count
luna = make_luna(Grounded=False, VelocityMagnitude=3.0)
assert luna._body_sense_tick(t0) is None and luna._body_sense_tick(t0 + 0.8) is None
assert luna._body_sense_tick(t0 + 1.4) == "fall" and luna._body_sense_tick(t0 + 2.0) is None
luna = make_luna(Grounded=False)
luna._body_sense_tick(t0)
luna.avatar.params["Grounded"] = True
assert luna._body_sense_tick(t0 + 0.5) is None and luna._air_since is None
print("falling OK")

# 9. Her will may offer a game only when someone is in view, none is running, and not too often
luna = make_luna()
assert "offer_game" in luna._allowed_skills("chill", time.time())
luna._last_person_seen_ts = time.time() - 30
assert "offer_game" not in luna._allowed_skills("chill", time.time())
luna._last_person_seen_ts = time.time()
luna.events, luna._will_spoke_ts = asyncio.PriorityQueue(), 0.0
asyncio.run(SKILLS["offer_game"].run(luna))
ev = luna.events.get_nowait()
assert ev.priority == vl.P_IDLE and "20 Questions" in ev.text
assert "offer_game" not in luna._allowed_skills("chill", time.time()), "not again for 10 minutes"
luna.games = None
assert "offer_game" not in luna._allowed_skills("chill", time.time()), "VRCHAT_GAMES=false"
print("game offer OK")
print("\nALL GAME + BODY SENSE CHECKS PASSED")
