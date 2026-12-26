"""In a group, several people talk to her at once: she gives ONE reply, not three in a row.
The real conductor with a stand-in for the reply itself: no model call, no audio, no VRChat."""
import asyncio
import contextlib
import io
import os
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for _key in ("VRCHAT_ONE_REPLY", "VRCHAT_CROWD", "VRCHAT_CROWD_CONTEXT", "VRCHAT_CIRCLE", "VRCHAT_DROP_STALE_REPLY"):
    os.environ.pop(_key, None)

import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat import crowd  # noqa: E402

vl.LATENCY_LOG_PATH = Path(tempfile.gettempdir()) / "luna_latency_test.jsonl"
KAI = vl.HOST_NAME


def new_luna(size: str):
    luna = object.__new__(vl.LunaInVRChat)
    luna.events, luna.loop = asyncio.PriorityQueue(), asyncio.get_running_loop()
    luna.busy, luna._recent_self, luna._last_speak_end_ts = False, [], 0.0
    luna.osc = types.SimpleNamespace(typing=lambda on: None)
    luna.args, luna.quiet = types.SimpleNamespace(wake_word=False), vl.quiet_mode.QuietMode()
    luna.world = types.SimpleNamespace(wrong_account=lambda: False, other_players=lambda: ["Mika", "Zed", "Rin"])
    luna.crowd = crowd.Crowd()
    luna._room_size = lambda now=None: size
    luna.replies, luna.fixed = [], []                 # (who, line, the note the model would read)

    async def respond(user, text, timing=None):
        luna.replies.append((user, text, luna._crowd_context(user) or ""))
        await asyncio.sleep(0.05)

    async def speak_and_move(text, **kw):
        luna.fixed.append(text)

    luna.respond, luna._speak_and_move = respond, speak_and_move
    return luna


def say(luna, user, text, ago, hard=True):
    now = time.time()
    luna.enqueue(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user=user, text=text, heard=True, ttl=vl.CHAT_TTL_S,
                              timing={"heard": now - ago, "stt": now - ago, "hard": hard, "why": "named" if hard else "follow-up"}))


async def run(luna):
    console = io.StringIO()
    with contextlib.redirect_stdout(console):
        task = asyncio.create_task(luna.conductor_loop())
        end = time.time() + 5.0
        while (luna.busy or not luna.events.empty()) and time.time() < end:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.15)
        task.cancel()
    return console.getvalue()


def three_at_once(luna):
    say(luna, "Mika", "Luna what is your favourite game", ago=2.0)
    say(luna, "Zed", "Luna can you dance for us", ago=1.2)
    say(luna, "Rin", "Luna do you like this world", ago=0.3)


