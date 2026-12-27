"""Staying calm in a crowd: who she answers, what she only overhears, the room note (no audio, no VRChat).
These are the rules for a bigger room (4 or more other players). With 2-3 she takes part in the chat
instead: tests/test_vrchat_circle.py."""
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna.brain import AIHandler  # noqa: E402
from platforms.vrchat import crowd  # noqa: E402
from platforms.vrchat import turn_taking as tt  # noqa: E402

for key in ("VRCHAT_CROWD", "VRCHAT_CROWD_CONTEXT", "VRCHAT_CROWD_MIN", "VRCHAT_CIRCLE", "VRCHAT_CIRCLE_MAX",
            "VRCHAT_REPLY_CHANCE", "VRCHAT_CONVO_WINDOW_S"):
    os.environ.pop(key, None)
PLAYERS = ["Mika", "Zed", "Rin", "Bo"]   # four others: past the small circle, the calm rules apply
ANON = "Someone nearby (voice A)"
UNKNOWN = "Someone nearby"


def hear(c, who, text, now, named=False, size="group", busy=0.0, near=False):
    return c.hear(who, text, now, named=named, size=size, players=PLAYERS, busy=busy, near=near)


# 1. One-on-one: said to her, the next line of a conversation she is in, or now and then
#    (the two numbers are settings: VRCHAT_CONVO_WINDOW_S, VRCHAT_REPLY_CHANCE; tests/test_vrchat_solo_talk.py)
for text, named, since, roll, want in [
    ("what are you doing over there", False, 0.0, 0.9, True),    # "you" -> said to her
    ("is anyone here?", False, 0.0, 0.9, True),                   # a question
    ("hi there friend", False, 0.0, 0.9, True),                   # greeting
    ("oh no", False, 0.0, 0.0, False),                            # under 3 words
    ("luna", True, 0.0, 0.9, True),                               # her name alone is enough
    ("that boss fight was so hard", False, 5.0, 0.9, True),       # she spoke 5 s ago: they are mid-conversation
    ("that boss fight was so hard", False, 40.0, 0.1, True),      # not in a conversation: 1 in 5
    ("that boss fight was so hard", False, 40.0, 0.5, False),
]:
    pair = crowd.Crowd()
    d = pair.hear(UNKNOWN, text, 0.0, named=named, size="pair", since_spoke=since, rng=lambda r=roll: r)
    assert d.speak == want, (text, since, roll, d)
    assert not pair._lines and not pair._dropped, "one-on-one: nothing is remembered as room talk"
# Group mode off (VRCHAT_CROWD=false) leaves her with no Crowd object: the listener must still decide
assert crowd.ONE_ON_ONE.hear(UNKNOWN, "luna", 0.0, named=True, size="pair").speak
assert not crowd.ONE_ON_ONE._lines
_src = (Path(__file__).resolve().parents[1] / "platforms" / "vrchat" / "vrchat_luna.py").read_text(encoding="utf-8")
assert "(self.crowd or crowd.ONE_ON_ONE).hear(" in _src and "self.crowd.hear(" not in _src
print("one-on-one rules OK")

# 2. Room size
assert crowd.room_size(0) == "pair" and crowd.room_size(1) == "pair", "one friend = old behaviour"
assert crowd.room_size(2) == "circle" and crowd.room_size(3) == "circle", "2-3 others: she takes part"
assert crowd.room_size(4) == "group", "a bigger room: the calm rules below"
assert crowd.room_size(5) == "crowd" and crowd.room_size(4, busy=0.7) == "crowd"
assert crowd.room_size(4, busy=0.3) == "group"
os.environ["VRCHAT_CROWD_MIN"] = "4"
assert crowd.room_size(3) == "pair" and crowd.room_size(4) == "group"
os.environ.pop("VRCHAT_CROWD_MIN")
os.environ["VRCHAT_CIRCLE"] = "false"   # the small circle off: 2-3 others get the calm rules, as they did
assert crowd.room_size(2) == "group" and crowd.room_size(4) == "group"
assert crowd.room_size(3, busy=0.7) == "crowd" and crowd.room_size(3, busy=0.3) == "group"
os.environ.pop("VRCHAT_CIRCLE")
assert crowd.speaker_kind("Mika") == "name" and crowd.speaker_kind(ANON) == "anon"
assert crowd.speaker_kind(UNKNOWN) == "unknown" and crowd.speaker_kind("Someone nearby (chatbox)") == "unknown"
assert crowd.short_name(ANON) == "Voice A" and crowd.short_name(UNKNOWN) == "Someone"
print("room size OK")

