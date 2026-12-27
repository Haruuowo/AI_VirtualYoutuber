"""
Finished, or just pausing? A small local model (Smart Turn v3, pipecat-ai) listens to HOW you stopped.

Your microphone's line ends after a fixed silence (VRCHAT_MIC_PAUSE_S, 0.45 s): too long after a
finished sentence, too short for a pause in the middle of one. 0.2 s into a silence the clip so far
(in memory, up to its last 8 s) goes to the model, which answers "finished" with a probability:

  * 0.80 or more: the line ends after 0.25 s of silence instead. Only while your avatar's voice meter
    is live and VRCHAT_WAIT_TURN / VRCHAT_DROP_STALE_REPLY are on, because those are what notice that
    you carry on after all; without them "finished" changes nothing.
  * 0.20 or less: the line stays open for up to 1.5 s of silence.
  * in between, clips with under 0.5 s of speech, no answer within 100 ms: as before.

It only changes how long a SILENCE lasts before the line ends: sound always restarts the count, the
waiting for the floor (turn_taking.py) and every phantom-speech check still follow, and those checks
get the clock they would have had (heard_at). It is only used for the microphone, not for what other
players say. The audio stays in memory on this PC; nothing is written or sent.

VRCHAT_TURN_END unset / false   off (default): speech_recognition's own listener, exactly as before.
VRCHAT_TURN_END=log             one [turn-end] line per spoken line says what it would have done.
VRCHAT_TURN_END=true            it acts.

Needs data/models/smart_turn/smart-turn-v3.2-cpu.onnx (8.7 MB, BSD 2-clause, from
huggingface.co/pipecat-ai/smart-turn-v3). No file, a load error, a slow answer or any exception:
one warning, and she listens as before. onnxruntime and scipy are only imported when switched on.
"""
from __future__ import annotations

import logging
import math
import os
import queue
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

import numpy as np

from platforms.vrchat import reply_guard, turn_taking

log = logging.getLogger("vrchat")

MODEL_PATH = Path(__file__).resolve().parents[2] / "data" / "models" / "smart_turn" / "smart-turn-v3.2-cpu.onnx"
FINISHED = 0.80         # at least this sure: end the line early (a wrong one cuts a sentence in half)
NOT_FINISHED = 0.20     # at most this: keep the line open (a wrong one costs about a second)
ASK_AFTER_S = 0.20      # silence before the model is asked
MIN_WAIT_S = 0.25       # never end a line on less silence than this
LONG_WAIT_S = 1.5       # "not finished": this much silence ends the line anyway
MIN_SPEECH_S = 0.5      # the model is not meant for very short clips
SLOW_S = 0.10           # an answer later than this is not used

_RATE, _SECONDS, _FFT, _HOP, _MELS = 16000, 8, 400, 160, 80


def mode() -> str:
    """"off", "log" or "act"."""
    value = (os.getenv("VRCHAT_TURN_END") or "").strip().lower()
    return "log" if value == "log" else "act" if value in ("1", "true", "yes", "on") else "off"


# ── What the model is given (transformers' WhisperFeatureExtractor(chunk_length=8), do_normalize=True) ──

def last_seconds(pcm: bytes, rate: int) -> np.ndarray:
    """16-bit mono PCM -> its last 8 s at 16 kHz, -1..1, with silence in FRONT when it is shorter."""
    from platforms.vrchat.voices import to_mono16k
    size = _SECONDS * _RATE
    keep = int((_SECONDS + 0.5) * rate) * 2       # no need to resample what is cut off anyway
    x = (to_mono16k(pcm[-keep:], rate) / 32768.0).astype(np.float32)[-size:]
    return np.pad(x, (size - len(x), 0))


