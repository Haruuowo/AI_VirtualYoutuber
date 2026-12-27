"""
Luna feels touch: friends pat her head or a cheek, boop, slap or hug her avatar and she reacts.

An avatar can have contact receivers that mean "someone touched her here". Which avatar parameter
is which kind of touch (headpat / cheek / boop / slap / hug) comes from her avatar file,
platforms/vrchat/avatars/<avatar id>.json, section "touch": {"sensors": {"<parameter>": "headpat"}}.
AvatarSense reports their changes; on each new touch she instantly blushes / looks surprised / goes
sassy (no LLM), then says one short line through the normal speech queue (short TTL, so a late line
is dropped, never barged in). An avatar with no sensors listed never reacts. Hers has six, built by
Assets/Editor/LunaSensorSetup.cs in the Unity project (other people's hands, fingers and torso only).

A sensor that sits on one side of her is listed with the side, "cheek_l" / "cheek_r": the reaction is the
same, the face may differ (the eye on that side squeezes shut). The face for a touch is the one her avatar
file names under face > actions as "touch_<kind>", "touch_<kind>_l" / "_r" or "touch_<kind>_both"; where it
names none she shows the touch's emotion. A hand that slaps her or a finger that boops her nose passes her
cheek sensors too, so a cheek touch only counts once it has rested there for a moment and no slap or boop
came with it. To take the cheek touch away again, remove its two lines from "sensors" in her avatar file.

VRCHAT_TOUCH=false  turns all of this off.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from platforms.vrchat.avatar_sense import contact_active
from platforms.vrchat.crowd import sole
from platforms.vrchat.flags import env_flag


@dataclass(frozen=True)
class TouchKind:
    name: str
    emotion: str  # the face she makes at once (one of her emotions; face.py picks the look)
    pose: str
    line: str     # first touch
    again: str    # long pat / repeated touches
    note: str     # friend memory


# kind of touch -> how she reacts. Which avatar parameter is which kind: her avatar file.
TOUCHES = {
    "headpat": TouchKind(
        "headpat", "soft", "blush",
        "{who} is patting your head right now. React in one short line (flustered, smug or secretly pleased).",
        "{who} has been patting your head for a while and hasn't stopped. React in one short line.",
        "gave Luna headpats"),
    "cheek": TouchKind(
        "cheek", "soft", "",
        "{who} is gently patting your cheek right now. React in one short line (giggly, ticklish or playfully grumpy).",
        "{who} keeps squishing your cheeks and won't stop. React in one short line.",
        "patted Luna's cheek"),
    "boop": TouchKind(
        "boop", "surprised", "sassy_react",
        "{who} just booped your nose. React in one short line.",
        "{who} keeps booping your nose over and over. React in one short line.",
        "booped Luna"),
    "slap": TouchKind(
        "slap", "annoyed", "sassy_react",
        "{who} just playfully slapped you. React in one short goofy, mock-offended line (you're not actually hurt, and you stay friendly).",
        "{who} keeps slapping you. React in one short goofy, mock-offended line, still friendly.",
        "playfully slapped Luna"),
    "hug": TouchKind(
        "hug", "soft", "hug",
        "{who} is hugging you right now. React in one short line.",
        "{who} is still hugging you and won't let go. React in one short line.",
        "hugged Luna"),
}
UNKNOWN = "Someone (you can't tell who)"
SETTLING = ("cheek",)             # touches that must rest before they count ...
SETTLE_S = 0.35
YIELDS_TO = ("slap", "boop")      # ... and that step back when one of these came with them
YIELD_S = 1.0


def split_kind(value: str) -> tuple[str, str]:
    """A sensor's entry in the avatar file -> (kind of touch, side): "cheek_l" -> ("cheek", "l"), "headpat" -> ("headpat", "")."""
    v = str(value or "").lower()
    if v.endswith(("_l", "_r")) and v[:-2] in TOUCHES:
        return v[:-2], v[-1]
    return v, ""


def touch_enabled() -> bool:
    return env_flag("VRCHAT_TOUCH")


