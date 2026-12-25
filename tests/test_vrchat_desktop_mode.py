"""Desktop "light" mode: every body action runs without SteamVR and without the old avatar's
built-in emotes, + SteamVR fallback (no VRChat, no SteamVR)."""
import asyncio
import json
import os
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("VRCHAT_FACE", None)
os.environ.pop("VRCHAT_HANDS", None)
import platforms.vrchat.osc as osc_mod  # noqa: E402
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from luna.brain import VALID_ACTIONS  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, load_avatar_data, luna_params  # noqa: E402
from platforms.vrchat.face import Face  # noqa: E402
from platforms.vrchat.hands import Hands  # noqa: E402
from platforms.vrchat.osc import NEW_BODY_MOVES, VRChatOSC  # noqa: E402

_real_asyncio = asyncio


class _FastAsyncio:
    """osc.py's asyncio, but sleeps are instant (gestures hold for seconds otherwise)."""

    def __getattr__(self, name):
        return getattr(_real_asyncio, name)

    @staticmethod
    async def sleep(_s):
        await _real_asyncio.sleep(0)


osc_mod.asyncio = _FastAsyncio()
LUNA = load_avatar_data(LUNA_AVATAR_ID)                     # our notes on her own avatar
HER_PARAMS = set(luna_params(LUNA)[0])
# Everything the old public avatar (Colibri Blind) was driven with. None of it exists any more.
OLD_AVATAR = {"VRCEmote", "DoingEmote", "Blush", "BlushLock", "Happy", "Sleepy", "BlinkEnabled", "Blink",
              "ExpModL", "ExpModR", "Emotion", "VRCFaceBlendH", "VRCFaceBlendV", "Headpat", "Boop", "Slap",
              "Sticc", "EmoteRand_Boop", "EmoteRand_Slap"}


def make_osc(use_vr=False, data=None, walk=False):
    sent = []
    osc = object.__new__(VRChatOSC)
    osc.use_vr = use_vr
    osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
    osc.recent_self_sets = {}
    osc.approach_hook = None
    osc._move_lock = asyncio.Lock()
    osc._drive_target, osc._drive_target_ts, osc._drive_task, osc.drive_state = (0.0, 0.0), 0.0, None, (0.0, 0.0)
    osc.poses = []
    osc.vr_tracker = types.SimpleNamespace(speaking=False, HOLD_POSES=(),
                                           trigger_pose=lambda a, **k: osc.poses.append(a),
                                           set_locomotion=lambda **k: None,
                                           reset_locomotion=lambda: None, end_hold_pose=lambda *a, **k: None)
    osc.face, osc.hands = Face(osc.set_param), Hands(osc.set_param)
    osc.set_avatar(None, data)
    if not walk:                                # walking itself is test_vrchat_walk / test_vrchat_drive
        osc.steps = []

        async def step(*a, **k):
            osc.steps.append((a, k))
        osc.move = osc.turn = osc.jump = step
    sent.clear()
    return osc, sent


def params(sent):
    return {a[len("/avatar/parameters/"):] for a, _ in sent if a.startswith("/avatar/parameters/")}


async def run(osc, action):
    await osc.perform(action)


# 1. Every action the brain may send runs in Desktop and in VR, and only ever touches the face and
#    hand parameters named in her avatar file: never the old avatar's emotes or face controls
handled = (set(osc_mod.GESTURE_SECONDS) | set(osc_mod.FIXED_STEPS) | set(NEW_BODY_MOVES)
           | {"stop", "hug", "happy_hop", "look_around", "wander_step", "curious_approach", "step_back"})
assert VALID_ACTIONS <= handled, f"no body code for: {VALID_ACTIONS - handled}"
touched = set()
for use_vr in (False, True):
    for action in sorted(VALID_ACTIONS):
        osc, sent = make_osc(use_vr, LUNA)
        asyncio.run(run(osc, action))
        used = params(sent)
        assert used <= HER_PARAMS, (action, used - HER_PARAMS)
        assert not used & OLD_AVATAR, (action, used & OLD_AVATAR)
        touched |= used
        assert osc.poses and osc.poses[0] == action or action == "hug", f"{action}: the pose stream is told"
assert {"Luna/Face", "Luna/HandL", "Luna/HandR"} <= touched, touched
for gone in ("DESKTOP_EMOTE", "EMOTE_ONLY", "ARM_GESTURES", "EMOTION_FACE"):
    assert not hasattr(osc_mod, gone), f"{gone} belonged to the old avatar"
for gone in ("emote", "desktop_emote", "apply_cutesy_smug_face", "trigger_colibri_blink", "restore_face"):
    assert not hasattr(VRChatOSC, gone), f"VRChatOSC.{gone} belonged to the old avatar"
for gone in ("backflip", "sad_kick", "play_dead"):         # they were nothing but the old avatar's clips
    assert gone not in VALID_ACTIONS and osc_mod.detect_movement_request(f"do a {gone}")[1] != gone
print(f"every action in Desktop and VR OK ({len(VALID_ACTIONS)} actions, old avatar controls never sent)")

# 2. An avatar she has no notes on: the same actions send no avatar parameter at all
for use_vr in (False, True):
    for action in sorted(VALID_ACTIONS):
        osc, sent = make_osc(use_vr, None)
        asyncio.run(run(osc, action))
        assert not params(sent), (action, params(sent))
print("unknown avatar: no avatar parameters OK")

# 3. Desktop has no arms to pose: a bounce becomes a real jump, and a removed leg move does nothing
osc, sent = make_osc(use_vr=False, data=LUNA)
asyncio.run(run(osc, "squat_bounce"))
assert len(osc.steps) == 1, "Desktop squat_bounce = one jump"
osc, sent = make_osc(use_vr=True, data=LUNA)
asyncio.run(run(osc, "squat_bounce"))
assert osc.steps == [], "VR: the pose stream bounces her, no jump"
for use_vr in (False, True):
    osc, sent = make_osc(use_vr, LUNA)
    asyncio.run(run(osc, "kick"))
    assert sent == [] and osc.steps == [], "an action that no longer exists is a no-op"
# a hug opens her hands when the hug pose starts (after she has walked up), not before
osc, sent = make_osc(use_vr=True, data=LUNA)
order = []
osc.vr_tracker.trigger_pose = lambda a, **k: order.append(("pose", a))
_send = osc.client.send_message
osc.client.send_message = lambda a, v: (order.append(("osc", a, v)), _send(a, v))


async def walked_up(_stop_hr):
    order.append(("walked",))
osc.approach_hook = walked_up
asyncio.run(run(osc, "hug"))
assert order[0] == ("walked",) and order[1] == ("pose", "hug"), order
assert ("osc", "/avatar/parameters/Luna/HandL", 2) in order[2:], order
print("Desktop jump, removed move, hug order OK")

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
