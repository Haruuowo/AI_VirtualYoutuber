"""She stops in front of people instead of walking into, through or past them (personal_space.py,
the partial-box rules in stay_close.py, the forward gate in osc.py). No VRChat.

Part 1 is a small 3-D world around her REAL perception loop, with stay_close AND eye_contact wired
the way LunaInVRChat.__init__ wires them: a person stands (or walks) in front of her, her camera sits
at her real eye height and pitches to their face, the detector answers a few times a second with a
delay, and her walking stick moves her at a realistic speed. What is measured is where she ends up
in metres, not what a rule returned. The detector can be told to box only the head or the upper body,
which is what makes her walk into people.
"""
import asyncio
import dataclasses
import math
import random
import os
import sys
import traceback
import types
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat import eye_contact, head_radar, personal_space as ps, stay_close  # noqa: E402
from platforms.vrchat.group_gaze import GroupGaze  # noqa: E402
from platforms.vrchat.motion import FOLLOW_STOP_HR, HUG_STOP_HR, ramp_step  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402

W, H, T0 = 640, 360, 1000.0
PERIOD, LATENCY = 0.2, 0.08          # her loop sleeps 0.2 s; capture + YOLO then take about this long
TAN_H, TAN_V = 1.0, 480.0 / 854.0    # driver_luna: 90 degrees wide; the 854x480 window crops the height
EYE = 1.187                          # her short avatar ("Yumeka"); the old one was 1.57
IMG = Image.new("RGB", (W, H))
clock = {"t": T0}
errors: list[str] = []               # perception_loop swallows exceptions: a broken harness must not pass quietly
_print = print


class World:
    """Her and one other player on a flat floor. Distances in metres, her heading in degrees (+ = right)."""

    def __init__(self, dist=4.0, side=0.0, eye=EYE, person_h=1.6, speed=2.0, part=None, walk_away=None,
                 min_detect=0.35, reports_speed=True, has_radar=False):
        self.eye, self.ph, self.pw = eye, person_h, 0.45
        self.x = self.z = self.heading = 0.0
        self.px, self.pz = side, dist
        self.speed, self.part, self.walk_away, self.min_detect = speed, part, walk_away, min_detect
        self.reports_speed, self.has_radar = reports_speed, has_radar
        self.pitch = 0.0                 # her camera, degrees up
        self.v = 0.0                     # her speed right now
        self.walked = self.backed = 0.0
        self.path: list[tuple[float, float, float]] = []

    def rel(self):
        """The person from her body: (metres ahead, metres to her right)."""
        dx, dz = self.px - self.x, self.pz - self.z
        h = math.radians(self.heading)
        return dz * math.cos(h) + dx * math.sin(h), dx * math.cos(h) - dz * math.sin(h)

    def move(self, fwd_stick, turn_stick, dt, t):
        self.v = fwd_stick * self.speed
        h = math.radians(self.heading)
        self.x += math.sin(h) * self.v * dt
        self.z += math.cos(h) * self.v * dt
        self.walked += max(0.0, self.v) * dt
        self.backed += max(0.0, -self.v) * dt
        self.heading += turn_stick * 120.0 * dt
        if self.walk_away is not None:
            self.pz += self.walk_away(t) * dt
        self.path.append((t, *self.rel()))

    def _screen(self, f, r, y):
        th = math.radians(self.pitch)
        up = y - self.eye
        zc = f * math.cos(th) + up * math.sin(th)
        yc = -f * math.sin(th) + up * math.cos(th)
        return None if zc <= 0.05 else (r / zc / TAN_H, -yc / zc / TAN_V)

    def boxes(self, t):
        """What her detector returns for this instant."""
        f, r = self.rel()
        part = self.part(t) if callable(self.part) else self.part
        if f < self.min_detect or part == "off":
            return []                    # beside or behind her, or so close the detector sees no person
        if isinstance(part, tuple):      # ("phantom", screen offset, share of the view): some other box
            _kind, ox, hr = part
            h, cx = hr * H, W / 2 + ox * W / 2
            return [(cx - 0.15 * h, (H - h) / 2, cx + 0.15 * h, (H + h) / 2, 0.5)]
        lo = {"head": self.ph - 0.30, "upper": self.ph * 0.5}.get(part, 0.0)
        top, bot = self._screen(f, r, self.ph), self._screen(f, r, lo)
        if top is None or bot is None:
            return []
        half_w = (self.pw / 2.0) / max(0.05, f) / TAN_H * (0.5 if part == "head" else 1.0)
        y1, y2 = max(-1.0, top[1]), min(1.0, bot[1])
        x1, x2 = max(-1.0, top[0] - half_w), min(1.0, top[0] + half_w)
        if y2 - y1 < 0.08 or x2 - x1 < 0.02:
            return []
        return [((x1 + 1) * W / 2, (y1 + 1) * H / 2, (x2 + 1) * W / 2, (y2 + 1) * H / 2, 0.6)]

    def radar(self, name):
        """Her six head sensors, the way VRChat reports them (head_radar.py's layout)."""
        if not self.has_radar or name not in head_radar.SENSORS:
            return None
        f, r = self.rel()
        head = (r, (self.ph - 0.12) - self.eye, f)
        u = head_radar.SENSORS[name]
        d = math.dist(head, tuple(c * head_radar.ARM_M for c in u)) - 0.10
        return max(0.0, 1.0 - d / head_radar.RADIUS_M)


