"""Filler reactions: play only when the real reply is slow, never overlap, PTT held once."""
import asyncio
import sys
import threading
import time
import types

import numpy as np

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402

vl.FILLER_AFTER_S = 0.5


def run_case(llm_delay: float, tts_delay: float, filler: bool, tag="luna"):
    events = []
    t0 = time.time()
    ev = lambda w: events.append((round(time.time() - t0, 2), w))

    class Tracker:
        speaking = False
        def set_speaking(self, s): self.speaking = s
        def set_speech_envelope(self, *a): pass
        def set_emotion(self, e): pass
        def set_thinking(self, t): pass
        def end_hold_pose(self): pass
        think_side = 1.0

    class OSC:
        def __init__(self):
            self.client = types.SimpleNamespace(send_message=lambda a, v: ev(f"ptt={v}"))
            self.vr_tracker = Tracker()
        def typing(self, on): pass
        def set_eyes(self, **k): pass
        def send_chatbox(self, text): ev(f"chatbox:{text}")
        def apply_emotion_face(self, e): pass
        async def perform(self, a): pass
        async def say(self, t): pass

    class Player:
        def __init__(self, cb):
            self.cb, self.items, self.closed, self.cv = cb, [], False, threading.Condition()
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
                self.cb(s, meta)
                ev(f"play-start:{meta[0] or 'FILLER'}"); time.sleep(len(s) / 48000); ev(f"play-end:{meta[0] or 'FILLER'}")

    class Voice:
        def open_player(self, cb): return Player(cb)
        async def synth_sentence(self, text, emotion=None, lead_s=0.0, tail_s=0.12):
            await asyncio.sleep(tts_delay)
            return np.zeros((int(48000 * 0.4), 2), dtype=np.float32)

    async def main():
        luna = object.__new__(vl.LunaInVRChat)
        luna.ai = types.SimpleNamespace(last_action="stare_smug")
        luna.voice, luna.osc = Voice(), OSC()
        luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": "roam"}, record_action=lambda a: None)
        luna.use_ptt, luna._recent_self, luna.speaking = True, [], False
        luna.thinking = False
        luna._fillers = [("Hmm.", np.zeros((int(48000 * 0.3), 2), dtype=np.float32))]
        luna._last_filler_text, luna._last_filler_ts = "", 0.0
        timing = {}

        async def sents():
            await asyncio.sleep(llm_delay)
            yield ("Wait, seriously?!", "surprised")
            yield ("Okay fine.", "neutral")
        await luna._speak_stream(sents(), tag=tag, timing=timing, filler=filler)
        return timing

    timing = asyncio.run(main())
    return [w for _, w in events], events, timing


# Slow LLM: filler first, then real sentences, no overlap, PTT 1 then 0 exactly once
names, raw, timing = run_case(llm_delay=1.0, tts_delay=0.3, filler=True)
print("slow LLM:", names)
assert names.count("ptt=1") == 1 and names.count("ptt=0") == 1
assert names.index("play-start:FILLER") < names.index("play-start:Wait, seriously?!")
assert names.index("play-end:FILLER") < names.index("play-start:Wait, seriously?!"), "filler must not overlap"
assert not any(n.startswith("chatbox:Hmm") for n in names), "filler never goes to the chatbox"
assert "filler" in timing and timing["filler"] < timing["voice"]

# Fast LLM + fast TTS: no filler
names, _, timing = run_case(llm_delay=0.05, tts_delay=0.1, filler=True)
print("fast:", names)
assert "play-start:FILLER" not in names and "filler" not in timing

# Fast LLM but slow TTS: filler still covers the gap (timer watches real audio, not text)
names, _, _ = run_case(llm_delay=0.05, tts_delay=0.9, filler=True)
print("slow TTS:", names)
assert names.index("play-start:FILLER") < names.index("play-start:Wait, seriously?!")

# Autonomous/system lines (filler=False): never a filler
names, _, _ = run_case(llm_delay=1.0, tts_delay=0.3, filler=False)
print("no-filler mode:", names)
assert "play-start:FILLER" not in names

# Cooldown: a second slow reply right after doesn't get another filler
luna_cd = object.__new__(vl.LunaInVRChat)
luna_cd._fillers = [("Hmm.", None), ("Wait.", None)]
luna_cd._last_filler_text, luna_cd._last_filler_ts = "", 0.0
a = luna_cd._pick_filler(); b = luna_cd._pick_filler()
assert a is not None and b is None, "cooldown"
luna_cd._last_filler_ts = 0.0
c = luna_cd._pick_filler()
assert c[0] != a[0], "no immediate repeat"
print("\nALL FILLER CHECKS PASSED")
