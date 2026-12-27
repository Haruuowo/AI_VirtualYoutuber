"""
The walk-up stare: a prank she plays on her own.

Now and then, with nobody talking to her, she picks someone she can see, walks right up to them, leans
in and stares at their face for a few seconds without a word, then steps back and carries on as if
nothing had happened. It is one of the goals her will can roll (initiative.py weighs it, skills.py runs
it); no LLM request and no speech.

She only does it when: nobody has talked to her for QUIET_S and no voice was heard just now, she is not
speaking, no game is on, she is not seated, her mode is roam (told to stay or to follow, she does that),
somebody is in view within reach, and the avatar she wears holds the "lean_stare" animation
(VRCHAT_AVATAR_ANIMS on). Without the animation the goal is not offered at all.

Never cornering or following anyone: the person walks away, she loses sight of them, or it takes longer
than APPROACH_S to get there, and she drops it. Somebody talks to her: it ends at once (run_skill
cancels it, as with her other skills) and she answers.

Her legs are not driven from here. She walks with approach_until, the walk-up a hug uses; personal_space.py
gets a nearer stopping distance for that one walk (NEAR_M / HEAD_M), leaves her there while she stares
(stay_put) and then takes over again with a step back (step_back), also when she was interrupted.

NEAR_M is about a metre because the animation does the rest: it brings her head some 0.4 m forward, so
their faces end up about half a metre apart. Any closer and her head would go into theirs.

Who she did it to last is a number of her eye tracker, kept in memory only and gone at a restart.

VRCHAT_STARE_PRANK=false       off: she never walks up to anyone for it (the in-place lean, lean_stare.py, stays)
VRCHAT_STARE_PRANK_GAP_S=240   at least this long between two pranks
VRCHAT_STARE_PRANK_HOLD_S=4    how long she stares once she has bent down (1 to 8). When the animation is
                               nearly over by then, its own straightening up is played instead of cut.

The rules are pure (time comes in through `now`, the dice through `rng`); the functions under "Wiring"
read her body (vrchat_luna.py) and print. Tests: tests/test_vrchat_stare_prank.py.
"""
from __future__ import annotations

import os
import random
import time
from dataclasses import dataclass

from platforms.vrchat import lean_stare
from platforms.vrchat.flags import env_flag

GOAL = "stare_prank"

QUIET_S = 30.0          # nobody has talked to her for this long
VOICE_S = 4.0           # ... and nobody's voice was heard this recently (they may be about to)
SEEN_S = 0.8            # in view: her eyes had them this recently
REACH_HR = 0.25         # ... filling at least this much of her view (a whole person about 5.5 m away)
TOO_CLOSE_M = 0.7       # a head already this near: leaning in would put her face into theirs
LEAN_APART_S = 30.0     # not right after an in-place lean

STOP_HR = 1.0           # approach_until: all the way by her eyes; personal_space.py is what stops her
NEAR_M = 0.9            # ... this far from them by her tape measure (0.7 at most for her other walks, a hug 0.45)
HEAD_M = 0.95           # ... or this far from their head by her head sensors (otherwise 1.1)
FRONT = 0.90            # ... or at this reading of the raw front sensor (that same distance, straight ahead)
CLOSE_M = 1.2           # her head sensors say she is there
CLOSE_HR = 0.85         # her eyes say so (a whole person about a metre away)
STOPPED_HR = 0.75       # ... or this much, once personal_space.py will not let her nearer (about 1.4 m)
BIG_HR = 0.5            # with several people: the sensors' head only counts as theirs when their box is this big

APPROACH_S = 8.0        # longer than this to get there: she gives up
LOST_S = 1.2            # out of sight this long on the way: she gives up
LOST_STARE_S = 2.5      # ... while she stares (up close the detector blinks), unless her sensors feel them
AWAY_SHARE, AWAY_FOR_S = 0.75, 0.8   # their box under this share of its biggest, for this long: they are leaving
LEFT_M = 1.8            # while she stares: their head further than this, they left

LEAN_IN_S = 1.6         # the bend down, not counted as staring
RISE_S = 1.6            # the animation has less than this left: let it end by itself (its straightening up)
HOLD_MAX_S = 8.0
LEAN_WAIT_S = 1.5       # the animation has not started this long after she got there: something is in the way
BACK_M = 0.7            # the step back, never further than she walked in
BACK_MAX_S = 2.5

APPROACH, STARE, BACK, DONE, ABORTED = "approach", "stare", "back", "done", "aborted"


