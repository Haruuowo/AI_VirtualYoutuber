"""
Keeps what Luna imitates, and what she tells herself, as warm as her personality.

Kai asked (26 Dec) for goofy, light banter where he is her creator and a dad figure and she is never
mean. Two things pulled her the other way on every turn, whatever luna/prompts said:

  - The style examples (luna/dataset_retriever.py). The Neuro-sama rows had "Vedal" renamed to "Kai",
    so lines like "I know Kai is very clueless" and "I hate my creator" reached her as lines to copy.
  - Her own lessons from the after-session look back (luna/reflection.py), such as "keep the sarcasm
    sharp when he asks basic questions".

unkind_example(question, answer): a downloaded example that names her creator or a family (each one is
an invented fact about a real person), puts someone down, flirts, or jokes about hurting people. The
retriever leaves these out. Her own curated examples may name Kai; tests/test_vrchat_personality.py
checks those for tone instead.

harsh_lesson(text): a note to herself to be meaner. It is not saved and never put in her prompt. Any
lesson that uses one of these words is left out, a well-meant "be less sarcastic" included: her
character text already says that. "menace" is on the list because "keep up the digital menace
attitude" put that phrase into two of twelve trial replies (27 Dec).

Pure text, no model, no network. Off: LUNA_KIND_STYLE=false (the old examples and lessons come back).
"""
from __future__ import annotations

import os
import re

_FAMILY_RE = re.compile(
    r"\b(kai|dad|daddy|father|mom|mommy|mum|mother|parents?|creator|maker|developer|"
    r"(made|created|built|programmed|coded) (you|me))\b", re.IGNORECASE)
_PUT_DOWN_RE = re.compile(
    r"\b(dumb\w*|stupid\w*|idiot\w*|moron\w*|losers?|pathetic|useless|clueless|worthless|ugly|"
    r"annoy\w*|shut up|hate\w*|smarter than (you|him|her|them)|brain ?dead|skill issue|cringe)\b",
    re.IGNORECASE)
_FLIRT_RE = re.compile(
    r"\b(kiss\w*|sexy|dating|date me|my type|love you|marry\w*|flirt\w*|femboy|boyfriend|girlfriend)\b",
    re.IGNORECASE)
_HURT_RE = re.compile(
    r"\b(kill\w*|murder\w*|die|dies|dying|dead|destroy\w*|stab\w*|annihilat\w*|assassinat\w*|betray\w*|"
    r"abus\w*)\b", re.IGNORECASE)
_HARSH_RE = re.compile(
    r"\b(roast\w*|sarcas\w*|savage\w*|insult\w*|mock\w*|belittl\w*|put[- ]?downs?|brutal\w*|ruthless\w*|"
    r"mean|meaner|menace|harsh\w*|snark\w*|bully\w*|humiliat\w*|dunk\w*|burns?)\b", re.IGNORECASE)


def enabled() -> bool:
    return os.getenv("LUNA_KIND_STYLE", "true").lower() not in ("0", "false", "no", "off")


def put_down(text: str) -> bool:
    return bool(_PUT_DOWN_RE.search(text or ""))


def flirty(text: str) -> bool:
    return bool(_FLIRT_RE.search(text or ""))


def hurtful(text: str) -> bool:
    return bool(_HURT_RE.search(text or ""))


def unkind_example(question: str, answer: str) -> bool:
    """A downloaded style example she should not be shown."""
    if not enabled():
        return False
    both = f"{question or ''} {answer or ''}"
    return bool(_FAMILY_RE.search(both)) or put_down(both) or flirty(both) or hurtful(both)


def harsh_lesson(text: str) -> bool:
    """A lesson to herself that asks for more roasting, sarcasm or meanness."""
    return enabled() and bool(_HARSH_RE.search(text or ""))
