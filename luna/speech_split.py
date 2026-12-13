"""
Two things that made her go silent mid-reply, fixed before the text reaches the voice engine:

  * a very long sentence: the voice model runs out of room on one long piece, so anything over
    LUNA_VOICE_SPLIT_CHARS characters (default 160, 0 = never split) is cut at commas and other
    clause breaks, synthesized piece by piece and joined back together;
  * a reply in Japanese, Korean, Russian...: her English Edge voice returns "No audio was
    received" for text it cannot read, so text that is mostly in another script is given to a
    voice that speaks it (and still converted to her own voice afterwards).
    Off: LUNA_VOICE_MULTILINGUAL=false.

Pure text logic: no audio, no network.
"""
from __future__ import annotations

import os
import re

_BREAK_RE = re.compile(r"(?<=[,;:\u2014\u2013\u3001\u3002\uff0c])\s*")
MIN_PIECE = 12   # never leave a crumb like "Well," on its own


def split_limit() -> int:
    try:
        return max(0, int(os.getenv("LUNA_VOICE_SPLIT_CHARS", "") or 160))
    except ValueError:
        return 160


def _pack(parts: list[str], limit: int) -> list[str]:
    """Join neighbouring parts back together while they still fit in `limit`."""
    out: list[str] = []
    for p in parts:
        if out and len(out[-1]) + 1 + len(p) <= limit:
            out[-1] = f"{out[-1]} {p}"
        else:
            out.append(p)
    return out


def _by_words(text: str, limit: int) -> list[str]:
    return _pack(text.split(), limit)


def split_long(text: str, limit: int | None = None) -> list[str]:
    """`text` as pieces of about `limit` characters, cut at clause breaks (else between words).
    A leftover shorter than MIN_PIECE is glued to its neighbour, so a piece can run slightly over."""
    text = (text or "").strip()
    limit = split_limit() if limit is None else limit
    if not text:
        return []
    if limit <= 0 or len(text) <= limit:
        return [text]
    clauses = [c.strip() for c in _BREAK_RE.split(text) if c and c.strip()]
    pieces: list[str] = []
    for c in _pack(clauses, limit):
        pieces.extend(_by_words(c, limit) if len(c) > limit else [c])
    # a tiny last (or first) piece sounds like a hiccup: glue it to its neighbour
    merged: list[str] = []
    for p in pieces:
        if merged and (len(p) < MIN_PIECE or len(merged[-1]) < MIN_PIECE):
            merged[-1] = f"{merged[-1]} {p}"
        else:
            merged.append(p)
    return merged


def halves(text: str) -> list[str]:
    """`text` cut in two near the middle, at a clause break when there is one. [] if too short."""
    text = (text or "").strip()
    if len(text) < 2 * MIN_PIECE or " " not in text:
        return []
    mid = len(text) // 2
    cuts = [m.end() for m in _BREAK_RE.finditer(text) if MIN_PIECE <= m.end() <= len(text) - MIN_PIECE]
    if not cuts:
        cuts = [m.end() for m in re.finditer(r"\s+", text) if MIN_PIECE <= m.end() <= len(text) - MIN_PIECE]
    if not cuts:
        return []
    cut = min(cuts, key=lambda c: abs(c - mid))
    a, b = text[:cut].strip(), text[cut:].strip()
    return [a, b] if a and b else []


# script -> an Edge voice that can read it (first match wins; kana before the shared CJK block)
_SCRIPT_VOICES = (
    ("ja-JP-NanamiNeural", re.compile(r"[\u3040-\u30ff]")),
    ("ko-KR-SunHiNeural", re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")),
    ("zh-CN-XiaoxiaoNeural", re.compile(r"[\u4e00-\u9fff]")),
    ("ru-RU-SvetlanaNeural", re.compile(r"[\u0400-\u04ff]")),
    ("ar-SA-ZariyahNeural", re.compile(r"[\u0600-\u06ff]")),
    ("hi-IN-SwaraNeural", re.compile(r"[\u0900-\u097f]")),
    ("th-TH-PremwadeeNeural", re.compile(r"[\u0e00-\u0e7f]")),
    ("he-IL-HilaNeural", re.compile(r"[\u0590-\u05ff]")),
    ("el-GR-AthinaNeural", re.compile(r"[\u0370-\u03ff]")),
)
NON_LATIN_SHARE = 0.3   # this much of the letters in another script -> use that script's voice


def multilingual_enabled() -> bool:
    return os.getenv("LUNA_VOICE_MULTILINGUAL", "true").strip().lower() not in ("0", "false", "no", "off")


def non_latin_share(text: str) -> float:
    letters = [ch for ch in (text or "") if ch.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for ch in letters if ord(ch) > 0x024f) / len(letters)


def edge_voice_for(text: str) -> str | None:
    """An Edge voice for text her usual voice cannot read, or None to keep her usual one."""
    if not multilingual_enabled() or non_latin_share(text) < NON_LATIN_SHARE:
        return None
    for voice, pattern in _SCRIPT_VOICES:
        if pattern.search(text):
            return voice
    return None
