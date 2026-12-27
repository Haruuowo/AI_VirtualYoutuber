"""
60 Hz 6-DOF Virtual VR Head & Hand Pose + Native Oculus Touch Locomotion Controller for Luna (`driver_luna.dll`).

Streams 25 little-endian floats (100 bytes) over UDP to `127.0.0.1:27015`:
  - HMD (Head): 3D position (x, y, z) + quaternion (qw, qx, qy, qz)
    -> Standing eye height = VRChat's PlayerHeight (a BODY height) x 0.936, so her legs are
       straight but not stretched onto tiptoes (1.675m -> 1.57m). Override: VRCHAT_EYE_HEIGHT.
    -> Allows real 3D head tilting (cutesy-smug head cock), nodding, shaking head,
       leaning forward to inspect you, and turning her neck independently of her feet!
  - Left & Right Hand Controllers: 3D position + quaternion
    -> Even on fingerless chibi avatars like 'Colibri Blind', VRChat's 3-point VR IK
       moves her entire arms, elbows, and hands in 3D space (2-stage 3D hug, hands on
       hips, waving, pointing/swinging her stick, shrugging, covering cheeks when
       blushing, clapping, and gesturing naturally with her hands while talking!).
  - Locomotion [21..24]: (left_joy_x, left_joy_y, right_joy_x, right_a_click)
    -> Drives native Oculus Touch thumbsticks + A-button jump directly in SteamVR!
"""
import math
import os
import random
import socket
import struct
import sys
import threading
import time

from platforms.vrchat import body_fit, motion_clips, natural_motion

# Poses below are authored for a 1.68m eye height; everything above the floor is shifted to her real one
AUTHORED_EYE_HEIGHT = 1.68
EYE_TO_BODY_HEIGHT = 0.936  # eyes sit ~6.4% below the top of the head


def _vrchat_player_height() -> float | None:
    """VRChat's 'real height' setting (shared by both profiles), in metres."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\VRChat\VRChat") as k:
            i = 0
            while True:
                name = winreg.EnumValue(k, i)[0]
                i += 1
                if not name.startswith("PlayerHeight_h"):
                    continue
                # Unity stores the double as 8 raw bytes under a REG_DWORD type; winreg would truncate it
                buf, size = ctypes.create_string_buffer(8), ctypes.c_ulong(8)
                rc = ctypes.windll.advapi32.RegQueryValueExW(
                    k.handle, name, None, None, buf, ctypes.byref(size))
                if rc != 0 or size.value != 8:
                    return None
                return struct.unpack("<d", buf.raw)[0]
    except OSError:
        return None


def default_eye_height() -> float:
    """VRCHAT_EYE_HEIGHT, else VRChat PlayerHeight x 0.936, else 1.57m.
    Streaming the head higher than this makes VRChat's leg IK stretch her onto tiptoes."""
    env = os.getenv("VRCHAT_EYE_HEIGHT", "").strip()
    if env:
        try:
            return max(0.8, min(2.2, float(env)))
        except ValueError:
            pass
    height = _vrchat_player_height()
    if height and 0.9 < height < 2.5:
        return round(height * EYE_TO_BODY_HEIGHT, 3)
    return 1.57


# Luna's [emo:x] -> (head pitch offset deg [- = down], head roll offset deg, gesture size, gesture tempo)
EMOTION_POSE = {
    "neutral":   (0.0,   0.0, 1.00, 1.00),
    "happy":     (2.0,   4.0, 1.20, 1.10),
    "excited":   (7.0,   0.0, 1.45, 1.25),
    "smug":      (-3.0, 10.0, 0.85, 0.90),
    "teasing":   (0.0,   8.0, 1.10, 1.05),
    "annoyed":   (-2.0, -5.0, 1.30, 1.15),
    "surprised": (9.0,   0.0, 1.35, 1.20),
    "sad":       (-7.0,  2.0, 0.55, 0.75),
    "soft":      (-4.0,  7.0, 0.60, 0.80),
    "curious":   (2.0,  12.0, 1.00, 1.00),
}


def euler_deg_to_quat(pitch_x: float, yaw_y: float, roll_z: float) -> tuple[float, float, float, float]:
    """Converts (pitch_x, yaw_y, roll_z) in degrees to (qw, qx, qy, qz)."""
    rx = math.radians(pitch_x) * 0.5
    ry = math.radians(yaw_y) * 0.5
    rz = math.radians(roll_z) * 0.5

    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)

    # Y * X * Z intrinsic order (yaw -> pitch -> roll)
    qw = cy * cx * cz + sy * sx * sz
    qx = cy * sx * cz + sy * cx * sz
    qy = sy * cx * cz - cy * sx * sz
    qz = cy * cx * sz - sy * sx * cz
    return (qw, qx, qy, qz)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * max(0.0, min(1.0, t))


def _organic(t: float, seed: float = 0.0) -> float:
    """
    Smooth non-repeating multi-frequency organic wave in roughly [-1.0, 1.0].
    Combines 3 non-harmonic frequencies so idle breathing, weight shifts, and
    head tilts never loop like a robotic metronome.
    """
    return (
        0.52 * math.sin(t * 0.37 + seed)
        + 0.31 * math.sin(t * 0.83 + seed * 2.13 + 1.1)
        + 0.17 * math.sin(t * 1.47 + seed * 3.71 + 2.4)
    )


