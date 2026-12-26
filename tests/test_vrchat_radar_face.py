"""She turns to face the person beside or behind her, by her head sensors (radar_face.py). No VRChat.

The sensors are simulated the way VRChat reports them (six proximity values around her head), around
a body that really turns when a turn pulse is sent, at a speed she is not told. What is checked is
where she ends up facing, which way she went round, and that she never swings back and forth.
"""
import asyncio
import math
import os
import sys
import types
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat import eye_contact, head_radar, radar_face as rf, stay_close  # noqa: E402
from platforms.vrchat.group_gaze import GroupGaze  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402
from platforms.vrchat.skills import WALK_UP, engaged_skills  # noqa: E402

_print = print
T0 = 1000.0


def sensors(bearing_deg, dist=1.2, head_yaw=0.0, up=-0.12, scale=1.0):
    """The six sensor values for a head `bearing_deg` right of her BODY's forward, `dist` metres away,
    while her own head is turned `head_yaw` degrees LEFT (the sensors sit on her head and turn with it)."""
    yaw = math.radians(bearing_deg + head_yaw)
    head = (dist * math.sin(yaw), up, dist * math.cos(yaw))
    out = {}
    for name, u in head_radar.SENSORS.items():
        d = math.dist(head, tuple(c * head_radar.ARM_M * scale for c in u)) - 0.10
        out[name] = max(0.0, 1.0 - d / (head_radar.RADIUS_M * scale))
    return out


def fix_at(bearing_deg, dist=1.2, head_yaw=0.0):
    return head_radar.locate(sensors(bearing_deg, dist, head_yaw))


# ── 1. Signs: sensors' right is her right, and a right turn is VRChatOSC.turn(speed > 0) ─────────
assert abs(fix_at(64.0).yaw_deg - 64.0) < 1.0 and abs(fix_at(-123.0).yaw_deg + 123.0) < 1.0
assert fix_at(64.0).sure and abs(fix_at(64.0, 1.2).distance - 1.2) < 0.05
assert rf.body_bearing(64.0, 0.0) == 64.0
assert rf.body_bearing(0.0, 36.0) == -36.0, "her head is turned 36 left and they are dead ahead of it: 36 LEFT of her body"
assert rf.body_bearing(170.0, -30.0) == -160.0, "angles wrap the short way round"
assert rf.wrap(540.0) == 180.0 and rf.wrap(-190.0) == 170.0

# Real readings from her avatar (data/logs/radar_2026-12-26_01-24-02.jsonl): raw values -> logged yaw
LIVE = (
    ({"Radar/R": 0.62601, "Radar/L": 0.76145, "Radar/U": 0.66381, "Radar/D": 0.71197, "Radar/F": 0.85631, "Radar/B": 0.57668}, -27.4),
    ({"Radar/R": 0.82985, "Radar/L": 0.54013, "Radar/U": 0.63715, "Radar/D": 0.67605, "Radar/F": 0.72667, "Radar/B": 0.59678}, 64.4),
    ({"Radar/R": 0.35711, "Radar/L": 0.63026, "Radar/U": 0.49811, "Radar/D": 0.45605, "Radar/F": 0.39686, "Radar/B": 0.57005}, -122.9),
)


def first_turn(values, **kw):
    """The pulse she answers a steady reading with (None: she does not turn)."""
    face, kw = rf.RadarFace(values.get), {"others": 1, **kw}
    for k in range(8):
        turn = face.update(T0 + 0.25 * k, face.read(), **kw)
        if turn is not None:
            return turn, face
    return None, face


sent = []


class _Stub(VRChatOSC):                      # the real turn(), with the stick code replaced by a note
    def __init__(self): pass
    async def _ramp_axes(self, axes, duration, run=False, buttons=None): sent.append((axes, buttons))


for values, yaw in LIVE:
    assert abs(head_radar.locate(values).yaw_deg - yaw) < 0.2
    turn, _ = first_turn(values)
    if abs(yaw) <= rf.START_DEG:
        assert turn is None, "27 degrees off: her neck does that, her body stays"
        continue
    assert turn is not None and (turn.speed > 0) == (yaw > 0), f"a head {yaw} deg (+ = right) must turn her that way"
    sent.clear()
    asyncio.run(_Stub().turn(speed=turn.speed, duration=turn.duration))
    (axes, buttons), = sent
    want = "/input/LookRight" if yaw > 0 else "/input/LookLeft"
    assert buttons == [want] and (axes[0][1] > 0) == (yaw > 0), f"and that is VRChat's {want}"
turn, _ = first_turn(sensors(0.0, 1.2, head_yaw=36.0), head_yaw_deg=36.0)
assert turn is None, "dead ahead of her BODY while her head is turned away: nothing to do"
turn, _ = first_turn(sensors(-70.0, 1.2, head_yaw=-30.0), head_yaw_deg=-30.0)
assert turn is not None and turn.speed < 0 and abs(turn.bearing_deg + 70.0) < 1.5, "her own head turn is taken out"
_print("left is left, right is right (checked against live readings and the real turn code) OK")


