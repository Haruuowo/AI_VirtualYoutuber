"""
Zero-VRAM Hugging Face Dataset Retriever & Persistent Long-Term Memory for Luna.

- Loads `luna/datasets/sassy_neuro_dataset.jsonl` (rows from Hugging Face
  `neifuisan/Neuro-sama-QnA` + `Braite/neuro.alpha` + Luna's own curated VRChat banter).
- Retrieves the top matching style examples in ~1 ms on CPU (0.0 GB GPU VRAM): 2 best matches
  plus 1 random curated line, on every turn.
- Leaves out downloaded rows that put people down or name her creator (luna/kindness.py;
  off: LUNA_KIND_STYLE=false), so the examples never pull her away from her personality.
- Maintains a lightweight persistent episodic memory (`luna/datasets/long_term_memory.json`)
  so Luna remembers facts about Kai and VRChat friends across sessions.
"""
import json
import math
import random
import re
import threading
import time
from collections import Counter
from pathlib import Path

from luna import kindness

DATASET_PATH = Path(__file__).resolve().parent / "datasets" / "sassy_neuro_dataset.jsonl"
MEMORY_PATH = Path(__file__).resolve().parent / "datasets" / "long_term_memory.json"

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "to", "of", "in",
    "on", "at", "for", "with", "and", "or", "but", "so", "it", "this",
    "that", "i", "me", "my", "we", "us", "he", "she", "they", "them",
    "do", "does", "did", "can", "could", "would", "should", "just", "now",
    "right", "hey", "hi", "oh", "luna",
}

_WORD_RE = re.compile(r"[a-z0-9']+")
# Rows about Neuro-sama's universe (other characters/lore) make Luna repeat those "facts" as her own
_LORE_RE = re.compile(r"\b(vedal|neuro|evil|anny|harrison|turtles?|tutel|filian|camila|swarm)\b", re.IGNORECASE)


def _tokenize(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS and len(w) > 1]


class SassyDatasetRetriever:
    """Fast CPU-only BM25/TF-IDF style matcher over the Hugging Face Neuro-sama dataset."""

    def __init__(self, path: Path = DATASET_PATH):
        self.path = path
        self.rows: list[dict] = []
        self.curated_rows: list[dict] = []
        self.idf: dict[str, float] = {}
        self._load()

    def _load(self):
        if not self.path.exists():
            try:
                from luna.datasets.build_dataset import build_dataset
                build_dataset()
            except Exception:
                return
        if not self.path.exists():
            return

        df: Counter[str] = Counter()
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if _LORE_RE.search(rec["instruction"] + " " + rec["output"]):
                        continue
                    # Neuro's lines about Vedal, renamed, read as insults about Kai (luna/kindness.py)
                    if (rec.get("source") != "curated_sassy_smug"
                            and kindness.unkind_example(rec["instruction"], rec["output"])):
                        continue
                    tokens = set(_tokenize(rec["instruction"] + " " + rec["output"]))
                    q_tokens = set(_tokenize(rec["instruction"]))
                    rec["_tokens"] = tokens
                    rec["_q_tokens"] = q_tokens
                    self.rows.append(rec)
                    if rec.get("source") == "curated_sassy_smug":
                        self.curated_rows.append(rec)
                    for t in tokens:
                        df[t] += 1
                except Exception:
                    continue

        n = max(1, len(self.rows))
        self.idf = {t: math.log(1.0 + (n - freq + 0.5) / (freq + 0.5)) for t, freq in df.items()}

    def retrieve_examples(self, query: str, top_k: int = 4, random_anchors: int = 2) -> list[dict]:
        """Returns top_k matching rows plus `random_anchors` of her own curated rows."""
        if not self.rows:
            return []
        q_tokens = set(_tokenize(query))
        scored: list[tuple[float, dict]] = []

        if q_tokens:
            for rec in self.rows:
                overlap_q = q_tokens & rec["_q_tokens"]
                overlap_all = q_tokens & rec["_tokens"]
                if not overlap_all:
                    continue
                idf_q = sum(self.idf.get(t, 1.0) for t in overlap_q)
                idf_all = sum(self.idf.get(t, 1.0) for t in overlap_all)
                score = (idf_q * 2.2 + idf_all * 0.8) * float(rec.get("sass_weight", 1.0))
                scored.append((score, rec))

        scored.sort(key=lambda x: x[0], reverse=True)
        picked = [r for _, r in scored[:top_k]]
        picked_keys = {r["instruction"] for r in picked}

        pool = [r for r in (self.curated_rows or self.rows) if r["instruction"] not in picked_keys]
        if pool and random_anchors > 0:
            picked.extend(random.sample(pool, min(random_anchors, len(pool))))

        return picked

    def format_prompt_block(self, query: str) -> str:
        """Builds a compact few-shot style block injected into the system prompt."""
        examples = self.retrieve_examples(query, top_k=2, random_anchors=1)
        if not examples:
            return ""
        lines = ["[STYLE EXAMPLES - copy the energy only, never their wording, jokes, facts or events:]"]
        for ex in examples:
            act = ex.get("action", "stare_smug")
            lines.append(f"- User: \"{ex['instruction']}\" -> Luna: \"[action:{act}] {ex['output']}\"")
        return "\n".join(lines)


