"""Talking with two or three people (no VRChat): the real tracker, group gaze, eye contact, circle
and attention lock wired together by group_talk.py, fed by a simulated detector.

Part 1 checks the wiring. Part 2 replays five minutes of conversation with 2 and 3 people standing
110 to 150 px apart in her view, a detector that keeps losing them, nametags read half the time,
speakers taking turns and one guest her voice-id can never name, and compares the old rule
(face_speaker + group gaze as they were) with the new one.
"""
import asyncio
import contextlib
import io
import os
import random
import statistics

import numpy as np
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import attention, group_talk, people, radar_face  # noqa: E402
import platforms.vrchat.vrchat_luna as vl  # noqa: E402  (loads the owner's .env: defaults are set after it)
import platforms.vrchat.vr_tracker as vt  # noqa: E402

for key in ("VRCHAT_GROUP_TALK", "VRCHAT_EYE_STRICT", "VRCHAT_ATTENTION_DWELL_S", "VRCHAT_ATTENTION_COOLDOWN_S",
            "VRCHAT_EAR_SIDE", "VRCHAT_KAI_BY_VOICE"):
    os.environ.pop(key, None)
from platforms.vrchat.eye_contact import EyeContact  # noqa: E402
from platforms.vrchat.group_gaze import GroupGaze  # noqa: E402
from platforms.vrchat.head_radar import Fix  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402

W, H, DT = 640, 360, 0.2
UNKNOWN = "Someone nearby"
ACCOUNT = "DumAlcoholicPa3"          # Kai's VRChat account: his nametag says this, her logs say "Kai"


class World:
    main_account = ACCOUNT

    def __init__(self, guests, kai=True):
        self.guests, self.kai = list(guests), kai

    def snapshot(self):
        return {"players": sorted(self.guests + ([ACCOUNT] if self.kai else [])), "mode": "roam"}

    def other_players(self):
        return list(self.guests)

    def is_host_account(self, name):
        return (name or "").lower() in (ACCOUNT.lower(), "kai")

    def is_host_player(self, name):          # a name from VRChat itself: his account, not anyone called "Kai"
        return (name or "").lower() == ACCOUNT.lower() or ((name or "").lower() == "kai" and not self.kai)

    def display_name(self, name):            # as the real one: for the model, without account tags
        return "Kai" if self.is_host_account(name) else people.call_name(name)

    def is_self(self, name):
        return name == "Luna"

    def wrong_account(self):
        return False


class Body:
    """Her tracker, eyes and group code, without VRChat: what vrchat_luna.py holds."""

    def __init__(self, guests, seed=0, strict=True, group=True, kai=True):
        os.environ["VRCHAT_EYE_STRICT"] = "true" if strict else "false"
        os.environ["VRCHAT_GROUP_TALK"] = "true" if group else "false"
        self.rng = random.Random(seed)
        self.person_tracker = PersonTracker()
        self.group_gaze = GroupGaze(self.person_tracker, self.rng.random)
        self.eye_contact = EyeContact(self.person_tracker, self.group_gaze)
        self.world = World(guests, kai)
        self.speaking, self.use_vr, self._approach_goal = False, False, None
        self.fix, self.turns = None, []
        self.radar_face = types.SimpleNamespace(read=lambda: self.fix, steering=lambda: False)
        self.glances = []
        tracker = types.SimpleNamespace(glance_to=lambda deg, secs=1.2: self.glances.append(deg), head_yaw=lambda: 0.0)
        self.osc = types.SimpleNamespace(_move_lock=types.SimpleNamespace(locked=lambda: False), turn=self._turn,
                                         vr_tracker=tracker)
        self.group = group_talk.make(self, ear_path=None)     # no file: her ears start from nothing here
        os.environ.pop("VRCHAT_EYE_STRICT"), os.environ.pop("VRCHAT_GROUP_TALK")
        self.t, self.out, self.boxes = 0.0, io.StringIO(), []

    async def _turn(self, speed, duration):
        self.turns.append((self.t, speed, duration))

    def frame(self, boxes, turning=False):
        """One perception frame, in the order vrchat_luna.py runs it. Returns the track her eyes are on."""
        pt, gg, ec = self.person_tracker, self.group_gaze, self.eye_contact
        with contextlib.redirect_stdout(self.out):
            pt.update(boxes, self.t, W, turning=turning)
            ec.reacquire(self.t, W, one_on_one=len(self.world.snapshot()["players"]) == 1, turning=turning)
            if self.group is not None:
                self.group.frame(self.t, W, H, 0.0, turning)
            target = gg.target(self.t, W, H, speaking=self.speaking)
            ec.note(self.t, W)
        self.t = round(self.t + DT, 6)
        return target

    def face(self, user, role="addressed", named=False, offset_x=None, since=None):
        with contextlib.redirect_stdout(self.out):
            return asyncio.run(self.group.face(user, offset_x, role, named, since, now=self.t))

    def voice(self, left, right, secs=1.2):
        """A second of quiet, then a voice this loud in her left / right ear, while she keeps looking
        at `self.boxes`. Returns when the voice ended."""
        rng, n = np.random.default_rng(int(self.t * 10)), 480
        for _ in range(5):
            self.frame(self.boxes)
        for _ in range(int(round(secs / DT))):
            for k in range(int(DT * 100)):
                mono = rng.standard_normal(n)
                pcm = np.empty(n * 2, dtype=np.int16)
                pcm[0::2] = np.clip(mono * left * 32767, -32767, 32767).astype(np.int16)
                pcm[1::2] = np.clip(mono * right * 32767, -32767, 32767).astype(np.int16)
                self.group.ear(pcm, 2, self.t + k / 100.0)
            self.frame(self.boxes)
        return self.t


