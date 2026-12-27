"""Full-body animations inside her avatar (platforms/vrchat/avatar_anims.py): one synced number picks
an animation her whole body plays. Off by default; only with the switch on, the table Unity wrote and an
avatar that really has the parameter; an action without an avatar animation moves exactly as before.
A made-up table: no Unity, no VRChat, no OSC."""
import asyncio
import json
import os
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["VRCHAT_UNITY_CLIPS"] = "false"
for key in ("VRCHAT_AVATAR_ANIMS", "VRCHAT_AVATAR_IDLE", "VRCHAT_AVATAR_IDLE_SWAP_S", "VRCHAT_AVATAR_IDLE_TALK", "VRCHAT_TALK_GESTURES"):
    os.environ.pop(key, None)

from luna.brain import VALID_ACTIONS  # noqa: E402
from platforms.vrchat import avatar_anims as aa  # noqa: E402

# importing luna loads the owner's .env, which may switch these on: this suite checks the defaults
for key in ("VRCHAT_AVATAR_ANIMS", "VRCHAT_AVATAR_IDLE", "VRCHAT_AVATAR_IDLE_SWAP_S", "VRCHAT_AVATAR_IDLE_TALK", "VRCHAT_TALK_GESTURES"):
    os.environ.pop(key, None)
import platforms.vrchat.osc as osc_mod  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, AvatarProfile, load_avatar_data, luna_params  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402

P = "Luna/Anim"
TABLE = {"param": P, "blend_s": 0.25, "anims": [
    {"name": "happy_idle", "number": 1, "seconds": 2.0, "loop": True, "mode": "pose"},
    {"name": "happy_idle_arms", "number": 2, "seconds": 2.0, "loop": True, "mode": "arms"},
    {"name": "vroid_greeting", "number": 6, "seconds": 3.4, "loop": False, "mode": "emote"},
    {"name": "vroid_squat", "number": 11, "seconds": 1.6, "loop": False, "mode": "emote"},
    {"name": "dance", "number": 12, "seconds": 8.0, "loop": True, "mode": "emote"},
]}
NOTES = {"anims": {"param": P, "actions": {"wave": "vroid_greeting", "squat_bounce": "vroid_squat", "dance": "dance",
                                           "clap": "not_in_the_table", "_about": "x"}}}

# ── the switch: off unless asked for ───────────────────────────────────────
assert aa.enabled() is False, "untested live: off by default"
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
assert aa.enabled() is True

# ── the table Unity wrote + our notes on the avatar ────────────────────────
amap = aa.AnimMap.build(NOTES, TABLE)
assert amap is not None and amap.param == P
assert amap.by_name["happy_idle"] == aa.Anim("happy_idle", 1, 2.0, True, "pose")
assert amap.by_number[11].name == "vroid_squat"
assert set(amap.actions) == {"wave", "squat_bounce", "dance"}, "an action that names an animation the avatar lacks is left out"
assert amap.actions["wave"].number == 6
assert aa.AnimMap.build(None, TABLE) is None and aa.AnimMap.build(NOTES, None) is None
assert aa.AnimMap.build({"anims": {"actions": {}}}, TABLE) is None, "no parameter named: nothing"
for bad in ({"anims": "x"}, {"param": P, "anims": [{"name": "a"}]}, {"param": P, "anims": [{"name": "a", "number": 0, "seconds": 1}]},
            {"param": P, "anims": []}, [], "x"):
    assert aa.AnimMap.build(NOTES, bad) is None, bad
with tempfile.TemporaryDirectory() as tmp:
    assert aa.load_table("avtr_x", Path(tmp)) is None
    Path(tmp, "avtr_x.json").write_text(json.dumps(TABLE), encoding="utf-8")
    assert aa.load_table("avtr_x", Path(tmp))["anims"][0]["name"] == "happy_idle"
    Path(tmp, "avtr_y.json").write_text("{not json", encoding="utf-8")
    assert aa.load_table("avtr_y", Path(tmp)) is None and aa.load_table("../avtr_x", Path(tmp)) is None
print("table OK")

# ── her own avatar's notes: existing action tags only, names the Unity table has ─
data = load_avatar_data(LUNA_AVATAR_ID)
sec = data["anims"]
assert sec["param"] == P
acts = {k: v for k, v in sec["actions"].items() if not k.startswith("_")}
# lean_stare (lean_stare.py) and giggle, pout, absolute_cinema (emotes.py) are her body's own, not brain tags
assert acts and set(acts) <= VALID_ACTIONS | {"lean_stare", "giggle", "pout", "absolute_cinema"}, set(acts) - VALID_ACTIONS
assert P in luna_params(data)[0], "with the switch on VRChat's list is checked for the parameter"
os.environ["VRCHAT_AVATAR_ANIMS"] = "false"
assert P not in luna_params(data)[0], "off: nobody is told a parameter is missing"
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
real_table = aa.load_table(LUNA_AVATAR_ID)          # only on a machine where Unity has written it (data/ is not in git)
if real_table is not None:
    real_map = aa.AnimMap.build(data, real_table)
    assert real_map is not None and set(real_map.actions) == set(acts), set(acts) - set(real_map.actions)
print("avatar notes OK")


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def make(amap=amap, has=True):
    sent, clock = [], Clock()
    a = aa.AvatarAnims(lambda name, value: sent.append((name, value)), clock=clock)
    a.use(amap, has)
    return a, sent, clock


# ── only when all three are there: switch, table, parameter on the avatar ──
a, sent, clock = make()
assert a.active and sent == [(P, 0)], "a number left on by a brain that crashed is cleared"
a, sent, clock = make(has=False)
assert not a.active and sent == [] and a.start("wave") is None and a.play("dance") is None
a.tick(calm=True)
assert sent == [], "an avatar that does not report the parameter gets nothing at all"
a, sent, clock = make(amap=None)
assert not a.active and a.start("wave") is None and sent == []
os.environ["VRCHAT_AVATAR_ANIMS"] = "false"
a, sent, clock = make()
assert not a.active and sent == [] and a.start("wave") is None
a.tick(calm=True)
assert sent == []
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
print("three conditions OK")

