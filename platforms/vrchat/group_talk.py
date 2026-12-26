"""
Talking with two or three people: who she turns to, wired into her eyes and her turning.

One-on-one, whoever she sees is the person she is talking to. With two or three people around her
that stopped being true: in the sessions of 26 Dec she never once turned her eyes to a guest who
spoke (0 of 10 lines), kept her back or side to the nearest head for most of the lines she heard,
and her detector's numbers changed hands between people standing next to each other.

This module is the glue, and only the glue:

  people.py      who is in the room, whose body and voice is whose (names from VRChat's log, bodies
                 from her camera, the nearest head from her head sensors, tied on evidence only)
  attention.py   the ONE current target: whoever spoke to her last; locked while she speaks; a
                 switch needs 2 s as the better choice unless they said her name or she is answering
                 them; then no other switch for 2 s

and it hands the result to the code that moves her:

  eyes / neck    group_gaze: her person IS the target's body (`attend`). While the target is held,
                 no glancing away, and when their box drops out no other body takes their place
                 (`keep_home_until`): she waits where they stood. At rest she glances at the others
                 in turn (`glance_chooser`); a glance changes no target and turns no body.
  body           radar_face asks `radar_says()`: the nearest head turns her when it is her target's
                 (they are beside or behind her), and does not when her target is someone her camera
                 has. A target who stood somewhere now out of view gets one turn to that side.
  face_speaker   asks `face()` first. With fewer than two other people in the room it answers None
                 and the old one-on-one code runs exactly as before.

It keeps nothing: names and two timestamps per person, in memory, while they are in the room.

VRCHAT_GROUP_TALK=false          off: face_speaker and group_gaze work out who to look at as before
VRCHAT_ATTENTION_DWELL_S=2       how long someone else must be the better choice before she turns to them
VRCHAT_ATTENTION_COOLDOWN_S=2    after turning to someone, no other change of target for this long
"""
from __future__ import annotations

import logging
import time

from platforms.vrchat import people, turn_size
from platforms.vrchat.attention import Attention, Focus
from platforms.vrchat.people import Circle, Sight, call_name

log = logging.getLogger(__name__)

HOLD_AHEAD_S = 0.6      # while the target is held: group_gaze may not glance away for this long (renewed every frame)
VIEW_HALF_DEG = 42.0    # a place further than this from where her head points is out of her view
TURN_AGAIN_S = 3.0      # one turn toward where the target stood, then not again for this long
MIN_ACTIVE = 2          # this many other people around her (Kai counts): a group