def box(cx, kind="on", j=0.0):
    return (cx - 45 + j, 60, cx + 45 + j, 330) if kind == "on" else (cx - 25 + j, 60, cx + 25 + j, 150)


def off(cx):
    return cx / (W / 2) - 1.0


def who_is(track, spots):
    return min(range(len(spots)), key=lambda i: abs(track.cx - spots[i]))


# ── 1. The wiring ─────────────────────────────────────────────────────────
SPOTS = [192.0, 320.0, 448.0]                      # Mika, Kai, Rob: 128 px apart
THREE = [box(x) for x in SPOTS]

# 1a. Off switch, and one-on-one: nothing here takes part
assert Body(["Mika", "Rob"], group=False).group is None, "VRCHAT_GROUP_TALK=false"
b = Body([])                                       # only Kai is in the room
for _ in range(3):
    b.frame([box(320.0)])
assert b.group is not None and not b.group.active() and b.face("Kai") is None, "one other person: the old code runs"
assert b.group_gaze.keep_home_until == 0.0 and b.group.radar_says(b.t) is None
print("off by flag, and silent one-on-one OK")

# 1b. Nametags put names on bodies (his tag says his account name: he is "Kai")
b = Body(["Mika", "Rob"])
for _ in range(3):
    b.frame(THREE)
ids = {who_is(t, SPOTS): t.id for t in b.person_tracker.tracks}
b.group.tags([("Mika", off(SPOTS[0]), 40), (ACCOUNT, off(SPOTS[1]), 40), ("Luna", 0.0, 40)], 0.0, b.t)
assert b.group.circle.ties() == {"mika": ids[0], "kai": ids[1]}
b.frame(THREE)
home0 = b.group_gaze.home_id
assert b.group.attention.current() is None, "nobody has spoken: no target"
b.group.tags([("Kai", off(SPOTS[2]), 40)], 0.0, b.t)     # a stranger whose name tag reads "Kai": not HIS body
assert b.group.circle.ties()["kai"] == ids[1]

# 1c. Kai speaks to her: her eyes go to HIS body at once, and stay there while she answers
assert b.face("Kai") is True
assert b.frame(THREE).id == ids[1] and b.group_gaze.home_id == ids[1]
assert "with Kai" in b.out.getvalue()
b.face("Kai", role="answering")
b.speaking = True
for k in range(15):                                 # 3 s of her answer: Mika calls her name, Kai's box drops out
    if k == 3:
        b.face("Mika", named=True)
    seen = b.frame([THREE[0], THREE[2]] if 5 <= k < 12 else THREE)
    assert b.group.attention.current().name == "Kai", "locked while she speaks"
    assert seen is None or seen.id == ids[1], "her eyes never go to a neighbour while his box is out"