# ── an action with an animation: its number, held for its length, then 0 ───
a, sent, clock = make()
del sent[:]
assert a.start("point") is None and sent == [], "no animation for it: as before"
assert a.start("wave", moving=True) is None and sent == [], "not while she is walking: her legs are busy"
hold = a.start("wave")
assert hold == 3.4 and sent == [(P, 6)] and a.playing.name == "vroid_greeting"
clock.t += 3.3
a.tick(calm=False)
assert sent == [(P, 6)], "still playing"
clock.t += 0.2
a.tick(calm=False)
assert sent == [(P, 6), (P, 0)] and a.playing is None, "back to tracking when the clip is over"
a.tick(calm=False)
assert len(sent) == 2, "only changes are sent"
# a second action while one plays takes over; one without an animation ends it (her streamed gesture shows)
a.start("wave")
assert a.start("squat_bounce") == 1.6 and sent[-1] == (P, 11)
assert a.start("point") is None and sent[-1] == (P, 0)
# finish(): the caller waited the clip out itself
a.start("dance")
assert sent[-1] == (P, 12)
a.finish("wave")
assert sent[-1] == (P, 12), "another action's end does not stop this one"
a.finish("dance")
assert sent[-1] == (P, 0)
print("actions OK")

# ── idle: VRCHAT_AVATAR_IDLE=<name>, after a few calm seconds, gone the moment she is not calm ─
os.environ["VRCHAT_AVATAR_IDLE_TALK"] = "false"         # the old way first: talking ends it (the new way is checked below)
a, sent, clock = make()
del sent[:]
for _ in range(100):
    clock.t += 0.1
    a.tick(calm=True)
assert sent == [], "no idle is named: none plays"
os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle"
a, sent, clock = make()
del sent[:]
for _ in range(int(aa.IDLE_AFTER_S * 10) - 2):
    clock.t += 0.1
    a.tick(calm=True)
assert sent == [], "not yet"
for _ in range(4):
    clock.t += 0.1
    a.tick(calm=True)
assert sent == [(P, 1)] and a.playing.name == "happy_idle"
for _ in range(300):
    clock.t += 0.1
    a.tick(calm=True)
assert sent == [(P, 1)], "it loops inside the avatar: nothing more to send"
a.tick(calm=False)                      # she starts talking
assert sent[-1] == (P, 0) and a.playing is None
for _ in range(8):
    clock.t += 0.1
    a.tick(calm=True)
assert sent[-1] == (P, 0), "calm has to last again (a second or so for an idle that was only interrupted)"
for _ in range(30):
    clock.t += 0.1
    a.tick(calm=True)
assert sent[-1] == (P, 1)
a.tick(calm=True, moving=True)          # she walks
assert sent[-1] == (P, 0)
for _ in range(60):
    clock.t += 0.1
    a.tick(calm=True)
assert sent[-1] == (P, 1)
assert a.start("point") is None and sent[-1] == (P, 0), "a gesture of her own: the idle is out of its way at once"
for _ in range(60):
    clock.t += 0.1
    a.tick(calm=True)
assert a.start("wave") == 3.4 and sent[-1] == (P, 6), "an action's animation replaces the idle"
clock.t += 3.5
a.tick(calm=True)
assert sent[-1] == (P, 0)
os.environ["VRCHAT_AVATAR_IDLE"] = "no_such_idle"
a, sent, clock = make()
del sent[:]
for _ in range(100):
    clock.t += 0.1
    a.tick(calm=True)
assert sent == [], "a name the avatar does not have: no idle, no error"
os.environ.pop("VRCHAT_AVATAR_IDLE")
print("idle OK")

# ── several idles: VRCHAT_AVATAR_IDLE=a,b  she swaps between them while she stays calm ─────
def calm_for(seconds: float):
    for _ in range(int(round(seconds * 10))):
        clock.t += 0.1
        a.tick(calm=True)


os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle, dance, no_such_idle"
a, sent, clock = make()
del sent[:]
calm_for(aa.IDLE_AFTER_S + 0.3)
assert sent == [(P, 1)], "the first one named"
low, high = aa.IDLE_SWAP_S
assert (low, high) == (180.0, 300.0), "a few minutes on one idle, not a fixed beat"
calm_for(low - 2.0)
assert sent == [(P, 1)], "under three minutes: its turn is not over"
calm_for(high - low + 3.0)
assert sent[:2] == [(P, 1), (P, 12)], "within five minutes: straight to the next one (the avatar hands over between numbers)"
assert sent[2:] in ([], [(P, 1)]), "a change is short, so she may already be back in her main one"
os.environ["VRCHAT_AVATAR_IDLE_SWAP_S"] = "45"      # a fixed time of your own
a, sent, clock = make()
del sent[:]
calm_for(aa.IDLE_AFTER_S + 0.3)
calm_for(43.0)
assert sent == [(P, 1)], "its turn is not over"
calm_for(3.0)
assert sent == [(P, 1), (P, 12)]
calm_for(46.0)
assert sent[-1] == (P, 1), "and round again; a name the avatar does not have is skipped"
a.tick(calm=False)
assert sent[-1] == (P, 0)
assert aa.IDLE_BACK_S <= 1.5 < aa.IDLE_AFTER_S
calm_for(aa.IDLE_BACK_S - 0.3)
assert sent[-1] == (P, 0), "not at once"
calm_for(0.6)
assert sent[-1] == (P, 1), "interrupted inside its turn: the SAME idle comes back, and soon (no long stand with her arms out)"
a.tick(calm=False)
calm_for(aa.IDLE_BACK_S + 0.3)
assert sent[-1] == (P, 1), "however often she is interrupted"
calm_for(46.0)
assert sent[-1] == (P, 12), "the next one only when its time is up"
a.tick(calm=False)
calm_for(50.0)
assert sent[-1] == (P, 1), "a turn that ran out while she was busy: on to the next"
os.environ["VRCHAT_AVATAR_IDLE_SWAP_S"] = "0"
a, sent, clock = make()
del sent[:]
calm_for(300.0)
assert sent == [(P, 1)], "0 = she keeps the one she started with"
os.environ.pop("VRCHAT_AVATAR_IDLE_SWAP_S")

