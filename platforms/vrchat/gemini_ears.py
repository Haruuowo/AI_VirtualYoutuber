"""
Gemini as backup ears: when Groq's speech-to-text is out AND her own recogniser (local_ears.py) is
not there, a microphone clip is written down by Gemini before Google's free recogniser is asked.

Why: Google's free recogniser writes down the first word or two of a short clip ("you're so...");
Gemini understands whole sentences. Free, on the same GEMINI_API_KEY as her eyes and her brain's
backup, so it shares that key's free allowance.

What is sent: the clip itself (a second or two of microphone sound) and the names in the room, to
Google's API. Only clips that already passed the backup's sound check (speech_check.skip_backup),
only while Groq is out, and never while her own recogniser is answering.

Gemini gives no confidence figures, so its lines are judged under the backup's stricter rules, like
Google's (speech_check.NO_FIGURES). A refusal for its own limit rests it (a minute, or an hour for a
daily limit); resting, slow (4 s), failing, no key or switched off: hear() returns None and the
caller goes on to Google. This module never raises and never prints the key.

VRCHAT_GEMINI_EARS=false     never send clips to Gemini (her own recogniser, then Google)
GEMINI_EARS_MODEL=...        which Gemini model listens (default: gemini-flash-lite-latest)

Armed by the live program only (start_all_ears -> arm()); until then nothing is ever sent.
"""
from __future__ import annotations

import base64
import os
import re
import time

from platforms.vrchat.flags import env_flag

DEFAULT_MODEL = "gemini-flash-lite-latest"
TIMEOUT_S = 4.0
REST_MINUTE_S = 60.0
REST_DAY_S = 60 * 60.0
REST_ERROR_S = 120.0          # after an error that is not a limit: do not pay its delay on every clip
MAX_CHARS = 240
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
ASK = ("Write down exactly the words spoken in this clip, in English. Reply with the words only: no quotes, "
       "no notes, no description of sounds. If nobody clearly says words, reply with only: NONE")

_state = {"armed": False, "rest_until": 0.0, "post": None, "said": False}


def _key() -> str:
    return (os.getenv("GEMINI_API_KEY") or "").strip()


def model() -> str:
    return (os.getenv("GEMINI_EARS_MODEL") or "").strip() or DEFAULT_MODEL


def enabled() -> bool:
    return env_flag("VRCHAT_GEMINI_EARS", True)


def arm():
    _state["armed"] = True


def set_transport(post):
    """Tests: stand in for httpx.post."""
    _state["post"] = post


def reset():
    _state.update(armed=False, rest_until=0.0, post=None, said=False)


def available(now: float | None = None) -> bool:
    now = time.time() if now is None else now
    return bool(_state["armed"] and _key() and enabled() and now >= _state["rest_until"])


def _clean(text: str) -> str:
    key = _key()
    if key:
        text = text.replace(key, "<key>")
    text = re.sub(r"([?&]key=)[^&\s']+", r"\1<key>", text)
    return " ".join(text.split())[:140]


def _rest(now: float, seconds: float, why: str):
    _state["rest_until"] = now + seconds
    _state["said"] = False
    print(f"[ears] Gemini is not listening for {seconds / 60:.0f} min ({why}): Google's recogniser is the backup meanwhile")


def hear(wav: bytes, names=(), now: float | None = None) -> str | None:
    """The words in a WAV clip; "" = nobody spoke; None = Gemini did not answer (go on to Google)."""
    now = time.time() if now is None else now
    if not available(now):
        return None
    try:
        post = _state["post"]
        if post is None:
            import httpx
            post = httpx.post
        who = ", ".join(str(n) for n in names if n)
        ask = ASK + (f" Names that may come up: {who}, Luna." if who else "")
        req = {"contents": [{"role": "user", "parts": [
                   {"inline_data": {"mime_type": "audio/wav", "data": base64.b64encode(wav).decode("ascii")}},
                   {"text": ask}]}],
               "generationConfig": {"temperature": 0.0, "maxOutputTokens": 120}}
        r = post(URL.format(model=model()), json=req, headers={"x-goog-api-key": _key()}, timeout=TIMEOUT_S)
        if r.status_code == 429:
            body = r.text or ""
            if "PerDay" in body:
                _rest(now, REST_DAY_S, "its daily free limit was reached")
            else:
                m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', body)
                _rest(now, max(REST_MINUTE_S, min(300.0, float(m.group(1)) if m else REST_MINUTE_S)),
                      "its per-minute free limit was reached")
            return None
        if r.status_code != 200:
            _rest(now, REST_ERROR_S, f"error {r.status_code}: {_clean(r.text or '')}")
            return None
        candidates = r.json().get("candidates") or []
        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        text = "".join(p.get("text") or "" for p in parts if not p.get("thought")).strip()
        text = (text.splitlines() or [""])[0].strip().strip('"\u201c\u201d').strip()[:MAX_CHARS]
        if not _state["said"]:
            _state["said"] = True
            print(f"[ears] Gemini ({model()}) is writing down what the microphone hears while Groq's speech-to-text is out")
        return "" if not text or text.upper().rstrip(".") == "NONE" else text
    except Exception as e:      # noqa: BLE001
        _rest(now, REST_ERROR_S, _clean(str(e)) or type(e).__name__)
        return None