b.speaking = False
b.group_gaze.reply_done(b.t)
for _ in range(8):
    seen = b.frame(THREE)
assert b.group.attention.current().name == "Mika" and seen.id == ids[0], "then to Mika, who called her"
print("names on bodies; eyes on the speaker; locked through her own answer OK")

# 1d. A voice with no name and no place changes nothing
b.face(UNKNOWN, named=True)
for _ in range(15):
    b.frame(THREE)
assert b.group.attention.current().name == "Mika"
print("an unplaced voice does not move her OK")

# 1e. At rest she shares glances between the two others; the target and her body do not change
b = Body(["Mika", "Rob"], seed=4)
for _ in range(3):
    b.frame(THREE)
ids = {who_is(t, SPOTS): t.id for t in b.person_tracker.tracks}
b.group.tags([("Mika", off(SPOTS[0]), 40), (ACCOUNT, off(SPOTS[1]), 40), ("Rob", off(SPOTS[2]), 40)], 0.0, b.t)
b.face("Kai")
while b.t < 12.0:
    b.frame(THREE)
assert not b.group.attention.current().held
looks, glances = {0: 0, 1: 0, 2: 0}, []
while b.t < 132.0:
    seen = b.frame(THREE)
    looks[who_is(seen, SPOTS)] += 1
    g = b.group_gaze.glance_id
    if g is not None and (not glances or glances[-1] != g):
        glances.append(g)
    elif g is None and glances and glances[-1] is not None:
        glances.append(None)
    assert b.group.attention.current().name == "Kai" and b.group_gaze.home_id == ids[1], "a glance changes no target"
order = [g for g in glances if g is not None]
total = sum(looks.values())
assert len(order) >= 10 and all(a != c for a, c in zip(order, order[1:])), order
assert looks[0] / total > 0.08 and looks[2] / total > 0.08 and looks[1] / total > 0.5, looks
assert not b.turns, "glances are head and eyes only"
print(f"at rest: {len(order)} glances in 2 min, taking turns "
      f"(Mika {looks[0] / total:.0%}, Kai {looks[1] / total:.0%}, Rob {looks[2] / total:.0%} of her looking) OK")

# 1f. Her head sensors: the nearest head turns her only when it is her target's
b = Body(["Mika"])
TWO = [box(260.0), box(400.0)]
for _ in range(3):
    b.frame(TWO)
ids2 = sorted(b.person_tracker.tracks, key=lambda t: t.cx)
b.group.tags([("Mika", off(260.0), 40)], 0.0, b.t)
b.fix = Fix(right=0.0, up=0.0, forward=0.0, distance=0.9, yaw_deg=-105.0, pitch_deg=-5.0,
            head_radius=0.1, error=0.0, sensors=6, sure=True)
b.frame([TWO[0]])                                   # Mika in view; the other box was scenery and is gone
b.frame([TWO[0]])
assert b.group.radar_says(b.t) is None, "nobody has her attention: the old rule decides"
assert b.face("Kai") is False                        # his microphone: it is him, and he is not in her view
b.frame([TWO[0]])
f = b.group.attention.current()
assert f.name == "Kai" and f.place.kind == "radar" and b.group.radar_says(b.t) is True, f
b.face("Mika", named=True)
for _ in range(12):
    b.frame([TWO[0]])
assert b.group.attention.current().name == "Mika" and b.group.radar_says(b.t) is False, \
    "she is with Mika, in front of her: the nearer head beside her does not turn her away"
print("the radar turns her to her target, and never away from them OK")

# 1g. Her target stood somewhere she can no longer see: one turn toward that side, once
b = Body(["Mika", "Rob"])
for _ in range(3):
    b.frame(THREE)
b.group.tags([(ACCOUNT, off(SPOTS[1]), 40)], 0.0, b.t)
b.group.circle.get("Kai").bearing = 70.0             # (as if she had turned away from him since)
b.group.circle.get("Kai").seen_ts = -1e9
b.frame([THREE[0]])
assert b.face("Kai") is False and len(b.turns) == 1 and b.turns[0][1] > 0, b.turns
b.face("Kai")
assert len(b.turns) == 1, "not again for every line he says"
print("a target out of view gets one turn toward where they stood OK")

