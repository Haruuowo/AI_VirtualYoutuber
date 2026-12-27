"""
Mini-games Luna can play by voice: 20 Questions, Would You Rather, quick trivia, and
rock-paper-scissors, which speaks and shows her hand by itself (rps.py).

The game state lives here (secret word, question count, score), not in the LLM, so she can't
forget her own secret or miscount. Each turn GameManager.note_for() returns a short [Game: ...]
note that is appended to what the player said; the brain just follows it in character.

    "let's play 20 questions" / "would you rather" / "trivia"   start a game
    "stop the game" / "I give up"                                end it
VRCHAT_GAMES=false turns games off; VRCHAT_RPS=false only rock-paper-scissors.
"""
from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from platforms.vrchat import rps
from platforms.vrchat.flags import env_flag

SECRETS = [
    "a lighthouse", "a pineapple", "a skateboard", "the moon", "a penguin", "a toaster", "a volcano",
    "a guitar", "a rubber duck", "a snowman", "a jellyfish", "an umbrella", "a cactus", "a dragon",
    "a vending machine", "a rainbow", "a pillow", "a train", "a pizza", "a robot",
]
TRIVIA = [
    ("What planet is known as the Red Planet?", ("mars",)),
    ("How many legs does a spider have?", ("eight", "8")),
    ("What is the largest ocean on Earth?", ("pacific",)),
    ("What gas do plants breathe in?", ("carbon dioxide", "co2")),
    ("How many sides does a hexagon have?", ("six", "6")),
    ("What is frozen water called?", ("ice",)),
    ("Which animal is the tallest on land?", ("giraffe",)),
    ("What is the capital of Japan?", ("tokyo",)),
    ("How many days are in a leap year?", ("366",)),
    ("What colour do you get mixing blue and yellow?", ("green",)),
    ("What is the hardest natural substance?", ("diamond",)),
    ("Which planet has the most visible rings?", ("saturn",)),
    ("How many strings does a standard guitar have?", ("six", "6")),
    ("What is the fastest land animal?", ("cheetah",)),
    ("What do bees make?", ("honey",)),
    ("How many continents are there?", ("seven", "7")),
]
GAME_NAMES = {"20q": "20 Questions", "wyr": "Would You Rather", "trivia": "trivia"}
MAX_QUESTIONS, WYR_ROUNDS, TRIVIA_ROUNDS = 20, 5, 5
IDLE_TIMEOUT_S = 180.0

_START = (
    ("20q", re.compile(r"\b(20|twenty)\s+questions\b", re.I)),
    ("wyr", re.compile(r"\b(play|do|start|game of)\b.*\bwould you rather\b|\bwould you rather game\b", re.I)),
    ("trivia", re.compile(r"\b(play|do|start|some|quick)\b.*\b(trivia|quiz)\b|\bquiz me\b", re.I)),
)
_STOP = re.compile(r"\b(stop|end|quit|no more)\b.*\b(game|playing|trivia|quiz|questions)\b|\bi give up\b|"
                   r"\bstop playing\b", re.I)
_PLAY_ANY = re.compile(r"\b(let'?s|wanna|want to|can we|shall we)\s+play\s+(a|some)?\s*game\b", re.I)


def games_enabled() -> bool:
    return env_flag("VRCHAT_GAMES")


def detect_game_request(text: str) -> str | None:
    """'20q' | 'wyr' | 'trivia' | 'any' (wants a game, didn't say which) | 'stop' | None."""
    if _STOP.search(text or ""):
        return "stop"
    for kind, rx in _START:
        if rx.search(text or ""):
            return kind
    return "any" if _PLAY_ANY.search(text or "") else None


@dataclass
class GameSession:
    kind: str
    secret: str = ""
    turn: int = 0
    score: int = 0
    question: tuple | None = None            # current trivia (question, answers)
    asked: list = field(default_factory=list)
    last_ts: float = field(default_factory=time.time)