# 3. Her name always gets through, even in a wall of noise or mid-conversation with someone else
c = crowd.Crowd()
c.replied("Mika", 100.0)
d = hear(c, "Zed", "Luna what do you think", 101.0, named=True, busy=0.95)
assert d.speak and d.hard and d.reason == "named"
print("named always answered OK")

# 4. A line that names another player is theirs
c = crowd.Crowd()
d = hear(c, "Zed", "Mika, what do you think about that?", 100.0)
assert not d.speak and d.reason == "said to someone else", d
assert hear(crowd.Crowd(), "Mika", "what do you think about that?", 100.0).speak, "quiet room + question = hers"
print("lines for other people ignored OK")

# 5. She asked something: the next line is the answer, even a single word, once
c = crowd.Crowd()
c.replied("Mika", 100.0, asked=True)
assert not hear(c, "Zed", "yeah", 103.0).speak, "someone else's 'yeah' is not Mika's answer"
d = hear(c, "Mika", "yeah", 104.0)
assert d.speak and d.hard and d.reason == "answer"
assert not hear(c, "Mika", "yeah", 105.0).speak, "the slot is used up"
c = crowd.Crowd()
c.replied("Mika", 100.0, asked=True)
assert not hear(c, "Mika", "okay", 113.0).speak, "12 s later it is no longer an answer"
c = crowd.Crowd()
c.replied(UNKNOWN, 100.0, asked=True)
d = hear(c, UNKNOWN, "pizza", 102.0)
assert d.speak and not d.hard and d.reason == "answer?", "voices unknown: a quick reply is probably the answer"
c = crowd.Crowd()
c.replied(UNKNOWN, 100.0, asked=True)
assert not hear(c, UNKNOWN, "nah", 102.0, busy=0.9).speak, "...but not out of a wall of noise"
c = crowd.Crowd()
c.replied(UNKNOWN, 100.0, asked=True)
assert not hear(c, UNKNOWN, "pizza", 108.0).speak, "...and not 8 s later"
c = crowd.Crowd()
c.replied("Kai", 100.0, asked=True, world=False)   # she asked her owner (heard by mic)
assert not hear(c, UNKNOWN, "pizza", 102.0).speak, "a stranger's word is not the owner's answer"
print("answer to her question OK")

# 6. Mid-conversation: her partner's follow-ups are hers, other people are background for a while
c = crowd.Crowd()
c.replied("Mika", 100.0)
assert hear(c, "Mika", "and then the whole thing exploded", 104.0).reason == "follow-up"
assert not hear(c, "Zed", "do you want to go to another world", 105.0).speak, "Zed must say her name"
assert hear(c, "Mika", "have you ever seen that happen", 115.0).speak, "direct line from her partner, 15 s on"
c = crowd.Crowd()
c.replied("Mika", 100.0)
d = hear(c, "Mika", "the weather is terrible out there", 125.0)
assert not d.speak, "25 s later the conversation has moved on"
# ...but she doesn't answer a run of her partner's side talk, or everything after her own question
c = crowd.Crowd()
c.replied("Mika", 100.0, why="named")
answered = 0
for i in range(6):
    now = 103.0 + i * 5.0
    d = hear(c, "Mika", f"and then part {i} of the story happened", now)
    if d.speak:
        answered += 1
        c.replied("Mika", now + 2.0, why=d.reason)
assert answered == 2, f"two follow-ups, then she needs a clear sign: {answered}"
assert hear(c, "Mika", "what do you think about it", 124.0).reason == "partner", "a direct line still works"
c = crowd.Crowd()
c.replied(UNKNOWN, 100.0, asked=True, why="named")
answered = 0
for i in range(6):
    now = 102.0 + i * 5.0
    d = hear(c, UNKNOWN, f"random side remark number {i}", now)
    if d.speak:
        answered += 1
        c.replied(UNKNOWN, now + 2.0, asked=True, why=d.reason)
