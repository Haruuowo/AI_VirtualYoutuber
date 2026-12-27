"""
Full-body animations that live inside her avatar: her whole body plays them (hips, legs, elbows,
fingers), which head-and-hands streaming cannot do.

One synced Int on the avatar, "Luna/Anim", picks the animation: 0 = nothing (she is tracked as
always), N = animation N. The avatar's Action layer does the rest (blend in, tracking off for the
parts the clip owns, blend out and tracking back on at 0). It is built in Unity by
Assets/Editor/LunaAnimSetup.cs, which also writes the table of what the avatar holds:
name, number, seconds, loop or one-shot, and mode
    emote = whole body animated      pose = head stays tracked, so she keeps looking at people
    arms  = arms and fingers only, hips and legs stay VRChat's
Copy that table (D:/Unity/Export/avatars/Yumeka_anims.json) to data/avatar_anims/<avatar id>.json
whenever the Unity setup is run again. Which ACTION plays which animation is in our notes on the
avatar, platforms/vrchat/avatars/<avatar id>.json, section "anims" (existing action tags only).

Nothing here is sent unless all three hold: the switch is on, the table exists, and VRChat's
parameter list for the avatar she wears has "Luna/Anim" (so the avatar was published with it).
An action with an animation then sends its number, waits the clip out and returns to 0, and her
streamed pose and finger shape for that action are not sent. Every other action moves as before.

VRCHAT_AVATAR_ANIMS=true     turn it on (default OFF: not yet tried in a live session). Off = this
                             module sends nothing and every action is the streamed one, as before.
VRCHAT_AVATAR_IDLE=<name>    an idle from the table (e.g. happy_idle) she falls into after a few calm
                             seconds; dropped the moment she talks, acts or walks. Empty = no idle.
                             Several, with commas (main_idle,hip_idle,cute_idle): the FIRST is her everyday
                             stand and the others are changes from it. She goes main, a change, main, the
                             next change, and so on.
VRCHAT_AVATAR_IDLE_TALK=false  the idle is dropped the moment she talks, and her streamed talking hands (raised
                             in front of her) show instead. Default: she keeps the idle while she talks and
                             through the stances that come with nearly every reply (IDLE_KEEPS: her smug
                             stare is a head tilt, and her head is still tracked in a "pose"), so her arms
                             stay put. Walking, an action or an arm gesture of her own end it either way.
                             An idle that was interrupted comes back as the SAME one until its time is up.
VRCHAT_AVATAR_IDLE_SWAP_S=   how long an idle stays before the next takes over. Not set: her main idle 3 to 5
                             minutes and a change 1 to 2 minutes, picked anew each time. A number = that many
                             seconds for every one of them; 0 = never.
VRCHAT_IDLE_FACE=false       an idle no longer brings a face with it. Default: an idle wears the face her
                             avatar file names for it, if it names one (section "face" > "actions", e.g.
                             "smug_idle": her quiet smug smile), for its whole turn in quiet moments: on for
                             IDLE_FACE_S, a short rest so she blinks and her eyes follow people, on again, and
                             off when the idle ends. While she talks, the sentence's emotion decides, as always.
VRCHAT_TALK_GESTURES=false   no talking gestures. Default: while she talks in an idle our notes give gestures
                             to (section "anims" > "talk": idle -> short one-shot animations that start and end
                             in that idle's stand), she plays one a moment into her sentence and another every
                             few seconds, then goes straight back to the idle: small arm and hand movement, so
                             she is not frozen while she speaks. "talk_moods" keeps a gesture to the emotions
                             named for it (a raised finger for smug lines). Off, or an idle with no gestures
                             named: she holds the idle while she talks, as before.
VRCHAT_IDLE_FIDGETS=false    no fidgets. Default: in quiet moments of an idle our notes give fidgets to (section
                             "anims" > "fidgets": idle -> short one-shot animations that start and end in that
                             idle's stand), her hands do something small now and then (a peace sign beside her
                             face, her fingertips tapping together) and she goes straight back to the idle.
                             Never while she talks. A fidget may bring a face (section "face" > "actions").
VRCHAT_IDLE_FIDGET_S=        about how many seconds between two fidgets (never under 8). Not set: 25 to 55.
VRCHAT_MOOD=false            her lingering mood (mood.py) has no say. Default: it tilts two picks made here, by our
                             notes (section "anims" > "moods": mood -> the idles and fidgets that go with it): which
                             change from her main idle comes next, once one is due, and which fidget she does. Never
                             when or how often. No mood, or no notes on it: picked as before.
Console: `anim` lists them, `anim <name or number>` plays one (a loop stays until `anim off`).

Pure: the caller hands in how to send a parameter and the clock; only changes are sent.
"""
from __future__ import annotations

