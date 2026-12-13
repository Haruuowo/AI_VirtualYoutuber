"""Telling voices apart: grouping fingerprints into people and naming them (no audio devices, no VRChat)."""
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import voices  # noqa: E402

for key in ("VRCHAT_VOICE_ID", "VRCHAT_VOICE_MATCH", "VRCHAT_VOICE_NEW"):
    os.environ.pop(key, None)
rng = np.random.default_rng(3)
BASE = {n: v / np.linalg.norm(v) for n, v in zip("mika zed rin kai".split(), rng.standard_normal((4, 64)))}


def clip(who: str, noise: float = 0.35) -> np.ndarray:
    """A fingerprint of `who`: their voice plus clip-to-clip variation (same person ~0.9, others ~0)."""
    v = BASE[who] + noise * rng.standard_normal(64) / 8.0
    return v / np.linalg.norm(v)


# 1. Alone with one other player: it's them, and their voice is learned under their name
book = voices.VoiceBook()
h = book.identify(clip("mika"), 3.0, ["Mika"], 100.0)
assert (h.label, h.how) == ("Mika", "sole")
assert book.identify(None, 0.4, ["Mika"], 101.0).label == "Mika", "even a grunt: nobody else is here"
assert [v.name for v in book.voices] == ["Mika"]
print("sole player learned OK")

# 2. A second player joins: Mika is still Mika; the new voice must be the newcomer
h = book.identify(clip("mika"), 3.0, ["Mika", "Zed"], 110.0)
assert (h.label, h.how) == ("Mika", "match") and h.score > 0.8, h
h = book.identify(clip("zed"), 3.0, ["Mika", "Zed"], 112.0)
assert h.how == "new" and h.label == "Someone nearby (voice B)", "once could be a stray noise: no name yet"
h = book.identify(clip("zed"), 3.0, ["Mika", "Zed"], 113.0)
assert (h.label, h.how) == ("Zed", "named"), h
assert book.identify(clip("zed"), 2.5, ["Mika", "Zed"], 114.0).label == "Zed"
stray = voices.VoiceBook()
stray.identify(clip("mika"), 3.0, ["Mika"], 100.0)
assert stray.identify(clip("kai"), 3.0, ["Mika", "Zed"], 101.0).how == "new", "a stray clip (owner leaking in)"
real = stray.identify(clip("zed"), 3.0, ["Mika", "Zed"], 101.0 + voices.STRAY_FORGET_S + 5)
assert real.how == "new", "the one-off voice was dropped, so the real Zed gets a slot"
assert stray.identify(clip("zed"), 3.0, ["Mika", "Zed"], 200.0).label == "Zed"
print("newcomer named by elimination OK")

# 3. Two unknown people at once: stable anonymous labels, not names
book = voices.VoiceBook()
others = ["Mika", "Zed", "Rin"]
a = book.identify(clip("mika"), 3.0, others, 100.0)
b = book.identify(clip("zed"), 3.0, others, 102.0)
assert a.label == "Someone nearby (voice A)" and b.label == "Someone nearby (voice B)", (a, b)
assert book.identify(clip("mika"), 3.0, others, 104.0).label == a.label, "the same voice keeps its label"
assert book.identify(clip("zed"), 3.0, others, 106.0).label == b.label
c = book.identify(clip("rin"), 3.0, others, 108.0)
assert c.label == "Rin" or c.label.endswith("(voice C)"), c
assert c.label.endswith("(voice C)"), "two voices are still unnamed, so the third can't be pinned to a name"
print("anonymous voices OK")

# 4. "I'm Mika" names an unnamed voice; nobody can claim a voice that is already taken
assert voices.introduced_name("hey I'm Mika by the way", others) == "Mika"
assert voices.introduced_name("my name is zed", others) == "Zed"
assert voices.introduced_name("I'm tired of this map", others) is None
assert voices.introduced_name("this is Mika, she's new", others) is None, "about someone else"
assert voices.introduced_name("it's Mika's turn", others) is None
assert voices.introduced_name("I'm Mika's friend", others) is None
assert voices.introduced_name("i'm mika, call me zed", others) is None, "two names: don't guess"
assert book.name_from_intro(a.label, "oh I'm Mika", others) == "Mika"
assert book.identify(clip("mika"), 3.0, others, 110.0).label == "Mika"
assert book.name_from_intro(b.label, "no I'm Mika", others) is None, "Mika already has a voice"
assert book.name_from_intro("Mika", "I'm Zed", others) is None, "only unnamed voices get named this way"
print("self-introduction OK")

# 5. Not sure -> no label at all (the caller keeps 'Someone nearby')
book = voices.VoiceBook()
book.identify(BASE["mika"], 3.0, ["Mika", "Zed"], 100.0)
half = BASE["mika"] * 0.45 + BASE["kai"] * 0.89          # scores ~0.45 against Mika: in between
half /= np.linalg.norm(half)
assert book.identify(half, 3.0, ["Mika", "Zed"], 101.0).how == "unsure"
assert book.identify(None, 0.3, ["Mika", "Zed"], 102.0).label is None
short = book.identify(clip("zed"), 0.9, ["Mika", "Zed"], 103.0)
assert short.label is None and short.how == "short", "under a second of a new voice opens nothing"
assert len(book.voices) == 1
ok = book.identify(clip("mika", noise=0.1), 0.9, ["Mika", "Zed"], 104.0)
assert ok.how == "match", "a short clip still counts when the match is very clear"
weak = BASE["mika"] * 0.60 + BASE["kai"] * 0.80          # ~0.60: enough for a long clip, not a short one
weak /= np.linalg.norm(weak)
assert book.identify(weak, 0.9, ["Mika", "Zed"], 105.0).label is None
assert book.identify(weak, 3.0, ["Mika", "Zed"], 106.0).how == "match"
print("unsure stays unnamed OK")