# 1h. radar_face.steer really asks: three people, her camera on a neighbour close in front of her,
#     and a head 105 degrees to her left
def steer_for(says, found=True, secs=3.0):
    """Runs radar_face.steer for a while. Returns the turn pulses it sent (speed, + = right)."""
    fix = Fix(right=0.0, up=0.0, forward=0.0, distance=0.9, yaw_deg=-105.0, pitch_deg=-5.0,
              head_radius=0.1, error=0.0, sensors=6, sure=True)
    face = radar_face.RadarFace()
    face.read = lambda: fix
    pulses = []

    async def turn(speed, duration):
        pulses.append(speed)

    tracker = types.SimpleNamespace(head_yaw=lambda: 0.0, looking_away=lambda: False, set_gaze_target=lambda *a: None)
    luna = types.SimpleNamespace(
        radar_face=face, use_vr=True, thinking=False, is_seated=False, last_user_activity=0.0, _lock_since=-10.0,
        _raw_hr=0.6, _look=None, _target_bearing=lambda: 0.0, _bg=lambda coro: coro.close(),
        osc=types.SimpleNamespace(vr_tracker=tracker, _move_lock=types.SimpleNamespace(locked=lambda: False),
                                  stop_drive=lambda: None, set_eyes=lambda **k: None, turn=turn),
        world=types.SimpleNamespace(snapshot=lambda: {"players": ["Kai", "Mika", "Rob"]}),
        group=None if says == "no group" else types.SimpleNamespace(radar_says=lambda now: says))
    orig = luna.osc.turn
    luna.osc.turn = lambda speed, duration: (pulses.append(speed), orig(speed, duration))[1]
    t = 0.0
    with contextlib.redirect_stdout(io.StringIO()):
        while t < secs:
            radar_face.steer(luna, t, found)
            t += 0.2
    return pulses


assert steer_for("no group") == [] and steer_for(None) == [], "as before: not away from someone close in front of her"
assert steer_for(True) and all(p < 0 for p in steer_for(True)), "the head is her target's: she turns left to them"
assert steer_for(None, found=False) and steer_for(False, found=False) == [], \
    "her target is someone her camera had a moment ago: the nearer head does not turn her"
print("her head sensors' turn asks the group code whose head it is OK")

# 1i. A fault in here hands her back to the old code instead of freezing her eyes
b = Body(["Mika", "Rob"])
for _ in range(3):
    b.frame(THREE)
b.group.circle.frame = None                          # (break it)
logging_off = group_talk.log.exception
group_talk.log.exception = lambda *a, **k: None
b.frame(THREE)
group_talk.log.exception = logging_off
assert not b.group.active() and b.face("Kai") is None and b.group.radar_says(b.t) is None
assert b.frame(THREE) is not None and "switched itself off" in b.out.getvalue()
print("an error in the group code switches it off, loudly, and her eyes keep working OK")

# 1j. The lines added to vrchat_luna.py itself: her real _on_heard, face_speaker, note_nametags and
#     _locate_locked, with three people in front of her
clock = {"t": 50.0}
vl.time = group_talk.time = types.SimpleNamespace(time=lambda: clock["t"], monotonic=lambda: clock["t"])
shown = {"boxes": [b_ + (0.5,) for b_ in THREE]}
vl.detect_avatars_yolo = lambda _frame: shown["boxes"]
luna = object.__new__(vl.LunaInVRChat)
luna.use_vr, luna.speaking, luna.face_speaker_enabled = False, False, True
luna._trk_last_yaw, luna._body_turn_ts, luna._approaching, luna._approach_goal = None, 0.0, False, None
luna._nametag_seen, luna._nearest_hr, queued, later = {}, None, [], []
luna.osc = types.SimpleNamespace(_move_lock=types.SimpleNamespace(locked=lambda: False), drive_state=(0.0, 0.0))
luna.world, luna.radar_face = World(["Mika", "Rob"]), None
luna.person_tracker = PersonTracker()
luna.group_gaze = GroupGaze(luna.person_tracker)
luna.eye_contact = EyeContact(luna.person_tracker, luna.group_gaze)
luna.group = group_talk.make(luna)
luna.enqueue, luna._bg = queued.append, later.append
picture = types.SimpleNamespace(size=(W, H))


