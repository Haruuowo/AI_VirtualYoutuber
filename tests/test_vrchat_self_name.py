"""Luna's own VRChat account is never "another player" (no VRChat, no audio, no API).

Seen live: .env still named her old account, her window was logged in as "LunaBotPastry", and she
listed herself in the room, took a voice for that "sole other player", answered herself by name and
filed Kai's line to her as "said to another player". The account her own log names is her.
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat import crowd  # noqa: E402
from platforms.vrchat import world_watcher as ww  # noqa: E402
from platforms.vrchat.world_watcher import VRChatWorldState  # noqa: E402

# After the imports: importing luna loads the owner's .env, and these must win over it.
OLD, HER, KAI, GUEST = "OldLunaName", "LunaBotPastry", "DumAlcoholicPa3", "FaN514"
os.environ["VRCHAT_LUNA_USER"] = OLD          # .env names an account she is no longer logged in as
os.environ["VRCHAT_MAIN_USER"] = KAI
os.environ["VRCHAT_HOST_NAME"] = "Kai"
os.environ.pop("VRCHAT_SIDE_CHAT", None)


def room() -> VRChatWorldState:
    """The room as her log gives it: both joins first, and only then the line that says who she is."""
    w = VRChatWorldState(self_name=os.getenv("VRCHAT_LUNA_USER", "Luna") or "Luna")
    w.luna_log_is_profile1 = True
    w.set_world("1's Optimized Box")
    w.player_joined(KAI)
    w.player_joined(HER)
    w.luna_account = HER
    return w


# 1. The account her own log names is her, even when .env names another one
w = room()
assert w.is_self(HER) and w.is_self(OLD) and not w.is_self(KAI) and not w.is_self(GUEST)
assert w.snapshot()["players"] == [KAI], w.snapshot()["players"]
assert w.other_players() == [], w.other_players()
assert not any(HER in e for e in w.snapshot()["events"]), w.snapshot()["events"]
assert HER not in w.get_prompt_context().split("Others in the room:")[1], w.get_prompt_context()   # not a player (her own tag is named before that)
assert "just Kai" in w.get_prompt_context(), w.get_prompt_context()
assert HER in w.self_names and OLD in w.self_names, w.self_names   # so her own nametag is read as hers
assert w.player_joined(HER) is False and w.snapshot()["players"] == [KAI]   # every new world logs her join
assert w.player_joined(GUEST) is True and w.other_players() == [GUEST]
print("own account is self OK")

# 2. What went wrong live, end to end: nobody to pin a voice on, and Kai's line is for her
luna = object.__new__(vl.LunaInVRChat)
luna.world = room()
assert luna._world_speaker_label() == vl.LunaInVRChat.UNKNOWN_SPEAKER, luna._world_speaker_label()
assert luna._only_kai_here()
d = crowd.mic_for_luna("You're LunaBotPastry.", False, luna.world.other_players(), 999.0, 999.0)
assert d.reason != "said to another player", d
print("no voice for herself, no side chat OK")

# 3. A new login is a new answer; Kai's account is never her (wrong window, or his log read by mistake)
w = room()
w.luna_account = ""
assert not w.is_self(HER) and w.is_self(OLD)
w = VRChatWorldState(self_name=OLD)
w.luna_log_is_profile1 = True
w.player_joined(KAI)
w.luna_account = KAI
assert w.wrong_account() and not w.is_self(KAI)
assert w.snapshot()["players"] == [KAI] and w.is_host_player(KAI)
assert KAI not in w.self_names
print("account switch and Kai's account OK")


# 4. The log reader: her own join is not an event, whether it was already in the log or arrives live
def lines(*body: str) -> str:
    return "".join(f"2026.12.27 15:03:27 Debug      -  {b}\n" for b in body)


JOINS = (f"[Behaviour] OnPlayerJoined {KAI} (usr_1)", f"[Behaviour] OnPlayerJoined {HER} (usr_2)",
         f'[Behaviour] Initialized PlayerAPI "{HER}" is local')


async def tail(first: str, later: str):
    events: list[tuple[str, str]] = []

    async def on_event(kind, value):
        events.append((kind, value))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "output_log_2026-12-27_15-02-51.txt"
        path.write_text(lines("Arg: --profile=1") + first, encoding="utf-8")
        state = VRChatWorldState(self_name=OLD)
        task = asyncio.create_task(ww.watch_vrchat_logs(state, on_event, Path(tmp)))
        await asyncio.sleep(0.4)
        if later:
            with path.open("a", encoding="utf-8") as f:
                f.write(later)
        await asyncio.sleep(1.6)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    return state, events


state, events = asyncio.run(tail(lines("[Behaviour] Entering Room: 1's Optimized Box", *JOINS), ""))
assert state.luna_account == HER and state.snapshot()["players"] == [KAI], state.snapshot()
assert events == [], events                                   # a log read from the start fires nothing
state, events = asyncio.run(tail("", lines("[Behaviour] Entering Room: 1's Optimized Box", *JOINS)))
assert state.luna_account == HER and state.snapshot()["players"] == [KAI], state.snapshot()
assert ("player_join", KAI) in events and ("player_join", HER) not in events, events
print("log reader OK")

# ── she is told her own tag: asked "are you LunaBotPastry?" she knows that is her account ──
w = VRChatWorldState(self_name=OLD)
assert HER not in w.get_prompt_context()                      # not known yet: nothing is claimed
w.luna_account = HER
told = w.get_prompt_context()
assert f'Your own VRChat account, the name tag over your head, is "{HER}"' in told, told
assert told.count(HER) == 1 and "Others in the room: nobody else" in told, told    # her tag, not a player
w.luna_account = KAI                                          # his log read by mistake: never claimed as hers
assert "Your own VRChat account" not in w.get_prompt_context()
w.luna_account = HER
os.environ["VRCHAT_OWN_TAG"] = "false"                        # the off switch
assert "Your own VRChat account" not in w.get_prompt_context()
os.environ.pop("VRCHAT_OWN_TAG")
print("her own tag OK")

# ── her memory of friends: she is never saved as her own friend, and an entry from before is dropped ──
from luna.dataset_retriever import PersistentMemory  # noqa: E402
mem = PersistentMemory(Path(tempfile.mkdtemp()) / "mem.json")
mem.remember_friend(HER, world="1's Optimized Box")           # what the old code saved
w = room()
ww.remember_join(w, mem, KAI)
assert not any(f.get("friend") == HER for f in mem.facts), mem.facts      # gone at the first join she sees
ww.remember_join(w, mem, HER)
ww.remember_join(w, mem, GUEST)
friends = [f.get("friend") for f in mem.facts if f.get("friend")]
assert HER not in friends and GUEST in friends, friends
print("not her own friend OK")

print("\nALL SELF NAME CHECKS PASSED")
