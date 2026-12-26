"""
A noisy room: music playing and VRChat's microphone open, as in the live sessions of 26 Dec
(15:15 and 15:22, tests/live_ears_fixture.py holds every clip's figures). What went wrong there:
  - speech-to-text wrote "Kai." / "Music." for noise and she answered it, then answered Kai's real
    line right after: two replies in a row;
  - every noise went to Groq's speech-to-text until it was rate limited, and the backup recogniser
    handed her "who is", "can you", "what" as whole lines;
  - the talk gate's safety valve switched the gate off for the session 10 s after it came on.

Made-up sound, stand-ins for both recognisers, her notes as figures: no microphone, no API call.
"""
import contextlib
import io
import os
import sys
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
for _key in ("VRCHAT_SPEECH_CHECK", "VRCHAT_BACKUP_CHECK", "VRCHAT_EARS_DEBUG", "LUNA_STT_CONTEXT", "LUNA_STT_MODEL",
             "VRCHAT_BARE_NAMES", "VRCHAT_STT_BUDGET", "VRCHAT_STT_PER_MIN", "VRCHAT_TALK_METER",
             "VRCHAT_TALK_METER_REST_S", "VRCHAT_BACKUP_MARK_CUT", "VRCHAT_HOST_NAME"):
    os.environ.pop(_key, None)
os.environ["VRCHAT_EARS_LOG"] = "false"          # nothing is written to data/logs by this suite
os.environ["GROQ_API_KEY"] = os.environ.get("GROQ_API_KEY") or "test-key"   # the client below is a stand-in

import speech_recognition as sr  # noqa: E402

import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from live_ears_fixture import SESSION_1515, SESSION_1522  # noqa: E402
from platforms.vrchat import talk_gate  # noqa: E402

RATE = 44100
rng = np.random.default_rng(11)
T, VERDICT, MODEL, SOUND_S, LEVEL_DB, ROOM_DB, NO_SPEECH, LOGPROB, OWN, GATE, METER_S, METER_PEAK, TEXT = range(13)
MADE_UP = ("Kai.", "Kai?", "Music.", "Thank you.", ".", "Luna, Kai.")   # what speech-to-text wrote for noise
BOTH = SESSION_1515 + SESSION_1522
PER_MINUTE = 10            # what Groq allowed per Whisper model in those sessions (see stt_budget.py)


def amp(db: float) -> float:
    return 10.0 ** (db / 20.0)


def sound(seconds: float, level: float = -26.0, room: float = -39.0) -> sr.AudioData:
    """A clip as the microphone listener hands it over: `seconds` of voiced sound in Kai's room."""
    t = np.arange(int(RATE * seconds)) / RATE
    wave = sum(np.sin(2 * np.pi * 140.0 * k * t) / k for k in range(1, 12))
    wave = wave / np.sqrt(np.mean(wave ** 2)) * amp(level)
    whole = np.concatenate([np.zeros(int(RATE * 0.3)), wave, np.zeros(int(RATE * 0.3))])
    whole = whole + rng.standard_normal(len(whole)) * amp(room)
    return sr.AudioData((np.clip(whole, -1.0, 1.0) * 32767).astype(np.int16).tobytes(), RATE, 2)


class FakeGroq:
    """Stands in for Groq speech-to-text, with its real habit: more than `per_minute` and it refuses."""

    def __init__(self):
        self.calls, self.refused, self.text, self.figures = [], 0, "", (0.02, -0.3)
        self.day_limited: set[str] = set()
        self.per_minute = PER_MINUTE

    def create(self, **kw):
        self.calls.append(kw["model"])
        if kw["model"] in self.day_limited:
            raise RuntimeError(
                "Error code: 429 - {'error': {'message': 'Rate limit reached for model `" + kw["model"] + "` in "
                "organization `org_01secretsecret` service tier `on_demand` on requests per day (RPD): Limit 100, "
                "Used 100, Requested 1. Please try again in 14m24s. Need more?', 'code': 'rate_limit_exceeded'}}")
        if len(self.calls) - self.refused > self.per_minute:
            self.refused += 1
            raise RuntimeError(
                "Error code: 429 - {'error': {'message': 'Rate limit reached for model `" + kw["model"] + "` in "
                "organization `org_01secretsecret` service tier `on_demand` on requests per minute (RPM): Limit 10, "
                "Used 10, Requested 1. Please try again in 5.5s.', 'code': 'rate_limit_exceeded'}}")
        seg = {"no_speech_prob": self.figures[0], "avg_logprob": self.figures[1], "compression_ratio": 1.0}
        return types.SimpleNamespace(text=self.text, segments=[seg])