# 6. Never more voices than people; someone who left keeps their voice for when they return
book = voices.VoiceBook()
two = ["Mika", "Zed"]
book.identify(clip("mika"), 3.0, two, 100.0)
book.identify(clip("zed"), 3.0, two, 101.0)
extra = book.identify(clip("rin"), 3.0, two, 102.0)
assert extra.label is None and extra.how == "full", extra
book = voices.VoiceBook()
book.identify(clip("mika"), 3.0, ["Mika"], 100.0)
h = book.identify(clip("mika"), 3.0, ["Zed", "Rin"], 200.0)
assert h.label != "Mika", "Mika left: her voice isn't used for the people here now"
assert book.identify(clip("mika"), 3.0, ["Mika", "Zed", "Rin"], 300.0).label in ("Mika", h.label)
assert book.identify(clip("zed"), 3.0, [], 400.0).label is None
print("voice count bounded OK")

# 7. A learned voice adapts slowly and unnamed voices are forgotten after a long silence
book = voices.VoiceBook()
book.identify(clip("mika"), 3.0, ["Mika"], 100.0)
for i in range(30):
    book.identify(clip("mika"), 3.0, ["Mika"], 101.0 + i)
assert float(book.voices[0].centroid @ BASE["mika"]) > 0.95
book = voices.VoiceBook()
book.identify(clip("mika"), 3.0, others, 100.0)
book.identify(clip("mika"), 3.0, others, 101.0)
book.identify(clip("zed"), 3.0, others, 150.0)
assert len(book.voices) == 2
book.identify(clip("rin"), 3.0, others, 101.0 + voices.ANON_FORGET_S + 5)
assert len(book.voices) == 1, "unnamed voices are dropped after 10 quiet minutes (one-offs after 90 s)"
print("adapts and forgets OK")

# 8. Audio front end: shapes, silence, resampling, fixed-size windows
t = np.arange(48000 * 3) / 48000.0
tone = (np.sin(2 * np.pi * 180 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t)) * 9000).astype(np.int16)
wave = voices.to_mono16k(tone.tobytes(), 48000)
assert abs(len(wave) - 48000) < 5, len(wave)
feats = voices.fbank(wave)
assert feats.shape == (298, 80) and abs(float(feats.mean())) < 1e-3 and np.isfinite(feats).all()
assert voices.fbank(np.zeros(100, np.float32)).shape == (0, 80)
assert voices.voiced_seconds(np.zeros(16000, np.float32)) == 0.0
gap = np.concatenate([wave[:16000], np.zeros(16000, np.float32), wave[:16000]])
assert 1.5 < voices.voiced_seconds(gap) < 2.4, voices.voiced_seconds(gap)
assert len(voices.keep_voiced(gap)) < len(gap) * 0.8
w = voices.windows(feats)
assert w.shape == (1, 200, 80), "this model only works on exactly 200 frames"
assert voices.windows(np.ones((520, 80), np.float32)).shape == (4, 200, 80)
assert voices.windows(feats[:70]).shape == (1, 200, 80), "a short clip is repeated to fill the window"
assert abs(float(w.mean())) < 1e-3
print("audio front end OK")

# 9. Left/right balance of an utterance
pan = voices.PanMeter()
assert pan.value() is None
right = np.zeros((480, 2), np.int16)
right[:, 1] = 4000
right[:, 0] = 1000
pan.add(right)
assert pan.value() > 0.8
pan.reset()
pan.add(right[:, ::-1])
assert pan.value() < -0.8
pan.reset()
pan.add(np.full((480, 2), 3000, np.int16))
assert abs(pan.value()) < 1e-6
print("left/right balance OK")

# 10. Off switch, missing model, and (when the model file is here) a real fingerprint
os.environ["VRCHAT_VOICE_ID"] = "false"
assert not voices.voice_id_enabled() and voices.VoiceEmbedder().embed(tone.tobytes(), 48000) == (None, 0.0)
os.environ.pop("VRCHAT_VOICE_ID")
missing = voices.VoiceEmbedder(Path("no_such_model.onnx"))
assert not missing.available() and missing.embed(tone.tobytes(), 48000) == (None, 0.0)
if voices.MODEL_PATH.exists():
    real = voices.VoiceEmbedder()
    emb, voiced = real.embed(tone.tobytes(), 48000)
    assert emb is not None and emb.shape == (512,) and abs(float(np.linalg.norm(emb)) - 1.0) < 1e-4
    assert voiced > 2.0
    again, _ = real.embed(tone.tobytes(), 48000)
    assert float(emb @ again) > 0.999, "same clip, same fingerprint"
    assert real.embed(np.zeros(48000, np.int16).tobytes(), 48000)[0] is None, "silence has no fingerprint"
    print("fingerprint model OK")
else:
    print("fingerprint model not downloaded: skipped (python -m platforms.vrchat.voices --download)")

print("\nALL VOICE CHECKS PASSED")
