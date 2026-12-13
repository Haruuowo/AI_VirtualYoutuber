"""Offline checks for long sentences and other-language replies (luna/speech_split.py + voice wiring).
No audio device, no network: the Edge call and the voice model are faked."""
import asyncio
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna import speech_split as ss  # noqa: E402

for k in ("LUNA_VOICE_SPLIT_CHARS", "LUNA_VOICE_MULTILINGUAL"):
    os.environ.pop(k, None)

# 1. Short sentences are left alone
assert ss.split_long("Fine.") == ["Fine."]
assert ss.split_long("") == [] and ss.split_long("   ") == []
normal = "I walked over there, looked at the sign, and decided it was wrong."
assert ss.split_long(normal) == [normal]

# 2. A long one is cut at clause breaks, nothing lost, every piece within the limit
long = ("I see a huge neon sign over the bar, three people dancing badly near the mirror, a cat avatar "
        "sitting on the speaker like it owns the place; honestly the lighting is doing most of the work here, "
        "and if anyone asks, I was the one who picked this world, not you.")
pieces = ss.split_long(long)
assert len(pieces) >= 2 and all(len(p) <= 160 for p in pieces), [len(p) for p in pieces]
assert " ".join(pieces) == long, "the same words, in order"
assert all(p[-1] in ",;:." for p in pieces), pieces
assert all(len(p) >= ss.MIN_PIECE for p in pieces)

# no commas at all: cut between words, never inside one
flat = " ".join(["wordy"] * 80)
pieces = ss.split_long(flat)
assert len(pieces) > 1 and " ".join(pieces) == flat
assert all(len(p) <= 160 + ss.MIN_PIECE for p in pieces), "a crumb is glued on, so a piece may run a word over"

# the limit is a setting; 0 turns splitting off
assert len(ss.split_long(long, limit=80)) > len(ss.split_long(long, limit=160))
os.environ["LUNA_VOICE_SPLIT_CHARS"] = "0"
assert ss.split_long(long) == [long]
os.environ["LUNA_VOICE_SPLIT_CHARS"] = "banana"
assert ss.split_limit() == 160
os.environ.pop("LUNA_VOICE_SPLIT_CHARS")
print("long sentences OK")

# 3. Halves for the one retry
a, b = ss.halves("I walked all the way over there, and then I decided it was wrong.")
assert a.endswith(",") and b.startswith("and then"), (a, b)
a, b = ss.halves("this one has no commas in it at all but plenty of words")
assert f"{a} {b}" == "this one has no commas in it at all but plenty of words" and abs(len(a) - len(b)) < 12
assert ss.halves("Fine.") == [] and ss.halves("okay, sure thing") == []
print("halves OK")

# 4. Text her English voice cannot read gets a voice that can
assert ss.edge_voice_for("Hello there, how was your day?") is None
assert ss.edge_voice_for("caf\u00e9 d\u00e9j\u00e0 vu, se\u00f1or") is None, "accented Latin is still hers"
assert ss.edge_voice_for("\u3053\u3093\u306b\u3061\u306f\u3001\u30ab\u30a4\u3002") == "ja-JP-NanamiNeural"
assert ss.edge_voice_for("\u4eca\u65e5\u306f\u3044\u3044\u5929\u6c17\u3067\u3059\u306d") == "ja-JP-NanamiNeural", \
    "kanji with kana is Japanese, not Chinese"
assert ss.edge_voice_for("\u4f60\u597d\uff0c\u4eca\u5929\u600e\u4e48\u6837") == "zh-CN-XiaoxiaoNeural"
assert ss.edge_voice_for("\uc548\ub155\ud558\uc138\uc694") == "ko-KR-SunHiNeural"
assert ss.edge_voice_for("\u041f\u0440\u0438\u0432\u0435\u0442, \u043a\u0430\u043a \u0434\u0435\u043b\u0430?") == "ru-RU-SvetlanaNeural"
assert ss.edge_voice_for("That means \u732b in Japanese, which is just a cat.") is None, "one borrowed word: her own voice"
assert ss.edge_voice_for("123 !!! ...") is None
os.environ["LUNA_VOICE_MULTILINGUAL"] = "false"
assert ss.edge_voice_for("\u3053\u3093\u306b\u3061\u306f") is None
os.environ.pop("LUNA_VOICE_MULTILINGUAL")
print("other languages OK")

# 5. Wiring in VoiceHandler.synth_sentence (engine and Edge faked)
from luna import voice as V  # noqa: E402

SEG = np.full((480, 2), 0.1, dtype=np.float32)


def make_voice(fail_over: int | None = None, fail_always: bool = False):
    v = object.__new__(V.VoiceHandler)
    v.tts_enabled, v.tts_engine, v.edge_voice = True, "gura", "en-US-AnaNeural"
    v.calls, v.edge_calls = [], []

    async def edge(text, pitch, rate):
        v.edge_calls.append(text)
        return np.full(240, 0.1, dtype=np.float32), 24000

    async def convert(engine, mono, sr, emotion, text):
        v.calls.append(text)
        if fail_always or (fail_over is not None and len(text) > fail_over):
            raise RuntimeError("Conv_76: not enough memory")
        return SEG.copy()
    v._edge_pcm, v._rvc_convert = edge, convert
    return v


async def wiring():
    v = make_voice()
    out = await v.synth_sentence("Fine.", tail_s=0.0)
    assert v.calls == ["Fine."] and len(out) == len(SEG)

    v = make_voice()
    out = await v.synth_sentence(long, tail_s=0.0)
    assert v.calls == ss.split_long(long) and len(v.calls) >= 2
    assert len(out) == len(SEG) * len(v.calls), "the pieces are joined into one segment"

    # the engine chokes on anything over 40 characters: it is retried as two halves, still her voice
    line = "I walked all the way over there, and then I decided it was wrong."
    v = make_voice(fail_over=40)
    out = await v.synth_sentence(line, tail_s=0.0)
    assert v.calls == [line] + ss.halves(line), v.calls
    assert len(out) == 2 * len(SEG)
    assert v.edge_calls == [line] + ss.halves(line), "no plain-Edge fallback was needed"

    # the engine is down completely: plain Edge still speaks the line
    v = make_voice(fail_always=True)
    out = await v.synth_sentence(line, tail_s=0.0)
    assert out is not None and len(out) > 0
    assert v.edge_calls[-1] == line

    v.tts_enabled = False
    assert await v.synth_sentence(line) is None
asyncio.run(wiring())
print("voice wiring OK")

print("\nALL VOICE SPLIT CHECKS PASSED")
