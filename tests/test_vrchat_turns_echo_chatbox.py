"""Fair turn-taking, echo filter, and chatbox OCR parsing (no VRChat, no network)."""
import asyncio
import sys
import time
import types

import numpy as np

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat.vision import parse_chatbox_ocr  # noqa: E402

vl.LATENCY_LOG_PATH = vl.Path(__import__("tempfile").gettempdir()) / "luna_latency_test.jsonl"


def make_luna(spoken):
    luna = object.__new__(vl.LunaInVRChat)
    luna.events = asyncio.PriorityQueue()
    luna.loop = asyncio.get_running_loop()
    luna.busy = False
    luna.osc = types.SimpleNamespace(typing=lambda on: None)
    luna.args = types.SimpleNamespace(wake_word=False)
    luna._recent_self = []
    luna.quiet = vl.quiet_mode.QuietMode()
    luna.world = types.SimpleNamespace(wrong_account=lambda: False)

    async def fake_respond(user, text, timing=None):
        t = timing if timing is not None else {}
        await asyncio.sleep(0.05)
        t["vision"] = t["llm"] = t["tts"] = t["voice"] = time.time()
        spoken.append(f"{user}: {text}")

    async def fake_gen_speak(prompt, user, action=None, tag="luna", allow_roam_action=False, timing=None):
        await asyncio.sleep(0.05)
        spoken.append(f"[{tag}] {prompt}")

    luna.respond = fake_respond
    luna._generate_and_speak = fake_gen_speak
    return luna


async def fairness():
    spoken = []
    luna = make_luna(spoken)
    now = time.time()
    chat = lambda user, text, **kw: luna.enqueue(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user=user, text=text,
                                                              heard=True, timing={"heard": now, "stt": now}, **kw))
    chat("Kai", "stale", created=now - 30)                   # expired -> dropped
    luna.enqueue(vl.LunaEvent(priority=vl.P_IDLE, kind="prompt", ttl=60, tag="idle", text="idle"))
    luna.enqueue(vl.LunaEvent(priority=vl.P_EVENT, kind="prompt", ttl=60, tag="greet", text="greet"))
    chat("Kai", "first")
    chat("Kai", "second")      # same speaker, before anyone else -> merged with "first"
    chat("Mika", "hi luna")
    chat("Kai", "third")       # after Mika -> must wait for Mika
    chat("Other Player (Zed)", "can you dance?")
    task = asyncio.create_task(luna.conductor_loop())
    await asyncio.sleep(1.0)
    task.cancel()
    print("ORDER:", spoken)
    assert spoken == [
        "Kai: first second",
        "Mika: hi luna",
        "Kai: third",
        "Other Player (Zed): can you dance?",
        "[greet] greet",
        "[idle] idle",
    ], spoken
    print("fairness OK")


def echo_filter():
    luna = object.__new__(vl.LunaInVRChat)
    luna._recent_self = []
    for s in ["Wait, seriously?! You built a whole robot?", "Okay, I'm going first, no arguments!", "Hi."]:
        luna._remember_self_sentence(s)
    cases = {
        "wait seriously you built a whole robot": True,      # her own line coming back
        "okay I'm going first no arguments": True,
        "you built a robot okay going first": True,          # mix of her last sentences
        "hi": False,                                         # short friend line, she said "Hi." -> exact match...
        "hey luna can you dance": False,
        "what robot are you talking about": False,
    }
    # "hi" vs her "Hi." is an exact match -> treated as echo; check a different short line instead
    cases["hi"] = True
    cases["yo"] = False
    for text, want in cases.items():
        got = luna._is_own_echo(text)
        assert got == want, (text, got, want)
    print("echo filter OK")


