"""Solo talk: after 15 to 30 s of quiet she says a line of her own, without yapping.
The timer (pure: time and dice are passed in), the model on this PC (a stand-in Ollama) and the
wiring into her real conductor, reply path and brain, with a stand-in model stream, voice and
VRChat. Offline: no API call, no audio device, no OSC."""
import asyncio
import contextlib
import io
import os
import random
import sys
import time
import types
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import luna  # noqa: E402,F401  (loads the owner's .env: the keys under test are set AFTER this)
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from luna import console_view  # noqa: E402
from platforms.vrchat import solo_talk as st  # noqa: E402

KEYS = ("VRCHAT_SOLO_TALK", "VRCHAT_SOLO_MIN_S", "VRCHAT_SOLO_MAX_S", "VRCHAT_SOLO_MAX_BACKOFF",
        "VRCHAT_SOLO_CLOUD_PER_HOUR", "VRCHAT_SOLO_LOCAL", "VRCHAT_REPLY_CHANCE", "VRCHAT_CONVO_WINDOW_S",
        "VRCHAT_INITIATIVE_BUDGET", "VRCHAT_INITIATIVE_PER_HOUR", "VRCHAT_INITIATIVE_GAP_S",
        "VRCHAT_INITIATIVE_BACKUP_REST_S", "LUNA_LOCAL_BACKUP", "VRCHAT_QUIET_MODE", "VRCHAT_CROWD",
        "LUNA_STATEMENT_ENDINGS", "LUNA_VARIETY", "VRCHAT_DROP_STALE_REPLY", "VRCHAT_WAIT_TURN", "VRCHAT_ONE_REPLY")
for key in KEYS:
    os.environ.pop(key, None)
os.environ["LUNA_WEB"] = "false"              # nothing here may reach the web
os.environ["LUNA_JOKES"] = "false"            # nor read real posts, or use up the ones she has kept
os.environ["LUNA_GEMINI_BACKUP"] = "false"
os.environ["OLLAMA_MODEL"] = "tiny-test-model"

T0 = 1_000_000.0
R = st.Room


class Dice:
    """A random source that counts its draws: `uniform` lands this share of the way from lo to hi."""

    def __init__(self, share=0.5):
        self.share, self.draws, self.asked = share, 0, None

    def uniform(self, lo, hi):
        self.draws += 1
        self.asked = (lo, hi)
        return lo + (hi - lo) * self.share


