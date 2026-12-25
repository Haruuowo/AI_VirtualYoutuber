"""
"Only hear me when I talk in VRChat" (her default ear mode, F8 switches it), made to mean that
with an open microphone too.

The old rule let a microphone clip through when Kai's VRChat microphone was unmuted, or a talk
signal was under 2.5 s old (the V key, an unmute, or his avatar's voice meter above 0.02). That is
right for push to talk. With VRChat's microphone on Toggle it is open all the time, so the rule was
always true: typing, a breath, the television, each got through as "Kai talking". And the meter
passes 0.02 on any sound his microphone hears.

The rule now, for each clip (decide()):
  1. old rule says no                          -> no (it is never MORE open than before)
  2. his microphone was switched on or off within the clip or 2.5 s of it (that is what holding
     the talk key does), or the V key was down and his VRChat reports nothing at all (no OSC: the
     key is all there is to go by)
                                               -> yes: push to talk, as before
     (With his VRChat reporting, a V that switched nothing was typed somewhere else: step 4 decides.
     "Reporting" = it has told us the state of his microphone, or its meter is arriving. VRChat
     only sends that state when it changes, so after a restart of her brain an open microphone is
     never reported: the meter is.)
  3. his VRChat is not reporting a meter (OSC off, not in VRChat, no reading for a minute)
                                               -> yes: the old rule, rather than going deaf
  4. his avatar's voice meter HELD his talking level for 0.15 s within the clip (at least two
     readings in a row; one blip from a click is not speech; readings up to 0.3 s after the clip
     count, because the meter trails the microphone)
                                               -> yes
  5. otherwise -> no: the microphone heard something, his avatar did not talk.
     Unless the meter has never shown his voice this session, or it missed two clips in a row that
     by their sound were clearly him (0.3 s of sound, as loud as the clips the meter did confirm):
     then the meter is not believed and the old rule applies for the rest of the session (said
     once in the console).

"His talking level" is ear_gate.VoiceLevel's bar (a quarter of his recent loudest, 0.08 to 0.25),
the same one her VRChat ears use to tell his voice from room noise.

VRCHAT_TALK_METER=false   the old rule exactly

Only reads what Kai's VRChat already sends to 127.0.0.1:9001; nothing is ever sent to it.
Pure logic: times and readings are passed in.
"""
from __future__ import annotations

import statistics
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

RECENT_S = 2.5     # the old rule: a talk signal this fresh still counts
SHOWN_S = 0.15     # his meter at talking level for this long in one go = he spoke
HOLD_S = 0.25      # a reading is believed for at most this long without a newer one
LAG_S = 0.3        # the meter trails the microphone: readings this long after the clip still count
LIVE_S = 60.0      # no reading at all for this long = his VRChat is not reporting
BLIP = 0.02        # the old rule: any reading above this counted as a talk signal
CLEAR_S = 0.3      # a clip with this much sound, at his usual loudness, is clearly him by its sound
CLEAR_DB = 15.0    # ... "his usual loudness" = within this of the clips the meter confirmed
MISSES = 2         # the meter missed this many clearly-him clips in a row: stop believing it


def enabled() -> bool:
    return env_flag("VRCHAT_TALK_METER")


class Meter:
    """His avatar's Voice readings as they arrive (VRChat sends one whenever the value changes)."""

    def __init__(self, keep: int = 1200):
        self._samples: deque[tuple[float, float]] = deque(maxlen=keep)
        self._lock = threading.Lock()

    def add(self, ts: float, value: float):
        with self._lock:
            self._samples.append((ts, value))

    def last_ts(self) -> float:
        with self._lock:
            return self._samples[-1][0] if self._samples else 0.0

    def _window(self, start: float, end: float) -> list[tuple[float, float]]:
        with self._lock:
            return sorted(s for s in self._samples if start <= s[0] <= end)

    def peak(self, start: float, end: float) -> float | None:
        values = [v for _ts, v in self._window(start, end)]
        return max(values) if values else None

    def shown(self, start: float, end: float, level: float) -> float:
        """Longest stretch (seconds) within [start, end] that the meter stayed at or above `level`:
        from the first such reading to the reading that fell below it. One reading alone is 0."""
        best, run_start, count, prev = 0.0, None, 0, 0.0

        def close(until: float):
            nonlocal best, run_start, count
            if run_start is not None and count >= 2:
                best = max(best, until - run_start)
            run_start, count = None, 0

        for ts, value in self._window(start, end):
            if run_start is not None and ts - prev > HOLD_S:
                close(prev + HOLD_S)          # nothing newer came: the level is not believed any longer
            if value >= level:
                if run_start is None:
                    run_start = ts
                count, prev = count + 1, ts
            else:
                close(ts)
        close(min(prev + HOLD_S, end))
        return round(best, 3)