class FakeGoogle:
    def __init__(self):
        self.calls, self.text = 0, ""

    def recognize_google(self, audio):
        self.calls += 1
        return self.text


def new_luna(players=()):
    luna = object.__new__(vl.LunaInVRChat)
    luna.groq, luna.google = FakeGroq(), FakeGoogle()
    luna._groq_stt = types.SimpleNamespace(audio=types.SimpleNamespace(transcriptions=luna.groq))
    luna.world = types.SimpleNamespace(other_players=lambda: list(players))
    luna.ai = types.SimpleNamespace(variety=types.SimpleNamespace(lines=[]))
    return luna


def hear(luna, audio, groq: str = "", google: str = "", figures=(0.02, -0.3), **evidence) -> tuple[str, str]:
    """What she takes Kai to have said, and what the console showed meanwhile."""
    luna.groq.text, luna.groq.figures, luna.google.text = groq, figures, google
    shown = io.StringIO()
    with contextlib.redirect_stdout(shown):
        text = luna._transcribe_audio(luna.google, audio, evidence=dict(evidence))
    return text, shown.getvalue()


VOUCHED = dict(gate="meter", meter_ok=True, meter_s=0.3, meter_peak=0.27)   # his avatar's meter showed him talking
ME = vl.HOST_NAME

# 1. A transcript that is only a name from the hint, or a label for a noise, is not a line.
#    Every such clip that she took for Kai speaking in those two sessions, with its own figures:
os.environ["VRCHAT_STT_PER_MIN"] = "0"           # (this part is about the words: no request budget)
ghosts = [r for r in BOTH if r[VERDICT] == "heard" and r[TEXT] in ("Kai.", "Kai?", "Music.")]
assert len(ghosts) == 11, len(ghosts)            # 7 + 3 times his own name, and "Music." once
luna = new_luna(players=["Mika"])
luna.groq.per_minute = 10 ** 6
for r in ghosts:
    text, _ = hear(luna, sound(max(r[SOUND_S], 0.22), r[LEVEL_DB], r[ROOM_DB]), groq=r[TEXT].replace("Kai", ME),
                   figures=(r[NO_SPEECH], r[LOGPROB]), own_voice=r[OWN], gate=r[GATE], meter_s=r[METER_S],
                   meter_peak=r[METER_PEAK])
    assert text == "", f"{r[TEXT]!r} written for {r[SOUND_S]} s of noise was taken for Kai speaking"
assert hear(luna, sound(0.9), groq=f"{ME}.", **VOUCHED)[0] == "", "his own name alone is never a line of his"
assert hear(luna, sound(0.9), groq=f"Luna, {ME}.")[0] == "", "the hint read back, as before"
assert hear(luna, sound(0.5), groq="Mika.")[0] == "", "a guest's name alone, with nothing to say it was him"
assert hear(luna, sound(0.5), groq="Mika!", **VOUCHED)[0] == "Mika!", "... but he may call a friend: his meter showed it"
assert hear(luna, sound(0.5), groq="Music.", **VOUCHED)[0] == "Music.", "and may answer with one word"
assert hear(luna, sound(0.5), groq="[Music]", **VOUCHED)[0] == "", "a label in brackets is never speech"
luna._groq_stt_cooldown_until = 1e12             # the backup recogniser writes names the same way
assert hear(luna, sound(0.5), google=ME.lower())[0] == ""
luna._groq_stt_cooldown_until = 0.0
# She must not go deaf: short real replies, and her own name as a call
for said in ("Yes.", "No.", "Stop.", "Come here.", "Hello?", "What?", "Luna.", "Luna?", f"{ME} is here.",
             f"Hey {ME}.", "Luna, stop."):
    assert hear(luna, sound(0.3), groq=said)[0] == said, f"{said!r} was not heard"
assert hear(luna, sound(0.22), groq="Luna.")[0] == "", "her name written for a blip is the hint, not a call"
os.environ["VRCHAT_BARE_NAMES"] = "false"
assert hear(luna, sound(0.5), groq=f"{ME}.")[0] == f"{ME}.", "off switch: as before"
os.environ.pop("VRCHAT_BARE_NAMES")
print("bare names and noise labels OK")