def real_frame():
    with contextlib.redirect_stdout(io.StringIO()):
        got = asyncio.run(luna._locate_locked(picture, 0.0))
    clock["t"] += DT
    return got


for _ in range(3):
    real_frame()
luna.note_nametags([("Mika", off(SPOTS[0]), 40), (ACCOUNT, off(SPOTS[1]), 40)], 0.0)
assert luna.group.circle.ties().keys() == {"mika", "kai"}, "note_nametags passes the tags on"
found, ox, _oy, _hr, _new = real_frame()
assert found and abs(ox - off(SPOTS[1])) < 0.05, "nobody has spoken: she looks at the one in the middle"
luna._on_heard(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user="Mika", text="luna what is that", heard=True,
                            ttl=20.0, timing={"spoke_end": clock["t"] - 1.0}))
assert len(queued) == 1 and len(later) == 1
with contextlib.redirect_stdout(io.StringIO()):
    assert asyncio.run(later.pop()) is True, "face_speaker hands the line to the group code"
found, ox, _oy, _hr, _new = real_frame()
assert found and abs(ox - off(SPOTS[0])) < 0.05, "her look is on Mika's body"
focus = luna.group.target()
assert focus.name == "Mika" and focus.why == "addressed" and focus.place.kind == "seen"
shown["boxes"] = [b_ + (0.5,) for b_ in THREE[1:]]               # Mika's box drops out for 3 s
for _ in range(15):
    found, ox, _oy, _hr, _new = real_frame()
    assert not found, "she waits for Mika; Kai's bigger, central box does not get her eyes"
shown["boxes"] = [b_ + (0.5,) for b_ in THREE]
real_frame()
found, ox, _oy, _hr, _new = real_frame()
assert found and abs(ox - off(SPOTS[0])) < 0.05 and luna.group.target().name == "Mika"
print("the lines added to vrchat_luna.py do their job in her real perception code OK")

# 1k. A voice she cannot name: the side it came from picks the person, once her ears have earned it
LEFT, RIGHT, BOTH = (0.10, 0.02), (0.02, 0.10), (0.08, 0.08)


def circle_of_three():
    """Kai in the middle (named by his tag), Mika on her left (named), a third guest on her right (no name)."""
    b = Body(["Mika", "sea biscuit fda7"])
    for _ in range(3):
        b.frame(THREE)
    b.group.tags([("Mika", off(SPOTS[0]), 40), (ACCOUNT, off(SPOTS[1]), 40)], 0.0, b.t)
    for _ in range(10):
        b.frame(THREE)
    b.boxes = THREE
    return b, {who_is(t, SPOTS): t.id for t in b.person_tracker.tracks}


def teach(b, times=5):
    """Mika, whom she can name and see on her left, speaks: her ears hear it on the left each time."""
    for _ in range(times):
        b.face("Mika", role="heard", since=b.voice(*LEFT))


b, ids = circle_of_three()
b.face(UNKNOWN, since=b.voice(*RIGHT))
b.frame(THREE)
assert b.group.attention.current() is None and not b.glances, "her ears are not trusted yet: an unnamed voice moves nothing"
teach(b, 4)
assert not b.group.ear_check.trusted()
teach(b, 1)
assert b.group.ear_check.trusted() and "agreed with where the speaker stood" in b.out.getvalue()
b.face(UNKNOWN, since=b.voice(*RIGHT))
seen = b.frame(THREE)
f = b.group.attention.current()
assert f is not None and f.place.track_id == ids[2] and seen.id == ids[2], \
    "a voice from her right: the one body there, and her eyes go to it"
assert f.name == "sea biscuit fda7", "(the two others have names, so that body is the third guest's)"
for _ in range(12):
    b.frame(THREE)
b.face(UNKNOWN, since=b.voice(*LEFT), named=True)
for _ in range(3):
    seen = b.frame(THREE)
