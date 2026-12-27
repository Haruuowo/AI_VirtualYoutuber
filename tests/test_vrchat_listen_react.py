"""Silent reactions while she listens (platforms/vrchat/listen_react.py): a laugh gets a giggle, a goodbye
a wave, and a line she is not going to answer may be put to the picker. Never her own voice, never over
something she is already doing. Fake model, fake clock. No VRChat, no OSC, no model call."""
import asyncio
import contextlib
import io
import os
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["VRCHAT_UNITY_CLIPS"] = "false"

import platforms.vrchat.vrchat_luna as vl  # noqa: E402  (loads the owner's .env: the keys are set AFTER this)
from platforms.vrchat import avatar_anims as aa, body_pick as bp, crowd, emotes, lean_stare, listen_react as lr  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, load_avatar_data  # noqa: E402
from platforms.vrchat.world_watcher import VRChatWorldState  # noqa: E402

for key in ("VRCHAT_BODY_PICK", "VRCHAT_BODY_PICK_GAP_S", "VRCHAT_BODY_PICK_TIMEOUT_S", "VRCHAT_LISTEN_REACT",
            "VRCHAT_LISTEN_REACT_GAP_S", "VRCHAT_EMOTES", "VRCHAT_EMOTES_GAP_S", "VRCHAT_LEAN_STARE", "VRCHAT_AVATAR_IDLE",
            "VRCHAT_SIDE_CHAT"):
    os.environ.pop(key, None)
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"

HELD = ("main_idle", "vroid_greeting", "luna_clap", "cheer", "giggle", "pout", "lean_stare", "idle_peace", "idle_tap", "idle_yes")
AMAP = aa.AnimMap.build(load_avatar_data(LUNA_AVATAR_ID), {"param": "Luna/Anim", "anims": [
    {"name": n, "number": i + 1, "seconds": 0.05, "loop": n == "main_idle", "mode": "emote"} for i, n in enumerate(HELD)]})


class Clock:
    t = 1000.0
    def __call__(self): return self.t


def make_luna(answer="none", delay=0.0, gate="yes", players=("Mika", "Zed"), amap=AMAP):
    luna = object.__new__(vl.LunaInVRChat)
    luna.gated = 0
    luna.played, luna.asked, luna.actions, luna.clock = [], [], [], Clock()
    luna.loop, luna.events, luna._bg_tasks = asyncio.get_running_loop(), asyncio.PriorityQueue(), set()
    anims = aa.AvatarAnims(lambda p, v: luna.played.append(amap.by_number[v].name) if v else None)
    anims.use(amap, True)

    async def perform(name):
        anims.start(name)
        await asyncio.sleep(0.05)
        anims.finish(name)
    luna.osc = types.SimpleNamespace(anims=anims, perform=perform, _walking=lambda: False, typing=lambda on: None,
                                     vr_tracker=types.SimpleNamespace(speaking=False, current_action="", action_until=0.0))
    luna.world = VRChatWorldState(self_name="LunaBotPastry")
    luna.world.players = set(players)
    luna.world.record_action = luna.actions.append
    luna.ai = types.SimpleNamespace(provider="groq", groq_out_at=0.0)
    luna.games, luna.crowd, luna._recent_self = types.SimpleNamespace(active=False), None, []
    luna.speaking = luna.busy = luna.thinking = luna.face_speaker_enabled = False
    luna._world_heard, luna._last_question_ts, luna._last_speak_end_ts, luna._others_spoke_ts = [], 0.0, 0.0, 0.0

    def ask(messages, timeout):
        if messages[0]["content"] == bp.GATE:
            luna.gated += 1
            return gate
        luna.asked.append(messages)
        time.sleep(delay)
        return answer
    emotes._default = emotes.Emotes(clock=luna.clock)
    lean_stare._default = lean_stare.LeanStare(clock=luna.clock)
    luna.body_pick = bp.BodyPick(ask, clock=luna.clock)
    luna.listen_react = lr.ListenReact(clock=luna.clock)
    luna.local_model = types.SimpleNamespace(state="ready", name="tiny", asking=0, stale=lambda now: False)
    return luna


