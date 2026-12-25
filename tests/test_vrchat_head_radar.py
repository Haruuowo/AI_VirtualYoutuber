"""Her head radar (platforms/vrchat/head_radar.py) against a pretend VRChat: six proximity sensors
around her head, each reporting how close the nearest other player's head is. No VRChat, no OSC."""
import math
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import head_radar as hr  # noqa: E402


def pretend_sensors(people, radius=hr.RADIUS_M, arm=hr.ARM_M, scale=1.0):
    """What VRChat would report for other players' heads at `people` = [(right, up, forward, head_radius)],
    in metres from the middle of her head. Each sensor reports only the CLOSEST head, as VRChat does:
    1.0 touching its centre, 0.0 at its edge or beyond, measured to the nearest point of the other head."""
    out = {}
    for name, (cx, cy, cz) in hr.SENSORS.items():
        best = 0.0
        for (x, y, z, r) in people:
            d = math.dist((x, y, z), (cx * arm * scale, cy * arm * scale, cz * arm * scale)) - r
            best = max(best, 1.0 - max(d, 0.0) / (radius * scale))
        out[name] = max(0.0, min(1.0, best))
    return out


def near(a, b, tol):
    return abs(a - b) <= tol


# ── one person, all over the place ─────────────────────────────────────────
for (x, y, z) in [(0.0, 0.0, 1.2), (0.9, 0.1, 1.0), (-1.4, 0.3, 0.6), (0.3, -0.4, -1.5), (-0.2, 0.5, 2.2),
                  (2.0, 0.0, 0.0), (0.05, 0.02, 0.7)]:
    fix = hr.locate(pretend_sensors([(x, y, z, 0.11)]))
    assert fix is not None, (x, y, z)
    assert near(fix.right, x, 0.03) and near(fix.up, y, 0.03) and near(fix.forward, z, 0.03), (fix, (x, y, z))
    assert near(fix.yaw_deg, math.degrees(math.atan2(x, z)), 1.0), (fix.yaw_deg, x, z)
    assert near(fix.distance, math.sqrt(x * x + y * y + z * z), 0.03)
    assert fix.sure, fix
print("one person OK")

# straight ahead is yaw 0; to her right is positive; above her is positive pitch
assert near(hr.locate(pretend_sensors([(0.0, 0.0, 1.5, 0.1)])).yaw_deg, 0.0, 0.5)
assert hr.locate(pretend_sensors([(1.0, 0.0, 1.0, 0.1)])).yaw_deg > 40
assert hr.locate(pretend_sensors([(-1.0, 0.0, 1.0, 0.1)])).yaw_deg < -40
assert hr.locate(pretend_sensors([(0.0, 0.6, 1.0, 0.1)])).pitch_deg > 25
assert hr.locate(pretend_sensors([(0.0, -0.6, 1.0, 0.1)])).pitch_deg < -25
# which name sits on which side is a contract with the avatar built in Unity: pinned by hand, not via SENSORS
assert hr.locate({"Radar/R": 0.2}).yaw_deg > 60 and hr.locate({"Radar/L": 0.2}).yaw_deg < -60
assert hr.locate({"Radar/U": 0.2}).pitch_deg > 60 and hr.locate({"Radar/D": 0.2}).pitch_deg < -60
assert abs(hr.locate({"Radar/F": 0.2}).yaw_deg) < 1 and abs(hr.locate({"Radar/B": 0.2}).yaw_deg) > 179
assert sorted(hr.SENSORS) == ["Radar/B", "Radar/D", "Radar/F", "Radar/L", "Radar/R", "Radar/U"]
assert (hr.ARM_M, hr.RADIUS_M) == (0.5, 3.0)         # change these only together with the Unity side
print("directions OK")

# ── the other head's size is not known in advance (big and small avatars) ──
for r in (0.05, 0.11, 0.25, 0.4):
    fix = hr.locate(pretend_sensors([(0.8, 0.2, 1.4, r)]))
    assert near(fix.right, 0.8, 0.04) and near(fix.forward, 1.4, 0.04), (r, fix)
    assert near(fix.head_radius, r, 0.04), (r, fix.head_radius)
print("head size OK")

# ── nobody near: no fix ────────────────────────────────────────────────────
assert hr.locate(pretend_sensors([])) is None
assert hr.locate({}) is None
assert hr.locate(pretend_sensors([(0.0, 0.0, 9.0, 0.1)])) is None
print("nobody OK")

