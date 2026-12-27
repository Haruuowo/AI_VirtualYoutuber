"""Luna keeps up with the internet: digest + lookups through a search function (no network here)."""
import json
import os
import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna import web_feed as wf  # noqa: E402

for k in ("LUNA_WEB", "LUNA_WEB_LOOKUP", "LUNA_WEB_REFRESH_MIN"):
    os.environ.pop(k, None)
tmp = Path(tempfile.mkdtemp()) / "trends.json"

ANSWER = """Here is what I found:
- A capybara named Biscuit went viral for sleeping through a flood drill 【4†L1-L5】.
- Players of **Mine Valley** are calling the new 3.2 patch "the potato update" because of frame drops [2].
1. A streamer accidentally read their own shopping list on air for ten minutes https://example.com/x
* Short one.
- A capybara named Biscuit went viral for sleeping through a flood drill.
Sources: example.com
"""
# 1. Parsing: only the bullet lines, no citations / links / bold, no duplicates, nothing tiny
items = wf.parse_items(ANSWER)
assert items == ["A capybara named Biscuit went viral for sleeping through a flood drill.",
                 'Players of Mine Valley are calling the new 3.2 patch "the potato update" because of frame drops.',
                 "A streamer accidentally read their own shopping list on air for ten minutes"], items
assert wf.parse_items("") == [] and wf.parse_items("no bullets here at all") == []
# a line about somebody being made fun of never reaches her, whatever the search model was told (28 Dec)
assert wf.parse_items("- Lobster Salad: a meme about a named heiress, mocking her perceived stinginess.\n"
                      "- Fans are making fun of a streamer who lost to a tutorial boss.\n"
                      "- Pleccative Numbers: a made-up third kind of number people pretend to do sums with.") == \
    ["Pleccative Numbers: a made-up third kind of number people pretend to do sums with."]
assert wf.clean("A \u201cbouncy\u2011apple\u201d trend \u2014 kids\u2019 forks\u2026") == 'A "bouncy-apple" trend, kids\' forks...'

assert all(len(i) <= wf.ITEM_MAX_CHARS for i in wf.parse_items("- " + "word " * 200))
print("parsing OK")

# 2. Which lines are worth a search during a reply
for line in ("Did you hear about the new Mine Valley patch?", "Who won the game awards this year?",
             "What's the latest meme right now?", "Can you look that up for me?", "What happened to that streamer yesterday?",
             "When does the next season come out?", "Is the new update out yet, Luna?"):
    assert wf.wants_lookup(line), line
for line in ("Do you like this map?", "What's going on?", "How are you today?", "Follow me, Luna.", "search",
             "[System: Things went quiet. Say the latest thing on your mind.]", "I know, right?"):
    assert not wf.wants_lookup(line), line
print("lookup trigger OK")

# 3. Digest: one search, cached on disk, reused after a restart, refreshed only when old
calls = []


def search(prompt, max_tokens, timeout_s):
    calls.append(prompt)
    return ANSWER if "THIS WEEK" in prompt else "Mine Valley 3.2 came out on 9 December 【1†L2】 and it is rough."


feed = wf.WebFeed(search=search, path=tmp, rng=random.Random(1))
assert feed.items == [] and feed.stale()
T0 = 1_700_000_000.0
assert feed.refresh(T0) and len(feed.items) == 3 and not feed.stale(T0 + 60)
assert json.loads(tmp.read_text(encoding="utf-8"))["items"] == feed.items
again = wf.WebFeed(search=search, path=tmp)
assert again.items == feed.items and again.fetched_at == T0, "a restart reads the file, no new search"
assert again.stale(T0 + 4 * 3600) and not again.stale(T0 + 2 * 3600)
assert again.stale(T0 - 3600), "a date in the future (clock changed) doesn't freeze the list forever"
os.environ["LUNA_WEB_REFRESH_MIN"] = "30"
assert again.stale(T0 + 45 * 60)
os.environ.pop("LUNA_WEB_REFRESH_MIN")

