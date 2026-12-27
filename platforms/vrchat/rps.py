"""
Rock-paper-scissors, thrown with her real hand. One of her mini-games (games.py).

    "rock paper scissors" / "play rps"      starts it, best of three, with whoever asked
    "rock" / "I had paper" / "mine was scissors"    their throw, said out loud
    "stop" / "stop the game" / "I'm done"   ends it at once
    "rematch" / "one more game"             another one, within a minute of the last

A round: her pick is drawn and locked, she counts down with her fist up, shows her throw (fist, open hand
or peace sign) and says it, and asks what they threw. Their answer brings the verdict, the score and the
next countdown in one go. Those lines are fixed text from here, so no model is asked and nothing can tell
the pick early, change it or miscount. Only the last line of a match is worded by the brain, from a [Game: ...]
note with the facts, as in the other games.

Ordinary talk comes first: a line that is no throw is answered as always, and the second one ends the
game. So does WAIT_S without a word from the other player.

Her hand: the "rps_..." body moves in osc.py / vr_tracker.py (VR mode raises it) with the finger shapes from
the avatar file, "hands" > "throws". They are not tags the brain can write. In Desktop mode nothing can raise
her arm: her fingers take the shape at her side, and she says her throw as she does in VR.

VRCHAT_RPS=false    this game is off and the others are as they were (VRCHAT_GAMES=false: all of them)
Tests: tests/test_vrchat_rps.py. The dice are GameManager's.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from platforms.vrchat import crowd, quiet_mode
from platforms.vrchat.flags import env_flag

THROWS = ("rock", "paper", "scissors")
BEATS = {"rock": ("scissors", "smashes"), "paper": ("rock", "covers"), "scissors": ("paper", "cut")}   # -> (loser, how)
BEST_OF = 3
WAIT_S = 60.0            # nothing from the other player for this long: the game is over
STRAYS = 2               # this many lines about something else: they have moved on
REMATCH_S = 60.0         # "one more!" counts for this long after a match
REDO_S = 30.0            # a reply dropped before her first sound comes back within this (reply_guard.py)
SPOKEN = object()        # turn(): she has already said everything there is to say

_THREE = r"(?:rock|paper|scissors?)"
_CHANT = re.compile(rf"\b{_THREE}\W+(?:and\W+|or\W+)?{_THREE}\W+(?:and\W+|or\W+)?{_THREE}\b(?:\W+(?:says\W+)?shoot\b)?", re.I)
_RPS = re.compile(r"\br\.?\s?p\.?\s?s\b", re.I)
_WANTS = re.compile(r"\b(play|do|let'?s|wanna|want to|can we|could we|shall we|how about|game of|round of|up for|down for|"
                    r"challenge|start|try|again|rematch)\b", re.I)
_NOT_NOW = re.compile(r"\b(don'?t|do not|didn'?t|not|never|no more|stop|quit|hate|used to|yesterday|last (?:night|time|week)|"
                      r"when i|how (?:to|do)|who|rules)\b", re.I)
_REMATCH = re.compile(r"\b(rematch|play again|(?:one|1) more (?:game|round|time)|go again)\b|^\W*(?:again|one more)\W*$", re.I)
_STOP = re.compile(r"\b(?:stop|end|quit|no more)\b.*\b(?:game|playing|rock|rps|scissors)\b|\bi give up\b|\bnever ?mind\b|"
                   r"\b(?:don'?t|do not) (?:want to|wanna) play\b|"
                   r"\b(?:i'?m|i am|we'?re|we are) done(?: (?:playing|with (?:this|it|the game)))?\W*(?:luna\W*)?$", re.I)
_STOP_WORDS = frozenset("stop quit enough".split())
_STOP_FILL = frozenset("it that that's thats this now please the game over okay ok luna no wait hey let's lets just".split())
_ASK_FILL = frozenset("luna hey hi ok okay yeah yes yep sure um uh oh please me you and now with us then best of three "
                      "a the game one more time".split())
# Words around a throw that leave it a throw: "uh, I went with paper this time"
_THROW_FILL = frozenset(
    "i i've i'd i'm mine mine's my throw pick was is it it's its the a an uh um oh ah ok okay yeah yep yes no nope wait "
    "well then luna haha ha hehe lol dang damn nooo hey hmm got had have did threw thrown chose choose picked went going "
    "go played with said say shoot this time again too also just actually think guess myself for me god".split())
_CLAUSE = re.compile(r"[^.,!?;:\n]+[.,!?;:]*")
_JOINS = re.compile(r"\b(?:and|but|so|because|cause|cuz|then)\b", re.I)
_CLAIM = re.compile(
    rf"\b(?:i|i've|mine|my (?:throw|pick|hand))\s+(?:just |actually |totally )?(?:had|have|got|threw|throw|chose|picked|played|did|"
    rf"said|was|is|went)\s+(?:with |the |a )?({_THREE}|rocks|papers)(?=\s*$|\s*[.,!?]|\s+(?:you|lol|haha|too|again|this|luna)\b)", re.I)
_WORD = re.compile(r"[a-z0-9']+")


def enabled() -> bool:
    return env_flag("VRCHAT_GAMES") and env_flag("VRCHAT_RPS", True)


# ── What they said ─────────────────────────────────────────────────────────

def _words(text: str) -> list[str]:
    return _WORD.findall((text or "").lower().replace("\u2019", "'"))


def _throw(word: str) -> str | None:
    return {"rock": "rock", "rocks": "rock", "paper": "paper", "papers": "paper",
            "scissor": "scissors", "scissors": "scissors"}.get(word.lower())


def _named(text: str) -> re.Match | None:
    """The game's name in a line: all three throws in a row, in any order, or "RPS"."""
    for m in _CHANT.finditer(text or ""):
        if {_throw(w) for w in _words(m.group())} >= set(THROWS):
            return m
    return _RPS.search(text or "")