class VirtualVRPoseController:
    """Background 60 Hz procedural 6-DOF VR Head + Hands + Joystick Locomotion animator."""

    def __init__(self, host: str = "127.0.0.1", port: int = 27015,
                 natural: bool | None = None, rng: random.Random | None = None,
                 clips: "motion_clips.ClipPlayer | None" = None):
        self.addr = (host, port)
        # Trial: head and hand paths exported from Unity, played on top of the poses below
        # (motion_clips.py). Off unless VRCHAT_UNITY_CLIPS=true.
        self._clips = clips
        if clips is None and motion_clips.enabled():
            found = motion_clips.load_clips()
            # Which clip each action plays and which she idles with: VRCHAT_CLIP_<ACTION> / VRCHAT_CLIP_IDLE
            idle = (os.getenv("VRCHAT_CLIP_IDLE") or "").strip() or motion_clips.DEFAULT_IDLE
            actions = motion_clips.action_clips()
            self._clips = motion_clips.ClipPlayer(found, idle=idle, actions=actions) if found else None
            used = ", ".join(f"{a} = {k}" for a, k in sorted(actions.items()) if k in found)
            print("[body] Unity motion clips: " + (", ".join(sorted(found)) or "none found in data/motion_clips")
                  + f" (idle = {idle}; {used or 'no action has a clip'})")
        # Natural movement (natural_motion.py); False = the old one-speed poses. Off: VRCHAT_NATURAL_MOTION=false
        self.natural = natural_motion.enabled() if natural is None else bool(natural)
        self._rng = rng or random.Random()
        self._springs = natural_motion.SpringBank()
        self._idle = natural_motion.IdleLife(self._rng)   # weight shifts, rest poses, glances, fidgets
        self._nods = natural_motion.ListenNods(self._rng)
        self._away_until = 0.0                            # see looking_away()
        self._touched_until = 0.0                         # see set_touched()
        # Talking: where her hands land in the sentence being spoken. None = no loudness curve (old overlay).
        self._beats: list[natural_motion.Beat] | None = None
        self._talk_lead = 1                               # +1 right hand, -1 left, 0 both
        self._variation = natural_motion.NEUTRAL          # redrawn by every trigger_pose
        self._gesture_key: tuple[str, float] = ("idle", 0.0)   # which gesture the wind-up below belongs to
        self._windup_start: list[float] | None = None     # her pose when that gesture began
        self._windup_t0 = 0.0
        # The proportions of the avatar she is wearing (body_fit.py); None = her poses go out as written
        self.body_fit: body_fit.Fit | None = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.speaking = False
        self.paused = False  # set by the wrong-account guard
        self.listening = False
        self.thinking = False
        self.think_side = 1.0
        self.emotion = "neutral"
        self.current_action = "idle"
        self.action_until = 0.0
        self.action_started = 0.0
        self.gaze_yaw_deg = 0.0    # Horizontal neck turn toward target (-36..+36 deg)
        self.gaze_pitch_deg = 0.0  # Vertical head tilt toward target's face (-18..+22 deg)
        self.eye_height = default_eye_height()
        # Walk cycle (shared by arms and head) and who her hands should reach toward
        self._walk_last_t: float | None = None
        self._stride_phase = 0.0
        self._walk_amp = 0.0
        self._fwd_smooth = 0.0
        self._turn_smooth = 0.0
        self._reach: tuple[float, float, float] | None = None  # (yaw deg, + = right; distance m; monotonic ts)
        self._smooth_state: list[float] | None = None
        self._last_pose_t: float | None = None
        self._loco_strafe = 0.0
        self._loco_forward = 0.0
        self._loco_turn = 0.0
        self._loco_jump = 0.0
        self._speech_env: list[float] = []
        self._speech_start_ts = 0.0
        self._speech_fps = 60.0
        self._running = False
        self._thread: threading.Thread | None = None

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def set_emotion(self, emotion: str | None):
        """Body-language emotion; per-frame smoothing makes posture changes glide, never snap."""
        emo = (emotion or "neutral").lower()
        self.emotion = emo if emo in EMOTION_POSE else "neutral"

    def set_speaking(self, speaking: bool, voiced: bool = False):
        """voiced: her voice is being made and its loudness curve will arrive with the audio
        (set_speech_envelope, once per sentence). With natural movement she then waits with her hands
        down until it does. Without it (chatbox only) she talks to the old made-up rhythm."""
        if not speaking:
            self.speaking = False
            self._speech_env = []
            self._beats = None
            return
        if self._speech_env:
            self._speech_start_ts = time.monotonic()
        elif voiced and self.natural:
            self._beats = []
        self.speaking = True

    def set_speech_envelope(self, samples, samplerate: int):
        """
        Extracts a 60 Hz smoothed RMS energy envelope (0.0..1.0) from pre-rendered TTS audio
        so Luna's head nods, hand gestures, and torso bounce sync to her real spoken syllables.
        """
        try:
            import numpy as np
            arr = np.asarray(samples, dtype=np.float32)
            if arr.ndim == 2:
                arr = arr[:, 0]
            arr = arr.ravel()
            step = max(1, int(round(samplerate / self._speech_fps)))
            n_frames = len(arr) // step
            if n_frames <= 0:
                self._speech_env, self._beats = [], None
                return
            frames = arr[: n_frames * step].reshape(n_frames, step)
            rms = np.sqrt(np.mean(frames * frames, axis=1))
            nonzero = rms[rms > 0.005]
            ref = float(np.percentile(nonzero, 92)) if len(nonzero) > 0 else 0.1
            ref = max(ref, 0.02)
            norm = np.clip(rms / ref, 0.0, 1.2)
            # Smooth attack/release so arm & head motion flows organically
            smoothed = []
            prev = 0.0
            for v in norm.tolist():
                alpha = 0.45 if v > prev else 0.22
                prev = prev + alpha * (min(1.0, v) - prev)
                smoothed.append(prev)
            beats = natural_motion.plan_beats(smoothed, self._speech_fps) if self.natural else None
            if self.natural:
                self._talk_lead = natural_motion.pick_lead(self._rng)   # each sentence, maybe another hand
            self._speech_start_ts = time.monotonic()
            self._speech_env = smoothed
            self._beats = beats
        except Exception:
            self._speech_env, self._beats = [], None

    def _current_speech_energy(self, t: float) -> float:
        if not self._speech_env:
            return 0.5 + 0.5 * math.sin(t * 5.2)
        idx = int((t - self._speech_start_ts) * self._speech_fps)
        if 0 <= idx < len(self._speech_env):
            return self._speech_env[idx]
        return 0.0

    def set_gaze_target(self, offset_x: float, offset_y: float = 0.0):
        """
        Smoothly aims her 3D VR head/neck toward a detected person's face:
          offset_x: -1.0 (left) .. +1.0 (right)  -> neck yaw   (+36..-36 deg)
          offset_y: -1.0 (up)   .. +1.0 (down)   -> head pitch (+22..-18 deg)
        """
        self.gaze_yaw_deg = float(max(-36.0, min(36.0, -offset_x * 34.0)))
        self.gaze_pitch_deg = float(max(-18.0, min(22.0, -offset_y * 24.0)))

    def nudge_gaze(self, offset_x: float, offset_y: float = 0.0, gain: float = 0.35,
                   head_extra: tuple[float, float] = (0.0, 0.0)):
        """
        Head-relative gaze correction for VR mode. Luna's camera IS her head, so a person's screen
        offset is measured relative to where her head actually pointed when the frame was taken.
        `head_extra` = (yaw, pitch) the head was turned AWAY from the gaze on purpose at that moment
        (gesture, thinking glance, talking nods; see head_extra()). Without it the loop "corrects"
        those deliberate turns, and when the gesture ends she is left looking past the person.
        Turns the neck a fraction of the remaining error each update so it settles without wobble.
        """
        extra_yaw, extra_pitch = head_extra
        self.gaze_yaw_deg = float(max(-36.0, min(36.0,
                                  self.gaze_yaw_deg + gain * (extra_yaw - offset_x * 34.0))))
        self.gaze_pitch_deg = float(max(-18.0, min(22.0,
                                    self.gaze_pitch_deg + gain * (extra_pitch - offset_y * 24.0))))

    def set_reach_target(self, bearing: float | None, height_ratio: float = 0.5):
        """Where the person she's interacting with is, so point / boop / high-five / hug aim at THEM.
        bearing: screen-offset units relative to her body (+ = right); height_ratio: share of her view
        they fill (bigger = closer). None = nobody (reach straight ahead)."""
        if bearing is None:
            self._reach = None
            return
        self._reach = (max(-50.0, min(50.0, bearing * 34.0)), 0.75 / max(0.15, height_ratio), time.monotonic())

    def _reach_dir(self) -> tuple[float, float]:
        r = self._reach
        if r is None or time.monotonic() - r[2] > 1.5:
            return 0.0, 1.2
        return r[0], r[1]

    def _reach_point(self, side: float, length: float, y: float) -> tuple[float, float, float, float]:
        """Hand position reaching `length` metres toward the person (shorter if they're very close,
        so she doesn't punch through them). Returns (x, y, z, hand yaw)."""
        yaw, dist = self._reach_dir()
        reach = min(length, max(0.22, dist * 0.42))
        th = math.radians(yaw)
        return side * 0.12 + math.sin(th) * reach, y, -0.08 - math.cos(th) * reach, -yaw

    def head_extra(self) -> tuple[float, float]:
        """(yaw, pitch) degrees her real (smoothed) head is turned away from the gaze target right now."""
        s = self._smooth_state
        if s is None:
            return 0.0, 0.0
        return s[4] - self.gaze_yaw_deg, s[3] - self.gaze_pitch_deg

    def head_yaw(self) -> float:
        """Where her head (= camera) actually points, degrees (+ = left)."""
        s = self._smooth_state
        return self.gaze_yaw_deg if s is None else s[4]

    def set_touched(self, active: bool, now: float | None = None):
        """Someone's hand is on her (True), or the last one has let go (False). The reaction pose is
        short, the touch may not be: no glance or fidget while it lasts. If the "let go" message never
        arrives it wears off by itself."""
        now = time.monotonic() if now is None else now
        self._touched_until = now + natural_motion.TOUCH_MAX_S if active else 0.0

    def keep_still(self, seconds: float):
        """No idle glance or fidget for this long (stare_prank.py: her eyes stay on one person)."""
        self._touched_until = max(self._touched_until, time.monotonic() + seconds)

    def looking_away(self, now: float | None = None) -> bool:
        """True while an idle glance (or a fidget that turns her head) has her looking off the person on
        purpose, and for a moment after. The gaze loop skips its neck correction and its body-turn rule
        then: seen through a turned head the person seems to have moved, and "correcting" that is how
        she used to end up turning on the spot. Always False with natural movement off."""
        return (time.monotonic() if now is None else now) < self._away_until

    def glance_to(self, right_deg: float, seconds: float = 1.2):
        """A look to one side with her head only (group_talk.py: a voice from there, nobody in sight).
        right_deg: how far to her right of where her head points now (negative = left). For `seconds`
        the gaze loop leaves her neck alone (looking_away), then brings her back to her person."""
        self.gaze_yaw_deg = float(max(-36.0, min(36.0, self.gaze_yaw_deg - right_deg)))
        self._away_until = time.monotonic() + max(0.0, seconds)

    def relax_gaze(self, factor: float = 0.85):
        """Ease the neck back toward straight ahead (called repeatedly while no one is visible)."""
        self.gaze_yaw_deg *= factor
        self.gaze_pitch_deg *= factor

    def set_listening(self, listening: bool):
        """Someone else is talking: small attentive nods while idle."""
        self.listening = bool(listening)

    def set_thinking(self, thinking: bool):
        """Working out a reply: brief glance up and to one side, like people do."""
        if thinking and not self.thinking:
            self.think_side = 1.0 if (time.monotonic() * 7.31) % 2.0 < 1.0 else -1.0
        self.thinking = bool(thinking)

    HOLD_POSES = ("stare_smug", "blush", "headpat")

    def end_hold_pose(self):
        if self.current_action in self.HOLD_POSES:
            self.action_until = min(self.action_until, time.monotonic() + 0.4)

    def set_locomotion(
        self,
        strafe: float | None = None,
        forward: float | None = None,
        turn: float | None = None,
        jump: bool | None = None,
    ):
        """Sets native Oculus Touch thumbstick & jump button inputs streamed at 60 Hz."""
        if strafe is not None:
            self._loco_strafe = float(max(-1.0, min(1.0, strafe)))
        if forward is not None:
            self._loco_forward = float(max(-1.0, min(1.0, forward)))
        if turn is not None:
            self._loco_turn = float(max(-1.0, min(1.0, turn)))
        if jump is not None:
            self._loco_jump = 1.0 if jump else 0.0

    def reset_locomotion(self):
        """Zeroes all SteamVR joystick & jump inputs."""
        self._loco_strafe = 0.0
        self._loco_forward = 0.0
        self._loco_turn = 0.0
        self._loco_jump = 0.0

    def trigger_pose(self, action: str, duration: float = 2.8):
        self.current_action = action
        self.action_started = time.monotonic()
        self.action_until = self.action_started + max(0.5, duration)
        if self.natural:
            self._variation = natural_motion.draw_variation(self._rng)   # no two performances alike

    def _compute_poses(self, t: float) -> list[float]:
        # Base standing eye height = 1.68m (matches VRChat PlayerHeight=1.675m so legs stand 100% straight!)
        # Multi-frequency organic breathing & weight-shift so she never loops like a metronome
        breath = math.sin(t * 1.45) * 0.011 + math.sin(t * 0.61) * 0.004
        sway_x = _organic(t, 0.7) * 0.030
        sway_z = _organic(t, 2.3) * 0.014

        # Natural calm idle pose: 2D gaze (yaw + pitch) + gentle organic head micro-motion
        h_x, h_y, h_z = sway_x, 1.68 + breath, sway_z
        h_pitch = self.gaze_pitch_deg + _organic(t, 1.4) * 2.4
        h_yaw = self.gaze_yaw_deg + _organic(t, 3.1) * 2.6
        h_roll = _organic(t, 4.9) * 4.5 + sway_x * 65.0

        # Relaxed natural arms at waist/hip height with subtle asymmetric breathing & weight-shift follow
        l_x = -0.23 + sway_x * 0.65 + _organic(t, 5.2) * 0.014
        l_y = 1.19 + breath * 1.15 + _organic(t, 6.1) * 0.018
        l_z = -0.16 + sway_z * 0.6 + _organic(t, 7.3) * 0.014
        r_x = 0.23 + sway_x * 0.65 + _organic(t, 8.4) * 0.014
        r_y = 1.19 + breath * 1.15 + _organic(t, 9.5) * 0.018
        r_z = -0.16 + sway_z * 0.6 + _organic(t, 10.6) * 0.014
        l_pitch, l_yaw, l_roll = 18.0 + _organic(t, 11.2) * 4.5, 12.0 + _organic(t, 12.0) * 3.0, 20.0
        r_pitch, r_yaw, r_roll = 18.0 + _organic(t, 13.4) * 4.5, -12.0 + _organic(t, 14.1) * 3.0, -20.0

        act = self.current_action if t < self.action_until else "idle"
        dt = t - self.action_started
        # Other threads flip these at any moment (audio player, brain): one read per frame
        speaking, listening, thinking = self.speaking, self.listening, self.thinking
        # "cutesy_idle" is what her own idle loop triggers every few seconds while someone is around. It
        # has no pose, so for natural movement it is not a gesture (no wind-up, and her idle life goes on).
        gesture = act not in ("idle", "cutesy_idle")
        if self.natural:
            # A living idle. Glances and fidgets only while nothing else is going on (never mid-gesture,
            # talking, listening, thinking, walking or turning: a glance away then would cost her eye
            # contact). Her posture lasts longer: she keeps her weight on one leg while she stands in
            # place, and her resting arms until she talks.
            standing = (not gesture and self._walk_amp < 0.03
                        and max(abs(self._loco_forward), abs(self._loco_strafe), abs(self._loco_turn)) < 0.05)
            arms_free = standing and not speaking
            calm = arms_free and not listening and not thinking and t >= self._touched_until
            life = self._idle.update(t, calm, lean=standing, arms=arms_free)
            if self._idle.looking_away:
                self._away_until = t + natural_motion.AWAY_TAIL_S
            h_x, h_y, h_z = h_x + life[0], h_y + life[1], h_z + life[2]
            h_pitch, h_yaw, h_roll = h_pitch + life[3], h_yaw + life[4], h_roll + life[5]
            l_x, l_y, l_z = l_x + life[6], l_y + life[7], l_z + life[8]
            l_pitch, l_yaw, l_roll = l_pitch + life[9], l_yaw + life[10], l_roll + life[11]
            r_x, r_y, r_z = r_x + life[12], r_y + life[13], r_z + life[14]
            r_pitch, r_yaw, r_roll = r_pitch + life[15], r_yaw + life[16], r_roll + life[17]
        rest_l, rest_r = (l_x, l_y, l_z), (r_x, r_y, r_z)   # where her hands hang, before any gesture

        # ── Active 6-DOF VR Body & Arm Gestures ────────────────────────────
        if act == "stare_smug":
            # Classic sassy hands-on-hips + pronounced 16-deg smug head tilt
            h_z = -0.05
            h_pitch = -4.0
            h_roll = 16.0
            l_x, l_y, l_z = -0.24, 1.16, -0.06
            r_x, r_y, r_z =  0.24, 1.16, -0.06
            l_roll, r_roll = 35.0, -35.0

        elif act == "sassy_react":
            # Lean head back + throw both hands up in a dramatic "excuse me?!" shrug
            h_z = 0.04
            h_pitch = 8.0
            h_roll = -14.0
            shrug = math.sin(dt * 5.0) * 0.03
            l_x, l_y, l_z = -0.34, 1.44 + shrug, -0.24
            r_x, r_y, r_z =  0.34, 1.44 + shrug, -0.24
            l_pitch, r_pitch = 35.0, 35.0
            l_roll, r_roll = 40.0, -40.0

        elif act == "wave":
            # Raise right arm high and wave hand left-right in 3D space + cute head tilt
            h_roll = 12.0
            h_pitch = 4.0
            wave_x = math.sin(dt * 9.5) * 0.13
            r_x, r_y, r_z = 0.26 + wave_x + math.sin(math.radians(self._reach_dir()[0])) * 0.12, 1.68, -0.30
            r_pitch, r_yaw, r_roll = 65.0, 0.0, -wave_x * 160.0
            l_x, l_y, l_z = -0.23, 1.16, -0.07

        elif act in ("point", "stick", "finger_gun"):
            # Extend right arm straight forward at the user (or wave/bonk with her stick!). A finger gun
            # is the same arm with another hand shape (hands.py), unless its clip is there (motion_clips.py)
            h_roll = -10.0
            h_z = -0.04
            bob = math.sin(dt * 8.0) * 0.05 if act == "stick" else math.sin(dt * 4.0) * 0.02
            r_x, r_y, r_z, aim = self._reach_point(1.0, 0.44, 1.54 + bob)
            r_pitch, r_yaw, r_roll = 5.0 + bob * 180.0, 8.0 + aim, 0.0
            l_x, l_y, l_z = -0.24, 1.16, -0.06

        elif act == "clap":
            # Bring both hands in front of chest and clap them together in 3D
            h_pitch = 5.0
            h_roll = math.sin(dt * 6.0) * 8.0
            clap_gap = 0.04 + abs(math.sin(dt * 11.0)) * 0.11
            l_x, l_y, l_z = -clap_gap, 1.46, -0.32
            r_x, r_y, r_z =  clap_gap, 1.46, -0.32
            l_pitch, l_yaw, l_roll = 45.0, -35.0, 0.0
            r_pitch, r_yaw, r_roll = 45.0,  35.0, 0.0

        elif act == "cheer":
            # Both arms raised high above head cheering!
            bounce = abs(math.sin(dt * 7.0)) * 0.06
            h_pitch = 10.0
            l_x, l_y, l_z = -0.24, 1.82 + bounce, -0.20
            r_x, r_y, r_z =  0.24, 1.82 + bounce, -0.20
            l_pitch, r_pitch = 80.0, 80.0

        elif act in ("blush", "headpat"):
            # Both hands up covering her blushing cheeks + bashful head tilt
            wiggle = math.sin(dt * 7.5) * 0.02
            h_pitch = -8.0
            h_roll = 14.0 + wiggle * 200.0
            l_x, l_y, l_z = -0.11, 1.58 + wiggle, -0.18
            r_x, r_y, r_z =  0.11, 1.58 - wiggle, -0.18
            l_pitch, r_pitch = 60.0, 60.0

        elif act == "hug":
            # 2-phase 3D VR Hug:
            # Phase 1 (0..0.85s): Open both arms wide inviting you in
            # Phase 2 (0.85s+): Lean forward, wrap both arms around you, and sway gently
            if dt < 0.85:
                p = dt / 0.85
                h_roll = _lerp(0.0, 10.0, p)
                h_pitch = _lerp(0.0, 4.0, p)
                l_x, l_y, l_z = _lerp(-0.22, -0.38, p), _lerp(1.18, 1.50, p), _lerp(-0.14, -0.26, p)
                r_x, r_y, r_z = _lerp( 0.22,  0.38, p), _lerp(1.18, 1.50, p), _lerp(-0.14, -0.26, p)
                l_pitch, r_pitch = 25.0, 25.0
                l_yaw, r_yaw = 20.0, -20.0
            else:
                wrap_p = min(1.0, (dt - 0.85) / 0.55)
                cuddle_sway = math.sin((dt - 0.85) * 3.2) * 0.025
                h_x = cuddle_sway
                h_z = _lerp(-0.02, -0.08, wrap_p)
                h_pitch = _lerp(4.0, -6.0, wrap_p)
                h_roll = 14.0 + cuddle_sway * 180.0
                l_x = _lerp(-0.38, -0.09, wrap_p) + cuddle_sway
                r_x = _lerp( 0.38,  0.09, wrap_p) + cuddle_sway
                l_y = _lerp(1.50, 1.48, wrap_p)
                r_y = _lerp(1.50, 1.46, wrap_p)
                l_z = _lerp(-0.26, -0.44, wrap_p)
                r_z = _lerp(-0.26, -0.44, wrap_p)
                l_pitch, r_pitch = 20.0, 20.0
                l_yaw = _lerp(20.0, -45.0, wrap_p)
                r_yaw = _lerp(-20.0, 45.0, wrap_p)
                l_roll, r_roll = -15.0, 15.0
            aim_x = math.sin(math.radians(self._reach_dir()[0])) * 0.16  # arms open toward where they stand
            l_x, r_x, h_x = l_x + aim_x, r_x + aim_x, h_x + aim_x * 0.25

        elif act == "boop":
            # Reach right hand out to boop your nose
            reach = math.sin(min(1.0, dt / 1.5) * math.pi) * 0.18
            h_roll = 10.0
            r_x, r_y, r_z, r_yaw = self._reach_point(0.35, 0.28 + reach, 1.58)
            r_pitch = 10.0

        elif act == "high_five":
            # Hand up, palm toward them, with one firm push forward
            push = max(0.0, math.sin(min(1.0, max(0.0, dt - 0.5) / 0.5) * math.pi)) * 0.08
            h_roll, h_pitch = 7.0, 3.0
            r_x, r_y, r_z, r_yaw = self._reach_point(1.0, 0.36 + push, 1.66)
            r_pitch, r_roll = 82.0, 0.0
            l_x, l_y, l_z = -0.24, 1.16, -0.06

        elif act in ("rps_ready", "rps_rock", "rps_paper", "rps_scissors"):
            # Rock-paper-scissors (rps.py): her fist pumps in front of her for the countdown, then her hand
            # is held up beside her face, fingers up and palm toward them, so they can read her throw
            # (fingers: hands.py; further out in front her fingertips would point at them instead)
            h_roll, h_pitch = 7.0, 3.0
            if act == "rps_ready":
                r_x, r_y, r_z, r_yaw = self._reach_point(1.0, 0.30, 1.40 + 0.08 * math.sin(dt * 8.0))
                r_pitch, r_roll = 45.0, 0.0
            else:
                r_x, r_y, r_z = 0.28 + math.sin(math.radians(self._reach_dir()[0])) * 0.10, 1.72, -0.20
                r_pitch, r_yaw, r_roll = 82.0, 0.0, 0.0
            l_x, l_y, l_z = -0.24, 1.16, -0.06

        elif act == "flex":
            # Both arms up and bent, showing off
            pump = math.sin(dt * 6.0) * 0.025
            h_pitch, h_roll = 6.0, math.sin(dt * 3.0) * 7.0
            l_x, l_y, l_z = -0.36, 1.72 + pump, -0.08
            r_x, r_y, r_z =  0.36, 1.72 - pump, -0.08
            l_pitch, r_pitch = 95.0, 95.0
            l_roll, r_roll = -35.0, 35.0

        elif act == "air_punch":
            # Victory fist straight up with a little hop
            punch = math.sin(min(1.0, dt / 0.45) * math.pi * 0.5)
            pulse = abs(math.sin(dt * 7.0)) * 0.05
            h_pitch = 9.0
            h_y += pulse * 0.4  # ~2 cm hop with each pump
            r_x, r_y, r_z = 0.22, 1.50 + 0.40 * punch + pulse, -0.18
            r_pitch = 88.0
            l_x, l_y, l_z = -0.22, 1.28, -0.20
            l_pitch = 40.0

        elif act == "squat_bounce":
            # Excited little knee bounces, hands pumping in front of her
            bounce = abs(math.sin(dt * 6.5))
            h_y = 1.68 - 0.07 - 0.10 * bounce
            h_pitch = 6.0
            l_x, l_y, l_z = -0.18, 1.34 + 0.10 * bounce, -0.28
            r_x, r_y, r_z =  0.18, 1.34 + 0.10 * bounce, -0.28
            l_pitch, r_pitch = 50.0, 50.0

        elif act == "shrug_big":
            # Palms out to the sides: "what do you want from me?"
            lift = math.sin(min(1.0, dt / 0.4) * math.pi * 0.5) * 0.10
            h_roll, h_pitch = 11.0, -2.0
            l_x, l_y, l_z = -0.44, 1.30 + lift, -0.16
            r_x, r_y, r_z =  0.44, 1.30 + lift, -0.16
            l_pitch, r_pitch = -20.0, -20.0
            l_roll, r_roll = 55.0, -55.0

        elif act in ("crouch", "sit_floor"):
            # Lower her head: VRChat's leg IK bends her knees (crouch) or drops her to the floor (sit)
            depth = 0.42 if act == "crouch" else 0.72
            ease = min(1.0, dt / 0.5) * min(1.0, max(0.0, (self.action_until - t) / 0.5))
            ease = ease * ease * (3.0 - 2.0 * ease)
            h_y = 1.68 - depth * ease
            h_z = -0.05 * ease
            h_pitch = 7.0 * ease  # looks up at whoever she's with
            l_x, l_y, l_z = -0.17, h_y - 0.44, -0.24
            r_x, r_y, r_z =  0.17, h_y - 0.44, -0.24
            l_pitch, r_pitch = 30.0, 30.0

        elif act == "dance":
            # Full 3D upper-body idol dance: head & arms swaying and pumping to the beat
            beat = dt * 6.5
            h_x = math.sin(beat * 0.5) * 0.05
            h_y = 1.68 + abs(math.sin(beat)) * 0.02
            h_roll = math.sin(beat * 0.5) * 16.0
            l_x = -0.24 + math.sin(beat * 0.5) * 0.08
            r_x =  0.24 + math.sin(beat * 0.5) * 0.08
            l_y = 1.48 + math.sin(beat) * 0.15
            r_y = 1.48 - math.sin(beat) * 0.15
            l_z, r_z = -0.28, -0.28
            l_pitch, r_pitch = 45.0, 45.0

        elif act == "look_around":
            # Turn 3D head wide left then right while holding right hand near brow
            scan = math.sin(dt * 2.4) * 32.0
            h_yaw = scan
            h_roll = scan * 0.25
            r_x, r_y, r_z = 0.14, 1.70, -0.20
            r_pitch, r_yaw = 70.0, scan * 0.5

        # ── Natural movement: this performance's size and hand offsets (never for reaches or crouches) ──
        if (self.natural and gesture
                and act not in natural_motion.REACH_ACTIONS and act not in natural_motion.HEIGHT_ACTIONS):
            var = self._variation
            l_x, l_y, l_z = (rest + (cur - rest) * var.size + off
                             for rest, cur, off in zip(rest_l, (l_x, l_y, l_z), var.l_offset))
            r_x, r_y, r_z = (rest + (cur - rest) * var.size + off
                             for rest, cur, off in zip(rest_r, (r_x, r_y, r_z), var.r_offset))

        # ── Walking: arms swing against the legs, head bobs, body leans into speed and turns ──
        dtw = 0.0 if self._walk_last_t is None else max(0.0, min(0.1, t - self._walk_last_t))
        self._walk_last_t = t
        walk_mag = min(1.0, max(abs(self._loco_forward), abs(self._loco_strafe)))
        k = 1.0 - math.exp(-dtw * 6.0)
        prev_fwd = self._fwd_smooth
        self._fwd_smooth += (self._loco_forward - self._fwd_smooth) * k
        self._walk_amp += (walk_mag - self._walk_amp) * k
        self._turn_smooth += (self._loco_turn - self._turn_smooth) * k
        accel = (self._fwd_smooth - prev_fwd) / dtw if dtw > 0.0 else 0.0  # stick units per second
        if walk_mag > 0.05:
            self._stride_phase += dtw * (4.0 + 4.0 * walk_mag)  # steps slow down with her speed
        amp = self._walk_amp
        if amp > 0.03 and act in ("idle", "cutesy_idle", "stare_smug"):
            ph = self._stride_phase
            direction = 1.0 if self._fwd_smooth >= 0.0 else -1.0
            # 0.20 here ends up ~18 cm of total swing at a brisk walk once the arm smoothing has rounded it off
            # The springs round the swing off less than the old smoothing did, so it starts smaller
            # there and ends up the same ~18 cm.
            swing_size = 0.118 if self.natural else 0.20
            swing = math.cos(ph) * swing_size * amp * direction   # left hand back while the left foot is forward
            h_y += (abs(math.sin(ph)) - 0.5) * 0.065 * amp  # two bobs per stride (~1.2 cm after smoothing)
            h_x += math.sin(ph) * 0.012 * amp
            lean = self._fwd_smooth * 2.5 + max(-4.0, min(4.0, accel * 3.0))  # into speed-ups, back when braking
            h_pitch -= lean
            h_z -= 0.012 * lean
            h_roll += self._turn_smooth * 4.0 + math.sin(ph) * 1.2 * amp     # bank into turns
            h_yaw -= self._turn_smooth * 7.0                                 # eyes lead the turn
            l_z += swing
            r_z -= swing
            l_y += (abs(math.cos(ph)) * 0.02 - 0.03) * amp
            r_y += (abs(math.cos(ph)) * 0.02 - 0.03) * amp
            l_x -= 0.02 * amp
            r_x += 0.02 * amp
            l_pitch += swing * 60.0
            r_pitch -= swing * 60.0

        # ── Emotion body language (head posture) while not mid-gesture ──────
        emo_pitch, emo_roll, emo_gain, emo_tempo = EMOTION_POSE.get(self.emotion, EMOTION_POSE["neutral"])
        nodding = listening and not speaking and not thinking
        natural_nod = self._nods.value(t, nodding) if self.natural else 0.0   # asked every frame: it keeps time
        if act in ("idle", "cutesy_idle", "stare_smug"):
            h_pitch += emo_pitch
            h_roll += emo_roll
            if thinking and not speaking:
                # Thinking glance: eyes/head drift up and to one side
                h_yaw += 15.0 * self.think_side
                h_pitch += 9.0
                h_roll += 4.0 * self.think_side
            elif listening and not speaking:
                # Attentive listening: soft downward nods + slight interested tilt. Natural movement
                # nods in small irregular clusters; the old way is one nod a second, like a metronome.
                if self.natural:
                    nod = natural_nod
                else:
                    nod = max(0.0, math.sin(t * 2.0 * math.pi * 0.85)) ** 3
                h_pitch -= 4.5 * nod
                h_roll += 3.0

        # ── Audio-Synced Conversational Hand & Head Talking Overlay ────────
        beats = self._beats if self.natural else None
        # Natural movement, and her voice is not here yet: she waits, instead of gesturing to a made-up rhythm
        waiting = beats is not None and not self._speech_env
        talking = speaking and act in ("idle", "cutesy_idle", "stare_smug") and not waiting
        if talking:
            # Driven by live 60 Hz RMS speech envelope so nods & hand gestures match real syllables!
            # Emotion scales how big/fast she gestures (excited = big & quick, sad/soft = small & slow)
            energy = min(1.25, self._current_speech_energy(t) * emo_gain)
            talk_t = t * 4.2 * emo_tempo
        if talking and beats is not None:
            # Natural movement: her hands rest in a talking position and one of them strokes on each
            # stressed syllable (planned ahead from the loudness curve, so the hand is already moving
            # when the syllable lands). In a pause they go back down. Loudness still moves her head, less.
            t_rel = t - self._speech_start_ts
            s = min(1.25, natural_motion.stroke(beats, t_rel + natural_motion.HAND_LAG_S) * emo_gain)
            h_pitch += 0.5 * (-energy * 6.5 + math.sin(talk_t) * (1.5 + energy * 3.0)) - 5.0 * s
            h_roll += 0.5 * math.cos(talk_t * 0.7) * (2.5 + energy * 5.5)
            h_z -= energy * 0.0125
            # (a stroke starts before its syllable is heard, so it may begin while she is still silent)
            if s > 0.0 or natural_motion.voiced_recently(self._speech_env, t_rel, self._speech_fps):
                ls = s if self._talk_lead <= 0 else s * 0.35
                rs = s if self._talk_lead >= 0 else s * 0.35
                l_x, l_y, l_z = l_x + 0.01 - 0.07 * ls, l_y + 0.03 + 0.16 * ls, l_z - 0.06 - 0.10 * ls
                r_x, r_y, r_z = r_x - 0.01 + 0.07 * rs, r_y + 0.05 + 0.16 * rs, r_z - 0.06 - 0.10 * rs
                l_pitch, r_pitch = 22.0 + 18.0 * ls, 24.0 + 22.0 * rs
        elif talking:
            h_pitch += -energy * 6.5 + math.sin(talk_t) * (1.5 + energy * 3.0)
            h_roll += math.cos(talk_t * 0.7) * (2.5 + energy * 5.5)
            h_z -= energy * 0.025
            lift = 0.03 + energy * 0.14
            l_y = _lerp(l_y, 1.24 + lift * 0.7 + math.sin(talk_t) * 0.03 * energy, 0.80)
            r_y = _lerp(r_y, 1.26 + lift + math.cos(talk_t * 1.1) * 0.04 * energy, 0.88)
            l_z = _lerp(l_z, -0.22 - energy * 0.08 + math.cos(talk_t) * 0.03, 0.80)
            r_z = _lerp(r_z, -0.24 - energy * 0.10 + math.sin(talk_t) * 0.04, 0.88)
            l_x = -0.22 - energy * 0.07 * abs(math.sin(talk_t * 0.8))
            r_x =  0.22 + energy * 0.08 * abs(math.cos(talk_t * 0.9))
            l_pitch = 22.0 + energy * 18.0
            r_pitch = 24.0 + energy * 22.0

        # ── Smooth Per-Channel Exponential Pose Blending (Zero 1-Frame Snapping) ──
        dy = self.eye_height - AUTHORED_EYE_HEIGHT  # whole upper body moves with her real eye height
        target = [
            h_x, h_y + dy, h_z, h_pitch, h_yaw, h_roll,
            l_x, l_y + dy, l_z, l_pitch, l_yaw, l_roll,
            r_x, r_y + dy, r_z, r_pitch, r_yaw, r_roll,
        ]
        if self._smooth_state is None or self._last_pose_t is None:
            self._smooth_state = list(target)
            self._springs.reset()
        elif self.natural:
            # Springs instead of one-speed gliding: ease in, a little overshoot, settle. A new gesture
            # starts with a short wind-up measured from where her hands are right now.
            key = (act, self.action_started) if gesture else ("idle", 0.0)
            if key != self._gesture_key:
                self._gesture_key = key
                if not gesture:
                    self._windup_start = None
                    self._springs.set_lead_hand(0)
                else:
                    self._windup_start, self._windup_t0 = list(self._smooth_state), t
                    self._springs.set_lead_hand(self._variation.lead)
            if self._windup_start is not None:
                target = natural_motion.wind_up(self._windup_start, target, t - self._windup_t0)
            self._springs.step(self._smooth_state, target, t - self._last_pose_t)
        else:
            dt_frame = max(0.001, min(0.10, t - self._last_pose_t))
            # Natural relaxed biomechanical speeds: smooth neck glide, weighted arm arcs, gentle torso sway
            a_pos = 1.0 - math.exp(-dt_frame * 4.2)
            a_head_rot = 1.0 - math.exp(-dt_frame * 5.6)
            a_arm = 1.0 - math.exp(-dt_frame * 5.0)
            alphas = (
                a_pos, a_pos, a_pos, a_head_rot, a_head_rot, a_head_rot,
                a_arm, a_arm, a_arm, a_arm, a_arm, a_arm,
                a_arm, a_arm, a_arm, a_arm, a_arm, a_arm,
            )
            cur = self._smooth_state
            for i in range(18):
                cur[i] += (target[i] - cur[i]) * alphas[i]
        self._last_pose_t = t

        (
            h_x, h_y, h_z, h_pitch, h_yaw, h_roll,
            l_x, l_y, l_z, l_pitch, l_yaw, l_roll,
            r_x, r_y, r_z, r_pitch, r_yaw, r_roll,
        ) = self._smooth_state

        hq = euler_deg_to_quat(h_pitch, h_yaw, h_roll)
        lq = euler_deg_to_quat(l_pitch, l_yaw, l_roll)
        rq = euler_deg_to_quat(r_pitch, r_yaw, r_roll)

        out = [
            h_x, h_y, h_z, *hq,
            l_x, l_y, l_z, *lq,
            r_x, r_y, r_z, *rq,
        ]
        if self._clips is not None:
            # A clip plays for the actions it covers (her wave), and its idle while she just stands there
            still = (self._walk_amp < 0.03
                     and max(abs(self._loco_forward), abs(self._loco_strafe), abs(self._loco_turn)) < 0.05)
            calm = (still and act in ("idle", "cutesy_idle") and not speaking and not listening
                    and not thinking and t >= self._touched_until)
            try:
                out = self._clips.apply(out, t, action=act, action_started=self.action_started,
                                        action_until=self.action_until, calm=calm, eye_height=self.eye_height)
            except Exception as e:
                self._clips = None
                print(f"[body] Unity motion clips switched off after an error ({type(e).__name__}: {e})")
        return out

    def _poses_or_fallback(self, t: float) -> list[float]:
        """One frame. If the natural-movement code ever raises, her body must not freeze mid-stream:
        natural movement is switched off for the rest of this run and the frame is done the old way."""
        try:
            out = self._compute_poses(t)
        except Exception as e:
            if not self.natural:
                raise
            self.natural = False
            print(f"[body] natural movement switched off after an error ({type(e).__name__}: {e}); "
                  "she moves the old way until the next restart")
            out = self._compute_poses(t)
        return self._fit_to_body(out)

    def set_body_fit(self, fit: "body_fit.Fit | None") -> None:
        """The proportions of the avatar she now wears (None = an avatar nobody measured). Off: VRCHAT_BODY_FIT=false."""
        self.body_fit = fit if fit is not None and body_fit.enabled() else None

    def _fit_to_body(self, floats: list[float]) -> list[float]:
        """Last step before the pose is streamed: her hands at the same share of THIS avatar's arm reach."""
        fit = self.body_fit
        if fit is None:
            return floats
        try:
            # a clip that carries the recorded arm's shape gets it rebuilt on her own arm (see body_fit.py)
            return body_fit.fit_hands(floats, fit, self.eye_height, arms=getattr(self._clips, "shape", None))
        except Exception as e:
            self.body_fit = None
            print(f"[body] body fit switched off after an error ({type(e).__name__}: {e}); "
                  "her poses go out as written until she changes avatar or restarts")
            return floats

    def _loop(self):
        sent_pause_packet = False
        while self._running:
            if self.paused and sent_pause_packet:
                # Wrong-account guard: headset/hands frozen, sticks released, nothing streamed
                time.sleep(1.0 / 60.0)
                continue
            if self.paused:
                self.reset_locomotion()  # final packet has every stick/button at zero
            sent_pause_packet = self.paused
            t = time.monotonic()
            floats = self._poses_or_fallback(t)
            floats.extend([
                self._loco_strafe,
                self._loco_forward,
                self._loco_turn,
                self._loco_jump,
            ])
            # 25 floats: head + both hands (7 each) + 4 locomotion. driver_luna also accepts the old
            # 46/48-float packets that carried waist + feet; she no longer has leg trackers.
            try:
                pkt = struct.pack(f"<{len(floats)}f", *floats)
                self.sock.sendto(pkt, self.addr)
            except Exception:
                pass
            time.sleep(1.0 / 60.0)