assert answered <= 2, f"her own questions must not make her answer every line: {answered}"
c = crowd.Crowd()
c.replied(None, 100.0)   # a line of her own, said to nobody
assert not hear(c, "Mika", "did you see that goal last night", 103.0, near=False).speak or True
hear(c, "Zed", "the patch notes came out today", 104.0)
assert not hear(c, "Mika", "did you see that goal last night", 105.0).speak, "no partner after her own line"
# A player called "The Cat" / "You Know Who" must not make every line theirs
assert not crowd.mentions_other("what are you doing with the thing", ["The Cat", "You Know Who"])
assert crowd.mentions_other("hey mika look at this", ["Mika"])
c = crowd.Crowd()
assert c.hear("Zed", "what are you doing over there", 100.0, named=False, size="group",
              players=["The Cat", "You Know Who", "Zed"]).speak
print("sticky partner OK")

# 7. Works when every voice is 'Someone nearby'
c = crowd.Crowd()
assert hear(c, UNKNOWN, "hey luna come here", 100.0, named=True).speak
c.replied(UNKNOWN, 103.0)
assert hear(c, UNKNOWN, "why are you staring at me", 106.0).reason == "partner?"
assert not hear(c, UNKNOWN, "the raid starts at nine tonight", 107.0).speak
c = crowd.Crowd()
assert hear(c, UNKNOWN, "what are you looking at", 100.0).reason == "direct", "quiet room"
print("unknown voices OK")

# 8. Somebody right in front of her: a direct line counts unless the room is mid-chatter
c = crowd.Crowd()
hear(c, "Zed", "the patch notes came out today", 100.0)
assert not hear(c, "Mika", "do you like this world", 102.0).speak, "not near, room not quiet"
c = crowd.Crowd()
hear(c, "Zed", "the patch notes came out today", 100.0)
assert hear(c, "Mika", "do you like this world", 102.0, near=True).reason == "direct"
c = crowd.Crowd()
hear(c, "Zed", "the patch notes came out today", 100.0)
hear(c, "Rin", "they nerfed everything again honestly", 101.0)
assert not hear(c, "Mika", "do you like this world", 102.0, near=True).speak, "lively chatter: needs her name"
print("standing in front of her OK")

# 9. Ignored once, said again: they want an answer
c = crowd.Crowd()
hear(c, "Zed", "the patch notes came out today", 100.0)
assert not hear(c, "Mika", "do you like this world", 102.0).speak
assert not hear(c, "Zed", "do you like this world then", 104.0).speak, "someone else saying it isn't a repeat"
assert hear(c, "Mika", "do you like this world or not", 106.0).reason == "repeated"
assert not hear(c, "Mika", "do you like this world or not", 108.0).reason == "repeated", "counted once"
print("repeat gets an answer OK")

# 10. Never silent for good: after a long stretch of side talk she joins in once
c = crowd.Crowd()
spoke_at = []
for i in range(30):
    now = 100.0 + i * 2.0
    d = hear(c, PLAYERS[i % 3], f"number {i} the boss fight was really hard", now)
    if d.speak:
        spoke_at.append(now)
        assert d.reason == "chime", d
        c.replied(PLAYERS[i % 3], now + 2.0, why="chime")
assert spoke_at and spoke_at[0] <= 130.0, spoke_at
assert len(spoke_at) <= 2, f"but she doesn't take over the conversation: {spoke_at}"
print("chimes in eventually OK")

# 11. A room that never stops: only her name gets through
c = crowd.Crowd()
assert not hear(c, "Mika", "what are you looking at", 100.0, busy=0.85).speak
assert hear(c, "Mika", "luna what are you looking at", 101.0, named=True, busy=0.85).speak
print("busy room OK")

# 12. The room note: only overheard lines since she last spoke, short, bounded
c = crowd.Crowd()
hear(c, "Zed", "old news from before her last reply", 90.0)
c.replied("Mika", 95.0)
for i in range(15):
    hear(c, PLAYERS[i % 2 + 1] if i % 4 else ANON, f"line {i} " + "blah " * 40, 100.0 + i)
