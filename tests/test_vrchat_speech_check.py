"""
Phantom speech on the microphone: a breath, a tick or the fan must not become a sentence she answers,
and short real replies ("yes", "no", "stop", "come here", "Luna") must still be heard.

Made-up sound only (tones and noise built here) and a stand-in for the speech-to-text service:
no microphone, no audio device, no API call.
"""
import io
import json
import os
import sys
import tempfile
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _key in ("VRCHAT_SPEECH_CHECK", "VRCHAT_EARS_DEBUG", "LUNA_STT_CONTEXT", "LUNA_STT_MODEL"):
    os.environ.pop(_key, None)
os.environ["VRCHAT_EARS_LOG"] = "false"          # nothing is written to data/logs by this suite
os.environ["VRCHAT_STT_PER_MIN"] = "0"           # an evening of clips in one second: no request budget here
os.environ["GROQ_API_KEY"] = os.environ.get("GROQ_API_KEY") or "test-key"   # the client below is a stand-in

import speech_recognition as sr  # noqa: E402

import platforms.vrchat.vrchat_luna as vl  # noqa: E402

RATE = 44100                                      # a real microphone's rate; the check converts it
rng = np.random.default_rng(7)
PHANTOM = "I'm thinking of a little bit."        # what she "heard" on 26 Dec while Kai said nothing
HER_QUESTION = "Which song are you thinking of?"  # her line just before it


def amp(db: float) -> float:
    return 10.0 ** (db / 20.0)


def voice(seconds: float, level: float = -22.0, f0: float = 140.0) -> np.ndarray:
    """A voiced syllable: a stack of harmonics that swells and fades."""
    t = np.arange(int(RATE * seconds)) / RATE
    wave = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 12))
    wave = wave / np.sqrt(np.mean(wave ** 2))
    ramp = max(1, int(0.03 * RATE))
    env = np.ones(len(t))
    env[:ramp], env[-ramp:] = np.linspace(0, 1, ramp), np.linspace(1, 0, ramp)
    return wave * env * amp(level)


def hiss(seconds: float, level: float) -> np.ndarray:
    """A soft burst of noise that swells and fades: a breath, a sleeve, a chair."""
    n = int(RATE * seconds)
    return rng.standard_normal(n) * np.hanning(n) * amp(level) * 1.6


def tick(level: float = -10.0) -> np.ndarray:
    """A key or mouse click: a few milliseconds of noise dying away."""
    n = int(RATE * 0.03)
    return rng.standard_normal(n) * np.exp(-np.arange(n) / (0.004 * RATE)) * amp(level)


def quiet(seconds: float) -> np.ndarray:
    return np.zeros(int(RATE * seconds))