def enabled() -> bool:
    return env_flag("VRCHAT_STARE_PRANK", True)


def _num(name: str, default: float) -> float:
    try:
        value = float((os.getenv(name) or "").strip() or default)
    except ValueError:
        return default
    return value if 0.0 <= value < float("inf") else default


def gap_s() -> float:
    return _num("VRCHAT_STARE_PRANK_GAP_S", 240.0)


def hold_s() -> float:
    return min(HOLD_MAX_S, max(1.0, _num("VRCHAT_STARE_PRANK_HOLD_S", 4.0)))


# ── may she? ──────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Seen:
    id: int                 # her tracker's number for them
    size: float             # share of her view's height they fill


@dataclass(frozen=True)
class Room:
    people: tuple[Seen, ...] = ()
    others: int = 0             # other players in this instance (0: what she sees is a poster or her own mirror image)
    to_her_ago_s: float = 1e9   # since someone last talked to her
    voice_ago_s: float = 1e9    # since any voice was heard
    leaned_ago_s: float = 1e9   # since her last in-place lean
    can_lean: bool = False      # her avatar holds the animation and can play it
    speaking: bool = False
    game: bool = False
    seated: bool = False
    head_m: float | None = None     # the nearest head by her sensors


def within_reach(people) -> tuple[Seen, ...]:
    return tuple(p for p in people if p.size >= REACH_HR)


def why_not(room: Room) -> str | None:
    """Why this is no moment for it, or None."""
    if not room.can_lean:
        return "her avatar has no lean_stare animation"
    if room.speaking or room.to_her_ago_s < QUIET_S or room.voice_ago_s < VOICE_S:
        return "someone is talking"
    if room.game:
        return "a game is on"
    if room.seated:
        return "she is seated"
    if room.others < 1 or not within_reach(room.people):
        return "nobody in view within reach"
    if room.head_m is not None and room.head_m < TOO_CLOSE_M:
        return "someone is in her face already"
    if room.leaned_ago_s < LEAN_APART_S:
        return "she leaned in just now"
    return None


class Pranks:
    """When the last one was and who it was on (in memory only)."""

    def __init__(self, rng=random):
        self._rng = rng
        self._last: float | None = None
        self._last_id: int | None = None

    def due(self, now: float) -> bool:
        return self._last is None or now - self._last >= gap_s()

    def choose(self, people) -> Seen | None:
        """Anyone within reach; with several of them, not the one from last time."""
        near = within_reach(people)
        fresh = [p for p in near if p.id != self._last_id] or list(near)
        return self._rng.choice(fresh) if fresh else None

    def start(self, now: float, who: Seen, alone: bool = False) -> "Run":
        """One that is given up on the way counts too: she does not try again and again."""
        self._last, self._last_id = now, who.id
        return Run(who, now, alone)


# ── one prank ─────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class View:
    """What her body knows this moment."""
    size: float = 0.0               # share of her view they fill
    seen_ago_s: float = 0.0         # since her eyes were last on THEM
    metres: float | None = None     # the nearest head in front of her, by her sensors
    close: bool = False             # she is right in front of them
    walking: bool = False
    spoken: bool = False            # somebody talks to her, or she has something to say
    blocked: str = ""               # anything else that ends it
    backed: bool = False            # the step back is done


