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
    find_avatar_json, load_avatar, load_mapping, load_profile,
)
from platforms.vrchat.avatar_sense import AvatarSense  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402

AVTR = "avtr_test-0001"
PORT = 19481


def param(name, typ, settable=True):
    io = {"address": f"/avatar/parameters/{name}", "type": typ}
    return {"name": name, "input": io, "output": io} if settable else {"name": name, "output": io}


CONFIG = {"id": AVTR, "name": "Test Fox", "parameters": [
    param("VRCEmote", "Int"), param("Blush", "Float"), param("Happy", "Bool"), param("Emotion", "Int"),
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
assert prof.name == "Test Fox" and prof.has("Blush") and not prof.has("VelocityMagnitude")
assert prof.type_of("VelocityMagnitude") == "Float" and "Sleepy" in prof.missing()
assert "missing:" in prof.summary()
bad = tmp / "bad.json"
bad.write_text("{not json", encoding="utf-8")
assert load_profile(bad) is None
print("find + parse OK")

# 2. Type coercion
assert prof.coerce("VRCEmote", 2.7) == 3 and isinstance(prof.coerce("VRCEmote", 2.7), int)
assert prof.coerce("Blush", 1) == 1.0 and isinstance(prof.coerce("Blush", 1), float)
assert prof.coerce("Happy", 0) is False and prof.coerce("Unknown", "x") == "x"
print("coercion OK")

# 3. Mapping file: faces + emotes, bad entries ignored, missing file -> empty
maps = tmp / "avatars"
maps.mkdir()
(maps / f"{AVTR}.json").write_text(json.dumps({
    "faces": {"Happy": {"Smile": True, "Blush": 0.4}, "broken": 5},
    "emotes": {"wave": 2, "boop": "x"},
}), encoding="utf-8")
m = load_mapping(AVTR, maps)
assert m.faces == {"happy": {"Smile": True, "Blush": 0.4}} and m.emotes == {"wave": 2}
assert load_mapping("avtr_none", maps).faces == {}
print("mapping OK")

# 4. osc.set_param: unknown avatar sends everything; known avatar skips missing (logged once) and coerces
sent = []
osc = object.__new__(VRChatOSC)
osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
osc.recent_self_sets = {}
osc.set_param("Sleepy", True)
assert sent == [("/avatar/parameters/Sleepy", True)], "no profile -> unchanged behaviour"
osc.set_avatar(prof, m)
sent.clear()
osc.recent_self_sets.clear()
osc.set_param("Sleepy", True)
osc.set_param("Sleepy", False)
osc.set_param("VRCEmote", 4.0)
assert sent == [("/avatar/parameters/VRCEmote", 4)], sent
assert osc.skipped_params == {"Sleepy"} and "Sleepy" not in osc.recent_self_sets
print("set_param skip + coerce OK")

# 5. Faces: mapping face replaces the built-in Colibri face; emotes: mapping first, then defaults
sent.clear()
osc.current_emotion = "smug"
osc.apply_emotion_face("happy")
assert sorted(sent) == [("/avatar/parameters/Blush", 0.4), ("/avatar/parameters/Smile", True)], sent
sent.clear()
osc.apply_emotion_face("annoyed")  # no mapping face -> Colibri face, filtered to what this avatar has
names = {a.rsplit("/", 1)[1] for a, _ in sent}
assert names <= set(prof.inputs) and "Happy" in names, names
assert osc.desktop_emote("wave") == 2 and osc.desktop_emote("clap") == 2 and osc.desktop_emote("nope") is None
osc.set_avatar(None)
assert osc.desktop_emote("wave") == 1
print("faces + emotes OK")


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

agent = object.__new__(vl.LunaInVRChat)
agent.osc = osc
agent.loop = FakeLoop()
orig = (vl.load_avatar, vl.load_mapping)
vl.load_avatar = lambda aid: load_avatar(aid, osc_root)
vl.load_mapping = lambda aid: load_mapping(aid, maps)
try:
    assert agent.load_avatar_profile(AVTR) and osc.avatar_profile.name == "Test Fox"
    assert osc.avatar_mapping.emotes == {"wave": 2}
    assert not agent.load_avatar_profile("avtr_new") and osc.avatar_profile is None
    assert len(agent.loop.later) == 1 and agent.loop.later[0][2] == ("avtr_new", False), agent.loop.later
    assert not agent.load_avatar_profile("avtr_new", False) and len(agent.loop.later) == 1, "retries only once"
finally:
    vl.load_avatar, vl.load_mapping = orig
print("agent wiring OK")
print("\nALL AVATAR PROFILE TESTS PASSED")
