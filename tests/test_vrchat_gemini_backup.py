"""When every Groq pool is rate limited her brain asks Gemini before the slow local model.
Offline: the Gemini call goes to a stand-in, never to the network."""
import contextlib
import io
import os
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from luna import brain, gemini_backup  # noqa: E402
from luna.brain import AIHandler  # noqa: E402

KEY = "test-key-123456"
os.environ["GEMINI_API_KEY"] = KEY
os.environ["OLLAMA_MODEL"] = "tiny-test-model"
for name in ("LUNA_GEMINI_BACKUP", "GEMINI_CHAT_MODEL", "LUNA_LOCAL_BACKUP"):
    os.environ.pop(name, None)


class Resp:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text = status, body or {}, text

    def json(self):
        return self._body


def answer(text, finish="STOP"):
    return Resp(200, {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}]})


class Net:
    """Stands in for httpx.post: records each request and gives the next prepared response."""
    def __init__(self, *responses):
        self.responses, self.seen = list(responses), []

    def __call__(self, url, json=None, headers=None, timeout=None):
        self.seen.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        return r


def run(fn):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            out = fn()
        except Exception as e:      # noqa: BLE001
            out = e
    return out, buf.getvalue()


def use(net):
    gemini_backup.reset()
    gemini_backup.set_transport(net)
    return net


MESSAGES = [
    {"role": "system", "content": "be Luna"},
    {"role": "system", "content": "[CONTEXT#notes]: Kai likes tea"},
    {"role": "user", "content": "[Kai]: hi"},
    {"role": "assistant", "content": "[emo:happy] Hey."},
    {"role": "user", "content": "[Kai]: what's up"},
    {"role": "user", "content": "[Mika]: hello luna"},
]

# 1. Her chat history in Gemini's shape
req = gemini_backup.to_request(MESSAGES, max_tokens=110, temperature=0.7)
assert req["systemInstruction"]["parts"][0]["text"] == "be Luna\n\n[CONTEXT#notes]: Kai likes tea"
assert [c["role"] for c in req["contents"]] == ["user", "model", "user"], "roles must alternate"
assert req["contents"][1]["parts"][0]["text"] == "[emo:happy] Hey."
assert req["contents"][2]["parts"][0]["text"] == "[Kai]: what's up\n[Mika]: hello luna", "two lines in a row are one turn"
assert req["generationConfig"]["maxOutputTokens"] == 110 and req["generationConfig"]["temperature"] == 0.7
only_system = gemini_backup.to_request([{"role": "system", "content": "be Luna"}], 60, 0.5)
assert only_system["contents"] and only_system["contents"][0]["role"] == "user", "Gemini needs one user turn"
print("request shape OK")

# 2. Only with a key, and with the switch on
assert gemini_backup.available() is True
os.environ["LUNA_GEMINI_BACKUP"] = "false"
assert gemini_backup.available() is False
os.environ.pop("LUNA_GEMINI_BACKUP")
os.environ["GEMINI_API_KEY"] = ""
assert gemini_backup.available() is False
os.environ["GEMINI_API_KEY"] = KEY
print("switch OK")

# 3. One answer; the key travels in a header, never in the address
net = use(Net(answer("[emo:happy] Still here.")))
out, log = run(lambda: gemini_backup.ask(MESSAGES, 110, 0.7))
assert out == ("[emo:happy] Still here.", False), out
sent = net.seen[0]
assert KEY not in sent["url"] and sent["headers"]["x-goog-api-key"] == KEY
assert gemini_backup.DEFAULT_MODEL in sent["url"] and sent["timeout"]
assert "Gemini" in log and gemini_backup.DEFAULT_MODEL in log and KEY not in log
out, log2 = run(lambda: gemini_backup.ask(MESSAGES, 110, 0.7))
assert log2 == "", "one line when Gemini takes over, not one per reply"
os.environ["GEMINI_CHAT_MODEL"] = "some-other-model"
net = use(Net(answer("ok")))
run(lambda: gemini_backup.ask(MESSAGES, 110, 0.7))
assert "some-other-model" in net.seen[0]["url"]
os.environ.pop("GEMINI_CHAT_MODEL")
# a reply cut off by the token limit is marked, so its unfinished sentence is not spoken
use(Net(answer("[emo:happy] One. Two and a ha", finish="MAX_TOKENS")))
out, _ = run(lambda: gemini_backup.ask(MESSAGES, 110, 0.7))
assert out == ("[emo:happy] One. Two and a ha", True), out
print("answer OK")

# 4. No answer (blocked, empty, broken): says so once, returns nothing, never raises, never shows the key
for bad in (Resp(200, {"candidates": []}),
            Resp(200, {"candidates": [{"finishReason": "SAFETY"}]}),
            Resp(200, {"candidates": [{"content": {"parts": [{"text": "   "}]}}]}),
            Resp(500, text=f"boom key={KEY}"),
            RuntimeError(f"connection failed for key {KEY}")):
    use(Net(bad))
    out, log = run(lambda: gemini_backup.ask(MESSAGES, 110, 0.7))
    assert out is None, (bad, out)
    assert "did not answer" in log and KEY not in log, log
print("no answer OK")

# 5. Its own limit: it rests instead of being asked on every reply, and says why once
clock = [1000.0]
gemini_backup.reset()
net = Net(Resp(429, text='{"error":{"message":"quota","details":[{"quotaId":"GenerateRequestsPerMinutePerProjectPerModel-FreeTier"},'
                         '{"retryDelay":"34s"}]}}'))
