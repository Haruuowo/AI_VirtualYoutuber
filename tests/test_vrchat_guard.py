"""Wrong-account guard + VISION_PROVIDER (no VRChat, no network)."""
import asyncio
import os
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat.osc import _GatedClient  # noqa: E402
from platforms.vrchat.world_watcher import VRChatWorldState  # noqa: E402

vl.LATENCY_LOG_PATH = Path(tempfile.gettempdir()) / "luna_latency_test.jsonl"

# 1. wrong_account(): only for a confirmed Profile 1 log logged into the main account
w = VRChatWorldState(self_name="kairu!")
w.main_account = "DumAlcoholicPa3"
w.luna_account, w.luna_log_is_profile1 = "DumAlcoholicPa3", True
assert w.wrong_account()
w.luna_account = "kairu!"
assert not w.wrong_account()
w.luna_account, w.luna_log_is_profile1 = "DumAlcoholicPa3", False   # not her log: can't be sure
assert not w.wrong_account()
w.luna_account = ""
assert not w.wrong_account()
print("wrong_account OK")

# 2. Gated OSC client drops everything while closed
sent = []
inner = types.SimpleNamespace(send_message=lambda a, v: sent.append(a))
gate = {"open": True}
c = _GatedClient(inner, lambda: gate["open"])
c.send_message("/chatbox/input", "hi")
gate["open"] = False
c.send_message("/chatbox/input", "as kai?!")
c.send_message("/input/Vertical", 1.0)
assert sent == ["/chatbox/input"], sent
print("OSC gate OK")


# 3. Conductor drops everything while on the wrong account, resumes after
async def conductor():
    spoken = []
    luna = object.__new__(vl.LunaInVRChat)
    luna.events, luna.loop, luna.busy, luna.thinking = asyncio.PriorityQueue(), asyncio.get_running_loop(), False, False
    luna.osc = types.SimpleNamespace(typing=lambda on: None)
    luna.args = types.SimpleNamespace(wake_word=False)
    luna._recent_self = []
    luna.quiet = vl.quiet_mode.QuietMode()
    wrong = {"v": True}
    luna.world = types.SimpleNamespace(wrong_account=lambda: wrong["v"])

    async def respond(user, text, timing=None):
        spoken.append(text)
    luna.respond = respond
    task = asyncio.create_task(luna.conductor_loop())
    luna.enqueue(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user="Kai", text="said while wrong"))
    await asyncio.sleep(0.1)
    wrong["v"] = False
    luna.enqueue(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user="Kai", text="said after fix"))
    await asyncio.sleep(0.1)
    task.cancel()
    assert spoken == ["said after fix"], spoken
asyncio.run(conductor())
print("conductor guard OK")

# 4. VISION_PROVIDER=groq keeps Gemini's quota untouched; local never calls the cloud
os.environ["GEMINI_API_KEY"] = "fake-key-for-test"
from platforms.vrchat.vision import VRChatVision  # noqa: E402
os.environ["VISION_PROVIDER"] = "groq"
assert VRChatVision().gemini_key == ""
os.environ["VISION_PROVIDER"] = "local"
v = VRChatVision()
assert not hasattr(v, "_analyze_local_opencv"), "no invented description when the cloud is off"
assert v._call_vision_sync(types.SimpleNamespace(save=lambda *a, **k: None)) == {"scene": "", "source": "none"}
os.environ["VISION_PROVIDER"] = "auto"
assert VRChatVision().gemini_key == "fake-key-for-test"
print("VISION_PROVIDER OK")
print("\nALL GUARD CHECKS PASSED")
