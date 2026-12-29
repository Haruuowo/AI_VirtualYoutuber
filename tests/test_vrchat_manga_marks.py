"""Manga marks over her head (platforms/vrchat/manga_marks.py + the "marks" section of her avatar file).

A mark pops up with the right emotions, gestures and touches, goes away by itself, does not spam, is never
the heart, and nothing is sent on an avatar without the section or with VRCHAT_MANGA_MARKS=false.
No VRChat, no OSC.
"""
import copy
import os
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from luna.brain import VALID_ACTIONS, VALID_EMOTIONS  # noqa: E402

# importing luna loads the owner's .env: a switch set there must not change what this suite checks
for key in ("VRCHAT_MANGA_MARKS", "VRCHAT_FACE", "VRCHAT_HANDS", "VRCHAT_AVATAR_ANIMS", "VRCHAT_AVATAR_IDLE"):
    os.environ.pop(key, None)
from platforms.vrchat import manga_marks as mm  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, load_avatar_data, luna_params  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402

P = "EF_MMK_Mark"
data = load_avatar_data(LUNA_AVATAR_ID)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make(section=None):
    sent, clock = [], Clock()
    marks = mm.Marks(lambda name, value: sent.append((name, value)), clock=clock)
    marks.use(mm.MarkMap.from_data(data if section is None else {"marks": section}))
    return marks, sent, clock


# 1. Her avatar file: the item's own numbers, and never the heart
mmap = mm.MarkMap.from_data(data)
assert mmap is not None and mmap.param == P
assert mmap.marks == {"Anger": 1, "Sweat": 2, "Question": 3, "Surprise": 4, "Sleepy": 5, "Music": 6, "Idea": 8}, mmap.marks
assert set(mmap.emotions) <= VALID_EMOTIONS, set(mmap.emotions) - VALID_EMOTIONS
anim_names = set(data["anims"].get("actions") or {}) | set(data["anims"].get("choices") or {})
for action in mmap.actions:
    assert action in VALID_ACTIONS or action in anim_names or action.startswith("touch_"), action
assert all(n in mmap.marks for names in mmap.emotions.values() for n in names)
assert all(n in mmap.marks for n in mmap.actions.values())
assert mmap.startup == {"EF_MMK_On": True, "EF_MMK_AFK": False}, "marks on, and no Zzz from VRChat's own AFK flag"
assert set(mmap.params()) == {P, "EF_MMK_On", "EF_MMK_AFK"}
assert all(p in luna_params(data)[0] for p in mmap.params()), "VRChat's list is checked for her mark parameters"

hearts = copy.deepcopy(data["marks"])
hearts["marks"]["Love"] = 7
hearts["marks"]["Heart"] = 7
hearts["emotions"]["soft"] = ["Love"]
hearts["actions"]["hug"] = "Heart"
hmap = mm.MarkMap.from_data({"marks": hearts})
assert "Love" not in hmap.marks and "Heart" not in hmap.marks and 7 not in hmap.marks.values()
assert "soft" not in hmap.emotions and "hug" not in hmap.actions, "strictly platonic: the heart is dropped"
assert mm.MarkMap.from_data(None) is None and mm.MarkMap.from_data({}) is None
assert mm.MarkMap.from_data({"marks": {"param": P, "marks": {"Anger": "x"}}}) is None, "a broken file is no file"
print("her avatar file OK")

# 2. A mark is a moment: it pops with the emotion and goes by itself
marks, sent, clock = make()
assert ("EF_MMK_On", True) in sent and ("EF_MMK_AFK", False) in sent, sent
sent.clear()
assert marks.feel("annoyed") and sent == [(P, 1)], sent
clock.t += 1.0
marks.tick()
assert sent == [(P, 1)], "still showing"
clock.t += 1.0
marks.tick()
assert sent == [(P, 1), (P, 0)], sent
marks.tick()
assert sent == [(P, 1), (P, 0)], "only changes are sent"
assert not marks.feel("neutral") and not marks.feel(None) and not marks.feel("nonsense") and len(sent) == 2
print("a mark is a moment OK")