class GroupTalk:
    def __init__(self, luna, host_name: str = "Kai"):
        self.luna = luna
        self.circle = Circle(host_name)
        self.attention = Attention(self.circle)
        self.now = 0.0
        self._head_yaw, self._turning = 0.0, False
        self._with: str | None = None
        self._ties: dict[str, int] = {}
        self._turned: tuple[str, float] = ("", -1e9)
        self._broken = False
        luna.group_gaze.glance_chooser = self._next_glance

    # ── asked by vrchat_luna.py / radar_face.py ───────────────────────────

    def active(self) -> bool:
        """Two or more other people are around her. Otherwise everything here stays out of the way."""
        return self.circle.size >= MIN_ACTIVE and not self._broken

    def frame(self, now: float, frame_w: float, frame_h: float, head_yaw: float, turning: bool) -> None:
        """Every perception frame, after the tracker update and before group_gaze picks her look."""
        try:
            self._frame(now, frame_w, frame_h, head_yaw, turning)
        except Exception:
            self._fault()

    def _fault(self) -> None:
        """A fault here must not take her eyes with it: say so once and hand back to the old code."""
        self._broken = True
        self.luna.group_gaze.keep_home_until = 0.0
        log.exception("[group] switched itself off after an error; she looks at people the old way")
        print("[group] switched itself off after an error (see the log): she looks at people the old way")

    def _frame(self, now: float, frame_w: float, frame_h: float, head_yaw: float, turning: bool) -> None:
        luna = self.luna
        self.now, self._head_yaw, self._turning = now, head_yaw, turning
        self._sync(now)
        gg = luna.group_gaze
        if not self.active():
            gg.keep_home_until = 0.0
            return
        tracks = luna.person_tracker.tracks
        tied = self.circle.tied_ids()
        worth = {t.id for t in gg.eligible(frame_h)}
        half = max(1.0, frame_w / 2.0)
        sights = [Sight(t.id, self._angle(t.cx / half - 1.0), t.hits >= 2)
                  for t in tracks if t.seen_now and (t.id in worth or t.id in tied)]
        face = getattr(luna, "radar_face", None)
        fix = face.read() if face is not None else None
        self.circle.frame(now, sights, {t.id for t in tracks}, head_yaw, radar=fix, turning=turning)
        if gg.glance_id is not None:
            self.attention.looked(gg.glance_id, now)
        self._tick(now)
        self._say_ties()

    def tags(self, tags, head_yaw: float, now: float) -> None:
        """Nametags just read: (name, offset_x, top) with her head turned `head_yaw` when they were."""
        try:
            self._sync(now)
            if not self.active():
                return
            world = self.luna.world
            for name, ox, _top in tags:
                if not world.is_self(name):
                    self.circle.tag(world.display_name(name), self._angle(ox) - head_yaw + self._head_yaw, now)
        except Exception:
            self._fault()

    async def face(self, user: str, offset_x: float | None = None, role: str = "addressed",
                   named: bool = False, since: float | None = None, now: float | None = None) -> bool | None:
        """face_speaker in a group. None: not a group right now (the caller carries on as before).
        Otherwise True when her eyes are on that speaker's body now.
        named: the line had her name in it. since: when they stopped speaking, if known."""
        now = time.time() if now is None else now
        try:
            self._sync(now)
            if not self.active():
                return None
            return await self._face(user, offset_x, role, named, since, now)
        except Exception:
            self._fault()
            return None

    async def _face(self, user, offset_x, role, named, since, now) -> bool:
        label = self.luna.world.display_name(user) if user else user
        if offset_x is not None:            # their chat bubble floats over their head
            self.circle.tag(label, self._angle(offset_x), now, how="bubble")
        heard = self.circle.heard(label, now, to_her=role != "heard")
        if role == "heard":
            self.attention.spoke(heard, now, False)
            return False
        if role == "answering":
            self.attention.answering(heard, now)
        else:
            self.attention.spoke(heard, now, True, named=named, since=since)
        focus = self._tick(now)
        theirs = focus is not None and heard.person is not None and focus.key == heard.person.key
        if theirs and focus.place.kind == "seen":
            return True
        if theirs:
            await self._turn_to(focus, now)
        return False

    def radar_says(self, now: float) -> bool | None:
        """For radar_face: is the nearest head (the only one her sensors know) the one to turn to?
        True: it is her target's. False: she is with someone her camera has; it is not a reason to
        turn. None: no opinion (nobody is held, or she does not know where they are)."""
        focus = self.attention.current()
        if not self.active() or focus is None or not focus.held:
            return None
        if focus.place.kind == "radar":
            return True
        return False if focus.place.known else None

    def target(self) -> Focus | None:
        """Her current target (attention.Focus), or None."""
        return self.attention.current() if self.active() else None

    # ── internals ─────────────────────────────────────────────────────────

    def _sync(self, now: float) -> None:
        world = self.luna.world
        players = world.snapshot().get("players") or ()
        self.circle.sync(world.other_players(), any(world.is_host_account(p) for p in players), now)

    def _angle(self, offset_x: float) -> float:
        """Degrees to the right of where her head points, for a spot in her view (-1 .. 1)."""
        ec = getattr(self.luna, "eye_contact", None)
        return ec.view.angle(offset_x) if ec is not None else 45.0 * offset_x

    def _next_glance(self, track_ids) -> int | None:
        return self.attention.next_look(self.now, track_ids) if self.active() else None

    def _tick(self, now: float) -> Focus | None:
        focus = self.attention.tick(now, speaking=bool(getattr(self.luna, "speaking", False)), turning=self._turning)
        gg = self.luna.group_gaze
        key = focus.key if focus is not None else None
        if key != self._with:
            self._with = key
            if focus is not None:
                where = {"seen": f"person #{focus.place.track_id}", "remembered": "where they stood a moment ago",
                         "radar": "beside her, by her head sensors"}.get(focus.place.kind, "she does not know where")
                print(f"[group] with {call_name(focus.name) if focus.name else 'the voice she just heard'} ({where})")
        if focus is None:
            return None
        if focus.place.kind == "seen":
            tid = focus.place.track_id
            role = {"answering": "answering", "addressed": "addressed", "with": "addressed"}.get(focus.why)
            if gg.home_id != tid or (role == "answering" and not gg.answering):
                gg.attend(tid, role, now)
            if focus.held:
                gg.hold_until = max(gg.hold_until, now + HOLD_AHEAD_S)
        elif focus.held and focus.place.known:
            gg.keep_home_until = now + HOLD_AHEAD_S      # nobody else's box stands in for them
        return focus

    async def _turn_to(self, focus: Focus, now: float) -> None:
        """Her target stood somewhere that is out of her view now: one turn toward that side. (When
        her head sensors have them, radar_face turns her, and looks again after each pulse.)"""
        luna = self.luna
        if focus.place.kind != "remembered" or focus.bearing is None:
            return
        if abs(focus.bearing + self._head_yaw) <= VIEW_HALF_DEG:
            return
        if self._turned[0] == focus.key and now - self._turned[1] < TURN_AGAIN_S:
            return
        face = getattr(luna, "radar_face", None)
        if luna.osc._move_lock.locked() or getattr(luna, "_approach_goal", None) is not None \
                or (face is not None and face.steering()):
            return
        self._turned = (focus.key, now)
        side = focus.bearing / 34.0
        print(f"[group] turning {'right' if side > 0 else 'left'} to where {call_name(focus.name or 'they')} stood")
        # sized in degrees from how fast she really turns (turn_size.py), like face_speaker's own turn
        await luna.osc.turn(*turn_size.pulse(focus.bearing, (0.5 if side > 0 else -0.5, min(0.7, 0.3 + 0.3 * abs(side)))))

    def _say_ties(self) -> None:
        ties = self.circle.ties()
        for key, tid in ties.items():
            if self._ties.get(key) != tid:
                p = self.circle.get(key)
                log.info("[group] %s is person #%s (%s)", p.name if p else key, tid, p.tie if p else "?")
        self._ties = ties


def make(luna) -> GroupTalk | None:
    """Her GroupTalk, or None when switched off or when she has no group gaze to steer."""
    if not people.enabled() or getattr(luna, "group_gaze", None) is None \
            or getattr(luna, "person_tracker", None) is None:
        return None
    world = getattr(luna, "world", None)
    return GroupTalk(luna, getattr(world, "host_name", None) or "Kai")