# ── 2. A body that really turns, at a speed she is not told ──────────────────────────────────────
class Spin:
    """Her body (heading, degrees, + = right) and one head at a fixed place in the room."""

    def __init__(self, at_deg, dist=1.2, rate=300.0, flips=0.0, mirrored=False, stuck=False, walk=None, head_yaw=0.0,
                 digital=False):
        self.at, self.dist, self.rate, self.head_yaw = at_deg, dist, rate, head_yaw
        self.digital = digital          # VRChat turns her at one speed whatever the stick says (the Look button)
        self.flips, self.mirrored, self.stuck, self.walk = flips, mirrored, stuck, walk
        self.heading, self.pulse, self.turns, self.swept, self.k = 0.0, None, [], 0.0, 0

    def bearing(self, t=0.0):
        at = self.at + (self.walk(t) if self.walk else 0.0)
        return rf.wrap(at - self.heading)

    def read(self, t):
        self.k += 1
        b = self.bearing(t)
        if self.flips and abs(b) > 180.0 - self.flips:       # straight behind: the sign flips reading to reading
            b = (180.0 - self.flips / 2) * (1 if self.k % 2 else -1)
        if self.mirrored:
            b = -b                                           # sensors built the wrong way round
        return head_radar.locate(sensors(b, self.dist, self.head_yaw))

    def step(self, t, dt):
        if self.pulse is None:
            return
        speed, t0, dur = self.pulse
        if t >= t0 + dur:
            self.pulse = None
            return
        ease = math.sin(math.pi * (t - t0) / dur) ** 2 * 1.5 if dur > 0.2 else 0.6   # eased in and out
        d = 0.0 if self.stuck else speed * self.rate * ease * dt
        if self.digital and not self.stuck:
            d = math.copysign(150.0 * dt, speed)            # what the live recording shows: about 150 degrees a second
        self.heading += d
        self.swept += abs(d)


def spin(world, seconds=14.0, face=None, later=0.0, **kw):
    face = face or rf.RadarFace()
    kw = {"others": 1, **kw}
    T0 = globals()["T0"] + later                 # carrying on with a `face` that has already been running
    t, next_look, news = 0.0, 0.0, []
    while t < seconds:
        if t >= next_look:
            next_look += 0.25
            turn = face.update(T0 + t, world.read(t), world.head_yaw, busy=world.pulse is not None, **kw)
            news += face.news()
            if turn is not None:
                world.pulse = (turn.speed, t, turn.duration)
                world.turns.append((t, turn))
        world.step(t, 1 / 30)
        t += 1 / 30
    return types.SimpleNamespace(world=world, face=face, turns=world.turns, news=news, end=world.bearing(seconds),
                                 sides={1 if tn.speed > 0 else -1 for _t, tn in world.turns})


_print("a head 1.2 m away; she starts with it at ... and ends with it at ...")
for rate in (100.0, 150.0, 300.0):
    for at in (45.0, 90.0, 135.0, 170.0, 180.0, -179.0, -150.0, -60.0):
        r = spin(Spin(at, rate=rate))
        _print(f"  turn speed {rate:3.0f} deg/s: {at:+5.0f} -> {r.end:+5.1f} deg, {len(r.turns)} pulses, "
               f"body swept {r.world.swept:5.1f} deg, learned {r.face.rate:3.0f} deg/s")
        assert abs(r.end) <= rf.START_DEG, f"she ends facing them: {r.end:.0f} deg off (from {at}, {rate} deg/s)"
        assert len(r.sides) == 1, f"one way round, no swinging back and forth (from {at}, {rate} deg/s)"
        assert r.world.swept <= abs(at) + 25.0, f"no overshoot: swept {r.world.swept:.0f} deg for {abs(at):.0f}"
        if abs(at) < rf.COMMIT_DEG:
            assert r.sides == {1 if at > 0 else -1}, "the short way"
        assert not r.face.steering() and any("turning" in n for n in r.news) and not any("gave up" in n for n in r.news)
        assert r.turns[0][0] >= rf.DWELL_S - 0.26, "not before she has felt them there for a moment"
for at in (45.0, 90.0, 170.0, -179.0, -60.0):
    r = spin(Spin(at, digital=True))
    _print(f"  one-speed turning (150 deg/s): {at:+5.0f} -> {r.end:+5.1f} deg, {len(r.turns)} pulses, body swept {r.world.swept:5.1f} deg")
    assert abs(r.end) <= rf.START_DEG and len(r.sides) == 1 and r.world.swept <= abs(at) + 25.0, (at, r.end, r.world.swept)
_print("turns to face them, the short way, without swinging past OK")

# ── 3. Straight behind her the reading flips left / right (as in the live console): one side, kept ──
for rate in (100.0, 150.0, 300.0):
    r = spin(Spin(180.0, rate=rate, flips=14.0))
    first = [tn for _t, tn in r.turns if abs(tn.bearing_deg) >= rf.COMMIT_DEG]
    assert len(first) >= 1 and len({tn.speed > 0 for tn in first}) == 1, "behind her: she picks a side and keeps it"
    assert abs(r.end) <= rf.START_DEG and len(r.sides) == 1 and r.world.swept <= 215.0, (r.end, r.world.swept)
face = rf.RadarFace()
got = [face.update(T0 + 0.25 * k, fix_at(174.0 if k % 2 else -174.0), others=1) for k in range(8)]
got = [g for g in got if g is not None]
assert got and len({g.speed for g in got}) == 1, "flipping readings without any turning: still one side"
_print("behind her: picks one side and keeps it OK")