assert b.group.attention.current().name == "Mika" and seen.id == ids[0], "from her left: that body has a name"
b.speaking = True
b.face(UNKNOWN, since=b.voice(*RIGHT), named=True)
for _ in range(15):
    b.frame(THREE)
assert b.group.attention.current().name == "Mika", "the lock holds for unnamed voices too"
b.speaking = False
# no clear side, or two bodies on that side: nothing changes
b, ids = circle_of_three()
teach(b)
b.face(UNKNOWN, since=b.voice(*BOTH))
b.frame(THREE)
assert b.group.attention.current() is None and not b.glances
b.face(UNKNOWN, since=None)                           # a line with no time (the chat box): no side
assert b.group.attention.current() is None
# nobody she can see on that side: a glance that way with her head, no target, no body turn
b.boxes = THREE[:2]
for _ in range(40):
    b.frame(b.boxes)                                 # the guest on her right has been out of sight for 8 s
b.face(UNKNOWN, since=b.voice(*RIGHT))
assert b.group.attention.current() is None and b.glances == [group_talk.GLANCE_DEG] and not b.turns
b.face(UNKNOWN, since=b.voice(*RIGHT))
assert len(b.glances) == 1, "not again for every word"
b.t += 10.0
b.speaking = True
b.face(UNKNOWN, since=b.voice(*LEFT))
assert len(b.glances) == 1, "never while she is speaking"
# ears that are wrong half the time are never used
b, ids = circle_of_three()
for k in range(10):
    b.face("Mika", role="heard", since=b.voice(*(LEFT if k % 2 else RIGHT)))
assert not b.group.ear_check.trusted() and "not used" in b.out.getvalue()
b.face(UNKNOWN, since=b.voice(*RIGHT))
assert b.group.attention.current() is None and not b.glances
# alone with Kai, her head sensors say where he is: his own voice teaches her ears
b = Body([])
b.fix = Fix(right=0.0, up=0.0, forward=0.0, distance=1.0, yaw_deg=-60.0, pitch_deg=0.0,
            head_radius=0.1, error=0.0, sensors=6, sure=True)
b.boxes = [box(320.0)]
for _ in range(5):
    assert b.face("Kai", since=b.voice(*LEFT)) is None
assert b.group.ear_check.tested == 5 and b.group.ear_check.trusted()
# off switch
os.environ["VRCHAT_EAR_SIDE"] = "false"
b, ids = circle_of_three()
os.environ.pop("VRCHAT_EAR_SIDE")
assert b.group.ears is None
b.group.ear(np.zeros(960, dtype=np.int16), 2, b.t)
b.face(UNKNOWN, since=b.t)
assert b.group.attention.current() is None
print("an unnamed voice turns her eyes to the one person on that side, once her ears have proved themselves OK")

# 1k2. Which body is Kai's: his microphone line + the side his voice reached her from
b = Body(["Mika", "sea biscuit fda7"])
for _ in range(3):
    b.frame(THREE)
b.boxes = THREE
ids = {who_is(t, SPOTS): t.id for t in b.person_tracker.tracks}
b.group.tags([("sea biscuit fda7", off(SPOTS[2]), 40)], 0.0, b.t)       # only the guest on her right has a name
b.face("Kai", since=b.voice(*LEFT))
assert "kai" not in b.group.circle.ties(), "her ears have proved nothing yet: no claim"
for _ in range(5):
    b.face("sea biscuit fda7", role="heard", since=b.voice(*RIGHT))    # ...now they have
assert b.group.ear_check.trusted()
b.face("Kai", since=b.voice(*BOTH))
assert "kai" not in b.group.circle.ties(), "his voice from no clear side: no claim"
SPLIT = [box(120.0), box(250.0), box(448.0)]                           # two bodies on her left
b.boxes = SPLIT
for _ in range(12):
    b.frame(SPLIT)
b.face("Kai", since=b.voice(*LEFT))
assert "kai" not in b.group.circle.ties(), "two people on that side: no claim"
b = Body(["Mika", "sea biscuit fda7"])
for _ in range(3):
    b.frame(THREE)
b.boxes = THREE
ids = {who_is(t, SPOTS): t.id for t in b.person_tracker.tracks}
b.group.tags([("sea biscuit fda7", off(SPOTS[2]), 40)], 0.0, b.t)
for _ in range(5):
    b.face("sea biscuit fda7", role="heard", since=b.voice(*RIGHT))
