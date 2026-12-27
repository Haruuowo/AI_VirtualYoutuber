"""Rock-paper-scissors with her real hand (platforms/vrchat/rps.py). No VRChat, no OSC, no audio, no API calls."""
import asyncio
import os
import random
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for k in ("VRCHAT_RPS", "VRCHAT_GAMES", "VRCHAT_HANDS", "VRCHAT_AVATAR_ANIMS", "VRCHAT_CROWD"):
    os.environ.pop(k, None)
os.environ["VRCHAT_UNITY_CLIPS"] = "false"
import platforms.vrchat.osc as osc_mod  # noqa: E402
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from luna.brain import VALID_ACTIONS  # noqa: E402
from platforms.vrchat import games as g  # noqa: E402
from platforms.vrchat import hands, natural_motion, rps, skills  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, load_avatar_data  # noqa: E402

RELAXED, FIST, OPEN, PEACE = 0, 1, 2, 4
SHAPE = {"rock": FIST, "paper": OPEN, "scissors": PEACE}

# 1. Asking for it (recognised in Python: the prompt knows nothing about this game)
for line in ["let's play rock paper scissors", "Rock, paper, scissors!", "rock-paper-scissors?", "play rps", "RPS?",
             "Luna, wanna do rock paper scissors with me", "paper scissors rock", "can we play R.P.S.",
             "how about a game of rock paper scissors", "why don't we play rock paper scissors"]:
    assert rps.wants_match(line), line
for line in ["I played rock paper scissors yesterday", "I don't want to play rock paper scissors", "who invented rock paper scissors",
             "I love rock music", "the paper is on the desk", "I used to play rock paper scissors with my brother",
             "no more rock paper scissors", "my rock paper scissors poster fell down", "wanna play a game", "", "corpse"]:
    assert not rps.wants_match(line), line
print("asking OK")

# 2. Hearing their throw, in many phrasings, and not in other talk
for line, want in [("rock", "rock"), ("Paper!", "paper"), ("scissors.", "scissors"), ("Scissor", "scissors"),
                   ("I had rock", "rock"), ("mine was paper", "paper"), ("I threw scissors", "scissors"),
                   ("uh, I went with paper", "paper"), ("haha I got rock too", "rock"), ("I've got scissors, Luna", "scissors"),
                   ("no wait, paper", "paper"), ("rock and you had paper", "rock"), ("it's paper this time", "paper"),
                   ("rock, paper, scissors, shoot! Rock!", "rock"), ("rock paper scissors paper", "paper"),
                   ("okay so I chose rock because I always do", "rock"), ("Rock. No, scissors.", "scissors"),
                   ("oh my god I picked paper", "paper")]:
    assert rps.hear_throw(line) == want, (line, rps.hear_throw(line))
for line in ["I love rock music", "you rock", "I got paper cuts yesterday", "this paper is due tomorrow", "rock paper scissors",
             "not rock", "I didn't have rock", "is it paper?", "what beats rock", "rocket", "you threw paper",
             "I had rock climbing today", "can you pass me the scissors", "nice weather", "", "did you have rock"]:
    assert rps.hear_throw(line) is None, (line, rps.hear_throw(line))
for line in ["stop", "okay stop", "stop the game", "I'm done", "I don't want to play anymore", "let's stop playing", "quit it",
             "no more rock paper scissors", "I give up", "that's enough"]:
    assert rps.wants_stop(line), line
for line in ["I had rock", "the bus stop is over there", "I'm done with my homework", "enough about that, how are you", "rock"]:
    assert not rps.wants_stop(line), line
print("hearing OK")

# 3. All nine outcomes
WINS = {("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")}
for mine in rps.THROWS:
    for theirs in rps.THROWS:
        want = 0 if mine == theirs else 1 if (mine, theirs) in WINS else -1
        assert rps.judge(mine, theirs) == want, (mine, theirs)
print("nine outcomes OK")


# ── A whole game through her real respond(), with only her voice and the model faked ───────────────────
class Client:
    def __init__(self, *_a):
        self.sent = []

    def send_message(self, address, value):
        self.sent.append((address, value))


osc_mod.SimpleUDPClient = Client      # nothing here can reach a real port


class Dice:
    """Throws what the test says; takes the first of anything else."""
    def __init__(self, *throws):
        self.throws, self.drawn = list(throws), 0

    def choice(self, seq):
        if tuple(seq) == rps.THROWS:
            self.drawn += 1
            return self.throws.pop(0)
        return seq[0]


