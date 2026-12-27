"""
Her initiative on scraps: what she does and says on her own, for next to no LLM requests.

Groq's free tier is about 100 requests a day per model, and people talking to her should get
nearly all of them. Before this module her will asked the LLM for a goal every ~30 s and her mind
loop asked for an idle thought every ~40 s of quiet (--think-every). Now:

GOALS cost nothing. `pick_goal` chooses her next body goal (skills.py) from the allowed ones with
weighted dice: who is around (in view, near her head sensors, just gone), her session mood, how
long it has been quiet, and her last few goals so she does not repeat herself.
  VRCHAT_WILL_LLM=true     an LLM picks each goal again (one request per goal, as before)
  VRCHAT_WILL=false        no will at all: she stays where she is when alone (unchanged)

LINES OF HER OWN share one `Budget`: a word about her goal, a game offer, and what she says in a
silence (solo_talk.py; her old idle thought, mind_loop, with VRCHAT_SOLO_TALK=false). Each is one
LLM request, counted at the moment the request is made, not when it is queued (a queued line that
goes stale costs nothing; only the game offer is counted when queued). Solo talk counts its
cloud-paid lines here too but stops at its own number (VRCHAT_SOLO_CLOUD_PER_HOUR, 12) and keeps
its own spacing; a line its local model wrote is no request and is not counted.
  VRCHAT_INITIATIVE_PER_HOUR=6          at most this many in any hour; 0 = no comment or offer of
                                        her own (solo talk has its own cap)
  VRCHAT_INITIATIVE_GAP_S=240           at least this long between two of them. After each one she
                                        waits a random while (this gap up to about twice the even
                                        spacing), so they are spread over the hour, not six in a row
  VRCHAT_INITIATIVE_BACKUP_REST_S=3600  see below; 0 = until Groq has answered somebody again
  VRCHAT_INITIATIVE_BUDGET=false        no budget: every wish to speak is a request (as before)
None at all while her brain has nothing to spare (`brain_low`), so her last requests go to
answering people:
  - every Groq pool refused and a backup answered (Gemini or the local model; brain.py notes the
    time in `groq_out_at` and clears it when Groq answers again). If nobody talks to her for
    VRCHAT_INITIATIVE_BACKUP_REST_S she may try once more, which finds out whether Groq is back;
  - her configured Groq model is used up and a spare one is answering, until brain.py's own retry
    time for the main model has passed.
When the budget says no she still does the body goal, silently.

Console: `[initiative] ... N of 6 lines of her own used this hour` each time one is spent, and
why one was kept back when the reason is rare (hour full, brain on a backup), at most every 30
minutes per reason. The everyday reason (too soon) and the `[will] goal=...` lines are detail:
in the log file and Luna_Details.bat, not in her window (luna/console_view.py).

Pure logic up to `budget_of`; the helpers below it read a few attributes off the body
(vrchat_luna.py) and print. No OSC, no network.
"""
from __future__ import annotations

import os
import random
import time
from dataclasses import dataclass

from platforms.vrchat.flags import env_flag

HOUR_S = 3600.0
IN_VIEW_S = 3.0          # her eyes saw a person this recently: she has company
JUST_GONE_S = 45.0       # ... this recently: they can't be far, she looks for them
TALKING_S = 120.0        # someone talked to her this recently
WITH_SOMEONE_M = 2.5     # a head this close by her head sensors: she has company
RESTLESS_S = 180.0       # quiet this long: she would rather move than stand

# Why a line of her own is kept back
TOO_SOON, HOUR_FULL, OFF, BACKUP, SPARE = "soon", "hour", "off", "backup", "spare"


def llm_pick_enabled() -> bool:
    """VRCHAT_WILL_LLM=true: an LLM request picks each goal (the behaviour before this module)."""
    return env_flag("VRCHAT_WILL_LLM", False)


def budget_enabled() -> bool:
    """VRCHAT_INITIATIVE_BUDGET=false: her own lines are not counted or held back (as before)."""
    return env_flag("VRCHAT_INITIATIVE_BUDGET")


def _num(name: str, default: float) -> float:
    try:
        value = float((os.getenv(name) or "").strip() or default)
    except ValueError:
        return default
    return value if value >= 0 else default


# ── Goals ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Situation:
    mode: str = "roam"                 # world snapshot mode: roam / chill / follow
    near: bool = False                 # a head within reach of her head sensors
    seen_ago_s: float = 1e9            # since her eyes last saw a person
    talked_ago_s: float = 1e9          # since someone last talked to her
    mood: str = ""                     # brain.AIHandler.session_mood
    recent: tuple[str, ...] = ()       # her last few goals, oldest first
    quiet_s: float = 0.0               # since anything was said, by her or to her

    @property
    def company(self) -> bool:
        return self.near or self.seen_ago_s < IN_VIEW_S


_BASE = {"chill": 3.0, "explore": 3.0, "look_for_people": 2.0, "approach_person": 2.0,
         "show_off": 1.0, "follow_for_a_while": 1.0, "offer_game": 1.5, "greet_newcomer": 4.0,
         "stare_prank": 1.0}      # only offered every few minutes with someone in view (stare_prank.py): a surprise
