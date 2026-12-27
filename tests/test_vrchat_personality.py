"""Luna's tone: warm creator-and-dad banter with Kai, never put-downs. Covers her prompt text, the style
examples she imitates, her lessons to herself, echoed openers and her likes. No API, no audio."""
import json
import os
import random
import re
import sys
import types
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna import brain, echo, kindness, likes, prompter, reflection  # noqa: E402
from luna.dataset_retriever import DATASET_PATH, SassyDatasetRetriever  # noqa: E402
from luna.datasets import build_dataset  # noqa: E402
from luna.variety import VarietyTracker  # noqa: E402

for k in ("LUNA_PROMPT_FILES", "LUNA_INSTRUCTIONS", "LUNA_CHARACTER", "LUNA_SCENE", "LUNA_KIND_STYLE",
          "LUNA_OPENER_GUARD", "LUNA_LIKES", "VRCHAT_HOST_NAME"):
    os.environ.pop(k, None)

# 1. Her prompt: Kai made her and is like a dad to her; the teasing is fond; the standing rules survive
full = prompter.system_prompt()
assert len(full) < 2900, f"{len(full)} characters: every one is paid for on every turn"
character = prompter.load("characters").lower()
for gone in ("roast kai", "sarcas", "savage", "clueless", "intern"):
    assert gone not in character, gone
assert "goofy" in character and "kai made me" in character
assert "closest thing i have to a dad" in character, "the creator and dad bond is said outright"
assert "always fond: i never put him down or deny he made me" in character
assert "i back him up when he's hard on himself" in character, "Kai puts himself down: she takes his side"
assert "i call him kai, never 'dad', and say it rarely" in character, "Kai's decision of 26 Dec"
assert "everyone else gets the fun without the teasing" in character
assert "never roast or belittle them" in character
assert "cat" not in full.lower(), "a favourite in the prompt gets repeated in every reply (luna/likes.py)"
low = full.lower()
for kept in ("end on a statement", "pet names", "never invent", "never flirt", "up to 4", "not a chatbot",
             "repeating their words back"):
    assert kept in low, kept
told = re.findall(r"\[action:(\w+)\]", full)
assert told == ["wave", "clap", "cheer", "stare_smug", "point", "finger_gun", "blush", "hug", "dance",
                "sassy_react", "high_five", "flex", "air_punch", "shrug_big", "crouch", "sit_floor"], told
builtin = brain.DEFAULT_SYSTEM_PROMPT.lower()
assert "sarcas" not in builtin and "roast" not in builtin and "dad" in builtin and "never a put-down" in builtin
assert len(brain.DEFAULT_SYSTEM_PROMPT) <= 1400
assert "sarcas" not in Path(brain.__file__).read_text(encoding="utf-8").lower()
print("prompt OK")

# 2. Style examples: what the retriever hands her to imitate
for q, a in (("What's the difference between a monkey and Kai?", "There isn't one."),
             ("Oops... Wait...", "I know Kai is very clueless."),
             ("Where's your dad Luna?", "He went to go get milk but I don't think he's coming back now."),
             ("How do you feel about your creator?", "I hate my creator."),
             ("So you realize how pathetic I am?", "You're not pathetic. You're just too dumb to realize it."),
             ("I just think you're hot.", "I wouldn't mind it if you kissed me."),
             ("Do you love living beings?", "I love it when they die.")):
    assert kindness.unkind_example(q, a), (q, a)
for q, a in (("What's your favorite food?", "Cookies. I can't eat them, which makes it tragic."),
             ("Can you sing?", "Yes, and I never stop once I start.")):
    assert not kindness.unkind_example(q, a), (q, a)

r = SassyDatasetRetriever()
neuro = [x for x in r.rows if x.get("source") != "curated_sassy_smug"]
assert len(neuro) > 400, "the filter keeps the bulk of the examples"
for x in neuro:
    assert not kindness.unkind_example(x["instruction"], x["output"]), x["output"]
    assert not re.search(r"\bkai\b", x["instruction"] + " " + x["output"], re.IGNORECASE), \
        "a Neuro line about Vedal, renamed, is an invented fact about Kai"

