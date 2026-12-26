"""She stays with the person she is talking to (stay_close.py, and the stick hand-over in osc.py). No VRChat.

Part 1 runs her REAL perception loop (LunaInVRChat.perception_loop: person tracker -> group gaze ->
follow controller) on scripted YOLO boxes with a fake clock, and adds up what her walking stick did.
The scripts are what her logs show in a room with one other player: the box of the person in front
of her drops out and a small far-away box takes the lock for a few seconds, or they step in close.
"""
import asyncio
import os
import sys
import traceback
import types
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat import stay_close  # noqa: E402
from platforms.vrchat.group_gaze import GroupGaze  # noqa: E402
from platforms.vrchat.motion import FOLLOW_STOP_HR, compute_approach, ramp_step  # noqa: E402
from platforms.vrchat.osc import VRChatOSC  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402

W, H, TICK, T0 = 640, 360, 0.2, 1000.0
WALK_M_PER_S = 2.0          # roughly VRChat's walking speed at full stick; only used to print metres
IMG = Image.new("RGB", (W, H))
clock = {"t": T0}
errors: list[str] = []      # perception_loop swallows exceptions: a broken harness must not pass quietly


def box(ox: float, hr: float):
    """A YOLO box for someone at screen offset `ox` (-1..1) filling `hr` of the frame height."""
    h, cx = hr * H, W / 2 + ox * W / 2
    return (cx - 0.2 * h, (H - h) / 2, cx + 0.2 * h, (H + h) / 2, 0.6)


class FakeOSC:
    """Records the follow controller's stick targets and eases them the way VRChatOSC._drive_loop does."""
    def __init__(self):
        self.target, self.drive_state, self.turns, self.trace = (0.0, 0.0), (0.0, 0.0), [], []
        self._move_lock = asyncio.Lock()
        self.vr_tracker = types.SimpleNamespace(
            head_yaw=lambda: 0.0, head_extra=lambda: (0.0, 0.0), looking_away=lambda: False,
            nudge_gaze=lambda *a, **k: None, set_reach_target=lambda *a, **k: None,
            relax_gaze=lambda *a, **k: None, set_gaze_target=lambda *a, **k: None)

    def set_drive(self, forward, turn=0.0): self.target = (forward, turn)
    def stop_drive(self): self.target = (0.0, 0.0)
    def set_eyes(self, **k): pass
    async def turn(self, speed, duration): self.turns.append((clock["t"] - T0, speed))

    def step(self):
        """One perception tick of the 30 Hz drive loop."""
        f, t = self.drive_state
        for _ in range(6):
            f = ramp_step(f, self.target[0], 1 / 30, VRChatOSC.DRIVE_ACCEL, VRChatOSC.DRIVE_DECEL)
            t = ramp_step(t, self.target[1], 1 / 30, VRChatOSC.DRIVE_TURN_ACCEL, VRChatOSC.DRIVE_TURN_ACCEL * 1.5)
            self.trace.append((clock["t"] - T0, f, t))
        self.drive_state = (f, t)


def run(script, seconds: float, mode: str = "roam"):
    """Plays `script(t) -> boxes` through her perception loop. Someone spoke to her a second before it
    starts, so in roam mode she is "in a conversation" for the whole run. Returns (luna, summary)."""
    clock["t"] = T0
    luna = object.__new__(vl.LunaInVRChat)
    osc = luna.osc = FakeOSC()
    luna.use_vr, luna.thinking, luna.speaking, luna._bg_tasks = True, False, False, set()
    luna.world = types.SimpleNamespace(snapshot=lambda: {"mode": mode})
    luna.last_user_activity = T0 - 1.0
    luna.motion = vl.MotionLearner(path=None, enabled=False)
    luna._approach_goal, luna._hr_rate = None, 0.0
    luna.person_tracker = PersonTracker()
    luna.group_gaze = GroupGaze(luna.person_tracker, rng=lambda: 0.5)
    luna._trk_last_yaw, luna._body_turn_ts, luna._lock_since, luna._lost_wake_sent = None, 0.0, 0.0, False
    luna._wake_will = lambda: None
    luna.PERCEPTION_PERIOD_S = 0.0
    luna.stay_close = stay_close.make()          # what LunaInVRChat.__init__ does

    def capture(*_a, **_k):                      # one frame = one 0.2 s tick
        osc.step()
        clock["t"] += TICK
        return IMG

    vl.capture_luna_vrchat_frame = capture
    vl.detect_avatars_yolo = lambda _img: list(script(clock["t"] - T0))
    vl.detect_nametag_2d = lambda _img: (False, 0.0, 0.0, 0.0)

    async def main():
        task = asyncio.create_task(luna.perception_loop())
        while clock["t"] - T0 < seconds:
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(main())
    assert not errors, errors[0]
    trace = [(t, f, tn) for t, f, tn in osc.trace if t <= seconds]
    fwd = sum(max(0.0, f) for _t, f, _ in trace) / 30
    back = sum(max(0.0, -f) for _t, f, _ in trace) / 30
    first = next((t for t, f, _ in trace if abs(f) > 0.05), None)
    return luna, types.SimpleNamespace(fwd=fwd, back=back, first=first, turns=osc.turns,
                                       metres=(fwd + back) * WALK_M_PER_S)