# ── a main idle and changes from it: the FIRST name is her everyday stand, she comes back to it after
#    every other one (main, a change, main, the next change, ...), and a change stays a shorter while ──
os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle, dance, vroid_squat"      # main, then two changes (6 s test clock steps)
a, sent, clock = make()
del sent[:]
calm_for(aa.IDLE_AFTER_S + 0.3)
order = [sent[-1][1]]
t_start = {1: clock.t}
stays = []
for _ in range(int(40 * 60 * 10)):          # forty calm minutes
    clock.t += 0.1
    a.tick(calm=True)
    if sent[-1][1] != order[-1]:
        stays.append((order[-1], clock.t - t_start[order[-1]]))
        order.append(sent[-1][1])
        t_start[order[-1]] = clock.t
assert order[:7] == [1, 12, 1, 11, 1, 12, 1], order[:7]
low, high = aa.IDLE_SWAP_S
vlow, vhigh = aa.IDLE_VARY_S
assert (vlow, vhigh) == (60.0, 120.0) and vhigh < low
assert all(low - 0.2 <= s <= high + 0.2 for n, s in stays if n == 1), stays
assert all(vlow - 0.2 <= s <= vhigh + 0.2 for n, s in stays if n != 1), stays
os.environ.pop("VRCHAT_AVATAR_IDLE")
os.environ.pop("VRCHAT_AVATAR_IDLE_TALK")
print("main idle and changes OK")

# ── a look that goes with an idle: her body is told which idle is on (it wears the face her avatar file
#    names for that idle, if any). Only in quiet moments: while she talks, the sentence's emotion decides ──
SMUG = {"name": "smug_idle", "number": 20, "seconds": 6.4, "loop": True, "mode": "pose"}
smug_table = dict(TABLE, anims=TABLE["anims"] + [SMUG])
os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle, smug_idle"
os.environ["VRCHAT_AVATAR_IDLE_SWAP_S"] = "60"
a, sent, clock = make(amap=aa.AnimMap.build(NOTES, smug_table))
started = []
a.on_idle = lambda idle, on: started.append(idle.name if on else f"({idle.name} over)")
del sent[:]
calm_for(aa.IDLE_AFTER_S + 0.3)
assert started == ["happy_idle"] and sent == [(P, 1)]
calm_for(60.2)
assert started == ["happy_idle"] * 3 + ["(happy_idle over)", "smug_idle"] and sent[-1] == (P, 20), started
# the look stays for the idle's whole turn: on, a short rest (she blinks, her eyes follow people), on again
calm_for(aa.IDLE_FACE_S + aa.IDLE_FACE_REST_S - 1.0)
assert started.count("smug_idle") == 1
calm_for(1.5)
assert started.count("smug_idle") == 2, "still on after the rest"
n = len(started)
a.tick(calm=False, moving=True)             # she walks a step while talking: the idle ends ...
assert started[n:] == ["(smug_idle over)"], "its look ends with it"
for _ in range(30):
    clock.t += 0.1
    a.tick(calm=False)                      # ... and is back while she still talks
assert sent[-1] == (P, 20) and started[n:] == ["(smug_idle over)"], "back mid-sentence: the sentence's emotion has her face"
calm_for(aa.IDLE_FACE_REST_S - 0.5)
assert started[n:] == ["(smug_idle over)"], "her last sentence's face gets a moment first"
calm_for(1.0)
assert started[n:] == ["(smug_idle over)", "smug_idle"], "quiet again: the idle's look is back"
calm_for(35.0)                              # its turn is over: her main idle again
assert started[-2:] == ["(smug_idle over)", "happy_idle"] and sent[-1] == (P, 1), started
os.environ["VRCHAT_IDLE_FACE"] = "false"
n = len(started)
calm_for(100.2)                             # the rest of her main idle's turn, then the smug one, with the switch off
assert sent[-1] == (P, 20) and started[n:] == ["(happy_idle over)"], "off: no idle is offered a look; an end is still told"
os.environ.pop("VRCHAT_IDLE_FACE")
os.environ.pop("VRCHAT_AVATAR_IDLE")
os.environ.pop("VRCHAT_AVATAR_IDLE_SWAP_S")
a, sent, clock = make()                      # nobody listening: nothing to call, nothing breaks
os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle"
calm_for(aa.IDLE_AFTER_S + 0.3)
assert a.on_idle is None and sent[-1] == (P, 1)
os.environ.pop("VRCHAT_AVATAR_IDLE")
print("idle look OK")

# ── she keeps her idle while she talks: her arms stay in the pose (her head is still tracked in a
#    "pose"), instead of dropping to the streamed talking hands, raised in front of her, at every line ──
os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle"
a, sent, clock = make()
del sent[:]
calm_for(aa.IDLE_AFTER_S + 0.3)
assert sent == [(P, 1)]
for _ in range(50):
    clock.t += 0.1
    a.tick(calm=False)                  # she talks for five seconds
assert sent == [(P, 1)] and a.playing.name == "happy_idle", "the idle stays on while she talks"
a.tick(calm=False, moving=True)         # walking still ends it
assert sent[-1] == (P, 0)
for _ in range(50):
    clock.t += 0.1
    a.tick(calm=False)
assert sent[-1] == (P, 1), "and it comes back while she is still talking, once she stands"
n = len(sent)
for stance in aa.IDLE_KEEPS:            # the stances that come with her replies: her head does them
    assert a.start(stance) is None and len(sent) == n and a.playing.name == "happy_idle", stance
assert "stare_smug" in aa.IDLE_KEEPS and "cutesy_idle" in aa.IDLE_KEEPS
assert a.start("point") is None and sent[-1] == (P, 0), "a gesture of her own still takes over"
os.environ["VRCHAT_AVATAR_IDLE_TALK"] = "false"         # the old way
a, sent, clock = make()
del sent[:]
calm_for(aa.IDLE_AFTER_S + 0.3)
a.tick(calm=False)
assert sent == [(P, 1), (P, 0)], "off: the idle is dropped the moment she talks, as before"
calm_for(aa.IDLE_AFTER_S + 0.3)
assert a.start("stare_smug") is None and sent[-1] == (P, 0), "off: her smug stance ends it too, as before"
os.environ.pop("VRCHAT_AVATAR_IDLE_TALK")
os.environ.pop("VRCHAT_AVATAR_IDLE")
print("idle while talking OK")

