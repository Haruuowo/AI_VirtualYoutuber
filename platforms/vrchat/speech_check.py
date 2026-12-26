"""
Was that really someone speaking? Asked of every clip the microphone hands over, before Luna answers it.

Why: the microphone opens on any sound a little louder than the room (a breath, a key, the fan, a
voice next door, her own voice from the speakers) and speech-to-text ALWAYS returns words. Given her
last line as a hint it writes a fitting reply by itself: on 26 Dec she "heard" Kai say "I'm thinking
of a little bit." six seconds after she had asked "Which song are you thinking of?", while he said
nothing. Nothing looked at the sound or at how sure speech-to-text was.

What happens to a clip, in order:
  1. measure   how long a sound stood out from the room, and how loud it was.
  2. skip      nothing stood out, or only a tick: never sent to speech-to-text.
  3. hint      her last line goes along as a hint only when the clip clearly holds speech
               (hearing.py also makes sure the hint is never a sentence left to finish).
  4. judge     the transcript is dropped only when TWO witnesses doubt it:
                 the model   Whisper's own figures (odds of no speech, how sure it was of the words,
                             text repeating itself), or text that reads like the END of a sentence;
                 the sound   under a quarter second of it, far quieter than Kai usually is, his
                             avatar's voice meter flat, or Luna herself talking at the time.
               One witness alone never drops a line: a soft "stop" that Whisper is sure of is heard,
               and so is a clear "no" that Whisper is unsure of. A dropped line is shown in the
               console as  [mic] (not speech: <why>) "<text>".
  5. notes     one line per clip in data/logs/ears_<date>_<time>.jsonl with every figure, so the
               next odd line can be traced to its cause. Nothing she does depends on that file.
               (Clips that talk_gate.py turned away before all this are noted there as "gated".)

The backup recogniser. While Groq is rate limited (or has no key) the clip goes to Google instead,
which returns words and nothing else: no model witness, so step 4 could never drop anything and the
family talking across the room came back as "Kai said ...". On that path the sound has to convince
on its own (backup_doubt()):
  - his avatar's voice meter showed him talking (talk_gate.py)      -> his, however quiet
  - that meter can be believed and stayed flat                      -> not his
  - under a fifth of a second of sound                              -> not his
  - 12 dB or more under his usual loudness (once she knows it)      -> not his
  - she was talking herself for half the clip                       -> not his, unless the words
    are for her ("stop", "wait", "Luna ..."): the backup makes scraps of her own voice
  - nothing to go by (no meter, usual loudness not learned yet)     -> his, as before
All but the own-voice rule are known before recognising, so such a clip is never sent to Google at
all (cheaper, and nobody else's talk leaves the PC). Shown as
  [mic] (not speech: not sent to the backup recogniser, <why>)      at most one line per 30 s
  [mic] (not speech: the backup recogniser gives no confidence figures, and <why>) "<text>"
What the backup hears teaches her nothing about how loud Kai is, unless his meter vouched for it.
The figures are set from her notes of 26 Dec so that none of Kai's real lines on the backup would
have been lost (quietest: 0.28 s of sound, 7 dB under his usual). On that microphone the room is
only about 14 dB under his voice, so loudness has little room to tell him from someone further off:
there his avatar's meter is the witness that counts (talk_gate.py turns those clips away first).
hearing.BackupSpell says once when the backup takes over and once when Groq is back.

Names and labels. The names in the room go to Whisper as a hint, and on a scrap of noise it writes
one of them back: "Kai." / "Kai?" came out of 16 noise clips in the two sessions of 26 Dec (music
in the room), 10 of them passed step 4 (Whisper's turbo model reports 0% odds of no speech for
everything), and she answered Kai for saying his own name. So, on either recogniser (bare_word()):
  - only Kai's own name (once or more)                               -> not a line, ever
  - only her name                                                    -> a call, if there was a
    quarter second of sound; written for less, it is the hint again
  - only other names from the room, or one word that labels a noise ("Music.", "Applause.")
                                                                     -> a line only if his avatar's
    meter showed him talking (he may call a friend, or answer "Music.")
  - anything in brackets or music notes ("[Music]", "(laughs)")      -> not a line
Dropped quietly like the stock phrases ("Thank you."), noted as "stock" with the reason.

VRCHAT_SPEECH_CHECK=false   everything as before: no measuring, no dropping, no notes, her last
                            line always sent as a hint (cut off wherever it was)
VRCHAT_BACKUP_CHECK=false   keep the check, treat the backup recogniser as before (believe it)
VRCHAT_BARE_NAMES=false     keep the check, take a bare name or noise label for a line as before
VRCHAT_EARS_LOG=false       keep the check, write no notes file
VRCHAT_EARS_DEBUG=true      show the figures in the console for every clip (default: dropped ones only)

Only the microphone is checked; her VRChat ears (other players) are left as they were.
Pure logic: no audio device and no API call in here.
"""
from __future__ import annotations

