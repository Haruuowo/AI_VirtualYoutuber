"""Which side a voice came from, and whether she may trust that yet (no VRChat, no audio device)."""
import math
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("VRCHAT_EAR_SIDE", None)
from platforms.vrchat import ear_side  # noqa: E402
from platforms.vrchat.ear_side import EarCheck, EarSide  # noqa: E402

RATE, CHUNK = 48000, 480          # 10 ms of stereo sound per chunk, like her VRChat's


def voice(ears, t0, secs, left, right, seed=0):
    """Feed `secs` of a voice-like sound: amplitude `left` in her left ear and `right` in her right."""
    rng = np.random.default_rng(seed)
    t = t0
    for _ in range(int(secs * RATE / CHUNK)):
        mono = rng.standard_normal(CHUNK)
        pcm = np.empty(CHUNK * 2, dtype=np.int16)
        pcm[0::2] = np.clip(mono * left * 32767, -32767, 32767).astype(np.int16)
        pcm[1::2] = np.clip(mono * right * 32767, -32767, 32767).astype(np.int16)
        ears.feed(pcm, 2, t)
        t += CHUNK / RATE
    return t


# 1. A voice twice as loud in one ear is on that side; the same in both is "can't tell"
ears = EarSide()
t = voice(ears, 100.0, 1.5, 0.10, 0.03)
pan = ears.side(100.0, t)
assert pan is not None and pan.side == -1 and pan.db < -8.0, pan
t = voice(ears, 110.0, 1.5, 0.03, 0.10)
assert ears.side(110.0, t).side == +1
t = voice(ears, 120.0, 1.5, 0.08, 0.075)
assert ears.side(120.0, t).side == 0, "half a decibel is not a side"
assert ears.side(130.0, 131.0) is None, "nothing was heard then"
print("louder in one ear = that side OK")

# 2. Only the sound of that line counts: silence around it and another voice before it do not
ears = EarSide()
t = voice(ears, 200.0, 1.0, 0.10, 0.02)            # someone on the left, earlier
t = voice(ears, t, 0.8, 0.0005, 0.0005)            # quiet
start = t
t = voice(ears, t, 1.2, 0.02, 0.10)                # the line: from the right
assert ears.side(start, t).side == +1
assert ears.side(200.0, t).side == 0, "two voices on two sides in one span: no side"
print("the side is measured over the line itself OK")

# 3. Two people talking at once, one each side, is not a side either; mono sound never is
ears = EarSide()
t = 300.0
for k in range(12):
    t = voice(ears, t, 0.1, *((0.10, 0.02) if k % 2 else (0.02, 0.10)), seed=k)
assert ears.side(300.0, t).side == 0
mono = EarSide()
mono.feed(np.zeros(480, dtype=np.int16), 1, 1.0)
assert mono.side(0.0, 2.0) is None
print("mixed voices and mono sound give no side OK")

# 4. She does not trust her ears until they have agreed with her eyes: a voice whose owner she can
#    see must have come from the side that person stands on, five times, four in five
check = EarCheck()
assert not check.trusted()
for k in range(4):
    check.sample(-1, -40.0)                         # heard left, the speaker stood 40 degrees left
assert not check.trusted(), "four is not enough"
check.sample(+1, 25.0)
assert check.trusted() and "agree" in (check.news() or "") and check.news() is None
check.sample(-1, 5.0)                               # nearly straight ahead: says nothing either way
assert check.tested == 5
bad = EarCheck()
for k in range(10):
    bad.sample(-1 if k % 2 else +1, -40.0)          # right half the time: her sound is not left/right at all
assert not bad.trusted() and "not" in (bad.news() or "")
for k in range(40):
    bad.sample(-1, -40.0)                           # ...and it can earn trust back later
assert bad.trusted()
print("her ears are believed only after they matched what she saw OK")

# 5. Off switch, and nothing kept: levels only, for half a minute
os.environ["VRCHAT_EAR_SIDE"] = "false"
assert not ear_side.enabled()
os.environ.pop("VRCHAT_EAR_SIDE")
assert ear_side.enabled()
ears = EarSide()
voice(ears, 0.0, 1.0, 0.1, 0.1)
voice(ears, 100.0, 0.5, 0.1, 0.1)
assert ears.side(0.0, 1.0) is None, "older than half a minute: gone"
assert all(len(c) == 3 and all(isinstance(v, float) for v in c) for c in ears._chunks), "two loudness numbers a chunk, no sound"
assert math.isfinite(ears.side(100.0, 100.5).db)
print("off switch, and only loudness figures are held OK")

print("\nALL EAR SIDE CHECKS PASSED")
