"""
Luna's face follows her emotions, on whatever avatar she is wearing.

Her avatar has one synced Int parameter that picks an expression (0 = the normal face: eyes track
people, blinking; 1..n = one expression each). Which number is which face, and which face goes
with which of her emotions, is data: platforms/vrchat/avatars/<avatar id>.json, section "face".
A new avatar is a new file there, not a change here. An avatar without a file (or without a
"face" section) gets no face messages at all.

Faces are moments, not masks. show() puts a face on when a sentence starts; tick() takes it off
again after "hold_s" seconds, or "linger_s" after release() (her last word), whichever is first,
so most of the time she wears the normal face. Several sentences in a row with the same emotion
are one moment. Overlays (blush, sweat, sparkle eyes) are separate on/off parameters that go on
and off with the face. Only changes are sent.

A gesture may bring a face too (gesture()), but only while she is quiet: mid-sentence her sentence's
emotion decides. The exception is a gesture whose face is part of it (firm=True: her emotes, a giggle
or a pout): that face stays for as long as the gesture plays, and the sentence's face follows it.

She is strictly platonic: anything with "heart" in its name is dropped while the file is read,
whatever the file says.

Everything here is pure: the sender, the clock and the dice are passed in (tests/test_vrchat_face.py).
osc.py owns the Face object and sends through set_param (her own OSC port only).

VRCHAT_FACE=false  turns all of this off (nothing is sent; her face stays as the avatar leaves it).
"""
from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

log = logging.getLogger("luna.face")

NORMAL = "normal"            # the look name for "no expression" in the avatar file
FORBIDDEN = ("heart",)       # never heart eyes: she is everyone's friend and nothing else


def enabled() -> bool:
    return env_flag("VRCHAT_FACE")


def _forbidden(text: Any) -> bool:
    low = str(text).lower()
    return any(word in low for word in FORBIDDEN)


@dataclass(frozen=True)
class Look:
    face: int                              # value for the face parameter
    overlays: tuple[str, ...] = ()         # on/off parameters that go on with it
    weight: float = 1.0                    # how often it is picked among an emotion's looks


@dataclass
class FaceMap:
    """One avatar's face controls and which look goes with which emotion / gesture."""
    param: str
    neutral: int = 0
    faces: dict[str, int] = field(default_factory=dict)        # expression name -> number
    overlays: dict[str, str] = field(default_factory=dict)     # short name -> on/off parameter
    emotions: dict[str, tuple[Look, ...]] = field(default_factory=dict)
    actions: dict[str, tuple[Look, ...]] = field(default_factory=dict)
    hold_s: float = 3.5
    linger_s: float = 0.8
    repeat_gap_s: float = 8.0

    @classmethod
    def from_data(cls, data: dict | None) -> "FaceMap | None":
        """The "face" section of an avatar file, or None when there is nothing usable in it."""
        sec = (data or {}).get("face")
        if not isinstance(sec, dict) or not sec.get("param"):
            return None
        try:
            fmap = cls(param=str(sec["param"]), neutral=int(sec.get("neutral", 0)),
                       hold_s=float(sec.get("hold_s", 3.5)), linger_s=float(sec.get("linger_s", 0.8)),
                       repeat_gap_s=float(sec.get("repeat_gap_s", 8.0)))
            fmap.faces = {str(k): int(v) for k, v in (sec.get("faces") or {}).items() if not _forbidden(k)}
        except (TypeError, ValueError) as e:
            log.warning("Avatar face section unusable (%s)", e)
            return None
        fmap.overlays = {str(k): str(v) for k, v in (sec.get("overlays") or {}).items()
                         if not _forbidden(k) and not _forbidden(v)}
        for table, out in ((sec.get("emotions"), fmap.emotions), (sec.get("actions"), fmap.actions)):
            for name, entries in (table or {}).items():
                if str(name).startswith("_") or not isinstance(entries, list):
                    continue
                looks = tuple(look for look in (fmap._look(e) for e in entries) if look is not None)
                if looks:
                    out[str(name).lower()] = looks
        return fmap

    def _look(self, entry) -> Look | None:
        """One look from the file: "Joy", or {"face": "Joy", "overlays": ["blush"], "weight": 2}."""
        if isinstance(entry, str):
            entry = {"face": entry}
        if not isinstance(entry, dict):
            return None
        name = str(entry.get("face", NORMAL))
        if name == NORMAL:
            face_id = self.neutral
        elif name in self.faces:
            face_id = self.faces[name]
        else:
            log.warning("Avatar file names a face '%s' that is not in its list; skipped", name)
            return None
        overlays = []
        for short in entry.get("overlays") or ():
            if short not in self.overlays:     # unknown or forbidden: the whole look goes, not half of it
                return None
            overlays.append(self.overlays[short])
        try:
            weight = max(0.0, float(entry.get("weight", 1.0)))
        except (TypeError, ValueError):
            weight = 1.0
        return Look(face_id, tuple(overlays), weight) if weight > 0 else None

    def params(self) -> list[str]:
        """Every avatar parameter this map can set."""
        return [self.param] + sorted(set(self.overlays.values()))