class GameManager:
    def __init__(self, rng: random.Random | None = None):
        self.session: GameSession | None = None
        self.rng = rng or random.Random()
        self.last_offer_ts = 0.0
        self.rps = rps.Table(self.rng)       # rock-paper-scissors: asked first, by the agent (rps.turn)

    @property
    def active(self) -> bool:
        return self.session is not None or self.rps.live()

    def _expire(self, now: float):
        if self.session is not None and now - self.session.last_ts > IDLE_TIMEOUT_S:
            self.session = None

    def _next_trivia(self, s: GameSession) -> tuple:
        pool = [q for q in TRIVIA if q[0] not in s.asked] or TRIVIA
        s.question = self.rng.choice(pool)
        s.asked.append(s.question[0])
        return s.question

    def asks_for_other(self, text: str) -> bool:
        """They want one of the games kept here (rps.py asks, in the middle of a match)."""
        return detect_game_request(text) in GAME_NAMES

    def note_for(self, text: str, now: float | None = None) -> str | None:
        """Call once per thing a player says. Returns the [Game: ...] note for this turn, or None."""
        now = time.time() if now is None else now
        self._expire(now)
        req = detect_game_request(text)
        s = self.session
        if s is None:
            if req in (None, "stop"):
                return None
            if req == "any":
                choices = ", trivia or rock paper scissors" if rps.enabled() else " or trivia"
                return (f"[Game: they want to play something. Offer 20 Questions, Would You Rather{choices} "
                        "in one short line and let them pick.]")
            return self._start(req, now)
        s.last_ts = now
        if req == "stop":
            return self._end(f"They want to stop the {GAME_NAMES[s.kind]} game." + (
                f" Your secret was {s.secret}; tell them." if s.kind == "20q" else
                f" Final score {s.score}/{s.turn}." if s.kind == "trivia" else ""))
        if req in GAME_NAMES and req != s.kind:
            return self._start(req, now)  # switch games
        return getattr(self, f"_turn_{s.kind}")(s, text)

    # ── starting / ending ──────────────────────────────────────────────────

    def _start(self, kind: str, now: float) -> str:
        self.rps.close()
        s = self.session = GameSession(kind=kind, last_ts=now)
        if kind == "20q":
            s.secret = self.rng.choice(SECRETS)
            return (f"[Game: you're starting 20 Questions. You secretly picked: {s.secret}. NEVER say it or hint "
                    f"its name. Tell them you've thought of something and they get {MAX_QUESTIONS} yes/no questions.]")
        if kind == "wyr":
            return (f"[Game: you're starting Would You Rather, {WYR_ROUNDS} rounds. Ask your first silly "
                    "'would you rather' question in one short line.]")
        q = self._next_trivia(s)
        return (f"[Game: you're starting quick trivia, {TRIVIA_ROUNDS} questions. Say so in a few words, then ask "
                f"exactly this: \"{q[0]}\" Don't give the answer.]")

    def _end(self, what: str) -> str:
        self.session = None
        return f"[Game: {what} Wrap the game up in one short line. The game is over.]"

    # ── turns ──────────────────────────────────────────────────────────────

    def _turn_20q(self, s: GameSession, text: str) -> str:
        key = re.sub(r"^(a|an|the)\s+", "", s.secret)
        if re.search(rf"\b{re.escape(key)}s?\b", text, re.I):
            return self._end(f"They guessed it: {s.secret}, after {s.turn} questions. Congratulate them.")
        s.turn += 1
        if s.turn >= MAX_QUESTIONS:
            return self._end(f"That was question {MAX_QUESTIONS} and they didn't get it. Reveal it was {s.secret}.")
        return (f"[Game: 20 Questions, your secret is {s.secret} (never say or spell it). This is question "
                f"{s.turn} of {MAX_QUESTIONS}. Answer honestly with yes / no / sort of in one short line. "
                "If they guessed something wrong, say no.]")

    def _turn_wyr(self, s: GameSession, text: str) -> str:
        s.turn += 1
        if s.turn >= WYR_ROUNDS:
            return self._end("That was the last Would You Rather round. React to their answer.")
        return (f"[Game: Would You Rather, round {s.turn + 1} of {WYR_ROUNDS}. React to their answer in a few "
                "words, then ask a NEW silly 'would you rather' question.]")

    def _turn_trivia(self, s: GameSession, text: str) -> str:
        q, answers = s.question
        right = any(re.search(rf"\b{re.escape(a)}\b", text, re.I) for a in answers)
        s.turn += 1
        s.score += 1 if right else 0
        verdict = "RIGHT" if right else f"WRONG (the answer was {answers[0]})"
        if s.turn >= TRIVIA_ROUNDS:
            return self._end(f"Their answer was {verdict}. Final score {s.score} out of {TRIVIA_ROUNDS}; "
                             "tell them the verdict and the score.")
        nxt = self._next_trivia(s)
        return (f"[Game: trivia, their answer was {verdict}. Score {s.score}/{s.turn}. Tell them in a few words, "
                f"then ask exactly this: \"{nxt[0]}\" Don't give the answer.]")

    # ── for her will ───────────────────────────────────────────────────────

    def may_offer(self, now: float, every_s: float = 600.0) -> bool:
        self._expire(now)
        return games_enabled() and not self.active and now - self.last_offer_ts > every_s