# 2. A noisy minute must not run into Groq's limit: the weak clips are kept off it, his lines get through
os.environ.pop("VRCHAT_STT_PER_MIN")
luna = new_luna()
for i in range(12):                              # twelve noises in one go, none of them vouched for
    hear(luna, sound(0.5, -30.5), groq="Thank you.", gate="unproven", meter_s=0.0, meter_peak=0.004)
for said in ("What are you saying?", "You like my avatar?"):
    assert hear(luna, sound(0.8), groq=said, **VOUCHED)[0] == said, f"{said!r} did not reach her"
assert luna.groq.refused == 0, f"she ran into Groq's limit {luna.groq.refused} times in one noisy minute"
assert len(luna.groq.calls) == 9, luna.groq.calls            # 7 noises, then his 2 lines: 1 under the limit
assert not getattr(luna, "_backup_spell").active, "no spell on the backup recogniser"
luna = new_luna()                                # blips nothing vouches for: four a minute, the rest go nowhere
for i in range(8):
    hear(luna, sound(0.12, -31.0), groq="Thank you.", gate="unproven", meter_s=0.0, meter_peak=0.007)
assert len(luna.groq.calls) == 4 and luna.google.calls == 0, (luna.groq.calls, luna.google.calls)
assert hear(luna, sound(0.12), groq="No.", **VOUCHED)[0] == "No.", "a clipped word his meter showed is sent"
assert hear(luna, sound(0.12), groq="No.", gate="talk key")[0] == "No.", "and so is one said with the talk key held"
os.environ["VRCHAT_STT_BUDGET"] = "false"
luna = new_luna()
for i in range(12):
    hear(luna, sound(0.12, -31.0), groq="Thank you.")
assert len(luna.groq.calls) == 12 and luna.groq.refused == 2, "off switch: every clip is sent until Groq refuses"
os.environ.pop("VRCHAT_STT_BUDGET")
print("request budget OK")

# 3. A model that is out for the day says so once and is left alone, instead of being asked for every clip
luna = new_luna()
luna.groq.day_limited = {"whisper-large-v3"}
text, shown = hear(luna, sound(0.8), groq="Can you wave?", **VOUCHED)
assert text == "Can you wave?" and luna.groq.calls == ["whisper-large-v3", "whisper-large-v3-turbo"]
assert shown.count("requests per day") == 1 and "100" in shown and "14 min" in shown, shown
assert "org_" not in shown, "the account's id stays out of the console"
text, shown = hear(luna, sound(0.8), groq="Can you wave?", **VOUCHED)
assert luna.groq.calls[2:] == ["whisper-large-v3-turbo"], f"asked the day-limited model again: {luna.groq.calls}"
assert "requests per day" not in shown, "said once"
print("limit named and respected OK")

# 4. On the backup recogniser a line that stops on a word needing more is marked as cut off
luna = new_luna()
luna._groq_stt_cooldown_until = 1e12
for said, marked in (("who is", "who is..."), ("can you", "can you..."), ("the one in", "the one in..."),
                     ("i'm in", "i'm in..."), ("who's your", "who's your..."), ("what's", "what's..."),
                     ("now you can", "now you can..."), ("are you saying i'm", "are you saying i'm..."),
                     ("can you say hello", "can you say hello"), ("say hello", "say hello"), ("hi", "hi"),
                     ("i'll restart", "i'll restart"), ("can you say something", "can you say something"),
                     ("who are you", "who are you"), ("yes", "yes"), ("stop", "stop")):
    assert hear(luna, sound(0.7), google=said, **VOUCHED)[0] == marked, f"{said!r} on the backup recogniser"
os.environ["VRCHAT_BACKUP_MARK_CUT"] = "false"
assert hear(luna, sound(0.7), google="who is", **VOUCHED)[0] == "who is"
os.environ.pop("VRCHAT_BACKUP_MARK_CUT")
luna._groq_stt_cooldown_until = 0.0
assert hear(luna, sound(0.7), groq="Who is", **VOUCHED)[0] == "Who is", "Whisper's lines are left as they are"
print("cut lines on the backup OK")


