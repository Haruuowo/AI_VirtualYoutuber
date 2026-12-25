"""
Her head radar: where the nearest other player's head is, read from sensors built into her avatar.

An avatar we have the Unity files for can carry six invisible VRChat "contact receivers" around her
head: one each to her right, left, above, below, in front and behind (ARM_M from the middle of her
head, each a sphere of RADIUS_M, tag "Head", other players only, Proximity mode). VRChat reports
each as a float parameter on her OSC out-port (avatar_sense.py already listens there):

    Radar/R  Radar/L  Radar/U  Radar/D  Radar/F  Radar/B      0.0 = nobody in range ... 1.0 = at its centre

Each sensor only says how close the CLOSEST head is to it. Six of those distances pin the head down
(the same sum a GPS does), so Luna gets an exact direction and distance from the game itself instead
of guessing from screenshots.

    radar = HeadRadar(avatar_sense.get)
    radar.fitted()   # False on an avatar without the sensors (her old public one): nothing changes
    fix = radar.fix()        # None when nobody is within about 3 m
    fix.yaw_deg, fix.pitch_deg, fix.distance, fix.sure

Frame: HER HEAD. right / up / forward in metres from the middle of her head, as her head points
right now (the Unity side parents the sensors to her Head bone, lined up with the world while she
stands at rest). yaw_deg is positive to her right, pitch_deg positive upwards.

`sure` is False when the sensors disagree with each other (two people at once can do that, because
each sensor reports its own closest head) or when too few sensors see the person (edge of range):
then the fix is a rough direction only.

Assumed, still to be confirmed in a live session: VRChat's Proximity value is 1 - d / radius, with d
measured from the sensor's centre to the nearest point of the other player's head. The other head's
size is not known, so it is solved for when five or more sensors see it.

VRCHAT_HEAD_RADAR=false   turn it off (fix() always returns None)
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from platforms.vrchat.flags import env_flag

ARM_M = 0.5            # each sensor's centre, this far from the middle of her head
RADIUS_M = 3.0         # each sensor's reach (VRChat's largest allowed contact radius)
HEAD_RADIUS_M = 0.11   # another player's head, when it cannot be solved for
MAX_HEAD_RADIUS_M = 0.6
SURE_ERROR_M = 0.06    # sensors agree to within this -> one real head
MIN_VALUE = 0.002      # below this a sensor counts as "nobody in range"
SCALE_PARAM = "ScaleFactor"   # VRChat's own: how much she is scaled up or down in game

# parameter name -> which way that sensor sits from her head: (right, up, forward)
SENSORS: dict[str, tuple[float, float, float]] = {
    "Radar/R": (1.0, 0.0, 0.0),
    "Radar/L": (-1.0, 0.0, 0.0),
    "Radar/U": (0.0, 1.0, 0.0),
    "Radar/D": (0.0, -1.0, 0.0),
    "Radar/F": (0.0, 0.0, 1.0),
    "Radar/B": (0.0, 0.0, -1.0),
}


def enabled() -> bool:
    return env_flag("VRCHAT_HEAD_RADAR", True)


@dataclass(frozen=True)
class Fix:
    right: float        # metres from the middle of her head, in her head's own frame
    up: float
    forward: float
    distance: float
    yaw_deg: float      # positive = to her right
    pitch_deg: float    # positive = above her eye line
    head_radius: float  # the other head's size (solved, or the default)
    error: float        # how far the sensors disagree, metres (inf for a rough fix)
    sensors: int        # how many sensors see the person
    sure: bool


def _reading(value: Any) -> float | None:
    """A sensor value as VRChat sends it (a float 0..1), or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if not math.isfinite(v) or v < 0.0 or v > 1.000001:
        return None
    return min(v, 1.0)