def said(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = fn()
    return out, buf.getvalue()


# ── 1. the settings, in one place, and their defaults ──
assert st.enabled() is True, "the owner asked for it: on unless switched off"
solo = st.SoloTalk.from_env()
assert (solo.min_s, solo.max_s, solo.max_backoff) == (15.0, 30.0, 8.0), vars(solo)
assert st.cloud_cap() == 12, "the owner's number: 12 cloud-paid idle lines an hour"
os.environ.update(VRCHAT_SOLO_TALK="false", VRCHAT_SOLO_MIN_S="40", VRCHAT_SOLO_MAX_S="20",
                  VRCHAT_SOLO_MAX_BACKOFF="4", VRCHAT_SOLO_CLOUD_PER_HOUR="5")
assert st.enabled() is False
solo = st.SoloTalk.from_env()
assert (solo.min_s, solo.max_s, solo.max_backoff) == (20.0, 40.0, 4.0), "min and max the wrong way round"
assert st.cloud_cap() == 5
os.environ.update(VRCHAT_SOLO_MIN_S="soon", VRCHAT_SOLO_MAX_S="-4", VRCHAT_SOLO_MAX_BACKOFF="0.2",
                  VRCHAT_SOLO_CLOUD_PER_HOUR="lots")
solo = st.SoloTalk.from_env()
assert (solo.min_s, solo.max_s, solo.max_backoff) == (15.0, 30.0, 8.0), "nonsense keeps the default"
assert st.cloud_cap() == 12
for raw, want in (("0", None), ("", None), ("off", 0), ("none", 0), ("30", 30)):
    os.environ["VRCHAT_SOLO_CLOUD_PER_HOUR"] = raw
    assert st.cloud_cap() == want, (raw, st.cloud_cap())     # 0 / empty: no cap. off: never a cloud-paid line
for key in KEYS:
    os.environ.pop(key, None)
print("settings and defaults OK")

# ── 2. the silence timer: one wait per silence, counted from the last voice ──
dice = Dice(0.5)
solo = st.SoloTalk(rng=dice)
quiet = R(heard_ts=T0, person_ts=T0)
assert not solo.due(T0 + 1, quiet)
assert dice.draws == 1 and dice.asked == (15.0, 30.0) and solo.wait_s == 22.5, (dice.draws, dice.asked, solo.wait_s)
for dt in (2, 5, 10, 14.9, 20, 22.4):
    assert not solo.due(T0 + dt, quiet), f"spoke after {dt} s of a 22.5 s wait"
assert dice.draws == 1 and solo.wait_s == 22.5, "the wait was picked again on a check"
assert solo.due(T0 + 22.5, quiet) and solo.due(T0 + 24, quiet)
assert dice.draws == 1
for seed in range(200):
    one = st.SoloTalk(rng=random.Random(seed))
    one.due(T0, quiet)
    assert 15.0 <= one.wait_s <= 30.0, one.wait_s
# somebody says something ten seconds in: a new silence, a new wait, counted from there
other = R(heard_ts=T0 + 10, person_ts=T0 + 10)
dice.share = 0.0
assert not solo.due(T0 + 24, other), "she talked 14 s after someone else did"
assert dice.draws == 2 and solo.wait_s == 15.0 and solo.silence_from == T0 + 10
assert not solo.due(T0 + 24.9, other) and solo.due(T0 + 25, other) and dice.draws == 2
print("one wait per silence OK")

# ── 3. she never starts while she may not, and the count begins when that is over ──
dice = Dice(0.0)                                         # every first wait is 15 s
solo = st.SoloTalk(rng=dice)
for why in ("she is speaking", "she is working out a reply", "a line is waiting", "someone is speaking",
            "her window is on the wrong account", "she was told to be quiet", "nobody else is here"):
    assert not solo.due(T0 + 100, R(heard_ts=T0, blocked=why)), why
assert dice.draws == 0, "no wait to pick while she may not start anyway"
assert not solo.due(T0 + 101, R(heard_ts=T0)), "the moment the reason was gone she blurted it out"
assert dice.draws == 1 and solo.silence_from == T0 + 100
assert not solo.due(T0 + 114.9, R(heard_ts=T0)) and solo.due(T0 + 115, R(heard_ts=T0))
# her own voice: the clock starts when the sound has finished, not when the line was queued or begun
solo = st.SoloTalk(rng=Dice(0.0))
assert not solo.due(T0 + 1, R(heard_ts=T0))
for dt in (10, 12, 14, 16, 18):                          # a reply of hers, queued at +10, audible until +18
    assert not solo.due(T0 + dt, R(heard_ts=T0, blocked="she is speaking"))
ended = R(heard_ts=T0 + 18.4)                            # the body says: her audio finished at +18.4
assert not solo.due(T0 + 19, ended) and solo.silence_from == T0 + 18.4
assert not solo.due(T0 + 33.3, ended), "counted from the start of her line, not from the end of its sound"
assert solo.due(T0 + 33.4, ended)
# a sound in her VRChat that may be a voice: she lets it finish, the count is not started again, and a
# noise that never turns into words (a fountain, footsteps) cannot keep her silent for good
solo = st.SoloTalk(rng=Dice(0.0))
noise = R(heard_ts=T0, hold="a sound that may be a voice")
for dt in (1, 14, 15, 20, 15 + st.HOLD_S - 0.1):
    assert not solo.due(T0 + dt, noise), f"she talked over a sound after {dt} s"
assert solo.picks == 1 and solo.silence_from == T0, "a noise restarted her wait"
assert solo.due(T0 + 15 + st.HOLD_S, noise), "a noise that never became words silenced her for good"
solo = st.SoloTalk(rng=Dice(0.0))
assert not solo.due(T0 + 16, noise) and solo.due(T0 + 16.5, R(heard_ts=T0)), "the sound stopped: she may go"
assert 8.0 <= st.HOLD_S <= 20.0
print("never starts while blocked, counts from the end of her voice OK")


# ── 4. back-off: each idle line nobody answers doubles the next wait, up to 8x; speech resets it ──
def say_one(solo, t, person_ts=T0):
    """She waits out this silence and says one idle line (3 s of sound). Returns (the wait, when it ended)."""
    room = R(heard_ts=t, person_ts=person_ts)
    assert not solo.due(t + 0.5, room)
    wait, times = solo.wait_s, solo.backoff
    assert solo.due(t + wait, room)
    solo.queued(t + wait, ttl=5.0)
    assert not solo.due(t + wait + 1, room), "a second line queued behind the first"
    solo.picked()
    end = t + wait + 3.0
    solo.said(end, f"line at {end}")
    return wait, times, end


solo = st.SoloTalk(rng=Dice(0.5))
t, waits, mults = T0, [], []
for _ in range(6):
    wait, times, t = say_one(solo, t)
    waits.append(wait), mults.append(times)
assert waits == [22.5, 45.0, 90.0, 180.0, 180.0, 180.0], waits
assert mults == [1.0, 2.0, 4.0, 8.0, 8.0, 8.0], mults
assert solo.unanswered == 6 and solo.backoff == 8.0
# her own voice, or a noise in the world, is not an answer
assert not solo.due(t + 1, R(heard_ts=t + 0.5, person_ts=T0)) and solo.backoff == 8.0 and solo.wait_s == 180.0
# someone speaks (to her or not): back to normal
room = R(heard_ts=t + 50, person_ts=t + 50)
assert not solo.due(t + 51, room)
assert solo.unanswered == 0 and solo.backoff == 1.0 and solo.wait_s == 22.5, (solo.unanswered, solo.wait_s)
assert solo.due(t + 72.5, room)
# the owner's "max backoff" setting
solo = st.SoloTalk(max_backoff=2, rng=Dice(0.5))
t, waits = T0, []
for _ in range(4):
    wait, _times, t = say_one(solo, t)
    waits.append(wait)
assert waits == [22.5, 45.0, 45.0, 45.0], waits
solo = st.SoloTalk(max_backoff=1, rng=Dice(0.5))
assert [say_one(solo, T0 + 100 * k)[0] for k in range(3)] == [22.5, 22.5, 22.5], "1 = no back-off"
print("back-off doubles to 8x and resets when someone speaks OK")

# ── 5. a line that came to nothing: no count, a fresh wait ──
solo = st.SoloTalk(rng=Dice(0.0))
room = R(heard_ts=T0)
solo.due(T0, room)
assert solo.due(T0 + 15, room)
solo.queued(T0 + 15, ttl=5.0)                            # ... and it goes stale in her queue
assert not solo.due(T0 + 19, room)
assert not solo.due(T0 + 21, room), "the dropped line was queued again at once"
assert solo.unanswered == 0 and solo.silence_from == T0 + 21
assert solo.due(T0 + 36, room)
solo.queued(T0 + 36, ttl=5.0), solo.picked()             # picked up, but kept to herself (someone spoke, no line)
assert not solo.due(T0 + 50, room), "picked up by the conductor: it is not stale"
solo.kept(T0 + 51)
assert solo.unanswered == 0 and solo.backoff == 1.0 and not solo.due(T0 + 52, room) and not solo.due(T0 + 65.9, room)
assert solo.due(T0 + 66, room)
print("a line that came to nothing OK")


# ── 6. the worst case, counted: a room that never answers ──
def silent_hour(solo, seconds=3600.0, line_s=3.0):
    t, heard, lines = T0, T0, []
    while t < T0 + seconds:
        if solo.due(t, R(heard_ts=heard, person_ts=T0)):
            solo.queued(t, 5.0), solo.picked()
            t += line_s
            solo.said(t, "x")
            heard = t
            lines.append(t - T0)
        t += 0.5
    return lines


counts = [len(silent_hour(st.SoloTalk(rng=random.Random(seed)))) for seed in range(30)]
assert 15 <= min(counts) and max(counts) <= 30, counts   # a line every 2 to 4 minutes once she is at 8x
first = silent_hour(st.SoloTalk(rng=Dice(0.5)))[:4]
assert first == [25.5, 73.5, 166.5, 349.5], first      # waits of 22.5, 45, 90 and 180 s, 3 s of line each
print(f"an hour of silence: {min(counts)} to {max(counts)} idle lines OK")

# ── 7. sparks: a concrete hook for every line, and none of them twice in a row of many ──
pool = st.load_sparks()
assert len(pool) >= 36 and len(set(pool)) == len(pool), len(pool)
assert all(2 <= len(s.split()) <= 12 and not s.startswith("#") for s in pool), [s for s in pool if len(s.split()) > 12]
banned = ("my code", "my circuits", "vibes", "metaverse", "buckle up", "bring it on")
assert not [s for s in pool if any(b in s.lower() for b in banned)], "a spark with one of her banned phrases"
for seed in range(10):
    sparks = st.Sparks(pool, random.Random(seed))
    drawn = [sparks.next() for _ in range(len(pool) * 3)]
    most = int(len(pool) * 0.8)
    for i in range(len(drawn) - most):
        window = drawn[i:i + most]
        assert len(set(window)) == len(window), "a spark came back before most of the pool was used"
    assert set(drawn) == set(pool), "some sparks are never picked"
assert st.Sparks(["only one"], random.Random(1)).next() == "only one"
assert st.Sparks([], random.Random(1)).next() == ""
missing = st.load_sparks(Path("no_such_file.txt"))
assert missing and missing == list(st.FALLBACK_SPARKS), "no file: she still has a few"
print(f"{len(pool)} sparks, none reused early OK")

# ── 8. what she is asked to say: one instruction per type, Neuro-style, inside her rules ──
talking = st.Scene(world="The Black Cat", sight="a neon bar with a pool table", names=("Kai", "Mika"), talked_ago_s=40.0)
bare = st.Scene()
picks = [st.pick_kind(talking, (), random.Random(s)) for s in range(300)]
assert set(picks) == {"thread", "thought", "place", "question"}, set(picks)
assert set(st.pick_kind(bare, (), random.Random(s)) for s in range(200)) == {"thought", "question"}, \
    "no talk to continue and nothing real to see: only her own thoughts and questions are left"
assert "thread" not in {st.pick_kind(st.Scene(talked_ago_s=900.0), (), random.Random(s)) for s in range(200)}, \
    "a conversation from a quarter of an hour ago is not 'the last topic'"
assert "place" not in {st.pick_kind(st.Scene(names=("Kai",)), (), random.Random(s)) for s in range(200)}, \
    "surroundings without real data"
again = sum(st.pick_kind(talking, ("thought",), random.Random(s)) == "thought" for s in range(600)) / 600
fresh = sum(st.pick_kind(talking, ("place",), random.Random(s)) == "thought" for s in range(600)) / 600
assert again < fresh / 2, f"the same kind of line twice in a row: {again:.2f} vs {fresh:.2f}"
rng = random.Random(4)
SPARK = "a rule you'd make if you ran this world"
texts = {kind: st.instruction(kind, talking, SPARK, (), rng) for kind in st.KINDS}
assert len(set(texts.values())) == 4, "each type has its own instruction"
for kind, p in texts.items():
    assert p.startswith("[System:") and p.endswith("]"), p            # the brain never stores these as a turn
    low = p.lower()
    assert "never explain the joke" in low and "straight face" in low, p
    assert "never mean" in low or "nobody here is the butt" in low, p
    assert "invent nothing about real people" in low and "silence" in low, p
    assert len(p) < 1100, (kind, len(p))
    for b in banned + ("neuro", "vedal", "streamer"):
        assert b not in low, f"{kind}: '{b}' in the instruction"
    assert "\u2014" not in p, "an em-dash in text she reads"
assert SPARK in texts["thought"] and SPARK in texts["question"] and "word for word" in texts["thought"]
assert SPARK not in texts["thread"] and SPARK not in texts["place"], "a spark where the hook is real: the talk, the place"
assert "1 or 2 short sentences" in texts["thought"] and "1 or 2 short sentences" in texts["thread"]
assert "question" in texts["question"].lower() and "whole line" in texts["question"]
assert all("may end on a question" not in texts[k] and "not a question" in texts[k].lower() for k in ("thread", "thought", "place"))
assert "The Black Cat" in texts["place"] and "neon bar" in texts["place"] and "Kai, Mika" in texts["place"]
assert "add no details" in texts["place"]
blind = st.instruction("place", st.Scene(world="The Black Cat"), SPARK, (), rng)
assert "neon" not in blind and "you can see" not in blind.lower(), f"she would describe a room she has not seen: {blind}"
angles = {st.instruction("thought", bare, SPARK, (), random.Random(s)) for s in range(80)}
assert len(angles) >= 4, "the thought type has several angles (opinion, scheme, hypothetical, fake fact, tiny story)"
# her last few idle lines ride along as "something different from these"
said_lately = ("I have decided the ceiling is the best part of this world.", "Socks are a scam and I can prove it.")
p = st.instruction("thought", bare, SPARK, said_lately, rng)
assert all(line in p for line in said_lately) and "different from" in p.lower(), p
assert "different from" not in texts["thought"].lower(), "nothing to avoid yet"
long_line = "word " * 80
assert len(st.instruction("thought", bare, SPARK, (long_line, long_line, long_line), rng)) < 1100
solo = st.SoloTalk(rng=Dice(0.5))
for n in range(6):
    solo.said(T0 + n, f"idle line number {n}")
assert list(solo.recent) == [f"idle line number {n}" for n in (3, 4, 5)], "the last three, oldest first"
print("what she is asked to say OK")


# ── 9. replying to people: the owner's two numbers, in the rules that already decide (crowd.py) ──
from luna.core.intent import is_luna_mentioned  # noqa: E402
from platforms.vrchat import crowd  # noqa: E402

LINE = "that boss fight was so hard"      # said in the room, to nobody in particular


def pair(since, roll, c=None, now=T0, text=LINE, named=False):
    """A line her VRChat ears heard with one other player around; she last spoke `since` s ago."""
    return (c or crowd.Crowd()).hear("Someone nearby", text, now, named=named, size="pair",
                                     since_spoke=since, rng=lambda: roll)


assert crowd.reply_chance() == 0.20 and crowd.convo_window_s() == 30.0
# her name, however the recogniser spells it
for heard in ("Luna what is that", "hey loona", "Lunah, come here", "louna look at this", "ok luner", "@luna hi",
              "Luna's hat is nice", "thanks Lunaa"):
    assert is_luna_mentioned(heard), heard
for heard in ("the lunch was nice", "balloon animals", "I love tuna", "what a lunatic", "a lunar eclipse"):
    assert not is_luna_mentioned(heard), heard
assert pair(100.0, 0.99, text="luna", named=True).speak
# she is in a conversation (she spoke in the last 30 s): the next line is answered, said to her or not
assert pair(5.0, 0.99).speak and pair(5.0, 0.99).reason == "follow-up" and pair(29.9, 0.99).speak
# otherwise: about one line in five
assert pair(30.1, 0.19).speak and pair(30.1, 0.19).reason == "chime" and not pair(30.1, 0.21).speak
got = sum(crowd.Crowd().hear("Someone nearby", LINE, T0, named=False, size="pair", since_spoke=90.0).speak
          for _ in range(4000)) / 4000
assert 0.17 < got < 0.23, got
assert not pair(5.0, 0.0, text="oh no").speak, "a scrap of two words is still not a turn"
# the two settings
os.environ["VRCHAT_REPLY_CHANCE"] = "0.5"
assert pair(90.0, 0.49).speak and not pair(90.0, 0.51).speak
os.environ["VRCHAT_REPLY_CHANCE"] = "0"
assert not pair(90.0, 0.0).speak and pair(5.0, 0.99).speak, "0: only what is said to her, or mid-conversation"
os.environ["VRCHAT_REPLY_CHANCE"] = "1"
assert pair(90.0, 0.999).speak
os.environ["VRCHAT_REPLY_CHANCE"] = "often"
assert crowd.reply_chance() == 0.20
os.environ.pop("VRCHAT_REPLY_CHANCE")
os.environ["VRCHAT_CONVO_WINDOW_S"] = "10"
assert pair(8.0, 0.99).speak and not pair(12.0, 0.99).speak
os.environ["VRCHAT_CONVO_WINDOW_S"] = "0"
assert not pair(1.0, 0.99).speak, "0: she never counts as mid-conversation"
os.environ.pop("VRCHAT_CONVO_WINDOW_S")
# it must not feed itself: two "probably for her" replies in a row, then a clear sign or the dice
c = crowd.Crowd()
c.replied("Someone nearby", T0, why="follow-up")
assert pair(3.0, 0.99, c, now=T0 + 3).speak
c.replied("Someone nearby", T0 + 5, why="follow-up")
assert not pair(3.0, 0.99, c, now=T0 + 8).speak, "a third reply in a row to talk that may not be for her"
assert pair(3.0, 0.1, c, now=T0 + 8).speak, "the dice still count"
assert pair(3.0, 0.99, c, now=T0 + 8, text="what do you think").speak, "said to her: always"
c.replied("Someone nearby", T0 + 10, why="addressed")
assert pair(3.0, 0.99, c, now=T0 + 13).speak, "a clear line starts the count again"
# she asked something (an idle question, say): the next line is the answer, however short
c = crowd.Crowd()
c.replied(None, T0, asked=True, world=True)
d = pair(4.0, 0.99, c, now=T0 + 4, text="Monday")
assert d.speak and d.reason == "answer" and d.hard, d
assert not pair(6.0, 0.99, c, now=T0 + 6, text="oh no").speak, "one line claims the answer"
c.replied(None, T0 + 100, asked=True, world=True)
assert not pair(13.0, 0.99, c, now=T0 + 113, text="Monday").speak, "twelve seconds later it is no answer"
# a group: "mid-conversation with someone" is the same window (it was 20 s)
FOUR = ["Mika", "Zed", "Rin", "Bo"]


def group_partner(ago):
    c = crowd.Crowd()
    c.replied("Mika", T0, why="named")
    return c.hear("Mika", "what do you think about that one", T0 + ago, named=False, size="group", players=FOUR)


assert group_partner(25.0).reason == "partner" and group_partner(31.0).reason != "partner"
os.environ["VRCHAT_CONVO_WINDOW_S"] = "20"
assert group_partner(25.0).reason != "partner"
os.environ.pop("VRCHAT_CONVO_WINDOW_S")
# Kai's own microphone is decided as before: alone with her every line is hers
assert crowd.mic_for_luna("that boss fight was so hard", False, [], 3.0, 90.0).speak
assert not crowd.mic_for_luna("yeah I went there last week", False, ["Mika"], 3.0, 20.0).speak
print("replying to people: her name, mid-conversation, one in five OK")


# ── 10. the model on this PC, asked on purpose: no cloud request ──
from luna import local_model as lm  # noqa: E402
from luna.brain import AIHandler  # noqa: E402
from luna.variety import VarietyTracker  # noqa: E402


class Ollama:
    """Stands in for ollama.Client: what is pulled, what is loaded, and every chat request."""

    def __init__(self, pulled=(), loaded=(), answer="[emo:happy] The floor here is suspiciously clean.",
                 error=None, down=False):
        self.pulled, self.loaded, self.answer, self.error, self.down = set(pulled), set(loaded), answer, error, down
        self.chats, self.looks, self.load_s = [], 0, 0.0

    def _models(self, names):
        self.looks += 1
        if self.down:
            raise ConnectionError("Failed to connect to Ollama. Please check that Ollama is downloaded, running and accessible.")
        return {"models": [{"name": n, "model": n} for n in sorted(names)]}

    def ps(self):
        return self._models(self.loaded)

    def list(self):
        return self._models(self.pulled)

    def chat(self, **kw):
        self.chats.append(kw)
        if kw.get("options") == {"num_predict": 1}:
            time.sleep(self.load_s)                          # loading a model into memory takes a while
        if self.error is not None:
            raise self.error
        self.loaded.add(kw["model"])
        return {"message": {"content": self.answer}}


class NoCloud:
    """A Groq client that must never be asked."""

    def __init__(self):
        self.calls = 0
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls += 1
        raise AssertionError("a cloud request was made")


def new_brain(client=None):
    ai = object.__new__(AIHandler)
    ai.provider, ai.model, ai.primary_model, ai._primary_retry_at, ai.groq_out_at = "groq", "model-a", "model-a", 0.0, 0.0
    ai.client = client or NoCloud()
    ai.memory, ai.variety, ai.session_mood = deque(maxlen=8), VarietyTracker(), "calm"
    ai.last_action = ai.last_emotion = None
    ai._build_system_prompt = lambda mood, query="": "SYS"
    ai.long_term_memory = types.SimpleNamespace(maybe_remember=lambda who, text: None)
    return ai


# nothing pulled (this PC today): missing, with the one command that fixes it, and nothing is ever asked
box = Ollama()
m = lm.LocalModel(client=box)
assert m.name == "tiny-test-model" and m.stale(T0)
assert m.look(T0) == lm.MISSING and "ollama pull tiny-test-model" in m.why, m.why
assert not m.stale(T0 + 60) and m.stale(T0 + 121), "a missing model is looked for again after two minutes"
assert m.warm() is False and m.ask([{"role": "user", "content": "hi"}], 40, 0.7) is None and not box.chats
# Ollama is not running at all
m = lm.LocalModel(client=Ollama(down=True))
assert m.look(T0) == lm.MISSING and "Ollama" in m.why and "running" in m.why, m.why
# pulled but not in memory: asleep; warm() loads it in the background with a one-token request
box = Ollama(pulled={"tiny-test-model"})
m = lm.LocalModel(client=box)
assert m.look(T0) == lm.ASLEEP and not box.chats
assert m.ask([{"role": "user", "content": "hi"}], 40, 0.7) is None and not box.chats, "asked a model that is not loaded"
with contextlib.redirect_stdout(io.StringIO()):
    assert m.warm() is True
    m.wait(5.0)
assert m.state == lm.READY, (m.state, m.why)
load = box.chats[0]
assert load["model"] == "tiny-test-model" and load["options"] == {"num_predict": 1} and load["keep_alive"], load
assert m.warm() is False and len(box.chats) == 1, "loaded twice"
# in memory: one answer, with a timeout's worth of options, and never more words than a line needs
MESSAGES = [{"role": "system", "content": "be Luna"}, {"role": "user", "content": "[System: say one thing]"}]
out = m.ask(MESSAGES, 40, 0.7)
assert out == box.answer, out
ask = box.chats[-1]
assert ask["messages"] == MESSAGES and ask["options"] == {"temperature": 0.7, "num_predict": 40} and ask["keep_alive"], ask
assert lm.LocalModel(client=Ollama(loaded={"tiny-test-model"})).look(T0) == lm.READY
assert lm.LocalModel("tiny", client=Ollama(loaded={"tiny:latest"})).look(T0) == lm.READY, "a name without a tag"
assert lm.LocalModel("Tiny:Latest", client=Ollama(pulled={"tiny:latest"})).look(T0) == lm.ASLEEP
# it fails or says nothing: None, the reason, and she looks again before the next try
for bad in (Ollama(loaded={"tiny-test-model"}, error=RuntimeError("model runner has stopped")),
            Ollama(loaded={"tiny-test-model"}, answer="   ")):
    m = lm.LocalModel(client=bad)
    assert m.look(T0) == lm.READY and not m.stale(T0 + 5)
    assert m.ask(MESSAGES, 40, 0.7) is None and m.why and m.stale(T0 + 5), m.why
# LUNA_LOCAL_BACKUP=false: the owner wants no local model loaded. Not looked for, not loaded, not asked
os.environ["LUNA_LOCAL_BACKUP"] = "false"
box = Ollama(pulled={"tiny-test-model"}, loaded={"tiny-test-model"})
m = lm.LocalModel(client=box)
assert m.look(T0) == lm.MISSING and "LUNA_LOCAL_BACKUP" in m.why and box.looks == 0
assert m.warm() is False and m.ask(MESSAGES, 40, 0.7) is None and not box.chats
os.environ.pop("LUNA_LOCAL_BACKUP")
print("the model on this PC: looked for, loaded, asked OK")

# her whole brain around it: prompt, history, tags, memory, and the cloud is never asked
box = Ollama(loaded={"tiny-test-model"}, answer="[emo:smug][action:point] Kai's code still has my fingerprints on it. "
                                                 "And a second sentence for luck.")
m = lm.LocalModel(client=box)
m.look(T0)
ai = new_brain()
ai.memory.extend([{"role": "user", "content": "[Kai]: did you break the build"},
                  {"role": "assistant", "content": "It was broken when I found it."}])
heard = []
PROMPT = "[System: Nobody has said anything for a moment. Say one thing.]"
with contextlib.redirect_stdout(io.StringIO()):
    full = lm.on_this_pc(ai, m).generate_response_stream(PROMPT, "VRChat", "System", lambda t, e: heard.append((t, e)))
assert ai.client.calls == 0, "a cloud request for a line from the local model"
assert heard and heard[0] == ("Kai's code still has my fingerprints on it.", "smug"), heard
assert full and all("[" not in t for t, _ in heard), "a tag reached her voice"
sent = box.chats[-1]
assert sent["messages"][0] == {"role": "system", "content": "SYS"} and sent["messages"][-1]["content"] == PROMPT
assert [x["content"] for x in sent["messages"][1:3]] == ["[Kai]: did you break the build", "It was broken when I found it."], \
    "she lost the thread of the conversation"
assert sent["options"]["num_predict"] <= lm.LINE_TOKENS < 110, sent["options"]
assert ai.last_emotion == "smug" and ai.last_action == "point", (ai.last_emotion, ai.last_action)
history = [x["content"] for x in ai.memory]
assert history[-2] == "(no one spoke; you said this on your own)" and history[-1] == full, history
assert ai.variety.is_repeat("Kai's code still has my fingerprints on it."), "she would say it again"
# a line nobody will hear leaves no trace (the brain's `ticket`, as for a dropped reply)
ai, heard = new_brain(), []
gone = types.SimpleNamespace(dropped=False, settle=lambda: False)
with contextlib.redirect_stdout(io.StringIO()):
    out = lm.on_this_pc(ai, m).generate_response_stream(PROMPT, "VRChat", "System", lambda t, e: heard.append(t), ticket=gone)
assert out is None and heard and not ai.memory, (out, list(ai.memory))
ai, heard = new_brain(), []
gone = types.SimpleNamespace(dropped=True, settle=lambda: False)
with contextlib.redirect_stdout(io.StringIO()):
    out = lm.on_this_pc(ai, m).generate_response_stream(PROMPT, "VRChat", "System", lambda t, e: heard.append(t), ticket=gone)
assert out is None and not heard and not ai.memory, "someone spoke while it was writing: not a word of it"
# the local model has nothing to say: no line, no error shouted, the cloud still not asked
m = lm.LocalModel(client=Ollama(loaded={"tiny-test-model"}, error=TimeoutError("timed out")))
m.look(T0)
ai, heard = new_brain(), []
out, shown = said(lambda: lm.on_this_pc(ai, m).generate_response_stream(PROMPT, "VRChat", "System", lambda t, e: heard.append(t)))
assert out is None and not heard and not ai.memory and ai.client.calls == 0 and "error" not in shown.lower(), shown
print("her brain around the local model: same prompt path, no cloud request OK")


# ── 11. the body: what "someone is speaking" and "nobody is here" mean ──
import tempfile  # noqa: E402

from luna import endings  # noqa: E402
from platforms.vrchat import ear_gate, initiative  # noqa: E402

vl.LATENCY_LOG_PATH = Path(tempfile.gettempdir()) / "luna_latency_test.jsonl"
KAI = "KaiMainAccount"


class Stream:
    """A model reply arriving word by word, like Groq's stream."""

    def __init__(self, words, gap):
        self.words, self.gap, self.closed, self.sent = words, gap, False, 0

    def __iter__(self):
        for word in self.words:
            time.sleep(self.gap)
            if self.closed:
                return
            self.sent += 1
            yield types.SimpleNamespace(choices=[types.SimpleNamespace(
                delta=types.SimpleNamespace(content=word + " "), finish_reason=None)])

    def close(self):
        self.closed = True


class Cloud:
    """Stands in for the Groq client: counts the requests and streams a fixed reply."""

    def __init__(self, reply="[emo:smug] I have decided the moon is mine now. Nobody else was using it. "
                             "A third sentence nobody asked for.", gap=0.005):
        self.reply, self.gap, self.asked, self.streams = reply, gap, [], []
        self.chat = types.SimpleNamespace(completions=self)

    def create(self, stream=True, **kw):
        self.asked.append(kw["messages"])
        self.streams.append(Stream(self.reply.split(), self.gap))
        return self.streams[-1]


def new_luna(cloud=None, players=(KAI,), local=None, wait=0.15):
    me = object.__new__(vl.LunaInVRChat)
    me.ai = new_brain(cloud or Cloud())
    me.ai.endings = endings.EndingGuard()
    me.voice, me.chatbox, me.spoken = None, [], []
    tracker = types.SimpleNamespace(
        set_speaking=lambda s, voiced=False: None, set_speech_envelope=lambda *a: None, set_emotion=lambda e: None,
        set_thinking=lambda t: None, end_hold_pose=lambda: None, think_side=1.0, speaking=False)

    async def perform(action):
        return None

    async def say(text):
        me.spoken.append(text)
        await asyncio.sleep(0.02)

    me.osc = types.SimpleNamespace(
        vr_tracker=tracker, typing=lambda on: None, apply_emotion_face=lambda e: None, settle_look=lambda: None,
        send_chatbox=me.chatbox.append, perform=perform, set_eyes=lambda **k: None, say=say)
    me.room = {"world": "The Black Cat", "players": list(players), "mode": "idle", "last_action": None}
    me.wrong, me.sight = False, None
    me.world = types.SimpleNamespace(
        wrong_account=lambda: me.wrong, snapshot=lambda: dict(me.room, players=list(me.room["players"])),
        other_players=lambda: [p for p in me.room["players"] if p != KAI], fresh_scene=lambda: me.sight,
        record_action=lambda a: None, set_behavior=lambda *a: None, display_name=lambda p: "Kai" if p == KAI else p)
    me.events, me.loop = asyncio.PriorityQueue(), asyncio.get_running_loop()
    me.args, me.quiet = types.SimpleNamespace(wake_word=False, think_every=30), vl.quiet_mode.QuietMode()
    me.use_ptt = me.thinking = me.speaking = me.busy = False
    me.vision, me._recent_self, me._last_speak_end_ts, me._last_question_ts = None, [], 0.0, 0.0
    me._kai_voice_log, me._kai_mic_log, me._world_voice_log = (ear_gate.ActivityLog() for _ in range(3))
    me._kai_voice_seen, me._others_spoke_ts, me.last_user_activity, me.last_activity = True, 0.0, 0.0, 0.0
    me.crowd = me.games = None
    me.solo = st.SoloTalk(min_s=wait, max_s=wait, rng=Dice(0.5))
    me.local_model = local or lm.LocalModel(client=Ollama())      # nothing pulled, as on this PC today
    me.answered = []

    async def respond(user, text, timing=None):                   # stands in for her reply to a person
        me.last_activity = me.last_user_activity = time.time()
        me.answered.append((user, text))
    me.respond = respond
    return me


def hears(me, text, user="Kai", src="mic", ago=0.3):
    now = time.time()
    me._on_heard(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user=user, text=text, heard=True, ttl=vl.CHAT_TTL_S,
                              timing={"src": src, "spoke_end": now - ago, "heard": now - ago + 0.1, "stt": now}))


