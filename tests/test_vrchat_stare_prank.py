"""The walk-up stare (platforms/vrchat/stare_prank.py): now and then she walks right up to someone,
leans in, stares without a word, and steps back.

Part 1: the rules (pure). Part 2: the wiring: when the goal is offered, the off switch, no words.
Part 3: the whole prank through her REAL perception loop, walking controller, personal space, stay_close
and avatar animations in the geometric room of test_vrchat_personal_space.py, measured in metres.
No VRChat, no OSC, no network.
"""
import asyncio
import contextlib
import io
import os
import random
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import luna  # noqa: E402,F401  (loads the owner's .env: the keys under test are set AFTER this)
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat import avatar_anims, lean_stare, skills as sk, stare_prank as sp  # noqa: E402

for key in ("VRCHAT_STARE_PRANK", "VRCHAT_STARE_PRANK_GAP_S", "VRCHAT_STARE_PRANK_HOLD_S", "VRCHAT_LEAN_STARE",
            "VRCHAT_LEAN_STARE_GAP_S", "VRCHAT_LEAN_STARE_CHANCE", "VRCHAT_WILL_LLM", "VRCHAT_STAY_ENGAGED",
            "VRCHAT_PERSONAL_SPACE", "VRCHAT_STAY_CLOSE", "VRCHAT_HEAD_RADAR", "VRCHAT_AVATAR_IDLE"):
    os.environ.pop(key, None)
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
_out = print

T0 = 1000.0
ANN, BEN, CAT = sp.Seen(1, 0.5), sp.Seen(2, 0.4), sp.Seen(3, 0.3)
FINE = dict(people=(ANN,), others=1, to_her_ago_s=300.0, voice_ago_s=300.0, can_lean=True)

# ── 1a. only when ... ─────────────────────────────────────────────────────────────────────────
assert sp.why_not(sp.Room(**FINE)) is None
for change in (dict(speaking=True), dict(game=True), dict(seated=True), dict(can_lean=False), dict(people=()),
               dict(others=0), dict(to_her_ago_s=sp.QUIET_S - 1), dict(voice_ago_s=1.0),
               dict(people=(sp.Seen(1, sp.REACH_HR - 0.05),)), dict(head_m=sp.TOO_CLOSE_M - 0.1)):
    assert sp.why_not(sp.Room(**{**FINE, **change})), change
_out("only-when rules OK")

# ── 1b. the gap ───────────────────────────────────────────────────────────────────────────────
p = sp.Pranks(rng=random.Random(1))
assert p.due(T0)
p.start(T0, ANN)
assert not p.due(T0 + 239) and p.due(T0 + 241)
os.environ["VRCHAT_STARE_PRANK_GAP_S"] = "20"
assert p.due(T0 + 21)
os.environ["VRCHAT_STARE_PRANK_GAP_S"] = "often"
assert sp.gap_s() == 240.0
os.environ.pop("VRCHAT_STARE_PRANK_GAP_S")
_out("gap OK")

# ── 1c. who ───────────────────────────────────────────────────────────────────────────────────
p = sp.Pranks(rng=random.Random(2))
assert p.choose(()) is None
for _ in range(5):                                   # one person: them again is fine
    assert p.choose((ANN,)) is ANN
    p.start(T0, ANN)
picked = []
for _ in range(60):
    who = p.choose((ANN, BEN, CAT))
    p.start(T0, who)
    picked.append(who.id)
assert all(a != b for a, b in zip(picked, picked[1:])) and picked[0] != ANN.id, "the same person twice in a row"
assert set(picked) == {1, 2, 3}, "anyone in view gets their turn"
assert p.choose((sp.Seen(9, 0.05), BEN)) is BEN, "someone out of reach is not walked to"
_out("target choice OK")

# ── 1d. the phases ────────────────────────────────────────────────────────────────────────────
SEEN = sp.View(size=0.4)
NEAR = sp.View(size=0.95, close=True, metres=0.95)


def staring(**kw):
    r = sp.Run(ANN, T0)
    r.step(T0 + 1.0, sp.View(size=0.6, walking=True))
    assert r.step(T0 + 2.0, NEAR) == sp.STARE
    r.leaning(T0 + 2.0, **kw)
    return r


