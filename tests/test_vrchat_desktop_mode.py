"""Desktop "light" mode: emote fallbacks for every body action + SteamVR fallback (no VRChat, no SteamVR)."""
import asyncio
import json
import os
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.osc as osc_mod  # noqa: E402
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat.avatar_profile import AvatarMapping  # noqa: E402
from platforms.vrchat.osc import DESKTOP_EMOTE, NEW_BODY_MOVES, VRChatOSC  # noqa: E402

_real_asyncio = asyncio


class _FastAsyncio:
    """osc.py's asyncio, but sleeps are instant (emotes hold for seconds otherwise)."""

    def __getattr__(self, name):
        return getattr(_real_asyncio, name)

    @staticmethod
    async def sleep(_s):
        await _real_asyncio.sleep(0)


osc_mod.asyncio = _FastAsyncio()


def make_osc(use_vr=False):
    sent = []
    osc = object.__new__(VRChatOSC)
    osc.use_vr = use_vr
    osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
    osc.recent_self_sets = {}
    osc.current_emotion = "smug"
    osc.approach_hook = None
    osc._move_lock = asyncio.Lock()
    osc._drive_target, osc._drive_target_ts, osc._drive_task, osc.drive_state = (0.0, 0.0), 0.0, None, (0.0, 0.0)
    osc.vr_tracker = types.SimpleNamespace(speaking=False, HOLD_POSES=(), fbt=False,
                                           trigger_pose=lambda *a, **k: None, set_locomotion=lambda **k: None,
                                           reset_locomotion=lambda: None, end_hold_pose=lambda *a, **k: None)
    return osc, sent


def emotes(sent):
    return [v for a, v in sent if a == "/avatar/parameters/VRCEmote" and v]


async def run(osc, action):
    await osc.perform(action)


# 1. Desktop: every action with a default emote plays exactly that emote, and resets to 0 afterwards
for action, emote_id in DESKTOP_EMOTE.items():
    osc, sent = make_osc()
    asyncio.run(run(osc, action))
    assert emotes(sent) == [emote_id], (action, emotes(sent))
    assert sent[-1] != ("/avatar/parameters/VRCEmote", emote_id), f"{action}: emote left running"
print(f"desktop emotes OK ({len(DESKTOP_EMOTE)} actions)")

# 2. Desktop moves with no built-in clip still make a face (and never a stray emote)
for action in ("shrug_big", "crouch", "sit_floor"):
    assert action in NEW_BODY_MOVES and action not in DESKTOP_EMOTE
    osc, sent = make_osc()
    asyncio.run(run(osc, action))
    assert not emotes(sent) and any(a.endswith("/Emotion") for a, _ in sent), (action, sent)
print("face-only desktop moves OK")

# 3. Per-avatar mapping overrides the emote, and can give a face-only move a clip
osc, sent = make_osc()
osc.set_avatar(None, AvatarMapping(emotes={"wave": 3, "sit_floor": 6}))
asyncio.run(run(osc, "wave"))
asyncio.run(run(osc, "sit_floor"))
assert emotes(sent) == [3, 6], emotes(sent)
print("mapping overrides OK")

# 4. VR mode keeps its live poses: no emote for arm moves, leg moves stay silent without FBT
osc, sent = make_osc(use_vr=True)
for action in ("wave", "hug", "kick", "flex"):
    asyncio.run(run(osc, action))
assert not emotes(sent), emotes(sent)
print("VR mode unchanged OK")

# 5. SteamVR fallback: VR asked for, SteamVR won't start -> Desktop (unless the fallback is off)
vl._configure_vrchat_registry_for_luna = lambda: None
vl._find_vrc_dir = lambda: None
vl._ensure_steamvr_running = lambda wait_s=25.0: False
os.environ.pop("VRCHAT_VR_FALLBACK", None)
assert vl.ensure_luna_vrchat_window(use_vr=True) is False
os.environ["VRCHAT_VR_FALLBACK"] = "false"
assert vl.ensure_luna_vrchat_window(use_vr=True) is True
os.environ.pop("VRCHAT_VR_FALLBACK")
vl._ensure_steamvr_running = lambda wait_s=25.0: True
assert vl.ensure_luna_vrchat_window(use_vr=True) is True
assert vl.ensure_luna_vrchat_window(use_vr=False) is False
print("SteamVR fallback OK")

# 6. After a fallback, a 'restart' (--resume) brain doesn't bring --vr back
flags = Path(tempfile.mkdtemp()) / "last_launch.json"
assert vl.resolve_launch_flags(["--vr", "--listen"], path=flags) == ["--vr", "--listen"]
vl.forget_launch_flag("--vr", path=flags)
assert json.loads(flags.read_text(encoding="utf-8")) == ["--listen"]
assert "--vr" not in vl.resolve_launch_flags(["--resume"], path=flags)
vl.forget_launch_flag("--vr", path=flags.parent / "missing.json")  # no file: silently nothing
print("resume flags OK")

print("\nALL DESKTOP MODE TESTS PASSED")