async def until(cond, limit=10.0):
    end = time.time() + limit
    while not cond() and time.time() < end:
        await asyncio.sleep(0.01)
    assert cond(), "timed out"


async def goes_quiet(me):
    """Her last line has just ended and nobody says anything for the length of her wait.
    True: an idle line was queued."""
    me._last_speak_end_ts = time.time()
    assert not await st.tick(me), "she spoke the moment her last line ended"
    await asyncio.sleep(0.16)
    return await st.tick(me)


async def body_senses():
    me = new_luna()
    now = time.time()
    assert st.sense(me, now).blocked is None
    for setup, undo, why in [
        (lambda: setattr(me, "speaking", True), lambda: setattr(me, "speaking", False), "she is speaking"),
        (lambda: setattr(me, "busy", True), lambda: setattr(me, "busy", False), "working out a reply"),
        (lambda: setattr(me, "thinking", True), lambda: setattr(me, "thinking", False), "working out a reply"),
        (lambda: setattr(me, "wrong", True), lambda: setattr(me, "wrong", False), "wrong account"),
        (lambda: setattr(me.quiet, "until", now + 60), lambda: setattr(me.quiet, "until", 0.0), "told to be quiet"),
        (lambda: setattr(me, "games", types.SimpleNamespace(active=True)), lambda: setattr(me, "games", None), "game"),
        (lambda: me.room.update(players=[]), lambda: me.room.update(players=[KAI]), "nobody else is in this instance"),
        (lambda: me.events.put_nowait(vl.LunaEvent(priority=vl.P_EVENT, kind="prompt", ttl=5.0, tag="t", text="x")),
         lambda: me.events.get_nowait(), "waiting in her queue"),
    ]:
        setup()
        got = st.sense(me, now).blocked
        assert got and why in got, (why, got)
        undo()
        assert st.sense(me, now).blocked is None, why
    assert st.sense(me, now, mine=True).blocked is None
    me.busy = True                                           # inside her own idle turn the conductor is hers
    assert st.sense(me, now, mine=True).blocked is None and st.sense(me, now).blocked
    me.busy = False
    # someone is speaking right now: Kai's avatar voice, or a voice in her VRChat whose words are still coming
    me._kai_voice_log.mark(now - 0.2)
    room = st.sense(me, now)
    assert room.blocked == "someone is speaking" and room.person_ts == now - 0.2
    assert st.sense(me, now + 2.0).blocked is None
    me = new_luna()
    me._world_voice_log.mark(now - 0.5)
    room = st.sense(me, now)
    assert room.hold == "a sound that may be a voice" and room.blocked is None, room
    assert room.person_ts == 0.0 and room.heard_ts == 0.0, "a noise in the world is not words: it restarts nothing"
    assert st.sense(me, now + 3.0).hold is None
    me = new_luna()
    me._world_voice_log.mark_span(now - 12.0, now)           # a music world: sound without a gap
    room = st.sense(me, now)
    assert room.blocked is None and room.hold is None, "music would keep her silent for good"
    # what counts as a person having spoken (the answer to her idle lines), and what only as a voice
    me = new_luna()
    me._last_speak_end_ts = now - 5
    room = st.sense(me, now)
    assert room.heard_ts == now - 5 and room.person_ts == 0.0, "her own voice is not an answer"
    for mark in (lambda: me._kai_mic_log.mark(now - 4), lambda: setattr(me, "_others_spoke_ts", now - 3),
                 lambda: setattr(me, "last_user_activity", now - 2),
                 lambda: setattr(me, "_heard_lines", [(now - 1, "Mika", "hello there")])):
        before = st.sense(me, now).person_ts
        mark()
        room = st.sense(me, now)
        assert room.person_ts > before and room.heard_ts == room.person_ts, room
    # what is real around her, for the "place" kind
    me = new_luna(players=(KAI, "Mika", "Kai"))
    scene = st.scene_of(me, now)
    assert scene.world == "The Black Cat" and scene.sight == "" and scene.names == ("Kai", "Mika", "Kai"), scene
    me.sight = ("a neon bar with a pool table", 12.0)
    assert st.scene_of(me, now).sight == "a neon bar with a pool table"
    me.room["world"] = "VRChat World"                        # the name she has before she knows the world
    assert st.scene_of(me, now).world == ""