# ── talking gestures: while she talks in an idle that has them (our notes: "talk"), a short gesture now and
#    then, and straight back to that idle. Small arm and hand movement, so she is not frozen as she speaks ──
TABLE_T = {"param": P, "anims": TABLE["anims"] + [
    {"name": "talk_a", "number": 21, "seconds": 2.0, "loop": False, "mode": "pose"},
    {"name": "talk_b", "number": 22, "seconds": 2.0, "loop": False, "mode": "pose"},
    {"name": "talk_smug", "number": 23, "seconds": 2.0, "loop": False, "mode": "pose"}]}
NOTES_T = {"anims": {"param": P, "actions": NOTES["anims"]["actions"],
                     "talk": {"happy_idle": ["talk_a", "talk_b", "talk_smug", "dance", "not_in_the_table"], "_about": "x"},
                     "talk_moods": {"talk_smug": ["smug", "teasing"], "_about": "x"}}}
tmap = aa.AnimMap.build(NOTES_T, TABLE_T)
assert [g.name for g in tmap.talk["happy_idle"]] == ["talk_a", "talk_b", "talk_smug"], "a loop or a name the avatar lacks is no gesture"
assert set(tmap.talk) == {"happy_idle"} and tmap.talk_moods == {"talk_smug": {"smug", "teasing"}}
assert amap.talk == {} and amap.talk_moods == {}, "notes without the section: no gestures"
aa.TALK_FIRST_S, aa.TALK_GAP_S = (0.5, 0.5), (2.0, 2.0)
os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle"


def talk_for(a, clock, seconds: float, calm: bool = False):
    for _ in range(round(seconds * 10)):
        clock.t += 0.1
        a.tick(calm=calm)


def talking(tmap=tmap):
    looks = []
    a, sent, clock = make(amap=tmap)
    a.on_idle = lambda idle, on=True: looks.append((idle.name, on))
    calm_for_a(a, clock, aa.IDLE_AFTER_S + 0.3)
    assert sent[-1] == (P, 1)
    del sent[:]
    return a, sent, clock, looks


def calm_for_a(a, clock, seconds: float):
    talk_for(a, clock, seconds, calm=True)


a, sent, clock, looks = talking()
talk_for(a, clock, 0.3)
assert sent == [], "not at her very first word"
talk_for(a, clock, 0.4)
assert len(sent) == 1 and sent[0][1] in (21, 22), ("a gesture a moment into her sentence, and none that belongs to another mood", sent)
first = sent[0][1]
assert a.playing.number == first and looks[-1] == ("happy_idle", False), "the idle's look ends where the gesture cuts in"
talk_for(a, clock, 1.8)
assert len(sent) == 1, "it plays to its end"
talk_for(a, clock, 0.4)
assert sent[1:] == [(P, 1)], ("then straight back to her idle, never through her tracked body (0)", sent)
assert a.playing.name == "happy_idle" and looks[-1] == ("happy_idle", False), "no idle look while she still talks"
talk_for(a, clock, 1.7)
assert len(sent) == 2, "a pause before the next one"
talk_for(a, clock, 0.5)
assert len(sent) == 3 and sent[2][1] in (21, 22) and sent[2][1] != first, ("the next gesture is another one", sent)
talk_for(a, clock, 0.5, calm=True)          # she finished her sentence mid-gesture
assert len(sent) == 3, "a gesture that has started plays out"
talk_for(a, clock, 1.8, calm=True)
assert sent[3:] == [(P, 1)] and looks[-1] == ("happy_idle", True), "back in her idle, quiet: its look is on again"
talk_for(a, clock, 20.0, calm=True)
assert len(sent) == 4, "no talking gestures while she is quiet"
talk_for(a, clock, 0.7)
assert len(sent) == 5 and sent[4][1] in (21, 22), "her next sentence starts with its own short wait"
assert (P, 0) not in sent

# the gestures of a mood only in that mood (her sentence's emotion: feel())
a, sent, clock, looks = talking()
a.feel("happy")
talk_for(a, clock, 120.0)
assert {n for _p, n in sent} == {1, 21, 22}, "talk_smug is for smug and teasing lines"
a, sent, clock, looks = talking()
a.feel("smug")
talk_for(a, clock, 120.0)
assert {n for _p, n in sent} == {1, 21, 22, 23}, "a smug line may bring it, next to the everyday ones"
played = [n for _p, n in sent if n != 1]
assert all(x != y for x, y in zip(played, played[1:])), "never the same gesture twice in a row"

# what else she does: a stance of her head keeps the gesture, her own gesture or her legs end it, an action's animation takes over
a, sent, clock, looks = talking()
talk_for(a, clock, 0.7)
n = len(sent)
for stance in aa.IDLE_KEEPS:
    assert a.start(stance) is None and len(sent) == n and a.playing.number in (21, 22), stance
assert a.start("wave") == 3.4 and sent[-1] == (P, 6), "an action with an animation of its own takes over"
a, sent, clock, looks = talking()
talk_for(a, clock, 0.7)
assert a.start("point") is None and sent[-1] == (P, 0), "her streamed gesture needs her arms"
a, sent, clock, looks = talking()
talk_for(a, clock, 0.7)
clock.t += 0.1
a.tick(calm=False, moving=True)
assert sent[-1] == (P, 0), "walking ends a talking gesture like it ends an idle"

