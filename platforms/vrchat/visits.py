"""
She recognises a returning friend: "You have met Mika 3 times before, last 2 days ago in Fish Bowl".

What is stored, in data/luna_visits.json, per player and nothing more:

    name     the display name VRChat shows (no user id)
    first    the date they first met
    last     when they were last together (date and time to the minute: the 6 hour rule needs it)
    visits   how many times they have met
    world    the name of the world they were last in together

Never anything they said, never anything about their voice. Kai and Luna herself are never in it. At
most CAP names; the least recently seen go first.

One visit = one sitting: a join counts as a new visit only when they were last together more than
SITTING_S (6 hours) ago. "Together" lasts until they leave or she changes worlds, so an evening of
hopping worlds with the same people is one visit, however long it was.

It adds no greeting. Where a join is greeted anyway (vrchat_luna.on_vrc_event: one greeting per 25 s, so
one at most for a full room she walks into) the prompt for that greeting gets one short fact, from the
second visit on and once per sitting. The count, the time and the world come from here, never from
the model.

Forgetting: "Luna, forget me" erases whoever said it (she confirms in one line), and so does
`forget <name>` in her console. They are not written down again until her brain restarts; after that they
are new to her. A voice she cannot put a name to erases nobody: she says how to ask in the chat box.
This is separate from the "Friend ..." entries in her long-term memory (dataset_retriever.py,
remember_friend): nothing here reads or changes those.

VRCHAT_VISITS=false   off: the file is neither read nor written, and joins, "forget me" and her console
                      work as they did before.

The store is pure: file and clock are passed in. Everything runs on the event loop's thread.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from platforms.vrchat.crowd import speaker_kind
from platforms.vrchat.flags import env_flag
from platforms.vrchat.people import call_name

log = logging.getLogger("luna.vrchat.visits")

PATH = Path(__file__).resolve().parents[2] / "data" / "luna_visits.json"
SITTING_S = 6 * 3600.0
CAP = 500
_REFRESH_S = 300.0               # a goodbye this soon after "last" is not worth a write
_NO_WORLD = "VRChat World"       # world_watcher's placeholder until her log names one
_OTHER_KAI = " (a different player)"   # reply_wording.not_host marks a stranger with Kai's nickname

_ASK = (r"(?:(?:luna|hey|hi|ok|okay|please|just|now|so|and|but|no|um|uh)\s+)*"
        r"(?:(?:can|could|would) you\s+|i (?:want|need|would like) you to\s+|i'?d like you to\s+|you (?:can|should|have to)\s+)?"
        r"(?:(?:please|just|now)\s+)*")
_END = r"(?:\s+(?:please|now|luna|ok|okay|thanks|thank you|completely|forever))*"
_FORGET = re.compile(
    rf"{_ASK}(?:forget (?:me|(?:that )?(?:you (?:ever )?|you'?ve (?:ever )?|we (?:ever )?)met(?: me)?)|stop remembering me|"
    rf"(?:erase|delete|remove) me from your memory){_END}")
_FORGET_ABOUT = re.compile(rf"{_ASK}forget about me{_END}")     # "forget about me, what about you?" is not a request
# What Kai may type to her that starts with "forget" and is not a name
_NOT_A_NAME = frozenset("it that this them him her me us about what whatever everything all the my your i you how to".split())


def asks_to_be_forgotten(text: str) -> bool:
    """Someone tells her to forget THEM ("Luna, forget me"), not "don't forget me" or "forget it"."""
    clauses = [" ".join(c.split()) for c in re.split(r"[.,;:!?]+", (text or "").lower().replace("’", "'"))]
    clauses = [c for c in clauses if c]
    return (any(_FORGET.fullmatch(c) for c in clauses)
            or bool(_FORGET_ABOUT.fullmatch(" ".join(clauses))))


def ago(then: datetime, now: datetime) -> str:
    days = (now.date() - then.date()).days
    if days <= 0:
        return "earlier today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    return f"{days // 7} weeks ago" if days < 60 else f"{days // 30} months ago"


def _clean(text: str, limit: int = 60) -> str:
    """Other people choose these names: one short line, no brackets that could close the note."""
    return " ".join(re.sub(r"[\[\]{}<>\"\x00-\x1f]", " ", text or "").split())[:limit].strip()


def _key(name: str) -> str:
    return (name or "").strip().casefold()


def _row(raw) -> dict | None:
    """A saved entry, or None if it is not one."""
    try:
        name, world, count = raw["name"], raw["world"], raw["visits"]
        date.fromisoformat(raw["first"])
        if datetime.fromisoformat(raw["last"]).tzinfo is not None:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    if not (isinstance(name, str) and name.strip() and isinstance(world, str) and type(count) is int and count > 0):
        return None
    return {"name": name, "first": raw["first"], "last": raw["last"], "visits": count, "world": world}


class Visits:
    def __init__(self, path: Path = PATH, clock=time.time, cap: int = CAP, say=print):
        self.path, self.clock, self.cap, self.say = Path(path), clock, cap, say
        self.people: dict[str, dict] = {}
        self._here: set[str] = set()                                # joined, not gone yet
        self._facts: dict[str, tuple[int, datetime, str]] = {}      # this sitting's fact, until she has used it
        self._let_go: set[str] = set()                              # asked to be forgotten (never saved)
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rows = []
        for row in map(_row, rows if isinstance(rows, list) else []):
            if row:
                self.people[_key(row["name"])] = row

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.clock())

    def _save(self) -> bool:
        if len(self.people) > self.cap:
            newest = sorted(self.people, key=lambda k: self.people[k]["last"], reverse=True)[:self.cap]
            self.people = {k: p for k, p in self.people.items() if k in newest}
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(list(self.people.values()), indent=1, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)      # a crash half way never leaves half a file
            return True
        except OSError as e:
            log.warning("could not save %s: %s", self.path.name, e)
            tmp.unlink(missing_ok=True)
            return False

    def join(self, name: str, world: str) -> None:
        key, now = _key(name), self._now()
        if not key or key in self._let_go:
            return
        world = "" if world == _NO_WORLD else _clean(world)
        self._here.add(key)
        p = self.people.get(key)
        if p is None:
            p = self.people[key] = {"name": name.strip(), "first": now.date().isoformat(), "last": "",
                                    "visits": 1, "world": world}
        else:
            last = datetime.fromisoformat(p["last"])
            if (now - last).total_seconds() > SITTING_S:
                self._facts[key] = (p["visits"], last, p["world"])
                p["visits"] += 1
                p["world"] = world
            p["world"] = world or p["world"]
        p["last"] = now.isoformat(timespec="minutes")
        self._save()

    def gone(self, names) -> None:
        """They left, or she did: they were together until now."""
        now, changed = self._now(), False
        for key in map(_key, names):
            p = self.people.get(key) if key in self._here else None
            self._here.discard(key)
            if p and (now - datetime.fromisoformat(p["last"])).total_seconds() >= _REFRESH_S:
                p["last"], changed = now.isoformat(timespec="minutes"), True
        if changed:
            self._save()

    def fact(self, name: str) -> str:
        """The one line for her greeting; "" for someone new, or when she had it already this sitting."""
        found = self._facts.pop(_key(name), None)
        if found is None:
            return ""
        count, last, world = found
        times = "once" if count == 1 else f"{count} times"
        return (f"You have met {_clean(call_name(name))} {times} before, {'last ' if count > 1 else ''}"
                f"{ago(last, self._now())}{f' in {world}' if world else ''}: a warm hint is enough, no counting out loud.")

    def find(self, name: str) -> list[str]:
        """Keys for a name as someone would write it: exact, else without the account tag ("sea biscuit")."""
        key = _key(name)
        if key in self.people:
            return [key]
        return [k for k, p in self.people.items() if key and _key(call_name(p["name"])) == key]

    def forget(self, key: str) -> bool:
        """Erases one person and does not write them down again this run. False: the file could not be changed."""
        self._let_go.add(key)
        self._facts.pop(key, None)
        self._here.discard(key)
        return self.people.pop(key, None) is None or self._save()


# ── the few places that call it (vrchat_luna.py) ──────────────────────────────

def make(world, path: Path = PATH, clock=time.time) -> Visits | None:
    if not env_flag("VRCHAT_VISITS", True):
        return None
    store = Visits(path, clock)
    world.on_gone = store.gone
    return store


def joined(luna, name: str) -> None:
    """A player joined her (or was there when she came in). Counts, says nothing."""
    v, world = getattr(luna, "visits", None), luna.world
    if v is None or world.wrong_account():
        return
    own = _key(world.luna_account)
    if own in v.people and world.is_self(own):
        v.forget(own)                                 # stored before her log said that this is her
    if not world.is_self(name) and not world.is_host_player(name):
        v.join(name, world.snapshot()["world"])


def fact(luna, name: str) -> str:
    """What to add to the greeting's prompt ("" = nothing), with the space before it."""
    v = getattr(luna, "visits", None)
    line = v.fact(name) if v is not None else ""
    return f" {line}" if line else ""


