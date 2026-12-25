"""
Eye contact that survives a flaky detector and her own head turns.

Her eyes are YOLO boxes linked into numbered tracks (person_tracker.py), and everything that aims her
head and body used to hang on that number. Two things went wrong with it:

1. The number does not last. With ONE person in the room her logs show a new "person #N" about ten
   times a minute. Each time, the box in front of her was ignored for 2 s (the old number might come
   back), the name tied to the old number was forgotten, and the "I lost them" rules turned her body
   to search for someone who had never moved.
2. A person's place on screen was turned into an angle with a 68 degree wide view, but her headset's
   view is 90 degrees wide (driver_luna.cpp, GetProjectionRaw), and a smoothed screen position was
   mixed with an unsmoothed head angle. So every time she turned her head on purpose (the thinking
   glance after you speak to her, an idle glance) the person seemed to have stepped to the side, and
   while following she turned her whole body after her own glance.

EyeContact keeps the PERSON, not the number:

  - reacquire(): her person's box under a new number is still her person, at once
  - note() / holding(): she remembers them through a blink and keeps facing where they stood,
    unless they were last seen walking out of her view
  - sight() / bearing_units() / units(): where they are relative to her body, in real degrees,
    measured from one frame (screen position and head angle taken together)
  - ViewScale: checks how wide her view really is from her own head turns and corrects itself

Pure logic: time comes in through `now`; nothing here touches VRChat.

Next to other people (VRCHAT_EYE_STRICT, default on): a box that appears beside where her person
stood is the neighbour, not her person. Before, any new box within a quarter of her view took over
her person's number, so with two people 110-150 px apart the name tied to that number sat on the
wrong body about a third of the time. Now, with more than one other player in the room, only a box
on the spot where her person stood is them, and never one that is nearer to where somebody else
stood; the tracker keeps everybody's place the same way (person_tracker.py, `strict`).

Off: VRCHAT_EYE_CONTACT=false (the old behaviour, exactly). VRCHAT_EYE_STRICT=false: the old, wide
"near enough is them" rule in a group. VRCHAT_VIEW_FOV=<degrees wide> fixes her view width instead of
measuring it. VR mode only for the angles; the memory also works in Desktop mode.
"""
from __future__ import annotations

import math
import os
from collections import deque

from platforms.vrchat.flags import env_flag
from platforms.vrchat.person_tracker import PersonTracker, Track

REMEMBER_S = 6.0          # how long she remembers a person the detector no longer sees
HOLD_S = REMEMBER_S       # ...and keeps facing where they stood
HOLD_MAX_OFFSET = 0.7     # last seen further out than this (0 = centre, 1 = edge): they walked out
HOLD_MAX_SPEED = 0.25     # last seen moving sideways faster than this (view widths / s): they walked out
REACQUIRE_DIST = 0.25     # a new box this close to where her person stood is them (share of view width)
REACQUIRE_TURN_DIST = 0.6     # ...while her own body is turning
SPOT_MIN = 0.05           # strict, in a group: a new box is them only on their own spot: within this of where
SPOT_WIDTHS = 0.55        # ...they stood (share of view width), or this many of their own box widths
UNITS_DEG = 34.0          # the rest of the body code measures bearings in units of 34 degrees
DEFAULT_FOV_DEG = 90.0    # driver_luna's headset; VRChat's desktop default (60 high) is 92 wide
SMOOTH = 0.45             # share of a new sighting in the smoothed bearing (the same as her gaze)


def enabled() -> bool:
    return env_flag("VRCHAT_EYE_CONTACT")


def strict() -> bool:
    """A neighbour cannot take her person's number (see the top of this file)."""
    return env_flag("VRCHAT_EYE_STRICT")


