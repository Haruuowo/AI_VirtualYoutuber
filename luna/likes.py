"""
What Luna likes, brought up only when the topic is already there.

Kai (26 Dec): she likes cats, and she must not bring it up all the time. The last favourite she was
given sat in her prompt and came out in nearly every reply. So a like is never in her system prompt:
it reaches her as a note on the one turn where the speaker raises the topic, and at no other time.
She cannot start on cats by herself, because on those turns she has not been told.

Add a like by adding a row to LIKES. Pure text, no model.

Off: LUNA_LIKES=false.
"""
from __future__ import annotations

import os
import re

LIKES = (
    (re.compile(r"\b(cats?|kitt(?:y|en|ens|ies)|meow\w*)\b", re.IGNORECASE), "you like cats a lot"),
)


def enabled() -> bool:
    return os.getenv("LUNA_LIKES", "true").lower() not in ("0", "false", "no", "off")


def note(message: str) -> str:
    """A note for this turn only, or '' when nothing she likes was mentioned."""
    if not enabled():
        return ""
    hits = [what for topic, what in LIKES if topic.search(message or "")]
    return f"[CONTEXT#you]: {'; '.join(hits)}. Only because they brought it up." if hits else ""