r = sp.Run(ANN, T0)
assert r.phase == sp.APPROACH and r.step(T0 + 0.1, SEEN) == sp.APPROACH
assert r.step(T0 + 1.0, sp.View(size=0.95, close=True, walking=True)) == sp.APPROACH, "not while she still walks"

# hold: the bend down is not counted, and the clip's own straightening up is played, not cut
assert sp.hold_s() == 4.0
r = staring(lean_s=7.0)
assert r.step(T0 + 2.0 + 6.9, NEAR) == sp.STARE and r.step(T0 + 2.0 + 7.05, NEAR) == sp.BACK, "7 s clip: played to its end"
r = staring(lean_s=30.0)
assert r.step(T0 + 2.0 + sp.LEAN_IN_S + 3.9, NEAR) == sp.STARE and r.step(T0 + 2.0 + sp.LEAN_IN_S + 4.1, NEAR) == sp.BACK
os.environ["VRCHAT_STARE_PRANK_HOLD_S"] = "2"
r = staring(lean_s=7.0)
assert r.step(T0 + 2.0 + sp.LEAN_IN_S + 2.1, NEAR) == sp.BACK, "a short hold ends the clip early"
os.environ["VRCHAT_STARE_PRANK_HOLD_S"] = "999"
assert sp.hold_s() == sp.HOLD_MAX_S, "it can never become cornering someone"
os.environ.pop("VRCHAT_STARE_PRANK_HOLD_S")
assert r.step(T0 + 6.0, NEAR) == sp.BACK and r.step(T0 + 6.5, sp.View(size=0.7, backed=True)) == sp.DONE and r.over
r = staring(lean_s=7.0)
r.step(T0 + 9.1, NEAR)
assert r.step(T0 + 9.1 + sp.BACK_MAX_S + 0.1, NEAR) == sp.DONE, "a step back that never ends does not hold her"
_out("phases and hold time OK")


# ── 1e. giving up ─────────────────────────────────────────────────────────────────────────────
def ends(run, views):
    for t, v in views:
        run.step(T0 + t, v)
        if run.over:
            return t, run.why
    return None, ""


t, why = ends(sp.Run(ANN, T0), [(k / 10, sp.View(size=0.4, walking=True)) for k in range(120)])
assert t is not None and 7.9 <= t <= 8.2 and "long" in why, (t, why)
t, why = ends(sp.Run(ANN, T0), [(0.5, SEEN), (1.0, sp.View(size=0.4, seen_ago_s=0.6)), (2.0, sp.View(size=0.4, seen_ago_s=1.6))])
assert t == 2.0 and "sight" in why, (t, why)
t, why = ends(sp.Run(ANN, T0), [(k / 10, sp.View(size=0.5 if k < 10 else 0.3, walking=True)) for k in range(60)])
assert t is not None and t < 3.0 and "walked away" in why, (t, why)
t, why = ends(sp.Run(ANN, T0), [(k / 10, sp.View(size=0.2 if k in (10, 11) else 0.5, walking=True)) for k in range(60)])
assert t is None, "a flicker of the detector is not walking away"
t, why = ends(staring(lean_s=7.0), [(2.0 + k / 10, sp.View(size=0.3, metres=2.2)) for k in range(1, 40)])
assert t is not None and t < 4.0 and "walked away" in why, "they left while she stared: no going after them"
t, why = ends(staring(lean_s=7.0), [(3.0, sp.View(size=0.9, seen_ago_s=1.5, metres=0.8)), (5.0, sp.View(size=0.9, seen_ago_s=3.0, metres=0.8))])
assert t is None, "her eyes blink so close up; her head sensors still have them"
t, why = ends(staring(lean_s=7.0), [(5.0, sp.View(size=0.9, seen_ago_s=3.0))])
assert t == 5.0
for phase_run in (sp.Run(ANN, T0), staring(lean_s=7.0)):
    for v in (sp.View(size=0.9, spoken=True), sp.View(size=0.9, blocked="she sits down")):
        run = sp.Run(ANN, T0) if phase_run.phase == sp.APPROACH else staring(lean_s=7.0)
        assert run.step(T0 + 2.5, v) == sp.ABORTED and run.why
r = sp.Run(ANN, T0)
assert r.step(T0 + 1, sp.View(size=0.95, close=True, metres=sp.TOO_CLOSE_M - 0.1)) == sp.ABORTED, "they came to her: no headbutt"
_out("gives up OK")

