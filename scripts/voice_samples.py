"""
Renders the same lines in several emotions and pitch shifts so you can pick Luna's depth by ear.

    python scripts/voice_samples.py                      # writes to <temp>/luna_voice_samples
    python scripts/voice_samples.py --out some/folder --shifts 0 -1.5 -3

Uses your current TTS_ENGINE (e.g. gura RVC). Nothing is played or sent to VRChat.
Then set RVC_PITCH_SHIFT in .env to the shift you liked (and VOICE_EXPRESSIVENESS if needed).
"""
import argparse
import asyncio
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna.voice import STREAM_SR, VoiceHandler  # noqa: E402

LINES = {
    "neutral": "Okay, so this is the world you wanted to show me.",
    "happy": "Wait, this is actually really cute! I love it here.",
    "excited": "No way, did you see that?! That was amazing!",
    "smug": "Oh please, you'd be lost without me and you know it.",
    "sad": "Aw... you're leaving already? That's kind of sad.",
    "soft": "Hey, it's okay. I'm right here with you.",
}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "luna_voice_samples"))
    ap.add_argument("--shifts", type=float, nargs="+", default=[0.0, -1.5, -3.0])
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    voice = VoiceHandler()
    print(f"engine: {voice.tts_engine}")
    for shift in args.shifts:
        voice.rvc_pitch_shift = shift
        for emo, line in LINES.items():
            audio = await voice.synth_sentence(line, emotion=emo)
            if audio is None:
                print(f"  failed: {emo} @ {shift:+.1f}")
                continue
            name = f"shift{shift:+.1f}_{emo}.wav"
            wavfile.write(out / name, STREAM_SR, (np.clip(audio, -1, 1) * 32767).astype(np.int16))
            print(f"  {name}")
    print(f"\nSamples in: {out}")


if __name__ == "__main__":
    asyncio.run(main())