class ViewScale:
    """How wide her view is. Starts from the driver's 90 degrees and checks it against her own head
    turns: when she glances aside on purpose and her person stays put, they slide across her view
    by an amount that only depends on the view's width."""
    MIN_TURN_DEG, MAX_GAZE_DRIFT_DEG, MAX_AGE_S, STILL_DEG_S = 6.0, 2.0, 4.0, 12.0
    MIN_SAMPLES, LO_DEG, HI_DEG = 5, 60.0, 110.0

    def __init__(self, fov_deg: float | None = None):
        env = (os.getenv("VRCHAT_VIEW_FOV") or "").strip()
        self.fixed = fov_deg is not None
        if fov_deg is None and env:
            try:
                fov_deg, self.fixed = float(env), True
            except ValueError:
                pass
        fov_deg = max(self.LO_DEG, min(self.HI_DEG, fov_deg or DEFAULT_FOV_DEG))
        self.half_tan = math.tan(math.radians(fov_deg / 2.0))
        self.samples: deque[float] = deque(maxlen=30)
        self._prev: tuple[float, float] | None = None                      # (now, head yaw)
        self._ref: tuple[float, float, float, float, int] | None = None    # now, ox, head yaw, gaze yaw, id

    @property
    def fov_deg(self) -> float:
        return 2.0 * math.degrees(math.atan(self.half_tan))

    def angle(self, offset_x: float) -> float:
        """Degrees right of where her head points, for a screen offset (-1 left edge .. +1 right edge)."""
        return math.degrees(math.atan(offset_x * self.half_tan))

    def offset(self, angle_deg: float) -> float:
        """The screen offset of something `angle_deg` right of where her head points."""
        return math.tan(math.radians(max(-80.0, min(80.0, angle_deg)))) / self.half_tan

    def forget(self) -> None:
        """Her body moved or her person changed: the next sighting starts a new comparison."""
        self._ref = self._prev = None

    def learn(self, now: float, offset_x: float, head_yaw: float, gaze_yaw: float, track_id: int) -> bool:
        """One sighting of her person (head yaw + = left; gaze yaw = where her neck is aiming).
        Returns True when it produced a new measurement."""
        if self.fixed:
            return False
        prev, self._prev = self._prev, (now, head_yaw)
        if prev is None or now - prev[0] > 0.6 or abs(head_yaw - prev[1]) > self.STILL_DEG_S * (now - prev[0]):
            return False                            # her head is mid-turn: the frame is smeared in time
        ref = self._ref
        if ref is None or ref[4] != track_id or now - ref[0] > self.MAX_AGE_S:
            self._ref = (now, offset_x, head_yaw, gaze_yaw, track_id)
            return False
        turn = head_yaw - ref[2]
        if abs(turn) < self.MIN_TURN_DEG:
            return False
        self._ref = (now, offset_x, head_yaw, gaze_yaw, track_id)
        if abs(gaze_yaw - ref[3]) > self.MAX_GAZE_DRIFT_DEG:
            return False                            # she was following them, not glancing: they moved
        half_tan = self._solve(ref[1], offset_x, turn)
        if half_tan is None:
            return False
        self.samples.append(half_tan)
        if len(self.samples) >= self.MIN_SAMPLES:
            mid = sorted(self.samples)[len(self.samples) // 2]
            lo, hi = (math.tan(math.radians(d / 2.0)) for d in (self.LO_DEG, self.HI_DEG))
            self.half_tan += 0.3 * (max(lo, min(hi, mid)) - self.half_tan)
        return True

    @staticmethod
    def _solve(ox_a: float, ox_b: float, turn_deg: float) -> float | None:
        """The half-width (as a tangent) for which a head turn of `turn_deg` to the left moves a
        still person from ox_a to ox_b. None when no sane view width explains it (they moved)."""
        want = math.radians(turn_deg)
        if (ox_b - ox_a) * want <= 0.0:
            return None

        def turn(half_tan: float) -> float:
            return math.atan(half_tan * ox_b) - math.atan(half_tan * ox_a)

        lo, hi = 0.3, 2.5
        if not (min(turn(lo), turn(hi)) <= want <= max(turn(lo), turn(hi))):
            return None
        rising = turn(hi) > turn(lo)
        for _ in range(30):
            mid = (lo + hi) / 2.0
            if (turn(mid) < want) == rising:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2.0


class EyeContact:
    def __init__(self, tracker: PersonTracker, group_gaze=None, view: ViewScale | None = None):
        self.tracker, self.group_gaze = tracker, group_gaze
        self.strict = tracker.strict = strict()
        self.view = view or ViewScale()
        self.person_id: int | None = None     # the track that is her person right now
        self.last_seen = 0.0
        self.last_offset = 0.0                # where they were in her view when last seen (-1..1)
        self.last_speed = 0.0                 # ...and how fast they were crossing it (view widths / s)
        self.bearing_deg: float | None = None     # smoothed, degrees right of her body's forward
        self.handovers = 0                    # times a new number was recognised as her person
        self.blinks = 0                       # times the detector dropped her person while she remembered them
        self._handed = self._was_seen = False
        self._said_fov = self.view.fov_deg
        self._said = (0.0, 0, 0)              # last report: when, handovers, blinks

    # ── who: her person survives the detector's numbering ─────────────────

    def _current(self) -> int | None:
        gg = self.group_gaze
        return gg.home_id if gg is not None else self.tracker.locked_id

    def reacquire(self, now: float, frame_w: float, *, one_on_one: bool = False, turning: bool = False) -> bool:
        """Call right after tracker.update(). If her person was not matched this frame but a box that
        can only be them just appeared, that box takes over their number. Returns True if it did."""
        self._handed = False
        tr = self.tracker
        old = tr.get(self.person_id)
        if old is None or old.seen_now or now - old.last_seen > REMEMBER_S:
            return False
        visible = [t for t in tr.tracks if t.seen_now]
        new = [t for t in visible if t.first_seen > old.last_seen]       # boxes that appeared since
        if not new:
            return False
        frame_w = max(1.0, frame_w)
        near = min(new, key=lambda t: abs(t.cx - old.cx))
        lasting = [t for t in new if t.hits >= 2]                        # not a one-frame flicker
        if self.strict and not one_on_one:
            # Among other people: only a box on her person's own spot, and not one that is nearer
            # to where somebody else was standing (that box is the somebody else).
            others = [t for t in tr.tracks if t is not old and not t.seen_now and not t.stale]
            reach = max(SPOT_MIN * frame_w, SPOT_WIDTHS * (old.box[2] - old.box[0]))
            if turning and not others and len(new) == 1 and len(visible) == 1:
                reach = REACQUIRE_TURN_DIST * frame_w        # she is turning and there is nobody to confuse them with
            gap = abs(near.cx - old.cx)
            if old.stale or gap > reach or any(abs(near.cx - t.cx) < gap for t in others):
                return False
            pick = near
        elif abs(near.cx - old.cx) <= (REACQUIRE_TURN_DIST if turning else REACQUIRE_DIST) * frame_w:
            pick = near                       # right where they stood
        elif one_on_one and lasting and len(new) == len(visible):
            pick = max(lasting, key=_size)    # the only other player in the room: any body is them
        else:
            return False
        tr.adopt(old.id, pick)
        self.handovers += 1
        self._handed = True
        return True

    def note(self, now: float, frame_w: float) -> None:
        """Call after the target was chosen: remember who her person is and where they were."""
        tr = self.tracker
        cur = self._current()
        chosen = tr.get(cur)
        half = max(1.0, frame_w) / 2.0
        if chosen is not None and cur != self.person_id:
            self.person_id = cur              # she chose someone (else): they are her person now
            self.last_seen, self.last_offset, self.last_speed = chosen.last_seen, (chosen.cx - half) / half, 0.0
            self.bearing_deg = None
            self.view.forget()
        person = tr.get(self.person_id)
        seen = person is not None and person.seen_now
        if self._was_seen and not seen and person is not None:
            self.blinks += 1
        self._was_seen = seen
        if seen:
            self.last_seen = now
            self.last_offset = (person.cx - half) / half
            self.last_speed = person.vx / (2.0 * half)
        elif person is None or now - self.last_seen > REMEMBER_S:
            self.person_id = None
        tr.keep_id, tr.keep_s = self.person_id, REMEMBER_S

    def holding(self, now: float) -> bool:
        """Her person is out of sight but was just there, well inside her view and not walking off:
        her detector blinked. She keeps facing where they stood instead of searching or relaxing."""
        return (self.person_id is not None and 0.0 <= now - self.last_seen < HOLD_S
                and abs(self.last_offset) <= HOLD_MAX_OFFSET and abs(self.last_speed) <= HOLD_MAX_SPEED)

    def with_speaker(self, now: float, bound_id: int | None, one_on_one: bool) -> bool:
        """Someone spoke and no body could be matched to them this instant: is it the person she is
        already facing (so she must not turn her body away to look for them)?
        one_on_one: the speaker is the only other player in the room (the caller checks the name)."""
        return self.holding(now) and (one_on_one or (bound_id is not None and bound_id == self.person_id))

    # ── where: their direction from her body, in real degrees ─────────────

    def units(self, offset_x: float) -> float:
        """A screen offset in the units the neck code expects (1.0 = 34 real degrees)."""
        return self.view.angle(offset_x) / UNITS_DEG

    def shift(self, head_turn_deg: float) -> float:
        """How far (in screen offsets) a still person slides right when her head turns left this much."""
        return self.view.offset(head_turn_deg)

    def sight(self, now: float, offset_x: float, head_yaw: float, head_extra_yaw: float = 0.0, *,
              fresh: bool = False, steady: bool = True) -> float:
        """One frame in which her person was seen at `offset_x` while her head pointed `head_yaw`
        degrees left of her body. Both come from the same instant, so her own head turns cancel out
        (the old code smoothed one and not the other). fresh: start over, don't blend with the past.
        steady: her body is not turning or walking (only then is the view width checked).
        Returns the smoothed bearing, degrees right of her body's forward."""
        bearing = self.view.angle(offset_x) - head_yaw
        if fresh or self.bearing_deg is None:
            self.bearing_deg = bearing
        else:
            self.bearing_deg += SMOOTH * (bearing - self.bearing_deg)
        person = self.tracker.get(self.person_id)
        glancing = self.group_gaze is not None and self.group_gaze.glancing
        if not steady or fresh or self._handed or glancing or person is None or not person.seen_now:
            self.view.forget()                # not a clean look at her own person: nothing to learn
        else:
            self.view.learn(now, offset_x, head_yaw, head_yaw - head_extra_yaw, self.person_id)
        return self.bearing_deg

    def bearing_units(self) -> float | None:
        """Her person's bearing from her body in the body code's units (+ = right), or None."""
        return None if self.bearing_deg is None else self.bearing_deg / UNITS_DEG

    def news(self, now: float) -> list[str]:
        """Lines for her log: once a minute what the memory did, and when the measured view width
        has moved away from the last one reported."""
        lines = []
        since, handovers, blinks = self._said
        if now - since >= 60.0:
            if since and self.blinks > blinks:
                lines.append(f"her detector dropped her person {self.blinks - blinks} times in the last minute "
                             f"({self.handovers - handovers} came back under a new number): she remembered them")
            self._said = (now, self.handovers, self.blinks)
        fov = self.view.fov_deg
        if abs(fov - self._said_fov) >= 5.0:
            self._said_fov = fov
            lines.append(f"her view measures {fov:.0f} degrees wide (from {len(self.view.samples)} of her own head turns)")
        return lines


def _size(t: Track) -> float:
    return max(1.0, (t.box[2] - t.box[0]) * (t.box[3] - t.box[1]))
