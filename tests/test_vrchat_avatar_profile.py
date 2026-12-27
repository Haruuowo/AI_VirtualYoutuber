"""Avatar profiles: VRChat's OSC avatar config -> only send params the avatar has (no VRChat, no network)."""
import asyncio
import json
import os
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pythonosc.udp_client import SimpleUDPClient  # noqa: E402

from platforms.vrchat.avatar_profile import (  # noqa: E402
    LUNA_AVATAR_ID, ConfigWatch, find_avatar_json, load_avatar, load_avatar_data, load_profile, luna_params,
    touch_sensors,
)
from platforms.vrchat.avatar_sense import AvatarSense  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402

AVTR = "avtr_test-0001"
PORT = 19481


def param(name, typ, settable=True):
    io = {"address": f"/avatar/parameters/{name}", "type": typ}
    return {"name": name, "input": io, "output": io} if settable else {"name": name, "output": io}


CONFIG = {"id": AVTR, "name": "Test Fox", "parameters": [
    param("Outfit", "Int"), param("Glow", "Float"), param("Hat", "Bool"), param("Luna/Face", "Int"),
    param("Smile", "Bool"), param("VelocityMagnitude", "Float", settable=False),
]}

tmp = Path(tempfile.mkdtemp())
osc_root = tmp / "OSC"
for user, age in (("usr_old", 100), ("usr_new", 0)):
    d = osc_root / user / "Avatars"
    d.mkdir(parents=True)
    f = d / f"{AVTR}.json"
    f.write_text(json.dumps(CONFIG), encoding="utf-8-sig")  # VRChat writes a BOM
    t = time.time() - age
    os.utime(f, (t, t))

# 1. Find + parse: newest of both accounts' copies, inputs vs output-only, BOM tolerated
path = find_avatar_json(AVTR, osc_root)
assert path is not None and path.parent.parent.name == "usr_new", path
assert find_avatar_json("avtr_nope", osc_root) is None and find_avatar_json(AVTR, tmp / "missing") is None
prof = load_avatar(AVTR, osc_root)
assert prof.name == "Test Fox" and prof.has("Glow") and not prof.has("VelocityMagnitude")
assert prof.type_of("VelocityMagnitude") == "Float"
assert prof.missing(["Hat", "Sleepy", "VelocityMagnitude"]) == ["Sleepy", "VelocityMagnitude"], "not settable = missing"
assert "missing: Sleepy" in prof.summary(["Hat", "Sleepy"]) and "all of Luna's parameters present" in prof.summary(["Hat"])
assert "no notes of ours" in prof.summary(), "an avatar we have no file for says so, instead of a list of old names"
bad = tmp / "bad.json"
bad.write_text("{not json", encoding="utf-8")
assert load_profile(bad) is None
print("find + parse OK")

# 2. Type coercion
assert prof.coerce("Outfit", 2.7) == 3 and isinstance(prof.coerce("Outfit", 2.7), int)
assert prof.coerce("Glow", 1) == 1.0 and isinstance(prof.coerce("Glow", 1), float)
assert prof.coerce("Hat", 0) is False and prof.coerce("Unknown", "x") == "x"
print("coercion OK")

# 4. osc.set_param: unknown avatar sends everything; known avatar skips missing (logged once) and coerces
sent = []
osc = object.__new__(VRChatOSC)
osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
osc.recent_self_sets = {}
osc.set_param("Sleepy", True)
assert sent == [("/avatar/parameters/Sleepy", True)], "no profile -> unchanged behaviour"
osc.set_avatar(prof)
sent.clear()
osc.recent_self_sets.clear()
osc.set_param("Sleepy", True)
osc.set_param("Sleepy", False)
osc.set_param("Outfit", 4.0)
assert sent == [("/avatar/parameters/Outfit", 4)], sent
assert osc.skipped_params == {"Sleepy"} and "Sleepy" not in osc.recent_self_sets
print("set_param skip + coerce OK")

# 5. Her own notes per avatar (platforms/vrchat/avatars/<id>.json): the default avatar is her own, the
#    parameters she sets come from that file, and an avatar without a file gets nothing sent
luna_data = load_avatar_data(LUNA_AVATAR_ID)
sets, reads = luna_params(luna_data)
assert sets[0] == "Luna/Face" and {"Luna/HandL", "Luna/HandR"} <= set(sets), sets
assert sum(r.startswith("Radar/") for r in reads) == 6 and sum(r.startswith("Wall/") for r in reads) == 4, reads
assert touch_sensors(luna_data) == {"Touch/Headpat": "headpat", "Touch/Boop": "boop", "Touch/Slap": "slap",
                                    "Touch/Hug": "hug", "Touch/CheekL": "cheek_l", "Touch/CheekR": "cheek_r"}, \
    "her six touch sensors (a cheek sensor names its side)"
