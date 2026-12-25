"""Her talk key in VRChat (/input/Voice), whichever way the microphone is set up.

VRChat's microphone has two behaviours, and the setting is shared with Kai's own VRChat (both read the
same Windows registry), so it can change under her:

  - Push to Talk: the mic is open only while the key is held. She holds it for the whole reply.
  - Toggle:       every press flips mute. Pressing once per reply muted her on every other reply
                  (seen 2026-12-25, the day after Kai switched his own mic to Toggle).

VRChat reports her own mute state on her avatar's OSC output (/avatar/parameters/MuteSelf, which
avatar_sense.py already receives). With it she:
  - leaves an open mic alone, and presses the key only when she is muted;
  - checks, just before each sentence's audio, that the mic really is open, and presses again if not.
Until VRChat has reported anything she presses and lets go as before, and the check puts it right.

Off switch: VRCHAT_MIC_CHECK=false = always press at the start of a reply and let go at the end (the old
behaviour, right for Push to Talk only). VRCHAT_PTT=false still means she never touches the key at all.
"""
from __future__ import annotations

import asyncio
import time

from platforms.vrchat.flags import env_flag

RELEASE_TAIL_S = 0.35   # she lets go this long after her last word, so the end of it is not cut
TAP_GAP_S = 0.12        # between letting go and pressing again: VRChat reads OSC once a frame
SETTLE_S = 0.30         # VRChat's report of a press is not trusted sooner than this after it
FIX_WAIT_S = 0.50       # after pressing again, wait at most this long to see the mic open
MAX_FIXES = 2           # presses-again per reply; more would only make her mic flap
_POLL_S = 0.03


def enabled() -> bool:
    return env_flag("VRCHAT_MIC_CHECK", True)


class MicKey:
    """One per Luna. `send(0 or 1)` sets /input/Voice; `muted()` is her own MuteSelf as VRChat last
    reported it: True, False, or None when it has not reported. Never raises."""

    def __init__(self, send, muted, *, check: bool | None = None, sleep=asyncio.sleep,
                 clock=time.monotonic, log=print):
        self._send_raw, self._muted_raw = send, muted
        self._check = enabled() if check is None else bool(check)
        self._sleep, self._clock, self._log = sleep, clock, log
        self.held = False           # she is holding the key down
        self.fixes = 0              # times she had to press again, this session
        self._fixes_this_reply = 0
        self._last_send = float("-inf")
        self._said: set[str] = set()

    # ── the two things outside her ──────────────────────────────────────────────────────────────

    def _send(self, value: int) -> None:
        self._last_send = self._clock()
        try:
            self._send_raw(value)
        except Exception:
            pass

    def _muted(self):
        if not self._check:
            return None
        try:
            value = self._muted_raw()
        except Exception:
            return None
        return bool(value) if isinstance(value, (bool, int, float)) else None

    def _say_once(self, key: str, text: str) -> None:
        if key not in self._said:
            self._said.add(key)
            try:
                self._log(text)
            except Exception:
                pass

    async def _settled(self) -> None:
        """Waits until VRChat has had time to report what the last press did."""
        wait = SETTLE_S - (self._clock() - self._last_send)
        if wait > 0:
            await self._sleep(wait)

    # ── a reply ─────────────────────────────────────────────────────────────────────────────────

    async def open(self) -> None:
        """Start of a reply: her mic must be open from here on."""
        self._fixes_this_reply = 0
        if self._muted() is False:
            self._say_once("open", "[mic] her VRChat mic is already open (Toggle mode): leaving the talk key alone")
            return
        self._send(1)
        self.held = True

    async def verify(self) -> None:
        """Just before a sentence's audio: if VRChat says she is muted, press the key again."""
        if not self._check:
            return
        await self._settled()
        if self._muted() is not True or self._fixes_this_reply >= MAX_FIXES:
            return
        self._fixes_this_reply += 1
        self.fixes += 1
        self._say_once("fix", "[mic] her VRChat mic was muted as she started talking: pressed the talk key again")
        if self.held:
            self._send(0)
            await self._sleep(TAP_GAP_S)
        self._send(1)
        self.held = True
        waited = 0.0
        while waited < FIX_WAIT_S and self._muted() is True:
            await self._sleep(_POLL_S)
            waited += _POLL_S

    async def close(self, tail_s: float = RELEASE_TAIL_S) -> None:
        """End of the reply: let go if she is holding the key. (In Toggle mode that changes nothing.)"""
        if self._check and self._muted() is None:
            self._say_once("blind", "[mic] VRChat has not reported her mute state: pressing the talk key the old way "
                                    "(right for Push to Talk only)")
        if not self.held:
            return
        try:
            await self._sleep(tail_s)
        finally:
            self._send(0)
            self.held = False