_ROAMING = ("explore", "look_for_people", "approach_person", "follow_for_a_while")
_WITH_COMPANY = {"show_off": 3.0, "offer_game": 2.0, "chill": 1.5, "explore": 0.5, "look_for_people": 0.3}
_JUST_GONE = {"look_for_people": 4.0, "approach_person": 2.0, "show_off": 0.5, "follow_for_a_while": 0.05}
_ALONE = {"explore": 1.2, "show_off": 0.5, "approach_person": 0.6, "follow_for_a_while": 0.05}
_MOOD = {   # keyed on words in brain.AIHandler.moods
    "bouncy": {"show_off": 2.0, "explore": 1.4, "chill": 0.6, "stare_prank": 1.3},
    "chill": {"chill": 1.6, "show_off": 0.7},
    "smug": {"show_off": 1.5, "chill": 1.2},
    "teasing": {"approach_person": 1.5, "offer_game": 1.5, "follow_for_a_while": 1.3, "stare_prank": 1.8},
}
_REPEAT = (0.12, 0.5, 0.75)   # her last goal, the one before, the one before that


def weights(allowed, sit: Situation) -> dict[str, float]:
    """How much she feels like each allowed goal right now (all above zero; unknown names count 1)."""
    place = _WITH_COMPANY if sit.company else _JUST_GONE if sit.seen_ago_s < JUST_GONE_S else _ALONE
    mood = (sit.mood or "").lower()
    restless = min(1.0, max(0.0, sit.quiet_s) / RESTLESS_S)
    out: dict[str, float] = {}
    for name in allowed:
        w = _BASE.get(name, 1.0) * place.get(name, 1.0)
        for word, likes in _MOOD.items():
            if word in mood:
                w *= likes.get(name, 1.0)
        if name in _ROAMING:
            w *= 0.7 + 0.8 * restless
        elif name == "chill":
            w *= 1.5 - 0.9 * restless
            if sit.mode == "chill":
                w *= 2.0
        if sit.talked_ago_s < TALKING_S:       # mid-conversation: stay with them, no dancing over it
            w *= {"chill": 1.6, "show_off": 0.6}.get(name, 1.0)
        for i, done in enumerate(reversed(sit.recent[-len(_REPEAT):])):
            if done == name:
                w *= _REPEAT[i]
        out[name] = w
    return out


def pick_goal(allowed, sit: Situation, rng=random) -> str | None:
    """Her next goal from `allowed`, by weighted dice. None only when nothing is allowed."""
    w = weights(allowed, sit)
    if not w:
        return None
    names = list(w)
    return rng.choices(names, weights=[w[n] for n in names], k=1)[0]


_COMMENT = {"chill": 0.06, "explore": 0.22, "look_for_people": 0.18, "approach_person": 0.25,
            "show_off": 0.25, "follow_for_a_while": 0.2, "offer_game": 0.0, "greet_newcomer": 0.0,
            "stare_prank": 0.0}


def wants_to_comment(goal: str, sit: Situation, rng=random) -> bool:
    """Whether she would like to say a line about this goal. The Budget decides whether she may."""
    p = _COMMENT.get(goal, 0.15)
    if sit.company:
        p *= 1.3
    if sit.recent and sit.recent[-1] == goal:
        p *= 0.4
    return rng.random() < p


# ── The budget for lines of her own ──────────────────────────────────────

_WHY = {
    TOO_SOON: "too soon after her last one",
    HOUR_FULL: "that is all for this hour",
    BACKUP: "her brain is on a backup (Groq is used up) and what is left is for answering people",
    SPARE: "her main Groq model is used up and the spare ones are for answering people",
    OFF: "VRCHAT_INITIATIVE_PER_HOUR=0",
}
_TOLD_EVERY_S = {TOO_SOON: 600.0, OFF: float("inf")}    # every other reason: RARE_EVERY_S
RARE_EVERY_S = 1800.0


