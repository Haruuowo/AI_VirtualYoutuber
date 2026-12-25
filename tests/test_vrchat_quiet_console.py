"""Quiet console: no per-request httpx/groq lines, and a Groq STT 429 doesn't mean 3 s retries (no network)."""
import logging
import os
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402

# 1. Request loggers hidden at INFO, shown again with LUNA_LOG_LEVEL=DEBUG
for name in vl._NOISY_LOGGERS:
    logging.getLogger(name).setLevel(logging.NOTSET)
vl.quiet_noisy_loggers("INFO")
assert all(logging.getLogger(n).level == logging.WARNING for n in ("httpx", "httpcore", "groq"))
assert not logging.getLogger("groq._base_client").isEnabledFor(logging.INFO)
for name in vl._NOISY_LOGGERS:
    logging.getLogger(name).setLevel(logging.NOTSET)
vl.quiet_noisy_loggers("DEBUG")
assert logging.getLogger("httpx").level == logging.NOTSET
print("noisy loggers OK")

# 2. Groq STT 429 on the accurate model -> the fast model (separate limit) -> Google STT right away,
#    and Google only for STT_RATE_LIMIT_PAUSE_S after
os.environ["GROQ_API_KEY"] = os.environ.get("GROQ_API_KEY") or "test-key"
os.environ["VRCHAT_EARS_LOG"] = "false"   # speech_check.py: no notes file from a test
calls = {"groq": 0, "google": 0}


def groq_create(**kw):
    calls["groq"] += 1
    raise RuntimeError("Error code: 429 - rate_limit_exceeded")


class FakeRec:
    def recognize_google(self, audio):
        calls["google"] += 1
        return "hello luna"


luna = object.__new__(vl.LunaInVRChat)
luna._groq_stt = types.SimpleNamespace(audio=types.SimpleNamespace(transcriptions=types.SimpleNamespace(create=groq_create)))
audio = types.SimpleNamespace(get_wav_data=lambda **k: b"wav")
t0 = time.time()
assert luna._transcribe_audio(FakeRec(), audio) == "hello luna"
assert time.time() - t0 < 1.0, "no retry waits"
assert calls == {"groq": 2, "google": 1}, "both Groq models once, then Google"
assert luna._groq_stt_cooldown_until > time.time() + vl.STT_RATE_LIMIT_PAUSE_S - 2
assert luna._transcribe_audio(FakeRec(), audio) == "hello luna"
assert calls == {"groq": 2, "google": 2}, "while paused, Groq isn't even tried"
luna._groq_stt_cooldown_until = 0.0
luna._transcribe_audio(FakeRec(), audio)
assert calls["groq"] == 4, "after the pause, Groq again"
print("STT rate limit fallback OK")

print("\nALL QUIET CONSOLE TESTS PASSED")