# off switch, and an idle with no gestures named: she keeps still, as before
os.environ["VRCHAT_TALK_GESTURES"] = "false"
a, sent, clock, looks = talking()
talk_for(a, clock, 10.0)
assert sent == [], "VRCHAT_TALK_GESTURES=false: the idle simply stays on while she talks"
os.environ.pop("VRCHAT_TALK_GESTURES")
os.environ["VRCHAT_AVATAR_IDLE"] = "dance"
a, sent, clock = make(amap=tmap)
talk_for(a, clock, aa.IDLE_AFTER_S + 0.3, calm=True)
del sent[:]
talk_for(a, clock, 10.0)
assert sent == [], "only the idles our notes give gestures to"
os.environ.pop("VRCHAT_AVATAR_IDLE")
print("talking gestures OK")

# ── quiet moments: in an idle our notes give fidgets to ("fidgets"), her hands do something small now and
#    then (a peace sign, fingertips tapping together) and she goes straight back to that idle ──
TABLE_F = {"param": P, "anims": TABLE["anims"] + [
    {"name": "fid_a", "number": 31, "seconds": 2.0, "loop": False, "mode": "pose"},
    {"name": "fid_b", "number": 32, "seconds": 2.0, "loop": False, "mode": "pose"}]}
NOTES_F = {"anims": {"param": P, "actions": NOTES["anims"]["actions"],
                     "fidgets": {"happy_idle": ["fid_a", "fid_b", "dance", "not_in_the_table"], "_about": "x"}}}
fidmap = aa.AnimMap.build(NOTES_F, TABLE_F)
assert [g.name for g in fidmap.fidgets["happy_idle"]] == ["fid_a", "fid_b"], "a loop or a name the avatar lacks is no fidget"
assert set(fidmap.fidgets) == {"happy_idle"} and amap.fidgets == {}, "notes without the section: none"
aa.FIDGET_GAP_S = (5.0, 5.0)
os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle"
os.environ.pop("VRCHAT_IDLE_FIDGET_S", None)
FIDS = (31, 32)

a, sent, clock, looks = talking(fidmap)      # she stands in her idle, quiet
calm_for_a(a, clock, 4.0)
assert sent == [], "not before the wait is over"
calm_for_a(a, clock, 1.5)
assert len(sent) == 1 and sent[0][1] in FIDS, sent
first = a.playing
assert first.number == sent[0][1] and looks[-2:] == [("happy_idle", False), (first.name, True)], "the idle's look goes, the fidget may bring its own"
calm_for_a(a, clock, 1.0)
assert len(sent) == 1, "it plays to its end"
calm_for_a(a, clock, 1.5)
assert sent[1:] == [(P, 1)] and a.playing.name == "happy_idle", ("then straight back to her idle, never through her tracked body (0)", sent)
assert looks[-2:] == [(first.name, False), ("happy_idle", True)], "its look ends with it, and the idle's is on again"
calm_for_a(a, clock, 4.0)
assert len(sent) == 2, "the wait starts again"
calm_for_a(a, clock, 1.5)
assert len(sent) == 3 and sent[2][1] in FIDS and sent[2][1] != first.number, ("another one next time", sent)
calm_for_a(a, clock, 60.0)
played = [n for _p, n in sent if n != 1]
assert len(played) >= 6 and all(x != y for x, y in zip(played, played[1:])), "never the same one twice in a row"
assert (P, 0) not in sent

# never while she talks; the wait starts over when she is quiet again; one that has started plays out
a, sent, clock, looks = talking(fidmap)
calm_for_a(a, clock, 4.0)
talk_for(a, clock, 3.0)                      # she talks through the moment it was due
assert sent == [], "no fidget in the middle of her sentence"
calm_for_a(a, clock, 4.0)
assert sent == [], "quiet again: a full wait first"
calm_for_a(a, clock, 1.5)
assert len(sent) == 1 and sent[0][1] in FIDS
talk_for(a, clock, 0.5)
assert len(sent) == 1 and a.playing.number in FIDS, "she starts a sentence mid-fidget: it plays out"

# what else she does: a stance of her head keeps it, an action's animation takes over, her own gesture or her legs end it
a, sent, clock, looks = talking(fidmap)
calm_for_a(a, clock, 5.5)
n, fid = len(sent), a.playing
for stance in aa.IDLE_KEEPS:
    assert a.start(stance) is None and len(sent) == n and a.playing == fid, stance
assert a.start("wave") == 3.4 and sent[-1] == (P, 6), "an action with an animation of its own takes over"
assert looks[-1] == (fid.name, False), "and the fidget's look ends there"
a, sent, clock, looks = talking(fidmap)
calm_for_a(a, clock, 5.5)
assert a.start("point") is None and sent[-1] == (P, 0), "her streamed gesture needs her arms"
a, sent, clock, looks = talking(fidmap)
calm_for_a(a, clock, 5.5)
clock.t += 0.1
a.tick(calm=True, moving=True)
assert sent[-1] == (P, 0), "walking ends a fidget like it ends an idle"

# off switch, the owner's own pace, and an idle with no fidgets named
os.environ["VRCHAT_IDLE_FIDGETS"] = "false"
a, sent, clock, looks = talking(fidmap)
calm_for_a(a, clock, 30.0)
assert sent == [], "VRCHAT_IDLE_FIDGETS=false: she simply stands in her idle"
os.environ.pop("VRCHAT_IDLE_FIDGETS")
os.environ["VRCHAT_IDLE_FIDGET_S"] = "20"    # about every 20 seconds: between 14 and 26
a, sent, clock, looks = talking(fidmap)
calm_for_a(a, clock, 13.0)
assert sent == []
calm_for_a(a, clock, 14.0)
assert len(sent) >= 1 and sent[0][1] in FIDS
os.environ.pop("VRCHAT_IDLE_FIDGET_S")
os.environ["VRCHAT_AVATAR_IDLE"] = "dance"
a, sent, clock = make(amap=fidmap)
calm_for_a(a, clock, aa.IDLE_AFTER_S + 0.3)
del sent[:]
calm_for_a(a, clock, 30.0)
assert sent == [], "only the idles our notes give fidgets to"
os.environ.pop("VRCHAT_AVATAR_IDLE")
print("idle fidgets OK")

# ── her lingering mood (mood.py) tilts which idle and which fidget, by our notes ("moods"): never when,
#    never how often, and with no mood, no notes or the switch off everything is as before ──
import random  # noqa: E402
from collections import Counter  # noqa: E402
from platforms.vrchat.mood import Mood  # noqa: E402

