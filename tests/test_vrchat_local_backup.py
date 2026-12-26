"""Her local backup model: when every Groq pool is rate limited she answers from Ollama, and says so when
it cannot (no network, no Ollama, no VRChat: the Groq client and the ollama module are stand-ins)."""
import contextlib
import io
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna import brain  # noqa: E402
from luna.brain import AIHandler  # noqa: E402


class RateLimited(Exception):
    def __str__(self):
        return "Error code: 429 - rate_limit reached"


class GroqDown:
    """A Groq client whose every model is rate limited."""
    def __init__(self):
        self.calls = 0
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls += 1
        raise RateLimited()


class FakeOllama(types.ModuleType):
    """Stands in for the `ollama` package: records the request, answers or fails."""
    def __init__(self, answer=None, error=None):
        super().__init__("ollama")
        self.answer, self.error, self.seen = answer, error, []
        outer = self

        class Client:
            def __init__(self, host=None, **kwargs):
                outer.client_kwargs = kwargs

            def chat(self, **kw):
                outer.seen.append(kw)
                if outer.error is not None:
                    raise outer.error
                return {"message": {"content": outer.answer}}
        self.Client = Client
        self.chat = lambda **kw: Client().chat(**kw)


def make_ai():
    ai = object.__new__(AIHandler)
    ai.provider = "groq"
    ai.model = ai.primary_model = "model-a"
    ai._primary_retry_at = 0.0
    ai.client = GroqDown()
    return ai


def run(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            out = fn()
        except Exception as e:      # noqa: BLE001
            out = e
    return out, buf.getvalue()


MESSAGES = [{"role": "system", "content": "be Luna"}, {"role": "user", "content": "[Kai]: hi"}]
os.environ["OLLAMA_MODEL"] = "tiny-test-model"
os.environ.pop("LUNA_LOCAL_BACKUP", None)

# 1. A spoken (streamed) reply: every Groq pool is rate limited -> she answers from the local model
sys.modules["ollama"] = fake = FakeOllama(answer="[emo:happy] Still here. Groq can nap.")
ai = make_ai()
said = []
out, log = run(lambda: ai._stream_llm(MESSAGES, lambda text, emo: said.append((text, emo))))
assert not isinstance(out, Exception), f"no backup for a spoken reply: {out!r}"
assert said and "Still here" in said[0][0], said
assert all("[emo" not in text for text, _ in said), said          # tags never reach her voice
assert fake.seen and fake.seen[0]["model"] == "tiny-test-model", fake.seen
assert fake.client_kwargs.get("timeout"), "the local call has no timeout"
assert "local backup" in log.lower() and "tiny-test-model" in log, log
print("spoken reply falls back OK")

# 2. The local model is missing or not running: one clear line, and the Groq error still comes out
sys.modules["ollama"] = FakeOllama(error=RuntimeError("model 'tiny-test-model' not found"))
ai = make_ai()
out, log = run(lambda: ai._stream_llm(MESSAGES, lambda text, emo: None))
assert isinstance(out, RateLimited), out
assert "did not answer" in log and "tiny-test-model" in log and "not found" in log, log
out, log = run(lambda: ai._call_llm(MESSAGES))
assert isinstance(out, RateLimited), out
assert "did not answer" in log and "not found" in log, f"the failure is still silent: {log!r}"
print("a failed backup says so OK")

# 3. An empty local answer counts as no answer
sys.modules["ollama"] = FakeOllama(answer="   ")
ai = make_ai()
out, log = run(lambda: ai._stream_llm(MESSAGES, lambda text, emo: None))
assert isinstance(out, RateLimited), out
assert "did not answer" in log, log
print("empty answer OK")

# 4. Non-streamed calls (her goals, her look back) still use it
sys.modules["ollama"] = FakeOllama(answer='{"goal": "chill", "talk": false}')
ai = make_ai()
out, log = run(lambda: ai._call_llm(MESSAGES, max_tokens=40))
assert out == '{"goal": "chill", "talk": false}', out
print("plain call falls back OK")

# 5. A reply that was dropped before anyone heard it is not answered by the backup either
sys.modules["ollama"] = fake = FakeOllama(answer="[emo:happy] Late.")
ai = make_ai()
ticket = types.SimpleNamespace(dropped=True)
out, log = run(lambda: ai._stream_llm(MESSAGES, lambda text, emo: said.append("LATE"), ticket=ticket))
assert "LATE" not in said, "a dropped reply was spoken from the backup"
print("dropped reply OK")

# 6. Off switch: spoken replies behave as before (the Groq error, no local call)
os.environ["LUNA_LOCAL_BACKUP"] = "false"
sys.modules["ollama"] = fake = FakeOllama(answer="[emo:happy] Should not be used.")
ai = make_ai()
out, log = run(lambda: ai._stream_llm(MESSAGES, lambda text, emo: None))
assert isinstance(out, RateLimited) and not fake.seen, (out, fake.seen)
os.environ.pop("LUNA_LOCAL_BACKUP", None)
print("off switch OK")

# 7. A Groq error that is not a rate limit is not papered over by the backup
sys.modules["ollama"] = fake = FakeOllama(answer="[emo:happy] Hidden.")
ai = make_ai()


def broken(**kw):
    raise ValueError("bad request")


ai.client.chat.completions.create = broken
out, log = run(lambda: ai._stream_llm(MESSAGES, lambda text, emo: None))
assert isinstance(out, ValueError) and not fake.seen, (out, fake.seen)
print("other errors untouched OK")

assert brain.local_backup_enabled() is True
print("ALL LOCAL BACKUP CHECKS PASSED")
