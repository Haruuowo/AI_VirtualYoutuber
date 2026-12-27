"""
She stops in front of people instead of walking into, through or past them.

Her walking was steered by one number: how much of her camera picture a person's box fills (`hr`),
read as "bigger = closer". That number lies exactly when it matters:

- the detector often boxes only a head or an upper body, so someone standing right in front of her
  looks "small = far away" and she walks at them;
- close up, a person is cut off by the edge of her picture (her camera is low on a short avatar,
  the picture is only about 59 degrees high), so the box stops growing as she gets closer and the
  "close enough" size is never reached;
- she looks only 3 to 5 times a second and moves up to a metre between looks, and players do not
  bump into each other in VRChat: nothing stops her but her own judgement.

PersonalSpace is a last check on the forward stick itself (osc.py asks it about 30 times a second,
for the follow controller, a hug walk-up and blind steps such as [action:curious_approach] alike).
It keeps a tape measure in metres:

- how far she has walked: her real speed (VelocityMagnitude from her avatar) added up, or the
  stick times NOMINAL_MPS when her avatar does not report it;
- how far the person is, from whichever of these the picture allows:
    * the floor line: a whole standing person's feet, her own eye height and where her head is
      pitched give the distance outright (read_box); only for boxes that are a whole body;
    * her own steps: if the box grew 30 % while she walked 0.3 m, the person was 1.3 m away and
      is 1 m away now. This needs no body size, no camera angle and works for half a body too;
    * neither yet: one short step (HOP_M) to find out, at most HOPS_MAX of them in a row;
- her head sensors when her avatar has them (head_radar.py): nobody's head within RADAR_STOP_M in
  front of her, whatever the camera thinks. They report the NEAREST head, not her person's, so this
  is only "do not walk into anyone". The raw front sensor is checked as well (FRONT_STOP), should
  the solved position ever be off, and she slows down as soon as anyone is within RADAR_SLOW_M.
  (First live recording, 407 readings at 0.9-2.0 m: all six sensors agree to within 3 mm.)

The stick is cut when the tape says STOP_M is left, when the picture "jumps" (the box grew more in
one look than walking can explain: she is on top of them, or it is a different box), and when the
last look is too old to walk on (her eyes stalled). After a stop she stands for HOLD_S and looks.
If her own walk ended with the person filling her view she takes one small step back (back_off).
A walk-up on purpose (a hug, stare_prank.py) says how near it may come (come_close); the prank also
has her stay there for a moment (stay_put) and then step back to where she normally stands (step_back).

VRCHAT_PERSONAL_SPACE=false -> off: the stick is passed through untouched, as before.
VRCHAT_VIEW_VFOV=<degrees>  -> how high her camera picture is (default 58.7: the 90 degree wide
                               headset view cropped to the 854x480 window). Only the floor line uses it.
Pure logic: time comes in through `now`; speed, radar and head angle are callables.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

STOP_M = 0.7            # her own walking never brings her closer than this (by the tape measure)
HUG_M = 0.45            # ... except a walk-up for a hug (come_close)
SLOW_M = 0.6            # this much tape left: creep (stick capped at SLOW_STICK)
SLOW_STICK = 0.4
SLOW_GAIN = 0.5         # stick allowed per metre of tape beyond SLOW_M (full stick from 1.8 m of tape)
HOP_M = 0.35            # distance not known: one short step to find out ...
HOPS_MAX = 2            # ... and at most this many in a row; then a whole look or HOPS_FORGET_S
HOPS_FORGET_S = 20.0
HOLD_S = 1.5            # after a stop: stand and look before any new step forward
HOP_WAIT_S = 0.5        # after a short step into the unknown: just long enough for the next look
FRESH_S = 0.6           # walking by sight on a look older than this: stick cut (her eyes stalled)
LOOK_VALID_S = 1.0      # a look older than this says nothing about who is ahead (blind steps go free)
AHEAD_UNITS = 1.0       # the person counts as "ahead" within this bearing (1.0 = 34 degrees)
NOMINAL_MPS = 3.0       # full stick, when her avatar does not report its speed (VRChat: 2 walking, 4 running)
MIN_MPS = 1.0           # ... and the least a pushed stick counts for when it does

EDGE = 0.02             # a box this close to the picture's edge (share of the picture) is cut off
BODY_MIN_M, BODY_MAX_M = 0.9, 2.1   # a "whole person" is this tall by the floor line ...
BODY_MIN_ASPECT = 1.8               # ... and at least this much taller than wide
FLOOR_MIN_DEG = 2.0     # feet this far below her eye line, or the floor line is too flat to read
DEFAULT_VFOV_DEG = 58.7
DEFAULT_EYE_M = 1.187

STEP_MIN_M = 0.25       # her own steps: she must have walked this far between the two looks
STEP_NOISE = 0.06       # ... and the box counts as this much bigger than measured (errs toward "closer")
STEP_LOOKS = 2          # the nearer of the last two such measurements is believed
JUMP_UP = 1.6           # box grew this much in ONE look while she walks: on top of them, or another box
JUMP_DOWN = 0.7         # box shrank this much in one look: another (smaller) box, measure again
LOOK_GAP_S = 1.0        # looks further apart than this are not compared
LOOK_STALE_S = 0.5      # a picture that took longer than this to arrive is not measured with
MARK_KEEP_S = 3.0       # a measured distance is walked on this long without a new measurement
ARRIVED_RELEASE = 0.75  # she got to them; they count as gone again once their box is this much smaller

RADAR_STOP_M = 1.1      # a head this close in front of her: no forward (head sensors)
RADAR_HUG_M = 0.6       # ... for a hug walk-up
RADAR_SLOW_M = 2.0
RADAR_AHEAD_DEG = 70.0
FRONT_STOP = 0.80       # the raw front sensor this strong, and the strongest of the six: no forward
FRONT_SLOW = 0.50       # (0.80 is a head about 1.2 m straight ahead, 0.50 about 2.1 m; live data fits)
FRONT_HUG = 0.97        # for a hug walk-up (about 0.7 m)

BACK_HR = 0.90          # her own walk ended with the person filling this much of her view ...
BACK_RADAR_M = 0.45     # ... or their head this close: one small step back
BACK_M = 0.3
BACK_STICK = -0.3
BACK_WINDOW_S = 4.0     # only this soon after her own walk (never when THEY step in close)
BACK_MAX_S = 2.5        # a step back that was asked for (step_back) is dropped after this long


def enabled() -> bool:
    return env_flag("VRCHAT_PERSONAL_SPACE")


def view_tan_v() -> float:
    """Half the height of her camera picture, as a tangent."""
    try:
        deg = float((os.getenv("VRCHAT_VIEW_VFOV") or "").strip() or DEFAULT_VFOV_DEG)
    except ValueError:
        deg = DEFAULT_VFOV_DEG
    return math.tan(math.radians(max(30.0, min(120.0, deg)) / 2.0))


# ── what one box says ─────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Look:
    hr: float                 # share of the picture's height the box fills
    wr: float                 # share of its width
    cut_low: bool             # the box runs out of the bottom of the picture (their legs are below it)
    cut_high: bool
    cut_side: bool
    whole: bool               # a whole standing person on her floor: floor_m can be trusted
    floor_m: float | None     # distance by the floor line (None: feet not in view / not below her eyes)

    @property
    def cut(self) -> bool:
        """Cut off by the top or bottom edge: they are close, however small the box is."""
        return self.cut_low or self.cut_high


def read_box(box, w: float, h: float, eye_m: float = DEFAULT_EYE_M, pitch_deg: float = 0.0,
             tan_v: float | None = None) -> Look:
    """What a person's box (x1, y1, x2, y2 in pixels of a w x h picture) says about how far they are.
    eye_m: her eye height above the floor. pitch_deg: her head (= camera) pitch, + = looking up."""
    tan_v = view_tan_v() if tan_v is None else tan_v
    x1, y1, x2, y2 = (float(v) for v in box[:4])
    w, h = max(1.0, float(w)), max(1.0, float(h))
    hr, wr = max(0.0, (y2 - y1) / h), max(0.0, (x2 - x1) / w)
    cut_low, cut_high = y2 >= h * (1.0 - EDGE), y1 <= h * EDGE
    cut_side = x1 <= w * EDGE or x2 >= w * (1.0 - EDGE)

    def elevation(y: float) -> float:        # degrees above her eye line for a picture row
        return pitch_deg + math.degrees(math.atan(-(2.0 * y / h - 1.0) * tan_v))

    floor_m, whole = None, False
    feet = -elevation(y2)                    # degrees below her eye line
    if not cut_low and feet >= FLOOR_MIN_DEG and eye_m > 0.0:
        floor_m = eye_m / math.tan(math.radians(feet))
        top = max(-80.0, min(80.0, elevation(y1)))
        height = eye_m + floor_m * math.tan(math.radians(top))
        whole = (not cut_high and not cut_side and BODY_MIN_M <= height <= BODY_MAX_M
                 and (y2 - y1) >= BODY_MIN_ASPECT * max(1.0, x2 - x1))
    return Look(hr=hr, wr=wr, cut_low=cut_low, cut_high=cut_high, cut_side=cut_side, whole=whole, floor_m=floor_m)


def growth(old: Look, new: Look) -> float | None:
    """How much bigger the person got between two looks (1.0 = the same), by a measure neither look
    has cut off: height, else width. None when both are cut."""
    if not (old.cut or new.cut) and old.hr > 0.0:
        return new.hr / old.hr
    if not (old.cut_side or new.cut_side) and old.wr > 0.0:
        return new.wr / old.wr
    return None


# ── her head sensors ──────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Ahead:
    """What her head sensors say about the space in front of her body."""
    distance: float | None    # nearest head in front of her, metres (None: nobody in front / no fix)
    front: float              # the raw front sensor, 0..1
    front_leads: bool         # ... and it is the strongest of the six


def radar_ahead(read: Callable[[str], Any], head_yaw: Callable[[], float] | None = None) -> Ahead | None:
    """Reads her head sensors (head_radar.py). None on an avatar without them or with nobody in reach.
    head_yaw(): degrees her head is turned LEFT of her body (the sensors turn with her head)."""
    from platforms.vrchat import head_radar

    if not head_radar.enabled():
        return None
    values = {}
    for name in head_radar.SENSORS:
        try:
            v = read(name)
        except Exception:
            v = None
        values[name] = v if isinstance(v, (int, float)) and not isinstance(v, bool) and 0.0 <= v <= 1.000001 else 0.0
    if max(values.values()) < head_radar.MIN_VALUE:
        return None
    try:
        scale = read(head_radar.SCALE_PARAM)
    except Exception:
        scale = None
    fix = head_radar.locate(values, scale=scale if scale is not None else 1.0)
    front = float(values["Radar/F"])
    distance = None
    if fix is not None:
        try:
            turned = float(head_yaw()) if head_yaw is not None else 0.0
        except Exception:
            turned = 0.0
        if abs(fix.yaw_deg - turned) <= RADAR_AHEAD_DEG:
            distance = fix.distance
    return Ahead(distance=distance, front=front, front_leads=front >= max(values.values()) - 1e-9)


# ── the check on the forward stick ────────────────────────────────────────────────────────────

class PersonalSpace:
    def __init__(self, speed: Callable[[], float | None] | None = None,
                 radar: Callable[[], Ahead | None] | None = None):
        self._speed = speed               # her real speed in m/s, or None when her avatar does not say
        self._radar = radar
        self.odometer = 0.0               # metres walked forward (backward steps take it back)
        self._gate_ts: float | None = None
        self._sent = 0.0                  # the forward stick let through last time
        self._walk_from: float | None = None      # tape position where this walk began (None: standing)
        self._stood_since = 0.0
        self._hold_until = 0.0            # no forward until then
        self._rest_until = 0.0            # ... and the walk counts as over until then (a real stop, not a pause)
        self._hops, self._hops_ts = 0, -1e9
        # looks
        self._look: Look | None = None    # the last look ...
        self._look_ts = -1e9
        self._look_odo = 0.0              # ... and where the tape was when its picture was taken
        self._look_ahead = False
        self._base: tuple[Look, float] | None = None      # the look her own steps are measured from
        self._whole: tuple[float, float] | None = None    # (tape position of the person, when), a whole look
        self._steps: list[tuple[float, float]] | None = None    # the same from her own steps, the last few
        self._arrived: tuple[Look | None, float] | None = None   # (the look, tape) where she got to them
        self._close_until = 0.0           # a hug walk-up is on until then: HUG_M instead of STOP_M
        self._close = (HUG_M, RADAR_HUG_M, FRONT_HUG)   # how near it may come: tape, head sensors, front sensor
        self._stay_until = 0.0            # she is close on purpose until then: no step back
        self._back_to: tuple[float, float] | None = None    # (tape position, until when) of a step back asked for
        self._own_walk_ts = -1e9          # when her own forward walk last ended
        self._back_from: float | None = None
        self._news: list[str] = []
        self.last_reason = ""             # why the stick was last cut (for the log and tests)

    # ── looks (the perception loop, 3-5 a second) ─────────────────────────

    def see(self, now: float, look: Look | None, ahead: bool = True, odo: float | None = None,
            taken: float | None = None) -> None:
        """One look at the person her eyes are on. look=None: seen, but without a box (nametag only).
        ahead: they are in front of her body. odo: `odometer` just before the picture was taken, and
        taken: when that was. The picture is from some moment between then and now, so "how far have
        I walked since the look before" is counted from that look's END to this look's START (too
        little rather than too much: she then believes people nearer, never further)."""
        odo = self.odometer if odo is None else odo
        prev, prev_ts = self._look, self._look_ts
        self._look, self._look_ts, self._look_odo, self._look_ahead = look, now, odo, ahead
        if look is None or not ahead:
            self._base = self._steps = self._whole = None
            if not ahead:
                self._arrived = None
            return
        walking = self._sent > 0.02
        if taken is not None and now - taken > LOOK_STALE_S:
            # Her eyes hung: nobody knows where she was when this picture was taken
            self._base, self._steps, self._whole = (look, self.odometer), None, None
            return
        if prev is None or now - prev_ts > LOOK_GAP_S:
            self._base = self._steps = None
        elif self._base is not None:
            jump = growth(prev, look)
            if jump is not None and jump >= JUMP_UP and walking:
                self._arrived = (look, self.odometer)
                self._stop(now, f"the picture jumped (the box grew x{jump:.1f} in one look): "
                                "she is on top of them, or it is another box")
            if jump is None or jump <= JUMP_DOWN or jump >= JUMP_UP:
                self._base = self._steps = None          # another box: measure again from here
        if self._arrived is not None:
            there = self._arrived[0]
            left = growth(there, look) if there is not None else None
            if left is not None and left < ARRIVED_RELEASE:
                self._arrived = None                     # they are clearly smaller than when she arrived
        if look.whole and look.floor_m is not None:
            self._whole = (odo + look.floor_m, now)
            if look.floor_m - STOP_M >= HOP_M:
                self._hops, self._arrived = 0, None      # she can see there is room
        if self._base is None or (not walking and abs(odo - self._base[1]) < 0.05):
            self._base = (look, self.odometer)           # standing: measure from the newest look
            return
        base, base_odo = self._base
        walked, grew = odo - base_odo, growth(base, look)
        if grew is None:
            self._base, self._steps = (look, self.odometer), None
        elif walked >= STEP_MIN_M:
            # The box grows like 1 / distance. No growth at all still means "at least walked / noise away".
            away = walked / max(1e-6, grew * (1.0 + STEP_NOISE) - 1.0)
            self._steps = ((self._steps or []) + [(odo + away, now)])[-STEP_LOOKS:]
            if away - STOP_M >= HOP_M:
                self._hops = 0

    def lost(self, now: float) -> None:
        """Her eyes do not see the person this tick."""
        if now - self._look_ts > LOOK_GAP_S:
            self._base = self._steps = self._whole = self._arrived = None

    def resting(self, now: float) -> bool:
        """She has just been stopped, or she is with them: a walk toward them is over (the follow
        controller then stops asking, instead of pushing against the gate)."""
        if now < self._rest_until:
            return True
        at = self._stop_at(now)
        if at is None:
            return False
        out_of_hops = (at[1] == "hop" and self._walk_from is None and self._hops >= HOPS_MAX
                       and now - self._hops_ts <= HOPS_FORGET_S)
        return at[1] == "there" or out_of_hops

    def distance(self, now: float) -> float | None:
        """How far she believes the person in front of her is right now (None: not known)."""
        at = self._stop_at(now)
        return None if at is None or at[1] in ("hop", "there") else at[0] - self.odometer + self._keep(now)

    def come_close(self, until: float, keep_m: float = HUG_M, head_m: float = RADAR_HUG_M,
                   front: float = FRONT_HUG) -> None:
        """A walk-up is on until `until`: she may come within keep_m by the tape measure, head_m by her
        head sensors, `front` on the raw front sensor (default: a hug)."""
        self._close_until = until
        self._close = (keep_m, head_m, front)
        self._arrived = None

    def with_them(self, now: float) -> bool:
        """Her walk got her to them and they have not moved off since."""
        at = self._stop_at(now)
        return at is not None and at[1] == "there"

    def ahead(self) -> Ahead | None:
        """What her head sensors say about the space in front of her (None: nobody, or no sensors)."""
        try:
            return self._radar() if self._radar is not None else None
        except Exception:
            return None

    def measure_again(self, now: float) -> None:
        """Her head sensors measure more room than her tape made of it (it errs toward 'closer'): start
        the tape afresh, in short steps. The sensors' own stop stays as it is."""
        self._base = self._steps = self._whole = self._arrived = None
        self._hops = 0
        self._hold_until = self._rest_until = now

    def stay_put(self, until: float) -> None:
        """She stands this close on purpose: no step back until `until`."""
        self._stay_until = until

    def step_back(self, now: float, metres: float) -> None:
        """The walk-up is over: her usual distance holds again, and back_off() first takes her `metres` back."""
        self._close_until = self._stay_until = now
        self._back_to = (self.odometer - metres, now + BACK_MAX_S) if metres > 0.05 else None

    def stepping_back(self) -> bool:
        return self._back_to is not None

    def _keep(self, now: float) -> float:
        return self._close[0] if now < self._close_until else STOP_M

    # ── the stick (osc.py, about 30 times a second) ───────────────────────

    def gate(self, forward: float, now: float, by_sight: bool = True) -> float:
        """The forward stick she is about to push -> the forward stick she may push.
        by_sight: her eyes steer this walk (follow, hug); False for a blind step (an action tag)."""
        self._measure(now)
        allowed, why = (forward, "") if forward <= 0.02 else self._allowed(forward, now, by_sight)
        if allowed <= 0.02:
            if self._sent > 0.02:
                self._own_walk_ts, self._stood_since = now, now
            if self._walk_from is not None and now - self._stood_since > 0.3:
                self._walk_from = None
            if forward > 0.02:
                self.last_reason = why
            self._sent = min(allowed, 0.0) if forward > 0.02 else forward
            return self._sent
        if self._walk_from is None:
            self._walk_from = self.odometer
            if not by_sight:
                self._news.append("a blind step forward (an action tag or a wander step)")
        self._sent = allowed
        return allowed

    def _measure(self, now: float) -> None:
        dt = 0.0 if self._gate_ts is None else max(0.0, min(0.2, now - self._gate_ts))
        self._gate_ts = now
        if abs(self._sent) <= 0.02 or dt <= 0.0:
            return
        real = None
        if self._speed is not None:
            try:
                real = self._speed()
            except Exception:
                real = None
        real = _number(real)
        # A reported speed of nothing while the stick is pushed still counts as slow walking: a stale
        # report must not stop the tape (against a wall she then just stops a little early)
        metres = (abs(self._sent) * NOMINAL_MPS if real is None else max(abs(real), abs(self._sent) * MIN_MPS)) * dt
        self.odometer += metres if self._sent > 0 else -metres

    def _stop_at(self, now: float) -> tuple[float, str] | None:
        """(tape position where she must stop, why), from what she last saw; None: nothing in the way."""
        if self._look_ts < 0 or now - self._look_ts > LOOK_VALID_S or not self._look_ahead:
            return None
        marks = []
        if self._arrived is not None:
            marks.append((self._arrived[1], "there"))
        keep = self._keep(now)
        if self._whole is not None and now - self._whole[1] <= MARK_KEEP_S:
            marks.append((self._whole[0] - keep, "the floor line"))
        steps = [at for at, when in (self._steps or ()) if now - when <= MARK_KEEP_S]
        if steps:
            marks.append((min(steps) - keep, "her own steps"))
        if marks:
            return min(marks)
        start = self._walk_from if self._walk_from is not None else self.odometer
        return start + HOP_M, "hop"

    def _allowed(self, forward: float, now: float, by_sight: bool) -> tuple[float, str]:
        if now < self._hold_until:
            return 0.0, self.last_reason or "standing to look"
        cap = forward
        radar = None
        if self._radar is not None:
            try:
                radar = self._radar()
            except Exception:
                radar = None
        if radar is not None:
            hug = now < self._close_until
            if radar.distance is not None and radar.distance <= (self._close[1] if hug else RADAR_STOP_M):
                return 0.0, self._stop(now, f"someone's head is {radar.distance:.1f} m in front of her (head sensors)")
            if radar.front_leads and radar.front >= (self._close[2] if hug else FRONT_STOP):
                return 0.0, self._stop(now, f"her front head sensor reads {radar.front:.2f}: someone is right ahead")
            if (radar.distance is not None and radar.distance <= RADAR_SLOW_M) or \
                    (radar.front_leads and radar.front >= FRONT_SLOW):
                cap = min(cap, SLOW_STICK)
        if by_sight and now - self._look_ts > FRESH_S:
            return 0.0, "her last look is too old to walk on"
        at = self._stop_at(now)
        if at is None:
            return cap, ""
        left = at[0] - self.odometer
        if at[1] == "there":
            return 0.0, "she is already with them"
        if at[1] == "hop":
            if now - self._hops_ts > HOPS_FORGET_S:
                self._hops = 0
            if self._walk_from is None:                 # a new step into the unknown
                if self._hops >= HOPS_MAX:
                    return 0.0, "she does not know how far they are (no whole look of them yet)"
                self._hops, self._hops_ts = self._hops + 1, now
                return min(cap, SLOW_STICK), ""
            if left <= 0.0:
                return 0.0, self._stop(now, "a short step, now she looks how far they are", HOP_WAIT_S)
            return min(cap, SLOW_STICK), ""
        if left <= 0.0:
            self._arrived = (self._look, self.odometer)
            return 0.0, self._stop(now, f"{self._keep(now):.1f} m from them (by {at[1]})")
        # Slower the nearer she gets: she only looks a few times a second
        return min(cap, SLOW_STICK + max(0.0, left - SLOW_M) * SLOW_GAIN), ""

    def _stop(self, now: float, why: str, hold: float = HOLD_S) -> str:
        if now >= self._hold_until:
            self._news.append(f"stopped: {why}")
        self._hold_until = now + hold
        if hold >= HOLD_S:
            self._rest_until = self._hold_until
        self.last_reason = why
        return why

    # ── after her own walk ────────────────────────────────────────────────

    def back_off(self, now: float, hr: float | None) -> float:
        """The stick for a small step back (BACK_STICK), or 0.0. Only right after her OWN forward
        walk left her on top of someone; when they step in close she stands her ground.
        Or the step back that was asked for (step_back); none while she is to stay_put."""
        if now < self._stay_until:
            return 0.0
        if self._back_to is not None:
            if self.odometer > self._back_to[0] and now < self._back_to[1]:
                return BACK_STICK
            self._back_to = None
        own_walk = self._sent > 0.02 or now - self._own_walk_ts <= BACK_WINDOW_S
        too_close = hr is not None and hr >= BACK_HR
        if not too_close and self._radar is not None:
            try:
                radar = self._radar()
            except Exception:
                radar = None
            too_close = radar is not None and radar.distance is not None and radar.distance <= BACK_RADAR_M
        if not own_walk:
            self._back_from = None
        if not (own_walk and too_close):
            return 0.0
        if self._back_from is None:
            self._back_from = self.odometer
            self._news.append("her walk ended too close: one small step back")
        if self._back_from - self.odometer >= BACK_M:
            return 0.0
        return BACK_STICK

    def news(self) -> list[str]:
        """Lines for her console since the last call."""
        out, self._news = self._news, []
        return out


