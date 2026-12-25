"""
"Stop" means stop: what people say to make her stand still, and what is not said to her at all.

detect_movement_request (osc.py) reads every line said to her for movement words. Three gaps let
her keep walking at people who were telling her not to:

- plain stop phrases did nothing: "stop", "stop stop stop", "stay there", "stand still", "calm
  down", "stop following me";
- it did not hear "not": "don't follow me" has the word "follow" in it and switched her to FOLLOW;
- it took what people say about themselves as an order: "I'll walk around for a while" switched
  her to ROAM, "I'll stay here" to CHILL.

read(text) returns ("chill" or None, the text with the parts that are not requests to her taken
out). "chill" means: stand still and stay (the same as "stay here" always did).

VRCHAT_STOP_PHRASES=false -> off: lines are matched the old way.
Pure logic, no state.
"""
from __future__ import annotations

import re

from platforms.vrchat.flags import env_flag

_NOT = r"(?:don'?t|do not|dont|stop|quit|no more|never|no)"
_GAP = r"(?:\s+\w+){0,3}?\s+"          # "don't [want you to] follow"

# "don't follow me", "stop following me", "no more chasing", "don't come any closer"
_NOT_FOLLOW = re.compile(
    rf"\b{_NOT}{_GAP}(?:follow|following|chase|chasing|tail|tailing|come (?:any )?closer|coming closer|"
    r"walk(?:ing)? (?:into|through|past)|run(?:ning)? (?:into|through|past))\b")
# "don't walk around", "stop wandering off", "no exploring"
_NOT_ROAM = re.compile(
    rf"\b{_NOT}{_GAP}(?:roam|roaming|wander|wandering|explore|exploring|(?:walk|walking|move|moving|run|running) (?:around|off|away))\b")
# the whole line is "stop": "stop", "stop stop stop", "luna stop it", "ok stop please", "no, stop!"
_BARE_STOP = re.compile(
    r"^(?:(?:luna|hey|ok|okay|no|please|just|now|wait|whoa)[\s,.!]+)*"
    r"(?:stop|halt|freeze|whoa)(?:[\s,.!]+(?:stop|halt|freeze|it|that|now|please|luna|right there|there|moving|walking|already))*[\s,.!]*$")
# said anywhere in the line
_STOP = re.compile(
    r"\b(?:stay there|stay right there|stay where you are|stay still|stay back|stand still|stand there|sit still|"
    r"stop there|stop right there|stop running|stop spinning|stop turning|stop coming|stop it luna|"
    r"calm down|settle down)\b")

# A clause someone says about THEMSELVES: "i'll walk around for a while", "can i explore", "let me follow him"
_ABOUT_ME = re.compile(
    r"^\s*(?:(?:and|but|so|well|ok|okay|then|now|maybe|yeah|no|oh|um|uh|i think|i guess)[\s,]+)*"
    r"(?:i|i'?ll|i'?m|im|i am|i will|i'?d|i would|i was|i'?ve|i have|i can|i could|i might|i should|i wanna|i want to|"
    r"i need to|i gotta|i just|we|we'?ll|we'?re|we can|we could|we should|let me|lemme|can i|could i|may i|should i|shall i)\b")
# ... unless it is about her after all: "i want you to follow me", "i said follow me", "i need you to stay here"
_TO_HER = re.compile(r"\b(?:you|u|luna|follow me|come with me|walk with me|come here|come to me|stay with me)\b")
_CLAUSES = re.compile(r"[.,;!?]+|\s+(?:and then|and|but|then|so)\s+")


def enabled() -> bool:
    return env_flag("VRCHAT_STOP_PHRASES")


def to_her(text: str) -> str:
    """The line without the clauses a speaker says about themselves."""
    parts = [p for p in _CLAUSES.split(text.lower()) if p and p.strip()]
    kept = [p.strip() for p in parts if not (_ABOUT_ME.search(p) and not _TO_HER.search(p))]
    return " , ".join(kept)


def read(text: str) -> tuple[str | None, str]:
    """("chill" when the line tells her to stop / stay / not follow, else None; the line as said to her)."""
    low = text.lower().strip()
    if _BARE_STOP.search(low):
        return "chill", low
    kept = to_her(low)
    if _NOT_FOLLOW.search(kept) or _NOT_ROAM.search(kept) or _STOP.search(kept):
        return "chill", kept
    return None, kept
