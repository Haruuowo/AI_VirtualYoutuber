"""
Luna feels touch: friends pat, boop or slap her avatar and she reacts.

Her avatar (Colibri Blind) has contact parameters Headpat / Boop / Slap. AvatarSense reports their
changes; on each new touch she instantly blushes / looks surprised / goes sassy (no LLM), then says
one short line through the normal speech queue (short TTL, so a late line is dropped, never barged in).

VRCHAT_TOUCH=false  turns all of this off.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from platforms.vrchat.avatar_sense import contact_active
from platforms.vrchat.crowd import sole
from platforms.vrchat.osc import EMOTION_FACE
from platforms.vrchat.flags import env_flag


@dataclass(frozen=True)
class TouchKind:
    name: str
    face: dict
    pose: str
    line: str     # first touch
    again: str    # long pat / repeated touches
    note: str     # friend memory


TOUCHES = {
    "Headpat": TouchKind(
        "headpat", dict(EMOTION_FACE["soft"], blush=1.0), "blush",
        "{who} is patting your head right now. React in one short line (flustered, smug or secretly pleased).",
        "{who} has been patting your head for a while and hasn't stopped. React in one short line.",
        "gave Luna headpats"),
    "Boop": TouchKind(
        "boop", dict(EMOTION_FACE["surprised"], blush=0.55), "sassy_react",
        "{who} just booped your nose. React in one short line.",
        "{who} keeps booping your nose over and over. React in one short line.",
        "booped Luna"),
    "Slap": TouchKind(
        "slap", EMOTION_FACE["annoyed"], "sassy_react",
        "{who} just playfully slapped you. React in one short sassy line (you're not actually hurt).",
        "{who} keeps slapping you. React in one short sassy line.",
        "playfully slapped Luna"),
}
UNKNOWN = "Someone (you can't tell who)"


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
        self._noted: dict[tuple[str, str], str] = {}
        self._face_timer = None

    def attach(self, sense):
        for param in TOUCHES:
            sense.on_change(param, self._on_param)

    def _on_param(self, name: str, value, _old):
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

    def on_start(self, param: str, now: float | None = None):
        now = time.time() if now is None else now
        luna = self.luna
        if param not in TOUCHES or luna.world.wrong_account():
            return
        kind = TOUCHES[param]
        self.last_touch_ts = now
        self._active_since[param] = now
        starts = [t for t in self._starts.get(param, []) if now - t < self.repeat_window_s] + [now]
        self._starts[param] = starts
        spoken, account = self.who()
        print(f"[touch] {kind.name} from {spoken or 'someone'}")
        self._react_body(kind)
        if len(starts) >= self.repeat_count:
            if self._say(kind, kind.again, spoken, again=True, now=now):
                self._starts[param] = []
        else:
            self._say(kind, kind.line, spoken, again=False, now=now)
        if param == "Headpat":
            self._later(self.hold_escalate_s, self._check_hold, param, now)
        self._remember(account, kind)

    def _check_hold(self, param: str, started: float):
        if self._active_since.get(param) == started and not self.luna.world.wrong_account():
            kind = TOUCHES[param]
            self._say(kind, kind.again, self.who()[0], again=True, now=time.time())

    def _react_body(self, kind: TouchKind):
        osc = self.luna.osc
        osc.apply_cutesy_smug_face(**kind.face)
        if self._face_timer is not None:
            self._face_timer.cancel()
        self._face_timer = self._later(self.face_hold_s, osc.restore_face)
        if getattr(self.luna, "use_vr", False) and not osc._move_lock.locked():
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
