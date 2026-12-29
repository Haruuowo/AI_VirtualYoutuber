"""Her face on her own avatar (platforms/vrchat/face.py + platforms/vrchat/avatars/<id>.json).

Every emotion has a face that exists, faces are moments that go back to the normal face, nothing is
sent for an avatar she has no notes on or with VRCHAT_FACE=false, and a VRChat OSC list that is
older than the avatar is reported once instead of silently eating her face. No VRChat, no OSC.
"""
import copy
import json
import os
import random
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("VRCHAT_FACE", None)
os.environ.pop("VRCHAT_HANDS", None)

from luna.brain import VALID_ACTIONS, VALID_EMOTIONS  # noqa: E402
from platforms.vrchat import face  # noqa: E402

# importing luna loads the owner's .env: a feature switched on there must not change what this suite checks
for key in ("VRCHAT_FACE", "VRCHAT_HANDS", "VRCHAT_AVATAR_ANIMS", "VRCHAT_AVATAR_IDLE"):
    os.environ.pop(key, None)
from platforms.vrchat.avatar_profile import (  # noqa: E402
    AVATARS_DIR, LUNA_AVATAR_ID, ConfigWatch, load_avatar, load_avatar_data, luna_params, startup_avatar_id,
)
from platforms.vrchat.osc import LUNA_OSC_PORT, VRChatOSC  # noqa: E402

PARAM = "Luna/Face"

# 1. The avatar file: her own avatar is the default, and its face list is the one built in Unity
assert LUNA_AVATAR_ID == "avtr_83698850-8939-4a3d-8eaf-ac3c710f950c"
_saved_id = os.environ.pop("VRCHAT_LUNA_AVATAR_ID", None)
assert startup_avatar_id() == LUNA_AVATAR_ID, "with nothing set she expects her own avatar"
if _saved_id is not None:
    os.environ["VRCHAT_LUNA_AVATAR_ID"] = _saved_id
assert (AVATARS_DIR / f"{LUNA_AVATAR_ID}.json").is_file()
data = load_avatar_data(LUNA_AVATAR_ID)
assert data["id"] == LUNA_AVATAR_ID
fmap = face.FaceMap.from_data(data)
assert fmap is not None and fmap.param == PARAM and fmap.neutral == 0
assert sorted(fmap.faces.values()) == list(range(1, 43)), "one id per expression: the avatar's own 1..24, then Luna's own"
# 28 Dec: three winks for her peace sign (the eye on the side of the hand that makes it); she wears the first
assert [fmap.faces[n] for n in ("Wink", "Wink_Grin", "Wink_Smile")] == [36, 37, 38]
assert [look.face for look in fmap.actions["idle_peace"]] == [36], "her peace sign comes with a wink"
# 28 Dec, Kai: "Don't give her the blush pls". Nothing she wears switches the blush overlay on any more (on the
# avatar the faces that reddened her cheeks play copies without it: LunaFaceSetup.cs, NoBlush).
_blush = fmap.overlays["blush"]
assert not [(n, look) for table in (fmap.emotions, fmap.actions) for n, looks in table.items() for look in looks
            if _blush in look.overlays], "no blush on her"
# what took the place of the blush on a soft line or a headpat: a gentle smile of her own, or Nagomi. Never the
# plain normal face, or a headpat would show nothing at all on her face.
assert fmap.faces["Soft_Smile"] == 39 and {look.face for look in fmap.emotions["soft"]} == {39, fmap.faces["Nagomi"]}
# her own mixes for the emotes (27 Dec): all ten from the sheet are on the avatar, so a later pick is a change here only
assert [fmap.faces[n] for n in ("Giggle", "Giggle_Peek", "Hmph", "Pout_Side", "Gasp", "Ah", "Flustered", "Deadpan", "Solemn", "Pleased")] == list(range(26, 36))
assert fmap.faces["Smug_Quiet"] == 25 and fmap.faces["Smug_Quiet"] in {look.face for look in fmap.emotions["smug"]}
assert fmap.faces["Big_Smile"] == 4 and fmap.faces["Sad"] == 15 and fmap.faces["><_Hau"] == 24
print("avatar file OK")

