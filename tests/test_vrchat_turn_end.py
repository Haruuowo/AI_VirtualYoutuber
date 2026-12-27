"""Finished or just pausing? The turn-end model decides only how long she waits in silence
(fake model, made-up microphone, fake clock: no audio device, no model file, no network)."""
import asyncio
import importlib.util
import io
import os
import sys
import tempfile
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import speech_recognition as sr  # noqa: E402

from platforms.vrchat import turn_end as te  # noqa: E402
from platforms.vrchat import turn_taking as tt  # noqa: E402

for _key in ("VRCHAT_TURN_END", "VRCHAT_WAIT_TURN", "VRCHAT_DROP_STALE_REPLY"):
    os.environ.pop(_key, None)

RATE, CHUNK = 48000, 1024
BUF_S = CHUNK / RATE
rng = np.random.default_rng(7)


def talk(seconds):
    return rng.standard_normal(int(RATE * seconds)) * 0.1


def hush(seconds):
    return rng.standard_normal(int(RATE * seconds)) * 0.0005


class Mic(sr.AudioSource):
    """Plays back made-up sound; `t` = how much of it has been heard (the clock of these tests)."""

    def __init__(self, *parts, fail_at=None):
        self.CHUNK, self.SAMPLE_RATE, self.SAMPLE_WIDTH = CHUNK, RATE, 2
        pcm = (np.clip(np.concatenate(parts), -1, 1) * 32767).astype(np.int16).tobytes()
        self._buf, self.reads, self.fail_at = io.BytesIO(pcm), 0, fail_at
        self.stream = types.SimpleNamespace(read=self._read)

    def _read(self, n):
        self.reads += 1
        if self.reads == self.fail_at:
            raise OSError("microphone unplugged")
        return self._buf.read(n * 2)

    @property
    def t(self):
        return self.reads * BUF_S


DYNAMIC = False      # the library's moving threshold takes this steady made-up voice for the room after a second


def recogniser(pause=0.45):
    rec = sr.Recognizer()
    rec.energy_threshold, rec.dynamic_energy_threshold = 300, DYNAMIC
    rec.pause_threshold, rec.non_speaking_duration = pause, min(0.30, pause)
    return rec


class Model:
    """Answers from a list (the last one repeats); remembers what it was given."""

    def __init__(self, *answers, takes=0.0):
        self.answers, self.takes, self.heard, self.clock = list(answers), takes, [], 0.0

    def __call__(self, pcm, rate):
        self.heard.append(len(pcm) / 2 / rate)
        self.clock += self.takes
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


LINE = lambda: (hush(1.0), talk(1.5), hush(5.0))  # noqa: E731
SPEECH_ENDS = 2.5


def go(mode, model, *parts, may=lambda: True, pause=0.45, load=None, limit=7, fail_at=None):
    if mode is None:
        os.environ.pop("VRCHAT_TURN_END", None)
    else:
        os.environ["VRCHAT_TURN_END"] = mode
    out = []
    ears = te.TurnEnd(load=load or (lambda: model), run=lambda job: job(), out=out.append,
                      clock=lambda: getattr(model, "clock", 0.0))
    ears.may_shorten = may
    mic = Mic(*(parts or LINE()), fail_at=fail_at)
    audio = ears.listen(recogniser(pause), mic, limit)
    heard = ears.heard_at(100.0 + mic.t)
    ears.report("some words")
    return types.SimpleNamespace(heard=heard, audio=audio, t=mic.t, out=out, ears=ears, mic=mic)


def library(*parts, pause=0.45, limit=7):
    mic = Mic(*parts)
    return recogniser(pause).listen(mic, phrase_time_limit=limit), mic.t


def close(a, b, tol=2.5 * BUF_S):
    return abs(a - b) <= tol


# 1. Off (the default) = speech_recognition's own listener, and the model is never even loaded
line = LINE()
today, today_t = library(*line)
today_wait = today_t - SPEECH_ENDS
assert 0.44 < today_wait < 0.52, today_wait


