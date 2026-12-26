"""
While Groq speech-to-text is rate limited she listens through the backup recogniser (Google), which
gives no confidence figures. Household talk in the background must not become "Kai said ...", what
Kai really says must still be heard, and the console says when the backup starts and ends.

Made-up sound and stand-ins for both recognisers: no microphone, no audio device, no API call.
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _key in ("VRCHAT_SPEECH_CHECK", "VRCHAT_BACKUP_CHECK", "VRCHAT_EARS_DEBUG", "LUNA_STT_CONTEXT", "LUNA_STT_MODEL"):
    os.environ.pop(_key, None)
os.environ["VRCHAT_EARS_LOG"] = "false"          # nothing is written to data/logs by this suite
os.environ["VRCHAT_STT_PER_MIN"] = "0"           # an evening's clips in one second: no request budget here
os.environ["GROQ_API_KEY"] = os.environ.get("GROQ_API_KEY") or "test-key"   # the client below is a stand-in

import speech_recognition as sr  # noqa: E402

import platforms.vrchat.vrchat_luna as vl  # noqa: E402

RATE = 44100
rng = np.random.default_rng(5)


def amp(db: float) -> float:
    return 10.0 ** (db / 20.0)


def voice(seconds: float, level: float = -22.0, f0: float = 140.0) -> np.ndarray:
    t = np.arange(int(RATE * seconds)) / RATE
    wave = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 12))
    wave = wave / np.sqrt(np.mean(wave ** 2))
    ramp = max(1, int(0.03 * RATE))
    env = np.ones(len(t))
    env[:ramp], env[-ramp:] = np.linspace(0, 1, ramp), np.linspace(1, 0, ramp)
    return wave * env * amp(level)


def quiet(seconds: float) -> np.ndarray:
    return np.zeros(int(RATE * seconds))


def tick(level: float = -25.0) -> np.ndarray:
    n = int(RATE * 0.03)
    return rng.standard_normal(n) * np.exp(-np.arange(n) / (0.004 * RATE)) * amp(level)


def said(syllables: int, level: float = -22.0, each: float = 0.4, room: float = -40.0) -> sr.AudioData:
    """A clip as the microphone listener hands it over, in a room as loud as Kai's (-40 dB)."""
    parts: list[np.ndarray] = []
    for i in range(syllables):
        parts += [voice(each, level, 130.0 + 12 * (i % 3)), quiet(0.07)]
    return clip(*parts[:-1], room=room)


def clip(*parts: np.ndarray, room: float = -40.0) -> sr.AudioData:
    sound = np.concatenate([quiet(0.3), *parts, quiet(0.3)])
    sound = sound + rng.standard_normal(len(sound)) * amp(room)
    return sr.AudioData((np.clip(sound, -1.0, 1.0) * 32767).astype(np.int16).tobytes(), RATE, 2)


def next_door(seconds: float = 1.4) -> sr.AudioData:
    """Family talking across the room: real speech, 12 dB over the room, far under Kai at his microphone."""
    return said(max(1, int(seconds / 0.47)), level=-28.0 - 14.0, room=-52.0)


class FakeGroq:
    """Stands in for Groq speech-to-text: answers with confidence figures, or says it is rate limited."""

    def __init__(self):
        self.calls, self.limited, self.text = 0, False, ""

    def create(self, **kw):
        self.calls += 1
        if self.limited:
            raise RuntimeError("Error code: 429 - rate_limit_exceeded")
        seg = {"no_speech_prob": 0.02, "avg_logprob": -0.3, "compression_ratio": 1.0}
        return types.SimpleNamespace(text=self.text, segments=[seg])


class FakeGoogle:
    """Stands in for the backup recogniser: words only, no figures."""

    def __init__(self):
        self.calls, self.text = 0, ""

    def recognize_google(self, audio):
        self.calls += 1
        return self.text