async def main():
    # 1. Three people speak to her within two seconds: one reply, to the latest; the others ride along
    luna = new_luna("circle")
    three_at_once(luna)
    console = await run(luna)
    assert len(luna.replies) == 1, f"a reply for every waiting line, each later than the last: {[r[:2] for r in luna.replies]}"
    who, line, note = luna.replies[0]
    assert who == "Rin" and "this world" in line, (who, line)
    assert "favourite game" in note and "dance for us" in note and "Mika" in note and "Zed" in note, note
    assert "Also said to you" in note and len(note) < crowd.CONTEXT_CHARS + 320, note
    assert "[queue] one reply for 3 waiting lines: answering Rin" in console, console
    print("three at once in a group: one reply, the others in the note OK")

    # ... Kai wins a tie (his line within a second of the latest)
    luna = new_luna("group")
    say(luna, "Mika", "Luna what is your favourite game", ago=2.0)
    say(luna, KAI, "Luna come over here", ago=0.9)
    say(luna, "Rin", "Luna do you like this world", ago=0.3)
    await run(luna)
    assert [r[0] for r in luna.replies] == [KAI] and "this world" in luna.replies[0][2], luna.replies
    print("Kai wins a tie OK")

    # ... lines that were only maybe for her: an old one is dropped, a fresh one rides along
    luna = new_luna("circle")
    say(luna, "Mika", "haha that was so funny", ago=4.0, hard=False)
    say(luna, "Zed", "and then it exploded", ago=1.0, hard=False)
    say(luna, "Rin", "Luna do you like this world", ago=0.3)
    console = await run(luna)
    assert [r[0] for r in luna.replies] == ["Rin"] and "exploded" in luna.replies[0][2] and "funny" not in luna.replies[0][2]
    assert "[queue] dropped stale chat from Mika" in console, console
    luna = new_luna("circle")
    say(luna, "Mika", "haha that was so funny", ago=4.0, hard=False)     # she was busy: the moment is gone
    console = await run(luna)
    assert not luna.replies and "dropped stale chat from Mika" in console
    luna = new_luna("circle")
    say(luna, "Mika", "Luna what is your favourite game", ago=6.0)        # said to her: answered however late
    await run(luna)
    assert [r[0] for r in luna.replies] == ["Mika"]
    print("maybe-lines: old dropped, fresh rides along OK")

    # ... "stop talking" from anyone is never folded into a note: it is handled right after
    luna = new_luna("circle")
    say(luna, "Mika", "Luna what is your favourite game", ago=1.5)
    say(luna, "Zed", "okay stop talking", ago=1.0)
    say(luna, "Rin", "Luna do you like this world", ago=0.3)
    await run(luna)
    assert [r[0] for r in luna.replies] == ["Rin"] and "stop talking" not in luna.replies[0][2], luna.replies
    assert len(luna.fixed) == 1 and luna.quiet.gate("chat", "hello there", time.time()) != "ok", "she went quiet"
    print("stop talking is not swallowed OK")

    # 2. One on one: every line answered, in the order it came, as before
    luna = new_luna("pair")
    say(luna, KAI, "first thing", ago=2.0)
    say(luna, "Mika", "hi luna", ago=1.2)
    say(luna, KAI, "third thing", ago=0.3)
    await run(luna)
    assert [r[:2] for r in luna.replies] == [(KAI, "first thing"), ("Mika", "hi luna"), (KAI, "third thing")], luna.replies
    print("one on one: unchanged order OK")

    # 3. Off switch: a group is answered line by line again, exactly as before
    os.environ["VRCHAT_ONE_REPLY"] = "false"
    luna = new_luna("circle")
    three_at_once(luna)
    say(luna, "Zed", "haha that was so funny", ago=4.0, hard=False)
    console = await run(luna)
    assert [r[0] for r in luna.replies] == ["Mika", "Zed", "Rin", "Zed"] and "one reply for" not in console, luna.replies
    os.environ.pop("VRCHAT_ONE_REPLY")
    print("off switch: as before OK")

    # 4. The choice itself
    from platforms.vrchat import one_reply
    L = one_reply.Line
    pick = lambda lines: one_reply.choose(lines, 100.0, "Kai")  # noqa: E731
    c = pick([L("Mika", True, 98.0), L("Zed", True, 98.8), L("Rin", True, 99.7)])
    assert (c.answer, c.also, c.stale) == (2, (0, 1), ()), c
    c = pick([L("Kai", True, 98.9), L("Rin", True, 99.7)])
    assert c.answer == 0 and c.also == (1,), "Kai within a second of the latest: his"
    c = pick([L("Kai", True, 97.0), L("Rin", True, 99.7)])
    assert c.answer == 1 and c.also == (0,), "Kai spoke long before: the latest wins"
    c = pick([L("Mika", False, 99.5), L("Zed", True, 98.0)])
    assert c.answer == 1 and c.also == (0,), "a line clearly for her beats a later maybe"
    c = pick([L("Mika", False, 96.0), L("Zed", False, 99.0)])
    assert (c.answer, c.also, c.stale) == (1, (), (0,)), c
    assert pick([L("Mika", False, 96.0)]).answer is None and pick([L("Mika", True, 80.0)]).answer == 0
    print("the choice OK")


asyncio.run(main())
print("\nALL ONE REPLY TESTS PASSED")