def must_not_load():
    raise AssertionError("loaded although switched off")


for mode in (None, "", "false", "0", "off", "banana"):
    r = go(mode, None, *line, load=must_not_load)
    assert r.audio.frame_data == today.frame_data and r.t == today_t and r.out == [], mode
    assert r.heard == 100.0 + r.t and r.ears.early_end() == 0.0
print("off = as before OK")

# 2. Log mode: her own copy of the listening loop returns the same sound at the same moment as the
#    library's, whatever the model says, over many shapes of speech; and prints one line
shapes = [line, (hush(0.6), talk(0.1), hush(1.0), talk(0.9), hush(3.0)),               # a blip first
          (hush(0.5), talk(1.0), hush(0.3), talk(0.8), hush(3.0)),                     # a pause inside
          (hush(0.5), talk(9.0), hush(2.0)), (hush(0.5), talk(0.2)), (hush(0.4), talk(1.0), hush(0.2))]
for parts, DYNAMIC in [(s, d) for s in shapes for d in (True, False)]:   # noqa: B007
    for pause in (0.3, 0.45, 0.8):
        want, want_t = library(*parts, pause=pause)
        for p in (0.95, 0.5, 0.05):
            r = go("log", Model(p), *parts, pause=pause)
            assert r.audio.frame_data == want.frame_data and r.t == want_t, (pause, p)
            assert r.heard == 100.0 + r.t and r.ears.early_end() == 0.0
            assert len(r.out) == 1, r.out
r = go("log", Model(0.91), *line)
assert r.out == ["[turn-end] finished 0.91: would answer about 0.2 s sooner"], r.out
r = go("log", Model(0.18), *line)
assert r.out == ["[turn-end] not finished 0.18: would keep waiting (up to 1.5 s of silence)"], r.out
r = go("log", Model(0.55), *line)
assert r.out == ["[turn-end] unsure 0.55: would wait as now"], r.out
r = go("log", Model(0.9), hush(0.5), talk(1.0), hush(0.35), talk(0.8), hush(3.0))
assert len(r.out) == 1 and "cut you off" in r.out[0], r.out
r = go("log", Model(0.9), *line, may=lambda: False)
assert "would wait as now" in r.out[0] and "voice meter" in r.out[0], r.out
r.ears.report("")
r.ears.report("again")
assert len(r.out) == 1, "one line per utterance, none for a sound without words"
print("log mode changes nothing OK")

# 3. Acting: a confident "finished" shortens the silence, never under the safe minimum
r = go("true", Model(0.93), *line)
waited = r.t - SPEECH_ENDS
assert te.MIN_WAIT_S - BUF_S <= waited < te.MIN_WAIT_S + 2.5 * BUF_S, waited
assert r.ears.model_asked == 1 and r.out == [], "quiet on the console while it acts"
assert close(r.heard - 100.0, today_t), "later checks get the clock today's listener would have given them"
assert close(r.ears.early_end(), 100.0 + SPEECH_ENDS, 0.08), r.ears.early_end()
assert go("true", Model(1.0), *line).t == r.t, "being surer does not make it shorter still"

# ... a confident "not finished" lengthens it, never past today's maximum
r = go("true", Model(0.07), *line)
assert close(r.t - SPEECH_ENDS, te.LONG_WAIT_S) and te.LONG_WAIT_S <= tt.MAX_WAIT_S, r.t
assert close(r.heard - 100.0, today_t) and r.ears.early_end() == 0.0
assert len(r.audio.frame_data) == len(today.frame_data), "the longer silence is not part of the clip"
kept, te.LONG_WAIT_S = te.LONG_WAIT_S, 60.0
try:
    r = go("true", Model(0.07), hush(1.0), talk(1.5), hush(20.0), limit=30)
    assert r.t - SPEECH_ENDS <= tt.MAX_WAIT_S + 2 * BUF_S, "capped whatever the setting"
finally:
    te.LONG_WAIT_S = kept