class FakeOSC:
    """Her walking stick: eased like VRChatOSC._drive_loop, checked by the real VRChatOSC._gated."""

    def __init__(self, world):
        self.world = world
        self.target, self.drive_state, self.turns, self.trace = (0.0, 0.0), (0.0, 0.0), [], []
        self._move_lock = asyncio.Lock()
        self.forward_gate = None
        w = world

        class Tracker:
            eye_height = w.eye
            _loco_forward = 0.0
            gaze_pitch_deg = property(lambda _s: w.pitch)
            def head_yaw(self): return 0.0
            def head_extra(self): return (0.0, 0.0)
            def looking_away(self): return False
            def set_reach_target(self, *a, **k): pass
            def relax_gaze(self, *a, **k): pass
            def set_gaze_target(self, *a, **k): pass
            def nudge_gaze(self, ox, oy=0.0, gain=0.35, head_extra=(0.0, 0.0)):   # vr_tracker.nudge_gaze
                w.pitch = max(-18.0, min(22.0, w.pitch + gain * (head_extra[1] - oy * 24.0)))
        self.vr_tracker = Tracker()

    def set_drive(self, forward, turn=0.0): self.target = (forward, turn)
    def stop_drive(self): self.target = (0.0, 0.0)
    def set_eyes(self, **k): pass

    async def turn(self, speed, duration):
        self.turns.append((clock["t"] - T0, speed))
        self.world.heading += speed * 120.0 * duration * 0.6

    def step(self, seconds):
        f, t = self.drive_state
        gated = getattr(VRChatOSC, "_gated", None)        # the code under test; absent = the stick is never checked
        for _ in range(round(seconds * 30)):
            tf = self.target[0] if gated is None else gated(self, self.target[0], True)
            f = ramp_step(f, tf, 1 / 30, VRChatOSC.DRIVE_ACCEL, VRChatOSC.DRIVE_DECEL)
            t = ramp_step(t, self.target[1], 1 / 30, VRChatOSC.DRIVE_TURN_ACCEL, VRChatOSC.DRIVE_TURN_ACCEL * 1.5)
            clock["t"] += 1 / 30
            self.world.move(f, t, 1 / 30, clock["t"] - T0)
            self.trace.append((clock["t"] - T0, f, t))
        self.drive_state = (f, t)


def build(world, mode="roam", ec=True, stay=True, space=True, players=("Kai",)):
    """Her body the way LunaInVRChat.__init__ puts it together, on the fake world."""
    luna = object.__new__(vl.LunaInVRChat)
    osc = luna.osc = FakeOSC(world)
    luna.use_vr, luna.thinking, luna.speaking, luna._bg_tasks = True, False, False, set()
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": mode, "players": list(players)})
    luna.last_user_activity = T0 - 1.0                   # someone just spoke to her: a conversation
    luna.motion = vl.MotionLearner(path=None, enabled=False)
    luna.motion.lookahead_s = 1.03                       # what data/luna_motion.json holds today
    luna._approach_goal, luna._hr_rate = None, 0.0
    luna.person_tracker = PersonTracker()
    luna.group_gaze = GroupGaze(luna.person_tracker, rng=lambda: 0.5)
    luna._trk_last_yaw, luna._body_turn_ts, luna._lock_since, luna._lost_wake_sent = None, 0.0, 0.0, False
    luna._wake_will = lambda: None
    luna.PERCEPTION_PERIOD_S = PERIOD                    # _fake_sleep turns this sleep into world time
    luna._nearest_hr = None
    params = {"EyeHeightAsMeters": (world.eye, 0.0)}
    if world.reports_speed:
        params["VelocityMagnitude"] = (0.0, 0.0)
    luna.avatar = types.SimpleNamespace(
        params=params, speed=lambda: abs(world.v),
        get=lambda name, default=None: (world.eye if name == "EyeHeightAsMeters" else
                                        (abs(world.v) if world.reports_speed else None) if name == "VelocityMagnitude"
                                        else world.radar(name)))
    luna.stay_close = stay_close.StayClose() if stay else None
    luna.eye_contact = eye_contact.EyeContact(luna.person_tracker, luna.group_gaze) if ec else None
    luna.personal_space = ps.for_avatar(luna.avatar, osc.vr_tracker.head_yaw) if space else None
    if luna.personal_space is not None:
        osc.forward_gate = luna.personal_space.gate
    return luna