import json
import re
import statistics
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from platforms.vrchat.flags import env_flag
from platforms.vrchat.hearing import cut_short
from platforms.vrchat.talk_gate import SHOWN_S

LOG_DIR = Path(__file__).resolve().parents[2] / "data" / "logs"

FRAME_S = 0.02        # the clip is looked at in pieces this long
STAND_OUT_DB = 6.0    # this much louder than the room (twice as loud) = a sound
TICK_S = 0.06         # less sound than this in the whole clip = a click, not a word
BRIEF_S = 0.25        # less than this = too little to trust on its own
HINT_MIN_S = 0.8      # at least this much sound before her last line is offered as a hint
QUIET_DB = 15.0       # this far under Kai's usual loudness = not him talking to her
NO_SPEECH = 0.6       # Whisper's odds that the clip holds no speech (its own default limit)
GUESSING = -1.0       # Whisper's average log-probability of the words (its own default limit)
REPEATING = 2.4       # Whisper's compression ratio: text looping on itself (its own default limit)
METER_FLAT = 0.1      # share of the clip with his avatar's voice meter up, below this = flat
METER_TALKING = 0.45  # ... above this = he was talking, however quiet the clip measured
OWN_VOICE = 0.45      # share of the clip during which Luna herself was talking
BACKUP_QUIET_DB = 12.0   # on the backup recogniser: this far under his usual loudness = not him
BACKUP_BRIEF_S = 0.2     # ... and less sound than this = not worth sending
NO_FIGURES = ("google", "gemini")   # recognisers that give no confidence figures: the backup's stricter rules
SKIP_SAY_S = 30.0        # clips not sent to the backup recogniser: one console line per this long
FOR_HER = frozenset({"luna", "lunar", "stop", "wait", "quiet", "hush", "shut", "enough", "hey", "listen"})


def enabled() -> bool:
    return env_flag("VRCHAT_SPEECH_CHECK")


def notes_enabled() -> bool:
    return env_flag("VRCHAT_EARS_LOG")


def debug_enabled() -> bool:
    return env_flag("VRCHAT_EARS_DEBUG", False)


def backup_enabled() -> bool:
    return env_flag("VRCHAT_BACKUP_CHECK")


@dataclass(frozen=True)
class Clip:
    seconds: float    # length of the whole clip
    sound_s: float    # how long something stood out from the room
    level_db: float   # how loud that was (dB below full scale, so always negative)
    room_db: float    # how loud the room was around it


def measure(pcm: bytes, rate: int) -> Clip | None:
    """16-bit mono sound -> its figures. None when there is too little to tell (under 0.2 s)."""
    import numpy as np

    samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
    size = max(1, int(rate * FRAME_S))
    count = len(samples) // size
    if count < 10:
        return None
    power = np.mean(samples[:count * size].reshape(count, size) ** 2, axis=1)
    db = 10.0 * np.log10(power + 1e-10)
    room_db = float(np.percentile(db, 10))
    loud = db > room_db + STAND_OUT_DB
    level_db = (10.0 * float(np.log10(float(np.mean(power[loud])) + 1e-10)) if loud.any()
                else float(np.percentile(db, 95)))
    return Clip(round(count * FRAME_S, 2), round(float(loud.sum()) * FRAME_S, 2), round(level_db, 1),
                round(room_db, 1))


