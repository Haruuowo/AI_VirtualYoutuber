"""After a session Luna looks back once and updates what she remembers (luna/reflection.py).
Temp files, a fake model and a fake clock: no API call, no VRChat."""
import asyncio
import json
import os
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna import brain, reflection as rf  # noqa: E402
from luna.dataset_retriever import PersistentMemory  # noqa: E402
from platforms.vrchat import reflect  # noqa: E402

for key in ("LUNA_REFLECT_QUIET_S", "LUNA_REFLECT_DAILY_MAX", "LUNA_REFLECT_BEST_FILE"):
    os.environ.pop(key, None)
os.environ["LUNA_REFLECT"] = "true"
os.environ["VRCHAT_HOST_NAME"] = "Kai"


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Model:
    """Stands in for the brain's failover chain: records what it was sent, answers from a script."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def __call__(self, messages):
        self.sent.append(messages)
        answer = self.answers.pop(0) if self.answers else json.dumps(EMPTY)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)


EMPTY = {"facts": [], "promises": [], "lessons": [], "best": []}
TALK = [  # (speaker, what they said, what Luna answered)
    ("Kai", "I just adopted a cat called Biscuit", "A cat? Finally someone in this house with manners."),
    ("Mika", "my dog is called Waffles", "Waffles is a great name, Mika."),
    ("Kai", "Do you think I like pineapple pizza?", "You look like someone who does, sadly."),
    ("Kai", "I switched to Jin, I don't main Kazuya anymore", "Traitor. Kazuya is crying somewhere."),
    ("System", "[System: Mika just joined the room. Greet her.]", "Oh hey Mika, welcome back."),
    ("Kai", "Mika is my best friend by the way", "I know, she has better taste than you."),
    ("Kai", "Can you show me that mirror world sometime", "Sure, I'll show you the mirror world next time."),
    ("Someone nearby", "I love trains so much", "Trains are fine, I guess."),
    ("Kai", "my number is 555 123 4567 and I love ramen", "I am not calling you, but ramen is correct."),
    ("Kai", "my real name is Kai Tanaka and I live at 12 Maple Street", "Noted nowhere. Promise."),
    ("Kai", "I work as a nurse on night shifts", "So that's why you look like that."),
    ("Kai", "Tekken night is every Friday", "Friday, got it. I will pretend to be surprised."),
]


def files(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def setup(talk=TALK, facts=("I main Kazuya",), day_max=None):
    root = Path(tempfile.mkdtemp())
    if day_max is None:
        os.environ.pop("LUNA_REFLECT_DAILY_MAX", None)
    else:
        os.environ["LUNA_REFLECT_DAILY_MAX"] = str(day_max)
    mem = PersistentMemory(root / "mem.json")
    for fact in facts:
        mem.maybe_remember("Kai", fact)
    mem.remember_friend("Mika", "Hidden Garden")
    clock = Clock()
    r = rf.Reflector(mem, data_dir=root / "data", clock=clock)
    for who, said, reply in talk:
        clock.t += 20
        r.heard(who, said, reply)
    return root, mem, clock, r


def quiet(root: Path) -> dict:
    """Everything on disk except today's request counter (that one must move even when nothing is learned)."""
    return {k: v for k, v in files(root).items() if not k.endswith("luna_reflection_day.json")}


# ── 1. What goes in: Kai's lines and her answers to him, nothing from or about other players ──
root, mem, clock, r = setup()
model = Model()
assert "nothing new" in r.reflect(model)
sent = json.dumps(model.sent[0])
for word in ("Waffles", "Mika", "trains", "Hidden Garden", "just joined"):
    assert word not in sent, f"{word!r} reached the request"
assert "Biscuit" in sent and "Traitor" in sent and "K1" in sent and "Kazuya" in sent
for word in ("555", "Tanaka", "Maple", "ramen"):
    assert word not in sent, f"a line with identifying details went out again ({word!r})"
talk = model.sent[0][-1]["content"].split("TALK:")[1]
assert talk.index("Biscuit") < talk.index("Traitor") < talk.index("mirror world") < talk.index("nurse"), "in order"
assert len(model.sent) == 1 and model.sent[0][0]["role"] == "system"
print("guest lines never reach the request OK")

