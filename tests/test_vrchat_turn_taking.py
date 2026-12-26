"""Polite turn-taking: wait while they're still talking, skip lone fillers, session log (no audio, no VRChat)."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna import console_log  # noqa: E402
from platforms.vrchat import turn_taking as tt  # noqa: E402


class Sim:
    """Fake clock: sleeping moves time forward; `voice_until` = when the speaker really stops."""

    def __init__(self, voice_until: float | None, line_lands_at: float | None = None):
        self.t = 100.0
        self.voice_until = voice_until
        self.line_lands_at = line_lands_at   # when their next transcript reaches the queue
        self.last_voice = 0.0

    def now(self):
        return self.t

    async def sleep(self, s):
        self.t += s

    def voice_ts(self):
        if self.voice_until is not None:
            return min(self.t, self.voice_until)
        return self.last_voice

    def qsize(self):
        return 1 if self.line_lands_at is not None and self.t >= self.line_lands_at else 0


def run(sim, **kw):
    return asyncio.run(tt.wait_for_floor(sim.voice_ts, sim.qsize, now=sim.now, sleep=sim.sleep, **kw))


# 1. Nobody talking: no wait at all
quiet = Sim(None)
quiet.last_voice = 98.0
assert run(quiet) == 0.0 and quiet.t == 100.0

# 2. The tail of the very line she's answering is not "still talking"
tail = Sim(voice_until=99.9)                       # voice heard 0.1 s ago...
assert run(tail, line_end_ts=99.6) == 0.0, "...but it's just that line arriving late in VRChat"

# 3. They kept talking: wait until they stop, then until their new line lands
going = Sim(voice_until=102.0, line_lands_at=102.9)
waited = run(going, line_end_ts=98.5)
assert 2.8 < waited < 3.2, waited
assert going.qsize() == 1, "the follow-up line is in the queue, ready to be merged"

# 4. They stopped but nothing more was transcribed (a cough): don't hang around forever
cough = Sim(voice_until=100.5)
waited = run(cough, line_end_ts=98.0)
assert 0.9 + tt.FOLLOWUP_S - 0.2 < waited < 1.0 + tt.FOLLOWUP_S + 0.2, waited

# 5. Someone who never stops: capped
forever = Sim(voice_until=10_000.0)
waited = run(forever, line_end_ts=90.0)
assert tt.MAX_WAIT_S <= waited < tt.MAX_WAIT_S + 0.3, waited

# 6. Music / a crowd (voices non-stop for the last 10 s): the signal is useless, answer now
assert run(Sim(voice_until=10_000.0), noisy_share=0.95) == 0.0
os.environ["VRCHAT_WAIT_TURN"] = "false"
assert run(Sim(voice_until=10_000.0)) == 0.0
os.environ.pop("VRCHAT_WAIT_TURN")
print("waiting for the floor OK")

# 7. A lone filler isn't a turn; real short lines still are
for text in ("Yeah.", "Okay", "Oh, okay.", "Hmm", "uh huh", "lol"):
    assert tt.is_backchannel(text), text
for text in ("Hi", "Hello Luna", "Wave for me, wave.", "Yeah I love that game", "Do you like Filipino?", "Stop", "Luna", ""):
    assert not tt.is_backchannel(text), text
os.environ["VRCHAT_SKIP_FILLERS"] = "false"
assert not tt.is_backchannel("Yeah.")
os.environ.pop("VRCHAT_SKIP_FILLERS")
print("fillers OK")

# 8. Session log: timestamped copy of the console, old files pruned, can be turned off
with tempfile.TemporaryDirectory() as d:
    folder = Path(d)
    for k in range(15):
        f = folder / f"luna_2026-01-{k + 1:02d}_00-00-00.log"
        f.write_text("old", encoding="utf-8")
        os.utime(f, (1000 + k, 1000 + k))
    real_out, real_err = sys.stdout, sys.stderr
    try:
        path = console_log.start_console_log(folder)
        print("[mic heard Kai] hello there")
        # a finished line is on disk at once, so the file can be read while she is still running
        assert path.read_text(encoding="utf-8").rstrip().endswith("hello there"), "the line is still in a buffer"
        print("two\nlines")
        sys.stderr.write("[WARNING x] careful\n")
    finally:
        tee_out = sys.stdout
        sys.stdout, sys.stderr = real_out, real_err
    tee_out._sink._file.close()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4 and lines[0].endswith(" [mic heard Kai] hello there"), lines
    assert all(len(ln) > 9 and ln[2] == ":" and ln[5] == ":" for ln in lines), "every line has a time"
    assert "careful" in lines[3]
    assert len(list(folder.glob("luna_*.log"))) == console_log.KEEP_FILES
    assert not (folder / "luna_2026-01-01_00-00-00.log").exists(), "oldest are removed"
    os.environ["LUNA_CONSOLE_LOG"] = "false"
    assert console_log.start_console_log(folder) is None and sys.stdout is real_out
    os.environ.pop("LUNA_CONSOLE_LOG")
print("session log OK")
# 9. The bug from the saved session: your voice reaches her VRChat ~1 s late, so judging a MIC line
#    by her VRChat's audio made her wait ~2 s on most replies. Each line now uses its own clock.
late_echo = Sim(voice_until=99.95)                  # her VRChat is still playing the end of your line
assert run(late_echo, line_end_ts=99.0) > 1.0, "the old mix-up: a full follow-up wait for nothing"
own_clock = Sim(None)
own_clock.last_voice = 99.1                          # your avatar's Voice signal stopped with the line
assert run(own_clock, line_end_ts=99.0, resumed_s=tt.RESUMED_MIC_S) == 0.0
resumed = Sim(voice_until=101.0, line_lands_at=101.8)   # ...and when you really do carry on talking
assert run(resumed, line_end_ts=99.0, resumed_s=tt.RESUMED_MIC_S) > 1.5

from platforms.vrchat import ear_gate  # noqa: E402
lg = ear_gate.ActivityLog()
assert lg.last() == 0.0
lg.mark(5.0)
lg.mark(7.5)
assert lg.last() == 7.5
print("each line judged on its own clock OK")

# 10. Speech-to-text hints
from platforms.vrchat import hearing  # noqa: E402

os.environ.pop("LUNA_STT_MODEL", None)
assert hearing.stt_models() == ["whisper-large-v3", "whisper-large-v3-turbo"]
os.environ["LUNA_STT_MODEL"] = "whisper-large-v3-turbo"
assert hearing.stt_models() == ["whisper-large-v3-turbo"]
os.environ.pop("LUNA_STT_MODEL")
prompt = hearing.stt_prompt(["Kai", "Moonshell", "kai", "", "x" * 40], "I said the lion  looks like he's judging our stream.")
assert prompt == "Luna, Kai, Moonshell. I said the lion looks like he's judging our stream.", prompt
assert len(hearing.stt_prompt(["Kai"], "word " * 200)) <= hearing.MAX_PROMPT_CHARS
assert hearing.stt_prompt(["Kai"]) == "Luna, Kai."
assert hearing.is_prompt_echo("The lion looks like he's judging our stream.", prompt), "Whisper reciting the hint"
assert hearing.is_prompt_echo("Luna, Kai.", "Luna, Kai.")
assert not hearing.is_prompt_echo("Why do you hate lions?", prompt)
assert not hearing.is_prompt_echo("Kai", prompt), "too short to call"
os.environ["LUNA_STT_CONTEXT"] = "false"
assert hearing.stt_prompt(["Kai"], "anything") == ""
os.environ.pop("LUNA_STT_CONTEXT")
print("speech-to-text hints OK")

# 11. She never says the exact same sentence again
from luna.variety import VarietyTracker  # noqa: E402

v = VarietyTracker()
v.note("[emo:smug] I'm an AI, I read minds. Well, mostly just yours.")
assert v.is_repeat("I'm an AI, I read minds.") and v.is_repeat("well mostly just yours!")
assert not v.is_repeat("I read books sometimes."), "new sentences pass"
assert not v.is_repeat("Boop!") and not v.is_repeat("Hey Kai!"), "tiny interjections are allowed again"
os.environ["LUNA_VARIETY"] = "false"
assert not v.is_repeat("I'm an AI, I read minds.")
os.environ.pop("LUNA_VARIETY")
print("no repeated sentences OK")
print("\nALL TURN-TAKING CHECKS PASSED")
