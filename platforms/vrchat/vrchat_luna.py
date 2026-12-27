"""
Luna in VRChat — Autonomous Companion with Eyes (AI Vision), Ears (Mic + World Audio),
Mind (Spontaneous Thoughts), and Body (OSC Locomotion).

Capabilities:
  1. AI Vision (`platforms/vrchat/vision.py`):
     * Captures Luna's VRChat window in real time (even when behind your main window).
     * Uses multimodal `qwen/qwen3.8-27b` + OpenCV wall detection so she can
       describe avatars, outfits, mirrors, and room details, avoid walking into
       walls, and visually turn/walk toward people she sees on screen!

  2. Dual Ears (Your Mic + Other VRChat Players):
     * Listens to your microphone (`VRCHAT_LISTEN_DEVICE` / default mic).
     * Hears nearby players through what her own VRChat plays (process_audio.py), never
       Discord or the rest of the PC. Off: VRCHAT_WORLD_EARS=off.

  3. Autonomous Mind & Body:
     * Tails VRChat's local log file for world changes and player joins/leaves.
     * Roams, glances around, hops, approaches people she sees, and initiates
       conversations on her own.
"""
import argparse
import asyncio
import ctypes
import itertools
import json
from difflib import SequenceMatcher
import logging
import os
import random
import re
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Awaitable, Callable

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import luna  # noqa: E402,F401  (loads project .env)
from luna import console_view  # noqa: E402
from luna.brain import AIHandler  # noqa: E402
from luna.core.intent import is_luna_mentioned  # noqa: E402
from platforms.vrchat.motion import FOLLOW_STOP_HR, MotionLearner, compute_approach  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402
from platforms.vrchat.osc import CHATBOX_LIMIT, VRChatOSC, detect_movement_request  # noqa: E402
from platforms.vrchat.skills import SKILLS, engaged_skills, run_skill, stay_engaged_enabled  # noqa: E402
from platforms.vrchat.avatar_sense import AvatarSense  # noqa: E402
from platforms.vrchat import body_fit, radar_log  # noqa: E402
from platforms.vrchat import speech_check, stt_budget, talk_gate  # noqa: E402
from platforms.vrchat import one_reply, reply_guard  # noqa: E402
from platforms.vrchat import reflect  # noqa: E402
from platforms.vrchat import chatbox_filter, crowd, ear_gate, hearing, mic_key, quiet_mode, turn_taking, voices  # noqa: E402
from platforms.vrchat import turn_end  # noqa: E402
from platforms.vrchat import stay_close  # noqa: E402
from platforms.vrchat import personal_space  # noqa: E402
from platforms.vrchat import radar_face  # noqa: E402
from platforms.vrchat import turn_size  # noqa: E402
from platforms.vrchat import wall_sense  # noqa: E402
from platforms.vrchat import group_talk  # noqa: E402
from platforms.vrchat import initiative, solo_talk  # noqa: E402
from platforms.vrchat import lean_stare, rps  # noqa: E402
from platforms.vrchat import stare_prank  # noqa: E402
from platforms.vrchat import emotes  # noqa: E402
from platforms.vrchat import mood  # noqa: E402
from platforms.vrchat import body_pick, listen_react  # noqa: E402
from platforms.vrchat import gemini_ears, local_ears  # noqa: E402
from platforms.vrchat import reply_wording  # noqa: E402
from platforms.vrchat import visits  # noqa: E402
from platforms.vrchat.flags import env_flag  # noqa: E402
from platforms.vrchat.group_gaze import GroupGaze, group_gaze_enabled  # noqa: E402
from platforms.vrchat import eye_contact, eye_focus  # noqa: E402
from platforms.vrchat.launcher import (  # noqa: E402
    LUNA_H, LUNA_W, configure_vrchat_registry_for_luna, ensure_luna_vrchat_window, kill_other_luna_brains,
    mute_luna_vrchat_process, travel_luna_to_instance,
)
from platforms.vrchat.avatar_profile import (  # noqa: E402
    ConfigWatch, avatar_profile_enabled, load_avatar, load_avatar_data, luna_params, startup_avatar_id,
    touch_sensors,
)
from platforms.vrchat.games import GameManager, games_enabled  # noqa: E402
from platforms.vrchat.touch import TouchReactor, touch_enabled  # noqa: E402
from platforms.vrchat.vision import (  # noqa: E402
    VRChatVision,
    bubble_over_avatar,
    box_offsets,
    capture_luna_vrchat_frame,
    detect_avatars_yolo,
    detect_nametag_2d,
    is_facing_blank_wall,
    is_visual_question,
    looks_like_vrchat_menu,
    read_chatbox_bubbles,
)
from platforms.vrchat.world_watcher import (  # noqa: E402
    VRChatWorldState,
    get_target_instance_for_luna,
    remember_join,
    watch_vrchat_logs,
)

HOST_NAME = os.getenv("VRCHAT_HOST_NAME", "Kai")


log = logging.getLogger("luna.vrchat")

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_WORD_RE = re.compile(r"[a-z0-9']+")


def _word_set(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall((text or "").lower()) if len(w) > 1 or w in ("i", "a")}


def _norm_text(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())

LATENCY_LOG_PATH = Path(__file__).resolve().parent / "latency_log.jsonl"

# ── Single Speech Conductor: every reason to talk becomes a LunaEvent ──────
# Lower number = higher priority. Only conductor_loop() ever generates + speaks,
# so two voices / two PTT presses can never overlap.
P_CHAT = 1      # Anyone talking to Luna (Kai's mic/console, world-ears, chatbox): first come, first served
CHAT_TTL_S = 15.0
P_EVENT = 3     # World change, player join, startup greeting
P_IDLE = 4      # Autonomous spontaneous thought

# Ordered timing marks recorded per reply; label = name of the segment ENDING at that mark.
_LATENCY_MARKS = (
    ("spoke_end", None),
    ("heard", "endpoint"),
    ("stt", "stt"),
    ("picked", "wait"),
    ("vision", "vision"),
    ("llm", "llm"),
    ("tts", "tts"),
    ("voice", "start"),
)

_event_seq = itertools.count()


@dataclass(order=True)
class LunaEvent:
    priority: int
    seq: int = field(default_factory=lambda: next(_event_seq))
    kind: str = field(compare=False, default="chat")  # "chat" (someone said something) | "prompt" (internal)
    user: str = field(compare=False, default="")
    text: str = field(compare=False, default="")
    heard: bool = field(compare=False, default=False)
    created: float = field(compare=False, default_factory=time.time)
    ttl: float = field(compare=False, default=12.0)
    action: str | None = field(compare=False, default=None)
    tag: str = field(compare=False, default="luna")
    # For "prompt" events: built right before generation so vision/context is fresh.
    make: Callable[[], Awaitable[tuple[str | None, str | None]]] | None = field(compare=False, default=None)
    timing: dict = field(compare=False, default_factory=dict)


# After seeing VRChat's menu in her window, ignore chatbox text this long (menus fade in and out)
MENU_QUIET_S = 4.0
# How long to use Google STT after Groq's speech-to-text says 429 (too many requests)
STT_RATE_LIMIT_PAUSE_S = 30.0
# Libraries that log every single web request at INFO; only their warnings are worth showing
_NOISY_LOGGERS = ("httpx", "httpcore", "groq", "urllib3", "openai")


def quiet_noisy_loggers(level: str | None = None):
    """Hide per-request INFO lines (LUNA_LOG_LEVEL=DEBUG shows them again)."""
    if (level or os.getenv("LUNA_LOG_LEVEL", "INFO")).upper() != "DEBUG":
        for name in _NOISY_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)


# Exit code that tells the launcher .bat to start a fresh brain right away (with --resume)
RESTART_EXIT_CODE = 3


# Idle thoughts that never require knowing what she sees (no forced visual details = no invented ones)
AUTONOMOUS_THOUGHT_PROMPTS = [
    "Things went quiet. Share a short spontaneous thought or a playful opinion, in character.",
    "Announce a strong, slightly ridiculous opinion about anything, stated as plain fact.",
    "Bring up something from your long-term memory (only if there is one) and give your verdict on it.",
    "Make a short playful remark about being an AI hanging out in VRChat, without describing the room.",
]