async def hear(luna, text, who="Mika", answered=False, ago=0.0, wait=0.12):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        lr.heard(luna, who, text, answered, time.time() - ago)
        await asyncio.sleep(wait)
    return out.getvalue()


async def main():
    # 1. off by default: nothing at all
    assert lr.enabled() is False
    luna = make_luna("giggle")
    await hear(luna, "haha that was great")
    assert luna.played == [] and luna.asked == []

    # 2. rules only (the picker off): instant, no model
    os.environ["VRCHAT_LISTEN_REACT"] = "true"
    for text, want in (("haha that was great", "giggle"), ("okay lmao what", "giggle"), ("bye everyone", "vroid_greeting"),
                       ("see you later Zed", "vroid_greeting"), ("good night guys", "vroid_greeting"),
                       ("congrats on the win", "luna_clap"), ("happy birthday Zed", "luna_clap")):
        luna = make_luna("cheer")
        out = await hear(luna, text)
        assert luna.played == [want] and luna.asked == [], (text, luna.played)
        assert text not in out, "other people's words are not printed again"
    # what is said TO her: praise, a compliment, teasing
    for text, want in (("good job Luna", "idle_yes"), ("I am proud of you", "idle_yes"), ("gg well done", "idle_yes"),
                       ("you are so cute", "idle_tap"), ("that is adorable", "idle_tap"), ("you look pretty", "idle_tap"),
                       ("you are dumb", "pout"), ("bad bot", "pout"), ("hello shorty", "pout")):
        luna = make_luna()
        await hear(luna, text, answered=True)
        assert luna.played == [want], (text, luna.played)
    luna = make_luna()
    await hear(luna, "you are so cute Zed")
    assert luna.played == [], "said to someone else: not her compliment"
    await hear(luna, "Luna is so cute")
    assert luna.played == ["idle_tap"], "her name in it: hers"
    luna = make_luna(players=("Mika",))
    await hear(luna, "you are so cute")
    assert luna.played == ["idle_tap"], "nobody else here: hers"
    for text in ("I can see you", "that is pretty good", "what do you think of this map", "the lolly shop is open", "not cute at all"):
        luna = make_luna()
        await hear(luna, text, answered=True)
        assert luna.played == [], text
    print("instant rules OK")

    # 3. limits
    luna = make_luna()
    await hear(luna, "haha")
    assert luna.played == [], "under two words"
    await hear(luna, "haha that was great", ago=5.0)
    assert luna.played == [], "the moment is gone"
    await hear(luna, "haha that was great", who="LunaBotPastry")
    assert luna.played == [], "her own account heard through the world ears"
    luna._recent_self = [(time.time(), vl._word_set("haha that was great fun"), vl._norm_text("haha that was great fun"))]
    await hear(luna, "haha that was great fun")
    assert luna.played == [], "her own words coming back under another name"
    luna._recent_self = []
    await hear(luna, "haha that was great")
    assert luna.played == ["giggle"]
    luna.clock.t += 20
    await hear(luna, "bye everyone")
    assert luna.played == ["giggle"], "25 s between reactions"
    luna.clock.t += 6
    await hear(luna, "haha that was great")
    assert luna.played == ["giggle"], "never the same emote inside the emote gap"
    await hear(luna, "bye everyone")
    assert luna.played == ["giggle", "vroid_greeting"]

    def speaking(l): l.speaking = True
    def walking(l): l.osc._walking = lambda: True
    def game(l): l.games.active = True
    def emote(l): l.osc.anims.start("cheer")
    def fidget(l): l.osc.anims.play("idle_peace", by="(fidget)")
    def asked_pose(l): l.osc.vr_tracker.current_action, l.osc.vr_tracker.action_until = "headpat", time.monotonic() + 2
    def wrong(l): l.world.wrong_account = lambda: True
    for block in (speaking, walking, game, emote, fidget, asked_pose, wrong):
        luna = make_luna()
        block(luna)
        before = list(luna.played)
        await hear(luna, "haha that was great")
        assert luna.played == before, block.__name__
    os.environ["VRCHAT_AVATAR_ANIMS"] = "false"
    luna = make_luna()
    await hear(luna, "haha that was great")
    assert luna.played == []
    os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
    luna = make_luna()
    luna.osc.anims.play("main_idle", by="(idle)")
    await hear(luna, "haha that was great")
    assert luna.played == ["main_idle", "giggle"], "her idle is no obstacle"
    print("limits OK")

    # 4. the picker: only for a line she will not answer
    luna = make_luna("idle_yes")
    await hear(luna, "we finally beat that level")
    assert luna.asked == [] and luna.played == [], "picker off"
    os.environ["VRCHAT_BODY_PICK"] = "true"
    await hear(luna, "we finally beat that level", answered=True)
    assert luna.asked == [], "her reply's own pick does that"
    await hear(luna, "we finally beat that level")
    assert len(luna.asked) == 1 and luna.played == ["idle_yes"], luna.played
    assert "Mika" in str(luna.asked) and "beat that level" in str(luna.asked)
    assert not luna.body_pick.gap_ok(), "a reaction counts toward the gap of her reply's pick"
    luna.clock.t += 13
    await hear(luna, "we finally beat that level")
    assert len(luna.asked) == 1, "25 s between reactions"
    luna = make_luna()
    await hear(luna, "haha that was great", answered=True)
    assert luna.played == ["giggle"] and not luna.body_pick.gap_ok()
    luna = make_luna()
    luna.body_pick.note("cheer")
    await hear(luna, "bye everyone")
    assert luna.played == [], "she just made a picked gesture"
    for bad in ("none", "dance", "she would giggle"):
        luna = make_luna(bad)
        await hear(luna, "we finally beat that level")
        assert len(luna.asked) == 1 and luna.played == [] and luna.body_pick.gap_ok(), bad
    for no in ("no", "maybe"):
        luna = make_luna("idle_yes", gate=no)
        await hear(luna, "I need to update my drivers later")
        assert luna.gated == 1 and luna.asked == [] and luna.played == [] and luna.body_pick.gap_ok(), no
    luna = make_luna("idle_yes")
    luna.busy = True
    await hear(luna, "we finally beat that level")
    assert luna.asked == [] and luna.gated == 0, "she is working on a line of her own"

    # 5. an answer that comes too late, or after she started to talk, is dropped
    luna = make_luna("idle_yes", delay=0.3)
    await hear(luna, "we finally beat that level", ago=1.85, wait=0.5)
    assert len(luna.asked) == 1 and luna.played == []
    luna = make_luna("idle_yes", delay=0.2)
    asyncio.get_running_loop().call_later(0.1, lambda: setattr(luna, "speaking", True))
    await hear(luna, "we finally beat that level", wait=0.5)
    assert len(luna.asked) == 1 and luna.played == []
    os.environ["VRCHAT_BODY_PICK"] = "false"
    print("picker OK")

    # 6. her real hearing code reaches it: an accepted line, and a side chat she stays out of
    with contextlib.redirect_stdout(io.StringIO()):
        luna = make_luna()
        luna.push("Mika", "haha that was great", True, timing={"heard": time.time()})
        await asyncio.sleep(0.12)
        assert luna.events.qsize() == 1 and luna.played == ["giggle"]
        luna = make_luna()
        luna._others_spoke_ts = time.time() - 2.0
        luna._emit_mic_line("Mika, haha that was great", None)
        await asyncio.sleep(0.12)
        assert luna.events.empty() and luna.played == ["giggle"], luna.played
        luna = make_luna()
        luna.loop = None
        luna._emit_mic_line("Mika, haha that was great", None)      # no loop yet: nothing, no crash
    src = Path(vl.__file__).read_text(encoding="utf-8")
    assert src.count("listen_react.heard(") == 3, "accepted lines, side chat, overheard talk"
    print("wiring OK")
    print("\nALL LISTEN REACT CHECKS PASSED")

asyncio.run(main())