def clip(*parts: np.ndarray, room: float = -60.0) -> sr.AudioData:
    """The parts in a row with 0.3 s of room on both sides (what the microphone listener hands over)."""
    sound = np.concatenate([quiet(0.3), *parts, quiet(0.3)])
    sound = sound + rng.standard_normal(len(sound)) * amp(room)
    pcm = (np.clip(sound, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
    return sr.AudioData(pcm, RATE, 2)


def word(syllables: int, level: float = -22.0, each: float = 0.32) -> list[np.ndarray]:
    parts: list[np.ndarray] = []
    for i in range(syllables):
        parts += [voice(each, level, 130.0 + 12 * (i % 3)), quiet(0.07)]
    return parts[:-1]


def said(syllables: int, level: float = -22.0, each: float = 0.32) -> sr.AudioData:
    return clip(*word(syllables, level, each))


def typing(keys: int = 6) -> list[np.ndarray]:
    return [part for _ in range(keys) for part in (tick(-25.0), quiet(0.14))]


class _Mic(sr.AudioSource):
    """A microphone that plays back made-up sound, for speech_recognition's own listener."""

    def __init__(self, sound: np.ndarray):
        self.CHUNK, self.SAMPLE_RATE, self.SAMPLE_WIDTH = 1024, RATE, 2
        buf = io.BytesIO((np.clip(sound, -1.0, 1.0) * 32767).astype(np.int16).tobytes())
        self.stream = types.SimpleNamespace(read=lambda n: buf.read(n * 2), left=lambda: len(buf.getvalue()) - buf.tell())


def listener(*parts: np.ndarray, room: float = -60.0) -> sr.AudioData | None:
    """
    What the real microphone listener makes of a sound in a quiet room: the same library rule and
    settings as _start_stt_listener (opens on anything 1.5x louder than the room that lasts 0.3 s,
    ends after 0.45 s of quiet). None = it did not take the sound for a phrase at all.
    """
    def noise(seconds: float) -> np.ndarray:
        return rng.standard_normal(int(RATE * seconds)) * amp(room)

    event = np.concatenate(parts)
    rec = sr.Recognizer()
    rec.dynamic_energy_threshold = True
    rec.pause_threshold = 0.45
    rec.non_speaking_duration = 0.30
    rec.adjust_for_ambient_noise(_Mic(noise(0.8)), duration=0.8)
    mic = _Mic(np.concatenate([noise(4.0), event + noise(len(event) / RATE), noise(2.0)]))
    audio = rec.listen(mic, phrase_time_limit=7)
    return audio if mic.stream.left() > 0 else None      # stream ran dry = nothing was picked up


class FakeWhisper:
    """Stands in for the speech-to-text service: answers what the test tells it to, remembers what it was asked."""

    def __init__(self):
        self.calls: list[dict] = []
        self.answer: dict = {"text": ""}
        self.refuse_details = False

    def says(self, text: str, no_speech: float | None = 0.02, logprob: float = -0.3, repeat: float = 1.0):
        self.answer = {"text": text}
        if no_speech is not None:
            self.answer["segments"] = [{"id": 0, "start": 0.0, "end": 1.0, "text": text, "no_speech_prob": no_speech,
                                        "avg_logprob": logprob, "compression_ratio": repeat}]

    def create(self, **kw):
        self.calls.append(kw)
        if self.refuse_details and "response_format" in kw:
            raise RuntimeError("Error code: 400 - response_format is not supported")
        return types.SimpleNamespace(**self.answer)


class FakeRec:
    heard = "hello luna"

    def recognize_google(self, audio):
        return self.heard


def new_luna(fake: FakeWhisper, her_last_line: str | None = None):
    luna = object.__new__(vl.LunaInVRChat)
    luna._groq_stt = types.SimpleNamespace(audio=types.SimpleNamespace(transcriptions=fake))
    luna.world = types.SimpleNamespace(other_players=lambda: [])
    luna.ai = types.SimpleNamespace(variety=types.SimpleNamespace(lines=[her_last_line] if her_last_line else []))
    return luna


def hear(luna, audio, **kw) -> str:
    return luna._transcribe_audio(FakeRec(), audio, **kw)


# 1. The bug, end to end: Kai types a few keys and says nothing. The microphone listener takes the
#    clatter for a phrase, speech-to-text (told her last line) writes a sentence, and she answers it.
#    Speech-to-text itself gave it poor odds of being speech; nothing looked.
fake = FakeWhisper()
luna = new_luna(fake, HER_QUESTION)
fake.says(PHANTOM, no_speech=0.74, logprob=-0.9)
keys = listener(*typing())
assert keys is not None, "the listener does pass typing on as a phrase (that is what opens her ears)"
assert hear(luna, keys) == "", "typing became a sentence from Kai"
print("typing is not a sentence OK")

# ... and what Kai really says, however short, still comes through that same listener
for text, syllables in (("Yes.", 1), ("No.", 1), ("Stop.", 1), ("Come here.", 2), ("Luna.", 2)):
    spoken = listener(*word(syllables, each=0.42))
    assert spoken is not None
    fake.says(text)
    assert hear(luna, spoken) == text, f"deaf to a real {text!r}"
soft = listener(*word(1, level=-45.0, each=0.42))
fake.says("Stop.")
assert soft is not None and hear(luna, soft) == "Stop.", "said softly"
noisy = listener(*word(2, level=-37.0, each=0.3), room=-45.0)
fake.says("Come here.")
assert noisy is not None and hear(luna, noisy) == "Come here.", "only 8 dB over a loud fan"
print("short real replies come through the real listener OK")

breath = clip(hiss(0.22, -47.0))
fake.says(PHANTOM, no_speech=0.74, logprob=-0.9)
assert hear(luna, breath) == "", "a scrap of noise with a doubtful transcript"

# From here on the new module is used directly as well
from platforms.vrchat import hearing, speech_check  # noqa: E402

# 2. She is not deaf: short real replies survive, also when one of the two witnesses has doubts
fake = FakeWhisper()
luna = new_luna(fake, "Want me to come over?")
for text, syllables in (("Yes.", 1), ("No.", 1), ("Stop.", 1), ("Come here.", 2), ("Luna.", 2), ("Luna?", 2),
                        ("Okay.", 2), ("Bye.", 1), ("Stop talking.", 3), ("Hahaha.", 3)):
    fake.says(text)
    assert hear(luna, said(syllables)) == text, f"deaf to a real {text!r}"
fake.says("No.", no_speech=0.7, logprob=-1.2)
assert hear(luna, said(1)) == "No.", "speech-to-text unsure but the sound was a clear voice: keep it"
fake.says("No.")
assert hear(luna, said(1, each=0.16)) == "No.", "a clipped 'no' that speech-to-text is sure of: keep it"
for _ in range(6):                                   # she learns how loud Kai usually is
    fake.says("Can you show me that dance again?")
    assert hear(luna, said(6)) == "Can you show me that dance again?"
assert luna._speech_check.usual.value() is not None and -30 < luna._speech_check.usual.value() < -15
fake.says("Stop.")
assert hear(luna, said(1, level=-40.0)) == "Stop.", "said softly, speech-to-text sure: keep it"
fake.says("Come here.")
assert hear(luna, said(2, level=-40.0, each=0.2)) == "Come here.", "soft AND short, speech-to-text sure: keep it"
print("short real replies still heard OK")

# 3. Sound nobody could have spoken is never sent to speech-to-text (it costs quota and invites a guess)
before = len(fake.calls)
fake.says(PHANTOM)
louder_fan = rng.standard_normal(RATE) * amp(-58.2)   # the room getting 4 dB louder: enough to open the mic
assert hear(luna, clip(louder_fan)) == "", "steady noise is not speech"
assert hear(luna, clip(tick())) == "", "one click is not speech"
assert hear(luna, clip(tick(), quiet(0.35), tick())) == "", "two clicks are not speech"
double_click = listener(tick(-20.0), quiet(0.35), tick(-20.0))
assert double_click is not None and hear(luna, double_click) == "", "the listener passes two clicks on; the check stops them"
assert len(fake.calls) == before, "none of those reached speech-to-text"
assert hear(luna, said(1)) == PHANTOM and len(fake.calls) == before + 1, "a voice does"
print("ticks and fan noise never reach speech-to-text OK")

# 4. Far quieter than Kai usually is AND speech-to-text has doubts: dropped. One doubt alone: kept.
murmur = lambda: clip(voice(0.3, -46.0), quiet(0.1), voice(0.35, -46.0))   # noqa: E731  (a TV, someone next door)
fake.says("I'm sorry.", no_speech=0.3, logprob=-1.15)
assert hear(luna, murmur()) == ""
fake.says("I'm not sure.", no_speech=0.66, logprob=-0.4)
assert hear(luna, murmur()) == ""
fake.says("I'm not sure.")
assert hear(luna, murmur()) == "I'm not sure.", "speech-to-text is sure: a quiet line is still a line"
fake.says("I'm sorry.", no_speech=0.3, logprob=-1.15)
assert hear(luna, said(3)) == "I'm sorry.", "at Kai's usual loudness: kept"
print("quiet sound plus a doubtful transcript is dropped OK")

# 5. Text that reads like the END of a sentence (speech-to-text carrying on from her own line) on a scrap of sound
for scrap in ("n't.", "the", "and I'm not sure.", "of the world."):
    fake.says(scrap)
    assert hear(luna, clip(hiss(0.2, -30.0))) == "", scrap
fake.says("you were standing there. Do you like this map?")
assert hear(luna, said(8)) == "you were standing there. Do you like this map?", "a real sentence after a pause: kept"
print("sentence endings on a scrap of sound are dropped OK")

# 6. What else the listener knows about the clip (evidence): his avatar's voice meter, her own voice
fake.says("Mmm, that.", no_speech=0.7)
assert hear(luna, said(3), evidence={"avatar": 0.0}) == "", "his avatar's meter never moved and STT doubts it"
assert hear(luna, said(3, level=-44.0), evidence={"avatar": 0.8}) == "Mmm, that.", "the meter says he spoke: kept"
fake.says("and I'm going to be able to do it.")
assert hear(luna, said(8), evidence={"own_voice": 0.9}) == "", "her own voice in his microphone, carried on by STT"
fake.says("Stop talking.")
assert hear(luna, said(3), evidence={"own_voice": 0.9}) == "Stop talking.", "talking over her still works"
level = luna._speech_check.usual.value()
for _ in range(30):                                  # a television at the far wall, transcribed with confidence
    fake.says("And now the weather for tomorrow.")
    assert hear(luna, said(8, level=-45.0), evidence={"avatar": 0.0}) == "And now the weather for tomorrow."
assert luna._speech_check.usual.value() == level, "what his avatar's meter never heard is not how loud HE is"
print("avatar meter and her own voice count as witnesses OK")

# 7. Her line is only given to speech-to-text as a hint when the clip clearly holds speech,
#    and never as a sentence left to finish
fake = FakeWhisper()
luna = new_luna(fake, HER_QUESTION)
fake.says("Jazz, mostly Chet Baker.")
hear(luna, said(6))
assert fake.calls[-1]["prompt"] == f"Luna, {vl.HOST_NAME}. {HER_QUESTION}", fake.calls[-1]["prompt"]
assert fake.calls[-1]["response_format"] == "verbose_json", "asks for speech-to-text's own doubt figures"
fake.says("Yes.")
hear(luna, said(1))
assert fake.calls[-1]["prompt"] == f"Luna, {vl.HOST_NAME}.", "a scrap of sound gets the names only"
cut = hearing.stt_prompt(["Kai"], "Kai still thinks his Tekken skills are unbeatable, but honestly he's j")
assert cut == "Luna, Kai. Kai still thinks his Tekken skills are unbeatable.", cut
cut = hearing.stt_prompt(["Kai"], "Obviously. It's the only way to justify eating five different desserts in one sit")
assert cut == "Luna, Kai. Obviously.", cut
cut = hearing.stt_prompt(["Kai"], "Silence is just my way of telling you I'm thinking of ten different wa")
assert cut == "Luna, Kai.", cut
long_prompt = hearing.stt_prompt(["Kai"], "One two three. " * 40)
assert len(long_prompt) <= hearing.MAX_PROMPT_CHARS and long_prompt.endswith("three."), long_prompt
assert hearing.stt_prompt(["Kai"], HER_QUESTION) == f"Luna, Kai. {HER_QUESTION}"
print("speech-to-text is never handed a sentence to finish OK")

# 8. No figures from the service (old reply shape, Google fallback): nothing is dropped on a guess
fake = FakeWhisper()
luna = new_luna(fake)
fake.says("Hey Luna.", no_speech=None)
assert hear(luna, said(3)) == "Hey Luna."
fake.says("Thank you.", no_speech=None)
assert hear(luna, said(2)) == "", "the old stock-phrase filter still applies"
fake.refuse_details = True
fake.says("Hey Luna.", no_speech=None)
assert hear(luna, said(3)) == "Hey Luna.", "service refuses the detailed reply: ask the plain way"
assert "response_format" not in fake.calls[-1]
n = len(fake.calls)
assert hear(luna, said(3)) == "Hey Luna." and len(fake.calls) == n + 1, "and keep asking the plain way"
luna._groq_stt_cooldown_until = 1e12                 # rate limited: Google speech-to-text answers
assert hear(luna, said(3)) == "hello luna"
assert hear(luna, clip(tick())) == "", "a click is not sent to Google either"
print("no figures, no guessing OK")

# 9. Off switch, and her VRChat ears are left exactly as they were
fake = FakeWhisper()
luna = new_luna(fake, HER_QUESTION)
fake.says(PHANTOM, no_speech=0.74, logprob=-0.9)
assert luna._transcribe_audio(None, breath, source="world") == PHANTOM
assert "response_format" not in fake.calls[-1] and fake.calls[-1]["prompt"].endswith(HER_QUESTION)
os.environ["VRCHAT_SPEECH_CHECK"] = "false"
assert hear(luna, breath) == PHANTOM, "switched off: everything as before"
assert "response_format" not in fake.calls[-1] and fake.calls[-1]["prompt"].endswith(HER_QUESTION)
assert hear(luna, clip(tick())) == PHANTOM
assert hearing.stt_prompt(["Kai"], "but honestly he's j") == "Luna, Kai. but honestly he's j", "the old hint, too"
os.environ.pop("VRCHAT_SPEECH_CHECK")
assert hear(luna, breath) == ""
print("off switch and world ears untouched OK")

# 10. Measuring a clip
m = speech_check.measure(said(2).get_raw_data(), RATE)
assert 0.55 <= m.sound_s <= 0.72 and -25 < m.level_db < -19 and -63 < m.room_db < -57, m
m = speech_check.measure(breath.get_raw_data(), RATE)
assert 0.04 < m.sound_s < speech_check.BRIEF_S, m
m = speech_check.measure(clip(tick()).get_raw_data(), RATE)
assert m.sound_s < speech_check.TICK_S, m
assert speech_check.measure(b"", RATE) is None and speech_check.measure(b"\x00\x00" * 100, RATE) is None
assert speech_check.measure_audio(types.SimpleNamespace()) is None, "an odd audio object is no reason to go deaf"
print("clip measurements OK")

# 11. What the listener knows besides the sound: his avatar's voice meter and her own voice, by the clock
from platforms.vrchat import ear_gate  # noqa: E402

meter, own = ear_gate.ActivityLog(), ear_gate.ActivityLog()
meter.mark_span(100.0, 101.0)
own.mark_span(110.0, 113.0)
g = speech_check.gather(100.0, 101.0, meter=meter, meter_live=True, own=own, spoke_end=90.0)
assert g == {"avatar": 1.0, "own_voice": 0.0, "since_luna": 11.0}, g
g = speech_check.gather(104.0, 105.0, meter=meter, meter_live=True, own=own, spoke_end=90.0)
assert g["avatar"] == 0.0, "meter reporting and flat"
g = speech_check.gather(104.0, 105.0, meter=meter, meter_live=False, own=own, spoke_end=90.0)
assert g["avatar"] is None, "his VRChat microphone is muted or not reporting: unknown, not flat"
g = speech_check.gather(111.0, 112.0, meter=meter, meter_live=True, own=own, speaking=True, spoke_end=90.0)
assert g["own_voice"] == 1.0 and g["since_luna"] == 0.0
g = speech_check.gather(120.0, 122.0, own=ear_gate.ActivityLog(), spoke_end=121.0)
assert g["own_voice"] == 0.5 and g["avatar"] is None, "she stopped half-way through the clip (no ears needed)"
assert speech_check.gather(5.0, 6.0)["since_luna"] is None, "she has not spoken yet"
luna = new_luna(FakeWhisper())
luna.vrc_is_unmuted, luna._kai_voice_msg_ts, luna.speaking, luna._last_speak_end_ts = True, 104.9, False, 90.0
luna._kai_voice_log, luna._self_voice_log = meter, own
audio = said(1)                                       # 0.92 s long
assert luna._mic_evidence(audio, 105.45, 0.45) == {"avatar": 0.0, "own_voice": 0.0, "since_luna": 15.0}
luna.vrc_is_unmuted = False
assert luna._mic_evidence(audio, 105.45, 0.45)["avatar"] is None
assert object.__new__(vl.LunaInVRChat)._mic_evidence(audio, 105.45, 0.45) == {}, "never a reason to stop listening"
print("what else the listener knows OK")

# 12. The notes for the next live session: one line per microphone clip, with every figure
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "ears.jsonl"
    said_lines: list[str] = []
    check = speech_check.MicCheck(log_path=path, out=said_lines.append)
    fake = FakeWhisper()
    luna = new_luna(fake, HER_QUESTION)
    luna._speech_check = check
    os.environ["VRCHAT_EARS_LOG"] = "true"
    fake.says(PHANTOM, no_speech=0.74, logprob=-0.9, repeat=0.8)
    assert hear(luna, breath, evidence={"avatar": 0.0, "since_luna": 6.1}) == ""
    fake.says("Yes.")
    assert hear(luna, said(1), evidence={"avatar": 0.9, "since_luna": 2.0}) == "Yes."
    assert hear(luna, clip(tick())) == ""
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [r["verdict"] for r in rows] == ["dropped", "heard", "skipped"], rows
    assert rows[0]["text"] == PHANTOM and rows[0]["no_speech"] == 0.74 and rows[0]["logprob"] == -0.9
    assert rows[0]["avatar"] == 0.0 and rows[0]["since_luna"] == 6.1 and rows[0]["hint"] is False
    assert rows[0]["sound_s"] < speech_check.BRIEF_S and rows[0]["why"]
    assert rows[1]["text"] == "Yes." and rows[1]["avatar"] == 0.9 and rows[1]["why"] == ""
    assert rows[2]["text"] == "" and rows[2]["no_speech"] is None
    dropped = [line for line in said_lines if "not speech" in line]
    assert len(dropped) == 1 and PHANTOM in dropped[0] and "74%" in dropped[0], said_lines
    assert sum("ears" in line and str(path) in line for line in said_lines) == 1, "says once where the notes go"
    os.environ["VRCHAT_EARS_DEBUG"] = "true"
    before = len(said_lines)
    fake.says("Yes.")
    assert hear(luna, said(1)) == "Yes."
    assert len(said_lines) == before + 1 and "heard" in said_lines[-1] and "no-speech" in said_lines[-1], said_lines[-1]
    os.environ.pop("VRCHAT_EARS_DEBUG")
    os.environ["VRCHAT_EARS_LOG"] = "false"
    size = path.stat().st_size
    assert hear(luna, said(1)) == "Yes." and path.stat().st_size == size, "notes switched off"
print("notes for the next live session OK")

print("\nALL SPEECH CHECK TESTS PASSED")