for key in ("VRCHAT_MOOD", "VRCHAT_MOOD_FADE_S"):
    os.environ.pop(key, None)
TABLE_M = {"param": P, "anims": TABLE_F["anims"] + [
    {"name": n, "number": 40 + i, "seconds": 2.0, "loop": True, "mode": "pose"} for i, n in enumerate(("hip", "cute", "smug"))] + [
    {"name": "fid_c", "number": 33, "seconds": 2.0, "loop": False, "mode": "pose"}]}
NOTES_M = {"anims": {"param": P, "fidgets": {"happy_idle": ["fid_a", "fid_b", "fid_c"]},
                     "moods": {"_about": "x", "smug": {"idles": ["smug", "hip", "not_in_the_table"], "fidgets": ["fid_a"]},
                               "shy": {"idles": ["cute"]}, "happy": {"idles": ["happy_idle"], "fidgets": ["fid_b", "fid_c"]},
                               "grumpy": {"idles": ["not_in_the_table"], "fidgets": []}, "odd": "x"}}}
moodmap = aa.AnimMap.build(NOTES_M, TABLE_M)
assert [i.name for i in moodmap.moods["smug"]["idles"]] == ["smug", "hip"], "a name the avatar lacks is skipped"
assert amap.moods == {} and fidmap.moods == {}, "notes without the section: no preferences"
for odd in ("x", [], None, {"smug": {"idles": "smug"}}):
    assert aa.AnimMap.build({"anims": dict(NOTES_M["anims"], moods=odd)}, TABLE_M) is not None, odd


def day(lingering=None, minutes=60, notes=moodmap, seed=7):
    """What she plays through calm minutes: [(second, number)], the same dice every time."""
    random.seed(seed)
    a, sent, clock = make(amap=notes)
    if lingering is not None:
        a.lingering = lingering
    del sent[:]
    log = []
    for _ in range(int(minutes * 60 * 5)):
        clock.t += 0.2
        a.tick(calm=True)
        log += [(round(clock.t, 1), n) for _p, n in sent]
        del sent[:]
    return log


os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle, hip, cute, smug"
MAIN, HIP, CUTE, SMUG_N = 1, 40, 41, 42
FID3 = (31, 32, 33)

# no mood, or one she has no say in: exactly the run without it, to the tick
plain = day()
assert day(lambda: None) == plain and day(lambda: "odd") == plain
bare = aa.AnimMap.build({"anims": {k: v for k, v in NOTES_M["anims"].items() if k != "moods"}}, TABLE_M)
assert day(notes=bare) == plain and day(lambda: "smug", notes=bare) == plain, "an avatar file without moods: as today"
assert day(lambda: "grumpy") == plain, "a mood whose animations this avatar lacks: as today"
# the switch: a full-blown smug mood with VRCHAT_MOOD=false changes nothing at all
os.environ["VRCHAT_MOOD"] = "false"
off = Mood()
for _ in range(9):
    off.feel("smug")
assert day(off.now) == plain, "VRCHAT_MOOD=false: exactly as before"
os.environ.pop("VRCHAT_MOOD")

# which idle: a fixed turn length, no fidgets, so the moments can be compared one by one
os.environ["VRCHAT_AVATAR_IDLE_SWAP_S"], os.environ["VRCHAT_IDLE_FIDGETS"] = "30", "false"
plain = day(minutes=600)
assert [n for _t, n in plain[:7]] == [MAIN, HIP, MAIN, CUTE, MAIN, SMUG_N, MAIN], plain[:7]
for mood, liked, other in (("smug", (HIP, SMUG_N), CUTE), ("shy", (CUTE,), HIP)):
    asked = []
    run = day(lambda: asked.append(1) or mood, minutes=600)
    assert [t for t, _n in run] == [t for t, _n in plain], "she changes at the very same moments, never earlier or more often"
    assert all((n == MAIN) == (p == MAIN) for (_t, n), (_u, p) in zip(run, plain)), "and still comes back to her main stand"
    got = Counter(n for _t, n in run if n != MAIN)
    assert all(got[n] > 2 * got[other] > 0 for n in liked), (mood, got, "more often, never only")
    assert len(asked) <= len(run), "only asked when a change is due"
assert day(lambda: "happy", minutes=600) == plain, "her main stand is no change: a mood that likes only that has no say here"
os.environ.pop("VRCHAT_AVATAR_IDLE_SWAP_S")

# a mood that arrives in the middle of an idle's turn waits for the end of it
now_mood = [None]
a, sent, clock = make(amap=moodmap)
a.lingering = lambda: now_mood[0]
del sent[:]
calm_for_a(a, clock, 60.0)
now_mood[0] = "smug"
calm_for_a(a, clock, aa.IDLE_SWAP_S[0] - 60.0)
assert sent == [(P, MAIN)], "no change because of a mood"
os.environ.pop("VRCHAT_IDLE_FIDGETS")

# which fidget: the pause between two is the same, only the pick leans
aa.FIDGET_GAP_S = (5.0, 5.0)
os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle"
plain = day(minutes=240)
for mood, liked in (("smug", (31,)), ("happy", (32, 33))):
    run = day(lambda: mood, minutes=240)
    assert [t for t, _n in run] == [t for t, _n in plain], "never more often"
    played = [n for _t, n in run if n in FID3]
    assert all(x != y for x, y in zip(played, played[1:])), "still never the same one twice in a row"
    got, was = Counter(played), Counter(n for _t, n in plain if n in FID3)
    assert all(got[n] > was[n] * 1.05 for n in liked) and all(got[n] > 0 for n in FID3), (mood, got, was)
assert day(lambda: "shy", minutes=240) == plain, "a mood with no fidgets of its own: any of them, as before"
os.environ.pop("VRCHAT_AVATAR_IDLE")
print("lingering mood tilts idles and fidgets OK")