def measure_audio(audio: Any) -> Clip | None:
    """The same for a speech_recognition AudioData. Never raises: no figures just means no sound witness."""
    try:
        return measure(audio.get_raw_data(convert_rate=16000, convert_width=2), 16000)
    except Exception:
        return None


def gather(start: float, end: float, *, meter: Any = None, meter_live: bool = False, own: Any = None,
           speaking: bool = False, spoke_end: float = 0.0) -> dict:
    """
    What else is known about the stretch of time a microphone clip covers.
    meter: when Kai's avatar's voice meter was up (ear_gate.ActivityLog); only believed while
    meter_live (his VRChat microphone is open and still reporting). own: when Luna was talking.
    """
    since = 0.0 if speaking else (round(end - spoke_end, 1) if spoke_end > 0 else None)
    own_share = own.coverage(start, end) if own is not None else 0.0
    if not speaking and end > start:   # she stopped part-way through the clip: that part is certain
        own_share = max(own_share, min(1.0, max(0.0, (spoke_end - start) / (end - start))))
    return {"avatar": round(meter.coverage(start, end), 2) if meter is not None and meter_live else None,
            "own_voice": round(own_share, 2), "since_luna": since}


class UsualLevel:
    """How loud Kai usually is at this microphone: the middle of his last proper sentences."""

    def __init__(self, keep: int = 21, need: int = 5):
        self._levels: deque[float] = deque(maxlen=keep)
        self.need = need

    def note(self, level_db: float):
        self._levels.append(level_db)

    def value(self) -> float | None:
        return round(statistics.median(self._levels), 1) if len(self._levels) >= self.need else None


@dataclass(frozen=True)
class Figures:
    """Whisper's own doubts about a transcript. None = the service did not say."""
    no_speech: float | None = None
    logprob: float | None = None
    repeat: float | None = None


def _field(segment: Any, name: str) -> float | None:
    value = segment.get(name) if isinstance(segment, dict) else getattr(segment, name, None)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def read_figures(resp: Any) -> Figures:
    """
    From a verbose_json reply. With several segments the kindest reading is used (the most
    speech-like one, the best understood one): one good stretch means somebody did speak.
    """
    segments = resp.get("segments") if isinstance(resp, dict) else getattr(resp, "segments", None)
    if not isinstance(segments, (list, tuple)) or not segments:
        return Figures()
    quiet = [v for v in (_field(s, "no_speech_prob") for s in segments) if v is not None]
    sure = [v for v in (_field(s, "avg_logprob") for s in segments) if v is not None]
    loops = [v for v in (_field(s, "compression_ratio") for s in segments) if v is not None]
    return Figures(min(quiet) if quiet else None, max(sure) if sure else None, max(loops) if loops else None)


def model_doubts(text: str, figures: Figures, whisper: bool = True) -> list[str]:
    why = []
    if figures.no_speech is not None and figures.no_speech >= NO_SPEECH:
        why.append(f"speech-to-text gave it {figures.no_speech:.0%} odds of being no speech")
    if figures.logprob is not None and figures.logprob <= GUESSING:
        why.append("speech-to-text was guessing the words")
    if figures.repeat is not None and figures.repeat >= REPEATING:
        why.append("the text repeats itself")
    # Whisper starts what it takes for a new sentence with a capital. A small letter (or "n't.") is
    # it carrying on from the hint: "the game.", "and I'm not sure." Google's text is all lower case.
    if whisper and (text[:1].islower() or text.lower().startswith("n't")):
        why.append("it reads like the end of a sentence nobody started")
    return why


def sound_doubts(clip: Clip | None, usual_db: float | None, evidence: dict) -> list[str]:
    why = []
    if clip is not None and clip.sound_s < BRIEF_S:
        why.append(f"there was only {clip.sound_s:.2f} s of sound")
    quiet = too_quiet(clip, usual_db, evidence)
    if quiet:
        why.append(quiet)
    if (evidence.get("own_voice") or 0.0) >= OWN_VOICE:
        why.append("she was talking herself at the time")
    return why