def _mel_filters() -> np.ndarray:
    """Slaney mel triangles, 0-8000 Hz: linear up to 1 kHz, logarithmic above."""
    step = np.log(6.4) / 27.0
    mels = np.linspace(0.0, 15.0 + np.log(8.0) / step, _MELS + 2)
    hz = np.where(mels < 15.0, mels * 200.0 / 3.0, 1000.0 * np.exp(step * (mels - 15.0)))
    slopes = hz[:, None] - np.linspace(0.0, _RATE / 2, _FFT // 2 + 1)[None, :]
    width = np.diff(hz)[:, None]
    tri = np.maximum(0.0, np.minimum(-slopes[:-2] / width[:-1], slopes[2:] / width[1:]))
    return tri * (2.0 / (hz[2:] - hz[:-2]))[:, None]


_FILTERS = _mel_filters()
_WINDOW = np.hanning(_FFT + 1)[:-1]


def features(wave: np.ndarray) -> np.ndarray:
    """8 s of sound -> the 80 x 800 log-mel picture the model reads."""
    x = (wave - wave.mean()) / np.sqrt(wave.var() + 1e-7)
    x = np.pad(x.astype(np.float64), _FFT // 2, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, _FFT)[::_HOP][:-1]
    power = np.abs(np.fft.rfft(frames * _WINDOW, axis=1)) ** 2
    spec = np.log10(np.maximum(_FILTERS @ power.T, 1e-10))
    return ((np.maximum(spec, spec.max() - 8.0) + 4.0) / 4.0).astype(np.float32)


def load_model() -> Callable[[bytes, int], float]:
    """The model as a function: 16-bit mono PCM and its rate -> probability that the turn is finished."""
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"no model at {MODEL_PATH}")
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.inter_op_num_threads = opts.intra_op_num_threads = 1
    session = ort.InferenceSession(str(MODEL_PATH), sess_options=opts, providers=["CPUExecutionProvider"])

    def predict(pcm: bytes, rate: int) -> float:
        picture = features(last_seconds(pcm, rate))[None]
        return float(np.asarray(session.run(None, {"input_features": picture})[0]).reshape(-1)[0])

    predict(bytes(2 * 48000), 48000)      # the first run is the slow one: get it over with
    return predict


class _Worker:
    """One background thread for the model, so the microphone is read on time whatever the model does."""

    def __init__(self):
        self._jobs: queue.Queue[Callable[[], None]] = queue.Queue()
        self._thread: threading.Thread | None = None

    def __call__(self, job: Callable[[], None]):
        self._jobs.put(job)
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name="turn-end", daemon=True)
            self._thread.start()

    def _work(self):
        while True:
            self._jobs.get()()


class _Ask:
    """One question to the model. p stays None until (unless) a usable answer is in."""

    def __init__(self):
        self.p: float | None = None
        self.done = False