# ── 4. What does NOT turn her ────────────────────────────────────────────────────────────────────
face = rf.RadarFace()
blip = [face.update(T0 + 0.25 * k, fix_at(120.0) if k in (2, 3) else fix_at(5.0), others=1) for k in range(10)]
assert not any(blip), "someone passing behind her for half a second"
assert first_turn(sensors(120.0, 2.8))[0] is None, "further than RANGE_M"
assert first_turn(sensors(120.0, 2.3))[0] is not None
assert first_turn(sensors(25.0))[0] is None and first_turn(sensors(-25.0))[0] is None, "within START_DEG: her neck does it"
rough = head_radar.locate({"Radar/B": 0.3})
assert rough is not None and not rough.sure and first_turn({"Radar/B": 0.3})[0] is None, "a rough fix is not acted on"
assert first_turn({})[0] is None and first_turn(sensors(120.0), hold=True)[0] is None, "no sensors / seated"
# two heads at once: the sensors disagree, the fix is not `sure`
two = {n: max(a, b) for (n, a), b in zip(sensors(90.0, 1.0).items(), sensors(-90.0, 1.0).values())}
assert not head_radar.locate(two).sure and first_turn(two)[0] is None, "two people either side of her: she does not guess"
_print("ignores passers-by, far heads, rough fixes and two heads at once OK")

# ── 5. Her camera and the sensors: who wins ──────────────────────────────────────────────────────
may = rf.RadarFace.may
assert not may(45.0, 1, True, 40.0, True), "they agree: the camera does its usual, finer job"
assert first_turn(sensors(45.0), camera_deg=40.0, camera_near=True)[0] is None
assert may(170.0, 1, False, 5.0, True), "one other person in the room: the head IS them, the camera's box is something else"
assert first_turn(sensors(170.0), camera_deg=5.0, camera_near=True)[0] is not None
assert first_turn(sensors(170.0), others=1)[0] is not None, "nobody on camera, one person in the room, no conversation needed"
# several people
assert first_turn(sensors(170.0), others=3, in_convo=True, camera_deg=5.0, camera_near=True)[0] is None, \
    "her person is in front of her at talking distance: no swinging round to a nearer stranger behind"
assert first_turn(sensors(170.0), others=3, in_convo=True, camera_deg=5.0, camera_near=False)[0] is not None, \
    "the camera's box is far away or brand new: the head right behind her is the better guess"
assert first_turn(sensors(170.0), others=3, in_convo=True)[0] is not None, "in a conversation with nobody on camera"
assert first_turn(sensors(170.0), others=3, in_convo=True, camera_deg=80.0, camera_near=True)[0] is not None, \
    "her camera's person is not in front of her either"
assert first_turn(sensors(170.0), others=3, in_convo=False)[0] is None, "a crowd and nobody talking to her: no"
assert first_turn(sensors(170.0), others=0, in_convo=False)[0] is None, "room list unknown: treated as a crowd"
assert first_turn(sensors(170.0), others=0, in_convo=True)[0] is not None
# once she has started, her camera catching someone on the way round does not stop her half way ...
r = spin(Spin(170.0), others=3, in_convo=True)
assert abs(r.end) <= rf.START_DEG
# ... but agreeing with the camera does: from there on it is the camera's turn
face, world = rf.RadarFace(), Spin(120.0)
t, handed = 0.0, None
while t < 8.0 and handed is None:
    cam = world.bearing() if abs(world.bearing()) < 45.0 else None        # she sees them once they are in view
    turn = face.update(T0 + t, world.read(t), others=1, camera_deg=cam, camera_near=cam is not None, busy=world.pulse is not None)
    if turn is not None:
        world.pulse = (turn.speed, t, turn.duration)
    if cam is not None and not face.steering() and world.pulse is None:
        handed = world.bearing()
    for _ in range(8):
        world.step(t, 1 / 30)
        t += 1 / 30
assert handed is not None and abs(handed) < 45.0, "she hands over to her camera as soon as it sees the same person"
_print("camera and sensors: agreement, one-on-one, and the crowd rule OK")

# ── 6. Hysteresis: facing them she stays put until they are well off to a side again ─────────────
r = spin(Spin(90.0))
world, face, n = r.world, r.face, len(r.turns)
world.at = world.heading + 22.0                    # they shift 22 degrees: not worth a turn
spin(world, 4.0, face=face)
assert len(world.turns) == n, "22 degrees: her neck's job"
world.at = world.heading + 50.0
spin(world, 6.0, face=face)
assert len(world.turns) > n and abs(world.bearing()) <= rf.START_DEG
# someone slowly circling her: she follows round, always the same way, never flapping
r = spin(Spin(40.0, walk=lambda t: 20.0 * t), 12.0)
wrong_way = [tn for _t, tn in r.turns if tn.speed < 0]
assert len(wrong_way) <= 1 and len(r.turns) >= 4 and abs(r.end) < 60.0, (len(wrong_way), len(r.turns), r.end)
_print("stays put inside the dead zone; follows someone walking round her OK")

# ── 7. It does not help: she gives up instead of spinning for ever ───────────────────────────────
r = spin(Spin(150.0, stuck=True), 25.0)
assert len(r.turns) == rf.GIVE_UP_PULSES and any("gave up" in n for n in r.news), (len(r.turns), r.news)
assert r.turns[-1][0] < 6.0, "and quickly"
r = spin(Spin(60.0, mirrored=True), 25.0)          # sensors built mirrored: every turn makes it worse
assert len(r.turns) <= rf.GIVE_UP_PULSES and any("gave up" in n for n in r.news), (len(r.turns), r.news)
assert r.world.swept <= 130.0, f"a wrong sign costs her one short swing ({r.world.swept:.0f} deg), not a spin"
r2 = spin(Spin(150.0, stuck=True), rf.COOL_S + 12.0)
assert len(r2.turns) == 2 * rf.GIVE_UP_PULSES, "after the pause she may try again"
_print("gives up when turning does not bring them round OK")