# ── console: anim <name or number>, anim off ───────────────────────────────
a, sent, clock = make()
del sent[:]
assert a.console("hello there") is None and a.console("animal crossing") is None, "ordinary chat is not hers to answer"
assert "happy_idle" in a.console("anim") and "12" in a.console("anim list")
assert "vroid_squat" in a.console("anim 11") and sent[-1] == (P, 11)
clock.t += 1.7
a.tick(calm=True)
assert sent[-1] == (P, 0), "a one-shot tried from the console ends by itself"
assert "dance" in a.console("ANIM Dance") and sent[-1] == (P, 12)
clock.t += 60.0
a.tick(calm=False)
assert sent[-1] == (P, 12), "a loop tried from the console stays until 'anim off', whatever she does"
assert a.console("anim off") and sent[-1] == (P, 0)
before = list(sent)
assert "no animation" in a.console("anim nothing_like_it").lower() and sent == before
a, sent, clock = make(has=False)
assert "Luna/Anim" in a.console("anim 3") and sent == [], "says why nothing happens"
os.environ["VRCHAT_AVATAR_ANIMS"] = "false"
a, sent, clock = make()
assert "VRCHAT_AVATAR_ANIMS" in a.console("anim 3") and sent == []
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
print("console OK")

# ── in her body (osc.py): the animation plays INSTEAD of the streamed pose and finger shape ──
sleeps = []


async def fake_sleep(seconds):
    sleeps.append(seconds)


def make_osc(has=True, table=TABLE):
    osc = object.__new__(VRChatOSC)
    osc.sent = []
    osc.client = types.SimpleNamespace(send_message=lambda addr, value: osc.sent.append((addr, value)))
    osc.recent_self_sets = {}
    osc.use_vr = True
    osc.drive_state = (0.0, 0.0)
    osc._move_lock = asyncio.Lock()
    poses = []
    osc.vr_tracker = types.SimpleNamespace(speaking=False, HOLD_POSES=frozenset(),
                                           trigger_pose=lambda action, duration=2.8: poses.append(action))
    osc.poses = poses
    osc.face = None
    osc.hands = None
    osc.anims = aa.AvatarAnims(osc.set_param, on_idle=osc._idle_look)
    notes = dict(load_avatar_data(LUNA_AVATAR_ID))
    notes["anims"] = NOTES["anims"]
    inputs = {P: "Int"} if has else {}
    real = aa.load_table
    aa.load_table = lambda avatar_id, root=None: table
    try:
        osc.set_avatar(AvatarProfile(LUNA_AVATAR_ID, "LUNA", inputs=inputs), notes)
    finally:
        aa.load_table = real
    return osc


real_sleep = osc_mod.asyncio.sleep
osc_mod.asyncio.sleep = fake_sleep
try:
    osc = make_osc()
    assert osc.anims.active and osc.sent == [(f"/avatar/parameters/{P}", 0)]
    asyncio.run(osc.perform("wave"))
    assert osc.sent[1:] == [(f"/avatar/parameters/{P}", 6), (f"/avatar/parameters/{P}", 0)], osc.sent
    assert osc.poses == [] and sleeps == [3.4], "no streamed wave on top, and she waits the clip out"
    del sleeps[:]
    asyncio.run(osc.perform("point"))
    assert osc.poses == ["point"] and len(osc.sent) == 3, "an action without an animation: exactly as before"
    osc.drive_state = (0.6, 0.0)                    # walking after someone
    asyncio.run(osc.perform("wave"))
    assert osc.poses == ["point", "wave"] and len(osc.sent) == 3, "while she walks her wave is the streamed one"
    osc.drive_state = (0.0, 0.0)

    # turning on the spot to face someone is not walking: her idle stays on (it used to end at every small turn)
    seen = []
    osc.anims.tick = lambda calm=True, moving=False: seen.append(moving)
    for drive, stepping in (((0.0, 0.6), False), ((0.0, -0.3), False), ((0.5, 0.0), True), ((-0.3, 0.2), True), ((0.0, 0.0), False)):
        osc.drive_state = drive
        osc.tick_look(calm=True)
        assert seen[-1] is stepping, drive
    osc.drive_state = (0.0, 0.6)
    assert osc._walking() is True, "for an action's own animation a turn still counts as moving, as before"
    osc.drive_state = (0.0, 0.0)

    # her sentence's emotion reaches the animation picker too (some talking gestures belong to a mood)
    felt = []
    osc.anims.feel = felt.append
    osc.apply_emotion_face("smug")
    assert felt == ["smug"]

    for off in ("no parameter", "no table", "switch off"):
        if off == "switch off":
            os.environ["VRCHAT_AVATAR_ANIMS"] = "false"
        osc = make_osc(has=off != "no parameter", table=None if off == "no table" else TABLE)
        assert not osc.anims.active, off
        asyncio.run(osc.perform("wave"))
        osc.tick_look(calm=True)
        assert osc.poses == ["wave"] and osc.sent == [], off
    os.environ["VRCHAT_AVATAR_ANIMS"] = "true"

    # her smug stand wears the face her avatar file names for it ("smug_idle" among the gesture faces)
    osc = make_osc(table=smug_table)
    faces, drops = [], []
    osc.face = types.SimpleNamespace(gesture=lambda action, hold_s=None: faces.append((action, hold_s)) or action == "smug_idle",
                                     drop=drops.append, tick=lambda: None)
    os.environ["VRCHAT_AVATAR_IDLE"] = "happy_idle, smug_idle"
    os.environ["VRCHAT_AVATAR_IDLE_SWAP_S"] = "30"
    now = [500.0]
    osc.anims._clock = lambda: now[0]
    for _ in range(400):                        # forty calm seconds: her main idle, then the smug one
        now[0] += 0.1
        osc.tick_look(calm=True)
    assert osc.sent[-1] == (f"/avatar/parameters/{P}", 20), osc.sent[-3:]
    assert [f for f in faces if f[0] == "smug_idle"] == [("smug_idle", aa.IDLE_FACE_S)], faces
    assert faces[0] == ("happy_idle", aa.IDLE_FACE_S) and drops == ["happy_idle"], "every idle is offered; the file decides"
    del drops[:]
    for _ in range(250):                        # the rest of its turn, then her main idle again
        now[0] += 0.1
        osc.tick_look(calm=True)
    assert [f[0] for f in faces].count("smug_idle") == 2 and drops == ["smug_idle"], (faces, drops)
    assert osc.sent[-1] == (f"/avatar/parameters/{P}", 1)
    n_faces = len(faces)
    os.environ["VRCHAT_IDLE_FACE"] = "false"
    for _ in range(600):                        # main, then smug again: with the switch off, no face
        now[0] += 0.1
        osc.tick_look(calm=True)
    assert [v for _, v in osc.sent].count(20) == 2 and len(faces) == n_faces, (osc.sent, faces)
    osc.face = None                             # an avatar without a face map: nothing to do, nothing breaks
    osc._idle_look(aa.Anim(**SMUG), True)
    osc._idle_look(aa.Anim(**SMUG), False)
    os.environ.pop("VRCHAT_IDLE_FACE")
    os.environ.pop("VRCHAT_AVATAR_IDLE")
    os.environ.pop("VRCHAT_AVATAR_IDLE_SWAP_S")
