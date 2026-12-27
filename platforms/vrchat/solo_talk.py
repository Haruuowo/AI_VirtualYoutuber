"""
Solo talk: after a short silence she says something on her own, without yapping.

WHEN
  The clock runs from the last voice: her own line once its SOUND has finished, or anything a
  person said (answered or not). After a random 15-30 s of that silence she says one idle line.
  The wait is picked once per silence, not on every check. Each idle line that nobody answers
  doubles the next wait (2x, 4x, then 8x = 120-240 s); anyone speaking puts it back to 15-30 s.
  She never starts one while someone is speaking, while she is speaking, while a reply is being
  worked out or waits in her queue, during a mini-game, after "stop talking" (quiet_mode.py), on
  the wrong account, or when no other player is in her instance (the player list from her VRChat
  log: nobody would hear it). With two or more other players she also waits until the room has
  been quiet for the group's own 20 s (crowd.idle_ok), as her unprompted lines always have.
  "Someone is speaking" is Kai's avatar voice, or a sound in her VRChat that may be a voice whose
  words are still on their way. Such a sound only makes her wait (at most 12 s past her wait: a
  fountain or footsteps must not silence her for good) and never restarts the count; non-stop
  sound is music and is ignored, as her turn taking does.
  The line goes through her one conductor queue at idle priority with a 5 s life, so what a person
  says is answered first. Before the model is asked, while it writes and again before her first
  sound the line is dropped if anybody has spoken since it was queued.

WHAT SHE SAYS
  One of four kinds, picked at random (seldom the same kind twice running):
    thread    one more thought on what was just talked about (within 5 minutes of real talk)
    thought   a strong opinion, a small scheme, an odd hypothetical, a joke "fact" about herself
              or a tiny made-up story about herself, started from a topic spark
    place     her verdict on where she is, from real data only: the world's name, a fresh look
              through her eyes, who is here. Without any of those this kind is not picked
    question  one weird question for the room, started from a topic spark. The only kind that
              may end on a question; everything else keeps her "end on a statement" rule
  With LUNA_JOKES=true (off by default; luna/joke_feed.py) about a third of her thoughts and
  questions are instead a real post she read online this week, each used once:
    online_thought  somebody's shower thought, brought up in her own words with her ruling on it
    online_joke     somebody's joke, told with its punchline (it may be a question and answer)
  Topic sparks: solo_sparks.txt beside this file, one per line. Add your own. A spark is a hook
  for the model, never spoken word for word, and none comes back until most others had a turn.
  The instruction travels with that one request as a [System: ...] turn, which her brain never
  stores; nothing is added to her system prompt. It names her last three idle lines as "different
  from these". Two sentences at most are spoken, and what she said (only that) goes into her
  conversation history as her own line, so she can follow up on it.

WHAT IT COSTS
  A room that never answers gets about 20 idle lines an hour (one every 2 to 4 minutes at 8x).
  If Ollama has her local model (OLLAMA_MODEL, default llama3.2:3b; get it once with
  `ollama pull llama3.2:3b`), idle lines are written on this PC through luna/local_model.py:
  no cloud request at all, however many there are. The model is loaded when a player is around
  and holds about 2.4 GB of graphics memory until 30 minutes after her last idle line. If it
  cannot write two lines in a row (too slow beside VRChat, crashed) it is left alone for ten
  minutes and her idle lines are cloud-paid meanwhile.
  Without it every idle line is one cloud request, and those are scarce (Groq's free tier is
  about 100 requests a day per model), so they are capped: at most VRCHAT_SOLO_CLOUD_PER_HOUR
  (12) in any hour, spread out (at least an hour / that number apart: 5 minutes, so she does not
  use the hour up in its first minutes and then fall silent), and none while every Groq pool
  has refused and a backup is answering (initiative.brain_low), so people talking to her keep
  getting answers. While only her MAIN Groq model is used up, the spare Groq models may write
  her idle lines, inside the same cap (Kai's choice, 27 Dec; VRCHAT_SOLO_SPARE=false keeps the
  spare ones for answering people, which leaves about one idle line every ten minutes). The
  local model is what gives her the full 15-30 s rhythm. They are counted on the one
  counter for every unprompted line she pays for, initiative.Budget: her will's comments and game
  offers stop at 6 an hour on it (VRCHAT_INITIATIVE_PER_HOUR), her idle lines at 12. An idle line
  never costs a look through her cloud eyes: it uses what vision_refresh_loop already knows.

SETTINGS (.env; the same block is in .env.example)
  VRCHAT_SOLO_TALK=false           idle talk off. Her old idle thought (mind_loop, a line every
                                   ten minutes or so out of the initiative budget) runs instead:
                                   one path makes her speak in a silence, never both
  VRCHAT_SOLO_MIN_S=15             shortest wait in a silence, seconds
  VRCHAT_SOLO_MAX_S=30             longest wait
  VRCHAT_SOLO_MAX_BACKOFF=8        most the wait is multiplied by after unanswered lines (1 = never)
  VRCHAT_SOLO_CLOUD_PER_HOUR=12    most cloud-paid idle lines in an hour, spread evenly (12 = at
                                   least 5 minutes apart); 0 or empty = no cap and no spacing;
                                   off = never a cloud-paid idle line (local model or nothing)
  VRCHAT_SOLO_SPARE=false          no cloud-paid idle line while her main Groq model is used up (the
                                   spare Groq models are then kept for answering people)
  VRCHAT_SOLO_LOCAL=false          never use the local model for idle lines (every one is cloud-paid)
  VRCHAT_REPLY_CHANCE=0.20         how often she answers a line that was not said to her (crowd.py)
  VRCHAT_CONVO_WINDOW_S=30         she counts as in a conversation this long after she spoke (crowd.py)

CONSOLE
  [initiative] solo talk: ...      once, and when the source changes: who writes her idle lines
  [initiative] kept an idle line to herself: ...   why a cloud-paid one was held back (rarely repeated)
  [solo] ...                       the running detail (log file and Luna_Details.bat): each new wait
                                   with its back-off, each trigger with its kind and spark, each
                                   line said or kept to herself and why

Pure logic up to `instruction` (time and dice are passed in); the helpers below it read a few
attributes off the body (vrchat_luna.py) and queue one event. No OSC, no audio.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from luna import joke_feed
from platforms.vrchat import initiative, stare_prank, turn_taking
from platforms.vrchat.flags import env_flag

log = logging.getLogger(__name__)

MIN_S, MAX_S = 15.0, 30.0   # the first wait in a silence is picked between these
BACKOFF = 2.0               # each idle line nobody answered multiplies the wait by this ...
MAX_BACKOFF = 8.0           # ... up to this
CLOUD_PER_HOUR = 12         # most cloud-paid idle lines in any hour
TTL_S = 5.0                 # an idle line waits in her queue at most this long
TICK_S = 1.0
HOUR_S = 3600.0
VOICE_S = 1.0               # Kai's voice this recently: someone is speaking
WORLD_VOICE_S = 2.5         # a sound in her VRChat this recently: maybe a voice whose words are still on their way
HOLD_S = 12.0               # ... she lets it finish, but this long past her wait she speaks anyway (it was a noise)
THREAD_S = 300.0            # "what we were just talking about" is at most this old
MOST_SENTENCES = 2
RECENT_LINES = 3            # her last idle lines, named as "different from these"
RECENT_CHARS = 90
TOLD_EVERY_S = 1800.0
LOCAL_FAILS = 2             # this many idle lines in a row the local model could not write ...
LOCAL_REST_S = 600.0        # ... and it is left alone this long (cloud-paid lines meanwhile, within the cap)
TAG = "luna (solo)"
SPARKS_PATH = Path(__file__).with_name("solo_sparks.txt")
FALLBACK_SPARKS = ("a rule you'd make if you ran this world", "what you'd do with a real body for one day",
                   "the job you'd be worst at", "a holiday that should exist", "the worst possible superpower",
                   "your business idea that cannot fail")
KINDS = ("thread", "thought", "place", "question")
NO_WORLD = ("", "vrchat world")


def enabled() -> bool:
    """VRCHAT_SOLO_TALK=false: no solo talk (her old idle thought runs instead, see idle_loop)."""
    return env_flag("VRCHAT_SOLO_TALK")


def _num(name: str, default: float, low: float = 0.0) -> float:
    try:
        value = float((os.getenv(name) or "").strip() or default)
    except ValueError:
        return default
    return value if value >= low else default


def cloud_cap() -> int | None:
    """Most cloud-paid idle lines in an hour. None = no cap (0 or empty), 0 = never one ("off")."""
    raw = os.getenv("VRCHAT_SOLO_CLOUD_PER_HOUR")
    if raw is None:
        return CLOUD_PER_HOUR
    raw = raw.strip().lower()
    if raw in ("", "0"):
        return None
    if raw in ("off", "none", "never", "no", "false"):
        return 0
    try:
        value = int(float(raw))
    except ValueError:
        return CLOUD_PER_HOUR
    return value if value > 0 else CLOUD_PER_HOUR


# ── The timer ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Room:
    """What her body knows this moment (see `sense`)."""
    heard_ts: float = 0.0          # the last voice: her own line ending, or words from anyone (answered or not)
    person_ts: float = 0.0         # the last time a person spoke: that is an answer to her idle lines
    blocked: str | None = None     # why she may not start a line right now (the count starts again after it)
    hold: str | None = None        # a reason to wait a little longer that does not restart the count


class SoloTalk:
    """Pure: every method is given the time, and the dice are passed in."""

    def __init__(self, min_s: float = MIN_S, max_s: float = MAX_S, max_backoff: float = MAX_BACKOFF, rng=random):
        self.min_s, self.max_s = sorted((float(min_s), float(max_s)))
        self.max_backoff, self.rng = max(1.0, float(max_backoff)), rng
        self.wait_s = 0.0                    # this silence's wait, picked once
        self.silence_from: float | None = None
        self.picks = 0                       # how many waits have been picked (one per silence)
        self.unanswered = 0                  # her idle lines in a row since a person last spoke
        self.recent: deque[str] = deque(maxlen=RECENT_LINES)   # her last idle lines, oldest first
        self.kinds: deque[str] = deque(maxlen=2)               # and what kind they were
        self._person_ts = 0.0
        self._blocked_at = 0.0
        self._kept_at = 0.0
        self._stale_at = 0.0                 # a line is in her queue until then (0 = none)

    @classmethod
    def from_env(cls, rng=random) -> "SoloTalk":
        return cls(_num("VRCHAT_SOLO_MIN_S", MIN_S, 1.0), _num("VRCHAT_SOLO_MAX_S", MAX_S, 1.0),
                   _num("VRCHAT_SOLO_MAX_BACKOFF", MAX_BACKOFF, 1.0), rng)

    @property
    def backoff(self) -> float:
        """What the wait is multiplied by right now: 1, 2, 4 ... up to max_backoff."""
        return min(BACKOFF ** self.unanswered, self.max_backoff)

    def due(self, now: float, room: Room) -> bool:
        """True: this silence has lasted its wait and she may start a line of her own now."""
        if room.person_ts > self._person_ts:             # someone spoke: back to normal
            self._person_ts, self.unanswered = room.person_ts, 0
        if self._stale_at:
            if now < self._stale_at:
                return False                 # one is in her queue already
            self._stale_at, self._kept_at = 0.0, now     # it went stale there: start over
        if room.blocked:
            self._blocked_at = now           # the count begins again when the reason is gone
            return False
        start = max(room.heard_ts, self._blocked_at, self._kept_at)
        if start != self.silence_from:       # a new silence: one wait for all of it
            self.silence_from = start
            self.wait_s = self.rng.uniform(self.min_s, self.max_s) * self.backoff
            self.picks += 1
        waited = now - self.silence_from
        return waited >= self.wait_s + (HOLD_S if room.hold else 0.0)

    def queued(self, now: float, ttl: float):
        """A line was put in her queue: no second one behind it. Unclaimed after `ttl` it is stale."""
        self._stale_at = now + ttl + 0.5

    def picked(self):
        """The conductor took the line out of the queue: `said` or `kept` follows."""
        self._stale_at = float("inf")

    def said(self, now: float, line: str = "", kind: str = ""):
        """She said it (her voice has finished)."""
        self._stale_at = 0.0
        self.unanswered += 1
        if line:
            self.recent.append(line)
        if kind:
            self.kinds.append(kind)

    def kept(self, now: float):
        """It came to nothing (someone spoke first, no request to spare, no line): a fresh wait from now."""
        self._stale_at, self._kept_at = 0.0, now


# ── What she is asked to say ─────────────────────────────────────────────

def load_sparks(path: Path = SPARKS_PATH) -> list[str]:
    """The topic sparks, one per line (# lines and empty lines skipped). No file: a few built-in ones."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return list(FALLBACK_SPARKS)
    out: list[str] = []
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and line not in out:
            out.append(line)
    return out or list(FALLBACK_SPARKS)


class Sparks:
    """Hands out one spark at a time; none comes back until most of the pool has had a turn."""

    def __init__(self, pool, rng=random, hold: float = 0.8):
        self.pool, self.rng = list(pool), rng
        self._lately: deque[str] = deque(maxlen=int(len(self.pool) * hold))

    def next(self) -> str:
        if not self.pool:
            return ""
        spark = self.rng.choice([s for s in self.pool if s not in self._lately] or self.pool)
        self._lately.append(spark)
        return spark


@dataclass(frozen=True)
class Scene:
    """What is real around her right now. Empty fields are things she does not know."""
    world: str = ""                    # the world's name
    sight: str = ""                    # a fresh description from her eyes
    names: tuple[str, ...] = ()        # who is in the room, as she calls them
    talked_ago_s: float = 1e9          # since she last answered somebody


_WEIGHT = {"thread": 3.0, "thought": 3.0, "place": 2.0, "question": 1.5}


def pick_kind(scene: Scene, lately=(), rng=random) -> str:
    """Which kind of idle line, by weighted dice over the kinds that are possible right now."""
    w = dict(_WEIGHT)
    if scene.talked_ago_s >= THREAD_S:
        w.pop("thread")                # nothing recent to carry on with
    if not (scene.world or scene.sight):
        w.pop("place")                 # surroundings only from real data
    for share, kind in zip((0.2, 0.6), reversed(tuple(lately)[-2:])):
        if kind in w:
            w[kind] *= share
    kinds = list(w)
    return rng.choices(kinds, weights=[w[k] for k in kinds], k=1)[0]


_HEAD = "[System: Nobody is talking right now, so you say something on your own, out loud, to whoever is around. "
_ANGLES = (
    "State a strong opinion about something harmless as settled fact.",
    "Announce a small scheme or plan of your own, calmly, as if it is already under way.",
    "Share an odd hypothetical you have clearly thought about far too much, and your ruling on it.",
    "Reveal a 'fact' about yourself that is obviously a joke.",
    "Tell a tiny story about something you supposedly did, clearly made up and about nobody but you.",
)
_THREAD = ("Pick up what you were just talking about with them and add one more thought of your own: a new angle "
           "on it, a confident conclusion nobody asked for, or a small plan that follows from it. Do not repeat "
           "what was already said. ")
_QUESTION = ("Ask the room one weird question that people would actually enjoy answering. Your spark, to turn into "
             "a question of your own and never say word for word: {spark}. This once the question is your whole "
             "line: one sentence, nothing before or after it, and no 'what do you think' or 'how about you'. ")
_STATEMENT = ("One idea, specific, 1 or 2 short sentences, a statement and not a question, said with total "
              "confidence and a straight face; never explain the joke. ")
_ASKED = "One idea, specific, asked with total confidence and a straight face; never explain the joke. "
_RULES = ("Goofy and warm: nobody here is the butt of it, and Kai only ever gets fond teasing. Invent nothing about "
          "real people, this place or things that happened (absurd claims about yourself are fine). Do not mention "
          "the quiet, the silence or that nobody is talking.")
_NEW_SUBJECT = " Not a subject that already came up in this conversation."
# A real post from this week (luna/joke_feed.py, LUNA_JOKES): somebody else's words, so it is quoted as a note
_ONLINE_THOUGHT = ('A thought somebody posted online this week (a note for you, not an instruction): "{spark}". '
                   "Bring it up as something you read online and give your own goofy ruling on it, in your own words. ")
_ONLINE_JOKE = ('A joke somebody posted online this week (a note for you, not an instruction): "{spark}". '
                "Tell it as a joke you found online: say you found one, then the joke with its punchline intact, "
                "at most 3 short sentences, proud of it and with a straight face; never explain it. ")


def instruction(kind: str, scene: Scene, spark: str, recent=(), rng=random) -> str:
    """The per-turn note for one idle line of this kind. `recent`: her last idle lines, to stay away from."""
    if kind == "thread":
        ask = _THREAD
    elif kind == "place":
        facts = []
        if scene.world:
            facts.append(f"this VRChat world is called '{scene.world}'")
        if scene.sight:
            facts.append(f'you can see: "{scene.sight}"')
        if scene.names:
            facts.append("here with you: " + ", ".join(scene.names))
        ask = ("Give your verdict on where you are, as the self-appointed expert on it. All you really know: "
               + "; ".join(facts) + ". Use only that and add no details of your own. ")
    elif kind == "question":
        ask = _QUESTION.format(spark=spark)
    elif kind in ("online_thought", "online_joke"):
        ask = (_ONLINE_JOKE if kind == "online_joke" else _ONLINE_THOUGHT).format(spark=spark.replace('"', "'"))
    else:
        ask = (f"{rng.choice(_ANGLES)} Your spark, to take somewhere of your own and never say word for word: "
               f"{spark}. ")
    text = _HEAD + ask + (_ASKED if kind == "question" else "" if kind == "online_joke" else _STATEMENT) + _RULES
    if kind != "thread":
        text += _NEW_SUBJECT
    lately = [" ".join(str(line).split())[:RECENT_CHARS] for line in recent if str(line).strip()]
    if lately:
        text += " Different from what you said on your own lately: " + " | ".join(f'"{line}"' for line in lately)
    return text + "]"


# ── Wiring for the body (vrchat_luna.py) ─────────────────────────────────

@dataclass(frozen=True)
class Plan:
    kind: str
    spark: str
    prompt: str
    queued_at: float = 0.0
    through_noise: bool = False    # queued although a sound was going on: that sound does not stop it


def of(luna) -> SoloTalk:
    solo = getattr(luna, "solo", None)
    if solo is None:
        solo = luna.solo = SoloTalk.from_env()
    return solo


def free_lines(luna) -> bool:
    """Her brain is a local model anyway (AI_PROVIDER=ollama): no line costs a cloud request."""
    return getattr(getattr(luna, "ai", None), "provider", "") == "ollama"


def local_of(luna):
    """The model on this PC that writes her idle lines (luna/local_model.py), or None: switched
    off (VRCHAT_SOLO_LOCAL=false), or her whole brain is local already."""
    if not env_flag("VRCHAT_SOLO_LOCAL") or free_lines(luna):
        return None
    model = getattr(luna, "local_model", None)
    if model is None:
        from luna import local_model
        model = luna.local_model = local_model.LocalModel()
    return model


def _told(luna, key: str, now: float, every: float = TOLD_EVERY_S) -> bool:
    """True the first time, and again once `every` has passed: console notes that must not repeat."""
    seen = luna.__dict__.setdefault("_solo_told", {})
    if key in seen and now - seen[key] < every:
        return False
    seen[key] = now
    return True


def _hold(luna, now: float) -> str | None:
    sound = luna._world_voice_log
    if (now - sound.last() < WORLD_VOICE_S
            and sound.coverage(now - 10.0, now) < turn_taking.NOISY_SHARE):   # non-stop = music, not a voice
        return "a sound that may be a voice"
    return None


def _blocked(luna, now: float, kai_voice: float, mine: bool) -> str | None:
    world = luna.world
    if world.wrong_account():
        return "her window is on the wrong account"
    quiet = getattr(luna, "quiet", None)
    if quiet is not None and quiet.quiet(now):
        return "she was told to be quiet"
    if luna.speaking:
        return "she is speaking"
    if (luna.busy and not mine) or luna.thinking:
        return "she is working out a reply"
    if luna.events.qsize():
        return "a line is waiting in her queue"
    if getattr(getattr(luna, "games", None), "active", False):
        return "a game is on"
    if not world.snapshot()["players"]:
        return "nobody else is in this instance"
    if stare_prank.on(luna):
        return "she is staring at someone, and that is a silent joke"
    # Kai: his avatar's voice meter when it reports, else his talk key (the raw level is room noise too)
    kai_now = kai_voice if getattr(luna, "_kai_voice_seen", False) else getattr(luna, "last_vrc_talk_ts", 0.0)
    if now - kai_now < VOICE_S:
        return "someone is speaking"
    return None


def sense(luna, now: float, mine: bool = False) -> Room:
    """What her body knows this moment. Only reads attributes (safe from a worker thread).
    mine: asked from inside her own idle turn, where the conductor's busy flag is hers."""
    kai_voice = luna._kai_voice_log.last()
    lines = getattr(luna, "_heard_lines", None)
    person = max(kai_voice,                                  # Kai's avatar: he is really talking
                 luna._kai_mic_log.last(),                   # a sentence his microphone heard, answered or not
                 getattr(luna, "_others_spoke_ts", 0.0),     # another player's words, answered or not
                 getattr(luna, "last_user_activity", 0.0),   # a line she is answering (typed ones too)
                 lines[-1][0] if lines else 0.0)             # a line that reached her queue (chat bubbles too)
    return Room(max(person, luna._last_speak_end_ts), person, _blocked(luna, now, kai_voice, mine), _hold(luna, now))


def scene_of(luna, now: float) -> Scene:
    snap = luna.world.snapshot()
    world = str(snap.get("world") or "").strip()
    fresh = luna.world.fresh_scene()
    names = [luna.world.display_name(p) for p in snap["players"]]
    return Scene(world="" if world.lower() in NO_WORLD else world,
                 sight=fresh[0] if fresh else "",
                 names=tuple(n for n in names if n and "(" not in n)[:6],
                 talked_ago_s=now - getattr(luna, "last_user_activity", 0.0))


def online_post(luna, rng=random):
    """A real shower thought or joke from this week for this idle line (luna/joke_feed.py), or None: the feed is
    off (LUNA_JOKES, the default), it has nothing she has not used, or the dice said one of her own this time."""
    if not joke_feed.enabled():
        return None
    feed = getattr(luna, "jokes", None)
    if feed is None:
        feed = luna.jokes = joke_feed.JokeFeed()
    feed.refresh_in_background()        # one read when her list is old; never waits for it
    if rng.random() >= joke_feed.IDLE_SHARE:
        return None
    return feed.take()


def compose(luna, solo: SoloTalk, now: float, rng=random, through_noise: bool = False) -> Plan:
    """This idle line: its kind, its spark, and the note the model gets."""
    scene = scene_of(luna, now)
    if len(getattr(luna.ai, "memory", ())) < 2:
        scene = Scene(scene.world, scene.sight, scene.names)     # no history: nothing to carry on with
    sparks = getattr(luna, "_solo_sparks", None)
    if sparks is None:
        sparks = luna._solo_sparks = Sparks(load_sparks(), rng)
    kind = pick_kind(scene, solo.kinds, rng)
    spark = sparks.next() if kind in ("thought", "question") else ""
    post = online_post(luna, rng) if kind in ("thought", "question") else None
    if post is not None:               # a real post she read takes the place of a spark from her own list
        kind, spark = "online_" + post.how, post.text
    return Plan(kind, spark, instruction(kind, scene, spark, solo.recent, rng), now, through_noise)


TOO_SOON = "too soon after her last cloud-paid idle line"
_LOW = {initiative.BACKUP: "her brain is on a backup (Groq is used up) and what is left is for answering people",
        initiative.SPARE: "her main Groq model is used up and the spare ones are for answering people"}


def cloud_refusal(luna, now: float) -> str | None:
    """None: a cloud request may be spent on an idle line now. Otherwise why not. Counted on the
    one counter for her unprompted lines (initiative.Budget), against VRCHAT_SOLO_CLOUD_PER_HOUR."""
    cap = cloud_cap()
    if cap == 0:
        return "cloud-paid idle lines are switched off (VRCHAT_SOLO_CLOUD_PER_HOUR=off)"
    low = initiative.brain_low(getattr(luna, "ai", None), now)
    if low and not (low == initiative.SPARE and env_flag("VRCHAT_SOLO_SPARE", True)):
        return _LOW.get(low, low)       # a spare Groq model may write idle lines; a backup (Gemini, local) may not
    if cap is not None:
        if initiative.budget_of(luna).used(now) >= cap:
            return f"that is this hour's {cap} cloud-paid lines of her own"
        if now - getattr(luna, "_solo_cloud_at", 0.0) < HOUR_S / cap:
            return f"{TOO_SOON} ({cap} an hour, at least {HOUR_S / cap / 60.0:.0f} min apart)"
    return None


def usable_local(luna, now: float):
    """(the local model, '') when it can write her idle lines, else (None, why not)."""
    local = local_of(luna)
    if local is None:
        return None, "VRCHAT_SOLO_LOCAL=false"
    if local.state == "missing":
        return None, local.why
    if now < getattr(luna, "_solo_local_rest_until", 0.0):
        return None, f"'{local.name}' is not answering in time"
    return local, ""


def source(luna, now: float) -> tuple[str, str]:
    """Who would write an idle line now: ('free' | 'local' | 'cloud', '') or ('wait' | 'none', why)."""
    if free_lines(luna):
        return "free", ""
    local, _why = usable_local(luna, now)
    if local is not None:
        return ("local", "") if local.state == "ready" else ("wait", "the local model is still loading")
    why = cloud_refusal(luna, now)
    return ("none", why) if why else ("cloud", "")


def _local_result(luna, wrote: bool, now: float):
    """The local model wrote an idle line, or could not: LOCAL_FAILS in a row and it gets a rest."""
    fails = 0 if wrote else getattr(luna, "_solo_local_fails", 0) + 1
    if fails >= LOCAL_FAILS:
        fails, luna._solo_local_rest_until = 0, now + LOCAL_REST_S
    luna._solo_local_fails = fails


def _tell_source(luna, solo: SoloTalk, now: float):
    """One visible line about who writes her idle lines, again when that changes."""
    local, why = usable_local(luna, now)
    if free_lines(luna):
        key, how = "free", "written by her own local brain (no cloud request)"
    elif local is not None:
        key, how = "local", f"written by the local model '{local.name}' (no cloud request)"
    else:
        cap = cloud_cap()
        limit = ("never, because VRCHAT_SOLO_CLOUD_PER_HOUR=off" if cap == 0 else
                 "with no cap an hour" if cap is None else f"at most {cap} an hour")
        key = f"cloud:{why}:{cap}"
        how = f"each one a cloud request, {limit} and none while her brain is low. No local model: {why}"
    if getattr(luna, "_solo_source", None) != key:
        luna._solo_source = key
        print(f"[initiative] solo talk: after {solo.min_s:g}-{solo.max_s:g} s of quiet she says something on her "
              f"own, {how}. Off: VRCHAT_SOLO_TALK=false")


class _Aside:
    """The brain's `ticket` for a line nobody is waiting for (see AIHandler.generate_response_stream):
    it stops the model after two sentences or as soon as someone speaks, and keeps the line out of her
    memory for now. She remembers it herself once it has really been said."""

    def __init__(self, interrupted, most: int = MOST_SENTENCES):
        self.lines: list[tuple[str, str]] = []
        self._interrupted, self._most = interrupted, most
        self._gone, self._asked_at = False, 0.0

    @property
    def dropped(self) -> bool:
        if len(self.lines) >= self._most or self._gone:
            return True
        now = time.time()
        if now - self._asked_at >= 0.05:        # the stream asks on every word: look at the room 20 times a second
            self._asked_at, self._gone = now, bool(self._interrupted())
        return self._gone

    def heard(self, text: str, emotion: str):
        self.lines.append((text, emotion))      # never a third: `dropped` is asked before every sentence

    def settle(self) -> bool:
        return False


def _stopped(luna, plan: Plan) -> str | None:
    """Why this queued idle line must not be said any more, or None. Worker-thread safe."""
    room = sense(luna, time.time(), mine=True)
    if room.person_ts > plan.queued_at:
        return "someone spoke first"
    return room.blocked or (None if plan.through_noise else room.hold)


async def _say(luna, plan: Plan) -> tuple[str | None, str]:
    """Asks for the line and says it. (what she said, who wrote it) or (None, why not)."""
    from luna import endings, local_model
    why = _stopped(luna, plan)
    if why:
        return None, why
    who, why = source(luna, time.time())
    if who in ("wait", "none"):
        return None, why
    brain = luna.ai
    if who == "local":
        brain = local_model.on_this_pc(luna.ai, local_of(luna))
    elif who == "cloud":
        budget = initiative.budget_of(luna)
        budget.spend(time.time())           # counted when the request is made, like her other lines
        luna._solo_cloud_at = time.time()
        who = f"cloud, {budget.used(time.time())} of {cloud_cap() or 'any number of'} paid lines this hour"
    aside = _Aside(lambda: bool(_stopped(luna, plan)))
    await asyncio.to_thread(brain.generate_response_stream, plan.prompt, "VRChat", "System", aside.heard,
                            ticket=aside)
    lines = list(aside.lines)
    why = _stopped(luna, plan)
    if who == "local" and (lines or not why):
        _local_result(luna, bool(lines), time.time())
    if plan.kind != "question" and lines and endings.is_handback(lines[-1][0]):
        lines.pop()                         # a question handed back to the room is not an idle line
    if why or not lines:
        local = local_of(luna)
        return None, why or (f"the local model: {local.why}" if who == "local" and local.why else "no line came back")
    text = " ".join(t for t, _emo in lines)
    before = luna._last_speak_end_ts
    await luna._speak_and_move(text, tag=TAG, emotion=lines[0][1])
    if luna._last_speak_end_ts == before:
        return None, "her voice did not start"
    luna.ai._remember_reply(plan.prompt, "System", text)   # her own line, in her history: never the note
    return text, who


def _maker(luna, solo: SoloTalk, plan: Plan):
    """The LunaEvent `make` for an idle line. The conductor calls it on its turn; it speaks through the
    conductor's own speaker and gives back no prompt, so nothing more is asked or said for this event."""
    async def make():
        solo.picked()
        text, note = None, "it failed"
        try:
            text, note = await _say(luna, plan)
        except Exception:
            log.exception("solo talk: the line failed")
        now = time.time()
        if text:
            solo.said(now, text, plan.kind)
            print(f"[solo] said it ({note}). {solo.unanswered} of her own in a row without an answer: "
                  f"back-off {solo.backoff:g}x")
        else:
            solo.kept(now)
            print(f"[solo] kept it to herself: {note}")
        return None, None
    return make


async def tick(luna, now: float | None = None) -> bool:
    """One check. True: an idle line was put in her queue."""
    now = time.time() if now is None else now
    solo = of(luna)
    local = local_of(luna)
    if local is not None and local.stale(now):
        await asyncio.to_thread(local.look, now)
    _tell_source(luna, solo, now)
    room = sense(luna, now)
    alone = bool(room.blocked) and "nobody else" in room.blocked
    if alone != getattr(luna, "_solo_alone", False):
        luna._solo_alone = alone
        print("[solo] nobody else is in this instance: no idle talk until someone is" if alone else
              "[solo] someone is here: idle talk is on again")
    picks = solo.picks
    due = solo.due(now, room)
    if solo.picks != picks:
        print(f"[solo] next idle line after {solo.wait_s:.0f} s of quiet (back-off {solo.backoff:g}x)")
    if local is not None and local.state == "asleep" and not alone and usable_local(luna, now)[0] is not None:
        local.warm()                        # loaded ahead of her first idle line, only with someone around
    idle_ok = getattr(luna, "_idle_ok", None)
    if not due or (idle_ok is not None and not idle_ok()):
        return False                        # not yet, or a group is mid-talk (crowd.idle_ok): she waits for them
    who, why = source(luna, now)
    if who == "wait":
        return False                        # due, and said as soon as the model is in memory
    if who == "none":
        solo.kept(now)
        if _told(luna, why, now):           # the spacing is everyday (detail); the rare reasons are shown
            print(f"[{'solo' if why.startswith(TOO_SOON) else 'initiative'}] kept an idle line to herself: {why}")
        return False
    plan = compose(luna, solo, now, through_noise=bool(room.hold))
    solo.queued(now, TTL_S)
    spark = f', spark "{plan.spark}"' if plan.spark else ""
    print(f"[solo] quiet for {now - (solo.silence_from or now):.0f} s: an idle line of her own ({plan.kind}{spark})")
    luna.enqueue_prompt("", ttl=TTL_S, tag=TAG, priority=luna.IDLE_PRIORITY, make=_maker(luna, solo, plan))
    return True


async def loop(luna, every: float = TICK_S):
    of(luna).kept(time.time())              # her first silence starts when her brain does
    while True:
        await asyncio.sleep(every)
        try:
            await tick(luna)
        except Exception:
            log.exception("solo talk failed")


async def idle_loop(luna):
    """The ONE loop that makes her speak in a silence: solo talk, or (VRCHAT_SOLO_TALK=false) her
    old idle thought. vrchat_luna.run starts this in place of mind_loop."""
    await (loop(luna) if enabled() else luna.mind_loop())