# 2. Every emotion the brain may send has at least one face, and every face exists on the avatar
known_ids = set(fmap.faces.values()) | {fmap.neutral}
for emo in sorted(VALID_EMOTIONS):
    looks = fmap.emotions.get(emo)
    assert looks, f"no face for [emo:{emo}]"
    for look in looks:
        assert look.face in known_ids, (emo, look)
        assert set(look.overlays) <= set(fmap.overlays.values()), (emo, look)
assert all(look.face == 0 and not look.overlays for look in fmap.emotions["neutral"]), "neutral = normal face"
assert set(fmap.emotions) == set(VALID_EMOTIONS), "no faces for emotions the brain cannot send"
# lean_stare: her body's own (lean_stare.py); smug_idle: an idle inside her avatar (avatar_anims.py). Neither is a brain tag.
# giggle, pout, absolute_cinema: her body's own emotes (emotes.py), not brain tags either.
# idle_peace, idle_yes: fidgets of her quiet moments (avatar_anims.py), which bring a face of their own.
assert set(fmap.actions) <= VALID_ACTIONS | {"lean_stare", "smug_idle", "giggle", "pout", "absolute_cinema",
                                             "idle_peace", "idle_yes",
                                             # faces for a touch (touch.py): a head pat, a pat on one cheek or on both
                                             "touch_headpat", "touch_cheek_l", "touch_cheek_r", "touch_cheek_both"}, \
    set(fmap.actions) - VALID_ACTIONS
assert [fmap.faces[n] for n in ("Pat_Happy", "Cheek_L", "Cheek_R")] == [40, 41, 42]
assert [look.face for look in fmap.actions["touch_cheek_l"]] == [41] and [look.face for look in fmap.actions["touch_cheek_r"]] == [42]
assert 40 in {look.face for look in fmap.actions["touch_headpat"]} and not any(
    look.overlays for n in fmap.actions if n.startswith("touch_") for look in fmap.actions[n]), "touch faces: no blush"
assert fmap.actions.get("idle_peace") and fmap.actions.get("idle_yes"), "a peace sign and a little 'yes!' come with a smile"
assert "idle_tap" not in fmap.actions, "tapping her fingertips keeps her normal face (blinking, eyes on people)"
for _emote in ("giggle", "pout", "absolute_cinema"):
    assert fmap.actions.get(_emote), f"her {_emote} has a face of its own for when she is not talking"
assert {look.face for look in fmap.actions["giggle"]} == {fmap.faces["Giggle"], fmap.faces["Joy"]}
assert {look.face for look in fmap.actions["pout"]} == {fmap.faces["Hmph"], fmap.faces["Puku-"]}
assert [look.face for look in fmap.actions["absolute_cinema"]] == [fmap.faces["Deadpan"]]
assert len({look.face for look in fmap.emotions["happy"]}) >= 2, "happy has some variety"
print(f"emotion coverage OK ({len(fmap.emotions)} emotions)")

# 3. Her character: never heart eyes (strictly platonic), and not the tongue-out winks she was stuck on
every_look = [look for looks in list(fmap.emotions.values()) + list(fmap.actions.values()) for look in looks]
tongue = {fmap.faces["Be-"], fmap.faces["Tehepero"]}
assert not any(look.face in tongue for look in every_look), "Be- / Tehepero are not used"
assert not any("heart" in p.lower() for p in fmap.params()), fmap.params()
# ... and a file that asks for heart eyes does not get them
naughty = copy.deepcopy(data)
naughty["face"]["overlays"]["love"] = "Face/HeartEye"
naughty["face"]["faces"]["Heart_Eyes"] = 99
naughty["face"]["emotions"]["soft"] = [{"face": "normal", "overlays": ["love"]}, "Heart_Eyes", "Nagomi"]
nmap = face.FaceMap.from_data(naughty)
assert not any("heart" in p.lower() for p in nmap.params())
assert [look.face for look in nmap.emotions["soft"]] == [fmap.faces["Nagomi"]], nmap.emotions["soft"]
# A face name that is not on the avatar is skipped, not sent as a made-up number
typo = copy.deepcopy(data)
typo["face"]["emotions"]["sad"] = ["Sadd", "Sad"]
assert [look.face for look in face.FaceMap.from_data(typo).emotions["sad"]] == [15]
assert face.FaceMap.from_data({}) is None and face.FaceMap.from_data(None) is None
assert face.FaceMap.from_data({"face": {"faces": {"A": 1}}}) is None, "no parameter name = no face control"
print("never heart eyes OK")