# ── 8. Other moves of hers: no pulse while one runs; outside a conversation she waits a moment ───
face = rf.RadarFace()
for k in range(8):
    assert face.update(T0 + 0.25 * k, fix_at(120.0), others=1, busy=True) is None, "a wave or a step has her sticks"
assert face.update(T0 + 2.0, fix_at(120.0), others=1) is None and face.update(T0 + 2.7, fix_at(120.0), others=1) is None, \
    "just after her own wander step she is not yanked back round"
assert face.update(T0 + 1.75 + rf.QUIET_S + 0.1, fix_at(120.0), others=1) is not None
face = rf.RadarFace()
for k in range(4):
    face.update(T0 + 0.25 * k, fix_at(120.0), others=1, in_convo=True, busy=True)
face.update(T0 + 1.0, fix_at(120.0), others=1, in_convo=True)
assert face.update(T0 + 1.7, fix_at(120.0), others=1, in_convo=True) is not None, "in a conversation she turns at once"
_print("waits for her other moves OK")

# ── 9. Where her head and eyes go while she turns ────────────────────────────────────────────────
ox, oy, eye_pitch, eye_yaw = rf.gaze(120.0, -10.0)
assert ox > 1.0 and abs(ox * 34.0 - 36.0) < 0.01 and eye_yaw == 18.0, "head as far right as her neck goes, eyes too"
assert oy > 0 and eye_pitch < 0, "and down to a head below hers (set_gaze_target: + offset_y = down)"
ox, oy, eye_pitch, eye_yaw = rf.gaze(-20.0, 10.0)
assert abs(ox * 34.0 + 20.0) < 0.01 and eye_yaw == 0.0 and oy < 0 and eye_pitch > 0


# ── 10. Her real perception loop: nobody on camera, someone right behind her ─────────────────────
clock = {"t": T0}
errors = []
_sleep = asyncio.sleep


class Body:
    """osc + tracker stand-ins around a Spin world."""

    def __init__(self, world):
        self.world, self.drive, self.gazes, self.eyes, self.stops = world, (0.0, 0.0), [], [], 0
        self.walking_into_turn, self.pushed = [], 0.0
        self._move_lock = types.SimpleNamespace(locked=lambda: world.pulse is not None)
        self.drive_state = (0.0, 0.0)
        me = self

        class Tracker:
            eye_height = 1.187
            gaze_pitch_deg = 0.0
            def head_yaw(self): return world.head_yaw
            def head_extra(self): return (0.0, 0.0)
            def looking_away(self): return False
            def relax_gaze(self, *a, **k): pass
            def nudge_gaze(self, *a, **k): pass
            def set_reach_target(self, *a, **k): pass
            def set_gaze_target(self, ox, oy=0.0): me.gazes.append((ox, oy))
        self.vr_tracker = Tracker()

    def set_drive(self, forward, turn=0.0): self.drive, self.pushed = (forward, turn), max(self.pushed, forward)
    def stop_drive(self): self.drive, self.stops = (0.0, 0.0), self.stops + 1
    def set_eyes(self, **k): self.eyes.append(k)

    async def turn(self, speed=0.5, duration=0.6):
        self.world.pulse = (speed, clock["t"] - T0, duration)
        self.world.turns.append((clock["t"] - T0, speed))
        self.walking_into_turn.append(self.drive[0])


async def _fake_sleep(d=0, *a, **k):
    world, body = running["world"], running.get("body")
    for _ in range(max(1, round(d * 30))):
        world.step(clock["t"] - T0, 1 / 30)
        if body is not None and world.pulse is None and body.drive[1]:      # the follow drive's own turn stick
            world.heading += body.drive[1] * 150.0 / 30
            world.swept += abs(body.drive[1]) * 150.0 / 30
        world.worst = max(getattr(world, "worst", 0.0), abs(world.bearing()))
        clock["t"] += 1 / 30
    await _sleep(0)


def _swallowed(msg, *a, **k):
    if k.get("exc_info"):
        import traceback
        errors.append(f"{msg}\n{traceback.format_exc()}")


running = {"world": None}
vl.log.debug = rf.log.debug = _swallowed
vl.asyncio = types.SimpleNamespace(**{k: getattr(asyncio, k) for k in dir(asyncio) if not k.startswith("__")})
vl.asyncio.sleep = _fake_sleep
vl.time = types.SimpleNamespace(time=lambda: clock["t"], monotonic=lambda: clock["t"])
vl.capture_luna_vrchat_frame = lambda *a, **k: Image.new("RGB", (640, 360))
vl.detect_nametag_2d = lambda _img: (False, 0.0, 0.0, 0.0)


