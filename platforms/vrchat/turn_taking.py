"""
Polite turn-taking: Luna waits until people have actually stopped talking before she answers.

The microphone ends a line after a short pause (0.45 s) so transcripts arrive fast. On its own that
made her answer every breath: you say three things in a row and she replies to each piece, late and
out of step. Now, when a line is ready to be answered:

  1. wait_for_floor(): if a voice was heard a moment ago (her VRChat ears, or your avatar's Voice
     signal), she holds on until it goes quiet, gives the new line a moment to be transcribed, and
     the caller folds it into the same reply. Nobody still talking = no wait at all.
  2. is_backchannel(): a lone "yeah" / "okay" / "hmm" from the mic isn't a turn, unless she just
     asked something.

A line that turn_end.py ended early (VRCHAT_TURN_END=true) gets one more look first: she waits until
the moment at which "they carried on" can be told from the tail of the line itself.

Off: VRCHAT_WAIT_TURN=false, VRCHAT_SKIP_FILLERS=false. Pure logic (clock and sleep are passed in).
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Awaitable, Callable
from platforms.vrchat.flags import env_flag

QUIET_S = 0.45        # no voice for this long = they've stopped (the mic's own pause is the same)
MAX_WAIT_S = 4.0      # never hold a reply longer than this
FOLLOWUP_S = 1.4      # after they stop: time for their last words to be transcribed and queued
RESUMED_S = 0.7       # voice this long after their line ended = they started talking again
RESUMED_MIC_S = 0.5   # same, for your mic + your avatar's Voice signal (both on this PC, no lag)
EARLY_LOOK_S = 0.1    # a line that was ended early: look this long after RESUMED_* could first tell
NOISY_SHARE = 0.8     # voices nearly non-stop for 10 s = music or a crowd: the signal means nothing

_BACKCHANNEL = frozenset(
    "yeah yep yes yup no nope nah ok okay oh ah uh um hmm hm mm mhm huh right alright sure "
    "wow lol haha cool nice so well and but like".split())
_WORDS_RE = re.compile(r"[a-z']+")


def _flag(name: str) -> bool:
    return env_flag(name)


def wait_turn_enabled() -> bool:
    return _flag("VRCHAT_WAIT_TURN")


def is_backchannel(text: str) -> bool:
    """One or two filler words and nothing else ("Yeah.", "Oh, okay.", "Hmm")."""
    if not _flag("VRCHAT_SKIP_FILLERS"):
        return False
    words = _WORDS_RE.findall((text or "").lower())
    return 0 < len(words) <= 2 and all(w in _BACKCHANNEL for w in words)


async def wait_for_floor(last_voice_ts: Callable[[], float], queue_size: Callable[[], int],
                         noisy_share: float = 0.0, line_end_ts: float | None = None,
                         now: Callable[[], float] = time.time,
                         sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                         quiet_s: float = QUIET_S, max_wait_s: float = MAX_WAIT_S,
                         followup_s: float = FOLLOWUP_S, resumed_s: float = RESUMED_S,
                         early_end: Callable[[], float] | None = None) -> float:
    """
    Returns how long it waited (0.0 = they had already stopped, answer right away).
    After a wait the caller should merge whatever else arrived in the queue.
    line_end_ts = when the line being answered ended: the tail of that same line must not count as
    "still talking". The voice signal has to be on the same clock as that line: your avatar's Voice
    signal for mic lines, her VRChat's audio for lines heard there. (Mixing them made her wait ~2 s
    on most replies, because your voice reaches her VRChat about a second late.)
    early_end() = when the speech of the last microphone line ended, if turn_end.py ended that line
    early (0.0 = it did not).
    """
    start, size0 = now(), queue_size()
    if (early_end is not None and line_end_ts is not None and wait_turn_enabled()
            and abs(early_end() - line_end_ts) < 0.01):
        held = 0.0
        while now() - line_end_ts < resumed_s + EARLY_LOOK_S and held < resumed_s + EARLY_LOOK_S:
            held += 0.05
            await sleep(0.05)
        if last_voice_ts() - line_end_ts < resumed_s:
            return now() - start     # still silent: that was the end of their turn
    if not wait_turn_enabled() or noisy_share >= NOISY_SHARE or start - last_voice_ts() >= quiet_s:
        return 0.0
    if line_end_ts is not None and last_voice_ts() - line_end_ts < resumed_s:
        return 0.0
    while now() - last_voice_ts() < quiet_s and now() - start < max_wait_s:
        await sleep(0.08)
    stopped = now()
    size = queue_size()
    if early_end is not None and size > size0 and early_end() >= last_voice_ts() - resumed_s:
        return stopped - start       # their last words were ended early and are in the queue already
    # Their last words are still being transcribed: wait for them to land (or for more talking)
    while (now() - stopped < followup_s and now() - start < max_wait_s + followup_s
           and queue_size() == size and now() - last_voice_ts() >= quiet_s):
        await sleep(0.08)
    return now() - start