import json
import os
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from platforms.vrchat.flags import env_flag

TABLE_DIR = Path(__file__).resolve().parents[2] / "data" / "avatar_anims"
IDLE_SWAP_S = (180.0, 300.0)   # with several idles named: her main one stays 3 to 5 minutes ...
IDLE_VARY_S = (60.0, 120.0)    # ... and a change from it 1 to 2 minutes, then back to the main one
IDLE_FACE_S = 20.0          # the look that goes with an idle (her avatar file names it) is on for this long ...
IDLE_FACE_REST_S = 3.0      # ... then her normal face for a moment (blinking, eyes on people), and on again
IDLE_KEEPS = ("stare_smug", "cutesy_idle")   # stances her head does: the idle stays under them
IDLE_BACK_S = 1.2           # ... but an idle that was only interrupted is back this soon (less standing with her arms out)
IDLE_AFTER_S = 4.0          # calm for this long before the idle starts
TALK_FIRST_S = (0.3, 1.0)   # a talking gesture this long into her sentence ...
TALK_GAP_S = (1.6, 4.5)     # ... and the next one this long after the last has ended, while she still talks
FIDGET_GAP_S = (25.0, 55.0)  # quiet in her idle for this long, then her hands do something small
MOOD_WEIGHT = 3             # an idle or fidget that goes with her lingering mood is this many times as likely
MODES = ("emote", "pose", "arms")
_IDLE = "(idle)"            # who started what is playing: an action's name, the idle, a talking gesture or the console
_TALK = "(talk)"
_FIDGET = "(fidget)"
_OVER_IDLE = (_IDLE, _TALK, _FIDGET)    # what plays on top of, or as, her idle and hands back to it
_CONSOLE = "(console)"


def enabled() -> bool:
    return env_flag("VRCHAT_AVATAR_ANIMS", False)


@dataclass(frozen=True)
class Anim:
    name: str
    number: int
    seconds: float
    loop: bool
    mode: str


def load_table(avatar_id: str, root: Path | None = None) -> dict | None:
    """The table Unity wrote for this avatar, or None (no file, unreadable, odd id)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", avatar_id or ""):
        return None
    try:
        table = json.loads(((root or TABLE_DIR) / f"{avatar_id}.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return table if isinstance(table, dict) else None


def _notes(data) -> dict | None:
    sec = data.get("anims") if isinstance(data, dict) else None
    return sec if isinstance(sec, dict) and isinstance(sec.get("param"), str) and sec["param"] else None


def param_for(data) -> str | None:
    """The parameter this avatar's animations hang on, when the switch is on and our notes name one."""
    sec = _notes(data) if enabled() else None
    return sec["param"] if sec else None