asyncio.run(body_senses())
print("the body: someone speaking, nobody here, what is real OK")


# ── 12. silence -> one idle line through her real conductor and brain; her history has the line only ──
async def silence_triggers():
    cloud = Cloud()
    me = new_luna(cloud)
    conductor = asyncio.create_task(me.conductor_loop())
    me._last_speak_end_ts = time.time()                      # her last reply has just finished
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert not await st.tick(me) and me.events.empty(), "she spoke the moment her last line ended"
        await asyncio.sleep(0.05)
        assert not await st.tick(me) and me.solo.picks == 1, "too early, or the wait was picked again"
        await asyncio.sleep(0.15)
        assert await st.tick(me), "the silence lasted its wait and nothing was queued"
        assert not await st.tick(me), "a second idle line behind the first"
        await until(lambda: me.solo.unanswered == 1)
        end = me._last_speak_end_ts
        assert not await st.tick(me)                         # the next silence: its wait is doubled
    shown = out.getvalue()
    assert me.spoken == ["I have decided the moon is mine now.", "Nobody else was using it."], me.spoken
    assert len(cloud.asked) == 1, "one idle line = one request"
    sent = cloud.asked[0]
    assert sent[0] == {"role": "system", "content": "SYS"}, "the instruction went into her system prompt"
    assert sent[-1]["role"] == "user" and sent[-1]["content"].startswith("[System: Nobody is talking right now")
    # her conversation history: the line as her own, and never the hidden instruction
    history = list(me.ai.memory)
    assert history == [{"role": "user", "content": "(no one spoke; you said this on your own)"},
                       {"role": "assistant", "content": "I have decided the moon is mine now. Nobody else was using it."}], history
    assert not any("Nobody is talking" in m["content"] or "[System" in m["content"] for m in history)
    assert me.ai.variety.is_repeat("I have decided the moon is mine now."), "she would say it again"
    assert list(me.solo.recent) == ["I have decided the moon is mine now. Nobody else was using it."]
    assert me.solo.silence_from == end and abs(me.solo.wait_s - 0.3) < 1e-9, (me.solo.silence_from, end, me.solo.wait_s)
    assert initiative.budget_of(me).used(time.time()) == 1, "a cloud-paid line, counted on the one counter"
    # the log lines the owner asked for
    assert "[solo] next idle line after 0 s of quiet (back-off 1x)" in shown, shown
    assert "[solo] quiet for 0 s: an idle line of her own (" in shown, shown
    assert "luna (solo) [" in shown and "] > I have decided the moon is mine now." in shown, shown
    assert "[solo] said it (cloud, 1 of 12 paid lines this hour). 1 of her own in a row without an answer: back-off 2x" in shown, shown
    assert "(back-off 2x)" in shown.split("said it")[1], shown
    assert "[initiative] solo talk: after 0.15-0.15 s of quiet she says something on her own, each one a cloud request, " \
           "at most 12 an hour and none while her brain is low. No local model: Ollama has no 'tiny-test-model' " \
           "(get it once with: ollama pull tiny-test-model). Off: VRCHAT_SOLO_TALK=false" in shown, shown
    assert shown.count("[initiative] solo talk:") == 1
    # the next idle line (five minutes on: cloud-paid ones are spread out) is told what she said before
    with contextlib.redirect_stdout(io.StringIO()):
        await asyncio.sleep(0.31)
        assert not await st.tick(me) and me.events.empty(), "two cloud-paid idle lines within a second"
        me._solo_cloud_at -= 300.0
        await asyncio.sleep(0.31)
        assert await st.tick(me)
        await until(lambda: len(cloud.asked) >= 2 and not me.busy)
    assert 'Different from what you said on your own lately: "I have decided the moon is mine now.' in cloud.asked[1][-1]["content"]
    assert cloud.asked[1][-2] == history[-1], "her own idle line is in the history she is sent: she can follow it up"
    conductor.cancel()