class Budget:
    """At most `per_hour` unprompted lines in any hour, at least `min_gap_s` apart, spread out."""

    def __init__(self):
        self.enabled = budget_enabled()
        self.per_hour = int(_num("VRCHAT_INITIATIVE_PER_HOUR", 6))
        self.min_gap_s = _num("VRCHAT_INITIATIVE_GAP_S", 240.0)
        self._spent: list[float] = []
        self._next_ok = 0.0
        self._told: dict[str, float] = {}

    def used(self, now: float) -> int:
        return sum(1 for t in self._spent if 0.0 <= now - t < HOUR_S)

    def refusal(self, now: float, low: str | None = None) -> str | None:
        """None: she may say a line of her own now. Otherwise why not (`low`: see brain_low)."""
        if not self.enabled:
            return None
        if self.per_hour <= 0:
            return OFF
        if low:
            return low
        if self.used(now) >= self.per_hour:
            return HOUR_FULL
        if now < self._next_ok:
            return TOO_SOON
        return None

    def spend(self, now: float, rng=random):
        """One LLM request for a line of her own is being made now."""
        self._spent = [t for t in self._spent if now - t < HOUR_S] + [now]
        even = HOUR_S / max(1, self.per_hour)
        self._next_ok = now + rng.uniform(self.min_gap_s, max(self.min_gap_s, 2.0 * even - self.min_gap_s))

    def _count(self, now: float) -> str:
        return f"{self.used(now)} of {self.per_hour} lines of her own used this hour"

    def spent_line(self, now: float, what: str) -> str | None:
        """The console line after a spend (shown: there are at most `per_hour` of them an hour)."""
        if not self.enabled:
            return None
        return f"[initiative] {what}, unprompted: {self._count(now)}"

    def skip_line(self, now: float, what: str, why: str) -> str | None:
        """The console line for a line kept back, or None (this reason was given a short while ago).
        Too soon is everyday and filed as detail ([will]); the rare reasons are shown."""
        last = self._told.get(why)
        if last is not None and now - last < _TOLD_EVERY_S.get(why, RARE_EVERY_S):
            return None
        self._told[why] = now
        tag = "will" if why == TOO_SOON else "initiative"
        return f"[{tag}] kept {what} to herself: {_WHY.get(why, why)} ({self._count(now)})"


def brain_low(ai, now: float) -> str | None:
    """BACKUP / SPARE when her brain (luna/brain.py AIHandler) has no request to spare for a line
    of her own, else None. Both run out by themselves, so she is never silenced for good."""
    if ai is None or getattr(ai, "provider", "") == "ollama":
        return None
    out_at = float(getattr(ai, "groq_out_at", 0.0) or 0.0)
    if out_at > 0.0:
        rest = _num("VRCHAT_INITIATIVE_BACKUP_REST_S", 3600.0)
        if rest <= 0.0 or now - out_at < rest:
            return BACKUP
    primary = getattr(ai, "primary_model", None)
    if (primary and getattr(ai, "model", primary) != primary
            and now < float(getattr(ai, "_primary_retry_at", 0.0) or 0.0)):
        return SPARE
    return None


# ── Wiring for the body (vrchat_luna.py, skills.py) ──────────────────────

def budget_of(luna) -> Budget:
    budget = getattr(luna, "unprompted", None)
    if budget is None:
        budget = luna.unprompted = Budget()
    return budget


def situation(luna, mode: str, now: float) -> Situation:
    from platforms.vrchat import radar_face     # here, not at the top: this module stays light to import
    near_m = radar_face.nearest_m(luna)
    talked = getattr(luna, "last_user_activity", 0.0)
    return Situation(
        mode=mode,
        near=near_m is not None and near_m <= WITH_SOMEONE_M,
        seen_ago_s=now - getattr(luna, "_last_person_seen_ts", 0.0),
        talked_ago_s=now - talked,
        mood=getattr(getattr(luna, "ai", None), "session_mood", "") or "",
        recent=tuple(getattr(luna, "_recent_goals", ())),
        quiet_s=now - max(talked, getattr(luna, "last_activity", 0.0)),
    )


def decide(luna, allowed, mode: str, now: float | None = None, rng=random) -> tuple[str | None, bool]:
    """(her next goal, whether she would like to say a line about it), with no LLM request."""
    sit = situation(luna, mode, time.time() if now is None else now)
    goal = pick_goal(allowed, sit, rng)
    return goal, goal is not None and wants_to_comment(goal, sit, rng)


def can_afford(luna, now: float | None = None) -> bool:
    """May she say a line of her own right now? Asks only: nothing is spent or printed."""
    now = time.time() if now is None else now
    return budget_of(luna).refusal(now, brain_low(getattr(luna, "ai", None), now)) is None


def may_speak(luna, what: str, now: float | None = None) -> bool:
    """Like can_afford, and says in the console why not (not on every try, see Budget.skip_line)."""
    now = time.time() if now is None else now
    budget = budget_of(luna)
    why = budget.refusal(now, brain_low(getattr(luna, "ai", None), now))
    if why is None:
        return True
    line = budget.skip_line(now, what, why)
    if line:
        print(line)
    return False


def spent(luna, what: str, now: float | None = None):
    """A line of her own is being asked of the LLM now: count it and show the count."""
    now = time.time() if now is None else now
    budget = budget_of(luna)
    budget.spend(now)
    line = budget.spent_line(now, what)
    if line:
        print(line)


def charged(luna, what: str, text: str | None = None, make=None):
    """A LunaEvent `make` for a line of her own. The conductor calls it right before the LLM is
    asked, so the budget is checked again and spent then, and never for a line that went stale in
    the queue. Gives `text`, or what `make()` builds; (None, None) when she may not speak."""
    async def build():
        if not may_speak(luna, what):
            return None, None
        prompt, action = (text, None) if make is None else await make()
        if not prompt:
            return None, None
        spent(luna, what)
        return prompt, action
    return build