# ... and in between nothing changes; the limits of the three bands
for p in (0.21, 0.5, 0.79):
    r = go("true", Model(p), *line)
    assert r.t == today_t and r.audio.frame_data == today.frame_data, p
assert go("true", Model(te.FINISHED), *line).t < today_t < go("true", Model(te.NOT_FINISHED), *line).t

# ... a pause in the middle of a sentence is bridged: one clip instead of two halves
r = go("true", Model(0.05, 0.95), hush(0.5), talk(1.0), hush(1.0), talk(0.8), hush(3.0))
assert r.ears.model_asked == 2 and close(r.t, 3.3 + te.MIN_WAIT_S), (r.t, r.ears.model_asked)
assert len(r.audio.frame_data) / 2 / RATE > 2.8, "both halves are in it"
print("shorter / longer / unchanged OK")

# 4. Nobody is talked over: "finished" for ongoing speech ends nothing. While there is sound the model
#    is not asked, and an answer about a pause that is already over is worthless
r = go("true", Model(1.0), hush(0.5), talk(4.0), hush(3.0))
assert close(r.t, 4.5 + te.MIN_WAIT_S), r.t
r = go("true", Model(1.0), hush(0.5), talk(1.0), hush(0.15), talk(1.0), hush(0.15), talk(1.0), hush(3.0))
assert close(r.t, 3.8 + te.MIN_WAIT_S) and r.ears.model_asked == 1, "short breaths are not even judged"
jobs = []                                             # an answer that lands after they went on talking
os.environ["VRCHAT_TURN_END"] = "true"
late = te.TurnEnd(load=lambda: Model(1.0), run=lambda job: job() if not jobs and not late.ready else jobs.append(job),
                  out=print, clock=lambda: 0.0)
late.may_shorten = lambda: True
mic = Mic(hush(0.5), talk(1.0), hush(0.3), talk(2.0), hush(3.0))
inner = mic.stream.read


def reading(n):
    if mic.t > 2.0 and jobs:                          # they have been talking again for 0.2 s
        jobs.pop(0)()
    return inner(n)


mic.stream.read = reading
late.listen(recogniser(), mic, 7)
assert mic.t > 3.8 + te.MIN_WAIT_S - 2 * BUF_S, mic.t
# Without a way to notice that you carry on (avatar meter, waiting for the floor) she is never quicker
assert go("true", Model(1.0), *line, may=lambda: False).t == today_t
assert go("true", Model(1.0), *line, may=lambda: 1 / 0).t == today_t
for key in ("VRCHAT_WAIT_TURN", "VRCHAT_DROP_STALE_REPLY"):
    os.environ[key] = "false"
    assert go("true", Model(1.0), *line).t == today_t, key
    os.environ.pop(key)
assert te.TurnEnd().may_shorten() is False, "not wired = not quicker"
# A cough or a clipped "no": too short for the model, as now
r = go("true", Model(1.0), hush(1.0), talk(0.4), hush(3.0))
assert r.ears.model_asked == 0 and close(r.t, 1.4 + today_wait)
print("never over ongoing speech OK")

# 5. Whatever goes wrong: today's timing, one warning, no crash


def broken_load():
    raise RuntimeError("bad model file")


for model, load in ((None, broken_load), (Model(ValueError("boom")), None), (Model(float("nan")), None),
                    (Model(7.0), None), (Model("what"), None), (Model(1.0, takes=0.25), None),
                    (Model(0.0, takes=0.25), None)):
    os.environ["VRCHAT_TURN_END"] = "true"
    out = []
    ears = te.TurnEnd(load=load or (lambda: model), run=lambda job: job(), out=out.append,
                      clock=lambda: getattr(model, "clock", 0.0))
    ears.may_shorten = lambda: True
    for _ in range(3):
        mic = Mic(*line)
        audio = ears.listen(recogniser(), mic, 7)
        ears.report("words")
        assert audio.frame_data == today.frame_data and mic.t == today_t
    assert len(out) == 1 and out[0].startswith("[turn-end]"), out