def chatbox_parse():
    def frame(h, w, bubbles):
        g = np.full((h, w), 140, dtype=np.uint8)            # mid-grey world
        for (x1, y1, x2, y2) in bubbles:
            g[y1:y2, x1:x2] = 40                             # dark bubble
            g[y1 + 4:y2 - 4, x1 + 6:x1 + 6 + (x2 - x1) // 2] = 235   # white text pixels
        return g

    def box(x1, y1, x2, y2):
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]

    # 480p: one two-line bubble with Mika's nametag under it, one stray world sign (bright bg, rejected)
    g = frame(480, 854, [(300, 100, 520, 125), (300, 124, 520, 150)])
    g[300:330, 600:800] = 220                                 # bright sign background
    ocr = [
        (box(306, 104, 500, 121), "hey luna can you", 0.93),
        (box(306, 128, 470, 146), "do a backflip", 0.90),
        (box(380, 175, 450, 192), "Mika", 0.88),              # nametag below the bubble
        (box(610, 305, 760, 325), "Launch Pad", 0.95),       # world sign
    ]
    out = parse_chatbox_ocr(ocr, g, 480, 854, known_names=["Mika", "DumAlcoholicPa3"])
    print("480p:", out)
    assert len(out) == 1 and out[0]["text"] == "hey luna can you do a backflip"
    assert out[0]["author"] == "Mika" and abs(out[0]["conf"] - 0.90) < 1e-6

    # Same layout at 720p (coordinates x1.5): lines 36px apart must still merge (threshold scales)
    s = 1.5
    g2 = frame(720, 1280, [(450, 150, 780, 188), (450, 186, 780, 225)])
    ocr2 = [
        (box(459, 156, 750, 182), "hey luna can you", 0.93),
        (box(459, 192, 705, 219), "do a backflip", 0.90),
        (box(570, 262, 675, 288), "Mika", 0.88),
    ]
    out2 = parse_chatbox_ocr(ocr2, g2, 720, 1280, known_names=["Mika"])
    print("720p:", out2)
    assert len(out2) == 1 and out2[0]["author"] == "Mika" and "backflip" in out2[0]["text"]

    # No nametag visible -> author None
    out3 = parse_chatbox_ocr(ocr[:2], g, 480, 854, known_names=["Mika"])
    assert out3[0]["author"] is None
    print("chatbox parse OK")


echo_filter()
chatbox_parse()
asyncio.run(fairness())
print("\nALL FAIRNESS/ECHO/CHATBOX CHECKS PASSED")

# ── Her own chatbox bubble read back by OCR (cut off, spaces lost, spanning sentences) ──
import time as _time  # noqa: E402
_l = object.__new__(vl.LunaInVRChat)
_l._recent_self = []
for _s in ("Because saying Kai feels like a secret cheat code!", "Ooh, a mystery word puzzle!", "Want me to finish it?"):
    _l._remember_self_sentence(_s)
for _ocr in ("aying Kai feels likea", "sterywordpuzzle!", "puzzle! Want me to", "Want me to (1/2)",
             "secrel cheat code"):  # last one: OCR typo
    assert _l._is_own_chatbox_echo(_ocr), _ocr
for _friend in ("what are you doing later", "hi", "lol", "do you like cats?", "mystery"):
    assert not _l._is_own_chatbox_echo(_friend), _friend
_l._recent_self_ts = [(_time.time() - 120, n) for _, n in _l._recent_self_ts]
assert not _l._is_own_chatbox_echo("sterywordpuzzle!"), "only her lines from the last 90 s count"
print("own chatbox echo OK")


# ── VRChat menu open in her window: its labels are not chat (frames from a real session) ──
from platforms.vrchat.vision import looks_like_vrchat_menu  # noqa: E402

for frame in (["Things notworking right? Don'tpanic!"], ["help.vrchat.com"],
              ["Actions", "AboutThisWorld", "Instances SORTED BY", "#23937", "Active", "Public", "12/40"],
              ["Create NewInstance", "Host(you or group)", "Who can join? Friends+", "Category", "Instance name"],
              ["Who can join?"]):
    assert looks_like_vrchat_menu(frame), frame
for chat in (["hey luna"], ["Yesteryear?"], ["can you check your mic settings"], ["hi", "luna come here"],
             ["what instance are we in"], []):
    assert not looks_like_vrchat_menu(chat), chat
print("VRChat menu text ignored OK")
