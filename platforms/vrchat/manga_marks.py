"""
Manga marks over Luna's head: an anger mark, a sweat drop, "?", "!", Zzz, a music note, a light bulb.

Her avatar carries the free "Manga Marks" item (EclipseForge, BOOTH; put on in Unity by LunaMangaSetup.cs,
through Modular Avatar). The item has one synced Int parameter: while it holds a mark's number the mark pops
up next to her head and throbs; back at 0 it is gone. Which number is which mark, and which mark goes with
which of her emotions, gestures and touches, is data: platforms/vrchat/avatars/<avatar id>.json, section
"marks". An avatar without that section gets no mark messages at all.

A mark is a moment, like her faces: feel() shows the mark of a sentence's emotion for "show_s" seconds and
tick() takes it away. So that it stays a punchline and not a tic, at least "gap_s" passes between two marks
and "repeat_s" before the same mark comes again; an emotion with several marks takes the first that is rested.
A gesture or a touch that has a mark (gesture(): a slap, her dance) shows it at once, whatever came before.
There is no dice here: the same things in the same order give the same marks.

She is strictly platonic: the item's heart ("Love") is never shown. Any mark with "love" or "heart" in its
name is dropped while the file is read, whatever the file says.

Everything here is pure: the sender and the clock are passed in (tests/test_vrchat_manga_marks.py).
osc.py owns the Marks object and sends through set_param (her own OSC port only).

VRCHAT_MANGA_MARKS=false  turns all of this off (nothing is sent; the marks stay usable from her avatar's menu).
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

log = logging.getLogger("luna.manga_marks")

FORBIDDEN = ("love", "heart")     # she is everyone's friend and nothing else


def enabled() -> bool:
    return env_flag("VRCHAT_MANGA_MARKS")


def _forbidden(text: Any) -> bool:
    low = str(text).lower()
    return any(word in low for word in FORBIDDEN)


@dataclass
class MarkMap:
    """One avatar's marks and what brings each of them."""
    param: str
    marks: dict[str, int] = field(default_factory=dict)                 # mark name -> number
    emotions: dict[str, tuple[str, ...]] = field(default_factory=dict)  # emotion -> marks, first choice first
    actions: dict[str, str] = field(default_factory=dict)               # gesture or touch name -> mark
    startup: dict[str, Any] = field(default_factory=dict)               # the item's switches, set once per avatar load
    show_s: float = 1.7
    gap_s: float = 10.0
    repeat_s: float = 40.0

    @classmethod
    def from_data(cls, data: dict | None) -> "MarkMap | None":
        """The "marks" section of an avatar file, or None when it is off or there is nothing usable in it."""
        sec = (data or {}).get("marks")
        if not enabled() or not isinstance(sec, dict) or not sec.get("param"):
            return None
        try:
            mmap = cls(param=str(sec["param"]), show_s=float(sec.get("show_s", 1.7)),
                       gap_s=float(sec.get("gap_s", 10.0)), repeat_s=float(sec.get("repeat_s", 40.0)))
            mmap.marks = {str(k): int(v) for k, v in (sec.get("marks") or {}).items()
                          if not str(k).startswith("_") and not _forbidden(k)}
        except (TypeError, ValueError) as e:
            log.warning("Avatar marks section unusable (%s)", e)
            return None
        if not mmap.marks or any(n <= 0 for n in mmap.marks.values()):
            return None
        for emotion, names in (sec.get("emotions") or {}).items():
            if str(emotion).startswith("_"):
                continue
            names = [names] if isinstance(names, str) else list(names or ())
            known = tuple(str(n) for n in names if str(n) in mmap.marks)
            if known:
                mmap.emotions[str(emotion).lower()] = known
        for action, name in (sec.get("actions") or {}).items():
            if not str(action).startswith("_") and str(name) in mmap.marks:
                mmap.actions[str(action).lower()] = str(name)
        mmap.startup = {str(k): v for k, v in (sec.get("set") or {}).items()
                        if not str(k).startswith("_") and not _forbidden(k)}
        return mmap

    def params(self) -> list[str]:
        """Every avatar parameter this map can set."""
        return [self.param] + sorted(self.startup)


class Marks:
    """Shows one mark at a time on the avatar she is wearing and takes it away again."""

    def __init__(self, send: Callable[[str, Any], None], clock: Callable[[], float] = time.monotonic):
        self._send = send
        self._clock = clock
        self._lock = threading.Lock()
        self._map: MarkMap | None = None
        self._forget()

    def _forget(self):
        self._showing = 0                       # the number the parameter holds now
        self._until = 0.0
        self._last_any = float("-inf")
        self._last: dict[str, float] = {}       # mark name -> when it was last shown

    def use(self, mark_map: MarkMap | None):
        """A new avatar (or none): a mark still showing on the old one is taken down first."""
        with self._lock:
            if self._map is not None and self._showing:
                self._send(self._map.param, 0)
            self._map = mark_map
            self._forget()
            if mark_map is not None:
                for name, value in mark_map.startup.items():
                    self._send(name, value)

    def feel(self, emotion: str | None) -> bool:
        """A sentence with this emotion starts: its mark, unless one was just shown. True = a mark went up."""
        with self._lock:
            m = self._map
            names = m.emotions.get((emotion or "").lower()) if m is not None else None
            if not names:
                return False
            now = self._clock()
            if now - self._last_any < m.gap_s:
                return False
            for name in names:
                if now - self._last.get(name, float("-inf")) >= m.repeat_s:
                    self._show(name, now)
                    return True
            return False

    def gesture(self, action: str | None) -> bool:
        """A gesture or a touch that has a mark of its own: shown at once. True = a mark went up."""
        with self._lock:
            m = self._map
            name = m.actions.get((action or "").lower()) if m is not None else None
            if name is None:
                return False
            self._show(name, self._clock())
            return True

    def _show(self, name: str, now: float):
        m = self._map
        number = m.marks[name]
        if number != self._showing:             # another mark switches at once; the same one just keeps going
            self._send(m.param, number)
            self._showing = number
        self._until = now + m.show_s
        self._last_any = now
        self._last[name] = now

    def tick(self):
        """Call a few times a second: takes the mark away when its moment is over."""
        with self._lock:
            if self._map is not None and self._showing and self._clock() >= self._until:
                self._send(self._map.param, 0)
                self._showing = 0
