"""Her console shows the conversation; the detail (radar, eyes, timings, dropped clips) stays in the log file.
Offline: no VRChat, audio or API calls."""
import io
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from luna import console_log, console_view  # noqa: E402

KIND = console_view.kind

# ── what each line is ──
assert KIND("[mic heard Kai] How you doing, baby?") == "them"
assert KIND("[world-ears heard Mika] hi luna") == "them"
assert KIND("luna [shrug_big | teasing] > Sorry, no baby.") == "luna"
assert KIND("luna (greet) [wave | neutral] > Oh, hi.") == "luna"
assert KIND("     [teasing] > I'm just here, not a pet.") == "luna", "her second sentence"
for line in (
    "[radar] nearest head 1.2 m, 1 deg left, 5 deg down",
    "        [radar] nearest head 1.6 m, 3 deg right, 1 deg up",
    "[eyes] locked on person #4 (1 in view)",
    "[latency] endpoint 0.45 | stt 0.32 | wait 0.01 => first sound 3.41s after you stopped talking",
    '[mic] (not speech: speech-to-text gave it 60% odds of being no speech) "Kai."',
    "[legs] stopped: 1.0 m from them (by her own steps)",
    "[turn] turning right to the head 1.4 m off to her side",
    "[queue] merged 2 messages from Kai",
    "[group] with Kai (person #12)",
):
    assert KIND(line) == "detail", line
for line in (
    "[ears] Groq speech-to-text is rate limited: she is on the backup recogniser (Google)",
    "[AI Fallback] the local backup model 'llama3.2:3b' did not answer (Failed to connect to Ollama)",
    "[AI Failover] qwen unavailable -> switched active brain to gpt-oss",
    "[mic] your VRChat microphone is open: she now takes a sound for you talking only when ...",
    "[vrchat] Player joined: Mika",
    "[a tag nobody has listed yet] something new",
    "  Brain     : groq / qwen",
    "Traceback (most recent call last):",
    "",
):
    assert KIND(line) == "other", line     # anything not known to be chatter is shown
print("line kinds OK")

# ── the chat view: detail lines are left out, everything else is printed untouched ──
v = console_view.View(mode="chat", color=False)
out = v.feed("[radar] nearest head 1.2 m\n[mic heard Kai] hello\n[eyes] locked on person #4\n")
assert out == "[mic heard Kai] hello\n", repr(out)
# print() sends the text and the newline as two writes
assert v.feed("luna [wave | happy] > Hi.") == "" and v.feed("\n") == "luna [wave | happy] > Hi.\n"
assert v.feed("[radar] one") == "" and v.feed("\n") == "", "a hidden line leaves no empty line behind"
# a line with no newline yet (the 'you > ' prompt) appears when the stream is flushed, and its rest follows
assert v.feed("you > ") == "" and v.pending() == "you > "
assert v.feed("typed by hand\n") == "typed by hand\n"
assert v.pending() == ""
# blank lines between turns survive, but not a run of them left by hidden lines
v = console_view.View(mode="chat", color=False)
got = v.feed("\n[mic heard Kai] a\n\n[radar] x\n\n[radar] y\n\nluna [wave | happy] > b\n")
assert got == "\n[mic heard Kai] a\n\nluna [wave | happy] > b\n", repr(got)
print("chat view OK")

# ── the full view prints every line ──
v = console_view.View(mode="all", color=False)
text = "[radar] nearest head 1.2 m\n[mic heard Kai] hello\n"
assert v.feed(text) == text
print("full view OK")

# ── colour: only the two speakers, only when asked, and never a changed word ──
v = console_view.View(mode="chat", color=True)
them = v.feed("[mic heard Kai] hello\n")
hers = v.feed("luna [wave | happy] > Hi.\n")
plain = v.feed("[vrchat] Player joined: Mika\n")
assert them.startswith("\x1b[") and them.endswith("\x1b[0m\n") and "[mic heard Kai] hello" in them
assert hers.startswith("\x1b[") and hers.endswith("\x1b[0m\n") and them[:6] != hers[:6], "two different colours"
assert plain == "[vrchat] Player joined: Mika\n"
print("colour OK")

# ── switching while she runs ──
os.environ.pop("LUNA_CONSOLE_VIEW", None)
assert console_view.mode_from_env() == "chat"
os.environ["LUNA_CONSOLE_VIEW"] = "all"
assert console_view.mode_from_env() == "all"
os.environ["LUNA_CONSOLE_VIEW"] = "nonsense"
assert console_view.mode_from_env() == "chat"
os.environ.pop("LUNA_CONSOLE_VIEW")
console_view.set_mode("chat")
assert console_view.command("hello luna") is None, "ordinary typing is not a command"
assert "everything" in console_view.command("details") and console_view.current_mode() == "all"
assert "conversation" in console_view.command("details") and console_view.current_mode() == "chat"
assert console_view.command("DETAILS ") is not None and console_view.current_mode() == "all"
console_view.set_mode("chat")
print("switching OK")

# ── wired into the console log: the file keeps every line, the console only the conversation ──
with tempfile.TemporaryDirectory() as d:
    real_out, real_err = sys.stdout, sys.stderr
    fake = io.StringIO()
    sys.stdout = fake
    try:
        path = console_log.start_console_log(Path(d))
        print("[radar] nearest head 1.2 m, 1 deg left")
        print("[mic heard Kai] hello there")
        print("luna [wave | happy] > Hi.")
        print("[eyes] locked on person #4 (1 in view)")
        sys.stdout.flush()
        tee = sys.stdout
    finally:
        sys.stdout, sys.stderr = real_out, real_err
    tee._sink._file.close()
    saved = path.read_text(encoding="utf-8").splitlines()
    assert len(saved) == 4 and "[radar]" in saved[0] and "[eyes]" in saved[3], saved
    assert fake.getvalue() == "[mic heard Kai] hello there\nluna [wave | happy] > Hi.\n", repr(fake.getvalue())
print("log keeps everything OK")

# -- lines that arrive through Python logging carry "[INFO logger.name]" in front of the real tag --
assert console_view.kind("[INFO platforms.vrchat.group_talk] [group] Kai is person #4 (radar)") == "detail"
assert console_view.kind("[DEBUG platforms.vrchat.osc] [radar] nearest head 1.4 m") == "detail"
assert console_view.kind("[INFO platforms.vrchat.group_talk] started") == "other"          # no chatter tag: shown
assert console_view.kind("[WARNING platforms.vrchat.group_talk] [group] lost her ears") == "other"   # trouble is always shown
assert console_view.kind("[ERROR luna.brain] [queue] failed") == "other"
_v = console_view.View(mode="chat")
assert _v.feed("[INFO platforms.vrchat.group_talk] [group] Kai is person #4 (radar)\n") == "", "a logged detail line reached the typing window"
print("logged detail lines hidden OK")

print("\nALL CONSOLE VIEW CHECKS PASSED")