def swap_entry(items: list, before, after, at: int | None = None, back: list | None = None) -> int | None:
    """One edit of a list of entries, in place: add `after` (at the end, or at `at`), replace the entry
    equal to `before` with `after`, or remove it. `back` ([[place, entry], ...]) is put back in as well.
    Returns the place, or None (nothing touched) when `before` is not in the list."""
    place = None
    if before is not None:
        place = next((k for k, item in enumerate(items) if item == before), None)
        if place is None:
            return None
        if after is not None:
            items[place] = after
        else:
            del items[place]
    elif after is not None:
        place = len(items) if at is None else max(0, min(int(at), len(items)))
        items.insert(place, after)
    for k, entry in sorted(back or [], key=lambda pair: pair[0]):
        items.insert(max(0, min(int(k), len(items))), entry)
    return place


class PersistentMemory:
    """Lightweight JSON-backed episodic memory for facts about Kai & VRChat players."""

    # Lasting personal facts only (bare "i'm"/"i am" saved junk like "i'm tired")
    _FACT_PATTERNS = re.compile(
        r"\b(my name is|call me|i love|i hate|i like|i really like|i play|i main|my favou?rite [\w ]{1,30} is|"
        r"remember that|don't forget (that|my|i)|i'm studying|i am studying|i work on|i work as|i'm from|i am from|"
        r"this is my friend|my birthday is|i'm learning|i am learning)\b",
        re.IGNORECASE,
    )
    # Not facts: questions ("what's my favorite number?"), requests ("guess my..."), and likes that only
    # mean something in the moment ("i love this place"). These used to fill her memory with junk.
    _QUESTION_START = re.compile(
        r"^(okay,?\s+|so,?\s+|hey,?\s+|luna,?\s+)*(what|who|whom|whose|why|how|where|when|which|do|does|did|can|"
        r"could|would|should|is|are|am|was|were|will|have|has|guess|tell me|say|name)\b", re.IGNORECASE)
    _VAGUE_LIKE = re.compile(
        r"\bi (really )?(love|like|hate) (this|that|it|you|these|those|here|him|her|them|when)\b", re.IGNORECASE)

    # Words that say nothing about WHAT: speech cut off mid-sentence was saved as "Kai: i love".
    _EMPTY_WORDS = frozenset("i i'm i've i'd im ive a an the to um uh er like so and but or okay ok yeah yup well just".split())

    @classmethod
    def _says_what(cls, clean: str, after: int, restart_ok: bool = True) -> bool:
        """True when real words follow position `after` (the end of 'i love', 'remember that', ...).
        restart_ok=False: a new start right after it ("i like i've been liking") says nothing either."""
        words = re.findall(r"[a-z0-9']+", clean[after:].lower())
        if words and not restart_ok and words[0] in ("i", "i'm", "i've", "i'd", "im", "ive"):
            return False
        return any(w not in cls._EMPTY_WORDS for w in words)

    @classmethod
    def worth_remembering(cls, message: str) -> bool:
        """A lasting personal fact someone stated about themselves (or an explicit 'remember that ...')."""
        clean = (message or "").strip()
        if len(clean) < 5 or len(clean) > 180 or cls._PII_PATTERNS.search(clean):
            return False
        asked = re.search(r"\bremember that\b", clean, re.IGNORECASE)
        if asked:
            return cls._says_what(clean, asked.end())
        if clean.endswith("?") or cls._QUESTION_START.match(clean) or cls._VAGUE_LIKE.search(clean):
            return False
        fact = cls._FACT_PATTERNS.search(clean)
        return bool(fact) and cls._says_what(clean, fact.end(), restart_ok=False)

    def prune_junk(self) -> list[str]:
        """Removes saved 'facts' that today's rules would not have saved. Friends are never touched.
        Returns what was removed (the caller makes the backup)."""
        removed, kept = [], []
        for f in self.facts:
            m = re.match(r"^[^:]{1,40}: (.+)$", f.get("fact", ""), re.DOTALL)
            if (not f.get("friend") and f.get("src") != "reflection" and m
                    and not self.worth_remembering(m.group(1))):
                removed.append(f["fact"])
            else:
                kept.append(f)
        if removed:
            self.facts = kept
            self._save()
        return removed
    # Never write personal identifying info to disk (phone numbers, emails, addresses, socials, passwords)
    _PII_PATTERNS = re.compile(
        r"(\b\d{3}[\s.-]?\d{3,4}[\s.-]?\d{4}\b|[\w.+-]+@[\w-]+\.[\w.]+|\b(i live at|my address|"
        r"street|password|passcode|my number is|social security|credit card)\b)",
        re.IGNORECASE,
    )
    MAX_FACTS = 60
    MAX_FRIENDS = 40

    _IGNORE_FRIEND_NAMES = {
        "kai", "system", "vrchat friend", "another vrchat player",
        "vrchat friend (chatbox)", "dumalcoholicpa3", "kairu!", "kairuǃ", "luna",
    }

    def __init__(self, path: Path = MEMORY_PATH):
        self.path = path
        self.facts: list[dict] = []
        self._load()
        self.prune_junk()   # drops questions / passing remarks an older brain saved as "facts"

    def _load(self):
        if self.path.exists():
            try:
                self.facts = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self.facts = []

    _write_lock = threading.RLock()   # the reply thread and the look back never write the file at once

    def _save(self):
        with self._write_lock:
            self._write()

    def _write(self):
        # Separate caps so friend entries never push personal facts out
        friends = [f for f in self.facts if f.get("friend")][-self.MAX_FRIENDS:]
        facts = [f for f in self.facts if not f.get("friend")][-self.MAX_FACTS:]
        self.facts = sorted(friends + facts, key=lambda f: f.get("ts", 0))
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.facts, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def remember_friend(self, name: str, world: str = "", note: str = ""):
        """Persistently remembers a VRChat friend's name (and where/what we chatted about)."""
        clean = (name or "").strip()
        if not clean or clean.lower() in self._IGNORE_FRIEND_NAMES:
            return
        if clean.lower().startswith(("other player", "nearby player", "someone nearby")):
            return
        detail = f"met in {world}" if world else "VRChat friend of Kai"
        if note:
            detail = f"{detail}; {note[:90]}"
        entry = f"Friend {clean}: {detail}"
        # Update existing friend entry or append new one
        for f in self.facts:
            if f.get("friend", "").lower() == clean.lower():
                if note:
                    f["fact"] = entry
                f["ts"] = int(time.time())
                self._save()
                return
        self.facts.append({"user": clean, "friend": clean, "fact": entry, "ts": int(time.time())})
        self._save()

    def forget_friend(self, name: str) -> bool:
        """Drops a friend entry saved by mistake (her own account was once listed as a player)."""
        clean = (name or "").strip().lower()
        kept = [f for f in self.facts if not clean or f.get("friend", "").lower() != clean]
        if len(kept) == len(self.facts):
            return False
        self.facts = kept
        self._save()
        return True

    def maybe_remember(self, user: str, message: str):
        """Automatically saves notable personal facts or explicit 'remember' statements."""
        if not message or user == "System" or message.startswith("[System:"):
            return
        if str(user).strip().lower().startswith(("someone nearby", "other player", "nearby player")):
            return  # can't attribute a fact to an unidentified speaker
        clean = message.strip()
        if self.worth_remembering(clean):
            entry = f"{user}: {clean}"
            if not any(f.get("fact", "").lower() == entry.lower() for f in self.facts):
                self.facts.append({"user": user, "fact": entry, "ts": int(time.time())})
                self._save()

    def change(self, before: dict | None, after: dict | None, at: int | None = None,
               back: list | None = None) -> tuple[int, list] | None:
        """One change from her after-session look back (luna/reflection.py), through the same file and
        the same caps as every other fact: add `after`, put `after` in place of `before`, or take
        `before` out. `at` / `back` are for taking a change back: where the entry returns, and what the
        caps had pushed out. Returns (place, [[place, entry] pushed out now]); None = `before` is gone."""
        with self._write_lock:
            place = swap_entry(self.facts, before, after, at, back)
            if place is None:
                return None
            was = list(self.facts)
            self._save()
            kept = {id(f) for f in self.facts}
            return place, [[k, f] for k, f in enumerate(was) if id(f) not in kept]

    def get_context_block(self, query: str = "", limit: int = 5) -> str:
        if not self.facts:
            return ""
        q_tokens = set(_tokenize(query))
        scored = []
        for idx, item in enumerate(self.facts):
            f_tokens = set(_tokenize(item.get("fact", "")))
            overlap = len(q_tokens & f_tokens)
            # Score by keyword overlap + recency
            scored.append((overlap * 3.0 + (idx * 0.05), item["fact"]))
        scored.sort(key=lambda x: x[0], reverse=True)
        chosen = [fact for _, fact in scored[:limit]]
        return "[LONG-TERM MEMORY ABOUT KAI & FRIENDS: " + " | ".join(chosen) + "]"
