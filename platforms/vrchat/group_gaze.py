"""
Who Luna looks at when several people are around.

PersonTracker keeps her eyes locked on one person, which is enough one-on-one. In a group her eyes
used to jump to whoever made a sound, or lock onto the wrong body. GroupGaze sits on top of the
tracker (it only decides `tracker.locked_id`; the tracker still does the tracking) and adds:

- Far-away / tiny boxes are scenery, not people to look at.
- Priority with a minimum hold: the person she is answering beats the person who addressed her, who
  beats someone merely heard, and every choice is kept for a while so her eyes don't ping-pong.
- A name is tied to a body only when a box really is next to that nametag / chat bubble.
- While listening she glances at the others now and then and comes back to her person; during her
  own sentence she looks at her partner at the start and at the end.
- `someone_in_front()`: is somebody standing right in front of her.
- With two or more others around, group_talk.py owns the choice of her person (`attend()`), stops a
  nearer body from taking over while her person's box is out (`keep_home_until`) and says whose
  turn the next glance is (`glance_chooser`). None of the three does anything unless it is used.

VRCHAT_GROUP_GAZE=false -> off: the caller uses the PersonTracker directly (the old behaviour).
Pure logic: all time comes in through `now`, all randomness through `rng`.
"""
from __future__ import annotations

import random

from platforms.vrchat.person_tracker import PersonTracker, Track
from platforms.vrchat.flags import env_flag

ROLES = {"heard": 1, "addressed": 2, "answering": 3}
HOLD_S = {"heard": 1.5, "addressed": 4.0, "answering": 20.0}  # answering: safety cap, see reply_done()
MIN_HOLD_S = 1.5                          # after any switch, and after reply_done()
PENDING_MAX_AGE_S = 3.0                   # a request that had to wait is dropped when older than this
BIND_MAX_DIST = 0.25                      # name <-> box: max distance, fraction of the frame width
MIN_HEIGHT, MIN_AREA_RATIO = 0.18, 0.25   # shorter (of frame) / smaller (of the biggest box) = too far
GLANCE_EVERY_S, GLANCE_DWELL_S = (4.0, 7.0), (1.2, 2.0)
SENTENCE_EDGE_S, MID_GLANCE_S, LONG_SENTENCE_S = 0.8, 1.2, 3.0
FRONT_HEIGHT, FRONT_OFFSET, FRONT_FOR_S = 0.45, 0.35, 1.0


def group_gaze_enabled() -> bool:
    return env_flag("VRCHAT_GROUP_GAZE")


def _area(t: Track) -> float:
    return max(1.0, (t.box[2] - t.box[0]) * (t.box[3] - t.box[1]))


def _appeal(t: Track, frame_w: float) -> float:
    """Same score as PersonTracker's own re-pick: closest (biggest) and most central."""
    return _area(t) * (1.0 - 0.5 * min(1.0, abs(t.cx - frame_w / 2.0) / (frame_w / 2.0)))