# 5. The talk gate, on what his avatar's meter really showed for each clip of the two sessions
def replay(rows, level=0.12):          # his talking level then: a quarter of his loudest, 0.08 to 0.17
    """Each clip's own meter figures, fed to the gate as readings: how it would have decided."""
    said: list[str] = []
    gate = talk_gate.TalkGate(out=said.append)
    out = []
    for r in rows:
        if r[METER_S] is None:
            continue                               # decided by the talk key: the meter was not asked
        end = 1000.0 + r[T]
        start = end - 1.0
        if r[METER_S]:                             # held his talking level for that long
            steps = int(r[METER_S] / 0.1) + 2      # a reading every 0.1 s or sooner, as VRChat sends them
            readings = [(start + 0.2 + r[METER_S] * i / steps, r[METER_PEAK]) for i in range(steps)]
            readings.append((start + 0.2 + r[METER_S], 0.004))
        elif r[METER_PEAK] is not None:            # never two readings in a row at it
            readings = [(start + 0.2, r[METER_PEAK]), (start + 0.25, 0.004)]
        else:                                      # no reading at all during the clip
            readings = []
        for ts, value in readings:
            gate.voice(value, ts)
        heard = gate.decide(start, end, end + 0.45, level)
        if heard.how == "probe":                   # sent to speech-to-text for a second opinion
            gate.probed("" if r[TEXT] in MADE_UP else r[TEXT], end + 0.9)
        out.append((r, heard))
    return gate, out, said


for name, rows in (("15:15", SESSION_1515), ("15:22", SESSION_1522)):
    gate, out, said = replay(rows)
    assert gate.proven
    assert not any("sound alone" in line for line in said), f"{name}: music switched the meter rule off: {said}"
    after = out[next(i for i, (_r, h) in enumerate(out) if h.how == "meter"):]
    his = [(r, h) for r, h in after if r[METER_S]]
    noise = [(r, h) for r, h in after if not r[METER_S] and (r[METER_PEAK] or 0.0) < 0.05]
    assert all(h.how == "meter" for _r, h in his), [(r, h) for r, h in his if h.how != "meter"]
    assert not any(h.ok for _r, h in noise), f"{name}: room sound got through the gate"
    probes = [r for r, h in after if h.how == "probe"]
    print(f"  {name}: {len(after)} clips after the gate came on: {len(his)} his, {len(noise)} turned away, "
          f"{len(probes)} sent for a second opinion")
    assert len(noise) > 40 and len(probes) <= 3
# what the old rule made of the same clips: on for 2 and 3 clips, then off for the rest of the session
assert [sum(r[GATE] == "distrusted" for r in rows) for rows in (SESSION_1515, SESSION_1522)] == [76, 138]

# The valve now: only lines speech-to-text understood count against the meter, and the rest is temporary
os.environ["VRCHAT_TALK_METER_REST_S"] = "120"
said = []
gate = talk_gate.TalkGate(out=said.append)
gate.mute(False, 0.0)
gate.proven = True


def clip_at(t: float, peak: float, held: float = 0.0):
    """A one second clip ending at t during which his meter read `peak` (for `held` seconds in a row)."""
    readings = [(t - 0.8, peak), (t - 0.8 + held / 2, peak), (t - 0.8 + held, 0.004)] if held else \
        [(t - 0.8, peak), (t - 0.75, 0.004)]
    for ts, value in readings:
        gate.voice(value, ts)
    return gate.decide(t - 1.0, t, t + 0.45, 0.15)


assert clip_at(100.0, 0.004).how == "not shown", "music: the meter did not move"
assert clip_at(103.0, 0.03).how == "not shown"
assert not said, "and nothing is said about it"
first = clip_at(106.0, 0.09)
assert first.ok and first.how == "probe", "the meter moved without reaching his level: speech-to-text is asked"
gate.probed("", 106.5)                                                     # nothing in it
gate.probed("Okay.", 107.0)                                                # one word proves nothing
assert clip_at(109.0, 0.09).how == "probe"
gate.probed("can you hear me now", 109.5)
assert clip_at(112.0, 0.004).how == "not shown", "one understood line: the meter is still believed"
assert clip_at(115.0, 0.09).how == "probe"
gate.probed("i said can you hear me", 115.5)
assert len(said) == 1 and "2 min" in said[0] and "voice meter" in said[0], said
assert clip_at(118.0, 0.004).how == "distrusted" and clip_at(230.0, 0.004).ok, "by sound alone meanwhile"
assert clip_at(240.0, 0.004).how == "not shown", "after two minutes the meter is what counts again"
assert clip_at(243.0, 0.3, held=0.2).how == "meter"
assert len(said) == 1
# misses have to come close together, with nothing the meter showed in between
assert clip_at(300.0, 0.09).how == "probe"
gate.probed("is this thing on", 300.5)
assert clip_at(303.0, 0.3, held=0.2).how == "meter"
assert clip_at(306.0, 0.09).how == "probe"
gate.probed("hello hello", 306.5)
assert clip_at(309.0, 0.004).how == "not shown", "his meter showed him in between: it works"
assert clip_at(400.0, 0.09).how == "probe"
gate.probed("one more time", 400.5)
assert clip_at(403.0, 0.004).how == "not shown", "two misses over a minute apart are not a meter that is off"
os.environ.pop("VRCHAT_TALK_METER_REST_S")
print("talk gate in a noisy room OK")

