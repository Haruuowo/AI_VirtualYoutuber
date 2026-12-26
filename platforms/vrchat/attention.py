"""
Whom she attends to when two or three people are around her: one target, locked, with hysteresis.

people.py knows who is in the room and where each of them is. This module decides who her ONE
current target is, and nothing else: it moves no eyes, neck or feet. The body code asks `current()`.

The rule:

  1. One target at a time: the person who last spoke to her (or whom she is answering).
  2. While she is speaking, and for SPEAK_TAIL_S after her last word, the target CANNOT change:
     not for her name, not for a nearer body, not because a time ran out. She finishes her line
     looking at the person she is answering.
  3. Outside her own speech, somebody else who speaks to her becomes the target only after being
     the better choice for the dwell time (VRCHAT_ATTENTION_DWELL_S, 2 s), counted from the moment
     they stopped speaking (she hears a line about a second after that). If the target speaks
     again meanwhile, or a third person does, the count starts over. Two things skip the dwell:
     they said her name, or she is about to answer them.
  4. After any switch there is no other switch for the cooldown (VRCHAT_ATTENTION_COOLDOWN_S, 2 s).
     One exception, so that rule 2 can hold: an answer she is about to give takes the target at her
     first word at the latest, even inside the cooldown.
  5. Talk that is not for her never changes the target; whoever said it is only first in line for
     the next idle glance. A voice she can neither name nor place changes nothing either.
  6. After her answer she stays with them AFTER_REPLY_S, then the target is "at rest": still the
     current target, no longer held. Idle looks at the others are glances of her head and eyes
     (group_gaze.py); `next_look()` says whose turn it is so nobody is stared at or left out. A
     glance never changes the target and never turns her body.

The target is a PERSON, not a box. `current().place` says where they are right now (people.Place: a
body in view, the radar's head beside her, where they stood a moment ago, or unknown), read fresh
every tick. When their box drops out the answer is "where they stood" and then "unknown". It is
never the neighbour's box, however big or central that one is. `current().bearing` is that place
with the detector's jitter smoothed out; it only jumps when the target itself changes (rule 4), or
when her own body turns.

    t = attention.current()        # None, or:
    t.name                         # "Kai", a guest's name, or None (a voice she cannot name)
    t.why                          # "addressed" | "answering" | "with" | "rest"
    t.held                         # False once at rest
    t.place.kind / .track_id       # see people.Place
    t.bearing / t.place.distance   # degrees to the right of her body / metres (radar only)

Off with the rest of the group code: VRCHAT_GROUP_TALK=false.
Pure logic: time comes in through `now`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from platforms.vrchat.people import NOWHERE, Circle, Heard, Person, Place

ADDRESSED_S = 8.0      # how long someone who spoke to her is held while no answer has started
ANSWER_START_S = 10.0  # an answer that has not made a sound by now is not coming
AFTER_REPLY_S = 3.0    # after her last word she stays with them this long
SPEAK_TAIL_S = 1.0     # the lock of rule 2 lasts this long past her last word
WAITING_S = 10.0       # someone who spoke to her this long ago and never got the target is let go
VOICE_FIRST_S = 6.0    # whoever said something this recently gets the next idle glance
SMOOTH = 0.5           # share of a new reading taken each tick
SMOOTH_MAX_DEG = 20.0  # a bigger step than this is real (a source changed): followed at once


def _seconds(key: str, default: float) -> float:
    try:
        value = float(os.getenv(key, ""))
    except ValueError:
        return default
    return value if 0.0 <= value <= 30.0 else default


def dwell_s() -> float:
    return _seconds("VRCHAT_ATTENTION_DWELL_S", 2.0)


def cooldown_s() -> float:
    return _seconds("VRCHAT_ATTENTION_COOLDOWN_S", 2.0)


@dataclass(frozen=True)
class Focus:
    key: str               # who, for comparing: a person's key, or "#<track>" / "radar" for a nameless voice
    name: str | None       # None: someone she cannot name
    why: str               # "addressed" | "answering" | "with" | "rest"
    place: Place
    bearing: float | None  # place.bearing, smoothed
    since: float

    @property
    def held(self) -> bool:
        return self.why != "rest"


@dataclass
class _Target:
    key: str
    person: Person | None
    track_id: int | None       # a nameless speaker: the body their voice came from
    radar_run: int | None      # ...or the radar head it came from (people.Circle.radar_run)
    why: str
    since: float
    until: float
    started: bool = False      # her answer to them has made a sound


@dataclass
class _Candidate:
    target: _Target
    since: float
    urgent: bool               # skips the dwell
    answer: bool               # she is about to answer them


class Attention:
    def __init__(self, circle: Circle):
        self.circle = circle
        self._target: _Target | None = None
        self._cand: _Candidate | None = None
        self._focus: Focus | None = None
        self._switched = -1e9
        self._spoke_ts = -1e9
        self._was_speaking = False
        self._smooth: tuple[str, float] | None = None
        self._looked: dict[str, float] = {}
        self._voice_at: tuple[str, float] | None = None     # who was overheard last, and when

    # ── what happens ──────────────────────────────────────────────────────

    def spoke(self, heard: Heard, now: float, to_her: bool, named: bool = False, since: float | None = None) -> None:
        """A line was heard. to_her: it is one she is going to answer. named: it had her name in it.
        since: when they stopped speaking, if known (the dwell of rule 3 counts from then)."""
        since = now if since is None else max(now - WAITING_S, min(now, since))
        if not to_her:
            key = self._key(heard)
            if key:
                self._voice_at = (key, now)
            return
        new = self._make(heard, "addressed", now, now + ADDRESSED_S)
        if new is None:
            return
        cur, cand = self._target, self._cand
        if cur is not None and cur.key == new.key:
            if cur.why != "answering":
                cur.why, cur.until = "addressed", new.until
            if cand is not None and not cand.answer:
                self._cand = None            # the target spoke again: nobody else is the better choice
            return
        if cand is not None and cand.answer:
            return                           # she is already about to answer someone
        if cand is not None and cand.target.key == new.key:
            cand.urgent = cand.urgent or named
            return
        self._cand = _Candidate(new, since, named, False)

    def answering(self, heard: Heard, now: float) -> None:
        """She starts working on her reply to this speaker."""
        new = self._make(heard, "answering", now, now + ANSWER_START_S)
        if new is None:
            return
        cur = self._target
        if cur is not None and cur.key == new.key:
            cur.why, cur.until, cur.started = "answering", new.until, False
            self._cand = None
        else:
            self._cand = _Candidate(new, now, True, True)

    # ── asked every frame ─────────────────────────────────────────────────

    def tick(self, now: float, speaking: bool = False, turning: bool = False) -> Focus | None:
        """Works out the current target and where they are. Call once per perception frame.
        speaking: she is making sound right now. turning: her own body is turning."""
        rise = speaking and not self._was_speaking
        self._was_speaking = speaking
        if speaking:
            self._spoke_ts = now
        locked = speaking or now - self._spoke_ts < SPEAK_TAIL_S
        cur, cand = self._target, self._cand
        if cur is not None and self._gone(cur):
            cur = self._target = None
        if cand is not None and (self._gone(cand.target) or (not cand.answer and now - cand.since > WAITING_S)):
            cand = self._cand = None
        if cand is not None:
            cool = now - self._switched >= cooldown_s()
            if cand.answer:
                go = (cool and not (locked and not rise)) or rise
            else:
                go = cool and not locked and (cand.urgent or cur is None or now - cand.since >= dwell_s())
            if go:
                cur = self._target = cand.target
                cur.since, self._switched, self._cand = now, now, None
                if cur.why == "addressed":
                    cur.until = max(cur.until, now + AFTER_REPLY_S)
        if cur is None:
            self._focus = self._smooth = None
            return None
        if cur.why == "answering":
            if speaking:
                cur.started = True
            elif cur.started:
                cur.why, cur.until = "with", now + AFTER_REPLY_S
            elif now >= cur.until:
                cur.why = "rest"
        elif cur.why != "rest" and not locked and now >= cur.until:
            cur.why = "rest"
        place = self._where(cur, now)
        if cur.why == "rest" and not place.known and not locked:
            self._target = self._focus = self._smooth = None
            return None
        named = cur.person is not None and bool(cur.person.name)
        self._focus = Focus(cur.key, cur.person.name if named else None, cur.why, place,
                            self._steady(cur.key, place.bearing, turning), cur.since)
        return self._focus

    def current(self) -> Focus | None:
        """The current target, as of the last tick (None: nobody)."""
        return self._focus

    def next_look(self, now: float, track_ids) -> int | None:
        """Which of these bodies (the others in view) gets the next short idle glance: whoever just
        said something first, otherwise whoever she has looked at least recently."""
        ids = list(track_ids)
        if not ids:
            return None
        keys = {tid: self._body_key(tid) for tid in ids}
        voice = self._voice_at
        if voice is not None and now - voice[1] <= VOICE_FIRST_S:
            for tid in ids:
                if keys[tid] == voice[0] and self._looked.get(voice[0], -1e9) < voice[1]:
                    return tid
        return min(ids, key=lambda tid: self._looked.get(keys[tid], -1e9))

    def looked(self, track_id: int | None, now: float) -> None:
        """Her eyes are on this body now (a glance). Never changes the target."""
        if track_id is None:
            return
        self._looked[self._body_key(track_id)] = now
        if len(self._looked) > 32:
            self._looked = dict(sorted(self._looked.items(), key=lambda kv: kv[1])[-16:])

    # ── internals ─────────────────────────────────────────────────────────

    def _make(self, heard: Heard, why: str, now: float, until: float) -> _Target | None:
        p = heard.person
        if p is not None and p.name:
            return _Target(p.key, p, None, None, why, now, until)
        if heard.place.track_id is not None:
            return _Target(f"#{heard.place.track_id}", p, heard.place.track_id, None, why, now, until)
        if heard.place.kind == "radar":
            return _Target("radar", p, None, self.circle.radar_run, why, now, until)
        return None                # nobody she can name or place: nothing to attend to

    def _gone(self, t: _Target) -> bool:
        p = t.person
        return p is not None and bool(p.name) and self.circle.get(p.name) is not p

    def _where(self, t: _Target, now: float) -> Place:
        p = t.person
        if p is not None and p.name:
            return self.circle.place(p, now)
        if t.track_id is not None:
            owner = self.circle.owner(t.track_id)
            return self.circle.place(owner, now) if owner is not None else self.circle.body(t.track_id, now)
        if t.radar_run is not None and t.radar_run == self.circle.radar_run:
            return self.circle.radar_place(now)
        return NOWHERE

    def _steady(self, key: str, raw: float | None, turning: bool) -> float | None:
        if raw is None:
            self._smooth = None
            return None
        last = self._smooth
        if last is not None and last[0] == key and not turning and abs(raw - last[1]) <= SMOOTH_MAX_DEG:
            raw = last[1] + SMOOTH * (raw - last[1])
        self._smooth = (key, raw)
        return raw

    def _body_key(self, track_id: int) -> str:
        owner = self.circle.owner(track_id)
        return owner.key if owner is not None else f"#{track_id}"

    def _key(self, heard: Heard) -> str | None:
        if heard.person is not None and heard.person.name:
            return heard.person.key
        return f"#{heard.place.track_id}" if heard.place.track_id is not None else None