# no file: said once, with where it belongs
kept, te.MODEL_PATH = te.MODEL_PATH, Path(tempfile.gettempdir()) / "no_such_folder" / "smart.onnx"
try:
    out = []
    ears = te.TurnEnd(run=lambda job: job(), out=out.append)
    for _ in range(2):
        mic = Mic(*line)
        assert ears.listen(recogniser(), mic, 7).frame_data == today.frame_data and mic.t == today_t
    assert len(out) == 1 and "smart.onnx" in out[0], out
finally:
    te.MODEL_PATH = kept

# still loading, or the model hangs: she does not wait for it
r = types.SimpleNamespace(ears=te.TurnEnd(load=lambda: Model(1.0), run=lambda job: None, out=print))
mic = Mic(*line)
assert r.ears.listen(recogniser(), mic, 7).frame_data == today.frame_data and mic.t == today_t
hung = te.TurnEnd(load=lambda: Model(1.0), run=lambda job: job() if not hung.ready else None, out=print)
hung.may_shorten = lambda: True
for _ in range(3):
    mic = Mic(*line)
    hung.listen(recogniser(), mic, 7)
    assert mic.t == today_t
assert hung.model_asked == 1, "nothing piles up behind a hung answer"

# her own loop fails: the library's listener takes over; a dead microphone still reports as it did
r = go("true", Model(1.0), *line, may=lambda: True, limit=7)
ears, real = r.ears, te.TurnEnd._loop
te.TurnEnd._loop = lambda *a, **k: 1 / 0
try:
    mic = Mic(*line)
    assert ears.listen(recogniser(), mic, 7).frame_data == today.frame_data and mic.t == today_t
finally:
    te.TurnEnd._loop = real
dead = Mic(*line)
dead.stream.read = lambda n: (_ for _ in ()).throw(OSError("microphone unplugged"))
try:
    te.TurnEnd(load=lambda: Model(1.0), run=lambda job: job(), out=lambda s: None).listen(recogniser(), dead, 7)
    raise SystemExit("the listener must hear about a dead microphone")
except OSError:
    pass
print("failures = as before OK")

# 6. The real worker thread: answers arrive from outside the listening loop
os.environ["VRCHAT_TURN_END"] = "true"
model = Model(1.0)
ears = te.TurnEnd(load=lambda: model)
ears.may_shorten = lambda: True
ears.warm()
assert ears.wait_ready(5.0)
mic = Mic(*line)
inner2 = mic.stream.read


def paced(n):
    if model.heard or mic.t > SPEECH_ENDS:
        import time
        time.sleep(0.005)
    return inner2(n)


mic.stream.read = paced
ears.listen(recogniser(), mic, 7)
assert mic.t < today_t, mic.t
print("worker thread OK")

# 7. What the model is given: 80 x 800 log-mel numbers of the last 8 s at 16 kHz, silence padded in FRONT
tone = (np.sin(np.arange(RATE * 2) / RATE * 2 * np.pi * 440) * 8000).astype(np.int16).tobytes()
wave = te.last_seconds(tone, RATE)
assert wave.shape == (128000,) and wave.dtype == np.float32
assert not wave[:95000].any() and 0.2 < abs(wave[-16000:]).max() < 0.3, "at the end, scaled to -1..1"
assert te.last_seconds(tone * 6, RATE).shape == (128000,)
f = te.features(wave)
assert f.shape == (80, 800) and f.dtype == np.float32
spec = importlib.util.find_spec("faster_whisper")
if spec and spec.submodule_search_locations:      # an independent Whisper implementation, if this PC has it
    path = Path(list(spec.submodule_search_locations)[0]) / "feature_extractor.py"
    s = importlib.util.spec_from_file_location("_fw_features", path)
    fw = importlib.util.module_from_spec(s)
    s.loader.exec_module(fw)
    x = te.last_seconds((talk(3.0) * 32767).astype(np.int16).tobytes(), RATE)
    norm = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    ref = fw.FeatureExtractor(chunk_length=8)(norm, padding=0)
    assert ref.shape == (80, 800) and np.abs(ref - te.features(x)).max() < 1e-3, np.abs(ref - te.features(x)).max()
    print("features match faster-whisper's")
