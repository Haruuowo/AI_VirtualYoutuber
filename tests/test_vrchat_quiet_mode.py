"""Offline checks for "stop talking" (platforms/vrchat/quiet_mode.py). No VRChat, audio or API calls."""
import asyncio
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import quiet_mode as qm  # noqa: E402

for k in ("VRCHAT_QUIET_MODE", "VRCHAT_QUIET_MIN"):
    os.environ.pop(k, None)

# 1. What counts as being told to be quiet
for line in ["Stop talking.", "Luna, stop talking for a second", "okay be quiet", "Shut up, Luna!", "shush",
             "give us a minute", "You're not in this conversation", "you are not part of this", "Not you, Luna.",
             "I wasn't talking to you", "we're not talking to you", "nobody asked you", "stay out of this",
             "that's enough, Luna", "why don't you shut up"]:
    assert qm.is_hush(line), line
for line in ["Do you like this map?", "I can't stop talking about that movie", "he won't shut up about it",
             "it's so quiet in here", "you're not in the mood today", "are you talking to me",
             "what is enough for you", "Luna come here", ""]:
    assert not qm.is_hush(line), line
print("phrases OK")

# 2. One short line, then silence; her name or "you can talk again" brings her back
q = qm.QuietMode(rng=lambda: 0.0)
T = 1000.0
assert q.gate("chat", "what do you think of this map", T) == "ok" and not q.quiet(T)
assert q.gate("prompt", "", T) == "ok"
assert q.gate("chat", "Luna, stop talking", T) == "hush", "her name in the same line does not cancel it"
assert q.quiet(T + 1) and q.ack() in qm.ACKS
assert q.gate("chat", "seriously, shut up", T + 2) == "skip", "told twice: no second line"
assert q.gate("prompt", "", T + 5) == "skip", "nothing of her own while quiet"
assert q.gate("chat", "so anyway, where are we going", T + 10) == "skip", "not said to her"
assert q.quiet(T + 11)
assert q.gate("chat", "Luna, what do you think?", T + 20) == "ok" and not q.quiet(T + 21)
assert q.gate("prompt", "", T + 22) == "ok"

q.gate("chat", "be quiet", T + 30)
assert q.gate("chat", "okay you can talk again", T + 40) == "ok" and not q.quiet(T + 41)
print("hush and wake OK")

# 3. Nobody calls her back: she returns by herself (VRCHAT_QUIET_MIN, default 3 minutes)
q = qm.QuietMode()
assert q.gate("chat", "stop talking", T) == "hush"
assert q.gate("chat", "nice weather", T + 179) == "skip"
assert q.gate("chat", "nice weather", T + 181) == "ok"
os.environ["VRCHAT_QUIET_MIN"] = "1"
q = qm.QuietMode()
q.gate("chat", "stop talking", T)
assert q.quiet(T + 59) and not q.quiet(T + 61)
os.environ["VRCHAT_QUIET_MIN"] = "banana"
assert qm.quiet_seconds() == 180.0
os.environ.pop("VRCHAT_QUIET_MIN")
print("timeout OK")

# 4. Off switch: everything passes, as before
os.environ["VRCHAT_QUIET_MODE"] = "false"
q = qm.QuietMode()
assert q.gate("chat", "stop talking", T) == "ok" and not q.quiet(T + 1)
os.environ.pop("VRCHAT_QUIET_MODE")
print("off switch OK")

# 5. Wiring: the conductor says the one line itself (no LLM), then drops what follows
import platforms.vrchat.vrchat_luna as vl  # noqa: E402


async def conductor():
    answered, said = [], []
    luna = object.__new__(vl.LunaInVRChat)
    luna.events, luna.loop, luna.busy, luna.thinking = asyncio.PriorityQueue(), asyncio.get_running_loop(), False, False
    luna.osc = types.SimpleNamespace(typing=lambda on: None)
    luna.args = types.SimpleNamespace(wake_word=False)
    luna._recent_self = []
    luna.quiet = qm.QuietMode(rng=lambda: 0.0)
    luna.world = types.SimpleNamespace(wrong_account=lambda: False)

    async def respond(user, text, timing=None):
        answered.append(text)

    async def speak(text, **kw):
        said.append(text)

    async def gen(prompt, user, action=None, tag="luna", allow_roam_action=False, timing=None):
        answered.append(f"[{tag}]")
    luna.respond, luna._speak_and_move, luna._generate_and_speak = respond, speak, gen
    task = asyncio.create_task(luna.conductor_loop())

    async def say(text, user="Kai"):
        luna.enqueue(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user=user, text=text))
        await asyncio.sleep(0.15)

    await say("stop talking")
    assert said == [qm.ACKS[0]] and answered == [], (said, answered)
    await say("so where were we", user="Mika")
    luna.enqueue(vl.LunaEvent(priority=vl.P_IDLE, kind="prompt", ttl=60, tag="idle", text="idle thought"))
    await asyncio.sleep(0.15)
    assert said == [qm.ACKS[0]] and answered == [], (said, answered)
    await say("Luna, you can talk again")
    assert answered == ["Luna, you can talk again"], answered
    luna.enqueue(vl.LunaEvent(priority=vl.P_IDLE, kind="prompt", ttl=60, tag="idle", text="idle thought"))
    await asyncio.sleep(0.15)
    assert answered[-1] == "[idle]", answered
    task.cancel()
asyncio.run(conductor())
print("conductor OK")

print("\nALL QUIET MODE CHECKS PASSED")
