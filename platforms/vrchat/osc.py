"""
VRChat OSC Controller — Chatbox + Autonomous Locomotion & Body Language.

Luna's VRChat (--profile=1) listens for OSC on 127.0.0.1:9002 (enable it in-game:
Action Menu -> Options -> OSC -> Enabled). No mods required. Port 9000 is the user's own VRChat
and is never the default here.

Supported native VRChat OSC endpoints used here:
    /chatbox/input          [text, True, notify]
    /chatbox/typing         bool
    /input/Vertical         float (-1.0 .. 1.0)   walk forward / backward
    /input/Horizontal       float (-1.0 .. 1.0)   strafe left / right
    /input/LookHorizontal   float (-1.0 .. 1.0)   turn left / right
    /input/Jump             int   (1 then 0)      jump
    /input/Run              int   (1 or 0)        sprint toggle
    /input/Voice            int   (1 or 0)        push-to-talk / mic toggle
    /avatar/parameters/*    any                   her face and fingers (face.py, hands.py)

Nothing here knows a particular avatar. Which parameter is her face and which are her hands comes
from platforms/vrchat/avatars/<avatar id>.json (see avatar_profile.py); on an avatar without such
a file she still walks, talks and poses, and simply sends no avatar parameters.
"""
import asyncio
import math
import os
import random
import re
import textwrap
import time

import logging

from pythonosc.udp_client import SimpleUDPClient
from platforms.vrchat import avatar_anims, emotes, eye_focus
from platforms.vrchat.avatar_profile import AvatarProfile, luna_params
from platforms.vrchat.face import Face, FaceMap
from platforms.vrchat.manga_marks import MarkMap, Marks
from platforms.vrchat.hands import HandMap, Hands
from platforms.vrchat.motion import HUG_STOP_HR, ramp_step
from platforms.vrchat.vr_tracker import VirtualVRPoseController

log = logging.getLogger("luna.osc")

LUNA_OSC_PORT = 9002         # her VRChat is started with --osc=9002:127.0.0.1:9003 (launcher.py)
USER_OSC_PORT = 9000         # VRChat's standard port = the user's own VRChat: never hers
CHATBOX_LIMIT = 144          # VRChat hard limit per chatbox message
PAGE_DELAY = 2.2             # VRChat rate-limits the chatbox; ~2s between pages is safe

# How long each 6-DOF pose is held (default 2.6 s)
POSE_SECONDS = {"dance": 5.5, "hug": 3.8, "high_five": 2.4, "flex": 2.8, "air_punch": 2.2,
                "squat_bounce": 2.4, "shrug_big": 2.2, "crouch": 3.4, "sit_floor": 6.0,
                "rps_ready": 15.0, "rps_rock": 6.0, "rps_paper": 6.0, "rps_scissors": 6.0}
# Rock-paper-scissors (rps.py; not action tags): her hand stays up after her line has ended, so that she is
# already listening while they look at it. Until showing_hand() is over nothing else relaxes it.
HAND_SHOWS = ("rps_ready", "rps_rock", "rps_paper", "rps_scissors")
# Newer whole-body moves (vr_tracker poses) that perform() simply waits out
NEW_BODY_MOVES = ("high_five", "flex", "air_punch", "squat_bounce", "shrug_big", "crouch", "sit_floor")

# Default gesture for an emotion when the LLM didn't pick an [action:x] (stationary, safe mid-sentence)
EMOTION_GESTURE = {
    "happy": ("clap", "cutesy_idle"),
    "excited": ("cheer", "air_punch", "squat_bounce"),
    "smug": ("stare_smug",),
    "teasing": ("point", "stare_smug", "shrug_big"),
    "annoyed": ("sassy_react",),
    "surprised": ("sassy_react",),
    "sad": ("cutesy_idle",),
    "soft": ("blush",),
    "curious": ("cutesy_idle",),
}


# Gestures made on the spot: the pose stream moves her arms (VR), her face and fingers come from
# her avatar file, and perform() waits this many seconds so two gestures never overlap.
GESTURE_SECONDS = {"wave": 2.4, "clap": 2.4, "point": 2.2, "cheer": 2.6, "dance": 5.2, "blush": 2.4,
                   "headpat": 2.2, "boop": 1.8, "sassy_react": 1.6, "stick": 2.2, "stare_smug": 0.4,
                   "cutesy_idle": 0.3, "finger_gun": 2.6, **dict.fromkeys(HAND_SHOWS, 0.3)}