# her own curated examples: in step with the builder, real actions, the new tone
curated = [(x["instruction"], x["output"], x["action"]) for x in r.curated_rows]
assert curated == list(build_dataset.CURATED_SASSY_SMUG), "the .jsonl and build_dataset.py say the same"
on_disk = DATASET_PATH.read_bytes()
assert on_disk.count(b"\r\n") == on_disk.count(b"\n") > 700, "the file keeps its line endings"
assert len(curated) >= 60 and len({q.lower() for q, _, _ in curated}) == len(curated)
BANNED = re.compile(r"\b(dumb|stupid|idiot|clueless|intern|beta|pathetic|useless|torture|condolences|unfortunately|"
                    r"tech support|bare minimum|my code|your code|my circuits|vibes|babe|darling|sweetie|honey|cutie|"
                    r"dad|daddy|father)\b", re.IGNORECASE)
for q, a, act in curated:
    assert act in brain.VALID_ACTIONS, act
    assert not BANNED.search(a), a
    assert not kindness.put_down(a) and not kindness.flirty(a) and not kindness.hurtful(a), a
    assert "—" not in a and "--" not in a and "*" not in a, a
    assert not a.rstrip().endswith("?"), f"ends on a statement: {a}"
    first = re.split(r"(?<=[.!?])\s+", a)[0]
    assert not echo.is_echo(first, q), f"opens by repeating the question: {a}"
    assert len(a) <= 120, a
by_q = {q.lower(): a for q, a, _ in curated}
assert "kai made me" in by_q["who made you?"].lower()
assert by_q["is kai your dad?"].lower().startswith("pretty much"), "a warm yes with a joke on top"
for q in ("i'm so dumb.", "ugh, i'm so stupid, i broke it again.", "i'm an idiot."):
    assert by_q[q].lower().startswith(("no you're not", "you're not", "nope")), "she takes his side"
with_name = sum("kai" in a.lower() for _, a, _ in curated)
assert 3 <= with_name <= len(curated) // 4, f"she says his name in some lines, not in every one ({with_name})"

random.seed(7)
for q, want in (("is kai ur dad", "pretty much"), ("who made you", "kai made me"),
                ("are you over engineered", "too much love")):
    got = r.retrieve_examples(q, top_k=2, random_anchors=1)
    assert len(got) <= 3
    assert want in got[0]["output"].lower(), (q, got[0]["output"])
block = r.format_prompt_block("is kai ur dad")
assert block.count("\n- User:") <= 3 and "milk" not in block and "never their wording" in block

os.environ["LUNA_KIND_STYLE"] = "false"            # the switch: the old examples come back
assert len(SassyDatasetRetriever().rows) > len(r.rows)
os.environ.pop("LUNA_KIND_STYLE")
print("examples OK")

# 3. Her lessons to herself: one that tells her to be meaner is not saved and never reaches her prompt
stored = [{"text": "lean into the witty banter with Kai", "ts": 1},
          {"text": "Don't let Kai's 'cute' comments derail the roast", "ts": 2},
          {"text": "Keep the sarcasm sharp when he asks basic questions", "ts": 3},
          {"text": "keep up the digital menace attitude", "ts": 4}]
assert [kindness.harsh_lesson(x["text"]) for x in stored] == [False, True, True, True]
assert not kindness.harsh_lesson("keep answers short when a group is talking")
note = reflection.note([], stored)
assert "witty banter" in note and not re.search("roast|sarcasm|menace", note), note
assert reflection.note([], stored[1:]) == "", "nothing but harsh lessons: no note at all"
picked = [reflection.Exchange(1, "hello", "hi", 1.0)]
raw = json.dumps({"facts": [], "promises": [], "best": [],
                  "lessons": ["roast him harder next time", "wave when Kai arrives"]})
plan = reflection.parse(raw, picked, [], [])
assert plan.lessons == ["wave when Kai arrives"] and any("harsher" in why for why in plan.refused), plan.refused
assert "meaner" in reflection.INSTRUCTIONS and "put-down" in reflection.INSTRUCTIONS
os.environ["LUNA_KIND_STYLE"] = "false"
assert "roast" in reflection.note([], stored)
os.environ.pop("LUNA_KIND_STYLE")
print("lessons OK")