def walk_line(who, why: str, hr: float, known: float | None) -> str:
    """The console line for the moment her feet start moving toward someone."""
    return (f"[legs] walking toward person #{who if who is not None else '?'}: {why}; box fills {hr:.2f} of her view"
            + ("" if known is None else f", about {known:.1f} m away"))


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def for_avatar(avatar, head_yaw: Callable[[], float] | None = None) -> PersonalSpace | None:
    """Her PersonalSpace wired to what her avatar reports about itself (avatar_sense.AvatarSense):
    its real speed and, when it has them, its head sensors. None when switched off."""
    if not enabled():
        return None
    return PersonalSpace(speed=lambda: _number(avatar.get("VelocityMagnitude")),
                         radar=lambda: radar_ahead(avatar.get, head_yaw))


def eye_height(avatar, fallback: float = DEFAULT_EYE_M) -> float:
    """Her eye height above the floor: what VRChat reports for her avatar, else `fallback`."""
    value = _number(avatar.get("EyeHeightAsMeters")) if avatar is not None else None
    return value if value is not None and 0.3 <= value <= 3.0 else fallback


def make(speed: Callable[[], float | None] | None = None,
         radar: Callable[[], Ahead | None] | None = None) -> PersonalSpace | None:
    """Her PersonalSpace, or None when it is switched off (the stick is then never touched)."""
    return PersonalSpace(speed, radar) if enabled() else None
