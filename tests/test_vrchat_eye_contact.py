"""Eye contact survives a flaky detector: she keeps facing the person she is with (no VRChat).

Her session logs show "[eyes] locked on person #N" about ten times a minute with ONE person in the
room: the detector's track of that person keeps dying. Part 2 replays that pattern against the real
perception loop, tracker, group gaze and 60 Hz pose stream, with a simulated camera on her head, and
measures where her face points.
"""
import contextlib
import io
import math
import os
import random
import re
import sys
import types
from pathlib import Path

os.environ["VRCHAT_EYE_HEIGHT"] = "1.57"          # no registry lookup: the same on every machine
os.environ.pop("VRCHAT_EYE_CONTACT", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
import platforms.vrchat.vr_tracker as vt  # noqa: E402
from platforms.vrchat import eye_contact  # noqa: E402
from platforms.vrchat.eye_contact import EyeContact  # noqa: E402
from platforms.vrchat.group_gaze import GroupGaze  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402

W, H, DT = 640, 360, 0.2
KAI = (270, 40, 370, 340)            # the person she is talking to: centre, full body
KAI_HEAD = (290, 40, 350, 130)       # the same person when the detector only boxes their head
MIKA = (40, 60, 130, 330)            # someone else, off to the left


def setup(boxes, frames=3):
    """A tracker + group gaze + eye contact that have been looking at `boxes` for a few frames."""
    pt = PersonTracker()
    gg = GroupGaze(pt)
    ec = EyeContact(pt, gg)
    for k in range(frames):
        look(pt, gg, ec, boxes, k * DT)
    return pt, gg, ec, frames * DT


def look(pt, gg, ec, boxes, now, one_on_one=True, use_ec=True):
    """One perception frame, in the order vrchat_luna runs it. Returns the track she looks at."""
    pt.update(boxes, now, W)
    if use_ec:
        ec.reacquire(now, W, one_on_one=one_on_one)
    target = gg.target(now, W, H)
    if use_ec:
        ec.note(now, W)
    return target


# ── 1. The pieces ─────────────────────────────────────────────────────────────────────────────────

# 1a. The detector suddenly boxes only her person's head. For the tracker that is a new person; she
#     used to wait 2 s (looking at nothing) before accepting it.
pt, gg, ec, t = setup([KAI])
kai = gg.home_id
old = look(pt, gg, ec, [KAI_HEAD], t, use_ec=False)
assert old is None, "old behaviour: the box in front of her is ignored because its number changed"
pt, gg, ec, t = setup([KAI])
kai = gg.home_id
seen = look(pt, gg, ec, [KAI_HEAD], t)
assert seen is not None and seen.id == kai and not pt.lock_changed, "the same person, at once, no re-lock"
assert len(pt.tracks) == 1, [tr.id for tr in pt.tracks]
print("her person under a new number is still her person OK")

# 1b. In a group a box that appears far from her person is somebody else; one right where her
#     person stood is them.
pt, gg, ec, t = setup([KAI, MIKA])
kai = gg.home_id
far = (520, 60, 610, 330)
assert look(pt, gg, ec, [MIKA, far], t, one_on_one=False) is None, "a stranger far away is not adopted"
assert gg.home_id == kai
pt, gg, ec, t = setup([KAI, MIKA])
kai = gg.home_id
seen = look(pt, gg, ec, [MIKA, KAI_HEAD], t, one_on_one=False)
assert seen is not None and seen.id == kai
print("group: only a box where her person stood is taken for them OK")

# 1c. One other player in the room: whoever she sees is them, wherever the box is
pt, gg, ec, t = setup([KAI])
kai = gg.home_id
elsewhere = (500, 100, 560, 190)
assert look(pt, gg, ec, [elsewhere], t, one_on_one=True) is None, "one frame could be a flicker of scenery"
seen = look(pt, gg, ec, [elsewhere], t + DT, one_on_one=True)
assert seen is not None and seen.id == kai and len(pt.tracks) == 1
print("one-on-one: any body is her person OK")

# 1d. The detector sees nothing at all for 5 s (longer than the tracker remembers anyone), then
#     the person is there again: same person, and the name tied to them is still tied to them.
pt, gg, ec, t = setup([KAI])
kai = gg.home_id
gg.look_at("kai", 0.0, W, t, "addressed")
assert gg.bindings == {"kai": kai}
for k in range(25):
    look(pt, gg, ec, [], t + k * DT)
assert gg.look_at("kai", None, W, t + 5.0, "addressed") == kai, "she still knows who Kai is"
seen = look(pt, gg, ec, [KAI], t + 5.0)
assert seen is not None and seen.id == kai and gg.bindings == {"kai": kai}
for k in range(1, 60):                      # ...but not forever: 12 s of nothing and they are gone
    look(pt, gg, ec, [], t + 5.0 + k * DT)
assert pt.get(kai) is None and ec.person_id is None
print("remembered through a 5 s blink, forgotten after a long absence OK")

# 1e. Holding: out of sight, but last seen standing still in the middle of her view = her detector
#     blinked, keep facing them. Last seen at the edge or walking off = they really left.
pt, gg, ec, t = setup([KAI])
look(pt, gg, ec, [], t)
assert ec.holding(t + 1.0) and ec.holding(t + eye_contact.HOLD_S - 0.5)
assert not ec.holding(t + eye_contact.HOLD_S + 0.5), "not forever"
pt, gg, ec, t = setup([(590, 40, 640, 340)])
look(pt, gg, ec, [], t)
assert not ec.holding(t + 1.0), "last seen at the edge of her view: they walked out"
pt, gg, ec = PersonTracker(), None, None
gg = GroupGaze(pt)
ec = EyeContact(pt, gg)
for k in range(6):                           # walking across her view, 60 px a frame
    look(pt, gg, ec, [(100 + 60 * k, 40, 200 + 60 * k, 340)], k * DT)
look(pt, gg, ec, [], 6 * DT)
assert not ec.holding(6 * DT + 0.5), "last seen walking across: they walked out"
print("holds for a blink, not for someone who left OK")

# 1f. Off switch
os.environ["VRCHAT_EYE_CONTACT"] = "false"
assert not eye_contact.enabled()
os.environ.pop("VRCHAT_EYE_CONTACT")
assert eye_contact.enabled()
print("off switch OK")


# 1g. Where her person is relative to her BODY must not change when she turns her head on purpose.
#     (It did: a smoothed screen position was mixed with an unsmoothed head angle, at the wrong scale.)
from platforms.vrchat.eye_contact import ViewScale  # noqa: E402

ec = EyeContact(PersonTracker(), None, ViewScale(90.0))
ec.sight(0.0, 0.0, 0.0, fresh=True)
for k, yaw in enumerate((6.0, 12.0, 15.0, 15.0, 15.0)):          # thinking glance: head goes 15 deg left
    ec.sight(0.3 * (k + 1), math.tan(math.radians(yaw)), yaw)    # ...so he slides right in a 90 deg view
    assert abs(ec.bearing_units()) < 0.02, (yaw, ec.bearing_units())
old_way = math.tan(math.radians(15.0)) - 15.0 / 34.0             # screen offset minus yaw / 34
assert abs(old_way) > 0.12, "the old sum reads this glance as him standing off to one side (it steers on > 0.12)"
assert abs(ec.units(math.tan(math.radians(20.0))) * 34.0 - 20.0) < 0.01, "a screen offset in real degrees"
print("a glance of her own no longer looks like he moved OK")

# 1h. She checks how wide her view is from her own glances at someone standing still
for true_fov in (68.0, 90.0, 104.0):
    half = math.tan(math.radians(true_fov / 2.0))
    view, now = ViewScale(), 0.0
    for k in range(12):                                          # glance 12 deg to a side and back, 12 times
        for yaw in (0.0, 0.0, 12.0, 12.0, 12.0, 0.0):
            now += 0.25
            view.learn(now, math.tan(math.radians(yaw + 3.0)) / half, yaw, 0.0, 1)
    assert abs(view.fov_deg - true_fov) < 4.0, (true_fov, view.fov_deg)
view, now = ViewScale(), 0.0
for k in range(12):                                              # he walks and her neck follows: not a glance
    for yaw in (0.0, 0.0, 12.0, 12.0, 12.0, 0.0):
        now += 0.25
        view.learn(now, 0.02, yaw, yaw, 1)
assert not view.samples and abs(view.fov_deg - 90.0) < 0.01, "following a walking person teaches her nothing"
os.environ["VRCHAT_VIEW_FOV"] = "100"
assert abs(ViewScale().fov_deg - 100.0) < 0.01 and ViewScale().fixed
os.environ.pop("VRCHAT_VIEW_FOV")
print("measures her own view width (68 / 90 / 104 degrees) OK")


# 1i. A neighbour cannot inherit her person's number. Two people stand 112-144 px apart and the
#     detector drops both; the neighbour's box is the first to come back. (It used to take Kai's number:
#     a box up to 141 px from where he stood, or 160 px for a "new" one, was accepted as him.)
def neighbour(gap):
    return (320 + gap - 45, 60, 320 + gap + 45, 330)


def neighbour_takes_number(gap, strict):
    os.environ["VRCHAT_EYE_STRICT"] = "true" if strict else "false"
    try:
        pt, gg, ec, t = setup([KAI, neighbour(gap)])
    finally:
        os.environ.pop("VRCHAT_EYE_STRICT")
    kai = gg.home_id
    assert pt.get(kai).box == KAI
    for k in range(18):                              # 3.6 s of nothing: a normal dropout for both
        look(pt, gg, ec, [], t + k * DT, one_on_one=False)
    look(pt, gg, ec, [neighbour(gap)], t + 18 * DT, one_on_one=False)
    look(pt, gg, ec, [neighbour(gap)], t + 19 * DT, one_on_one=False)
    carrier = pt.get(kai)
    return carrier is not None and carrier.seen_now and carrier.box == neighbour(gap)


for gap in (112, 128, 144):
    assert neighbour_takes_number(gap, strict=False), f"the old rule reproduces the fault at {gap} px"
    assert not neighbour_takes_number(gap, strict=True), f"{gap} px: the neighbour has Kai's number"
# The same dropout with Kai's own box coming back (whole, or only his head): still Kai, at once
for back in (KAI, KAI_HEAD):
    pt, gg, ec, t = setup([KAI, neighbour(128)])
    kai = gg.home_id
    for k in range(8):                               # 1.6 s: under the 2 s after which she re-picks
        look(pt, gg, ec, [], t + k * DT, one_on_one=False)
    seen = look(pt, gg, ec, [back, neighbour(128)], t + 8 * DT, one_on_one=False)
    assert seen is not None and seen.id == kai and seen.box == back, (back, seen)
# Kai's detection drops in the very frame the neighbour's comes back: nobody swaps
pt, gg, ec, t = setup([KAI, neighbour(128)])
kai = gg.home_id
other = next(tr.id for tr in pt.tracks if tr.id != kai)
for k in range(20):                                  # the neighbour is gone 4 s (longer than the old 3 s memory)
    look(pt, gg, ec, [KAI], t + k * DT, one_on_one=False)
look(pt, gg, ec, [neighbour(128)], t + 20 * DT, one_on_one=False)
assert pt.get(kai) is not None and not pt.get(kai).seen_now, "Kai is hidden, not standing where the neighbour is"
assert pt.get(other) is not None and pt.get(other).box == neighbour(128), "the neighbour kept their own number"
print("a neighbour 112-144 px away cannot take her person's number OK")


# 1j. The same thing counted over five minutes of a flickery detector (every body's box dies for
#     2-4.5 s every few seconds, half the time leaving a head-only box), 2 and 3 people in view.
def crowd_run(n, gap, seed, strict, secs=300.0):
    """(share of frames the name 'kai' sits on someone else's body, share of frames her look is on Kai)."""
    os.environ["VRCHAT_EYE_STRICT"] = "true" if strict else "false"
    rng = random.Random(seed)
    pt = PersonTracker()
    gg = GroupGaze(pt, rng.random)
    ec = EyeContact(pt, gg)
    os.environ.pop("VRCHAT_EYE_STRICT")
    spots = [320 - gap * (n - 1) / 2 + gap * i for i in range(n)]
    state = [["on", 0.0] for _ in range(n)]
    named, wrong, on_body, on_kai, frames, t = False, 0, 0, 0, 0, 0.0
    while t < secs:
        boxes = []
        for i, cx in enumerate(spots):
            st, until = state[i]
            if t >= until:
                if st == "on" and until > 0:
                    st, until = ("head" if rng.random() < 0.5 else "off"), t + rng.uniform(2.2, 4.5)
                else:
                    st, until = "on", t + rng.uniform(2.5, 5.0)
                state[i] = [st, until]
            j = rng.uniform(-6, 6)
            if st == "on":
                boxes.append((cx - 45 + j, 60, cx + 45 + j, 330))
            elif st == "head":
                boxes.append((cx - 25 + j, 60, cx + 25 + j, 150))
        pt.update(boxes, t, W)
        ec.reacquire(t, W, one_on_one=False)
        if not named and state[0][0] == "on":         # his nametag is read once, over his own box
            named = gg.look_at("kai", spots[0] / (W / 2) - 1.0, W, t, "answering") is not None
        target = gg.target(t, W, H)
        ec.note(t, W)
        frames += 1
        carrier = pt.get(gg.bindings.get("kai"))
        if carrier is not None and carrier.seen_now:
            on_body += 1
            wrong += min(range(n), key=lambda i: abs(carrier.cx - spots[i])) != 0
        if target is not None:
            on_kai += min(range(n), key=lambda i: abs(target.cx - spots[i])) == 0
        t += DT
    return wrong / max(1, on_body), on_kai / frames


for n in (2, 3):
    for gap in (112, 128, 144):
        old = [crowd_run(n, gap, s, strict=False) for s in range(6)]
        new = [crowd_run(n, gap, s, strict=True) for s in range(6)]
        old_wrong, new_wrong = sum(r[0] for r in old) / 6, sum(r[0] for r in new) / 6
        print(f"{n} people {gap} px apart: 'kai' on the wrong body {old_wrong * 100:3.0f}% -> {new_wrong * 100:3.1f}% "
              f"of frames; her look on Kai {sum(r[1] for r in old) / 6 * 100:3.0f}% -> "
              f"{sum(r[1] for r in new) / 6 * 100:3.0f}%")
        assert old_wrong > 0.20, "the simulation reproduces the review's finding"
        assert new_wrong < 0.02, (n, gap, new_wrong)
print("five minutes of flicker with 2 and 3 people: his name stays on his body OK")


# ── 2. Closed loop: the real perception loop + pose stream, a simulated camera and person ─────────
# Camera: her head, pinhole, 90 deg wide and tall (driver_luna.cpp GetProjectionRaw is -1..1 both ways).
# Body: a turn command of 1.0 rotates her 140 deg/s (assumed; only how far she swings depends on it).

class StopSim(BaseException):
    pass


class Sim:
    def __init__(self, bearing=0.0, mode="roam", end=120.0, seed=3, flaky=True, walk=0.0, fov=90.0):
        self.t = self.t0 = 1000.0
        self.end = self.t0 + end
        self.bearing = bearing             # where Kai stands, degrees, + = to her right
        self.walk = walk                   # he walks +-`walk` degrees around that, every 12 s
        self.mode = mode
        self.half_tan = math.tan(math.radians(fov / 2.0))   # her view: a pinhole camera `fov` degrees wide and tall
        self.body_swing, self.unseen_s = 0.0, 0.0
        self.body_yaw = 0.0                # her body in the room, degrees, + = left (like head yaw)
        self.turns, self.pulses, self.drive_turn = [], 0, 0.0
        self.events, self.samples, self.tag = [], [], "idle"
        self.vr = vt.VirtualVRPoseController(natural=True, rng=random.Random(seed))
        self.vr.eye_height = 1.57
        self._tick = self.t
        self._rng = random.Random(seed)
        self._flaky = flaky
        self._det = ["on", None]           # detector state, until
        self.vr._compute_poses(self.t)

    def kai(self):
        if not self.walk:
            return self.bearing
        return self.bearing + self.walk * math.sin(2 * math.pi * (self.t - self.t0) / 12.0)

    def head(self):
        s = self.vr._smooth_state
        return self.body_yaw + s[4], s[3]

    def box(self, head_yaw, head_pitch):
        """Kai (1.5 m tall, 0.5 m wide, 1.2 m away) as a box in her 640x360 view, or None."""
        b, dist, tall, wide = math.radians(self.kai()), 1.2, 1.5, 0.5
        cx, cz = math.sin(b) * dist, -math.cos(b) * dist
        yaw, pit = math.radians(head_yaw), math.radians(head_pitch)
        xs, ys = [], []
        for sx in (-0.5, 0.5):
            for y in (0.0, tall):
                x, yy, z = cx + math.cos(b) * sx * wide, y - 1.57, cz + math.sin(b) * sx * wide
                x1 = x * math.cos(yaw) - z * math.sin(yaw)
                z1 = x * math.sin(yaw) + z * math.cos(yaw)
                y2 = yy * math.cos(pit) + z1 * math.sin(pit)
                z2 = -yy * math.sin(pit) + z1 * math.cos(pit)
                if -z2 <= 0.05:
                    return None
                xs.append((x1 / -z2 / self.half_tan + 1) * W / 2)
                ys.append((1 - y2 / -z2 / self.half_tan) * H / 2)
        x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
        c = (max(0, x1), max(0, y1), min(W, x2), min(H, y2))
        if c[2] - c[0] < 0.35 * (x2 - x1) or c[3] - c[1] < 0.25 * (y2 - y1):
            return None                    # mostly outside her view
        return (*c, 0.5)

    def detect(self, box):
        """The detector the logs describe: sees him a few seconds, then for a few seconds returns
        either nothing or only his head (a much smaller box)."""
        if not self._flaky:
            return [box] if box else []
        state, until = self._det
        if until is None or self.t >= until:
            if state == "on" and until is not None:
                state = "head" if self._rng.random() < 0.5 else "off"
                until = self.t + self._rng.uniform(2.2, 4.5)
            else:
                state, until = "on", self.t + self._rng.uniform(2.5, 5.0)
            self._det = [state, until]
        if box is None or state == "off":
            return []
        if state == "head":
            x1, y1, x2, y2, c = box
            w, h = x2 - x1, y2 - y1
            return [(x1 + w * 0.25, y1, x2 - w * 0.25, y1 + h * 0.5, c)]
        return [box]

    def advance(self, dt):
        end = self.t + dt
        while self._tick + 1 / 60 <= end + 1e-9:
            self._tick += 1 / 60
            self.t = self._tick
            if self.t >= self.end:
                raise StopSim
            for ev in [e for e in self.events if e[0] <= self.t]:
                self.events.remove(ev)
                ev[1]()
            rate = -140.0 * self.drive_turn
            for until, r in list(self.turns):
                if self.t >= until:
                    self.turns.remove((until, r))
                else:
                    rate += r
            self.body_yaw += rate / 60
            self.vr._compute_poses(self.t)
            yaw, pitch = self.head()
            face_pitch = math.degrees(math.atan2(1.5 * 0.89 - 1.57, 1.2))
            self.samples.append((self.t - self.t0, math.hypot(yaw + self.kai(), pitch - face_pitch), self.tag))
            self.body_swing = max(self.body_swing, abs(self.body_yaw + self.bearing))
            if self.box(yaw, pitch) is None:
                self.unseen_s += 1 / 60
        self.t = end

    def at(self, t_rel, fn):
        self.events.append((self.t0 + t_rel, fn))


def conversation(sim, luna, period=16.0):
    """Every 16 s: Kai talks for 4 s (she listens), she thinks 2 s, answers for 5 s with a gesture."""
    emotions = ("teasing", "smug", "annoyed", "excited", "happy")
    actions = ("shrug_big", "stare_smug", "point", "sassy_react")
    for i in range(int((sim.end - sim.t0) // period) + 1):
        base = 4.0 + i * period

        def listen():
            sim.tag = "listening"
            sim.vr.set_listening(True)
            luna.last_user_activity = sim.t

        def think():
            sim.tag = "thinking"
            sim.vr.set_listening(False)
            luna._set_thinking(True)

        def speak(emo=emotions[i % 5], act=actions[i % 4]):
            sim.tag = "speaking"
            luna._set_thinking(False)
            luna.speaking = True
            sim.vr.set_emotion(emo)
            sim.vr.trigger_pose(act, 2.8)
            sim.vr.set_speaking(True)

        def done():
            sim.tag = "idle"
            luna.speaking = False
            sim.vr.set_speaking(False)
            sim.vr.set_emotion("neutral")

        for off, fn in ((0.0, listen), (4.0, think), (6.0, speak), (11.0, done)):
            sim.at(base + off, fn)


def run(sim, eye_contact_on=True, talk=True):
    """Runs the real LunaInVRChat.perception_loop against the simulation. Returns a summary dict."""
    # "before" runs are the old body all the way: turn pulses with their old fixed seconds (turn_size.py)
    os.environ["VRCHAT_TURN_SIZE"] = "true" if eye_contact_on else "false"
    clock = types.SimpleNamespace(time=lambda: sim.t, monotonic=lambda: sim.t)
    vl.time = vt.time = clock

    class Sleep:
        def __init__(self, dt):
            self.dt = dt

        def __await__(self):
            sim.advance(self.dt)
            return None
            yield

    async def to_thread(fn, *a, **k):
        return fn(*a, **k)

    vl.asyncio = types.SimpleNamespace(sleep=Sleep, to_thread=to_thread)
    shot = {}

    def capture(*a, **k):
        shot["head"] = sim.head()
        sim.advance(0.03)
        return types.SimpleNamespace(size=(W, H))

    def detect(_frame):
        box = sim.box(*shot["head"])
        sim.advance(0.05)
        return sim.detect(box)

    vl.capture_luna_vrchat_frame, vl.detect_avatars_yolo = capture, detect
    vl.detect_nametag_2d = lambda _frame: (False, 0.0, 0.0, 0.0)

    class OSC:
        vr_tracker = sim.vr
        _move_lock = types.SimpleNamespace(locked=lambda: bool(sim.turns))
        drive_state = (0.0, 0.0)

        def set_drive(self, f, t):
            self.drive_state, sim.drive_turn = (f, t), t

        def stop_drive(self):
            self.drive_state, sim.drive_turn = (0.0, 0.0), 0.0

        def set_eyes(self, **k):
            pass

        def turn(self, speed, duration):   # + = turn right = her body yaw (left +) goes down
            sim.turns.append((sim.t + duration, -140.0 * speed))
            sim.pulses += 1

    luna = object.__new__(vl.LunaInVRChat)
    luna.osc, luna.use_vr, luna.thinking, luna.speaking = OSC(), True, False, False
    luna._bg_tasks, luna._bg = set(), lambda coro: None
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": sim.mode, "players": ["Kai"]})
    luna.last_user_activity = sim.t if sim.mode != "chill" else 0.0
    luna.motion = vl.MotionLearner(path=None, enabled=False)
    luna._approach_goal, luna._stuck_until, luna.is_seated, luna.avatar = None, 0.0, False, None
    luna.person_tracker = PersonTracker()
    luna._trk_last_yaw, luna._body_turn_ts, luna._lock_since = None, 0.0, 0.0
    luna.group_gaze = GroupGaze(luna.person_tracker)
    luna.eye_contact = EyeContact(luna.person_tracker, luna.group_gaze) if eye_contact_on else None
    luna._wake_will, luna._lost_wake_sent = (lambda: None), True
    if talk:
        conversation(sim, luna)
    out = io.StringIO()
    loop = luna.perception_loop()
    try:
        with contextlib.redirect_stdout(out):
            loop.send(None)
    except StopSim:
        pass
    finally:
        loop.close()
    err = [e for t, e, _tag in sim.samples if t >= 3.0]
    locks = [int(n) for n in re.findall(r"locked on person #(\d+)", out.getvalue())]
    return {"mean": sum(err) / len(err), "off15": sum(e > 15.0 for e in err) / len(err),
            "turned_away": sim.pulses, "locks": len(locks), "people": len(set(locks)),
            "body_swing": sim.body_swing, "out_of_view_s": sim.unseen_s,
            "fov": luna.eye_contact.view.fov_deg if luna.eye_contact else None}


def line(name, r):
    return (f"{name}: face {r['mean']:4.1f} deg off him on average, over 15 deg off {r['off15'] * 100:3.0f}% of the "
            f"time; body swung {r['body_swing']:3.0f} deg away; he left her view for {r['out_of_view_s']:4.1f} s; "
            f"{r['turned_away']:2d} body turn pulses; {r['locks']:2d} locks on {r['people']:2d} 'people'")


# 2a. Roam (her default), a steady detector, Kai stands still in front of her and they talk. Her
#     own thinking glance used to be read as "he stepped to the side": her body went after it.
old = run(Sim(flaky=False), eye_contact_on=False)
new = run(Sim(flaky=False))
print(line("steady detector, before", old))
print(line("steady detector, now   ", new))
assert old["body_swing"] > 20.0 and old["out_of_view_s"] > 0.5, "the simulation reproduces her body following her glance"
assert new["body_swing"] < 8.0 and new["out_of_view_s"] == 0.0 and new["turned_away"] == 0, new
assert new["mean"] < old["mean"] and new["off15"] <= old["off15"], (new, old)
print("her own glances no longer turn her body away from him OK")

# 2b. The detector her logs describe (his track dies every few seconds). Kai has not moved.
for seed in (3, 5):
    old = run(Sim(seed=seed), eye_contact_on=False)
    new = run(Sim(seed=seed))
    print(line(f"flaky detector {seed}, before", old))
    print(line(f"flaky detector {seed}, now   ", new))
    assert old["turned_away"] >= 5 and old["off15"] > 0.30 and old["body_swing"] > 25.0, \
        "the simulation reproduces her turning away from someone standing still"
    assert new["turned_away"] == 0 and new["people"] == 1 and new["out_of_view_s"] == 0.0, new
    assert new["off15"] < 0.20 and new["mean"] < 9.0 and new["body_swing"] < 8.0, new
print("flaky detector, Kai standing in front of her: she stays on him OK")

# 2c. Chill: the same detector gives the same churn as her logs (about ten "new people" a minute)
#     and she now knows it is one person; with Kai walking back and forth her face follows him better
old = run(Sim(mode="chill"), eye_contact_on=False)
new = run(Sim(mode="chill"))
assert old["locks"] >= 16 and old["people"] >= 14, old
assert new["people"] == 1 and new["mean"] <= old["mean"] + 0.5, (new, old)
old = run(Sim(mode="chill", walk=25.0), eye_contact_on=False)
new = run(Sim(mode="chill", walk=25.0))
print(line("Kai walking around, before", old))
print(line("Kai walking around, now   ", new))
assert new["mean"] < old["mean"] - 3.0 and new["off15"] < old["off15"] - 0.15, (new, old)
print("chill: one person instead of twenty, and she follows him when he walks OK")

# 2d. If her view is really 68 degrees wide (what the old code assumed) she still does at least as
#     well as before, and her own measurement moves toward the truth
old = run(Sim(fov=68.0), eye_contact_on=False)
new = run(Sim(fov=68.0))
print(line("68 deg view, before", old))
print(line("68 deg view, now   ", new) + f"; she measured {new['fov']:.0f} deg")
assert new["turned_away"] == 0 and new["mean"] < old["mean"] and new["off15"] < old["off15"], (new, old)
assert new["fov"] < 84.0, new["fov"]
still = run(Sim(mode="chill", flaky=False))
assert abs(still["fov"] - 90.0) < 6.0, still["fov"]
print("works whichever of the two view widths is the real one OK")

print("\nALL EYE CONTACT CHECKS PASSED")