def too_quiet(clip: Clip | None, usual_db: float | None, evidence: dict) -> str:
    """Why this was not Kai at his speaking loudness ("" = no reason to think so)."""
    avatar = evidence.get("avatar")
    if avatar is not None and avatar >= METER_TALKING:
        return ""   # his avatar's meter says he spoke: that settles it, however the clip measured
    if clip is not None and usual_db is not None and clip.level_db <= usual_db - QUIET_DB:
        return f"it was {usual_db - clip.level_db:.0f} dB quieter than you usually are"
    if avatar is not None and avatar < METER_FLAT:
        return "your avatar's voice meter never moved"
    return ""


def meter_vouches(evidence: dict) -> bool | None:
    """Did his avatar's voice meter show him talking during the clip? None = it cannot tell us."""
    if evidence.get("meter_ok"):               # talk_gate.py: the meter has shown his voice this session
        return (evidence.get("meter_s") or 0.0) >= SHOWN_S
    avatar = evidence.get("avatar")
    return True if avatar is not None and avatar >= METER_TALKING else None


LABELS = frozenset("music applause laughter laughs silence noise static beep sigh sighs cough coughs "
                   "coughing laughing typing clicking inaudible blank_audio".split())
_BRACKETED = re.compile(r"^\s*(?:[\[(*♪♫][^\])*♪♫]*[\])*♪♫]\s*)+$")


def bare_enabled() -> bool:
    return env_flag("VRCHAT_BARE_NAMES")


def bare_word(text: str, owner: str, names, clip: Clip | None, evidence: dict) -> str:
    """Why this transcript is a name or a label and not something Kai said ("" = it may be a line)."""
    if _BRACKETED.match(text or ""):
        return "a label for a noise, not words"
    words = re.findall(r"[a-z0-9_']+", (text or "").lower())
    if not words:
        return ""
    own = set(re.findall(r"[a-z0-9_']+", (owner or "").lower()))
    room = {w for name in names or () for w in re.findall(r"[a-z0-9_']+", (name or "").lower())}
    if own and all(w in own for w in words):
        return "only your own name"
    if all(w == "luna" for w in words):
        brief = clip is not None and clip.sound_s < BRIEF_S
        return f"only her name, for {clip.sound_s:.2f} s of sound" if brief else ""
    vouched = meter_vouches(evidence) is True
    if all(w in own | room | {"luna"} for w in words):
        return "" if vouched else "only names from the room"
    if len(words) == 1 and words[0] in LABELS:
        return "" if vouched else "one word that labels a noise"
    return ""


def for_her(text: str) -> bool:
    """Words worth hearing over her own voice: her name, or telling her to stop."""
    return bool(FOR_HER & set(re.findall(r"[a-z]+", (text or "").lower())))


def backup_doubt(clip: Clip | None, usual_db: float | None, evidence: dict, text: str | None = None) -> str:
    """
    The backup recogniser gives no figures, so the sound must convince on its own: why this clip
    cannot be taken for Kai ("" = take it). text None = asked before recognising.
    """
    if clip is None:
        return ""
    vouched = meter_vouches(evidence)
    if vouched is False:
        return "your avatar's voice meter did not show you talking"
    if text is not None and (evidence.get("own_voice") or 0.0) >= OWN_VOICE and not for_her(text):
        return "she was talking herself at the time"
    if vouched:
        return ""
    if clip.sound_s < BACKUP_BRIEF_S:
        return f"there was only {clip.sound_s:.2f} s of sound"
    if usual_db is not None and clip.level_db <= usual_db - BACKUP_QUIET_DB:
        return f"it was {usual_db - clip.level_db:.0f} dB quieter than you usually are"
    return ""