# 6. The budget by itself, on the real timing of the two sessions (pure logic, its own clock)
from platforms.vrchat import hearing, stt_budget  # noqa: E402

for name, rows in (("15:15", SESSION_1515), ("15:22", SESSION_1522)):
    budget = stt_budget.Budget(out=lambda _line: None)
    sent, his, his_sent = [], 0, 0
    for r in rows:
        if r[VERDICT] in ("gated", "skipped") and r[MODEL] != "backup":
            continue
        vouched = bool(r[METER_S])
        clip = types.SimpleNamespace(sound_s=r[SOUND_S])
        evidence = dict(gate="meter" if vouched else "unproven", meter_ok=vouched)
        ok = budget.take(stt_budget.grade("mic", clip, evidence), r[T])
        his, his_sent = his + vouched, his_sent + (vouched and ok)
        if ok:
            sent.append(r[T])
    worst = max(sum(1 for t in sent if at - 60.0 < t <= at) for at in sent)
    print(f"  {name}: with no gate at all, {len(sent)} of {len(rows)} clips sent, at most {worst} in any minute; "
          f"{his_sent} of his {his} lines among them")
    assert worst <= stt_budget.DEFAULT_PER_MIN < PER_MINUTE and his_sent == his
budget = stt_budget.Budget(out=lambda _line: None)
assert budget.per_min == 9 and [stt_budget.grade("world", None, None), stt_budget.grade("mic", None, {})] == ["fair"] * 2
assert stt_budget.grade("mic", types.SimpleNamespace(sound_s=0.3), {"gate": "unproven"}) == "weak"
assert stt_budget.grade("mic", types.SimpleNamespace(sound_s=0.3), {"gate": "probe"}) == "weak"
assert stt_budget.grade("mic", types.SimpleNamespace(sound_s=0.3), {"gate": "talk key"}) == "sure"
assert [budget.take("weak", 0.0) for _ in range(6)] == [True] * 4 + [False] * 2, "noise gets under half of it"
assert [budget.take("fair", 1.0) for _ in range(4)] == [True] * 3 + [False], "her VRChat ears leave two for him"
assert [budget.take("sure", 2.0) for _ in range(3)] == [True] * 2 + [False]
assert budget.take("sure", 61.5) and budget.take("weak", 61.5), "a minute later there is room again"
budget.learn(6)
assert budget.per_min == 5, "Groq said its limit is lower than assumed: stay one under that"
os.environ["VRCHAT_STT_PER_MIN"] = "0"
assert all(stt_budget.Budget().take("weak", 0.0) for _ in range(50)), "0 = no budget"
os.environ["VRCHAT_STT_PER_MIN"] = "4"
assert stt_budget.Budget().per_min == 4
os.environ.pop("VRCHAT_STT_PER_MIN")
assert hearing.read_limit("... on requests per minute (RPM): Limit 10, Used 10, Requested 1. Please try again "
                          "in 5.5s. Need") == ("requests per minute", 10, 5.5)
assert hearing.read_limit("on audio seconds per hour (ASPH): Limit 7200, Used 7199, Requested 3. Please try again "
                          "in 1h2m3s.")[1:] == (7200, 3723.0)
assert hearing.read_limit("Please try again in 540ms.")[2] == 0.54
assert hearing.read_limit("Error code: 429 - rate_limit_exceeded") == ("", None, None)
print("budget arithmetic OK")

print("\nALL NOISY ROOM TESTS PASSED")