tested = b.group.ear_check.tested
b.face("Kai", since=b.voice(0.10, 0.058))
assert "kai" not in b.group.circle.ties(), "a little louder on one side is not 'clearly from there': no claim"
assert b.face("Kai", since=b.voice(*LEFT)) is True, "his line, his voice from her left, one body there: that is him"
assert b.group.circle.ties()["kai"] == ids[0] and "the one person there is Kai" in b.out.getvalue()
assert b.frame(THREE).id == ids[0], "and her eyes are on HIS body for his line"
b.face("Kai", since=b.voice(*LEFT))
assert b.group.ear_check.tested == tested, "a body named by her ears does not get to vouch for her ears"
os.environ["VRCHAT_KAI_BY_VOICE"] = "false"
b2 = Body(["Mika", "sea biscuit fda7"])
for _ in range(3):
    b2.frame(THREE)
b2.boxes = THREE
b2.group.tags([("sea biscuit fda7", off(SPOTS[2]), 40)], 0.0, b2.t)
for _ in range(5):
    b2.face("sea biscuit fda7", role="heard", since=b2.voice(*RIGHT))
b2.face("Kai", since=b2.voice(*LEFT))
os.environ.pop("VRCHAT_KAI_BY_VOICE")
assert "kai" not in b2.group.circle.ties(), "switched off"
print("Kai's own voice says which body is his: one person on that side, proven ears, never a guess OK")

# 1l. The glance itself: her head turns that way and the gaze loop leaves it alone for the moment
pose = vt.VirtualVRPoseController(natural=False)
pose.gaze_yaw_deg = 5.0
pose.glance_to(28.0, 1.2)
assert abs(pose.gaze_yaw_deg + 23.0) < 1e-6 and pose.looking_away(), "28 degrees to her right of where she looked"
pose.glance_to(-90.0, 1.2)
assert pose.gaze_yaw_deg == 36.0, "never past what her neck can do"
src = Path(vl.__file__).read_text(encoding="utf-8")
assert 0 < src.index("self.group.ear(arr, channels, now)") < src.index("arr.reshape(-1, channels).mean(axis=1)"), \
    "her ears are fed both channels, before they are mixed into one"
print("a glance to a side is head only OK")


