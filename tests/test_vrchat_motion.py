"""Walking controller + self-tuning stopping distance, in a simulated 1-D world (no VRChat)."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat.motion import (  # noqa: E402
    FOLLOW_STOP_HR, HUG_STOP_HR, LOOKAHEAD_MAX_S, LOOKAHEAD_MIN_S,
    MotionLearner, compute_approach, ramp_step,
)

K = 1.2             # hr = K / distance  (0.5 at 2.4 m, 0.7 at ~1.7 m)
WALK_SPEED = 2.0    # m/s at full stick
TAU = 0.25          # VRChat locomotion momentum (first-order lag, s)
DT = 1.0 / 30.0
PERCEPT_EVERY = 6   # ticks (0.2 s)
PERCEPT_LAG = 3     # ticks (screen capture + YOLO ~0.1 s behind)


def hr_at(d):
    return min(1.0, K / max(d, 0.05))


def simulate(start_d, stop_hr, lookahead, controller="new", momentum=TAU, seconds=8.0, learner=None):
    """Returns the hr she finally settles at."""
    d, v, stick = start_d, 0.0, 0.0
    target_f, approaching = 0.0, False
    ema = prev_ema = None
    rate = 0.0
    history = []
    for i in range(int(seconds / DT)):
        history.append(d)
        if i % PERCEPT_EVERY == 0:
            seen_d = history[max(0, len(history) - 1 - PERCEPT_LAG)]
            raw = hr_at(seen_d)
            prev_ema = ema
            ema = raw if ema is None else ema * 0.60 + raw * 0.40
            if prev_ema is not None:
                rate = 0.5 * rate + 0.5 * (ema - prev_ema) / (PERCEPT_EVERY * DT)
            if controller == "old":   # pre-fix behaviour, for comparison
                if ema < 0.40:
                    approaching = True
                elif ema >= 0.50:
                    approaching = False
                target_f = max(0.25, min(0.85, 0.25 + (0.50 - ema) * 1.6)) if approaching else 0.0
            else:
                was = approaching
                cmd = compute_approach(ema, rate, 0.0, stop_hr, lookahead, approaching)
                approaching, target_f = cmd.approaching, cmd.forward
                if learner is not None:
                    if was and not approaching:
                        learner.on_stop(stop_hr, rate, 0.0, i * DT)
                    elif approaching and not was:
                        learner.cancel()
                    learner.observe(ema, 0.0, i * DT)
        if controller == "old":
            stick += max(-1.8 * DT, min(1.8 * DT, target_f - stick))
        else:
            stick = ramp_step(stick, target_f, DT, 1.8, 4.0)
        v += (stick * WALK_SPEED - v) * (DT / momentum)
        d = max(0.05, d - v * DT)
    return hr_at(d)


# 1. Follow from far away: old overshoots, new lands near the goal
old = simulate(8.0, FOLLOW_STOP_HR, 0.45, controller="old")
new = simulate(8.0, FOLLOW_STOP_HR, 0.45)
print(f"follow from 8 m: old settles hr={old:.3f}, new hr={new:.3f} (goal {FOLLOW_STOP_HR})")
assert abs(new - FOLLOW_STOP_HR) < abs(old - FOLLOW_STOP_HR), (old, new)
assert abs(new - FOLLOW_STOP_HR) <= 0.05, new

# 2. Hug from 4 m lands near the hug distance
hug = simulate(4.0, HUG_STOP_HR, 0.45)
print(f"hug from 4 m: settles hr={hug:.3f} (goal {HUG_STOP_HR})")
assert abs(hug - HUG_STOP_HR) <= 0.06, hug

# 3. Already close enough for a hug: no forward walk at all
cmd = compute_approach(0.72, 0.0, 0.0, HUG_STOP_HR, 0.45, approaching=False)
assert cmd.forward == 0.0 and not cmd.approaching, cmd
# ...and way too close backs off instead of pushing in
assert compute_approach(0.97, 0.0, 0.0, HUG_STOP_HR, 0.45, approaching=False).forward < 0
print("no walk when already close OK")

# 4. Decel is quicker than accel
up = ramp_step(0.0, 1.0, 0.1, 1.8, 4.0)
down = ramp_step(1.0, 0.0, 0.1, 1.8, 4.0)
assert abs(up - 0.18) < 1e-9 and abs(down - 0.6) < 1e-9, (up, down)
print("ramp OK")

# 5. Learning: start with a too-small lookahead in a world with heavier momentum
tmp = Path(tempfile.gettempdir()) / "luna_motion_test.json"
tmp.unlink(missing_ok=True)
learner = MotionLearner(path=tmp, enabled=True)
learner.lookahead_s = LOOKAHEAD_MIN_S
heavy = 0.40
errors = []
for _ in range(8):
    settled = simulate(8.0, FOLLOW_STOP_HR, learner.lookahead_s, momentum=heavy, learner=learner)
    errors.append(settled - FOLLOW_STOP_HR)
print("learning overshoot per try:", " ".join(f"{e:+.3f}" for e in errors),
      f"-> lookahead {learner.lookahead_s:.2f}s after {learner.samples} samples")
assert learner.samples >= 5, learner.samples
assert abs(errors[-1]) < 0.03, errors
assert abs(errors[-1]) < abs(errors[0]), errors
assert LOOKAHEAD_MIN_S <= learner.lookahead_s <= LOOKAHEAD_MAX_S
learner.save(force=True)
assert MotionLearner(path=tmp, enabled=True).lookahead_s == round(learner.lookahead_s, 3)
print("learning + persistence OK")

# 6. Person walks away / is lost during settle: sample ignored
lr = MotionLearner(path=None, enabled=True)
lr.on_stop(0.5, 0.3, 0.0, 0.0)
assert lr.observe(None, 0.0, 0.5) is None and lr._pending is None
lr.on_stop(0.5, 0.3, 0.0, 0.0)
assert lr.observe(0.5, 0.8, 0.5) is None and lr._pending is None
before = lr.lookahead_s
lr.on_stop(0.5, 0.3, 0.0, 0.0)
for t in (0.6, 0.8, 1.0):
    lr.observe(0.15, 0.0, t)       # hr dropped way down -> they walked off
assert lr.lookahead_s == before
print("bad samples ignored OK")
print("\nALL MOTION CHECKS PASSED")