def heard(luna, ev):
    """Every event on its way into her queue. "Forget me" is done here, at once, and what she then answers is
    that it is done (so the model cannot promise something else). Anything else passes unchanged."""
    v = getattr(luna, "visits", None)
    if v is None or ev.kind != "chat" or not asks_to_be_forgotten(ev.text):
        return ev
    if luna.world.is_host_account(ev.user) or luna.world.is_self(ev.user):
        return ev
    name = ev.user.removesuffix(_OTHER_KAI)
    keys = v.find(name) or [_key(name)]
    if speaker_kind(ev.user) != "name" or len(keys) > 1:
        note = ("Someone asked you to forget them, but you can't tell who said it, so nothing is deleted yet. Say in one "
                "short, kind line that they should type \"forget me\" in their chat box in front of you.")
    elif v.forget(keys[0]):
        v.say(f"[visits] {name} asked to be forgotten: erased")
        note = (f"{_clean(call_name(name))} asked you to forget them. It is done: your note of when and how often you met "
                "is erased. Say so in one short, kind line, and don't claim more than that.")
    else:
        v.say(f"[visits] {name} asked to be forgotten, but the file could not be changed: {v.path}")
        note = (f"{_clean(call_name(name))} asked you to forget them, but saving that just failed. Say in one short, kind "
                "line that it didn't work yet and Kai will sort it out.")
    return replace(ev, kind="prompt", user="", text=f"[System: {note}]", tag="luna (forget)")


def console(luna, text: str) -> bool:
    """`forget <name>` in her console. True = it was that command (it must not reach her as chat)."""
    v = getattr(luna, "visits", None)
    word, _, name = (text or "").strip().partition(" ")
    if v is None or word.lower() != "forget":
        return False
    name = name.strip().strip("\"'")
    keys = v.find(name)
    if not name:
        v.say("[visits] forget who? forget <name>")
    elif len(keys) > 1:
        v.say(f"[visits] which one? {', '.join(v.people[k]['name'] for k in keys)}")
    elif keys:
        shown = v.people[keys[0]]["name"]
        v.say(f"[visits] forgot {shown}" if v.forget(keys[0]) else f"[visits] could not change {v.path}")
    elif name.lower().split()[0] in _NOT_A_NAME:
        return False
    else:
        v.say(f"[visits] nobody called {name} is stored")
    return True
