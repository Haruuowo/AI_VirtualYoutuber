"""
She turns to face the person standing beside or behind her, by her head sensors.

Her camera sees 90 degrees in front of her and nothing else, and what it locks onto is a guess (a
box). So she could stand with her back to the person talking to her while her eyes held some other
box: the console showed "[eyes] locked on person #18" next to "[radar] nearest head 1.1 m, 174 deg
left". Her head sensors (head_radar.py) know exactly where the nearest head is, all the way round.

RadarFace turns her BODY toward that head when all of this holds:

- the fix is `sure` and the head is within RANGE_M;
- it has been more than START_DEG off her body's forward for DWELL_S (a glance past her is nothing);
- the sensors and her camera do not already agree (within AGREE_DEG): when they do, the camera keeps
  doing its usual, finer job and nothing here runs;
- WHO the head belongs to is safe to assume. The sensors only know the NEAREST head:
    * one other person in the room: that head is them, whatever box her camera holds. She turns;
    * several people (or the room's list is unknown): only while she is in a conversation, and NOT
      when her camera holds someone at talking distance in front of her (CAM_FRONT_DEG). She does
      not swing away from the person she is looking at to a nearer stranger behind her.

While she turns, her legs stand still, and her head and eyes lead toward the head (the camera's box
is left alone for that moment). She turns in short pulses and looks again after each one, because
how fast VRChat turns her is a setting she cannot read; she learns it from her own pulses. Straight
behind her, "left" and "right" flip from reading to reading: she picks one side and keeps it until
the head is clearly on one side (COMMIT_DEG). She stops within DONE_DEG and only starts again past
START_DEG. If turning does not bring the head round (she is stuck, or the sensors were built
mirrored) she gives up and leaves her body alone for COOL_S, with a console line saying so.

Signs: head_radar's Fix.yaw_deg is + to her RIGHT, in her head's frame. Her head's own turn
(vr_tracker.head_yaw) is + to her LEFT. VRChatOSC.turn(speed > 0) turns her to the RIGHT.

VRCHAT_RADAR_FACE=false -> off: her head sensors never turn her (VRCHAT_HEAD_RADAR=false does the
same, and switches the sensors off for everything else too).
Pure logic: time comes in through `now`; `steer()` at the bottom is the only part that touches her body.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Callable

from platforms.vrchat import eye_focus, head_radar, turn_size
from platforms.vrchat.flags import env_flag

log = logging.getLogger(__name__)

RANGE_M = 2.5           # only a head this close turns her
START_DEG = 30.0        # further off her body's forward than this, for DWELL_S: she turns
DWELL_S = 0.6
DONE_DEG = 12.0         # ... until it is within this
AGREE_DEG = 30.0        # her camera's person and the sensors' head this close together: the same person
CAM_FRONT_DEG = 35.0    # her camera's person counts as "in front of her" within this
COMMIT_DEG = 120.0      # further round than this she keeps the side she chose (behind her the sign flips)
CONVO_S = 90.0          # someone spoke to her this recently: a conversation (as stay_close has it)
QUIET_S = 4.0           # not in a conversation: this long after any other move of hers (a wander step, a look around)
NEAR_HR = 0.40          # her camera's person fills this much of her view: talking distance (stay_close.FAR_HR)

PULSE_STICK = 0.5       # the turn stick for a pulse (always the same, so what she learns about her speed holds)
PULSE_MIN_S, PULSE_MAX_S = 0.12, 1.0
PROBE_S = 0.25          # her very first pulse is this short: she does not know yet how fast she turns
SETTLE_S = 0.25         # after a pulse: let the sensors report the new angle before the next
UNDERSHOOT = 0.7        # aim each pulse at this share of what is left (two calm pulses, not one swing past)
RATE_DEG_S = 300.0      # degrees a second at a full turn stick, until her own pulses say otherwise
                        # (live recording: her 0.42-0.5 stick turns swing her about 150 degrees a second)
RATE_LO, RATE_HI = 30.0, 500.0
GIVE_UP_PULSES = 3      # this many pulses that brought the head no closer to her front: give up
GIVE_UP_DEG = 10.0
MAX_TURN_S = 12.0       # one turn never takes longer (someone circling her is not chased round and round)
COOL_S = 30.0           # after giving up
UNITS_DEG = 34.0        # the body code measures bearings in units of 34 degrees


def enabled() -> bool:
    return env_flag("VRCHAT_RADAR_FACE") and head_radar.enabled()


def wrap(deg: float) -> float:
    """An angle in -180 (exclusive) .. 180 degrees."""
    deg = (deg + 180.0) % 360.0 - 180.0
    return 180.0 if deg == -180.0 else deg


def body_bearing(fix_yaw_deg: float, head_yaw_deg: float = 0.0) -> float:
    """Where a head is from her BODY, degrees, + = to her right. fix_yaw_deg: head_radar's yaw
    (+ right, in her head's frame). head_yaw_deg: how far her head is turned LEFT of her body."""
    return wrap(fix_yaw_deg - head_yaw_deg)


@dataclass(frozen=True)
class Turn:
    """One turn pulse for VRChatOSC.turn."""
    speed: float          # + = to her right
    duration: float
    bearing_deg: float    # where the head is from her body as the pulse starts, + = right
    first: bool           # the first pulse of this turn


class RadarFace:
    def __init__(self, read: Callable[[str], Any] | None = None):
        self._radar = head_radar.HeadRadar(read) if read is not None else None
        self.rate = RATE_DEG_S            # degrees a second at a full stick, learned ...
        self.measured = False             # ... from at least one pulse of her own
        self._since: float | None = None  # since when the head has been off to a side
        self._turning = False
        self._side = 0.0                  # +1 right / -1 left: the way she is turning
        self._began = 0.0
        self._pulses = 0
        self._gained = 0.0                # degrees the head came round toward her front, this turn
        self._last: tuple[float, float, float] | None = None   # (bearing before, stick, seconds) of the last pulse
        self._pulse_end = -1e9
        self._other_move = -1e9           # when some other move last had her sticks
        self._cool_until = -1e9
        self.bearing_deg: float | None = None    # the head from her body, at the last update (while steering)
        self.pitch_deg = 0.0
        self._news: list[str] = []

    def read(self) -> head_radar.Fix | None:
        """What her head sensors say right now (None: no sensors on this avatar, or nobody in reach)."""
        return self._radar.fix() if self._radar is not None else None

    def steering(self) -> bool:
        """She is turning toward the head beside or behind her: no walking, and her camera's box does
        not get to aim her head for the moment."""
        return self._turning

    def news(self) -> list[str]:
        out, self._news = self._news, []
        return out

    # ── the rule ──────────────────────────────────────────────────────────

    @staticmethod
    def may(bearing: float, others: int, in_convo: bool, camera_deg: float | None, camera_near: bool) -> bool:
        """May the sensors' head turn her, given what her camera holds? See the module docstring."""
        if camera_deg is not None and abs(wrap(camera_deg - bearing)) <= AGREE_DEG:
            return False                  # the same person: the camera does its usual job
        if others == 1:
            return True                   # the only other head in the room
        if not in_convo:
            return False
        return not (camera_deg is not None and camera_near and abs(camera_deg) <= CAM_FRONT_DEG)

    def update(self, now: float, fix: head_radar.Fix | None, head_yaw_deg: float = 0.0, *, others: int = 0,
               in_convo: bool = False, camera_deg: float | None = None, camera_near: bool = False,
               busy: bool = False, hold: bool = False) -> Turn | None:
        """One look at her sensors (a few times a second). Returns a pulse to turn with, or None.
        others: how many other players are in the room (0 = not known). camera_deg: where her camera's
        person is from her body (+ right), None when it sees nobody. camera_near: that person is at
        talking distance. busy: a move has her sticks right now. hold: she must not turn at all (seated)."""
        if hold or now < self._cool_until:
            self._end()
            return None
        if busy:
            if now > self._pulse_end + 0.1:
                self._other_move = now    # not her own pulse: a wander step, a wave, someone else's turn
            return None
        if fix is None or not fix.sure or fix.distance > RANGE_M:
            self._end()
            return None
        bearing = body_bearing(fix.yaw_deg, head_yaw_deg)
        off = abs(bearing)
        if not self.may(bearing, others, in_convo, camera_deg, camera_near and not self._turning):
            self._end()
            return None
        if not self._turning:
            if off <= START_DEG:
                self._since = None
                return None
            if self._since is None:
                self._since = now
            if now - self._since < DWELL_S or (not in_convo and now - self._other_move < QUIET_S):
                return None
            self._turning, self._began, self._pulses, self._gained, self._last = True, now, 0, 0.0, None
            self._side = 1.0 if bearing >= 0.0 else -1.0
            where = "behind her" if off >= 135.0 else "beside her" if off >= 60.0 else "off to her side"
            eyes = "her camera saw nobody" if camera_deg is None else "her camera was on something else"
            self._news.append(f"turning {'right' if self._side > 0 else 'left'} to the head {fix.distance:.1f} m {where} "
                              f"({off:.0f} deg {'right' if bearing >= 0 else 'left'}); {eyes}")
        self.bearing_deg, self.pitch_deg = bearing, fix.pitch_deg
        if now < self._pulse_end + SETTLE_S:
            return None
        self._learn(bearing)
        if off <= DONE_DEG:
            self._end()
            return None
        if self._pulses >= GIVE_UP_PULSES and self._gained < GIVE_UP_DEG:
            return self._give_up(now, f"{self._pulses} turns did not bring the head in front of her (still {off:.0f} deg off)")
        if now - self._began > MAX_TURN_S:
            return self._give_up(now, f"still {off:.0f} deg off after {MAX_TURN_S:.0f} s of turning")
        if off < COMMIT_DEG:
            self._side = 1.0 if bearing >= 0.0 else -1.0     # clearly on one side: the short way
        left = off if (bearing >= 0.0) == (self._side > 0) else 360.0 - off
        stick = PULSE_STICK
        duration = max(PULSE_MIN_S, min(PULSE_MAX_S if self.measured else PROBE_S,
                                        left * UNDERSHOOT / (self.rate * stick)))
        first = self._pulses == 0
        self._pulses += 1
        self._last = (bearing, stick, duration)
        self._pulse_end = now + duration
        return Turn(speed=stick * self._side, duration=duration, bearing_deg=bearing, first=first)

    def _learn(self, bearing: float) -> None:
        """How far did the last pulse really turn her? (VRChat's turn speed is a setting she cannot read.)"""
        if self._last is None:
            return
        before, stick, seconds = self._last
        self._last = None
        turned = wrap(before - bearing) * self._side         # + = the way she meant to turn
        self._gained += abs(before) - abs(bearing)
        if turned > 2.0:
            turn_size.learn(turned / seconds)            # her other turns are sized from the same speed
            seen = max(RATE_LO, min(RATE_HI, turned / (stick * seconds)))
            self.rate = 0.5 * self.rate + 0.5 * seen if self.measured else seen
            self.measured = True

    def _give_up(self, now: float, why: str) -> None:
        self._news.append(f"gave up turning by her head sensors for {COOL_S:.0f} s: {why}")
        self._cool_until = now + COOL_S
        self._end()
        return None

    def _end(self) -> None:
        self._turning, self._since, self._last, self.bearing_deg = False, None, None, None


def make(read: Callable[[str], Any]) -> RadarFace | None:
    """Her RadarFace on her avatar's reported parameters (AvatarSense.get), or None when switched off."""
    return RadarFace(read) if enabled() else None


def gaze(bearing_deg: float, pitch_deg: float) -> tuple[float, float, float, float]:
    """Where her neck and eyes go for a head at `bearing_deg` (+ right) / `pitch_deg` (+ up) from her
    body: (offset_x, offset_y) for VRTracker.set_gaze_target and (eye pitch, eye yaw) for set_eyes.
    Her neck turns as far as it can; her eyes take a little of what is left."""
    neck = max(-36.0, min(36.0, bearing_deg))
    pitch = max(-18.0, min(22.0, pitch_deg))
    return (neck / UNITS_DEG, -pitch / 24.0,
            max(-14.0, min(16.0, pitch * 0.5)), max(-18.0, min(18.0, bearing_deg - neck)))


def _fix_near(luna):
    """(her RadarFace, the sure fix within RANGE_M, where that head is from her body) or None."""
    face = getattr(luna, "radar_face", None)
    if face is None:
        return None
    fix = face.read()
    if fix is None or not fix.sure or fix.distance > RANGE_M:
        return None
    return face, fix, body_bearing(fix.yaw_deg, luna.osc.vr_tracker.head_yaw() if luna.use_vr else 0.0)


def side_for(luna, side: float, searching: bool = False) -> float:
    """Her camera wants to turn her body: `side` is where it thinks the person is (+ = right, in
    units of 34 degrees), `searching` when it does not see them at all and is guessing the side.
    Returns the side to turn to instead, 0.0 for "do not turn". Unchanged without a sure fix nearby.

    - While her sensors are turning her (steer): 0.0, one thing turns her at a time.
    - One other person in the room: the head IS them. The camera may only turn her toward the side
      the sensors have them on, and no further than that; with them in front of her, not at all.
      (Close up her camera sees an arm or a shoulder at the edge of the picture, or nothing, and used
      to swing her 60 to 90 degrees away from someone standing 0.7 m in front of her.)
    - Several people: a search takes the sensors' side when the nearest head is well off her forward;
      a turn to someone she can see is left alone (the nearest head may be someone else).
      (Which head is whose, with several people: group_talk.radar_says, asked in steer below.)"""
    try:
        near = _fix_near(luna)
        if near is None:
            return side
        face, _fix, bearing = near
        if face.steering():
            return 0.0
        toward = 1.0 if bearing >= 0.0 else -1.0
        if len(luna.world.snapshot().get("players") or ()) == 1:
            if abs(bearing) <= DONE_DEG or (not searching and (side > 0) != (bearing > 0)):
                return 0.0
            return toward * (abs(bearing) / UNITS_DEG if searching else min(abs(side), abs(bearing) / UNITS_DEG))
        if searching and abs(bearing) > START_DEG:
            return toward * abs(bearing) / UNITS_DEG
        return side
    except Exception:
        log.debug("radar_face.side_for failed", exc_info=True)
        return side


def drive_turn(luna, turn: float) -> float:
    """The follow drive's turn stick (+ = right), as her camera wants it: 0.0 when her sensors say
    that would turn her away from the head in front of her (the same rule as side_for)."""
    if turn and side_for(luna, 9.0 if turn > 0 else -9.0) == 0.0:
        return 0.0
    return turn


def nearest_m(luna) -> float | None:
    """How far the nearest head is by her sensors (None: no sensors, switched off, or nobody within RANGE_M)."""
    try:
        near = _fix_near(luna)
    except Exception:
        return None
    return None if near is None else near[1].distance


def steer(luna, now: float, found: bool) -> bool:
    """One tick of her perception loop (vrchat_luna.py). True: her head sensors have her turning
    toward the head beside or behind her, and the caller leaves the camera's box alone this tick."""
    face = getattr(luna, "radar_face", None)
    if face is None:
        return False
    try:
        osc = luna.osc
        tracker = osc.vr_tracker
        world = luna.world
        look = getattr(luna, "_look", None)
        near = (found and now - getattr(luna, "_lock_since", 0.0) >= 1.0
                and ((getattr(luna, "_raw_hr", None) or 0.0) >= NEAR_HR or (look is not None and look.cut)))
        wrong = getattr(world, "wrong_account", None)
        # Two or more people around her: is the nearest head her target's? (group_talk.py) True: it IS
        # them, as with one other person. False: she is with someone her camera has, no turning away.
        grp = getattr(luna, "group", None)
        say = grp.radar_says(now) if grp is not None else None
        turn = face.update(
            now, face.read(), tracker.head_yaw() if luna.use_vr else 0.0,
            others=1 if say else len(world.snapshot().get("players") or ()),
            in_convo=now - getattr(luna, "last_user_activity", 0.0) < CONVO_S,
            camera_deg=luna._target_bearing() * UNITS_DEG if found else None, camera_near=near,
            busy=osc._move_lock.locked(),
            hold=bool(getattr(luna, "is_seated", False)) or bool(wrong is not None and wrong()) or say is False)
        for line in face.news():
            print(f"[turn] {line}")
        if not face.steering():
            return False
        osc.stop_drive()                                  # no walking while she turns to them
        luna._approaching = luna._legs_moving = False
        if face.bearing_deg is not None and not (luna.use_vr and tracker.looking_away()):
            ox, oy, eye_pitch, eye_yaw = gaze(face.bearing_deg, face.pitch_deg)
            tracker.set_gaze_target(ox, oy)               # her head leads the turn
            if not getattr(luna, "thinking", False):
                osc.set_eyes(pitch=eye_pitch, yaw=eye_yaw, closed=0.12, **eye_focus.focus(nearest_m(luna)))
        if turn is not None:
            luna._last_turn_ts = now
            luna._bg(osc.turn(speed=turn.speed, duration=turn.duration))
        return True
    except Exception:
        log.debug("radar_face.steer failed", exc_info=True)
        return False