# ── 2. Five minutes with 2 and 3 people ───────────────────────────────────
def talk(n, gap, seed, new, secs=300.0):
    """n people around her (Kai, Mika and for n=3 a guest her voice-id cannot name), `gap` px apart.
    Every 14 s one of them speaks to her: the line is heard at +0 (they stopped speaking 1.0 s
    before: her logs show endpoint 0.45 s + speech-to-text 0.51 s), she starts on her answer at
    +2.5 and speaks from +4 to +8. Returns the measurements."""
    guests = ["Mika", "sea biscuit fda7"][: n - 1]
    b = Body(guests, seed=seed, strict=new, group=new)
    rng = random.Random(1000 + seed)
    spots = [320 - gap * (n - 1) / 2 + gap * i for i in range(n)]
    names = ["Kai"] + guests
    tag_names = [ACCOUNT] + guests
    state = [["on", 0.0] for _ in range(n)]
    tags_old: dict[str, tuple[float, float]] = {}
    turn_no, speaker, label, heard_at = -1, None, None, 0.0
    in_turn = on_speaker = 0
    turn_times, never = [], 0
    bound = wrong = 0
    first_look = None
    gg, pt = b.group_gaze, b.person_tracker

    def old_face(user, role):
        """face_speaker as it was, for a camera that does not move: where their nametag was read."""
        name = None if user.startswith(UNKNOWN) else user
        seen = tags_old.get(name.lower()) if name else None
        ox = seen[0] if seen is not None and b.t - seen[1] < 3.0 else None
        gg.look_at((name or user).lower(), ox, W, b.t, role)

    while b.t < secs:
        boxes = []
        for i, cx in enumerate(spots):
            st, until = state[i]
            if b.t >= until:
                if st == "on" and until > 0:
                    st, until = ("head" if rng.random() < 0.5 else "off"), b.t + rng.uniform(2.2, 4.5)
                else:
                    st, until = "on", b.t + rng.uniform(2.5, 5.0)
                state[i] = [st, until]
            if st != "off":
                boxes.append(box(cx, st, rng.uniform(-6, 6)))
        phase = b.t % 14.0
        if b.t >= 4.0 and int(b.t // 14.0) != turn_no and phase < DT:
            turn_no = int(b.t // 14.0)
            speaker = turn_no % n
            # Kai's microphone always says it is him; Mika's voice is named half the time; the third never
            label = names[speaker] if speaker == 0 or (speaker == 1 and rng.random() < 0.5) else UNKNOWN
            heard_at, first_look = b.t, None
            b.face(label, since=b.t - 1.0) if new else old_face(label, "addressed")
        if speaker is not None and abs(b.t - (heard_at + 2.5)) < DT / 2:
            b.face(label, role="answering") if new else old_face(label, "answering")
        if speaker is not None:
            was = b.speaking
            b.speaking = heard_at + 4.0 <= b.t < heard_at + 8.0
            if was and not b.speaking:
                gg.reply_done(b.t)
        if int(b.t / DT) % 6 == 0:                    # a nametag scan every 1.2 s reads half the tags in view
            tags = [(tag_names[i], off(spots[i]), 40) for i in range(n) if state[i][0] == "on" and rng.random() < 0.5]
            if new:
                b.group.tags(tags, 0.0, b.t)
            for name, ox, _top in tags:
                tags_old[b.world.display_name(name).lower()] = (ox, b.t)
        now = b.t
        target = b.frame(boxes)
        if speaker is not None and label != UNKNOWN and heard_at <= now < heard_at + 8.0:
            in_turn += 1
            hit = target is not None and who_is(target, spots) == speaker
            on_speaker += hit
            if hit and first_look is None:
                first_look = now - heard_at
                turn_times.append(first_look)
        if speaker is not None and label != UNKNOWN and abs(now - (heard_at + 8.0)) < DT / 2 and first_look is None:
            never += 1
        ties = b.group.circle.ties() if new else {k: v for k, v in gg.bindings.items() if k in ("kai", "mika")}
        for key, tid in ties.items():
            tr = pt.get(tid)
            if tr is not None and tr.seen_now:
                bound += 1
                wrong += names[who_is(tr, spots)].lower() != key
    turns = len(turn_times) + never
    return {"look": on_speaker / max(1, in_turn), "wrong": wrong / max(1, bound), "bound": bound,
            "t_turn": statistics.median(turn_times) if turn_times else float("nan"),
            "never": never / max(1, turns), "turns": turns,
            "switches": b.out.getvalue().count("[group] with ")}


def mean(rows, key):
    return sum(r[key] for r in rows) / len(rows)


print("\n5 minutes, speakers taking turns; from a line being heard to the end of her answer:")
for n in (2, 3):
    for gap in (112, 128, 144):
        old = [talk(n, gap, s, new=False) for s in range(4)]
        new = [talk(n, gap, s, new=True) for s in range(4)]
        print(f"  {n} people, {gap} px apart: eyes on the speaker {mean(old, 'look'):4.0%} -> {mean(new, 'look'):4.0%} of the time; "
              f"never looked at them in {mean(old, 'never'):4.0%} -> {mean(new, 'never'):4.0%} of turns; "
              f"first look after {mean(old, 't_turn'):.1f} -> {mean(new, 't_turn'):.1f} s; "
              f"name on the wrong body {mean(old, 'wrong'):5.1%} -> {mean(new, 'wrong'):5.1%}")
        assert mean(new, "look") > mean(old, "look") + 0.15, "she looks at the speaker clearly more than before"
        assert mean(new, "look") > 0.45
        assert mean(new, "wrong") < 0.01 and mean(new, "never") < 0.15
        assert all(r["bound"] > 300 for r in new), "names really were on bodies most of the time"
        assert all(r["switches"] <= r["turns"] + 2 for r in new), "one change of target a turn, no flapping"
print("with 2 and 3 people she looks at whoever is speaking to her, and names stay on their bodies OK")

print("\nALL GROUP TALK CHECKS PASSED")