def _swallowed(msg, *a, **k):
    if k.get("exc_info"):
        errors.append(f"{msg}\n{traceback.format_exc()}")


vl.log.debug = _swallowed
vl.time = types.SimpleNamespace(time=lambda: clock["t"], monotonic=lambda: clock["t"])
_print = print
vl.print = lambda *a, **k: None                  # her "[eyes] locked on person #N" lines


# The person she is talking to: standing still right in front of her, at talking distance
def kai(t):
    return [box(0.0, 0.62)]


# ── 1. A far-away box steals the lock for a few seconds: she does not walk off after it ─────────
def phantom(t):
    return [box(0.5, 0.20)] if 3.0 <= t < 6.6 else kai(t)


luna, r = run(phantom, 10.0)
_print(f"phantom lock, in a conversation: stick {r.fwd:.2f} forward / {r.back:.2f} back "
       f"(~{r.metres:.1f} m), body turns {len(r.turns)}")
assert luna.person_tracker._next_id > 2, "the script must really hand her a second 'person'"
assert r.fwd + r.back < 0.1, f"she walked ~{r.metres:.1f} m toward a box that is not her person"
assert not r.turns, "and she does not swing her body round to it either"
_print("does not chase a passing box OK")

# ── 2. Only part of them is detected for a while (a small box): she does not walk into them ─────
luna, r = run(lambda t: [box(0.0, 0.22)] if 3.0 <= t < 8.0 else kai(t), 10.0)
_print(f"small box of the same person: stick {r.fwd:.2f} forward (~{r.metres:.1f} m)")
assert r.fwd + r.back < 0.1, f"she walked ~{r.metres:.1f} m into the person she was talking to"
_print("does not walk into her person OK")

# ── 3. They step in close: she holds her ground instead of backing away ─────────────────────────
luna, r = run(lambda t: [box(0.0, min(0.95, 0.62 + max(0.0, t - 2.0) * 0.33))], 8.0)
_print(f"they step in close: stick {r.back:.2f} back (~{r.metres:.1f} m)")
assert r.fwd + r.back < 0.1, f"she backed ~{r.metres:.1f} m away from the person talking to her"
_print("does not back away OK")


# ── 3b. They step to her side: she still turns her body to them (not a statue) ──────────────────
luna, r = run(lambda t: [box(0.0 if t < 2.0 else 0.7, 0.62)], 6.0)
_print(f"they step to the side: body turns {[round(s_, 2) for _t, s_ in r.turns]}, stick {r.fwd + r.back:.2f}")
assert r.turns and all(speed > 0 for _t, speed in r.turns) and r.fwd + r.back < 0.1, r.turns
_print("turns to her person OK")


# ── 3c. Her eyes lose them for a while (they did not move): no turning away "to look for them" ──
luna, r = run(lambda t: kai(t) if t < 2.0 else [], 9.0)
_print(f"lost sight of the person in front of her: body turns {[round(s_, 2) for _t, s_ in r.turns]}")
assert not r.turns, "they were last seen straight ahead: turning away is how she loses them for real"
luna, r = run(lambda t: [box(min(0.9, 0.3 * t), 0.62)] if t < 3.0 else [], 9.0)
assert [speed > 0 for t, speed in r.turns if t > 5.4] in ([True], [True, True]), \
    f"they walked out of view to the right: she looks that way {r.turns}"
_print("only searches the side they left on OK")


# ── 4. They really walk away (the same person, getting smaller): she comes along, after a beat ──
def leaving(t):
    return [box(0.0, max(0.20, 0.62 - max(0.0, t - 2.0) * 0.14))]


luna, r = run(leaving, 12.0)
_print(f"they walk away: she starts after them at {r.first:.1f}s, stick {r.fwd:.2f} forward")
assert r.first is not None and 4.5 < r.first < 8.0 and r.fwd > 1.0, (r.first, r.fwd)
_print("still comes along when they leave OK")