class MicCheck:
    """One per microphone listener. start() -> skip() -> wants_hint() -> ask() -> judge(), per clip
    (on the backup recogniser: start() -> skip() -> skip_backup() -> judge(model="google"))."""

    def __init__(self, log_path: Path | None = None, out: Callable[[str], None] = print,
                 clock: Callable[[], float] = time.time):
        self.usual = UsualLevel()
        self.out, self.clock = out, clock
        self._path = Path(log_path) if log_path is not None else None
        self._path_said = False
        self._details = True          # the service returns its doubt figures when asked
        self._evidence: dict = {}
        self._hint = False
        self._skip_said, self._skipped = float("-inf"), 0
        self.owner, self.names = "", ()   # who() : whose microphone this is, and who else is in the room

    def who(self, owner: str, names=()):
        self.owner, self.names = owner or "", tuple(names or ())

    # -- per clip ---------------------------------------------------------------------------

    def start(self, audio: Any, evidence: dict | None = None) -> Clip | None:
        self._evidence, self._hint = dict(evidence or {}), False
        return measure_audio(audio)

    def gated(self, clip: Clip | None, why: str, evidence: dict | None = None):
        """Notes a clip that never got this far: talk_gate.py said it was not Kai talking in VRChat."""
        self._evidence, self._hint = dict(evidence or {}), False
        self._record("gated", why, "", clip, Figures(), "")

    def skip(self, clip: Clip | None) -> bool:
        """True = not worth sending to speech-to-text at all."""
        if clip is None or clip.sound_s >= TICK_S:
            return False
        why = "nothing stood out from the room" if clip.sound_s == 0 else "only a tick"
        self._record("skipped", why, "", clip, Figures(), "")
        return True

    def skip_backup(self, clip: Clip | None) -> bool:
        """True = not worth sending to the backup recogniser: by its sound it cannot be Kai."""
        if not backup_enabled():
            return False
        why = backup_doubt(clip, self.usual.value(), self._evidence)
        if why:
            self._record("skipped", why, "", clip, Figures(), "backup")
        return bool(why)

    def wants_hint(self, clip: Clip | None) -> bool:
        """Should her last line go along as a hint? Only with a clip that clearly holds speech."""
        self._hint = clip is None or (clip.sound_s >= HINT_MIN_S
                                      and not too_quiet(clip, self.usual.value(), self._evidence))
        return self._hint

    def ask(self, create: Callable[..., Any], **kw) -> Any:
        """Calls the service, asking for its doubt figures too; the plain way if it refuses those."""
        if not self._details:
            return create(**kw)
        try:
            return create(response_format="verbose_json", **kw)
        except Exception as e:
            msg = str(e).lower()
            if not (isinstance(e, TypeError) or "response_format" in msg or "verbose_json" in msg):
                raise
            self._details = False
            self.out("[ears] speech-to-text gives no confidence figures here: checking without them")
            return create(**kw)

    def judge(self, text: str, clip: Clip | None, resp: Any = None, model: str = "",
              stock: bool = False) -> str:
        """The transcript, or "" when it should not be answered. stock: already known to be a stock
        phrase or the hint read back (dropped quietly, as before)."""
        text = (text or "").strip()
        figures = read_figures(resp) if resp is not None else Figures()
        bare = bare_word(text, self.owner, self.names, clip, self._evidence) if text and bare_enabled() else ""
        if stock or not text or bare:
            self._record("stock" if text else "nothing", bare, text, clip, figures, model)
            return ""
        backup = model in NO_FIGURES and backup_enabled()
        model_why = model_doubts(text, figures, whisper=model not in NO_FIGURES)
        sound_why = sound_doubts(clip, self.usual.value(), self._evidence)
        if backup:
            doubt = backup_doubt(clip, self.usual.value(), self._evidence, text)
            model_why = ["the backup recogniser gives no confidence figures"] if doubt else []
            sound_why = [doubt]
        if model_why and sound_why:
            why = f"{model_why[0]}, and {sound_why[0]}"
            self._record("dropped", why, text, clip, figures, model)
            return ""
        avatar = self._evidence.get("avatar")
        own = (self._evidence.get("own_voice") or 0.0) >= OWN_VOICE
        if backup:   # no figures to say these were words of his: only his avatar's meter can
            proper = meter_vouches(self._evidence) is True
        else:
            proper = not model_why and len(text.split()) >= 3 and (avatar is None or avatar >= METER_FLAT)
        if clip is not None and proper and not own and clip.sound_s >= BRIEF_S:
            self.usual.note(clip.level_db)   # a proper sentence of his: this is how loud he is
        self._record("heard", "", text, clip, figures, model)
        if model in NO_FIGURES and cut_short(text):
            return text + "..."              # the backup wrote down part of it (hearing.cut_short)
        return text

    # -- notes ------------------------------------------------------------------------------

    def _record(self, verdict: str, why: str, text: str, clip: Clip | None, figures: Figures, model: str):
        usual, ev = self.usual.value(), self._evidence
        if debug_enabled():
            self.out(f"[ears] {verdict}{f' ({why})' if why else ''} {json.dumps(text)} | "
                     f"{describe(clip, usual, figures, ev)}")
        elif verdict == "dropped":
            self.out(f"[mic] (not speech: {why}) \"{text}\"")
        elif verdict == "skipped" and model == "backup":
            now = self.clock()
            if now - self._skip_said < SKIP_SAY_S:
                self._skipped += 1      # a room full of talk would fill the console: counted instead
            else:
                more = f" (and {self._skipped} more like it since)" if self._skipped else ""
                self.out(f"[mic] (not speech: not sent to the backup recogniser, {why}){more}")
                self._skip_said, self._skipped = now, 0
        if not notes_enabled():
            return
        row = {"t": round(self.clock(), 2), "verdict": verdict, "why": why, "text": text,
               "clip_s": clip.seconds if clip else None, "sound_s": clip.sound_s if clip else None,
               "level_db": clip.level_db if clip else None, "room_db": clip.room_db if clip else None,
               "usual_db": usual, "no_speech": _round(figures.no_speech), "logprob": _round(figures.logprob),
               "repeat": _round(figures.repeat), "avatar": ev.get("avatar"), "own_voice": ev.get("own_voice"),
               "since_luna": ev.get("since_luna"), "hint": self._hint, "model": model,
               "gate": ev.get("gate"), "meter_s": ev.get("meter_s"), "meter_peak": _round(ev.get("meter_peak"))}
        try:
            if self._path is None:
                self._path = LOG_DIR / time.strftime("ears_%Y-%m-%d_%H-%M-%S.jsonl")
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            if not self._path_said:
                self._path_said = True
                self.out(f"[ears] noting what the microphone picks up in {self._path} "
                         f"(VRCHAT_EARS_LOG=false to stop)")
        except (OSError, TypeError, ValueError):
            pass


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 3)


