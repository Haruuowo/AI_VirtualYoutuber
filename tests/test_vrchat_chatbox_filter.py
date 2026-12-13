"""Chatbox reader: half a nametag or an unnamed bubble is not someone talking to Luna (no OCR, no VRChat)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import chatbox_filter as cf  # noqa: E402

NAMES = ["DumAlcoholicPa3", "kairu!", "Moonshell", "Bo"]

# 1. Pieces of a name (clipped nametag, OCR typos) are never chat
for junk in ("nolicPa3", "DumAlcoh", "Moonshel", "oonshell", "AlcoholicPa3", "Mo0nshell", "kairu"):
    assert cf.is_name_fragment(junk, NAMES), junk
for real in ("hi", "hello luna", "do you like pizza", "Moonshell is my friend and she's cool",
             "what's up", "lol", "dance", "nice avatar"):
    assert not cf.is_name_fragment(real, NAMES), real
assert not cf.is_name_fragment("boo", NAMES), "very short names can't make everything a fragment"
print("name fragments OK")

# 2. Modes
os.environ.pop("VRCHAT_CHATBOX", None)
assert cf.chatbox_mode() == "named"
for raw, want in (("all", "all"), ("off", "off"), ("false", "off"), ("named", "named"), ("?", "named")):
    assert cf.chatbox_mode(raw) == want

# 3. Default: only bubbles with the writer's nametag under them are answered
assert cf.should_answer("hi luna how are you", "Moonshell", NAMES) == (True, "")
ok, why = cf.should_answer("hi luna how are you", None, NAMES)
assert not ok and "nametag" in why
ok, why = cf.should_answer("nolicPa3", None, NAMES)          # the bug from the log
assert not ok and "piece of a nametag" in why
assert not cf.should_answer("nolicPa3", "Moonshell", NAMES)[0], "even with an author"
assert cf.should_answer("hi luna how are you", None, NAMES, mode="all")[0], "'all' = old behaviour"
assert not cf.should_answer("nolicPa3", None, NAMES, mode="all")[0], "...minus name fragments"
assert not cf.should_answer("hi luna", "Moonshell", NAMES, mode="off")[0]
print("chatbox filter OK")
print("\nALL CHATBOX FILTER CHECKS PASSED")