asyncio.run(silence_triggers())
print("silence triggers one idle line; her history holds the line, not the instruction OK")


# ── 13. a person always wins ──
async def user_speech_overrides():
    # (a) someone speaks while the idle line waits in her queue: they are answered, the line is never asked for
    cloud = Cloud()
    me = new_luna(cloud)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert await goes_quiet(me) and me.events.qsize() == 1
        await asyncio.sleep(0.02)
        hears(me, "hey what are you doing over there")
        conductor = asyncio.create_task(me.conductor_loop())
        await until(lambda: me.answered and me.events.empty() and not me.busy)
    assert me.answered == [("Kai", "hey what are you doing over there")]
    assert not cloud.asked and not me.spoken and not me.ai.memory, "the idle line was still asked for or said"
    assert me.solo.unanswered == 0 and "[solo] kept it to herself: someone spoke first" in out.getvalue(), out.getvalue()
    conductor.cancel()

    # (b) someone starts talking while the model is writing: the stream is closed, not a word is said or kept
    cloud = Cloud("[emo:smug] " + " ".join(f"word{k}" for k in range(40)) + ".", gap=0.05)   # one long sentence
    me = new_luna(cloud)
    conductor = asyncio.create_task(me.conductor_loop())
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert await goes_quiet(me)
        await until(lambda: cloud.streams and cloud.streams[0].sent >= 2)
        me._kai_voice_log.mark(time.time())                  # Kai's avatar: he is talking
        await until(lambda: not me.busy and me.events.empty())
    assert cloud.streams[0].closed and cloud.streams[0].sent < 12, f"she kept paying for it: {cloud.streams[0].sent} words"
    assert not me.spoken and not me.ai.memory and not me.solo.recent, (me.spoken, list(me.ai.memory))
    assert me.solo.unanswered == 0 and "kept it to herself: someone spoke first" in out.getvalue(), out.getvalue()
    # his words arrive: answered, and the back-off is back to normal
    me.solo.unanswered = 3
    with contextlib.redirect_stdout(io.StringIO()):
        hears(me, "what was that about the moon")
        await until(lambda: me.answered)
        await asyncio.sleep(1.05)                            # his voice is no longer "right now"
        await st.tick(me)
    assert me.solo.unanswered == 0 and me.solo.backoff == 1.0, "someone spoke: back to normal"
    conductor.cancel()

    # (b2) a voice starts in her VRChat while the model is writing (its words are still on their way): dropped too
    cloud = Cloud("[emo:smug] " + " ".join(f"word{k}" for k in range(40)) + ".", gap=0.05)
    me = new_luna(cloud)
    conductor = asyncio.create_task(me.conductor_loop())
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert await goes_quiet(me)
        await until(lambda: cloud.streams and cloud.streams[0].sent >= 2)
        me._world_voice_log.mark(time.time())
        await until(lambda: not me.busy and me.events.empty())
    assert cloud.streams[0].sent < 12 and not me.spoken and not me.ai.memory, (cloud.streams[0].sent, me.spoken)
    assert "kept it to herself: a sound that may be a voice" in out.getvalue(), out.getvalue()
    conductor.cancel()
    # ... but a noise that was there all along and never became words does not stop the line it was queued through
    me = new_luna(Cloud())
    conductor = asyncio.create_task(me.conductor_loop())
    real_hold, st.HOLD_S = st.HOLD_S, 0.1
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            me._last_speak_end_ts = time.time()
            for _ in range(40):                              # a pulse of sound every 50 ms, far from non-stop
                me._world_voice_log.mark(time.time())
                if await st.tick(me):
                    break
                await asyncio.sleep(0.05)
            for _ in range(20):
                me._world_voice_log.mark(time.time())
                await asyncio.sleep(0.02)
            await until(lambda: me.solo.unanswered == 1)
    finally:
        st.HOLD_S = real_hold
    assert me.spoken[:1] == ["I have decided the moon is mine now."], me.spoken
    conductor.cancel()

    # (c) a reaction of hers is waiting (a touch, a greeting): no idle line on top of it
    me = new_luna()
    me._last_speak_end_ts = time.time()
    with contextlib.redirect_stdout(io.StringIO()):
        await st.tick(me)
        await asyncio.sleep(0.16)
        me.enqueue_prompt("[System: someone patted your head]", ttl=6.0, tag="luna (touch)")
        assert not await st.tick(me) and me.events.qsize() == 1
        assert me.events.get_nowait().tag == "luna (touch)"
        assert not await st.tick(me), "the wait starts again once her queue is empty"

    # (d) a group is mid-talk (crowd.idle_ok says no): she waits for them, and her count is not started again
    me = new_luna()
    ok = [False]
    me._idle_ok = lambda: ok[0]
    with contextlib.redirect_stdout(io.StringIO()):
        assert not await goes_quiet(me) and me.events.empty(), "she talked into a group's conversation"
        start, picks = me.solo.silence_from, me.solo.picks
        ok[0] = True
        assert await st.tick(me) and (me.solo.silence_from, me.solo.picks) == (start, picks)


