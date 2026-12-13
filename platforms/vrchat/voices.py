"""
Who is speaking: tell the voices around Luna apart.

Her VRChat ears are one mixed stream, so a line used to get a name only when exactly one other
player was in the room. This module gives each heard utterance a voice fingerprint (a small ONNX
speaker-embedding model, CPU, ~40 ms per clip, run next to speech-to-text so it adds no delay)
and groups fingerprints into people:

  * alone with one other player -> that's them, and their voice is learned under their name;
  * later, in a group, a voice that matches a learned one gets that name;
  * a new voice heard twice while exactly one player in the room is still unmatched -> it must be them;
  * someone saying "I'm <name>" names their own voice;
  * any other distinct voice gets a stable anonymous label ("Someone nearby (voice A)"), so she
    can at least follow who said what within the conversation;
  * unsure (clip too short, in-between score) -> None, and the caller keeps "Someone nearby".

Fingerprints live in memory for this session only. They are never written to disk or sent anywhere.

VRCHAT_VOICE_ID=false      -> off (labels work as before).
VRCHAT_VOICE_MATCH=0.55    -> cosine score needed to call two clips the same person.
VRCHAT_VOICE_NEW=0.35      -> below this against everyone known, it's a new person.
Without the model file (luna/models/voice_id/campplus.onnx) it switches itself off.
Download: python -m platforms.vrchat.voices --download
"""
from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

UNKNOWN = "Someone nearby"
MODEL_PATH = Path(__file__).resolve().parents[2] / "luna" / "models" / "voice_id" / "campplus.onnx"
MODEL_URL = ("https://huggingface.co/Wespeaker/wespeaker-voxceleb-campplus-LM/resolve/main/"
             "voxceleb_CAM%2B%2B_LM.onnx")

MIN_DECIDE_S = 1.2     # less voiced audio than this: only a very clear match counts
MIN_LEARN_S = 2.0      # only clips this long teach her a voice (or open a new one)
SURE_MARGIN = 0.10     # short clips must beat the match score by this much
CENTROID_WEIGHT = 20   # a learned voice keeps adapting, but no single clip can drag it far
ANON_FORGET_S = 600.0  # an unnamed voice not heard for this long is dropped
STRAY_FORGET_S = 90.0  # ...and one heard only once (a cough, two people at once) much sooner


def voice_id_enabled() -> bool:
    return os.getenv("VRCHAT_VOICE_ID", "true").strip().lower() not in ("false", "0", "no", "off")


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.getenv(key, "") or default)
    except ValueError:
        return default


def match_score() -> float:
    return _env_float("VRCHAT_VOICE_MATCH", 0.55)


def new_score() -> float:
    return _env_float("VRCHAT_VOICE_NEW", 0.35)


def anon_label(key: str) -> str:
    return f"{UNKNOWN} (voice {key})"


# ── audio -> features ──────────────────────────────────────────────────────

_SR = 16000
_FRAME, _HOP, _NFFT, _MELS = 400, 160, 512, 80
_EPS = float(np.finfo(np.float32).eps)


