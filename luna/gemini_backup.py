"""
Gemini as an extra pool for her brain. When every Groq pool is rate limited, a reply is asked of Gemini
(the same GEMINI_API_KEY her eyes use) before the slow local model.

  LUNA_GEMINI_BACKUP=false     never ask Gemini for replies (Groq pools, then the local model, as before)
  GEMINI_CHAT_MODEL=...        which Gemini model answers (default: gemini-flash-lite-latest)

What is sent: the same messages Groq gets (her prompt and the recent lines of the conversation), to
Google's API. Nothing is sent while Groq answers. Her eyes share this key's free allowance.
When Gemini refuses for its own limit it is rested (a minute, or an hour for a daily limit) so it costs
neither a request nor a line on every reply. No key, switched off, resting or failing: the caller simply
goes on to the local model. This module never raises and never prints the key.
"""
from __future__ import annotations

import os
import re
import time

DEFAULT_MODEL = "gemini-flash-lite-latest"
TIMEOUT_S = 8.0
REST_MINUTE_S = 60.0          # after a per-minute refusal (or the delay Gemini names, 20 s to 5 min)
REST_DAY_S = 60 * 60.0        # after a daily refusal: look again in an hour
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

_state = {"rest_until": 0.0, "answering": False, "post": None}


def _key() -> str:
    return (os.getenv("GEMINI_API_KEY") or "").strip()


def model() -> str:
    return (os.getenv("GEMINI_CHAT_MODEL") or "").strip() or DEFAULT_MODEL


def enabled() -> bool:
    return os.getenv("LUNA_GEMINI_BACKUP", "true").strip().lower() not in ("0", "false", "no", "off")


def available(now: float | None = None) -> bool:
    """A key, switched on, and not resting after its own limit."""
    now = time.time() if now is None else now
    return bool(_key()) and enabled() and now >= _state["rest_until"]


def set_transport(post):
    """Tests: stand in for httpx.post."""
    _state["post"] = post


def reset():
    _state.update(rest_until=0.0, answering=False, post=None)


def to_request(messages, max_tokens: int, temperature: float) -> dict:
    """Groq-style chat messages in Gemini's shape: one system text, then turns that alternate."""
    system, turns = [], []
    for m in messages:
        text = str(m.get("content") or "").strip()
        if not text:
            continue
        if m.get("role") == "system":
            system.append(text)
            continue
        role = "model" if m.get("role") == "assistant" else "user"
        if turns and turns[-1]["role"] == role:
            turns[-1]["parts"][0]["text"] += "\n" + text
        else:
            turns.append({"role": role, "parts": [{"text": text}]})
    if not turns or turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "parts": [{"text": "(go on)"}]})
    req = {"contents": turns,
           "generationConfig": {"temperature": temperature, "maxOutputTokens": int(max_tokens)}}
    if system:
        req["systemInstruction"] = {"parts": [{"text": "\n\n".join(system)}]}
    return req


def _clean(text: str) -> str:
    key = _key()
    if key:
        text = text.replace(key, "<key>")
    text = re.sub(r"([?&]key=)[^&\s']+", r"\1<key>", text)
    return " ".join(text.split())[:140]


def _stopped(why: str):
    print(f"[AI Fallback] Gemini ({model()}) did not answer ({why}): going on to the local backup model")
    _state["answering"] = False


def ask(messages, max_tokens: int, temperature: float, now: float | None = None):
    """(text, cut_off) from Gemini, or None. cut_off: the reply hit the token limit mid-sentence."""
    now = time.time() if now is None else now
    if not available(now):
        return None
    name = model()
    try:
        post = _state["post"]
        if post is None:
            import httpx
            post = httpx.post
        r = post(URL.format(model=name), json=to_request(messages, max_tokens, temperature),
                 headers={"x-goog-api-key": _key()}, timeout=TIMEOUT_S)
        if r.status_code == 429:
            body = r.text or ""
            daily = "PerDay" in body
            rest = REST_DAY_S
            if not daily:
                m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body)
                rest = min(300.0, max(20.0, float(m.group(1)) if m else REST_MINUTE_S))
                rest = max(rest, REST_MINUTE_S)
            _state["rest_until"] = now + rest
            _state["answering"] = False
            print(f"[AI Fallback] Gemini's own limit was reached ({'per day' if daily else 'per minute'}): "
                  f"resting it for {rest / 60:.0f} min, the local backup model answers meanwhile")
            return None
        if r.status_code != 200:
            _stopped(f"error {r.status_code}: {_clean(r.text or '')}")
            return None
        candidates = r.json().get("candidates") or []
        if not candidates:
            _stopped("it sent no reply")
            return None
        first = candidates[0]
        parts = (first.get("content") or {}).get("parts") or []
        text = "".join(p.get("text") or "" for p in parts if not p.get("thought")).strip()
        finish = str(first.get("finishReason") or "")
        if not text:
            _stopped(f"an empty reply, reason {finish or 'not given'}")
            return None
        if not _state["answering"]:
            _state["answering"] = True
            print(f"[AI Fallback] All Groq pools rate-limited: Gemini ({name}) is answering for now")
        return text, finish == "MAX_TOKENS"
    except Exception as e:      # noqa: BLE001
        _stopped(_clean(str(e)) or type(e).__name__)
        return None