asyncio.run(user_speech_overrides())
print("user speech overrides idle talk OK")


# ── 14. the question kind may end on a question; every other kind keeps her "end on a statement" rule ──
async def one_line(kind, reply, last_ended_question=False):
    cloud = Cloud(reply)
    me = new_luna(cloud)
    me.ai.endings.last_ended_question = last_ended_question
    conductor = asyncio.create_task(me.conductor_loop())
    real, out = st.pick_kind, io.StringIO()
    st.pick_kind = lambda scene, lately=(), rng=random: kind
    try:
        with contextlib.redirect_stdout(out):
            assert await goes_quiet(me)
            await until(lambda: not me.busy and me.events.empty() and (me.solo.unanswered or "kept it" in out.getvalue()))
    finally:
        st.pick_kind = real
        conductor.cancel()
    return me, cloud, out.getvalue()


async def endings_and_kinds():
    me, cloud, shown = await one_line("question", "[emo:curious] If you could delete one day of the week, which one goes?",
                                      last_ended_question=True)
    assert me.spoken == ["If you could delete one day of the week, which one goes?"], (me.spoken, shown)
    assert me.ai.memory[-1]["content"] == me.spoken[0] and "an idle line of her own (question, spark \"" in shown
    assert "Ask the room one weird question" in cloud.asked[0][-1]["content"]
    assert me._last_question_ts > 0.0, "her body knows she asked: the next line is the answer (crowd.py)"
    me, cloud, shown = await one_line("thought", "The moon is mine now. How about you?")
    assert me.spoken == ["The moon is mine now."], (me.spoken, shown)
    me, cloud, shown = await one_line("thought", "So, what's up with everyone?")
    assert not me.spoken and not me.ai.memory and me.solo.unanswered == 0, (me.spoken, shown)
    assert "kept it to herself: no line came back" in shown, shown
    me, cloud, shown = await one_line("place", "This bar has the best floor in VRChat.")
    assert "an idle line of her own (place)" in shown and "'The Black Cat'" in cloud.asked[0][-1]["content"]
    assert "Kai" in cloud.asked[0][-1]["content"] and "you can see" not in cloud.asked[0][-1]["content"]
    # a spark is a hook, and each idle line gets another one
    me = new_luna()
    plans = [st.compose(me, me.solo, time.time(), random.Random(k)) for k in range(40)]
    sparks = [p.spark for p in plans if p.kind in ("thought", "question")]
    assert len(sparks) >= 15 and len(set(sparks)) == len(sparks), "a spark came round again within 40 lines"
    assert all(p.spark in p.prompt for p in plans if p.spark) and all(not p.spark for p in plans if p.kind == "place")
    assert "thread" not in {p.kind for p in plans}, "nothing has been talked about yet"


