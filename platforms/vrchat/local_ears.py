"""
Her own speech recogniser, on this PC: what she hears with when Groq's speech-to-text is out.

Why: Groq's free plan stops answering after its daily allowance (27 Dec: both Whisper models refused
after "100 requests per day", twelve minutes into a session). The backup then was Google's free
recogniser, which wrote down the first word or two of the same clips Whisper had understood whole
("you're so...", "do i have...", "what"). This is Whisper itself, run here with faster-whisper
(open source, MIT; the model is OpenAI's Whisper, MIT): no limit, no key, and nothing leaves the PC.

Order of her hearing:  Groq  ->  this  ->  Gemini (gemini_ears.py)  ->  Google, as before.
It answers in the same shape as Groq, with Whisper's own doubt figures, so speech_check.py judges
its lines exactly as it judges Groq's (phantom speech is still dropped).

Nothing is downloaded while she runs. Set it up once (about 480 MB for the default model, into
data/models/whisper, from huggingface.co/Systran):
    python -m platforms.vrchat.local_ears --download
    python -m platforms.vrchat.local_ears --try some.wav      (optional: hear a file with it)
Not set up, or it fails to load: one console line, and she goes on to the next backup.

VRCHAT_LOCAL_STT=false           off: Gemini / Google are the backup, as before
VRCHAT_LOCAL_STT_MODEL=small.en  which Whisper (small.en ~480 MB; base.en ~145 MB is lighter and hears worse)
VRCHAT_LOCAL_STT_DEVICE=auto     auto = the graphics card, else the processor;  cuda / cpu to force one
VRCHAT_LOCAL_STT_LANG=en         the language she listens for

It shares the graphics card with VRChat and her voice (about 0.5 GB for small.en).
The model is loaded by the live program only (start_all_ears -> warm()); until then ready() is False.
"""
from __future__ import annotations

import importlib.util
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

MODEL_DIR = Path(__file__).resolve().parents[2] / "data" / "models" / "whisper"
DEFAULT_MODEL = "small.en"
GIVE_UP_AFTER = 3            # clips in a row it choked on before it steps aside for the session
SETUP_HINT = "python -m platforms.vrchat.local_ears --download"


def enabled() -> bool:
    return env_flag("VRCHAT_LOCAL_STT", True)


def model_name() -> str:
    return (os.getenv("VRCHAT_LOCAL_STT_MODEL") or "").strip() or DEFAULT_MODEL


def language() -> str:
    return (os.getenv("VRCHAT_LOCAL_STT_LANG") or "").strip() or "en"


def devices() -> list[tuple[str, str]]:
    """(device, number format) to try, in order."""
    want = (os.getenv("VRCHAT_LOCAL_STT_DEVICE") or "auto").strip().lower()
    card, cpu = ("cuda", "int8_float16"), ("cpu", "int8")
    return [cpu] if want == "cpu" else [card] if want == "cuda" else [card, cpu]


def _torch_dlls():
    """The graphics card libraries faster-whisper needs are the ones PyTorch already ships."""
    try:
        spec = importlib.util.find_spec("torch")
        lib = Path(spec.origin).parent / "lib" if spec and spec.origin else None
        if lib is not None and lib.is_dir():
            if str(lib) not in os.environ.get("PATH", ""):
                os.environ["PATH"] = str(lib) + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(str(lib))
    except Exception:
        pass


def _load(name: str, device: str, compute: str, download: bool = False) -> Any:
    _torch_dlls()
    from faster_whisper import WhisperModel
    model = WhisperModel(name, device=device, compute_type=compute, download_root=str(MODEL_DIR),
                         local_files_only=not download)
    # the first clip through a fresh model takes over a second (measured: 2.1 s, then 0.2 s): spend that
    # here, on half a second of silence, and not on the first thing someone says to her
    import numpy as np
    list(model.transcribe(np.zeros(8000, dtype=np.float32), language=language(), beam_size=1,
                          without_timestamps=True, vad_filter=False)[0])
    return model