# 3. No spam: a pause between two marks, a longer one before the same mark again
marks, sent, clock = make()
sent.clear()
assert marks.feel("surprised")
clock.t += 3.0
marks.tick()
assert not marks.feel("annoyed"), "too soon after the last mark"
clock.t += mmap.gap_s
assert marks.feel("annoyed")
clock.t += mmap.gap_s + 2
marks.tick()
assert not marks.feel("annoyed"), "the same mark again so soon would be a tic"
clock.t += mmap.repeat_s
assert marks.feel("annoyed")
# an emotion with two marks takes the second while the first is resting
marks, sent, clock = make()
sent.clear()
first, second = mmap.emotions["curious"][:2]
assert marks.feel("curious") and sent[-1] == (P, mmap.marks[first])
clock.t += mmap.gap_s + 2
marks.tick()
assert marks.feel("curious") and sent[-1] == (P, mmap.marks[second]), sent
print("no spam OK")

# 4. A gesture or a touch brings its mark at once, also right after another one
marks, sent, clock = make()
sent.clear()
assert marks.feel("surprised") and sent == [(P, 4)]
clock.t += 0.5
slap = mmap.marks[mmap.actions["touch_slap"]]
assert marks.gesture("touch_slap") and sent == [(P, 4), (P, slap)], "it switches at once, no gap in between"
assert not marks.gesture("no_such_action") and not marks.gesture(None)
clock.t += mmap.show_s + 0.1
marks.tick()
assert sent[-1] == (P, 0)
assert not marks.feel("annoyed"), "her emotion does not repeat the mark the slap just showed"
print("gestures and touches OK")

# 5. Nothing at all without the section, with the switch off, or after she changes avatar
marks, sent, clock = make()
sent.clear()
marks.feel("annoyed")
marks.use(None)
assert sent == [(P, 1), (P, 0)], "a mark that was showing is taken down with the old avatar"
assert not marks.feel("annoyed") and not marks.gesture("dance") and len(sent) == 2
marks.tick()
assert len(sent) == 2
os.environ["VRCHAT_MANGA_MARKS"] = "false"
assert mm.MarkMap.from_data(data) is None and all(p not in luna_params(data)[0] for p in (P, "EF_MMK_On"))
os.environ.pop("VRCHAT_MANGA_MARKS")
print("off OK")

# 6. Wired into her body: her emotion, a gesture and a touch reach the mark parameter through her own OSC port
def make_osc():
    out = []
    osc = VRChatOSC(port=59999, use_vr=False)            # an unused local port; the client is replaced anyway
    osc.client = types.SimpleNamespace(send_message=lambda a, v: out.append((a, v)))
    return osc, out


A = f"/avatar/parameters/{P}"
osc, out = make_osc()
osc.set_avatar(None, data)
assert ("/avatar/parameters/EF_MMK_AFK", False) in out
out.clear()
osc.apply_emotion_face("annoyed")
assert (A, 1) in out, out
osc.marks._clock = lambda: time.monotonic() + 3600.0     # an hour later
osc.tick_look()
assert out[-1] == (A, 0) or (A, 0) in out, out
out.clear()
osc.apply_touch_face(["touch_slap_both", "touch_slap"])
assert (A, slap) in out, out
osc.set_avatar(None, None)
out.clear()
osc.apply_emotion_face("annoyed")
osc.apply_touch_face(["touch_slap"])
assert not [m for m in out if "EF_MMK" in m[0]], "an avatar without notes gets no mark messages"

os.environ["VRCHAT_MANGA_MARKS"] = "false"
osc, out = make_osc()
osc.set_avatar(None, data)
osc.apply_emotion_face("annoyed")
osc.apply_touch_face(["touch_slap"])
assert not [m for m in out if "EF_MMK" in m[0]], "VRCHAT_MANGA_MARKS=false: nothing is sent"
os.environ.pop("VRCHAT_MANGA_MARKS")
print("wired into her body OK")

print("ALL MANGA MARKS CHECKS PASSED")