@dataclass(frozen=True)
class Heard:
    ok: bool                        # treat the clip as Kai talking in VRChat
    how: str                        # which step decided (see the module docstring)
    why: str = ""                   # for a "no": the reason, in words
    shown_s: float | None = None    # how long the meter held his talking level during the clip
    peak: float | None = None       # the meter's highest reading during the clip
    clear: bool = False             # a "no" for a clip that by its sound was clearly him


def clearly_him(clip: Any, usual_db: float | None) -> bool:
    """By its sound alone (speech_check.Clip): plenty of it, and as loud as he usually is."""
    return (clip is not None and usual_db is not None and clip.sound_s >= CLEAR_S
            and clip.level_db > usual_db - CLEAR_DB)


class TalkGate:
    """Fed with what arrives from Kai's VRChat (key(), mute(), voice()); asked per clip (decide())."""

    def __init__(self, out: Callable[[str], None] = print):
        self.meter = Meter()
        self.out = out
        self.unmuted = False
        self.last_talk = 0.0        # the old rule's "talk signal"
        self.key_ts = 0.0           # the V key was down
        self.switch_ts = 0.0        # his microphone was switched on or off
        self.reports_mute = False   # his VRChat has told us its microphone state at least once
        self.proven = False         # the meter has shown his voice during a clip this session
        self.distrusted = False     # ... and then missed clips that were clearly him
        self._misses = 0
        self._levels: deque[float] = deque(maxlen=15)   # how loud the clips were that the meter confirmed

    def learn(self, level_db: float):
        self._levels.append(level_db)

    def usual_db(self) -> float | None:
        """How loud he is at the microphone, going by the clips his meter confirmed."""
        return round(statistics.median(self._levels), 1) if self._levels else None

    def key(self, ts: float):
        """The talk key (V) is down."""
        self.last_talk = self.key_ts = ts

    def mute(self, muted: bool, ts: float):
        """A MuteSelf message: his VRChat microphone was switched."""
        self.unmuted, self.switch_ts, self.reports_mute = not muted, ts, True
        if self.unmuted:
            self.last_talk = ts

    def voice(self, value: float, ts: float):
        """A Voice message: his avatar's voice meter."""
        self.meter.add(ts, value)
        if value > BLIP:
            self.last_talk = ts

    def decide(self, start: float, end: float, now: float, level: float, clip: Any = None) -> Heard:
        """
        start..end: when the clip's sound was made. now: when it is being decided (a moment later).
        level: his talking level on the meter. clip: the clip's own figures (speech_check.Clip),
        only used to notice a meter that misses him.
        """
        if not (self.unmuted or now - self.last_talk <= RECENT_S):
            return Heard(False, "muted", "your VRChat microphone is muted")
        if not enabled():
            return Heard(True, "old rule")
        reporting = self.reports_mute or now - self.meter.last_ts() <= LIVE_S
        held = self.switch_ts if reporting else self.key_ts
        if now - held <= (now - start) + RECENT_S:
            return Heard(True, "talk key")
        if now - self.meter.last_ts() > LIVE_S:
            return Heard(True, "no meter")
        shown, peak = self.meter.shown(start, end + LAG_S, level), self.meter.peak(start, end + LAG_S)
        if shown >= SHOWN_S:
            if not self.proven:
                self.proven = True
                self.out("[mic] your VRChat microphone is open: she now takes a sound for you talking only "
                         "when your avatar's voice meter shows it (VRCHAT_TALK_METER=false = every sound)")
            self._misses = 0
            if clip is not None and clip.sound_s >= SHOWN_S:
                self.learn(clip.level_db)
            return Heard(True, "meter", "", shown, peak)
        if not self.proven:
            return Heard(True, "unproven", "", shown, peak)
        if self.distrusted:
            return Heard(True, "distrusted", "", shown, peak)
        why = ("your avatar's voice meter showed no speech" if shown <= 0 else
               f"your avatar's voice meter showed only {shown:.2f} s of speech")
        clear = clearly_him(clip, self.usual_db())
        if clear:
            self._misses += 1
            if self._misses >= MISSES:
                self.distrusted = True
                self.out(f"[mic] your avatar's voice meter missed {self._misses} clips in a row that sounded "
                         "like you: she listens by sound alone for the rest of this session")
                return Heard(True, "distrusted", "", shown, peak)
            self.out(f"[mic] (not you talking in VRChat: {why}, though it sounded like you)")
        return Heard(False, "not shown", why, shown, peak, clear)
