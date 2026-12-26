"""A reply nobody has heard yet is dropped when the person she is answering carries on talking.
The real conductor, reply path and brain, with a stand-in model stream, voice and VRChat:
no API call, no audio device, no OSC."""
import asyncio
import contextlib
import io
import os
import sys
import tempfile
import time
import types
from collections import deque
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _key in ("VRCHAT_DROP_STALE_REPLY", "VRCHAT_WAIT_TURN", "VRCHAT_ONE_REPLY"):
    os.environ.pop(_key, None)

import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from luna.brain import AIHandler  # noqa: E402
from luna.variety import VarietyTracker  # noqa: E402
from platforms.vrchat import ear_gate  # noqa: E402

vl.LATENCY_LOG_PATH = Path(tempfile.gettempdir()) / "luna_latency_test.jsonl"
MODEL = "test-model"


class Stream:
    """A model reply arriving word by word, like Groq's stream."""

    def __init__(self, words, gap):
        self.words, self.gap, self.closed, self.sent = words, gap, False, 0

    def __iter__(self):
        for word in self.words:
            time.sleep(self.gap)
            if self.closed:
                return
            self.sent += 1
            yield types.SimpleNamespace(choices=[types.SimpleNamespace(
                delta=types.SimpleNamespace(content=word + " "), finish_reason=None)])

    def close(self):
        self.closed = True


class Model:
    def __init__(self, gap=0.02):
        self.gap, self.asked, self.streams = gap, [], []

    def create(self, stream=True, **kw):
        self.asked.append(kw["messages"][-1]["content"])
        reply = f"Reply number {len(self.asked)} to you, with a few more words in it."
        self.streams.append(Stream(reply.split(), self.gap))
        return self.streams[-1]


def new_brain(model):
    ai = object.__new__(AIHandler)
    ai.provider, ai.model, ai.primary_model, ai._primary_retry_at = "groq", MODEL, MODEL, 0.0
    ai.client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=model))
    ai.memory, ai.variety, ai.session_mood = deque(maxlen=8), VarietyTracker(), "calm"
    ai.last_action = ai.last_emotion = None
    ai._build_system_prompt = lambda mood, query="": "SYS"
    ai.long_term_memory = types.SimpleNamespace(maybe_remember=lambda who, text: None)
    return ai


class Player:
    def __init__(self, cb, log):
        self.cb, self.log = cb, log

    def put(self, samples, meta=None):
        self.log.append(meta[0])
        self.cb(samples, meta)

    def close(self):
        pass

    stop_now = close
    wait = close


class Voice:
    def __init__(self, synth_s):
        self.synth_s, self.played, self.synths = synth_s, [], 0

    def open_player(self, cb):
        return Player(cb, self.played)

    async def synth_sentence(self, text, emotion=None, lead_s=0.0, tail_s=0.12):
        self.synths += 1
        await asyncio.sleep(self.synth_s)
        return np.zeros((480, 2), dtype=np.float32)


def new_luna(model, synth_s=0.2):
    luna = object.__new__(vl.LunaInVRChat)
    luna.ai, luna.voice, luna.chatbox = new_brain(model), Voice(synth_s), []
    tracker = types.SimpleNamespace(
        set_speaking=lambda s, voiced=False: None, set_speech_envelope=lambda *a: None, set_emotion=lambda e: None,
        set_thinking=lambda t: None, end_hold_pose=lambda: None, think_side=1.0, speaking=False)

    async def perform(action):
        return None

    luna.osc = types.SimpleNamespace(
        vr_tracker=tracker, typing=lambda on: None, apply_emotion_face=lambda e: None, settle_look=lambda: None,
        send_chatbox=luna.chatbox.append, perform=perform, set_eyes=lambda **k: None)
    luna.world = types.SimpleNamespace(wrong_account=lambda: False, record_action=lambda a: None,
                                       other_players=lambda: [], set_behavior=lambda *a: None)
    luna.events, luna.loop = asyncio.PriorityQueue(), asyncio.get_running_loop()
    luna.args, luna.quiet = types.SimpleNamespace(wake_word=False), vl.quiet_mode.QuietMode()
    luna.use_ptt = luna.thinking = luna.speaking = luna.busy = False
    luna.vision, luna._recent_self, luna._last_speak_end_ts, luna._last_question_ts = None, [], 0.0, 0.0
    luna._kai_voice_log, luna._world_voice_log, luna._kai_voice_seen = ear_gate.ActivityLog(), ear_gate.ActivityLog(), True
    return luna