class TurnEnd:
    def __init__(self, load: Callable[[], Callable[[bytes, int], float]] | None = None,
                 run: Callable[[Callable[[], None]], Any] | None = None,
                 out: Callable[[str], None] = print, clock: Callable[[], float] = time.perf_counter):
        self._load, self._run = load or (lambda: load_model()), run or _Worker()
        self.out, self.clock = out, clock
        self.may_shorten: Callable[[], bool] = lambda: False
        self.model_asked = 0
        self._predict: Callable[[bytes, int], float] | None = None
        self._loading, self._loaded = False, threading.Event()
        self._broken = self._warned = False
        self._pending: _Ask | None = None
        self._extra_s = 0.0           # this line's last silence minus the usual one
        self._usual_s = 0.45
        self._cut_early = False
        self._ended = self._early_end = 0.0
        self._line: str | None = None

    # ── The model ──
    @property
    def ready(self) -> bool:
        return self._predict is not None

    def arm(self, may_shorten: Callable[[], bool]) -> "TurnEnd":
        """may_shorten: would she notice right now if you carried on talking?"""
        self.may_shorten = may_shorten
        self.warm()
        return self

    def warm(self):
        """Loads the model in the background (once; nothing at all while switched off)."""
        if mode() == "off" or self._loading or self._broken:
            return
        self._loading = True
        self._run(self._load_job)

    def wait_ready(self, timeout: float) -> bool:
        return self._loaded.wait(timeout) and self.ready

    def _load_job(self):
        try:
            self._predict = self._load()
        except Exception as e:
            self._broken = True
            self._warn(f"the turn-end model could not be loaded ({e})")
        self._loaded.set()

    def _warn(self, what: str):
        if not self._warned:
            self._warned = True
            self.out(f"[turn-end] {what}: she goes by the length of the silence, as before")

    def _ask(self, pcm: bytes, rate: int) -> _Ask | None:
        if not self.ready:
            return None
        if self._pending is not None and not self._pending.done:
            self._warn("the turn-end model is too slow")
            return None
        ask = self._pending = _Ask()
        asked, predict = self.clock(), self._predict
        self.model_asked += 1

        def job():
            try:
                p = float(predict(pcm, rate))
                if not 0.0 <= p <= 1.0:
                    raise ValueError(f"the model answered {p}")
                if self.clock() - asked > SLOW_S:
                    self._warn("the turn-end model is too slow")
                else:
                    ask.p = p
            except Exception as e:
                self._warn(f"the turn-end model failed ({e})")
            finally:
                ask.done = True

        self._run(job)
        return ask

    # ── Listening ──
    def listen(self, rec: Any, source: Any, limit: float) -> Any:
        """rec.listen(source, phrase_time_limit=limit), with the length of the last silence judged."""
        self._extra_s, self._cut_early, self._line = 0.0, False, None
        how = mode()
        if how == "off" or self._broken:
            return rec.listen(source, phrase_time_limit=limit)
        self.warm()
        try:
            return self._loop(rec, source, limit, how == "act")
        except Exception as e:
            self._broken = True
            self._extra_s, self._cut_early, self._line = 0.0, False, None
            self._warn(f"judging the end of a line failed ({e})")
            return rec.listen(source, phrase_time_limit=limit)

    def _shorten_ok(self) -> bool:
        try:
            return bool(turn_taking.wait_turn_enabled() and reply_guard.enabled() and self.may_shorten())
        except Exception:
            return False

    def _loop(self, rec: Any, source: Any, limit: float, act: bool) -> Any:
        """
        The same steps as speech_recognition.Recognizer.listen() (3.16, BSD licence; a test holds the
        two together), except that the silence which ends the line can be a different one.
        """
        import audioop

        import speech_recognition as sr
        width, chunk_s = source.SAMPLE_WIDTH, float(source.CHUNK) / source.SAMPLE_RATE
        usual = math.ceil(rec.pause_threshold / chunk_s)      # the line ends when a pause is LONGER than this
        shortest = math.ceil(rec.phrase_threshold / chunk_s)
        keep = math.ceil(rec.non_speaking_duration / chunk_s)
        longest = max(usual, int(min(LONG_WAIT_S, turn_taking.MAX_WAIT_S) / chunk_s))

        def adapt(energy: float):
            if rec.dynamic_energy_threshold:
                damping = rec.dynamic_energy_adjustment_damping ** chunk_s
                rec.energy_threshold = (rec.energy_threshold * damping
                                        + energy * rec.dynamic_energy_ratio * (1 - damping))

        elapsed = 0.0
        while True:
            frames: deque[bytes] = deque()
            while True:                                       # until something is heard
                elapsed += chunk_s
                buffer = source.stream.read(source.CHUNK)
                if len(buffer) == 0:
                    break
                frames.append(buffer)
                if len(frames) > keep:
                    frames.popleft()
                energy = audioop.rms(buffer, width)
                if energy > rec.energy_threshold:
                    break
                adapt(energy)

            pause = phrase = 0
            started = elapsed
            ask: _Ask | None = None                           # about the current pause, never an older one
            verdict: float | None = None
            early_at = 0                                      # pause length at which "finished" would end it
            cut_off: float | None = None                      # it would have ended a line that went on
            early = False
            while True:                                       # until the line ends
                elapsed += chunk_s
                if limit and elapsed - started > limit:
                    break
                buffer = source.stream.read(source.CHUNK)
                if len(buffer) == 0:
                    break
                frames.append(buffer)
                phrase += 1
                energy = audioop.rms(buffer, width)
                if energy > rec.energy_threshold:
                    if early_at:
                        cut_off = verdict
                    pause, ask, verdict, early_at = 0, None, None, 0
                else:
                    pause += 1
                    silence = pause * chunk_s
                    if (ask is None and silence >= ASK_AFTER_S > silence - chunk_s
                            and (phrase - pause) * chunk_s >= MIN_SPEECH_S):
                        ask = self._ask(b"".join(frames), source.SAMPLE_RATE)
                    if ask is not None:
                        verdict = ask.p
                    if verdict is not None and verdict >= FINISHED and silence >= MIN_WAIT_S and pause <= usual:
                        early_at = early_at or pause
                        if act and self._shorten_ok():
                            early = True
                            break
                if pause > (longest if act and verdict is not None and verdict <= NOT_FINISHED else usual):
                    break
                adapt(energy)

            silent = pause
            phrase -= pause
            if phrase >= shortest or len(buffer) == 0:
                break

        for _ in range(silent - keep):
            frames.pop()
        if early:
            self._cut_early, self._extra_s = True, (silent - usual - 1) * chunk_s
        else:
            self._extra_s = max(0, silent - usual - 1) * chunk_s
        self._line = self._describe(verdict, cut_off, act, (usual + 1 - early_at) * chunk_s if early_at else 0.0)
        self._usual_s = rec.pause_threshold
        return sr.AudioData(b"".join(frames), source.SAMPLE_RATE, width)

    def _describe(self, p: float | None, cut_off: float | None, act: bool, sooner_s: float) -> str:
        would = "" if act else "would "
        if cut_off is not None and not (act and self._cut_early):
            return (f"finished {cut_off:.2f} at a pause inside your line: "
                    + ("left alone" if act else "would have cut you off there"
                       if self._shorten_ok() else "would wait as now"))
        if p is None:
            return "no answer (too short, still loading or too slow): " + would + "wait as now"
        if p >= FINISHED:
            if not sooner_s:
                return f"finished {p:.2f}: {would}wait as now (the answer came too late to matter)"
            if self._cut_early or (not act and self._shorten_ok()):
                return f"finished {p:.2f}: {would}answer about {sooner_s:.1f} s sooner"
            return (f"finished {p:.2f}: {would}wait as now (your avatar's voice meter is not there to show "
                    "whether you carry on)")
        if p <= NOT_FINISHED:
            return f"not finished {p:.2f}: {would}keep waiting (up to {LONG_WAIT_S:.1f} s of silence)"
        return f"unsure {p:.2f}: {would}wait as now"

    # ── What the rest of the listener needs to know ──
    def heard_at(self, now: float) -> float:
        """
        When today's listener would have handed this line over. Everything after it counts back from
        there (when the speech was, was the avatar's meter up during it), so a shorter or longer
        silence must not move those windows.
        """
        at = now - self._extra_s
        self._ended = at - self._usual_s if self._cut_early else 0.0
        return at

    def report(self, text: str):
        """Once per clip, when speech-to-text is back ("" = no words in it)."""
        line, self._line = self._line, None
        if not text:
            return
        self._early_end = self._ended
        if line and mode() == "log":
            self.out(f"[turn-end] {line}")
        elif line:
            log.info("[turn-end] %s", line)

    def early_end(self) -> float:
        """When the speech of the last line ended, if that line was ended early (else 0.0)."""
        return self._early_end


_shared: TurnEnd | None = None


def shared() -> TurnEnd:
    global _shared
    if _shared is None:
        _shared = TurnEnd()
    return _shared