def run(world, seconds, mode="roam", act=None, stall=None, **kw):
    """Plays `seconds` of the world through her perception loop. act: async fn(luna), started at 1 s
    (a hug walk-up, ...). stall: (from, to) seconds during which her eyes return nothing new at all."""
    clock["t"] = T0
    errors.clear()
    out = []
    vl.print = lambda *a, **k: out.append((round(clock["t"] - T0, 1), " ".join(str(x) for x in a)))
    luna = build(world, mode, **kw)
    osc, shot = luna.osc, {}

    def capture(*_a, **_k):
        while stall is not None and stall[0] <= clock["t"] - T0 < stall[1]:
            osc.step(PERIOD)                             # her eyes hang (the GPU is busy with her voice)
        shot["boxes"] = world.boxes(clock["t"] - T0)     # what the camera saw ...
        osc.step(LATENCY)                                # ... is acted on a little later
        return IMG

    running["osc"] = osc

    vl.capture_luna_vrchat_frame = capture
    vl.detect_avatars_yolo = lambda _img: list(shot["boxes"])
    vl.detect_nametag_2d = lambda _img: (False, 0.0, 0.0, 0.0)

    async def main():
        task, extra = asyncio.create_task(luna.perception_loop()), None
        while clock["t"] - T0 < seconds:
            if act is not None and extra is None and clock["t"] - T0 >= 1.0:
                extra = asyncio.create_task(act(luna))
            await _sleep(0)
        tasks = [t for t in (task, extra) if t is not None]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(main())
    assert not errors, errors[0]
    gaps = [math.hypot(f, r) for _t, f, r in world.path]
    first = next((t for t, f, _ in osc.trace if f > 0.05), None)
    return types.SimpleNamespace(
        luna=luna, out=out, world=world, end=world.rel(), closest=min(gaps), least_ahead=min(f for _t, f, _r in world.path),
        walked=world.walked, backed=world.backed, first=first, trace=osc.trace,
        stick=sum(max(0.0, f) for _t, f, _ in osc.trace) / 30,
        legs=[line for _t, line in out if line.startswith("[legs]")])


def _swallowed(msg, *a, **k):
    if k.get("exc_info"):
        errors.append(f"{msg}\n{traceback.format_exc()}")


_sleep = asyncio.sleep


running = {"osc": None}


async def _fake_sleep(d=0, *a, **k):
    """Her perception loop's own sleep IS the world's time passing; everyone else (approach_until)
    waits on that clock."""
    if d == PERIOD:
        running["osc"].step(PERIOD)
        await _sleep(0)
        return
    end = clock["t"] + d
    await _sleep(0)
    while clock["t"] < end:
        await _sleep(0)


vl.log.debug = _swallowed
vl.asyncio = types.SimpleNamespace(**{k: getattr(asyncio, k) for k in dir(asyncio) if not k.startswith("__")})
vl.asyncio.sleep = _fake_sleep
vl.time = types.SimpleNamespace(time=lambda: clock["t"], monotonic=lambda: clock["t"])
import platforms.vrchat.osc as osc_mod  # noqa: E402
_real_time = osc_mod.time
osc_mod.time = vl.time                        # the gate reads the same clock as her eyes


def say(name, r):
    f, s = r.end
    _print(f"  {name:58s} walked {r.walked:4.2f} m, ends {f:+.2f} m in front of them, closest {r.closest:.2f} m")


def episode(part, start, end):
    return lambda t: part if start <= t < end else None


# ── 1. In a conversation, the detector boxes only part of the person in front of her ────────────
_print("in a conversation (ROAM), the person stands still 1.2 m in front of her:")
for speed in (2.0, 3.4):
    for part in ("head", "upper"):
        r = run(World(dist=1.2, speed=speed, part=episode(part, 3.0, 7.0)), 14.0)
        say(f"{part}-only box for 4 s, she walks {speed} m/s", r)
        assert r.walked < 0.05, f"she walked {r.walked:.2f} m at the person she was talking to ({part}-only box)"
    # ... for longer than any waiting rule: whatever she decides, the stick itself keeps her off them
    r = run(World(dist=1.2, speed=speed, part=episode("head", 3.0, 25.0)), 28.0)
    say(f"head-only box for 22 s, she walks {speed} m/s", r)
    assert r.closest >= 0.5 and r.least_ahead > 0.5, f"she ended up {r.closest:.2f} m from them (through them is < 0.3)"
    assert any("walking toward person" in line for line in r.legs) == (r.walked > 0.05), r.legs
_print("does not walk into the person she is talking to OK")