# the token budget keeps the newest lines
long_talk = [("Kai", f"line number {i} " + "word " * 40, f"reply number {i} " + "word " * 40) for i in range(60)]
picked = rf.select([rf.Exchange(i + 1, k, l, 0.0) for i, (_, k, l) in enumerate(long_talk)], (), budget=600)
assert picked and picked[-1].n == 60 and picked[0].n > 40, [p.n for p in picked]
assert sum(rf.tokens(p.kai) + rf.tokens(p.luna) for p in picked) <= 600
assert [p.n for p in picked] == sorted(p.n for p in picked)
assert all(len(p.kai) <= rf.LINE_CHARS and len(p.luna) <= rf.LINE_CHARS for p in rf.select(
    [rf.Exchange(1, "x" * 2000, "y" * 2000, 0.0)], ()))
print("token budget OK")

# too little said: no request at all
root, mem, clock, r = setup(talk=TALK[:5])   # three lines of Kai's
model = Model()
assert r.begin("quiet") is None and r.reflect(model) == "" and model.sent == []
assert not (root / "data").exists()
print("short session: no request OK")

# ── 2. A malformed or partial answer changes nothing ──
GOOD = {
    "facts": [
        {"op": "add", "line": 1, "fact": "adopted a cat called Biscuit"},          # kept
        {"op": "add", "line": 2, "fact": "likes pineapple pizza"},                  # from a question
        {"op": "correct", "id": "K1", "line": 3, "fact": "mains Jin now, not Kazuya"},   # kept
        {"op": "add", "line": 5, "fact": "phone number is 555 123 4567"},           # identifying
        {"op": "add", "line": 5, "fact": "real name is Kai Tanaka"},                # full name
        {"op": "add", "line": 5, "fact": "lives at 12 Maple Street"},               # address
        {"op": "add", "line": 5, "fact": "is an astronaut"},                        # never said
        {"op": "add", "line": 5, "fact": "works as a nurse on night shifts"},       # kept
    ],
    "promises": [{"text": "show Kai the mirror world", "line": 4, "state": "open"}],
    "lessons": ["keep answers short when a group is talking"],
    "best": [3, 1],
}
for bad in ("sure! here is what I noticed", "", json.dumps(GOOD)[:-25], "[1, 2]", "null",
            {"facts": [], "promises": [], "lessons": []},                               # a key is missing
            {**GOOD, "notes": "extra"},                                                 # a key too many
            {**GOOD, "lessons": "be shorter"}, {**GOOD, "best": ["1"]}, {**GOOD, "best": [True]},
            {**GOOD, "facts": [{"op": "add", "line": "1", "fact": "x"}]},
            {**GOOD, "facts": GOOD["facts"] + [{"op": "delete_everything", "line": 1}]},
            {**GOOD, "facts": GOOD["facts"] + ["likes cats"]},
            {**GOOD, "promises": [{"text": 5, "line": 4, "state": "open"}]},
            {**GOOD, "promises": [{"text": "sing", "line": 4, "state": "maybe"}]},
            {**GOOD, "lessons": [["nested"]]}):
    root, mem, clock, r = setup()
    before = quiet(root)
    line = r.reflect(Model(bad))
    assert "nothing changed" in line and line.count("\n") == 0, (bad, line)
    assert quiet(root) == before, f"a bad answer changed a file: {bad!r}"
    assert r.note_for("Kai") == "" and r.recent().count("#") == 0
print("malformed answer changes nothing OK")

# the model call failing: one short line, nothing changes
root, mem, clock, r = setup()
before = quiet(root)
line = r.reflect(Model(RuntimeError("Error code: 429 - rate_limit_exceeded " + "x" * 500)))
assert line.startswith("[memory]") and "\n" not in line and len(line) < 160, line
assert quiet(root) == before
assert "3 facts" in r.reflect(Model(GOOD)), "the lines of a failed try are still there for the next one"
print("failed call changes nothing OK")

