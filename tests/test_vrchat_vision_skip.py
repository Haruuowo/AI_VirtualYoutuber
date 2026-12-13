"""Cheaper eyes: background looks skip the cloud while the view is unchanged (no VRChat, no API calls)."""
import asyncio
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vision as vision  # noqa: E402
from platforms.vrchat.vision import SceneChangeGate, VRChatVision, frame_signature  # noqa: E402

rng = np.random.default_rng(7)
room = Image.fromarray(rng.integers(40, 200, (216, 384, 3), dtype=np.uint8))
arr = np.asarray(room).copy()
arr[:, 150:260] = 250                       # someone in a white outfit steps into the middle
someone = Image.fromarray(arr)
noisy = Image.fromarray(np.clip(np.asarray(room).astype(int) + rng.integers(-6, 7, (216, 384, 3)), 0, 255)
                        .astype(np.uint8))  # same view, compression / lighting flicker

# 1. Gate: first look always, same view skipped, real change or old view -> look again
gate = SceneChangeGate(threshold=0.10, max_age_s=180)
s_room, s_someone, s_noisy = frame_signature(room), frame_signature(someone), frame_signature(noisy)
assert s_room.shape == (18, 32) and 0.0 <= s_room.min() and s_room.max() <= 1.0
assert gate.worth_a_look(s_room, now=0.0), "first look"
gate.mark(s_room, now=0.0)
assert gate.change(s_noisy) < 0.10 and not gate.worth_a_look(s_noisy, now=30.0), "flicker is not a change"
assert gate.change(s_someone) >= 0.10 and gate.worth_a_look(s_someone, now=30.0), "new person is a change"
assert gate.worth_a_look(s_noisy, now=181.0), "never skips longer than max_age_s"
print(f"gate OK (flicker {gate.change(s_noisy):.2f}, new person {gate.change(s_someone):.2f})")

# 2. VRChatVision.look(): fake capture + fake cloud, count real calls
frames = []
calls = []
vision.capture_luna_vrchat_frame = lambda: frames[-1]
vision.is_facing_blank_wall = lambda img: False


def fake_cloud(self, img, question=None):
    calls.append(question)
    return {"scene": f"view #{len(calls)}", "source": "cloud"}


_real_call_vision_sync = VRChatVision._call_vision_sync
VRChatVision._call_vision_sync = fake_cloud
os.environ.pop("VRCHAT_VISION_CHANGE_SKIP", None)
eyes = VRChatVision()
assert eyes.change_gate is not None


async def scenario():
    frames.append(room)
    r1 = await eyes.look(background=True)                  # first look: real
    frames.append(noisy)
    r2 = await eyes.look(background=True)                  # unchanged: cached
    r3 = await eyes.look(question="what do you see?")      # someone asked: always real
    r4 = await eyes.look()                                 # not background: real
    frames.append(someone)
    r5 = await eyes.look(background=True)                  # changed: real
    return r1, r2, r3, r4, r5

r1, r2, r3, r4, r5 = asyncio.run(scenario())
assert r1["scene"] == "view #1" and not r1.get("cached")
assert r2 == {"scene": "view #1", "source": "cloud", "cached": True}, r2
assert r3["scene"] == "view #2" and r4["scene"] == "view #3" and r5["scene"] == "view #4"
assert calls == [None, "what do you see?", None, None] and eyes.cloud_calls == 4 and eyes.cloud_skipped == 1
print("look() skip / on-demand OK")

# 3. A failed cloud call doesn't count as having looked (next background look tries again)
def broken_cloud(self, img, question=None):
    raise RuntimeError("network down")


VRChatVision._call_vision_sync = broken_cloud
eyes2 = VRChatVision()
eyes2.last_scene, eyes2.last_source = "old view", "cloud"
frames.append(room)
failed = asyncio.run(eyes2.look(background=True))
asyncio.run(eyes2.look(background=True))
assert eyes2.cloud_calls == 2 and eyes2.cloud_skipped == 0, (eyes2.cloud_calls, eyes2.cloud_skipped)
assert failed == {"scene": "", "source": "none"}, "no cloud answer: nothing new, nothing invented"
assert eyes2.last_scene == "old view" and eyes2.last_source == "cloud", "what she saw last is kept"
print("failed call not marked OK")