# ── 2. A far-away box takes her person's number (eye_contact, one other player in the room) ──────
r = run(World(dist=1.2, part=episode(("phantom", 0.5, 0.20), 3.0, 6.6)), 10.0)
say("a far box where they stood for 3.6 s", r)
assert any("took their number" in line for _t, line in r.out), "the script must really hand the box her person's number"
assert r.stick < 0.1 and r.walked < 0.05, f"she walked {r.walked:.2f} m after a box that is not her person"
r = run(World(dist=1.2, part=episode(("phantom", 0.5, 0.20), 3.0, 6.6)), 10.0, ec=False)
assert r.stick < 0.1, "nor without eye_contact"
_print("does not leave them for a phantom box OK")

# ── 3. Told to follow / a walk-up: she arrives in front of them, whatever the detector boxes ─────
_print("walking up to someone standing still:")
for speed in (2.0, 3.4):
    for reports in (True, False):
        note = f"{speed} m/s" + ("" if reports else ", avatar does not report its speed")
        # Without her real speed the tape runs on a guess (NOMINAL_MPS): she stops nearer or further
        # by the same factor, but still in front of them
        keep = 0.5 if reports else 0.3
        for part in (None, "head", "upper"):
            r = run(World(dist=4.0, speed=speed, part=part, reports_speed=reports), 25.0, mode="follow")
            say(f"FOLLOW from 4 m, {part or 'whole'} box, {note}", r)
            assert r.closest >= keep and r.least_ahead > keep, f"follow: she got to {r.closest:.2f} m ({part})"
            assert r.walked >= 0.6, "and she does come closer"
            assert not r.luna._approaching and r.luna.osc.target[0] == 0.0, \
                "once she is there the follow controller lets go (it does not keep pushing against the stop)"
        r = run(World(dist=3.0, speed=speed, part="head", reports_speed=reports), 14.0,
                act=lambda l: l.approach_until(FOLLOW_STOP_HR + 0.05, timeout=6.0))
        say(f"her will's approach from 3 m, head box, {note}", r)
        assert r.closest >= keep and r.least_ahead > keep, f"approach_person: she got to {r.closest:.2f} m"
        r = run(World(dist=2.5, speed=speed, part="head", reports_speed=reports), 14.0,
                act=lambda l: l.approach_until(HUG_STOP_HR))
        say(f"hug from 2.5 m, head box, {note}", r)
        assert r.closest >= keep - 0.22 and r.least_ahead > keep - 0.22, f"hug: she got to {r.closest:.2f} m (inside them)"
        assert r.closest <= 1.6, "a hug still walks up close"
r = run(World(dist=5.0), 25.0, mode="follow")
say("FOLLOW from 5 m, whole box", r)
assert 0.6 <= r.end[0] <= 3.6 and r.walked >= 1.5, "with a clean detector she still walks up as before"
assert any("walking toward person" in line and "told to follow" in line for line in r.legs), r.legs
_print("stops in front of them OK")

# ── 4. Someone shorter than her camera, and the old tall avatar: the same holds ─────────────────
for eye, person in ((1.57, 0.9), (1.57, 1.6), (EYE, 0.9), (EYE, 1.9)):
    r = run(World(dist=4.0, eye=eye, person_h=person, speed=3.4), 25.0, mode="follow")
    say(f"FOLLOW, her eyes at {eye} m, they are {person} m tall", r)
    assert r.closest >= 0.5 and r.least_ahead > 0.5, f"eye {eye}, person {person}: she got to {r.closest:.2f} m"
    r = run(World(dist=2.5, eye=eye, person_h=person, speed=3.4), 14.0, act=lambda l: l.approach_until(HUG_STOP_HR))
    assert r.closest >= 0.28 and r.least_ahead > 0.28, f"hug, eye {eye}, person {person}: {r.closest:.2f} m"
_print("any height OK")

# ── 5. They really walk away: she still comes along ─────────────────────────────────────────────
r = run(World(dist=2.5, walk_away=lambda t: 1.2 if 2.0 <= t < 8.0 else 0.0), 20.0, mode="follow")
say("FOLLOW, they walk 7 m away", r)
assert r.walked >= 4.0 and r.end[0] <= 4.5 and r.closest >= 0.5, (r.walked, r.end)
r = run(World(dist=1.5, walk_away=lambda t: 1.0 if 3.0 <= t < 7.0 else 0.0), 25.0)
say("ROAM conversation, they walk 4 m away", r)
assert r.first is not None and r.walked >= 1.0, "in a conversation she still follows someone who really leaves"
assert r.closest >= 0.5
flick = lambda t: None if (t % 5.5) < 3.0 else "off"      # noqa: E731  her detector sees them 3 s, then 2.5 s nothing
r = run(World(dist=4.5, part=flick), 30.0, ec=False)
say("ROAM, they stand 4.5 m away, detector flickers, no eye_contact", r)
assert r.first is not None and r.first < 20.0, "she must not wait for ever for a steady look that never comes"
_print("still comes along OK")