@dataclass
class AnimMap:
    param: str
    by_name: dict[str, Anim] = field(default_factory=dict)
    by_number: dict[int, Anim] = field(default_factory=dict)
    actions: dict[str, Anim] = field(default_factory=dict)      # action tag -> its animation
    choices: dict[str, tuple[str, frozenset]] = field(default_factory=dict)     # her own menu (body_pick.py): name -> (when, moments)
    talk: dict[str, list[Anim]] = field(default_factory=dict)   # idle -> the gestures she makes while she talks in it
    talk_moods: dict[str, set[str]] = field(default_factory=dict)   # gesture -> only for these emotions
    fidgets: dict[str, list[Anim]] = field(default_factory=dict)    # idle -> what her hands do in its quiet moments
    moods: dict[str, dict[str, list[Anim]]] = field(default_factory=dict)   # lingering mood -> "idles" / "fidgets" it likes

    @classmethod
    def build(cls, data, table) -> "AnimMap | None":
        """Our notes on the avatar + the table Unity wrote. None when either is missing or unusable."""
        sec = _notes(data)
        rows = table.get("anims") if isinstance(table, dict) else None
        if sec is None or not isinstance(rows, list) or table.get("param", sec["param"]) != sec["param"]:
            return None
        amap = cls(sec["param"])
        for row in rows:
            try:
                anim = Anim(str(row["name"]).lower(), int(row["number"]), float(row["seconds"]),
                            bool(row.get("loop")), str(row.get("mode") or "emote"))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if anim.name and 1 <= anim.number <= 255 and anim.seconds > 0 and anim.mode in MODES:
                amap.by_name[anim.name] = amap.by_number[anim.number] = anim
        if not amap.by_name:
            return None
        actions = sec.get("actions")
        for action, name in (actions.items() if isinstance(actions, dict) else ()):
            anim = amap.by_name.get(str(name).lower())
            if anim is not None and not str(action).startswith("_"):
                amap.actions[str(action)] = anim
        choices = sec.get("choices")
        for name, c in (choices.items() if isinstance(choices, dict) else ()):
            anim = amap.actions.get(name) or amap.by_name.get(name)
            if (anim is not None and not anim.loop and isinstance(c, dict) and isinstance(c.get("when"), str)
                    and isinstance(c.get("moments"), list)):
                amap.choices[name] = (c["when"], frozenset(map(str, c["moments"])))
        for key, into in (("talk", amap.talk), ("fidgets", amap.fidgets)):
            section = sec.get(key)
            for idle, names in (section.items() if isinstance(section, dict) else ()):
                found = [amap.by_name.get(str(n).lower()) for n in (names if isinstance(names, list) else ())]
                oneshots = [g for g in found if g is not None and not g.loop]
                if oneshots and not str(idle).startswith("_"):
                    into[str(idle).lower()] = oneshots
        moods = sec.get("talk_moods")
        for name, emotions in (moods.items() if isinstance(moods, dict) else ()):
            if isinstance(emotions, list) and not str(name).startswith("_"):
                amap.talk_moods[str(name).lower()] = {str(e).lower() for e in emotions}
        lingering = sec.get("moods")
        for mood, likes in (lingering.items() if isinstance(lingering, dict) else ()):
            for kind in ("idles", "fidgets"):
                names = likes.get(kind) if isinstance(likes, dict) and not str(mood).startswith("_") else None
                found = [amap.by_name.get(str(n).lower()) for n in (names if isinstance(names, list) else ())]
                if any(found):
                    amap.moods.setdefault(str(mood).lower(), {})[kind] = [f for f in found if f is not None]
        return amap

    def find(self, name_or_number) -> Anim | None:
        key = str(name_or_number).strip().lower()
        return self.by_number.get(int(key)) if key.isdigit() else self.by_name.get(key)


def for_avatar(data, avatar_id: str) -> AnimMap | None:
    return AnimMap.build(data, load_table(avatar_id)) if _notes(data) else None


def _idle_swap_s(between: tuple[float, float] = IDLE_SWAP_S) -> float:
    """Seconds this idle stays; 0 = it stays for good."""
    try:
        return max(0.0, float(os.environ["VRCHAT_AVATAR_IDLE_SWAP_S"]))
    except (KeyError, ValueError):
        return random.uniform(*between)


def _fidget_gap_s() -> float:
    """Seconds of quiet before her next fidget."""
    try:
        about = max(8.0, float(os.environ["VRCHAT_IDLE_FIDGET_S"]))
    except (KeyError, ValueError):
        return random.uniform(*FIDGET_GAP_S)
    return random.uniform(0.7 * about, 1.3 * about)


