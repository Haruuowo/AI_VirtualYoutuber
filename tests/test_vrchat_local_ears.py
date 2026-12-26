"""Her backup hearing when Groq's speech-to-text is out: a recogniser on this PC (local_ears.py), then
Gemini (gemini_ears.py), then Google as before.

Stand-ins for the model and for Gemini's API: no model file, no graphics card, no network, no audio
device. Neither does anything until the live program switches it on (warm() / arm()), so every other
suite hears exactly as before.
"""
import base64
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platforms.vrchat import gemini_ears, hearing, local_ears, speech_check  # noqa: E402

# importing luna (through platforms) may load the owner's .env: these must not change what is checked here
for key in ("VRCHAT_LOCAL_STT", "VRCHAT_LOCAL_STT_MODEL", "VRCHAT_LOCAL_STT_DEVICE", "VRCHAT_GEMINI_EARS",
            "VRCHAT_SPEECH_CHECK", "VRCHAT_BACKUP_CHECK"):
    os.environ.pop(key, None)
os.environ["VRCHAT_EARS_LOG"] = "false"


class Seg:
    def __init__(self, text, no_speech=0.02, logprob=-0.2, ratio=1.1):
        self.text, self.no_speech_prob, self.avg_logprob, self.compression_ratio = text, no_speech, logprob, ratio


class FakeModel:
    def __init__(self, segs):
        self.segs, self.calls = segs, []

    def transcribe(self, audio, **kw):
        self.calls.append((audio, kw))
        if isinstance(self.segs, Exception):
            raise self.segs
        return iter(self.segs), None


def ears(model=None, fail=None, lines=None):
    """A LocalEars whose loader hands out `model` (or raises `fail` for a device)."""
    tried = []

    def load(name, device, compute):
        tried.append((name, device, compute))
        if isinstance(fail, dict) and device in fail:
            raise fail[device]
        if isinstance(fail, Exception):
            raise fail
        return model

    e = local_ears.LocalEars(load=load, out=(lines.append if lines is not None else lambda s: None))
    e.tried = tried
    return e


PCM = (np.sin(np.arange(16000) / 20.0) * 8000).astype(np.int16).tobytes()      # 1 s at 16 kHz

# 1. until the live program warms it up it is not there at all: every other suite is untouched
e = ears(FakeModel([Seg(" Hello there.")]))
assert not e.ready() and e.hear(PCM) is None and e.tried == []
assert not local_ears.shared().ready()
print("asleep until warmed OK")

# 2. warmed: it hears, and hands back Whisper's own doubt figures in the shape speech_check reads
said = []
model = FakeModel([Seg(" What are you"), Seg(" looking at?", no_speech=0.01, logprob=-0.15)])
e = ears(model, lines=said)
e.warm(background=False)
assert e.ready() and e.tried[0][1] == "cuda"
got = e.hear(PCM, prompt="Kai, Luna.")
assert got["text"] == "What are you looking at?" and got["model"].startswith("local:")
fig = speech_check.read_figures(got)
assert fig.no_speech == 0.01 and fig.logprob == -0.15
audio, kw = model.calls[0]
assert audio.dtype == np.float32 and len(audio) == 16000 and abs(float(audio.max())) <= 1.0
assert kw["initial_prompt"] == "Kai, Luna." and kw["language"] == "en" and kw["condition_on_previous_text"] is False
assert len(said) == 1 and "ready" in said[0]
print("hears with figures OK")

# 3. no graphics card: it loads on the processor instead, and says which
said = []
e = ears(FakeModel([Seg(" Okay.")]), fail={"cuda": RuntimeError("CUDA driver not found")}, lines=said)
e.warm(background=False)
assert e.ready() and [t[1] for t in e.tried] == ["cuda", "cpu"] and "processor" in said[0]
print("falls back to the processor OK")

# 4. not installed, or the model was never downloaded: one line, and she goes on to the next backup
for err in (ImportError("No module named 'faster_whisper'"), RuntimeError("model not found in the local folder")):
    said = []
    e = ears(None, fail=err, lines=said)
    e.warm(background=False)
    e.warm(background=False)
    assert not e.ready() and e.hear(PCM) is None and len(said) == 1, said
print("missing: one line, next backup OK")

# 5. switched off: never loaded
os.environ["VRCHAT_LOCAL_STT"] = "false"
e = ears(FakeModel([Seg(" Hi.")]))
e.warm(background=False)
assert not e.ready() and e.tried == []
os.environ.pop("VRCHAT_LOCAL_STT")
print("off switch OK")

# 6. a clip it chokes on is not an error for her: None, and after three in a row it steps aside
said = []
e = ears(FakeModel(RuntimeError("out of memory")), lines=said)
e.warm(background=False)
assert e.hear(PCM) is None and e.ready()
assert e.hear(PCM) is None and e.hear(PCM) is None
assert not e.ready() and any("stepped aside" in s for s in said)
print("failures step aside OK")

