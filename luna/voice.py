import os
import re
import asyncio
import queue
import subprocess
import threading
import sounddevice as sd
import soundfile as sf
import numpy as np
import io
import time
import shutil
from math import gcd
from dotenv import load_dotenv

from luna import speech_split

load_dotenv()

FFMPEG = shutil.which("ffmpeg") or r"C:\Users\Worldwide\AppData\Local\Microsoft\WinGet\Links\ffmpeg.exe"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STREAM_SR = 48000
RVC_ENGINES = ('henya', 'baelz', 'bae', 'gura', 'rvc')

# ── Azure Speech (the "Neuro-sama recipe": Ashley neural voice, pitched up, no voice conversion) ──
AZURE_SPEECH_KEY = os.getenv("AZURE_SPEECH_KEY", "").strip()
AZURE_SPEECH_REGION = os.getenv("AZURE_SPEECH_REGION", "eastus").strip()
AZURE_TTS_VOICE = os.getenv("AZURE_TTS_VOICE", "en-US-AshleyNeural").strip()
AZURE_TTS_PITCH = os.getenv("AZURE_TTS_PITCH", "+25%").strip()   # base pitch-up (tune by ear)
AZURE_TTS_RATE = os.getenv("AZURE_TTS_RATE", "+5%").strip()
# Only voices like Jenny/Aria/Sara support express-as styles; Ashley ignores them, so default off.
AZURE_TTS_USE_STYLES = os.getenv("AZURE_TTS_USE_STYLES", "false").lower() in ("1", "true", "yes")
# Emotion cues inside each sentence: pitch contour + natural pauses (set false to compare without)
AZURE_TTS_CUES = os.getenv("AZURE_TTS_CUES", "true").lower() in ("1", "true", "yes")

# Pitch movement WITHIN a sentence (relative to the sentence's base pitch): "(position, change)" points.
_CONTOURS = {
    "question": "(0%,+0%) (60%,+3%) (85%,+12%) (100%,+28%)",   # rise at the end
    "excited":  "(0%,+8%) (25%,+22%) (70%,+10%) (100%,+4%)",    # starts high, bright arc
    "smug":     "(0%,+4%) (45%,-8%) (80%,+2%) (100%,+12%)",     # sing-song dip, then lift
    "sad":      "(0%,+4%) (50%,-4%) (100%,-18%)",               # trailing down
    "annoyed":  "(0%,+14%) (35%,+4%) (100%,-6%)",               # punchy start, clipped end
    "neutral":  "(0%,+2%) (50%,+5%) (100%,-4%)",                # gentle statement arc
}
_EMOTION_CONTOUR = {
    "happy": "excited", "excited": "excited", "surprised": "excited",
    "smug": "smug", "teasing": "smug", "sad": "sad", "soft": "sad",
    "annoyed": "annoyed", "curious": "question", "neutral": "neutral",
}
# Short reaction words that get a little beat after them ("Wait, ..." / "Ugh. ...")
_REACTION_RE = re.compile(
    r"^((?:wait|ugh|oh|ooh|hah|haha|hehe|ehehe|hmm|hm|huh|well|okay|ok|wow|pfft|hmph|ah|aw|aww|uh|um|"
    r"yes|no|nope|yep|seriously|excuse me|oh my gosh|oh no|oh please)[,.!?]+)\s+",
    re.IGNORECASE,
)

# Per-emotion delivery, used by every engine:
#   emotion: (edge pitch, edge rate, rvc contour, rvc semitones,
#             azure pitch delta %, azure rate delta %, azure volume delta %, azure style)
EMOTION_STYLES = {
    "neutral":   ("+7Hz",  "+8%",  "neutral",  0.0,   0,   0,  0, None),
    "happy":     ("+12Hz", "+12%", "excited",  1.0,  +6,  +5, +5, "cheerful"),
    "excited":   ("+15Hz", "+18%", "excited",  1.8, +10, +12, +10, "excited"),
    "smug":      ("+3Hz",  "-2%",  "smug",    -0.3,  -3,  -6,  0, None),
    "teasing":   ("+9Hz",  "+6%",  "smug",     0.6,  +4,  -2, +3, "cheerful"),
    "annoyed":   ("+1Hz",  "+12%", "neutral", -0.6,  -2,  +8, +8, "angry"),
    "surprised": ("+15Hz", "+14%", "question", 2.0, +12,  +8, +10, "excited"),
    "sad":       ("-4Hz",  "-14%", "soft",    -2.0,  -8, -12, -10, "sad"),
    "soft":      ("+1Hz",  "-8%",  "soft",    -1.0,  -4,  -8, -15, "whispering"),
    "curious":   ("+10Hz", "+5%",  "question", 0.6,  +5,   0,  0, "friendly"),
}
# How much her pitch moves within a sentence (RVC voices): >1 livelier, <1 flatter on purpose
EMOTION_EXPRESSIVENESS = {
    "excited": 1.6, "surprised": 1.6, "happy": 1.45, "teasing": 1.45, "curious": 1.35,
    "neutral": 1.3, "annoyed": 1.25, "smug": 1.15, "soft": 0.95, "sad": 0.85,
}
# Loudness relative to neutral (every engine)
EMOTION_LOUDNESS = {
    "excited": 1.25, "surprised": 1.25, "annoyed": 1.2, "happy": 1.1, "teasing": 1.05,
    "curious": 1.0, "neutral": 1.0, "smug": 0.95, "sad": 0.8, "soft": 0.7,
}
RVC_CONTOUR_GAIN = 1.6
# Global knob: 1.0 = as tuned above, lower if she gets too sing-songy, higher for more drama
try:
    VOICE_EXPRESSIVENESS = max(0.3, min(2.0, float(os.getenv("VOICE_EXPRESSIVENESS", "1.0") or 1.0)))
