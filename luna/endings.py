"""
Luna ends on a statement, not on a question handed back to you.

Chat models finish almost every reply with "What's up?", "How about you?" or "What do you have in
mind?". That is what makes her sound like a chatbot: in the 12-14 Dec sessions 44% of her replies
ended that way. The persona asks her not to; this makes sure of it, in Python, with no extra LLM call.

A question at the very end of a reply is dropped when she already said something before it AND
  - it is a hand-back question (the patterns below), or
  - her previous reply ended in a question too.
A question that is her whole reply is always kept: then she really needs the answer ("Which one?").
"?!" is disbelief, not a question.

Off: LUNA_STATEMENT_ENDINGS=false.
"""
from __future__ import annotations

import os
import re

_HANDBACK_RE = re.compile(
    r"\b("
    r"what'?s up|what is up|"
    r"(how|what) about you|and you|"
    r"on your mind|(have|had|got) in mind|"
    r"what do you (think|want|wanna|feel like|say)|what would you (like|rather)|what are you (thinking|up to)|"
    r"what (should|shall|do|can) (we|i) (do|say|ask|talk|try|play|check|see|explore)|"
    r"where (to|should we go|are we going|do you want)|what'?s (next|the plan|the vibe|the move|new)|what now|"
    r"how'?s (it going|your|the|everything|life)|how is (it going|your|everything)|how are (you|we|things)|"
    r"how was your|how do you feel|"
    r"anything (else|fun|new|in mind)|need anything|(can|may|should) i help|how can i help|"
    r"want me to|shall we|ready (to|for)|"
    r"what'?s your (fav|plan|take|pick|vibe|goal)|what is your (fav|plan|take|pick)|"
    r"tell me more|care to (share|explain)|what brings you|what (kind|sort) of"
    r")\b", re.IGNORECASE)


def enabled() -> bool:
    return os.getenv("LUNA_STATEMENT_ENDINGS", "true").lower() not in ("0", "false", "no", "off")


def is_question(sentence: str) -> bool:
    """Ends in '?' (closing quotes ignored). '?!' is an exclamation."""
    return (sentence or "").strip().rstrip("\"')] ").endswith("?")


def is_handback(sentence: str) -> bool:
    """A question that only passes the conversation back ("What's up?", "How about you?")."""
    return is_question(sentence) and bool(_HANDBACK_RE.search(sentence))


class EndingGuard:
    """Remembers whether her last reply ended in a question; decides if a closing question is spoken."""

    def __init__(self):
        self.last_ended_question = False

    def keep(self, sentence: str, said_before: bool) -> bool:
        """`sentence` is the LAST sentence of a reply and a question. `said_before`: the reply has
        earlier sentences. True = speak it."""
        if not enabled() or not said_before:
            return True
        if is_handback(sentence):
            return False
        return not self.last_ended_question

    def note(self, reply: str):
        """Call with each finished reply (as spoken)."""
        self.last_ended_question = is_question(reply)
