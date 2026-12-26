"""
"Only hear me when I talk in VRChat", with the VRChat microphone on Toggle (open all the time):
a clip counts as Kai talking only when his avatar's voice meter showed speech during it.
Push to talk stays as it was, short real replies still get through, and no meter means the old rule.

Made-up sound and made-up OSC packets on a made-up clock: no microphone, no socket, no VRChat.
The packets are only ever READ (they are what Kai's VRChat already sends to 127.0.0.1:9001).
"""
import os
import sys
import tempfile
import threading
import time as real_time
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _key in ("VRCHAT_TALK_METER", "VRCHAT_SPEECH_CHECK", "VRCHAT_EARS_DEBUG", "VRCHAT_KAI_VOICE_MIN",
             "VRCHAT_MIC_PAUSE_S"):
    os.environ.pop(_key, None)
os.environ["VRCHAT_EARS_LOG"] = "false"          # nothing is written to data/logs by this suite

import pythonosc.osc_server  # noqa: E402
import speech_recognition as sr  # noqa: E402
from pythonosc.osc_message_builder import OscMessageBuilder  # noqa: E402

import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat import ear_gate  # noqa: E402

RATE = 44100
rng = np.random.default_rng(11)
VOICE, MUTE = "/avatar/parameters/Voice", "/avatar/parameters/MuteSelf"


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


def words(syllables: int, level: float = -22.0, each: float = 0.42) -> np.ndarray:
    parts: list[np.ndarray] = []
    for i in range(syllables):
        parts += [voice(each, level, 130.0 + 12 * (i % 3)), quiet(0.07)]
    return np.concatenate(parts[:-1])


def typing(keys: int = 6) -> np.ndarray:
    return np.concatenate([part for _ in range(keys) for part in (tick(), quiet(0.14))])


# -- what Kai's VRChat sends while a sound is made: (seconds after the sound starts, address, value) --------

def meter_talking(seconds: float, peak: float = 0.5, lag: float = 0.1, every: float = 0.1) -> list:
    """His avatar's voice meter while he really speaks: up within a tenth of a second, down after."""
    out, t = [], lag
    while t <= seconds + lag:
        out.append((t, VOICE, peak * float(rng.uniform(0.7, 1.0))))
        t += every
    return out + [(t, VOICE, 0.06), (t + every, VOICE, 0.01)]


def meter_room(seconds: float, top: float = 0.035) -> list:
    """The same meter when his open microphone only hears the room: small readings, never his level
    (0.03 at most with music playing, in her notes of 26 Dec)."""
    return [(0.05 + 0.1 * i, VOICE, float(rng.uniform(0.021, top))) for i in range(int(seconds / 0.1) + 1)]


class Tape(BaseException):
    """The made-up microphone ran out (ends the listener loop, which catches every ordinary error)."""


class Clock:
    """Stands in for the time module inside vrchat_luna: one clock for the microphone and the packets."""
    now = 1_000_000.0

    def time(self) -> float:
        return self.now

    def __getattr__(self, name):
        return getattr(real_time, name)


clock = Clock()
vl.time = clock


class FakeServer:
    """Instead of the UDP server on 127.0.0.1:9001: keeps the handlers, opens no socket."""
    made: list = []
    ready = threading.Event()

    def __init__(self, address, dispatcher):
        FakeServer.made.append((address, dispatcher))
        FakeServer.ready.set()

    def serve_forever(self):
        return


pythonosc.osc_server.BlockingOSCUDPServer = FakeServer


def packet(address: str, value) -> bytes:
    builder = OscMessageBuilder(address=address)
    builder.add_arg(value)
    return builder.build().dgram