def say(luna, text, user="Kai", src="mic", ago=0.6):
    now = time.time()
    luna._on_heard(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user=user, text=text, heard=True, ttl=vl.CHAT_TTL_S,
                                timing={"src": src, "spoke_end": now - ago, "heard": now - ago + 0.45, "stt": now}))


async def talk(luna, seconds):
    """Kai's avatar voice meter shows him talking for this long."""
    end = time.time() + seconds
    while time.time() < end:
        luna._kai_voice_log.mark(time.time())
        await asyncio.sleep(0.04)


async def until(cond, limit=12.0):
    end = time.time() + limit
    while not cond() and time.time() < end:
        await asyncio.sleep(0.02)
    assert cond(), "timed out"


async def carries_on(flag: str | None):
    """Kai says half a sentence, she starts on a reply, he carries on. What does she do?"""
    if flag is None:
        os.environ.pop("VRCHAT_DROP_STALE_REPLY", None)
    else:
        os.environ["VRCHAT_DROP_STALE_REPLY"] = flag
    model = Model(gap=0.12)                           # the model takes about 1.2 s to write its reply
    luna = new_luna(model)
    conductor = asyncio.create_task(luna.conductor_loop())
    console = io.StringIO()
    with contextlib.redirect_stdout(console):
        say(luna, "I was thinking we could")
        await until(lambda: len(model.asked) == 1)
        await talk(luna, 1.2)                         # ... he carries on while the model is still writing
        say(luna, "go to the horror map instead", ago=0.1)
        await until(lambda: len(model.asked) == 2)
        await talk(luna, 1.6)                         # and he is still not quiet during her second go
        await until(lambda: not luna.busy and luna.events.empty() and luna.voice.played)
        await asyncio.sleep(0.2)
    conductor.cancel()
    os.environ.pop("VRCHAT_DROP_STALE_REPLY", None)
    return luna, model, console.getvalue()