def live(world, seconds=10.0, boxes=(), players=("Kai",), talked_ago=5.0, walking=False):
    clock["t"] = T0
    errors.clear()
    running["world"] = world
    out = []
    vl.print = rf.print = lambda *a, **k: out.append(" ".join(str(x) for x in a))
    vl.detect_avatars_yolo = lambda _img: list(boxes(clock["t"] - T0) if callable(boxes) else boxes)
    luna = object.__new__(vl.LunaInVRChat)
    body = luna.osc = running["body"] = Body(world)
    luna.use_vr, luna.thinking, luna.speaking, luna._bg_tasks = True, False, False, set()
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": "follow" if walking else "roam", "players": list(players)})
    luna.last_user_activity = T0 - talked_ago
    luna.motion = vl.MotionLearner(path=None, enabled=False)
    luna._approach_goal, luna._hr_rate = None, 0.0
    luna.person_tracker = PersonTracker()
    luna.group_gaze = GroupGaze(luna.person_tracker, rng=lambda: 0.5)
    luna._trk_last_yaw, luna._body_turn_ts, luna._lock_since, luna._lost_wake_sent = None, 0.0, 0.0, False
    luna._wake_will = lambda: None
    luna.PERCEPTION_PERIOD_S = 0.25
    luna._nearest_hr = None
    luna.avatar = types.SimpleNamespace(params={}, speed=lambda: 0.0,
                                        get=lambda name, default=None: sensors_now(world).get(name))
    luna.stay_close = stay_close.StayClose()
    luna.eye_contact = eye_contact.EyeContact(luna.person_tracker, luna.group_gaze)
    luna.personal_space = None
    luna.radar_face = rf.make(luna.avatar.get)

    async def main():
        task = asyncio.create_task(luna.perception_loop())
        while clock["t"] - T0 < seconds:
            await _sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(main())
    assert not errors, errors[0]
    return types.SimpleNamespace(luna=luna, body=body, out=out, world=world, end=world.bearing())


def sensors_now(world):
    if clock["t"] - T0 < getattr(world, "appears", 0.0):
        return {}                                   # nobody within reach of her sensors yet
    return sensors(world.bearing(), world.dist, world.head_yaw)


r = live(Spin(170.0, dist=1.1))
assert r.world.turns and abs(r.end) <= rf.START_DEG, f"she turned to face them: {r.end:.0f} deg off"
assert len({s > 0 for _t, s in r.world.turns}) == 1
assert any(line.startswith("[turn] turning right to the head 1.1 m behind her") for line in r.out), r.out
assert r.body.gazes and r.body.gazes[0][0] > 1.0, "her head leads the turn, to the right"
# her camera holds a far box straight ahead (the "person #18" of the live console): the same, and no walking at it
phantom = [(300.0, 150.0, 340.0, 210.0, 0.5)]
world = Spin(-165.0, dist=1.1)
world.appears = 3.0                                 # she is already walking at that box when they step up behind her
r = live(world, boxes=phantom, walking=True)
assert abs(r.end) <= rf.START_DEG and all(s < 0 for _t, s in r.world.turns), (r.end, r.world.turns)
assert any("her camera was on something else" in line for line in r.out), r.out
assert r.body.pushed > 0.0, "(the script must have her walking at that box first)"
assert r.body.walking_into_turn and not any(r.body.walking_into_turn), "her legs stand still while she turns"
# in front of her already: nothing changes, her camera does what it always did
r = live(Spin(8.0, dist=1.1), boxes=[(250.0, 20.0, 390.0, 350.0, 0.6)])
assert not r.world.turns and not any(line.startswith("[turn]") for line in r.out)
# Someone 0.7 m in front of her (by her sensors), and her camera only catches a piece of them at the
# right edge of her picture, then nothing: it used to "correct" her to the right and then search on
edge = [(560.0, 60.0, 636.0, 300.0, 0.5)]
for name, script, mode in (("a box at the edge of her picture", edge, False),
                           ("a box at the edge, then nothing (the search turn)", lambda t: edge if t < 1.2 else [], True)):
    os.environ["VRCHAT_RADAR_FACE"] = "false"
    before = live(Spin(4.0, dist=0.7), boxes=script, walking=mode)
    os.environ.pop("VRCHAT_RADAR_FACE")
    assert before.world.turns, f"({name}: the script must make her camera turn her without the sensors)"
    r = live(Spin(4.0, dist=0.7), boxes=script, walking=mode)
    assert not r.world.turns and abs(r.end) <= 5.0, f"{name}: she stays facing the head in front of her ({r.world.turns})"
    _print(f"  {name}: without the sensors her camera swung her {abs(before.end - 4.0):.0f} deg away; with them 0")
# switched off
os.environ["VRCHAT_RADAR_FACE"] = "false"
assert rf.make(lambda name: None) is None
r = live(Spin(170.0, dist=1.1))
assert not r.world.turns, "VRCHAT_RADAR_FACE=false: her head sensors never turn her"
os.environ.pop("VRCHAT_RADAR_FACE")
os.environ["VRCHAT_HEAD_RADAR"] = "false"
assert rf.make(lambda name: None) is None
os.environ.pop("VRCHAT_HEAD_RADAR")
_print("in her real perception loop: turns, head first, legs still; off switch OK")

# ── 11. Her camera's own body turns ask the sensors first (side_for) ─────────────────────────────
def stub(values, players=("Kai",), head_yaw=0.0, face=None):
    tracker = types.SimpleNamespace(head_yaw=lambda: head_yaw)
    return types.SimpleNamespace(radar_face=face or rf.RadarFace(values.get), use_vr=True,
                                 osc=types.SimpleNamespace(vr_tracker=tracker),
                                 world=types.SimpleNamespace(snapshot=lambda: {"players": list(players)}))