# ── 3. A good answer: what is kept, what is refused ──
root, mem, clock, r = setup()
start = files(root)
line = r.reflect(Model("```json\n" + json.dumps(GOOD) + "\n```"))
facts = [f["fact"] for f in mem.facts]
assert "Kai: adopted a cat called Biscuit" in facts and "Kai: works as a nurse on night shifts" in facts
assert "Kai: mains Jin now, not Kazuya" in facts and "Kai: I main Kazuya" not in facts, facts
assert not any("pineapple" in f for f in facts), "a question is not a fact"
for word in ("555", "Tanaka", "Maple", "astronaut"):
    assert not any(word in f for f in facts), f"{word!r} was saved"
assert len(mem.facts) == 4 and any(f.get("friend") == "Mika" for f in mem.facts), "friends are never touched"
assert "3 facts" in line and "1 promise" in line and "1 lesson" in line and "2 best lines" in line, line
again = PersistentMemory(root / "mem.json")       # the next brain: its clean-up must leave her notes alone
assert [f["fact"] for f in again.facts] == facts
assert "Biscuit" in again.get_context_block("tell me about my cat"), "used through the normal memory path"
best = [json.loads(x) for x in (root / "data" / "luna_best_lines.jsonl").read_text(encoding="utf-8").splitlines()]
assert [(b["kai"], b["luna"]) for b in best] == [
    ("I switched to Jin, I don't main Kazuya anymore", "Traitor. Kazuya is crying somewhere."),
    ("I just adopted a cat called Biscuit", "A cat? Finally someone in this house with manners.")], best
written = files(root)
for name, data in written.items():
    text = data.decode("utf-8")
    assert "Waffles" not in text and "trains" not in text, f"a guest's line is in {name}"
    if name != "mem.json":      # mem.json holds the friend list, as before
        assert "Mika" not in text, f"a guest's name is in {name}"
    for word in ("555", "Tanaka", "Maple"):
        assert word not in text, f"{word!r} is in {name}"
# a long line is cut for the request, but a best line is saved whole; and no second request beside one
root, mem, clock, r = setup(talk=TALK + [("Kai", "I love long stories " + "really " * 60, "So. " + "Much. " * 80)])
job = r.begin("quiet")
assert job is not None and r.begin("shutdown") is None, "one request at a time"
assert len(job.picked[-1].luna) == rf.LINE_CHARS and "Much. " * 60 not in json.dumps(job.messages)
r.finish(job, json.dumps({**EMPTY, "best": [len(job.picked)]}))
saved = json.loads((root / "data" / "luna_best_lines.jsonl").read_text(encoding="utf-8"))
assert saved["luna"] == "So. " + ("Much. " * 80).strip() and saved["kai"].endswith("really")
print("facts, refusals and best lines OK")

# refusals one by one (parse only)
picked = rf.select(r.session.exchanges, r.session.guests)
known = [{"user": "Kai", "fact": "Kai: I main Kazuya", "ts": 1}]


def kept(fact, line=5, guests=()):
    plan = rf.parse(json.dumps({**EMPTY, "facts": [{"op": "add", "line": line, "fact": fact}]}),
                    picked, known, [], guests, "Kai")
    return [f["text"] for f in plan.facts]


assert kept("works as a nurse") == ["works as a nurse"]
assert kept("works as a nurse", line=99) == [] and kept("works as a nurse", line=0) == []
assert kept("works as a nurse", guests=("nurse",)) == [], "nothing that names another player"
assert kept("works as a nurse; password is hunter2") == [] and kept("steam account is kai_99") == []
assert kept("email is kai@example.com") == [] and kept("it is a secret that he works as a nurse") == []
assert kept("works as a nurse " + "and more " * 20) == [], "too long"
assert kept("I main Kazuya", line=3) == [], "already known"
assert kept("mirror world sometime", line=4) == [], "line 4 is a question"
# a line with identifying details never gets as far as the request; if one did, nothing is kept from it
private = [rf.Exchange(1, "my steam account is kai_99 and I love ramen", "Ramen is correct.", 0.0)]
assert rf.select(private, ()) == [] and rf.select(private[:0], ()) == []
assert rf.parse(json.dumps({**EMPTY, "facts": [{"op": "add", "line": 1, "fact": "loves ramen"}], "best": [1]}),
                private, [], [], (), "Kai").facts == []