asyncio.run(endings_and_kinds())
print("a question only where it was asked for; sparks per line OK")


# ── 15. what it costs: the local model first, cloud-paid lines capped on the one counter ──
async def costs():
    now = time.time()
    # the cap: VRCHAT_SOLO_CLOUD_PER_HOUR on initiative.Budget, the counter her will's lines use too
    me = new_luna()
    budget = initiative.budget_of(me)
    assert budget is me.unprompted and st.source(me, now) == ("cloud", "")
    for k in range(5):
        budget.spend(now - 100 + k)
    assert st.cloud_refusal(me, now) is None and initiative.can_afford(me, now + 1000) is True
    budget.spend(now - 50)
    assert not initiative.can_afford(me, now + 1000), "her will's comments stop at 6 an hour on the same counter"
    assert st.cloud_refusal(me, now) is None, "idle lines go on to 12"
    for k in range(6):
        budget.spend(now - 40 + k)
    why = st.cloud_refusal(me, now)
    assert why and "12" in why and st.source(me, now) == ("none", why), why
    assert st.cloud_refusal(me, now + 3600) is None, "an hour later there is room again"
    # ... and spread over the hour: 12 an hour = at least 5 minutes apart, not twelve in the first minutes
    me = new_luna()
    me._solo_cloud_at = now - 299.0
    why = st.cloud_refusal(me, now)
    assert why and why.startswith(st.TOO_SOON) and "5 min apart" in why, why
    assert st.cloud_refusal(me, now + 1.5) is None
    os.environ["VRCHAT_SOLO_CLOUD_PER_HOUR"] = "30"
    assert st.cloud_refusal(me, now - 170.0) is None and st.cloud_refusal(me, now - 190.0), "30 an hour: 2 minutes apart"
    os.environ.pop("VRCHAT_SOLO_CLOUD_PER_HOUR")
    me = new_luna()
    for k in range(12):
        initiative.budget_of(me).spend(now - 40 + k)
    os.environ["VRCHAT_SOLO_CLOUD_PER_HOUR"] = "0"
    me._solo_cloud_at = now - 1.0
    assert st.cloud_refusal(me, now) is None, "0 = no cap and no spacing"
    os.environ["VRCHAT_SOLO_CLOUD_PER_HOUR"] = "off"
    assert "off" in st.cloud_refusal(new_luna(), now)
    os.environ.pop("VRCHAT_SOLO_CLOUD_PER_HOUR")
    # the hour is full: the line is kept, said why once, nothing is queued or asked
    cloud = Cloud()
    me = new_luna(cloud)
    for k in range(12):
        initiative.budget_of(me).spend(now - 30 + k)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert not await goes_quiet(me)
        for _ in range(3):
            await asyncio.sleep(0.16)
            assert not await st.tick(me)
    assert me.events.empty() and not cloud.asked
    assert out.getvalue().count("[initiative] kept an idle line to herself: that is this hour's 12 cloud-paid lines") == 1, out.getvalue()
    me = new_luna(cloud)
    me._solo_cloud_at = time.time() - 10.0
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert not await goes_quiet(me) and me.events.empty() and not cloud.asked
    assert "[solo] kept an idle line to herself: too soon after her last cloud-paid idle line" in out.getvalue(), out.getvalue()
    assert console_view.kind(out.getvalue().strip().splitlines()[-1]) == "detail", "an everyday reason in her chat view"
    # every Groq pool refused and a backup is answering: no cloud-paid idle line, the requests are for people
    me = new_luna()
    me.ai.groq_out_at = now - 10
    who, why = st.source(me, now)
    assert who == "none" and "answering people" in why, (who, why)
    # only her MAIN Groq model is used up and a spare one answers: her idle lines may use the spare ones
    # (Kai's choice, 27 Dec), still inside the hourly cap and the spacing. VRCHAT_SOLO_SPARE=false: not then
    me = new_luna()
    me.ai.model, me.ai._primary_retry_at = "spare-model", now + 600
    assert st.source(me, now)[0] == "cloud", st.source(me, now)
    me._solo_cloud_at = now - 10.0
    assert st.source(me, now)[0] == "none" and st.TOO_SOON in st.source(me, now)[1], "the spacing still holds on a spare model"
    os.environ["VRCHAT_SOLO_SPARE"] = "false"
    me = new_luna()
    me.ai.model, me.ai._primary_retry_at = "spare-model", now + 600
    who, why = st.source(me, now)
    assert who == "none" and "answering people" in why, (who, why)
    os.environ.pop("VRCHAT_SOLO_SPARE")
    # the local model is loaded: it writes the line. No cloud request, nothing counted, also while her brain is low
    box = Ollama(loaded={"tiny-test-model"}, answer="[emo:happy] I am starting a sock museum. Entry is one sock. "
                                                    "And a third sentence. And a fourth.")
    me = new_luna(NoCloud(), local=lm.LocalModel(client=box))
    me.ai.groq_out_at = now - 10
    conductor = asyncio.create_task(me.conductor_loop())
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert await goes_quiet(me)
        await until(lambda: me.solo.unanswered == 1)
    assert me.spoken == ["I am starting a sock museum.", "Entry is one sock."] and me.ai.client.calls == 0
    assert initiative.budget_of(me).used(time.time()) == 0, "a free line was counted as a paid one"
    assert box.chats[-1]["messages"][-1]["content"].startswith("[System: Nobody is talking right now")
    assert "said it (local)" in out.getvalue() and "written by the local model 'tiny-test-model' (no cloud request)" in out.getvalue()
    assert me.ai.memory[-1]["content"] == "I am starting a sock museum. Entry is one sock."
    conductor.cancel()
    # the local model is in memory but cannot write (too slow next to VRChat, crashed): after two lines in a
    # row it could not write it is left alone for a while and her idle lines are cloud-paid, within the cap
    box = Ollama(loaded={"tiny-test-model"}, error=TimeoutError("timed out"))
    cloud = Cloud()
    me = new_luna(cloud, local=lm.LocalModel(client=box))
    conductor = asyncio.create_task(me.conductor_loop())
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        for n in (1, 2):
            assert await goes_quiet(me)
            await until(lambda: out.getvalue().count("kept it to herself") == n)
            assert not cloud.asked and not me.spoken, "one failure and the cloud was asked at once"
        assert st.source(me, time.time())[0] == "cloud"
        assert await goes_quiet(me)
        await until(lambda: me.solo.unanswered == 1)
    assert len(cloud.asked) == 1 and me.spoken and len(box.chats) == 2, (len(cloud.asked), len(box.chats))
    assert "is not answering in time" in out.getvalue() and out.getvalue().count("[initiative] solo talk:") == 2, out.getvalue()
    assert st.source(me, time.time() + st.LOCAL_REST_S + 1)[0] == "local", "it is tried again later"
    conductor.cancel()
    # pulled but not loaded: it is loaded when somebody is around, and meanwhile no cloud request fills in
    box = Ollama(pulled={"tiny-test-model"})
    box.load_s = 0.5
    me = new_luna(NoCloud(), players=(), local=lm.LocalModel(client=box))
    with contextlib.redirect_stdout(io.StringIO()):
        await st.tick(me)
        assert not box.chats, "the model was loaded into graphics memory with nobody in the instance"
        assert st.source(me, now) == ("wait", "the local model is still loading"), "the cloud filled in"
        me.room["players"] = [KAI]
        assert not await goes_quiet(me) and me.events.empty(), "her line is due, and waits for the model"
        me.local_model.wait(5.0)
        assert me.local_model.state == lm.READY and len(box.chats) == 1 and me.ai.client.calls == 0
        assert await st.tick(me), "the model is in memory: now she says it"
    # VRCHAT_SOLO_LOCAL=false: the local model is left alone
    os.environ["VRCHAT_SOLO_LOCAL"] = "false"
    me = new_luna(local=lm.LocalModel(client=Ollama(loaded={"tiny-test-model"})))
    assert st.local_of(me) is None and st.source(me, now) == ("cloud", "")
    os.environ.pop("VRCHAT_SOLO_LOCAL")
    # her whole brain is a local model (AI_PROVIDER=ollama): every line is free, nothing to cap
    me = new_luna()
    me.ai.provider = "ollama"
    for k in range(40):
        initiative.budget_of(me).spend(now - k)
    assert st.source(me, now) == ("free", "")