def wants_match(text: str) -> bool:
    """They ask to play: the name alone, or the name with "let's play", "wanna", "again" ..."""
    text = re.sub(r"\bwhy (?:don'?t (?:we|you)|not)\b", "let's", (text or "").replace("\u2019", "'"), flags=re.I)
    name = _named(text)
    if name is None:
        return False
    rest = f"{text[:name.start()]} {text[name.end():]}"
    if _NOT_NOW.search(rest):
        return False
    return not set(_words(rest)) - _ASK_FILL or bool(_WANTS.search(rest))


def wants_stop(text: str) -> bool:
    words = set(_words(text))
    return bool(_STOP.search((text or "").replace("\u2019", "'"))) or (
        bool(words & _STOP_WORDS) and not words - _STOP_WORDS - _STOP_FILL)


def hear_throw(text: str) -> str | None:
    """The throw someone says they made, or None. The last one counts ("rock... no, paper")."""
    said = (text or "").replace("\u2019", "'")
    name = _named(said)
    if name is not None:
        said = f"{said[:name.start()]} . {said[name.end():]}"      # they chanted along: what comes after it counts
    heard = None
    for piece in _CLAUSE.findall(said):
        for clause in _JOINS.split(piece):
            words = _words(clause)
            throws = {t for t in map(_throw, words) if t}
            if not throws:
                continue
            asks = piece.rstrip().endswith("?") and set(words[:2]) & {"is", "was", "did", "have"}
            others = [w for w in words if not _throw(w)]
            claim = _CLAIM.search(clause)
            if len(throws) == 1 and not asks and all(w in _THROW_FILL for w in others):
                heard = throws.pop()
            elif claim is not None:
                heard = _throw(claim.group(1))
    return heard


def unecho(words: set[str]) -> set[str]:
    """What a sentence of hers leaves behind for her echo check. One that offers this game by name must not
    make her deaf to "let's play rock paper scissors" (three of its five words would be hers)."""
    left = words - set(THROWS)
    return left if len(words - left) == 3 and len(left) >= 3 and enabled() else words


# ── The match ──────────────────────────────────────────────────────────────

def judge(hers: str, theirs: str) -> int:
    """1 = her throw wins, -1 = theirs does, 0 = the same."""
    return 0 if hers == theirs else 1 if BEATS[hers][0] == theirs else -1