def _mel_filters() -> np.ndarray:
    def mel(f):
        return 1127.0 * np.log(1.0 + np.asarray(f, dtype=np.float64) / 700.0)

    pts = np.linspace(mel(20.0), mel(_SR / 2.0), _MELS + 2)
    fft_mel = mel(np.arange(_NFFT // 2 + 1) * _SR / _NFFT)
    fb = np.zeros((_MELS, _NFFT // 2 + 1), np.float32)
    for i in range(_MELS):
        left, mid, right = pts[i], pts[i + 1], pts[i + 2]
        fb[i] = np.maximum(0.0, np.minimum((fft_mel - left) / (mid - left), (right - fft_mel) / (right - mid)))
    return fb


_FILTERS = _mel_filters()
_WINDOW = np.hamming(_FRAME).astype(np.float32)


def to_mono16k(pcm: bytes | np.ndarray, rate: int) -> np.ndarray:
    """16-bit mono PCM at any rate -> float32 at 16 kHz, still in 16-bit units (what the model expects)."""
    x = np.frombuffer(pcm, dtype=np.int16) if isinstance(pcm, (bytes, bytearray)) else np.asarray(pcm)
    x = x.astype(np.float32)
    if rate != _SR and len(x):
        from math import gcd

        from scipy.signal import resample_poly
        g = gcd(int(rate), _SR)
        x = resample_poly(x, _SR // g, int(rate) // g).astype(np.float32)
    return x


def fbank(wave16k: np.ndarray) -> np.ndarray:
    """Kaldi-style log mel filterbank (25 ms / 10 ms, pre-emphasis 0.97, Hamming, 80 bins), mean-normalised."""
    n = 1 + (len(wave16k) - _FRAME) // _HOP
    if n < 1:
        return np.zeros((0, _MELS), np.float32)
    idx = np.arange(_FRAME)[None, :] + _HOP * np.arange(n)[:, None]
    fr = wave16k[idx].astype(np.float32)
    fr -= fr.mean(axis=1, keepdims=True)
    fr = np.concatenate([fr[:, :1] * (1.0 - 0.97), fr[:, 1:] - 0.97 * fr[:, :-1]], axis=1) * _WINDOW
    power = np.abs(np.fft.rfft(fr, _NFFT, axis=1)) ** 2
    feats = np.log(np.maximum(power @ _FILTERS.T, _EPS)).astype(np.float32)
    return feats - feats.mean(axis=0, keepdims=True)


def voiced_seconds(wave16k: np.ndarray) -> float:
    """Roughly how much of the clip is actual voice (frames within 25 dB of its loudest part)."""
    n = len(wave16k) // _HOP
    if n < 1:
        return 0.0
    rms = np.sqrt(np.mean(wave16k[: n * _HOP].reshape(n, _HOP) ** 2, axis=1) + 1e-9)
    peak = float(np.percentile(rms, 95))
    if peak < 30.0:  # 16-bit units: essentially silence
        return 0.0
    return float(np.sum(rms > peak * 0.056)) * _HOP / _SR


def keep_voiced(wave16k: np.ndarray) -> np.ndarray:
    """Drop the silent stretches so the fingerprint is made of voice, not room tone."""
    n = len(wave16k) // _HOP
    if n < 1:
        return wave16k
    frames = wave16k[: n * _HOP].reshape(n, _HOP)
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-9)
    peak = float(np.percentile(rms, 95))
    keep = rms > peak * 0.056
    return frames[keep].reshape(-1) if keep.any() else wave16k


class VoiceEmbedder:
    """Lazy ONNX speaker-embedding model. `embed()` returns (None, 0.0) whenever it can't work."""

    def __init__(self, model_path: Path | str = MODEL_PATH):
        self.model_path = Path(model_path)
        self._session = None
        self._failed = False
        self._lock = threading.Lock()

    def available(self) -> bool:
        return voice_id_enabled() and not self._failed and self.model_path.exists()

    def _load(self):
        with self._lock:
            if self._session is None and not self._failed:
                try:
                    import onnxruntime as ort
                    opts = ort.SessionOptions()
                    opts.intra_op_num_threads = 2   # the GPU and most cores belong to VRChat and her voice
                    opts.inter_op_num_threads = 1
                    self._session = ort.InferenceSession(str(self.model_path), sess_options=opts,
                                                         providers=["CPUExecutionProvider"])
                except Exception:
                    self._failed = True
        return self._session

    def embed(self, pcm: bytes | np.ndarray, rate: int) -> tuple[np.ndarray | None, float]:
        """(unit-length fingerprint, seconds of voice in the clip) for 16-bit mono PCM."""
        if not self.available():
            return None, 0.0
        try:
            wave = to_mono16k(pcm, rate)
            voiced = voiced_seconds(wave)
            if voiced < 0.6:
                return None, voiced
            feats = fbank(keep_voiced(wave))
            if len(feats) < 50:
                return None, voiced
            session = self._load()
            if session is None:
                return None, voiced
            embs = session.run(None, {session.get_inputs()[0].name: windows(feats)})[0]
            embs = embs / np.maximum(np.linalg.norm(embs, axis=1, keepdims=True), 1e-9)
            emb = embs.mean(axis=0)
            norm = float(np.linalg.norm(emb))
            return (emb / norm if norm > 0 else None), voiced
        except Exception:
            return None, 0.0


WINDOW_FRAMES = 200   # 2 s. This model file only gives sane fingerprints at exactly this length
WINDOW_HOP = 100      # (measured: other lengths score different people as 0.9 alike), so cut to fit.


def windows(feats: np.ndarray) -> np.ndarray:
    """(T, 80) features -> (N, 200, 80) overlapping 2 s windows, each mean-normalised on its own.
    A clip shorter than one window is repeated to fill it."""
    if len(feats) < WINDOW_FRAMES:
        feats = np.tile(feats, (-(-WINDOW_FRAMES // max(1, len(feats))), 1))[:WINDOW_FRAMES]
    starts = list(range(0, len(feats) - WINDOW_FRAMES + 1, WINDOW_HOP)) or [0]
    out = np.stack([feats[s:s + WINDOW_FRAMES] for s in starts]).astype(np.float32)
    return out - out.mean(axis=1, keepdims=True)


# ── fingerprints -> people ─────────────────────────────────────────────────

@dataclass
class Voice:
    key: str                 # "A", "B", ... (shown only while unnamed)
    centroid: np.ndarray     # unit vector
    count: int
    last_heard: float
    name: str | None = None

    @property
    def label(self) -> str:
        return self.name or anon_label(self.key)


@dataclass
class Heard:
    label: str | None   # player name, "Someone nearby (voice A)", or None = not sure
    how: str            # sole | match | new | named | unsure | short | full | off
    score: float = 0.0


# Only first-person forms: "this is Mika" / "it's Mika's turn" are about someone else
_INTRO_RE = re.compile(r"\b(?:i'm|i am|im|my name is|my name's|call me)\s+([A-Za-z0-9_\-]{3,24})\b(?!['\u2019]s)",
                       re.IGNORECASE)


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def introduced_name(text: str, names: list[str]) -> str | None:
    """'I'm Mika' / 'my name is mika' -> the matching player in the room, if there is exactly one."""
    hits: set[str] = set()
    for said in _INTRO_RE.findall(text or ""):
        s = _plain(said)
        if len(s) < 3:
            continue
        for name in names:
            p = _plain(name)
            if not p:
                continue
            if s == p or SequenceMatcher(None, s, p).ratio() >= 0.84:
                hits.add(name)
    return next(iter(hits)) if len(hits) == 1 else None


class VoiceBook:
    """The voices she has heard this session and whose they are. Pure logic: feed it fingerprints."""

    def __init__(self, match: float | None = None, new: float | None = None):
        self.match = match_score() if match is None else match
        self.new = new_score() if new is None else new
        self.voices: list[Voice] = []
        self._lock = threading.Lock()

    # -- helpers --

    def _active(self, others: list[str]) -> list[Voice]:
        present = set(others)
        return [v for v in self.voices if v.name is None or v.name in present]

    def _by_name(self, name: str) -> Voice | None:
        return next((v for v in self.voices if v.name == name), None)

    def _next_key(self) -> str:
        used = {v.key for v in self.voices}
        return next((c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c not in used), "?")

    @staticmethod
    def _learn(voice: Voice, emb: np.ndarray, now: float):
        n = min(voice.count, CENTROID_WEIGHT)
        mixed = voice.centroid * n + emb
        norm = float(np.linalg.norm(mixed))
        if norm > 0:
            voice.centroid = mixed / norm
        voice.count += 1
        voice.last_heard = now

    def _prune(self, others: list[str], now: float):
        self.voices = [v for v in self.voices if v.name is not None or now - v.last_heard < (
            STRAY_FORGET_S if v.count < 2 else ANON_FORGET_S)]
        anon = sorted((v for v in self._active(others) if v.name is None), key=lambda v: v.last_heard)
        named_present = sum(1 for v in self.voices if v.name in set(others))
        while anon and len(anon) + named_present > max(1, len(others)):
            self.voices.remove(anon.pop(0))  # more unnamed voices than unnamed people: the stalest goes

    # -- main entry --

    def identify(self, emb: np.ndarray | None, voiced_s: float, others: list[str], now: float) -> Heard:
        """Who said this clip. `others` = the other players in the room (not Luna, not her owner)."""
        with self._lock:
            if not others:
                return Heard(None, "off")
            if len(others) == 1:
                name = others[0]
                if emb is not None and voiced_s >= MIN_LEARN_S:
                    known = self._by_name(name)
                    if known is None:
                        self.voices.append(Voice(self._next_key(), emb, 1, now, name))
                    else:
                        self._learn(known, emb, now)
                return Heard(name, "sole", 1.0)
            if emb is None:
                return Heard(None, "short")
            self._prune(others, now)
            active = self._active(others)
            best, score = None, -1.0
            for v in active:
                s = float(np.dot(v.centroid, emb))
                if s > score:
                    best, score = v, s
            short = voiced_s < MIN_DECIDE_S
            if best is not None and score >= self.match + (SURE_MARGIN if short else 0.0):
                if voiced_s >= MIN_LEARN_S:
                    self._learn(best, emb, now)
                else:
                    best.last_heard = now
                if best.name is None and best.count >= 2 and self._name_by_elimination(best, others):
                    return Heard(best.label, "named", score)
                return Heard(best.label, "match", score)
            if short:
                return Heard(None, "short", score)
            if best is not None and score >= self.new:
                return Heard(None, "unsure", score)  # could be them, could be someone new: don't guess
            if voiced_s < MIN_LEARN_S:
                return Heard(None, "short", score)
            if len(active) >= len(others):
                return Heard(None, "full", score)    # as many voices as people already: don't invent one
            voice = Voice(self._next_key(), emb, 1, now)
            self.voices.append(voice)
            return Heard(voice.label, "new", score)

    def _name_by_elimination(self, voice: Voice, others: list[str]) -> bool:
        """Everyone else in the room has a voice already, and this one has now been heard twice
        (so it isn't a stray noise): it must be the one player left."""
        unmatched = [n for n in others if self._by_name(n) is None]
        anon_active = [v for v in self._active(others) if v.name is None]
        if len(unmatched) == 1 and anon_active == [voice]:
            voice.name = unmatched[0]
            return True
        return False

    def name_from_intro(self, label: str | None, text: str, others: list[str]) -> str | None:
        """Someone with an unnamed voice just said "I'm <player>": remember it. Returns the name if bound."""
        if not label or not label.startswith(UNKNOWN):
            return None
        name = introduced_name(text, others)
        if not name:
            return None
        with self._lock:
            if self._by_name(name) is not None:
                return None  # that player already has a voice: don't let anyone claim to be them
            voice = next((v for v in self.voices if v.name is None and v.label == label), None)
            if voice is None:
                return None
            voice.name = name
            return name

    def labels(self, others: list[str]) -> list[str]:
        with self._lock:
            return [v.label for v in self._active(others)]


class PanMeter:
    """Left/right loudness of an utterance (-1 = all left, +1 = all right) from the stereo chunks,
    measured before they are mixed to mono. A rough hint of which side the speaker is on."""

    def __init__(self):
        self.left = 0.0
        self.right = 0.0

    def reset(self):
        self.left = self.right = 0.0

    def add(self, stereo: np.ndarray):
        if stereo.ndim == 2 and stereo.shape[1] >= 2 and len(stereo):
            f = stereo.astype(np.float32)
            self.left += float(np.sum(f[:, 0] ** 2))
            self.right += float(np.sum(f[:, 1] ** 2))

    def value(self) -> float | None:
        total = self.left + self.right
        if total <= 0.0:
            return None
        return (self.right - self.left) / total


def download_model(say=print) -> bool:
    """Fetches the fingerprint model (29 MB, public, Apache-2.0) into luna/models/voice_id/."""
    import urllib.request
    try:
        MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = MODEL_PATH.with_suffix(".part")
        say(f"[voice-id] downloading {MODEL_URL}")
        urllib.request.urlretrieve(MODEL_URL, tmp)
        tmp.replace(MODEL_PATH)
        say(f"[voice-id] saved to {MODEL_PATH}")
        return True
    except Exception as e:
        say(f"[voice-id] download failed: {e}")
        return False


if __name__ == "__main__":
    import sys
    if "--download" in sys.argv:
        sys.exit(0 if (MODEL_PATH.exists() or download_model()) else 1)
    print(f"model: {MODEL_PATH} ({'found' if MODEL_PATH.exists() else 'missing: run with --download'})")
    print(f"voice id: {'on' if VoiceEmbedder().available() else 'off'}")