except ValueError:
    VOICE_EXPRESSIVENESS = 1.0


def emotion_expressiveness(emotion: str | None) -> float:
    base = EMOTION_EXPRESSIVENESS.get((emotion or "neutral").lower(), EMOTION_EXPRESSIVENESS["neutral"])
    # The knob scales the *extra* movement, so 1.0 stays natural speech
    return max(0.6, 1.0 + (base - 1.0) * VOICE_EXPRESSIVENESS)


def emotion_loudness(emotion: str | None) -> float:
    return EMOTION_LOUDNESS.get((emotion or "neutral").lower(), 1.0)


def emotion_style(emotion: str | None) -> tuple:
    return EMOTION_STYLES.get((emotion or "neutral").lower(), EMOTION_STYLES["neutral"])


def _to_48k_stereo(mono: np.ndarray, sr: int) -> np.ndarray:
    """High-quality polyphase resample of mono audio to 48 kHz stereo float32."""
    from scipy.signal import resample_poly
    x = np.asarray(mono, dtype=np.float32).ravel()
    if sr != STREAM_SR and len(x) > 0:
        g = gcd(int(sr), STREAM_SR)
        x = resample_poly(x, STREAM_SR // g, int(sr) // g).astype(np.float32)
    return np.column_stack((x, x))


def _normalize(stereo: np.ndarray, target_rms: float = 0.16) -> np.ndarray:
    """Consistent loudness so quiet engines never drop below VRChat's voice gate."""
    if len(stereo) == 0:
        return stereo
    mono = stereo[:, 0]
    active = mono[np.abs(mono) > 0.01]
    if len(active) > 0:
        rms = float(np.sqrt(np.mean(active * active)))
        if rms > 1e-4:
            stereo = stereo * min(6.0, target_rms / rms)
    peak = float(np.max(np.abs(stereo)))
    if peak > 0.92:
        stereo = stereo * (0.92 / peak)
    return stereo.astype(np.float32)


def _emotion_gain(stereo: np.ndarray, emotion: str | None) -> np.ndarray:
    """RVC output arrives peak-normalized (0.88) for every sentence; give it back emotional loudness.
    Neutral sits a little below the old level so excited lines have room to be louder."""
    if stereo is None or len(stereo) == 0:
        return stereo
    out = stereo * (0.9 * emotion_loudness(emotion))
    peak = float(np.max(np.abs(out)))
    if peak > 0.95:
        out = out * (0.95 / peak)
    return out.astype(np.float32)


def _pad_silence(stereo: np.ndarray, lead_s: float, tail_s: float) -> np.ndarray:
    lead = np.zeros((int(STREAM_SR * max(0.0, lead_s)), 2), dtype=np.float32)
    tail = np.zeros((int(STREAM_SR * max(0.0, tail_s)), 2), dtype=np.float32)
    return np.concatenate((lead, stereo, tail))


def _pct(value: str) -> int:
    """'+25%' -> 25"""
    try:
        return int(str(value).strip().rstrip("%"))
    except ValueError:
        return 0


def _azure_cued_text(text: str, emotion: str | None) -> str:
    """Escaped sentence text with emotion cues: intra-sentence pitch contour + natural pauses."""
    from xml.sax.saxutils import escape
    t = text.strip()
    if not AZURE_TTS_CUES:
        return escape(t)
    # 1. Little beat after a leading reaction ("Wait, ..."), longer after "..."
    lead = ""
    m = _REACTION_RE.match(t)
    if m:
        lead = f'{escape(m.group(1))}<break time="{"220" if m.group(1)[-1] in ".!?" else "140"}ms"/>'
        t = t[m.end():]
    body = escape(t).replace("...", '...<break time="320ms"/>').replace("…", '…<break time="320ms"/>')
    # 2. Pitch movement inside the sentence: questions rise; otherwise follow the emotion
    kind = "question" if t.rstrip().endswith("?") else _EMOTION_CONTOUR.get((emotion or "neutral").lower(), "neutral")
    if body.strip():
        body = f'<prosody contour="{_CONTOURS[kind]}">{body}</prosody>'
    return lead + body


def build_azure_ssml(text: str, emotion: str | None) -> str:
    """One sentence of SSML: base pitch-up + per-emotion pitch/rate/volume + emotion cues (+ optional style)."""
    _, _, _, _, d_pitch, d_rate, d_vol, style = emotion_style(emotion)
    pitch = _pct(AZURE_TTS_PITCH) + d_pitch
    rate = _pct(AZURE_TTS_RATE) + d_rate
    body = (f'<prosody pitch="{pitch:+d}%" rate="{rate:+d}%" volume="{d_vol:+d}%">'
            f'{_azure_cued_text(text, emotion)}</prosody>')
    if AZURE_TTS_USE_STYLES and style:
        body = f'<mstts:express-as style="{style}" styledegree="1.6">{body}</mstts:express-as>'
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        'xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="en-US">'
        f'<voice name="{AZURE_TTS_VOICE}">{body}</voice></speak>'
    )


