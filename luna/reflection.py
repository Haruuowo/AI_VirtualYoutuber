"""
After a session Luna looks back once and updates what she remembers.

When the talk has gone quiet for a few minutes, and once more when her brain is shut down or
restarted, ONE model request reads this session's talk between Kai and her and answers in strict
JSON. From a valid answer she keeps:
  - facts about Kai: added, corrected or retired, in her normal long-term memory
    (PersistentMemory in luna/dataset_retriever.py: same file, same caps, same way into her prompt);
  - promises she made ("I'll show you that world next time"), open or done;
  - a few short lessons to herself ("keep answers short when a group is talking");
  - her best lines of the session, each with the line of Kai's that prompted it, appended to a
    local file for later model training.
Open promises and lessons reach her prompt as one short note on the turn itself (note_for(), at
most NOTE_CAP characters; promises only on Kai's turns), never through the system prompt files.
A lesson that tells her to be meaner ("keep the sarcasm sharp") is not saved, and one saved earlier
is left out of the note (luna/kindness.py; LUNA_KIND_STYLE=false lets them through again).

Privacy: only Kai's lines and her answers to him are looked at. A line from another player, her
answer to one, and any line of Kai's or hers that names one are left out before the request is
built, so they reach neither the model nor a file. Lines with identifying or secret details are
left out the same way, and nothing of that kind is kept from the answer either.

Safety: a malformed or partial answer changes nothing. A fact must point at a line where Kai
stated it (a question does not count) and share a word with it. Every change is appended to
data/luna_memory_changes.jsonl with its before and after values, and can be taken back:
`memory` in her console lists the last changes, `undo <n>` takes change n back exactly.

Cost: one request of about 2,000 tokens, at most one per quiet spell, none for a session with
fewer than MIN_EXCHANGES exchanges, and a hard cap per day that survives restarts. The request
goes through the brain's normal failover chain with a timeout; a failure prints one line.

Everything here is plain logic: the clock and the model call are passed in, so the tests need
neither (tests/test_vrchat_reflection.py). The trigger for her VRChat body is
platforms/vrchat/reflect.py.

Switches (.env):
    LUNA_REFLECT=false            off: no request, no note in her prompt, no console commands
    LUNA_REFLECT_QUIET_S=300      how long the talk must be quiet before she looks back
    LUNA_REFLECT_DAILY_MAX=4      most requests per day (0 = none)
    LUNA_REFLECT_BEST_FILE=...    where her best lines go (default data/luna_best_lines.jsonl)
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from luna import kindness, prompter
from luna.dataset_retriever import PersistentMemory, swap_entry

try:
    from platforms.vrchat.flags import env_flag
except ImportError:   # the brain packaged without its bodies: same words, same default
    def env_flag(name: str, default: bool = True) -> bool:
        value = (os.getenv(name) or "").strip().lower()
        return False if value in ("0", "false", "no", "off") else True if value in ("1", "true", "yes", "on") else default

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"

MIN_EXCHANGES = 5        # fewer lines of Kai's than this (with her answers) are not worth a request
TOKEN_BUDGET = 1200      # the talk sent with one request, newest kept (about 4 characters a token)
LINE_CHARS = 280         # one line of the talk is cut to this
ANSWER_TOKENS = 400      # room for the JSON answer
CALL_TIMEOUT_S = 20.0    # the request in a quiet moment
SHUTDOWN_TIMEOUT_S = 4.0  # the request on quit / restart: no answer by then = skipped
KNOWN_FACTS = 15         # how many of Kai's saved facts the model is shown (to correct or retire)
MAX_FACTS_RUN = 5        # per look back
FACT_CHARS = 120
MAX_PROMISES_RUN = 3
PROMISE_CHARS = 80
PROMISES_KEPT = 8        # kept in all; done ones make room first, then the oldest
MAX_LESSONS_RUN = 2
LESSON_CHARS = 80
LESSONS_KEPT = 5
MAX_BEST = 3             # best lines per look back
NOTE_CAP = 240           # characters of the note in her prompt (about 60 tokens a turn at most)
SESSION_KEPT = 200       # exchanges held in memory


def enabled() -> bool:
    return env_flag("LUNA_REFLECT")


def _number(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def quiet_s() -> float:
    return max(10.0, _number("LUNA_REFLECT_QUIET_S", 300.0))


def daily_max() -> int:
    return max(0, int(_number("LUNA_REFLECT_DAILY_MAX", 4)))


def best_file(data_dir: Path = DATA_DIR) -> Path:
    chosen = (os.getenv("LUNA_REFLECT_BEST_FILE") or "").strip()
    if not chosen:
        return Path(data_dir) / "luna_best_lines.jsonl"
    path = Path(chosen)
    return path if path.is_absolute() else ROOT / path


def host_name() -> str:
    return os.getenv("VRCHAT_HOST_NAME", "Kai").strip() or "Kai"


# ── What may be looked at, and what may be kept ───────────────────────────────

# On top of PersistentMemory._PII_PATTERNS (phone numbers, e-mail, "i live at", street, password)
_PRIVATE = re.compile(
    r"\b((full|real|last|legal|middle|maiden) name|surname|address|(zip|post|postal) ?code|"
    r"pass ?(word|code)|pin (code|number)|secrets?|(don'?t|do not|never) tell|between (us|you and me)|"
    r"api key|log ?in|user ?name|accounts?|e-?mail|phone|bank|iban|(credit|debit) card|card number|"
    r"social security|ssn|passport|discord tag|friend code|lives? at)\b"
    r"|\d{4,}|@\w{2,}|#\d{4}"
    r"|\b\d+\s+\w+\s+(street|st|road|rd|avenue|ave|lane|drive|blvd)\b",
    re.IGNORECASE,
)
# "my name is Kai Tanaka": a first and a last name
_FULL_NAME = re.compile(r"\b(?i:name is|named|called|call me|i am|i'm)\s+[A-Z][\w'-]+\s+[A-Z][\w'-]+")
_ODD_CHARS = re.compile(r"[\[\]{}<>|\n\r]")   # nothing that could pass for a tag or a system line
_STOP = frozenset(
    "the and for that this with you your have has had was were are not but his her him she they them "
    "from just really very like now more some what when will would can could about into than then also "
    "too kai luna".split())


def private(text: str) -> bool:
    """Identifying or secret details: never sent again, never kept."""
    text = text or ""
    return bool(PersistentMemory._PII_PATTERNS.search(text) or _PRIVATE.search(text) or _FULL_NAME.search(text))


def mentions(text: str, names) -> bool:
    """Names another player (whole word, names of 3+ characters)."""
    low = (text or "").lower()
    for name in names or ():
        n = str(name).strip().lower()
        if len(n) >= 3 and not n.startswith(prompter.UNKNOWN_PREFIX) \
                and re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", low):
            return True
    return False


def statements(line: str) -> list[str]:
    """The sentences of a line that state something (questions and requests are left out)."""
    parts = re.split(r"(?<=[.!?])\s+", (line or "").strip())
    return [s for s in parts if s and not s.rstrip("\"') ").endswith("?")
            and not PersistentMemory._QUESTION_START.match(s)]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if len(w) >= 3 and w not in _STOP}


def _one_line(text) -> str:
    return " ".join(str(text or "").split())


def tokens(text: str) -> int:
    """A rough count, on the safe side for English."""
    return len(text) // 4 + 4


@dataclass(frozen=True)
class Exchange:
    n: int          # its number in this session
    kai: str        # what Kai said
    luna: str       # what she answered
    ts: float = 0.0


class Session:
    """This session's talk with Kai, in memory only. Of other players only the names are held,
    to leave out every line that mentions one; what they said is never stored."""

    def __init__(self):
        self.exchanges: deque[Exchange] = deque(maxlen=SESSION_KEPT)
        self.guests: set[str] = set()
        self.chats = 0            # every answer she gave anyone (to tell a new quiet spell from the last)
        self.last_chat = 0.0
        self.count = 0
        self.reflected_upto = 0   # exchanges up to this number have been looked back at
        self._lock = threading.Lock()   # the brain's reply thread writes, the trigger reads

    def note(self, user, message, reply, now: float):
        text = str(message or "")
        if user == "System" or text.strip().startswith("[System:"):
            return   # a line of her own, not talk
        name = str(user or "").strip()
        with self._lock:
            self.chats += 1
            self.last_chat = now
            if not prompter.is_host(name, host_name()):
                if name and not name.lower().startswith(prompter.UNKNOWN_PREFIX):
                    self.guests.add(name)
                return
            # the first line is what he said; anything after it is a note the body added (a game's state)
            kai, luna = _one_line(text.strip().split("\n")[0]), _one_line(reply)
            if kai and luna:
                self.count += 1
                self.exchanges.append(Exchange(self.count, kai, luna, now))

    def add_guests(self, names):
        with self._lock:
            self.guests.update(n for n in (str(x).strip() for x in names or ()) if n)

    def fresh(self) -> list[Exchange]:
        with self._lock:
            return [ex for ex in self.exchanges if ex.n > self.reflected_upto]

    def names(self) -> frozenset:
        with self._lock:
            return frozenset(self.guests)


def select(exchanges, guests=(), budget: int = TOKEN_BUDGET) -> list[Exchange]:
    """What goes into the request: Kai's lines with her answers, in order, the newest that fit the
    budget. Left out: anything that names another player or holds identifying details."""
    picked, used = [], 0
    for ex in reversed(list(exchanges)):
        if mentions(ex.kai, guests) or mentions(ex.luna, guests) or private(ex.kai) or private(ex.luna):
            continue
        kai, luna = ex.kai[:LINE_CHARS], ex.luna[:LINE_CHARS]
        cost = tokens(kai) + tokens(luna)
        if used + cost > budget:
            break
        used += cost
        picked.append(Exchange(ex.n, kai, luna, ex.ts))
    return picked[::-1]


INSTRUCTIONS = """You keep the memory of Luna, an AI girl who hangs out with her creator {creator} in VRChat. You get part of today's talk between {creator} and Luna, as numbered lines, and what she already knows. Answer with ONLY one JSON object, all four keys, no other text:
{"facts":[{"op":"add","line":3,"fact":"plays Tekken"},{"op":"correct","id":"K2","line":5,"fact":"mains Jin now"},{"op":"retire","id":"K1","line":6}],"promises":[{"text":"show {creator} the mirror world","line":7,"state":"open"},{"id":"P1","state":"done"}],"lessons":["keep answers short when a group is talking"],"best":[4,9]}
- facts: lasting things {creator} STATED about {creator}'s own life or tastes; "line" is the number of the line that says it. Short, in the words used there, without the name. Nothing from a question, no guesses, nothing about other people, no secrets, addresses, phone numbers, full names, accounts or logins. "correct" or "retire" a known fact (K ids) only when a line says it changed or is no longer true. At most 5.
- promises: things Luna said she will do later; "line" is where. For an open promise (P ids) that was kept in this talk: its "id" with "state":"done". At most 3 new.
- lessons: at most 2 notes under 80 characters that Luna gives herself on how to talk or act next time, only when this talk clearly shows it. Luna is goofy and fond of {creator}: never a note to be meaner, sharper or more sarcastic.
- best: at most 3 line numbers where Luna's answer was her funniest or most in character: playful and warm, never a put-down.
Empty lists are normal. Do not repeat what is already known."""


def build_messages(picked, known, promises, creator: str = "Kai") -> list[dict]:
    talk = []
    for i, ex in enumerate(picked, 1):
        talk += [f"{i} {creator}: {ex.kai}", f"{i} Luna: {ex.luna}"]
    facts = "\n".join(f"K{i} {f.get('fact', '')[:FACT_CHARS + 40]}" for i, f in enumerate(known, 1)) or "(none)"
    owed = "\n".join(f"P{i} {p.get('text', '')}" for i, p in enumerate(promises, 1)) or "(none)"
    user = f"KNOWN FACTS:\n{facts}\nOPEN PROMISES:\n{owed}\nTALK:\n" + "\n".join(talk)
    return [{"role": "system", "content": INSTRUCTIONS.replace("{creator}", creator)},
            {"role": "user", "content": user}]


# ── The answer: strict JSON, checked before anything is touched ───────────────

class BadAnswer(ValueError):
    """The answer is not the JSON that was asked for. Nothing may be changed."""


@dataclass
class Plan:
    facts: list[dict] = field(default_factory=list)      # {"op": add|correct|retire, "old": entry|None, "text": str|None}
    promises: list[dict] = field(default_factory=list)   # {"op": "add", "text": str} | {"op": "done", "old": entry}
    lessons: list[str] = field(default_factory=list)
    best: list[tuple[str, str]] = field(default_factory=list)   # (Kai's line, her answer), as they were said
    refused: list[str] = field(default_factory=list)     # what was left out, and why


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_shape(data):
    if not isinstance(data, dict) or set(data) != {"facts", "promises", "lessons", "best"}:
        raise BadAnswer("wrong keys")
    if not all(isinstance(v, list) for v in data.values()):
        raise BadAnswer("a key is not a list")
    for item in data["facts"]:
        if not isinstance(item, dict) or not set(item) <= {"op", "line", "fact", "id"} \
                or item.get("op") not in ("add", "correct", "retire") or not _is_int(item.get("line")) \
                or (item["op"] != "retire" and not isinstance(item.get("fact"), str)) \
                or (item["op"] != "add" and not isinstance(item.get("id"), str)):
            raise BadAnswer("a fact is malformed")
    for item in data["promises"]:
        if not isinstance(item, dict) or not set(item) <= {"text", "line", "state", "id"} \
                or item.get("state") not in ("open", "done") \
                or not (isinstance(item.get("id"), str) if "id" in item
                        else isinstance(item.get("text"), str) and _is_int(item.get("line"))):
            raise BadAnswer("a promise is malformed")
    if not all(isinstance(x, str) for x in data["lessons"]):
        raise BadAnswer("a lesson is not text")
    if not all(_is_int(x) for x in data["best"]):
        raise BadAnswer("a best line is not a number")


def _unfit(text: str, cap: int, guests) -> str | None:
    """Why a note may not be kept (None = it may)."""
    if not any(ch.isalnum() for ch in text):
        return "empty"
    if len(text) > cap:
        return "too long"
    if _ODD_CHARS.search(text):
        return "odd characters"
    if private(text):
        return "identifying or secret"
    if mentions(text, guests):
        return "names another player"
    return None


def _by_id(ref: str, letter: str, entries: list):
    m = re.fullmatch(rf"{letter}(\d+)", (ref or "").strip(), re.IGNORECASE)
    k = int(m.group(1)) if m else 0
    return entries[k - 1] if 1 <= k <= len(entries) else None


def parse(raw, picked, known, promises, guests=(), host: str = "Kai") -> Plan:
    """Turns the model's answer into a plan. Raises BadAnswer unless it is exactly the JSON asked
    for; a single entry that breaks a rule is left out (and listed in plan.refused)."""
    text = re.sub(r"<think>.*?</think>", "", str(raw or ""), flags=re.DOTALL).strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    try:
        data = json.loads(fenced.group(1) if fenced else text)
    except ValueError:
        raise BadAnswer("not JSON") from None
    _check_shape(data)

    plan = Plan()
    line = lambda n: picked[n - 1] if 1 <= n <= len(picked) else None   # noqa: E731
    known_texts = {f.get("fact", "").lower() for f in known}
    used: set[int] = set()
    for item in data["facts"]:
        op, label = item["op"], item.get("fact") or item.get("id")
        ex = line(item["line"])
        old = _by_id(item["id"], "K", known) if op != "add" else None
        why = None
        if len(plan.facts) >= MAX_FACTS_RUN:
            why = "over the cap"
        elif ex is None:
            why = "no such line"
        elif private(ex.kai):
            why = "from a line with identifying details"
        elif not statements(ex.kai):
            why = "from a question"
        elif op != "add" and (old is None or id(old) in used):
            why = "no such known fact"
        new = None
        if why is None and op != "retire":
            new = _one_line(item["fact"])
            entry = f"{host}: {new}".lower()
            why = _unfit(new, FACT_CHARS, guests)
            if why is None and not _words(new) & _words(" ".join(statements(ex.kai))):
                why = "not said in that line"
            elif why is None and (entry in known_texts or any(
                    f"{host}: {f['text']}".lower() == entry for f in plan.facts if f["text"])):
                why = "already known"
        if why:
            plan.refused.append(f"fact '{_one_line(label)[:40]}': {why}")
            continue
        if old is not None:
            used.add(id(old))
        plan.facts.append({"op": op, "old": old, "text": new})

    owed = {p.get("text", "").lower() for p in promises}
    new_promises = 0
    for item in data["promises"]:
        if "id" in item:
            old = _by_id(item["id"], "P", promises)
            if old is None or id(old) in used:
                plan.refused.append(f"promise '{item['id'][:10]}': no such open promise")
            elif item["state"] == "done":
                used.add(id(old))
                plan.promises.append({"op": "done", "old": old})
            continue
        if item["state"] != "open":
            continue   # made and kept in the same talk: nothing to carry over
        new, ex = _one_line(item["text"]), line(item["line"])
        why = "over the cap" if new_promises >= MAX_PROMISES_RUN else "no such line" if ex is None else \
            _unfit(new, PROMISE_CHARS, guests)
        if why is None and not _words(new) & (_words(ex.kai) | _words(ex.luna)):
            why = "not said in that line"
        elif why is None and new.lower() in owed:
            why = "already noted"
        if why:
            plan.refused.append(f"promise '{new[:40]}': {why}")
            continue
        owed.add(new.lower())
        new_promises += 1
        plan.promises.append({"op": "add", "text": new})

    for item in data["lessons"]:
        new = _one_line(item)
        why = "over the cap" if len(plan.lessons) >= MAX_LESSONS_RUN else _unfit(new, LESSON_CHARS, guests)
        if why is None and kindness.harsh_lesson(new):
            why = "asks her to be harsher"   # luna/kindness.py
        if why is None and new.lower() in (x.lower() for x in plan.lessons):
            why = "twice"
        if why:
            plan.refused.append(f"lesson '{new[:40]}': {why}")
            continue
        plan.lessons.append(new)

    for n in data["best"]:
        ex = line(n)
        pair = (ex.kai, ex.luna) if ex is not None else None
        if pair is None or pair in plan.best or len(plan.best) >= MAX_BEST or private(ex.kai) or private(ex.luna):
            continue
        plan.best.append(pair)
    return plan


# ── What she keeps: her notes, the log of every change, the day's count ───────

class Notes:
    """Her promises and her lessons to herself (data/luna_reflection.json). Empty = no file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.promises: list[dict] = []
        self.lessons: list[dict] = []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.promises = [p for p in data.get("promises", []) if isinstance(p, dict) and p.get("text")]
            self.lessons = [x for x in data.get("lessons", []) if isinstance(x, dict) and x.get("text")]
        except (OSError, ValueError, AttributeError):
            pass

    def change(self, kind: str, before, after, at=None, back=None) -> tuple[int, list] | None:
        """Same contract as PersistentMemory.change, for `kind` "promise" or "lesson"."""
        items = self.promises if kind == "promise" else self.lessons
        place = swap_entry(items, before, after, at, back)
        if place is None:
            return None
        was, limit = list(items), PROMISES_KEPT if kind == "promise" else LESSONS_KEPT
        while len(items) > limit:
            done = next((k for k, p in enumerate(items) if p.get("state") == "done"), 0)
            del items[done]
        kept = {id(x) for x in items}
        self._save()
        return place, [[k, x] for k, x in enumerate(was) if id(x) not in kept]

    def _save(self):
        try:
            if not self.promises and not self.lessons:
                self.path.unlink(missing_ok=True)
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps({"promises": self.promises, "lessons": self.lessons}, indent=2, ensure_ascii=False)
            self.path.write_bytes(text.encode("utf-8"))
        except OSError:
            pass


