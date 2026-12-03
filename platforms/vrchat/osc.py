"""
VRChat OSC Controller — Chatbox + Autonomous Locomotion & Body Language.

VRChat listens for OSC on 127.0.0.1:9000 (enable it in-game:
Action Menu -> Options -> OSC -> Enabled). No mods required.

Supported native VRChat OSC endpoints used here:
    /chatbox/input          [text, True, notify]
    /chatbox/typing         bool
    /input/Vertical         float (-1.0 .. 1.0)   walk forward / backward
    /input/Horizontal       float (-1.0 .. 1.0)   strafe left / right
    /input/LookHorizontal   float (-1.0 .. 1.0)   turn left / right
    /input/Jump             int   (1 then 0)      jump
    /input/Run              int   (1 or 0)        sprint toggle
    /input/Voice            int   (1 or 0)        push-to-talk / mic toggle
    /avatar/parameters/*    any                   custom avatar emotes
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
from platforms.vrchat.avatar_profile import AvatarMapping, AvatarProfile
from platforms.vrchat.motion import HUG_STOP_HR, ramp_step
from platforms.vrchat.vr_tracker import VirtualVRPoseController

log = logging.getLogger("luna.osc")

CHATBOX_LIMIT = 144          # VRChat hard limit per chatbox message
PAGE_DELAY = 2.2             # VRChat rate-limits the chatbox; ~2s between pages is safe

# Luna's [emo:x] -> Colibri Blind face parameters (apply_cutesy_smug_face kwargs).
# Emotion indices follow how existing gestures use them: 1 relaxed/smug, 2 joyful, 3 bashful,
# 4 playful, 5 shocked/sassy. Tune here if a face looks off on the avatar.
EMOTION_FACE = {
    "neutral":   dict(blush=0.35, happy=True,  sleepy_smug=False, emotion_idx=1),
    "happy":     dict(blush=0.45, happy=True,  sleepy_smug=False, emotion_idx=2),
    "excited":   dict(blush=0.55, happy=True,  sleepy_smug=False, emotion_idx=2, exp_mod_r=True),
    "smug":      dict(blush=0.42, happy=True,  sleepy_smug=True,  emotion_idx=1),
    "teasing":   dict(blush=0.50, happy=True,  sleepy_smug=True,  emotion_idx=4, exp_mod_r=True),
    "annoyed":   dict(blush=0.20, happy=False, sleepy_smug=True,  emotion_idx=5, exp_mod_l=False, exp_mod_r=True),
    "surprised": dict(blush=0.30, happy=False, sleepy_smug=False, emotion_idx=5),
    "sad":       dict(blush=0.15, happy=False, sleepy_smug=True,  emotion_idx=1, exp_mod_l=False),
    "soft":      dict(blush=0.80, happy=True,  sleepy_smug=True,  emotion_idx=3),
    "curious":   dict(blush=0.35, happy=True,  sleepy_smug=False, emotion_idx=1, exp_mod_r=True),
}

# How long each 6-DOF pose is held (default 2.6 s)
POSE_SECONDS = {"dance": 5.5, "hug": 3.8, "calibrate": 4.0, "kick": 1.2, "stomp": 1.8, "tap_foot": 2.4, "high_five": 2.4, "flex": 2.8, "air_punch": 2.2,
                "squat_bounce": 2.4, "shrug_big": 2.2, "crouch": 3.4, "sit_floor": 6.0}
# Desktop mode has no arms/head to pose, so actions fall back to VRChat's built-in emotes:
# VRCEmote 1 wave, 2 clap, 3 point, 4 cheer, 5 dance, 6 backflip, 7 sad kick, 8 die.
# A per-avatar data/avatars/<id>.json "emotes" block overrides these (avatar_profile.AvatarMapping).
DESKTOP_EMOTE = {"wave": 1, "clap": 2, "point": 3, "cheer": 4, "dance": 5, "backflip": 6, "sad_kick": 7,
                 "play_dead": 8, "high_five": 1, "flex": 4, "air_punch": 4, "kick": 7, "stomp": 7, "tap_foot": 7,
                 "hug": 4, "blush": 7, "stick": 3}
# Newer whole-body moves -> the face she makes while doing them
NEW_BODY_MOVES = {
    "high_five":    dict(blush=0.50, happy=True, emotion_idx=2),
    "flex":         dict(blush=0.45, happy=True, sleepy_smug=True, emotion_idx=1),
    "air_punch":    dict(blush=0.55, happy=True, emotion_idx=2, exp_mod_r=True),
    "squat_bounce": dict(blush=0.55, happy=True, emotion_idx=2),
    "shrug_big":    dict(blush=0.35, happy=True, sleepy_smug=True, emotion_idx=4),
    "crouch":       dict(blush=0.40, happy=True, emotion_idx=1),
    "sit_floor":    dict(blush=0.40, happy=True, sleepy_smug=True, emotion_idx=1),
}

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
    avatar_mapping = AvatarMapping()

    def __init__(self, host: str | None = None, port: int | None = None, use_vr: bool = True):
        self.host = host or os.getenv("VRCHAT_OSC_HOST", "127.0.0.1")
        self.port = int(port or os.getenv("VRCHAT_OSC_PORT", "9000"))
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
        self.current_emotion = "smug"  # face to return to after a gesture (smug = her resting look)
        # What her avatar actually has (avatar_profile.py); None = unknown, send everything as before
        self.set_avatar(None)
        # 60 Hz 6-DOF Virtual VR Head + Left/Right Hands + Joystick streamer (UDP 127.0.0.1:27015 -> driver_luna.dll)
        self.vr_tracker = VirtualVRPoseController()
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
        self.set_param("VRCEmote", 0)
        self.set_param("DoingEmote", False)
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
        btns = buttons or []
        async with self._move_lock:
            try:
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
        # Clear any active full-body emote before moving so her legs are never locked in place
        self.set_param("VRCEmote", 0)
        self.set_param("DoingEmote", False)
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

    async def steer_walk(
        self,
        vertical: float = 0.0,
        horizontal: float = 0.0,
        turn: float = 0.0,
        duration: float = 0.45,
        run: bool = False,
    ):
        """
        Walks AND smoothly steers/curves at the same time (left stick + right stick simultaneously),
        so Luna can naturally curve around and follow a moving player instead of only walking straight.
        """
        self.set_param("VRCEmote", 0)
        self.set_param("DoingEmote", False)
        axes: list[tuple[str, float]] = []
        buttons: list[str] = []
        if abs(vertical) > 0.02:
            v = float(max(-1.0, min(1.0, vertical)))
            axes.append(("/input/Vertical", v))
            buttons.append("/input/MoveForward" if v > 0 else "/input/MoveBackward")
        if abs(horizontal) > 0.02:
            h = float(max(-1.0, min(1.0, horizontal)))
            axes.append(("/input/Horizontal", h))
            buttons.append("/input/MoveRight" if h > 0 else "/input/MoveLeft")
        if abs(turn) > 0.02:
            t = float(max(-1.0, min(1.0, turn)))
            axes.append(("/input/LookHorizontal", t))
            buttons.append("/input/LookRight" if t > 0 else "/input/LookLeft")
        if not axes:
            return
        await self._ramp_axes(axes, duration, run=run, buttons=buttons)

    async def jump(self):
        """Taps the jump input (both native Oculus Touch 'A' button and OSC /input/Jump)."""
        if self.use_vr:
            self.vr_tracker.set_locomotion(jump=True)
        self.client.send_message("/input/Jump", 1)
        await asyncio.sleep(0.15)
        if self.use_vr:
            self.vr_tracker.set_locomotion(jump=False)
        self.client.send_message("/input/Jump", 0)

    # ── Avatar parameters, Hand Emotes & Cutesy-Smug Facial Expressions ────

    def set_avatar(self, profile: AvatarProfile | None, mapping: AvatarMapping | None = None):
        """Switch to a new avatar's parameter list (None = unknown avatar: send everything)."""
        self.avatar_profile = profile
        self.avatar_mapping = mapping or AvatarMapping()
        self.skipped_params: set[str] = set()

    def set_param(self, name: str, value):
        """Drives an avatar parameter, e.g. VRCEmote or custom gesture toggle."""
        prof = self.avatar_profile
        if prof is not None:
            if not prof.has(name):
                if name not in self.skipped_params:
                    self.skipped_params.add(name)
                    log.info("Avatar '%s' has no settable parameter '%s'; skipping it", prof.name, name)
                return
            value = prof.coerce(name, value)
        self.recent_self_sets[name] = time.time()
        self.client.send_message(f"/avatar/parameters/{name}", value)

    def desktop_emote(self, action: str) -> int | None:
        """VRCEmote id for an action in desktop mode (per-avatar mapping first), or None."""
        return self.avatar_mapping.emotes.get(action, DESKTOP_EMOTE.get(action))

    def set_eyes(self, pitch: float = 0.0, yaw: float = 0.0, closed: float = 0.14):
        """
        Drives VRChat native OSC eye tracking so her eyes lock onto you smoothly.
        pitch/yaw in degrees (-25..25), closed in [0.0..1.0].
        """
        self._last_eye_pitch = float(pitch)
        self._last_eye_yaw = float(yaw)
        self._last_eye_closed = float(max(0.0, min(1.0, closed)))
        self.client.send_message(
            "/tracking/eye/LeftRightPitchYaw",
            [self._last_eye_pitch, self._last_eye_yaw, self._last_eye_pitch, self._last_eye_yaw],
        )
        self.client.send_message("/tracking/eye/EyesClosedAmount", self._last_eye_closed)

    def apply_cutesy_smug_face(
        self,
        blush: float = 0.35,
        happy: bool = True,
        sleepy_smug: bool = False,
        emotion_idx: int = 1,
        exp_mod_l: bool = True,
        exp_mod_r: bool = False,
    ):
        """
        Applies a steady, natural facial expression to Luna's 'Colibri Blind' avatar
        without snapping her eye gaze back to center.
        """
        b_val = float(max(0.0, min(1.0, blush)))
        self.set_param("BlushLock", b_val > 0.05)
        self.set_param("Blush", b_val)
        self.set_param("Happy", bool(happy))
        self.set_param("Sleepy", bool(sleepy_smug))
        self.set_param("BlinkEnabled", True)
        self.set_param("ExpModL", bool(exp_mod_l))
        self.set_param("ExpModR", bool(exp_mod_r))
        self.set_param("Emotion", int(emotion_idx))
        self.set_param("VRCFaceBlendH", 0.50 if happy else -0.35)
        self.set_param("VRCFaceBlendV", 0.20 if sleepy_smug else 0.0)

    def apply_emotion_face(self, emotion: str | None):
        """Sets the avatar face for one of Luna's emotions and remembers it as the face to return to."""
        emo = (emotion or "neutral").lower()
        known = emo in EMOTION_FACE or emo in self.avatar_mapping.faces
        self.current_emotion = emo if known else "neutral"
        self._apply_face_for(self.current_emotion, fallback="neutral")

    def restore_face(self):
        """Back to the current emotion's face (used when a gesture's own expression finishes)."""
        self._apply_face_for(self.current_emotion, fallback="smug")

    def _apply_face_for(self, emo: str, fallback: str):
        custom = self.avatar_mapping.faces.get(emo)
        if custom:  # this avatar has its own face parameters (data/avatars/<id>.json)
            for name, value in custom.items():
                self.set_param(name, value)
            return
        self.apply_cutesy_smug_face(**EMOTION_FACE.get(emo, EMOTION_FACE[fallback]))

    @staticmethod
    def gesture_for_emotion(emotion: str | None) -> str | None:
        options = EMOTION_GESTURE.get((emotion or "").lower())
        return random.choice(options) if options else None

    async def trigger_colibri_blink(self):
        """Natural eyelid blink that preserves Luna's current eye gaze direction."""
        p, y, prev_c = self._last_eye_pitch, self._last_eye_yaw, self._last_eye_closed
        self.set_param("Blink", True)
        self.set_eyes(pitch=p, yaw=y, closed=0.90)
        await asyncio.sleep(0.13)
        self.set_param("Blink", False)
        self.set_eyes(pitch=p, yaw=y, closed=prev_c)

    async def lock_gaze_on_offset(self, offset: float, offset_y: float = 0.0):
        """
        Calm Eye -> Head -> Body gaze tracking toward (offset_x, offset_y):
        Moves Luna's eyes and 3D VR head/neck first, and only gently rotates her
        body when someone is clearly off-center (> 0.34), preventing erratic twitching.
        """
        eye_pitch = float(max(-14.0, min(16.0, -offset_y * 12.0)))
        eye_yaw = float(max(-18.0, min(18.0, offset * 15.0)))
        self.vr_tracker.set_gaze_target(offset, offset_y)
        self.set_eyes(pitch=eye_pitch, yaw=eye_yaw, closed=0.12)
        if abs(offset) > 0.34:
            speed = 0.42 if offset > 0 else -0.42
            dur = min(0.45, max(0.16, (abs(offset) - 0.18) * 0.42))
            await self.turn(speed=speed, duration=dur)
            # Keep smooth residual neck + eye lead toward target
            self.vr_tracker.set_gaze_target(offset * 0.30, offset_y)
            self.set_eyes(pitch=eye_pitch, yaw=float(offset * 5.0), closed=0.12)

    async def emote(self, emote_id: int, duration: float = 2.8, happy: bool = True, blush: float = 0.45, emotion_idx: int = 1):
        """
        Triggers a standard VRChat SDK3 hand/body emote (/avatar/parameters/VRCEmote 1..8)
        while maintaining her facial expression.
        """
        try:
            self.apply_cutesy_smug_face(blush=blush, happy=happy, emotion_idx=emotion_idx)
            self.set_param("VRCEmote", int(emote_id))
            await asyncio.sleep(max(0.5, duration))
        finally:
            self.set_param("VRCEmote", 0)
            self.restore_face()

    async def _emote_action(self, action: str, **kw):
        """Plays the VRCEmote for an action (per-avatar mapping first, then DESKTOP_EMOTE); no-op if none."""
        emote_id = self.desktop_emote(action)
        if emote_id is None:
            return
        await self.emote(emote_id, **kw)

    # ── High-Level Expressive Actions & Autonomous Body Language ───────────

    async def perform(self, action: str):
        """Executes a named physical behavior, locomotion step, 6-DOF VR arm/head pose, or hand emote."""
        # Trigger matching 6-DOF VR Head & Hand pose in driver_luna.dll (if running in VR mode)
        pose_dur = POSE_SECONDS.get(action, 2.6)
        if self.vr_tracker.speaking and action in self.vr_tracker.HOLD_POSES:
            # Hands-on-hips / cheek-cover poses last as long as she talks (ended by end_hold_pose)
            pose_dur = 60.0
        if action != "hug":  # the hug pose starts once she has walked up to you
            self.vr_tracker.trigger_pose(action, duration=pose_dur)

        if action == "stop":
            self.stop_all()
            self.set_param("VRCEmote", 0)
            return

        if action == "wave":
            if self.use_vr:
                self.apply_cutesy_smug_face(blush=0.45, happy=True, emotion_idx=1)
                await asyncio.sleep(2.4)
            else:
                await self._emote_action("wave", duration=2.6, happy=True)

        elif action == "clap":
            if self.use_vr:
                self.apply_cutesy_smug_face(blush=0.45, happy=True, emotion_idx=1)
                await asyncio.sleep(2.4)
            else:
                await self._emote_action("clap", duration=2.6, happy=True)

        elif action == "point":
            if self.use_vr:
                self.apply_cutesy_smug_face(blush=0.45, happy=True, sleepy_smug=True, emotion_idx=1)
                await asyncio.sleep(2.2)
            else:
                await self._emote_action("point", duration=2.4)

        elif action == "cheer":
            if self.use_vr:
                self.apply_cutesy_smug_face(blush=0.50, happy=True, sleepy_smug=False, emotion_idx=2)
                await asyncio.sleep(2.6)
            else:
                await self._emote_action("cheer", duration=2.8, happy=True)

        elif action == "dance":
            if self.use_vr:
                self.apply_cutesy_smug_face(blush=0.55, happy=True, sleepy_smug=False, emotion_idx=2)
                await asyncio.sleep(5.2)
            else:
                await self._emote_action("dance", duration=5.5, happy=True)

        elif action == "backflip":
            await self._emote_action("backflip", duration=2.8, happy=True)

        elif action in ("kick", "stomp", "tap_foot"):
            # Leg moves need her own foot trackers (VRCHAT_FBT=true); without them the pose is a no-op
            if self.use_vr and self.vr_tracker.fbt:
                await asyncio.sleep(pose_dur)
            elif not self.use_vr:
                await self._emote_action(action, duration=2.4)  # desktop: the built-in sad-kick clip

        elif action in NEW_BODY_MOVES:
            # 6-DOF body moves (vr_tracker poses). Desktop mode has no arms/head to pose: closest emote or nothing.
            if self.use_vr:
                self.apply_cutesy_smug_face(**NEW_BODY_MOVES[action])
                await asyncio.sleep(pose_dur - 0.2)
                self.restore_face()
            elif action == "high_five":
                await self._emote_action("high_five", duration=2.4, happy=True)
            elif action in ("flex", "air_punch"):
                await self._emote_action(action, duration=2.6, happy=True)
            elif action == "squat_bounce":
                await self.jump()
            elif self.desktop_emote(action) is not None:  # an avatar mapping gave this move an emote
                await self._emote_action(action, duration=pose_dur, happy=True)
            else:  # shrug_big / crouch / sit_floor: no built-in clip, so at least make the face
                self.apply_cutesy_smug_face(**NEW_BODY_MOVES[action])
                await asyncio.sleep(min(pose_dur, 2.4))
                self.restore_face()

        elif action == "sad_kick":
            await self._emote_action("sad_kick", duration=2.6)

        elif action == "play_dead":
            await self._emote_action("play_dead", duration=3.5)

        elif action == "blush":
            self.apply_cutesy_smug_face(blush=1.0, happy=True, sleepy_smug=True, emotion_idx=3, exp_mod_l=True, exp_mod_r=True)
            self.set_param("Headpat", True)
            if self.use_vr:
                await asyncio.sleep(2.4)
            else:
                await self._emote_action("blush", duration=2.4, happy=True, blush=1.0, emotion_idx=3)
            self.set_param("Headpat", False)

        elif action == "headpat":
            self.apply_cutesy_smug_face(blush=0.9, happy=True, sleepy_smug=True, emotion_idx=2)
            self.set_param("Headpat", True)
            await asyncio.sleep(2.2)
            self.set_param("Headpat", False)

        elif action == "hug":
            # Walks in close to you, blushes warmly, and raises her 6-DOF VR arms for a hug
            self.apply_cutesy_smug_face(blush=0.95, happy=True, sleepy_smug=True, emotion_idx=2, exp_mod_l=True, exp_mod_r=True)
            if self.approach_hook is not None:
                # Walks up to you using her eyes and stops at hug distance (stays put if you're not visible)
                await self.approach_hook(HUG_STOP_HR)
            else:
                await self.move(vertical=0.6, duration=0.5)  # no vision: a short, careful step
            self.vr_tracker.trigger_pose("hug", duration=pose_dur)
            self.set_param("Headpat", True)
            if self.use_vr:
                await asyncio.sleep(2.6)
            else:
                await self._emote_action("hug", duration=2.4, happy=True, blush=0.95, emotion_idx=2)
            self.set_param("Headpat", False)
            self.restore_face()

        elif action == "boop":
            self.apply_cutesy_smug_face(blush=0.75, happy=True, sleepy_smug=False, emotion_idx=4, exp_mod_r=True)
            self.set_param("EmoteRand_Boop", random.randint(1, 3))
            self.set_param("Boop", True)
            await asyncio.sleep(1.8)
            self.set_param("Boop", False)

        elif action == "sassy_react":
            # Triggers Colibri Blind's built-in sassy/shocked face reaction + stick prop
            self.apply_cutesy_smug_face(blush=0.55, happy=False, sleepy_smug=True, emotion_idx=5, exp_mod_l=False, exp_mod_r=True)
            self.set_param("EmoteRand_Slap", random.randint(1, 3))
            self.set_param("Slap", True)
            await asyncio.sleep(1.6)
            self.set_param("Slap", False)
            self.restore_face()

        elif action == "stick":
            # Toggles Colibri Blind's hand stick prop ('Sticc') and points/waves it!
            self._stick_on = not getattr(self, "_stick_on", False)
            self.set_param("Sticc", self._stick_on)
            if self.use_vr:
                self.apply_cutesy_smug_face(blush=0.45, happy=True, emotion_idx=2)
                await asyncio.sleep(2.2)
            else:
                await self._emote_action("stick", duration=2.2, happy=True, blush=0.45, emotion_idx=2)

        elif action in ("stare_smug", "cutesy_idle"):
            if self.vr_tracker.speaking:
                # Face-only "gestures" while talking: keep the sentence's emotion face instead of overriding it
                self.restore_face()
            elif action == "stare_smug":
                # Calm, consistent smug expression (no random emotion flickering!)
                self.apply_cutesy_smug_face(blush=0.42, happy=True, sleepy_smug=True, emotion_idx=1,
                                            exp_mod_l=True, exp_mod_r=False)
            else:
                # Steady relaxed baseline expression (blinking is handled gently by gaze_track_loop)
                self.apply_cutesy_smug_face(blush=0.35, happy=True, sleepy_smug=False, emotion_idx=1,
                                            exp_mod_l=True, exp_mod_r=False)
            await asyncio.sleep(0.4 if action == "stare_smug" else 0.3)

        elif action == "jump":
            await self.jump()

        elif action == "happy_hop":
            self.set_param("Happy", True)
            await self.jump()
            await asyncio.sleep(0.45)
            await self.jump()
            self.set_param("Happy", False)

        elif action == "look_around":
            # Curious glance left then right (or right then left)
            direction = random.choice([-1.0, 1.0])
            await self.turn(speed=0.45 * direction, duration=random.uniform(0.35, 0.65))
            await asyncio.sleep(random.uniform(0.4, 0.9))
            await self.turn(speed=-0.45 * direction, duration=random.uniform(0.4, 0.75))

        elif action == "shift_weight":
            # Subtle side-step + micro turn so she feels alive while standing
            side = random.choice([-0.4, 0.4])
            await self.move(horizontal=side, duration=random.uniform(0.25, 0.45))
            await asyncio.sleep(0.2)
            await self.turn(speed=random.choice([-0.3, 0.3]), duration=random.uniform(0.2, 0.4))

        elif action == "wander_step":
            # Casual autonomous stroll: turn toward a new angle, walk a few steps
            turn_dir = random.choice([-1.0, 1.0])
            await self.turn(speed=0.55 * turn_dir, duration=random.uniform(0.35, 0.9))
            await asyncio.sleep(0.15)
            await self.move(vertical=0.75, duration=random.uniform(0.9, 1.8))

        elif action == "curious_approach":
            await self.move(vertical=0.7, duration=random.uniform(0.7, 1.2))

        elif action == "step_back":
            await self.move(vertical=-0.7, duration=random.uniform(0.6, 1.1))

        elif action == "walk_forward":
            await self.move(vertical=0.85, duration=1.6)

        elif action == "walk_back":
            await self.move(vertical=-0.8, duration=1.3)

        elif action == "strafe_left":
            await self.move(horizontal=-0.8, duration=1.1)

        elif action == "strafe_right":
            await self.move(horizontal=0.8, duration=1.1)

        elif action == "turn_left":
            await self.turn(speed=-0.65, duration=0.75)

        elif action == "turn_right":
            await self.turn(speed=0.65, duration=0.75)

        elif action == "spin":
            await self.turn(speed=0.95, duration=1.7)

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

    # Hand emotes & full-body animations (VRCEmote 1..8 + facial expressions)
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
    if re.search(r"\b(backflip|do a flip|flip)\b", low):
        return (None, "backflip")
    if re.search(r"\b(blush|you'?re cute|so cute|pretty)\b", low):
        return (None, "blush")
    if re.search(r"\b(play dead|faint|die|fall over)\b", low):
        return (None, "play_dead")
    if re.search(r"\b(sad|pout|shy)\b", low):
        return (None, "sad_kick")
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