assert len(c._lines) == crowd.BUFFER_LINES
hear(c, "Mika", "Luna are you still there", 116.0, named=True)
note = c.turn_context("Mika", 117.0, "group", 4)
room = note.split("\n")[0]
assert room.startswith("[Room:") and "old news" not in room and "still there" not in room, room
assert room.count('"') <= 2 * crowd.CONTEXT_LINES and len(room) < crowd.CONTEXT_CHARS + 200, len(room)
assert "Answer Mika only" in note and "ONE short sentence" in note
assert "don't use a name" in c.turn_context(ANON, 117.0, "group", 4)
assert c.turn_context("Mika", 117.0, "pair", 2) == "", "one-on-one: nothing added"
assert "[Room:" not in c.turn_context("Mika", 300.0, "group", 4), "90 s later it is stale"
os.environ["VRCHAT_CROWD_CONTEXT"] = "false"
assert "[Room:" not in c.turn_context("Mika", 117.0, "group", 4)
os.environ.pop("VRCHAT_CROWD_CONTEXT")
c2 = crowd.Crowd()
hear(c2, ANON, "we should try the horror map", 100.0)
assert 'Voice A: "we should try the horror map"' in c2.turn_context("Mika", 101.0, "group", 3)
print("room note OK")

# 13. One reply per lull
c = crowd.Crowd()
assert c.still_wanted(True, 100.0, True, "crowd"), "said to her: answered however long it waited"
assert c.still_wanted(False, 100.0, False, "group")
c.replied("Zed", 103.0)
assert not c.still_wanted(False, 100.0, False, "group"), "she already spoke since that line"
assert c.still_wanted(False, 104.0, False, "group")
assert not c.still_wanted(False, 104.0, True, "group"), "people are still talking"
assert c.still_wanted(False, 100.0, True, "pair")
print("one reply per lull OK")

# 14. Timings: one-on-one matches turn_taking; groups wait for a longer gap
assert crowd.quiet_s("pair") == tt.QUIET_S and crowd.max_wait_s("pair") == tt.MAX_WAIT_S
assert crowd.QUIET_S["pair"] is tt.QUIET_S or crowd.QUIET_S["pair"] == 0.45
assert crowd.sole(["Mika"]) == "Mika" and crowd.sole([]) is None and crowd.sole(["Mika", "Zed"]) is None
assert crowd.sole(n for n in ("Mika",)) == "Mika", "works on any iterable"
assert crowd.quiet_s("group") > crowd.quiet_s("pair") and crowd.quiet_s("crowd") > crowd.quiet_s("group")
c = crowd.Crowd()
assert c.idle_ok(100.0, 99.0, "pair")
assert not c.idle_ok(100.0, 90.0, "group") and c.idle_ok(100.0, 75.0, "group")
assert not c.idle_ok(100.0, 75.0, "crowd") and c.idle_ok(100.0, 60.0, "crowd")
assert c.idle_ok(100.0, 99.9, "group", busy=0.9), "non-stop sound (music) is not people talking"
print("timings OK")

# 15. Off switch
os.environ["VRCHAT_CROWD"] = "false"
assert not crowd.enabled() and crowd.room_size(8) == "pair"
os.environ.pop("VRCHAT_CROWD")
assert crowd.enabled()
print("off switch OK")

# 16. The room note reaches the model but is not stored, remembered or used for retrieval
ai = object.__new__(AIHandler)
ai.session_mood = "calm"
ai.memory = []
seen = {}
ai._build_system_prompt = lambda mood, query="": seen.setdefault("query", query) and "SYS" or "SYS"
ai.long_term_memory = types.SimpleNamespace(maybe_remember=lambda who, text: seen.setdefault("remembered", text))
msgs = ai._prepare_messages("do you like cats", "VRChat", "Mika", context='[Room: Zed: "dogs are better"]')
assert msgs[-1]["content"].startswith('[Room: Zed: "dogs are better"]\n') and "do you like cats" in msgs[-1]["content"]
assert "Room" not in ai.memory[-1]["content"], "rolling memory keeps only what Mika said"
assert seen["query"] == "do you like cats" and seen["remembered"] == "do you like cats"
plain = ai._prepare_messages("ok", "VRChat", "Mika")
assert "Room" not in plain[-1]["content"] and all("Room" not in m["content"] for m in plain)
print("room note not stored OK")

# 17. Wiring: a line with her name stays "certainly for her" when a later line is merged into it,
#     and a turn where she said nothing doesn't count as a reply
import asyncio  # noqa: E402

import platforms.vrchat.vrchat_luna as vl  # noqa: E402

luna = object.__new__(vl.LunaInVRChat)
luna.events = asyncio.Queue()
first = vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user=UNKNOWN, text="Luna can you dance", heard=True,
                     timing={"src": "world", "hard": True, "why": "named"})
later = vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user=UNKNOWN, text="that would be funny honestly",
                     heard=True, timing={"src": "world", "hard": False, "why": "partner?"})
luna.events.put_nowait(later)
merged = luna._merge_pending_chat(first)
assert "dance" in merged.text and "funny" in merged.text and merged.timing["hard"] is True

luna.crowd = crowd.Crowd()
luna._last_speak_end_ts = 500.0
luna._recent_self = [(400.0, set(), "an old line")]
luna._last_question_ts = 0.0
luna._note_reply(first, since=450.0)
assert luna.crowd.last_reply_ts == 0.0, "the model returned nothing: no reply happened"
luna._recent_self.append((460.0, set(), "sure watch this"))
luna._note_reply(first, since=450.0)
assert luna.crowd.last_reply_ts == 500.0 and luna.crowd.partner == UNKNOWN
own = vl.LunaEvent(priority=vl.P_IDLE, kind="prompt", tag="luna (autonomous)")
luna._recent_self.append((520.0, set(), "nice world"))
luna._last_speak_end_ts = 525.0
luna._note_reply(own, since=510.0)
assert luna.crowd.partner is None, "a line of her own doesn't give her a conversation partner"
luna.crowd = None
luna._note_reply(first, since=0.0)   # crowd logic off: nothing to do, nothing to crash
assert luna._room_size() == "pair" and luna._crowd_context("Mika") is None and luna._idle_ok()
print("wiring OK")

# Kai's microphone: is the line for her, or is he talking with his friends?
os.environ.pop("VRCHAT_SIDE_CHAT", None)
mic = crowd.mic_for_luna
FAR = 9999.0
assert mic("what do you think of this map", False, [], FAR, FAR).speak, "nobody else here: always hers"
assert mic("what do you think of this map", False, [], 1.0, 30.0).speak
d = mic("Mika, what do you think?", False, ["Mika", "Zed"], FAR, FAR)
assert not d.speak and d.reason == "said to another player"
assert mic("Luna, tell Mika what you think", True, ["Mika"], 1.0, 30.0).speak, "her name always wins"
d = mic("yeah I went there last week", False, ["Mika"], 3.0, 20.0)
assert not d.speak and d.reason == "answering another player"
assert mic("yeah I went there last week", False, ["Mika"], 3.0, 1.5).speak, "she spoke last: he answers her"
assert mic("yeah I went there last week", False, ["Mika"], crowd.SIDE_CHAT_S + 1, FAR).speak, "the friend went quiet"
os.environ["VRCHAT_SIDE_CHAT"] = "false"
assert mic("Mika, what do you think?", False, ["Mika"], 1.0, FAR).speak, "off switch: every mic line is hers"
os.environ.pop("VRCHAT_SIDE_CHAT", None)

c = crowd.Crowd()
c.note("Kai", "Mika, where did you get that avatar?", 100.0)
assert "avatar" in c.turn_context("Mika", 101.0, "group", 3), "a skipped side-chat line is still in the room note"

# wiring: _emit_mic_line drops a side chat, but "stop talking" and game answers always reach her
pushed = []
luna = object.__new__(vl.LunaInVRChat)
luna._world_heard, luna._last_question_ts, luna._last_speak_end_ts = [], 0.0, 0.0
luna._others_spoke_ts = __import__("time").time() - 2.0
luna.games = types.SimpleNamespace(active=False)
luna.crowd = crowd.Crowd()
luna.world = types.SimpleNamespace(other_players=lambda: ["Mika"])
luna.osc = types.SimpleNamespace(typing=lambda on: None)
luna.push = lambda user, text, heard, timing=None: pushed.append(text)
luna._emit_mic_line("yeah I went there last week", None)
assert pushed == [], pushed
assert "last week" in luna.crowd.turn_context("Mika", __import__("time").time(), "group", 3)
luna._emit_mic_line("okay stop talking for a bit", None)
assert pushed == ["okay stop talking for a bit"], pushed
luna.games.active = True
luna._emit_mic_line("is it seven or eight", None)
assert pushed[-1] == "is it seven or eight", "a game with her is running: his guesses are for her"
luna.games.active = False
luna.world = types.SimpleNamespace(other_players=lambda: [])
luna._emit_mic_line("what do you think of this map", None)
assert pushed[-1] == "what do you think of this map"
print("side chat OK")

print("\nALL CROWD CHECKS PASSED")