def make_luna(*throws, use_vr=False):
    luna = object.__new__(vl.LunaInVRChat)
    osc = osc_mod.VRChatOSC(use_vr=False)
    osc.use_vr = use_vr                 # the pose thread is never started: poses are computed by hand below
    osc.set_avatar(None, load_avatar_data(LUNA_AVATAR_ID))
    luna.osc, luna.use_vr, luna.vision, luna.crowd = osc, use_vr, None, None
    luna.world = types.SimpleNamespace(set_behavior=lambda *a: None, record_action=lambda a: None)
    luna.games = g.GameManager(Dice(*throws))
    luna._recent_self, luna._heard_lines = [], []
    luna.log, luna.prompts, luna.during = [], [], None

    async def speak(text, action=None, tag="luna", emotion="neutral", timing=None, allow_roam_action=False):
        for part in vl._SENTENCE_SPLIT_RE.split(text):
            luna._remember_self_sentence(part)
        match = luna.games.rps.match
        luna.log.append((text, action, match.pick if match else None, luna.games.rng.drawn))
        await osc.perform(action or "cutesy_idle")
        if luna.during:
            luna.during(text)
        osc.settle_look()               # what the real speaker does when a reply ends
    luna._speak_and_move = speak

    async def generate(prompt, user, action=None, **kw):
        luna.prompts.append(prompt)
        await osc.perform(action or "cutesy_idle")
        osc.settle_look()
    luna._generate_and_speak = generate
    return luna


def hand(luna):
    vals = [v for a, v in luna.osc.client._client.sent if a == "/avatar/parameters/Luna/HandR"]
    return vals[-1]


def say(luna, text, user="Mika", **timing):
    del luna.log[:], luna.prompts[:]
    asyncio.run(luna.respond(user, text, timing))
    return [t for t, *_ in luna.log]


# 4. The pick is locked before the countdown starts, and nothing tells it before the reveal
for pick in rps.THROWS:
    luna = make_luna(pick, "rock")
    lines = say(luna, "let's play rock paper scissors")
    assert len(lines) == 2 and luna.prompts == [], (lines, luna.prompts)
    (count, a1, pick1, drawn1), (reveal, a2, pick2, drawn2) = luna.log
    assert drawn1 == drawn2 == 1 and pick1 == pick2 == pick, "drawn once, before the first word of the countdown"
    assert count.endswith("Rock, paper, scissors...") and a1 == "rps_ready", "the countdown looks the same for every pick"
    assert a2 == f"rps_{pick}" and pick in reveal.lower() and reveal.endswith("?")
    assert not (set(rps.THROWS) - {pick}) & set(vl._word_set(reveal)), reveal
a, b = (make_luna(p) for p in ("rock", "paper"))
assert say(a, "play rps")[0] == say(b, "play rps")[0], "her countdown does not depend on the pick"
print("pick locked before the countdown OK")

# 5. Best of three: score in Python, the last line worded by the brain from facts
luna = make_luna("paper", "scissors", "rock", "rock")
say(luna, "rock paper scissors?")
lines = say(luna, "I had rock")                                   # paper beats rock: 1-0
assert "covers" in lines[0] and "One to zero, me ahead" in lines[0] and "scissors..." in lines[0], lines
assert luna.prompts == [] and luna.games.active
lines = say(luna, "scissors")                                     # tie: nobody scores
assert "One to zero, me ahead" in lines[0] and (luna.games.rps.match.hers, luna.games.rps.match.theirs) == (1, 0), lines
lines = say(luna, "mine was paper")                               # their paper beats her rock: 1-1
assert "One all" in lines[0], lines
assert say(luna, "scissors!") == [] and len(luna.prompts) == 1     # her rock beats scissors: 2-1
note = luna.prompts[0]
assert "You threw rock, they threw scissors" in note and "you 2, them 1" in note and "YOU won" in note, note
assert not luna.games.active and luna.games.rps.match is None
assert not say(luna, "rock") and "[Game" not in luna.prompts[0], "the game is over: just talk"
# they win: she is a good sport
luna = make_luna("rock", "rock")
say(luna, "play rps")
say(luna, "paper")
say(luna, "paper")
assert "THEY won" in luna.prompts[0] and "you 0, them 2" in luna.prompts[0] and "good sport" in luna.prompts[0]
# a reply dropped before her first sound comes back once with the same facts (reply_guard.py)
say(luna, "paper haha", restarted=True)
assert "THEY won" in luna.prompts[0] and not luna.games.active
# one more, straight after
luna.games.rng.throws += ["rock"]
assert len(say(luna, "rematch!")) == 2 and luna.games.active
print("best of three OK")

