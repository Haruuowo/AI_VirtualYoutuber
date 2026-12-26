"""'Stop' means stop, 'don't follow me' is not 'follow', and what people say about themselves is
not an order to her (stop_phrases.py, used by osc.detect_movement_request). No VRChat."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import stop_phrases  # noqa: E402
from platforms.vrchat.osc import detect_movement_request as ask  # noqa: E402

STOP = ("chill", "stop")

# 1. Things her owner really said while she kept walking (console, 26 Dec) and their neighbours
for line in ("stop", "Stop.", "stop stop stop", "Stop stop stop!", "luna stop", "Luna, stop it", "ok stop please", "no, stop!",
             "stay there", "Stay there.", "stay right there", "stay where you are", "stand still", "stand still please",
             "calm down", "Luna calm down", "stop following me", "please stop following me", "quit following me",
             "don't follow me", "dont follow me", "do not follow me", "don't you follow me", "no more following",
             "don't come any closer", "stop walking into me", "stop walking past me", "stop running into me",
             "don't walk around", "stop wandering off", "stop running", "stop spinning", "freeze", "whoa whoa stop"):
    assert ask(line) == STOP, f"{line!r} must make her stand still, got {ask(line)}"
print("stop phrases OK")

# 2. What already worked still works
for line in ("stay here", "chill with me", "stop moving", "don't move", "hold still", "wait here", "just talk", "stop walking"):
    assert ask(line) == STOP, line
for line in ("follow me", "come with me", "can you follow me", "come here", "let's go", "Luna follow me please"):
    assert ask(line) == ("follow", None), (line, ask(line))
for line in ("go explore", "you can walk around", "roam", "do what you want", "wander around a bit"):
    assert ask(line) == ("roam", "wander_step"), (line, ask(line))
assert ask("wave at me") == (None, "wave") and ask("do a dance") == (None, "dance") and ask("turn left") == (None, "turn_left")
assert ask("give me a hug") == (None, "hug") and ask("step back") == (None, "walk_back")
assert ask("what is your favourite game") == (None, None)
print("follow / roam / emotes as before OK")

# 3. People talking about themselves are not giving her orders
for line in ("I'll walk around for a while", "i'm going to walk around for a while", "I want to explore this world",
             "let me explore a bit", "can I wander off for a second", "I'll follow him", "i'm following you",
             "I'll stay here", "we could explore later", "I was roaming around earlier", "I think I'll move around a bit"):
    assert ask(line) == (None, None), f"{line!r} is about the speaker, got {ask(line)}"
# ... unless it is about her after all
assert ask("I want you to follow me") == ("follow", None)
assert ask("I said follow me") == ("follow", None)
assert ask("I need you to stay here") == STOP
assert ask("I don't want you to follow me") == STOP
assert ask("I'll walk around, you stay there") == STOP
assert ask("I'm going to explore, follow me") == ("follow", None)
assert ask("I'll be right back, wave at them") == (None, "wave")
assert ask("i think you should explore") == ("roam", "wander_step")
print("talk about oneself is not an order OK")

# 4. "stop" inside ordinary talk is not a movement order
for line in ("stop talking about cats", "don't stop the music", "can you stop being mean", "the bus stop is over there",
             "why did you stop the game", "never stop dreaming"):
    assert ask(line) != STOP, f"{line!r} is not about her legs, got {ask(line)}"
assert ask("why are you not following me") != STOP, "a complaint that she is NOT following is not 'stop'"
print("ordinary talk left alone OK")

# 5. The pure parts
assert stop_phrases.read("Stop!") == ("chill", "stop!")
assert stop_phrases.read("don't follow me")[0] == "chill" and stop_phrases.read("follow me")[0] is None
assert "walk around" not in stop_phrases.to_her("I'll walk around for a while, wave at me")
assert "wave at me" in stop_phrases.to_her("I'll walk around for a while, wave at me")

# 6. Off switch: the old matching, exactly
os.environ["VRCHAT_STOP_PHRASES"] = "false"
assert ask("don't follow me") == ("follow", None) and ask("stop") == (None, None)
assert ask("I'll walk around for a while") == ("roam", "wander_step") and ask("stay here") == STOP
os.environ.pop("VRCHAT_STOP_PHRASES")
assert ask("don't follow me") == STOP
print("off switch OK")

print("\nALL STOP-PHRASE CHECKS PASSED")
