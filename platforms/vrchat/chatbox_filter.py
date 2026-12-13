"""
Which text bubbles read off Luna's screen count as someone typing to her.

The chatbox reader (OCR) is how muted players talk to Luna, but it also picks up junk: a nametag
cut in half by the edge of the screen ("nolicPa3" from "DumAlcoholicPa3"), menu labels, signs.
Nearly all of that junk has no readable nametag under it, while real chat does. So:

  VRCHAT_CHATBOX=named  (default) only answer bubbles whose writer's nametag was read under them
  VRCHAT_CHATBOX=all    also answer bubbles with no nametag ("Someone nearby (chatbox)"), as before
  VRCHAT_CHATBOX=off    never answer chat bubbles (nametags are still read, for facing the speaker)

Pieces of a player's name are never chat, in any mode. Pure logic, no OCR.
"""
from __future__ import annotations

import os
from difflib import SequenceMatcher


def chatbox_mode(value: str | None = None) -> str:
    v = (value if value is not None else os.getenv("VRCHAT_CHATBOX", "named")).strip().lower()
    if v in ("off", "false", "0", "no", "none"):
        return "off"
    if v in ("all", "any", "everyone"):
        return "all"
    return "named"


def _norm(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def is_name_fragment(text: str, names) -> bool:
    """
    True if `text` is (most of) a piece of somebody's name: a nametag clipped by the screen edge or
    half hidden behind something, with the odd OCR typo. Whole sentences that merely mention a name
    are not fragments.
    """
    norm = _norm(text)
    if len(norm) < 4 or len((text or "").split()) > 2:
        return False
    for name in names:
        n = _norm(name)
        if len(n) < 4:
            continue
        if norm in n:
            return True
        sm = SequenceMatcher(None, norm, n, autojunk=False)
        run = sm.find_longest_match(0, len(norm), 0, len(n)).size
        if run >= 4 and run >= 0.75 * len(norm):
            return True
        # One letter misread in the middle ("Mo0nshell"): nearly every letter still lines up, in order
        if len(norm) >= 5 and sum(b.size for b in sm.get_matching_blocks()) >= 0.85 * len(norm):
            return True
    return False


def should_answer(text: str, author: str | None, names, mode: str | None = None) -> tuple[bool, str]:
    """(answer?, reason when not)."""
    mode = mode or chatbox_mode()
    if mode == "off":
        return False, "chatbox reading is off"
    if is_name_fragment(text, names):
        return False, "that's a piece of a nametag"
    if mode == "named" and not author:
        return False, "no nametag under it"
    return True, ""