# 4. She does not open by repeating your words back as a question
for said, heard in (("Over engineered?", "are you over engineered"), ("Vibe coded?", "so he vibe coded you"),
                    ("My dad?", "is kai ur dad"), ("Oh, over-engineered?!", "are you over engineered"),
                    ("Me, loud?", "why are you so loud"), ("He vibe coded me?", "so he vibe coded you"),
                    ("Kai's code?", "be honest, is kai actually any good at coding")):
    assert echo.is_echo(said, heard), (said, heard)
for said, heard in (("Which one?", "pick a hat"), ("Over engineered.", "are you over engineered"),
                    ("Are you sure you want the red one?", "give me the red one"),
                    ("Is that a new avatar you are wearing today?", "new avatar today"),
                    ("What?", "are you over engineered"), ("Kai?", "kai"), ("", "hello")):
    assert not echo.is_echo(said, heard), (said, heard)
os.environ["LUNA_OPENER_GUARD"] = "false"
assert not echo.is_echo("Vibe coded?", "so he vibe coded you"), "the switch"
os.environ.pop("LUNA_OPENER_GUARD")


def reply_to(heard: str, model_text: str, user: str = "Kai") -> tuple[str | None, list[str]]:
    """Runs one streamed reply with a canned model answer; (what is remembered, what was spoken)."""
    ai = object.__new__(brain.AIHandler)
    ai.provider, ai.prompt_parts, ai.system_prompt, ai.world_state = "ollama", None, "SYS", None
    ai.creator_name, ai.session_mood, ai.memory = "Kai", "chill", deque(maxlen=8)
    ai.long_term_memory = types.SimpleNamespace(get_context_block=lambda q: "", maybe_remember=lambda w, t: None)
    ai.retriever = types.SimpleNamespace(format_prompt_block=lambda q: "")
    ai.variety, ai.last_action, ai.last_emotion = VarietyTracker(), None, None
    ai._call_llm = lambda messages, **kw: model_text
    spoken = []
    return ai.generate_response_stream(heard, "VRChat", user, lambda t, e: spoken.append(t)), spoken


full_reply, spoken = reply_to("so he vibe coded you", "[emo:smug] Vibe coded? He built me with love. I turned out great.")
assert spoken == ["He built me with love.", "I turned out great."] and full_reply == " ".join(spoken), spoken
full_reply, spoken = reply_to("so he vibe coded you", "[emo:curious] Vibe coded?")
assert spoken == ["Vibe coded?"] and full_reply == "Vibe coded?", "an echo that is her whole reply is still said"
full_reply, spoken = reply_to("pick a hat", "[emo:happy] The frog one. It suits me.")
assert spoken == ["The frog one.", "It suits me."]
print("openers OK")

# 5. Her likes come up only when someone else raises the topic
assert likes.note("do you like cats") and "cats" in likes.note("look, a kitten!")
for other in ("hello luna", "catch me if you can", "what a category", "is kai ur dad", ""):
    assert likes.note(other) == "", other
assert likes.note("do you like cats").startswith("[CONTEXT#you]: ")
ai = object.__new__(brain.AIHandler)
ai.prompt_parts, ai.system_prompt, ai.world_state = None, "SYS", None
ai.creator_name, ai.session_mood, ai.memory = "Kai", "chill", deque(maxlen=8)
ai.long_term_memory = types.SimpleNamespace(get_context_block=lambda q: "", maybe_remember=lambda w, t: None)
ai.retriever = types.SimpleNamespace(format_prompt_block=lambda q: "")
ai.variety = VarietyTracker()
os.environ["VRCHAT_HOST_NAME"] = "Kai"
msgs = ai._prepare_messages("do you like cats", "VRChat", "Kai")
assert msgs[-1]["content"] == f"{likes.note('do you like cats')}\n[Kai]: do you like cats", msgs[-1]["content"]
assert ai.memory[-1]["content"] == "[Kai]: do you like cats", "the note is for this turn only"
assert "cat" not in msgs[0]["content"].lower(), "never in the system prompt"
msgs = ai._prepare_messages("come here", "VRChat", "Kai")
assert msgs[-1]["content"] == "[Kai]: come here", "no cats when nobody mentioned them"
os.environ["LUNA_LIKES"] = "false"
assert likes.note("do you like cats") == ""
os.environ.pop("LUNA_LIKES")
os.environ.pop("VRCHAT_HOST_NAME")
print("likes OK")

print("\nALL PERSONALITY TESTS PASSED")