# 4. Faces are moments: shown when the line starts, back to the normal face a few seconds later
class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make_face(face_map=fmap, seed=7):
    sent, clock = [], Clock()
    f = face.Face(lambda name, value: sent.append((name, value)), rng=random.Random(seed), clock=clock)
    f.use(face_map)
    return f, sent, clock


f, sent, clock = make_face()
assert sent == [(PARAM, 0)], "a fresh avatar starts on the normal face (clears one left over from a crash)"
sent.clear()
assert f.show("happy") is True
happy_ids = {look.face for look in fmap.emotions["happy"]}
assert len(sent) == 1 and sent[0][0] == PARAM and sent[0][1] in happy_ids, sent
assert type(sent[0][1]) is int, "an Int parameter gets an int"
clock.t += fmap.hold_s - 0.1
f.tick()
assert len(sent) == 1, "still inside the moment: nothing re-sent"
clock.t += 0.2
f.tick()
assert sent[-1] == (PARAM, 0) and len(sent) == 2, "back to the normal face after hold_s"
f.tick()
f.tick()
assert len(sent) == 2, "and the normal face is sent once, not every tick"
assert 2.0 <= fmap.hold_s <= 6.0, "a few seconds, not a mask"
print(f"face returns to 0 after {fmap.hold_s}s OK")

# 4b. She stops talking before the moment is over: the face goes shortly after her last word
f, sent, clock = make_face()
sent.clear()
f.show("smug")
clock.t += 1.0
f.release()
f.tick()
assert sent[-1] != (PARAM, 0), "a short linger, not a snap"
clock.t += fmap.linger_s + 0.05
f.tick()
assert sent[-1] == (PARAM, 0) and clock.t - 100.0 < fmap.hold_s
print("face ends with her sentence OK")

# 4b2. An idle brought a face (the file's gesture faces name one for "smug_idle") and ended: that face
#      goes shortly after. Any other face is not the idle's to take off.
assert fmap.actions["smug_idle"] == (face.Look(fmap.faces["Smug_Quiet"]),), "her smug stand wears the quiet smug smile, and only that"
f, sent, clock = make_face()
sent.clear()
assert f.gesture("smug_idle", hold_s=20.0) is True and sent == [(PARAM, fmap.faces["Smug_Quiet"])]
clock.t += 5.0
f.drop("flex")
clock.t += fmap.linger_s + 0.05
f.tick()
assert sent[-1] != (PARAM, 0), "another gesture's name: nothing to drop"
f.drop("smug_idle")
f.tick()
assert sent[-1] != (PARAM, 0), "a short linger, not a snap"
clock.t += fmap.linger_s + 0.05
f.tick()
assert sent[-1] == (PARAM, 0) and len(sent) == 2
f.drop("smug_idle")                           # nothing on: nothing happens
f.tick()
assert len(sent) == 2
f.gesture("smug_idle", hold_s=20.0)
f.show("happy")                               # she starts talking: the sentence's emotion has her face now ...
n = len(sent)
f.drop("smug_idle")                           # ... and the idle ending does not cut it short
clock.t += fmap.linger_s + 0.05
f.tick()
assert len(sent) == n and sent[-1][1] in {look.face for look in fmap.emotions["happy"]}
print("face dropped with its idle OK")

