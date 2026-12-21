"""
Staying calm in a crowd: when to answer, when to just listen.

Alone with one other player Luna answers nearly everything she hears, which is right. In a group
that same habit made her reply to every "you" and every question in the room. With 2 or more other
players around, this module decides for each line she overhears:

  * Said to her -> she answers (her name; the answer to a question she just asked; a follow-up from
    the person she is mid-conversation with; a direct line when the speaker is right in front of
    her or the room was quiet).
  * Everything else -> she stays quiet but REMEMBERS it. The next time she does speak, the lines
    she overheard ride along as a short [Room: ...] note, so she knows what the group was talking
    about without an extra AI call per line.
  * After a long stretch of only listening she may chime in once, so she never goes silent for good.
  * One reply per lull: a "maybe" line that had to wait is dropped if she already spoke meanwhile.
  * In a group she waits for a longer quiet gap before talking, and keeps the reply to one sentence.

With one other player (or with this off) the old rules run unchanged (`Crowd.hear` with size "pair").

VRCHAT_CROWD=false           -> off, old behaviour everywhere.
VRCHAT_CROWD_CONTEXT=false   -> no [Room: ...] note (she still stays quiet for side talk).
VRCHAT_CROWD_MIN=2           -> other players needed before group mode starts.
Pure logic: the clock is passed in; safe to call from the listener thread and the event loop.
"""
from __future__ import annotations

import os
import random
import re
import threading
from collections import deque
from dataclasses import dataclass
from platforms.vrchat import turn_taking
from platforms.vrchat.flags import env_flag

UNKNOWN = "Someone nearby"

BUFFER_LINES = 12          # overheard lines kept
BUFFER_S = 90.0            # ...and for how long
CONTEXT_LINES = 6          # most that ride along with one reply
CONTEXT_LINE_CHARS = 90
CONTEXT_CHARS = 420
ANSWER_SLOT_S = 12.0       # after she asks something, the next line is the answer
PARTNER_S = 20.0           # she counts as mid-conversation with someone this long after replying
PARTNER_CLOSE_S = 8.0      # a line this soon after her reply is very likely the follow-up
PARTNER_ONLY_S = 10.0      # while this fresh, other known people must say her name to cut in
UNSURE_ANSWER_S = 6.0      # can't tell who is answering her question: only a quick reply counts
MAX_SOFT_CHAIN = 2         # "probably for her" replies in a row before she needs a clear sign again
SOFT_REASONS = frozenset({"follow-up", "partner?", "answer?", "chime"})
QUIET_BEFORE_S = 8.0       # "the room was quiet": nobody else spoke in this long
REPEAT_S = 15.0            # someone repeating a line she ignored wants an answer
BUSY_BLOCK = 0.8           # voices this much of the last 10 s: only her name gets through
CHIME_S = {"group": 25.0, "crowd": 45.0}   # listening this long -> she may join in once
IDLE_S = {"group": 20.0, "crowd": 30.0}    # room silence needed before she talks to herself
# Gap she waits for before replying. One-on-one uses the turn-taking values (one place to tune them)
QUIET_S = {"pair": turn_taking.QUIET_S, "group": 1.1, "crowd": 1.4}
MAX_WAIT_S = {"pair": turn_taking.MAX_WAIT_S, "group": 5.0, "crowd": 6.0}

_WORDS_RE = re.compile(r"[a-z0-9']+")
_DIRECT_WORDS = frozenset("you your you're youre yours yourself".split())
_COMMANDS = frozenset("follow dance wave come look stop".split())
# Player names made of everyday words ("The Cat", "You Know Who") must not make every line "theirs"
_COMMON_WORDS = frozenset(
    "the you your and for are not but was with this that what who know just all one can out get how "
    "its yes hey her his him she they them our have has had did does will would could should there "
    "here now then than when where why too very really like good bad big new old man guy boy girl "
    "cat dog fox wolf bear mom dad bro sis dude lol yeah nope okay cool nice love hate time day night "
    "game play world friend people someone anyone everyone nobody thing stuff want need come look".split())
_LEGACY_WORDS = ("you", "your", "you're", "hello", "hi", "hey", "follow", "dance", "wave")


def _flag(name: str) -> bool:
    return env_flag(name)


