"""Phase 3 checks: one emotion drives voice + face + gesture + body (no VRChat, no audio device)."""
import asyncio
import math
import sys
import threading
import time
import types

import numpy as np

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
from luna.brain import VALID_EMOTIONS  # noqa: E402
from luna.voice import EMOTION_STYLES  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, load_avatar_data  # noqa: E402
from platforms.vrchat.face import FaceMap  # noqa: E402
from platforms.vrchat.osc import EMOTION_GESTURE, VRChatOSC  # noqa: E402
from platforms.vrchat.vr_tracker import EMOTION_POSE, VirtualVRPoseController  # noqa: E402
import platforms.vrchat.vrchat_luna as vl  # noqa: E402

# 1. Coverage: every emotion the LLM may emit is handled everywhere (her face: her avatar's own file)
EMOTION_FACE = FaceMap.from_data(load_avatar_data(LUNA_AVATAR_ID)).emotions
for name, table in [("voice", EMOTION_STYLES), ("face", EMOTION_FACE), ("pose", EMOTION_POSE)]:
    missing = VALID_EMOTIONS - set(table)
    assert not missing, f"{name} table missing {missing}"
from luna.brain import VALID_ACTIONS  # noqa: E402
_MOVING = {"walk_forward", "walk_back", "wander_step", "curious_approach", "step_back", "turn_left",
           "turn_right", "spin", "look_around", "hug", "dance", "sit_floor", "crouch"}
assert all(g in VALID_ACTIONS and g not in _MOVING
           for opts in EMOTION_GESTURE.values() for g in opts), "emotion gestures: valid and safe mid-sentence"
print("coverage OK")

# 2. Body language: sad droops + small gestures, excited lifts + big gestures
def head_and_hand(emotion):
    vr = VirtualVRPoseController()
    vr.set_emotion(emotion)
    vr.speaking = True
    vr._speech_env = [0.8] * 600
    vr._speech_start_ts = 0.0
    pitches, hand_y = [], []
    for k in range(300):  # 5 s at 60 Hz, let smoothing settle
        p = vr._compute_poses(k / 60.0)
        hq = p[3:7]
        pitches.append(vr._smooth_state[3])
        hand_y.append(vr._smooth_state[13])
    return float(np.mean(pitches[-120:])), float(np.ptp(hand_y[-120:])), float(np.mean(hand_y[-120:]))

sad, exc, neu = head_and_hand("sad"), head_and_hand("excited"), head_and_hand("neutral")
print(f"head pitch  sad {sad[0]:.1f}  neutral {neu[0]:.1f}  excited {exc[0]:.1f}")
print(f"hand height sad {sad[2]:.3f}  neutral {neu[2]:.3f}  excited {exc[2]:.3f}")
assert sad[0] < neu[0] < exc[0], "sad should look down, excited up"
assert sad[2] < exc[2], "excited gestures should lift hands higher than sad"
print("body language OK")

# 3. Speaker wiring: face/posture follow each sentence's audio, gesture picked from emotion
events = []


class FakeTracker:
    speaking = False
    def set_speaking(self, s, voiced=False):
        self.speaking = s
        if s:
            events.append(f"speaking:voiced={voiced}")
    def set_speech_envelope(self, *a): pass
    def set_emotion(self, e): events.append(f"pose:{e}")
    def set_thinking(self, t): pass
    def end_hold_pose(self): pass
    think_side = 1.0


class FakeOSC:
    def __init__(self):
        self.client = types.SimpleNamespace(send_message=lambda a, v: None)
        self.vr_tracker = FakeTracker()
    def typing(self, on): pass
    def set_eyes(self, **k): pass
    def send_chatbox(self, text): pass
    def apply_emotion_face(self, e): events.append(f"face:{e}")
    def settle_look(self): events.append("face:settle")
    async def perform(self, action): events.append(f"perform:{action}")
    async def say(self, text): pass


class FakePlayer:
    def __init__(self, cb):
        self.cb, self.items, self.closed = cb, [], False
        self.cv = threading.Condition()
        self.t = threading.Thread(target=self.run, daemon=True); self.t.start()
    def put(self, s, meta=None):
        with self.cv: self.items.append((s, meta)); self.cv.notify()
    def close(self):
        with self.cv: self.closed = True; self.cv.notify()
    stop_now = close
    def wait(self): self.t.join()
    def run(self):
        while True:
            with self.cv:
                while not self.items and not self.closed: self.cv.wait()
                if not self.items: return
                s, meta = self.items.pop(0)
            self.cb(s, meta); events.append(f"play:{meta[0]}"); time.sleep(0.05)