# 4b3. An emote (a giggle, a pout, the cinema pose) is different: its face is part of it, so it stays for as
#      long as the emote plays, also while she talks. Her sentence's emotion waits and takes over after it.
giggle_faces = {look.face for look in fmap.actions["giggle"]}
sad_faces = {look.face for look in fmap.emotions["sad"]}
f, sent, clock = make_face()
f.show("happy")                               # her sentence has started
assert f.gesture("giggle", hold_s=2.7, firm=True) is True and sent[-1][1] in giggle_faces
n = len(sent)
clock.t += 1.0
assert f.show("sad") is False and len(sent) == n, "her next sentence does not paint over the giggle"
clock.t += 1.8
f.tick()                                      # the giggle is over and she is still talking
assert sent[-1][1] in sad_faces, "then her sentence's own face"
f.release()
clock.t += fmap.linger_s + 0.05
f.tick()
assert sent[-1] == (PARAM, 0)
# ... a one-word reply: she is done talking before the giggle is, and its face still plays out
f, sent, clock = make_face()
f.show("happy")
f.gesture("giggle", hold_s=fmap.linger_s + 3.0, firm=True)
n = len(sent)
clock.t += 0.5
f.release()
clock.t += fmap.linger_s + 0.05
f.tick()
assert len(sent) == n and sent[-1][1] in giggle_faces, "her last word does not cut the giggle's face short"
clock.t += 3.0
f.tick()
assert sent[-1] == (PARAM, 0), "and with nothing more to say she is back to normal, not to the old sentence"
# ... a touch reaction (forced) still takes her face at once, and the emote does not come back after it
f, sent, clock = make_face()
f.gesture("pout", hold_s=3.2, firm=True)
assert f.show("surprised", force=True) is True and sent[-1][1] in {look.face for look in fmap.emotions["surprised"]}
assert f.show("sad") is True and sent[-1][1] in sad_faces
# ... and every other gesture gives way to her sentence, as before
f, sent, clock = make_face()
f.gesture("wave", hold_s=5.0)
assert f.show("sad") is True and sent[-1][1] in sad_faces
print("an emote keeps its face while she talks OK")

# 4c. Several sentences with one emotion are one moment, not a mask held for the whole reply
f, sent, clock = make_face()
sent.clear()
f.show("happy")
for _ in range(3):
    clock.t += 2.0
    assert f.show("happy") is False, "same emotion again in the same reply: no new moment"
    f.tick()
assert sent[-1] == (PARAM, 0) and len(sent) == 2, sent
f.release()                                   # reply over
clock.t += 1.0
assert f.show("happy") is True, "a new reply smiles again"
# a different emotion always shows, and a neutral sentence clears the face at once
assert f.show("sad") is True and sent[-1][1] in {look.face for look in fmap.emotions["sad"]}
assert f.show("neutral") is True and sent[-1] == (PARAM, 0)
# after a long while the same emotion may show again even inside one long reply
f.show("teasing")
clock.t += fmap.repeat_gap_s + 0.1
f.tick()
assert f.show("teasing") is True
print("one moment per emotion OK")

# 4d. Overlays go on with the face and off with it; nothing is sent twice. Her own file no longer blushes, so
#     the blush is put back on "soft" in a copy here: it is still the overlay that shows the mechanics best.
_blushing = copy.deepcopy(data)
_blushing["face"]["emotions"]["soft"] = [{"face": "normal", "overlays": ["blush"], "weight": 2},
                                         {"face": "Nagomi", "overlays": ["blush"], "weight": 1}]
bmap = face.FaceMap.from_data(_blushing)
f, sent, clock = make_face(bmap, seed=1)
blush = bmap.overlays["blush"]
sent.clear()
seen_blush = False
for _ in range(40):
    f.show("soft", force=True)
    on = [n for n, v in sent if v is True]
    seen_blush = seen_blush or blush in on
    clock.t += fmap.hold_s + 0.1
    f.tick()
    assert sent[-1][1] in (0, False), sent[-3:]
    assert (blush, False) in sent if blush in on else True
    sent.clear()
assert seen_blush, "soft blushes"
# a look that keeps the normal face (curious) never re-sends the 0 she already wears
f, sent, clock = make_face(seed=2)
sent.clear()
for _ in range(12):
    f.show("curious", force=True)
    clock.t += fmap.hold_s + 0.1
    f.tick()
assert all(name != PARAM for name, _ in sent), f"face parameter re-sent without a change: {sent}"
assert (fmap.overlays["sparkle"], True) in sent, "curious sometimes sparkles"
f, sent, clock = make_face(bmap, seed=3)
while (blush, True) not in sent:               # "soft" has a look with the blush and one without
    f.show("soft", force=True)
    clock.t += 0.01
sent.clear()
f.use(fmap)                                    # avatar reloaded in the middle of a blush
assert (blush, False) in sent and sent[-1] == (PARAM, 0), f"a reload starts clean: {sent}"
print("overlays OK")

# 4e. Variety: not the same face every time, and never twice in a row when there is a choice
f, sent, clock = make_face(seed=3)
sent.clear()
picks = []
for _ in range(60):
    f.show("happy", force=True)
    picks.append(sent[-1][1] if sent and sent[-1][0] == PARAM else picks[-1])
    clock.t += 20.0
    f.tick()
