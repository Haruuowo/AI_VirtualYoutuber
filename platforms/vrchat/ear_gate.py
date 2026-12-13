"""
Decides whether something Luna's VRChat-only ears picked up is worth answering.

Recording her own VRChat (process_audio.py) also records two things she must NOT answer:
  - Kai's avatar. Kai is already heard through his real microphone, so this would be every sentence
    twice. Worse, his mic picks up Luna's voice from his speakers / headphones and his avatar plays
    it back to her: she hears HERSELF, too garbled for the text echo filter to recognise.
  - Anything said while she herself is talking (the same echo coming back through any other player
    on speakers), unless it calls her by name.

Both are decided by TIME, not by text: we know when Kai's avatar was making sound (its Voice
parameter over OSC), when his microphone heard a sentence, and when Luna was speaking. Kai's voice
reaches her VRChat up to a second late, so the Kai check also tries the span moved earlier. And when
Kai is the only other player in the room, every voice her VRChat plays is his.
Pure logic, no audio. Used only when VRCHAT_WORLD_EARS=vrchat; turn the gate alone off with
VRCHAT_EAR_GATE=false.
"""
from __future__ import annotations

import os
import re
import threading
from collections import deque
from typing import Any, Callable

KAI_COVERAGE = 0.45    # this much of the sentence had Kai's avatar making sound -> it's Kai's avatar
SELF_COVERAGE = 0.45   # this much of it overlapped Luna's own speech -> her echo
SELF_TAIL_S = 1.2      # her voice takes a moment to come back through VRChat after she stops
KAI_MAX_LAG_S = 0.75   # VRChat plays a voice in another client later; with the 0.3 s pad this covers ~1 s
MIC_DUP_WINDOW_S = 10.0
MIC_DUP_OVERLAP = 0.6


class VoiceLevel:
    """
    Is Kai's avatar really talking, or is his microphone just picking up the room?

    VRChat's Voice value sits around 0.02-0.15 whenever his mic hears ANYTHING (his friends coming
    out of his headphones, a fan, typing) and jumps to 0.3-0.8 when he actually speaks. Treating
    every blip above 0.02 as "Kai is talking" threw away his friends' sentences as if they were his.
    The bar is a quarter of his recent loudest level, kept between 0.08 and 0.25.
    VRCHAT_KAI_VOICE_MIN=<number> fixes the bar by hand.
    """

    def __init__(self, start_peak: float = 0.6, half_life_s: float = 600.0):
        self.peak, self.half_life_s = start_peak, half_life_s
        self._last_ts: float | None = None
        try:
            self.fixed = float(os.getenv("VRCHAT_KAI_VOICE_MIN", "") or 0.0)
        except ValueError:
            self.fixed = 0.0

    def threshold(self) -> float:
        return self.fixed if self.fixed > 0 else min(0.25, max(0.08, 0.25 * self.peak))

    def is_talking(self, value: float, now: float) -> bool:
        if self._last_ts is not None and now > self._last_ts:
            self.peak *= 0.5 ** ((now - self._last_ts) / self.half_life_s)   # slowly forget old shouting
        self._last_ts = now
        self.peak = max(self.peak, min(1.0, value))
        return value >= self.threshold()


def ear_gate_enabled() -> bool:
    return os.getenv("VRCHAT_EAR_GATE", "true").lower() not in ("0", "false", "no", "off")


class ActivityLog:
    """Remembers moments when something was 'on' and answers: how much of a time span was covered?"""

    def __init__(self, keep_s: float = 60.0, pad_s: float = 0.3):
        self.keep_s, self.pad_s = keep_s, pad_s
        self._marks: deque[float] = deque()
        self._lock = threading.Lock()

    def mark(self, ts: float):
        with self._lock:
            if self._marks and ts - self._marks[-1] < 0.04:
                return
            self._marks.append(ts)
            while self._marks and ts - self._marks[0] > self.keep_s:
                self._marks.popleft()

    def mark_span(self, start: float, end: float, step: float = 0.1):
        """Mark a whole stretch at once (a sentence the microphone just finished hearing)."""
        t = start
        while t <= end:
            self.mark(t)
            t += step

    def coverage_lagged(self, start: float, end: float, max_lag_s: float = KAI_MAX_LAG_S,
                        step_s: float = 0.25) -> float:
        """
        Coverage of [start, end] when the sound was made up to max_lag_s BEFORE it was heard.
        The second half of the span has to be covered as well: someone answering right after the
        marked voice stopped overlaps its tail once shifted, but only at their start.
        """
        best, lag = 0.0, 0.0
        while lag <= max_lag_s + 1e-9:
            s, e = start - lag, end - lag
            best = max(best, min(self.coverage(s, e), self.coverage((s + e) / 2.0, e)))
            lag += step_s
        return best

    def last(self) -> float:
        """When it was last 'on' (0.0 = never)."""
        with self._lock:
            return self._marks[-1] if self._marks else 0.0

    def coverage(self, start: float, end: float, step: float = 0.1) -> float:
        """Fraction (0..1) of [start, end] that had a mark within pad_s."""
        with self._lock:
            marks = list(self._marks)
        if not marks or end <= start:
            return 0.0
        n = max(1, int(round((end - start) / step)))
        hit = 0
        j = 0
        for i in range(n):
            t = start + (i + 0.5) * (end - start) / n
            while j < len(marks) and marks[j] < t - self.pad_s:
                j += 1
            if j < len(marks) and marks[j] <= t + self.pad_s:
                hit += 1
        return hit / n


