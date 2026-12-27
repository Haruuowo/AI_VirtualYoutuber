"""
Silent reactions while she listens: someone laughs and she giggles along, someone leaves and she waves.
One short animation, no words. (What she does with her own lines: emotes.py, body_pick.py.)

heard() gets every line that passed the hearing filters (phantom speech, echo, ear gate, talk gate),
whether or not she is going to answer it. Two sources:
  RULES        the small table below, no model. Rows marked TO_HER (praise, a compliment, teasing) only
               count when the line is for her: she answers it, it has her name, or nobody else is there.
  the picker   body_pick.py (moment "listen"), only for a line she is NOT going to answer; the reply to
               the others has its own pick. Needs VRCHAT_BODY_PICK=true as well.

Never: her own account or her own words coming back, while she speaks, walks, plays a game or makes
another gesture, for a line under two words, or when the line is over MOMENT_S old. A reaction counts
toward body_pick's gap, so her reply does not stack a second picked gesture on top.
Nothing that was heard is stored or printed here, and it only ever goes to the model on this PC.

VRCHAT_LISTEN_REACT=true       turn it on (default OFF). Off = she only gestures with her own lines.
                               Also needs VRCHAT_AVATAR_ANIMS=true. With VRCHAT_BODY_PICK off: the rules alone.
VRCHAT_LISTEN_REACT_GAP_S=25   at least this long between two reactions

The clock is passed in (tests/test_vrchat_listen_react.py).
"""
from __future__ import annotations

import logging
import os
import re
import time

from luna.core.intent import is_luna_mentioned
from platforms.vrchat import body_pick
from platforms.vrchat.flags import env_flag

log = logging.getLogger("luna.vrchat")

ANYONE, TO_HER = False, True
_NOT = r"(?<!\bnot )(?<!n't )"
# gesture, who the line must be for, what is heard. The first row that matches decides.
RULES = tuple((name, to_her, re.compile(pattern, re.I)) for name, to_her, pattern in (
    ("clap", ANYONE, r"\b(?:congrats|congratulations|happy birthday)\b"),
    ("wave", ANYONE, r"\b(?:good ?)?bye\b|\bgood ?night\b|^see (?:you|ya)\b|\bsee (?:you|ya) (?:later|soon|around|tomorrow|next)\b"),
    ("giggle", ANYONE, r"\b(?:a?(?:ha){2,}h?|(?:he){2,}h?|lol|lmao+|rofl)\b"),
    ("idle_yes", TO_HER, r"\b(?:good job|well done|nice one|proud of you|gg)\b"),
    ("idle_tap", TO_HER, _NOT + r"\b(?:cute|adorable)\b|\b(?:you look|you're|you are|so|very) pretty\b(?! \w)"),
    ("pout", TO_HER, _NOT + r"\b(?:dumb|stupid|bad bot|shorty)\b"),
))
MIN_WORDS = 2
MOMENT_S = 2.0              # a line older than this: the moment is gone


def enabled() -> bool:
    return env_flag("VRCHAT_LISTEN_REACT", False)


def gap_s() -> float:
    try:
        return max(0.0, float(os.getenv("VRCHAT_LISTEN_REACT_GAP_S") or 25.0))
    except ValueError:
        return 25.0


def rule(text: str, to_her: bool) -> str | None:
    """The gesture the table has for this line, if any."""
    for name, only_hers, words in RULES:
        if (to_her or not only_hers) and words.search(text):
            return name
    return None


class ListenReact:
    def __init__(self, clock=time.time):
        self._clock = clock
        self._last = float("-inf")

    def _may(self, luna, at: float) -> bool:
        return (not luna.speaking and time.time() - at <= MOMENT_S and self._clock() - self._last >= gap_s()
                and body_pick.of(luna).gap_ok() and body_pick.free(luna))

    async def react(self, luna, who: str, text: str, answered: bool, at: float):
        if (len(text.split()) < MIN_WORDS or luna.world.is_self(who) or luna._is_own_echo(text)
                or not self._may(luna, at)):
            return
        to_her = answered or is_luna_mentioned(text) or len(luna.world.other_players()) <= 1
        name = rule(text, to_her)
        if name is None and not answered and not luna.busy and body_pick.enabled():
            answer = body_pick.ask_for(luna, "listen", who, text)
            name = await answer if answer is not None else None
            if luna.busy or not self._may(luna, at):
                return                          # she is on to something else, or the moment is gone
        if body_pick.take(luna, name):
            self._last = self._clock()
            print(f"[body] a silent reaction to what she heard: {name}")
            await body_pick.play(luna, name)


def of(luna) -> ListenReact:
    reactor = getattr(luna, "listen_react", None)
    if reactor is None:
        reactor = luna.listen_react = ListenReact()
    return reactor


def heard(luna, who: str, text: str, answered: bool, at: float | None = None):
    """Someone said this (any thread). answered: it is on its way to a reply. at: when it was heard."""
    loop = getattr(luna, "loop", None)
    if not enabled() or loop is None:
        return

    async def safely():
        try:
            await of(luna).react(luna, who, text or "", answered, time.time() if at is None else at)
        except Exception:
            log.exception("listen react failed")
    loop.call_soon_threadsafe(lambda: luna._bg(safely()))
