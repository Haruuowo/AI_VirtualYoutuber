"""The head-radar recorder (platforms/vrchat/radar_log.py): what it writes during the first live checks.
No VRChat: a dict stands in for her avatar's reported values, and time is counted, not waited."""
import asyncio
import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import head_radar as hr  # noqa: E402
from platforms.vrchat import radar_log as rl  # noqa: E402


def sensors(x, y, z, r=0.11):
    out = {}
    for name, (cx, cy, cz) in hr.SENSORS.items():
        d = math.dist((x, y, z), (cx * hr.ARM_M, cy * hr.ARM_M, cz * hr.ARM_M)) - r
        out[name] = max(0.0, min(1.0, 1.0 - max(d, 0.0) / hr.RADIUS_M))
    return out


# ── off unless asked for ───────────────────────────────────────────────────
os.environ.pop("VRCHAT_RADAR_LOG", None)
assert not rl.enabled()
os.environ["VRCHAT_RADAR_LOG"] = "true"
assert rl.enabled()
os.environ.pop("VRCHAT_RADAR_LOG")
print("off by default OK")

# ── one snapshot: the raw readings and where that puts the nearest head ─────
assert rl.snapshot({}.get, 5.0) is None                       # her avatar has reported nothing
snap = rl.snapshot(sensors(0.9, 0.1, 1.0).get, 12.345)
assert snap["t"] == 12.35 and set(snap["values"]) == set(hr.SENSORS)
assert abs(snap["fix"]["right"] - 0.9) < 0.03 and abs(snap["fix"]["forward"] - 1.0) < 0.03 and snap["fix"]["sure"]
empty = rl.snapshot({name: 0.0 for name in hr.SENSORS}.get, 1.0)
assert empty is not None and empty["fix"] is None             # sensors fitted, nobody in reach
json.dumps(snap)                                              # must be plain data
print("snapshot OK")

# ── the line she prints now and then ───────────────────────────────────────
assert rl.describe(None) == "nobody within reach"
say = rl.describe(hr.locate(sensors(1.0, 0.0, 1.0)))
assert "right" in say and "45" in say and "1.4" in say, say
assert "left" in rl.describe(hr.locate(sensors(-1.0, 0.0, 1.0)))
assert "rough" in rl.describe(hr.locate(sensors(0.0, 0.0, 3.3)))
print("describe OK")


# ── the recorder: writes only when something changed, survives a broken reader ──
class Stop(Exception):
    pass


def run(reads, ticks):
    """reads(tick) -> the reader for that tick. Returns (lines written, lines printed)."""
    state = {"tick": 0}
    said = []

    async def sleep(_):
        state["tick"] += 1
        if state["tick"] >= ticks:
            raise Stop()

    def read(name):
        return reads(state["tick"])(name)

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "radar.jsonl"
        try:
            asyncio.run(rl.record(read, path, period=0.2, sleep=sleep, clock=lambda: state["tick"] * 0.2, out=said.append))
        except Stop:
            pass
        lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return lines, said


still = sensors(0.5, 0.0, 1.2)
lines, said = run(lambda tick: still.get, 20)
assert len(lines) == 1, len(lines)                             # she did not move: one line, not twenty
walk = [sensors(math.sin(i / 5) * 1.5, 0.0, math.cos(i / 5) * 1.5) for i in range(30)]
lines, said = run(lambda tick: walk[min(tick, 29)].get, 30)
assert len(lines) >= 28 and lines[0]["fix"]["forward"] > 1.4 and lines[-1]["fix"]["forward"] < 1.4
assert any("[radar]" in s and "recording" in s for s in said)
assert sum("nearest head" in s for s in said) >= 2             # a spoken-for-the-console line every couple of seconds
lines, said = run(lambda tick: {}.get, 200)                    # she is not wearing the avatar with sensors
assert lines == [] and sum("no sensor values yet" in s for s in said) == 1


def broken(name):
    raise RuntimeError("gone")


lines, said = run(lambda tick: broken, 10)                     # must not raise
assert lines == []
print("recorder OK")

print("ALL RADAR LOG CHECKS PASSED")
