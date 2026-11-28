"""
Luna's walking controller + self-tuning stopping distance (no VRChat needed, pure logic).

Distance is estimated from `hr` = fraction of the frame height the target person fills
(bigger = closer). Perception is ~0.2 s behind and VRChat walking has momentum, so if she
only stops once `hr` reaches the goal she overshoots. Instead she predicts where she will
end up (`hr + closing_rate * lookahead`) and brakes early.

`MotionLearner` watches where she actually settles after each stop and nudges `lookahead`
so the next stop lands closer to the goal. It is saved to data/luna_motion.json.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

FOLLOW_STOP_HR = 0.50
HUG_STOP_HR = float(os.getenv("VRCHAT_HUG_STOP_HR", "0.70"))
DEFAULT_LOOKAHEAD_S = 0.45
LOOKAHEAD_MIN_S, LOOKAHEAD_MAX_S = 0.15, 1.2
MOTION_PATH = Path(__file__).resolve().parents[2] / "data" / "luna_motion.json"


@dataclass
class DriveCommand:
    forward: float
    turn: float
    approaching: bool


def compute_approach(hr: float, closing: float, bearing: float, stop_hr: float,
                     lookahead_s: float, approaching: bool, speaking: bool = False) -> DriveCommand:
    """One controller step. `closing` = d(hr)/dt (positive while getting closer).

    hr grows like 1/distance, so prediction and speed work on 1/hr (proportional to distance):
    a straight line there is a straight line in metres."""
    hr = max(0.05, hr)
    dist = 1.0 / hr
    dist_rate = max(0.0, closing) / (hr * hr)      # how fast `dist` is shrinking
    dist_pred = max(1.0, dist - dist_rate * lookahead_s)
    stop_dist = 1.0 / stop_hr
    start_hr = stop_hr - 0.10          # hysteresis: only start walking once clearly too far
    back_hr = min(0.92, stop_hr + 0.30)
    if approaching and dist_pred <= stop_dist:
        approaching = False
    elif not approaching and hr < start_hr:
        approaching = True

    if approaching:
        gap = dist_pred - stop_dist
        fwd = max(0.2, min(0.85, 0.2 + gap * 0.45))
        if gap < 0.5:
            fwd = min(fwd, 0.5)       # creep in for the last bit
        if abs(bearing) > 0.5:
            fwd *= 0.5                # mostly turn first when they're well off to the side
    elif hr > back_hr:
        fwd = -0.3                    # too close: ease back a little
    else:
        fwd = 0.0
    turn = max(-0.6, min(0.6, bearing * 0.9)) if abs(bearing) > 0.12 else 0.0
    if speaking:
        fwd *= 0.5
    return DriveCommand(fwd, turn, approaching)


def ramp_step(cur: float, target: float, dt: float, accel: float, decel: float) -> float:
    """Moves `cur` toward `target`: gentle when speeding up, quicker when slowing down."""
    slowing = abs(target) < abs(cur) or target * cur < 0
    step = (decel if slowing else accel) * dt
    return cur + max(-step, min(step, target - cur))


class MotionLearner:
    """Learns how early to brake from where she actually settles after each stop."""

    SETTLE_S = 1.4
    SAVE_EVERY_S = 30.0

    def __init__(self, path: Path | None = MOTION_PATH, enabled: bool | None = None):
        self.path = path
        if enabled is None:
            enabled = os.getenv("VRCHAT_MOTION_LEARN", "true").lower() not in ("false", "0", "no")
        self.enabled = enabled
        self.lookahead_s = DEFAULT_LOOKAHEAD_S
        self.samples = 0
        self._pending: dict | None = None
        self._dirty = False
        self._last_save = 0.0
        self._load()

    def _load(self):
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.lookahead_s = float(min(LOOKAHEAD_MAX_S, max(LOOKAHEAD_MIN_S, data.get("brake_lookahead_s", DEFAULT_LOOKAHEAD_S))))
            self.samples = int(data.get("samples", 0))
        except Exception:
            pass

    def save(self, force: bool = False):
        if not self.path or not self._dirty:
            return
        now = time.monotonic()
        if not force and self._last_save and now - self._last_save < self.SAVE_EVERY_S:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"brake_lookahead_s": round(self.lookahead_s, 3),
                                       "samples": self.samples}), encoding="utf-8")
            os.replace(tmp, self.path)
            self._dirty = False
            self._last_save = now
        except Exception:
            pass

    def on_stop(self, stop_hr: float, closing: float, bearing: float, now: float):
        """Call when she decides to stop approaching."""
        if self.enabled:
            self._pending = {"stop_hr": stop_hr, "rate": max(0.08, closing), "bearing": bearing,
                             "t0": now, "hrs": []}

    def cancel(self):
        self._pending = None

    def observe(self, hr: float | None, bearing: float, now: float) -> float | None:
        """Feed every perception tick (hr=None when the person isn't visible).
        Returns the measured overshoot when a sample is accepted, else None."""
        p = self._pending
        if p is None:
            return None
        if hr is None or abs(bearing - p["bearing"]) > 0.35:
            self._pending = None          # lost them or they walked off: not a fair sample
            return None
        age = now - p["t0"]
        if age >= self.SETTLE_S * 0.6:
            p["hrs"].append(hr)
        if age < self.SETTLE_S:
            return None
        self._pending = None
        if not p["hrs"]:
            return None
        settled = sum(p["hrs"][-3:]) / len(p["hrs"][-3:])
        error = settled - p["stop_hr"]
        if abs(error) > 0.25:
            return None                   # they clearly moved; ignore
        delta = max(-0.3, min(0.3, error / p["rate"]))
        self.lookahead_s = float(min(LOOKAHEAD_MAX_S, max(LOOKAHEAD_MIN_S, self.lookahead_s + 0.5 * delta)))
        self.samples += 1
        self._dirty = True
        self.save()
        return error