class Run:
    """approach -> stare -> back -> done, or aborted (`why`). step() a few times a second."""

    def __init__(self, who: Seen, now: float, alone: bool = False):
        self.who, self.alone = who, alone       # alone: the only other player here
        self.phase, self.why = APPROACH, ""
        self.stared = False                     # she got there
        self._since = self._began = now
        self._big, self._small_since = who.size, None
        self._stare_until: float | None = None
        # kept by the wiring below
        self.odometer: float | None = None      # her tape measure when she set off
        self.eyes_ts = now                      # when her eyes were last on them
        self.size = who.size
        self.box = None                         # their box when last seen

    @property
    def over(self) -> bool:
        return self.phase in (DONE, ABORTED)

    def abort(self, why: str) -> str:
        if not self.over:
            self.phase, self.why = ABORTED, why
        return self.phase

    def leaning(self, now: float, lean_s: float) -> None:
        """The animation has started; it lasts lean_s."""
        stare = LEAN_IN_S + hold_s()
        if 0.0 <= lean_s - stare <= RISE_S:
            stare = lean_s
        self._stare_until = now + stare

    def _enter(self, phase: str, now: float) -> str:
        self.phase, self._since = phase, now
        return phase

    def _leaving(self, now: float, size: float) -> bool:
        self._big = max(self._big, size)
        if size >= AWAY_SHARE * self._big:
            self._small_since = None
            return False
        if self._small_since is None:
            self._small_since = now
        return now - self._small_since >= AWAY_FOR_S

    def step(self, now: float, v: View) -> str:
        if self.over:
            return self.phase
        if v.spoken:
            return self.abort("someone is talking to her, or she has something to say")
        if v.blocked:
            return self.abort(v.blocked)
        if self.phase == APPROACH:
            if v.seen_ago_s > LOST_S:
                return self.abort("lost sight of them")
            if self._leaving(now, v.size):
                return self.abort("they walked away")
            if v.close and not v.walking:
                if v.metres is not None and v.metres < TOO_CLOSE_M:
                    return self.abort("they came right up to her")
                self.stared = True
                return self._enter(STARE, now)
            if now - self._began >= APPROACH_S:
                return self.abort("it took too long to get there")
        elif self.phase == STARE:
            if v.metres is not None and v.metres > LEFT_M or v.metres is None and self._leaving(now, v.size):
                return self.abort("they walked away")
            if v.seen_ago_s > LOST_STARE_S and v.metres is None:
                return self.abort("lost sight of them")
            if self._stare_until is None:
                if now - self._since >= LEAN_WAIT_S:
                    return self.abort("the lean did not start")
            elif now >= self._stare_until:
                return self._enter(BACK, now)
        elif v.backed or now - self._since >= BACK_MAX_S:
            return self._enter(DONE, now)
        return self.phase


# ── Wiring (vrchat_luna.py, skills.py) ────────────────────────────────────────────────────────

VIEW_W, VIEW_H = 640.0, 360.0       # perception_loop looks at her window in this size
SAME_PLACE = 0.12       # a box within this share of her view's width of where theirs was: the same place


def of(luna) -> Pranks:
    pranks = getattr(luna, "stare_pranks", None)
    if pranks is None:
        pranks = luna.stare_pranks = Pranks()
    return pranks


def on(luna) -> bool:
    """She is in the middle of one: her idle gestures, follow controller and solo talk wait."""
    return getattr(luna, "_stare_run", None) is not None


def _people(luna, now: float) -> tuple[Seen, ...]:
    tracks = getattr(getattr(luna, "person_tracker", None), "tracks", ())
    return tuple(Seen(t.id, (t.box[3] - t.box[1]) / VIEW_H) for t in tracks
                 if now - t.last_seen <= SEEN_S and t.hits >= 2)        # not a one-frame flicker


def _others(luna) -> int:
    return len(luna.world.snapshot().get("players") or ())


def _head_ahead_m(luna) -> float | None:
    """The nearest head in front of her body, by her head sensors (None: nobody there, or no sensors)."""
    space = getattr(luna, "personal_space", None)
    ahead = space.ahead() if space is not None else None
    return None if ahead is None else ahead.distance


def room_of(luna, now: float) -> Room:
    return Room(
        people=_people(luna, now), others=_others(luna),
        to_her_ago_s=now - getattr(luna, "last_user_activity", 0.0),
        voice_ago_s=now - max(getattr(luna, "last_vrc_talk_ts", 0.0), getattr(luna, "_others_spoke_ts", 0.0)),
        leaned_ago_s=lean_stare.since_s(),
        can_lean=lean_stare.available(getattr(luna.osc, "anims", None)),
        speaking=bool(getattr(luna, "speaking", False)),
        game=bool(getattr(getattr(luna, "games", None), "active", False)),
        seated=bool(getattr(luna, "is_seated", False)),
        head_m=_head_ahead_m(luna))


def may_offer(luna, now: float) -> bool:
    """May her will roll this goal now?"""
    if not enabled() or on(luna) or not lean_stare.available(getattr(getattr(luna, "osc", None), "anims", None)):
        return False
    return of(luna).due(now) and why_not(room_of(luna, now)) is None


def _attend(luna, track_id: int, now: float) -> None:
    gaze = getattr(luna, "group_gaze", None)
    if gaze is not None:
        gaze.attend(track_id, "addressed", now)
    luna.person_tracker.locked_id = track_id
    of(luna)._last_id = track_id