class ChangeLog:
    """Append-only: one JSON line per change, with before and after (data/luna_memory_changes.jsonl)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> list[dict]:
        out = []
        try:
            for raw in self.path.read_bytes().decode("utf-8").splitlines():
                try:
                    rec = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(rec, dict) and _is_int(rec.get("n")):
                    out.append(rec)
        except OSError:
            pass
        return out

    def add(self, now: float, **rec) -> dict:
        rec = {"n": max((r["n"] for r in self.read()), default=0) + 1, "ts": int(now), **rec}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "ab") as f:
            f.write((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
        return rec


def describe(rec: dict) -> str:
    before, after, kind = rec.get("before"), rec.get("after"), rec.get("kind")
    if kind == "fact":
        if before and after:
            return f"fact corrected: {before.get('fact')} -> {after.get('fact')}"
        return f"fact added: {after.get('fact')}" if after else f"fact retired: {before.get('fact')}"
    if kind == "promise":
        return f"promise kept: {after.get('text')}" if before else f"promise noted: {after.get('text')}"
    if kind == "lesson":
        return f"lesson noted: {after.get('text')}"
    if kind == "best":
        return f"{len(after or [])} best line(s) saved for training"
    return str(kind)


def note(promises, lessons, creator: str = "Kai", for_creator: bool = True, cap: int = NOTE_CAP) -> str:
    """The note in her prompt: open promises and lessons, the newest first, whole ones only, at most
    `cap` characters. '' when there is nothing."""
    owed = [p["text"].rstrip(".") for p in reversed(promises) if p.get("state") == "open"] if for_creator else []
    # A stored lesson that tells her to be meaner stays on disk but never reaches her (luna/kindness.py)
    learned = [x["text"].rstrip(".") for x in reversed(lessons) if not kindness.harsh_lesson(x["text"])]
    said_p, said_l = [], []

    def render() -> str:
        out = "[CONTEXT#notes]: your own notes from earlier sessions."
        if said_p:
            out += f" You promised {creator}: " + "; ".join(said_p) + "."
        if said_l:
            out += " Your lessons: " + "; ".join(said_l) + "."
        return out

    for k in range(max(len(owed), len(learned))):
        for source, target in ((owed, said_p), (learned, said_l)):
            if k < len(source):
                target.append(source[k])
                if len(render()) > cap:
                    target.pop()
    return render() if said_p or said_l else ""


@dataclass
class Job:
    """One look back, from the request to its answer."""
    why: str
    picked: list
    known: list
    promises: list
    guests: frozenset
    upto: int
    messages: list
    full: dict = field(default_factory=dict)   # a line cut for the request -> the line as it was said


class Reflector:
    def __init__(self, memory: PersistentMemory, data_dir: Path | None = None, clock=time.time,
                 creator: str = "Kai"):
        self.memory, self.clock, self.creator = memory, clock, creator
        self.dir = Path(data_dir) if data_dir else DATA_DIR
        self.notes = Notes(self.dir / "luna_reflection.json")
        self.log = ChangeLog(self.dir / "luna_memory_changes.jsonl")
        self.session = Session()
        self._day_path = self.dir / "luna_reflection_day.json"
        self._spell = 0          # how many chats there had been at the last request
        self._open_until = 0.0   # a request is on its way (no second one beside it)
        self._told_cap = ""      # the day the "used up" line was printed
        self._note = {True: "", False: ""}
        self._refresh()

    # ── the brain's two hooks ──

    def heard(self, user, message, reply):
        """An exchange that was really said (called by the brain once a reply is settled)."""
        self.session.note(user, message, reply, self.clock())

    def note_for(self, user) -> str:
        """Her note for this turn ('' for her own lines)."""
        name = str(user or "").strip()
        if name == "System":
            return ""
        return self._note[prompter.is_host(name, host_name())]

    def _refresh(self):
        self._note = {who: note(self.notes.promises, self.notes.lessons, self.creator, for_creator=who)
                      for who in (True, False)}

    # ── when ──

    def due(self, busy: bool, now: float | None = None) -> bool:
        """The quiet trigger: nobody has talked to her for quiet_s(), there is enough new talk with
        Kai, and no request was made yet in this quiet spell. Never while `busy` (she is speaking or
        thinking, or chat is waiting)."""
        s = self.session
        now = self.clock() if now is None else now
        if busy or s.chats == self._spell or now - s.last_chat < quiet_s():
            return False
        return len(select(s.fresh(), s.names())) >= MIN_EXCHANGES

    def _take_one(self, now: float) -> bool:
        """Counts one request against today's cap (kept on disk, so a restart does not reset it)."""
        day, limit, used = time.strftime("%Y-%m-%d", time.localtime(now)), daily_max(), 0
        try:
            saved = json.loads(self._day_path.read_text(encoding="utf-8"))
            used = int(saved["used"]) if saved.get("day") == day else 0
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        if used >= limit:
            if self._told_cap != day:
                self._told_cap = day
                print(f"[memory] no look back now: today's {limit} are used (LUNA_REFLECT_DAILY_MAX)")
            return False
        try:
            self._day_path.parent.mkdir(parents=True, exist_ok=True)
            self._day_path.write_text(json.dumps({"day": day, "used": used + 1}), encoding="utf-8")
        except OSError:
            return False   # a count that can't be kept is a cap that can't hold
        return True

    def begin(self, why: str = "quiet", guests=()) -> Job | None:
        """Prepares one request, or None when there is too little new talk or today's cap is used.
        The caller makes the model call with job.messages, then finish() or failed()."""
        self.session.add_guests(guests)
        fresh, names = self.session.fresh(), self.session.names()
        picked, now = select(fresh, names), self.clock()
        if len(picked) < MIN_EXCHANGES or now < self._open_until:
            return None
        self._spell = self.session.chats   # one request per quiet spell, whatever comes of it
        if not self._take_one(now):
            return None
        self._open_until = now + 3 * CALL_TIMEOUT_S
        host = host_name()
        known = [f for f in self.memory.facts if not f.get("friend") and prompter.is_host(f.get("user", ""), host)
                 and not mentions(f.get("fact", ""), names)][-KNOWN_FACTS:]
        owed = [p for p in self.notes.promises if p.get("state") == "open"]
        said = {ex.n: ex for ex in fresh}
        return Job(why, picked, known, owed, names, fresh[-1].n, build_messages(picked, known, owed, self.creator),
                   {(ex.kai, ex.luna): (said[ex.n].kai, said[ex.n].luna) for ex in picked})

    def failed(self, job: Job, error) -> str:
        self._open_until = 0.0
        what = "no answer in time" if isinstance(error, TimeoutError) else \
            f"{type(error).__name__}: {_one_line(error)[:60]}"
        return f"[memory] no look back this time ({what}): nothing changed"

    def finish(self, job: Job, raw) -> str:
        """Checks the answer and keeps what is valid. Returns one console line."""
        self._open_until = 0.0
        try:
            plan = parse(raw, job.picked, job.known, job.promises, job.guests, host_name())
            plan.best = [job.full.get(pair, pair) for pair in plan.best]   # for training: the whole line
        except BadAnswer as e:
            return f"[memory] the look back answer was not usable ({e}): nothing changed"
        made = self._apply(plan, job.why)
        self.session.reflected_upto = max(self.session.reflected_upto, job.upto)
        self._refresh()
        if not made:
            return "[memory] looked back at this session: nothing new to keep"

        def count(kind: str, one: str, many: str) -> str:
            k = sum(len(m["after"]) if kind == "best" else 1 for m in made if m["kind"] == kind)
            return f"{k} {one if k == 1 else many}" if k else ""

        parts = [count("fact", "fact", "facts"), count("promise", "promise", "promises"),
                 count("lesson", "lesson", "lessons"), count("best", "best line", "best lines")]
        return (f"[memory] looked back at this session: {', '.join(p for p in parts if p)} "
                f"(#{made[0]['n']}-#{made[-1]['n']}; 'memory' lists them, 'undo <n>' takes one back)")

    def reflect(self, call, why: str = "quiet", guests=()) -> str:
        """begin + one model call + finish, in one go. `call(messages) -> text`. '' = no request made."""
        job = self.begin(why, guests)
        if job is None:
            return ""
        try:
            raw = call(job.messages)
        except Exception as e:   # the chain gave up: nothing changes
            return self.failed(job, e)
        return self.finish(job, raw)

    # ── keeping, and taking back ──

    def _apply(self, plan: Plan, why: str) -> list[dict]:
        now, host, made = self.clock(), host_name(), []

        def logged(kind, before, after, result):
            if result is not None:
                made.append(self.log.add(now, why=why, kind=kind, before=before, after=after,
                                         at=result[0], pushed=result[1]))

        for f in plan.facts:
            old = f["old"]
            if f["op"] == "retire":
                logged("fact", old, None, self.memory.change(old, None))
                continue
            entry = f"{host}: {f['text']}"
            if any(x.get("fact", "").lower() == entry.lower() for x in self.memory.facts):
                continue
            new = ({**old, "fact": entry, "src": "reflection"} if old is not None
                   else {"user": host, "fact": entry, "ts": int(now), "src": "reflection"})
            logged("fact", old, new, self.memory.change(old, new))
        for p in plan.promises:
            if p["op"] == "done":
                new = {**p["old"], "state": "done", "done_ts": int(now)}
                logged("promise", p["old"], new, self.notes.change("promise", p["old"], new))
            else:
                new = {"text": p["text"], "state": "open", "ts": int(now)}
                logged("promise", None, new, self.notes.change("promise", None, new))
        for text in plan.lessons:
            if any(x.get("text", "").lower() == text.lower() for x in self.notes.lessons):
                continue
            new = {"text": text, "ts": int(now)}
            logged("lesson", None, new, self.notes.change("lesson", None, new))
        if plan.best:
            lines = [json.dumps({"ts": int(now), "kai": kai, "luna": luna}, ensure_ascii=False)
                     for kai, luna in plan.best]
            try:
                path = best_file(self.dir)
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "ab") as f:
                    f.write("".join(x + "\n" for x in lines).encode("utf-8"))
                logged("best", None, lines, (0, []))
            except OSError:
                pass
        return made

    def _unsave_best(self, lines: list) -> bool:
        path, block = best_file(self.dir), "".join(x + "\n" for x in lines)
        try:
            text = path.read_bytes().decode("utf-8")
            at = text.rfind(block)
            if at < 0 or (at > 0 and text[at - 1] != "\n"):
                return False
            rest = text[:at] + text[at + len(block):]
            if rest:
                path.write_bytes(rest.encode("utf-8"))
            else:
                path.unlink()
            return True
        except OSError:
            return False

    def undo(self, n: int) -> str:
        """Takes change n back: the entry returns exactly as it was (and what it pushed out with it)."""
        records = self.log.read()
        rec = next((r for r in records if r["n"] == n and r.get("kind") != "undo"), None)
        if rec is None:
            return f"[memory] there is no change #{n} ('memory' lists them)"
        if any(r.get("kind") == "undo" and r.get("of") == n for r in records):
            return f"[memory] change #{n} was already undone"
        kind, before, after = rec["kind"], rec.get("before"), rec.get("after")
        if kind == "best":
            ok = self._unsave_best(after or [])
        elif kind == "fact":
            ok = self.memory.change(after, before, rec.get("at"), rec.get("pushed")) is not None
        else:
            ok = self.notes.change(kind, after, before, rec.get("at"), rec.get("pushed")) is not None
        if not ok:
            return f"[memory] change #{n} can't be undone: that entry has changed since"
        self.log.add(self.clock(), kind="undo", of=n)
        self._refresh()
        return f"[memory] undone #{n} ({describe(rec)})"

    def recent(self, limit: int = 10) -> str:
        records = self.log.read()
        undone = {r.get("of") for r in records if r.get("kind") == "undo"}
        shown = [r for r in records if r.get("kind") != "undo"][-limit:]
        if not shown:
            return "[memory] nothing changed by a look back yet"
        rows = [f"  #{r['n']} {time.strftime('%d %b %H:%M', time.localtime(r.get('ts', 0)))}  {describe(r)}"
                + ("  (undone)" if r["n"] in undone else "") for r in shown]
        return "\n".join(["[memory] her last changes ('undo <n>' takes one back):", *rows])


def make(memory, **kw) -> Reflector | None:
    """Her reflector, or None when LUNA_REFLECT is off (then nothing here runs)."""
    return Reflector(memory, **kw) if enabled() else None
