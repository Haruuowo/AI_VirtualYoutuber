"""
Helps speech-to-text hear people correctly.

Whisper guesses between sound-alikes ("hate lions" / "hit lines"). Two things tip it the right way:
  - the bigger model (whisper-large-v3) instead of the turbo one: fewer mishearings, especially with
    an accent or a far-away laptop microphone, for about 0.1-0.3 s more;
  - context: the names in the room and the last thing Luna said, passed as Whisper's "prompt". If
    she just talked about a lion, "lions" beats "lines".

Settings: LUNA_STT_MODEL (default whisper-large-v3; whisper-large-v3-turbo = the old, faster one),
LUNA_STT_CONTEXT=false to send no context. Pure logic, no audio or API calls.
"""
from __future__ import annotations

import os

DEFAULT_MODEL = "whisper-large-v3"
FAST_MODEL = "whisper-large-v3-turbo"
MAX_PROMPT_CHARS = 220


def stt_models() -> list[str]:
    """Models to try in order: the configured one, then the fast one if that's rate limited."""
    first = os.getenv("LUNA_STT_MODEL", "").strip() or DEFAULT_MODEL
    return [first] if first == FAST_MODEL else [first, FAST_MODEL]


def context_enabled() -> bool:
    return os.getenv("LUNA_STT_CONTEXT", "true").lower() not in ("0", "false", "no", "off")


def stt_prompt(names, last_line: str | None = None) -> str:
    """Whisper reads this as 'what was said just before': names first, then Luna's last line."""
    if not context_enabled():
        return ""
    seen, keep = set(), []
    for n in ["Luna", *names]:
        n = (n or "").strip()
        if n and n.lower() not in seen and len(n) <= 24:
            seen.add(n.lower())
            keep.append(n)
    prompt = ", ".join(keep[:8]) + "."
    line = " ".join((last_line or "").split())
    if line:
        prompt = f"{prompt} {line}"
    return prompt[:MAX_PROMPT_CHARS]


def _norm(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def is_prompt_echo(text: str, prompt: str) -> bool:
    """On silence or noise Whisper sometimes just recites the prompt back: that's not speech."""
    t, p = _norm(text), _norm(prompt)
    return bool(t) and bool(p) and len(t) >= 6 and t in p