class TouchReactor:
    def __init__(self, luna, cooldown_s: float = 20.0, hold_escalate_s: float = 2.0,
                 repeat_window_s: float = 5.0, repeat_count: int = 3, face_hold_s: float = 3.0,
                 min_gap_s: float = 2.5):
        self.luna = luna
        self.cooldown_s = cooldown_s
        self.hold_escalate_s = hold_escalate_s
        self.repeat_window_s = repeat_window_s
        self.repeat_count = repeat_count
        self.face_hold_s = face_hold_s
        self.min_gap_s = min_gap_s
        self.last_touch_ts = 0.0
        self._active: dict[str, bool] = {}
        self._active_since: dict[str, float] = {}
        self._starts: dict[str, list[float]] = {}
        self._last_line: dict[str, float] = {}
        self._last_again: dict[str, float] = {}
        self._last_any = 0.0
        self._last_start: dict[str, float] = {}   # kind of touch -> when she last reacted to one
        self._noted: dict[tuple[str, str], str] = {}
        self.sensors: dict[str, str] = {}     # avatar parameter -> kind of touch, for the avatar she wears
        self._sense = None
        self._hooked: set[str] = set()

    def attach(self, sense):
        """Listen to her avatar's parameters (AvatarSense) for the touch sensors it has."""
        self._sense = sense
        self._hook()

    def set_sensors(self, sensors: dict[str, str] | None):
        """Her avatar changed: which of its parameters mean a touch (avatar_profile.touch_sensors)."""
        self.sensors = {p: k for p, k in (sensors or {}).items() if split_kind(k)[0] in TOUCHES}
        self._active.clear()
        self._active_since.clear()
        self._hook()

    def _hook(self):
        if self._sense is None:
            return
        for param in self.sensors:
            if param not in self._hooked:     # AvatarSense keeps hooks for good: one per name is enough
                self._hooked.add(param)
                self._sense.on_change(param, self._on_param)

    def _on_param(self, name: str, value, _old):
        if name not in self.sensors:
            return  # a sensor of an avatar she no longer wears
        was = self._active.get(name, False)
        now_active = contact_active(value, was)
        if now_active == was:
            return
        self._active[name] = now_active
        if now_active:
            self.on_start(name)
        else:
            self._active_since.pop(name, None)
        if getattr(self.luna, "use_vr", False) and not self.luna.world.wrong_account():
            # Her pose code holds back idle glances and fidgets for as long as any contact lasts
            self.luna.osc.vr_tracker.set_touched(any(self._active.values()))

    # ── reactions ──────────────────────────────────────────────────────────

    def who(self) -> tuple[str | None, str | None]:
        """(spoken name, account name), only when it can only be one person: exactly one other player here."""
        w = self.luna.world
        only = sole(p for p in w.snapshot().get("players", []) if not w.is_self(p))   # Kai counts here
        if only is None:
            return None, None
        return w.display_name(only), only

    def on_start(self, param: str, now: float | None = None, settled: bool = False):
        now = time.time() if now is None else now
        luna = self.luna
        if param not in self.sensors or luna.world.wrong_account():
            return
        name, side = split_kind(self.sensors[param])
        kind = TOUCHES[name]
        if name in SETTLING and not settled:
            self._active_since[param] = now       # the hand has to stay: see settle()
            self._later(SETTLE_S, self.settle, param, now)
            return
        self.last_touch_ts = now
        self._last_start[name] = now
        self._active_since[param] = now
        starts = [t for t in self._starts.get(param, []) if now - t < self.repeat_window_s] + [now]
        self._starts[param] = starts
        spoken, account = self.who()
        both = bool(side) and any(on and p != param and split_kind(self.sensors.get(p, ""))[0] == name
                                  for p, on in self._active.items())
        where = " (both sides)" if both else {"l": " (her left)", "r": " (her right)"}.get(side, "")
        print(f"[touch] {kind.name}{where} from {spoken or 'someone'}")
        self._react_body(kind, side, both)
        if len(starts) >= self.repeat_count:
            if self._say(kind, kind.again, spoken, again=True, now=now):
                self._starts[param] = []
        else:
            self._say(kind, kind.line, spoken, again=False, now=now)
        if kind.name == "headpat":
            self._later(self.hold_escalate_s, self._check_hold, param, now)
            mood = getattr(luna, "mood", None)
            if mood is not None:            # it lingers a little (mood.py)
                mood.nudge("shy", 0.6)
                mood.nudge("happy", 0.4)
        elif kind.name == "cheek":
            mood = getattr(luna, "mood", None)
            if mood is not None:
                mood.nudge("shy", 0.4)
                mood.nudge("happy", 0.3)
        self._remember(account, kind)

    def settle(self, param: str, started: float, now: float | None = None):
        """A touch that has to rest first (a cheek): it counts if the hand is still there and it was not the
        tail of a slap or a boop."""
        now = time.time() if now is None else now
        if self._active_since.get(param) != started or param not in self.sensors:
            return
        if any(now - self._last_start.get(k, -1e9) < YIELD_S for k in YIELDS_TO):
            return
        self.on_start(param, now, settled=True)

    def _check_hold(self, param: str, started: float):
        if (self._active_since.get(param) == started and param in self.sensors
                and not self.luna.world.wrong_account()):
            kind = TOUCHES[split_kind(self.sensors[param])[0]]
            self._say(kind, kind.again, self.who()[0], again=True, now=time.time())

    def _react_body(self, kind: TouchKind, side: str = "", both: bool = False):
        osc = self.luna.osc
        # A moment: face.py takes the face off again by itself after face_hold_s. Her avatar file may name a
        # face of its own for this touch; where it names none, the face of the touch's emotion.
        names = ([f"touch_{kind.name}_both"] if both else []) + ([f"touch_{kind.name}_{side}"] if side else []) \
            + [f"touch_{kind.name}"]
        own = getattr(osc, "apply_touch_face", None)
        if not (own is not None and own(names, hold_s=self.face_hold_s)):
            osc.apply_emotion_face(kind.emotion, hold_s=self.face_hold_s, force=True)
        if kind.pose and getattr(self.luna, "use_vr", False) and not osc._move_lock.locked():
            osc.vr_tracker.trigger_pose(kind.pose, 2.5)

    def _say(self, kind: TouchKind, template: str, who: str | None, again: bool, now: float) -> bool:
        book = self._last_again if again else self._last_line
        if now - book.get(kind.name, -1e9) < self.cooldown_s or now - self._last_any < self.min_gap_s:
            return False
        book[kind.name] = now
        self._last_any = now
        self.luna.enqueue_prompt(
            f"[System: {template.format(who=who or UNKNOWN)} Don't describe anything else.]",
            ttl=6.0, tag=f"luna (touch:{kind.name})")
        return True

    def _remember(self, account: str | None, kind: TouchKind):
        """One short friend note per friend, touch type and day."""
        w = self.luna.world
        if not account or w.is_host_account(account):
            return
        key, day = (account.lower(), kind.name), time.strftime("%Y-%m-%d")
        if self._noted.get(key) == day:
            return
        self._noted[key] = day
        try:
            self.luna.ai.long_term_memory.remember_friend(
                account, world=w.snapshot().get("world", ""), note=kind.note)
        except Exception:
            pass

    @staticmethod
    def _later(delay: float, cb, *args):
        try:
            return asyncio.get_running_loop().call_later(delay, cb, *args)
        except RuntimeError:
            return None