def new_luna():
    luna = object.__new__(vl.LunaInVRChat)
    luna.groq, luna.google = FakeGroq(), FakeGoogle()
    luna._groq_stt = types.SimpleNamespace(audio=types.SimpleNamespace(transcriptions=luna.groq))
    luna.world = types.SimpleNamespace(other_players=lambda: [])
    luna.ai = types.SimpleNamespace(variety=types.SimpleNamespace(lines=[]))
    return luna


def hear(luna, audio, groq: str = "", google: str = "", **kw) -> tuple[str, str]:
    """What she takes Kai to have said, and what the console showed meanwhile."""
    luna.groq.text, luna.google.text = groq, google
    shown = io.StringIO()
    with contextlib.redirect_stdout(shown):
        text = luna._transcribe_audio(luna.google, audio, **kw)
    return text, shown.getvalue()


def probe_again(luna):
    luna._groq_stt_cooldown_until = 0.0              # the 30 s pause is over: the next clip tries Groq again


# 1. A normal evening: Groq answers, she learns how loud Kai is at his microphone
luna = new_luna()
for _ in range(5):
    assert hear(luna, said(6), groq="Can you show me that dance again?")[0] == "Can you show me that dance again?"
assert luna.google.calls == 0

# 2. The bug: Groq gets rate limited, the backup recogniser takes over, and the family talking across
#    the room comes back as words with no figures to doubt them by: "Kai said merry christmas".
luna.groq.limited = True
text, console = hear(luna, next_door(), google="merry christmas")
assert text == "", "household talk on the backup recogniser was taken for Kai"
print("background talk on the backup recogniser is not Kai OK")

# From here on the modules are used directly as well
from platforms.vrchat import hearing, speech_check  # noqa: E402

assert luna.google.calls == 0, "and it was not sent to the backup recogniser at all"
assert console.count("backup") >= 2 and "rate limited" in console, console
assert "[mic] (not speech:" in console and "backup recogniser" in console and "quieter than you usually are" in console

# 3. She is not deaf on the backup: what Kai says at his microphone gets through, however short
for words, syllables in (("yes", 1), ("no", 1), ("stop", 1), ("come here", 2), ("luna", 2), ("how are you", 3)):
    text, console = hear(luna, said(syllables), google=words)
    assert text == words, f"deaf to a real {words!r} on the backup recogniser"
    assert console == "", "nothing to say about a line that is simply heard"
text, _ = hear(luna, said(1, level=-30.0), google="yes")
assert text == "yes", "a softer yes, 8 dB under his usual"
print("short real replies on the backup recogniser OK")

# 4. Sound that cannot be him never reaches the backup recogniser (cheaper, and nobody else's talk leaves the PC)
sent = luna.google.calls
keys = clip(*[part for _ in range(6) for part in (tick(-12.0), quiet(0.14))])
assert speech_check.measure_audio(keys).sound_s >= speech_check.TICK_S, "(a clip the tick rule lets through)"
for audio in (next_door(), next_door(2.3), keys):
    assert hear(luna, audio, google="hindi maganda")[0] == ""
assert luna.google.calls == sent, "none of them was sent"
print("far-away and scrappy sound is not sent to the backup recogniser OK")

# 5. Her own voice from the speakers: the backup recogniser makes scraps of it ("count", "mommy a")
text, console = hear(luna, said(2), google="count", evidence={"own_voice": 1.0})
assert text == "" and "she was talking herself" in console and "backup recogniser" in console, console
for words in ("stop talking", "luna wait", "stop"):
    assert hear(luna, said(3), google=words, evidence={"own_voice": 1.0})[0] == words, "telling her to stop still works"
assert hear(luna, said(2), google="count", evidence={"own_voice": 0.2})[0] == "count", "she had nearly finished"
print("her own voice on the backup recogniser OK")

# 6. His avatar's voice meter, when it can be believed, counts for more than loudness
ok_meter = {"meter_ok": True, "avatar": 0.0, "meter_s": 0.0}
assert hear(luna, said(4), google="and now the weather", evidence=ok_meter)[0] == "", "loud television, meter flat"
talked = {"meter_ok": True, "avatar": 0.9, "meter_s": 0.6}
assert hear(luna, said(3, level=-40.0, room=-52.0), google="can you hear me", evidence=talked)[0] == \
    "can you hear me", "18 dB under his usual, but his avatar talked"
