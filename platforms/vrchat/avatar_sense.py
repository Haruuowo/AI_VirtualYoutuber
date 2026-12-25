"""
Luna's sense of her own avatar: listens to what HER VRChat reports on its OSC out-port.

Her VRChat runs with --osc=9002:127.0.0.1:9003, so every avatar parameter change (contacts like
Headpat / Boop / Slap, Seated, Grounded, VelocityMagnitude, ...) arrives on 127.0.0.1:9003.
Kai's main VRChat (9000 -> 9001) is never touched.

    sense = AvatarSense(self_set_ts=osc.recent_self_sets)
    sense.on_change("Headpat", cb)   # cb(name, value, old) runs on the asyncio loop
    sense.on_avatar_change(cb)       # cb(avatar_id) when she switches avatar (reloads avatar_profile)
    sense.start(loop)                # False (and one warning) if the port is busy

VRCHAT_LUNA_OSC_OUT_PORT  port to listen on (default 9003)
VRCHAT_AVATAR_DEBUG=true  print every parameter change (first live check)
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable
from platforms.vrchat.flags import env_flag

log = logging.getLogger("luna.avatar_sense")

PARAM_PREFIX = "/avatar/parameters/"
AVATAR_CHANGE = "/avatar/change"  # VRChat sends the new avatar id here when she switches avatars
SELF_SET_WINDOW_S = 3.0
# Parameters that change constantly; never printed in debug mode
_NOISY = ("Velocity", "Angular", "Viseme", "Voice", "GestureLeftWeight", "GestureRightWeight", "Upright",
          "AudioLink", "RandomOffset", "BlinkChance", "Blink", "SFXrand", "EmoteRand",
          "Radar")  # head_radar.py: six proximity sensors that change whenever anyone moves


def contact_active(value: Any, was: bool) -> bool:
    """Bool/int contacts: truthy. Float proximity contacts: on above 0.3, off below 0.1 (no flicker)."""
    if isinstance(value, bool) or isinstance(value, int):
        return bool(value)
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return v > 0.1 if was else v > 0.3


class AvatarSense:
    def __init__(self, port: int | None = None, host: str = "127.0.0.1",
                 self_set_ts: dict[str, float] | None = None, debug: bool | None = None):
        self.host = host
        self.port = int(port or os.getenv("VRCHAT_LUNA_OSC_OUT_PORT", "9003") or 9003)
        self.self_set_ts = self_set_ts if self_set_ts is not None else {}
        if debug is None:
            debug = env_flag("VRCHAT_AVATAR_DEBUG", False)
        self.debug = debug
        self.params: dict[str, tuple[Any, float]] = {}
        self.last_rx_ts = 0.0
        self._hooks: dict[str, list[Callable[[str, Any, Any], None]]] = {}
        self._avatar_hooks: list[Callable[[str], None]] = []
        self.avatar_id: str | None = None
        self._lock = threading.Lock()
        self._loop = None
        self._server = None
        self.ignored_self = 0

    # ── wiring ─────────────────────────────────────────────────────────────

    def on_change(self, name: str, cb: Callable[[str, Any, Any], None]):
        self._hooks.setdefault(name, []).append(cb)

    def start(self, loop) -> bool:
        """Binds the port now (so failure is known) and serves on a daemon thread."""
        try:
            from pythonosc.dispatcher import Dispatcher
            from pythonosc.osc_server import BlockingOSCUDPServer

            disp = Dispatcher()
            disp.set_default_handler(self._on_message)
            self._server = BlockingOSCUDPServer((self.host, self.port), disp)
        except Exception as e:
            log.warning("Avatar sense could not listen on %s:%s (%s); touch/body awareness stay off.",
                        self.host, self.port, e)
            return False
        self._loop = loop
        threading.Thread(target=self._server.serve_forever, daemon=True, name="avatar-sense").start()
        return True

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # ── incoming packets (OSC thread) ──────────────────────────────────────

    def on_avatar_change(self, cb: Callable[[str], None]):
        """cb(avatar_id) runs on the asyncio loop when VRChat switches her avatar (/avatar/change)."""
        self._avatar_hooks.append(cb)

    def _on_message(self, address: str, *args):
        if address == AVATAR_CHANGE and args:
            self.avatar_id = str(args[0])
            with self._lock:
                self.params.clear()  # the old avatar's parameters no longer apply
            if self._loop is not None:
                for cb in self._avatar_hooks:
                    self._loop.call_soon_threadsafe(cb, self.avatar_id)
            return
        if not address.startswith(PARAM_PREFIX) or not args:
            return
        name, value = address[len(PARAM_PREFIX):], args[0]
        now = time.time()
        with self._lock:
            old = self.params.get(name, (None, 0.0))[0]
            self.params[name] = (value, now)
            self.last_rx_ts = now
        if old == value:
            return
        if self.debug and not name.startswith(_NOISY):
            print(f"[avatar] {name}: {old} -> {value}")
        if now - self.self_set_ts.get(name, 0.0) < SELF_SET_WINDOW_S:
            self.ignored_self += 1  # Luna changed it herself (e.g. her own [action:headpat])
            return
        hooks = self._hooks.get(name)
        if hooks and self._loop is not None:
            for cb in hooks:
                self._loop.call_soon_threadsafe(cb, name, value, old)

    # ── state helpers ──────────────────────────────────────────────────────

    def get(self, name: str, default: Any = None) -> Any:
        with self._lock:
            return self.params.get(name, (default, 0.0))[0]

    def alive(self, max_age_s: float = 120.0) -> bool:
        return self.last_rx_ts > 0 and time.time() - self.last_rx_ts < max_age_s

    def speed(self) -> float:
        try:
            return float(self.get("VelocityMagnitude", 0.0) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def grounded(self) -> bool:
        return bool(self.get("Grounded", True))

    def seated(self) -> bool:
        return bool(self.get("Seated", False)) or bool(self.get("InStation", False))