def parse_args():
    p = argparse.ArgumentParser(description="Luna AI in VRChat — Autonomous Companion with Vision & Voice")
    p.add_argument("--host", type=str, default=None, help="VRChat OSC target IP (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=None, help="VRChat OSC target port (default: 9002 or VRCHAT_OSC_PORT)")
    p.add_argument("--ptt", action="store_true", default=False, help="Force OSC push-to-talk (/input/Voice) ON while Luna speaks (default: ON unless VRCHAT_PTT=false)")
    p.add_argument("--no-ptt", action="store_true", default=False, help="Never send /input/Voice (use when Luna's VRChat mic is Toggle / Open Mic)")
    p.add_argument("--listen", action="store_true", help="Listen on microphone (and optional world audio) via STT")
    p.add_argument("--wake-word", action="store_true", help="Only answer heard speech that mentions 'Luna'")
    p.add_argument("--no-voice", action="store_true", help="Chatbox only, no TTS audio")
    p.add_argument("--no-vision", action="store_true", help="Disable AI vision screen capture")
    p.add_argument("--no-autonomy", action="store_true", help="Disable autonomous roaming and spontaneous thoughts")
    p.add_argument("--chill", action="store_true", help="Start in stay-put mode (subtle idle movement, no roaming)")
    p.add_argument("--think-every", type=int, default=38, help="Average seconds between autonomous thoughts (default: 38)")
    p.add_argument("--no-launch", action="store_true", help="Do not auto-launch missing VRChat windows on startup")
    p.add_argument("--resume", action="store_true",
                   help="Brain-only restart: leave SteamVR + her VRChat as they are, say a short 'I'm back'")
    p.add_argument("--vr", action="store_true", help="Launch Luna in SteamVR 6-DOF Virtual Headset + Hands mode (driver_luna)")
    p.add_argument("--world-ears", type=str, default=None, help="No longer used (kept so old saved launch flags still start): she hears players through her own VRChat")
    p.add_argument("--always-listen", action="store_true", help="Start in Always-Listen (Open Mic) mode instead of VRChat Talk-Only (Hold V) mode")
    p.add_argument("--list-devices", action="store_true", help="Print audio device names and exit")
    return p.parse_args()


def list_devices():
    import sounddevice as sd
    print("\nOUTPUT devices (use for VRCHAT_AUDIO_DEVICE):")
    for d in sd.query_devices():
        if d["max_output_channels"] > 0:
            print("   ", d["name"])
    try:
        import speech_recognition as sr
        print("\nINPUT devices (use for VRCHAT_LISTEN_DEVICE):")
        for name in sr.Microphone.list_microphone_names():
            print("   ", name)
    except Exception as e:
        print(f"\n(speech_recognition unavailable: {e})")


class LunaInVRChat:
    def __init__(self, args):
        self.args = args
        self.use_vr = getattr(args, "vr", False) or env_flag("VRCHAT_VR_MODE", False)
        self.osc = VRChatOSC(
            host=getattr(args, "host", None),
            port=getattr(args, "port", None),
            use_vr=self.use_vr,
        )
        # How her last minute or two went: tilts which idle, fidget and emote she picks (mood.py)
        self.mood = mood.Mood(say=print)
        self.osc.anims.lingering = self.mood.now
        self.world = VRChatWorldState(self_name=os.getenv("VRCHAT_LUNA_USER", "Luna") or "Luna")
        if getattr(args, "chill", False):
            self.world.set_behavior("chill", "hanging out in place")
        self.visits = visits.make(self.world)   # who she has met before (visits.py)
        self.ai = AIHandler(world_state=self.world)
        self.vision = None if getattr(args, "no_vision", False) else VRChatVision()
        self.events: asyncio.PriorityQueue[LunaEvent] = asyncio.PriorityQueue()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.speaking = False
        self.busy = False  # True while the conductor is thinking OR speaking
        self.thinking = False  # working out a reply (thinking glance), cleared at first sound
        # For her VRChat-only ears (ear_gate.py): when Kai's avatar made sound, when she spoke, what the mic heard
        self._kai_voice_log = ear_gate.ActivityLog()
        self._kai_voice_level = ear_gate.VoiceLevel()   # really talking vs. his mic hearing the room
        self._kai_mic_log = ear_gate.ActivityLog()      # when his microphone heard a sentence
        self._self_voice_log = ear_gate.ActivityLog()
        self._mic_heard: list[tuple[float, set[str]]] = []
        self._world_heard: list[tuple[float, set[str]]] = []
        self._world_voice_log = ear_gate.ActivityLog()  # when her VRChat ears heard any voice (turn_taking.py)
        self._last_question_ts = 0.0                    # when she last asked something
        # Glues a sentence your pause cut in half back together before she answers (ear_gate.FragmentJoiner)
        self._mic_joiner = ear_gate.FragmentJoiner(
            self._emit_mic_line, still_talking=lambda: time.time() - self._kai_voice_log.last() < 0.7)
        self._bg_tasks: set = set()
        self.motion = MotionLearner()
        self._approach_goal: tuple[float, float] | None = None  # (stop_hr, deadline) during a hug walk-up
        self._hr_rate = 0.0
        self.osc.approach_hook = self.approach_until
        # Her "will": she picks body goals from skills.py herself, without an LLM request, and every line
        # she says unprompted comes out of one small hourly budget (initiative.py). VRCHAT_WILL=false -> no will
        self.will_enabled = env_flag("VRCHAT_WILL")
        self.unprompted = initiative.Budget()
        self._will_wake: asyncio.Event | None = None
        self._recent_goals: list[str] = []
        self._last_join: tuple[str, float] = ("", 0.0)
        self._will_spoke_ts = 0.0
        self._lost_wake_sent = False
        # Her own avatar's parameters (127.0.0.1:9003): feel touch (touch.py), later body awareness
        self.avatar = AvatarSense(self_set_ts=self.osc.recent_self_sets)
        # Eyes lock onto one person (track IDs across frames)
        self.person_tracker = PersonTracker()
        self._trk_last_yaw: float | None = None
        self._body_turn_ts = 0.0   # when her body last turned (the tracker allows bigger jumps then)
        self._lock_since = 0.0     # when her eyes last locked onto a new person
        self._nearest_hr: float | None = None   # how much of her view the closest body in sight fills
        # In a conversation her legs stay put unless the person really walks away (stay_close.py)
        self.stay_close = stay_close.make()
        # The last check on her forward stick: she stops in front of people (personal_space.py)
        self.personal_space = personal_space.for_avatar(self.avatar, self.osc.vr_tracker.head_yaw if self.use_vr else None)
        if self.personal_space is not None:
            self.osc.forward_gate = self.personal_space.gate
        wall_sense.attach(self)     # the wall rays on her avatar: self.walls (steering only with VRCHAT_WALLS)
        # Her head sensors turn her to face someone beside or behind her (radar_face.py)
        self.radar_face = radar_face.make(self.avatar.get)
        # In a group: who gets her eyes and for how long (group_gaze.py), when she answers or just
        # listens (crowd.py), and whose voice is whose (voices.py). Each has its own off switch.
        self.group_gaze = (GroupGaze(self.person_tracker)
                           if group_gaze_enabled() else None)
        # Her person stays her person when the detector blinks (eye_contact.py)
        self.eye_contact = (eye_contact.EyeContact(self.person_tracker, self.group_gaze)
                            if eye_contact.enabled() else None)
        # Two or three people around her: whose body is whose, and her one target (group_talk.py)
        self.group = group_talk.make(self)
        # A name only when it does work, and no account tags out loud (reply_wording.py)
        self.wording = reply_wording.make()
        self.crowd = crowd.Crowd() if crowd.enabled() else None
        self.quiet = quiet_mode.QuietMode()   # "stop talking" works (quiet_mode.py)
        self._others_spoke_ts = 0.0           # last time a player other than Kai was heard in the room
        self.voice_book = voices.VoiceBook()
        self.voice_embedder = voices.VoiceEmbedder()
        # Face whoever is talking: nametags seen by the chatbox OCR -> name: (body-relative bearing, ts)
        self.face_speaker_enabled = env_flag("VRCHAT_FACE_SPEAKER")
        # Mini-games (games.py) and body awareness from her avatar's own parameters (stuck / seated / falling)
        self.games = GameManager() if games_enabled() else None
        self.body_sense_enabled = env_flag("VRCHAT_BODY_SENSE")
        self.is_seated = False
        self._stuck_until = 0.0
        self._push_since: float | None = None
        self._air_since: float | None = None
        self._last_unstick_ts = 0.0
        self._last_fall_ts = 0.0
        self._nametag_seen: dict[str, tuple[float, float]] = {}
        self._facing: tuple[str, float] = ("", 0.0)
        self.touch = TouchReactor(self)
        self.avatar_watch = ConfigWatch()   # says once when VRChat's saved OSC list is older than her avatar
        if getattr(args, "no_ptt", False):
            self.use_ptt = False
        elif getattr(args, "ptt", False):
            self.use_ptt = True
        else:
            self.use_ptt = env_flag("VRCHAT_PTT")
        self.last_activity = time.time()
        self.last_user_activity = 0.0
        self.last_join_greet = 0.0
        self.last_auto_travel = 0.0
        self.autonomy_enabled = not getattr(args, "no_autonomy", False)
        self._muted_luna_pids: set[int] = set()
        # Luna's recently spoken sentences as (word set, normalized text), for echo filtering
        self._recent_self: list[tuple[float, set[str], str]] = []   # (when, words, squashed text) of her lines
        self._seen_chatboxes: dict[str, float] = {}
        self._scenery_texts: set[str] = set()  # world text (signs) mistaken for chat; reset per world
        self._last_speak_end_ts: float = 0.0
        # VRChat Talk-Gate Toggle: when True, Luna ONLY hears you when you talk in VRChat (Hold V or unmute in VRChat).
        # Press F8 anytime (or type 'toggle' in console) to switch between VRC-Talk-Only and Always-Listen!
        self.vrc_talk_only = not getattr(args, "always_listen", False)
        self.last_vrc_talk_ts = 0.0
        self.vrc_is_unmuted = False
        self._talk_gate = talk_gate.TalkGate()   # ... also with VRChat's microphone on Toggle (talk_gate.py)
        self.voice = None
        if not getattr(args, "no_voice", False):
            from luna.voice import VoiceHandler
            vrc_cable = os.getenv("VRCHAT_AUDIO_DEVICE", "CABLE Input").strip()
            if not env_flag("VRCHAT_MONITOR"):
                self.voice = VoiceHandler()
                self.voice.audio_device = vrc_cable
            else:
                self.voice = VoiceHandler(mirror_device=vrc_cable)
            self.voice.set_audio_device()

    # ── Inputs (Console + Your Mic + VRChat World Players Audio) ───────────

    def toggle_ear_mode(self):
        """Toggles between VRChat Talk-Only (Hold V / Unmuted in VRC) and Always-Listen (Open Mic)."""
        self.vrc_talk_only = not self.vrc_talk_only
        mode_str = "VRCHAT TALK ONLY (Hold V in VRChat to talk to Luna)" if self.vrc_talk_only else "ALWAYS LISTEN (Open Mic - hears you anytime)"
        print(f"\n[ears-toggle] Switched Ear Mode -> {mode_str}")

    def _start_vrc_talk_and_hotkey_monitor(self):
        """
        Monitors:
          1. 'V' key (VRChat Push-To-Talk) via Win32 GetAsyncKeyState so Luna knows when
             you are actively talking inside VRChat.
          2. 'F8' global hotkey so you can toggle between VRChat Talk-Only mode and
             Always-Listen mode anytime without leaving VRChat!
          3. Your main VRChat's OSC output port (127.0.0.1:9001) for /avatar/parameters/MuteSelf
             and /avatar/parameters/Voice in case you use Toggle-Mute in VRChat.
        """
        def _osc_mute_watcher():
            try:
                from pythonosc.dispatcher import Dispatcher
                from pythonosc.osc_server import BlockingOSCUDPServer

                disp = Dispatcher()

                def _on_mute(_addr, val):
                    self._gate().mute(bool(val), time.time())
                    self.vrc_is_unmuted = not bool(val)
                    if self.vrc_is_unmuted:
                        self.last_vrc_talk_ts = time.time()

                def _on_voice(_addr, val):
                    self._kai_voice_msg_ts = time.time()   # the meter is reporting (speech_check.py)
                    try:
                        self._gate().voice(float(val), time.time())
                        if float(val) > 0.02:
                            self.last_vrc_talk_ts = time.time()
                        if self._kai_voice_level.is_talking(float(val), time.time()):
                            self._kai_voice_log.mark(time.time())  # he's really speaking (not room noise)
                            if not getattr(self, "_kai_voice_seen", False):
                                self._kai_voice_seen = True
                                print("[world-ears] Getting your avatar's voice signal: your own voice "
                                      "won't be answered twice.")
                    except (TypeError, ValueError):
                        pass

                disp.map("/avatar/parameters/MuteSelf", _on_mute)
                disp.map("/avatar/parameters/Voice", _on_voice)
                srv = BlockingOSCUDPServer(("127.0.0.1", 9001), disp)
                srv.serve_forever()
            except Exception as e:
                log.warning(
                    "OSC mute watcher could not listen on 127.0.0.1:9001 (%s). "
                    "Another OSC app may own that port; Talk-Only mode will rely on the V key only.", e
                )

        threading.Thread(target=_osc_mute_watcher, daemon=True).start()

        if sys.platform != "win32":
            return

        def _key_watcher():
            import ctypes
            user32 = ctypes.windll.user32
            VK_V = 0x56
            VK_F8 = 0x77
            f8_was_down = False
            while True:
                # Track V (VRChat Push-To-Talk key)
                if user32.GetAsyncKeyState(VK_V) & 0x8000:
                    self.last_vrc_talk_ts = time.time()
                    self._gate().key(time.time())

                # Track F8 toggle hotkey (edge-triggered)
                f8_down = bool(user32.GetAsyncKeyState(VK_F8) & 0x8000)
                if f8_down and not f8_was_down:
                    self.toggle_ear_mode()
                f8_was_down = f8_down
                time.sleep(0.025)

        threading.Thread(target=_key_watcher, daemon=True).start()

    UNKNOWN_SPEAKER = crowd.UNKNOWN

    def _world_speaker_label(self) -> str:
        """
        Who probably spoke, for audio heard through the speakers (Kai's own voice never comes through
        there). Exactly one other player in the room -> them; otherwise admit we don't know.
        """
        return crowd.sole(self.world.other_players()) or self.UNKNOWN_SPEAKER

    def _only_kai_here(self) -> bool:
        """Kai is the only other player in the room: any voice her VRChat plays is his (the mic has it)."""
        players = self.world.snapshot()["players"]
        return bool(players) and all(self.world.is_host_player(p) for p in players)

    def _room_size(self, now: float | None = None) -> str:
        """'pair' (old one-on-one rules), 'group' or 'crowd' (crowd.py)."""
        if getattr(self, "crowd", None) is None:
            return "pair"
        now = time.time() if now is None else now
        return crowd.room_size(len(self.world.other_players()),
                               self._world_voice_log.coverage(now - 10.0, now))

    def _voice_label(self, voice_fut, text: str, fallback: str) -> str:
        """Who said a line heard in the room, going by their voice (voices.py). Listener thread."""
        if voice_fut is None:
            return fallback
        try:
            emb, voiced = voice_fut.result(timeout=1.5)
        except Exception:
            return fallback
        others = self.world.other_players()
        heard = self.voice_book.identify(emb, voiced, others, time.time())
        label = heard.label or fallback
        named = self.voice_book.name_from_intro(heard.label, text, others)
        if named:
            label = named
            print(f"[voice-id] that voice is {named} (they said so)")
        elif heard.how == "named":
            print(f"[voice-id] new voice, and {label} is the only one not heard yet: that's them")
        log.info("[voice-id] %s (%s, score %.2f, %.1fs of voice)", label, heard.how, heard.score, voiced)
        return label

    def _glance_at(self, who: str):
        """Someone spoke, but not to her: remember them as the next person to glance at."""
        if getattr(self, "group_gaze", None) is not None and getattr(self, "face_speaker_enabled", False):
            self._bg(self.face_speaker(who, role="heard"))

    def _remember_self_sentence(self, text: str):
        norm = _norm_text(text)
        if norm and text.strip().endswith("?"):
            self._last_question_ts = time.time()
        if norm:
            self._recent_self = (self._recent_self + [(time.time(), rps.unecho(_word_set(text)), norm)])[-12:]

    def _is_own_chatbox_echo(self, text: str, window_s: float = 90.0) -> bool:
        """Her own chatbox bubble read back by OCR: often cut off mid-word, spaces lost, spanning two
        sentences ("aying Kai feels likea", "sterywordpuzzle!"). Word matching misses those, so look
        for the squashed text inside her recent lines joined together (tolerating OCR typos)."""
        if self._is_own_echo(text):
            return True
        norm = _norm_text(text)
        if len(norm) < 10:
            return False  # a friend repeating one of her words ("mystery") is not an echo
        now = time.time()
        recent = [n for ts, _w, n in self._recent_self if now - ts < window_s]
        if not recent:
            return False
        joined = "".join(recent)
        if norm in joined:
            return True
        m = SequenceMatcher(None, norm, joined, autojunk=False).find_longest_match(0, len(norm), 0, len(joined))
        return m.size >= 0.75 * len(norm)

    def _is_own_echo(self, text: str) -> bool:
        """
        True if `text` (a transcript or chatbox bubble) is just Luna's own recent speech coming back
        through world audio. Longer lines: >=60% of their words appear in one recent sentence (or
        >=70% across her last 3). Short lines (1-2 words, e.g. "hi") only match an identical sentence.
        """
        words = _word_set(text)
        norm = _norm_text(text)
        if not norm or not self._recent_self:
            return False
        if len(words) < 3:
            return any(norm == s_norm for _ts, _w, s_norm in self._recent_self)
        for _ts, s_words, _n in self._recent_self:
            if len(words & s_words) / len(words) >= 0.6:
                return True
        recent_union = set().union(*(s for _ts, s, _n in self._recent_self[-3:]))
        return len(words & recent_union) / len(words) >= 0.7

    def enqueue(self, ev: LunaEvent):
        """Adds an event to the conductor queue. Must be called on the event loop thread."""
        self.events.put_nowait(visits.heard(self, ev))   # "forget me" is done on the way in

    IDLE_PRIORITY = P_IDLE   # for modules that queue a line of her own and can't import this file

    def enqueue_prompt(self, text: str, ttl: float = 6.0, tag: str = "luna", priority: int = P_EVENT, make=None):
        """Queues an internal prompt (used by touch.py, skills.py and solo_talk.py, which can't import LunaEvent)."""
        self.enqueue(LunaEvent(priority=priority, kind="prompt", ttl=ttl, tag=tag, text=text, make=make))

    def push(self, user: str, text: str, heard: bool, timing: dict | None = None):
        """
        Thread-safe: someone said something to Luna (mic, world-ears, chatbox OCR).
        Everyone gets the same priority, so replies go strictly in arrival order (seq).
        """
        assert self.loop is not None
        ev = LunaEvent(
            priority=P_CHAT,
            kind="chat",
            user=user,
            text=text,
            heard=heard,
            ttl=CHAT_TTL_S,
            timing=dict(timing or {}),
        )
        self.loop.call_soon_threadsafe(self._on_heard, ev)

    def _on_heard(self, ev: LunaEvent):
        self.enqueue(ev)
        self._heard_lines = (getattr(self, "_heard_lines", []) + [(ev.created, ev.user, ev.text)])[-8:]
        if ev.heard:    # a silent giggle or wave (listen_react.py)
            listen_react.heard(self, ev.user, ev.text, True, ev.timing.get("heard", ev.created))
        if ev.heard and getattr(self, "face_speaker_enabled", False):
            self._bg(self.face_speaker(ev.user, named=is_luna_mentioned(ev.text),   # look at them right away,
                                       since=ev.timing.get("spoke_end")))           # not only once she replies

    # ── Face whoever is talking ────────────────────────────────────────────

    def _nametag_for(self, user: str) -> str | None:
        """The account name whose nametag belongs to a speaker label ("Kai" -> his main account)."""
        if not user or user.startswith(self.UNKNOWN_SPEAKER) or self.world.is_self(user):
            return None
        return self.world.main_account if self.world.is_host_account(user) else user

    def _head_yaw_now(self) -> float:
        return self.osc.vr_tracker.head_yaw() if self.use_vr else 0.0

    def note_nametags(self, tags, head_yaw: float, now: float | None = None):
        """Remember where each player's nametag was (as a body-relative bearing, so head turns don't matter)."""
        now = time.time() if now is None else now
        for name, ox, _top in tags:
            if not self.world.is_self(name):
                self._nametag_seen[name.lower()] = (ox - head_yaw / 34.0, now)
        if getattr(self, "group", None) is not None:
            self.group.tags(tags, head_yaw, now)

    async def face_speaker(self, user: str, offset_x: float | None = None, role: str = "addressed",
                           named: bool = False, since: float | None = None) -> bool:
        """Lock her eyes on the person who is talking to her. Uses where their nametag was last read
        (or `offset_x`, e.g. their chat bubble). If they're out of view, turns toward the side they
        were last seen on. Returns True if she locked onto someone.
        role: 'heard' (spoke nearby) < 'addressed' (spoke to her) < 'answering' (she is replying)."""
        pt = getattr(self, "person_tracker", None)
        if pt is None or not self.face_speaker_enabled or self.world.wrong_account():
            return False
        if getattr(self, "group", None) is not None:
            done = await self.group.face(user, offset_x, role, named, since)
            if done is not None:
                return done   # two or more people around her: her one target decides (group_talk.py)
        now = time.time()
        name = self._nametag_for(user)
        key = (name or user or "?").lower()
        ox = offset_x
        seen = self._nametag_seen.get(name.lower()) if name else None
        if ox is None and seen is not None and now - seen[1] < 3.0:
            ox = seen[0] + self._head_yaw_now() / 34.0  # where that nametag is in her view right now
        gg = getattr(self, "group_gaze", None)
        if ox is None and name:
            # They are the only other player in the room: whoever she can see IS them. (Without this
            # she turned away from Kai, standing in front of her, to look for his nametag.)
            players = self.world.snapshot()["players"]
            bodies = gg.eligible() if gg is not None else [t for t in pt.tracks if t.seen_now]
            if len(players) == 1 and players[0].lower() == name.lower() and bodies:
                ox = max(bodies, key=lambda t: (t.box[2] - t.box[0]) * (t.box[3] - t.box[1])).cx / 320.0 - 1.0
        if gg is not None:
            # Group gaze decides: priorities, a minimum hold, and no lock unless a body is really there
            in_view = ox if ox is not None and abs(ox) <= 1.05 else None
            before = gg.home_id
            tid = gg.look_at(key, None if in_view is None else max(-1.0, min(1.0, in_view)), 640.0, now, role)
            if tid is not None:
                if gg.home_id == tid and tid != before:
                    print(f"[eyes] facing {user or 'the speaker'} (person #{tid})")
                return True
            if role == "heard":
                return False  # only a glance: never turn her body for it
        if self._facing[0] == key and now - self._facing[1] < 3.0:
            return False
        ec = getattr(self, "eye_contact", None)
        if ec is not None and ec.with_speaker(now, gg.bindings.get(key) if gg is not None else None,
                                              len(self.world.snapshot()["players"]) == 1):
            return True  # her detector blinked: they are right where she is looking, no turning away
        if gg is None and ox is not None and abs(ox) <= 1.05:
            before = pt.locked_id
            tid = pt.lock_nearest(max(-1.0, min(1.0, ox)), 640.0)
            if tid is not None:
                self._facing = (key, now)
                if tid != before:
                    self._ema_ox = None  # fresh target: don't blend with the previous person's position
                    print(f"[eyes] facing {user or 'the speaker'} (person #{tid})")
                return True
        # Not in view: turn toward where they were last seen, the next nametag scan will pick them up.
        # Once only: the stored bearing is relative to her body, so it is wrong as soon as she turns
        # (reusing it turned her the same way again on every line they said: she spun on the spot).
        side = ox if ox is not None else (seen[0] if seen is not None and now - seen[1] < 6.0 else None)
        if side is not None:
            side = radar_face.side_for(self, side, searching=True)   # her head sensors know the side better
        if side is not None and abs(side) > 0.3 and not self.osc._move_lock.locked() \
                and getattr(self, "_approach_goal", None) is None:
            self._facing = (key, now)
            if name:
                self._nametag_seen.pop(name.lower(), None)
            print(f"[eyes] turning {'right' if side > 0 else 'left'} to find {user}")
            await self.osc.turn(*turn_size.pulse(side * 34.0, (0.5 if side > 0 else -0.5, min(0.7, 0.3 + 0.3 * abs(side)))))
        return False

    async def console_loop(self):
        while True:
            try:
                text = (await asyncio.to_thread(input, "you > ")).strip()
            except EOFError:
                return
            if text.lower() in ("quit", "exit"):
                self.osc.stop_all()
                self.osc.clear()
                await reflect.before_exit(self)   # one last look back at the session, at most 4 s
                os._exit(0)
            if text.lower() in ("restart", "reload", "rs"):
                # Body stays in VRChat (the VR driver idles her until the new brain connects)
                print("[brain] restarting... (VRChat stays open)")
                self.osc.stop_all()
                self.osc.clear()
                if self.use_ptt:
                    self.osc.client.send_message("/input/Voice", 0)
                await reflect.before_exit(self)   # one last look back at the session, at most 4 s
                sys.stdout.flush()
                os._exit(RESTART_EXIT_CODE)
            if text.lower() in ("join", "join me", "follow me"):
                target = get_target_instance_for_luna()
                await asyncio.to_thread(travel_luna_to_instance, target, self.use_vr)
                continue
            if text.lower() in ("toggle", "ptt", "mute", "ears"):
                self.toggle_ear_mode()
                continue
            if await reflect.console(self, text):   # memory / undo <n> / reflect (reflect.py)
                continue
            view_note = console_view.command(text)   # details: the whole log in this window, or back
            if view_note:
                print(view_note)
                continue
            anim_note = self.osc.anims.console(text) if self.osc.anims is not None else None   # anim <name>, anim off
            if anim_note:
                print(anim_note)
                continue
            if visits.console(self, text):           # forget <name>
                continue
            if text:
                now = time.time()
                # Typed input is deliberate, so give it a long TTL
                self.enqueue(LunaEvent(
                    priority=P_CHAT, kind="chat", user=HOST_NAME, text=text, heard=False,
                    ttl=60.0, timing={"heard": now, "stt": now},
                ))

    _WHISPER_NOISE = {"", ".", "...", "you", "you.", "thank you", "thank you.", "thanks for watching", "thanks for watching!"}

    def _stt_prompt(self, hint: bool = True) -> str:
        """Names in the room + Luna's last line (hint=False: names only), for speech-to-text (hearing.py)."""
        try:
            names = [HOST_NAME, *self.world.other_players()]
            lines = list(getattr(self.ai, "variety").lines)
            return hearing.stt_prompt(names, lines[-1] if lines and hint else None)
        except Exception:
            return hearing.stt_prompt([HOST_NAME])

    def _mic_evidence(self, audio, t_heard: float, pause_s: float) -> dict:
        """What else is known about a microphone clip (speech_check.py): was your avatar's voice meter
        up during it, was she talking herself."""
        try:
            span = len(audio.frame_data) / float(audio.sample_rate * audio.sample_width)
            meter_live = self.vrc_is_unmuted and t_heard - getattr(self, "_kai_voice_msg_ts", 0.0) < 10.0
            return speech_check.gather(
                t_heard - span, t_heard - pause_s, meter=self._kai_voice_log, meter_live=meter_live,
                own=self._self_voice_log, speaking=self.speaking, spoke_end=self._last_speak_end_ts)
        except Exception:
            return {}

    def _gate(self):
        gate = getattr(self, "_talk_gate", None)
        if gate is None:
            gate = self._talk_gate = talk_gate.TalkGate()
        return gate

    def _mic_checker(self):
        check = getattr(self, "_speech_check", None)
        if check is None:
            check = self._speech_check = speech_check.MicCheck()
        return check

    def _talking_in_vrchat(self, audio, t_heard: float, pause_s: float, evidence: dict) -> bool:
        """Ear mode "VRC talk only": was this microphone clip you talking in VRChat? (talk_gate.py)"""
        try:
            span = len(audio.frame_data) / float(audio.sample_rate * audio.sample_width)
            clip = speech_check.measure_audio(audio)
            heard = self._gate().decide(t_heard - span, t_heard - pause_s, t_heard,
                                        self._kai_voice_level.threshold(), clip)
        except Exception as e:
            log.warning("[mic] talk gate failed (%s): using the old rule", e)
            return self.vrc_is_unmuted or (time.time() - self.last_vrc_talk_ts <= 2.5)
        evidence.update(gate=heard.how, meter_s=heard.shown_s, meter_peak=heard.peak,
                        meter_ok=heard.how == "meter")   # his avatar's meter vouches for this clip
        if not heard.ok and heard.how != "muted" and speech_check.enabled():
            self._mic_checker().gated(clip, heard.why, evidence)
        return heard.ok

    def _transcribe_audio(self, rec, audio_data, source: str = "mic", evidence: dict | None = None) -> str:
        """Uses fast Groq whisper-large-v3-turbo (~0.18s) when GROQ_API_KEY is set, else Google STT.
        source "mic": checked for phantom speech (speech_check.py, "" = not someone speaking);
        "world" (her VRChat ears): as it always was."""
        check = self._mic_checker() if source == "mic" and speech_check.enabled() else None
        clip = check.start(audio_data, evidence) if check else None
        if check:
            check.who(HOST_NAME, getattr(getattr(self, "world", None), "other_players", list)())
        if check and check.skip(clip):
            return ""   # a tick or the fan: not worth a speech-to-text call
        groq_key = os.getenv("GROQ_API_KEY", "").strip()
        spell = getattr(self, "_backup_spell", None)   # says when the backup recogniser takes over, and ends
        if spell is None:
            spell = self._backup_spell = hearing.BackupSpell()
        limits = getattr(self, "_stt_limits", None)   # which model is out, and until when (hearing.Limits)
        if limits is None:
            limits = self._stt_limits = hearing.Limits()
        budget = getattr(self, "_stt_budget", None)   # stays under Groq's requests a minute (stt_budget.py)
        if budget is None:
            budget = self._stt_budget = stt_budget.Budget()
        models = limits.models(time.time())
        # Rate limited (429): Google STT for a bit instead of 3 s retries that delay every reply
        if (groq_key and models and time.time() >= getattr(self, "_groq_stt_cooldown_until", 0.0)
                and budget.take(stt_budget.grade(source, clip, evidence))):
            try:
                client = getattr(self, "_groq_stt", None)
                if client is None:
                    from groq import Groq
                    client = Groq(api_key=groq_key, max_retries=0)
                    self._groq_stt = client
                wav_bytes = audio_data.get_wav_data(convert_rate=16000, convert_width=2)
                # Context tips Whisper toward the right sound-alike: who's here + what she just said
                prompt = self._stt_prompt(hint=check.wants_hint(clip) if check else True)
                resp = None
                create = client.audio.transcriptions.create
                for i, model in enumerate(models):
                    try:
                        kw = dict(file=("speech.wav", wav_bytes), model=model, language="en",
                                  **({"prompt": prompt} if prompt else {}))
                        resp = check.ask(create, **kw) if check else create(**kw)
                        break
                    except Exception as e:
                        if not ("429" in str(e) or "rate_limit" in str(e).lower()):
                            raise
                        budget.learn(limits.hit(model, str(e), time.time()))
                        if i == len(models) - 1:
                            raise
                spell.answered(time.time())
                text = (getattr(resp, "text", None) or "").strip()
                stock = text.lower() in self._WHISPER_NOISE or hearing.is_prompt_echo(text, prompt)
                if check:
                    return check.judge(text, clip, resp, model, stock=stock)
                return "" if stock else text
            except Exception as e:
                if "429" in str(e) or "rate_limit" in str(e).lower():
                    self._groq_stt_cooldown_until = time.time() + STT_RATE_LIMIT_PAUSE_S
                    spell.limited(time.time(), STT_RATE_LIMIT_PAUSE_S,
                                  backup=local_ears.shared().label() if local_ears.shared().ready() else "")
                else:
                    log.warning("Groq Whisper STT failed (%s); falling back to Google STT", e)
        own = local_ears.shared()       # Whisper on this PC (local_ears.py): judged exactly like Groq's answer
        if own.ready():
            prompt = self._stt_prompt(hint=check.wants_hint(clip) if check else True)
            heard = own.hear(audio_data.get_raw_data(convert_rate=16000, convert_width=2), prompt)
            if heard is not None:
                text = heard["text"]
                stock = text.lower() in self._WHISPER_NOISE or hearing.is_prompt_echo(text, prompt)
                if check:
                    return check.judge(text, clip, heard, heard["model"], stock=stock)
                return "" if stock else text
        import speech_recognition as sr
        if rec is None:
            # WASAPI world-ears path has no Recognizer of its own
            rec = getattr(self, "_fallback_recognizer", None)
            if rec is None:
                rec = sr.Recognizer()
                self._fallback_recognizer = rec
        if check and check.skip_backup(clip):
            return ""   # by its sound not Kai, and the backup recogniser could not tell us otherwise
        if gemini_ears.available():     # whole sentences where Google hears a word or two (gemini_ears.py)
            text = gemini_ears.hear(audio_data.get_wav_data(convert_rate=16000, convert_width=2), [HOST_NAME])
            if text is not None:
                return check.judge(text, clip, None, "gemini") if check else text
        try:
            text = rec.recognize_google(audio_data)
        except sr.UnknownValueError:
            text = ""
        return check.judge(text, clip, None, "google") if check else text

    def _start_stt_listener(self, device_query: str, speaker_label: str, tag: str):
        """Runs the background Speech-to-Text listener on your microphone (the only device she listens to;
        other players are heard through her own VRChat's sound, see _start_world_ears_listener)."""
        import speech_recognition as sr
        index = None
        names = sr.Microphone.list_microphone_names()
        if device_query:
            q = device_query.lower()
            for i, name in enumerate(names):
                if q in name.lower():
                    index = i
                    print(f"[{tag}] bound to '{name}' (index {i})")
                    break
            if index is None:
                print(f"[{tag}] device '{device_query}' not found; skipping {tag}")
                return
        rec = sr.Recognizer()
        rec.dynamic_energy_threshold = True
        # Silence that ends your turn (was 0.55s); lower = snappier replies, too low = cuts you off mid-pause
        try:
            rec.pause_threshold = max(0.3, float(os.getenv("VRCHAT_MIC_PAUSE_S", "0.45")))
        except ValueError:
            rec.pause_threshold = 0.45
        rec.non_speaking_duration = min(0.30, rec.pause_threshold)
        # Finished or just pausing? (turn_end.py) Quicker only while your avatar's meter would show you carrying on
        ears = turn_end.shared().arm(lambda: time.time() - self._kai_voice_log.last() < 1.5)
        try:
            with sr.Microphone(device_index=index) as source:
                rec.adjust_for_ambient_noise(source, duration=0.8)
                print(f"[{tag}] listening for {speaker_label}...")
                while True:
                    try:
                        audio = ears.listen(rec, source, 7)
                        t_heard = ears.heard_at(time.time())
                        # No barge-in, but nothing is thrown away either: lines said while Luna is
                        # talking are queued and answered after her current reply.
                        # If VRChat Talk-Only mode is active, ignore mic speech unless you held V or unmuted in VRChat!
                        evidence = self._mic_evidence(audio, t_heard, rec.pause_threshold)
                        if tag == "mic" and self.vrc_talk_only and not self._talking_in_vrchat(
                                audio, t_heard, rec.pause_threshold, evidence):
                            continue
                        text = self._transcribe_audio(rec, audio, evidence=evidence)
                        ears.report(text)
                        if evidence.get("gate") == "probe":   # sent for a second opinion (talk_gate.py)
                            self._gate().probed(text, time.time())
                        timing = {
                            "src": "mic" if tag == "mic" else "",
                            # listen() returns after pause_threshold of silence, so speech really ended earlier
                            "spoke_end": t_heard - rec.pause_threshold,
                            "heard": t_heard,
                            "stt": time.time(),
                        }
                        if text and self._is_own_echo(text):
                            # Her own voice leaking from speakers into this input
                            log.debug("[%s] ignored Luna's own echo: %s", tag, text)
                            text = ""
                        if text:
                            # so her VRChat ears don't answer the same sentence again
                            self._mic_heard = (self._mic_heard + [(t_heard, _word_set(text))])[-6:]
                            spoke_s = len(audio.frame_data) / float(audio.sample_rate * audio.sample_width)
                            self._kai_mic_log.mark_span(t_heard - spoke_s, t_heard - rec.pause_threshold)
                            self._mic_joiner.feed(text, timing)  # -> _emit_mic_line (waits if cut off mid-sentence)
                    except sr.UnknownValueError:
                        pass
                    except Exception as e:
                        log.warning("[%s] listener error: %s", tag, e)
        except Exception as e:
            print(f"[{tag}] could not open audio input: {e}")

    def _emit_mic_line(self, text: str, timing: dict | None):
        """A finished line from your microphone (called by the fragment joiner, maybe from its timer)."""
        if ear_gate.heard_already(_word_set(text), time.time(), list(self._world_heard)):
            log.info("[mic] her VRChat ears already got that one: %s", text[:60])
            return
        if (turn_taking.is_backchannel(text) and time.time() - self._last_question_ts > 20.0
                and not getattr(self.games, "active", False)):
            print(f"[mic] (not a turn: \"{text}\")")  # a lone "yeah" / "okay" when she hadn't asked anything
            return
        now = time.time()
        d = crowd.mic_for_luna(text, is_luna_mentioned(text), self.world.other_players(),
                               now - self._others_spoke_ts, now - self._last_speak_end_ts,
                               circle=crowd.room_size(len(self.world.other_players())) in ("pair", "circle"))
        if d.reason == "about her":   # said about her to the others: the turn's note says so (crowd.py)
            timing = dict(timing or {}, why=d.reason)
        mine = quiet_mode.is_hush(text) or getattr(self.games, "active", False)   # "stop talking" and game
        if not d.speak and not mine:                                              # answers always reach her
            print(f"[mic] side chat ({d.reason}): \"{text}\"")
            if self.crowd is not None:
                self.crowd.note(HOST_NAME, text, now)   # she still knows what was said
            listen_react.heard(self, HOST_NAME, text, False, (timing or {}).get("heard"))
            return
        print(f"\n[mic heard {HOST_NAME}] {text}")
        self.osc.typing(True)
        self.push(HOST_NAME, text, True, timing=timing)

    def start_all_ears(self):
        """Starts listening to your microphone and to what her own VRChat plays (the players around her)."""
        self._start_vrc_talk_and_hotkey_monitor()
        local_ears.shared().warm()      # her own recogniser loads in the background (local_ears.py)
        gemini_ears.arm()               # and Gemini may be asked when that one is not there (gemini_ears.py)
        mic_dev = os.getenv("VRCHAT_LISTEN_DEVICE", "").strip()
        threading.Thread(
            target=self._start_stt_listener,
            args=(mic_dev, HOST_NAME, "mic"),
            daemon=True,
        ).start()

        if (getattr(self.args, "world_ears", None) or os.getenv("VRCHAT_WORLD_LISTEN_DEVICE", "").strip()):
            print("[world-ears] --world-ears / VRCHAT_WORLD_LISTEN_DEVICE is no longer used: she hears other "
                  "players through her own VRChat's sound.")
        if sys.platform == "win32":
            threading.Thread(target=self._start_world_ears_listener, daemon=True).start()

    def _start_world_ears_listener(self):
        """
        Hears the players around her: records what HER VRChat plays (process_audio.py), never Discord,
        videos or the rest of the PC. Keeps listening while Luna talks (friends' lines queue up for
        their turn); Kai's avatar voice and her own echo are sorted out by ear_gate.py.
        """
        try:
            import queue
            import numpy as np
            import speech_recognition as sr

            from platforms.vrchat import process_audio

            ears = process_audio.world_ears_mode()
            if ears == "off":
                print("[world-ears] OFF (VRCHAT_WORLD_EARS=off): she hears your mic and the chatbox only.")
                return
            rate, channels = process_audio.RATE, process_audio.CHANNELS
            # (pcm, speech_end_ts, endpoint_fired_ts, speech_start_ts)
            utt_q: queue.Queue[tuple[bytes, float, float, float]] = queue.Queue(maxsize=8)
            from concurrent.futures import ThreadPoolExecutor
            voice_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-id")
            buf: list[np.ndarray] = []
            in_speech = False
            last_voice_ts = 0.0
            speech_start_ts = 0.0

            def _on_audio(in_data: bytes):
                nonlocal buf, in_speech, last_voice_ts, speech_start_ts
                now = time.time()
                if self.speaking or now - self._last_speak_end_ts < ear_gate.SELF_TAIL_S:
                    self._self_voice_log.mark(now)
                arr = np.frombuffer(in_data, dtype=np.int16)
                if getattr(self, "group", None) is not None:
                    self.group.ear(arr, channels, now)   # both channels: which side a voice is on (ear_side.py)
                if channels > 1:
                    arr = arr.reshape(-1, channels).mean(axis=1).astype(np.int16)
                rms = float(np.sqrt(np.mean((arr.astype(np.float32) / 32768.0) ** 2))) if len(arr) else 0.0
                if rms > 0.009:
                    if not self.speaking:
                        self._world_voice_log.mark(now)
                    if not in_speech:
                        in_speech = True
                        speech_start_ts = now
                        buf.clear()
                    last_voice_ts = now
                    buf.append(arr)
                elif in_speech:
                    buf.append(arr)
                    # 0.7s of silence = end of their sentence (short enough to feel responsive)
                    if (now - last_voice_ts >= 0.7) or (now - speech_start_ts >= 7.5):
                        if len(buf) >= 5:
                            pcm = np.concatenate(buf).tobytes()
                            try:
                                utt_q.put_nowait((pcm, last_voice_ts, now, speech_start_ts))
                            except queue.Full:
                                pass
                        buf.clear()
                        in_speech = False

            threading.Thread(target=process_audio.feed_luna_vrchat, args=(_on_audio,), daemon=True).start()

            last_world_reply_ts = 0.0
            while True:
                pcm, t_spoke_end, t_heard, t_spoke_start = utt_q.get()
                try:
                    only_kai = self._only_kai_here()
                    if (ear_gate.ear_gate_enabled() and (only_kai or ear_gate.is_kai(
                            t_spoke_start, t_spoke_end, self._kai_voice_log, self._kai_mic_log))):
                        log.debug("[world-ears] that was Kai's avatar (he's heard by mic): skipped")
                        continue  # before paying for speech-to-text
                    # Whose voice is it? Worked out next to speech-to-text, so it adds no delay (voices.py)
                    voice_fut = (voice_pool.submit(self.voice_embedder.embed, pcm, rate)
                                 if self.voice_embedder.available() and self.world.other_players() else None)
                    audio_data = sr.AudioData(pcm, sample_rate=rate, sample_width=2)
                    text = self._transcribe_audio(None, audio_data, source="world")
                    timing = {"src": "world", "spoke_end": t_spoke_end, "heard": t_heard, "stt": time.time()}
                    if not text:
                        continue
                    if self._is_own_echo(text):
                        log.debug("[world-ears] ignored Luna's own echo: %s", text)
                        continue

                    low = text.lower().strip()
                    words = low.split()
                    called_luna = is_luna_mentioned(text) or any(
                        w in low for w in ("luna", "kairu", "hey ai", "ai bot", "vtuber"))
                    why = ear_gate.verdict(t_spoke_start, t_spoke_end, self._kai_voice_log,
                                           self._self_voice_log, called_luna,
                                           _word_set(text), list(self._mic_heard),
                                           kai_mic=self._kai_mic_log, only_kai_here=only_kai,
                                           own_said=[s for _ts, s, _n in self._recent_self[-4:]])
                    if why != "ok":
                        log.info("[world-ears] ignored (%s): %s", why, text[:60])
                        continue
                    self._others_spoke_ts = t_spoke_end   # someone other than Kai (crowd.mic_for_luna)
                    who = self._voice_label(voice_fut, text, self._world_speaker_label())
                    now_t = time.time()
                    size = self._room_size(now_t)
                    # One other player (or VRCHAT_CROWD=false): lines aimed at her (name / question /
                    # greeting) are answered, side chatter only now and then after 15s of quiet.
                    # A group: answer what is said to her, remember the rest as room talk (crowd.py).
                    since_spoke = 0.0 if self.speaking else (
                        now_t - max(self._last_speak_end_ts, last_world_reply_ts))
                    gg = self.group_gaze
                    d = (self.crowd or crowd.ONE_ON_ONE).hear(
                        who, text, now_t, named=called_luna, size=size,
                        players=self.world.other_players(),
                        busy=self._world_voice_log.coverage(now_t - 10.0, now_t),
                        near=bool(gg is not None and gg.someone_in_front(now_t)),
                        since_spoke=since_spoke)
                    if not d.speak:
                        log.info("[world-ears] (%s: \"%s\")", d.reason, text[:60])
                        listen_react.heard(self, who, text, False, t_heard)
                        if size != "pair" and self.loop is not None:   # a glance at whoever is talking
                            self.loop.call_soon_threadsafe(self._glance_at, who)
                        continue
                    timing["why"], timing["hard"] = d.reason, d.hard
                    last_world_reply_ts = time.time()
                    self._world_heard = (self._world_heard + [(last_world_reply_ts, _word_set(text))])[-6:]
                    print(f"\n[world-ears heard {who}] {text}")
                    self.osc.typing(True)
                    self.push(who, text, True, timing=timing)
                except Exception as e:
                    log.warning("[world-ears] failed to process utterance: %s", e)
        except Exception as e:
            print(f"[world-ears] unavailable: {e}")

    # ── Core Speech + Body Coordinator ─────────────────────────────────────

    _ROAM_ONLY_ACTIONS = {
        "wander_step", "look_around", "curious_approach", "step_back",
        "turn_left", "turn_right", "walk_forward", "walk_back",
        "strafe_left", "strafe_right", "spin",
    }

    async def _speak_and_move(
        self,
        reply: str,
        action: str | None = None,
        tag: str = "luna",
        allow_roam_action: bool = False,
        timing: dict | None = None,
        emotion: str = "neutral",
    ):
        """Speaks a fixed, already-written reply (split into sentences) through the streaming speaker."""
        if not reply or not any(ch.isalnum() for ch in reply):
            return

        async def _sentences():
            for part in _SENTENCE_SPLIT_RE.split(reply.strip()):
                if part.strip():
                    yield part.strip(), emotion

        await self._speak_stream(_sentences(), action=action, tag=tag,
                                 allow_roam_action=allow_roam_action, timing=timing)

    async def _generate_and_speak(
        self,
        prompt: str,
        user: str,
        action: str | None = None,
        tag: str = "luna",
        allow_roam_action: bool = False,
        timing: dict | None = None,
        context: str | None = None,
    ) -> str:
        """
        Streams the LLM reply sentence by sentence straight into TTS + playback, so Luna starts
        talking as soon as her FIRST sentence is written instead of waiting for the whole reply.
        `context`: a note the brain reads with this turn only (what the room was saying, crowd.py).
        """
        t = timing if timing is not None else {}
        loop = asyncio.get_running_loop()
        sent_q: asyncio.Queue = asyncio.Queue()

        def on_sentence(text: str, emotion: str):  # called from the LLM worker thread
            loop.call_soon_threadsafe(sent_q.put_nowait, (text, emotion))

        self.osc.typing(True)
        self._set_thinking(True)
        # reply_guard.py: this reply is dropped if the person she answers carries on before her first sound
        guard, self._turn_guard = getattr(self, "_turn_guard", None), None
        extra = {"guard": guard} if guard is not None else {}
        # reply_wording.py: the name of the person she answers only when it does work, no account tags
        wording = getattr(self, "wording", None)
        said_to = wording.begin(user, time.time(), self._room_size(), self.world.snapshot()["players"]) \
            if wording is not None else None
        gen = asyncio.ensure_future(
            asyncio.to_thread(self.ai.generate_response_stream, prompt, "VRChat", reply_wording.shown(user), on_sentence,
                              **({"context": context} if context else {}),
                              **({"ticket": guard.ticket} if guard is not None else {}))
        )
        # Runs on the loop after every sentence put above, so None always arrives last
        gen.add_done_callback(lambda _f: sent_q.put_nowait(None))

        async def _sentences():
            first = True
            while True:
                item = await (guard.first(sent_q) if first and guard is not None else sent_q.get())
                if item is None:
                    return
                if first:
                    first = False
                    t["llm"] = time.time()
                    self.osc.typing(False)
                if said_to is not None:
                    item = (wording.say(said_to, item[0]), item[1])
                    if not item[0]:
                        continue   # the sentence was only their name
                yield item

        try:
            spoken = await self._speak_stream(_sentences(), action=action, tag=tag,
                                              allow_roam_action=allow_roam_action, timing=t, **extra)
        finally:
            self.osc.typing(False)
            if guard is not None:
                guard.settle()   # whatever happened: the brain's thread must not be left waiting
        try:
            await gen
        except Exception:
            log.exception("LLM generation failed")
        return spoken

    def _talk_key(self):
        """Her talk key (mic_key.py), or None when she never touches it (VRCHAT_PTT=false)."""
        if not self.use_ptt:
            return None
        key = getattr(self, "_mic_key", None)
        if key is None:
            avatar = getattr(self, "avatar", None)      # VRChat reports her own mute state there
            key = self._mic_key = mic_key.MicKey(
                lambda v: self.osc.client.send_message("/input/Voice", v),
                (lambda: avatar.get("MuteSelf")) if avatar is not None else (lambda: None))
        return key

    async def _speak_stream(
        self,
        sentences,
        action: str | None = None,
        tag: str = "luna",
        allow_roam_action: bool = False,
        timing: dict | None = None,
        guard=None,
    ) -> str:
        """
        Speaks (text, emotion) sentences as they arrive: sentence N+1 is synthesized while sentence N
        plays, PTT stays held for the whole reply, and the chatbox / speech envelope follow the audio.
        Never interrupted. Only called from the conductor, never concurrently.
        guard (reply_guard.py): asked once, right before her first sound, whether to drop the reply.
        """
        spoken: list[str] = []
        dropped = False
        said_before = (self._recent_self, getattr(self, "_last_question_ts", 0.0))
        shown: list[str] = []
        mic = self._talk_key()      # opens her VRChat mic for the whole reply, in either mic mode

        def on_segment_start(samples, meta):  # player thread: this segment's audio is starting NOW
            text, emo = meta
            self._set_thinking(False)
            if timing is not None and "voice" not in timing:
                timing["voice"] = time.time()
            self.osc.vr_tracker.set_speech_envelope(samples, 48000)
            if getattr(self, "group_gaze", None) is not None:   # eyes on her partner as she starts and ends
                self.group_gaze.sentence(time.time(), len(samples) / 48000.0)
            # One emotion drives voice (already synthesized), face and body language together
            self.osc.apply_emotion_face(emo)
            self.osc.vr_tracker.set_emotion(emo)
            if getattr(self, "mood", None) is not None:
                self.mood.feel(emo)
            if text:
                shown.append(text)
                line = " ".join(shown)
                if len(line) > CHATBOX_LIMIT:
                    shown[:] = [text]
                    line = text
                self.osc.send_chatbox(line)

        player = None
        move_task = None
        try:
            first = await anext(sentences, None)
            if first is None:
                return ""
            # Gesture: explicit request > LLM's [action:x] > what her emotion suggests > keyword guess
            chosen_action = (action or self.ai.last_action or VRChatOSC.gesture_for_emotion(first[1])
                             or VRChatOSC.pick_reaction_for_reply(first[0]))
            # Talking never triggers walking/turning away unless someone explicitly asked for it
            # (e.g. an autonomous wander attached to a line)
            if not allow_roam_action and chosen_action in self._ROAM_ONLY_ACTIONS:
                chosen_action = VRChatOSC.gesture_for_emotion(first[1]) or "stare_smug"
            # a giggle, a pout or the "absolute cinema" pose in its place, when her words or her mood call for one
            # (a body with no avatar animations has no emotes: the gesture stays as it is)
            avatar_anims = getattr(self.osc, "anims", None)
            asked = bool(action or self.ai.last_action)
            pick = body_pick.for_reply(self, chosen_action, first[0], first[1], asked)   # her own choice, or None
            if pick is None:
                chosen_action = emotes.swap(chosen_action, first[1], first[0], avatar_anims, asked=asked)
            self.world.record_action(chosen_action)

            self.speaking = True
            self.last_activity = time.time()
            if self.voice:
                player = self.voice.open_player(on_segment_start)
            self.osc.vr_tracker.set_speaking(True, voiced=player is not None)
            if mic is not None:
                await mic.open()
            item, idx = first, 0
            while item is not None:
                text, emo = item
                self._remember_self_sentence(text)
                if idx == 0:
                    print(f"{tag} [{chosen_action} | {emo}] > {text}")
                else:
                    print(f"{' ' * len(tag)} [{emo}] > {text}")
                spoken.append(text)

                if player is not None:
                    seg = await self.voice.synth_sentence(text, emotion=emo, lead_s=0.15 if idx == 0 else 0.0)
                    if timing is not None and idx == 0:
                        timing["tts"] = time.time()
                    if idx == 0 and guard is not None and guard.drop_now():
                        dropped = True
                        break
                    if seg is not None:
                        if mic is not None:
                            await mic.verify()      # still muted in VRChat? press again before the audio
                        player.put(seg, (text, emo))
                    else:
                        self.osc.send_chatbox(text[:CHATBOX_LIMIT])
                else:
                    if idx == 0 and guard is not None and guard.drop_now():
                        dropped = True
                        break
                    self.osc.apply_emotion_face(emo)
                    self.osc.vr_tracker.set_emotion(emo)
                    if getattr(self, "mood", None) is not None:
                        self.mood.feel(emo)
                    await self.osc.say(text)
                    if timing is not None and idx == 0:
                        timing["voice"] = time.time()
                if move_task is None:
                    move_task = asyncio.create_task(pick.perform() if pick else self.osc.perform(chosen_action))
                elif move_task.done() and emotes.cue(text) == emotes.CINEMA:      # the meme, said later in her reply
                    late = emotes.swap("", emo, text, getattr(self.osc, "anims", None))
                    if late:
                        move_task = asyncio.create_task(self.osc.perform(late))
                idx += 1
                item = await anext(sentences, None)

            if player is not None:
                player.close()
                await asyncio.to_thread(player.wait)
                player = None
            if move_task is not None:
                await asyncio.gather(move_task, return_exceptions=True)
        finally:
            self._set_thinking(False)
            self.osc.vr_tracker.end_hold_pose()
            if player is not None:
                player.stop_now()
            self.osc.vr_tracker.set_speaking(False)
            # Settle back to her normal face, relaxed hands and neutral posture
            self.osc.vr_tracker.set_emotion("neutral")
            self.osc.settle_look()
            if mic is not None:
                await mic.close()
            self.speaking = False
            if dropped:     # nobody heard a word of it: she did not speak
                spoken.clear()
                self._recent_self, self._last_question_ts = said_before
            else:
                self._last_speak_end_ts = time.time()
                self.last_activity = self._last_speak_end_ts
                if getattr(self, "group_gaze", None) is not None:
                    self.group_gaze.reply_done(self._last_speak_end_ts)
        return " ".join(spoken)

    # ── Single perception loop (5 Hz) + motor reactions ────────────────────
    # One place captures the window and runs YOLO; gaze, body turns and following all read its result.

    PERCEPTION_PERIOD_S = 0.2

    def _bg(self, coro):
        """Fire-and-forget with a strong reference (so short motor tasks aren't garbage-collected)."""
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def _should_follow(self, now: float) -> bool:
        mode = self.world.snapshot()["mode"]
        recent_chat = (now - self.last_user_activity) < 90.0
        if getattr(self, "is_seated", False) or now < getattr(self, "_stuck_until", 0.0):
            return False  # in a seat, or just bumped into something: don't push forward
        if stare_prank.on(self):
            return False  # her stare prank walks her itself
        return mode == "follow" or (mode == "roam" and recent_chat)

    # ── Her avatar's parameter list (avatar_profile.py) ────────────────────

    def load_avatar_profile(self, avatar_id: str, retry: bool = True) -> bool:
        """Reads VRChat's OSC config for this avatar so osc.py only sends parameters it really has,
        and our own notes on it (platforms/vrchat/avatars/) for her face, fingers and touch sensors."""
        profile = load_avatar(avatar_id)
        data = load_avatar_data(avatar_id)
        self.osc.set_avatar(profile, data)  # no profile = unknown avatar: send everything
        self.touch.set_sensors(touch_sensors(data))
        wall_sense.wear(self, data)
        self.avatar_watch.loaded(avatar_id, profile, data)
        if profile is None:
            # VRChat writes a brand-new avatar's config a moment after switching: look again once
            if retry and self.loop is not None:
                self.loop.call_later(4.0, self.load_avatar_profile, avatar_id, False)
            else:
                print(f"[avatar] no OSC config for {avatar_id}; sending all parameters as before")
            return False
        print(f"[avatar] {profile.summary(luna_params(data)[0])}")
        return True

    # ── Body awareness: her avatar's own parameters (AvatarSense) ──────────

    def _body_sense_tick(self, now: float) -> str | None:
        """Updates is_seated and returns 'stuck' / 'fall' when she should react, else None."""
        av = self.avatar
        if not av.alive():
            self._push_since = self._air_since = None
            return None
        self.is_seated = av.seated()
        # Falling / launched: off the ground for a while (her own hops are far shorter)
        if "Grounded" in av.params and not av.grounded() and not self.is_seated:
            self._air_since = self._air_since or now
            if now - self._air_since > 1.2 and now - self._last_fall_ts > 30.0:
                self._last_fall_ts = now
                return "fall"
        else:
            self._air_since = None
        # Stuck: stick pushed forward but her body isn't moving (wall, furniture, a person)
        forward = self.osc.vr_tracker._loco_forward if self.use_vr else self.osc.drive_state[0]
        if forward > 0.3 and "VelocityMagnitude" in av.params and av.speed() < 0.15 and not self.is_seated:
            self._push_since = self._push_since or now
            if now - self._push_since > 0.8 and now - self._last_unstick_ts > 4.0:
                self._last_unstick_ts, self._push_since = now, None
                return "stuck"
        else:
            self._push_since = None
        return None

    async def _unstick(self):
        """Back off and turn away from whatever she walked into."""
        seen_recently = time.time() - getattr(self, "_last_person_seen_ts", 0.0) < 3.0
        side = (1.0 if self._last_seen_offset_x >= 0 else -1.0) if seen_recently else random.choice((-1.0, 1.0))
        side = wall_sense.unstick_side(self, side)      # toward open space when her wall rays know where it is
        await self.osc.move(vertical=-0.6, duration=0.5)
        await self.osc.turn(*turn_size.pulse(90.0 * side, (0.6 * side, 0.7)))

    async def body_sense_loop(self):
        while True:
            await asyncio.sleep(0.2)
            try:
                if self.world.wrong_account():
                    continue
                now = time.time()
                what = self._body_sense_tick(now)
                if what == "stuck":
                    print("[body] stuck against something -> backing off and turning")
                    self.motion.cancel()            # never learn a stopping distance from a wall
                    self._approach_goal, self._approaching = None, False
                    self._stuck_until = now + 2.5
                    self.osc.stop_drive()
                    self._bg(self._unstick())
                elif what == "fall":
                    print("[body] off the ground for a while -> falling reaction")
                    self.osc.stop_drive()
                    self.enqueue_prompt(
                        "[System: You're suddenly falling or flying through the air in VRChat (you fell off "
                        "something or got launched). React in one short startled line.]",
                        ttl=6.0, tag="luna (falling)")
            except Exception:
                log.debug("body_sense_loop iteration failed", exc_info=True)

    def _target_bearing(self) -> float:
        """Where the person is relative to Luna's BODY, in screen-offset units (+ = right).
        In VR the camera is her head, so add the neck turn back in."""
        ec = getattr(self, "eye_contact", None)
        if ec is not None and self.use_vr and ec.bearing_units() is not None:
            return ec.bearing_units()  # real degrees, head turn taken from the same frame (eye_contact.py)
        bearing = self._ema_ox
        if self.use_vr:
            bearing -= self._cap_head_yaw / 34.0
        return bearing

    async def perception_loop(self):
        self._last_person_seen_ts = 0.0
        self._last_seen_offset_x = 0.0
        self._last_turn_ts = 0.0
        self._last_search_ts = 0.0
        self._ema_ox = None
        self._ema_hr = None
        self._hr_rate = 0.0
        self._approaching = False
        self._cap_head_yaw, self._cap_head_extra = 0.0, (0.0, 0.0)
        tracker = self.osc.vr_tracker
        while True:
            await asyncio.sleep(self.PERCEPTION_PERIOD_S)
            try:
                # Where her head (= camera) points as this frame is taken
                head_yaw, head_extra = (tracker.head_yaw(), tracker.head_extra()) if self.use_vr else (0.0, (0.0, 0.0))
                space = getattr(self, "personal_space", None)
                tape = space.odometer if space is not None else 0.0     # where she stands as the picture is taken
                taken = time.time()
                pitch = (getattr(tracker, "gaze_pitch_deg", 0.0) + head_extra[1]) if self.use_vr else 0.0
                self._locked_box = None
                frame = await asyncio.to_thread(capture_luna_vrchat_frame, 640, 360, False)
                found, new_lock = False, False
                if frame is not None:
                    found, raw_ox, raw_oy, raw_hr, new_lock = await self._locate_locked(frame, head_yaw)
                now = time.time()
                if found:
                    self._cap_head_yaw, self._cap_head_extra = head_yaw, head_extra
                    # Exponential moving average removes single-frame YOLO/nametag box jitter
                    if new_lock:
                        self._lock_since = now
                    fresh = new_lock or self._ema_ox is None or now - self._last_person_seen_ts > 2.5
                    ec = getattr(self, "eye_contact", None)
                    if ec is not None and self.use_vr:
                        still = (not self._approaching and not self.osc._move_lock.locked()
                                 and max(abs(v) for v in self.osc.drive_state) < 0.05)
                        ec.sight(now, raw_ox, head_yaw, head_extra[0], fresh=fresh, steady=still)
                        for news in ec.news(now):
                            print(f"[eyes] {news}")
                    if fresh:
                        self._ema_ox, self._ema_oy, self._ema_hr = raw_ox, raw_oy, raw_hr
                        self._hr_rate = 0.0
                    else:
                        prev_hr = self._ema_hr
                        self._ema_ox = self._ema_ox * 0.55 + raw_ox * 0.45
                        self._ema_oy = self._ema_oy * 0.55 + raw_oy * 0.45
                        self._ema_hr = self._ema_hr * 0.60 + raw_hr * 0.40
                        step = max(0.05, now - self._last_person_seen_ts)
                        # How fast she's closing in (hr/s), used to brake before she gets there
                        self._hr_rate = 0.5 * self._hr_rate + 0.5 * (self._ema_hr - prev_hr) / step
                    self._last_person_seen_ts = now
                    self._lost_wake_sent = False
                    self._last_seen_offset_x = self._target_bearing()
                    # What this one box says about how far they are (floor line, cut off by the picture's edge)
                    self._raw_hr, lb = raw_hr, self._locked_box
                    self._look = None if lb is None else personal_space.read_box(
                        *lb, personal_space.eye_height(getattr(self, "avatar", None), getattr(tracker, "eye_height", 1.187)), pitch)
                    if space is not None:
                        space.see(now, self._look, abs(self._last_seen_offset_x) <= personal_space.AHEAD_UNITS, tape, taken)
                    if not radar_face.steer(self, now, True):
                        self._on_target_seen(now)
                else:
                    if space is not None:
                        space.lost(now)
                    if not radar_face.steer(self, now, False):
                        self._on_target_lost(now)
                for line in (space.news() if space is not None else ()):
                    print(f"[legs] {line}")
            except Exception:
                log.debug("perception_loop iteration failed", exc_info=True)

    async def _locate_locked(self, frame, head_yaw: float) -> tuple[bool, float, float, float, bool]:
        """(found, ox, oy, hr, new_lock) for the person she's locked onto. Others walking past or
        stepping in front don't steal her focus; she re-picks only after losing them for a while."""
        w, h = frame.size
        try:
            boxes = await asyncio.to_thread(detect_avatars_yolo, frame)
        except Exception:
            boxes = []
        now = time.time()
        shift = 0.0
        if self.use_vr and self._trk_last_yaw is not None:
            # Her head turned left (+yaw) -> everyone slid right in her camera
            ec = getattr(self, "eye_contact", None)
            turned = head_yaw - self._trk_last_yaw
            shift = (ec.shift(turned) if ec is not None else turned / 34.0) * (w / 2.0)
        self._trk_last_yaw = head_yaw
        pt = self.person_tracker
        # Her own body turning slides everyone sideways: tell the tracker, and for a moment after
        if self.osc._move_lock.locked() or abs(self.osc.drive_state[1]) > 0.1:
            self._body_turn_ts = now
        turning = now - self._body_turn_ts < 0.4
        pt.update(boxes, now, w, shift, turning=turning)
        ec = getattr(self, "eye_contact", None)
        if ec is not None:
            # Her person's box under a new number is still her person: no 2 s of looking at nothing
            self._adopted = ec.reacquire(now, w, one_on_one=len(self.world.snapshot()["players"]) == 1, turning=turning)
            if self._adopted:
                print(f"[eyes] person #{ec.person_id} again: a new box where they stood took their number")
        if getattr(self, "group", None) is not None:
            self.group.frame(now, w, h, head_yaw, turning)   # in a group: her person is her target's body
        self._nearest_hr = max(((t.box[3] - t.box[1]) / h for t in pt.tracks if t.seen_now), default=None)
        gg = getattr(self, "group_gaze", None)
        if gg is not None:
            # No wandering glances while she is walking up to / following someone
            walking = self._approaching or getattr(self, "_approach_goal", None) is not None
            target = gg.target(now, w, h, speaking=self.speaking, allow_glance=not walking)
        else:
            target = pt.target(now, w)
        if ec is not None:
            ec.note(now, w)
        if target is not None:
            if pt.lock_changed:
                print(f"[eyes] locked on person #{target.id} ({sum(t.seen_now for t in pt.tracks)} in view)")
            self._locked_box = (target.box, w, h)
            return (True, *box_offsets(target.box, w, h), pt.lock_changed)
        if not pt.any_live(now):
            found, ox, oy, hr = await asyncio.to_thread(detect_nametag_2d, frame)
            return found, ox, oy, hr, False
        return False, 0.0, 0.0, 0.0, False  # locked person briefly hidden: wait, don't switch

    def _on_target_seen(self, now: float):
        ox, oy, hr = self._ema_ox, self._ema_oy, self._ema_hr
        # Small deadzone so she holds steady eye contact when you stand still
        gx = 0.0 if abs(ox) < 0.06 else ox
        gy = 0.0 if abs(oy) < 0.06 else oy
        if not self.thinking:  # the thinking glance owns the eyes for a moment
            self.osc.set_eyes(pitch=float(max(-14.0, min(16.0, -gy * 12.0))),
                              yaw=float(max(-18.0, min(18.0, gx * 15.0))), closed=0.12,
                              **eye_focus.person(self, now))
        # An idle glance away (natural movement) is on purpose: seen through a turned head the person seems
        # to have moved, so for that moment her neck is not "corrected" and her body is not turned.
        away = self.use_vr and self.osc.vr_tracker.looking_away()
        if self.use_vr and not away:
            # head-relative, minus any deliberate head turn (gesture / thinking glance) at capture time
            ec = getattr(self, "eye_contact", None)
            self.osc.vr_tracker.nudge_gaze(gx if ec is None else ec.units(gx), gy,
                                           head_extra=self._cap_head_extra)
        if getattr(self, "group_gaze", None) is not None and self.group_gaze.glancing:
            # A glance is eyes and neck only: hands, feet and the walk learner stay on her person
            if not self._approaching and self._approach_goal is None:
                self.osc.stop_drive()
            return
        bearing = self._target_bearing()
        if self.use_vr:
            self.osc.vr_tracker.set_reach_target(bearing, hr)  # hands aim at the real person
        if not away:
            self._learn_from_settle(hr, bearing, now)
        mode = self.world.snapshot()["mode"]
        goal = self._approach_goal
        following = goal is not None or (self._should_follow(now) and not (self.speaking and mode != "follow"))
        if getattr(self, "is_seated", False) or now < getattr(self, "_stuck_until", 0.0):
            following = False
        stay = getattr(self, "stay_close", None)
        space = getattr(self, "personal_space", None)
        look = getattr(self, "_look", None)
        if stay is not None:
            stay.look(now, hr, getattr(self, "_lock_since", 0.0), getattr(self, "_nearest_hr", None),
                      raw_hr=getattr(self, "_raw_hr", None), cut_off=look is not None and look.cut,
                      adopted=getattr(self, "_adopted", False))
            if following and goal is None:
                # Talking to her is not a reason to walk: only a steady look at someone far away is
                following = stay.may_walk(now, mode, self._approaching)
        if following:
            stop_hr = goal[0] if goal is not None else FOLLOW_STOP_HR
            was = self._approaching
            cmd = compute_approach(hr, self._hr_rate, bearing, stop_hr, self.motion.lookahead_s,
                                   self._approaching, speaking=self.speaking and goal is None)
            there = cmd.forward > 0.0 and space is not None and space.resting(now)
            if there:
                cmd.forward, cmd.approaching = 0.0, False      # the tape measure says she is there: this walk is over
            self._approaching = cmd.approaching
            if was and not cmd.approaching and not there:
                self.motion.on_stop(stop_hr, self._hr_rate, bearing, now)
            elif there or (cmd.approaching and not was):
                self.motion.cancel()
            if cmd.forward > 0.0 and not getattr(self, "_legs_moving", False):
                why = ("a walk-up (hug / her will)" if goal is not None else
                       stay.reason(now, mode) if stay is not None else f"{mode} mode")
                who = getattr(getattr(self, "person_tracker", None), "locked_id", None)
                print(personal_space.walk_line(who, why, hr, space.distance(now) if space is not None else None))
            self._legs_moving = cmd.forward > 0.0
            turn = turn_size.standing_turn(self, now, cmd.forward, cmd.turn, bearing * 34.0)
            self.osc.set_drive(cmd.forward, radar_face.drive_turn(self, turn))
        else:
            if self._approaching:
                self.motion.cancel()
            self._approaching = self._legs_moving = False
            back = space.back_off(now, hr) if space is not None else 0.0
            if back:
                self.osc.set_drive(back, 0.0)   # her own walk ended on top of them: one small step back
            else:
                self.osc.stop_drive()
            # Idle: neck/eyes do the work; only turn the body when the person is well off to the side,
            # and never for a lock under a second old (a flicker of scenery is not someone to face)
            bearing = radar_face.side_for(self, bearing)    # not away from a head her sensors feel in front of her
            calm = turn_size.steady(self, now, bearing * 34.0)   # not for one look at an arm at the edge of her view
            if (calm and not away and abs(bearing) > 0.45 and now - self._last_turn_ts > 1.5 and not self.osc._move_lock.locked()
                    and now - getattr(self, "_lock_since", 0.0) > 1.0
                    and (stay is None or stay.may_turn(now, now - self.last_user_activity))):
                self._last_turn_ts = now
                dur = min(0.45, max(0.16, (abs(bearing) - 0.18) * 0.42))
                self._bg(self.osc.turn(*turn_size.pulse(bearing * 34.0, (0.42 if bearing > 0 else -0.42, dur))))

    def _learn_from_settle(self, hr: float | None, bearing: float, now: float):
        av = getattr(self, "avatar", None)
        if hr is not None and av is not None and "VelocityMagnitude" in av.params and av.speed() > 0.1:
            return  # still sliding to a stop: measure the stopping distance once she's actually still
        err = self.motion.observe(hr, bearing, now)
        if err is not None:
            print(f"[motion] {'overshoot' if err >= 0 else 'stopped short'} {err:+.2f} "
                  f"-> brake lookahead {self.motion.lookahead_s:.2f}s ({self.motion.samples} tries)")

    async def approach_until(self, stop_hr: float, timeout: float = 4.0, near: tuple = ()):
        """Walks up to the person she can see and stops at `stop_hr` (used by hug).
        Returns at once if nobody is visible, so she never walks blind.
        near: how close personal_space.come_close lets this one bring her (default: a hug)."""
        if time.time() - getattr(self, "_last_person_seen_ts", 0.0) > 0.6:
            return
        if (self._ema_hr or 0.0) >= stop_hr - 0.10:
            return  # already close enough
        deadline = time.time() + timeout
        space = getattr(self, "personal_space", None)
        if space is not None and stop_hr > FOLLOW_STOP_HR + 0.1:
            space.come_close(deadline, *near)      # a hug: she may come nearer than talking distance
        self._approach_goal = (stop_hr, deadline)
        self._approaching = False
        try:
            await asyncio.sleep(self.PERCEPTION_PERIOD_S * 1.5)
            while time.time() < deadline:
                if not self._approaching and abs(self.osc.drive_state[0]) < 0.05:
                    break
                if time.time() - self._last_person_seen_ts > 1.0:
                    break  # lost them
                await asyncio.sleep(0.05)
        finally:
            self._approach_goal = None
            self.osc.stop_drive()

    def _on_target_lost(self, now: float):
        self.osc.stop_drive()
        self.motion.observe(None, 0.0, now)
        self._approaching = False
        lost_for = now - self._last_person_seen_ts
        if lost_for > 20.0 and not getattr(self, "_lost_wake_sent", True):
            self._lost_wake_sent = True
            self._wake_will()
        ec = getattr(self, "eye_contact", None)
        if ec is not None and ec.holding(now):
            return  # her detector blinked on someone standing in front of her: keep facing them, no search
        stay = getattr(self, "stay_close", None)
        if (
            self._should_follow(now)
            and self._last_person_seen_ts > 0.0
            and 2.5 < lost_for < 7.5
            and now - self._last_search_ts > 1.8
            and not self.speaking
            and not self.osc._move_lock.locked()
            and (stay is None or stay.may_search(self._last_seen_offset_x))   # only the side they left on
        ):
            # Wait 2.5s first so 1-2 dropped YOLO frames never cause erratic spinning
            self._last_search_ts = now
            direction = radar_face.side_for(self, 1.0 if self._last_seen_offset_x >= 0.0 else -1.0, searching=True)
            if direction:
                self._bg(self.osc.turn(*turn_size.pulse(direction * 34.0, (0.42 if direction > 0 else -0.42,
                                                                           min(0.40, 0.2 + 0.2 * abs(direction))))))
        elif lost_for > 4.0:
            # Gently relax neck & eyes back toward straight ahead
            if self.use_vr:
                self.osc.vr_tracker.relax_gaze(0.9)
            else:
                self.osc.vr_tracker.set_gaze_target(0.0, 0.0)
            if not self.thinking:
                self.osc.set_eyes(pitch=-1.5, yaw=0.0, closed=0.12)

    def _set_thinking(self, on: bool):
        """Thinking glance while she works out a reply (cleared the moment she makes a sound)."""
        if on == self.thinking:
            return
        self.thinking = on
        self.osc.vr_tracker.set_thinking(on)
        if on:
            side = self.osc.vr_tracker.think_side  # +1 = head turns left
            self.osc.set_eyes(pitch=9.0, yaw=-12.0 * side, closed=0.10)

    async def respond(self, user: str, text: str, timing: dict | None = None):
        t = timing if timing is not None else {}
        self.last_activity = time.time()
        self.last_user_activity = self.last_activity
        low_t = text.lower().strip()
        if any(p in low_t for p in ("join my world", "join my room", "accept my invite", "accept invite")):
            target = get_target_instance_for_luna()
            await self._speak_and_move("Fine, I'm joining your world now. Hold on.", action="wave", tag="luna", timing=t)
            await asyncio.to_thread(travel_luna_to_instance, target, self.use_vr)
            return
        mode_change, requested_action = detect_movement_request(text)
        if mode_change:
            self.world.set_behavior(mode_change, requested_action or mode_change)
            print(f"[autonomy] behavior mode -> {mode_change.upper()}")

        # Facing/approaching the speaker is handled continuously by perception_loop().
        # Cloud vision only blocks the reply when you explicitly ask a visual question
        # ("what do you see?", "look at my avatar"). Otherwise she uses the scene that
        # vision_refresh_loop() keeps fresh in the background.
        if self.vision and is_visual_question(text):
            self.osc.typing(True)
            obs = await self.vision.look(question=text)
            if obs["scene"]:
                self.world.set_visual_scene(obs["scene"], obs.get("source", "cloud"))
                print(f"[eyes] {obs['scene']}")
        t["vision"] = time.time()

        # A running (or just requested) mini-game adds a short note so she keeps score and her secret straight
        games = getattr(self, "games", None)
        played = await rps.turn(self, user, text, t)    # rock-paper-scissors says its own lines (rps.py)
        if played is rps.SPOKEN:
            return
        note = played or (games.note_for(text) if games is not None else None)
        if note:
            print(f"[game] {note}")

        await self._generate_and_speak(
            f"{text}\n{note}" if note else text,
            user,
            action=requested_action,
            tag="luna",
            allow_roam_action=bool(requested_action),
            timing=t,
            context=self._crowd_context(user, t.get("why", "")),
        )

    # ── Liveliness: face moments, finger life + attentive listening nods ───

    async def life_loop(self):
        """
        10 Hz: ends her face moments and hand shapes on time (face.py, hands.py; her avatar blinks
        by itself), and listening nods whenever someone else is talking (Kai: V key / his VRChat
        voice parameter; friends: speaker audio) while Luna is quiet.
        """
        while True:
            await asyncio.sleep(0.1)
            now = time.time()
            try:
                self.osc.tick_look(calm=not self.speaking)
                if self.avatar_watch.due(now):      # VRChat renewed a stale OSC list: read it again
                    self.load_avatar_profile(self.avatar_watch.avatar_id, retry=False)
            except Exception:
                log.debug("look tick failed", exc_info=True)
            others_talking_ts = max(self.last_vrc_talk_ts, self._world_voice_log.last())
            listening = (
                not self.speaking
                and not self.thinking
                and now - others_talking_ts < 0.7
                and now - self._last_speak_end_ts > 0.8  # ignore the tail of her own echo
            )
            self.osc.vr_tracker.set_listening(listening)

    async def chatbox_watch_loop(self):
        """
        Reads floating VRChat chatbox bubbles via local RapidOCR (0 VRAM, 0 API tokens) so muted
        friends who talk through the VRChat chatbox can converse with Luna directly.
        Keeps reading while she talks (messages queue for their turn), handles several bubbles per
        frame, and names the writer when their nametag is visible under the bubble.
        """
        pending: dict[str, int] = {}  # bubble text -> consecutive sightings
        self._chatbox_skipped: set[str] = set()  # so each skipped bubble is logged once
        main_user = os.getenv("VRCHAT_MAIN_USER", "DumAlcoholicPa3").strip().lower()
        while True:
            await asyncio.sleep(1.2)
            try:
                img = await asyncio.to_thread(capture_luna_vrchat_frame, LUNA_W, LUNA_H, False)
                if img is None:
                    pending.clear()
                    continue
                players = self.world.snapshot()["players"]
                # Include her own names so her nametag / bubble (e.g. in a mirror) is recognized as HER
                cap_yaw, tags = self._head_yaw_now(), []
                bubbles = await asyncio.to_thread(
                    read_chatbox_bubbles, img, players + self.world.self_names, tags)
                self.note_nametags(tags, cap_yaw)
                avatar_boxes = None  # YOLO only runs if a bubble has no nametag under it

                now = time.time()
                # A VRChat menu open in her window: its labels aren't chat. Skip it, and a few seconds after
                if looks_like_vrchat_menu([b["text"] for b in bubbles]):
                    if now >= getattr(self, "_menu_open_until", 0.0):
                        log.info("[chatbox-eye] VRChat menu open in Luna's window: not reading chat")
                    self._menu_open_until = now + MENU_QUIET_S
                    pending.clear()
                    continue
                if now < getattr(self, "_menu_open_until", 0.0):
                    pending.clear()
                    continue
                # Prune old seen bubbles after 25s (same message re-sent later counts again)
                self._seen_chatboxes = {k: ts for k, ts in self._seen_chatboxes.items() if now - ts < 25.0}
                players_norm = {_norm_text(p) for p in players}
                still_visible: set[str] = set()
                for b in bubbles:
                    norm = _norm_text(b["text"])
                    if not norm or norm in players_norm or norm in self._seen_chatboxes:
                        continue
                    if norm in self._scenery_texts or self._is_own_chatbox_echo(b["text"]):
                        continue
                    if self.world.is_self(b["text"]) or (b.get("author") and self.world.is_self(b["author"])):
                        continue  # her own name / her own chat bubble (mirror), not someone talking
                    # Junk the OCR picks up: half a nametag, or (by default) anything with no nametag under it
                    ok, why = chatbox_filter.should_answer(
                        b["text"], b.get("author"), players + self.world.self_names + [main_user])
                    if not ok:
                        if norm not in self._chatbox_skipped:
                            self._chatbox_skipped.add(norm)
                            log.info("[chatbox-eye] not answering \"%s\" (%s)", b["text"][:40], why)
                        continue
                    # A real chat bubble floats over a player: nametag under it, or an avatar below it.
                    # Text on walls/signs (e.g. "Launch Pad") has neither -> remember it as scenery.
                    if not b.get("tag_below"):
                        if avatar_boxes is None:
                            try:
                                avatar_boxes = await asyncio.to_thread(detect_avatars_yolo, img)
                            except Exception:
                                avatar_boxes = []
                        if not bubble_over_avatar(b["box"], avatar_boxes):
                            self._scenery_texts.add(norm)
                            log.debug("[chatbox-eye] ignoring world text (no player under it): %s", b["text"])
                            continue
                    still_visible.add(norm)
                    hits = pending.get(norm, 0) + 1
                    # Clear, confident reads go through immediately; shaky ones need a 2nd sighting
                    # (avoids half-typed bubbles and single-frame OCR flicker)
                    if b["conf"] < 0.85 and hits < 2:
                        pending[norm] = hits
                        continue
                    pending.pop(norm, None)
                    self._seen_chatboxes[norm] = now
                    author = b.get("author")
                    if author and author.strip().lower() == main_user:
                        who = HOST_NAME
                    elif author:
                        who = reply_wording.not_host(author, HOST_NAME)   # a stranger called "Kai" is not him
                        self.ai.long_term_memory.remember_friend(author, world=self.world.snapshot().get("world", ""))
                    else:
                        who = self._world_speaker_label()
                        if who == self.UNKNOWN_SPEAKER:
                            who = f"{self.UNKNOWN_SPEAKER} (chatbox)"
                    print(f"\n[chatbox-eye] {who}: {b['text']}")
                    self.osc.typing(True)
                    if self.face_speaker_enabled:  # their bubble floats right over their head
                        bub_ox = ((b["box"][0] + b["box"][2]) / 2.0 - img.size[0] / 2.0) / (img.size[0] / 2.0)
                        self._bg(self.face_speaker(who, offset_x=bub_ox + (self._head_yaw_now() - cap_yaw) / 34.0))
                    t_now = time.time()
                    self.push(who, b["text"], True, timing={"heard": t_now, "stt": t_now})
                # Forget half-confirmed bubbles that vanished
                pending = {k: v for k, v in pending.items() if k in still_visible}
            except Exception:
                log.debug("chatbox_watch_loop iteration failed", exc_info=True)

    async def body_loop(self):
        """
        Small idle body language between replies: a relaxed pose while someone is around or she
        is told to chill, a look around when she loses the person she follows. Where she walks
        when nobody is around is her will's job (autonomy_loop, skills.py); with VRCHAT_WILL=false
        she simply stays where she is.
        """
        while True:
            await asyncio.sleep(random.uniform(6.0, 10.5))
            # Never wander off while she's thinking of a reply, talking, or about to answer someone
            if (not self.autonomy_enabled or self.speaking or self.busy or not self.events.empty()
                    or rps.showing(self)):
                continue
            if stare_prank.on(self):
                continue    # a small idle gesture would end the lean

            mode = self.world.snapshot()["mode"]
            # perception_loop() keeps _last_person_seen_ts fresh (gaze + following live there)
            seen_recently = time.time() - getattr(self, "_last_person_seen_ts", 0.0)

            if mode == "chill":
                # Stay right in place, keep natural eye/neck contact, and avoid robotic pose cycling
                action = random.choices(["cutesy_idle", "stare_smug"], weights=[75, 25], k=1)[0]
            elif mode == "follow":
                # Following is driven continuously by perception_loop(); only look around if she lost you
                if seen_recently < 10.0:
                    continue
                action = random.choice(["turn_left", "turn_right"])
            else:
                # If a player is visible (or was just being followed), stay focused on them instead of wandering away!
                if seen_recently < 8.0:
                    action = random.choices(["cutesy_idle", "stare_smug"], weights=[70, 30], k=1)[0]
                else:
                    continue  # autonomy_loop() decides where she goes when nobody is around

            action = lean_stare.swap(action, self.osc.anims, seen_recently)   # now and then she leans in and stares
            self.world.record_action(action)
            try:
                await self.osc.perform(action)
            except Exception as e:
                print(f"[body] {e}")

    # ── Will: she picks her own body goals (skills.py) ─────────────────────

    def _wake_will(self):
        if self._will_wake is not None and self.loop is not None:
            self.loop.call_soon_threadsafe(self._will_wake.set)

    async def facing_wall(self) -> bool:
        frame = await asyncio.to_thread(capture_luna_vrchat_frame)
        return frame is not None and await asyncio.to_thread(is_facing_blank_wall, frame)

    def _skill_should_stop(self) -> bool:
        """Anyone talking to her (or her talking) always wins over what her body is doing."""
        return self.speaking or self.busy or not self.events.empty()

    def _allowed_skills(self, mode: str, now: float) -> list[str]:
        if mode == "follow":
            return []
        names = [n for n, sk in SKILLS.items() if mode != "chill" or not sk.moves]
        if not (self._last_join[0] and now - self._last_join[1] < 60.0):
            names = [n for n in names if n != "greet_newcomer"]
        games = getattr(self, "games", None)
        if not (games is not None and games.may_offer(now) and now - getattr(self, "_last_person_seen_ts", 0.0) < 5.0
                and initiative.can_afford(self, now)):     # the offer is one of her few unprompted lines
            names = [n for n in names if n != "offer_game"]
        if not stare_prank.may_offer(self, now):
            names = [n for n in names if n != stare_prank.GOAL]
        if getattr(self, "is_seated", False):
            names = [n for n in names if not SKILLS[n].moves]  # she's in a seat: nothing that walks
        if stay_engaged_enabled():  # don't wander off / look around while someone's hanging out with her
            names = engaged_skills(names, seen_ago_s=now - getattr(self, "_last_person_seen_ts", 0.0),
                                   talked_ago_s=now - getattr(self, "last_user_activity", 0.0),
                                   near_m=radar_face.nearest_m(self))
        return names

    def _will_context(self, mode: str, now: float) -> str:
        seen_ago = now - getattr(self, "_last_person_seen_ts", 0.0)
        others = self.world.other_players()
        scene = self.world.fresh_scene()
        quiet = int(now - max(self.last_user_activity, self.last_activity))
        if seen_ago < 1.0:
            sight = "Someone is in view right now."
        elif seen_ago < 900:
            sight = f"Nobody in view (last saw someone {int(seen_ago)}s ago)."
        else:
            sight = "Nobody in view."
        lines = [
            f"Mode: {mode}.",
            f"Players in the room: {', '.join(others) if others else 'nobody else'}.",
            sight,
            f"Quiet for {quiet}s.",
            f"Recent goals: {', '.join(self._recent_goals) or 'none'}.",
        ]
        if scene:
            lines.append(f"What she sees: {scene[0]}")
        if self._last_join[0] and now - self._last_join[1] < 60.0:
            lines.append(f"{reply_wording.shown(self._last_join[0])} just joined.")
        if getattr(self, "is_seated", False):
            lines.append("You're sitting down, so you can't walk anywhere right now.")
        return " ".join(lines)

    async def autonomy_loop(self):
        """Every ~30s of calm (or right after a join / losing everyone), she decides what to do next."""
        self._will_wake = asyncio.Event()
        every = float(os.getenv("VRCHAT_AUTONOMY_EVERY_S", "30") or 30)
        await asyncio.sleep(10.0)
        while True:
            try:
                await asyncio.wait_for(self._will_wake.wait(), timeout=random.uniform(every * 0.85, every * 1.3))
            except asyncio.TimeoutError:
                pass
            self._will_wake.clear()
            try:
                await self._will_step()
            except Exception:
                log.exception("autonomy step failed")

    async def _will_step(self) -> str | None:
        now = time.time()
        if self._last_join[0] and now - self._last_join[1] < 60.0:
            # A join: let her finish saying hi first, then walk over
            for _ in range(80):
                if not self._skill_should_stop():
                    break
                await asyncio.sleep(0.25)
            now = time.time()
        touched = getattr(self, "touch", None)
        if touched is not None and now - touched.last_touch_ts < 15.0:
            return None  # someone is petting / booping her: stay put
        if (not self.autonomy_enabled or self._skill_should_stop() or now - self.last_user_activity < 15.0
                or self.world.wrong_account()):
            return None
        mode = self.world.snapshot()["mode"]
        allowed = self._allowed_skills(mode, now)
        if not allowed:
            return None
        talk = False
        if "greet_newcomer" in allowed:
            goal, why = "greet_newcomer", f"{self._last_join[0]} joined"
            self._last_join = ("", 0.0)
        else:
            goal, why = None, "her own pick"
            if initiative.llm_pick_enabled():   # VRCHAT_WILL_LLM=true: one LLM request per goal, as before
                choices = {n: SKILLS[n].description for n in allowed}
                try:
                    goal, talk = await asyncio.wait_for(
                        asyncio.to_thread(self.ai.pick_goal, self._will_context(mode, now), choices), timeout=8.0)
                except Exception:
                    goal = None
                why = "picked" if goal is not None else "fallback"
            if goal is None:
                goal, talk = initiative.decide(self, allowed, mode, now)   # weighted dice, no request
        if self._skill_should_stop():
            return None  # someone spoke while she was deciding
        print(f"[will] goal={goal} ({why}{', will comment' if talk else ''})")
        self._recent_goals = (self._recent_goals + [goal])[-3:]
        self.world.record_action(goal)
        result = await run_skill(self, goal, self._skill_should_stop)
        if result != "done":
            print(f"[will] {goal} -> {result}")
        about = "a word about what she is doing"
        if talk and not SKILLS[goal].silent and result == "done" and not self._skill_should_stop() and initiative.may_speak(self, about):
            self._will_spoke_ts = time.time()
            line = (f"[System: You just decided on your own to {SKILLS[goal].description}. Say one short, "
                    f"natural line about it. Don't claim anything you weren't told.{self._sight_clause()}]")
            self.enqueue(LunaEvent(priority=P_IDLE, kind="prompt", ttl=6.0, tag="luna (will)", text=line,
                                   make=initiative.charged(self, about, text=line)))
        return goal

    # ── Autonomous Mind Loop (Vision-Grounded Spontaneous Thoughts) ────────

    async def mind_loop(self):
        """Gives Luna free will to look around her VRChat view and comment on what she sees."""
        base_interval = max(30, int(getattr(self.args, "think_every", 85) or 85))
        while True:
            wait_s = random.uniform(base_interval * 0.8, base_interval * 1.35)
            await asyncio.sleep(wait_s)
            if not self.autonomy_enabled or self.busy or not self.events.empty():
                continue
            if time.time() - self.last_activity < base_interval * 0.7:
                continue
            if time.time() - self._will_spoke_ts < 60.0:
                continue  # she just talked about what she's doing; don't double up
            if not initiative.may_speak(self, "an idle thought"):
                continue  # this hour's lines of her own are used, or her brain is on a backup
            # Short TTL: if anyone talks first, the idle thought is simply dropped (and not counted)
            self.enqueue(LunaEvent(
                priority=P_IDLE, kind="prompt", ttl=5.0, tag="luna (autonomous)",
                make=initiative.charged(self, "an idle thought", make=self._make_autonomous_prompt),
            ))

    async def _look_and_store(self, background: bool = True) -> None:
        """Takes a fresh look through her eyes and remembers the description (if there is a new one).
        background=False forces a real look (new world, just logged in) even if the view seems unchanged."""
        if not self.vision:
            return
        obs = await self.vision.look(background=background)  # idle look: may reuse the last view if unchanged
        if obs["scene"]:
            self.world.set_visual_scene(obs["scene"], obs.get("source", "cloud"))
            if not obs.get("cached"):
                print(f"[eyes] {obs['scene']}")

    async def _make_autonomous_prompt(self) -> tuple[str | None, str | None]:
        await self._look_and_store()
        scene = self.world.fresh_scene()
        others = self.world.other_players()
        if scene and random.random() < 0.6:
            prompt = (
                f"[System: Things went quiet. You can see: \"{scene[0]}\". Make one short natural comment "
                f"about something in that description: your opinion of it, not a question. Don't add details it doesn't mention.]"
            )
        elif others and random.random() < 0.45:
            someone = random.choice(others)
            prompt = (f"[System: Things went quiet. {someone} is in the room. Say one casual line to them: a "
                      f"remark or an opinion, not a question. Don't claim to know anything about them you weren't told.]")
        else:
            prompt = f"[System: {random.choice(AUTONOMOUS_THOUGHT_PROMPTS)}]"
        return prompt, None

    def _sight_clause(self) -> str:
        """'and mention X' only when she has a fresh real description; otherwise no visual claim at all."""
        scene = self.world.fresh_scene()
        if scene:
            return f" You can see: \"{scene[0]}\". Mention one thing from that description (don't add details)."
        return " You haven't had a proper look yet, so don't describe the room."

    async def _make_world_prompt(self, world_name: str) -> tuple[str | None, str | None]:
        await self._look_and_store(background=False)
        return (
            f"[System: You just spawned into the VRChat world '{world_name}'. Give a short first impression "
            f"(1-2 sentences).{self._sight_clause()}]",
            None,
        )

    async def _make_wake_prompt(self) -> tuple[str | None, str | None]:
        await self._look_and_store(background=False)
        snap = self.world.snapshot()
        return (
            f"[System: You just logged into VRChat in the world '{snap['world']}'. Say a quick hello to Kai."
            f"{self._sight_clause()}]",
            None,
        )

    def _check_luna_mic(self, mic: str) -> bool:
        """Warns (once per device) when her VRChat isn't listening to VB-Cable: she'd broadcast YOUR mic."""
        from luna.audio_devices import is_vb_cable_mic, query_devices, vb_cable_mic_name
        if is_vb_cable_mic(mic):
            if getattr(self, "_mic_warned", ""):
                print(f"[audio] Luna's VRChat mic is now '{mic}' - her voice reaches VRChat again")
            self._mic_warned = ""
            return True
        if getattr(self, "_mic_warned", "") != mic:
            self._mic_warned = mic
            try:
                cable = vb_cable_mic_name(query_devices()) or "CABLE Output (VB-Audio Virtual Cable)"
            except Exception:
                cable = "CABLE Output (VB-Audio Virtual Cable)"
            print()
            print("!" * 64)
            print(f"[audio] Luna's VRChat is using '{mic}' as her mic: she broadcasts YOUR voice, not hers.")
            print(f"        In HER VRChat window: Settings > Audio > Microphone > '{cable}'")
            print("!" * 64)
            print()
        return False

    async def on_vrc_event(self, kind: str, value: str):
        """
        Triggered by the VRChat log watcher (as its own task, so it never blocks log tailing).
        Never speaks directly: it only enqueues events for the conductor.
        """
        if kind == "mic_device":
            self._check_luna_mic(value)
            return
        if kind == "invite_received":
            # Triggered ONLY when you click 'Invite' on kairu! in VRChat (never loops!)
            print(f"\n[vrchat] Invite received from Kai -> auto-accepting world: {value}")
            await asyncio.to_thread(travel_luna_to_instance, value, self.use_vr)
            return

        if kind == "player_join":
            remember_join(self.world, self.ai.long_term_memory, value)      # never herself (world_watcher)
            visits.joined(self, value)
            if not self.world.is_self(value):
                self._last_join = (value, time.time())
                if self.loop is not None:
                    self.loop.call_later(3.0, self._wake_will)  # after the spoken greeting is queued

        if not self.autonomy_enabled or kind not in ("world_change", "player_join"):
            return
        if kind == "world_change":
            print(f"\n[vrchat] Entered world: {value}")
            self._scenery_texts.clear()
            await asyncio.sleep(4.0)  # let the world finish loading before looking around
            self.enqueue(LunaEvent(
                priority=P_EVENT, kind="prompt", ttl=20.0, action="look_around",
                tag="luna (world)", make=lambda: self._make_world_prompt(value),
            ))

        elif kind == "player_join":
            print(f"\n[vrchat] Player joined: {value}")
            now = time.time()
            if now - self.last_join_greet < 25.0:
                return
            self.last_join_greet = now
            await asyncio.sleep(2.0)
            self.enqueue(LunaEvent(
                priority=P_EVENT, kind="prompt", ttl=15.0, action="wave", tag="luna (greet)",
                text=(f"[System: {HOST_NAME} just joined the room. Greet him.]"
                      if self.world.is_host_player(value) else
                      f"[System: A player named '{reply_wording.shown(value)}' just joined the room. Greet them briefly; you know "
                      f"nothing else about them unless your memory says so.{visits.fact(self, value)}]"),
            ))

    # ── Conductor: the ONLY place that generates replies and speaks ────────

    def _is_expired(self, ev: LunaEvent) -> bool:
        age = time.time() - ev.created
        if age <= ev.ttl:
            return False
        what = ev.text[:60] if ev.kind == "chat" else ev.tag
        print(f"[queue] dropped stale {ev.kind} from {ev.user or ev.tag} ({age:.1f}s old): {what}")
        return True

    def _merge_pending_chat(self, ev: LunaEvent) -> LunaEvent:
        """
        Folds in the same speaker's follow-up messages, but only those that arrived BEFORE anyone
        else spoke, so Kai -> Mika -> Kai is still answered Kai, Mika, Kai. Drops stale events.
        """
        pending: list[LunaEvent] = []
        while True:
            try:
                other = self.events.get_nowait()
            except asyncio.QueueEmpty:
                break
            if not self._is_expired(other):
                pending.append(other)
        merged = [ev]
        keep: list[LunaEvent] = []
        run_open = True
        for other in sorted(pending, key=lambda e: e.seq):  # arrival order
            if other.kind == "chat":
                if run_open and other.user == ev.user:
                    merged.append(other)
                    continue
                run_open = False  # someone else spoke: later messages wait their turn
            keep.append(other)
        for other in keep:
            self.events.put_nowait(other)
        if len(merged) == 1:
            return ev
        merged.sort(key=lambda e: e.seq)
        latest = merged[-1]
        print(f"[queue] merged {len(merged)} messages from {ev.user}")
        if any(e.timing.get("hard") for e in merged):
            latest.timing["hard"] = True  # one of them was clearly said to her: the merged line is too
        if any(e.timing.get("restarted") for e in merged):
            latest.timing["restarted"] = True  # a reply to this was dropped once already (reply_guard.py)
        return replace(
            latest,
            seq=ev.seq,
            priority=min(e.priority for e in merged),
            text=" ".join(e.text for e in merged),
            heard=any(e.heard for e in merged),
        )

    def _log_latency(self, ev: LunaEvent):
        t = ev.timing
        parts: list[str] = []
        record: dict = {"ts": round(time.time(), 3), "user": ev.user, "chars": len(ev.text)}
        prev_val = None
        first_val = None
        for key, label in _LATENCY_MARKS:
            val = t.get(key)
            if val is None:
                continue
            if prev_val is not None and label:
                seg = max(0.0, val - prev_val)
                parts.append(f"{label} {seg:.2f}")
                record[label] = round(seg, 3)
            if first_val is None:
                first_val = val
            prev_val = val
        if "voice" not in t or first_val is None:
            return
        total = t["voice"] - first_val
        record["total"] = round(total, 3)
        start_lbl = "after you stopped talking" if "spoke_end" in t else "after input"
        print(f"[latency] {' | '.join(parts)} => first sound {total:.2f}s {start_lbl}")
        try:
            with LATENCY_LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except OSError:
            log.debug("could not write latency log", exc_info=True)

    async def _run_prompt_event(self, ev: LunaEvent):
        prompt, action = ev.text, ev.action
        if ev.make is not None:
            prompt, made_action = await ev.make()
            action = action or made_action
        if not prompt:
            return
        await self._generate_and_speak(prompt, "System", action=action, tag=ev.tag)

    async def account_guard_loop(self):
        """
        Every 2s: if Luna's VRChat window (Profile 1) is logged into Kai's main account, close the
        OSC/headset output gate so nothing is said or done as Kai; reopen it once she's on her own account.
        """
        last_warn = 0.0
        while True:
            await asyncio.sleep(2.0)
            wrong = self.world.wrong_account()
            if wrong:
                if self.osc.enabled:
                    self.osc.set_enabled(False)
                    last_warn = 0.0
                if time.time() - last_warn > 60.0:
                    last_warn = time.time()
                    print("\n" + "!" * 64)
                    print(f"[guard] Luna's VRChat window is logged in as '{self.world.luna_account}' "
                          f"(your main account).")
                    print("[guard] She is muted and frozen so nothing happens as you. In her window:")
                    print("[guard]   Esc -> Settings -> Log Out, then log in as her account (not Google/Steam).")
                    print("!" * 64 + "\n")
            elif not self.osc.enabled:
                self.osc.set_enabled(True)
                print(f"[guard] Luna is on '{self.world.luna_account or 'her own account'}' again; resuming.")

    async def vision_refresh_loop(self):
        """Keeps a recent scene description cached so replies never wait on cloud vision."""
        interval = max(15.0, float(os.getenv("VRCHAT_VISION_REFRESH_S", "45") or 45))
        while True:
            await asyncio.sleep(interval)
            if not self.vision or self.busy:
                continue
            # Only spend vision calls when someone is around or talked recently
            social = (time.time() - self.last_user_activity < 300.0) or bool(self.world.snapshot()["players"])
            if not social:
                continue
            try:
                await self._look_and_store()
            except Exception:
                log.debug("background vision refresh failed", exc_info=True)

    def _one_reply(self, ev: LunaEvent) -> LunaEvent | None:
        """In a group with several lines waiting for her: the one she answers; the rest ride along in
        the room note or are dropped as stale (one_reply.py). None = nothing left worth answering."""
        if not one_reply.enabled() or ev.timing.get("restarted") or self._room_size() == "pair":
            return ev
        lines, rest = [ev], []
        while True:
            try:
                other = self.events.get_nowait()
            except asyncio.QueueEmpty:
                break
            if self._is_expired(other):
                continue
            # "stop talking" and her own prompts keep their place in the queue
            (lines if other.kind == "chat" and not quiet_mode.is_hush(other.text) else rest).append(other)
        for other in rest:
            self.events.put_nowait(other)
        now = time.time()
        heard = [e.timing.get("heard", e.created) for e in lines]
        choice = one_reply.choose(
            [one_reply.Line(e.user, bool(e.timing.get("hard", True)), ts) for e, ts in zip(lines, heard)],
            now, HOST_NAME)
        for i in choice.stale:
            print(f"[queue] dropped stale chat from {lines[i].user} ({now - heard[i]:.1f}s old): {lines[i].text[:60]}")
        for i in choice.also:
            self.crowd.also(lines[i].user, lines[i].text, now)
        if choice.answer is None:
            return None
        if choice.also:
            print(f"[queue] one reply for {1 + len(choice.also)} waiting lines: answering {lines[choice.answer].user}")
        return lines[choice.answer]

    def _new_reply_guard(self, ev: LunaEvent, since: float):
        """Watches this chat turn until her first sound (reply_guard.py). None = off, or already restarted once."""
        if not reply_guard.enabled() or ev.timing.get("restarted"):
            return None
        src, voice = ev.timing.get("src"), None
        if src == "mic" and getattr(self, "_kai_voice_seen", False):
            voice = self._kai_voice_log          # your avatar's voice meter: yours alone
        elif src == "world" and self._room_size() == "pair":
            voice = self._world_voice_log        # one on one, what her VRChat plays is that one person

        def said_more() -> bool:
            return any(ts > since and who == ev.user and not quiet_mode.is_hush(text)
                       for ts, who, text in getattr(self, "_heard_lines", []))

        return reply_guard.ReplyGuard(
            ev.user, since, said_more=said_more,
            talk_s=(lambda a, b: voice.coverage(a, b) * (b - a)) if voice is not None else None)

    def _crowd_context(self, user: str, why: str = "") -> str | None:
        """What the room was saying since she last spoke, plus how to answer in a group (crowd.py)."""
        if getattr(self, "crowd", None) is None:
            return None
        now = time.time()
        size = self._room_size(now)
        wording = getattr(self, "wording", None)
        return self.crowd.turn_context(user, now, size, len(self.world.other_players()) + 1, why=why,
                                       name_ok=wording is None or wording.would_name(user, now, size)) or None

    def _idle_ok(self) -> bool:
        if getattr(self, "crowd", None) is None:
            return True
        now = time.time()
        return self.crowd.idle_ok(now, self._world_voice_log.last(), self._room_size(now),
                                  self._world_voice_log.coverage(now - 10.0, now))

    def _note_reply(self, ev: LunaEvent, since: float):
        """After a turn: tell the crowd logic who she just answered and whether she asked something."""
        if getattr(self, "crowd", None) is None:
            return
        if not any(ts >= since for ts, _w, _n in self._recent_self[-4:]):
            return  # she didn't actually say anything (empty reply, model error)
        chat = ev.kind == "chat"
        self.crowd.replied(ev.user if chat else None, self._last_speak_end_ts,
                           asked=getattr(self, "_last_question_ts", 0.0) >= since,
                           world=not chat or ev.timing.get("src") == "world",
                           why=ev.timing.get("why", ""))

    async def conductor_loop(self):
        """Pulls one event at a time (highest priority first), drops stale ones, and speaks."""
        while True:
            ev = await self.events.get()
            if self._is_expired(ev):
                continue
            if self.world.wrong_account():
                # Her window is logged into Kai's account: speaking now would happen AS Kai
                print(f"[guard] dropped {ev.kind} ({ev.user or ev.tag}): Luna's window is on the wrong account")
                continue
            hushed = self.quiet.gate(ev.kind, ev.text, time.time())
            if hushed != "ok":
                self.osc.typing(False)
                if hushed == "hush":   # told to stop talking: one fixed line, then silence until her name
                    print(f"[quiet] told to be quiet (\"{ev.text[:40]}\"): silent until she hears her name")
                    self.busy = True
                    try:
                        await self._speak_and_move(self.quiet.ack(), tag="luna (quiet)", emotion="annoyed")
                    finally:
                        self.busy = False
                elif ev.kind == "chat":
                    log.info("[quiet] staying out of it: %s", ev.text[:60])
                continue
            if ev.kind == "chat":
                ev = self._one_reply(self._merge_pending_chat(ev))
                if ev is None:
                    self.osc.typing(False)
                    continue
                src = ev.timing.get("src")
                waited = 0.0
                # Still talking? Let them finish, then answer the whole thing once (turn_taking.py).
                # The "still talking" signal must share a clock with the line itself:
                if src == "mic" and getattr(self, "_kai_voice_seen", False):
                    waited = await turn_taking.wait_for_floor(   # your avatar's Voice signal (this PC)
                        self._kai_voice_log.last, self.events.qsize,
                        line_end_ts=ev.timing.get("spoke_end"), resumed_s=turn_taking.RESUMED_MIC_S,
                        early_end=turn_end.shared().early_end)
                elif src == "world":
                    now = time.time()
                    size = self._room_size(now)  # in a group she waits for a longer gap (crowd.py)
                    waited = await turn_taking.wait_for_floor(   # what her own VRChat is playing
                        self._world_voice_log.last, self.events.qsize,
                        noisy_share=self._world_voice_log.coverage(now - 10.0, now),
                        line_end_ts=ev.timing.get("spoke_end"),
                        quiet_s=crowd.quiet_s(size), max_wait_s=crowd.max_wait_s(size))
                    still_talking = time.time() - self._world_voice_log.last() < crowd.quiet_s(size)
                    if size != "pair" and not self.crowd.still_wanted(
                            ev.timing.get("hard", True), ev.timing.get("heard", ev.created), still_talking, size):
                        log.info("[turn] let \"%s\" pass: the moment is gone", ev.text[:40])
                        self.osc.typing(False)
                        continue
                if waited:
                    ev = self._merge_pending_chat(ev)
                    log.info("[turn] waited %.1fs for %s to finish", waited, ev.user)
                if ev.heard and self.args.wake_word and not is_luna_mentioned(ev.text):
                    continue
            elif ev.priority >= P_IDLE and not self._idle_ok():
                continue  # a thought of her own, but the group is mid-conversation: keep it to herself
            ev.timing["picked"] = t_picked = time.time()
            self.busy = True
            try:
                if ev.kind == "chat":
                    if ev.heard and getattr(self, "face_speaker_enabled", False):
                        self._bg(self.face_speaker(ev.user, role="answering"))  # she looks at who she's answering
                    guard = self._turn_guard = self._new_reply_guard(ev, t_picked)
                    await self.respond(ev.user, ev.text, ev.timing)
                    if guard is not None and guard.dropped:
                        # They carried on before she made a sound: back in the queue, once. She waits
                        # for the floor again and answers it together with what they added.
                        ev.timing["restarted"] = True
                        ev.created = time.time()
                        self.events.put_nowait(ev)
                    else:
                        self._log_latency(ev)
                else:
                    await self._run_prompt_event(ev)
            except Exception:
                log.exception("conductor failed on %s event (%s)", ev.kind, ev.tag)
            finally:
                self._turn_guard = None
                self.osc.typing(False)
                self.busy = False
                self._note_reply(ev, t_picked)

    # ── Main Entry Loop ────────────────────────────────────────────────────

    async def _auto_mute_luna_tab_loop(self):
        """Continuously ensures ONLY Luna's VRChat (--profile=1) window stays muted in Windows Volume Mixer."""
        while True:
            newly = await asyncio.to_thread(mute_luna_vrchat_process, self._muted_luna_pids)
            for pid in newly:
                print(f"[audio] Auto-muted Luna's VRChat window (PID {pid}, --profile=1) in Windows Volume Mixer")
            await asyncio.sleep(2.0)  # a new audio session starts at full volume: catch it quickly

    async def run(self):
        self.loop = asyncio.get_running_loop()
        asyncio.create_task(watch_vrchat_logs(self.world, self.on_vrc_event))
        asyncio.create_task(self._auto_mute_luna_tab_loop())
        await asyncio.sleep(0.5)
        snap = self.world.snapshot()

        print("=" * 64)
        print("        LUNA AI VTUBER - AUTONOMOUS VRCHAT COMPANION")
        print("=" * 64)
        print(f"  Brain     : {self.ai.provider} / {self.ai.model}")
        print(f"  Dataset   : {len(self.ai.retriever.rows)} rows (HuggingFace Neuro-sama-QnA + neuro.alpha + Sassy/Smug)")
        eyes_desc = "OFF"
        if self.vision:
            if self.vision.provider == "local":
                cloud_v = "no scene descriptions (VISION_PROVIDER=local)"
            elif self.vision.gemini_key:
                cloud_v = f"Gemini {self.vision.gemini_model}"
            elif self.vision.provider == "gemini":
                cloud_v = "no scene descriptions (VISION_PROVIDER=gemini but no GEMINI_API_KEY)"
            else:
                cloud_v = f"Groq {self.vision.model}"
            eyes_desc = f"ON ({cloud_v} + YOLOv8-nano avatar tracking)"
        print(f"  Eyes      : {eyes_desc}")
        print(f"  VRChat    : world='{snap['world']}' | players={snap['players'] or ['(solo)']}")
        print(f"  OSC       : {self.osc.host}:{self.osc.port}  (chatbox + /input/* locomotion)")
        print(f"  6-DOF VR  : Streaming 60Hz Head + Hands -> UDP 127.0.0.1:27015 (driver_luna)")
        print(f"  Autonomy  : {'ON (' + snap['mode'].upper() + ' mode)' if self.autonomy_enabled else 'OFF (manual)'}")
        print(f"  Voice Out : {'OFF (chatbox only)' if not self.voice else ' + '.join(x for x in (self.voice.audio_device, self.voice.mirror_device) if x)}")
        print(f"  Talk key  : {'ON (/input/Voice; works with Push to Talk and Toggle)' if self.use_ptt else 'OFF (--no-ptt / VRCHAT_PTT=false)'}")
        ear_mode_lbl = "VRC TALK ONLY (Hold V in VRChat | Press F8 to toggle)" if self.vrc_talk_only else "ALWAYS LISTEN (Open Mic | Press F8 to toggle)"
        print(f"  Ears      : {'ON [' + ear_mode_lbl + ']' if self.args.listen else 'OFF (use --listen)'}")
        if not self.args.listen:
            we_lbl = "OFF (use --listen)"
        else:
            from platforms.vrchat.process_audio import world_ears_mode
            we_lbl = {"vrchat": "ON (only Luna's VRChat: no Discord / PC sounds)",
                      "off": "OFF (VRCHAT_WORLD_EARS=off)"}[world_ears_mode()]
        print(f"  World Ears: {we_lbl}")
        print(f"  Groups    : crowd rules {'ON' if self.crowd else 'OFF'} | group gaze "
              f"{'ON' if self.group_gaze else 'OFF'} | voice ID "
              f"{'ON' if self.voice_embedder.available() else 'OFF (see platforms/vrchat/voices.py)'}")
        print("=" * 64)
        print("Tip: Hold 'V' in VRChat to talk to Luna, or press 'F8' (or type 'toggle') to switch to Always-Listen!")
        print("Type below (or speak into your mic) to talk to Luna. Type 'quit' to exit.\n")

        if self.args.listen:
            self.start_all_ears()
        # A brain that crashed or was killed may have left sticks / buttons / talk held down
        self.osc.stop_all()
        if self.use_ptt:
            self.osc.client.send_message("/input/Voice", 0)
        if avatar_profile_enabled():
            self.load_avatar_profile(startup_avatar_id())
            self.avatar.on_avatar_change(self.load_avatar_profile)
        if body_fit.enabled():                              # her arm poses sized to the avatar she wears
            def fit_body(avatar_id):
                body_fit.wear(avatar_id, getattr(self.osc, "vr_tracker", None))
            fit_body(startup_avatar_id())
            self.avatar.on_avatar_change(fit_body)
        if self.avatar.start(self.loop):
            asyncio.create_task(wall_sense.loop(self))     # her wall rays: [walls] lines
            touch = touch_enabled()
            if touch:
                self.touch.attach(self.avatar)
            touch_lbl = "OFF" if not touch else ("ON" if self.touch.sensors else "ON, no touch sensors on this avatar")
            print(f"[avatar] listening on 127.0.0.1:{self.avatar.port} (touch {touch_lbl}"
                  f", body sense {'ON' if self.body_sense_enabled else 'OFF'}"
                  f"{', debug' if self.avatar.debug else ''})")
            if self.body_sense_enabled:
                asyncio.create_task(self.body_sense_loop())
            if radar_log.enabled():                     # first live checks of her head sensors
                asyncio.create_task(radar_log.record(self.avatar.get))
        asyncio.create_task(self.console_loop())
        asyncio.create_task(reflect.quiet_loop(self))   # after-session look back (LUNA_REFLECT)
        self.osc.start_drive()
        asyncio.create_task(self.account_guard_loop())
        asyncio.create_task(self.perception_loop())
        asyncio.create_task(self.life_loop())
        asyncio.create_task(self.chatbox_watch_loop())
        if self.vision:
            asyncio.create_task(self.vision_refresh_loop())
        if self.autonomy_enabled:
            asyncio.create_task(self.body_loop())
            asyncio.create_task(solo_talk.idle_loop(self))   # solo talk, or mind_loop with VRCHAT_SOLO_TALK=false
            if self.will_enabled:
                asyncio.create_task(self.autonomy_loop())

        # Take an initial look through her VRChat window and greet (via the conductor like everything else)
        if getattr(self.args, "resume", False):
            self.enqueue(LunaEvent(
                priority=P_EVENT, kind="prompt", ttl=20.0, tag="luna (back)",
                text="[System: Your brain just restarted, so you zoned out for a few seconds. You're still in "
                     "the same place. Say one very short line that you're back. Don't describe the room.]",
            ))
        else:
            self.enqueue(LunaEvent(
                priority=P_EVENT, kind="prompt", ttl=60.0, action="wave",
                tag="luna (awake)", make=self._make_wake_prompt,
            ))
        await self.conductor_loop()


LAST_LAUNCH_PATH = Path(__file__).resolve().parents[2] / "data" / "luna_last_launch.json"
_DEFAULT_RESUME_FLAGS = ["--vr", "--listen"]  # what start_vrchat.bat uses


def forget_launch_flag(flag: str, path: Path = LAST_LAUNCH_PATH):
    """Drops one flag from the remembered launch flags (e.g. --vr after falling back to Desktop)."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps([a for a in saved if a != flag]), encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass


def resolve_launch_flags(argv: list[str], path: Path = LAST_LAUNCH_PATH) -> list[str]:
    """A normal launch remembers its flags; a --resume brain gets the same ones back (VR body, ears...)
    even if it was started bare, so a restart never comes back as a deaf statue."""
    if "--resume" not in argv:
        if "--list-devices" not in argv:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(argv), encoding="utf-8")
            except OSError:
                pass
        return argv
    try:
        saved = [a for a in json.loads(path.read_text(encoding="utf-8")) if isinstance(a, str)]
    except (OSError, ValueError):
        saved = list(_DEFAULT_RESUME_FLAGS)
    merged, i = list(argv), 0
    while i < len(saved):
        flag = saved[i]
        value = saved[i + 1] if i + 1 < len(saved) and not saved[i + 1].startswith("--") else None
        i += 2 if value is not None else 1
        if flag.startswith("--") and flag not in merged and flag != "--resume":
            merged += [flag] + ([value] if value is not None else [])
    if merged != argv:
        print(f"[brain] resume: reusing launch flags {' '.join(merged[len(argv):])}")
    return merged


def main():
    # Player names can contain characters a non-UTF-8 console can't show (e.g. "kairuǃ");
    # never let a print() crash a loop over that.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    from luna.console_log import start_console_log
    console_log_path = start_console_log()  # before logging grabs stderr, so warnings are saved too
    logging.basicConfig(
        level=os.getenv("LUNA_LOG_LEVEL", "INFO").upper(),
        format="[%(levelname)s %(name)s] %(message)s",
    )
    quiet_noisy_loggers()
    sys.argv[1:] = resolve_launch_flags(sys.argv[1:])
    args = parse_args()
    if args.list_devices:
        list_devices()
        return
    kill_other_luna_brains()
    if console_log_path:
        print(f"[log] saving this session to {console_log_path}")
        if console_view.current_mode() == "chat":
            print("[log] this window shows the conversation only: type  details  for everything, "
                  "or open Luna_Details.bat for it in a second window")
    use_vr = getattr(args, "vr", False) or env_flag("VRCHAT_VR_MODE", False)
    if getattr(args, "resume", False):
        print("[brain] resuming: SteamVR and Luna's VRChat are left as they are")
        configure_vrchat_registry_for_luna()  # right mic name saved for her next VRChat start
    elif not getattr(args, "no_launch", False):
        if use_vr and not ensure_luna_vrchat_window(use_vr=True):
            args.vr = False  # SteamVR fallback: the agent must run its Desktop-mode body
            os.environ["VRCHAT_VR_MODE"] = "false"
            forget_launch_flag("--vr")  # so a 'restart' (--resume) brain stays in Desktop mode too
        elif not use_vr:
            ensure_luna_vrchat_window(use_vr=False)
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.run(LunaInVRChat(args).run())
    except KeyboardInterrupt:
        print("\nLuna logged off.")


if __name__ == "__main__":
    main()