plan = rf.parse(json.dumps({**EMPTY, "facts": [{"op": "retire", "id": "K1", "line": 3},
                                               {"op": "retire", "id": "K9", "line": 3},
                                               {"op": "correct", "id": "K1", "line": 3, "fact": "mains Jin"}]}),
                picked, known, [], (), "Kai")
assert [f["op"] for f in plan.facts] == ["retire"] and plan.facts[0]["old"] == known[0], plan.facts
assert len(plan.refused) == 2
# a question never retires a fact either, and in a mixed line only the statement counts
plan = rf.parse(json.dumps({**EMPTY, "facts": [{"op": "retire", "id": "K1", "line": 2}]}), picked, known, [], (), "Kai")
assert plan.facts == [] and "question" in plan.refused[0], plan
mixed = [rf.Exchange(1, "I work as a nurse. Do you think I like pineapple pizza?", "Bold of you to ask.", 0.0)]
plan = rf.parse(json.dumps({**EMPTY, "facts": [{"op": "add", "line": 1, "fact": "likes pineapple pizza"},
                                               {"op": "add", "line": 1, "fact": "works as a nurse"}]}),
                mixed, [], [], (), "Kai")
assert [f["text"] for f in plan.facts] == ["works as a nurse"], plan
print("each refusal OK")

# ── 4. Caps ──
many = {
    "facts": [{"op": "add", "line": 5, "fact": f"works as a nurse, shift {i}"} for i in range(9)],
    "promises": [{"text": f"show Kai the mirror world, part {i}", "line": 4, "state": "open"} for i in range(6)],
    "lessons": [f"keep answers short, reason {i}" for i in range(5)] + ["x" * (rf.LESSON_CHARS + 1)],
    "best": [1, 2, 3, 4, 5, 6, 7],
}
root, mem, clock, r = setup()
r.reflect(Model(many))
store = json.loads((root / "data" / "luna_reflection.json").read_text(encoding="utf-8"))
assert sum(f.get("src") == "reflection" for f in mem.facts) == rf.MAX_FACTS_RUN == 5
assert len(store["promises"]) == rf.MAX_PROMISES_RUN == 3 and len(store["lessons"]) == rf.MAX_LESSONS_RUN == 2
assert len((root / "data" / "luna_best_lines.jsonl").read_text(encoding="utf-8").splitlines()) == rf.MAX_BEST == 3
assert all(len(x["text"]) <= rf.LESSON_CHARS for x in store["lessons"])
# session after session: what is kept stays small, and the note in her prompt stays inside its cap
for day in range(1, 6):
    clock.t += 86400
    for i in range(6):
        r.heard("Kai", f"I work as a nurse and today was day {day} talk {i}", f"Day {day}, noted, hero number {i}.")
    r.reflect(Model({
        "facts": [],
        "promises": [{"text": f"show Kai the nurse world, day {day} number {i} " + "y" * 30, "line": 1, "state": "open"}
                     for i in range(3)],
        "lessons": [f"day {day} lesson {i}: keep it short and " + "z" * 30 for i in range(2)],
        "best": []}))
store = json.loads((root / "data" / "luna_reflection.json").read_text(encoding="utf-8"))
assert len(store["promises"]) == rf.PROMISES_KEPT == 8 and len(store["lessons"]) == rf.LESSONS_KEPT == 5, store
assert "day 5" in store["lessons"][-1]["text"], "the newest are the ones kept"
note = r.note_for("Kai")
assert 0 < len(note) <= rf.NOTE_CAP == 240, len(note)
assert "notes" in note and "earlier sessions" in note and "promised" in note.lower(), note
texts = [x["text"] for x in store["promises"] + store["lessons"]]
assert "day 5 number 2" in note and "day 5 lesson 1" in note, "the newest first"
assert all(t in note or t[:-10] not in note for t in texts), "whole notes only, never one cut in half"
guest_note = r.note_for("Mika")
assert "nurse world" not in guest_note and len(guest_note) <= rf.NOTE_CAP, "her promises to Kai are for Kai's turns"
assert r.note_for("System") == ""
# her memory file is at its cap: the oldest fact makes room, as with any other fact
root, mem, clock, r = setup(facts=[f"I play game number {i}" for i in range(PersistentMemory.MAX_FACTS)])
assert len(mem.facts) == PersistentMemory.MAX_FACTS + 1
full = files(root)
r.reflect(Model({**EMPTY, "facts": [{"op": "add", "line": 5, "fact": "works as a nurse"}]}))
assert len(mem.facts) == PersistentMemory.MAX_FACTS + 1 and mem.facts[-1]["fact"] == "Kai: works as a nurse"
assert "undone" in r.undo(1) and files(root)["mem.json"] == full["mem.json"], "the fact that made room is back"
print("caps OK")