unproven = {"meter_ok": False, "avatar": 0.0, "meter_s": 0.0}
assert hear(luna, said(3), google="can you hear me", evidence=unproven)[0] == "can you hear me", \
    "a meter that has not shown his voice yet proves nothing"

# ... and that verdict really travels with the clip: the talk gate (talk_gate.py) saw his avatar talk
import time  # noqa: E402

from platforms.vrchat import ear_gate, talk_gate  # noqa: E402

soft = said(3, level=-40.0, room=-52.0)
span = len(soft.frame_data) / float(soft.sample_rate * soft.sample_width)
luna._kai_voice_level = ear_gate.VoiceLevel()
luna._talk_gate = talk_gate.TalkGate(out=lambda _line: None)
now = time.time()
for i in range(int((span - 0.6) / 0.1)):             # the meter while he spoke, as his VRChat sends it
    luna._talk_gate.voice(0.5, now - span + 0.4 + 0.1 * i)
luna._talk_gate.voice(0.02, now - 0.2)
seen: dict = {}
assert luna._talking_in_vrchat(soft, now, 0.45, seen) and seen["gate"] == "meter" and seen["meter_ok"], seen
assert hear(luna, soft, google="can you hear me", evidence=seen)[0] == "can you hear me"
for i in range(20):                                  # the room only: the gate turns the clip away itself
    luna._talk_gate.voice(0.05, now + 10.0 + 0.1 * i)
seen = {}
assert not luna._talking_in_vrchat(soft, now + 12.4, 0.45, seen) and not seen["meter_ok"], seen
print("avatar meter on the backup recogniser OK")

# ... and nothing Kai really said on the backup recogniser on 26 Dec would have been lost: the
# figures of those clips, from her notes (seconds of sound, loudness), against his usual that night
from platforms.vrchat import speech_check as sc  # noqa: E402

REAL = (("do you", 0.72, -27.0), ("no", 0.60, -29.1), ("enter", 0.72, -28.5), ("hello", 0.40, -25.5),
        ("youtube", 1.88, -17.5), ("no she", 0.38, -32.7), ("i'm working", 0.28, -28.9), ("can you", 0.64, -30.6),
        ("i'm talking", 0.64, -30.4), ("where do i", 0.36, -27.2), ("i don't know how", 0.50, -27.2),
        ("now you look so", 0.50, -29.4), ("i think she goes away", 1.14, -24.6))
for words, sound_s, level in REAL:
    real = sc.Clip(sound_s + 0.9, sound_s, level, -39.5)
    for usual in (None, -24.4, -26.2):
        assert sc.backup_doubt(real, usual, {"own_voice": 0.0}, words) == "", (words, usual)
assert sc.backup_doubt(sc.Clip(1.0, 0.14, -32.5, -39.5), -25.4, {}), "the 0.14 s clip Google found no words in"
print("his real lines of 26 Dec on the backup recogniser: all heard OK")

# 7. One line when the backup starts, one when Groq is back, nothing in between
luna = new_luna()
luna.groq.limited = True
text, console = hear(luna, said(3), google="hello luna")
assert text == "hello luna" and console.count("\n") == 1 and "rate limited" in console and "backup" in console, console
for _ in range(3):                                   # every 30 s the next clip tries Groq again: still limited
    probe_again(luna)
    text, console = hear(luna, said(3), google="hello luna")
    assert text == "hello luna" and console == "", console