class GroupGaze:
    def __init__(self, tracker: PersonTracker, rng=random.random):
        self.tracker, self.rng = tracker, rng
        self.home_id: int | None = None       # the person she is attending to
        self.role = 0                         # ROLES rank of home (0 = simply whoever was picked)
        self.hold_until = 0.0                 # an equal / lower request can't displace home before this
        self.answering = False                # the hold is open-ended until reply_done()
        self.pending: tuple[int, str, float] | None = None  # (track id, role, asked at) waiting its turn
        self.bindings: dict[str, int] = {}    # name (lower case) -> track id
        self._heard: int | None = None        # last "heard" person: first choice for the next glance
        self._glance_id: int | None = None
        self._glance_until, self._glance_mid = 0.0, False
        self._last_glance: int | None = None
        self._next_glance: float | None = None
        self._s_start = self._s_end = 0.0     # her current sentence
        self._mid_at: float | None = None     # when its one mid-sentence glance may start
        self._front: dict[int, float] = {}    # track id -> in front of her since
        self._front_t = 0.0
        self._looking: int | None = None      # what target() last put in tracker.locked_id
        self._hard = False                    # next target() must report lock_changed
        self._frame_h = 360.0
        self.keep_home_until = 0.0            # until then her person is not replaced when their box is lost
        self.glance_chooser = None            # callable(list of track ids) -> the id to glance at, or None

    @property
    def glancing(self) -> bool:
        """True while her eyes are on a glance away from her person (listening or mid-sentence)."""
        return self._glance_id is not None

    @property
    def glance_id(self) -> int | None:
        """The body her eyes are glancing at right now (None: they are on her person)."""
        return self._glance_id

    def attend(self, track_id: int, role: str | None, now: float) -> None:
        """Her person is this body, by someone who knows who it is (group_talk.py): no name lookup,
        no waiting for the current hold. role as in look_at(), or None for 'simply her person'."""
        if track_id != self.home_id or ROLES.get(role, 0) != self.role:
            self._home(track_id, role, now)
        self.pending = None

    def eligible(self, frame_h: float | None = None) -> list[Track]:
        """Visible people worth looking at. A lone box always counts, however small."""
        vis = [t for t in self.tracker.tracks if t.seen_now]
        if len(vis) < 2:
            return vis
        min_h, min_a = MIN_HEIGHT * (frame_h or self._frame_h), MIN_AREA_RATIO * max(_area(t) for t in vis)
        return [t for t in vis if t.box[3] - t.box[1] >= min_h and _area(t) >= min_a]

    # ── requests from the brain / ears ─────────────────────────────────────

    def look_at(self, who: str | None, offset_x: float | None, frame_w: float, now: float,
                role: str = "addressed") -> int | None:
        """Ask her to attend to `who`. `offset_x` (-1..1) is where their nametag / chat bubble is.
        Returns the track id the request resolved to (now home, or waiting for the current hold to
        end; compare with `home_id`), or None when that person can't be placed on a body."""
        role = role if role in ROLES else "addressed"
        key = who.strip().lower() if who else None
        if offset_x is not None:
            x = (offset_x + 1.0) * frame_w / 2.0
            near = min(self.eligible(), key=lambda t: abs(t.cx - x), default=None)
            if near is None or abs(near.cx - x) > BIND_MAX_DIST * frame_w:
                return None                   # nobody really there: no lock beats the wrong person
            tid = near.id
            if key:
                self.bindings[key] = tid
        else:
            tid = self.bindings.get(key) if key else None
            if tid is not None and self.tracker.get(tid) is None:
                del self.bindings[key]
                tid = None
            if tid is None:
                if role != "answering" or self.tracker.get(self.home_id) is None:
                    return None
                tid = self.home_id            # answering someone she can't place: stay on her person
        if role == "heard":
            self._heard = tid
        rank, same = ROLES[role], tid == self.home_id
        if rank > self.role or now >= self.hold_until or (same and rank == self.role):
            self._home(tid, role, now)
        elif not same:
            self.pending = (tid, role, now)
        return tid

    def sentence(self, now: float, dur_s: float) -> None:
        """She starts speaking a sentence `dur_s` long: eyes on her partner for the first and last
        0.8 s, with one short glance at someone else in between when the sentence is long enough."""
        dur = max(0.0, float(dur_s or 0.0))
        self._s_start, self._s_end, self._glance_id = now, now + dur, None
        room = dur - 2 * SENTENCE_EDGE_S - MID_GLANCE_S
        self._mid_at = now + SENTENCE_EDGE_S + self.rng() * room if dur >= LONG_SENTENCE_S else None
        if self.answering:                    # a long reply must not outlive the safety cap
            self.hold_until = max(self.hold_until, self._s_end + MIN_HOLD_S)

    def reply_done(self, now: float) -> None:
        """Her reply is over: the 'answering' hold ends after a short tail."""
        if self.answering:
            self.answering, self.hold_until = False, now + MIN_HOLD_S

    def someone_in_front(self, now: float) -> bool:
        """Somebody has been close and central for a second (kept up to date by target())."""
        fresh = now - self._front_t <= FRONT_FOR_S
        return fresh and any(now - since >= FRONT_FOR_S for since in self._front.values())

    # ── every frame ────────────────────────────────────────────────────────

    def target(self, now: float, frame_w: float, frame_h: float = 360.0, *, speaking: bool = False,
               allow_glance: bool = True) -> Track | None:
        """Call after tracker.update(). Picks who she looks at, puts it in tracker.locked_id and
        returns tracker.target(). tracker.lock_changed is True for a deliberate switch, False for glances."""
        tr = self.tracker
        frame_w = max(1.0, frame_w or 0.0)
        self._frame_h = frame_h = frame_h if frame_h and frame_h > 0 else self._frame_h
        alive = {t.id for t in tr.tracks}
        self.bindings = {k: v for k, v in self.bindings.items() if v in alive}
        elig = self.eligible(frame_h)
        close = [t.id for t in elig if t.box[3] - t.box[1] >= FRONT_HEIGHT * frame_h
                 and abs(t.cx - frame_w / 2.0) / (frame_w / 2.0) <= FRONT_OFFSET]
        self._front, self._front_t = {i: self._front.get(i, now) for i in close}, now

        if self.pending is not None and now >= self.hold_until:    # the request that had to wait
            (tid, role, asked), self.pending = self.pending, None
            if now - asked < PENDING_MAX_AGE_S and any(t.id == tid for t in elig):
                self._home(tid, role, now)
        home = tr.get(self.home_id)
        if now < self.keep_home_until and (home is None or not home.seen_now):
            # She knows where her person is and it is not one of these boxes: nobody takes their place
            self._glance_id = self._next_glance = self._looking = None
            tr.lock_changed = False
            return None
        if home is None or now - home.last_seen >= tr.lose_after_s:  # nobody yet, or her person left
            self.role, self.answering, self.hold_until, home = 0, False, 0.0, None
            if elig:
                home = max(elig, key=lambda t: _appeal(t, frame_w))
                self._home(home.id, None, now)
        self._update_glance(home, elig, now, speaking, allow_glance)

        glance = self._glance_id              # read once: sentence() may clear it from the audio thread
        tr.locked_id = self.home_id if glance is None else glance
        out = tr.target(now, frame_w)
        if glance is None:
            self.home_id = tr.locked_id       # the tracker gave up / re-picked (nobody eligible)
        self._looking = tr.locked_id
        if self._hard and out is not None:
            tr.lock_changed, self._hard = True, False
        return out

    # ── internals ──────────────────────────────────────────────────────────

    def _home(self, tid: int, role: str | None, now: float) -> None:
        if tid != self.home_id and tid != self._looking:
            self._hard = True                 # a different person: the caller should snap, not glide
        self.home_id, self.role, self.answering = tid, ROLES.get(role, 0), role == "answering"
        self.hold_until = now + HOLD_S.get(role, MIN_HOLD_S)
        self._glance_id = self._next_glance = None

    def _update_glance(self, home: Track | None, elig: list[Track], now: float, speaking: bool,
                       allow_glance: bool) -> None:
        others = [t for t in elig if t.id != self.home_id]
        in_sentence = self._s_start <= now < self._s_end
        can = allow_glance and home is not None and home.seen_now and len(elig) >= 2
        listening = can and not (speaking or in_sentence) and now >= self.hold_until
        if self._glance_id is not None:
            still = now < self._glance_until and any(t.id == self._glance_id for t in others)
            if not (can and still and (in_sentence if self._glance_mid else listening)):
                self._glance_id = self._next_glance = None      # back to her person
        if self._glance_id is not None:
            return
        if can and in_sentence and self._mid_at is not None and now >= self._mid_at:
            if now < self._mid_at + MID_GLANCE_S:
                self._start_glance(others, self._mid_at + MID_GLANCE_S, True)
            self._mid_at = None
        elif not listening:
            self._next_glance = None
        elif self._next_glance is None:
            self._next_glance = now + GLANCE_EVERY_S[0] + (GLANCE_EVERY_S[1] - GLANCE_EVERY_S[0]) * self.rng()
        elif now >= self._next_glance:
            dwell = GLANCE_DWELL_S[0] + (GLANCE_DWELL_S[1] - GLANCE_DWELL_S[0]) * self.rng()
            self._start_glance(others, now + dwell, False)

    def _start_glance(self, others: list[Track], until: float, mid: bool) -> None:
        pick = next((t for t in others if t.id == self._heard), None)  # whoever just made a sound
        if pick is None and self.glance_chooser is not None:          # group_talk.py: whose turn it is
            want = self.glance_chooser([t.id for t in others])
            pick = next((t for t in others if t.id == want), None)
        if pick is None:                                              # else take turns, nearest first
            pick = max([t for t in others if t.id != self._last_glance] or others, key=_area)
        self._heard = None
        self._glance_id = self._last_glance = pick.id
        self._glance_until, self._glance_mid = until, mid