# ── 5. Undo restores exactly ──
root, mem, clock, r = setup()
start = files(root)
r.reflect(Model(GOOD))
listing = r.recent()
assert listing.count("#") == 6, listing     # 3 facts, 1 promise, 1 lesson, 1 batch of best lines
assert "#1 " in listing and "Biscuit" in listing and "undo" in listing
log_lines = (root / "data" / "luna_memory_changes.jsonl").read_text(encoding="utf-8").splitlines()
first = json.loads(log_lines[1])
assert first["before"] == {"user": "Kai", "fact": "Kai: I main Kazuya", "ts": first["before"]["ts"]}, first
assert first["after"]["fact"] == "Kai: mains Jin now, not Kazuya", "before and after are both in the log"
# one in the middle: only that one goes back
assert "undone" in r.undo(2)
assert "Kai: I main Kazuya" in [f["fact"] for f in mem.facts] and "Kai: adopted a cat called Biscuit" in [
    f["fact"] for f in mem.facts]
assert "already" in r.undo(2) and "no change" in r.undo(99)
for n in (6, 5, 4, 3, 1):
    assert "undone" in r.undo(n), n
after = files(root)
for name in ("mem.json", "data/luna_reflection.json", "data/luna_best_lines.jsonl"):
    assert after.get(name) == start.get(name), f"{name} is not byte-for-byte what it was"
assert r.note_for("Kai") == "" and "(undone)" in r.recent()
# with her own notes already there from an earlier day
root, mem, clock, r = setup()
r.reflect(Model(GOOD))
clock.t += 86400
for i in range(6):
    r.heard("Kai", f"I work as a nurse, story {i}", f"Story {i} was the best one so far.")
start = files(root)
second = {"facts": [{"op": "retire", "id": "K1", "line": 1}, {"op": "add", "line": 2, "fact": "tells nurse stories"}],
          "promises": [{"id": "P1", "state": "done"}, {"text": "listen to story 3 again", "line": 4, "state": "open"}],
          "lessons": ["let Kai finish his story"], "best": [6]}
r.reflect(Model(second))
changed = files(root)
assert changed["mem.json"] != start["mem.json"] and changed["data/luna_reflection.json"] != start["data/luna_reflection.json"]
store = json.loads(changed["data/luna_reflection.json"])
assert [p["state"] for p in store["promises"]] == ["done", "open"] and "mirror world" not in r.note_for("Kai")
ours = [json.loads(x)["n"] for x in (root / "data" / "luna_memory_changes.jsonl").read_text(
    encoding="utf-8").splitlines()][6:]
assert len(ours) == 6, ours
for n in reversed(ours):
    assert "undone" in r.undo(n), n
after = files(root)
for name in ("mem.json", "data/luna_reflection.json", "data/luna_best_lines.jsonl"):
    assert after[name] == start[name], f"{name} is not byte-for-byte what it was"
assert "mirror world" in r.note_for("Kai")
# a fresh brain reads the same log: undo works after a restart too
r2 = rf.Reflector(PersistentMemory(root / "mem.json"), data_dir=root / "data", clock=clock)
assert "mirror world" in r2.note_for("Kai") and "undone" in r2.undo(4) and "mirror" not in r2.note_for("Kai")
print("undo restores byte-for-byte OK")

# ── 6. The daily cap (her free allowance is small) ──
root, mem, clock, r = setup(day_max=2)
model = Model("broken", GOOD)
assert "nothing changed" in r.reflect(model)            # a wasted request still counts
for i in range(6):
    r.heard("Kai", f"I work as a nurse, story {i}", f"Story {i}, sure.")
