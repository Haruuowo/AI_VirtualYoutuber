"""
Keeps Luna from telling the same joke over and over.

The LLM only sees her last few lines, so it happily reuses a favourite opener ("Oh please!") or a
running gag ("tired programmer") every other reply. This remembers her recent lines in Python and
tells the model exactly which openers and phrases are worn out. No extra LLM call, ~50 tokens.

Off: LUNA_VARIETY=false.
"""
from __future__ import annotations

import os
import re
from collections import Counter, deque

_WORD_RE = re.compile(r"[a-z']+")
_TAG_RE = re.compile(r"\[[^\]]*\]")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def _key(text: str) -> str:
    return "".join(ch for ch in _TAG_RE.sub(" ", text).lower() if ch.isalnum())
# Words too common to count as "a phrase she keeps using"
_STOP = frozenset(
    "a an the and or but so to of in on at for with is are was were be been am i i'm im you you're your "
    "it it's its that this what who how why do does did not no yes oh ooh hey wait well just really like "
    "me my we us they he she his her have has had can could will would about there here now then if as "
    "up out too very all some any one get got go going let's lets don't dont".split()
)


def variety_enabled() -> bool:
    return os.getenv("LUNA_VARIETY", "true").lower() not in ("0", "false", "no", "off")


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(_TAG_RE.sub(" ", text.lower()))


def _opener(words: list[str]) -> str:
    return " ".join(words[:2])


def _phrases(words: list[str]) -> set[str]:
    """Two- and three-word runs with at least one meaningful word at each end."""
    out = set()
    for n in (3, 2):
        for i in range(len(words) - n + 1):
            run = words[i:i + n]
            if run[0] in _STOP or run[-1] in _STOP:
                continue
            out.add(" ".join(run))
    return out


class VarietyTracker:
    """Remembers what Luna said lately and names the openers / phrases she has worn out."""

    def __init__(self, keep: int = 14, max_items: int = 5):
        self.recent: deque[list[str]] = deque(maxlen=keep)
        self.lines: deque[str] = deque(maxlen=4)   # her last few lines, word for word
        self.sentences: deque[str] = deque(maxlen=30)  # her recent sentences, letters only
        self.max_items = max_items
        self.ended_question = False                # her last line ended in a question

    def note(self, reply: str):
        words = _words(reply or "")
        if words:
            self.ended_question = (reply or "").strip().rstrip("\"')] ").endswith("?")
        if len(words) >= 2:
            self.recent.append(words)
            line = " ".join(_TAG_RE.sub(" ", reply).split())
            if line not in self.lines:
                self.lines.append(line[:70])
            for sentence in _SENTENCE_RE.split(line):
                key = _key(sentence)
                if key and key not in self.sentences:
                    self.sentences.append(key)

    def is_repeat(self, sentence: str) -> bool:
        """She said this exact sentence (3+ words) recently: saying it again sounds like a broken record."""
        if not variety_enabled() or len(_words(sentence)) < 3:
            return False
        return _key(sentence) in self.sentences

    def overused_openers(self) -> list[str]:
        """Openers used twice or more lately, plus whatever opened her very last line."""
        if not self.recent:
            return []
        counts = Counter(_opener(w) for w in self.recent)
        out = [o for o, k in counts.most_common() if k >= 2]
        last = _opener(self.recent[-1])
        if last not in out:
            out.append(last)
        return out[: self.max_items]

    def overused_phrases(self) -> list[str]:
        """Phrases that showed up in two or more recent lines (longer ones first, no sub-phrases)."""
        counts: Counter[str] = Counter()
        for words in self.recent:
            counts.update(_phrases(words))
        repeated = sorted((p for p, k in counts.items() if k >= 2),
                          key=lambda p: (-len(p.split()), -counts[p], p))
        out: list[str] = []
        for p in repeated:
            if not any(p in longer for longer in out):
                out.append(p)
        return out[: self.max_items]

    def prompt_block(self) -> str:
        """Text for the system prompt, or '' when she hasn't repeated anything yet."""
        if not variety_enabled() or not self.recent:
            return ""
        parts = []
        openers = self.overused_openers()
        if openers:
            parts.append("start this reply differently from: " + ", ".join(f"'{o}...'" for o in openers))
        phrases = self.overused_phrases()
        if phrases:
            parts.append("you've overused these, so drop them and their jokes for now: "
                         + ", ".join(f"'{p}'" for p in phrases))
        if self.lines:
            # Same trigger twice (two boops) = same line twice, unless she's shown what she already said
            parts.append("you already said these, so say something clearly different: "
                         + " / ".join(f'"{ln}"' for ln in self.lines))
        if self.ended_question:
            parts.append("your last reply ended with a question, so end this one on a statement")
        return "[KEEP IT FRESH: " + "; ".join(parts) + ".]" if parts else ""
