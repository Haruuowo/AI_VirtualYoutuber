"""
She stays with the person she is talking to.

In roam mode a chat line switches on her follow controller for 90 seconds (perception_loop in
vrchat_luna.py), and that controller used to move her legs on the first frame of whatever box her
eyes were locked on. Her eye tracker hands her a "new person" every few seconds even when one
player stands still in front of her (a far-away box takes the lock while their own box drops out,
or only part of them is detected), so in the middle of a conversation she walked off toward that
box, into the person, or backwards when they stepped in close.

StayClose watches the person her eyes are locked on (look(), once per perception tick) and answers
two questions for the body code in vrchat_luna.py:

- may_walk(): may the follow controller run? In a conversation (roam mode) her legs stay put. She
  only walks after someone once they have looked clearly too far away for a steady while:
  CONVO_STEADY_S when she watched that same person get smaller (they are walking away),
  CONVO_UNSEEN_S for a box she never saw near, and never while somebody is standing at talking
  distance in her view. She does not back away when they step in close. Told to follow ("follow
  me", "come here") the controller works as before, after a short beat (FOLLOW_STEADY_S) on a new
  lock, so a one-frame flicker never starts a walk. A walk she has already started is always
  finished (the controller's own stop rule ends it).
- may_turn(): may she turn her BODY to face the locked person (the idle rule: only when they are
  well off to the side)? Always for someone at talking distance, so she still turns to the person
  she is talking to. In a conversation, a far-away box gets her eyes and neck only, until it has
  passed the same steady look.

- may_search(): she lost sight of them; may she turn her body to look? Only toward the side they
  left on. Someone last seen straight ahead has not gone anywhere (her eyes just missed them for a
  few seconds), and turning away "to find them" is how she ended up facing somewhere else.

Walks someone asked for outright (hug, her will's approach_person) do not come through here.

VRCHAT_STAY_CLOSE=false -> off: every chat line arms the follow controller at once, as before.
Pure logic: all time comes in through `now`.
"""
from __future__ import annotations

from platforms.vrchat.flags import env_flag
from platforms.vrchat.motion import FOLLOW_STOP_HR

FAR_HR = FOLLOW_STOP_HR - 0.10   # the follow controller's own "clearly too far" (compute_approach's start_hr)
CONVO_STEADY_S = 2.0             # a lock she saw near, now far for this long: they really walked away
CONVO_UNSEEN_S = 5.0             # a lock she never saw near: most such locks are gone within 2-3 s
FOLLOW_STEADY_S = 0.6            # follow mode: a new lock / a far reading must last this long
GAP_S = 0.7                      # no look for this long (she lost them): count again
SEARCH_SIDE = 0.3                # last seen at least this far off-centre (screen offset): they left that way
CONVO_S = 90.0                   # someone spoke to her this recently: a conversation (as _should_follow has it)


def enabled() -> bool:
    return env_flag("VRCHAT_STAY_CLOSE")


def make() -> "StayClose | None":
    """Her StayClose, or None when it is switched off (the caller then follows as before)."""
    return StayClose() if enabled() else None


class StayClose:
    def __init__(self):
        self._lock: float | None = None       # lock_since of the lock being watched
        self._seen_near = False               # that lock has been at talking distance
        self._far_since: float | None = None  # it has looked too far, without a break, since then
        self._near_by = False                 # somebody (anybody) is at talking distance in her view
        self._last = 0.0                      # the last look

    def look(self, now: float, hr: float, lock_since: float, nearest_hr: float | None = None) -> None:
        """Call every perception tick her locked person is in view (not for a glance at someone else).

        hr: share of her view the locked person fills (bigger = closer).
        lock_since: when her eyes locked onto this person.
        nearest_hr: the same as `hr` for the closest body in view (None = only the locked one is known).
        """
        if lock_since != self._lock or now - self._last > GAP_S:
            self._lock, self._seen_near, self._far_since = lock_since, False, None
        self._last = now
        if hr < FAR_HR:
            if self._far_since is None:
                self._far_since = now
        else:
            self._seen_near, self._far_since = True, None
        self._near_by = hr >= FAR_HR or (nearest_hr is not None and nearest_hr >= FAR_HR)

    def _far_for(self, now: float) -> float | None:
        """How long the locked person has looked too far (None = they are at talking distance)."""
        return None if self._far_since is None else now - self._far_since

    def _steady_far(self, now: float) -> bool:
        """A far-away lock she may leave her spot (or turn her body) for, in a conversation."""
        far_for = self._far_for(now)
        if far_for is None or self._near_by:
            return False
        need = CONVO_STEADY_S if self._seen_near else CONVO_UNSEEN_S
        return far_for >= need and now - (self._lock or 0.0) >= need

    def may_walk(self, now: float, mode: str, approaching: bool = False) -> bool:
        """May the follow controller run this tick? False = legs stay put (the idle rule runs instead).
        mode: 'follow' (she was told to) or anything else (roam: a recent chat line armed it).
        approaching: the controller is already walking her up to them."""
        if approaching:
            return True
        if mode == "follow":
            far_for = self._far_for(now)
            return now - (self._lock or 0.0) >= FOLLOW_STEADY_S and (far_for is None or far_for >= FOLLOW_STEADY_S)
        return self._steady_far(now)

    def may_turn(self, now: float, talked_ago_s: float) -> bool:
        """May she turn her body to face the locked person? `talked_ago_s`: since someone last spoke to her."""
        if talked_ago_s >= CONVO_S or self._far_for(now) is None:
            return True
        return self._steady_far(now)

    def may_search(self, last_offset_x: float) -> bool:
        """She lost them: may she turn her body toward where they were last seen (`last_offset_x`, + = right)?"""
        return abs(last_offset_x) >= SEARCH_SIDE