assert "facts" in r.reflect(model)
for i in range(6):
    r.heard("Kai", f"I work as a nurse, tale {i}", f"Tale {i}, sure.")
assert r.begin("quiet") is None and r.reflect(model) == "" and len(model.sent) == 2, "third request of the day"
r3 = rf.Reflector(mem, data_dir=root / "data", clock=clock)     # a restart does not reset the count
for i in range(6):
    r3.heard("Kai", f"I work as a nurse, tale {i}", f"Tale {i}, sure.")
assert r3.begin("shutdown") is None
clock.t += 86400
assert r.reflect(model) != "" and len(model.sent) == 3, "a new day"
os.environ["LUNA_REFLECT_DAILY_MAX"] = "0"
assert r3.begin("quiet") is None
os.environ.pop("LUNA_REFLECT_DAILY_MAX")
assert rf.daily_max() == 4 and rf.quiet_s() == 300.0
print("daily cap OK")

# ── 7. When: quiet for a while, never while she speaks or has chat waiting, once per quiet spell ──
root, mem, clock, r = setup()
assert not r.due(False), "they only just stopped talking"
clock.t += rf.quiet_s() - 1
assert not r.due(False)
clock.t += 2
assert r.due(False) and not r.due(True), "busy = speaking, thinking or chat waiting"
r.heard("System", "[System: say something on your own]", "Bored now.")
assert r.due(False) and r.session.guests == {"Mika"}, "a line of her own is not talk: the quiet spell goes on"
model = Model("broken")
r.reflect(model)
clock.t += 3600
assert not r.due(False), "one request per quiet spell, even after a bad answer"
r.heard("Mika", "hello again", "Hi Mika.")
assert not r.due(False), "talk just now"
clock.t += rf.quiet_s() + 1
assert r.due(False), "a new quiet spell, and the lines of the failed try are still waiting"
assert "facts" in r.reflect(Model(GOOD))
for i in range(3):
    r.heard("Kai", f"I work as a nurse, story {i}", f"Story {i}, sure.")
clock.t += rf.quiet_s() + 1
assert not r.due(False), "three new lines are not worth a request"
os.environ["LUNA_REFLECT_QUIET_S"] = "30"
root, mem, clock, r = setup()
clock.t += 31
assert r.due(False)
os.environ.pop("LUNA_REFLECT_QUIET_S")
print("quiet trigger OK")


# the thin trigger in her VRChat body (platforms/vrchat/reflect.py)
class Queue:
    def __init__(self):
        self.n = 0

    def qsize(self):
        return self.n


def body(r, call):
    ai = types.SimpleNamespace(reflection=r, _call_llm=call)
    world = types.SimpleNamespace(other_players=lambda: ["Friday"])
    return types.SimpleNamespace(ai=ai, world=world, busy=False, speaking=False, events=Queue())


