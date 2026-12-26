"""How her replies are worded in company (no VRChat, no model): a name only when it does work,
no account tags out loud, and a line said ABOUT her is not answered as if it was said TO her."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import crowd, reply_wording  # noqa: E402
from platforms.vrchat.reply_wording import Wording  # noqa: E402
from platforms.vrchat.world_watcher import VRChatWorldState  # noqa: E402

for key in ("VRCHAT_REPLY_WORDING", "VRCHAT_HOST_NAME", "VRCHAT_SIDE_CHAT"):
    os.environ.pop(key, None)
ROOM = ["FaN514 5f16", "sea biscuit fda7"]


def reply(w, user, sentences, now, size="circle", players=ROOM):
    turn = w.begin(user, now, size, players)
    return [s for s in (w.say(turn, x) for x in sentences) if s]


# 1. Her logs: "Kai," opened 21 of 21 replies. One on one a name does no work after the first hello
w = Wording()
assert reply(w, "Kai", ["Kai, your arms are better."], 0.0, "pair", []) == ["Kai, your arms are better."], "the first time is fine"
assert reply(w, "Kai", ["Kai, your arms are better."], 10.0, "pair", []) == ["Your arms are better."]
assert reply(w, "Kai", ["Nice try, Kai.", "Hey Kai, look at this!", "Well, Kai, I tried."], 20.0, "pair", []) == \
    ["Nice try.", "Hey, look at this!", "Well, I tried."]
assert reply(w, "Kai", ["Kai!", "That was mean."], 30.0, "pair", []) == ["That was mean."], "a bare name is dropped"
assert reply(w, "Kai", ["Thanks Kai!", "kai, lower case too."], 40.0, "pair", []) == ["Thanks!", "Lower case too."]
# ...but his name as a word in the sentence is not a call and stays
keep = ["Kai built me, so blame him.", "That is Kai's problem.", "I told Kai already."]
assert reply(w, "Kai", keep, 50.0, "pair", []) == keep
assert reply(w, "Kai", ["Kai, hi again."], 50.0 + reply_wording.PAIR_REST_S, "pair", []) == ["Kai, hi again."], \
    "rarely is not never"
print("one on one: his name is not stuck on the front of every reply OK")

# 2. In company a name does work when she turns to someone else; then it rests
w = Wording()
assert reply(w, "Kai", ["Kai, sure."], 0.0) == ["Kai, sure."]
assert reply(w, "Kai", ["Kai, and another thing."], 5.0) == ["And another thing."], "still talking to him"
assert reply(w, "FaN514 5f16", ["FaN514 5f16, that's a solid reaction!"], 10.0) == ["FaN514, that's a solid reaction!"], \
    "turning to someone else: their name, without the account tag"
assert reply(w, "FaN514 5f16", ["FaN514, again?", "Okay, FaN514 5f16."], 15.0) == ["Again?", "Okay."]
assert reply(w, "Kai", ["Kai, your turn.", "Come on, Kai."], 20.0) == ["Kai, your turn.", "Come on."], "once per reply"
assert reply(w, "Kai", ["Kai, back to you."], 20.0 + reply_wording.GROUP_REST_S) == ["Kai, back to you."]
# calling someone ELSE is always allowed, and the tag never comes out
assert reply(w, "Kai", ["FaN514 5f16, stop that.", "sea biscuit fda7 is laughing at you."], 100.0) == \
    ["FaN514, stop that.", "sea biscuit is laughing at you."]
# a voice she cannot name: nothing to strip, tags still go
assert reply(w, crowd.UNKNOWN, ["Kai, was that you?", "Hi sea biscuit fda7."], 110.0) == ["Kai, was that you?", "Hi sea biscuit."]
assert reply(w, "", ["Kai, I'm bored."], 120.0) == ["Kai, I'm bored."], "a thought of her own may call him"
print("in company: a name when she turns to someone, never the account tag OK")

# 3. What the note may promise the model (asked before the reply, changes nothing)
w = Wording()
assert w.would_name("Kai", 0.0, "circle") and w.would_name("Kai", 0.0, "circle"), "asking is not using"
reply(w, "Kai", ["Kai, yes."], 0.0)
assert not w.would_name("Kai", 5.0, "circle") and w.would_name("FaN514 5f16", 5.0, "circle")
assert not w.would_name(crowd.UNKNOWN, 5.0, "circle")
print("the note and the filter agree on when a name is due OK")

# 4. Names in front of the model have no account tag either
assert reply_wording.shown("FaN514 5f16") == "FaN514" and reply_wording.shown("Kai") == "Kai"
assert reply_wording.shown("Someone nearby (voice A)") == "Someone nearby (voice A)"
assert crowd.short_name("sea biscuit fda7") == "sea biscuit" and crowd.short_name("Someone nearby (voice B)") == "Voice B"
world = VRChatWorldState()
world.player_joined("FaN514 5f16")
world.player_joined(world.main_account)
assert world.display_name("FaN514 5f16") == "FaN514" and world.display_name(world.main_account) == world.host_name
ctx = world.get_prompt_context()
assert "FaN514" in ctx and "5f16" not in ctx, ctx
assert world.other_players() == ["FaN514 5f16"], "her own bookkeeping keeps the full name"
# ...and a stranger whose VRChat name happens to be "Kai" is not taken for her creator when they type
from luna.prompter import is_host  # noqa: E402

assert reply_wording.not_host("Kai", "Kai") == "Kai (a different player)" and not is_host(reply_wording.not_host("kai", "Kai"), "Kai")
assert reply_wording.not_host("Mika", "Kai") == "Mika" and reply_wording.not_host("Kairos", "Kai") == "Kairos"
world.player_joined("Kai")                            # his own account is in the room: this "Kai" is somebody else
assert world.is_host_player(world.main_account) and not world.is_host_player("Kai")
assert "Kai" in world.other_players() and world.display_name("Kai") == "Kai (a different player)"
assert "Kai (a different player)" in world.get_prompt_context()
alone = VRChatWorldState()
alone.player_joined("Kai")                            # his account is not here: the name is all she has, as before
assert alone.is_host_player("Kai") and alone.other_players() == []
print("the model never sees the four extra characters of a new account OK")

# 5. A line said ABOUT her is not a line said TO her
others = ["Mika", "Rob"]
d = crowd.mic_for_luna("her arms are better", False, others, 99.0, 99.0, circle=True)
assert d.speak and d.reason == "about her" and not d.hard, "a small circle: she may chime in, lightly"
d = crowd.mic_for_luna("her arms are better", False, others, 99.0, 99.0, circle=False)
assert not d.speak and d.reason == "about her, to the others", "a bigger room: she lets it pass"
assert crowd.mic_for_luna("she is so short", False, [], 99.0, 99.0, circle=False).reason == "one on one", \
    "alone with him there is nobody else he could be telling"
assert crowd.mic_for_luna("are you her friend", False, others, 99.0, 99.0, circle=True).reason == "addressed", "'you': to her"
assert crowd.mic_for_luna("luna she just stands there", True, others, 99.0, 99.0, circle=True).reason == "named"
assert crowd.mic_for_luna("what do you think", False, others, 99.0, 99.0, circle=True).reason == "addressed"
c = crowd.Crowd()
note = c.turn_context("Kai", 10.0, "circle", 3, why="about her")
assert "ABOUT you" in note and "not to you" in note and "You are answering" not in note, note
note = c.turn_context("FaN514 5f16", 10.0, "circle", 3, why="direct", name_ok=True)
assert "You are answering FaN514." in note and "5f16" not in note and "once" in note, note
note = c.turn_context("Kai", 10.0, "circle", 3, why="direct", name_ok=False)
assert "You are answering Kai" in note and "without saying their name" in note, note
note = c.turn_context("Mika", 10.0, "group", 6, name_ok=False)
assert "ONE short sentence" in note and "without saying their name" in note
assert "ABOUT you" in c.turn_context("Mika", 10.0, "group", 6, why="about her")
# Kai and ONE guest (her log: "her arms are better" -> "Kai, your arms are better."): the same note
note = c.turn_context("Kai", 10.0, "pair", 2, why="about her")
assert "Kai said this ABOUT you to someone else, not to you" in note and "people here" not in note, note
assert c.turn_context("Kai", 10.0, "pair", 2) == "", "one on one otherwise: nothing added, as before"
assert max(len(c.turn_context(u, 10.0, s, 3, why=y, name_ok=n)) for u in ("Kai", crowd.UNKNOWN)
           for s in ("circle", "group") for y in ("", "about her") for n in (True, False)) < 260, "a short note"
print("talk about her gets a light overhearer's remark, not an answer OK")

# 5b. The lines in vrchat_luna.py: her real reply path, with a stand-in model and voice
import asyncio  # noqa: E402
import types  # noqa: E402

import platforms.vrchat.vrchat_luna as vl  # noqa: E402  (loads the owner's .env)

for key in ("VRCHAT_REPLY_WORDING", "VRCHAT_SIDE_CHAT", "VRCHAT_CROWD", "VRCHAT_CIRCLE"):
    os.environ.pop(key, None)
seen = {}


def model(prompt, platform, username, on_sentence, context=None, ticket=None):
    seen.update(username=username, context=context)
    for s in seen["writes"]:
        on_sentence(s, "neutral")


async def voice(sentences, **kw):
    seen["spoken"] = [s async for s, _emo in sentences]
    return seen["spoken"]


luna = object.__new__(vl.LunaInVRChat)
luna.osc = types.SimpleNamespace(typing=lambda on: None)
luna._set_thinking, luna._speak_stream = (lambda on: None), voice
luna.ai = types.SimpleNamespace(generate_response_stream=model)
luna.world = types.SimpleNamespace(snapshot=lambda: {"players": ROOM + ["Kai"]}, other_players=lambda: list(ROOM))
luna._world_voice_log = types.SimpleNamespace(coverage=lambda a, b: 0.0)
luna.crowd, luna.wording = crowd.Crowd(), Wording()
luna.vision, luna.games = None, None


def turn(user, writes, why=""):
    seen["writes"] = writes
    asyncio.run(luna._generate_and_speak("hi", user, context=luna._crowd_context(user, why)))
    return seen["spoken"]


assert luna._room_size() == "circle"
assert turn("FaN514 5f16", ["FaN514 5f16, hello!"]) == ["FaN514, hello!"]
assert seen["username"] == "FaN514" and "You are answering FaN514. Say their name once." in seen["context"], seen
assert turn("FaN514 5f16", ["FaN514, again!", "FaN514!"]) == ["Again!"]
assert "without saying their name" in seen["context"]
assert turn("Kai", ["Kai, I heard that."], why="about her") == ["Kai, I heard that."], "she turned to him: his name is due"
assert "ABOUT you" in seen["context"]
# ...and the microphone path itself: with one guest or three around, his remark about her is marked
luna._others_spoke_ts = luna._last_speak_end_ts = luna._last_question_ts = 0.0
luna._world_heard, luna.games = [], types.SimpleNamespace(active=False)
pushed = []
luna.push = lambda user, text, heard, timing=None: pushed.append((user, text, dict(timing or {})))
for room_now in (ROOM[:1], ROOM, ROOM + ["Mika"]):
    luna.world.other_players = lambda room_now=room_now: list(room_now)
    pushed.clear()
    luna._emit_mic_line("her arms are better", None)
    assert pushed and pushed[0][2].get("why") == "about her", (room_now, pushed)
luna.world.other_players = lambda: ROOM + ["Mika", "Rob", "Zed"]
pushed.clear()
luna._emit_mic_line("her arms are better", {})
assert not pushed, "a big room: he is telling them, she lets it pass"
luna.world.other_players = lambda: list(ROOM)
luna.games = None
luna.wording = None                                   # switched off: untouched
assert turn("Kai", ["Kai, Kai, Kai."]) == ["Kai, Kai, Kai."]
print("her real reply path words it that way OK")

# 6. Off switch: her sentences go out exactly as the model wrote them
os.environ["VRCHAT_REPLY_WORDING"] = "false"
assert reply_wording.make() is None
os.environ.pop("VRCHAT_REPLY_WORDING")
assert isinstance(reply_wording.make(), Wording)
print("off switch OK")

print("\nALL REPLY WORDING CHECKS PASSED")
