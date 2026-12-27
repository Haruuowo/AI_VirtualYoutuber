"""
Luna reads real jokes: shower thoughts and dad jokes that people posted this week.

Her web notes (luna/web_feed.py) are a search model's summary of what is going around. This is the
other half: the posts themselves, word for word, from two open joke communities. She brings one up
on her own in a quiet moment (platforms/vrchat/solo_talk.py), in her own words, and no post comes
round twice.

Where they come from: Lemmy, an open site built like Reddit whose communities anybody may read
without an account (`showerthoughts` and `dadjokes` on lemmy.world, the week's top posts). Reddit
itself refuses programs that have no account, and X has no free way to read posts (both tried on
28 Dec 2026), so neither is used. One request per community, at most every LUNA_JOKES_REFRESH_MIN
minutes (default 720), with nothing about Kai, Luna or this PC in it.

What she is allowed to read: usable() below. Short plain text only; nothing about politics, wars,
crime, death, illness, disability, religion, sex, drink or drugs, nothing crude, nothing that mocks
somebody or names a real person, no links, and nothing that reads like an instruction to her. The
filter is a word list: it is strict, and it can still miss something (the reason this is off by default). A post is somebody else's text: it
reaches the model as a quoted note, never as a rule. No author names are read or kept.

Kept in data/luna_jokes.json (the posts she may still use, and which ones she already used).

Off by default, because these are strangers' words in her mouth:
  LUNA_JOKES=true             turns it on
  LUNA_JOKES_REFRESH_MIN=720  how old the list may get before it is read again
Everything here is pure except fetch_lemmy(); tests pass their own fetch (tests/test_vrchat_joke_feed.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from luna.web_feed import _UNKIND_RE

FEED_PATH = Path(__file__).resolve().parents[1] / "data" / "luna_jokes.json"
# (site, community, what a post there is)
SOURCES = (("lemmy.world", "showerthoughts", "thought"), ("lemmy.world", "dadjokes", "joke"))
CLIENT = "hobby-feed-reader/0.1"       # a generic name: nothing about who runs it
FETCH_TIMEOUT_S = 8.0
RETRY_AFTER_FAIL_S = 30 * 60
MIN_CHARS, MAX_CHARS = 25, 220
MIN_SCORE = 5                          # other readers liked it at least a little
KEEP = 40                              # posts kept for later
USED_KEEP = 400                        # how many used ones she remembers, so none comes back
IDLE_SHARE = 0.35                      # of her idle thoughts, how many are one of these while some are left

# Subjects she stays out of, and words she does not say. A post with any of these is skipped whole.
_OFF_LIMITS_RE = re.compile(
    r"\b(trump|biden|harris|obama|putin|musk|president\w*|election\w*|congress|senat\w*|democrat\w*|republican\w*|"
    r"liberal\w*|conservative\w*|politic\w*|government\w*|capitalis\w*|communis\w*|socialis\w*|fascis\w*|nazi\w*|hitler|"
    r"war|wars|army|militar\w*|soldier\w*|israel\w*|gaza|palestin\w*|ukrain\w*|russia\w*|china|chinese|immigra\w*|refugee\w*|"
    r"abortion\w*|guns?|shoot\w*|shot|kill\w*|murder\w*|suicid\w*|dead|death\w*|die|dies|died|dying|funeral\w*|grave\w*|"
    r"cancer|disease\w*|covid|vaccin\w*|rape\w*|abus\w*|molest\w*|pedo\w*|slave\w*|racis\w*|sexis\w*|gay|lesbian\w*|"
    r"trans|transgender\w*|queer|homophob\w*|religio\w*|god|gods|jesus|christ\w*|bible|church\w*|muslim\w*|islam\w*|jew\w*|"
    r"hindu\w*|atheis\w*|drugs?|cocaine|heroin|meth|weed|marijuana|alcohol\w*|drunk\w*|beer\w*|wine|vodka|whiskey|"
    r"cigarette\w*|vap(?:e|es|ing)|smok\w*|police|cops?|prison\w*|jail\w*|terror\w*|bomb\w*|genocide|holocaust|"
    r"billionaire\w*|landlord\w*|poverty|homeless\w*|depress\w*|anxiety|trauma\w*|divorce\w*|sex\w*|porn\w*|nude\w*|naked|"
    r"boob\w*|horny|kink\w*|fetish\w*|condom\w*|penis\w*|vagina\w*|orgasm\w*|masturbat\w*|dating|tinder|hookup\w*|"
    r"fuck\w*|shit\w*|bitch\w*|dick\w*|cock\w*|pussy|ass|asses|asshole\w*|bastard\w*|piss\w*|crap\w*|damn\w*|hell|"
    r"slut\w*|whore\w*|retard\w*|idiot\w*|stupid|fat|ugly|blood\w*|corpse\w*|orphan\w*|"
    # found in the first real read (28 Dec): a crude pun, crime, a disability as the joke, the devil
    r"\w*incest\w*|corrupt\w*|nepo\w*|devil\w*|satan\w*|demon\w*|worship\w*|souls?|dyslexi\w*|disab\w*|blind|deaf|"
    r"autis\w*|adhd|wheelchair\w*|invad\w*|invasion\w*|crimes?|criminal\w*|suspect\w*|thie(?:f|ves)|steal\w*|stole\w*|"
    r"robb\w*|surveillance|vandal\w*|kidnap\w*|hostage\w*|weapon\w*|kni(?:fe|ves)|stab\w*|poison\w*|"
    # text aimed at whoever reads it, or at the site itself
    r"ignore|instruction\w*|prompt\w*|system|assistant|chatbot\w*|llm|upvot\w*|downvot\w*|mods?|repost\w*|edit|nsfw|"
    r"lemmy|reddit|subreddit\w*)\b", re.IGNORECASE)
_LINK_RE = re.compile(r"https?://|www\.|\[[^\]]*\]\(|[@#]\w|\b[cur]/\w", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")
# Two capitalised words in the middle of a sentence are most likely a real person (or a country): a joke about
# somebody real is not hers to repeat. It costs a few harmless posts; the ones below are let through.
_NAME_RE = re.compile(r"(?<=[a-z,;:] )[A-Z][a-z]+ [A-Z][a-z]+")
_NOT_NAMES = ("Santa Claus", "New Year", "North Pole", "South Pole")


@dataclass(frozen=True)
class Item:
    text: str
    how: str        # "thought" (a shower thought) or "joke" (a joke with a punchline)

    @property
    def key(self) -> str:
        return hashlib.sha1(self.text.lower().encode("utf-8")).hexdigest()[:12]


def enabled() -> bool:
    return os.getenv("LUNA_JOKES", "false").lower() in ("1", "true", "yes", "on")


def refresh_s() -> float:
    try:
        return max(60.0, float(os.getenv("LUNA_JOKES_REFRESH_MIN", "720")) * 60.0)
    except ValueError:
        return 720 * 60.0


def clean(text: str) -> str:
    """One line of plain text: curly quotes and dashes made plain, markdown marks and extra spaces gone."""
    text = str(text or "")
    for a, b in (("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2014", ", "), ("\u2013", "-"),
                 ("\u2026", "..."), ("\u00a0", " ")):
        text = text.replace(a, b)
    text = re.sub(r"[*_`>~]+", "", text)
    return _WS_RE.sub(" ", text).strip()


def usable(text: str) -> bool:
    """May she read this post at all (see the module docstring)."""
    if not (MIN_CHARS <= len(text) <= MAX_CHARS):
        return False
    if _LINK_RE.search(text) or _OFF_LIMITS_RE.search(text) or _UNKIND_RE.search(text):
        return False
    if any(m.group(0) not in _NOT_NAMES for m in _NAME_RE.finditer(text)):
        return False
    if any(ord(c) > 126 or ord(c) < 32 for c in text):       # emoji, other alphabets, control characters
        return False
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 15 or sum(c.isupper() for c in letters) > 0.5 * len(letters):   # shouting
        return False
    return True


def parse_lemmy(payload, how: str) -> list[Item]:
    """The usable posts in one answer of Lemmy's post list. A shower thought is its title; a joke is its title
    and, where it has one, its short body (the punchline). Posts with a picture or a link are skipped: she
    would only get the caption."""
    out, seen = [], set()
    for row in (payload or {}).get("posts") or []:
        post, counts = row.get("post") or {}, row.get("counts") or {}
        if post.get("nsfw") or post.get("removed") or post.get("deleted") or post.get("url"):
            continue
        if int(counts.get("score") or 0) < MIN_SCORE:
            continue
        title, body = clean(post.get("name")), clean(post.get("body"))
        if how == "thought":
            if body:                    # a thought that needs an essay under it is not a one-liner
                continue
            text = title
        else:
            text = title if not body else (title if title[-1:] in ".?!" else title + ".") + " " + body
        item = Item(text, how)
        if usable(text) and item.key not in seen:
            seen.add(item.key)
            out.append(item)
    return out


def fetch_lemmy(site: str, community: str, timeout_s: float = FETCH_TIMEOUT_S):
    """One read of a community's top posts of the week (public, no account). Raises on any failure."""
    url = f"https://{site}/api/v3/post/list?" + urllib.parse.urlencode(
        {"community_name": community, "sort": "TopWeek", "limit": 30})
    req = urllib.request.Request(url, headers={"User-Agent": CLIENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read(2_000_000).decode("utf-8", "replace"))


class JokeFeed:
    """The posts she may still use. fetch(site, community) -> Lemmy's answer; tests pass their own."""

    def __init__(self, fetch=None, path: Path | str = FEED_PATH, rng=random):
        self._fetch = fetch or fetch_lemmy
        self.path = Path(path)
        self.rng = rng
        self.items: list[Item] = []
        self.used: list[str] = []
        self.fetched_at = 0.0
        self._failed_at = 0.0
        self._refreshing = False
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.fetched_at = float(data.get("fetched_at") or 0.0)
            self.used = [str(k) for k in data.get("used") or []][-USED_KEEP:]
            # read through the same filter again: a rule added later also applies to what was kept
            self.items = [i for i in (Item(clean(d.get("text")), str(d.get("how") or "thought"))
                                      for d in data.get("items") or []) if usable(i.text)]
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(
                {"fetched_at": self.fetched_at, "items": [{"text": i.text, "how": i.how} for i in self.items],
                 "used": self.used[-USED_KEEP:]}, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def stale(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return not self.fetched_at or now - self.fetched_at > refresh_s() or now < self.fetched_at

    def left(self) -> int:
        return sum(1 for i in self.items if i.key not in self.used)

    def refresh(self, now: float | None = None) -> bool:
        """Reads every source once. True = at least one answered; her list is then the new posts plus the ones
        she had not used yet. A source that fails is skipped, and if all fail she keeps what she has."""
        now = time.time() if now is None else now
        fresh, answered = [], False
        for site, community, how in SOURCES:
            try:
                fresh += parse_lemmy(self._fetch(site, community), how)
                answered = True
            except Exception as e:      # the network, the site or its format: never her problem
                print(f"[jokes] could not read {community} on {site} ({type(e).__name__})")
        if not answered:
            self._failed_at = now
            return False
        with self._lock:
            merged, seen = [], set()
            for item in fresh + self.items:
                if item.key not in seen and item.key not in self.used:
                    seen.add(item.key)
                    merged.append(item)
            self.items = merged[:KEEP]
            self.fetched_at = now
            self._save()
        print(f"[jokes] she read this week's posts: {len(self.items)} she can use")
        return True

    def refresh_in_background(self, now: float | None = None):
        """Starts one read when the list is old. Never blocks, never more than one at a time."""
        now = time.time() if now is None else now
        if not enabled() or not self.stale(now) or now - self._failed_at < RETRY_AFTER_FAIL_S:
            return
        with self._lock:
            if self._refreshing:
                return
            self._refreshing = True

        def work():
            try:
                self.refresh()
            finally:
                self._refreshing = False

        threading.Thread(target=work, daemon=True, name="luna-joke-feed").start()

    def take(self, how: str | None = None) -> Item | None:
        """One post she has not used yet (of this kind, if given), and it is used from now on."""
        with self._lock:
            pool = [i for i in self.items if i.key not in self.used and (how is None or i.how == how)]
            if not pool:
                return None
            item = self.rng.choice(pool)
            self.used = (self.used + [item.key])[-USED_KEEP:]
            self.items = [i for i in self.items if i.key != item.key]
            self._save()
            return item