# ── at the edge of range only some sensors see them: a rough direction, marked unsure ──
edge = pretend_sensors([(0.0, 0.0, 3.3, 0.1)])
assert sum(1 for v in edge.values() if v > 0) < 4, edge
fix = hr.locate(edge)
assert fix is not None and not fix.sure, fix
assert abs(fix.yaw_deg) < 30 and fix.forward > 0, fix
left_edge = hr.locate(pretend_sensors([(-3.3, 0.0, 0.2, 0.1)]))
assert left_edge is not None and left_edge.yaw_deg < -45 and not left_edge.sure, left_edge
print("edge of range OK")

# ── two people at once: each sensor reports its own closest, so the picture can disagree with itself ──
one = hr.locate(pretend_sensors([(0.0, 0.0, 1.0, 0.1)]))
two = hr.locate(pretend_sensors([(1.6, 0.0, 0.3, 0.1), (-1.6, 0.0, 0.3, 0.1)]))
assert one.sure
assert two is None or not two.sure, two            # two heads either side must not read as one head in front
close_and_far = hr.locate(pretend_sensors([(0.2, 0.0, 0.8, 0.1), (0.5, 0.0, 2.9, 0.1)]))
assert close_and_far.sure and near(close_and_far.forward, 0.8, 0.05), close_and_far   # the near one wins cleanly
print("two people OK")

# ── she is wearing the avatar scaled up or down in game ────────────────────
for s in (0.5, 2.0):
    fix = hr.locate(pretend_sensors([(0.6 * s, 0.0, 1.2 * s, 0.1 * s)], scale=s), scale=s)
    assert near(fix.right, 0.6 * s, 0.05 * s) and near(fix.forward, 1.2 * s, 0.05 * s), (s, fix)
print("avatar scale OK")

# ── bad values never crash and never invent a person ───────────────────────
for junk in (None, "x", float("nan"), float("inf"), -3, 7, True, [1]):
    bad = dict(pretend_sensors([(0.5, 0.0, 1.0, 0.1)]))
    bad["Radar/F"] = junk
    fix = hr.locate(bad)                             # must not raise
    assert fix is None or math.isfinite(fix.yaw_deg)
    if fix is not None:
        assert fix.sensors == 5, (junk, fix)         # the junk one is not counted as seeing anybody
        assert near(fix.right, 0.5, 0.03) and near(fix.forward, 1.0, 0.03), (junk, fix)
    assert hr.locate({"Radar/F": junk}) is None, junk          # junk alone is nobody
assert hr.locate({name: "x" for name in hr.SENSORS}) is None
assert hr.locate({name: float("nan") for name in hr.SENSORS}) is None
assert hr.locate(pretend_sensors([(0.5, 0.0, 1.0, 0.1)]), scale=float("nan")) is not None   # a junk scale counts as 1
assert hr.locate("not a dict") is None
print("bad values OK")

# ── a head right on top of one sensor: that sensor only says "very close", the others still place it ──
on_top = pretend_sensors([(0.0, 0.0, 0.55, 0.11)])
assert on_top["Radar/F"] == 1.0, on_top
fix = hr.locate(on_top)
assert near(fix.forward, 0.55, 0.03) and abs(fix.yaw_deg) < 2 and fix.sure, fix
print("very close OK")

# ── the reader: values come from her avatar's reported parameters ──────────
values = pretend_sensors([(0.7, 0.0, 1.1, 0.1)])
radar = hr.HeadRadar(values.get)
assert radar.fitted()
fix = radar.fix()
assert near(fix.right, 0.7, 0.03) and near(fix.forward, 1.1, 0.03)
assert not hr.HeadRadar({}.get).fitted()             # an avatar without the sensors
assert hr.HeadRadar({}.get).fix() is None
scaled = dict(pretend_sensors([(1.4, 0.0, 2.2, 0.2)], scale=2.0))
scaled["ScaleFactor"] = 2.0
assert near(hr.HeadRadar(scaled.get).fix().forward, 2.2, 0.1)


def broken(name):
    raise RuntimeError("avatar sense is gone")


assert hr.HeadRadar(broken).fix() is None and not hr.HeadRadar(broken).fitted()
print("reader OK")

# ── off switch ─────────────────────────────────────────────────────────────
assert hr.enabled()
os.environ["VRCHAT_HEAD_RADAR"] = "false"
assert not hr.enabled()
assert hr.HeadRadar(values.get).fix() is None
os.environ.pop("VRCHAT_HEAD_RADAR")
assert hr.HeadRadar(values.get).fix() is not None
print("off switch OK")

print("ALL HEAD RADAR CHECKS PASSED")