shown = [p for p in picks if p != 0]
assert len(set(shown)) >= 2, set(shown)
assert all(a != b for a, b in zip(shown, shown[1:])), "no face twice in a row"
print(f"variety OK ({sorted(set(shown))})")

# 5. Unknown emotion: her face is left alone. A gesture's face only where the file names one.
f, sent, clock = make_face()
sent.clear()
assert f.show("hangry") is False and f.show(None) is False and f.show("") is False and sent == []
assert f.gesture("teleport") is False and sent == []
assert f.gesture("wave") is True and sent[-1][0] == PARAM and sent[-1][1] != 0
clock.t += fmap.hold_s + 0.1
f.tick()
assert sent[-1] == (PARAM, 0)
print("unknown emotion is a no-op OK")

# 6. An avatar she has no notes on: no face messages, no errors
assert load_avatar_data("avtr_00000000-0000-0000-0000-000000000000") is None
assert load_avatar_data("") is None and load_avatar_data("../../.env") is None
f, sent, clock = make_face(face_map=None)
assert f.show("happy") is False and f.gesture("wave") is False
f.release()
f.drop("smug")
f.tick()
assert sent == []
bad_dir = Path(tempfile.mkdtemp())
(bad_dir / "avtr_broken.json").write_text("{not json", encoding="utf-8")
assert load_avatar_data("avtr_broken", bad_dir) is None, "a broken file is the same as no file"
print("unknown avatar is a no-op OK")

# 7. VRCHAT_FACE=false: nothing is sent at all
for word in ("false", "off", "0"):
    os.environ["VRCHAT_FACE"] = word
    assert face.enabled() is False
    f, sent, clock = make_face()
    assert f.show("happy") is False and f.gesture("wave") is False
    f.release()
    clock.t += 10.0
    f.tick()
    assert sent == [], (word, sent)
os.environ.pop("VRCHAT_FACE")
assert face.enabled() is True, "on by default"
print("flag off sends nothing OK")


# 8. Through osc.set_param, on her own port only
def param(name, typ, settable=True):
    io = {"address": f"/avatar/parameters/{name}", "type": typ}
    return {"name": name, "input": io, "output": io} if settable else {"name": name, "output": io}


def write_config(root, avatar_id, params, name="LUNA"):
    d = root / "usr_luna" / "Avatars"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{avatar_id}.json"
    path.write_text(json.dumps({"id": avatar_id, "name": name, "parameters": params}), encoding="utf-8-sig")
    return path


OLD_LIST = [param(n, "Bool") for n in ("Face/Cheek", "Face/Sweat", "Face/Tear", "Face/KirakiraEye",
                                       "Face/HeartEye", "Cos/Shoes")] + [
    param("VelocityMagnitude", "Float", settable=False)]                    # saved before the re-publish
NEW_LIST = OLD_LIST + [param(PARAM, "Int"), param("Luna/HandL", "Int"), param("Luna/HandR", "Int"),
                       param("EF_MMK_Mark", "Int"), param("EF_MMK_On", "Bool"), param("EF_MMK_AFK", "Bool")] + [  # manga marks
    param(n, "Float", settable=False) for n in luna_params(data)[1]]     # head radar, touch sensors, wall rays

osc_root = Path(tempfile.mkdtemp()) / "OSC"
cfg = write_config(osc_root, LUNA_AVATAR_ID, NEW_LIST)


def make_osc():
    sent = []
    osc = VRChatOSC(port=59999, use_vr=False)            # an unused local port; the client is replaced anyway
    osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
    return osc, sent


assert LUNA_OSC_PORT == 9002
osc, sent = make_osc()
osc.set_avatar(load_avatar(LUNA_AVATAR_ID, osc_root), data)
sent.clear()
osc.apply_emotion_face("excited")
addr, value = sent[0]
assert addr == f"/avatar/parameters/{PARAM}" and value in {l.face for l in fmap.emotions["excited"]}, sent
assert all(a.startswith("/avatar/parameters/") for a, _ in sent) and not any("Heart" in a for a, _ in sent)
osc.settle_look()
osc.face._clock = lambda: time.monotonic() + 60.0       # a minute later
osc.tick_look()
assert (f"/avatar/parameters/{PARAM}", 0) in sent, "she settles back to the normal face"
# the old avatar's face controls are gone for good
sent.clear()
osc.apply_emotion_face("annoyed")
old = {"Blush", "BlushLock", "Happy", "Sleepy", "BlinkEnabled", "Blink", "ExpModL", "ExpModR", "Emotion",
       "VRCFaceBlendH", "VRCFaceBlendV", "VRCEmote", "DoingEmote"}