@dataclass
class Match:
    player: str
    pick: str = ""             # her throw this round, drawn before the countdown; never said before the reveal
    hers: int = 0
    theirs: int = 0
    strays: int = 0            # lines about something else since their last throw
    last_ts: float = 0.0
    stopping: bool = False     # they said stop during the countdown: that line is next in the queue

    def won(self) -> int:
        need = BEST_OF // 2 + 1
        return 1 if self.hers >= need else -1 if self.theirs >= need else 0


class Table:
    """The match being played, if any (GameManager.rps)."""

    def __init__(self, rng):
        self.rng = rng
        self.match: Match | None = None
        self._ended: tuple[float, str] = (0.0, "")        # when the last match was played out, and with whom
        self._last_note: tuple[float, str] = (0.0, "")    # its last line, should that have to be said again

    def live(self, now: float | None = None) -> bool:
        """A match is on (one whose player went quiet is over)."""
        if self.match is not None and (time.time() if now is None else now) - self.match.last_ts > WAIT_S:
            self.match = None
        return self.match is not None

    def open(self, player: str, now: float) -> Match:
        self.match = Match(player, last_ts=now)
        return self.match

    def close(self):
        self.match = None

    def rematch(self, player: str, text: str, now: float) -> bool:
        ts, who = self._ended
        return now - ts < REMATCH_S and same_player(player, who) and bool(_REMATCH.search(text or ""))

    def finish(self, note: str, now: float) -> str:
        self._ended, self._last_note = (now, self.match.player), (now, note)
        self.close()
        return note

    def note_again(self, now: float) -> str | None:
        ts, note = self._last_note
        return note if note and now - ts < REDO_S else None


def same_player(user: str, player: str) -> bool:
    """A voice she could not put a name to may be the one she plays with."""
    a, b = (user or "").strip().lower(), (player or "").strip().lower()
    unknown = crowd.UNKNOWN.lower()
    return a == b or a.startswith(unknown) or b.startswith(unknown)


# ── What she says ──────────────────────────────────────────────────────────
# Her last sentences are what the echo check compares a guest's words with, so no sentence with a throw in it has
# words people answer with ("I got", "mine", "for me"), and none is only a throw (the test tries them all).

OPENERS = ("Ooh yes, best of three! Say your throw out loud right after me, okay!",
           "Okay okay, best of three! Tell me your throw when I show you my hand!",
           "Hehe, you're on! Best of three, and you tell me what you threw!")
CHANT = "Rock, paper, scissors..."
REVEALS = ("Shoot! {Pick}, tadaa! What did you throw?", "Shoot! Hehe, {pick}! What about you?",
           "Shoot! Look, {pick}! What did you go with?")
WON = ("{how}, hehe, sneaky little point!", "{how}, yay!")
LOST = ("{how}, aww, nice one!", "{how}, okay, that one is yours!")
TIED = ("Both {pick}, we're so in sync!", "{pick} twins! Nobody gets that one!")
STOPPED = ("Okay, we'll stop there! {score} That was fun!", "Okay, all done! {score} Good game!")
_NUMBER = ("zero", "one", "two")


def score_line(m: Match) -> str:
    if m.hers == m.theirs:
        return "One all!" if m.hers else "Still zero all!"
    high, low = (_NUMBER[n] for n in (max(m.hers, m.theirs), min(m.hers, m.theirs)))
    return f"{high.capitalize()} to {low}, me ahead!" if m.hers > m.theirs else f"{high.capitalize()} to {low} for you!"


def _verdict(rng, hers: str, theirs: str) -> str:
    result = judge(hers, theirs)
    if result == 0:
        line = rng.choice(TIED).format(pick=hers)
        return line[0].upper() + line[1:]
    winner = hers if result > 0 else theirs
    loser, verb = BEATS[winner]
    return rng.choice(WON if result > 0 else LOST).format(how=f"{winner.capitalize()} {verb} {loser}")


def _final_note(m: Match, theirs: str) -> str:
    she_won = m.won() > 0
    return (f"[Game: that was the last round of rock paper scissors, best of three. You threw {m.pick}, they threw {theirs}. "
            f"Final score: you {m.hers}, them {m.theirs}, so {'YOU' if she_won else 'THEY'} won the match. Say what beat what, "
            "who won and that score in one or two short lines. "
            + ("One cute, smug little victory line is fine, but be sweet to them." if she_won else
               "Be a cute good sport and congratulate them.") + " The game is over.]")