# Fixed steps and turns: action -> (VRChatOSC method, its arguments)
FIXED_STEPS = {
    "walk_forward": ("move", dict(vertical=0.85, duration=1.6)),
    "walk_back": ("move", dict(vertical=-0.8, duration=1.3)),
    "strafe_left": ("move", dict(horizontal=-0.8, duration=1.1)),
    "strafe_right": ("move", dict(horizontal=0.8, duration=1.1)),
    "turn_left": ("turn", dict(speed=-0.65, duration=0.75)),
    "turn_right": ("turn", dict(speed=0.65, duration=0.75)),
    "spin": ("turn", dict(speed=0.95, duration=1.7)),
}


def _ease_scale(progress: float, duration: float) -> float:
    """Cosine/sine ease-in/ease-out envelope in [0.0, 1.0] for natural analog stick motion."""
    p = max(0.0, min(1.0, progress))
    if duration < 0.6:
        return math.sin(math.pi * p)
    if p < 0.25:
        return 0.5 * (1.0 - math.cos(math.pi * (p / 0.25)))
    if p > 0.75:
        return 0.5 * (1.0 - math.cos(math.pi * ((1.0 - p) / 0.25)))
    return 1.0


class _GatedClient:
    """OSC client that silently drops every message while the gate is closed (wrong-account guard)."""

    def __init__(self, client, is_open):
        self._client = client
        self._is_open = is_open

    def send_message(self, address, value):
        if self._is_open():
            self._client.send_message(address, value)


