"""Her lingering mood (platforms/vrchat/mood.py): how the last minute or two of her own sentences went,
as one of four moods or none. It only tilts choices her body makes anyway (which idle, which fidget,
which emote: tests/test_vrchat_avatar_anims.py and test_vrchat_emotes.py). Fake clock; no VRChat, no audio."""
import asyncio
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from luna.brain import VALID_EMOTIONS  # noqa: E402
from platforms.vrchat import mood as md  # noqa: E402
import platforms.vrchat.vrchat_luna as vl  # noqa: E402

# importing luna may load the owner's .env: this suite checks the defaults
for key in ("VRCHAT_MOOD", "VRCHAT_MOOD_FADE_S"):
    os.environ.pop(key, None)


class Clock:
    t = 1000.0
    def __call__(self): return self.t


def fresh(*emotions, gap=4.0):
    clock, said = Clock(), []
    m = md.Mood(clock=clock, say=said.append)
    for e in emotions:
        clock.t += gap
        m.feel(e)
    return m, clock, said


# 1. calm to begin with; one sentence alone is not a mood, two in the same direction are
m, clock, said = fresh()
assert m.now() is None and m.levels() == {"happy": 0.0, "smug": 0.0, "shy": 0.0, "grumpy": 0.0}
for emotion, mood in (("happy", "happy"), ("excited", "happy"), ("smug", "smug"), ("teasing", "smug"),
                      ("soft", "shy"), ("annoyed", "grumpy")):
    m, clock, said = fresh(emotion)
    assert m.now() is None and m.levels()[mood] > 0, emotion
    m, clock, said = fresh(emotion, emotion)
    assert m.now() == mood, emotion
    assert all(v == 0 for k, v in m.levels().items() if k != mood), emotion
m, clock, said = fresh("happy", "excited")
assert m.now() == "happy", "two different happy emotions are one direction"
assert set(md.FEEDS) <= VALID_EMOTIONS
for emotion in ("neutral", "curious", "surprised", "sad", "no such emotion", "", None):
    m, clock, said = fresh(*[emotion] * 5)
    assert m.now() is None and not any(m.levels().values()), emotion
m, clock, said = fresh("HAPPY", "Happy")
assert m.now() == "happy"
print("emotions to moods OK")

# 2. it fades smoothly: half in VRCHAT_MOOD_FADE_S, calm again within a few minutes
m, clock, said = fresh("smug", "smug", "smug", gap=0.0)
top = m.levels()["smug"]
clock.t += 90.0
assert abs(m.levels()["smug"] - top / 2) < 1e-9, "default half-life: 90 s"
clock.t += 45.0
assert abs(m.levels()["smug"] - top * 0.5 ** 1.5) < 1e-9
m, clock, said = fresh(*["smug"] * 50, gap=1.0)
assert m.now() == "smug"
clock.t += 60.0
assert m.now() == "smug", "still there a minute later"
clock.t += 120.0
assert m.now() is None, "however long she went on, it is gone three minutes after"
os.environ["VRCHAT_MOOD_FADE_S"] = "10"
m, clock, said = fresh("smug", "smug", gap=0.0)
clock.t += 10.0
assert abs(m.levels()["smug"] - 1.0) < 1e-9
for bad in ("", "soon", "nan", "-5", "0"):
    os.environ["VRCHAT_MOOD_FADE_S"] = bad
    m, clock, said = fresh("smug", "smug")
    clock.t += 1.0
    assert m.now() == "smug", bad
os.environ.pop("VRCHAT_MOOD_FADE_S")
print("fading OK")

# 3. opposites pull each other down, sadness lowers happy, and one sentence never flips a mood
m, clock, said = fresh("annoyed", "annoyed")
m.feel("happy")
assert m.now() == "grumpy", "one happy line does not end her sulk"
m.feel("happy")
assert m.now() == "happy", "two do"
m, clock, said = fresh("happy", "happy", "happy")
before = m.levels()["happy"]
m.feel("annoyed")
assert m.levels()["happy"] < before and m.now() == "happy"
before = m.levels()["happy"]
m.feel("sad")
assert m.levels()["happy"] < before
m.feel("sad")
m.feel("sad")
assert m.levels()["happy"] == 0.0 and m.now() is None, "never below nothing"
names = {"happy": "happy", "smug": "smug", "shy": "soft", "grumpy": "annoyed"}
for old, e_old in names.items():
    for new, e_new in names.items():
        if old == new:
            continue
        for n in (2, 3, 30):
            m, clock, said = fresh(*[e_old] * n)
            assert m.now() == old
            clock.t += 4.0
            m.feel(e_new)
            assert m.now() == old, ("one sentence", old, new, n)
            for _ in range(2):
                clock.t += 4.0
                m.feel(e_new)
            assert m.now() == new, ("three sentences", old, new, n, m.levels())
m, clock, said = fresh(*["happy", "smug"] * 20)
assert len(said) == 1, ("alternating lines: she does not change her mind at every sentence", said)
print("opposites OK")