class Face:
    """Shows one look at a time and takes it off again. send(name, value) does the talking."""

    def __init__(self, send: Callable[[str, Any], None], rng=None, clock: Callable[[], float] = time.monotonic):
        self._send = send
        self._rng = rng if rng is not None else random.Random()
        self._clock = clock
        self._lock = threading.Lock()      # show() comes from the audio thread, tick() from the loop
        self.map: FaceMap | None = None
        self._forget()

    def _forget(self):
        self._face: int | None = None      # what the avatar shows now, as far as we know
        self._on: set[str] = set()         # overlays we switched on (and so must switch off)
        self._until: float | None = None   # when the current moment ends
        self._emotion: str | None = None   # emotion of the current reply's last moment
        self._emotion_ts = -1e9
        self._gesture: str | None = None   # the gesture (or idle) whose face is on, if that is what brought it
        self._firm_until: float | None = None   # an emote's face is on and keeps her face until then
        self._last_pick: dict[str, Look] = {}

    # ── which avatar ───────────────────────────────────────────────────────

    def use(self, face_map: FaceMap | None):
        """Switch to an avatar's face map (None = an avatar we know nothing about)."""
        with self._lock:
            if self.map is not None and self._on and enabled():
                for name in sorted(self._on):      # an overlay we switched on must not outlive the switch
                    self._send(name, False)
            self.map = face_map
            self._forget()
            if face_map is not None and enabled():
                # A face left on by a crashed brain would otherwise stay: the parameter may be saved
                self._put(Look(face_map.neutral))

    # ── moments ────────────────────────────────────────────────────────────

    def show(self, emotion: str | None, hold_s: float | None = None, force: bool = False) -> bool:
        """The face for one of her emotions, for a few seconds. False = nothing changed (unknown
        emotion, no face map, switched off, or the same emotion again inside one reply)."""
        fmap = self.map
        emo = (emotion or "").lower()
        if fmap is None or not enabled() or emo not in fmap.emotions:
            return False
        now = self._clock()
        with self._lock:
            if not force and emo == self._emotion and now - self._emotion_ts < fmap.repeat_gap_s:
                return False
            self._emotion, self._emotion_ts = emo, now
            if not force and self._firm_until is not None and now < self._firm_until:
                return False        # an emote has her face until it is over; tick() puts this emotion's on then
            self._firm_until = None
            self._gesture = None
            self._wear(self._pick(emo, fmap.emotions[emo]), now, hold_s)
        return True

    def gesture(self, action: str | None, hold_s: float | None = None, firm: bool = False) -> bool:
        """The face that goes with a gesture, where the avatar file names one (hold_s: for this long
        instead of the avatar's usual moment, e.g. as long as the gesture's animation plays).
        firm: the face is part of the gesture (an emote: a giggle, a pout), so it stays for all of that
        time, also while she talks; her sentence's emotion gets her face when it is over."""
        fmap = self.map
        act = (action or "").lower()
        if fmap is None or not enabled() or act not in fmap.actions:
            return False
        now = self._clock()
        with self._lock:
            self._wear(self._pick("action:" + act, fmap.actions[act]), now, hold_s)
            self._gesture = act
            self._firm_until = self._until if firm else None
        return True

    def release(self):
        """She stopped talking: the face goes a moment after her last word, and the next reply
        may show the same emotion again."""
        fmap = self.map
        if fmap is None:
            return
        with self._lock:
            self._emotion = None
            now = self._clock()
            if self._until is not None and not (self._firm_until is not None and now < self._firm_until):
                self._until = min(self._until, now + fmap.linger_s)     # an emote's face plays out instead

    def drop(self, action: str | None):
        """The gesture that brought her face is over before its time (an idle that wears one and ended):
        the face goes a moment from now. A face that something else brought is left alone."""
        fmap = self.map
        if fmap is None:
            return
        with self._lock:
            if self._until is not None and self._gesture is not None and self._gesture == (action or "").lower():
                self._gesture = None
                self._firm_until = None
                self._until = min(self._until, self._clock() + fmap.linger_s)

    def tick(self):
        """Call a few times a second: ends the moment when its time is up."""
        fmap = self.map
        if fmap is None or self._until is None:
            return
        with self._lock:
            now = self._clock()
            if self._until is not None and now >= self._until:
                emote_over, self._firm_until = self._firm_until is not None, None
                self._until = None
                self._gesture = None
                if not enabled():
                    return
                if emote_over and self._emotion in fmap.emotions:       # she is still talking: her sentence's face
                    self._wear(self._pick(self._emotion, fmap.emotions[self._emotion]), now, None)
                else:
                    self._put(Look(fmap.neutral))

    # ── internals (lock held) ──────────────────────────────────────────────

    def _pick(self, key: str, looks: tuple[Look, ...]) -> Look:
        # With three or more to choose from, never the same one twice in a row
        last = self._last_pick.get(key)
        pool = [look for look in looks if look != last] if len(looks) > 2 else list(looks)
        look = self._rng.choices(pool, weights=[lk.weight for lk in pool])[0]
        self._last_pick[key] = look
        return look

    def _wear(self, look: Look, now: float, hold_s: float | None):
        fmap = self.map
        self._put(look)
        plain = look.face == fmap.neutral and not look.overlays
        self._until = None if plain else now + (fmap.hold_s if hold_s is None else float(hold_s))

    def _put(self, look: Look):
        """Sends only what differs from what the avatar already shows."""
        if look.face != self._face:
            self._face = look.face
            self._send(self.map.param, int(look.face))
        for name in sorted(self._on - set(look.overlays)):
            self._send(name, False)
        for name in look.overlays:
            if name not in self._on:
                self._send(name, True)
        self._on = set(look.overlays)