# ── 1f. the gap shared with the in-place lean ─────────────────────────────────────────────────
NOTES = {"anims": {"param": "Luna/Anim", "actions": {"lean_stare": "lean_stare"}}}
TABLE = {"param": "Luna/Anim", "anims": [{"name": "lean_stare", "number": 16, "seconds": 7, "loop": False, "mode": "emote"}]}


def make_anims(notes=NOTES, sent=None):
    a = avatar_anims.AvatarAnims(lambda n, v: sent.append(v) if sent is not None else None)
    a.use(avatar_anims.AnimMap.build(notes, TABLE), True)
    return a


mono = [500.0]
ls = lean_stare.LeanStare(clock=lambda: mono[0], rng=types.SimpleNamespace(random=lambda: 0.0))
assert ls.since_s() > 1e6
ls.note()
mono[0] += lean_stare.gap_s() - 1
assert ls.swap("cutesy_idle", make_anims(), 1.0) == "cutesy_idle", "a prank counts for the in-place lean's gap"
mono[0] += 2
assert ls.swap("cutesy_idle", make_anims(), 1.0) == "lean_stare" and ls.since_s() == 0.0
assert sp.why_not(sp.Room(**{**FINE, "leaned_ago_s": 5.0})), "nor a prank right after an in-place lean"
_out("shared gap OK")


# ── 2. the wiring ─────────────────────────────────────────────────────────────────────────────
def body(now, notes=NOTES, tracks=((1, 0.5),), mode="roam"):
    b = object.__new__(vl.LunaInVRChat)
    b._last_join, b.games, b.is_seated, b.speaking, b.busy = ("", 0.0), None, False, False, False
    b.events = types.SimpleNamespace(empty=lambda: True)
    b.autonomy_enabled, b.last_activity, b._recent_goals, b._will_spoke_ts = True, now - 300, [], 0.0
    b._last_person_seen_ts, b.last_user_activity = now - 0.1, now - 300
    b.osc = types.SimpleNamespace(anims=make_anims(notes), stop_drive=lambda: None)
    b.world = types.SimpleNamespace(snapshot=lambda: {"mode": mode, "players": ["Kai"]}, wrong_account=lambda: False,
                                    record_action=lambda a: None)
    b.person_tracker = types.SimpleNamespace(locked_id=1, tracks=[
        types.SimpleNamespace(id=i, box=(100, 0, 200, 360 * hr), last_seen=now - 0.1, hits=5, seen_now=True) for i, hr in tracks])
    b._view_h = 360.0
    return b


lean_stare._default._last = None
now = vl.time.time()
assert "stare_prank" in body(now)._allowed_skills("roam", now)
assert "stare_prank" not in body(now)._allowed_skills("chill", now), "told to stay put: she stays put"
assert body(now)._allowed_skills("follow", now) == []
none = {"anims": {"param": "Luna/Anim", "actions": {}}}
assert "stare_prank" not in body(now, none)._allowed_skills("roam", now), "an avatar without the animation"
os.environ["VRCHAT_AVATAR_ANIMS"] = "false"
assert "stare_prank" not in body(now)._allowed_skills("roam", now), "avatar animations are off"
os.environ["VRCHAT_AVATAR_ANIMS"] = "true"
assert "stare_prank" not in body(now, tracks=())._allowed_skills("roam", now), "nobody in view"
for name, value in (("speaking", True), ("is_seated", True), ("last_user_activity", now - 5),
                    ("games", types.SimpleNamespace(active=True, may_offer=lambda n: False))):
    b = body(now)
    setattr(b, name, value)
    assert "stare_prank" not in b._allowed_skills("roam", now), name
b = body(now)
sp.of(b).start(now - 100, ANN)
assert "stare_prank" not in b._allowed_skills("roam", now), "one was 100 s ago"
_out("offered only when it fits OK")

# off: the goals are exactly the ones she had before, and nothing of it is alive in her other loops
with_it = body(now)._allowed_skills("roam", now)
os.environ["VRCHAT_STARE_PRANK"] = "false"
assert body(now)._allowed_skills("roam", now) == [n for n in with_it if n != "stare_prank"] and "stare_prank" in with_it
assert body(now, none)._allowed_skills("roam", now) == body(now)._allowed_skills("roam", now)
assert not sp.on(body(now)) and body(now)._should_follow(now) is False
b = body(now)
b.last_user_activity = now - 5
assert b._should_follow(now) is True, "following in a conversation: unchanged"
os.environ.pop("VRCHAT_STARE_PRANK")
_out("off switch OK")