assert not any(a.rsplit("/", 1)[-1] in old for a, _ in sent), sent
assert not hasattr(osc, "apply_cutesy_smug_face") and not hasattr(osc, "trigger_colibri_blink")
# a gesture brings its own face only while she is silent: mid-sentence the sentence's emotion decides
import asyncio  # noqa: E402

import platforms.vrchat.osc as osc_mod  # noqa: E402

_real_sleep = asyncio.sleep


class _FastAsyncio:
    def __getattr__(self, name):
        return getattr(asyncio, name)

    @staticmethod
    async def sleep(_s):
        await _real_sleep(0)


osc_mod.asyncio = _FastAsyncio()
face_addr = f"/avatar/parameters/{PARAM}"
osc, sent = make_osc()
osc.set_avatar(load_avatar(LUNA_AVATAR_ID, osc_root), data)
osc.vr_tracker = types.SimpleNamespace(speaking=False, HOLD_POSES=(), trigger_pose=lambda *a, **k: None)
sent.clear()
asyncio.run(osc.perform("wave"))
assert (face_addr, fmap.actions["wave"][0].face) in sent, "silent wave: a big smile with it"
osc, sent = make_osc()
osc.set_avatar(load_avatar(LUNA_AVATAR_ID, osc_root), data)
osc.vr_tracker = types.SimpleNamespace(speaking=True, HOLD_POSES=(), trigger_pose=lambda *a, **k: None)
osc.apply_emotion_face("sad")
sad_face = [m for m in sent if m[0] == face_addr][-1]     # (a manga mark may follow it)
asyncio.run(osc.perform("wave"))
assert [m for m in sent if m[0] == face_addr][-1] == sad_face, "talking: the wave does not paint over her sad face"
# ... but an emote inside her avatar brings its own face, also mid-sentence (VRCHAT_EMOTE_FACES=false: it does not)
import platforms.vrchat.avatar_anims as aa  # noqa: E402

_real_table = aa.load_table
aa.load_table = lambda avatar_id, root=None: {"param": "Luna/Anim", "anims": [
    {"name": "giggle", "number": 29, "seconds": 2.7, "loop": False, "mode": "emote"}]}
write_config(osc_root, LUNA_AVATAR_ID, NEW_LIST + [param("Luna/Anim", "Int")])
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
try:
    for flag, own in ((None, True), ("false", False)):
        os.environ.pop("VRCHAT_EMOTE_FACES", None)
        if flag is not None:
            os.environ["VRCHAT_EMOTE_FACES"] = flag
        osc, sent = make_osc()
        osc.set_avatar(load_avatar(LUNA_AVATAR_ID, osc_root), data)
        assert osc.anims.active, "this check needs her avatar's animations on"
        osc.vr_tracker = types.SimpleNamespace(speaking=True, HOLD_POSES=(), trigger_pose=lambda *a, **k: None)
        osc.apply_emotion_face("sad")
        asyncio.run(osc.perform("giggle"))
        assert ("/avatar/parameters/Luna/Anim", 29) in sent, "she giggles either way"
        worn = [m[1] for m in sent if m[0] == face_addr][-1]
        assert (worn in giggle_faces) is own and (worn in sad_faces) is not own, (flag, worn)
finally:
    aa.load_table = _real_table
    os.environ.pop("VRCHAT_AVATAR_ANIMS", None)
    os.environ.pop("VRCHAT_EMOTE_FACES", None)
    write_config(osc_root, LUNA_AVATAR_ID, NEW_LIST)
osc_mod.asyncio = asyncio
# an avatar with no file of ours: the profile loads, but no face is ever sent
other = write_config(osc_root, "avtr_someone-elses", OLD_LIST, name="Borrowed")
osc, sent = make_osc()
osc.set_avatar(load_avatar("avtr_someone-elses", osc_root), load_avatar_data("avtr_someone-elses"))
osc.apply_emotion_face("happy")
osc.settle_look()
osc.tick_look()
assert sent == [], sent
print("sent through set_param OK")