async def trigger_checks():
    root, mem, clock, r = setup()
    calls = []

    def call(messages, max_tokens, temperature):
        calls.append(messages)
        return json.dumps(GOOD)

    luna = body(r, call)
    clock.t += rf.quiet_s() + 1
    for attr, value in (("busy", True), ("speaking", True)):
        setattr(luna, attr, value)
        assert not await reflect.tick(luna) and not calls, attr
        setattr(luna, attr, False)
    luna.events.n = 1
    assert not await reflect.tick(luna) and not calls, "chat is waiting"
    luna.events.n = 0
    assert await reflect.tick(luna) and len(calls) == 1
    assert "Friday" not in json.dumps(calls[0]) and "Biscuit" in json.dumps(calls[0]), "a player in the room is a guest even if they never spoke"
    assert not await reflect.tick(luna) and len(calls) == 1

    # console: list, undo, and anything else is left for the chat
    assert await reflect.console(luna, "memory") and await reflect.console(luna, "undo 1")
    assert "(undone)" in r.recent()
    assert await reflect.console(luna, "undo"), "a bare undo asks which one"
    for text in ("undo that please", "memory is weird", "what do you remember", ""):
        assert not await reflect.console(luna, text), text

    # shutdown: a model that does not answer in time is skipped, quickly, and nothing changes
    root, mem, clock, r = setup()
    before = quiet(root)
    gate = __import__("threading").Event()
    luna = body(r, lambda *a: gate.wait(5) and json.dumps(GOOD))
    t0 = asyncio.get_running_loop().time()
    await reflect.before_exit(luna, timeout=0.2)
    assert asyncio.get_running_loop().time() - t0 < 1.0, "shutdown must not wait for a slow model"
    gate.set()
    await asyncio.sleep(0.1)
    assert quiet(root) == before, "an answer that arrives late is not applied"
    # and one that answers in time is used
    root, mem, clock, r = setup()
    luna = body(r, lambda *a: json.dumps(GOOD))
    await reflect.before_exit(luna, timeout=2.0)
    assert any(f.get("src") == "reflection" for f in mem.facts)
    # nothing to do: returns at once, no call
    root, mem, clock, r = setup(talk=TALK[:3])
    luna = body(r, lambda *a: calls.append("exit") or "{}")
    await reflect.before_exit(luna, timeout=2.0)
    assert "exit" not in calls and not (root / "data").exists()

    # switch off: no reflector, so every entry point does nothing
    off = body(None, lambda *a: 1 / 0)
    assert not await reflect.tick(off) and not await reflect.console(off, "memory")
    await reflect.before_exit(off)
    await asyncio.wait_for(reflect.quiet_loop(off), 1.0)


asyncio.run(trigger_checks())
print("VRChat trigger OK")

# ── 8. The brain: her notes ride on the turn (never the system prompt); off = exactly as before ──
def make_brain(reflector):
    ai = object.__new__(brain.AIHandler)
    ai.prompt_parts, ai.system_prompt, ai.world_state = None, "PERSONA", None
    ai.creator_name, ai.session_mood, ai.memory = "Kai", "chill", []
    ai.long_term_memory = types.SimpleNamespace(get_context_block=lambda q: "", maybe_remember=lambda who, text: None)
    ai.retriever = types.SimpleNamespace(format_prompt_block=lambda q: "")
    ai.variety = types.SimpleNamespace(prompt_block=lambda: "", note=lambda reply: None)
    if reflector != "absent":
        ai.reflection = reflector
    return ai


def turn(ai, who="Kai"):
    msgs = ai._prepare_messages("what are we doing today", "VRChat", who, context="[Room: quiet]")
    ai._remember_reply("what are we doing today", who, "Nothing, as usual.")
    return msgs


root, mem, clock, r = setup()
r.reflect(Model(GOOD))
os.environ["LUNA_REFLECT"] = "false"
assert rf.make(mem, data_dir=root / "data") is None
plain = turn(make_brain("absent"))
assert turn(make_brain(rf.make(mem, data_dir=root / "data"))) == plain, "off = today's messages exactly"
assert plain[-1]["content"] == "[Room: quiet]\n[Kai]: what are we doing today"
os.environ["LUNA_REFLECT"] = "true"
live = rf.make(mem, data_dir=root / "data", clock=clock)
ai = make_brain(live)
msgs = turn(ai)
note = live.note_for("Kai")
assert "mirror world" in note and "keep answers short" in note
assert msgs[-1]["content"] == f"[Room: quiet]\n{note}\n[Kai]: what are we doing today", msgs[-1]["content"]
assert msgs[0]["content"] == plain[0]["content"], "the system prompt is not touched"
assert "mirror world" not in msgs[0]["content"] and ai.memory[0]["content"] == "[Kai]: what are we doing today"
assert "mirror world" not in turn(ai, "Mika")[-1]["content"]
assert [(e.kai, e.luna) for e in live.session.exchanges] == [("what are we doing today", "Nothing, as usual.")]
assert live.session.guests == {"Mika"}, "the brain tells her who else spoke, their words are not kept"
ai._remember_reply("[System: say something]", "System", "Bored now.")
ai._remember_reply("guess the number\n[GAME: the secret number is 7]", "Kai", "Is it four?")
assert [e.kai for e in live.session.exchanges][1:] == ["guess the number"], "only the line he said, no notes"
print("brain wiring and off switch OK")

print("\nALL REFLECTION CHECKS PASSED")
