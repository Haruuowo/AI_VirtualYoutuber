"""
Who is around her: one entry for each person in the room, and whose body and voice is whose.

Luna was built around one person. With two or three people she had three separate lists that never
met: names (VRChat's log says who is in the room), bodies (numbered boxes from her camera, a new
number about ten times a minute) and voices (a name, a letter, or "Someone nearby"). So a line she
heard had a name but no body, the body in front of her had no name, and she kept looking at
whichever box was biggest. Her logs of 26 Dec show it: 10 lines from guests, none placed on a body;
the nearest head more than 60 degrees off her face at 6 of the 8 lines the radar was recording for.

Circle keeps, for each person: their name (Kai, or a guest's display name), the camera track that is
their body right now (if any), where they were last known to be (degrees to the right of her BODY),
how far away, and when they last spoke and last spoke to her. It ties these together only on evidence:

  tag     a nametag (or chat bubble) read right over a body
  place   a body that appears where that person was standing a moment ago, and where nobody else was
  only    every other person in the room is on a body in view, and one body is left over
  radar   the head sensors (head_radar.py) give the NEAREST head exactly, in view or not. It is that
          person's when it lines up with their body in view, or when it is out of view and exactly
          one person in the room is not accounted for
  side    for a voice with no name: which of her ears heard it louder (ear_side.py), used only
          when everybody is accounted for and exactly one of them is on that side
  voice   for Kai's body: his own microphone says WHEN he speaks (his words are certain), her ears
          say from which side his voice reached her. Exactly one person on that side (a body in
          view, or the head her sensors feel out of view) is him (`host_spoke`), provided she can
          account for as many people as are in the room (else he may be the one out of sight). Never when two
          are there, never onto a body that carries a guest's name; a body she can see with his
          name on it elsewhere is only given up after two such readings in a row. A body that is
          his on his voice's word alone stops being his after VOICE_TIE_S without another reading
          (he walked off, people swapped places). This only labels a body; it never decides who
          gets a reply.

and prefers no answer to a wrong one: a tag between two bodies names neither, a head that could be
two people is nobody's, and after she turns with nobody in view to measure the turn by, the places
she remembered are dropped instead of guessed.

`heard(label, ...)` says who a spoken line belongs to and where they are (`Place`): "seen" (a body
in view), "radar" (beside or behind her, exact), "remembered" (a body the detector lost a moment
ago) or "unknown". attention.py decides from that whom she turns to.

Other players are strangers: this keeps their display name and two timestamps, in memory, for as
long as they are in the room. Nothing is written to disk and nothing about their voice is kept here.

VRCHAT_GROUP_TALK=false   off: she works out who to look at the old way (face_speaker, group_gaze)
Pure logic: time comes in through `now`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from platforms.vrchat.crowd import UNKNOWN, speaker_kind
from platforms.vrchat.flags import env_flag

TAG_DEG = 8.0             # a nametag this close (sideways) to a body's middle is that body's
RIVAL = 1.6               # ...and the next body must be this many times further away
RETIE_DEG = 7.0           # a body this close to where someone stood is them again (people stand 19+ apart)
RETIE_S = 8.0             # ...if they stood there this recently
TIE_KEEP_S = 8.0          # a name stays on a body the detector lost for this long, then it is nobody's
REMEMBER_S = 6.0          # how long "they were standing there" is worth facing
SEEN_S = 1.0              # in view = their body was detected this recently
PLACED_S = 3.0            # accounted for = on a body detected this recently (a detector blink is not leaving)
ONLY_AFTER_S = 0.8        # the left-over body must have been there this long before it gets the left-over name
VIEW_IN_DEG = 36.0        # a head this close to where her head points should have a body in her view (90 wide)
VIEW_OUT_DEG = 52.0       # a head further out than this cannot be anybody she sees
RADAR_MATCH_DEG = 12.0    # a body this close to the radar's head is that head's
RADAR_S = 1.0             # a radar reading is worth this long
RADAR_GAP_S = 0.7         # the same head as last time: read again within this long,
RADAR_STEP_DEG = 30.0     # ...within this angle of where it was (her own turning included),
RADAR_STEP_M = 0.35       # ...and at about the same distance
SIDE_MIN_DEG = 12.0       # "to her left / right" starts this far from where her head points
SIDE_FRESH_S = 3.0        # a remembered place this fresh still counts as knowing where that person is
VOICE_TIE_S = 45.0        # a body that is Kai's only because his voice came from there: for this long
VOICE_AGAIN_S = 30.0      # two contrary readings this close together move his name off a body in view

_TAG_RE = re.compile(r"^(.*\S) ([0-9a-f]{4})$")


def enabled() -> bool:
    return env_flag("VRCHAT_GROUP_TALK")


def call_name(name: str) -> str:
    """What to call someone out loud. New VRChat accounts get four characters stuck on the end of
    their name ("sea biscuit fda7"): she said those out loud. Dropped when they look like that tag
    (four of 0-9 a-f with at least one digit), kept when they could be a word ("dead beef")."""
    name = (name or "").strip()
    m = _TAG_RE.match(name)
    if m and any(ch.isdigit() for ch in m.group(2)):
        return m.group(1).strip()
    return name


def _turn(a: float, b: float) -> float:
    """b - a as an angle, -180..180."""
    return (b - a + 180.0) % 360.0 - 180.0


@dataclass(frozen=True)
class Sight:
    """One body in her view this frame."""
    track_id: int
    angle: float          # degrees to the right of where her HEAD points
    lasting: bool = True  # seen in more than one frame (not a one-frame flicker)


@dataclass(frozen=True)
class Place:
    """Where someone is, as well as she can tell."""
    kind: str = "unknown"              # "seen" | "radar" | "remembered" | "unknown"
    track_id: int | None = None        # their body in her view ("seen"), or the one she lost ("remembered")
    bearing: float | None = None       # degrees to the right of her BODY's forward
    distance: float | None = None      # metres, when the radar has measured it

    @property
    def known(self) -> bool:
        return self.kind != "unknown"


NOWHERE = Place()


@dataclass(frozen=True)
class Heard:
    person: "Person | None"   # None: she cannot tell who it was
    place: Place
    how: str                  # "name" | "voice" (a voice with a letter) | "side" | "unknown"


@dataclass
class Person:
    key: str
    name: str                          # display name; "" for a voice she can tell apart but not name
    host: bool = False                 # Kai
    track_id: int | None = None
    tie: str = ""                      # the evidence that put them on that body (see the top of this file)
    seen_ts: float = -1e9              # when that body was last in view
    bearing: float | None = None       # where they were last known to be, degrees right of her body
    bearing_ts: float = -1e9
    bearing_by: str = ""               # "sight" | "tag" | "radar"
    distance: float | None = None
    spoke_ts: float = -1e9
    to_her_ts: float = -1e9
    by_voice: bool = False             # that body is theirs on their voice's word alone (see `voice` above)
    voice_ts: float = -1e9


class Circle:
    def __init__(self, host_name: str = "Kai"):
        self.host_name = host_name
        self._people: dict[str, Person] = {}
        self._voices: dict[str, Person] = {}
        self._sights: list[Sight] = []
        self._head_yaw = 0.0
        self._only: tuple[str, int, float] | None = None       # (person, left-over body, since)
        self._radar: tuple[float, float, float, float] | None = None   # bearing, distance, head angle, when
        self._radar_owner: str | None = None
        self._voice_claim: tuple[int, float] | None = None     # a contrary reading of where Kai's voice came from
        self.radar_run = 0                    # goes up each time the radar's nearest head is a different head
        self._bodies: dict[int, tuple[float, float]] = {}      # every body lately in view: bearing, when

    # ── who is in the room ────────────────────────────────────────────────

    def sync(self, guests, host_here: bool, now: float) -> None:
        """The room as VRChat's log has it: the other players' names, and whether Kai is one of them."""
        want: dict[str, tuple[str, bool]] = {}
        if host_here:
            want[self.host_name.lower()] = (self.host_name, True)
        for name in guests:
            name = (name or "").strip()
            if name and name.lower() not in want:
                want[name.lower()] = (name, False)
        if list(want) == list(self._people):
            return
        self._people = {key: self._people.get(key) or Person(key, name, host)
                        for key, (name, host) in want.items()}
        if self._radar_owner not in self._people:
            self._radar_owner = None
        self._only = None

    def present(self) -> list[Person]:
        return list(self._people.values())

    @property
    def size(self) -> int:
        """How many people are in the room with her (a voice with only a letter is one of them)."""
        return len(self._people)

    def get(self, name: str | None) -> Person | None:
        return self._people.get((name or "").strip().lower())

    def ties(self) -> dict[str, int]:
        return {p.key: p.track_id for p in self._people.values() if p.track_id is not None}

    def tied_ids(self) -> set[int]:
        return {p.track_id for p in self._people.values() if p.track_id is not None}

    def radar_owner(self) -> Person | None:
        return self._people.get(self._radar_owner) if self._radar_owner else None

    def owner(self, track_id: int | None) -> Person | None:
        """Whose body this is, if she knows."""
        return next((p for p in self._people.values() if track_id is not None and p.track_id == track_id), None)

    def body(self, track_id: int | None, now: float) -> Place:
        """Where a body is that has no name (the one a nameless voice came from)."""
        seen = self._bodies.get(track_id)
        if seen is None or now - seen[1] > REMEMBER_S:
            return NOWHERE
        return Place("seen" if now - seen[1] <= SEEN_S else "remembered", track_id, seen[0])

    def radar_place(self, now: float) -> Place:
        """Where the radar's nearest head is right now (whoever it is)."""
        rad = self._radar
        if rad is None or now - rad[3] > RADAR_S:
            return NOWHERE
        return Place("radar", None, rad[0], rad[1])

    # ── every perception frame ────────────────────────────────────────────

    def frame(self, now: float, sights, alive, head_yaw: float = 0.0, radar=None, turning: bool = False) -> None:
        """What she sees and senses this frame.

        sights: the bodies in view worth looking at. alive: every track number her tracker still
        knows (a body it lost a moment ago keeps its number). head_yaw: how far her head is turned
        to the LEFT of her body, degrees. radar: head_radar.Fix or None. turning: her body is turning."""
        self._sights, self._head_yaw = list(sights), head_yaw
        by_id = {s.track_id: s for s in self._sights}
        self._bodies = {i: v for i, v in self._bodies.items() if now - v[1] <= RETIE_S}
        self._bodies.update((s.track_id, (s.angle - head_yaw, now)) for s in self._sights)
        known = set(alive) | set(by_id)
        slides = []
        for p in self._people.values():
            if p.track_id is not None and (p.track_id not in known or
                                           (p.track_id not in by_id and now - p.seen_ts > TIE_KEEP_S)):
                self._untie(p)
            if p.track_id is not None and p.by_voice and now - p.voice_ts > VOICE_TIE_S:
                self._untie(p)                # his voice has not come from there for a while
                p.bearing = None
            s = by_id.get(p.track_id)
            if s is None:
                continue
            bearing = s.angle - head_yaw
            if p.bearing is not None and p.bearing_by == "sight" and now - p.seen_ts <= 0.45:
                slides.append(_turn(p.bearing, bearing))
            p.bearing, p.bearing_ts, p.bearing_by, p.seen_ts = bearing, now, "sight", now
        if turning:
            self._she_turned(slides, by_id)
        self._read_radar(radar, by_id, head_yaw, now, turning)
        self._retie_by_place(by_id, head_yaw, now)
        self._last_one_left(by_id, now)

    def _she_turned(self, slides: list[float], by_id: dict) -> None:
        """Her body turned: everyone she remembers slid by as much as the people she can still see.
        With nobody in view to measure it by, what she remembered is no longer true."""
        slide = sorted(slides)[len(slides) // 2] if slides else None
        for p in self._people.values():
            if p.track_id in by_id:
                continue
            if slide is None:
                self._untie(p)
                p.bearing = None
            elif p.bearing is not None:
                p.bearing += slide
        self._bodies = {i: (v if i in by_id else (v[0] + slide, v[1]))
                        for i, v in self._bodies.items() if i in by_id or slide is not None}
        if self._radar is not None and slide is not None:
            self._radar = (self._radar[0] + slide, *self._radar[1:])

    def _read_radar(self, fix, by_id: dict, head_yaw: float, now: float, turning: bool) -> None:
        if fix is None or not getattr(fix, "sure", False):
            if self._radar is not None and now - self._radar[3] > RADAR_GAP_S:
                self._radar = self._radar_owner = None
                self.radar_run += 1
            return
        angle, dist = float(fix.yaw_deg), float(fix.distance)
        bearing = angle - head_yaw
        last = self._radar
        same = (last is not None and now - last[3] <= RADAR_GAP_S and abs(dist - last[1]) <= RADAR_STEP_M
                and abs(_turn(last[0], bearing)) <= RADAR_STEP_DEG * (2.0 if turning else 1.0))
        self._radar = (bearing, dist, angle, now)
        if not same:
            self.radar_run += 1
        body = min(self._sights, key=lambda s: abs(s.angle - angle), default=None)
        if body is not None and abs(body.angle - angle) > RADAR_MATCH_DEG:
            body = None
        owner = self._people.get(self._radar_owner) if (same and self._radar_owner) else None
        if owner is None:
            if abs(angle) <= VIEW_IN_DEG:
                owner = next((p for p in self._people.values() if body is not None and p.track_id == body.track_id), None)
            elif abs(angle) >= VIEW_OUT_DEG:
                loose = [p for p in self._people.values()
                         if p.track_id is None or now - p.seen_ts > PLACED_S]
                owner = loose[0] if len(loose) == 1 else None
        self._radar_owner = owner.key if owner is not None else None
        if owner is None:
            return
        owner.distance = dist
        if owner.track_id not in by_id:          # not in view: the radar is where they are
            owner.bearing, owner.bearing_ts, owner.bearing_by = bearing, now, "radar"
            if body is not None and abs(angle) <= VIEW_IN_DEG and body.track_id not in self.tied_ids():
                self._tie(owner, body.track_id, "radar", now, body.angle - head_yaw)

    def _retie_by_place(self, by_id: dict, head_yaw: float, now: float) -> None:
        """A body that appears where someone stood a moment ago, and where nobody else did, is them."""
        taken = self.tied_ids()
        free = [s for s in self._sights if s.lasting and s.track_id not in taken]
        lost = [p for p in self._people.values()
                if p.track_id not in by_id and p.bearing is not None and now - p.bearing_ts <= RETIE_S]
        pairs = sorted((abs(_turn(p.bearing, s.angle - head_yaw)), p.key, s.track_id) for p in lost for s in free)
        done_p, done_s = set(), set()
        for gap, key, tid in pairs:
            if gap > RETIE_DEG:
                break
            if key in done_p or tid in done_s:
                continue
            b = by_id[tid].angle - head_yaw
            if any(q.key != key and q.key not in done_p and abs(_turn(q.bearing, b)) < gap * RIVAL for q in lost):
                continue          # somebody else stood about as near: it could be either of them
            done_p.add(key)
            done_s.add(tid)
            self._tie(self._people[key], tid, "place", now, b)

    def _last_one_left(self, by_id: dict, now: float) -> None:
        """Everyone else in the room is on a body in view and one body is left over: the last person."""
        people = list(self._people.values())
        loose = [p for p in people if p.track_id not in by_id]
        taken = self.tied_ids()
        free = [s for s in self._sights if s.lasting and s.track_id not in taken]
        if len(people) < 2 or len(loose) != 1 or len(free) != 1:
            self._only = None
            return
        p, s = loose[0], free[0]
        if (p.bearing is not None and now - p.bearing_ts <= RETIE_S
                and abs(_turn(p.bearing, s.angle - self._head_yaw)) > 2.0 * RETIE_DEG):
            self._only = None     # she knows where they were, and it is not here
            return
        if self._only is None or self._only[:2] != (p.key, s.track_id):
            self._only = (p.key, s.track_id, now)
        elif now - self._only[2] >= ONLY_AFTER_S:
            self._tie(p, s.track_id, "only", now, s.angle - self._head_yaw)
            self._only = None

    def _tie(self, p: Person, track_id: int, how: str, now: float, bearing: float | None = None) -> None:
        for q in self._people.values():
            if q is not p and q.track_id == track_id:     # one body, one person: the newer evidence wins
                self._untie(q)
                q.bearing = None
        p.track_id, p.tie = track_id, how
        if how != "place":                    # the same body under a new number keeps how it was first known
            p.by_voice = how == "voice"
        if bearing is not None:
            p.bearing, p.bearing_ts, p.bearing_by, p.seen_ts = bearing, now, "sight", now

    @staticmethod
    def _untie(p: Person) -> None:
        p.track_id, p.tie, p.by_voice = None, "", False

    # ── evidence that arrives now and then ────────────────────────────────

    def tag(self, name: str, angle: float, now: float, how: str = "tag") -> bool:
        """A nametag (or chat bubble) was read `angle` degrees to the right of where her head points.
        Returns True when it put that name on a body."""
        p = self.get(name)
        if p is None:
            return False
        near = sorted(self._sights, key=lambda s: abs(s.angle - angle))
        if near and abs(near[0].angle - angle) <= TAG_DEG and (
                len(near) == 1 or abs(near[1].angle - angle) >= RIVAL * abs(near[0].angle - angle)):
            self._tie(p, near[0].track_id, how, now, near[0].angle - self._head_yaw)
            return True
        if p.track_id is None or now - p.seen_ts > SEEN_S:
            p.bearing, p.bearing_ts, p.bearing_by = angle - self._head_yaw, now, "tag"
        return False

    def host_spoke(self, side: int | None, now: float) -> str:
        """Kai is speaking (his own microphone) and his voice reaches her clearly from her left (-1)
        or right (+1): the one person on that side is him. Returns what came of it: "tied" (that
        body is his now), "confirmed" (it already was), "radar" (the head beside her is his),
        "pending" (his name is on another body she can see: once more and it moves), "" (no claim)."""
        host = next((p for p in self._people.values() if p.host), None)
        if host is None or not side:
            return ""
        on = [s for s in self._sights if s.lasting and s.angle * side >= SIDE_MIN_DEG]
        rad = self._radar
        felt = (rad is not None and now - rad[3] <= RADAR_S and rad[2] * side >= SIDE_MIN_DEG
                and not any(abs(s.angle - rad[2]) <= RADAR_MATCH_DEG for s in self._sights))
        seen = {s.track_id for s in self._sights}
        about = sum(1 for p in self._people.values() if p.track_id not in seen and p.bearing is not None
                    and p.bearing_by != "radar" and now - p.bearing_ts <= SIDE_FRESH_S)
        if len([s for s in self._sights if s.lasting]) + (1 if (rad is not None and now - rad[3] <= RADAR_S and not any(
                abs(s.angle - rad[2]) <= RADAR_MATCH_DEG for s in self._sights)) else 0) + about < self.size:
            return ""                         # someone is where she cannot see or feel them: it may be him
        if len(on) + (1 if felt else 0) != 1:
            return ""                         # nobody there, or it could be two people
        if felt:
            owner = self.radar_owner()
            if owner is not None and not owner.host:
                return ""
            self._radar_owner = host.key
            host.distance = rad[1]
            if host.track_id not in {s.track_id for s in self._sights}:
                host.bearing, host.bearing_ts, host.bearing_by = rad[0], now, "radar"
            return "radar"
        body = on[0]
        owner = self.owner(body.track_id)
        if owner is host:
            host.voice_ts, self._voice_claim = now, None
            return "confirmed"
        if owner is not None:
            return ""                         # that body carries a guest's name: say nothing
        if host.track_id in {s.track_id for s in self._sights}:
            claim = self._voice_claim         # his name is on a body she can see somewhere else
            if claim is None or claim[0] != body.track_id or now - claim[1] > VOICE_AGAIN_S:
                self._voice_claim = (body.track_id, now)
                return "pending"
        self._voice_claim = None
        self._tie(host, body.track_id, "voice", now, body.angle - self._head_yaw)
        host.voice_ts = now
        return "tied"

    def heard(self, label: str | None, now: float, *, to_her: bool, side: int | None = None) -> Heard:
        """Someone spoke. label: "Kai" (his microphone), a guest's name, "Someone nearby (voice A)" or
        "Someone nearby". side: -1 / +1 when the voice clearly came from her left / right, else None."""
        kind = speaker_kind(label)
        p, how = None, "unknown"
        if kind == "name":
            p = self.get(label)
            how = "name" if p is not None else "unknown"
        elif kind == "anon":
            key = (label or "").strip().lower()
            p = self._voices.get(key)
            if p is None:
                p = self._voices[key] = Person(key, "")
            how = "voice"
        place = self.place(p, now) if (p is not None and p.name) else NOWHERE
        if not place.known and side and not (p is not None and p.host):
            body, owner = self._body_on_side(side, now)
            if body is not None:
                place, how = body, "side"
                if owner is not None and (p is None or not p.name):
                    p = owner
        if p is not None:
            p.spoke_ts = now
            if to_her:
                p.to_her_ts = now
        if len(self._voices) > 8:
            self._voices = dict(sorted(self._voices.items(), key=lambda kv: kv[1].spoke_ts)[-8:])
        return Heard(p, place, how)

    def place(self, p: Person | None, now: float) -> Place:
        """Where this person is right now, as well as she can tell."""
        if p is None:
            return NOWHERE
        if p.track_id is not None and now - p.seen_ts <= SEEN_S:
            return Place("seen", p.track_id, p.bearing, p.distance)
        if p.bearing is None:
            return NOWHERE
        if p.bearing_by == "radar" and now - p.bearing_ts <= RADAR_S:
            return Place("radar", None, p.bearing, p.distance)
        if now - p.bearing_ts <= REMEMBER_S:
            return Place("remembered", p.track_id, p.bearing, p.distance)
        return NOWHERE

    def _body_on_side(self, side: int, now: float) -> tuple[Place | None, Person | None]:
        """The one body on that side of her head that is not Kai's, when everybody in the room is
        accounted for. (Somebody she cannot place could be standing on that side too.)"""
        yaw = self._head_yaw
        owner_of = {p.track_id: p for p in self._people.values() if p.track_id is not None}
        bodies: list[tuple[float, Place, Person | None]] = []       # (angle from her head, place, who)
        for s in self._sights:
            if s.lasting:
                who = owner_of.get(s.track_id)
                bodies.append((s.angle, Place("seen", s.track_id, s.angle - yaw, who.distance if who else None), who))
        in_view = {s.track_id for s in self._sights}
        rad = self._radar
        if rad is not None and now - rad[3] <= RADAR_S and not any(abs(a - rad[2]) <= RADAR_MATCH_DEG for a, _p, _w in bodies):
            bodies.append((rad[2], Place("radar", None, rad[0], rad[1]), self.radar_owner()))
        for p in self._people.values():
            if (p.track_id not in in_view and p.bearing is not None and p.bearing_by != "radar"
                    and now - p.bearing_ts <= SIDE_FRESH_S):
                bodies.append((p.bearing + yaw, Place("remembered", p.track_id, p.bearing, p.distance), p))
        if len(bodies) < self.size:
            return None, None
        there = [(place, who) for angle, place, who in bodies
                 if angle * side >= SIDE_MIN_DEG and not (who is not None and who.host)]
        return there[0] if len(there) == 1 else (None, None)