# 6. Stopping: at once, also in the middle of the countdown
luna = make_luna("rock", "paper")
say(luna, "play rps")
say(luna, "paper")
lines = say(luna, "okay stop the game")
assert len(lines) == 1 and "One to zero for you" in lines[0] and not luna.games.active and hand(luna) == RELAXED, lines
luna = make_luna("rock")
luna.during = lambda text: luna._heard_lines.append((time.time(), "Mika", "wait stop"))
lines = say(luna, "play rps")
assert len(lines) == 1 and "scissors..." in lines[0] and hand(luna) == RELAXED, "no throw after they said stop"
luna.during = None
assert len(say(luna, "wait stop")) == 1 and not luna.games.active and luna.prompts == []
luna = make_luna("rock")
luna.during = lambda text: luna._heard_lines.append((time.time(), "Mika", "stop talking"))
assert len(say(luna, "play rps")) == 1 and not luna.games.active, "told to be quiet: the conductor answers that"
print("stop OK")

# 7. Quiet: the game is over by itself, without a word
luna = make_luna("rock", "paper")
say(luna, "play rps")
assert luna.games.active
luna.games.rps.match.last_ts -= rps.WAIT_S + 1
assert not luna.games.active and luna.games.may_offer(time.time()), "nothing keeps thinking a game is on"
assert say(luna, "rock") == [] and "[Game" not in luna.prompts[0]
print("timeout OK")

# 8. Ordinary talk comes first: answered normally, and the second such line ends the game
luna = make_luna("rock", "paper")
say(luna, "play rps")
assert say(luna, "hey what world is this") == [] and "You threw rock" in luna.prompts[0] and luna.games.active
assert say(luna, "it looks kinda like a beach") == [] and "[Game" not in luna.prompts[0] and not luna.games.active
# only the one she plays with throws; someone else can talk, or be told to wait for their turn
luna = make_luna("rock", "paper")
say(luna, "play rps")
assert say(luna, "paper", user="Sora") == [] and "[Game" not in luna.prompts[0]
assert say(luna, "let's play rock paper scissors", user="Sora") == [] and "next" in luna.prompts[0] and luna.games.active
assert say(luna, "paper", user=vl.LunaInVRChat.UNKNOWN_SPEAKER), "a voice she could not name may be them"
# switching games
luna = make_luna("rock", "paper", "scissors")
say(luna, "play rps")
say(luna, "let's do some trivia")
assert "trivia" in luna.prompts[0] and luna.games.session.kind == "trivia" and luna.games.rps.match is None
say(luna, "actually let's play rock paper scissors")
assert luna.games.session is None and luna.games.rps.match is not None
print("talk, other players, other games OK")

# 9. Her hand: a fist for the countdown, then the throw, held after her line has ended, then released
data = load_avatar_data(LUNA_AVATAR_ID)
hmap = hands.HandMap.from_data(data)
assert hmap.throws == {"rps_ready": (0, FIST), "rps_rock": (0, FIST), "rps_paper": (0, OPEN), "rps_scissors": (0, PEACE)}
assert not set(hmap.throws) & (VALID_ACTIONS | set(hmap.actions)), "not something the brain can ask for"
for pick in rps.THROWS:
    luna = make_luna(pick, use_vr=True)
    clock = [time.monotonic()]
    luna.osc.hands._clock = lambda: clock[0]
    say(luna, "play rps")
    sent = [v for a, v in luna.osc.client._client.sent if a == "/avatar/parameters/Luna/HandR"]
    assert sent == [RELAXED, FIST, SHAPE[pick]] or (pick == "rock" and sent == [RELAXED, FIST]), (pick, sent)
    assert rps.showing(luna), "her small idle poses wait"
    hold = osc_mod.POSE_SECONDS[f"rps_{pick}"]
    assert 4.0 <= hold <= 8.0
    clock[0] += hold - 0.5
    luna.osc.tick_look()
    assert hand(luna) == SHAPE[pick], "still up"
    clock[0] += 0.6
    luna.osc.tick_look()
    assert hand(luna) == RELAXED, "released"
    luna.osc._show_until = 0.0
    assert not rps.showing(luna)

    # VR mode: the right hand is up in front of her, beside her face, and comes down again
    vr = luna.osc.vr_tracker
    assert vr.current_action == f"rps_{pick}" and f"rps_{pick}" in natural_motion.REACH_ACTIONS
    vr.eye_height = 1.68
    t = vr.action_started
    vr.current_action = "idle"
    rest = vr._compute_poses(t - 1 / 60.0)              # where her hand hangs before the game
    vr.current_action = f"rps_{pick}"
    for i in range(1, 121):
        up = vr._compute_poses(t + i / 60.0)
    assert up[15] > 1.45 and up[15] > rest[15] + 0.2 and up[16] < -0.15 and abs(up[14]) < 0.45, up[14:17]
    assert up[8] < 1.3, "the other hand stays down"
    for i in range(121, int((hold + 3.0) * 60)):
        down = vr._compute_poses(t + i / 60.0)
    assert down[15] < 1.35, down[15]
