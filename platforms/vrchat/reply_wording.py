"""
How her replies are worded in company: a name only when it does work, and never an account tag.

Her logs of 26 Dec: 21 of 21 replies to Kai began "Kai, ...". Her character text already says she
uses his name rarely and the model ignores it, so this is done in code, on each sentence as it
leaves the model and before it is voiced or shown in her chat box. The prompt does not grow.

A name does work when
  * she turns to someone else than the person she answered last (in company), or
  * she has not said that person's name for a while (GROUP_REST_S in company, PAIR_REST_S one on one;
    the very first time counts), and then once per reply, or
  * it is somebody ELSE's name (calling across the room): never touched.
Otherwise the name of the person she is answering is taken off where it is a call: "Kai, your arms
are better." -> "Your arms are better.", "Nice try, Kai." -> "Nice try.", "Hey Kai, look!" ->
"Hey, look!", a bare "Kai!" is dropped. Where the name is part of what she says ("Kai built me",
"that is Kai's problem") it stays.

New VRChat accounts carry four extra characters ("FaN514 5f16"): she said them out loud. Every
player's name is said, and shown to the model (`shown()`), without them (people.call_name).

crowd.turn_context() is told the same decision (`would_name`), so the note for the turn and this
filter agree. Her memory of the conversation keeps the model's own wording.

VRCHAT_REPLY_WORDING=false   off: her sentences go out exactly as the model wrote them.
Pure logic: the clock is passed in.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from platforms.vrchat.crowd import speaker_kind
from platforms.vrchat.flags import env_flag
from platforms.vrchat.people import call_name

GROUP_REST_S = 45.0     # in company: her name for the person she keeps talking to, at most this often
PAIR_REST_S = 120.0     # one on one: rarer still
_INTERJ = (r"hey|hi|hello|oh|ok|okay|well|yeah|yes|yep|no|nope|nah|sorry|thanks|thank you|wow|aw|aww|ugh|"
           r"listen|look|fine|sure|please|bye|goodnight|good night|good morning|so|and|but|hmm|uh|um")


def enabled() -> bool:
    return env_flag("VRCHAT_REPLY_WORDING")


def shown(user: str | None) -> str | None:
    """A speaker's label as the model should see it: a player's name without the account tag."""
    return call_name(user) if speaker_kind(user) == "name" else user


def not_host(name: str, host_name: str) -> str:
    """A name read off VRChat (a chat bubble) that is NOT the owner's account: if it happens to be
    the name she calls him, mark it, so the brain does not take a stranger for her creator."""
    same = (name or "").strip().lower() == (host_name or "").strip().lower()
    return f"{name.strip()} (a different player)" if same and name.strip() else name


@dataclass
class Turn:
    addressee: str | None                 # the call name of the person she is answering (None: unknown / nobody)
    may_name: bool
    now: float
    names: list[tuple[str, str]] = field(default_factory=list)    # (full name, call name) where they differ
    used: bool = False


class Wording:
    def __init__(self):
        self._last_to: str | None = None
        self._named_at: dict[str, float] = {}

    def would_name(self, user: str | None, now: float, size: str = "pair") -> bool:
        """Would saying this person's name do any work in the reply about to be written? (No state changes.)"""
        if speaker_kind(user) != "name":
            return False
        who = call_name(user).lower()
        rest = PAIR_REST_S if size == "pair" else GROUP_REST_S
        switched = size != "pair" and self._last_to is not None and self._last_to != who
        return switched or now - self._named_at.get(who, -1e9) >= rest

    def begin(self, user: str | None, now: float, size: str = "pair", players=()) -> Turn:
        """She starts a reply to `user` ('' for a thought of her own)."""
        named = speaker_kind(user) == "name"
        turn = Turn(call_name(user) if named else None, self.would_name(user, now, size), now,
                    [(p, call_name(p)) for p in players or () if call_name(p) != p])
        if named:
            self._last_to = turn.addressee.lower()
        return turn

    def say(self, turn: Turn, sentence: str) -> str:
        """The sentence as she says it. '' means: nothing left, skip it."""
        text = sentence or ""
        for full, short in sorted(turn.names, key=lambda n: -len(n[0])):
            text = re.sub(rf"(?<![\w]){re.escape(full)}(?![\w])", short, text, flags=re.IGNORECASE)
        if not turn.addressee:
            return text.strip()
        name = re.escape(turn.addressee)
        call = re.compile(
            rf"^\s*{name}\s*[.!?…]*\s*$"                               # "Kai!"
            rf"|^\s*{name}\s*[,:;!—–-]+\s+(?=\S)"                      # "Kai, ..."
            rf"|^\s*(?:{_INTERJ})\s*,?\s+{name}(?=\s*[,.!?…]|\s*$)"    # "Hey Kai, ..." / "Thanks Kai!"
            rf"|,\s*{name}(?=\s*[,.!?…]|\s*$)",                        # "..., Kai." / "Well, Kai, ..."
            re.IGNORECASE)
        m = call.search(text)
        if m is None:
            return text.strip()
        if turn.may_name and not turn.used:
            turn.used = True
            self._named_at[turn.addressee.lower()] = turn.now
            return text.strip()
        while m is not None:
            hit = m.group(0)
            if re.match(rf"^\s*(?:{_INTERJ})\b", hit, re.IGNORECASE) and not re.match(rf"^\s*{name}\b", hit, re.IGNORECASE):
                keep = re.sub(rf",?\s+{name}$", "", hit, flags=re.IGNORECASE)     # the interjection stays
            else:
                keep = ""
            text = text[:m.start()] + keep + text[m.end():]
            m = call.search(text)
        text = re.sub(r"\s+([,.!?…])", r"\1", text).strip()
        text = re.sub(r"^[,;:\s—–-]+", "", text)
        if not any(ch.isalnum() for ch in text):
            return ""
        return text[0].upper() + text[1:]


def make() -> Wording | None:
    return Wording() if enabled() else None