assert sk.SKILLS["stare_prank"].silent and sk.SKILLS["stare_prank"].interruptible and sk.SKILLS["stare_prank"].moves
assert [n for n, s in sk.SKILLS.items() if s.silent] == ["stare_prank"]
assert sk.SKILLS["stare_prank"].timeout >= sp.APPROACH_S + sp.LEAN_IN_S + sp.HOLD_MAX_S + sp.BACK_MAX_S


# no words, also when an LLM picked the goal and wants to talk about it
async def silent():
    os.environ["VRCHAT_WILL_LLM"] = "true"
    b, queued, ran = body(now), [], []
    b.ai = types.SimpleNamespace(pick_goal=lambda ctx, ch: ("stare_prank", True), session_mood="")
    b._will_context = lambda mode, n: ""
    b.enqueue = queued.append

    async def fake(luna):
        ran.append(luna)
    keep, sk.SKILLS["stare_prank"].run = sk.SKILLS["stare_prank"].run, fake
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            assert await b._will_step() == "stare_prank"
    finally:
        sk.SKILLS["stare_prank"].run = keep
        os.environ.pop("VRCHAT_WILL_LLM")
    assert ran and not queued, "the prank is silent"


asyncio.run(silent())
_out("no words OK")

# ── 3. the whole prank in the geometric room ──────────────────────────────────────────────────
# The room, her stick and her detector are the personal-space suite's: everything above its first scenario.
_suite = Path(__file__).with_name("test_vrchat_personal_space.py")
_head, _cut, _ = _suite.read_text(encoding="utf-8").partition("# ── 1. In a conversation")
assert _cut, "test_vrchat_personal_space.py changed: this suite borrows its room"
room = types.ModuleType("room")
room.__file__ = str(_suite)
exec(compile(_head, str(_suite), "exec"), room.__dict__)
World, clock = room.World, room.clock
from platforms.vrchat import radar_face  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402

for mod in (sk, sp):                          # they live on the room's clock too
    mod.time = vl.time
sk.asyncio = types.SimpleNamespace(**{k: getattr(asyncio, k) for k in dir(asyncio) if not k.startswith("__")})


async def _wait(d=0):                         # everyone but her perception loop waits for the clock
    end = clock["t"] + d
    while clock["t"] < end:
        await room._sleep(0)
sk.asyncio.sleep = _wait
import platforms.vrchat.osc as osc_mod  # noqa: E402
osc_mod.asyncio = sk.asyncio


def prank(world, seconds=24.0, speak_at=None, talked_ago=300.0, mode="roam", last=None, **kw):
    """Runs the skill through run_skill, as her will does. speak_at: a line for her arrives then.
    last: who the prank before this one was on (place in line, by size)."""
    lean_stare._default._last = None
    keep, got = room.build, types.SimpleNamespace(anims=[], result=None, lean=None, stopped=None)

    def build(w, m, **k):
        b = keep(w, m, **k)
        b.last_user_activity = room.T0 - talked_ago
        b.is_seated, b.games, b.busy = False, None, False
        b.osc.anims = avatar_anims.AvatarAnims(
            lambda n, v: got.anims.append((round(clock["t"] - room.T0, 1), v, w.rel()[0], abs(w.v))), clock=lambda: clock["t"])
        b.osc.anims.use(avatar_anims.AnimMap.build(NOTES, TABLE), True)
        b.osc.face, b.osc.walls = None, None
        b.osc.vr_tracker.speaking = False
        b.osc._walking = types.MethodType(VRChatOSC._walking, b.osc)
        b.osc.perform = types.MethodType(VRChatOSC.perform, b.osc)
        b.radar_face = radar_face.make(b.avatar.get) if w.has_radar else None
        spoke = lambda: speak_at is not None and clock["t"] - room.T0 >= speak_at       # noqa: E731
        b.events = types.SimpleNamespace(empty=lambda: not spoke())
        return b

    async def act(b):
        if last is not None:
            sp.of(b)._last_id = sorted(b.person_tracker.tracks, key=lambda t: -t.box[3] + t.box[1])[last].id
        got.offered = sp.may_offer(b, clock["t"])
        got.result = await sk.run_skill(b, "stare_prank", b._skill_should_stop)
        got.stopped = clock["t"] - room.T0
    room.build, sk.print = build, lambda *a: got.lines.append(" ".join(map(str, a)))
    got.lines, sp.print = [], sk.print
    sk.time = types.SimpleNamespace(time=vl.time.time, monotonic=vl.time.monotonic)
    try:
        r = room.run(world, seconds, mode, act=act, **kw)
    finally:
        room.build = keep
    got.r, got.on = r, [a for a in got.anims if a[1] == 16]
    got.off = [a for a in got.anims if a[1] == 0 and got.on and a[0] > got.on[0][0]]
    assert not sp.on(r.luna) and r.luna._approach_goal is None and r.luna.osc.target[0] <= 0.0
    return got