class FakeVoice:
    def open_player(self, cb): return FakePlayer(cb)
    async def synth_sentence(self, text, emotion=None, lead_s=0.0, tail_s=0.12):
        return np.zeros((2400, 2), dtype=np.float32)


async def speak():
    luna = object.__new__(vl.LunaInVRChat)
    luna.ai = types.SimpleNamespace(last_action=None)
    luna.voice, luna.osc = FakeVoice(), FakeOSC()
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": "roam"}, record_action=lambda a: None)
    luna.use_ptt, luna._recent_self, luna.speaking = False, [], False
    luna.thinking = False

    async def sents():
        for item in [("Ugh, you muted me.", "annoyed"), ("Fine, I forgive you.", "soft")]:
            yield item
    await luna._speak_stream(sents(), tag="luna")

asyncio.run(speak())
print(events)
i_face_annoyed = events.index("face:annoyed")
assert events[i_face_annoyed + 1] == "pose:annoyed" and events[i_face_annoyed + 2] == "play:Ugh, you muted me."
i_soft = events.index("face:soft")
assert events[i_soft + 2] == "play:Fine, I forgive you."
assert "perform:sassy_react" in events, "annoyed should pick the sassy_react gesture"
assert "speaking:voiced=True" in events, "her body is told that her voice is on its way"
assert events[-2:] == ["pose:neutral", "face:settle"], "settles back to her normal face and posture"
assert "face:smug" not in events, "no resting mask: her face is only ever a moment"
print("speaker wiring OK")

# 4. Voice emotion range (no RVC model needed: pitch math + loudness only)
import numpy as np  # noqa: E402
from luna.rvc_infer.converter import RVCv2Converter  # noqa: E402
from luna.voice import (  # noqa: E402
    EMOTION_LOUDNESS, _emotion_gain, _normalize, emotion_expressiveness,
)

conv = object.__new__(RVCv2Converter)
conv.sr_in, conv.window = 16000, 160
t = np.arange(int(16000 * 1.5)) / 16000.0
f_inst = 260.0 * 2.0 ** (2.0 * np.sin(2 * np.pi * 1.3 * t) / 12.0)   # speech-like +-2 semitone wobble
voice_like = (0.5 * np.sin(2 * np.pi * np.cumsum(f_inst) / 16000.0)).astype(np.float32)
p_len = len(voice_like) // 160


def f0_for(emotion, shift=0.0):
    _, f0 = conv._extract_f0(voice_like, p_len, f0_up_key=shift, style_contour="neutral",
                             expressiveness=emotion_expressiveness(emotion), contour_gain=1.6)
    v = f0[f0 > 0]
    return v


spread = {e: float(np.std(12 * np.log2(f0_for(e) / np.median(f0_for(e))))) for e in ("excited", "neutral", "sad")}
print("pitch spread (semitones):", {k: round(v, 2) for k, v in spread.items()})
assert spread["excited"] > spread["neutral"] > spread["sad"], spread
base, deep = f0_for("neutral"), f0_for("neutral", shift=-1.5)
drop = 12 * np.log2(np.median(base) / np.median(deep))
assert 1.2 < drop < 1.8, drop
assert deep.min() >= 110.0 and base.max() <= 520.0
assert np.mean(deep <= 155.5) < 0.2, "deeper voice must not pile up on the old 155 Hz floor"
print(f"deeper -1.5 st: median {np.median(base):.0f} -> {np.median(deep):.0f} Hz OK")

loud = np.column_stack([voice_like * 1.76] * 2)  # RVC output is peak-normalised to ~0.88
def rms(x):
    return float(np.sqrt(np.mean(x[:, 0] ** 2)))
r = {e: rms(_emotion_gain(loud, e)) for e in ("excited", "neutral", "soft")}
assert r["excited"] > r["neutral"] > r["soft"], r
assert max(float(np.max(np.abs(_emotion_gain(loud, e)))) for e in EMOTION_LOUDNESS) <= 0.951
n = {e: rms(_normalize(loud * 0.3, 0.16 * EMOTION_LOUDNESS[e])) for e in ("excited", "neutral", "soft")}
assert n["excited"] > n["neutral"] > n["soft"], n
print("emotional loudness OK")
print("\nALL EMOTION CHECKS PASSED")