def describe(clip: Clip | None, usual_db: float | None, figures: Figures, evidence: dict) -> str:
    """The figures of one clip on one line, for the console."""
    parts = []
    if clip is None:
        parts.append("sound not measured")
    else:
        usual = f", usual {usual_db:.0f}" if usual_db is not None else ""
        parts.append(f"sound {clip.sound_s:.2f} s of {clip.seconds:.1f} s at {clip.level_db:.0f} dB "
                     f"(room {clip.room_db:.0f}{usual})")
    if figures.no_speech is None and figures.logprob is None:
        parts.append("no figures from speech-to-text")
    else:
        parts.append(f"no-speech {(figures.no_speech or 0.0):.0%}, sure {(figures.logprob or 0.0):.2f}, "
                     f"repeat {(figures.repeat or 0.0):.1f}")
    avatar = evidence.get("avatar")
    parts.append("avatar meter " + ("unknown" if avatar is None else f"{avatar:.0%}"))
    if evidence.get("meter_s") is not None:
        parts.append(f"held talking level {evidence['meter_s']:.2f} s (peak {(evidence.get('meter_peak') or 0.0):.2f})")
    parts.append(f"her voice {(evidence.get('own_voice') or 0.0):.0%}")
    since = evidence.get("since_luna")
    if since is not None:
        parts.append(f"{since:.1f} s after her")
    return " | ".join(parts)
