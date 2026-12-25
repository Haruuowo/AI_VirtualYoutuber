"""Stubbed end-to-end test of _generate_and_speak / _speak_stream (no VRChat, no audio device)."""
import asyncio
import sys
import threading
import time
import types

import numpy as np

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402

events = []  # (t, what)
T0 = time.time()


def ev(what):
    events.append((round(time.time() - T0, 2), what))


class FakeAI:
    last_action = "point"

    def generate_response_stream(self, prompt, platform, user, on_sentence):
        for text, emo in [("Wait, seriously?!", "surprised"), ("You built a robot.", "smug"), ("Cute.", "teasing")]:
            time.sleep(0.3)  # LLM writing time per sentence
            ev(f"llm:{text}")
            on_sentence(text, emo)
        return "done"


class FakePlayer:
    def __init__(self, cb):
        self.cb, self.q, self.done = cb, [], threading.Event()
        self.lock = threading.Condition()
        self.closed = False
        self.t = threading.Thread(target=self.run, daemon=True)
        self.t.start()

    def put(self, samples, meta=None):
        with self.lock:
            self.q.append((samples, meta))
            self.lock.notify()

    def close(self):
        with self.lock:
            self.closed = True
            self.lock.notify()

    def stop_now(self):
        self.close()

    def wait(self):
        self.t.join()

    def run(self):
        while True:
            with self.lock:
                while not self.q and not self.closed:
                    self.lock.wait()
                if not self.q:
                    return
                samples, meta = self.q.pop(0)
            meta_full, meta = meta, (meta[0] if isinstance(meta, tuple) else meta)
            self.cb(samples, meta_full)
            ev(f"play-start:{meta}")
            time.sleep(len(samples) / 48000)  # playback duration
            ev(f"play-end:{meta}")


class FakeVoice:
    def open_player(self, cb):
        return FakePlayer(cb)

    async def synth_sentence(self, text, emotion=None, lead_s=0.0, tail_s=0.12):
        ev(f"tts-start:{text}|{emotion}")
        await asyncio.sleep(0.4)  # synthesis time
        ev(f"tts-done:{text}")
        return np.zeros((int(48000 * 0.8), 2), dtype=np.float32)  # 0.8s of audio


class FakeOSC:
    def __init__(self):
        self.client = types.SimpleNamespace(send_message=lambda a, v: ev(f"osc:{a}={v}"))
        self.vr_tracker = types.SimpleNamespace(set_speaking=lambda s, voiced=False: None, set_speech_envelope=lambda *a: None,
                                                set_emotion=lambda e: None, speaking=False,
                                                set_thinking=lambda t: None, end_hold_pose=lambda: None, think_side=1.0)

    def typing(self, on):
        pass

    def set_eyes(self, **k):
        pass

    def apply_emotion_face(self, e):
        pass

    def settle_look(self):
        pass

    def send_chatbox(self, text):
        ev(f"chatbox:{text}")

    async def perform(self, action):
        ev(f"perform:{action}")

    async def say(self, text):
        ev(f"say:{text}")


async def main():
    luna = object.__new__(vl.LunaInVRChat)
    luna.ai, luna.voice, luna.osc = FakeAI(), FakeVoice(), FakeOSC()
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": "roam"}, record_action=lambda a: None)
    luna.use_ptt = True
    luna.thinking = False
    luna._recent_self = []
    luna.speaking = False
    timing = {"spoke_end": time.time(), "heard": time.time(), "stt": time.time(), "picked": time.time(),
              "vision": time.time()}
    spoken = await luna._generate_and_speak("hey", "Kai", tag="luna", timing=timing)
    for e in events:
        print(e)
    names = [w for _, w in events]
    t = {w: ts for ts, w in events}
    assert spoken == "Wait, seriously?! You built a robot. Cute."
    assert [n for n in names if n.startswith("osc:")][0] == "osc:/input/Voice=1"
    assert names[-1] == "osc:/input/Voice=0"
    # sentence 1 TTS starts right after sentence 1 is written (not after the whole reply)
    assert t["tts-start:Wait, seriously?!|surprised"] < t["llm:Cute."]
    # sentence 2 synthesizes while sentence 1 is still playing
    assert t["tts-start:You built a robot.|smug"] < t["play-end:Wait, seriously?!"]
    # chatbox follows audio, accumulating
    assert "chatbox:Wait, seriously?! You built a robot." in names
    print("timing marks:", {k: round(v - timing['spoke_end'], 2) for k, v in timing.items()})
    assert all(k in timing for k in ("llm", "tts", "voice"))

    # Her talk key follows what VRChat reports about her own mic (mic_key.py), in her real speaking code
    async def say_again(mute_self, ptt=True):
        del events[:]
        luna.use_ptt, luna._mic_key = ptt, None
        luna.avatar = types.SimpleNamespace(get=lambda name, default=None: mute_self if name == "MuteSelf" else default)
        await luna._generate_and_speak("hey", "Kai", tag="luna", timing=dict(timing))
        return [w for _, w in events if w.startswith("osc:/input/Voice")]

    assert await say_again(False) == [], "Toggle mode with her mic open: the key is left alone"
    keys = await say_again(True)            # VRChat keeps saying she is muted: she presses again, then gives up
    assert keys[0] == "osc:/input/Voice=1" and keys[-1] == "osc:/input/Voice=0"
    assert keys.count("osc:/input/Voice=1") == 1 + vl.mic_key.MAX_FIXES, keys
    assert await say_again(None) == ["osc:/input/Voice=1", "osc:/input/Voice=0"], "no report yet: press and let go"
    assert await say_again(True, ptt=False) == [], "VRCHAT_PTT=false: she never touches the key"
    print("talk key OK")
    print("\nALL STREAMING CHECKS PASSED")


asyncio.run(main())