# ── 6. Her eyes hang while she walks (GPU busy): the stick is let go, she does not walk on blind ─
r = run(World(dist=6.0, speed=3.4, part="head"), 12.0, mode="follow", stall=(3.0, 6.0))
blind = sum(max(0.0, f) for t, f, _ in r.trace if 3.0 + ps.FRESH_S + 0.3 <= t < 6.0) / 30
say("her eyes hang for 3 s on the way", r)
assert blind < 0.05, f"she kept the stick forward {blind:.2f} s without seeing anything"
assert r.closest >= 0.5 and r.least_ahead > 0.5, f"and after it she still stops in front of them, not at {r.closest:.2f} m"
_print("no walking on a stale look OK")

# ── 7. Her head sensors: nobody's head closer than about a metre, whatever the camera thinks ─────
for part in ("head", None):
    r = run(World(dist=4.0, speed=3.4, part=part, has_radar=True), 25.0, mode="follow")
    say(f"FOLLOW from 4 m with head sensors, {part or 'whole'} box", r)
    assert r.closest >= 0.95, f"with the head sensors she stops about {ps.RADAR_STOP_M} m away, got {r.closest:.2f}"
r = run(World(dist=2.5, speed=3.4, part="head", has_radar=True), 14.0, act=lambda l: l.approach_until(HUG_STOP_HR))
say("hug with head sensors", r)
assert 0.4 <= r.closest <= 0.9, f"a hug may come closer, but not inside them: {r.closest:.2f}"
_print("head sensors OK")

# ── 8. Her own walk ended on top of them: one small step back; when THEY step in, she stays ─────
space = ps.PersonalSpace(speed=lambda: None)
assert space.back_off(100.0, 0.95) == 0.0, "they stepped in close: she stands her ground"
t = 200.0
space.see(t, ps.read_box((300, 20, 340, 180), W, H, EYE, 0.0), True)
for k in range(12):
    space.gate(0.4, t + k / 30)
space.gate(0.0, t + 0.5)
assert space.back_off(t + 0.6, 0.95) == ps.BACK_STICK, "her own walk left her on top of them: step back"
back, k = 0, 0
while space.back_off(t + 0.6 + k / 30, 0.95) and k < 200:
    space.gate(ps.BACK_STICK, t + 0.6 + k / 30)
    k += 1
assert 0 < k < 60, f"one SMALL step back ({k / 30:.1f} s)"
assert space.back_off(t + 1.0 + k / 30, 0.95) == 0.0, "only one step"
assert space.back_off(t + 0.6, 0.5) == 0.0
_print("steps back only after her own walk OK")


# ── 9. The rules themselves (pure logic) ─────────────────────────────────────────────────────────
def person_box(dist, lo, hi, eye=EYE, pitch=0.0, width=0.45):
    w = World(dist=dist, eye=eye)
    w.pitch = pitch
    top, bot = w._screen(dist, 0.0, hi), w._screen(dist, 0.0, lo)
    hw = (width / 2) / dist
    return ((-hw + 1) * W / 2, (max(-1.0, top[1]) + 1) * H / 2, (hw + 1) * W / 2, (min(1.0, bot[1]) + 1) * H / 2)


for dist in (3.0, 4.0, 6.0):
    for pitch in (-3.0, 0.0, 4.0):
        look = ps.read_box(person_box(dist, 0.0, 1.6, pitch=pitch), W, H, EYE, pitch, TAN_V)
        assert look.whole and abs(look.floor_m - dist) < 0.05 * dist, (dist, pitch, look)
look = ps.read_box(person_box(1.2, 0.0, 1.6), W, H, EYE, 0.0, TAN_V)
assert look.cut_low and look.cut and not look.whole and look.floor_m is None, "legs below the picture: close, no floor line"
look = ps.read_box(person_box(1.2, 1.3, 1.6, width=0.22), W, H, EYE, 0.0, TAN_V)
assert not look.whole and not look.cut, f"a head is not a whole person {look}"
look = ps.read_box(person_box(1.2, 0.8, 1.6), W, H, EYE, 0.0, TAN_V)
assert not look.whole, f"an upper body is not a whole far-away person {look}"
far, near = (ps.read_box(person_box(d, 1.3, 1.6, width=0.22), W, H, EYE, 0.0, TAN_V) for d in (2.0, 1.6))
assert abs(ps.growth(far, near) - 2.0 / 1.6) < 0.02, "a head box grows like 1 / distance too"
cut_a, cut_b = (ps.read_box(person_box(d, 0.0, 1.6), W, H, EYE, 0.0, TAN_V) for d in (1.5, 1.2))
assert abs(ps.growth(cut_a, cut_b) - 1.5 / 1.2) < 0.03, "cut off below: the width still tells"
assert ps.read_box(person_box(3.0, 0.0, 1.6), W, H, 1.57, 0.0, TAN_V).floor_m > 3.5, "the floor line needs HER eye height"


