"""
Luna does not open by repeating your words back as a question.

    "are you over engineered"  ->  "Over engineered? Please, I'm the deluxe model."
    "so he vibe coded you"     ->  "Vibe coded? More like he tried."

Chat models love this opener, and it makes every answer sound the same. Her instructions ask her not
to; this makes sure of it, in Python, with no extra LLM call. Only the FIRST sentence of a reply is
looked at, only when it is a short question (at most 5 words) built from words the speaker just used
("coding" counts for "code", "Kai" for "Kai's"), and it is dropped only when she goes on to say
something else: an echo that is her whole reply is still said, so she is never left silent.

Off: LUNA_OPENER_GUARD=false.
"""
from __future__ import annotations

import os
import re

MAX_WORDS = 5
_WORD_RE = re.compile(r"[a-z0-9']+")
# Words that come along for free when a question is turned round ("is kai ur dad" -> "My dad?")
_FREE = frozenset("oh ooh huh wait hm hmm um uh so and but me my mine i i'm im you your you're ur am are is "
                  "a an the really".split())


def _bare(word: str) -> str:
    return word[:-2] if word.endswith("'s") else word


def _same(a: str, b: str) -> bool:
    """The same word, or two forms of one ("code" / "coding")."""
    return a == b or (len(a) >= 4 and len(b) >= 4 and a[:3] == b[:3])


def enabled() -> bool:
    return os.getenv("LUNA_OPENER_GUARD", "true").lower() not in ("0", "false", "no", "off")


def is_echo(sentence: str, heard: str) -> bool:
    """`sentence` is a short question made only of words from `heard` (what was just said to her)."""
    if not enabled():
        return False
    said = (sentence or "").strip().rstrip("\"')] ")
    if not said.endswith(("?", "?!")):
        return False
    words = [_bare(w) for w in _WORD_RE.findall(said.lower())]
    theirs = {_bare(w) for w in _WORD_RE.findall((heard or "").lower())}
    own = [w for w in words if w not in _FREE]
    if not own or len(words) > MAX_WORDS or len(theirs) < 2:
        return False
    return all(any(_same(w, t) for t in theirs) for w in own)