def heard_already(words: set[str], ts: float, heard: list[tuple[float, set[str]]]) -> bool:
    """True if another ear caught this same sentence within the last few seconds."""
    return len(words) >= 3 and any(
        abs(ts - h_ts) <= MIC_DUP_WINDOW_S and same_sentence(words, h_words) for h_ts, h_words in heard)


# A sentence that ends on one of these was cut off by a pause ("because right now she only has")
_DANGLING = frozenset(
    "and or but so because if when while which the a an to of in on at for with from by about than "
    "is are was were am has have had can could will would should my your their our very really just "
    "only also not".split())
_WORDS_RE = re.compile(r"[a-z']+")


def looks_unfinished(text: str) -> bool:
    """The speaker paused mid-sentence: ends with a comma / '...' or on a word that needs more after it."""
    t = (text or "").strip()
    words = _WORDS_RE.findall(t.lower())
    if len(words) < 3 or t.endswith(("?", "!")):
        return False
    return t.endswith((",", "...", "\u2026")) or words[-1] in _DANGLING


def mic_join_seconds() -> float:
    """How long to wait for the rest of a cut-off sentence (VRCHAT_MIC_JOIN_S, 0 = don't wait)."""
    try:
        return max(0.0, float(os.getenv("VRCHAT_MIC_JOIN_S", "2.5")))
    except ValueError:
        return 2.5


class FragmentJoiner:
    """
    Holds a cut-off sentence for a moment and glues the next thing said onto it, so Luna answers
    "because right now she only has one outfit" once, not "because right now she only has".
    emit(text, payload) is called from the caller's thread or a timer thread.
    """

    def __init__(self, emit: Callable[[str, Any], None], hold_s: float | None = None,
                 still_talking: Callable[[], bool] = lambda: False, max_hold_s: float = 8.0):
        self.emit = emit
        self.hold_s = mic_join_seconds() if hold_s is None else hold_s
        self.still_talking, self.max_hold_s = still_talking, max_hold_s
        self._lock = threading.Lock()
        self._held: tuple[str, Any] | None = None
        self._timer: threading.Timer | None = None
        self._waited = 0.0
        self._joins = 0

    def feed(self, text: str, payload: Any = None):
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if self._held is not None:
                text = f"{self._held[0].rstrip('.,… ')} {text}"
                self._held = None
                self._joins += 1
            if self.hold_s > 0 and self._joins < 2 and looks_unfinished(text):
                self._held, self._waited = (text, payload), 0.0
                self._arm()
                return
            self._joins = 0
        self.emit(text, payload)

    def _arm(self):
        self._timer = threading.Timer(self.hold_s, self._timeout)
        self._timer.daemon = True
        self._timer.start()

    def _timeout(self):
        with self._lock:
            if self._held is None:
                return
            self._waited += self.hold_s
            if self.still_talking() and self._waited < self.max_hold_s:
                self._arm()  # they're mid-sentence right now: the rest is on its way
                return
            held, self._held, self._timer, self._joins = self._held, None, None, 0
        self.emit(*held)


def same_sentence(words: set[str], other: set[str]) -> bool:
    """Most of the shorter one's words are in the other (two microphones hearing the same sentence)."""
    if not words or not other:
        return False
    small, big = (words, other) if len(words) <= len(other) else (other, words)
    return len(small & big) / len(small) >= MIC_DUP_OVERLAP


ECHO_WORD_SHARE = 0.34   # this share of a line's meaningful words are hers -> it can be her echo
_FILLER = _DANGLING | frozenset("i you he she it we they me him her them this that these those what who how why "
                                "do does did yes no oh okay ok yeah well like there here be been".split())


def echo_like(words: set[str] | None, own_said: list[set[str]] | None) -> bool:
    """
    Could this line be her own speech coming back (even garbled by speech-to-text)?
    True when a third of its meaningful words are in what she just said, or when there is too
    little to judge. A friend talking over her about something else shares almost none: before
    this, 27 such lines in three sessions were thrown away as "her echo" just for overlapping her.
    """
    if not words or not own_said:
        return True
    mine = set().union(*own_said) - _FILLER
    theirs = words - _FILLER
    if len(theirs) < 3:
        return True
    return len(theirs & mine) / len(theirs) >= ECHO_WORD_SHARE


def is_kai(start: float, end: float, *logs: ActivityLog | None) -> bool:
    """Kai was speaking for this span, going by any of the logs (his avatar's Voice, his microphone)."""
    return any(lg is not None and lg.coverage_lagged(start, end) >= KAI_COVERAGE for lg in logs)


def verdict(start: float, end: float, kai: ActivityLog, own: ActivityLog, called_luna: bool,
            words: set[str] | None = None, mic_heard: list[tuple[float, set[str]]] | None = None,
            *, kai_mic: ActivityLog | None = None, only_kai_here: bool = False,
            own_said: list[set[str]] | None = None) -> str:
    """
    'ok'   answer it (another player talking to her)
    'kai'  Kai's avatar was the one making sound (his voice comes in by microphone instead)
    'self' it overlapped her own speech AND sounds like what she said (own_said: her recent
           sentences as word sets; without them, overlapping alone decides, as before)
    'dup'  the microphone already heard this same sentence
    kai_mic: when Kai's microphone heard a sentence. only_kai_here: he is the only other player.
    """
    if not ear_gate_enabled():
        return "ok"
    if only_kai_here or is_kai(start, end, kai, kai_mic):
        return "kai"
    if not called_luna and own.coverage(start, end) >= SELF_COVERAGE and echo_like(words, own_said):
        return "self"
    if words and mic_heard and heard_already(words, end, mic_heard):
        return "dup"
    return "ok"