def enabled() -> bool:
    return _flag("VRCHAT_CROWD")


def context_enabled() -> bool:
    return _flag("VRCHAT_CROWD_CONTEXT")


def min_others() -> int:
    try:
        return max(2, int(os.getenv("VRCHAT_CROWD_MIN", "2") or 2))
    except ValueError:
        return 2


def sole(names) -> str | None:
    """The one name in `names`, or None when there are none or several ("it can only be them")."""
    names = list(names)
    return names[0] if len(names) == 1 else None


def _words(text: str) -> list[str]:
    return _WORDS_RE.findall((text or "").lower())


def speaker_kind(speaker: str | None) -> str:
    """'name' (a known player), 'anon' (a voice she can tell apart but not name), or 'unknown'."""
    s = (speaker or "").strip()
    if not s or s.lower() == UNKNOWN.lower():
        return "unknown"
    if s.lower().startswith(UNKNOWN.lower()):
        return "anon" if "(voice " in s.lower() else "unknown"
    return "name"


def short_name(speaker: str | None) -> str:
    """How a speaker is written in the room note: their name, 'Voice A', or 'Someone'."""
    kind = speaker_kind(speaker)
    if kind == "name":
        return str(speaker).strip()
    if kind == "anon":
        m = re.search(r"[(]voice ([^)]+)[)]", str(speaker), re.IGNORECASE)
        return f"Voice {m.group(1).strip()}" if m else "Someone"
    return "Someone"


def room_size(n_others: int, busy: float = 0.0) -> str:
    """'pair' (old rules), 'group', or 'crowd'. n_others = players besides Luna and her owner."""
    if not enabled() or n_others < min_others():
        return "pair"
    if n_others >= 5 or (n_others >= 3 and busy >= 0.6):
        return "crowd"
    return "group"


def is_direct(text: str) -> bool:
    """Sounds like it is said TO someone: a question, 'you', or a command she knows."""
    words = _words(text)
    return "?" in (text or "") or any(w in _DIRECT_WORDS or w in _COMMANDS for w in words)


def mentions_other(text: str, players) -> bool:
    """Names another player in the room ("Mika, what do you think?"): it's for them, not her."""
    words = set(_words(text))
    for p in players or ():
        for part in _words(p):
            if len(part) >= 3 and part not in _COMMON_WORDS and part in words:
                return True
    return False


def quiet_s(size: str) -> float:
    return QUIET_S.get(size, QUIET_S["pair"])


def max_wait_s(size: str) -> float:
    return MAX_WAIT_S.get(size, MAX_WAIT_S["pair"])


@dataclass(frozen=True)
class Decision:
    speak: bool
    reason: str
    hard: bool = False   # hard = certainly for her: answered even if it had to wait its turn


SIDE_CHAT_S = 8.0   # another player spoke this recently -> Kai is probably answering them


def side_chat_enabled() -> bool:
    return _flag("VRCHAT_SIDE_CHAT")


def mic_for_luna(text: str, called_luna: bool, players, other_spoke_ago_s: float,
                 luna_spoke_ago_s: float) -> Decision:
    """
    Is this line from Kai's microphone meant for Luna, or is he talking with his friends?
    (His mic used to be answered every time, so she cut into every side conversation.)
      - nobody else in the room, or he says her name -> for her
      - he names another player in the room -> for them
      - another player spoke in the last few seconds, more recently than she did -> he is
        answering them
    `players` = the other players in the room (not Kai, not Luna). Off: VRCHAT_SIDE_CHAT=false.
    """
    if called_luna:
        return Decision(True, "named", True)
    if not side_chat_enabled() or not players:
        return Decision(True, "one on one", True)
    if mentions_other(text, players):
        return Decision(False, "said to another player")
    if other_spoke_ago_s < SIDE_CHAT_S and other_spoke_ago_s < luna_spoke_ago_s:
        return Decision(False, "answering another player")
    return Decision(True, "addressed", True)


def _pair_decide(text: str, called_luna: bool, since_spoke: float, rng=random.random) -> Decision:
    """The one-on-one rules, exactly as they were before group mode existed (Crowd.hear, size "pair")."""
    words = (text or "").lower().strip().split()
    addressed = called_luna or ("?" in (text or "")) or any(w in words for w in _LEGACY_WORDS)
    if not called_luna and len(words) < 3:
        return Decision(False, "too short to answer")
    if not addressed:
        if since_spoke < 15.0 or rng() > 0.25:
            return Decision(False, "overheard, not said to her")
        return Decision(True, "chime", False)
    return Decision(True, "named" if called_luna else "addressed", True)