ahead, right, behind_left = sensors(5.0, 0.7), sensors(70.0, 0.9), sensors(-160.0, 1.1)
# one other person in the room: that head is them
assert rf.side_for(stub(ahead), -1.0, searching=True) == 0.0, "they are in front of her: no search turn away from them"
assert rf.side_for(stub(ahead), 0.9) == 0.0, "nor a 'correction' toward a box at the edge of her picture"
assert rf.side_for(stub(right), -1.0, searching=True) > 0.0, "a search takes the side the sensors have them on"
assert rf.side_for(stub(behind_left), 1.0, searching=True) < 0.0
assert rf.side_for(stub(right), -0.8) == 0.0, "the camera says left, the sensors say right: she does not turn left"
got = rf.side_for(stub(sensors(20.0, 0.9)), 1.5)
assert 0.0 < got <= 20.5 / 34.0, f"the camera may turn her toward them, but no further than they really are ({got:.2f})"
assert rf.side_for(stub(sensors(0.0, 0.9, head_yaw=36.0), head_yaw=36.0), -1.0, searching=True) == 0.0, "her head's turn is taken out"
# several people: the nearest head may be someone else
group = ("Kai", "Mo", "Ana")
assert rf.side_for(stub(behind_left, group), 1.0, searching=True) < 0.0, "a search still takes the sensors' side"
assert rf.side_for(stub(ahead, group), -1.0, searching=True) == -1.0, "nearest head in front, looking for someone else: as before"
assert rf.side_for(stub(behind_left, group), 0.8) == 0.8, "a turn to someone she can see is left alone"
# nothing to go on: unchanged
assert rf.side_for(stub({}), -1.0, searching=True) == -1.0 and rf.side_for(stub(sensors(120.0, 2.9)), 0.7) == 0.7
assert rf.side_for(types.SimpleNamespace(radar_face=None), 0.7) == 0.7, "switched off"
busy_face = rf.RadarFace(behind_left.get)
for k in range(5):
    busy_face.update(T0 + 0.25 * k, busy_face.read(), others=1)
assert busy_face.steering() and rf.side_for(stub(behind_left, face=busy_face), -1.0, searching=True) == 0.0, \
    "while her sensors are turning her, nothing else turns her"
assert abs(rf.nearest_m(stub(ahead)) - 0.7) < 0.05 and rf.nearest_m(stub({})) is None
assert rf.nearest_m(stub(sensors(0.0, 2.9))) is None and rf.nearest_m(types.SimpleNamespace(radar_face=None)) is None
# "[eyes] turning left to find FaN514 5f16" while "[radar] nearest head 1.1 m, 156 deg right" (her console)
def speaker_luna(values, players, seen_at=-0.9):
    turns = []

    async def turn(speed, duration):
        turns.append((speed, duration))
    luna = object.__new__(vl.LunaInVRChat)
    luna.use_vr, luna._bg_tasks = True, set()
    luna.osc = types.SimpleNamespace(turn=turn, _move_lock=asyncio.Lock(), vr_tracker=types.SimpleNamespace(head_yaw=lambda: 0.0))
    luna.face_speaker_enabled, luna._facing, luna._approach_goal, luna._ema_ox = True, ("", 0.0), None, 0.0
    luna._nametag_seen = {"fan514 5f16": (seen_at, clock["t"] - 4.0)}       # last read off to her left, not in view now
    luna.world = types.SimpleNamespace(main_account="Kai", wrong_account=lambda: False, is_self=lambda n: False,
                                       is_host_account=lambda n: False, snapshot=lambda: {"players": list(players)})
    luna.person_tracker = PersonTracker()
    luna.radar_face = rf.make(values.get)
    return luna, turns


clock["t"] = T0
luna, turns = speaker_luna({}, ("FaN514 5f16", "Kai", "Mo"))
asyncio.run(luna.face_speaker("FaN514 5f16"))
assert [sp < 0 for sp, _d in turns] == [True], "no sensors: she turns left, where the nametag was (as before)"
luna, turns = speaker_luna(sensors(156.0, 1.1), ("FaN514 5f16", "Kai", "Mo"))
asyncio.run(luna.face_speaker("FaN514 5f16"))
assert [sp > 0 for sp, _d in turns] == [True], f"a head 1.1 m behind her on the RIGHT: she turns right to find them ({turns})"
luna, turns = speaker_luna(sensors(6.0, 0.8), ("FaN514 5f16",))
asyncio.run(luna.face_speaker("FaN514 5f16"))
assert not turns, "alone with them and they are in front of her by her sensors: no turning away to find them"
# her will: no walking up to people with someone's head this close
luna = object.__new__(vl.LunaInVRChat)
luna._last_join, luna.games, luna.is_seated, luna.use_vr = ("FaN514 5f16", clock["t"] - 5.0), None, False, True
luna._last_person_seen_ts, luna.last_user_activity = clock["t"] - 60.0, clock["t"] - 600.0
luna.osc = types.SimpleNamespace(vr_tracker=types.SimpleNamespace(head_yaw=lambda: 0.0))
luna.world = types.SimpleNamespace(snapshot=lambda: {"players": ["FaN514 5f16"]})
luna.radar_face = rf.make({}.get)
alone = luna._allowed_skills("roam", clock["t"])
assert all(n in alone for n in WALK_UP), alone
luna.radar_face = rf.make(sensors(100.0, 0.7).get)
close = luna._allowed_skills("roam", clock["t"])
assert not any(n in close for n in (*WALK_UP, "explore", "look_for_people")), f"a head 0.7 m away: {close}"
_print("her camera's turns and her will ask the sensors first OK")