cur = {"v": 0.0}                      # her real speed, as her avatar would report it


def fresh():
    cur["v"] = 0.0
    return ps.PersonalSpace(speed=lambda: cur["v"])


def walk_at(space, t, stick, seconds, speed, looks=None, by_sight=True):
    """Pushes the stick for a while; `looks(t, walked)` -> a Look every 0.3 s. Returns metres walked."""
    walked, k = 0.0, 0
    while k < round(seconds * 30):
        now = t + k / 30
        if looks is not None and k % 9 == 0:
            got = looks(now, walked)
            if got is not False:
                space.see(now, got, True)
        cur["v"] = max(0.0, space.gate(stick, now, by_sight)) * speed
        walked += cur["v"] / 30
        k += 1
    return walked


head_at = lambda d: ps.read_box(person_box(max(0.36, d), 1.3, 1.6, width=0.22), W, H, EYE, 0.0, TAN_V)  # noqa: E731
whole_at = lambda d: ps.read_box(person_box(d, 0.0, 1.6), W, H, EYE, 0.0, TAN_V)  # noqa: E731

space = fresh()
got = walk_at(space, 300.0, 1.0, 8.0, 2.0, looks=lambda t, w: head_at(3.0 - w))
assert 3.0 - got >= 0.5, f"walking at a head 3 m away she stops in front of it, not at {3.0 - got:.2f} m"
assert 3.0 - got <= 1.4, f"and she does get there ({3.0 - got:.2f} m)"
assert any("stopped" in line for line in space.news())

space = fresh()
got = walk_at(space, 400.0, 1.0, 5.0, 2.0, looks=lambda t, w: None)                # seen, but no box to measure (nametag)
assert got <= ps.HOPS_MAX * ps.HOP_M + 0.15, f"no idea how far they are: short steps only, not {got:.2f} m"
assert space.resting(405.0), "and she says so (the follow controller stops asking)"
got = walk_at(space, 405.0, 1.0, 5.0, 2.0, looks=lambda t, w: None)
assert got < 0.05, "no more steps until she knows more"
got = walk_at(space, 410.0 + ps.HOPS_FORGET_S, 1.0, 1.0, 2.0, looks=lambda t, w: None)
assert got > 0.2, "much later she may try again"
space = fresh()
got = walk_at(space, 450.0, 1.0, 5.0, 2.0, looks=lambda t, w: head_at(50.0))       # a box that does not grow as she walks
assert got > 5.0, "really is far away (or walking off): she keeps going"

space = fresh()
got = walk_at(space, 500.0, 1.0, 8.0, 2.0, looks=lambda t, w: whole_at(5.0 - w) if 5.0 - w > 2.3 else False)
assert 0.5 <= 5.0 - got <= 2.3, f"she walks the last stretch on the tape measure alone: ends {5.0 - got:.2f} m away"

got = walk_at(fresh(), 600.0, 1.0, 3.0, 2.0, by_sight=False)
assert got > 5.0, "nobody in view: a blind step is not held back"
assert walk_at(fresh(), 650.0, 1.0, 3.0, 2.0) == 0.0, "walking by sight needs a look"
space = fresh()
space.see(700.0, whole_at(5.0), True)
assert space.gate(1.0, 700.1) > 0.0 and space.gate(1.0, 700.0 + ps.FRESH_S + 0.2) == 0.0, "a stale look stops a walk by sight"
assert space.gate(1.0, 700.0 + ps.LOOK_VALID_S + 0.2, by_sight=False) > 0.0, "but not a blind step"
space = fresh()
space.see(800.0, whole_at(5.0), ahead=False)
assert space.distance(800.1) is None, "someone off to her side is not in the way"
space = fresh()
space.see(850.0, whole_at(5.0), True)
assert abs(space.distance(850.1) - 5.0) < 0.3, "the floor line gives metres"
space.see(851.0, whole_at(5.0), True, odo=space.odometer, taken=850.2)
assert space.distance(851.1) is None, "a picture that took 0.8 s to arrive is not measured with"

# the picture jumps while she walks: stop, whatever the box is
space = fresh()
got = walk_at(space, 900.0, 1.0, 2.0, 2.0, looks=lambda t, w: head_at(8.0 - w) if t < 901.4 else head_at((8.0 - w) / 2.2))
assert "jumped" in space.last_reason and space.gate(0.4, 902.01) == 0.0, (space.last_reason, got)
there = (8.0 - got) / 2.2
# ... she then counts as being with them, until they are clearly smaller again
for k in range(11):
    space.see(902.0 + 0.3 * k, head_at(there), True)