assert set(touch_sensors(luna_data)) <= set(reads), "VRChat's saved list is checked for them"
assert touch_sensors({"touch": {"sensors": {"Contact/Head": "Headpat", "_note": "x"}}}) == {"Contact/Head": "headpat"}
assert luna_params(None) == ([], []) and touch_sensors(None) == {}
sent.clear()
osc.apply_emotion_face("annoyed")                      # a bare object: no face at all, and no crash
osc.set_avatar(prof, None)                             # "Test Fox": a profile, but no notes of ours
osc.apply_emotion_face("annoyed")
osc.settle_look()
osc.tick_look()
assert sent == [], f"an avatar we have no notes on gets no face: {sent}"
# her own avatar with a stale VRChat list (her hand parameters are not in it yet): sent regardless,
# with the right type once VRChat's list knows them
osc.set_avatar(prof, luna_data)
assert "Luna/HandL" in osc.known_params and not prof.has("Luna/HandL")
sent.clear()
osc.set_param("Luna/HandL", 2)
osc.set_param("Luna/Face", 4.0)
osc.set_param("Sleepy", True)
assert sent == [("/avatar/parameters/Luna/HandL", 2), ("/avatar/parameters/Luna/Face", 4)], sent
osc.set_avatar(prof)
print("her own avatar notes OK")


# 6. AvatarSense: /avatar/change fires the hook with the new id and clears the old avatar's params
async def change_check():
    sense = AvatarSense(port=PORT, debug=False)
    ids = []
    sense.on_avatar_change(ids.append)
    assert sense.start(asyncio.get_running_loop())
    tx = SimpleUDPClient("127.0.0.1", PORT)
    try:
        tx.send_message("/avatar/parameters/Seated", True)
        t0 = time.monotonic()
        while sense.get("Seated") is None and time.monotonic() - t0 < 1.5:
            await asyncio.sleep(0.01)
        tx.send_message("/avatar/change", AVTR)
        t0 = time.monotonic()
        while not ids and time.monotonic() - t0 < 1.5:
            await asyncio.sleep(0.01)
        assert ids == [AVTR] and sense.avatar_id == AVTR, ids
        assert sense.get("Seated") is None, "old avatar params cleared"
    finally:
        sense.stop()

asyncio.run(change_check())
print("avatar change OK")


# 7. Agent wiring: load_avatar_profile sets the profile, retries once, then falls back to "send all"
class FakeLoop:
    def __init__(self):
        self.later = []

    def call_later(self, delay, fn, *args):
        self.later.append((delay, fn, args))


import platforms.vrchat.vrchat_luna as vl  # noqa: E402

from platforms.vrchat.touch import TouchReactor  # noqa: E402

said = []
agent = object.__new__(vl.LunaInVRChat)
agent.osc = osc
agent.loop = FakeLoop()
agent.touch = TouchReactor(agent)
agent.avatar_watch = ConfigWatch(say=said.append, root=osc_root)
orig, orig_data = vl.load_avatar, vl.load_avatar_data
vl.load_avatar = lambda aid: load_avatar(aid, osc_root)
notes = {AVTR: {"id": AVTR, "face": {"param": "Luna/Face", "faces": {"Joy": 9}, "emotions": {"happy": ["Joy"]}},
                "hands": {"left": "Luna/HandL", "right": "Luna/HandR", "shapes": {"relaxed": 0, "open": 2},
                          "actions": {"wave": {"right": "open"}}},
                "touch": {"sensors": {"Contact/Head": "headpat"}}}}
vl.load_avatar_data = lambda aid: notes.get(aid)
try:
    assert agent.load_avatar_profile(AVTR) and osc.avatar_profile.name == "Test Fox"
    assert osc.known_params == {"Luna/Face", "Luna/HandL", "Luna/HandR"}, "the agent hands our notes to her body"
    assert agent.touch.sensors == {"Contact/Head": "headpat"}, "and her touch sensors to the touch reactor"
    assert len(said) == 1 and "Luna/HandL" in said[0] and "Luna/Face" not in said[0], said
    assert agent.avatar_watch.avatar_id == AVTR
    assert not agent.load_avatar_profile("avtr_new") and osc.avatar_profile is None
    assert osc.known_params == frozenset() and agent.touch.sensors == {}, "the old avatar's notes are dropped"
    assert len(agent.loop.later) == 1 and agent.loop.later[0][2] == ("avtr_new", False), agent.loop.later
    assert not agent.load_avatar_profile("avtr_new", False) and len(agent.loop.later) == 1, "retries only once"
    assert len(said) == 1, "an avatar without notes never nags"
finally:
    vl.load_avatar, vl.load_avatar_data = orig, orig_data
print("agent wiring OK")
print("\nALL AVATAR PROFILE TESTS PASSED")