# 7. her phantom-speech check treats it as Whisper: a clear line is heard, "no speech" on a faint clip is dropped
check = speech_check.MicCheck(out=lambda s: None)
clear = speech_check.Clip(seconds=1.4, sound_s=0.8, level_db=-26.0, room_db=-40.0)
faint = speech_check.Clip(seconds=1.0, sound_s=0.1, level_db=-38.0, room_db=-40.0)
e = ears(FakeModel([Seg(" Give me another example.")]))
e.warm(background=False)
got = e.hear(PCM)
assert check.judge(got["text"], clear, got, got["model"]) == "Give me another example."
e = ears(FakeModel([Seg(" Thank you.", no_speech=0.9, logprob=-1.4)]))
e.warm(background=False)
got = e.hear(PCM)
assert check.judge(got["text"], faint, got, got["model"]) == ""
print("judged like Whisper OK")

# 8. Gemini ears: asleep until armed, then the words; NONE is silence; its own limit rests it; no key = not there
os.environ["GEMINI_API_KEY"] = "test-key-not-real"
gemini_ears.reset()


class Reply:
    def __init__(self, status, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        return self._body


def words(text):
    return Reply(200, {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]})


sent = []
gemini_ears.set_transport(lambda url, **kw: sent.append((url, kw)) or words("You're so silly, Luna."))
WAV = b"RIFF....WAVEfmt " + bytes(64)
assert gemini_ears.hear(WAV, ["Kai"], now=100.0) is None and sent == [], "nothing is sent before the live program arms it"
gemini_ears.arm()
assert gemini_ears.hear(WAV, ["Kai"], now=100.0) == "You're so silly, Luna."
url, kw = sent[0]
assert "test-key-not-real" not in url and kw["headers"]["x-goog-api-key"] == "test-key-not-real"
part = kw["json"]["contents"][0]["parts"][0]["inline_data"]
assert part["mime_type"] == "audio/wav" and base64.b64decode(part["data"]) == WAV
assert kw["timeout"] <= 5.0
gemini_ears.set_transport(lambda url, **kw: words("NONE"))
assert gemini_ears.hear(WAV, ["Kai"], now=101.0) == ""
gemini_ears.set_transport(lambda url, **kw: words('"What is that even?"\nThe speaker sounds amused.'))
assert gemini_ears.hear(WAV, ["Kai"], now=102.0) == "What is that even?"
calls = []
gemini_ears.set_transport(lambda url, **kw: calls.append(1) or Reply(429, text='{"error": {"details": [{"retryDelay": "40s"}]}}'))
assert gemini_ears.hear(WAV, ["Kai"], now=103.0) is None
assert gemini_ears.hear(WAV, ["Kai"], now=110.0) is None and len(calls) == 1, "resting: no request"
gemini_ears.set_transport(lambda url, **kw: words("Back again."))
assert gemini_ears.hear(WAV, ["Kai"], now=103.0 + 61.0) == "Back again."
gemini_ears.set_transport(lambda url, **kw: (_ for _ in ()).throw(TimeoutError("timed out")))
assert gemini_ears.hear(WAV, ["Kai"], now=400.0) is None
os.environ["VRCHAT_GEMINI_EARS"] = "false"
gemini_ears.set_transport(lambda url, **kw: words("Should not be asked."))
assert gemini_ears.hear(WAV, ["Kai"], now=500.0) is None
os.environ.pop("VRCHAT_GEMINI_EARS")
os.environ["GEMINI_API_KEY"] = ""
assert gemini_ears.hear(WAV, ["Kai"], now=500.0) is None
gemini_ears.reset()
print("Gemini ears OK")

# 9. Gemini gives no confidence figures, so its lines go under the backup's stricter rules, like Google's
check = speech_check.MicCheck(out=lambda s: None)
check.start(None, {"own_voice": 1.0})
assert check.judge("do you like being", clear, None, "gemini") == "", "she was talking herself: not taken for Kai"
check.start(None, {})
assert check.judge("You're so silly, Luna.", clear, None, "gemini") == "You're so silly, Luna."
print("Gemini judged as a backup OK")

# 10. the console says which backup took over
said = []
spell = hearing.BackupSpell(out=said.append)
spell.limited(10.0, 30.0, backup="her own recogniser on this PC")
assert "her own recogniser on this PC" in said[0] and "Google" not in said[0]
said = []
hearing.BackupSpell(out=said.append).limited(10.0, 30.0)
assert "Google" in said[0]
print("takeover line OK")

print("\nALL LOCAL EARS CHECKS PASSED")