def tell(name, g):
    _out(f"  {name:52s} " + (f"leans at {g.on[0][0]:4.1f} s from {g.on[0][2]:.2f} m for {g.off[0][0] - g.on[0][0]:.1f} s, "
                             if g.on else "no lean, ") + f"closest {g.r.closest:.2f} m, ends {g.r.end[0]:.2f} m; {g.lines[-1] if g.lines else g.result}")


for radar in (True, False):
    for dist in (4.0, 2.5, 1.6):
        for speed in (2.0, 3.4):
            for part in (None, "upper"):
                g = prank(World(dist=dist, speed=speed, has_radar=radar, part=part))
                tell(f"{part or 'whole'} box at {dist} m, {speed} m/s, {'head sensors' if radar else 'eyes only'}", g)
                assert g.r.closest >= 0.6 and g.r.least_ahead > 0.6, f"too close: {g.r.closest:.2f} m"
                if part is None:
                    assert g.offered and g.result == "done" and g.on, (g.result, g.lines)
                if g.on:
                    assert g.on[0][2] <= (1.25 if radar else 1.7), f"she stares from {g.on[0][2]:.2f} m: that is not in their face"
                    assert g.on[0][3] < 0.1, "she stands still when she leans in"
                    assert 5.0 <= g.off[0][0] - g.on[0][0] <= 7.5
                    held = [abs(f) for t, f, _ in g.r.trace if g.on[0][0] + 0.2 < t < g.off[0][0] - 0.2]
                    assert max(held) < 0.03, "no step back or forward while she stares"
                    if dist > 2.0:
                        assert g.r.end[0] >= g.on[0][2] + 0.4, f"and then she steps back: {g.r.end[0]:.2f} m"
                assert len(g.lines) == (2 if g.offered else 0), g.lines
_out("walks up, stares, steps back OK")

g = prank(World(dist=2.5, has_radar=True), talked_ago=60.0)
assert g.on and g.result == "done", "a lull in a conversation: her follow controller stays out of it"
g = prank(World(dist=2.5, has_radar=True), speak_at=2.0)
tell("spoken to on the way", g)
assert g.result == "interrupted" and g.stopped < 2.6 and not g.on and "talk" in g.lines[-1], (g.result, g.stopped, g.lines)
g = prank(World(dist=2.5, has_radar=True), speak_at=6.5)
tell("spoken to while she stares", g)
assert g.on and g.result == "interrupted" and g.off[0][0] < 7.1, (g.off, g.lines)
assert g.r.end[0] >= g.on[0][2] + 0.4, "she still gets out of their face, to answer from her normal distance"
g = prank(World(dist=2.5, has_radar=True, walk_away=lambda t: 2.5 if t > 1.8 else 0.0))
tell("they walk away as she comes", g)
assert not g.on and g.result == "done" and g.r.walked < 5.0, "no chasing"
assert not any(f > 0.03 for t, f, _ in g.r.trace if t > g.stopped + 0.6), "and she does not go after them later"
g = prank(World(dist=2.5, has_radar=True, walk_away=lambda t: 2.0 if 7.0 < t < 11.0 else 0.0))
tell("they walk away while she stares", g)
assert g.on and g.off[0][0] < 9.6 and not any(f > 0.03 for t, f, _ in g.r.trace if t > g.on[0][0]), g.lines
g = prank(World(dist=4.0, part=lambda t: "off" if t > 1.6 else None))
tell("she loses sight of them", g)
assert not g.on and g.stopped < 4.5 and "sight" in g.lines[-1], g.lines
g = prank(World(dist=1.0, has_radar=True))
tell("already face to face", g)
assert g.on and g.r.walked < 0.15 and g.r.backed < 0.2, "no walk in, so no step back"
_out("never chases, always lets go OK")