def _scale(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 1.0
    s = float(value)
    return s if math.isfinite(s) and 0.01 <= s <= 100.0 else 1.0


def _solve3(m, y):
    """m (3x3, symmetric) * x = y, or None when the sensors that see the person lie in one plane."""
    (a, b, c), (d, e, f), (g, h, i) = m
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    size = max(abs(a), abs(e), abs(i))
    if size <= 0.0 or abs(det) < 1e-9 * size ** 3:
        return None
    y0, y1, y2 = y
    return ((y0 * (e * i - f * h) - b * (y1 * i - f * y2) + c * (y1 * h - e * y2)) / det,
            (a * (y1 * i - f * y2) - y0 * (d * i - f * g) + c * (d * y2 - y1 * g)) / det,
            (a * (e * y2 - y1 * h) - b * (d * y2 - y1 * g) + y0 * (d * h - e * g)) / det)


def _make_fix(p, head_radius, error, sensors, sure) -> Fix | None:
    x, y, z = p
    dist = math.sqrt(x * x + y * y + z * z)
    if not math.isfinite(dist) or dist <= 0.0:
        return None
    return Fix(right=x, up=y, forward=z, distance=dist,
               yaw_deg=math.degrees(math.atan2(x, z)),
               pitch_deg=math.degrees(math.atan2(y, math.hypot(x, z))),
               head_radius=head_radius, error=error, sensors=sensors, sure=sure)


def _rough(seen, scale) -> Fix | None:
    """Too few sensors to pin the head down: lean towards the ones that see it."""
    x = sum(v * u[0] for u, _rho, v in seen)
    y = sum(v * u[1] for u, _rho, v in seen)
    z = sum(v * u[2] for u, _rho, v in seen)
    n = math.sqrt(x * x + y * y + z * z)
    if n <= 1e-9:
        return None
    r0 = HEAD_RADIUS_M * scale
    reach = ARM_M * scale + min(rho for _u, rho, _v in seen) + r0   # as if straight out past the nearest sensor
    return _make_fix((x / n * reach, y / n * reach, z / n * reach), r0, math.inf, len(seen), False)


def locate(values: Mapping[str, Any], scale: float = 1.0) -> Fix | None:
    """The nearest other head from the six sensor values, or None when nobody is in range.
    `scale` is how much she is scaled in game (VRChat's ScaleFactor): her sensors scale with her."""
    scale = _scale(scale)
    arm, reach = ARM_M * scale, RADIUS_M * scale
    try:
        get = values.get
    except AttributeError:
        return None
    seen = []      # (unit offset, distance from that sensor to the other head's surface, value)
    for name, unit in SENSORS.items():
        v = _reading(get(name))
        if v is None or v < MIN_VALUE:
            continue
        seen.append((unit, reach * (1.0 - v), v))
    if not seen:
        return None
    exact = [s for s in seen if s[2] < 0.999999]   # a head right on a sensor's centre only says "very close"
    if len(exact) < 4:
        return _rough(seen, scale)

    # Distance from sensor i to the head's centre is rho_i + r (r = the other head's radius), so
    #   p . (c_i - c_0) = ((rho_0 + r)^2 - (rho_i + r)^2) / 2
    # which is linear in p for a given r:  p(r) = p0 + r * p1.
    exact.sort(key=lambda s: s[1])
    (u0, rho0, _v0), rest = exact[0], exact[1:]
    c0 = (u0[0] * arm, u0[1] * arm, u0[2] * arm)
    m = [[0.0] * 3 for _ in range(3)]
    y0, y1 = [0.0] * 3, [0.0] * 3
    for u, rho, _v in rest:
        row = (u[0] * arm - c0[0], u[1] * arm - c0[1], u[2] * arm - c0[2])
        b0, b1 = (rho0 * rho0 - rho * rho) / 2.0, rho0 - rho
        for j in range(3):
            y0[j] += row[j] * b0
            y1[j] += row[j] * b1
            for k in range(3):
                m[j][k] += row[j] * row[k]
    p0, p1 = _solve3(m, y0), _solve3(m, y1)
    if p0 is None or p1 is None:
        return _rough(seen, scale)

    def at(r):
        return (p0[0] + r * p1[0], p0[1] + r * p1[1], p0[2] + r * p1[2])

    def misfit(r):
        p = at(r)
        return sum((math.dist(p, (u[0] * arm, u[1] * arm, u[2] * arm)) - rho - r) ** 2 for u, rho, _v in exact)

    r = HEAD_RADIUS_M * scale
    if len(exact) >= 5:                     # enough sensors to work out the other head's size too
        top, steps = MAX_HEAD_RADIUS_M * scale, 24
        best = min(range(steps + 1), key=lambda k: misfit(top * k / steps))
        lo, hi = top * max(best - 1, 0) / steps, top * min(best + 1, steps) / steps
        g = (math.sqrt(5.0) - 1.0) / 2.0
        a, b = hi - g * (hi - lo), lo + g * (hi - lo)
        fa, fb = misfit(a), misfit(b)
        for _ in range(48):
            if fa <= fb:
                hi, b, fb = b, a, fa
                a = hi - g * (hi - lo)
                fa = misfit(a)
            else:
                lo, a, fa = a, b, fb
                b = lo + g * (hi - lo)
                fb = misfit(b)
        r = (lo + hi) / 2.0
    error = math.sqrt(misfit(r) / len(exact))
    if not math.isfinite(error):
        return _rough(seen, scale)
    return _make_fix(at(r), r, error, len(seen), error <= SURE_ERROR_M * scale)


class HeadRadar:
    """Reads the sensors from her avatar's reported parameters: `read(name)` is AvatarSense.get."""

    def __init__(self, read: Callable[[str], Any]):
        self._read = read

    def _get(self, name: str) -> Any:
        try:
            return self._read(name)
        except Exception:
            return None

    def fitted(self) -> bool:
        """True once her avatar has reported any of the sensors (an avatar without them never does)."""
        return any(self._get(name) is not None for name in SENSORS)

    def fix(self) -> Fix | None:
        if not enabled():
            return None
        values = {name: self._get(name) for name in SENSORS}
        return locate(values, scale=_scale(self._get(SCALE_PARAM)))
