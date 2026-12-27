"""Emotes her body adds to a reply by itself (platforms/vrchat/emotes.py): a giggle, a pout and the
"absolute cinema" pose. They are animations inside her avatar, not tags the brain can write: her body
picks them from the words she is about to say and the sentence's emotion.

Only when her avatar really holds the animation, never the same one twice in a row, and never with the
switch off. No VRChat, no OSC.
"""
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platforms.vrchat import emotes  # noqa: E402

# importing luna (through platforms) may load the owner's .env: these must not change what is checked here
for key in ("VRCHAT_EMOTES", "VRCHAT_EMOTES_GAP_S", "VRCHAT_EMOTES_CHANCE"):
    os.environ.pop(key, None)


def anims_with(*names, active=True):
    return types.SimpleNamespace(active=active, map=types.SimpleNamespace(actions={n: object() for n in names}))


ALL = anims_with("giggle", "pout", "absolute_cinema")


class Dice:            # always this number
    def __init__(self, v): self.v = v
    def random(self): return self.v


class Clock:
    t = 1000.0
    def __call__(self): return self.t


def fresh(dice=1.0):
    clock = Clock()
    return emotes.Emotes(clock=clock, rng=Dice(dice)), clock


# 1. her own words ask for it: a laugh is a giggle, "hmph" is a pout, "absolute cinema" is the pose
for line in ("Hehe, you fell off again.", "Ahaha no way.", "haha okay Kai", "lol that was bad", "Pfft, sure."):
    e, clock = fresh()
    assert e.swap("stare_smug", "smug", line, ALL) == "giggle", line
for line in ("Hmph. I was winning.", "No fair, you cheated.", "I am not pouting.", "Meanie."):
    e, clock = fresh()
    assert e.swap("cutesy_idle", "neutral", line, ALL) == "pout", line
for line in ("Absolute cinema.", "That landing was absolute  cinema, Kai.", "ABSOLUTE CINEMA"):
    e, clock = fresh()
    assert e.swap("clap", "happy", line, ALL) == "absolute_cinema", line
for line in ("That is a nice hat.", "The cinema was closed.", "She said hello.", "Ha. No.", "Help me with this."):
    e, clock = fresh()
    assert e.swap("point", "neutral", line, ALL) == "point", ("no cue in these words", line)
print("word cues OK")

# 2. a gesture someone asked for (the brain's own tag, a player's request) stays; only the meme pose wins over it
e, clock = fresh()
assert e.swap("wave", "happy", "Hehe, hi!", ALL, asked=True) == "wave"
assert e.swap("wave", "happy", "Absolute cinema.", ALL, asked=True) == "absolute_cinema"
print("an asked gesture stays OK")

# 3. now and then a mood brings one without any cue: a happy or teasing line a giggle, an annoyed line a pout
e, clock = fresh(dice=0.0)
assert e.swap("cutesy_idle", "happy", "That is a nice hat.", ALL) == "giggle"
e, clock = fresh(dice=0.0)
assert e.swap("point", "teasing", "Sure you did.", ALL) == "giggle"
e, clock = fresh(dice=0.0)
assert e.swap("sassy_react", "annoyed", "Rude.", ALL) == "pout"
e, clock = fresh(dice=0.0)
for mood in ("neutral", "sad", "soft", "curious", "surprised", "smug", "excited", None, ""):
    assert e.swap("cutesy_idle", mood, "That is a nice hat.", ALL) == "cutesy_idle", mood
e, clock = fresh(dice=0.99)
assert e.swap("cutesy_idle", "happy", "That is a nice hat.", ALL) == "cutesy_idle", "the dice said no"
e, clock = fresh(dice=0.0)
assert e.swap("clap", "happy", "That is a nice hat.", ALL, asked=True) == "clap", "never in place of an asked gesture"
os.environ["VRCHAT_EMOTES_CHANCE"] = "0"
e, clock = fresh(dice=0.0)
assert e.swap("cutesy_idle", "happy", "That is a nice hat.", ALL) == "cutesy_idle", "chance 0: moods bring nothing"
assert e.swap("cutesy_idle", "happy", "Hehe.", ALL) == "giggle", "... her words still do"
os.environ.pop("VRCHAT_EMOTES_CHANCE")
print("moods OK")

# 4. not the same one again right away
e, clock = fresh(dice=0.0)
assert e.swap("cutesy_idle", "happy", "Hehe.", ALL) == "giggle"
clock.t += 5.0
assert e.swap("cutesy_idle", "happy", "Hehe, again.", ALL) == "cutesy_idle", "she just giggled"
assert e.swap("sassy_react", "annoyed", "Hmph.", ALL) == "pout", "another emote has its own clock"
clock.t += emotes.gap_s()
assert e.swap("cutesy_idle", "happy", "Hehe.", ALL) == "giggle", "after the gap: again"
os.environ["VRCHAT_EMOTES_GAP_S"] = "3"
e, clock = fresh()
assert e.swap("x", "happy", "Hehe.", ALL) == "giggle"
clock.t += 5.5
assert e.swap("x", "happy", "Hehe.", ALL) == "giggle", "the gap is a setting (never under 5 s)"
os.environ.pop("VRCHAT_EMOTES_GAP_S")
e, clock = fresh()
assert e.swap("x", "happy", "Absolute cinema.", ALL) == "absolute_cinema"
clock.t += 2.0
assert e.swap("x", "happy", "Absolute cinema!", ALL) == "x", "not twice within a few seconds"
clock.t += emotes.CINEMA_GAP_S
assert e.swap("x", "happy", "Absolute cinema!", ALL) == "absolute_cinema"
print("gaps OK")

# 5. only what her avatar holds and can play right now; and the off switch
e, clock = fresh(dice=0.0)
assert e.swap("clap", "happy", "Hehe. Absolute cinema.", anims_with("pout")) == "clap"
assert e.swap("clap", "happy", "Hehe.", anims_with("giggle", active=False)) == "clap"
assert e.swap("clap", "happy", "Hehe.", None) == "clap"
assert e.swap("clap", "happy", "Hehe.", anims_with("giggle")) == "giggle", "and nothing above used up her giggle"
os.environ["VRCHAT_EMOTES"] = "false"
e, clock = fresh(dice=0.0)
for line in ("Hehe.", "Hmph.", "Absolute cinema."):
    assert e.swap("clap", "happy", line, ALL) == "clap", "VRCHAT_EMOTES=false: every gesture is the one it was"
os.environ.pop("VRCHAT_EMOTES")
print("availability and the switch OK")

# 6. the names are not tags of the brain: her prompt is full, and an unknown tag must stay a no-op
from luna.brain import VALID_ACTIONS  # noqa: E402
assert not {emotes.GIGGLE, emotes.POUT, emotes.CINEMA} & VALID_ACTIONS

# 7. wired in: her reply's gesture goes through swap() once it is chosen, and a later sentence can still
#    bring the meme pose (the first sentence is all that is known when the gesture is picked)
src = (Path(__file__).resolve().parents[1] / "platforms" / "vrchat" / "vrchat_luna.py").read_text(encoding="utf-8")
assert "from platforms.vrchat import emotes" in src
assert src.count("emotes.swap(") == 2, "once for the reply's gesture, once for a later sentence"
print("wired into her replies OK")
print("\nALL EMOTE CHECKS PASSED")