# an avatar animation of hers (her idle) must not take the arms back while the throw is up
luna = make_luna("paper")
ticks = []
luna.osc.anims = types.SimpleNamespace(start=lambda a, moving=False: None, tick=lambda **k: ticks.append(1), feel=lambda e: None)
say(luna, "play rps")
luna.osc.tick_look()
assert ticks == []
luna.osc._show_until = 0.0
luna.osc.tick_look()
assert ticks == [1]
os.environ["VRCHAT_HANDS"] = "false"
luna = make_luna("rock")
assert len(say(luna, "play rps")) == 2, "no fingers: she still plays by voice"
os.environ.pop("VRCHAT_HANDS")
print("hand OK")

# 10. What she says must not make her deaf: a short answer in her own words is not her echo
for pick in rps.THROWS:
    luna = make_luna(pick, "rock")
    say(luna, "play rps")
    for theirs in rps.THROWS:
        for line in (theirs, f"I had {theirs}", f"mine was {theirs}", f"I threw {theirs}", f"I got {theirs}",
                     f"it was {theirs}", f"rock paper scissors {theirs}"):
            assert not luna._is_own_echo(line), (pick, line)
    say(luna, "rock")
    assert not luna._is_own_echo("rock") and not luna._is_own_echo("let's play rock paper scissors")
for before in rps.OPENERS + rps.WON + rps.LOST + rps.TIED:              # every line she has, against every way to answer
    for reveal in rps.REVEALS:
        for pick in rps.THROWS:
            luna._recent_self = []
            said = f"{before} One to zero for you! {reveal}".format(how="Paper covers rock", pick=pick, Pick=pick.capitalize())
            for part in vl._SENTENCE_SPLIT_RE.split(said):
                luna._remember_self_sentence(part)
            for theirs in rps.THROWS:
                for how in ("{}", "I had {}", "mine was {}", "I got {}", "{} for me", "I went with {}", "I did {}", "it was {}"):
                    assert not luna._is_own_echo(how.format(theirs)), (said, how.format(theirs))
luna._recent_self = []
luna._remember_self_sentence("Wanna play 20 questions, trivia, or rock paper scissors?")
assert not luna._is_own_echo("let's play rock paper scissors") and not luna._is_own_echo("rock paper scissors")
assert luna._is_own_echo("wanna play 20 questions trivia or rock paper scissors"), "her real echo is still caught"
print("ears OK")

# 11. The real speaking code: two replies in a row, her pose does not keep her "speaking"
async def real_speech():
    luna = make_luna("rock")
    del luna._speak_and_move            # the real one
    luna.ai, luna.voice, luna.use_ptt = types.SimpleNamespace(last_action=None), None, False
    luna.speaking = luna.thinking = False
    t0 = time.monotonic()
    await luna.respond("Mika", "play rps", {})
    assert not luna.speaking and time.monotonic() - t0 < 2.0 and rps.showing(luna)
    assert luna.osc.vr_tracker.current_action == "rps_rock" and hand(luna) == FIST
    assert luna._last_question_ts > 0, "she asked: a one-word answer from a guest counts (crowd.py)"
asyncio.run(real_speech())
print("real speech path OK")

# 12. VRCHAT_RPS=false: exactly the games of before
assert "rock paper scissors" in g.GameManager().note_for("wanna play a game?")
assert "rock paper scissors" in skills.game_offer_prompt()
TALK = ["let's play rock paper scissors", "rock", "wanna play a game?", "twenty questions", "is it a rock?", "stop the game",
        "let's do some trivia", "I had paper", "play rps", "stop", "hello"]
for name in ("VRCHAT_RPS", "VRCHAT_GAMES"):
    os.environ[name] = "false"
    assert rps.enabled() is False
    luna = make_luna()
    luna.games = g.GameManager(random.Random(5))
    twin = g.GameManager(random.Random(5))
    for line in TALK:
        want = twin.note_for(line)
        assert say(luna, line) == [] and luna.prompts == [f"{line}\n{want}" if want else line], (line, luna.prompts)
    assert luna.games.rps.match is None and hand(luna) == RELAXED
    assert g.GameManager().note_for("wanna play a game?") == (
        "[Game: they want to play something. Offer 20 Questions, Would You Rather or trivia "
        "in one short line and let them pick.]")
    assert skills.game_offer_prompt() == skills.GAME_OFFER_PROMPT and "scissors" not in skills.GAME_OFFER_PROMPT
    luna._remember_self_sentence("Twenty questions, trivia, or rock paper scissors?")
    assert {"rock", "paper", "scissors"} <= luna._recent_self[-1][1]
    os.environ.pop(name)
luna = make_luna()
luna.games = None                                        # VRCHAT_GAMES=false as the real agent has it
assert say(luna, "play rps") == [] and luna.prompts == ["play rps"]
assert not {a for a in VALID_ACTIONS if a.startswith("rps")}, "no new tags"
print("off = as before OK")
print("\nALL ROCK-PAPER-SCISSORS CHECKS PASSED")
