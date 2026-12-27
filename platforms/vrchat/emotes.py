"""
Emotes her body adds to a reply by itself: a giggle, a pout, and the "absolute cinema" pose (both
hands up, with the words on a sign in front of her).

They are animations INSIDE her avatar (authored in Blender for her own body: scripts/blender), so each
only ever happens when the avatar she wears holds it, avatar animations are on (VRCHAT_AVATAR_ANIMS)
and VRChat reports the parameter. They are not tags the brain can write: her prompt has no room for
more, so her body decides from what she is about to say. swap() is asked once per reply with the
gesture already chosen for it, and answers with that gesture or an emote in its place:

  her words     "haha", "hehe", "lol", "pfft"           -> giggle
                "hmph", "no fair", "meanie", "pouting"   -> pout
                "absolute cinema"                         -> absolute_cinema (wins over any gesture)
  her mood      now and then, with no cue at all: a happy or teasing line a giggle, an annoyed line a pout.
                A neutral line goes by the mood that lingers from the last minute or two (mood.py): happy
                or smug a giggle, grumpy a pout, with the same dice and gap (VRCHAT_MOOD=false: it does not)

A gesture that was asked for (the brain's own [action:x], a player's request) is kept; only the meme
pose replaces it. Which animation and which face an emote is: our notes on the avatar
(platforms/vrchat/avatars/<id>.json, "anims" > "actions" and "face" > "actions").

An emote's face is part of it (a giggle's closed happy eyes, a pout's puffed cheek), so unlike every
other gesture it wears that face for as long as it plays, also while she talks (own_face); her
sentence's emotion gets her face back when the emote is over.

VRCHAT_EMOTES=false          off: every gesture is the one it was (console `anim giggle` still works)
VRCHAT_EMOTE_FACES=false     an emote no longer brings its face while she talks: the sentence's emotion
                             decides, as with every other gesture
VRCHAT_EMOTES_GAP_S=30       at least this long before the same emote again (never under 5)
VRCHAT_EMOTES_CHANCE=0.3     how often a mood alone brings its emote once the gap has passed (0..1)

Pure: the clock and the dice are passed in (tests/test_vrchat_emotes.py).
"""
from __future__ import annotations

import os
import random
import re
import time

from platforms.vrchat.flags import env_flag

GIGGLE, POUT, CINEMA = "giggle", "pout", "absolute_cinema"
CINEMA_GAP_S = 8.0          # the pose is about four seconds long: not again on her very next line
CUES = (
    (CINEMA, re.compile(r"\babsolute\s+cinema\b", re.I)),
    (GIGGLE, re.compile(r"\b(?:a?(?:ha){2,}h?|(?:he){2,}h?|(?:hi){2,}|lol|lmao|pfft+|tee ?hee)\b", re.I)),
    (POUT, re.compile(r"\b(?:h+m+p[hf]+|humph|pout(?:s|ing|y)?|no fair|meanie)\b", re.I)),
)
MOODS = {GIGGLE: ("happy", "teasing"), POUT: ("annoyed",)}
LINGERING = {GIGGLE: ("happy", "smug"), POUT: ("grumpy",)}      # the same for a neutral line in a mood of mood.py
EMOTES = (GIGGLE, POUT, CINEMA)


def enabled() -> bool:
    return env_flag("VRCHAT_EMOTES", True)


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def own_face(action: str | None) -> bool:
    """This gesture is an emote that keeps its own face while it plays, also mid-sentence."""
    return action in EMOTES and env_flag("VRCHAT_EMOTE_FACES", True)


def gap_s() -> float:
    return max(5.0, _num("VRCHAT_EMOTES_GAP_S", 30.0))


def chance() -> float:
    return min(1.0, max(0.0, _num("VRCHAT_EMOTES_CHANCE", 0.3)))


def available(anims, emote: str) -> bool:
    """Her avatar holds this emote's animation and is able to play it right now."""
    return bool(anims is not None and anims.active and emote in anims.map.actions)


def cue(text: str | None) -> str | None:
    """The emote her words ask for, if any."""
    for emote, words in CUES:
        if words.search(text or ""):
            return emote
    return None


class Emotes:
    def __init__(self, clock=time.monotonic, rng=random):
        self._clock = clock
        self._rng = rng
        self._last: dict[str, float] = {}

    def recent(self, emote: str) -> bool:
        """She made this one within the gap (whoever chose it: also body_pick.py's gestures)."""
        return self._clock() - self._last.get(emote, -1e9) < gap_s()

    def note(self, emote: str):
        self._last[emote] = self._clock()

    def _take(self, emote: str, anims, gap: float) -> str | None:
        now = self._clock()
        if not available(anims, emote) or now - self._last.get(emote, -1e9) < gap:
            return None
        self._last[emote] = now
        return emote

    def swap(self, action: str, emotion: str | None, text: str | None, anims, asked: bool = False) -> str:
        """The gesture for this reply: `action`, or an emote in its place. asked: someone chose `action`."""
        if not enabled():
            return action
        said = cue(text)
        if said == CINEMA:
            return self._take(CINEMA, anims, CINEMA_GAP_S) or action
        if asked:
            return action
        if said is not None:
            return self._take(said, anims, gap_s()) or action
        mood, table = (emotion or "").lower(), MOODS
        lingering = getattr(anims, "lingering", None)
        if mood == "neutral" and lingering is not None:
            mood, table = lingering(), LINGERING
        for emote, moods in table.items():
            if mood in moods and available(anims, emote) and self._rng.random() < chance():
                return self._take(emote, anims, gap_s()) or action
        return action


_default = Emotes()


def swap(action: str, emotion: str | None, text: str | None, anims, asked: bool = False) -> str:
    return _default.swap(action, emotion, text, anims, asked)


def recent(emote: str) -> bool:
    return _default.recent(emote)


def note(emote: str):
    _default.note(emote)