# ── 12. The live recording of her ending up with her back to someone 0.7 m away ─────────────────
# data/logs/radar_2026-12-26_01-53-12.jsonl from 183.9 s (01:57:22 in her console), running the code
# before this fix. (seconds, raw R L U D F B, logged distance m, logged yaw: + = her right)
TRACE = (
    (0.0, (0.6302, 0.5203, 0.558, 0.5863, 0.4446, 0.7519), 1.29, +159.4),
    (0.2, (0.7363, 0.5442, 0.5889, 0.6729, 0.5287, 0.7635), 1.11, +140.3),
    (0.4, (0.8272, 0.589, 0.6463, 0.7331, 0.6115, 0.7843), 0.91, +126.8),
    (0.6, (0.8922, 0.606, 0.6732, 0.7636, 0.6749, 0.7613), 0.81, +108.5),
    (0.9, (0.9073, 0.6303, 0.6947, 0.7811, 0.7868, 0.6906), 0.74, +68.9),
    (1.1, (0.8667, 0.6733, 0.7144, 0.7974, 0.8651, 0.674), 0.68, +45.3),
    (1.3, (0.8477, 0.7282, 0.743, 0.8253, 0.9258, 0.6927), 0.57, +29.3),
    (1.5, (0.8189, 0.7788, 0.7602, 0.8432, 0.9681, 0.7069), 0.50, +10.4),     # 0.5 m, dead ahead
    (2.1, (0.8046, 0.771, 0.7536, 0.8264, 0.9748, 0.6902), 0.55, +8.2),
    (2.7, (0.8128, 0.7454, 0.7446, 0.8139, 0.9585, 0.6784), 0.59, +15.9),
    (3.1, (0.7259, 0.7798, 0.7259, 0.7798, 0.9512, 0.6433), 0.68, -11.8),
    (3.5, (0.666, 0.8619, 0.725, 0.7702, 0.8705, 0.6621), 0.70, -43.5),       # her body swings, the distance stays
    (4.6, (0.7095, 0.7869, 0.7309, 0.761, 0.9423, 0.6366), 0.70, -16.5),
    (5.0, (0.8596, 0.6604, 0.7192, 0.7677, 0.8648, 0.658), 0.72, +44.1),
    (6.1, (0.8311, 0.6748, 0.731, 0.754, 0.8968, 0.645), 0.72, +33.5),
    (8.1, (0.7966, 0.6966, 0.7347, 0.7501, 0.9301, 0.6348), 0.72, +21.2),
    (8.8, (0.7488, 0.7359, 0.7327, 0.7521, 0.9593, 0.6283), 0.72, +2.7),
    (9.3, (0.6312, 0.9017, 0.719, 0.7502, 0.8099, 0.6741), 0.75, -61.3),
    (10.6, (0.6297, 0.9046, 0.7145, 0.7544, 0.8043, 0.6769), 0.75, -63.0),
    (12.0, (0.6216, 0.9288, 0.7266, 0.7395, 0.7784, 0.6936), 0.75, -72.4),
    (12.2, (0.6126, 0.9007, 0.6857, 0.7618, 0.6785, 0.7712), 0.79, -109.7),
    (12.4, (0.6467, 0.7973, 0.6577, 0.7802, 0.6201, 0.8476), 0.82, -145.5),
    (12.6, (0.6726, 0.7529, 0.6469, 0.7895, 0.6081, 0.866), 0.83, -161.4),    # her back to them, and it stays so
    (13.6, (0.6731, 0.7515, 0.6482, 0.7864, 0.6065, 0.8685), 0.83, -162.0),
    (14.3, (0.724, 0.6983, 0.6464, 0.792, 0.605, 0.8766), 0.83, +174.0),
    (14.7, (0.7667, 0.666, 0.6476, 0.7942, 0.6145, 0.8585), 0.82, +156.2),
)
from platforms.vrchat import personal_space as ps  # noqa: E402


def raw(row):
    return dict(zip(("Radar/R", "Radar/L", "Radar/U", "Radar/D", "Radar/F", "Radar/B"), row[1]))


far_looking = ps.read_box((300, 150, 340, 210), 640, 360)      # a small box: "they are far away", says her camera
assert far_looking.hr < 0.2 and not far_looking.cut
dists = [d for _t, _v, d, _y in TRACE]
assert max(dists[11:]) - min(dists[11:]) < 0.15, "(from 3.5 s on the distance hardly changes: she TURNED away, she did not walk past)"
refused = 0
for t, _values, dist, yaw in TRACE:
    values = raw((t, _values))
    fix = head_radar.locate(values)
    assert fix.sure and abs(fix.distance - dist) < 0.02 and abs(rf.wrap(fix.yaw_deg - yaw)) < 0.6, (t, fix)
    for by_sight in (True, False):                              # follow / her will's walk-up, and a blind step
        space = ps.PersonalSpace(speed=lambda: 0.0, radar=lambda values=values: ps.radar_ahead(values.get))
        space.see(T0 + t, far_looking, True)                    # a box that just took a new number says "room ahead"
        stick = space.gate(1.0, T0 + t + 0.05, by_sight)
        if dist <= 1.0 and abs(yaw) <= 60.0:
            assert stick == 0.0, f"{t} s: a head {dist} m away, {yaw} deg: no step forward (by_sight={by_sight}), got {stick}"
            refused += 1
        elif abs(yaw) >= 100.0:
            assert stick > 0.0, f"{t} s: a head behind her does not stop her walking on"
