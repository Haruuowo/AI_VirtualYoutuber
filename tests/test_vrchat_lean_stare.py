"""Her lean-in stare (platforms/vrchat/lean_stare.py): now and then, while someone is right there and
nothing else is going on, an idle gesture becomes the avatar's "lean_stare" animation with its face.

Only when her avatar really holds that animation, never twice in a row, and never with the switch
off. No VRChat, no OSC.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platforms.vrchat import avatar_anims, face, lean_stare  # noqa: E402

# importing luna (through platforms) may load the owner's .env: these must not change what is checked here
for key in ("VRCHAT_LEAN_STARE", "VRCHAT_LEAN_STARE_GAP_S", "VRCHAT_LEAN_STARE_CHANCE", "VRCHAT_FACE"):
    os.environ.pop(key, None)
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"

NOTES = {"anims": {"param": "Luna/Anim", "actions": {"lean_stare": "lean_stare"}}}
TABLE = {"param": "Luna/Anim", "anims": [{"name": "lean_stare", "number": 16, "seconds": 4, "loop": True, "mode": "emote"}]}


def anims_with(notes=NOTES, has_param=True):
    a = avatar_anims.AvatarAnims(lambda p, v: None)
    a.use(avatar_anims.AnimMap.build(notes, TABLE), has_param)
    return a


class Always:           # dice that always say yes / no
    def __init__(self, v): self.v = v
    def random(self): return self.v


# 1. her avatar holds it: an idle gesture is swapped when the dice say so and someone is right there
ls = lean_stare.LeanStare(clock=lambda: 1000.0, rng=Always(0.0))
assert ls.swap("cutesy_idle", anims_with(), seen_s=1.0) == "lean_stare"
print("swaps an idle gesture OK")

# 2. not again until the gap has passed, however the dice fall
now = [1000.0]
ls = lean_stare.LeanStare(clock=lambda: now[0], rng=Always(0.0))
assert ls.swap("cutesy_idle", anims_with(), seen_s=1.0) == "lean_stare"
now[0] += lean_stare.gap_s() - 1
assert ls.swap("stare_smug", anims_with(), seen_s=1.0) == "stare_smug"
now[0] += 2
assert ls.swap("stare_smug", anims_with(), seen_s=1.0) == "lean_stare"
print("keeps its gap OK")

# 3. the dice say no, nobody was seen just now, or the gesture is not an idle one: unchanged
assert lean_stare.LeanStare(clock=lambda: 0.0, rng=Always(0.99)).swap("cutesy_idle", anims_with(), seen_s=1.0) == "cutesy_idle"
assert lean_stare.LeanStare(clock=lambda: 0.0, rng=Always(0.0)).swap("cutesy_idle", anims_with(), seen_s=30.0) == "cutesy_idle"
assert lean_stare.LeanStare(clock=lambda: 0.0, rng=Always(0.0)).swap("turn_left", anims_with(), seen_s=1.0) == "turn_left"
print("leaves everything else alone OK")

# 4. an avatar without the animation, without the parameter, or no avatar notes at all: unchanged
ls = lean_stare.LeanStare(clock=lambda: 0.0, rng=Always(0.0))
assert ls.swap("cutesy_idle", anims_with({"anims": {"param": "Luna/Anim", "actions": {}}}), seen_s=1.0) == "cutesy_idle"
assert ls.swap("cutesy_idle", anims_with(has_param=False), seen_s=1.0) == "cutesy_idle"
assert ls.swap("cutesy_idle", None, seen_s=1.0) == "cutesy_idle"
os.environ["VRCHAT_AVATAR_ANIMS"] = "false"
assert ls.swap("cutesy_idle", anims_with(), seen_s=1.0) == "cutesy_idle"
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
print("needs the animation in her avatar OK")

# 5. the off switch
os.environ["VRCHAT_LEAN_STARE"] = "false"
assert lean_stare.LeanStare(clock=lambda: 0.0, rng=Always(0.0)).swap("cutesy_idle", anims_with(), seen_s=1.0) == "cutesy_idle"
os.environ.pop("VRCHAT_LEAN_STARE")
print("off switch OK")

# 6. the face for a gesture can be held as long as its animation lasts (default: the avatar's hold_s)
sent = []
t = [0.0]
f = face.Face(lambda p, v: sent.append((p, v)), clock=lambda: t[0])
f.use(face.FaceMap.from_data({"face": {"param": "Luna/Face", "neutral": 0, "hold_s": 3.5, "linger_s": 0.8, "repeat_gap_s": 8.0,
                                       "faces": {"O_O": 13}, "emotions": {"neutral": ["normal"]},
                                       "actions": {"lean_stare": ["O_O"]}}}))
assert f.gesture("lean_stare", hold_s=6.0)
assert ("Luna/Face", 13) in sent
t[0] = 5.0
f.tick()
assert sent[-1] == ("Luna/Face", 13), "still on at 5 s: held for the animation, not the usual 3.5 s"
t[0] = 6.1
f.tick()
assert sent[-1] == ("Luna/Face", 0), "back to her normal face when the animation is over"
print("face held for the animation OK")

# 7. her real avatar file: the lean is an action of the avatar with a face that exists, and it is NOT a tag
#    the brain can write (no new prompt text: her body decides when to lean)
real = json.loads((Path(__file__).resolve().parents[1] / "platforms" / "vrchat" / "avatars"
                   / "avtr_83698850-8939-4a3d-8eaf-ac3c710f950c.json").read_text(encoding="utf-8"))
assert real["anims"]["actions"].get(lean_stare.ACTION) == "lean_stare"
looks = real["face"]["actions"][lean_stare.ACTION]
for look in looks:
    name = look if isinstance(look, str) else look["face"]
    assert name == "normal" or name in real["face"]["faces"], name
    assert "heart" not in name.lower()
from luna.brain import VALID_ACTIONS  # noqa: E402
assert lean_stare.ACTION not in VALID_ACTIONS
print("her avatar file OK")

print("\nALL LEAN STARE CHECKS PASSED")