assert space.gate(0.4, 905.01) == 0.0 and space.resting(905.01), "long after the stop she is still 'with them'"
space.see(905.3, head_at(there * 1.05), True)
assert space.gate(0.4, 905.31) == 0.0
for k, grow in enumerate((1.15, 1.3, 1.45)):
    space.see(905.6 + 0.3 * k, head_at(there * grow), True)
assert space.gate(0.4, 906.21) > 0.0, "they walked off: she may move again"

# the detector's boxes wobble a few percent from look to look: she still stops in front of them
rnd = random.Random(7)


def wobbly(start):
    def looks(t, w):
        look, k = head_at(max(0.2, start - w)), 1.0 + rnd.uniform(-0.06, 0.06)
        return dataclasses.replace(look, hr=look.hr * k, wr=look.wr * k)
    return looks


ends = [start - walk_at(fresh(), 950.0, 1.0, 12.0, speed, looks=wobbly(start))
        for _ in range(20) for start in (2.0, 3.0, 4.5) for speed in (2.0, 3.4)]
assert min(ends) >= 0.6, f"wobbling boxes took her to {min(ends):.2f} m"
assert max(ends) <= 2.6, f"... or stopped her {max(ends):.2f} m short"
assert sorted(ends)[len(ends) // 2] >= 0.85, "and she usually keeps a little more than STOP_M (the margin for wobble)"

# her head sensors overrule a camera that sees plenty of room
for ahead, want, word in ((ps.Ahead(1.0, 0.5, False), 0.0, "head sensors"), (ps.Ahead(None, 0.85, True), 0.0, "front head sensor"),
                          (ps.Ahead(1.8, 0.3, False), ps.SLOW_STICK, ""), (ps.Ahead(None, 0.85, False), 1.0, ""),
                          (ps.Ahead(2.6, 0.2, False), 1.0, ""), (None, 1.0, "")):
    space = ps.PersonalSpace(speed=lambda: 0.0, radar=lambda ahead=ahead: ahead)
    space.see(980.0, whole_at(5.0), True)
    assert space.gate(1.0, 980.1) == want and word in space.last_reason, (ahead, space.last_reason)

# a hug may come closer
space = fresh()
space.come_close(1010.0)
got = walk_at(space, 1000.0, 1.0, 8.0, 2.0, looks=lambda t, w: head_at(3.0 - w))
assert ps.HUG_M - 0.25 <= 3.0 - got < ps.STOP_M + 0.1, f"hug distance, got {3.0 - got:.2f} m"
_print("rules OK")

# ── 10. Head sensors: real readings from her avatar (data/logs/radar_2026-12-26_01-24-02.jsonl) ──
LIVE = (  # six raw values -> what the recorder logged: (distance m, yaw degrees, + = her right)
    ({"Radar/R": 0.62601, "Radar/L": 0.76145, "Radar/U": 0.66381, "Radar/D": 0.71197, "Radar/F": 0.85631, "Radar/B": 0.57668}, 0.912, -27.4),
    ({"Radar/R": 0.82985, "Radar/L": 0.54013, "Radar/U": 0.63715, "Radar/D": 0.67605, "Radar/F": 0.72667, "Radar/B": 0.59678}, 1.017, 64.4),
    ({"Radar/R": 0.35711, "Radar/L": 0.63026, "Radar/U": 0.49811, "Radar/D": 0.45605, "Radar/F": 0.39686, "Radar/B": 0.57005}, 1.595, -122.9),
)
front, side, behind = (ps.radar_ahead(values.get) for values, _d, _yaw in LIVE)
assert front is not None and abs(front.distance - 0.912) < 0.01 and front.front_leads
assert side.distance is not None and not side.front_leads, "64 degrees to her right is still in front of her"
assert behind is not None and behind.distance is None and not behind.front_leads, "a head behind her is not in her way"
turned = ps.radar_ahead(LIVE[1][0].get, head_yaw=lambda: -30.0)    # her head is turned 30 degrees RIGHT: 94 right of her body
assert turned.distance is None, "the sensors turn with her head; 'in front' is in front of her BODY"
assert ps.radar_ahead(LIVE[1][0].get, head_yaw=lambda: 30.0).distance is not None      # head 30 left: 34 right of her body
assert ps.radar_ahead({}.get) is None and ps.radar_ahead(lambda name: None) is None, "an avatar without the sensors"
space = ps.PersonalSpace(speed=lambda: 2.0, radar=lambda: front)
assert space.gate(1.0, 1100.0, by_sight=False) == 0.0 and "head" in space.last_reason, "0.9 m in front: not one step"
space = ps.PersonalSpace(speed=lambda: 2.0, radar=lambda: behind)
assert space.gate(1.0, 1100.0, by_sight=False) > 0.0, "someone behind her does not stop her walking on"
space = ps.PersonalSpace(speed=lambda: 2.0, radar=lambda: ps.Ahead(distance=1.6, front=0.6, front_leads=True))
assert space.gate(1.0, 1100.0, by_sight=False) == ps.SLOW_STICK, "someone within reach ahead: slowly"
space = ps.PersonalSpace(speed=lambda: 2.0, radar=lambda: ps.Ahead(distance=None, front=0.85, front_leads=True))
assert space.gate(1.0, 1100.0, by_sight=False) == 0.0, "the raw front sensor alone is enough"
os.environ["VRCHAT_HEAD_RADAR"] = "false"
assert ps.radar_ahead(LIVE[0][0].get) is None
os.environ.pop("VRCHAT_HEAD_RADAR")
_print("head sensor rule OK (checked against live readings)")


# ── 11. The real stick code asks before every forward push (VRChatOSC) ───────────────────────────
async def real_sticks():
    osc_mod.time = _real_time
    sent, asked = [], []
    osc = object.__new__(VRChatOSC)
    osc.use_vr = True
    osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
    sticks = {}
    osc.vr_tracker = types.SimpleNamespace(
        set_locomotion=lambda **k: sticks.update({a: b for a, b in k.items() if b is not None}),
        reset_locomotion=lambda: sticks.update(strafe=0.0, forward=0.0, turn=0.0))
    osc._move_lock = asyncio.Lock()
    osc._drive_target, osc._drive_target_ts, osc._drive_task, osc.drive_state = (0.0, 0.0), 0.0, None, (0.0, 0.0)
    osc.set_param = lambda *a, **k: None
    allow = {"on": True}

    def gate(forward, now, by_sight):
        asked.append((forward, by_sight))
        return forward if allow["on"] or forward <= 0 else 0.0

    osc.forward_gate = gate
    osc.start_drive()
    for _ in range(6):
        osc.set_drive(0.8, 0.0)
        await asyncio.sleep(0.1)
    assert osc.drive_state[0] > 0.6 and asked and all(by for _f, by in asked), "the follow drive asks, as a walk by sight"
    allow["on"] = False
    for _ in range(4):
        osc.set_drive(0.8, 0.0)
        await asyncio.sleep(0.1)
    assert osc.drive_state[0] == 0.0 and sticks["forward"] == 0.0, "told no, the stick comes back to the middle"
    assert [v for a, v in sent if a == "/input/Vertical"][-1] == 0.0
    # a blind step ([action:curious_approach]): the digital button is let go too
    asked.clear(), sent.clear()
    await osc.move(vertical=0.7, duration=0.5)
    forward_button = [v for a, v in sent if a == "/input/MoveForward"]
    pushed = [v for a, v in sent if a == "/input/Vertical" and v > 0.0]
    assert asked and not any(by for _f, by in asked), "a blind step asks too, as a blind step"
    assert forward_button[:2] == [1, 0] and forward_button[-1] == 0 and not pushed, (forward_button, pushed[:3])
    allow["on"] = True
    asked.clear(), sent.clear()
    await osc.move(vertical=0.7, duration=0.5)
    assert max(v for a, v in sent if a == "/input/Vertical") > 0.5, "allowed, the step is as before"
    sent.clear()
    await osc.move(vertical=-0.7, duration=0.3)
    assert min(v for a, v in sent if a == "/input/Vertical") < -0.5, "a step back is never held"
    osc.forward_gate = lambda *a: 1 / 0
    sent.clear()
    await osc.move(vertical=0.7, duration=0.3)
    assert max(v for a, v in sent if a == "/input/Vertical") > 0.5, "a broken check never freezes her legs"
    osc._drive_task.cancel()


asyncio.run(real_sticks())
_print("stick code asks first OK")

# ── 12. VRCHAT_PERSONAL_SPACE=false: nothing is checked, as before ───────────────────────────────
os.environ["VRCHAT_PERSONAL_SPACE"] = "false"
assert not ps.enabled() and ps.make() is None and ps.for_avatar(types.SimpleNamespace(get=lambda n: None)) is None
osc_mod.time = vl.time
r = run(World(dist=4.0, speed=3.4, part="head"), 25.0, mode="follow")
assert r.luna.personal_space is None and r.luna.osc.forward_gate is None
assert r.closest < 0.5, "switched off, a head-only box walks her into them again (the old behaviour)"
os.environ.pop("VRCHAT_PERSONAL_SPACE")
assert ps.enabled() and isinstance(ps.make(), ps.PersonalSpace)
_print("off switch OK")
_print("\nALL PERSONAL-SPACE CHECKS PASSED")