assert refused >= 20, refused
# ... her camera's search turns and "corrections" while they stand in front of her (1.5 s to 8.8 s)
for t, _values, dist, yaw in TRACE[7:17]:
    luna = stub(raw((t, _values)))
    for guess in (-1.0, 1.0):
        got = rf.side_for(luna, guess, searching=True)
        assert got == 0.0 or (got > 0) == (yaw > 0), f"{t} s: a search turn {guess:+.0f} with the head at {yaw} deg"
        got = rf.side_for(luna, guess * 0.9)
        assert got == 0.0 or ((got > 0) == (yaw > 0) and abs(got) * 34.0 <= abs(yaw) + 1.0), (t, guess, got)
# ... her will does not pick a walk at people with someone this close (it picked follow_for_a_while at 19 s)
names = engaged_skills(["chill", "show_off", "explore", "look_for_people", *WALK_UP], seen_ago_s=60.0, talked_ago_s=600.0, near_m=0.7)
assert names == ["chill", "show_off"], names
# ... and with her back to them (12.2 s on) her sensors turn her round, one way, though the sign flips
face, turns = rf.RadarFace(), []
for t, _values, dist, yaw in TRACE[20:]:
    turn = face.update(T0 + t, head_radar.locate(raw((t, _values))), others=1)
    if turn is not None:
        turns.append(turn)
assert turns and all(tn.speed < 0 for tn in turns), f"she turns LEFT to the head behind her on her left: {turns}"
world = Spin(-161.4, dist=0.83, digital=True)                   # from there on her body really turns
r = spin(world, 8.0, face=face, later=15.0)
assert abs(r.end) <= rf.START_DEG and r.sides <= {-1}, f"she ends up facing them ({r.end:.0f} deg off)"
_print(f"live recording replayed: {refused} forward pushes refused at 0.5-0.75 m, no turning away, then round to face them OK")


# ── 13. Someone standing still 0.8 m in front of her, and a camera that only catches pieces of them ──
# (the geometry of the live recording: 66 swings of about 66 degrees in five minutes). Her body turns
# 150 degrees a second while a turn is held, as measured. LIMIT: in 30 s her body may rotate 40 degrees
# in all and never have them more than 25 degrees off her front; with her head sensors, not at all.
from platforms.vrchat import turn_size  # noqa: E402


def pieces(world):
    def boxes(t):
        k = int(t / 0.75)
        if k % 4 == 3 or 12.0 <= t < 15.5:              # the detector drops them; once long enough for a search
            return []
        b = world.bearing() + (24.0 if (k // 4) % 2 == 0 else -24.0)    # an arm on one side for 3 s, then the other
        if abs(b) >= 44.0:
            return []
        cx = 320.0 + 320.0 * math.tan(math.radians(b))
        return [(cx - 35.0, 0.0, cx + 35.0, 360.0, 0.5)]
    return boxes


def stand(sensors_on, follow=False, **env):
    for key, value in env.items():
        os.environ[key] = value
    turn_size.forget()
    world = Spin(0.0, dist=0.8, digital=True)
    if not sensors_on:
        world.appears = 1e9
    try:
        return live(world, 30.0, boxes=pieces(world), walking=follow)
    finally:
        for key in env:
            os.environ.pop(key)


turn_size.forget()
os.environ["VRCHAT_TURN_DEG_S"] = "90"
assert turn_size.deg_per_s() == 90.0
os.environ.pop("VRCHAT_TURN_DEG_S")
spin(Spin(120.0, digital=True))
assert turn_size._learned is not None and 120.0 <= turn_size.deg_per_s() <= 180.0, \
    f"her other turns learn her speed from the sensors' pulses: {turn_size.deg_per_s():.0f} deg/s"
for follow in (False, True):
    mode = "told to follow" if follow else "in a conversation"
    old = stand(False, follow, VRCHAT_TURN_SIZE="false", VRCHAT_RADAR_FACE="false")
    cam = stand(False, follow)
    rad = stand(True, follow)
    _print(f"  {mode}, 30 s: before: body rotated {old.world.swept:4.0f} deg, up to {old.world.worst:3.0f} deg off them | "
           f"camera only: {cam.world.swept:3.0f} deg, up to {cam.world.worst:2.0f} off | with head sensors: {rad.world.swept:.0f} deg")
    assert old.world.swept >= 45.0 and old.world.worst > 30.0, f"(the script must reproduce the swinging: {old.world.swept:.0f} deg)"
    assert cam.world.swept <= 40.0 and cam.world.worst <= 25.0, f"camera only, {mode}: {cam.world.swept:.0f} deg, {cam.world.worst:.0f} off"
    assert rad.world.swept == 0.0, f"with her head sensors she does not turn at all ({mode}): {rad.world.swept:.0f} deg"
_print("stands facing someone 0.8 m away instead of swinging round OK")


_print("\nALL RADAR-FACE CHECKS PASSED")
