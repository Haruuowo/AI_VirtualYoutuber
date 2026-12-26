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
  4. his avatar's voice meter HELD his talking level within the clip: at least two readings in a
     row at it (one blip from a click is not speech; readings up to 0.3 s after the clip count,
     because the meter trails the microphone)
                                               -> yes
  5. the meter has never shown his voice this session -> yes (it proves nothing yet)
  6. the meter moved (a reading of 0.06 or more) without reaching his level
                                               -> speech-to-text is asked for a second opinion
     ("probe"): the clip is sent, and what comes back and passes speech_check.py is hers to answer.
  7. otherwise -> no: the microphone heard something, his avatar did not talk.

The safety valve. A meter that misses him must not make her deaf, and music must not be able to
switch the rule off. So the only thing that counts against the meter is a clip from step 6 in which
speech-to-text understood a line of two words or more (probed()). Two of those within a minute,
with no clip the meter did show in between, and she listens by sound alone for two minutes
(VRCHAT_TALK_METER_REST_S), says so once, and then goes by the meter again.

Set from her notes of 26 Dec (two sessions, music in the room, 289 clips):
  - no clip of noise ever held his talking level, and all but six stayed under 0.06 (highest
    0.03); the six between 0.07 and 0.13 were three short lines of his ("What?"), a "Music." and
    two with nothing in them: those are step 6;
  - his own lines held his talking level for as little as 0.03 s (18 of 48 under the 0.15 s this
    rule first asked for, among them "Aw, you look so cute." at 0.10 s), so two readings in a row
    is the test now, not a length of time;
  - the first valve went by sound: "two clips in a row with 0.3 s of sound within 15 dB of his
    voice". In that room the music is about 5 dB under his voice, so it tripped 4 and 10 seconds
    after the rule came on and left it off for the rest of both sessions (214 of 289 clips).

"His talking level" is ear_gate.VoiceLevel's bar (a quarter of his recent loudest, 0.08 to 0.25),
the same one her VRChat ears use to tell his voice from room noise.

VRCHAT_TALK_METER=false   the old rule exactly

Only reads what Kai's VRChat already sends to 127.0.0.1:9001; nothing is ever sent to it.
Pure logic: times and readings are passed in.
"""
from __future__ import annotations

import os
import statistics
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

RECENT_S = 2.5     # the old rule: a talk signal this fresh still counts
SHOWN_S = 0.03     # his meter at talking level this long in one go (two readings in a row) = he spoke
HOLD_S = 0.25      # a reading is believed for at most this long without a newer one
LAG_S = 0.3        # the meter trails the microphone: readings this long after the clip still count
LIVE_S = 60.0      # no reading at all for this long = his VRChat is not reporting
BLIP = 0.02        # the old rule: any reading above this counted as a talk signal
STIR = 0.06        # the meter moved this much in a clip it did not vouch for: ask speech-to-text
MISSES = 2         # lines speech-to-text understood in such clips, before the meter is doubted ...
MISS_S = 60.0      # ... this close together
REST_S = 120.0     # how long she then listens by sound alone (VRCHAT_TALK_METER_REST_S)


def rest_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("VRCHAT_TALK_METER_REST_S", "") or REST_S))
    except ValueError:
        return REST_S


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
        self.rest_until = 0.0       # ... and then missed lines of his: by sound alone until then
        self._misses: list[float] = []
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
            self._misses.clear()
            if clip is not None and clip.sound_s >= 0.15:
                self.learn(clip.level_db)
            return Heard(True, "meter", "", shown, peak)
        if not self.proven:
            return Heard(True, "unproven", "", shown, peak)
        if now < self.rest_until:
            return Heard(True, "distrusted", "", shown, peak)
        why = "your avatar's voice meter showed no speech"
        if peak is not None and peak >= STIR:
            return Heard(True, "probe", why, shown, peak)   # speech-to-text settles it: probed()
        return Heard(False, "not shown", why, shown, peak)

    def probed(self, text: str, now: float):
        """What speech-to-text and the speech check made of a "probe" clip ("" = nothing in it)."""
        if len((text or "").split()) < 2:
            return
        self._misses = [ts for ts in self._misses if now - ts <= MISS_S] + [now]
        if len(self._misses) < MISSES:
            return
        rest = rest_seconds()
        self.rest_until, self._misses = now + rest, []
        took = f"{rest / 60:.0f} min" if rest >= 90 else f"{rest:.0f} s"
        self.out(f"[mic] your avatar's voice meter missed {MISSES} lines that speech-to-text understood: she "
                 f"listens by sound alone for {took}, then goes by the meter again")