# ── 5. Told to follow: a flicker of a far box does not start a walk, a steady look does ─────────
luna, r = run(lambda t: [box(0.5, 0.20)] if 3.0 <= t < 5.3 else [box(0.0, 0.55)], 9.0, mode="follow")
_print(f"follow mode, flicker: stick {r.fwd:.2f} forward")
assert r.fwd + r.back < 0.1, f"a flicker made her walk ~{r.metres:.1f} m"
luna, r = run(lambda t: [box(0.0, 0.25)], 4.0, mode="follow")
assert r.first is not None and r.first < 1.5 and r.fwd > 1.0, "follow mode still follows promptly"
luna, r = run(lambda t: [box(0.6, 0.55)], 3.0, mode="follow")
assert any(tn >= 0.2 for _t, _f, tn in luna.osc.trace), "and still turns to face the person she follows"
_print("follow mode OK")

# ── 6. VRCHAT_STAY_CLOSE=false: the old behaviour (every chat line arms the follow controller) ──
os.environ["VRCHAT_STAY_CLOSE"] = "false"
assert stay_close.make() is None and not stay_close.enabled()
luna, r = run(phantom, 10.0)
assert r.fwd > 0.5, "switched off, she chases the passing box again"
os.environ.pop("VRCHAT_STAY_CLOSE")
assert stay_close.enabled() and isinstance(stay_close.make(), stay_close.StayClose)
_print("off switch OK")

# ── 7. The rule itself (pure logic) ─────────────────────────────────────────────────────────────
FAR = stay_close.FAR_HR
assert compute_approach(FAR - 0.01, 0.0, 0.0, FOLLOW_STOP_HR, 0.45, False).approaching, "same 'too far' as the controller"
assert not compute_approach(FAR + 0.01, 0.0, 0.0, FOLLOW_STOP_HR, 0.45, False).approaching


def ask(sc, t, mode="roam", hr=0.62, nearest=None, lock=0.0, approaching=False):
    sc.look(t, hr, lock, nearest)
    return sc.may_walk(t, mode, approaching)


sc = stay_close.StayClose()
assert not ask(sc, 10.0) and not ask(sc, 10.2, hr=0.95), "in a conversation, near or very near: legs stay put"
assert ask(sc, 10.4, approaching=True), "a walk she already started is finished"
times = [10.4 + 0.2 * k for k in range(1, 30)]
sizes = [max(0.25, 0.62 - 0.08 * k) for k in range(1, 30)]       # the lock she saw near gets smaller, bit by bit
got = [ask(sc, t, hr=hr) for t, hr in zip(times, sizes)]
went, far_from = times[got.index(True)], times[next(i for i, hr in enumerate(sizes) if hr < FAR)]
assert abs(went - (far_from + stay_close.CONVO_STEADY_S)) < 0.21 and all(got[got.index(True):]), went
sc = stay_close.StayClose()
ask(sc, 10.0)
got = [ask(sc, 10.0 + 0.2 * k, hr=0.25) for k in range(1, 60)]    # ... all at once: part of them, not walking
assert abs(got.index(True) * 0.2 - stay_close.CONVO_SUSPECT_S) < 0.21, got.index(True) * 0.2
sc = stay_close.StayClose()
ask(sc, 10.0)
assert not any(ask(sc, 10.0 + 0.2 * k, hr=0.25) for k in range(1, 30)), "a head-sized box for 6 s: she stays"
sc = stay_close.StayClose()
ask(sc, 10.0)
got = []
for k in range(1, 60):                                           # the box was handed her person's number
    sc.look(10.0 + 0.2 * k, 0.30, 0.0, raw_hr=0.30, adopted=(k == 1))
    got.append(sc.may_walk(10.0 + 0.2 * k, "roam"))
assert abs(got.index(True) * 0.2 - stay_close.CONVO_SUSPECT_S) < 0.21, got.index(True) * 0.2
sc = stay_close.StayClose()
got = []
for k in range(60):                                              # small, but cut off by her picture's edge: near
    sc.look(10.0 + 0.2 * k, 0.30, 0.0, cut_off=True)
    got.append(sc.may_walk(10.0 + 0.2 * k, "roam") or not sc.may_turn(10.0 + 0.2 * k, 3.0))