class VRChatOSC:
    # Class-level defaults so bare instances (tests build one with object.__new__) still work
    avatar_profile: AvatarProfile | None = None
    known_params: frozenset = frozenset()   # parameters her avatar file names: sent even if VRChat's list is stale
    face: Face | None = None
    hands: Hands | None = None
    anims: avatar_anims.AvatarAnims | None = None   # animations inside her avatar (avatar_anims.py)
    _show_until = 0.0   # her hand is held up for someone to see until then (HAND_SHOWS)
    walls = None        # wall_sense.WallSense: the wall rays on her avatar (a step into a wall becomes a turn)
    # personal_space.py: (forward stick, now, walking by sight) -> the forward stick she may push
    forward_gate = None

    def __init__(self, host: str | None = None, port: int | None = None, use_vr: bool = True):
        self.host = host or os.getenv("VRCHAT_OSC_HOST", "127.0.0.1")
        self.port = int(port or os.getenv("VRCHAT_OSC_PORT") or LUNA_OSC_PORT)
        if self.port == USER_OSC_PORT:
            print(f"[osc] WARNING: sending to port {USER_OSC_PORT}, which is YOUR OWN VRChat. "
                  f"Luna's is {LUNA_OSC_PORT}: set VRCHAT_OSC_PORT={LUNA_OSC_PORT} in .env.")
        self.use_vr = bool(use_vr)
        self.enabled = True  # False = wrong account logged in: send nothing at all
        self.client = _GatedClient(SimpleUDPClient(self.host, self.port), lambda: self.enabled)
        self._move_lock = asyncio.Lock()
        # Continuous drive (smooth following): target (forward, turn) the 30 Hz loop eases toward
        self._drive_target = (0.0, 0.0)
        self._drive_target_ts = 0.0
        self._drive_task = None
        # async (stop_hr) -> None, set by the VRChat agent: vision-guided walk up to the person
        self.approach_hook = None
        # name -> last time Luna set it herself, so AvatarSense ignores her own changes echoing back
        self.recent_self_sets: dict[str, float] = {}
        self.drive_state = (0.0, 0.0)  # current smoothed (forward, turn), for tests/telemetry
        self._last_eye_pitch = -1.5
        self._last_eye_yaw = 0.0
        self._last_eye_closed = 0.12
        # Her face and fingers (face.py, hands.py): moments that end by themselves in tick_look()
        self.face = Face(self.set_param)
        self.hands = Hands(self.set_param)
        self.marks = Marks(self.set_param)          # manga marks over her head (manga_marks.py)
        self.anims = avatar_anims.AvatarAnims(self.set_param, on_idle=self._idle_look)
        # What her avatar actually has (avatar_profile.py); None = unknown, send everything as before
        self.set_avatar(None)
        # 60 Hz 6-DOF Virtual VR Head + Left/Right Hands + Joystick stream (UDP 127.0.0.1:27015 -> driver_luna.dll).
        # Desktop mode has no driver listening, so the stream is not started there; the object still
        # keeps her speaking / emotion state for the rest of the code.
        self.vr_tracker = VirtualVRPoseController()
        if self.use_vr:
            self.vr_tracker.start()

    # ── Chatbox ────────────────────────────────────────────────────────────

    def typing(self, on: bool):
        """Shows / hides the '...' typing bubble above the avatar."""
        self.client.send_message("/chatbox/typing", bool(on))

    def send_chatbox(self, text: str, notify: bool = False):
        """Sends one message (already <= 144 chars) straight to the chatbox."""
        self.client.send_message("/chatbox/input", [text[:CHATBOX_LIMIT], True, bool(notify)])

    @staticmethod
    def paginate(text: str) -> list[str]:
        text = " ".join(text.split())
        if len(text) <= CHATBOX_LIMIT:
            return [text] if text else []
        chunks = textwrap.wrap(text, CHATBOX_LIMIT - 7, break_long_words=True)
        n = len(chunks)
        return [f"{c} ({i}/{n})" for i, c in enumerate(chunks, 1)]

    async def say(self, text: str):
        """Shows `text` in the chatbox, paging long replies."""
        pages = self.paginate(text)
        for i, page in enumerate(pages):
            self.send_chatbox(page)
            if i < len(pages) - 1:
                await asyncio.sleep(PAGE_DELAY)

    def clear(self):
        self.send_chatbox("")

    # ── Low-Level Locomotion (/input/*) ────────────────────────────────────

    # ── Continuous smooth drive (following people) ─────────────────────────

    DRIVE_HZ = 30.0
    DRIVE_ACCEL = 1.8     # forward stick units per second (gentle start/stop, no lurching)
    DRIVE_TURN_ACCEL = 2.6
    DRIVE_DECEL = 4.0     # slowing down is quicker than speeding up, so she doesn't coast past you
    DRIVE_STALE_S = 0.8   # no fresh target for this long -> ease to a stop (safety)

    def start_drive(self):
        """Starts the 30 Hz drive loop (call once from inside the running event loop)."""
        if self._drive_task is None:
            self._drive_task = asyncio.create_task(self._drive_loop())

    def set_drive(self, forward: float, turn: float = 0.0):
        """Desired walking speed/turn; must be refreshed (each perception tick) or it decays to zero."""
        self._drive_target = (float(max(-1.0, min(1.0, forward))), float(max(-1.0, min(1.0, turn))))
        self._drive_target_ts = time.monotonic()

    def stop_drive(self):
        self._drive_target = (0.0, 0.0)
        self._drive_target_ts = time.monotonic()

    def _gated(self, forward: float, by_sight: bool) -> float:
        """The last check on her forward stick (she stops in front of people); untouched when not wired."""
        gate = self.forward_gate
        if gate is None:
            return forward
        try:
            return float(gate(forward, time.time(), by_sight))
        except Exception:
            log.debug("forward gate failed", exc_info=True)
            return forward

    def _send_drive(self, forward: float, turn: float):
        if self.use_vr:
            self.vr_tracker.set_locomotion(strafe=0.0, forward=forward, turn=turn)
        self.client.send_message("/input/Vertical", float(forward))
        self.client.send_message("/input/LookHorizontal", float(turn))

    async def _drive_loop(self):
        cur_f = cur_t = 0.0
        active = False
        dt = 1.0 / self.DRIVE_HZ
        while True:
            await asyncio.sleep(dt)
            if self._move_lock.locked():
                # A discrete move (turn_left, wave + step, ...) owns the sticks right now
                cur_f = cur_t = 0.0
                active = False
                self.drive_state = (0.0, 0.0)
                continue
            tf, tt = self._drive_target
            if time.monotonic() - self._drive_target_ts > self.DRIVE_STALE_S:
                tf = tt = 0.0
            tf = self._gated(tf, True)
            cur_f = ramp_step(cur_f, tf, dt, self.DRIVE_ACCEL, self.DRIVE_DECEL)
            cur_t = ramp_step(cur_t, tt, dt, self.DRIVE_TURN_ACCEL, self.DRIVE_TURN_ACCEL * 1.5)
            moving = abs(cur_f) > 0.02 or abs(cur_t) > 0.02
            if moving:
                self._send_drive(cur_f, cur_t)
                active = True
            elif active:
                cur_f = cur_t = 0.0
                self._send_drive(0.0, 0.0)  # land exactly on zero once, then stay quiet
                active = False
            self.drive_state = (cur_f, cur_t)

    def set_enabled(self, enabled: bool):
        """Open/close the output gate. Closing first stops all movement so nothing is left held down."""
        if not enabled and self.enabled:
            self.stop_all()
            self.typing(False)
            self.enabled = False
            self.vr_tracker.paused = True
        elif enabled and not self.enabled:
            self.enabled = True
            self.vr_tracker.paused = False

    def stop_all(self):
        """Immediately zeroes all movement axes and buttons so the avatar never gets stuck walking."""
        self.stop_drive()
        self.vr_tracker.reset_locomotion()
        for addr in ("/input/Vertical", "/input/Horizontal", "/input/LookHorizontal"):
            self.client.send_message(addr, 0.0)
        for addr in (
            "/input/MoveForward", "/input/MoveBackward",
            "/input/MoveLeft", "/input/MoveRight",
            "/input/LookLeft", "/input/LookRight",
            "/input/Jump", "/input/Run",
        ):
            self.client.send_message(addr, 0)

    async def _ramp_axes(
        self,
        axes: list[tuple[str, float]],
        duration: float,
        run: bool = False,
        buttons: list[str] | None = None,
    ):
        """Streams ~40 Hz cosine-eased locomotion via native SteamVR Oculus Touch sticks (VR) or OSC (Desktop)."""
        dur = max(0.05, float(duration))
        btns = list(buttons or [])
        blocked = False                 # personal_space.py has cut this step short
        async with self._move_lock:
            try:
                # The smooth drive (following) may be mid-walk, and it goes silent while a discrete move
                # holds the lock. VRChat keeps moving on the last axis value it was sent, so let go of
                # the drive's sticks here: a turn used to leave /input/Vertical held and she walked on.
                mine = {addr for addr, _ in axes}
                for addr in ("/input/Vertical", "/input/LookHorizontal"):
                    if addr not in mine:
                        self.client.send_message(addr, 0.0)
                if run:
                    self.client.send_message("/input/Run", 1)
                for btn in btns:
                    self.client.send_message(btn, 1)
                t0 = time.monotonic()
                while True:
                    elapsed = time.monotonic() - t0
                    if elapsed >= dur:
                        break
                    scale = _ease_scale(elapsed / dur, dur)
                    if "/input/MoveForward" in btns or blocked:
                        # A blind step forward is checked too; the digital button walks her on its own
                        stop = self._gated(1.0, False) <= 0.0       # the button is a full stick
                        if stop != blocked:
                            blocked = stop
                            self.client.send_message("/input/MoveForward", 0 if blocked else 1)
                            btns = [b for b in btns if b != "/input/MoveForward"] if blocked else btns + ["/input/MoveForward"]
                        if blocked:
                            scale = 0.0
                    if self.use_vr:
                        strafe = 0.0
                        forward = 0.0
                        turn = 0.0
                        for addr, target in axes:
                            val = float(target * scale)
                            if addr == "/input/Horizontal":
                                strafe = val
                            elif addr == "/input/Vertical":
                                forward = val
                            elif addr == "/input/LookHorizontal":
                                turn = val
                        self.vr_tracker.set_locomotion(strafe=strafe, forward=forward, turn=turn)
                    # Always send OSC analog axes + digital buttons so movement works in every VRChat input mode
                    for addr, target in axes:
                        self.client.send_message(addr, float(target * scale))
                    await asyncio.sleep(min(0.025, dur - elapsed))
            finally:
                if "/input/MoveForward" in btns or blocked:
                    self._gated(0.0, False)             # the step is over
                if self.use_vr:
                    self.vr_tracker.reset_locomotion()
                for addr, _ in axes:
                    self.client.send_message(addr, 0.0)
                for btn in btns:
                    self.client.send_message(btn, 0)
                if run:
                    self.client.send_message("/input/Run", 0)

    async def move(self, vertical: float = 0.0, horizontal: float = 0.0, duration: float = 1.0, run: bool = False):
        """Walks/strafes cleanly using native VR thumbsticks + OSC analog axes + digital buttons."""
        axes: list[tuple[str, float]] = []
        buttons: list[str] = []
        if vertical:
            v = float(max(-1.0, min(1.0, vertical)))
            axes.append(("/input/Vertical", v))
            buttons.append("/input/MoveForward" if v > 0 else "/input/MoveBackward")
        if horizontal:
            h = float(max(-1.0, min(1.0, horizontal)))
            axes.append(("/input/Horizontal", h))
            buttons.append("/input/MoveRight" if h > 0 else "/input/MoveLeft")
        if not axes:
            return
        await self._ramp_axes(axes, duration, run=run, buttons=buttons)

    async def turn(self, speed: float = 0.5, duration: float = 0.6):
        """Turns smoothly left (negative speed) or right (positive speed) for `duration` seconds."""
        s = float(max(-1.0, min(1.0, speed)))
        if s == 0.0:
            return
        btn = "/input/LookRight" if s > 0 else "/input/LookLeft"
        await self._ramp_axes([("/input/LookHorizontal", s)], duration, buttons=[btn])

    async def jump(self):
        """Taps the jump input (both native Oculus Touch 'A' button and OSC /input/Jump)."""
        if self.use_vr:
            self.vr_tracker.set_locomotion(jump=True)
        self.client.send_message("/input/Jump", 1)
        await asyncio.sleep(0.15)
        if self.use_vr:
            self.vr_tracker.set_locomotion(jump=False)
        self.client.send_message("/input/Jump", 0)

    # ── Avatar parameters: her face and fingers ────────────────────────────

    def set_avatar(self, profile: AvatarProfile | None, data: dict | None = None):
        """Switch to a new avatar. profile = VRChat's parameter list for it (None = unknown avatar:
        send everything); data = our own notes on it (avatar_profile.load_avatar_data; None = no
        face, finger or touch control on this avatar)."""
        self.avatar_profile = profile
        self.skipped_params: set[str] = set()
        self.known_params = frozenset(luna_params(data)[0])
        if self.face is not None:
            self.face.use(FaceMap.from_data(data))
        if self.hands is not None:
            self.hands.use(HandMap.from_data(data))
        marks = getattr(self, "marks", None)        # not there on a body built without __init__ (tests)
        if marks is not None:
            marks.use(MarkMap.from_data(data))
        if self.anims is not None:
            amap = avatar_anims.for_avatar(data, profile.avatar_id) if profile is not None else None
            self.anims.use(amap, amap is not None and profile.has(amap.param))

    def set_param(self, name: str, value):
        """Drives an avatar parameter (her face, a hand shape, ...)."""
        prof = self.avatar_profile
        if prof is not None:
            if prof.has(name):
                value = prof.coerce(name, value)
            elif name not in self.known_params:
                if name not in self.skipped_params:
                    self.skipped_params.add(name)
                    log.info("Avatar '%s' has no settable parameter '%s'; skipping it", prof.name, name)
                return
            # else: her avatar file names it, so VRChat's saved list is merely stale
            # (avatar_profile.ConfigWatch tells the owner): keep sending, it works once renewed
        self.recent_self_sets[name] = time.time()
        self.client.send_message(f"/avatar/parameters/{name}", value)

    def set_eyes(self, pitch: float = 0.0, yaw: float = 0.0, closed: float = 0.14, dist: float | None = None):
        """
        Drives VRChat native OSC eye tracking so her eyes lock onto you smoothly.
        pitch/yaw in degrees (-25..25), closed in [0.0..1.0]. dist: metres to the person she looks
        at, for eyes that focus on them (eye_focus.py; only used with VRCHAT_EYE_FOCUS on).
        """
        self._last_eye_pitch = float(pitch)
        self._last_eye_yaw = float(yaw)
        self._last_eye_closed = float(max(0.0, min(1.0, closed)))
        self.client.send_message(*eye_focus.message(self._last_eye_pitch, self._last_eye_yaw, dist))
        self.client.send_message("/tracking/eye/EyesClosedAmount", self._last_eye_closed)

    def apply_emotion_face(self, emotion: str | None, hold_s: float | None = None, force: bool = False):
        """Shows the face for one of Luna's emotions for a few seconds (a moment, not a mask: see
        face.py). force = show it even if the same emotion was just shown (touch reactions)."""
        if self.face is not None:
            self.face.show(emotion, hold_s=hold_s, force=force)
        marks = getattr(self, "marks", None)
        if marks is not None:
            marks.feel(emotion)             # a manga mark over her head, now and then
        if self.anims is not None:
            self.anims.feel(emotion)        # some talking gestures belong to a mood

    def apply_touch_face(self, names, hold_s: float | None = None) -> bool:
        """The face her avatar file names for a touch (face "actions": "touch_headpat", "touch_cheek_l", ...): the
        first of `names` it has, for hold_s, also while she talks. False = it names none of them (touch.py then
        shows the touch's emotion instead). A touch with a manga mark of its own (a slap) shows that too."""
        marks = getattr(self, "marks", None)
        if marks is not None:
            any(marks.gesture(n) for n in names)
        if self.face is None:
            return False
        return any(self.face.gesture(n, hold_s=hold_s, firm=True) for n in names)

    def _idle_look(self, idle, on: bool = True):
        """One of her idles (or a fidget of its quiet moments) is on: the face her avatar file names for it,
        if it names one (face "actions", e.g. "smug_idle"). on=False: it ended, and a face it brought goes with it.
        avatar_anims decides when (VRCHAT_IDLE_FACE=false turns it off)."""
        if self.face is None:
            return
        if on:
            self.face.gesture(idle.name, hold_s=avatar_anims.IDLE_FACE_S)
        else:
            self.face.drop(idle.name)

    def settle_look(self):
        """She stopped talking: her face goes back to normal after a short linger, hands relax."""
        if self.face is not None:
            self.face.release()
        if self.hands is not None and not self.showing_hand():
            self.hands.relax()

    def showing_hand(self) -> bool:
        return time.monotonic() < self._show_until

    def lower_hand(self):
        """Puts a hand that is held up down again now (HAND_SHOWS)."""
        if self.showing_hand():
            self._show_until = 0.0
            self.vr_tracker.trigger_pose("cutesy_idle", duration=0.5)
            if self.hands is not None:
                self.hands.relax()

    def tick_look(self, calm: bool = True):
        """Call a few times a second (life_loop): ends face moments and hand shapes whose time is
        up, and gives her fingers a little idle life while she is calm."""
        if self.face is not None:
            self.face.tick()
        marks = getattr(self, "marks", None)
        if marks is not None:
            marks.tick()
        if self.hands is not None:
            self.hands.tick(calm=calm)
        if self.anims is not None and not self.showing_hand():      # her avatar idle would take the arm back
            self.anims.tick(calm=calm, moving=self._stepping())

    def _stepping(self) -> bool:
        """Her legs are taking her somewhere. Turning on the spot to face someone is not that: her
        avatar idle stays on through it (it used to end at every small turn)."""
        forward, _turn = getattr(self, "drive_state", (0.0, 0.0))
        lock = getattr(self, "_move_lock", None)
        return abs(forward) > 0.02 or bool(lock is not None and lock.locked())

    def _walking(self) -> bool:
        forward, turn = getattr(self, "drive_state", (0.0, 0.0))
        lock = getattr(self, "_move_lock", None)
        return abs(forward) > 0.02 or abs(turn) > 0.02 or bool(lock is not None and lock.locked())

    @staticmethod
    def gesture_for_emotion(emotion: str | None) -> str | None:
        options = EMOTION_GESTURE.get((emotion or "").lower())
        return random.choice(options) if options else None

    # ── High-Level Expressive Actions & Autonomous Body Language ───────────

    async def perform(self, action: str):
        """Executes a named physical behavior: locomotion step, 6-DOF VR arm/head pose, jump."""
        self._show_until = 0.0
        marks = getattr(self, "marks", None)
        if marks is not None:
            marks.gesture(action)           # a gesture with a manga mark of its own (her dance: a music note)
        # An animation inside her avatar for this action (avatar_anims.py): her whole body plays it,
        # and the streamed pose and finger shape below are not sent on top of it
        anim_s = self.anims.start(action, moving=self._walking()) if self.anims is not None else None
        if anim_s is not None:
            firm = emotes.own_face(action)      # a giggle, a pout, the cinema pose: their face is part of them
            if self.face is not None and (firm or not self.vr_tracker.speaking):
                self.face.gesture(action, hold_s=anim_s, firm=firm)   # its face, for as long as the animation plays
            await asyncio.sleep(anim_s)
            self.anims.finish(action)
            return
        walls = self.walls
        if walls is not None and action in ("walk_forward", "curious_approach", "wander_step"):
            away = walls.turn_instead(time.time())      # a wall or an edge right in front of her (VRCHAT_WALLS)
            if away:
                from platforms.vrchat import turn_size
                side = 1.0 if away > 0 else -1.0
                await self.turn(*turn_size.pulse(away, (0.55 * side, 0.5)))
                return
        # Trigger matching 6-DOF VR Head & Hand pose in driver_luna.dll (if running in VR mode)
        pose_dur = POSE_SECONDS.get(action, 2.6)
        if self.vr_tracker.speaking and action in self.vr_tracker.HOLD_POSES:
            # Hands-on-hips / cheek-cover poses last as long as she talks (ended by end_hold_pose)
            pose_dur = 60.0
        if action != "hug":  # the hug pose starts once she has walked up to you
            self.vr_tracker.trigger_pose(action, duration=pose_dur)
            self._look_for(action, pose_dur)
        if action in HAND_SHOWS:
            self._show_until = time.monotonic() + pose_dur

        if action == "stop":
            self.stop_all()

        elif action in GESTURE_SECONDS:
            await asyncio.sleep(GESTURE_SECONDS[action])

        elif action in FIXED_STEPS:
            method, kwargs = FIXED_STEPS[action]
            await getattr(self, method)(**kwargs)

        elif action in NEW_BODY_MOVES:
            # 6-DOF body moves (vr_tracker poses). Desktop mode has no arms/head to pose.
            if self.use_vr:
                await asyncio.sleep(pose_dur - 0.2)
            elif action == "squat_bounce":
                await self.jump()
            else:
                await asyncio.sleep(min(pose_dur, 2.4))

        elif action == "hug":
            # Walks in close to you and raises her 6-DOF VR arms for a hug
            if self.approach_hook is not None:
                # Walks up to you using her eyes and stops at hug distance (stays put if you're not visible)
                await self.approach_hook(HUG_STOP_HR)
            else:
                await self.move(vertical=0.6, duration=0.5)  # no vision: a short, careful step
            self.vr_tracker.trigger_pose("hug", duration=pose_dur)
            self._look_for("hug", pose_dur)
            await asyncio.sleep(2.6)

        elif action == "jump":
            await self.jump()

        elif action == "happy_hop":
            await self.jump()
            await asyncio.sleep(0.45)
            await self.jump()

        elif action == "look_around":
            # Curious glance left then right (or right then left)
            from platforms.vrchat import turn_size      # a glance of 30-50 degrees and back to where she was
            direction = random.choice([-1.0, 1.0])
            glance = random.uniform(30.0, 50.0) * direction
            await self.turn(*turn_size.pulse(glance, (0.45 * direction, random.uniform(0.35, 0.65))))
            await asyncio.sleep(random.uniform(0.4, 0.9))
            await self.turn(*turn_size.pulse(-glance, (-0.45 * direction, random.uniform(0.4, 0.75))))

        elif action == "wander_step":
            # Casual autonomous stroll: turn toward a new angle, walk a few steps
            from platforms.vrchat import turn_size      # a new heading 30-90 degrees off, not half a circle
            turn_dir = (walls.wander_side(time.time()) if walls is not None else 0.0) or random.choice([-1.0, 1.0])   # toward open space
            await self.turn(*turn_size.pulse(random.uniform(30.0, 90.0) * turn_dir, (0.55 * turn_dir, random.uniform(0.35, 0.9))))
            await asyncio.sleep(0.15)
            await self.move(vertical=0.75, duration=random.uniform(0.9, 1.8))

        elif action == "curious_approach":
            await self.move(vertical=0.7, duration=random.uniform(0.7, 1.2))

        elif action == "step_back":
            await self.move(vertical=-0.7, duration=random.uniform(0.6, 1.1))

    def _look_for(self, action: str, pose_dur: float):
        """Fingers for a gesture, for as long as its pose lasts, and its face when she is not
        talking (while she talks, the sentence's emotion decides her face)."""
        if self.hands is not None:
            self.hands.start(action, hold_s=pose_dur)
        if self.face is not None and not self.vr_tracker.speaking:
            self.face.gesture(action)

    @staticmethod
    def pick_reaction_for_reply(reply_text: str) -> str:
        """
        Chooses a natural, stationary gesture/expression while talking so she keeps staring
        right at you instead of turning away mid-sentence.
        """
        low = reply_text.lower()
        if any(w in low for w in ("hi ", "hey", "hello", "welcome", "nice to meet", "sup", "wave", "bye", "see ya")):
            return "wave"
        if any(w in low for w in ("haha", "lol", "yay", "hype", "lets go", "let's go", "awesome", "love", "congrats", "nice", "gold star", "bare minimum")):
            return random.choice(["clap", "cheer", "stare_smug"])
        if any(w in low for w in ("dance", "vibe", "music", "groove", "party", "watch and learn")):
            return "dance"
        if any(w in low for w in ("hug", "cuddle", "come here", "three seconds")):
            return "hug"
        if any(w in low for w in ("stick", "bonk", "weapon", "hit", "poke")):
            return "stick"
        if any(w in low for w in ("excuse", "rude", "what?", "who?", "fault", "blame", "shut", "unplug", "npc")):
            return random.choice(["sassy_react", "point", "stare_smug"])
        if any(w in low for w in ("you", "your", "that", "there", "look at", "check out", "point")):
            return random.choice(["point", "stare_smug", "sassy_react"])
        if any(w in low for w in ("cute", "blush", "flatter", "sweet", "aw", "shy", "pretty", "headpat")):
            return "blush"
        return random.choice(["stare_smug", "stare_smug", "cutesy_idle", "point", "sassy_react"])