class LocalEars:
    """One per program. warm() once at start; hear() per clip, from any listener thread."""

    def __init__(self, load: Callable[[str, str, str], Any] | None = None, out: Callable[[str], None] = print):
        self._load = load or _load
        self.out = out
        self.state = "asleep"        # asleep | loading | ready | missing | off
        self.device = ""
        self._model: Any = None
        self._lock = threading.Lock()
        self._failed = 0

    def ready(self) -> bool:
        return self.state == "ready"

    def label(self) -> str:
        return f"her own recogniser on this PC ({model_name()})"

    def warm(self, background: bool = True):
        """Loads the model (a few seconds), in the background unless told otherwise. Once."""
        if self.state != "asleep":
            return
        if not enabled():
            self.state = "off"
            return
        self.state = "loading"
        if background:
            threading.Thread(target=self._warm, daemon=True, name="local-ears").start()
        else:
            self._warm()

    def _warm(self):
        name, why, t0 = model_name(), "", time.time()
        for device, compute in devices():
            try:
                self._model = self._load(name, device, compute)
            except ImportError:
                why = "faster-whisper is not installed"
                break
            except Exception as e:      # noqa: BLE001
                why = " ".join(str(e).split())[:160] or type(e).__name__
                continue
            self.device, self.state = device, "ready"
            where = "the graphics card" if device == "cuda" else "the processor (slower: the graphics card did not take it)"
            self.out(f"[ears] her own recogniser is ready ({name} on {where}, loaded in {time.time() - t0:.1f} s): "
                     "it listens whenever Groq's speech-to-text is out")
            return
        self.state = "missing"
        self.out(f"[ears] no recogniser of her own on this PC ({why}): Gemini and Google stay the backup. "
                 f"To set it up: {SETUP_HINT}")

    def hear(self, pcm16: bytes, prompt: str = "") -> dict | None:
        """16 kHz, 16-bit, mono sound -> {"text", "segments", "model", "took_s"} (segments carry Whisper's
        doubt figures, as Groq's verbose_json does), or None: not ready, or it choked on this clip."""
        if self.state != "ready":
            return None
        try:
            import numpy as np

            audio = np.frombuffer(pcm16[:len(pcm16) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
            t0 = time.time()
            with self._lock:
                segments, _info = self._model.transcribe(
                    audio, language=language(), beam_size=5, temperature=0.0, initial_prompt=prompt or None,
                    condition_on_previous_text=False, without_timestamps=True, vad_filter=False)
                segs = list(segments)
            self._failed = 0
            return {
                "text": " ".join(s.text.strip() for s in segs).strip(),
                "segments": [{"no_speech_prob": s.no_speech_prob, "avg_logprob": s.avg_logprob,
                              "compression_ratio": s.compression_ratio} for s in segs],
                "model": "local:" + model_name(),
                "took_s": time.time() - t0,
            }
        except Exception as e:      # noqa: BLE001
            self._failed += 1
            if self._failed >= GIVE_UP_AFTER:
                self.state = "missing"
                self.out(f"[ears] her own recogniser stepped aside after {self._failed} clips it could not take "
                         f"({' '.join(str(e).split())[:120] or type(e).__name__}): Gemini and Google are the backup")
            return None


_shared = LocalEars()


def shared() -> LocalEars:
    return _shared


def _main(argv: list[str]) -> int:
    """--download: fetch the model once.  --try <wav>: hear a file with it."""
    import argparse

    ap = argparse.ArgumentParser(description="Luna's own speech recogniser (faster-whisper)")
    ap.add_argument("--download", action="store_true", help=f"fetch {model_name()} into {MODEL_DIR}")
    ap.add_argument("--try", dest="wav", help="a 16-bit WAV file to hear")
    args = ap.parse_args(argv)
    if args.download:
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        print(f"fetching {model_name()} into {MODEL_DIR} (from huggingface.co) ...")
        _load(model_name(), "cpu", "int8", download=True)
        print("done")
    ears = LocalEars()
    ears.warm(background=False)
    if not ears.ready():
        return 1
    if args.wav:
        import audioop
        import wave

        with wave.open(args.wav, "rb") as w:
            pcm, rate, width, ch = w.readframes(w.getnframes()), w.getframerate(), w.getsampwidth(), w.getnchannels()
        if ch > 1:
            pcm = audioop.tomono(pcm, width, 0.5, 0.5)
        if width != 2:
            pcm = audioop.lin2lin(pcm, width, 2)
        if rate != 16000:
            pcm, _ = audioop.ratecv(pcm, 2, 1, rate, 16000, None)
        for _ in range(2):          # the second time shows the speed once it is warm
            got = ears.hear(pcm)
            print(f"{got['took_s']:.2f} s  {got['text']!r}  {got['segments']}" if got else "nothing came back")
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(_main(sys.argv[1:]))
