"""A small circle (2-3 people around her): she takes part in the chat instead of waiting for her name.
Pure logic with a made-up clock: no audio, no VRChat, no model call."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import crowd  # noqa: E402

for key in ("VRCHAT_CROWD", "VRCHAT_CROWD_CONTEXT", "VRCHAT_CROWD_MIN", "VRCHAT_CIRCLE", "VRCHAT_CIRCLE_MAX",
            "VRCHAT_CIRCLE_PER_MIN", "VRCHAT_HOST_NAME"):
    os.environ.pop(key, None)
GUESTS = ["Mika", "Zed"]


def hear(c, who, text, now, named=False, size="circle", busy=0.0, near=False, players=GUESTS):
    return c.hear(who, text, now, named=named, size=size, players=players, busy=busy, near=near)


# 1. Which rooms are a small circle
assert crowd.room_size(1) == "pair", "one guest: the one-on-one rules, as before"
assert crowd.room_size(2) == "circle" and crowd.room_size(3) == "circle"
assert crowd.room_size(3, busy=0.7) == "circle", "three people talking a lot is still a small circle"
assert crowd.room_size(4) == "group" and crowd.room_size(5) == "crowd", "a bigger room keeps the calm rules"
os.environ["VRCHAT_CIRCLE_MAX"] = "4"
assert crowd.room_size(4) == "circle" and crowd.room_size(5) == "crowd"
os.environ.pop("VRCHAT_CIRCLE_MAX")
os.environ["VRCHAT_CIRCLE"] = "false"
assert crowd.room_size(2) == "group" and crowd.room_size(3, busy=0.7) == "crowd", "off: today's group mode exactly"
os.environ.pop("VRCHAT_CIRCLE")
os.environ["VRCHAT_CROWD"] = "false"
assert crowd.room_size(3) == "pair"
os.environ.pop("VRCHAT_CROWD")
print("room size OK")

# 2. A scripted chat: Kai, Mika and Zed standing around her. (time, who, line, she answers?, why)
#    After each line she answers, her reply ends 3 s later.
SCRIPT = [
    (0, "Mika", "hey everyone", True, "greeting"),
    (7, "Zed", "is she an AI or a real person", True, "about her"),
    (12, "Mika", "Zed, did you finish that avatar", False, "said to someone else"),
    (14, "Zed", "almost, the hair still looks weird", False, "they are talking to each other"),
    (16, "Mika", "you should use the other shader", False, "they are talking to each other"),
    (19, "Zed", "what should we all do after this?", True, "asked the group"),
    (24, "Mika", "haha that is such a good idea", True, "follow-up"),
    (29, "Zed", "she's so short compared to you", True, "about her"),
    (34, "Mika", "lol she really is tiny", False, "two in a row already"),
    (36, "Zed", "do you like being that small", True, "direct"),
    (49, "Mika", "the boss fight last night was brutal", False, "overheard, not said to her"),
    (52, "Zed", "yeah we wiped like five times", False, "they are talking to each other"),
    (55, "Mika", "the healer kept standing in the fire", False, "she has said plenty this minute"),
    (70, "Zed", "that fight needs a better tank honestly", True, "chime"),
    (75, "Mika", "exactly, nobody ever moves in time", False, "she just joined in"),
    (78, "Zed", "luna would you stand in the fire", True, "named"),
]
c = crowd.Crowd()
replies = []
for at, who, line, want, why in SCRIPT:
    d = hear(c, who, line, float(at), named="luna" in line.lower())
    assert (d.speak, d.reason) == (want, why), (at, who, line, d)
    if d.speak:
        replies.append(at + 3.0)
        c.replied(who, at + 3.0, why=d.reason)
assert len(replies) == 8, replies
print("scripted three-person chat OK")

# 3. The same lines in a bigger room (the calm rules): only her name and a clear direct line get through
c = crowd.Crowd()
shy = 0
for at, who, line, _want, _why in SCRIPT:
    d = hear(c, who, line, float(at), named="luna" in line.lower(), size="group", players=GUESTS + ["Rin", "Bo"])
    if d.speak:
        shy += 1
        c.replied(who, at + 3.0, why=d.reason)
assert shy < len(replies), (shy, len(replies))
print("bigger room stays calmer OK")

# 4. Who a line is for
c = crowd.Crowd()
assert hear(c, "Mika", "hi", 100.0).reason == "greeting", "a greeting needs no three words"
assert not hear(crowd.Crowd(), "Mika", "oh no", 100.0).speak, "two words that are no greeting"
assert hear(crowd.Crowd(), "Zed", "what are you looking at", 100.0).hard, "a question with nobody else mid-talk"
c = crowd.Crowd()
assert not hear(c, "Zed", "Kai, is this your avatar", 100.0).speak, "her owner's name: the line is his"
assert hear(c, "Zed", "is this your avatar", 101.0, near=True).speak, "standing in front of her: hers"
c = crowd.Crowd()
hear(c, "Mika", "Zed, look at that mirror", 100.0)
assert not hear(c, "Zed", "do you want to go there", 102.0).speak
assert hear(c, "Zed", "do you want to go there or not", 105.0).reason == "repeated", "asked again: they mean her"
c = crowd.Crowd()
assert not hear(c, "Mika", "what are you looking at", 100.0, busy=0.9).speak, "a wall of noise: only her name"
assert hear(c, "Mika", "luna what are you looking at", 101.0, named=True, busy=0.9).speak
c = crowd.Crowd()
c.replied("Mika", 100.0, asked=True)
assert hear(c, "Mika", "pizza", 103.0).reason == "answer", "the answer to her question, however short"
print("who a line is for OK")

# 5. Joining in unprompted: soon, but spaced. One voice in the circle, not the one who answers every line
c = crowd.Crowd()
spoke = []
for i in range(60):                                  # two minutes of the other two talking to each other
    now = 100.0 + 2.0 * i
    d = hear(c, GUESTS[i % 2], f"and then part {i} of the raid went wrong again", now)
    if d.speak:
        assert d.reason == "chime", d
        spoke.append(now)
        c.replied(GUESTS[i % 2], now + 3.0, why="chime")
assert spoke and spoke[0] - 100.0 <= crowd.CIRCLE_CHIME_S + 4.0, f"she joins in within about 10 s: {spoke}"
gaps = [b - a for a, b in zip(spoke, spoke[1:])]
assert all(g >= crowd.CIRCLE_CHIME_AGAIN_S for g in gaps), f"nobody picked it up: the next one comes much later: {gaps}"
assert len(spoke) <= 3, spoke
c = crowd.Crowd()
c.replied("Mika", 100.0, why="direct")
for i, now in enumerate((110.0, 112.0, 114.0)):
    d = hear(c, GUESTS[i % 2], "the new world has a huge waterfall in it", now)
assert d.reason == "chime", d
c.replied("Zed", 117.0, why="chime")
c.replied("Zed", 125.0, why="direct")                # somebody did talk to her after it
for i, now in enumerate((136.0, 138.0, 140.0)):
    d = hear(c, GUESTS[i % 2], "there is a cave behind the waterfall too", now)
assert d.speak and d.reason == "chime" and 140.0 - 114.0 >= crowd.CIRCLE_CHIME_EVERY_S, d
print("joins in, spaced OK")

# 6. The note the model reads: her normal length, the speaker's name, the room as something to pick up on
c = crowd.Crowd()
hear(c, "Mika", "Zed, did you finish that avatar", 100.0)
hear(c, "Zed", "is she an AI or a real person", 102.0)
note = c.turn_context("Zed", 103.0, "circle", 4)
assert "ONE short sentence" not in note and "NOT to you" not in note, note
assert "Zed" in note and "finish that avatar" in note and "normal length" in note, note
assert len(note) < crowd.CONTEXT_CHARS + 260, len(note)
assert "don't use a name" in c.turn_context("Someone nearby", 103.0, "circle", 4)
assert "ONE short sentence" in c.turn_context("Zed", 103.0, "group", 6), "a bigger room: one sentence, as before"
assert crowd.quiet_s("circle") == crowd.quiet_s("group") < crowd.quiet_s("crowd"), "the short group gap, not a long one"
print("circle note OK")

# 7. Voices she cannot name still work
ANON = "Someone nearby"
c = crowd.Crowd()
assert hear(c, ANON, "hello there", 100.0).speak
c.replied(ANON, 103.0, why="greeting")
assert hear(c, ANON, "what is your favourite game", 105.0).reason == "direct"
print("unknown voices OK")

print("\nALL CIRCLE CHECKS PASSED")