async def main():
    # 1. The same speaker resumes during the model call: one reply, to both halves
    luna, model, console = await carries_on(None)
    assert len(model.asked) == 2 and "we could go to the horror map instead" in model.asked[1], \
        f"she answered the two halves separately: {model.asked}"
    assert luna.voice.played == ["Reply number 2 to you, with a few more words in it."], luna.voice.played
    assert console.count("[turn] dropped a reply nobody had heard yet: Kai kept talking") == 1, console
    print("resumed during the model call: one reply to both halves OK")

    # ... the dropped reply: stream closed early, nothing voiced or shown, nothing remembered, no failover
    assert model.streams[0].closed and model.streams[0].sent < len(model.streams[0].words), "the stream was read to the end"
    assert luna.voice.synths == 1 and all("number 1" not in line for line in luna.chatbox), (luna.voice.synths, luna.chatbox)
    history = [m["content"] for m in luna.ai.memory]
    assert len(history) == 2 and "we could go to the horror map instead" in history[0] and "number 2" in history[1], history
    assert all("number 1" not in line for line in luna.ai.variety.lines) and not any("number 1" in n for _t, _w, n in luna._recent_self)
    assert luna.ai.model == MODEL and "AI generation error" not in console and "Failover" not in console, console
    print("dropped reply: stream closed, not voiced, not remembered, no failover OK")

    # ... and only once: he was still talking during her second go, and she answered all the same
    assert console.count("dropped a reply") == 1 and len(luna.voice.played) == 1
    from platforms.vrchat import reply_guard  # noqa: E402
    again = vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user="Kai", text="x", timing={"src": "mic", "restarted": True})
    assert luna._new_reply_guard(again, time.time()) is None, "a second restart is refused"
    first = vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user="Kai", text="x", timing={"src": "mic"})
    assert luna._new_reply_guard(first, time.time()) is not None
    print("at most one restart per turn OK")

    # 2. Dropped in the wait for her voice (the model had already finished): the same, and nothing remembered
    model = Model()
    luna = new_luna(model, synth_s=0.6)
    t0 = time.time()
    luna._turn_guard = guard = reply_guard.ReplyGuard("Mika", t0, said_more=lambda: time.time() - t0 > 0.3,
                                                       out=lambda _line: None)
    spoken = await luna._generate_and_speak("what do you think", "Mika", timing={})
    assert guard.dropped and spoken == "" and not luna.voice.played and not luna.chatbox, (spoken, luna.voice.played)
    assert not luna.ai.memory and not luna._recent_self and luna._last_speak_end_ts == 0.0 and not luna.speaking
    print("dropped while her voice was being made OK")

    # 3. He resumes after her first sound: nothing is dropped, the whole reply is said and remembered
    model = Model()
    luna = new_luna(model)
    luna._turn_guard = guard = reply_guard.ReplyGuard("Kai", time.time(), talk_s=lambda a, b: 5.0 if luna.voice.played else 0.0,
                                                       out=lambda _line: None)
    spoken = await luna._generate_and_speak("tell me a story", "Kai", timing={})
    assert not guard.dropped and "Reply number 1" in spoken and luna.voice.played and len(luna.ai.memory) == 2
    assert not guard.drop_now(), "once heard, it is hers to finish"
    print("resumed after her first sound: nothing dropped OK")

    # 4. The rule itself, with a made-up clock
    now = [100.0]
    said: list[str] = []
    voice = ear_gate.ActivityLog()
    guard = reply_guard.ReplyGuard("Zed", 100.0, talk_s=lambda a, b: voice.coverage(a, b) * (b - a),
                                   now=lambda: now[0], out=said.append)
    voice.mark(100.4)                                 # one blip on the voice signal
    now[0] = 101.5
    assert not guard.drop_now(last_chance=False) and not guard.ticket.decided, "a blip is not talking"
    for i in range(8):
        voice.mark(100.6 + 0.1 * i)                   # 0.9 s of voice
    assert guard.drop_now(last_chance=False) and guard.ticket.dropped and not guard.ticket.settle()
    assert said == ["[turn] dropped a reply nobody had heard yet: Zed kept talking"], said
    quiet = reply_guard.ReplyGuard("Zed", 100.0, talk_s=lambda a, b: 0.0, now=lambda: 101.0, out=said.append)
    assert not quiet.drop_now() and quiet.ticket.settle(), "nobody talking: kept, and that is final"
    # whose voice counts, and which lines
    luna = new_luna(Model())
    mic = vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user="Kai", text="x", timing={"src": "mic"})
    world = vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user="Mika", text="x", timing={"src": "world"})
    t0 = time.time()
    for i in range(12):
        luna._world_voice_log.mark(t0 + 0.1 * i)
    assert not luna._new_reply_guard(mic, t0).talk_s(t0, t0 + 1.2), "her VRChat's sound says nothing about Kai's microphone"
    assert luna._new_reply_guard(world, t0).talk_s(t0, t0 + 1.2) >= reply_guard.RESUMED_S, "one on one: that sound is theirs"
    luna._room_size = lambda now=None: "circle"
    assert luna._new_reply_guard(world, t0).talk_s is None, "in a group that sound is not one person's"
    picked = time.time() - 1.0                        # (Windows' clock ticks every 15 ms: not the same instant)
    say(luna, "okay stop talking", user="Mika", src="world")
    assert not luna._new_reply_guard(world, picked).said_more(), "'stop talking' is handled as it always was"
    say(luna, "and another thing", user="Mika", src="world")
    assert luna._new_reply_guard(world, picked).said_more(), "a new line from the person she is answering"
    assert not luna._new_reply_guard(mic, picked).said_more(), "someone else's line is not Kai carrying on"
    print("the rule OK")

    # 5. Off switch: she finishes the reply she started and answers the rest after it, as before
    luna, model, console = await carries_on("false")
    assert len(model.asked) == 2 and "horror" not in model.asked[0] and "we could" not in model.asked[1], model.asked
    assert len(luna.voice.played) == 2 and "dropped a reply" not in console and len(luna.ai.memory) == 4
    print("off switch: as before OK")


asyncio.run(main())
print("\nALL REPLY GUARD TESTS PASSED")