# ── A turn ─────────────────────────────────────────────────────────────────

async def turn(luna, user: str, text: str, timing: dict | None = None):
    """Asked for every line she is about to answer, before the other games. SPOKEN = this game answered it;
    a string = a [Game: ...] note for the brain's answer; None = nothing to do with this game."""
    games = getattr(luna, "games", None)
    if games is None or not enabled():
        return None
    table, now = games.rps, time.time()
    if timing and timing.get("restarted") and table.note_again(now):
        return table.note_again(now)        # nobody heard the last line of the match: the same facts again
    if not table.live(now):
        if not (wants_match(text) or table.rematch(user, text, now)):
            return None
        games.session = None                # another game was on: this one now
        await _round(luna, table, table.open(user, now), table.rng.choice(OPENERS), timing)
        return SPOKEN
    m = table.match
    if wants_stop(text):
        table.close()
        luna.osc.lower_hand()
        await luna._speak_and_move(table.rng.choice(STOPPED).format(score=score_line(m)), tag="luna (rps)",
                                   timing=timing, emotion="happy")
        return SPOKEN
    if m.stopping:
        table.close()
        return None
    if not same_player(user, m.player):
        return (f"[Game: you're in the middle of rock paper scissors with {m.player}. Tell this person they're next.]"
                if wants_match(text) else None)
    theirs = hear_throw(text)
    if theirs is None and games.asks_for_other(text):
        return None                         # note_for() starts that one and closes this table
    if theirs is None:
        m.strays, m.last_ts = m.strays + 1, now
        if m.strays >= STRAYS:
            table.close()
            return None
        return (f"[Game: you're in the middle of rock paper scissors with them. You threw {m.pick} and they haven't said "
                "their throw yet. Answer what they said; don't play the round yourself.]")
    m.strays, m.last_ts = 0, now
    result = judge(m.pick, theirs)
    m.hers, m.theirs = m.hers + (result > 0), m.theirs + (result < 0)
    print(f"[game] rock paper scissors: her {m.pick}, their {theirs} ({m.hers}-{m.theirs})")
    if m.won():
        return table.finish(_final_note(m, theirs), now)
    await _round(luna, table, m, f"{_verdict(table.rng, m.pick, theirs)} {score_line(m)}", timing)
    return SPOKEN


async def _round(luna, table: Table, m: Match, before: str, timing: dict | None):
    """Locks her pick, counts down, shows it. Runs inside the conductor's turn, so nothing talks over it."""
    m.pick = table.rng.choice(THROWS)       # locked: nothing below changes it
    started = time.time()
    luna.osc.typing(False)
    try:
        await luna._speak_and_move(f"{before} {CHANT}", action="rps_ready", tag="luna (rps)", timing=timing,
                                   emotion="excited")
        since = [text for ts, _who, text in getattr(luna, "_heard_lines", []) if ts >= started]
        if any(quiet_mode.is_hush(t) for t in since):
            table.close()                   # the conductor has a line for that
        elif any(wants_stop(t) for t in since):
            m.stopping = True               # their "stop" is next in the queue, and turn() says goodbye
        else:
            await luna._speak_and_move(table.rng.choice(REVEALS).format(pick=m.pick, Pick=m.pick.capitalize()), action=f"rps_{m.pick}",
                                       tag="luna (rps)", emotion="happy")
            m.last_ts = time.time()
            return
        luna.osc.lower_hand()
    except BaseException:
        table.close()
        luna.osc.lower_hand()
        raise
    finally:
        # The chant has come back through her VRChat by now. Kept, it would make "rock paper scissors, rock!" and
        # the next "let's play rock paper scissors" her own echo.
        luna._recent_self = [r for r in luna._recent_self if not set(THROWS) <= r[1]]


def showing(luna) -> bool:
    """Her throw is up for them to see: her small idle poses wait (body_loop)."""
    return bool(getattr(luna.osc, "showing_hand", lambda: False)())
