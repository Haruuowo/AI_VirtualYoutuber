"""Luna ends on a statement: a question handed back at the end of a reply is never spoken (no API, no audio)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna import brain, endings  # noqa: E402
from luna.variety import VarietyTracker  # noqa: E402

os.environ.pop("LUNA_STATEMENT_ENDINGS", None)

# 1. What counts as a question, and which questions only hand the conversation back
assert endings.is_question("Which one?") and endings.is_question('She said "really?"')
assert not endings.is_question("Wait, seriously?!"), "'?!' is disbelief, not a question"
assert not endings.is_question("I already knew that.") and not endings.is_question("")
for line in ("What's up?", "How about you?", "What's on your mind, Kai?", "What adventure do you have in mind?",
             "What should we ask?", "Where to next, Kai?", "How's the vibe on your end?", "How's your day going, Kai?",
             "What's the plan, Kai?", "Ready to say hi and maybe share a fun fact?", "What do you think it is?",
             "Ano gusto mong pag-usapan, what do you want to talk about?", "Want me to finish it?"):
    assert endings.is_handback(line), line
for line in ("Which one?", "Where should I sit?", "What's pricey?", "Are you hiding them behind your back?",
             "Did I miss something?", "What's up.", "I know what's on your mind."):
    assert not endings.is_handback(line), line
print("patterns OK")

# 2. The rule: only a closing question after something else is ever dropped
g = endings.EndingGuard()
assert g.keep("What's up?", said_before=False), "her whole reply: she is really asking"
assert not g.keep("What's up?", said_before=True)
assert g.keep("Where should I sit?", said_before=True), "she needs the answer to do it"
g.note("I'd love to. Where should I sit?")
assert g.last_ended_question
assert not g.keep("Which side?", said_before=True), "two replies in a row ending on a question"
assert g.keep("Which side?", said_before=False)
g.note("Fine, the left one.")
assert g.keep("Which side?", said_before=True)
os.environ["LUNA_STATEMENT_ENDINGS"] = "false"
assert g.keep("What's up?", said_before=True), "off switch"
os.environ.pop("LUNA_STATEMENT_ENDINGS")
print("guard OK")


# 3. In the sentence stream: statements go out at once, a question waits for what comes next
def run(text, guard=None, pieces=7):
    h = object.__new__(brain.AIHandler)
    h.last_action = h.last_emotion = None
    h.endings = guard or endings.EndingGuard()
    out = []
    s = brain._SentenceStreamer(h, lambda t, emo: out.append(t))
    for i in range(0, len(text), pieces):      # arrives in small chunks, like the real stream
        s.feed(text[i:i + pieces])
    return out, s.finish(truncated=False), s


out, full, _ = run("[emo:happy] The sky here is gorgeous! What's on your mind, Kai?")
assert out == ["The sky here is gorgeous!"] and full == "The sky here is gorgeous!", out
out, full, _ = run("[emo:curious] Which one?")
assert out == ["Which one?"], "a question that is the whole reply is spoken"
out, full, _ = run("[emo:curious] Oh? That building is ugly. I would knock it down.")
assert out == ["Oh?", "That building is ugly.", "I would knock it down."], "a question in the middle stays, in order"
out, full, _ = run("[emo:smug] Wait, seriously?! I win again.")
assert out == ["Wait, seriously?!", "I win again."]
out, full, _ = run("[emo:happy] I'd love to. Where should I sit?")
assert out == ["I'd love to.", "Where should I sit?"], "a real question is kept"
asked = endings.EndingGuard()
asked.note("Where should I sit?")
out, full, _ = run("[emo:happy] Fine. Which chair?", asked)
assert out == ["Fine."], "but not twice in a row"

# a statement is never held back: it is out before the rest of the reply has arrived
h = object.__new__(brain.AIHandler)
h.last_action = h.last_emotion = None
h.endings = endings.EndingGuard()
live = []
st = brain._SentenceStreamer(h, lambda t, emo: live.append(t))
st.feed("[emo:smug] I invented swimming. ")
assert live == ["I invented swimming."] and st.emitted
st.feed("How about you? ")
assert live == ["I invented swimming."], "held: it may be the ending"
assert st.finish(truncated=False) == "I invented swimming."

os.environ["LUNA_STATEMENT_ENDINGS"] = "false"
out, full, _ = run("[emo:happy] Nice hat. What's up?")
assert out == ["Nice hat.", "What's up?"], "off: exactly as before"
os.environ.pop("LUNA_STATEMENT_ENDINGS")
print("stream OK")

# 4. She is told when her last reply ended on a question
v = VarietyTracker()
v.note("[emo:curious] Which one?")
assert "end this one on a statement" in v.prompt_block()
v.note("[emo:smug] The left one, obviously.")
assert "end this one on a statement" not in v.prompt_block()
print("\nALL ENDING CHECKS PASSED")