asyncio.run(costs())
print("the local model first; cloud-paid lines capped at 12 an hour on the one counter OK")


# ── 16. nobody else in her instance: idle talk is off ──
async def nobody_here():
    cloud = Cloud()
    me = new_luna(cloud, players=())
    me._last_speak_end_ts = time.time() - 60.0
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        for _ in range(4):
            assert not await st.tick(me)
            await asyncio.sleep(0.1)
        assert me.events.empty() and not cloud.asked and me.solo.picks == 0
        me.room["players"] = [KAI]                           # someone joins: the count starts now, not a minute ago
        assert not await st.tick(me) and me.solo.picks == 1
        await asyncio.sleep(0.16)
        assert await st.tick(me)
    shown = out.getvalue()
    assert shown.count("[solo] nobody else is in this instance: no idle talk until someone is") == 1, shown
    assert shown.count("[solo] someone is here: idle talk is on again") == 1, shown


asyncio.run(nobody_here())
print("nobody else in the instance: no idle talk OK")


# ── 17. one path speaks in a silence: solo talk, or (switched off) her old idle thought ──
async def one_path():
    calls = []
    me = new_luna()

    async def mind_loop():
        calls.append("mind_loop")
    me.mind_loop = mind_loop
    real = st.loop

    async def loop(luna, every=st.TICK_S):
        calls.append("solo")
    st.loop = loop
    try:
        await st.idle_loop(me)
        os.environ["VRCHAT_SOLO_TALK"] = "false"
        await st.idle_loop(me)
    finally:
        st.loop = real
        os.environ.pop("VRCHAT_SOLO_TALK", None)
    assert calls == ["solo", "mind_loop"], calls


asyncio.run(one_path())
BODY = (Path(vl.__file__)).read_text(encoding="utf-8")
assert "asyncio.create_task(solo_talk.idle_loop(self))" in BODY and "create_task(self.mind_loop())" not in BODY, \
    "her old idle thought and solo talk would both speak in a silence"
print("one path speaks in a silence OK")

# ── 18. the console, the settings block, the docs ──
assert console_view.kind("[solo] next idle line after 22 s of quiet (back-off 1x)") == "detail"
assert console_view.kind("[solo] kept it to herself: someone spoke first") == "detail"
assert console_view.kind("luna (solo) [point | smug] > I have decided the moon is mine now.") == "luna"
assert console_view.kind("[initiative] solo talk: after 15-30 s of quiet she says something on her own") == "other"
ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ("VRCHAT_SOLO_TALK", "VRCHAT_SOLO_MIN_S", "VRCHAT_SOLO_MAX_S", "VRCHAT_SOLO_MAX_BACKOFF",
            "VRCHAT_SOLO_CLOUD_PER_HOUR", "VRCHAT_SOLO_LOCAL", "VRCHAT_REPLY_CHANCE", "VRCHAT_CONVO_WINDOW_S")
example = (ROOT / ".env.example").read_text(encoding="utf-8")
block = example.split("# --- Solo talk")[1].split("# ---")[0]
for key in SETTINGS:
    assert key in block, f"{key} is not in the solo talk block of .env.example"
    assert key in st.__doc__, f"{key} is not in the module's settings list"
    assert example.count(f"{key}=") == 1, f"{key} is set twice in .env.example"
for line in block.splitlines()[1:]:
    assert not line.strip() or line.startswith("#"), f".env.example sets a value by default: {line}"
assert "VRCHAT_SOLO_TALK=false" in st.__doc__ and "solo_sparks.txt" in st.__doc__
print("console, settings block, docs OK")

print("\nALL SOLO TALK CHECKS PASSED")