gemini_backup.set_transport(net)
out, log = run(lambda: gemini_backup.ask(MESSAGES, 110, 0.7, now=clock[0]))
assert out is None and "limit" in log.lower() and "minute" in log, log
assert gemini_backup.available(now=clock[0] + 10) is False, "asked again while resting"
out, log = run(lambda: gemini_backup.ask(MESSAGES, 110, 0.7, now=clock[0] + 10))
assert out is None and len(net.seen) == 1 and log == "", "a resting Gemini costs no request and no line"
assert gemini_backup.available(now=clock[0] + 61) is True, "back after the short rest"
gemini_backup.reset()
net = Net(Resp(429, text='{"error":{"details":[{"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}}'))
gemini_backup.set_transport(net)
out, log = run(lambda: gemini_backup.ask(MESSAGES, 110, 0.7, now=clock[0]))
assert "day" in log and gemini_backup.available(now=clock[0] + 20 * 60) is False, "a daily limit rests it longer"
assert gemini_backup.available(now=clock[0] + 61 * 60) is True
print("its own limit OK")


# ── in her brain: Groq pools -> Gemini -> local model ──
class RateLimited(Exception):
    def __str__(self):
        return "Error code: 429 - rate_limit reached"


class GroqDown:
    def __init__(self, error=None):
        self.error = error or RateLimited()
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        raise self.error


class FakeOllama(types.ModuleType):
    def __init__(self, answer_text):
        super().__init__("ollama")
        self.seen = []
        outer = self

        class Client:
            def __init__(self, host=None, **kwargs):
                pass

            def chat(self, **kw):
                outer.seen.append(kw)
                return {"message": {"content": answer_text}}
        self.Client = Client


def make_ai(error=None):
    ai = object.__new__(AIHandler)
    ai.provider = "groq"
    ai.model = ai.primary_model = "model-a"
    ai._primary_retry_at = 0.0
    ai.client = GroqDown(error)
    return ai


def fresh(net, local_text="[emo:neutral] Local."):
    use(net)
    brain.reset_local_warmup()
    fake = FakeOllama(local_text)
    sys.modules["ollama"] = fake
    return fake


# 6. A spoken reply comes from Gemini, and the local model is neither asked nor loaded
local = fresh(Net(answer("[emo:happy] From the cloud. Second bit.")))
said = []
out, log = run(lambda: make_ai()._stream_llm(MESSAGES, lambda text, emo: said.append((text, emo))))
brain.wait_for_local_warmup(2)
assert out == "From the cloud. Second bit.", out
assert said and said[0] == ("From the cloud.", "happy"), said
assert local.seen == [], "the local model was used although Gemini answered"
# a cut-off last sentence is not spoken
local = fresh(Net(answer("[emo:happy] Whole one. Half a sen", finish="MAX_TOKENS")))
out, _ = run(lambda: make_ai()._stream_llm(MESSAGES, lambda text, emo: None))
assert out == "Whole one.", out
print("spoken reply from Gemini OK")

# 7. Her goals and her look back (not streamed) use it too
local = fresh(Net(answer("plain text answer")))
out, _ = run(lambda: make_ai()._call_llm(MESSAGES, max_tokens=60))
assert out == "plain text answer" and local.seen == [], (out, local.seen)
print("plain call from Gemini OK")

# 8. Gemini cannot answer: the local model still does
local = fresh(Net(Resp(500, text="boom")))
out, log = run(lambda: make_ai()._stream_llm(MESSAGES, lambda text, emo: None))
brain.wait_for_local_warmup(5)
assert out == "Local.", out
assert any(kw.get("options", {}).get("num_predict") != 1 for kw in local.seen)
print("falls through to the local model OK")

# 9. Off, or no key: exactly as before (straight to the local model, no request to Gemini)
os.environ["LUNA_GEMINI_BACKUP"] = "false"
net = Net(answer("[emo:happy] Should not be used."))
local = fresh(net)
out, _ = run(lambda: make_ai()._stream_llm(MESSAGES, lambda text, emo: None))
brain.wait_for_local_warmup(5)
assert out == "Local." and net.seen == [], (out, net.seen)
os.environ.pop("LUNA_GEMINI_BACKUP")
print("off switch OK")

# 10. A Groq error that is not a rate limit is not papered over, and a dropped reply is not spoken
net = Net(answer("[emo:happy] No."))
local = fresh(net)
boom = ValueError("bad request")
out, _ = run(lambda: make_ai(boom)._stream_llm(MESSAGES, lambda text, emo: None))
assert out is boom and net.seen == [] and local.seen == []
net = Net(answer("[emo:happy] Too late."))
local = fresh(net)
ticket = types.SimpleNamespace(dropped=True)
said = []
try:
    with contextlib.redirect_stdout(io.StringIO()):
        make_ai()._stream_llm(MESSAGES, lambda text, emo: said.append(text), ticket=ticket)
    raised = None
except BaseException as e:      # noqa: BLE001
    raised = e
assert isinstance(raised, RateLimited) and said == [] and net.seen == [], (raised, said)   # as without Gemini
print("other errors and dropped replies OK")

brain.reset_local_warmup()
gemini_backup.reset()
print("\nALL GEMINI BACKUP CHECKS PASSED")