def detect_movement_request(text: str) -> tuple[str | None, str | None]:
    """
    Lightweight check if someone asked Luna to move, emote with her hands, or change autonomy mode.
    Returns (mode_change, action):
        mode_change: 'roam' | 'chill' | None
        action:      action name for VRChatOSC.perform() | None
    """
    low = text.lower().strip()
    from platforms.vrchat import stop_phrases   # "stop" means stop; "don't follow me" is not "follow"
    if stop_phrases.enabled():
        stop, low = stop_phrases.read(low)
        if stop:
            return (stop, "stop")

    # Autonomy mode switches (controllable by voice or chatbox in-game!)
    if re.search(
        r"\b(chill|chill out|chill here|chill with me|stay here|stay put|stay with me|"
        r"hang out here|stop moving|stop walking|stop wandering|stop roaming|"
        r"don'?t wander|don'?t move|hold still|wait here|just talk)\b",
        low,
    ):
        return ("chill", "stop")
    if re.search(
        r"\b(follow|follow me|come with me|walk with me|stay behind me|come here|come to me|let'?s go)\b",
        low,
    ):
        return ("follow", None)
    if re.search(
        r"\b(roam|wander|explore|walk around|move around|do what you want|be free|"
        r"you'?re free|go explore|have freedom)\b",
        low,
    ):
        return ("roam", "wander_step")

    # Gestures she can make on request
    if re.search(r"\b(wave|say hi|raise your hand|use your hand)\b", low):
        return (None, "wave")
    if re.search(r"\b(clap|applaud)\b", low):
        return (None, "clap")
    if re.search(r"\b(point|point at)\b", low):
        return (None, "point")
    if re.search(r"\b(cheer|hands up|arms up|celebrate)\b", low):
        return (None, "cheer")
    if re.search(r"\b(dance|boogie|bust a move)\b", low):
        return (None, "dance")
    if re.search(r"\b(blush|you'?re cute|so cute|pretty)\b", low):
        return (None, "blush")
    if re.search(r"\b(headpat|pat your head|good girl)\b", low):
        return (None, "headpat")
    if re.search(r"\b(hug|hug me|give me a hug|cuddle|hold me|come hug)\b", low):
        return (None, "hug")
    if re.search(r"\b(boop|poke your nose)\b", low):
        return (None, "boop")
    if re.search(r"\b(stick|sticc|bonk|pull out your stick)\b", low):
        return (None, "stick")

    # Direct physical locomotion requests
    if re.search(r"\b(walk forward|step forward|closer)\b", low):
        return (None, "walk_forward")
    if re.search(r"\b(back up|step back|move back|go back)\b", low):
        return (None, "walk_back")
    if re.search(r"\b(turn left|look left)\b", low):
        return (None, "turn_left")
    if re.search(r"\b(turn right|look right)\b", low):
        return (None, "turn_right")
    if re.search(r"\b(strafe left|move left|step left)\b", low):
        return (None, "strafe_left")
    if re.search(r"\b(strafe right|move right|step right)\b", low):
        return (None, "strafe_right")
    if re.search(r"\b(spin|twirl|turn around|do a 360)\b", low):
        return (None, "spin")
    if re.search(r"\b(jump|hop|bounce)\b", low):
        return (None, "happy_hop")
    if re.search(r"\b(look around)\b", low):
        return (None, "look_around")

    return (None, None)