class StreamPlayer:
    """
    Plays a sequence of 48 kHz stereo buffers back-to-back (no gaps) on the primary device and the
    optional mirror device, from a background thread. Segments can be added while earlier ones play.
    """

    def __init__(self, device_id, mirror_device_id=None, on_segment_start=None):
        self.devices = [device_id] + ([mirror_device_id] if mirror_device_id is not None else [])
        self.on_segment_start = on_segment_start
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def put(self, samples: np.ndarray, meta=None):
        if samples is not None and len(samples) > 0:
            self._q.put((samples, meta))

    def close(self):
        """No more segments; the thread exits after playing what's queued."""
        self._q.put(None)

    def stop_now(self):
        """Interrupt playback immediately (barge-in)."""
        self._stop.set()
        self._q.put(None)

    def wait(self):
        self._thread.join()

    def _run(self):
        streams = []
        try:
            for dev in self.devices:
                s = sd.OutputStream(samplerate=STREAM_SR, device=dev, channels=2, dtype="float32")
                s.start()
                streams.append(s)
            while not self._stop.is_set():
                item = self._q.get()
                if item is None:
                    break
                samples, meta = item
                if self.on_segment_start is not None:
                    try:
                        self.on_segment_start(samples, meta)
                    except Exception as e:
                        print(f"[StreamPlayer] segment callback error: {e}")
                for start in range(0, len(samples), 2048):
                    if self._stop.is_set():
                        break
                    block = np.ascontiguousarray(samples[start:start + 2048], dtype=np.float32)
                    for s in streams:
                        s.write(block)
        except Exception as e:
            print(f"[StreamPlayer] playback error: {e}")
        finally:
            for s in streams:
                try:
                    s.stop()
                    s.close()
                except Exception:
                    pass
TEMP_MP3 = os.path.join(BASE_DIR, f"temp_audio_{os.getpid()}.mp3")
TEMP_WAV = os.path.join(BASE_DIR, f"temp_audio_{os.getpid()}.wav")

KOKORO_DIR = os.path.join(BASE_DIR, "models", "kokoro")
KOKORO_MODEL = os.path.join(KOKORO_DIR, "kokoro-v1.0.int8.onnx")
KOKORO_VOICES = os.path.join(KOKORO_DIR, "voices-v1.0.bin")

_KOKORO_INSTANCE = None
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _get_kokoro():
    """Singleton loader for Kokoro-82M ONNX TTS (~0.0 GB GPU VRAM)."""
    global _KOKORO_INSTANCE
    if _KOKORO_INSTANCE is None:
        os.makedirs(KOKORO_DIR, exist_ok=True)
        for fn, dst in (("voices-v1.0.bin", KOKORO_VOICES), ("kokoro-v1.0.int8.onnx", KOKORO_MODEL)):
            if not os.path.exists(dst):
                import urllib.request
                url = f"https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/{fn}"
                print(f"[Kokoro-82M] Downloading {fn}...")
                urllib.request.urlretrieve(url, dst)
        from kokoro_onnx import Kokoro
        _KOKORO_INSTANCE = Kokoro(KOKORO_MODEL, KOKORO_VOICES)
    return _KOKORO_INSTANCE


def _upsample_24k_to_48k_stereo_clean(samples_24k: np.ndarray) -> np.ndarray:
    """
    Clean 2x upsample from 24,000 Hz mono to 48,000 Hz stereo with ZERO pitch
    or formant warping (no chipmunk effect!).
    """
    s = np.asarray(samples_24k, dtype=np.float32).ravel()
    if len(s) == 0:
        return np.zeros((0, 2), dtype=np.float32)
    nz = np.flatnonzero(np.abs(s) > 0.006)
    if len(nz) > 0:
        pad = min(960, len(s))
        s = s[max(0, int(nz[0]) - pad):min(len(s), int(nz[-1]) + pad)]
    s48 = np.empty(len(s) * 2, dtype=np.float32)
    s48[0::2] = s
    s48[1:-1:2] = 0.5 * (s[:-1] + s[1:])
    s48[-1] = s[-1]
    return np.column_stack((s48, s48))


