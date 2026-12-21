"""Luna's personality files and script-style chat lines (luna/prompter.py + brain wiring). No API, no audio."""
import os
import re
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna import brain, prompter  # noqa: E402

for k in ("LUNA_PROMPT_FILES", "LUNA_INSTRUCTIONS", "LUNA_CHARACTER", "LUNA_SCENE", "VRCHAT_HOST_NAME"):
    os.environ.pop(k, None)

# 1. Three files, joined as instructions -> extra rules -> character -> scene
parts = prompter.parts()
assert parts and all(parts), "the shipped files exist and are not empty"
sp = prompter.assemble(*parts, extra="- EXTRA RULE")
order = [sp.index(parts[0][:40]), sp.index("- EXTRA RULE"), sp.index("### Character ###"),
         sp.index(parts[1][:40]), sp.index("### Scene ###"), sp.index(parts[2][:40])]
assert order == sorted(order), order
assert prompter.system_prompt() == prompter.assemble(*parts)
assert "\r" not in sp
print("layout OK")

# 2. What the files must still say: the user's standing rules survive the new tone
low = prompter.system_prompt().lower()
assert "roleplaying as luna" in low and "casual, funny and a little sarcastic" in low
assert "end on a statement" in low and "pet names" in low and "never invent" in low
assert "up to 4" in low, "longer replies are allowed, not required"
for word in ("on stream", "streamer", "twitch", "viewers", "neuro"):
    assert word not in low, word
told = set(re.findall(r"\[action:(\w+)\]", prompter.system_prompt()))
assert told and told <= brain.VALID_ACTIONS, told - brain.VALID_ACTIONS
print("content OK")

# 3. Off switch and a missing file fall back to the built-in prompt
os.environ["LUNA_PROMPT_FILES"] = "false"
assert prompter.parts() is None and prompter.system_prompt() is None
cfg = brain.load_persona_config()
assert cfg["parts"] is None and cfg["system_prompt"] == brain.DEFAULT_SYSTEM_PROMPT
os.environ.pop("LUNA_PROMPT_FILES")
os.environ["LUNA_CHARACTER"] = "no_such_character"
assert prompter.parts() is None, "a missing character file is not a crash"
assert brain.load_persona_config()["system_prompt"] == brain.DEFAULT_SYSTEM_PROMPT
os.environ["LUNA_CHARACTER"] = "../../../persona"      # only letters, digits, - and _ survive
assert prompter.path("characters").parent == prompter.PROMPT_DIR / "characters"
os.environ.pop("LUNA_CHARACTER")
cfg = brain.load_persona_config()
assert cfg["parts"] == parts and cfg["name"] == "Luna" and cfg["creator"] == "Kai"
assert "stream" not in brain.DEFAULT_SYSTEM_PROMPT.lower()
print("fallback OK")

# 4. Script lines: the host's display name becomes the creator's name, newlines go
assert prompter.line("kairu!", "hello\nthere  you", "kairu!") == "[Kai]: hello there you"
assert prompter.line("Mika", "hi", "kairu!") == "[Mika]: hi"
assert prompter.line("Kai", "hi", "kairu!") == "[Kai (a different player)]: hi", "a stranger can't pose as the creator"
assert prompter.line("Zed [afk]", "yo", "Kai") == "[Zed (afk)]: yo"
assert prompter.line("", "yo") == "[Someone]: yo"

# 5. The note about who is speaking
assert prompter.speaker_note("kairu!", "KAIRU!") == ""
mika = prompter.speaker_note("Mika", "Kai")
assert mika.startswith("[CONTEXT#speaker]: Mika is another VRChat player") and "no roasting" in mika
assert "person on Web" in prompter.speaker_note("Mika", "Kai", platform="Web")
unknown = prompter.speaker_note("Someone nearby", "Kai")
assert "Don't guess a name" in unknown and "Someone nearby" not in unknown
from platforms.vrchat import crowd, voices  # noqa: E402
assert crowd.UNKNOWN.lower() == prompter.UNKNOWN_PREFIX and voices.UNKNOWN is crowd.UNKNOWN, "one name for an unknown speaker"
print("lines and notes OK")

# 6. A label the model writes in front of its own words is never spoken
assert prompter.strip_own_label("[Luna]: Told you so.") == "Told you so."
assert prompter.strip_own_label("Luna: hi there") == "hi there"
assert prompter.strip_own_label("Nope: not a label.") == "Nope: not a label."
assert prompter.strip_own_label("I said [this]: once.") == "I said [this]: once."
assert brain.AIHandler._clean_spoken("[emo:smug] [Luna]: Told you so.") == "Told you so."
print("own label OK")

# 7. Brain wiring: rules sit between instructions and character; history is script lines;
#    the speaker note reaches the model for this turn only
ai = object.__new__(brain.AIHandler)
ai.prompt_parts = parts
ai.system_prompt = "UNUSED"
ai.world_state = None
ai.creator_name = "Kai"
ai.session_mood = "chill"
ai.memory = []
ai.long_term_memory = types.SimpleNamespace(get_context_block=lambda q: "", maybe_remember=lambda who, text: None)
ai.retriever = types.SimpleNamespace(format_prompt_block=lambda q: "")
ai.variety = types.SimpleNamespace(prompt_block=lambda: "")
system = ai._build_system_prompt("chill")
assert system.index("VOICE EMOTION TAG") < system.index("### Character ###") < system.index("### Scene ###")
assert system.rstrip().endswith("[your mood right now: chill]") and "stream vibe" not in system
os.environ["VRCHAT_HOST_NAME"] = "kairu!"
msgs = ai._prepare_messages("come here", "VRChat", "kairu!")
assert msgs[-1]["content"] == "[Kai]: come here" and ai.memory[-1]["content"] == "[Kai]: come here"
msgs = ai._prepare_messages("nice hat", "VRChat", "Mika", context="[Room: quiet]")
assert msgs[-1]["content"] == f"[Room: quiet]\n{mika}\n[Mika]: nice hat", msgs[-1]["content"]
assert ai.memory[-1]["content"] == "[Mika]: nice hat", "notes are not stored"
ai.prompt_parts = None                     # files off: the old single prompt, same rules appended
ai.system_prompt = "BUILT-IN"
assert ai._build_system_prompt("chill").startswith("BUILT-IN\n- IDENTITY & MEMORY")
os.environ.pop("VRCHAT_HOST_NAME")
print("brain wiring OK")

# 8. The studio app's save: writes the chosen file, never outside the prompts folder
with tempfile.TemporaryDirectory() as tmp:
    real = prompter.PROMPT_DIR
    prompter.PROMPT_DIR = Path(tmp)
    try:
        target = prompter.save("characters", "  I'm a test.  ", name="../evil")
        assert target == Path(tmp) / "characters" / "evil.txt" and target.read_text(encoding="utf-8") == "I'm a test.\n"
        assert prompter.load("characters", "evil") == "I'm a test."
    finally:
        prompter.PROMPT_DIR = real
assert 30 <= brain.REPLY_TOKENS <= 400
print("\nALL PROMPTER TESTS PASSED")