def _same_line(a: set, b: set) -> bool:
    small = min(len(a), len(b))
    return small >= 3 and len(a & b) / small >= 0.6


class Crowd:
    """What she has overheard, who she is talking with, and whether a new line is hers to answer."""

    def __init__(self):
        self._lock = threading.Lock()
        self._lines: deque = deque(maxlen=BUFFER_LINES)   # (ts, speaker, text, to_her)
        self._dropped: deque = deque(maxlen=8)            # (ts, words, speaker) of direct lines she let pass
        self.partner: str | None = None
        self.partner_ts = 0.0
        self.last_reply_ts = 0.0
        self._asked: tuple[float, str] | None = None      # (when, who she asked); one line may claim it
        self._overheard_since_reply = 0
        self._listening_since: float | None = None        # start of the current stretch of only listening
        self._soft_chain = 0                              # "probably for her" replies in a row

    # -- listening --

    def note(self, speaker: str, text: str, now: float):
        """A line that was not for her (Kai talking with his friends): remembered as room talk only."""
        with self._lock:
            self._lines.append((now, speaker, text, False))

    def hear(self, speaker: str, text: str, now: float, *, named: bool, size: str,
             players=(), busy: float = 0.0, near: bool = False,
             since_spoke: float = 0.0, rng=random.random) -> Decision:
        """One line heard in the room; the Decision says whether she answers.
        One-on-one (size "pair", or VRCHAT_CROWD=false): the old rules, and nothing is remembered.
        `since_spoke` = seconds since she last spoke. In a group the line is always remembered."""
        if size == "pair":
            return _pair_decide(text, named, since_spoke, rng)
        with self._lock:
            d = self._decide(speaker, text, now, named, size, players, busy, near)
            self._lines.append((now, speaker, text, d.speak))
            if d.speak:
                if d.reason in ("answer", "answer?"):
                    self._asked = None
                elif d.reason == "repeated":
                    self._dropped.clear()
            else:
                if is_direct(text):
                    self._dropped.append((now, set(_words(text)), speaker))
                self._overheard_since_reply += 1
                if self._listening_since is None:
                    self._listening_since = now
            return d

    def _decide(self, speaker, text, now, named, size, players, busy, near) -> Decision:
        words = _words(text)
        kind = speaker_kind(speaker)
        if named:
            return Decision(True, "named", True)
        others = [p for p in players or () if p != speaker]
        if mentions_other(text, others):
            return Decision(False, "said to someone else")
        blocked = busy >= BUSY_BLOCK
        # A run of "probably for her" replies must not feed itself: after two she needs a clear sign
        soft_ok = (self._soft_chain if now - self.last_reply_ts < PARTNER_S else 0) < MAX_SOFT_CHAIN
        if self._asked is not None and now - self._asked[0] <= ANSWER_SLOT_S:
            if kind != "unknown" and speaker_kind(self._asked[1]) != "unknown":
                if speaker == self._asked[1]:
                    return Decision(True, "answer", True)
            elif now - self._asked[0] <= UNSURE_ANSWER_S and soft_ok and not blocked:
                return Decision(True, "answer?", False)   # can't tell who: a quick reply is probably it
        if len(words) < 3:
            return Decision(False, "too short to answer")
        direct = is_direct(text)
        wordset = set(words)
        if direct and any(now - ts <= REPEAT_S and _same_line(wordset, ws)
                          and (who == speaker or kind == "unknown" or speaker_kind(who) == "unknown")
                          for ts, ws, who in self._dropped):
            return Decision(True, "repeated", False)   # asked again: they do want an answer
        since_reply = now - self.partner_ts
        if not blocked and self.partner is not None and since_reply < PARTNER_S:
            if kind != "unknown" and speaker_kind(self.partner) != "unknown":
                if speaker == self.partner:
                    if direct:
                        return Decision(True, "partner", False)
                    if since_reply < PARTNER_CLOSE_S and soft_ok:
                        return Decision(True, "follow-up", False)
                elif since_reply < PARTNER_ONLY_S:
                    return Decision(False, "she's talking with someone else")
            elif direct and since_reply < PARTNER_CLOSE_S and soft_ok:
                return Decision(True, "partner?", False)  # can't tell voices apart: timing decides
        if direct and not blocked:
            # Someone is nearly always standing in front of her in a crowd, so "near" only counts
            # when the room isn't mid-chatter: at most one other line in the last few seconds.
            recent = sum(1 for ts, s, _t, _h in self._lines
                         if now - ts < QUIET_BEFORE_S and (kind == "unknown" or s != speaker))
            if recent == 0 or (near and recent <= 1):
                return Decision(True, "direct", False)
        chime_after = CHIME_S.get(size, CHIME_S["group"])
        if (len(words) >= 4 and self._overheard_since_reply >= 3 and self._listening_since is not None
                and now - self._listening_since >= chime_after):
            return Decision(True, "chime", False)
        return Decision(False, "room too busy" if blocked else "overheard, not said to her")

    # -- her own turns --

    def replied(self, user: str | None, now: float, asked: bool = False, world: bool = True,
                why: str = "") -> None:
        """She just finished speaking. user = who she answered (None = a line of her own).
        asked = it ended in a question. world = they were heard in the room (not her owner's mic or
        a chat bubble). why = the Decision reason that led to this reply: joining in uninvited
        ("chime") doesn't make anyone her conversation partner."""
        with self._lock:
            self.last_reply_ts = now
            self.partner, self.partner_ts = (None if why == "chime" else user), now
            self._soft_chain = self._soft_chain + 1 if why in SOFT_REASONS else 0
            self._asked = (now, user or UNKNOWN) if (asked and world) else None
            self._overheard_since_reply = 0
            self._listening_since = now

    def still_wanted(self, hard: bool, heard_ts: float, still_talking: bool, size: str) -> bool:
        """A line reaches the front of the queue: is a reply still right? (One reply per lull.)
        still_talking = she waited her longest and people are STILL talking."""
        if hard or size == "pair":
            return True
        with self._lock:
            if self.last_reply_ts > heard_ts:
                return False      # she already spoke since: that reply covered the moment
        return not still_talking  # a "maybe" line isn't worth cutting in for

    def turn_context(self, user: str, now: float, size: str, n_people: int = 0) -> str:
        """Short note for the brain to read with this turn (never stored in memory): what was said
        around her since she last spoke, and how to answer in a group. '' when not in a group."""
        if size == "pair":
            return ""
        parts: list[str] = []
        if context_enabled():
            with self._lock:
                recent = [(s, t) for ts, s, t, to_her in self._lines
                          if not to_her and ts > self.last_reply_ts and now - ts <= BUFFER_S]
            said, total = [], 0
            for speaker, text in recent[-CONTEXT_LINES:]:
                line = f'{short_name(speaker)}: "{text.strip()[:CONTEXT_LINE_CHARS]}"'
                if total + len(line) > CONTEXT_CHARS:
                    break
                said.append(line)
                total += len(line)
            if said:
                parts.append("[Room: others nearby were talking to each other, NOT to you (background "
                             "only, don't answer these): " + " | ".join(said) + "]")
        count = f"{n_people} people" if n_people else "several people"
        if speaker_kind(user) == "name":
            parts.append(f"[Group chat, {count} here. Answer {user} only, in ONE short sentence. "
                         f"Say their name if it makes clear who you're answering.]")
        else:
            parts.append(f"[Group chat, {count} here. You can't tell who said this, so don't use a "
                         f"name. Answer in ONE short sentence.]")
        return "\n".join(parts)

    def idle_ok(self, now: float, last_voice_ts: float, size: str, busy: float = 0.0) -> bool:
        """May she start talking on her own? In a group only once the room has been quiet a while.
        Sound nearly non-stop (a music world) says nothing about people talking: then it's allowed."""
        if size == "pair" or busy >= BUSY_BLOCK:
            return True
        return now - last_voice_ts >= IDLE_S.get(size, IDLE_S["group"])


# Used when group mode is off (VRCHAT_CROWD=false): the room size is then always "pair", so this
# only ever applies the one-on-one rules and never remembers anything.
ONE_ON_ONE = Crowd()