def _renumbered(luna, run: Run, now: float):
    """With several people about, her tracker may give their box another number while she walks: the one
    box in the same place and of the same size is still them. None: no such box, or not only one."""
    x1, y1, x2, y2 = run.box
    same = [t for t in luna.person_tracker.tracks if t.seen_now and t.id != run.who.id
            and abs(t.cx - (x1 + x2) / 2.0) <= SAME_PLACE * VIEW_W
            and 0.8 <= (t.box[3] - t.box[1]) / max(1.0, y2 - y1) <= 1.25]
    if len(same) != 1 or now - run.eyes_ts > LOST_S:
        return None
    run.who = Seen(same[0].id, run.size)
    _attend(luna, same[0].id, now)
    return same[0]


def begin(luna) -> Run | None:
    """Picks someone and puts her eyes on them. None: nobody there any more."""
    now = time.time()
    who = of(luna).choose(_people(luna, now)) if enabled() else None
    if who is None:
        return None
    run = luna._stare_run = of(luna).start(now, who, alone=_others(luna) == 1)
    space = getattr(luna, "personal_space", None)
    run.odometer = space.odometer if space is not None else None
    lean_stare.note()
    _attend(luna, who.id, now)
    print(f"[will] stare prank: walking up to person #{who.id}")
    return run


def look(luna, run: Run, walking: bool) -> View:
    """This moment as a View, and her eyes kept on them (no glances at others, none into the room)."""
    now = time.time()
    tracker, gaze = luna.person_tracker, getattr(luna, "group_gaze", None)
    eyes_on = tracker.locked_id
    if run.alone and eyes_on is not None and eyes_on != run.who.id:
        run.who = Seen(eyes_on, run.who.size)       # the only other player here: a new number is still them
    track = tracker.get(run.who.id)
    if (track is None or not track.seen_now) and run.box is not None:
        track = _renumbered(luna, run, now) or track
        eyes_on = tracker.locked_id
    if track is not None and eyes_on == run.who.id:
        run.eyes_ts = max(run.eyes_ts, track.last_seen)
        if track.seen_now:
            run.box = track.box
    if gaze is not None and gaze.home_id == run.who.id:
        gaze.hold_until = max(gaze.hold_until, now + 1.0)
    still = getattr(luna.osc.vr_tracker, "keep_still", None)
    if still is not None:
        still(1.0)
    space, box = getattr(luna, "personal_space", None), getattr(luna, "_look", None)
    if space is not None and run.phase == STARE:
        space.stay_put(now + 0.5)
    if track is not None:       # their own box: her body code still holds the last person's for a frame
        run.size = (track.box[3] - track.box[1]) / VIEW_H
    size = run.size
    metres = _head_ahead_m(luna)
    if metres is not None and (run.alone or size >= BIG_HR or (box is not None and box.cut)):
        close = metres <= CLOSE_M
    else:
        close = size >= CLOSE_HR or (metres is None and space is not None and (
            space.with_them(now) or (space.distance(now) or 9.0) <= NEAR_M + 0.1
            or size >= STOPPED_HR and space.resting(now)))
    close = close and eyes_on == run.who.id
    blocked = ("she sits down" if getattr(luna, "is_seated", False) else
               "she bumped into something" if now < getattr(luna, "_stuck_until", 0.0) else
               "a game is on" if getattr(getattr(luna, "games", None), "active", False) else "")
    return View(size=size, seen_ago_s=now - run.eyes_ts, metres=metres, close=close,
                walking=walking or abs(luna.osc.drive_state[0]) > 0.02, spoken=luna._skill_should_stop(),
                blocked=blocked, backed=space is None or not space.stepping_back())


def may_walk(luna, run: Run) -> bool:
    """May she (again) set off toward them? After a stop of personal_space.py she stands and looks, unless
    her head sensors measure that there is room left (her tape measure stops her early rather than late)."""
    space, now = getattr(luna, "personal_space", None), time.time()
    if space is None or not space.resting(now):
        return True
    metres = _head_ahead_m(luna)
    if metres is None or metres <= CLOSE_M or not run.alone:
        return False
    space.measure_again(now)
    return True


def step_back(luna, run: Run) -> None:
    """Hands her distance back to personal_space.py, which first takes the step back she owes them."""
    space = getattr(luna, "personal_space", None)
    if space is None:
        return
    walked_in = space.odometer - run.odometer if run.odometer is not None else 0.0
    space.step_back(time.time(), min(BACK_M, walked_in) if run.stared else 0.0)


def finish(luna, run: Run) -> None:
    """Over, one way or another."""
    luna._stare_run = None
    lean_stare.note()
    print("[will] stare prank: done, back to normal" if run.phase == DONE else f"[will] stare prank: given up, {run.why}")