print("model input OK")

# 8. Waiting for the floor (turn_taking.py) after a line that was cut early


class Sim:
    def __init__(self, voice, size=lambda t: 0, t=100.0):
        self.t, self.voice, self.size = t, voice, size

    def run(self, **kw):
        async def nap(s):
            self.t += s
        return asyncio.run(tt.wait_for_floor(lambda: self.voice(self.t), lambda: self.size(self.t),
                                             now=lambda: self.t, sleep=nap, **kw))


mic_kw = dict(line_end_ts=99.7, resumed_s=tt.RESUMED_MIC_S)
quiet = Sim(lambda t: 99.7)
quiet.run(**mic_kw, early_end=lambda: 99.7)
assert 100.2 < quiet.t < 100.4, "she looks once more when they could have carried on, then answers"
back = Sim(lambda t: 99.7 if t < 100.1 else min(t, 102.0))
back.run(**mic_kw, early_end=lambda: 99.7)
assert back.t > 102.0 + tt.QUIET_S, "they did carry on: she waits, she does not talk over them"
old = Sim(lambda t: 99.7)
assert old.run(**mic_kw, early_end=lambda: 0.0) == 0.0 == Sim(lambda t: 99.7).run(**mic_kw)
stale = Sim(lambda t: 90.0)
assert stale.run(line_end_ts=90.0, early_end=lambda: 90.0) == 0.0, "a line from a while ago: no extra wait"
# their next line was cut early too and is already in the queue when they go quiet: nothing to wait for
said = lambda t: min(t, 102.0)      # noqa: E731
size = lambda t: 1 if t >= 102.3 else 0  # noqa: E731
fast, slow = Sim(said, size), Sim(said, size)
fast.run(line_end_ts=98.0, early_end=lambda: 102.0)
slow.run(line_end_ts=98.0)
assert fast.t < 102.7 and slow.t > 103.8, (fast.t, slow.t)
os.environ.pop("VRCHAT_TURN_END", None)

# 9. The wiring in the listener, and nothing of this is ever written to disk
root = Path(__file__).resolve().parents[1]
main = (root / "platforms/vrchat/vrchat_luna.py").read_text(encoding="utf-8")
for need in ("turn_end.shared().arm(", ".listen(rec, source, 7)", ".heard_at(time.time())", ".report(text)",
             "early_end=turn_end.shared().early_end"):
    assert main.count(need) == 1, need
code = (root / "platforms/vrchat/turn_end.py").read_text(encoding="utf-8")
for never in ("open(", ".write", "import wave", "soundfile", "socket", "http", "requests"):
    assert never not in code.split('"""', 2)[2], never

# 10. Her real listener with the real talk gate: its whole suite (typing, a voice next door, one-word
#     answers, push to talk) must come out the same while lines are ended early, and while they are kept open
import runpy  # noqa: E402

os.environ["VRCHAT_TURN_END"] = "true"
for p, sign in ((1.0, -1), (0.0, 1)):
    moved = []
    ears = te._shared = te.TurnEnd(load=lambda: (lambda pcm, rate: p), run=lambda job: job())
    plain = ears.heard_at
    ears.heard_at = lambda now: (moved.append(ears._extra_s), plain(now))[1]
    runpy.run_path(str(root / "tests" / "test_vrchat_talk_gate.py"), run_name="__main__")
    assert sum(x * sign > 0 for x in moved) >= 10 and not any(x * sign < 0 for x in moved), (p, moved)
    assert not ears._broken
te._shared = None
os.environ.pop("VRCHAT_TURN_END", None)
print("the talk gate decides the same either way OK")
print("ALL TURN END CHECKS PASSED")