# two people: the prank before was on the one nearest to her, so this one is for the other
class Two(World):
    def __init__(self, other, **kw):
        super().__init__(has_radar=True, **kw)
        self.other = other

    def _as_other(self, fn, *a):
        keep, (self.px, self.pz) = (self.px, self.pz), self.other
        try:
            return fn(*a)
        finally:
            self.px, self.pz = keep

    def boxes(self, t):
        return super().boxes(t) + self._as_other(super().boxes, t)

    def radar(self, name):
        mine = super().radar(name)
        return mine if mine is None else max(mine, self._as_other(super().radar, name))

    def gap(self):
        return ((self.other[0] - self.x) ** 2 + (self.other[1] - self.z) ** 2) ** 0.5


w = Two(other=(1.5, 1.7), dist=3.0, side=-1.0)
near = w.gap()
g = prank(w, last=0, players=("Kai", "Ann"))
tell("two people, the further one's turn", g)
assert g.result == "done" and g.on and g.r.closest < 1.4, (g.lines, g.r.closest)
g = prank(Two(other=(1.5, 1.7), dist=3.0, side=-1.0), last=1, players=("Kai", "Ann"))
assert g.r.closest > 1.8, "and otherwise she goes to the near one"

# someone she passes on the way stands right in front of her: that is not her target's face
g = prank(Two(other=(-0.25, 1.4), dist=3.6, side=0.9), last=0, players=("Kai", "Ann"))
tell("two people, one of them in the way", g)
assert g.r.world.gap() > 0.5 and (not g.on or g.on[0][2] < 1.4), (g.lines, g.on)
_out("several people OK")

# while one runs, her other loops leave it alone
from platforms.vrchat import solo_talk  # noqa: E402
from platforms.vrchat.group_talk import GroupTalk  # noqa: E402
b = body(now)
b.last_user_activity, b.thinking = now - 5, False
b.world.snapshot = lambda: {"mode": "roam", "players": ["Kai"]}
b.events.qsize = lambda: 0
assert solo_talk._blocked(b, now, 0.0, False) is None and b._should_follow(now)
b._stare_run = sp.Run(ANN, now)
assert "silent" in solo_talk._blocked(b, now, 0.0, False), "no idle line of her own in the middle of it"
assert not b._should_follow(now) and "stare_prank" not in b._allowed_skills("roam", now)


def group_tick(held, running):
    sent = []
    focus = types.SimpleNamespace(key="kai", name="Kai", held=held, why="with", place=types.SimpleNamespace(kind="seen", track_id=7))
    g = object.__new__(GroupTalk)
    g.luna = types.SimpleNamespace(speaking=False, _stare_run=running, group_gaze=types.SimpleNamespace(
        home_id=1, answering=False, hold_until=0.0, attend=lambda *a: sent.append(a)))
    g.attention, g._with, g._turning = types.SimpleNamespace(tick=lambda *a, **k: focus), "kai", False
    g._tick(now)
    return bool(sent)


assert group_tick(False, None) and group_tick(True, b._stare_run) and not group_tick(False, b._stare_run), \
    "her eyes stay on the target, unless somebody talks to her"


async def idle_gestures(run):
    b, did = body(now), []
    b._stare_run = run

    async def perform(action):
        did.append(action)
    b.osc.perform = perform
    keep, vl.asyncio.sleep, left = vl.asyncio.sleep, None, [3]

    async def quick(_d):
        left[0] -= 1
        if left[0] < 0:
            raise asyncio.CancelledError
    vl.asyncio.sleep, vl.time = quick, types.SimpleNamespace(time=lambda: now)
    try:
        await b.body_loop()
    except asyncio.CancelledError:
        pass
    finally:
        vl.asyncio.sleep = keep
    return did


assert len(asyncio.run(idle_gestures(None))) == 3 and not asyncio.run(idle_gestures(sp.Run(ANN, now)))
_out("her other loops wait OK")

_out("\nALL STARE PRANK CHECKS PASSED")