# 4. Flag off -> no gate, every background look is real
os.environ["VRCHAT_VISION_CHANGE_SKIP"] = "false"
assert VRChatVision().change_gate is None
os.environ.pop("VRCHAT_VISION_CHANGE_SKIP")
print("flag OK")

print("\nALL VISION SKIP TESTS PASSED")


# ── Gemini retired / failing: Groq vision takes over, and the key never appears in URLs or logs ──
import httpx  # noqa: E402

SECRET = "AQ.test-secret-key"
seen_urls, seen_headers = [], []


class _Resp:
    def __init__(self, status):
        self.status_code = status

    def raise_for_status(self):
        req = httpx.Request("POST", "https://generativelanguage.googleapis.com/x")
        raise httpx.HTTPStatusError(f"Client error '{self.status_code}' for url '{req.url}'", request=req,
                                    response=httpx.Response(self.status_code, request=req))


gemini_status = [404]


def fake_post(url, json=None, headers=None, timeout=None):
    seen_urls.append(url)
    seen_headers.append(headers or {})
    return _Resp(gemini_status[0])


groq_calls = []


class _FakeGroq:
    def __init__(self, api_key):
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.create))

    def create(self, **kw):
        groq_calls.append(kw["model"])
        msg = types.SimpleNamespace(content='{"scene": "a fox avatar waving", "steer": "stay"}')
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


import types  # noqa: E402

vision.httpx.post = fake_post
sys.modules["groq"] = types.SimpleNamespace(Groq=_FakeGroq)
VRChatVision._call_vision_sync = _real_call_vision_sync
os.environ.pop("GEMINI_VISION_MODEL", None)
eyes3 = VRChatVision()
eyes3.gemini_key, eyes3.api_key, eyes3.provider = SECRET, "groq-key", "auto"
assert eyes3.gemini_model == "gemini-flash-lite-latest"

res = eyes3._call_vision_sync(room)
assert res["scene"] == "a fox avatar waving" and groq_calls, (res, groq_calls)
assert all(SECRET not in u for u in seen_urls) and seen_headers[0].get("x-goog-api-key") == SECRET
assert eyes3.gemini_key == "", "404 = model retired: stop trying Gemini this session"
eyes3._call_vision_sync(room)
assert len(seen_urls) == 1 and len(groq_calls) == 2, "second look goes straight to Groq"
print("Gemini 404 -> Groq, key in header OK")

# 503 (overloaded): Groq for this look, but Gemini stays on for the next one
gemini_status[0] = 503
eyes4 = VRChatVision()
eyes4.gemini_key, eyes4.api_key, eyes4.provider = SECRET, "groq-key", "auto"
eyes4._call_vision_sync(room)
assert eyes4.gemini_key == SECRET and len(groq_calls) == 3
print("Gemini 503 -> Groq once, Gemini kept OK")

# Error text never shows a key
assert SECRET not in eyes4._redact(f"Client error for url 'https://x/y?key={SECRET}'")
assert "key=<key>" in eyes4._redact("https://x/y?key=AIzaSomethingElse&alt=json")
print("redaction OK")
print("\nALL GEMINI FALLBACK TESTS PASSED")


# ── Her eyes never use your VRChat window (profile 0), even when hers is closed ──
from platforms.vrchat.vision import pick_luna_window  # noqa: E402

LUNA_W, KAI_W, UNK_A, UNK_B = (1, (0, 0, 1280, 720), 1), (2, (0, 0, 1936, 1048), 2), (3, (), 3), (4, (), 4)
known = {1: True, 2: False, 3: None, 4: None}
assert pick_luna_window([LUNA_W, KAI_W], known.get) == LUNA_W
assert pick_luna_window([KAI_W, LUNA_W], known.get) == LUNA_W, "size doesn't matter once identified"
assert pick_luna_window([KAI_W], known.get) is None, "only your window open: she sees nothing, not your screen"
assert pick_luna_window([UNK_A], known.get) is None, "a single unknown window could be yours: don't guess"
assert pick_luna_window([UNK_A, UNK_B], known.get) == UNK_A, "two unknown windows: smallest, as before"
assert pick_luna_window([KAI_W, UNK_A], known.get) == UNK_A
assert pick_luna_window([], known.get) is None
print("never your window OK")