# 4. weight, and events that are not sentences
m, clock, said = fresh()
m.feel("happy", weight=0.5)
assert m.levels()["happy"] == 0.5
m.nudge("shy", 2.0)
assert m.now() == "shy"
m.nudge("shy", -5.0)
assert m.levels()["shy"] == 0.0 and m.now() is None
m.nudge("furious", 3.0)
assert set(m.levels()) == {"happy", "smug", "shy", "grumpy"}, "four moods only"
levels = m.levels()
levels["happy"] = 99
assert m.levels()["happy"] < 99, "a copy"
print("nudges OK")

# 5. one console line per change of mood, none per sentence
m, clock, said = fresh(*["smug"] * 6)
assert len(said) == 1 and "smug" in said[0] and said[0].startswith("[mood]"), said
clock.t += 600.0
assert m.now() is None and m.now() is None and len(said) == 2, said
m, clock, said = fresh("smug", "smug")
clock.t += 600.0
m.feel("happy")                             # nobody asked in between: the fade is still noticed first
assert m.now() is None and len(said) == 2
print("console OK")

# 6. the switch: off, she has no lingering mood at all
os.environ["VRCHAT_MOOD"] = "false"
m, clock, said = fresh(*["happy"] * 5)
m.nudge("shy", 3.0)
assert m.now() is None and not any(m.levels().values()) and said == []
os.environ.pop("VRCHAT_MOOD")
print("switch OK")


# 7. wired in: each sentence feeds it when she really starts saying it, not a reply nobody heard
class Tracker:
    think_side = 1.0
    def __getattr__(self, name): return lambda *a, **k: None


class Player:
    def __init__(self, cb): self.cb = cb
    def put(self, seg, meta): self.cb(seg, meta)
    def close(self): pass
    def wait(self): pass
    def stop_now(self): pass


class Voice:
    def open_player(self, cb): return Player(cb)
    async def synth_sentence(self, text, emotion=None, lead_s=0.0): return [0.0] * 10


async def _nothing(*_a, **_k):
    return None


def speak(voice, guard=None, **attrs):
    luna = object.__new__(vl.LunaInVRChat)
    luna.ai = types.SimpleNamespace(last_action=None)
    luna.voice = voice
    luna.osc = types.SimpleNamespace(
        client=types.SimpleNamespace(send_message=lambda a, v: None), vr_tracker=Tracker(), typing=lambda on: None,
        set_eyes=lambda **k: None, send_chatbox=lambda t: None, apply_emotion_face=lambda e: None,
        settle_look=lambda: None, perform=_nothing, say=_nothing)
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": "roam"}, record_action=lambda a: None)
    luna.use_ptt, luna._recent_self, luna.speaking, luna.thinking = False, [], False, False
    for k, v in attrs.items():
        setattr(luna, k, v)

    async def sentences():
        for item in (("I win.", "smug"), ("Again.", "teasing"), ("Okay.", "neutral")):
            yield item
    asyncio.run(luna._speak_stream(sentences(), guard=guard))


for voice in (Voice(), None):               # with her voice, and text only
    m, clock, said = fresh()
    speak(voice, mood=m)
    assert m.now() == "smug" and m.levels()["smug"] == 2.0, (voice, m.levels())
    m, clock, said = fresh()
    speak(voice, guard=types.SimpleNamespace(drop_now=lambda: True), mood=m)
    assert not any(m.levels().values()), "a dropped reply was never said"
    speak(voice)                            # a bare Luna without a mood still speaks
src = (Path(__file__).resolve().parents[1] / "platforms" / "vrchat" / "vrchat_luna.py").read_text(encoding="utf-8")
assert "self.mood = mood.Mood(say=print)" in src and "self.osc.anims.lingering = self.mood.now" in src
print("wired into her speech OK")

# 8. a headpat: a little shy, a little happy. One pat is not a mood; a pat and a soft line, or a few pats, are
from platforms.vrchat.touch import TouchReactor  # noqa: E402


def patted(times, kind="headpat"):
    m, clock, said = fresh()
    luna = types.SimpleNamespace(
        use_vr=False, mood=m, enqueue_prompt=lambda *a, **k: None,
        osc=types.SimpleNamespace(apply_emotion_face=lambda *a, **k: None),
        world=types.SimpleNamespace(wrong_account=lambda: False, snapshot=lambda: {"players": []}))
    r = TouchReactor(luna)
    r.set_sensors({"P": kind})
    for _ in range(times):
        r.on_start("P")
    return m


m = patted(1)
assert m.now() is None and m.levels()["shy"] > m.levels()["happy"] > 0
m.feel("soft")
assert m.now() == "shy"
assert patted(3).now() == "shy"
assert not any(patted(3, "slap").levels().values()), "only a headpat: a slap's own line decides"
print("headpat OK")
print("\nALL MOOD CHECKS PASSED")