class FakeMic(sr.AudioSource):
    """A microphone that plays a tape; as the tape runs, Kai's VRChat "sends" its packets on time."""
    tape: np.ndarray = np.zeros(0)
    events: list = []
    dispatcher = None

    def __init__(self, device_index=None):
        self.CHUNK, self.SAMPLE_RATE, self.SAMPLE_WIDTH = 1024, RATE, 2
        self.pcm = (np.clip(FakeMic.tape, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
        self.pos, self.t0, self.todo = 0, clock.now, sorted(FakeMic.events, key=lambda e: e[0])
        self.stream = types.SimpleNamespace(read=self.read)

    @staticmethod
    def list_microphone_names():
        return []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, frames: int) -> bytes:
        if self.pos >= len(self.pcm):
            raise Tape()
        data = self.pcm[self.pos:self.pos + frames * 2]
        self.pos += frames * 2
        until = self.t0 + self.pos / 2 / RATE
        while self.todo and self.t0 + self.todo[0][0] <= until:
            at, address, value = self.todo.pop(0)
            clock.now = self.t0 + at
            FakeMic.dispatcher.call_handlers_for_packet(packet(address, value), ("127.0.0.1", 9000))
        clock.now = until
        return data


sr.Microphone = FakeMic
LEAD_S = 4.8      # room tone before the sound (the listener spends the first 0.8 s measuring the room)


def new_luna():
    luna = object.__new__(vl.LunaInVRChat)
    luna.vrc_talk_only, luna.vrc_is_unmuted, luna.last_vrc_talk_ts = True, False, 0.0
    luna._kai_voice_level, luna._kai_voice_log = ear_gate.VoiceLevel(), ear_gate.ActivityLog()
    luna._self_voice_log, luna.speaking, luna._last_speak_end_ts = ear_gate.ActivityLog(), False, 0.0
    luna.taken = []                                  # clips that got as far as speech-to-text
    luna._transcribe_audio = lambda rec, audio, *a, **kw: luna.taken.append(audio) or ""
    # Her handlers for Kai's VRChat, taken from the real monitor (no socket, no key watcher in a test)
    FakeServer.ready.clear()
    real_sys, vl.sys = vl.sys, types.SimpleNamespace(platform="test")
    try:
        luna._start_vrc_talk_and_hotkey_monitor()
        assert FakeServer.ready.wait(5.0)
    finally:
        vl.sys = real_sys
    address, luna.dispatcher = FakeServer.made[-1]
    assert address == ("127.0.0.1", 9001), "she listens where Kai's VRChat already sends; nothing else"
    return luna


def play(luna, sound: np.ndarray, meter: list = (), before: list = (), room: float = -60.0) -> int:
    """Kai's room makes `sound` while his VRChat sends `meter`; how many clips did she take for him talking?"""
    def noise(seconds: float) -> np.ndarray:
        return rng.standard_normal(int(RATE * seconds)) * amp(room)

    FakeMic.tape = np.concatenate([noise(LEAD_S), sound + noise(len(sound) / RATE), noise(2.0)])
    FakeMic.events = list(before) + [(LEAD_S + at, address, value) for at, address, value in meter]
    FakeMic.dispatcher = luna.dispatcher
    luna.taken.clear()
    try:
        luna._start_stt_listener("", "Kai", "mic")
    except Tape:
        pass
    clock.now += 5.0
    return len(luna.taken)


# 1. Kai's VRChat microphone is on Toggle and open. He says a sentence: she takes it.
luna = new_luna()
assert play(luna, words(6), meter_talking(2.9), before=[(0.5, MUTE, False)]) == 1, "a sentence with the meter up"
assert luna.vrc_is_unmuted
print("open microphone, Kai speaks: heard OK")

# 2. The bug: he types and says nothing. His avatar's meter only shows the room, yet the old rule
#    ("his VRChat microphone is open") let every sound through as him talking.
assert play(luna, typing(), meter_room(1.0)) == 0, "typing with a flat voice meter was taken for Kai talking"
assert play(luna, np.concatenate([voice(0.4, -46.0), quiet(0.1), voice(0.5, -46.0)]), meter_room(1.2, top=0.045)) == 0, \
    "a voice next door"
assert play(luna, np.concatenate([tick(-20.0), quiet(0.35), tick(-20.0)]), meter_room(0.6)) == 0, "two clicks"
assert play(luna, np.concatenate([tick(-20.0), quiet(0.35), tick(-20.0)]),
            [(0.05, VOICE, 0.5), (0.15, VOICE, 0.04), (0.4, VOICE, 0.45), (0.5, VOICE, 0.03)]) == 1, \
    "two blips on the meter are not proof of speech, but worth asking speech-to-text about (a 'probe')"
print("open microphone, room noise: not taken for Kai OK")

# 3. She is not deaf: short real replies with the meter traces they really leave
for name, syllables in (("yes", 1), ("no", 1), ("stop", 1), ("come here", 2), ("Luna", 2)):
    for peak, lag, every in ((0.5, 0.1, 0.1), (0.3, 0.2, 0.1), (0.6, 0.05, 0.05), (0.35, 0.15, 0.2)):
        seconds = len(words(syllables)) / RATE
        assert play(luna, words(syllables), meter_talking(seconds, peak, lag, every)) == 1, (name, peak, lag, every)
assert play(luna, words(1, level=-40.0), meter_talking(0.42, peak=0.3)) == 1, "said softly, meter still shows it"
assert play(luna, words(5), meter_talking(2.4, lag=0.3)) == 1, "a meter that trails the microphone"
print("open microphone, short real replies: heard OK")

# ... and push to talk, end to end: muted until the key goes down, muted again when it comes up
ptt = new_luna()
assert play(ptt, words(2), before=[(0.5, MUTE, True)]) == 0, "muted, no key: closed, as before"
assert play(ptt, words(2), [(-0.2, MUTE, False), (1.1, MUTE, True)]) == 1, "key held while speaking: heard"
assert play(ptt, words(1), [(-0.1, MUTE, False), (0.5, MUTE, True)]) == 1, "a quick 'yes' on the key"
assert play(ptt, words(4), meter_talking(1.9) + [(-0.3, MUTE, False), (2.1, MUTE, True)]) == 1
assert play(ptt, typing(), [(-0.2, MUTE, False), (1.2, MUTE, True)]) == 1, "key held: whatever she hears is his to send"
assert play(ptt, words(2)) == 0, "key up again: closed"
print("push to talk, end to end: as before OK")

# ... and what his VRChat really sends when her brain is restarted while it stays open (26 Dec notes:
# the avatar meter arrives, the state of his microphone never does, because that is only sent on a change)
silent = new_luna()
assert play(silent, words(5), meter_talking(2.4)) == 1, "his avatar talks: heard, microphone state unknown or not"
assert not silent.vrc_is_unmuted
assert play(silent, typing(), meter_room(1.0)) == 0, "typing: the meter only showed the room"
assert play(silent, words(1), meter_talking(0.42, peak=0.35, lag=0.15)) == 1, "a quick 'yes'"
print("microphone state never reported: the meter decides OK")

# From here on the rule itself
from platforms.vrchat import speech_check, talk_gate  # noqa: E402

LEVEL = ear_gate.VoiceLevel().threshold()            # what counts as "talking" on his meter (0.15 to start)


def gate_with(samples=(), unmuted=True, proven=True, out=None):
    said: list[str] = []
    gate = talk_gate.TalkGate(out=said.append if out is None else out)
    gate.mute(not unmuted, 0.0)
    for ts, value in samples:
        gate.voice(value, ts)
    gate.proven = proven
    if proven:
        gate.learn(-22.0)                            # the clip that proved the meter was this loud
    gate.said = said
    return gate


def trace(start: float, seconds: float, value: float = 0.5, every: float = 0.1) -> list:
    n = int(seconds / every)
    return [(start + every * i, value) for i in range(n + 1)] + [(start + every * (n + 1), 0.02)]


# 4. The meter: speech is a level held, not one reading
meter = talk_gate.Meter()
for ts, value in [(10.0, 0.5), (10.1, 0.02)]:
    meter.add(ts, value)
assert meter.shown(9.0, 11.0, LEVEL) == 0.0, "one blip"
meter = talk_gate.Meter()
for ts, value in [(10.0, 0.5), (10.1, 0.4), (10.2, 0.02)]:
    meter.add(ts, value)
assert abs(meter.shown(9.0, 11.0, LEVEL) - 0.2) < 1e-6, "held from the first reading until it dropped"
assert meter.shown(9.0, 11.0, 0.45) == 0.0 and meter.peak(9.0, 11.0) == 0.5
assert meter.shown(10.15, 11.0, LEVEL) == 0.0 and meter.shown(20.0, 21.0, LEVEL) == 0.0
meter = talk_gate.Meter()
for ts, value in [(10.0, 0.5), (10.1, 0.5), (13.0, 0.5)]:
    meter.add(ts, value)
assert abs(meter.shown(9.0, 14.0, LEVEL) - (0.1 + talk_gate.HOLD_S)) < 1e-6, "a reading is not believed for ever"
assert meter.peak(20.0, 21.0) is None
print("meter: held level, not a blip OK")

# 5. Push to talk is exactly as it was: the talk key, or his microphone just switched, opens her ears
#    whatever the meter shows; a muted microphone with no key closes them.
gate = gate_with(trace(90.0, 1.0), unmuted=False)
gate.mute(False, 100.0)                              # key down: VRChat unmutes
gate.mute(True, 101.5)                               # key up
heard = gate.decide(100.0, 101.5, 101.95, LEVEL)     # no meter reading at all during the clip
assert heard.ok and heard.how == "talk key", heard
assert not gate.decide(104.0, 105.0, 105.45, LEVEL).ok, "muted, key long released: closed (as before)"
assert gate.decide(104.0, 105.0, 105.45, LEVEL).how == "muted"
gate = talk_gate.TalkGate(out=lambda _line: None)   # his VRChat reports nothing: the V key is all there is
gate.key(200.0)
assert gate.decide(199.0, 200.0, 200.45, LEVEL).how == "talk key" and not gate.decide(202.5, 203.0, 203.45, LEVEL).ok
gate = gate_with([(199.0 + 0.1 * i, 0.05) for i in range(20)], unmuted=True)
gate.key(200.0)                                      # open microphone, a "v" typed in some other window
assert not gate.decide(199.0, 200.0, 200.45, LEVEL).ok, "a typed v switched nothing in VRChat: the meter decides"
gate = talk_gate.TalkGate(out=lambda _line: None)   # the same, his microphone's state never reported
for i in range(40):
    gate.voice(0.05, 197.0 + 0.1 * i)
gate.proven = True
gate.key(200.0)
assert gate.decide(199.0, 200.0, 200.45, LEVEL).how == "not shown", "his VRChat reports a meter: a typed v is no talk key"
gate = gate_with(trace(90.0, 1.0), unmuted=False)
gate.mute(False, 300.0)                              # holding the key through a 6 s sentence, still holding
assert gate.decide(300.2, 306.0, 306.45, LEVEL).ok, "long sentence, key still down"
for seed in range(200):                              # never more open than the old rule, and equal to it with no meter
    r = np.random.default_rng(seed)
    gate = talk_gate.TalkGate(out=lambda _line: None)
    unmuted, last = False, 0.0
    for ts in sorted(float(x) for x in r.uniform(0.0, 50.0, int(r.integers(0, 6)))):
        if r.random() < 0.5:
            gate.key(ts)
            last = max(last, ts)
        else:
            muted = bool(r.random() < 0.5)
            gate.mute(muted, ts)
            unmuted = not muted
            last = max(last, ts) if unmuted else last
    now = float(r.uniform(50.0, 56.0))
    old = unmuted or now - last <= 2.5
    assert gate.decide(now - 1.5, now - 0.45, now, LEVEL).ok == old, seed
print("push to talk unchanged OK")

# 6. No meter, no change: his VRChat not reporting (OSC off, not in VRChat) or the meter never
#    having shown his voice this session means the old rule, not silence
gate = gate_with(unmuted=True)
heard = gate.decide(500.0, 501.0, 501.45, LEVEL)
assert heard.ok and heard.how == "no meter", heard
gate = gate_with(trace(100.0, 1.0), unmuted=True)
heard = gate.decide(500.0, 501.0, 501.45, LEVEL)
assert heard.ok and heard.how == "no meter", "last reading long ago: his VRChat has gone quiet"
gate = gate_with([(99.0 + 0.1 * i, 0.05) for i in range(30)], unmuted=True, proven=False)
heard = gate.decide(100.0, 101.0, 101.45, LEVEL)
assert heard.ok and heard.how == "unproven", "a meter that never reached his talking level proves nothing"
assert not gate.proven
gate = gate_with(trace(100.3, 0.6), unmuted=True, proven=False)
assert gate.decide(100.0, 101.0, 101.45, LEVEL).how == "meter" and gate.proven, "now it has"
assert any("voice meter" in line for line in gate.said), "says once that the meter is now what opens her ears"
print("no meter, old rule OK")

# 7. The hole in the old rule: mute state never received, and any reading above 0.02 re-opened her ears
gate = talk_gate.TalkGate(out=lambda _line: None)
for ts, value in [(99.0 + 0.1 * i, 0.05) for i in range(30)]:
    gate.voice(value, ts)
gate.proven = True
heard = gate.decide(100.0, 101.0, 101.45, LEVEL)
assert not heard.ok and heard.how == "not shown" and "voice meter" in heard.why, heard
os.environ["VRCHAT_TALK_METER"] = "false"
assert gate.decide(100.0, 101.0, 101.45, LEVEL).how == "old rule" and gate.decide(100.0, 101.0, 101.45, LEVEL).ok
os.environ.pop("VRCHAT_TALK_METER")
print("room readings no longer open her ears; off switch OK")

# 8. Safety valve: how loud a clip is says nothing (music is as loud as he is). Only lines that
#    speech-to-text understood in clips the meter half showed count against the meter, and then
#    only for a while (tests/test_vrchat_noisy_room.py has the rest, on real sessions)
loud = speech_check.Clip(seconds=2.0, sound_s=1.2, level_db=-22.0, room_db=-60.0)
gate = gate_with([(99.0 + 0.1 * i, 0.03) for i in range(200)], unmuted=True)
for start in (100.0, 102.0, 104.0, 106.0):
    assert not gate.decide(start, start + 1.0, start + 1.45, LEVEL, loud).ok, "loud, and the meter flat: not him"
assert not gate.said and gate.rest_until == 0.0, "however many in a row"
gate = gate_with([(99.0 + 0.1 * i, 0.09 if i % 7 == 0 else 0.03) for i in range(200)], unmuted=True)
first = gate.decide(100.0, 101.0, 101.45, LEVEL, loud)
assert first.ok and first.how == "probe", "the meter moved, short of his level: speech-to-text is asked"
gate.probed("can you hear me", 101.9)
second = gate.decide(102.0, 103.0, 103.45, LEVEL, loud)
gate.probed("luna can you hear me", 103.9)
assert second.how == "probe" and gate.rest_until > 103.9
assert sum("voice meter" in line and "sound alone" in line for line in gate.said) == 1, gate.said
assert gate.decide(104.0, 105.0, 105.45, LEVEL).how == "distrusted"
assert gate.decide(104.0, 105.0, gate.rest_until + 1.0, LEVEL).how != "distrusted", "and the meter counts again later"

# ... and through her listener: what speech-to-text made of such a clip reaches the gate
luna = new_luna()
luna._transcribe_audio = lambda rec, audio, *a, **kw: luna.taken.append(audio) or "can you hear me now"
assert play(luna, words(6), meter_talking(2.9), before=[(0.5, MUTE, False)]) == 1
half = [(0.1 * i, VOICE, 0.09 if i % 3 == 0 else 0.02) for i in range(1, 12)]
assert play(luna, words(2), half) == 1 and luna._gate().rest_until == 0.0, "one line the meter missed"
assert play(luna, words(2), half) == 1 and luna._gate().rest_until > 0.0, "two: by sound alone for a while"
print("safety valve OK")

# 9. A clip the rule turned away is in the notes for the next live session, with the meter's figures
with tempfile.TemporaryDirectory() as tmp:
    import json

    os.environ["VRCHAT_EARS_LOG"] = "true"
    lines: list[str] = []
    luna = new_luna()
    luna._speech_check = speech_check.MicCheck(log_path=Path(tmp) / "ears.jsonl", out=lines.append)
    assert play(luna, words(6), meter_talking(2.9), before=[(0.5, MUTE, False)]) == 1
    assert play(luna, typing(), meter_room(1.0)) == 0
    rows = [json.loads(line) for line in (Path(tmp) / "ears.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["verdict"] == "gated" and rows[0]["gate"] == "not shown", rows
    assert rows[0]["meter_s"] == 0.0 and 0.0 < rows[0]["meter_peak"] <= 0.07 and rows[0]["sound_s"] > 0
    assert not any(line.startswith("[mic]") for line in lines), "room noise is turned away without a console line"
    os.environ["VRCHAT_EARS_LOG"] = "false"
print("notes OK")

print("\nALL TALK GATE TESTS PASSED")
