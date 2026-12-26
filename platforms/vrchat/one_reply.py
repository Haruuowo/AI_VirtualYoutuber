"""
One reply when several people talk to her at once (group only; one on one is untouched).

Chat lines used to be answered strictly in the order they arrived. Three people speaking to her
within a few seconds meant three replies in a row, each later than the last and the last two about
things the room had already left behind.

When she is free to answer and more than one line is waiting (choose()):
  * She answers ONE: the latest line that was clearly said to her. Kai's wins when it is within a
    second of that (TIE_S). No such line: the latest of the "maybe for her" ones.
  * The other waiting lines are not answered one by one. They ride along with that reply in her
    room note ("Also said to you just now ...", crowd.py), inside the note's usual size limit, so she
    can pick them up in the same breath. No extra model call.
  * A line that was only maybe for her and is older than 3 s (SOFT_STALE_S) by the time she is free
    is dropped: the moment has passed. Shown as the usual  [queue] dropped stale chat from ...
  * "Stop talking" lines are never folded in; they stay in the queue and are handled next.
Console: [queue] one reply for 3 waiting lines: answering Rin

VRCHAT_ONE_REPLY=false   every waiting line gets its own reply, in the order it came, as before.

Pure logic: the lines and the clock are passed in.
"""
from __future__ import annotations

from dataclasses import dataclass

from platforms.vrchat.flags import env_flag

SOFT_STALE_S = 3.0   # a "maybe for her" line this old when she is free: dropped
TIE_S = 1.0          # Kai's line this close to the latest one: his is answered


def enabled() -> bool:
    return env_flag("VRCHAT_ONE_REPLY")


@dataclass(frozen=True)
class Line:
    user: str
    hard: bool      # clearly said to her
    heard: float    # when


@dataclass(frozen=True)
class Choice:
    answer: int | None        # index of the line she answers (None: nothing left worth answering)
    also: tuple[int, ...]     # ride along in the room note, oldest first
    stale: tuple[int, ...]    # dropped


def choose(lines: list[Line], now: float, host: str) -> Choice:
    stale = tuple(i for i, ln in enumerate(lines) if not ln.hard and now - ln.heard > SOFT_STALE_S)
    live = [i for i in range(len(lines)) if i not in stale]
    if not live:
        return Choice(None, (), stale)
    pool = [i for i in live if lines[i].hard] or live
    latest = max(pool, key=lambda i: lines[i].heard)
    near = [i for i in pool if lines[latest].heard - lines[i].heard <= TIE_S and lines[i].user == host]
    answer = max(near, key=lambda i: lines[i].heard) if near else latest
    also = tuple(sorted((i for i in live if i != answer), key=lambda i: lines[i].heard))
    return Choice(answer, also, stale)