luna.groq.limited = False
probe_again(luna)
text, console = hear(luna, said(3), groq="Hello Luna.")
assert text == "Hello Luna." and console == "", "one good answer could be a fluke"
text, console = hear(luna, said(3), groq="Hello Luna.")
assert text == "Hello Luna." and console.count("\n") == 1 and "back on Groq" in console, console
assert hear(luna, said(3), groq="Hello Luna.")[1] == ""
luna.groq.limited = True
assert "rate limited" in hear(luna, said(3), google="hello luna")[1], "a new spell is announced again"
spell = hearing.BackupSpell(out=lambda _line: None)
assert not spell.active
spell.limited(100.0)
spell.answered(130.0)
spell.limited(131.0)                                 # Groq answered once and is limited again: same spell
assert spell.active and spell.since == 100.0
spell.answered(160.0)
spell.answered(161.0)
assert not spell.active
print("backup spell: one line in, one line out OK")

# 8. Nothing to go by (first minutes of a session, no meter): as before, rather than deaf
luna = new_luna()
luna.groq.limited = True
assert hear(luna, next_door(), google="merry christmas")[0] == "merry christmas"
assert luna._speech_check.usual.value() is None, "and what the backup recogniser heard teaches her nothing about Kai"
for _ in range(5):                                   # his avatar's meter vouches for these: that is how loud he is
    assert hear(luna, said(2), google="come here", evidence={"meter_ok": True, "avatar": 0.9, "meter_s": 0.5})[0]
assert -30 < luna._speech_check.usual.value() < -15
assert hear(luna, next_door(), google="merry christmas")[0] == ""
print("nothing to go by: as before OK")

# 9. Off switches, and her VRChat ears stay as they were
luna = new_luna()
for _ in range(5):
    hear(luna, said(6), groq="Can you show me that dance again?")
luna.groq.limited = True
os.environ["VRCHAT_BACKUP_CHECK"] = "false"
assert hear(luna, next_door(), google="merry christmas")[0] == "merry christmas"
os.environ.pop("VRCHAT_BACKUP_CHECK")
os.environ["VRCHAT_SPEECH_CHECK"] = "false"
assert hear(luna, next_door(), google="merry christmas")[0] == "merry christmas"
os.environ.pop("VRCHAT_SPEECH_CHECK")
assert hear(luna, next_door(), google="merry christmas", source="world")[0] == "merry christmas"
assert hear(luna, next_door(), google="merry christmas")[0] == ""
print("off switches and world ears OK")

# 10. Many ignored clips do not fill the console: the first is shown, the rest are counted
said_lines: list[str] = []
now = [1000.0]
check = speech_check.MicCheck(out=said_lines.append, clock=lambda: now[0])
for _ in range(5):
    check.usual.note(-22.0)
far = speech_check.measure_audio(next_door())
for i in range(8):
    now[0] = 1000.0 + 2.0 * i
    check.start(next_door())
    assert check.skip_backup(far)
assert len(said_lines) == 1 and "not sent" in said_lines[0], said_lines
now[0] = 1000.0 + speech_check.SKIP_SAY_S + 1.0
check.start(next_door())
assert check.skip_backup(far)
assert len(said_lines) == 2 and "7 more" in said_lines[1], said_lines
print("ignored clips are counted, not listed OK")

# 11. The notes say which recogniser it was and why a clip was left out
with tempfile.TemporaryDirectory() as tmp:
    os.environ["VRCHAT_EARS_LOG"] = "true"
    luna = new_luna()
    luna._speech_check = speech_check.MicCheck(log_path=Path(tmp) / "ears.jsonl", out=lambda _line: None)
    for _ in range(5):
        hear(luna, said(6), groq="Can you show me that dance again?")
    luna.groq.limited = True
    hear(luna, next_door(), google="merry christmas")
    hear(luna, said(2), google="come here")
    hear(luna, said(2), google="count", evidence={"own_voice": 1.0})
    rows = [json.loads(line) for line in (Path(tmp) / "ears.jsonl").read_text(encoding="utf-8").splitlines()][5:]
    assert [(r["verdict"], r["model"]) for r in rows] == [("skipped", "backup"), ("heard", "google"),
                                                         ("dropped", "google")], rows
    assert "quieter" in rows[0]["why"] and "talking herself" in rows[2]["why"]
    os.environ["VRCHAT_EARS_LOG"] = "false"
print("notes OK")

print("\nALL BACKUP EARS TESTS PASSED")