class AvatarAnims:
    """Which animation her avatar is playing. send(parameter, number) is her own OSC only.
    on_idle(anim, on), if given: on=True when an idle starts in a quiet moment and each time its look is
    due again while it stays on; on=False when it ends. The same for a fidget: on when it starts, off when it
    ends. Her body does the face (osc._idle_look)."""

    def __init__(self, send, clock=time.monotonic, on_idle=None):
        self._send = send
        self._clock = clock
        self.on_idle = on_idle
        self.map: AnimMap | None = None
        self.has_param = False
        self.playing: Anim | None = None
        self._by = ""                       # an action's name, _IDLE or _CONSOLE
        self._until: float | None = None    # None = until someone stops it
        self._calm_since: float | None = None
        self._idle_turn = 0                 # which of the named idles is next
        self._idle_until = 0.0
        self._idle_last: Anim | None = None  # the idle whose turn it is, also while it is interrupted
        self._look_at = 0.0                 # when the idle's look is due again
        self._talk_at: float | None = None  # when her next talking gesture is due (None: she is not talking)
        self._talk_last: Anim | None = None
        self._fidget_at: float | None = None  # when her next fidget is due (None: not waiting for one yet)
        self._fidget_last: Anim | None = None
        self._mood = ""                     # her sentence's emotion (feel)
        self.lingering = None               # asks for the mood that outlasts it (mood.Mood.now), if she has one
        self._sent: int | None = None

    @property
    def active(self) -> bool:
        return self.map is not None and self.has_param and enabled()

    def use(self, amap: AnimMap | None, has_param: bool):
        """She wears this avatar now. has_param: VRChat's list for it has the parameter."""
        self.map, self.has_param = amap, bool(has_param)
        self.playing, self._until, self._calm_since, self._sent = None, None, None, None
        self._fidget_at = None
        if self.active:
            self._set(0)        # a number left on by a brain that stopped mid-animation

    def _set(self, number: int):
        if number != self._sent:
            self._sent = number
            self._send(self.map.param, number)

    def _idle_over(self, then: Anim | None = None):
        """The idle (or fidget) that was on ends here (not when the same one simply goes on): its look ends with it."""
        if self.playing is not None and self._by in (_IDLE, _FIDGET) and self.playing != then and self.on_idle is not None:
            self.on_idle(self.playing, False)

    def _play(self, anim: Anim, by: str, until: float | None):
        self._idle_over(anim if by == _IDLE else None)
        self.playing, self._by, self._until = anim, by, until
        self._calm_since = None
        self._set(anim.number)

    def stop(self):
        if self.active:
            self._idle_over()
            self.playing, self._until, self._calm_since = None, None, None
            self._set(0)

    def start(self, action: str, moving: bool = False) -> float | None:
        """She does this action now. Returns how long its avatar animation plays (the caller waits
        that long, then finish(action)), or None: no animation for it, do it the streamed way."""
        if not self.active or self._by == _CONSOLE and self.playing is not None:
            return None
        anim = self.map.actions.get(action)
        if (anim is None and not moving and self._by in _OVER_IDLE and action in IDLE_KEEPS
                and env_flag("VRCHAT_AVATAR_IDLE_TALK", True)):
            return None                     # a stance of her head: streamed as always, her idle stays on
        if anim is None or moving:          # her own gesture or her legs: nothing of ours in the way
            if self.playing is not None:
                self.stop()
            self._calm_since = None
            return None
        self._play(anim, action, self._clock() + anim.seconds)
        return anim.seconds

    def finish(self, action: str):
        if self.playing is not None and self._by == action:
            self.stop()

    def play(self, name_or_number, by: str = _CONSOLE) -> Anim | None:
        """Play one by name or number. A loop stays until stop(); a one-shot ends by itself in tick()."""
        anim = self.map.find(name_or_number) if self.active else None
        if anim is not None:
            self._play(anim, by, None if anim.loop else self._clock() + anim.seconds)
        return anim

    def tick(self, calm: bool = True, moving: bool = False):
        """A few times a second: ends what is over, and keeps the idle to calm, standing moments."""
        if not self.active:
            return
        now = self._clock()
        names = (os.getenv("VRCHAT_AVATAR_IDLE") or "").split(",")
        idles = [i for i in (self.map.find(n.strip()) for n in names if n.strip()) if i is not None]
        if calm:
            self._talk_at = None            # her next sentence starts with its own short wait
        else:
            self._fidget_at = None          # and the wait for her next fidget starts when she is quiet again
        if self.playing is not None and self._by in (_TALK, _FIDGET) and not moving and now >= self._until and idles:
            self._talk_at = None if calm else now + random.uniform(*TALK_GAP_S)
            self._next_idle(idles, now, calm)       # the gesture is over: straight back to her idle, not through 0
            return
        if self.playing is not None and self._until is not None and now >= self._until:
            self.stop()
        if self.playing is not None and self._by not in _OVER_IDLE:
            return
        if moving or (not calm and not env_flag("VRCHAT_AVATAR_IDLE_TALK", True)):
            if self.playing is not None:
                self.stop()
            self._calm_since = None
            return
        if self.playing is not None and self._by in (_TALK, _FIDGET):
            return                          # a gesture that has started plays out, also when her sentence is over
        if not idles:
            return
        if self.playing is not None:        # an idle is on: with several named, the next one after its turn
            if len(idles) > 1 and now >= self._idle_until:
                self._next_idle(idles, now, calm)
            elif not calm:
                self._look_at = max(self._look_at, now + IDLE_FACE_REST_S)   # her sentence's face first
                self._talk(now)
            elif not self._fidget(now) and now >= self._look_at:
                self._look(now)
            return
        if self._calm_since is None:
            self._calm_since = now
        elif now - self._calm_since >= (IDLE_BACK_S if self._idle_last in idles and now < self._idle_until else IDLE_AFTER_S):
            self._next_idle(idles, now, calm)

    def _next_idle(self, idles: list, now: float, calm: bool = True):
        idle = self._idle_last
        if idle not in idles or now >= self._idle_until:    # else: interrupted inside its turn, the same one again
            turn, others = self._idle_turn, idles[1:]
            main = turn % 2 == 0 or not others          # main, a change, main, the next change, ...
            leaning = None if main else self._leaning("idles", others)
            idle = idles[0] if main else random.choice(leaning) if leaning else others[(turn // 2) % len(others)]
            self._idle_turn += 1
            self._idle_until = now + (_idle_swap_s(IDLE_SWAP_S if main else IDLE_VARY_S) or float("inf"))
            self._idle_last = idle
        self._play(idle, _IDLE, None)
        if calm:
            self._look(now)
        else:
            self._look_at = now + IDLE_FACE_REST_S

    def _leaning(self, kind: str, options: list) -> list | None:
        """The options with the ones that go with her lingering mood in it several times, to pick from.
        None: no mood, or it has no favourite among them."""
        mood = self.lingering() if self.lingering is not None else None
        likes = self.map.moods.get(mood, {}).get(kind, ())
        if not any(o in likes for o in options):
            return None
        return [o for o in options for _ in range(MOOD_WEIGHT if o in likes else 1)]

    def feel(self, emotion: str | None):
        """Her sentence's emotion: some talking gestures belong to a mood (our notes, "talk_moods")."""
        self._mood = (emotion or "").lower()

    def _talk(self, now: float):
        """She is talking in an idle: a gesture when one is due, if our notes give this idle any."""
        gestures = self.map.talk.get(self.playing.name) if env_flag("VRCHAT_TALK_GESTURES", True) else None
        if not gestures:
            return
        if self._talk_at is None:
            self._talk_at = now + random.uniform(*TALK_FIRST_S)
        if now < self._talk_at:
            return
        moods = self.map.talk_moods
        fits = [g for g in gestures if g.name not in moods or self._mood in moods[g.name]]
        fresh = [g for g in fits if g != self._talk_last] or fits
        if not fresh:
            return
        pick = random.choice(fresh + [g for g in fresh if g.name in moods])     # one made for this mood: twice as likely
        self._talk_last = pick
        self._play(pick, _TALK, now + pick.seconds)

    def _fidget(self, now: float) -> bool:
        """She is quiet in an idle: something small with her hands when it is due, if our notes give this
        idle any. True = one started."""
        fidgets = self.map.fidgets.get(self.playing.name) if env_flag("VRCHAT_IDLE_FIDGETS", True) else None
        if not fidgets:
            return False
        if self._fidget_at is None:
            self._fidget_at = now + _fidget_gap_s()
        if now < self._fidget_at:
            return False
        fresh = [f for f in fidgets if f != self._fidget_last] or fidgets
        pick = random.choice(self._leaning("fidgets", fresh) or fresh)
        self._fidget_last, self._fidget_at = pick, None
        self._play(pick, _FIDGET, now + pick.seconds)
        if self.on_idle is not None and env_flag("VRCHAT_IDLE_FACE", True):
            self.on_idle(pick, True)        # the face our notes name for it, if they name one
        return True

    def _look(self, now: float):
        self._look_at = now + IDLE_FACE_S + IDLE_FACE_REST_S
        if self.on_idle is not None and env_flag("VRCHAT_IDLE_FACE", True):
            self.on_idle(self.playing, True)

    def console(self, text: str) -> str | None:
        """`anim`, `anim <name or number>`, `anim off`. None = not ours, the line goes to her as chat."""
        words = (text or "").strip().split()
        if not words or words[0].lower() != "anim" or len(words) > 2:
            return None
        if not enabled():
            return "[anim] switched off: put VRCHAT_AVATAR_ANIMS=true in .env and restart her"
        if self.map is None:
            return "[anim] no animation table for this avatar (data/avatar_anims/<avatar id>.json, written by Unity's LunaAnimSetup)"
        if not self.has_param:
            return (f"[anim] the avatar she wears does not report {self.map.param}: publish it with the animation layer, "
                    f"then in HER VRChat: Action Menu > Options > OSC > Reset Config")
        arg = words[1].lower() if len(words) > 1 else "list"
        if arg == "list":
            rows = sorted(self.map.by_number.values(), key=lambda a: a.number)
            return "[anim] " + ", ".join(f"{a.number} {a.name}" for a in rows) + "  (anim <name or number>, anim off)"
        if arg in ("off", "0", "stop", "none"):
            self.stop()
            return "[anim] off: she is tracked as usual"
        anim = self.play(arg)
        if anim is None:
            return f"[anim] no animation '{arg}' in her avatar (type anim for the list)"
        ends = "loops until you type anim off" if anim.loop else f"{anim.seconds:.1f} s"
        return f"[anim] {anim.number} {anim.name} ({anim.mode}, {ends})"