assert not any(got), "a box cut off by the edge of her view is a close person"
sc = stay_close.StayClose()
got = []
for k in range(60):                                              # far, seen 2.4 s at a time under new numbers
    t = 100.0 + 0.2 * k
    if k % 16 < 12:
        sc.look(t, 0.25, 100.0 + 3.2 * (k // 16))
        got.append(sc.may_walk(t, "roam"))
went = got.index(True) if True in got else None
assert went is not None and 4.5 <= went * 0.2 <= 6.5, "far looks add up across her detector's dropouts"
sc = stay_close.StayClose()
got = [ask(sc, 20.0 + 0.2 * k, hr=0.25, lock=19.0) for k in range(40)]   # a lock she never saw near
assert abs(got.index(True) * 0.2 - stay_close.CONVO_UNSEEN_S) < 0.21, got.index(True) * 0.2
sc = stay_close.StayClose()
assert not any(ask(sc, 30.0 + 0.2 * k, hr=0.25, nearest=0.60, lock=20.0) for k in range(40)), \
    "someone is standing right there: she does not leave them for a far-away box"
sc = stay_close.StayClose()
got = [ask(sc, 40.0 + 0.2 * k, hr=0.25, lock=40.0 + (0.0 if k < 8 else 1.6)) for k in range(16)]
assert not any(got), "a new lock starts the count again"
sc = stay_close.StayClose()
got = [ask(sc, 50.0 + k * (stay_close.GAP_S + 0.1), hr=0.25, lock=0.0) for k in range(12)]
assert not any(got), "looks too far apart are not a steady look"
sc = stay_close.StayClose()
assert not ask(sc, 60.0, "follow", hr=0.25, lock=60.0) and not ask(sc, 60.2, "follow", hr=0.25, lock=60.0)
assert ask(sc, 60.0 + stay_close.FOLLOW_STEADY_S + 0.2, "follow", hr=0.25, lock=60.0)
sc = stay_close.StayClose()
assert not ask(sc, 70.0, "follow", hr=0.55, lock=69.9), "follow: not even a turn for a brand-new lock"
assert ask(sc, 70.2, "follow", hr=0.55, lock=60.0) and ask(sc, 70.4, "follow", hr=0.95, lock=60.0), \
    "follow: a settled lock is faced / given room exactly as before"
# Turning her body: always for someone at talking distance; a far box only once it passed the steady look
sc = stay_close.StayClose()
sc.look(80.0, 0.62, 70.0)
assert sc.may_turn(80.0, talked_ago_s=3.0), "her person stepped to the side: she turns to them"
sc = stay_close.StayClose()
sc.look(90.0, 0.20, 88.5)
assert not sc.may_turn(90.0, talked_ago_s=3.0), "in a conversation a far-away box gets eyes and neck only"
assert sc.may_turn(90.0, talked_ago_s=stay_close.CONVO_S + 1), "nobody is talking to her: the old rule"
for k in range(1, 30):
    sc.look(90.0 + 0.2 * k, 0.20, 88.5)
assert sc.may_turn(90.0 + 0.2 * 29, talked_ago_s=3.0), "a far person who stays there is faced after a while"
assert not sc.may_search(0.1) and not sc.may_search(-0.2) and sc.may_search(0.6) and sc.may_search(-0.9)
_print("rule OK")


# ── 8. A turn that starts while she walks lets go of the walking stick (real VRChatOSC) ─────────
async def hand_over():
    sent = []
    osc = object.__new__(VRChatOSC)
    osc.use_vr = True
    osc.client = types.SimpleNamespace(send_message=lambda a, v: sent.append((a, v)))
    sticks = {}
    osc.vr_tracker = types.SimpleNamespace(
        set_locomotion=lambda **k: sticks.update({a: b for a, b in k.items() if b is not None}),
        reset_locomotion=lambda: sticks.update(strafe=0.0, forward=0.0, turn=0.0))
    osc._move_lock = asyncio.Lock()
    osc._drive_target, osc._drive_target_ts, osc._drive_task, osc.drive_state = (0.0, 0.0), 0.0, None, (0.0, 0.0)
    osc.start_drive()
    for _ in range(8):                           # the follow controller is walking her forward
        osc.set_drive(0.8, 0.0)
        await asyncio.sleep(0.1)
    assert osc.drive_state[0] > 0.7
    osc.stop_drive()                             # _on_target_seen's idle branch: stop ...
    turn_from = len(sent)
    await osc.turn(speed=0.42, duration=0.3)     # ... and turn to face them, in the same tick
    turn_to = len(sent)
    await asyncio.sleep(0.3)
    osc._drive_task.cancel()
    last = {}
    for addr, value in sent:
        last[addr] = value
    during = [v for a, v in sent[turn_from:turn_to] if a == "/input/Vertical"]
    _print(f"after the turn: /input/Vertical is left at {last['/input/Vertical']:.2f}, VR stick {sticks['forward']:.2f}")
    assert last["/input/Vertical"] == 0.0 and sticks["forward"] == 0.0, \
        "VRChat keeps walking on the last axis value it was sent: she walks on until something else moves her"
    assert during and during[0] == 0.0 and not any(during[1:]), "let go once, as the turn starts"
    assert last["/input/LookHorizontal"] == 0.0


asyncio.run(hand_over())
_print("walking stick is released OK")
_print("\nALL STAY-CLOSE CHECKS PASSED")