finally:
    osc_mod.asyncio.sleep = real_sleep
    os.environ.pop("VRCHAT_AVATAR_ANIMS", None)
print("in her body OK")

# -- her real avatar file: her wave, cheer and dance are the ones made for her own body in Blender (28 Dec). The
#    VRoid greeting took her whole body over in a quarter second ("snaps to her saying hello"), and the Mixamo and
#    stock clips looked stiff on her. The new wave and cheer start and end in her stand, her head stays tracked. --
import json as _json
_real = _json.loads((Path(__file__).resolve().parents[1] / "platforms" / "vrchat" / "avatars"
                     / "avtr_83698850-8939-4a3d-8eaf-ac3c710f950c.json").read_text(encoding="utf-8"))
assert _real["anims"]["actions"].get("wave") == "luna_wave", "her wave is her own: it starts and ends in her stand"
assert _real["anims"]["actions"].get("cheer") == "luna_cheer" and _real["anims"]["actions"].get("dance") == "luna_dance", \
    "her cheer and dance are her own too (the avatar no longer holds the stock ones)"
if real_table is not None:      # what Unity wrote on this machine: nothing she uses names an animation the avatar lacks
    _held = {r["name"] for r in real_table["anims"]}
    _lost = {k: v for k, v in _real["anims"]["actions"].items() if not k.startswith("_") and v not in _held}
    assert not _lost, f"these actions name animations her avatar does not hold: {_lost}"
assert _real["anims"]["actions"].get("squat_bounce") == "vroid_squat", "the other actions keep their animations"
# her clap too: the avatar's stock clap (VRChat swaps in its own clip) was seen broken live on 26 Dec
assert _real["anims"]["actions"].get("clap") == "luna_clap", "her clap is the one made for her own body (the stock emote's hands missed each other)"
for _emote in ("giggle", "pout", "absolute_cinema"):
    assert _real["anims"]["actions"].get(_emote) == _emote, "her body's own emotes (emotes.py) play the animation of the same name"
_talk = _real["anims"]["talk"]
assert [k for k in _talk if not k.startswith("_")] == ["main_idle"], "talking gestures start and end in her main stand: only that idle has them"
assert sorted(_talk["main_idle"]) == ["talk_both", "talk_chest", "talk_fist", "talk_open", "talk_peace", "talk_point"]
_moods = {k: v for k, v in _real["anims"]["talk_moods"].items() if not k.startswith("_")}
from luna.brain import VALID_EMOTIONS as _EMOTIONS  # noqa: E402
assert set(_moods) < set(_talk["main_idle"]) and all(v and set(v) <= _EMOTIONS for v in _moods.values()), _moods
assert not {"talk_open", "talk_both"} & set(_moods), "the two plain gestures fit any mood"
# her hands in quiet moments (made in Blender 27 Dec): a peace sign, fingertips tapping, a small "yes!" fist
_fid = _real["anims"]["fidgets"]
assert [k for k in _fid if not k.startswith("_")] == ["main_idle"], "they start and end in her main stand too"
assert sorted(_fid["main_idle"]) == ["idle_peace", "idle_tap", "idle_yes"]
# what goes with which lingering mood (mood.py): names her other notes and Unity use, four moods
from platforms.vrchat.mood import MOODS as _LINGER  # noqa: E402
_lean = {k: v for k, v in _real["anims"]["moods"].items() if not k.startswith("_")}
assert set(_lean) == set(_LINGER) and all(set(v) == {"idles", "fidgets"} for v in _lean.values())
assert {n for v in _lean.values() for n in v["idles"]} == {"main_idle", "hip_idle", "cute_idle", "smug_idle"}
assert {n for v in _lean.values() for n in v["fidgets"]} == set(_fid["main_idle"])
# ... and with an avatar build that holds them, her real notes give her all of it
_names = ["main_idle"] + _talk["main_idle"] + ["luna_clap", "giggle", "pout", "absolute_cinema"] + _fid["main_idle"]
_m = aa.AnimMap.build(_real, {"param": "Luna/Anim", "anims": [{"name": n, "number": i + 1, "seconds": 3.0, "loop": n == "main_idle",
                                                              "mode": "pose" if n.startswith(("main", "talk", "idle_")) else "emote"}
                                                             for i, n in enumerate(_names)]})
assert [g.name for g in _m.talk["main_idle"]] == _talk["main_idle"] and _m.talk_moods["talk_point"] == set(_moods["talk_point"])
assert [g.name for g in _m.fidgets["main_idle"]] == _fid["main_idle"]
assert [g.name for g in _m.moods["smug"]["fidgets"]] == ["idle_peace"] and "idles" not in _m.moods["smug"], "this build holds no smug idle"
assert {a: _m.actions[a].name for a in ("clap", "giggle", "pout", "absolute_cinema")} == {
    "clap": "luna_clap", "giggle": "giggle", "pout": "pout", "absolute_cinema": "absolute_cinema"}
print("her wave, clap, emotes, talking gestures and fidgets in the avatar file OK")

print("\nALL AVATAR ANIMATION CHECKS PASSED")
