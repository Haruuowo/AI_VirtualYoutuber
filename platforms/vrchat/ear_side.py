"""
Which side a voice came from.

Her VRChat ears are a stereo recording of what her own VRChat plays, and VRChat places every voice
in space: someone on her left is louder in her left channel. The listener used to mix the two
channels together before doing anything else, so that was thrown away. This keeps the loudness of
each channel for the last half minute (two numbers per chunk, no sound), and says for a heard line
whether it came from her left, her right, or cannot be told.

With two guests and one line labelled "Someone nearby" (her voice-id could name 0 of the 10 guest
lines in the 26 Dec sessions) the side is the only evidence there is of who spoke.

It has not been checked against a live session, so she does not take it on faith. EarCheck compares
it with what she knows: each time a voice whose owner she CAN place is heard (Kai through his own
avatar, placed by her head sensors when he is the only other player, or by his body in a group; a
guest her voice-id named), the side must match where that person stands. Only after NEED such
checks with AGREE of them right does group_talk.py use the side for a voice with no name; if her
sound turns out not to be left/right at all, it never does. Her console says which, once.
What she learned is kept in data/luna_ear_side.json (the last RECENT right/wrong marks: a fact
about HER sound, nothing about anyone's voice or words), so it does not start over every session.

Wired in by group_talk.py: `ear()` is fed from the world-ears listener before the two channels are
mixed, `side_before()` is asked for each heard line.

VRCHAT_EAR_SIDE=false   off: nothing is measured, a nameless voice has no side (as before)
"""
from __future__ import annotations

import json
import math
import threading
from collections import deque
from dataclasses import dataclass

from platforms.vrchat.flags import env_flag

KEEP_S = 30.0          # how long the two loudness figures of a chunk are kept
VOICED_RMS = 0.009     # a chunk this loud is voice (the same level her ears start a line at)
MIN_CHUNKS = 8         # fewer voiced chunks than this in a line: no side
MIN_DB = 4.0           # one ear must be this much louder over the whole line
MIN_SHARE = 0.7        # ...and louder in this share of its chunks (two people at once are not a side)
CHECK_MIN_DEG = 15.0   # a check needs the speaker at least this far from straight ahead of her head
NEED = 5               # checks before she trusts her ears
AGREE = 0.8            # share of them that must match what she saw
RECENT = 20            # only the last this many checks count
LINE_GAP_S = 0.7       # a pause this long is the end of a line (the same as her ears use)
LINE_MAX_S = 8.0       # a line is never longer than this
CLOCK_SLACK_S = 0.6    # a line's end by another clock (Kai's microphone) may be this far from her ears'
ONE_VOICE_DB = 6.0     # "one voice, clearly on one side": this much louder in that ear,
ONE_VOICE_SHARE = 0.9  # ...in nearly every chunk (someone cutting in from elsewhere fails this)


def enabled() -> bool:
    return env_flag("VRCHAT_EAR_SIDE")


@dataclass(frozen=True)
class Pan:
    db: float          # how much louder her right ear heard it (negative: her left)
    share: float       # share of its chunks that agree with that
    chunks: int

    @property
    def side(self) -> int:
        """-1 her left, +1 her right, 0 cannot be told."""
        if self.chunks < MIN_CHUNKS or abs(self.db) < MIN_DB or self.share < MIN_SHARE:
            return 0
        return 1 if self.db > 0 else -1

    @property
    def one_voice(self) -> bool:
        """One voice, clearly on one side, with nobody talking over it from somewhere else."""
        return self.side != 0 and abs(self.db) >= ONE_VOICE_DB and self.share >= ONE_VOICE_SHARE


class EarSide:
    """Fed from the audio thread, asked from the listener thread."""

    def __init__(self):
        self._chunks: deque[tuple[float, float, float]] = deque()     # when, left power, right power
        self._lock = threading.Lock()

    def feed(self, pcm, channels: int, ts: float) -> None:
        """One chunk of interleaved 16-bit sound as it arrives (before it is mixed down to mono)."""
        if channels != 2 or len(pcm) < 2:
            return
        x = pcm[: len(pcm) // 2 * 2].reshape(-1, 2).astype("float32") / 32768.0
        left, right = float((x[:, 0] ** 2).mean()), float((x[:, 1] ** 2).mean())
        with self._lock:
            self._chunks.append((float(ts), left, right))
            while self._chunks and ts - self._chunks[0][0] > KEEP_S:
                self._chunks.popleft()

    def side(self, start: float, end: float) -> Pan | None:
        """Where the sound between `start` and `end` came from; None when there was none."""
        with self._lock:
            span = [(l, r) for ts, l, r in self._chunks if start <= ts <= end]
        voiced = [(l, r) for l, r in span if math.sqrt((l + r) / 2.0) > VOICED_RMS]
        if not voiced:
            return None
        left, right = sum(l for l, _r in voiced), sum(r for _l, r in voiced)
        db = 10.0 * math.log10((right + 1e-12) / (left + 1e-12))
        agree = sum(1 for l, r in voiced if (r > l) == (db > 0))
        return Pan(db, agree / len(voiced), len(voiced))


    def side_before(self, end: float) -> Pan | None:
        """Where the line that ended about `end` came from: its own stretch of sound, back to the
        pause before it. None when nothing was heard around then."""
        with self._lock:
            voiced = [ts for ts, l, r in self._chunks
                      if ts <= end + CLOCK_SLACK_S and math.sqrt((l + r) / 2.0) > VOICED_RMS]
        if not voiced or voiced[-1] < end - CLOCK_SLACK_S - LINE_GAP_S:
            return None
        start = last = voiced[-1]
        for ts in reversed(voiced[:-1]):
            if start - ts > LINE_GAP_S or last - ts > LINE_MAX_S:
                break
            start = ts
        return self.side(start, last)


class EarCheck:
    """Has the side she hears matched where the speaker really stood?"""

    def __init__(self, path=None):
        self._hits: deque[bool] = deque(maxlen=RECENT)
        self.tested = 0
        self._said: bool | None = None
        self._path = path
        try:
            if path is not None:
                with open(path, encoding="utf-8") as f:
                    self._hits.extend(bool(h) for h in json.load(f)["hits"][-RECENT:])
                self._said = self.trusted() if len(self._hits) >= NEED else None
        except (OSError, ValueError, KeyError, TypeError):
            self._hits.clear()

    def sample(self, side: int, angle: float) -> None:
        """A voice heard on `side` (-1 / +1) whose owner she placed `angle` degrees right of her head."""
        if side == 0 or abs(angle) < CHECK_MIN_DEG:
            return
        self._hits.append((angle > 0) == (side > 0))
        self.tested += 1
        try:
            if self._path is not None:
                with open(self._path, "w", encoding="utf-8") as f:
                    json.dump({"hits": [int(h) for h in self._hits]}, f)
        except OSError:
            pass

    def trusted(self) -> bool:
        return len(self._hits) >= NEED and sum(self._hits) / len(self._hits) >= AGREE

    def news(self) -> str | None:
        """One line for her log when her ears earn (or lose) her trust."""
        if len(self._hits) < NEED or self.trusted() == self._said:
            return None
        self._said = self.trusted()
        n, hit = len(self._hits), sum(self._hits)
        if self._said:
            return (f"the side she hears a voice on agreed with where the speaker stood {hit} of {n} times: "
                    f"she now uses it to place voices she cannot name")
        return (f"the side she hears a voice on matched where the speaker stood only {hit} of {n} times: "
                f"not used (her VRChat's sound may not be left/right)")
