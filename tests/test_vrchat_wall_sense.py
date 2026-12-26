"""Her wall rays (platforms/vrchat/wall_sense.py): four rays on her avatar say how far the world is in
front of her. Sensing is on whenever the avatar has them; steering only with VRCHAT_WALLS=true. A ray that
reads nonsense is not obeyed, and nothing here can hold her still for long. No VRChat, no OSC."""
import asyncio
import os
import random
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from luna import console_view  # noqa: E402
from platforms.vrchat import wall_sense as ws  # noqa: E402
from platforms.vrchat.avatar_profile import LUNA_AVATAR_ID, load_avatar_data, luna_params  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402

os.environ.pop("VRCHAT_WALLS", None)        # after the imports: importing luna loads the owner's .env
os.environ.pop("VRCHAT_AVATAR_ANIMS", None)

F, L, R, D = "Wall/F_Ratio", "Wall/L_Ratio", "Wall/R_Ratio", "Wall/D_Ratio"
NOTES = {"walls": {"rays": {"F": {"param": F, "max_m": 3.0, "deg": 0}, "L": {"param": L, "max_m": 3.0, "deg": -40},
                            "R": {"param": R, "max_m": 3.0, "deg": 40},
                            "D": {"param": D, "max_m": 2.0, "floor_m": 1.0}, "_note": "x"}}}

# ── the avatar file ────────────────────────────────────────────────────────
assert ws.steering() is False, "steering is off until it has been seen live"
rays = ws.rays_from(NOTES)
assert set(rays) == {"F", "L", "R", "D"} and rays["L"].deg == -40 and rays["D"].floor_m == 1.0 and rays["F"].max_m == 3.0
assert ws.rays_from(None) == {} and ws.rays_from({"walls": "x"}) == {} and ws.rays_from({"walls": {"rays": {"F": {"max_m": 3}}}}) == {}
assert ws.params(NOTES) == [F, L, R, D] and ws.params({}) == []
real = load_avatar_data(LUNA_AVATAR_ID)
assert set(ws.rays_from(real)) == {"F", "L", "R", "D"}, "her own avatar has the four rays"
assert all(p in luna_params(real)[1] for p in ws.params(real)), "VRChat's saved list is checked for them (ConfigWatch)"
print("avatar file OK")


def make(values=None, speed=0.0, seed=3):
    world = dict(values or {})
    body = types.SimpleNamespace(speed=speed)
    w = ws.WallSense(read=world.get, speed=lambda: body.speed, rng=random.Random(seed))
    w.use(rays)
    return w, world, body


# ── reading: metres, and nonsense is nobody's wall ─────────────────────────
w, world, body = make({F: 0.1, L: 0.8, R: 1.0})
w.update(10.0)
assert abs(w.metres("F") - 0.3) < 1e-6 and abs(w.metres("L") - 2.4) < 1e-6
assert w.metres("R") == 3.0, "1 = nothing hit: clear to the end of the ray"
assert w.metres("D") is None, "a ray that never reported is unknown, not a wall"
for junk in (0.0, 0.02, -0.5, 1.4, "x", None, float("nan")):
    world[F] = junk
    w.update(10.1)
    assert w.metres("F") is None, f"{junk!r} is nonsense (a wall inside her own body, or no number)"
assert w.metres("Z") is None
print("reading OK")

# ── steering off: she walks exactly as before, whatever the rays say ───────
w, world, body = make({F: 0.05, L: 0.1, R: 0.1, D: 1.0})
w.update(10.0)
assert w.gate(0.8, 10.0) == 0.8 and w.gate(-0.5, 10.0) == -0.5 and w.turn_instead(10.0) == 0.0 and w.wander_side() == 0.0
assert w.blocked(10.0) == "wall", "sensing itself is on"

# ── steering on ────────────────────────────────────────────────────────────
os.environ["VRCHAT_WALLS"] = "true"
assert ws.steering() is True
w, world, body = make({F: 0.1, L: 0.8, R: 0.2})        # a wall 0.3 m ahead, room on her left
assert w.gate(0.8, 10.0) == 0.0, "no step into a wall closer than half a metre"
assert w.gate(-0.6, 10.0) == -0.6, "backing away is never stopped"
assert w.gate(0.0, 10.0) == 0.0
assert w.turn_instead(10.0) == -ws.TURN_DEG, "she turns to the freer side instead: left"
world.update({L: 0.2, R: 0.8})
assert w.turn_instead(10.3) == ws.TURN_DEG and w.wander_side() == 1.0
world.update({L: 0.5, R: 0.52})
assert abs(w.turn_instead(10.6)) == ws.TURN_DEG and w.open_side() == 0.0, "no freer side: either way, but she turns"
world[F] = 0.25                                          # 0.75 m: she slows down
slowed = w.gate(0.8, 11.0)
assert 0.0 < slowed < 0.8, slowed
world[F] = 1.0
assert w.gate(0.8, 11.3) == 0.8 and w.turn_instead(11.3) == 0.0, "nothing ahead: full stride"
world[F] = 0.5
assert w.gate(0.8, 11.6) == 0.8, "1.5 m away is not her business yet"
# one side unknown: away from the wall she does know about
w, world, body = make({F: 0.1, R: 0.15})
assert w.turn_instead(10.0) == -ws.TURN_DEG
print("stop, slow and turn OK")