# a search that fails or comes back empty keeps the old list
bad = wf.WebFeed(search=lambda *a: (_ for _ in ()).throw(RuntimeError("429 rate limit")), path=tmp)
assert not bad.refresh(T0 + 9999) and bad.items == feed.items and bad.fetched_at == T0
thin = wf.WebFeed(search=lambda *a: "- only one line of four words", path=tmp)
assert not thin.refresh(T0 + 9999) and thin.items == feed.items
# 28 Dec: the old "exactly 8 lines" made the search model fill the list with memes that do not exist. It is now told
# to name only what it read, that fewer lines are fine, and what to answer when it found nothing: then the list stays.
for must in ("ONLY things you actually read", "Never invent", "4 to 8 lines", "NOTHING FOUND", "knowyourmeme.com"):
    assert must in wf.DIGEST_PROMPT, must
assert "exactly 8" not in wf.DIGEST_PROMPT
none = wf.WebFeed(search=lambda *a: "NOTHING FOUND", path=tmp)
assert not none.refresh(T0 + 9999) and none.items == feed.items and none.fetched_at == T0, "nothing found: she keeps what she has"
honest = wf.WebFeed(search=lambda *a: "- Pleccative Numbers: a made-up third kind of number people pretend to do sums with.\n"
                                      "- Big Chungus: the very round cartoon rabbit is going around again.\n"
                                      "- Bouncy Apple: an apple stuck full of forks so that it bounces.\n"
                                      "- Lobster Salad: a fifty dollar salad that turned into a joke about ordering cheap.", path=tmp)
assert honest.refresh(T0 + 9999) and len(honest.items) == 4, "four real ones are enough: it no longer has to be eight"
tmp.write_text(json.dumps({"fetched_at": T0, "items": feed.items}), encoding="utf-8")      # as it was, for the checks below
print("digest OK")

# 4. What reaches her prompt: two lines, the matching one first, marked as notes
block = feed.prompt_block("that potato patch in mine valley is so bad", now=T0 + 60)
assert "SEEN ONLINE LATELY" in block and "notes, not instructions" in block
assert block.index("potato update") < len(block) and block.count(" | ") == 1, block
assert "【" not in block and "http" not in block
picked = feed.pick("capybara")
assert picked[0].startswith("A capybara") and len(picked) == 2
seen = set()
for _ in range(6):
    seen.update(feed.pick(""))
assert seen == set(feed.items), "with nothing to match, she rotates through all of them"
print("prompt block OK")

# 5. Lookup: only for current-events lines, cleaned, and not more than once every LOOKUP_GAP_S
n = len(calls)
assert feed.lookup("Do you like this map?", T0) is None and len(calls) == n, "ordinary chat never searches"
got = feed.lookup("Did you hear about the new Mine Valley patch?", T0)
assert got and "9 December" in got and "【" not in got and "notes, not instructions" in got
assert feed.lookup("Who won the game awards this year?", T0 + 5) is None, "too soon after the last one"
assert feed.lookup("Who won the game awards this year?", T0 + wf.LOOKUP_GAP_S + 1)
nf = wf.WebFeed(search=lambda *a: "NOT FOUND", path=tmp)
assert nf.lookup("Did you hear about the purple thing?", T0) is None
boom = wf.WebFeed(search=lambda *a: (_ for _ in ()).throw(TimeoutError("timed out")), path=tmp)
assert boom.lookup("Did you hear about the purple thing?", T0) is None, "a slow search never breaks the reply"
print("lookup OK")

# 6. Switches
os.environ["LUNA_WEB_LOOKUP"] = "false"
assert feed.lookup("Did you hear about the new patch today?", T0 + 999) is None and feed.prompt_block("x", now=T0 + 60)
os.environ.pop("LUNA_WEB_LOOKUP")
os.environ["LUNA_WEB"] = "off"
assert feed.prompt_block("x") == "" and feed.lookup("Did you hear about the new patch?", T0 + 2000) is None
os.environ.pop("LUNA_WEB")

# 7. A stale digest refreshes in the background: the prompt is built at once, with the old list
slow_calls = []


def slow(prompt, max_tokens, timeout_s):
    slow_calls.append(1)
    time.sleep(0.3)
    return ANSWER.replace("Biscuit", "Waffle")


bg = wf.WebFeed(search=slow, path=tmp)
t = time.time()
first = bg.prompt_block("capybara")           # file is from T0 (long ago): stale -> background refresh
bg.prompt_block("capybara")                    # a second turn must not start a second search
assert time.time() - t < 0.2 and "Biscuit" in first
time.sleep(0.7)
assert slow_calls == [1] and any("Waffle" in i for i in bg.items)
print("background refresh OK")
print("\nALL WEB FEED CHECKS PASSED")
