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
    return {"scene": f"view #{len(calls)}", "steer": "wander_step", "source": "cloud"}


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
assert r2 == {"scene": "view #1", "steer": "wander_step", "wall": False, "source": "cloud", "cached": True}, r2
assert r3["scene"] == "view #2" and r4["scene"] == "view #3" and r5["scene"] == "view #4"
assert calls == [None, "what do you see?", None, None] and eyes.cloud_calls == 4 and eyes.cloud_skipped == 1
print("look() skip / on-demand OK")

# 3. A failed cloud call doesn't count as having looked (next background look tries again)
def broken_cloud(self, img, question=None):
    raise RuntimeError("network down")


VRChatVision._call_vision_sync = broken_cloud
VRChatVision._analyze_local_opencv = lambda self, img: {"scene": "", "steer": "look_around", "source": "local"}
eyes2 = VRChatVision()
eyes2.last_scene, eyes2.last_steer, eyes2.last_source = "old view", "stay", "cloud"
frames.append(room)
asyncio.run(eyes2.look(background=True))
asyncio.run(eyes2.look(background=True))
assert eyes2.cloud_calls == 2 and eyes2.cloud_skipped == 0, (eyes2.cloud_calls, eyes2.cloud_skipped)
print("failed call not marked OK")

# 4. Flag off -> no gate, every background look is real
os.environ["VRCHAT_VISION_CHANGE_SKIP"] = "false"
assert VRChatVision().change_gate is None
os.environ.pop("VRCHAT_VISION_CHANGE_SKIP")
print("flag OK")

print("\nALL VISION SKIP TESTS PASSED")
