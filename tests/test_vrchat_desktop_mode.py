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
    osc.vr_tracker = types.SimpleNamespace(speaking=False, HOLD_POSES=(),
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

# 4. VR mode keeps its live poses: no emote for arm moves, and a removed leg move does nothing
osc, sent = make_osc(use_vr=True)
for action in ("wave", "hug", "kick", "flex"):
    asyncio.run(run(osc, action))
assert not emotes(sent), emotes(sent)
print("VR mode unchanged OK")

# 4b. The 60 Hz pose stream only starts when there is a VR body to drive (nothing listens in Desktop mode)
started = []
_real_start = osc_mod.VirtualVRPoseController.start
osc_mod.VirtualVRPoseController.start = lambda self: started.append(self)
try:
    desk = VRChatOSC(port=59999, use_vr=False)     # an unused local port: nothing is sent anywhere
    assert started == [] and desk.vr_tracker is not None, "the tracker object still holds her speaking state"
    vr = VRChatOSC(port=59999, use_vr=True)
    assert started == [vr.vr_tracker]
    # With no port set anywhere she talks to HER VRChat (9002), never to the user's own (9000)
    _saved_port = os.environ.pop("VRCHAT_OSC_PORT", None)
    try:
        assert VRChatOSC(use_vr=False).port == osc_mod.LUNA_OSC_PORT == 9002
        os.environ["VRCHAT_OSC_PORT"] = ""
        assert VRChatOSC(use_vr=False).port == 9002, "an empty setting is not port 9000 either"
    finally:
        os.environ.pop("VRCHAT_OSC_PORT", None)
        if _saved_port is not None:
            os.environ["VRCHAT_OSC_PORT"] = _saved_port
finally:
    osc_mod.VirtualVRPoseController.start = _real_start
assert set(osc_mod.ARM_GESTURES) | set(osc_mod.EMOTE_ONLY) <= set(osc_mod.DESKTOP_EMOTE), "every emote has a clip"
for name, (method, kwargs) in osc_mod.FIXED_STEPS.items():
    assert callable(getattr(VRChatOSC, method)), name
print("pose stream only in VR OK")

# 5. SteamVR fallback: VR asked for, SteamVR won't start -> Desktop (unless the fallback is off)
from platforms.vrchat import launcher  # noqa: E402
launcher.configure_vrchat_registry_for_luna = lambda: None
launcher._find_vrc_dir = lambda: None
launcher._ensure_steamvr_running = lambda wait_s=25.0: False
os.environ.pop("VRCHAT_VR_FALLBACK", None)
assert launcher.ensure_luna_vrchat_window(use_vr=True) is False
os.environ["VRCHAT_VR_FALLBACK"] = "false"
assert launcher.ensure_luna_vrchat_window(use_vr=True) is True
os.environ.pop("VRCHAT_VR_FALLBACK")
launcher._ensure_steamvr_running = lambda wait_s=25.0: True
assert launcher.ensure_luna_vrchat_window(use_vr=True) is True
assert launcher.ensure_luna_vrchat_window(use_vr=False) is False
assert vl.ensure_luna_vrchat_window is launcher.ensure_luna_vrchat_window, "the main file uses the launcher's copy"
print("SteamVR fallback OK")

# 5b. Only --profile=1 is ever Luna's VRChat, and she is always started on her own OSC ports
assert launcher.is_luna_cmdline(r"C:\VRChat\VRChat.exe --profile=1 --no-vr")
assert not launcher.is_luna_cmdline(r"C:\VRChat\VRChat.exe --profile=0")
assert not launcher.is_luna_cmdline(r"C:\VRChat\VRChat.exe") and not launcher.is_luna_cmdline("")
assert not launcher.is_luna_cmdline("VRChat.exe --profile=1 --profile=0"), "anything naming profile 0 is left alone"
args = launcher.luna_launch_args(Path("X:/VRChat"), use_vr=False, url="vrchat://launch?id=wrld_1")
assert args[1] == "--profile=1" and "--no-vr" in args and args[-1] == "vrchat://launch?id=wrld_1"
assert "--osc=9002:127.0.0.1:9003" in args and not any("9000" in a or "profile=0" in a for a in args)
vr_args = launcher.luna_launch_args(Path("X:/VRChat"), use_vr=True)
assert "--no-vr" not in vr_args and not vr_args[-1].startswith("vrchat://")
print("profile and launch args OK")

# 6. After a fallback, a 'restart' (--resume) brain doesn't bring --vr back
flags = Path(tempfile.mkdtemp()) / "last_launch.json"
assert vl.resolve_launch_flags(["--vr", "--listen"], path=flags) == ["--vr", "--listen"]
vl.forget_launch_flag("--vr", path=flags)
assert json.loads(flags.read_text(encoding="utf-8")) == ["--listen"]
assert "--vr" not in vl.resolve_launch_flags(["--resume"], path=flags)
vl.forget_launch_flag("--vr", path=flags.parent / "missing.json")  # no file: silently nothing
print("resume flags OK")

print("\nALL DESKTOP MODE TESTS PASSED")
