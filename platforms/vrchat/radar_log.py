"""
Records what her head radar (head_radar.py) reports, for the first live checks of the sensor ring.

While it is on, a line is appended to data/logs/radar_<date>_<time>.jsonl every time the six sensor
readings change (at most 5 a second): the raw readings and where they put the nearest head. Her console
also shows "[radar] nearest head ..." every couple of seconds. Nothing she does depends on this file.

VRCHAT_RADAR_LOG=true   turn the recorder on (default: off)
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Callable

from platforms.vrchat import head_radar
from platforms.vrchat.flags import env_flag

LOG_DIR = Path(__file__).resolve().parents[2] / "data" / "logs"
PERIOD_S = 0.2          # how often it looks
SAY_EVERY_S = 2.0       # how often the console line may repeat
QUIET_NOTE_S = 30.0     # no readings at all for this long: say so once


def enabled() -> bool:
    return env_flag("VRCHAT_RADAR_LOG", False)


def default_path() -> Path:
    return LOG_DIR / time.strftime("radar_%Y-%m-%d_%H-%M-%S.jsonl")


def snapshot(read: Callable[[str], Any], now: float) -> dict | None:
    """The six raw readings and the fix they give; None while her avatar has reported none of them."""
    try:
        raw = {name: read(name) for name in head_radar.SENSORS}
        scale = read("ScaleFactor")
    except Exception:
        return None
    if all(v is None for v in raw.values()):
        return None
    values = {name: (round(float(v), 5) if isinstance(v, (int, float)) and not isinstance(v, bool)
                     and v == v and abs(v) != float("inf") else None) for name, v in raw.items()}
    scale = float(scale) if isinstance(scale, (int, float)) and not isinstance(scale, bool) and 0.01 < scale < 100 else 1.0
    fix = head_radar.locate(raw, scale=scale)
    return {"t": round(now, 2), "values": values, "scale": round(scale, 3),
            "fix": None if fix is None else {
                "right": round(fix.right, 3), "up": round(fix.up, 3), "forward": round(fix.forward, 3),
                "distance": round(fix.distance, 3), "yaw_deg": round(fix.yaw_deg, 1),
                "pitch_deg": round(fix.pitch_deg, 1), "head_radius": round(fix.head_radius, 3),
                "error": round(fix.error, 4), "sensors": fix.sensors, "sure": fix.sure}}


def describe(fix) -> str:
    if fix is None:
        return "nobody within reach"
    side = "right" if fix.yaw_deg >= 0 else "left"
    height = "up" if fix.pitch_deg >= 0 else "down"
    return (f"nearest head {fix.distance:.1f} m, {abs(fix.yaw_deg):.0f} deg {side}, {abs(fix.pitch_deg):.0f} deg {height}"
            f"{'' if fix.sure else ' (rough)'}")


async def record(read: Callable[[str], Any], path: Path | None = None, *, period: float = PERIOD_S,
                 sleep=asyncio.sleep, clock=time.time, out=print) -> None:
    """Runs until cancelled. Never raises because of the reader or the disk."""
    path = Path(path) if path is not None else default_path()
    out(f"[radar] recording her head sensors to {path}")
    started, last_values, last_say, last_said, noted = clock(), None, -1e9, None, False
    while True:
        now = clock()
        snap = snapshot(read, now)
        if snap is None:
            if not noted and now - started >= QUIET_NOTE_S:
                noted = True
                out("[radar] no sensor values yet (normal until someone comes within 3 m; "
                    "otherwise she is not wearing the avatar with the sensors)")
        elif snap["values"] != last_values:
            last_values = snap["values"]
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(snap) + "\n")
            except OSError:
                pass
            line = describe(head_radar.locate(snap["values"], scale=snap["scale"]))
            if now - last_say >= SAY_EVERY_S and line != last_said:
                last_say, last_said = now, line
                out(f"[radar] {line}")
        await sleep(period)