def mp3_to_wav(mp3_path, wav_path):
    """Convert MP3 to 48kHz stereo WAV using ffmpeg so it matches VB-Cable & VRChat (48000 Hz)."""
    if os.path.exists(wav_path):
        os.remove(wav_path)
    subprocess.run(
        [FFMPEG, "-y", "-i", mp3_path, "-ar", "48000", "-ac", "2", wav_path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True
    )


class VoiceHandler:
    def __init__(self, mirror_device: str | None = None):
        self.tts_enabled = os.getenv('TTS_ENABLED', 'true').lower() in ('true', '1', 'yes')
        self.audio_device = os.getenv('AUDIO_DEVICE', '').strip()
        self.mirror_device = (mirror_device or os.getenv('MIRROR_AUDIO_DEVICE', '')).strip()
        self.elevenlabs_key = os.getenv('ELEVENLABS_API_KEY', '').strip()
        self.voice_id = os.getenv('ELEVENLABS_VOICE_ID', '').strip()
        self.tts_engine = os.getenv('TTS_ENGINE', 'baelz').lower().strip()
        if self.tts_engine in ('none', 'off', 'disabled'):
            self.tts_enabled = False
        self.edge_voice = os.getenv('EDGE_VOICE', 'en-US-AnaNeural').strip()
        self.voice_pitch = os.getenv('VOICE_PITCH', '+6Hz').strip()
        self.voice_rate = os.getenv('VOICE_RATE', '+10%').strip()
        self.rvc_pitch_shift = float(os.getenv('RVC_PITCH_SHIFT', '0.0') or '0.0')
        self.rvc_protect = float(os.getenv('RVC_PROTECT', '0.33') or '0.33')
        self.ref_audio_path = os.getenv('REF_AUDIO_PATH', '').strip()
        self.device_id = None
        self.mirror_device_id = None
        self.is_speaking = False
        self.kokoro_voice = os.getenv('KOKORO_VOICE', 'af_heart').strip()
        self._http = None

        if self.tts_enabled and self.tts_engine == 'azure':
            if AZURE_SPEECH_KEY:
                print(f"[Voice] Azure TTS: {AZURE_TTS_VOICE} pitch {AZURE_TTS_PITCH} rate {AZURE_TTS_RATE} "
                      f"({AZURE_SPEECH_REGION}{', styles on' if AZURE_TTS_USE_STYLES else ''})")
            else:
                print("[Voice] TTS_ENGINE=azure but AZURE_SPEECH_KEY is empty; falling back to Edge TTS")

        if self.tts_enabled and self.tts_engine in ('henya', 'baelz', 'bae', 'gura', 'rvc'):
            try:
                from luna.rvc_infer.converter import get_rvc_converter, RVC_VOICE_MODELS
                get_rvc_converter(self.tts_engine)
                label = RVC_VOICE_MODELS.get(self.tts_engine, RVC_VOICE_MODELS["henya"])[2]
                print(f"[Voice] Loaded {label}")
            except Exception as e:
                print(f"[RVC Init Warning] {e}")
        elif self.tts_enabled and self.tts_engine == 'kokoro' and os.path.exists(KOKORO_MODEL):
            try:
                _get_kokoro()
            except Exception as e:
                print(f"[Kokoro Init Warning] {e}")

    @staticmethod
    def _find_output_device(query: str) -> tuple[int | None, str | None]:
        # Also finds VB-Cable after Windows renames it ("Speakers (2- VB-Audio Virtual Cable)")
        from luna.audio_devices import find_output_device
        return find_output_device(query, list(sd.query_devices()))

    def set_audio_device(self):
        if not self.tts_enabled:
            return
        if self.audio_device:
            idx, name = self._find_output_device(self.audio_device)
            if idx is not None:
                self.device_id = idx
                print(f"Audio device set: {name} (ID: {idx})")
            else:
                print(f"Audio device not found: {self.audio_device}, using default")
        if self.mirror_device:
            idx, name = self._find_output_device(self.mirror_device)
            if idx is not None and idx != self.device_id:
                self.mirror_device_id = idx
                print(f"Mirror audio device set: {name} (ID: {idx})")

    def _play_samples(self, data, samplerate: int):
        """Play audio samples on primary device and optional mirror device (e.g. Headphones + CABLE Input)."""
        if self.mirror_device_id is not None:
            try:
                arr = np.asarray(data, dtype='float32')
                if arr.ndim == 1:
                    arr = arr.reshape(-1, 1)
                channels = arr.shape[1]
                chunk_size = 4096
                with sd.OutputStream(samplerate=samplerate, device=self.device_id, channels=channels, dtype='float32') as s1, \
                     sd.OutputStream(samplerate=samplerate, device=self.mirror_device_id, channels=channels, dtype='float32') as s2:
                    for start in range(0, len(arr), chunk_size):
                        block = arr[start:start + chunk_size]
                        s1.write(block)
                        s2.write(block)
                return
            except Exception as e:
                print(f"[Audio Mirror Warning] Falling back to primary device: {e}")

        sd.play(data, samplerate, device=self.device_id)
        sd.wait()

    # ── Streaming, sentence-by-sentence synthesis (Phase 1) ─────────────────

    def open_player(self, on_segment_start=None) -> StreamPlayer:
        """Gapless player for 48 kHz stereo segments on the configured device (+ mirror)."""
        return StreamPlayer(self.device_id, self.mirror_device_id, on_segment_start=on_segment_start)

    async def _edge_pcm(self, text: str, pitch: str, rate: str) -> tuple[np.ndarray, int] | None:
        """Edge TTS decoded fully in memory (no ffmpeg, no temp files)."""
        import edge_tts
        buf = bytearray()
        voice = speech_split.edge_voice_for(text) or self.edge_voice   # Japanese etc.: a voice that can read it
        async for chunk in edge_tts.Communicate(text, voice, pitch=pitch, rate=rate).stream():
            if chunk["type"] == "audio":
                buf.extend(chunk["data"])
        if not buf:
            return None
        data, sr = await asyncio.to_thread(sf.read, io.BytesIO(bytes(buf)), dtype="float32")
        if data.ndim == 2:
            data = data[:, 0]
        return np.asarray(data, dtype=np.float32).ravel(), int(sr)

    async def _azure_pcm(self, text: str, emotion: str | None) -> tuple[np.ndarray, int]:
        """Azure Speech REST: one sentence -> raw 48 kHz 16-bit mono PCM (no SDK needed)."""
        import httpx
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=20.0)
        r = await self._http.post(
            f"https://{AZURE_SPEECH_REGION}.tts.speech.microsoft.com/cognitiveservices/v1",
            content=build_azure_ssml(text, emotion).encode("utf-8"),
            headers={
                "Ocp-Apim-Subscription-Key": AZURE_SPEECH_KEY,
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "raw-48khz-16bit-mono-pcm",
                "User-Agent": "luna-tts",
            },
        )
        r.raise_for_status()
        pcm = np.frombuffer(r.content, dtype=np.int16).astype(np.float32) / 32768.0
        return pcm, 48000

    async def _rvc_convert(self, engine: str, mono: np.ndarray, sr: int, emotion: str | None, text: str) -> np.ndarray:
        from luna.rvc_infer.converter import get_rvc_converter
        conv = await asyncio.to_thread(get_rvc_converter, engine)
        _, _, contour, semis, _, _, _, _ = emotion_style(emotion)
        if text.rstrip().endswith("?"):
            contour = "question"
        protect = max(0.05, min(0.50, self.rvc_protect))
        out = await asyncio.to_thread(
            conv.convert_to_48k_stereo, mono, sr, self.rvc_pitch_shift + semis, protect, contour, 0.0, 0.0,
            emotion_expressiveness(emotion), RVC_CONTOUR_GAIN * min(1.5, VOICE_EXPRESSIVENESS),
        )
        return _emotion_gain(out, emotion)

    async def synth_sentence(self, text: str, emotion: str | None = None,
                             lead_s: float = 0.0, tail_s: float = 0.12) -> np.ndarray | None:
        """
        Synthesizes ONE sentence with the configured engine and the given emotion, returning
        48 kHz stereo float32 ready for StreamPlayer (or None if TTS is off / everything failed).
        """
        if not self.tts_enabled or not text or not text.strip():
            return None
        pieces = speech_split.split_long(text)   # a very long sentence goes through in clause-sized pieces
        if len(pieces) > 1:
            segs = [await self._synth_piece(p, emotion) for p in pieces]
            segs = [s for s in segs if s is not None and len(s)]
            out = np.concatenate(segs) if segs else None
        else:
            out = await self._synth_piece(text, emotion)
        if out is None or len(out) == 0:
            return None
        return _pad_silence(out, lead_s, tail_s)

    async def _engine_audio(self, text: str, emotion: str | None) -> np.ndarray | None:
        """`text` through the configured engine: 48 kHz stereo, None if it has nothing, raises on failure."""
        e_pitch, e_rate = emotion_style(emotion)[:2]
        eng = self.tts_engine
        if eng == 'azure' and AZURE_SPEECH_KEY:
            mono, sr = await self._azure_pcm(text, emotion)
            return _normalize(_to_48k_stereo(mono, sr), 0.16 * emotion_loudness(emotion))
        if eng in RVC_ENGINES:
            pcm = await self._edge_pcm(text, e_pitch, e_rate)
            return None if pcm is None else await self._rvc_convert(eng, pcm[0], pcm[1], emotion, text)
        if eng == 'kokoro':
            k = await asyncio.to_thread(_get_kokoro)
            speed = 1.0 + int(e_rate.strip('%+') or 0) / 100.0 if e_rate[0] in '+-' else 1.0
            s24, sr = await asyncio.to_thread(
                k.create, text, voice=self.kokoro_voice, speed=max(0.8, min(1.3, speed)), lang="en-us"
            )
            return _normalize(_to_48k_stereo(s24, sr), 0.16 * emotion_loudness(emotion))
        return None

    async def _synth_piece(self, text: str, emotion: str | None) -> np.ndarray | None:
        """One piece in her voice; if the engine chokes, once more as two halves; then plain Edge."""
        e_pitch, e_rate = emotion_style(emotion)[:2]
        eng = self.tts_engine
        out = None
        try:
            out = await self._engine_audio(text, emotion)
        except Exception as e:
            two = speech_split.halves(text)
            if two:
                print(f"[TTS] {eng} failed on {text[:40]!r}: {e}; trying it in two halves")
                try:
                    parts = [await self._engine_audio(h, emotion) for h in two]
                    if all(p is not None and len(p) for p in parts):
                        out = np.concatenate(parts)
                except Exception as e2:
                    e = e2
            if out is None:
                print(f"[TTS] {eng} failed on {text[:40]!r}: {e}; falling back to Edge")
        if out is None or len(out) == 0:
            try:
                pcm = await self._edge_pcm(text, e_pitch, e_rate)
                if pcm is not None:
                    out = _normalize(_to_48k_stereo(*pcm), 0.16 * emotion_loudness(emotion))
            except Exception as e:
                print(f"[TTS] Edge fallback failed: {e}")
                return None
        return out

    async def prepare_audio(self, text: str, emotion: str | None = None) -> tuple[np.ndarray, int] | None:
        """Pre-synthesizes full continuous audio buffer before opening VRChat PTT (/input/Voice=1)."""
        if not self.tts_enabled or not text:
            return None
        if self.tts_engine in ('henya', 'baelz', 'bae', 'gura', 'rvc'):
            try:
                rvc_48k = await self._synthesize_rvc(text, emotion=emotion)
                if rvc_48k is not None and len(rvc_48k) > 0:
                    return (rvc_48k, 48000)
            except Exception as e:
                print(f"RVC v2 prepare error: {e}")
        return None

    async def play_prepared_audio(self, samples: np.ndarray, samplerate: int):
        """Plays an already-prepared audio buffer cleanly while managing is_speaking state."""
        if not self.tts_enabled or samples is None or len(samples) == 0:
            return
        try:
            self.is_speaking = True
            await asyncio.to_thread(self._play_samples, samples, samplerate)
        except Exception as e:
            print(f"Prepared audio playback error: {e}")
        finally:
            await asyncio.sleep(0.25)
            self.is_speaking = False

    async def generate_and_play_audio(self, text, emotion: str | None = None):
        if not self.tts_enabled or not text:
            return
        try:
            self.is_speaking = True
            if self.tts_engine in ('henya', 'baelz', 'bae', 'gura', 'rvc'):
                success = await self._play_rvc(text, emotion=emotion)
                if not success:
                    print("RVC v2 failed, falling back to edge-tts...")
                    await self._play_edge_tts(text, emotion=emotion)
            elif self.tts_engine == 'azure':
                # Non-VRChat callers: synthesize + play sentence by sentence
                for clause in [c.strip() for c in _SENTENCE_SPLIT_RE.split(text.strip()) if c.strip()]:
                    seg = await self.synth_sentence(clause, emotion=emotion)
                    if seg is not None:
                        await asyncio.to_thread(self._play_samples, seg, STREAM_SR)
            elif self.tts_engine == 'kokoro':
                success = await self._play_kokoro(text, emotion=emotion)
                if not success:
                    print("Kokoro-82M failed, falling back to edge-tts...")
                    await self._play_edge_tts(text, emotion=emotion)
            elif self.tts_engine == 'gptsovits':
                success = await self._play_gptsovits(text)
                if not success:
                    print("GPT-SoVITS failed, falling back to edge-tts...")
                    await self._play_edge_tts(text, emotion=emotion)
            elif self.tts_engine == 'elevenlabs' and self.elevenlabs_key and self.voice_id:
                success = await self._play_elevenlabs(text)
                if not success:
                    print("ElevenLabs failed, falling back to edge-tts...")
                    await self._play_edge_tts(text, emotion=emotion)
            else:
                await self._play_edge_tts(text, emotion=emotion)
        except Exception as e:
            print(f"Audio error: {e}")
        finally:
            await asyncio.sleep(0.25)
            self.is_speaking = False

    async def _synthesize_rvc(self, text: str, emotion: str | None = None) -> np.ndarray | None:
        """
        Synthesizes the full reply with expressive Kokoro-82M (`af_heart`) locally (~0.15s,
        rich natural intonation, falls back to Edge TTS if needed) and converts it as ONE
        continuous buffer through the configured RVC v2 model with dynamic pitch inflection.
        """
        full_text = text.strip()
        if not full_text:
            return None

        from luna.rvc_infer.converter import get_rvc_converter

        conv = await asyncio.to_thread(get_rvc_converter, self.tts_engine)
        f0_up_key, protect = self._get_rvc_emotion_params(full_text, emotion=emotion)
        em = (emotion or "").lower()
        if "?!" in full_text or full_text.endswith("?"):
            style_contour = "question"
        elif "!" in full_text or em in ("sassy_react", "cheer", "clap", "dance", "wave", "happy_hop"):
            style_contour = "excited"
        elif em in ("hug", "blush", "headpat", "boop"):
            style_contour = "soft"
        elif em in ("stare_smug", "point", "stick"):
            style_contour = "smug"
        else:
            style_contour = "neutral"

        # Synthesize per-clause with distinct emotional pitch/speed contrast, then concatenate in memory
        # before running ONE single RVC pass (zero mid-sentence gap + lively multi-tone expression!)
        clauses = [c.strip() for c in _SENTENCE_SPLIT_RE.split(full_text) if c.strip()] or [full_text]
        import edge_tts

        async def _fetch_clause_pcm(idx: int, clause: str) -> tuple[np.ndarray, int]:
            c_pitch, c_rate = self._get_neuro_edge_prosody(clause, emotion=emotion)
            # Add inter-clause contrast so consecutive sentences never sound same-tone
            if idx % 2 == 1 and c_pitch == "+8Hz":
                c_pitch, c_rate = ("+14Hz", "+13%")
            pcm = await self._edge_pcm(clause, c_pitch, c_rate)  # in-memory, no ffmpeg/temp files
            if pcm is None:
                return np.zeros(0, dtype=np.float32), 24000
            return pcm

        parts = await asyncio.gather(*(_fetch_clause_pcm(i, c) for i, c in enumerate(clauses)))
        sr = parts[0][1] if parts else 48000
        pause = np.zeros(int(sr * 0.06), dtype=np.float32)
        joined: list[np.ndarray] = []
        for i, (arr_c, _) in enumerate(parts):
            if len(arr_c) > 0:
                if joined:
                    joined.append(pause)
                joined.append(arr_c)
        data = np.concatenate(joined) if joined else np.zeros(0, dtype=np.float32)

        return await asyncio.to_thread(
            conv.convert_to_48k_stereo, data, sr, f0_up_key, protect, style_contour
        )

    async def _play_rvc(self, text: str, emotion: str | None = None) -> bool:
        try:
            rvc_48k = await self._synthesize_rvc(text, emotion=emotion)
            if rvc_48k is None or len(rvc_48k) == 0:
                return False
            await asyncio.to_thread(self._play_samples, rvc_48k, 48000)
            return True
        except Exception as e:
            print(f"RVC v2 error: {e}")
            return False

    async def _play_kokoro(self, text: str, emotion: str | None = None) -> bool:
        """Clean Kokoro-82M synthesis (pure af_heart, 1.0x pitch, zero chipmunk formant shift)."""
        try:
            k = await asyncio.to_thread(_get_kokoro)
            style = k.get_voice_style("af_heart")
            em = (emotion or "").lower()
            speed = 0.96 if em in ("hug", "blush", "headpat") else (1.08 if "!" in text else 1.03)

            clauses = [c.strip() for c in _SENTENCE_SPLIT_RE.split(text.strip()) if c.strip()]
            if not clauses:
                return False

            def _synth(clause: str):
                s24, _ = k.create(clause, voice=style, speed=speed, lang="en-us")
                return _upsample_24k_to_48k_stereo_clean(s24)

            next_task = asyncio.create_task(asyncio.to_thread(_synth, clauses[0]))
            for i in range(len(clauses)):
                audio_48k = await next_task
                if i + 1 < len(clauses):
                    next_task = asyncio.create_task(asyncio.to_thread(_synth, clauses[i + 1]))
                if len(audio_48k) > 0:
                    await asyncio.to_thread(self._play_samples, audio_48k, 48000)
            return True
        except Exception as e:
            print(f"Kokoro-82M error: {e}")
            return False

    async def _play_gptsovits(self, text):
        try:
            import httpx
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    "http://127.0.0.1:9880",
                    json={
                        "refer_wav_path": self.ref_audio_path,
                        "prompt_text": "Okay, let's see what chat is saying today.",
                        "prompt_language": "en",
                        "text": text,
                        "text_language": "en"
                    }
                )
            if response.status_code != 200:
                print(f"GPT-SoVITS returned status {response.status_code}")
                return False
            data, samplerate = sf.read(io.BytesIO(response.content))
            self._play_samples(data, samplerate)
            return True
        except Exception as e:
            print(f"GPT-SoVITS error: {e}")
            return False

    async def _play_elevenlabs(self, text):
        try:
            from elevenlabs.client import ElevenLabs
            client = ElevenLabs(api_key=self.elevenlabs_key)
            audio = await asyncio.to_thread(
                client.text_to_speech.convert,
                voice_id=self.voice_id,
                text=text,
                model_id="eleven_turbo_v2",
            )
            with open(TEMP_MP3, "wb") as f:
                for chunk in audio:
                    f.write(chunk)

            await asyncio.to_thread(mp3_to_wav, TEMP_MP3, TEMP_WAV)

            data, samplerate = sf.read(TEMP_WAV)
            self._play_samples(data, samplerate)
            return True
        except Exception as e:
            print(f"ElevenLabs error: {e}")
            return False
        finally:
            for p in [TEMP_MP3, TEMP_WAV]:
                if os.path.exists(p):
                    os.remove(p)

    def _get_rvc_emotion_params(self, text: str, emotion: str | None = None) -> tuple[float, float]:
        """Per-emotion pitch-shift (semitones) & consonant protection around RVC_PITCH_SHIFT / RVC_PROTECT."""
        em = (emotion or "").lower()
        base_pitch = self.rvc_pitch_shift
        base_protect = max(0.05, min(0.50, self.rvc_protect))
        if em in ("hug", "blush", "headpat", "boop"):
            return (base_pitch - 0.5, min(0.45, base_protect + 0.05))
        if "!" in text or em in ("cheer", "clap", "dance", "happy_hop", "wave"):
            return (base_pitch + 0.7, base_protect)
        if em in ("stare_smug", "sassy_react", "point", "stick"):
            return (base_pitch + 0.2, base_protect)
        return (base_pitch, base_protect)

    def _get_neuro_edge_prosody(self, clause: str, emotion: str | None = None) -> tuple[str, str]:
        """
        Clean, crack-free emotional pitch (+2Hz..+13Hz) & rate (+2%..+13%) contrast per clause
        so Gura RVC v2 sounds lively and expressive without squeaking or voice-cracking.
        """
        em = (emotion or "").lower()
        c = clause.strip()
        if em in ("hug", "blush", "headpat", "boop"):
            return ("+2Hz", "+2%")
        if "?!" in c:
            return ("+13Hz", "+12%")
        if c.endswith("?"):
            return ("+11Hz", "+9%")
        if "!" in c or em in ("sassy_react", "cheer", "clap", "wave", "dance", "happy_hop"):
            return ("+12Hz", "+13%")
        if em in ("stare_smug", "point", "stick"):
            return ("+5Hz", "+6%")
        return ("+7Hz", "+8%")

    async def _play_edge_tts(self, text, emotion: str | None = None):
        """
        Pure neural synthesis via `en-US-AnaNeural` (no NumPy pitch-warping, zero chipmunk
        distortion!) with per-sentence native neural pitch & speed variation.
        """
        try:
            import edge_tts
            clauses = [c.strip() for c in _SENTENCE_SPLIT_RE.split(text.strip()) if c.strip()]
            if not clauses:
                return

            async def _synth_clause(idx: int, clause: str):
                pitch, rate = self._get_neuro_edge_prosody(clause, emotion=emotion)
                mp3_p = os.path.join(BASE_DIR, f"temp_audio_{os.getpid()}_{idx}.mp3")
                wav_p = os.path.join(BASE_DIR, f"temp_audio_{os.getpid()}_{idx}.wav")
                try:
                    comm = edge_tts.Communicate(clause, self.edge_voice, pitch=pitch, rate=rate)
                    await comm.save(mp3_p)
                    await asyncio.to_thread(mp3_to_wav, mp3_p, wav_p)
                    data, samplerate = sf.read(wav_p)
                    return data, samplerate
                finally:
                    for p in (mp3_p, wav_p):
                        if os.path.exists(p):
                            try:
                                os.remove(p)
                            except OSError:
                                pass

            next_task = asyncio.create_task(_synth_clause(0, clauses[0]))
            for i in range(len(clauses)):
                data, samplerate = await next_task
                if i + 1 < len(clauses):
                    next_task = asyncio.create_task(_synth_clause(i + 1, clauses[i + 1]))
                if len(data) > 0:
                    await asyncio.to_thread(self._play_samples, data, samplerate)
        except Exception as e:
            print(f"edge-tts error: {e}")