# ── she must never freeze: nonsense readings are not obeyed ────────────────
for junk in ({}, {F: 0.0}, {F: 0.0, L: 0.0, R: 0.0, D: 0.0}, {F: "x"}, {F: 7.0}):
    w, world, body = make(junk)
    for i in range(50):
        assert w.gate(0.8, 10.0 + i * 0.2) == 0.8, junk
    assert w.turn_instead(21.0) == 0.0 and w.blocked(21.0) == ""
# a wall she keeps being pushed at: she stands at most MAX_BLOCK_S, then is let through for a while
w, world, body = make({F: 0.1})
t, stood = 10.0, 0.0
while w.gate(0.8, t) == 0.0:
    t += 0.1
    stood += 0.1
    assert stood < ws.MAX_BLOCK_S + 1.0, "held too long"
assert stood > ws.MAX_BLOCK_S - 0.5
assert w.gate(0.8, t + ws.FREE_S - 0.5) == 0.8
assert any("let" in line for line in w.news()), "and the console says so"
# when she stops pushing, the count starts again
w, world, body = make({F: 0.1})
for i in range(60):
    assert w.gate(0.8, 10.0 + i * 0.1) == 0.0
w.gate(0.0, 16.0)
for i in range(60):
    assert w.gate(0.8, 16.1 + i * 0.1) == 0.0
# a ray whose number never changes while she walks is lying
w, world, body = make({F: 0.3, L: 1.0, R: 1.0}, speed=1.0)      # "0.9 m" for ever
t = 10.0
for _ in range(int((ws.LIE_WALK_S + 1.0) / 0.1)):
    w.gate(0.8, t)
    w.update(t)
    t += 0.1
assert w.metres("F") is None and w.gate(0.8, t) == 0.8, "distrusted, not obeyed"
assert any("front" in line and "ignor" in line for line in w.news())
world[F] = 0.1
w.update(t + 1.0)
assert w.metres("F") is None, "for a while, even when it moves again"
w.update(t + ws.DISTRUST_S + 1.0)
assert w.metres("F") is not None
# standing still next to a wall is not lying
w, world, body = make({F: 0.3}, speed=0.0)
for i in range(100):
    w.gate(0.8, 10.0 + i * 0.1)
    w.update(10.0 + i * 0.1)
assert w.metres("F") is not None
print("never frozen OK")

# ── the floor ray: a drop is floor that was there a moment ago and now is not ─
w, world, body = make({F: 1.0, D: 1.0})                  # the floor ray has only ever seen nothing
w.update(10.0)
assert w.blocked(10.0) == "" and w.gate(0.8, 10.0) == 0.8, "no floor ever seen: no drop to speak of"
world[D] = 0.5                                           # level floor: 1.0 m along the ray
w.update(11.0)
assert not w.drop() and w.gate(0.8, 11.0) == 0.8
world[D] = 0.65                                          # 0.3 m further: a stair down, she walks it
w.update(11.5)
assert not w.drop() and w.gate(0.8, 11.5) == 0.8
world[D] = 0.5
w.update(12.0)
world[D] = 1.0                                           # gone: an edge
w.update(12.4)
assert w.drop() and w.blocked(12.4) == "drop" and w.gate(0.8, 12.4) == 0.0
w.update(20.0)
assert w.drop(), "the edge is still there while she stands at it"
world[D] = 0.5
w.update(20.5)
assert not w.drop() and w.gate(0.8, 20.5) == 0.8
world[D] = 0.3                                           # 0.6 m: something low in front of her feet
w.update(21.0)
assert w.step() and w.gate(0.8, 21.0) == 0.8, "a step is only told, it does not stop her"
print("floor ray OK")

