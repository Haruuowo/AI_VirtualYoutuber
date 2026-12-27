"""World-ears hear only Luna's VRChat (not Discord / the PC); kinder, less repetitive Luna (no audio, no API)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna.variety import VarietyTracker  # noqa: E402
from platforms.vrchat import process_audio as pa  # noqa: E402

# 1. Mode switch: only her VRChat by default
os.environ.pop("VRCHAT_WORLD_EARS", None)
assert pa.world_ears_mode() == "vrchat"
for raw, want in (("all", "vrchat"), ("PC", "vrchat"), ("off", "off"), ("false", "off"), ("vrchat", "vrchat"), ("?", "vrchat")):
    assert pa.world_ears_mode(raw) == want, raw
print("ears mode OK")

# 2. Silence is only added once the program has gone quiet, never inside real audio
tick = int(pa.CHUNK_S * pa.RATE) * 2 * pa.CHANNELS
assert pa.silence_fill(1920, 0) == 0 and pa.silence_fill(1920, 5) == 0, "never pad real audio"
assert pa.silence_fill(0, 1) == 0, "one empty tick is just jitter"
assert pa.silence_fill(0, 2) == tick and pa.silence_fill(0, 50) == tick
assert tick % (2 * pa.CHANNELS) == 0
print("silence fill OK")


# 3. Her VRChat stays inaudible to the user, but recordable when her ears need it
class Vol:
    def __init__(self, level=1.0, mute=0):
        self.level, self.mute = level, mute

    def GetMute(self): return self.mute
    def GetMasterVolume(self): return self.level
    def SetMute(self, m, _): self.mute = m
    def SetMasterVolume(self, v, _): self.level = v


v = Vol(1.0, 0)
assert pa.keep_quiet(v, "vrchat") and (v.level, v.mute) == (pa.QUIET_VOLUME, 0)
assert not pa.keep_quiet(v, "vrchat"), "nothing to do the second time"
v = Vol(1.0, 1)  # left muted by an older brain: a muted program records as silence
assert pa.keep_quiet(v, "vrchat") and v.mute == 0 and v.level == pa.QUIET_VOLUME
v = Vol(1.0, 0)   # ears off: nothing to record, so her VRChat is simply muted
assert pa.keep_quiet(v, "off") and v.mute == 1 and not pa.keep_quiet(v, "off")
assert 0.25 <= pa.QUIET_GAIN * pa.QUIET_VOLUME <= 1.0 and pa.QUIET_VOLUME <= 0.02
assert pa.QUIET_VOLUME <= 0.002, "1% was still audible: Kai heard his own voice back"
v = Vol(0.01, 0)   # left at the old 1% by an older brain
assert pa.keep_quiet(v, "vrchat") and v.level == pa.QUIET_VOLUME
v = Vol(pa.QUIET_VOLUME * 1.2, 0)
assert not pa.keep_quiet(v, "vrchat"), "close enough: don't fight the mixer over rounding"
for raw, want in (("0.003", 0.003), ("5", 0.02), ("0", 0.0002), ("junk", 0.001), ("0.00001", 0.0002)):
    os.environ["VRCHAT_QUIET_VOLUME"] = raw
    assert pa._quiet_volume() == want, raw
os.environ.pop("VRCHAT_QUIET_VOLUME")
print("quiet-not-muted OK")

# 4. Only ever Luna's VRChat (--profile=1)
import psutil  # noqa: E402


class P:
    def __init__(self, pid, name, cmd):
        self.pid, self.info = pid, {"name": name, "cmdline": cmd}


real = psutil.process_iter
try:
    psutil.process_iter = lambda attrs=None: [
        P(1, "Discord.exe", ["Discord.exe"]), P(2, "VRChat.exe", ["VRChat.exe", "--profile=0"]),
        P(3, "VRChat.exe", ["VRChat.exe", "--profile=1", "--osc=9002:127.0.0.1:9003"])]
    assert pa.find_luna_vrchat_pid() == 3
    psutil.process_iter = lambda attrs=None: [P(2, "VRChat.exe", ["VRChat.exe", "--profile=0"]),
                                              P(4, "VRChat.exe", ["VRChat.exe"])]
    assert pa.find_luna_vrchat_pid() is None, "never the user's own VRChat"
finally:
    psutil.process_iter = real
print("process pick OK")

# 5. Variety: she is told which openers and jokes are worn out
t = VarietyTracker()
assert t.prompt_block() == ""
for line in ("[emo:smug] Oh please! Your tired programmer brain needs coffee.",
             "[emo:happy] [action:wave] Ooh, nice hat!",
             "[emo:teasing] Oh please, the tired programmer strikes again!",
             "[emo:curious] Wait, you play Overwatch?"):
    t.note(line)
block = t.prompt_block()
assert "'oh please...'" in block and "'tired programmer'" in block, block
assert "'wait you...'" in block, "her last opener is off limits too"
assert "emo" not in block and "action" not in block, "tags aren't phrases"
assert len(block) < 700
assert 'Oh please! Your tired programmer brain needs coffee.' in block, 'her exact lines are shown'
fresh = VarietyTracker()
fresh.note("[emo:happy] Hi there, I love your avatar!")
assert "overused" not in fresh.prompt_block()
os.environ["LUNA_VARIETY"] = "false"
assert t.prompt_block() == ""
os.environ.pop("LUNA_VARIETY")
old = VarietyTracker(keep=3)
for line in ("Oh please, stop.", "Hi friend!", "Nice one, friend!", "That is so cool!", "Tell me more!"):
    old.note(line)
assert "oh please" not in old.prompt_block(), "old lines are forgotten"
print("variety OK")

# 6. Persona: statements not questions, fond teasing for Kai only, no running gags
from luna import prompter  # noqa: E402
os.environ.pop("LUNA_PROMPT_FILES", None)
full_prompt = prompter.system_prompt()
sp = full_prompt.lower()
assert "end on a statement" in sp and "not a chatbot" in sp and "no running gags" in sp
assert "i tease kai like a cheeky kid" in sp and "roast kai" not in sp, "the teasing is fond (PLANS.md 1)"
assert "never roast or belittle them" in sp, "friends still get the friendly version"
assert "ask things" not in sp and "mix questions" not in sp, "the lines that made her end on a question"
assert "tease kai as your tired programmer" not in sp
assert len(full_prompt) < 2900, "every character is paid for on every turn"
from luna import brain  # noqa: E402
src = Path(brain.__file__).read_text(encoding="utf-8")
assert "roasting Kai" not in src and "self.variety.note(reply)" in src
assert "Ooh" not in brain.EMOTION_TAG_INSTRUCTION, "a list of openers becomes the opener of every reply"
print("persona OK")
# 7. Ear gate: her VRChat ears skip Kai's avatar, her own echo, and what the mic already heard
from platforms.vrchat import ear_gate as eg  # noqa: E402

T = 1000.0


def log_with(spans):
    lg = eg.ActivityLog()
    for a_, b_ in spans:
        t_ = a_
        while t_ <= b_:
            lg.mark(T + t_)
            t_ += 0.05
    return lg


nobody = eg.ActivityLog()
assert nobody.coverage(T, T + 3) == 0.0
half = log_with([(0.0, 1.5)])
assert 0.45 < half.coverage(T, T + 3.0) < 0.7 and half.coverage(T + 5, T + 8) == 0.0
assert half.coverage(T + 3, T + 3) == 0.0, "empty span"

kai_talking = log_with([(0.0, 3.0)])          # Kai's avatar Voice parameter was moving the whole time
luna_talking = log_with([(10.0, 14.0)])
assert eg.verdict(T + 0.2, T + 2.8, kai_talking, luna_talking, False) == "kai"
assert eg.verdict(T + 0.2, T + 2.8, kai_talking, luna_talking, True) == "kai", "even if it says 'luna': the mic has it"
assert eg.verdict(T + 10.5, T + 13.0, kai_talking, luna_talking, False) == "self", "her echo"
assert eg.verdict(T + 10.5, T + 13.0, kai_talking, luna_talking, True) == "ok", "someone calling her name over her"
assert eg.verdict(T + 20.0, T + 22.0, kai_talking, luna_talking, False) == "ok", "a friend, in the clear"
assert eg.verdict(T + 13.5, T + 18.0, kai_talking, luna_talking, False) == "ok", "starts as she finishes"
kai_blip = log_with([(20.0, 20.2)])           # Kai coughs while a friend talks for 4 s
assert eg.verdict(T + 19.0, T + 23.0, kai_blip, nobody, False) == "ok"

said = {"what", "game", "should", "we", "play", "next"}
mic = [(T + 30.0, said)]
assert eg.verdict(T + 28, T + 30.5, nobody, nobody, False, {"what", "game", "should", "we", "play"}, mic) == "dup"
assert eg.verdict(T + 28, T + 30.5, nobody, nobody, False, {"nice", "avatar", "where", "from"}, mic) == "ok"
assert eg.verdict(T + 58, T + 60.0, nobody, nobody, False, said, mic) == "ok", "same words much later = new sentence"
os.environ["VRCHAT_EAR_GATE"] = "false"
assert eg.verdict(T + 0.2, T + 2.8, kai_talking, luna_talking, False) == "ok"
os.environ.pop("VRCHAT_EAR_GATE")
old_marks = eg.ActivityLog(keep_s=5.0)
for k in range(200):
    old_marks.mark(T + k * 0.1)
assert len(old_marks._marks) <= 60, "old marks are dropped"
print("ear gate OK")
# 8. Both ears hearing one sentence = one answer, whichever ear was first
q = {"do", "you", "like", "filipino"}
assert eg.heard_already(q, T + 3.0, [(T + 1.0, set(q))])
assert not eg.heard_already(q, T + 30.0, [(T + 1.0, set(q))]), "asked again later = a new question"
assert not eg.heard_already({"hi", "luna"}, T + 1.5, [(T + 1.0, {"hi", "luna"})]), "too short to be sure"
assert not eg.heard_already(q, T + 3.0, [(T + 1.0, {"wave", "for", "me", "wave"})])
print("one answer per sentence OK")

# 9. A sentence cut in half by a pause is put back together before she answers
import time as _time  # noqa: E402

for text, cut in (("because right now she only has", True), ("I was thinking that maybe we could,", True),
                  ("I went to the", True), ("She has her own up.", False), ("Do you like Filipino?", False),
                  ("Wave for me, wave.", False), ("hi luna", False), ("what is it for?", False)):
    assert eg.looks_unfinished(text) is cut, text

got = []
j = eg.FragmentJoiner(lambda text, payload: got.append((text, payload)), hold_s=0.15)
j.feed("Do you like Filipino?", 1)
assert got == [("Do you like Filipino?", 1)], "finished sentences go straight through"
j.feed("because right now she only has", 2)
assert len(got) == 1, "held back"
j.feed("one outfit.", 3)
assert got[-1] == ("because right now she only has one outfit.", 3), got[-1]
j.feed("I went to the", 4)
_time.sleep(0.4)
assert got[-1] == ("I went to the", 4), "nothing more came: answer what there is"
assert len(got) == 3

talking = {"on": True}
got2 = []
j2 = eg.FragmentJoiner(lambda t_, p_: got2.append(t_), hold_s=0.1, still_talking=lambda: talking["on"], max_hold_s=5.0)
j2.feed("so what I mean is")
_time.sleep(0.35)
assert got2 == [], "still mid-sentence (avatar voice is active): keep waiting"
talking["on"] = False
_time.sleep(0.3)
assert got2 == ["so what I mean is"]

got3 = []
j3 = eg.FragmentJoiner(lambda t_, p_: got3.append(t_), hold_s=0.0)
j3.feed("because right now she only has")
assert got3 == ["because right now she only has"], "VRCHAT_MIC_JOIN_S=0 turns the wait off"
got4 = []
j4 = eg.FragmentJoiner(lambda t_, p_: got4.append(t_), hold_s=5.0)
for part in ("and then we went to", "the shop and", "bought a"):
    j4.feed(part)
assert got4 == ["and then we went to the shop and bought a"], "never holds more than two joins"
print("sentence joining OK")

# 10. Same trigger twice must not give the same line twice: she is shown what she just said
boop = VarietyTracker()
boop.note("[emo:happy] Boop! That tickles!")
assert '"Boop! That tickles!"' in boop.prompt_block()
print("no word-for-word repeats OK")
# 11. Friends must get through: Kai's mic hearing the room (Voice 0.02-0.15) is not Kai talking
os.environ.pop("VRCHAT_KAI_VOICE_MIN", None)
lvl = eg.VoiceLevel()
kai_log = eg.ActivityLog()
t_ = T
# 4 s of a friend talking: Kai's mic picks them up from his headphones at a low level
for k in range(40):
    val = (0.05, 0.12, 0.03, 0.14, 0.08)[k % 5]
    if lvl.is_talking(val, t_):
        kai_log.mark(t_)
    t_ += 0.1
assert kai_log.coverage(T, T + 4.0) == 0.0, "room noise must not look like Kai"
assert eg.verdict(T, T + 4.0, kai_log, eg.ActivityLog(), False) == "ok", "the friend is answered"
# 3 s of Kai really speaking: peaks 0.3-0.8 with quieter moments between syllables
start_kai = t_
for k in range(30):
    val = (0.55, 0.18, 0.8, 0.12, 0.35, 0.6)[k % 6]
    if lvl.is_talking(val, t_):
        kai_log.mark(t_)
    t_ += 0.1
assert kai_log.coverage(start_kai, start_kai + 3.0) > 0.9
assert eg.verdict(start_kai + 0.2, start_kai + 2.8, kai_log, eg.ActivityLog(), False) == "kai"
assert 0.08 <= lvl.threshold() <= 0.25
quiet_mic = eg.VoiceLevel(start_peak=0.3)        # someone with a quiet microphone still counts
assert quiet_mic.is_talking(0.1, T) and not quiet_mic.is_talking(0.05, T + 0.1)
os.environ["VRCHAT_KAI_VOICE_MIN"] = "0.4"
assert not eg.VoiceLevel().is_talking(0.3, T) and eg.VoiceLevel().is_talking(0.45, T)
os.environ.pop("VRCHAT_KAI_VOICE_MIN")
print("friends are heard OK")

# 12. Kai is heard ONCE: his avatar's voice reaches her VRChat late, and alone with him it is always him
short = log_with([(0.0, 0.5)])                   # "Is it?" on his avatar's Voice signal
assert short.coverage(T + 0.8, T + 1.3) == 0.0, "the old check: 0.8 s late = missed completely"
assert short.coverage_lagged(T + 0.8, T + 1.3) >= 0.45
assert eg.is_kai(T + 0.8, T + 1.3, short) and eg.verdict(T + 0.8, T + 1.3, short, nobody, False) == "kai"
assert eg.verdict(T + 0.8, T + 1.3, short, nobody, True) == "kai", "saying 'Luna' doesn't make it someone else"
long_kai = log_with([(0.0, 3.0)])
assert eg.is_kai(T + 0.6, T + 3.6, long_kai)
# a friend answering after Kai stopped is not Kai, even though the delay window reaches back
assert not eg.is_kai(T + 3.5, T + 4.5, long_kai), "a quick 1 s reply half a second later"
assert not eg.is_kai(T + 3.3, T + 5.3, long_kai), "a longer reply right away"
assert eg.verdict(T + 3.5, T + 4.5, long_kai, nobody, False) == "ok"
assert not eg.is_kai(T + 10.0, T + 12.0, long_kai) and not eg.is_kai(T, T + 2.0, None, eg.ActivityLog())
# his microphone is a second witness: no OSC signal at all (or he spoke too softly for it)
mic_log = eg.ActivityLog()
mic_log.mark_span(T + 20.0, T + 21.4)            # the mic heard a sentence from 20.0 to 21.4
assert not eg.is_kai(T + 20.6, T + 22.0, nobody) and eg.is_kai(T + 20.6, T + 22.0, nobody, mic_log)
assert eg.verdict(T + 20.6, T + 22.0, nobody, nobody, False, kai_mic=mic_log) == "kai"
assert eg.verdict(T + 30.0, T + 32.0, nobody, nobody, False, kai_mic=mic_log) == "ok"
mic_log.mark_span(T + 19.0, T + 19.5)            # an out-of-order span is ignored, not a crash
assert list(mic_log._marks) == sorted(mic_log._marks)
# nobody else in the room: whatever her VRChat plays is Kai (already heard by the mic)
assert eg.verdict(T + 40.0, T + 42.0, nobody, nobody, False, only_kai_here=True) == "kai"
assert eg.verdict(T + 40.0, T + 42.0, nobody, nobody, True, {"luna"}, [], only_kai_here=True) == "kai"
os.environ["VRCHAT_EAR_GATE"] = "false"
assert eg.verdict(T + 40.0, T + 42.0, nobody, nobody, False, only_kai_here=True) == "ok", "off switch"
os.environ.pop("VRCHAT_EAR_GATE")

from platforms.vrchat import vrchat_luna as vl  # noqa: E402
from platforms.vrchat.world_watcher import VRChatWorldState  # noqa: E402

os.environ["VRCHAT_MAIN_USER"] = "KaiMain"
agent = object.__new__(vl.LunaInVRChat)
agent.world = VRChatWorldState(self_name="Luna")
assert not agent._only_kai_here(), "room not known yet: never assume"
agent.world.player_joined("KaiMain")
assert agent._only_kai_here()
agent.world.player_joined("Mika")
assert not agent._only_kai_here(), "a friend is here: use the timing checks"
agent.world.player_left("Mika")
assert agent._only_kai_here()
os.environ.pop("VRCHAT_MAIN_USER")
print("Kai heard once OK")

# 13. A friend talking over her is not her echo: overlapping her speech is no longer enough
hers = [{"that", "horizon", "line", "where", "the", "blue", "meets", "the", "white", "is", "just", "perfect"},
        {"i", "would", "knock", "that", "building", "down"}]
garbled = {"the", "horizon", "line", "were", "blue", "meets", "white", "perfect"}      # her own voice, mangled
friend = {"hey", "does", "anyone", "want", "to", "play", "mini", "golf", "after", "this"}
assert eg.echo_like(garbled, hers) and not eg.echo_like(friend, hers)
assert eg.echo_like({"yeah", "okay"}, hers) and eg.echo_like(friend, None) and eg.echo_like(None, hers), "can't tell"
assert eg.verdict(T + 10.5, T + 13.0, nobody, luna_talking, False, garbled, [], own_said=hers) == "self"
assert eg.verdict(T + 10.5, T + 13.0, nobody, luna_talking, False, friend, [], own_said=hers) == "ok"
assert eg.verdict(T + 10.5, T + 13.0, nobody, luna_talking, False, friend, []) == "self", "no sentences known: as before"
assert eg.verdict(T + 10.5, T + 13.0, kai_talking, luna_talking, False, friend, [], own_said=hers) == "ok"
print("friends over her voice OK")
print("\nALL WORLD-EARS / VARIETY CHECKS PASSED")