# 9. VRChat's saved OSC list is older than the avatar (it is only written when missing): say so ONCE,
#    keep sending (never dropped for good), and pick the new list up by herself when it appears
write_config(osc_root, LUNA_AVATAR_ID, OLD_LIST)
old_time = time.time() - 3600
os.utime(cfg, (old_time, old_time))
lines = []
watch = ConfigWatch(say=lines.append, root=osc_root, every_s=5.0)
profile = load_avatar(LUNA_AVATAR_ID, osc_root)
assert PARAM in profile.missing(luna_params(data)[0])
missing = watch.loaded(LUNA_AVATAR_ID, profile, data)
assert PARAM in missing and "Luna/HandL" in missing and "Face/Cheek" not in missing, missing
assert len(lines) == 1 and PARAM in lines[0] and "Reset Config" in lines[0] and "LUNA" in lines[0], lines
assert "\n" not in lines[0].strip(), "one line"
for _ in range(3):                                         # every reload of the same stale list
    watch.loaded(LUNA_AVATAR_ID, load_avatar(LUNA_AVATAR_ID, osc_root), data)
assert len(lines) == 1, "said once, not on every reload"
osc, sent = make_osc()
osc.set_avatar(profile, data)
sent.clear()
osc.apply_emotion_face("happy")
assert sent and sent[0][0] == f"/avatar/parameters/{PARAM}", "still sent: a stale list must not eat her face for good"
osc.set_param("Sleepy", True)
assert not any(a.endswith("/Sleepy") for a, _ in sent), "parameters nobody vouches for are still skipped"
# nothing changed on disk: no reload. VRChat rewrites the list: reload, and the good news is said once
assert watch.due(1000.0) is False and watch.due(1001.0) is False
write_config(osc_root, LUNA_AVATAR_ID, NEW_LIST)
assert watch.due(1002.0) is False, "looks at the disk every few seconds, not every tick"
assert watch.due(1006.0) is True
assert watch.loaded(LUNA_AVATAR_ID, load_avatar(LUNA_AVATAR_ID, osc_root), data) == []
assert len(lines) == 2 and "up to date" in lines[1], lines
assert watch.due(1012.0) is False and watch.due(1020.0) is False, "complete: nothing left to wait for"
# no OSC list at all yet (reset, avatar not re-selected): nothing to report, and she notices when it appears
cfg.unlink()
assert watch.loaded(LUNA_AVATAR_ID, None, data) == [] and len(lines) == 2
assert watch.due(1030.0) is False
write_config(osc_root, LUNA_AVATAR_ID, NEW_LIST)
assert watch.due(1036.0) is True
# an avatar we have no notes on never nags
assert watch.loaded("avtr_someone-elses", load_avatar("avtr_someone-elses", osc_root), None) == []
assert len(lines) == 2 and watch.due(2000.0) is False
print("stale OSC list said once OK")

# 10. The agent's wiring: life_loop keeps the moments ending and reloads a renewed OSC list by itself
import platforms.vrchat.vrchat_luna as vl  # noqa: E402


async def life():
    ticks, reloads, listening = [], [], []
    agent = object.__new__(vl.LunaInVRChat)
    agent.speaking, agent.thinking = False, False
    agent.last_vrc_talk_ts, agent._last_speak_end_ts = 0.0, 0.0
    agent._world_voice_log = types.SimpleNamespace(last=lambda: 0.0)
    agent.osc = types.SimpleNamespace(
        tick_look=lambda calm=True: ticks.append(calm),
        vr_tracker=types.SimpleNamespace(set_listening=listening.append))
    due = iter([False, True, False, False, False, False, False, False])
    agent.avatar_watch = types.SimpleNamespace(avatar_id="avtr_x", due=lambda now: next(due, False))
    agent.load_avatar_profile = lambda avatar_id, retry=True: reloads.append((avatar_id, retry))
    task = asyncio.create_task(agent.life_loop())
    await asyncio.sleep(0.35)
    agent.speaking = True
    await asyncio.sleep(0.25)
    task.cancel()
    assert len(ticks) >= 4 and ticks[0] is True and ticks[-1] is False, ticks
    assert reloads == [("avtr_x", False)], reloads
    assert listening, "and the rest of the loop still runs"

asyncio.run(life())
print("life loop wiring OK")

print("\nALL FACE TESTS PASSED")