# ── console lines: tagged [walls], few, and filed as detail ────────────────
w, world, body = make({F: 1.0, L: 1.0, R: 1.0, D: 0.5})
w.update(10.0)
first = w.news()
assert len(first) == 1 and first[0].startswith("[walls]") and "VRCHAT_WALLS" in first[0], first
assert console_view.kind(first[0]) == "detail"
for i in range(40):                                       # nothing changes: nothing more is said
    w.update(10.0 + i * 0.2)
assert w.news() == []
world.update({F: 0.12, L: 0.7, R: 0.2})
w.update(19.0)
said = w.news()
assert len(said) == 1 and "0.4 m" in said[0] and "left" in said[0], said
for i in range(40):                                       # a jittering reading is not forty lines
    world[F] = 0.12 + 0.01 * (i % 2)
    w.update(19.2 + i * 0.2)
assert len(w.news()) <= 2
os.environ["VRCHAT_WALLS"] = "false"
w2, world2, _ = make({F: 0.1})
w2.update(10.0)
assert "off" in w2.news()[0].lower()
os.environ["VRCHAT_WALLS"] = "true"
print("console lines OK")

# ── in her body: the forward gate is chained, a forward step turns instead ─
calls = []


def make_osc():
    osc = object.__new__(VRChatOSC)
    osc.use_vr = False
    osc.drive_state = (0.0, 0.0)
    osc._move_lock = asyncio.Lock()
    osc.anims = None
    osc.face = osc.hands = None
    osc.vr_tracker = types.SimpleNamespace(speaking=False, HOLD_POSES=frozenset(), trigger_pose=lambda a, duration=2.8: None)

    async def turn(speed=0.5, duration=0.6):
        calls.append(("turn", speed > 0))

    async def move(vertical=0.0, horizontal=0.0, duration=1.0, run=False):
        calls.append(("move", vertical))

    osc.turn, osc.move = turn, move
    return osc


real_sleep = asyncio.sleep


async def no_sleep(_s):
    await real_sleep(0)

world = {F: 0.1, L: 0.2, R: 0.9}
luna = types.SimpleNamespace(osc=make_osc(), avatar=types.SimpleNamespace(get=world.get, speed=lambda: 0.0))
luna.osc.forward_gate = lambda f, now, by_sight=True: min(f, 0.5)     # personal_space's gate was there first
walls = ws.attach(luna)
walls.use(rays)
assert luna.osc.walls is walls
world[F] = 1.0
assert luna.osc._gated(0.8, True) == 0.5, "the older gate still has its say"
world[F] = 0.1
assert luna.osc._gated(0.8, True) == 0.0, "and the wall has the last word"
luna.osc.forward_gate = None
walls = ws.attach(luna)
walls.use(rays)
assert luna.osc._gated(0.8, False) == 0.0, "with no older gate too"

import platforms.vrchat.osc as osc_mod  # noqa: E402
osc_mod.asyncio.sleep = no_sleep
try:
    asyncio.run(luna.osc.perform("walk_forward"))
    assert calls == [("turn", True)], f"a wall ahead: she turns to her free right instead of stepping ({calls})"
    del calls[:]
    world[F] = 1.0
    asyncio.run(luna.osc.perform("walk_forward"))
    assert calls and calls[0][0] == "move", calls
    del calls[:]
    for _ in range(6):                                    # wander: always toward the open side
        asyncio.run(luna.osc.perform("wander_step"))
    assert [c for c in calls if c[0] == "turn"] == [("turn", True)] * 6, calls
    assert ws.unstick_side(luna, -1.0) == 1.0, "backing off from something: turn to the open side"
    world.update({L: 0.5, R: 0.5})
    assert ws.unstick_side(luna, -1.0) == -1.0, "no open side known: as she chose before"
    os.environ["VRCHAT_WALLS"] = "false"
    world.update({F: 0.1, L: 0.2, R: 0.9})
    del calls[:]
    asyncio.run(luna.osc.perform("walk_forward"))
    assert calls and calls[0][0] == "move", "steering off: she steps as before"
    assert luna.osc._gated(0.8, False) == 0.8 and ws.unstick_side(luna, -1.0) == -1.0
    # an avatar without rays, and a body without the module at all
    walls.use({})
    os.environ["VRCHAT_WALLS"] = "true"
    assert not walls.has_sensors and luna.osc._gated(0.8, False) == 0.8 and walls.news() == []
    bare = make_osc()
    del calls[:]
    asyncio.run(bare.perform("walk_forward"))
    assert calls and calls[0][0] == "move"
    ws.tick(types.SimpleNamespace(), 1.0)                 # no walls on her: nothing, no error
finally:
    osc_mod.asyncio.sleep = real_sleep
    os.environ.pop("VRCHAT_WALLS", None)
print("in her body OK")

print("\nALL WALL SENSE CHECKS PASSED")
