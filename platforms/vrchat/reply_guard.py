"""
A reply nobody has heard yet is dropped when the person she is answering carries on talking.

turn_taking.wait_for_floor() waits BEFORE the model is asked. But from that moment until her first
sound it takes 2-3 s more (model about 0.5 s, voice 1-2 s), and nothing stopped her when the person
added "...actually, the other one" in that gap: she answered the first half, then answered again.

One ReplyGuard per chat turn, from the moment the line is picked until her first sound:
  * dropped when  the same person is talking again for more than a blip (RESUMED_S of voice: Kai's
                  avatar meter for a microphone line; her VRChat's sound for a line heard there, one
                  on one only, because in a group that sound is not one person's)
               or a new line from that person has arrived (not "stop talking": that is handled as
                  it always was).
  * dropped means: the model's stream is closed, nothing more is voiced, nothing goes to the
    chatbox, and neither her unheard words nor the half line go into her memory. The line goes
    back in the queue; she waits for the floor again, the new words are folded in, one answer.
  * once per turn: the second time she answers whatever happens, so a talkative room cannot
    silence her. Once her first sound has started nothing is ever dropped (no barging in on her).
Console: [turn] dropped a reply nobody had heard yet: <name> kept talking

VRCHAT_DROP_STALE_REPLY=false   she always finishes the reply she started, as before.

Pure logic: the clock and the two "are they talking?" questions are passed in. Ticket is what the
brain's worker thread reads (luna/brain.py: generate_response_stream(..., ticket=...)).
"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Any, Callable

from platforms.vrchat.flags import env_flag

RESUMED_S = 0.9      # this much of their voice since she started on the reply = they carried on
#                      (one reading of the voice signal alone counts as up to 0.6 s: a blip is not enough)
SETTLE_S = 30.0      # the brain never waits longer than this to learn whether its reply was heard


def enabled() -> bool:
    return env_flag("VRCHAT_DROP_STALE_REPLY")


class Ticket:
    """Was the reply heard, or dropped? Decided once, on the event loop; read by the brain's thread."""

    def __init__(self):
        self._decided = threading.Event()
        self.dropped = False

    @property
    def decided(self) -> bool:
        return self._decided.is_set()

    def drop(self):
        if not self._decided.is_set():
            self.dropped = True
            self._decided.set()

    def keep(self):
        self._decided.set()

    def settle(self, timeout: float = SETTLE_S) -> bool:
        """Blocks until decided. True = it is being heard: remember it. False = dropped: forget it."""
        self._decided.wait(timeout)
        return not self.dropped


class ReplyGuard:
    def __init__(self, name: str, since: float, talk_s: Callable[[float, float], float] | None = None,
                 said_more: Callable[[], bool] | None = None, now: Callable[[], float] = time.time,
                 out: Callable[[str], None] = print):
        """since: when the line was picked. talk_s(start, end): seconds of that person's voice in
        between (None = no signal that is theirs). said_more(): has a new line of theirs arrived?"""
        self.name, self.since, self.talk_s, self.said_more = name, since, talk_s, said_more
        self.now, self.out = now, out
        self.ticket = Ticket()
        self.dropped = False

    def stale(self) -> bool:
        if self.said_more is not None and self.said_more():
            return True
        return self.talk_s is not None and self.talk_s(self.since, self.now()) >= RESUMED_S

    def drop_now(self, last_chance: bool = True) -> bool:
        """True = drop the reply. last_chance: asked right before her first sound; a "no" then is
        final, and the reply is hers to finish."""
        if self.ticket.decided:
            return self.dropped
        if self.stale():
            self.dropped = True
            self.ticket.drop()
            self.out(f"[turn] dropped a reply nobody had heard yet: {self.name} kept talking")
            return True
        if last_chance:
            self.ticket.keep()
        return False

    def settle(self):
        """The turn is over one way or another: never leave the brain's thread waiting."""
        self.ticket.keep()

    async def first(self, queue: "asyncio.Queue[Any]", poll_s: float = 0.08) -> Any:
        """The first sentence from the model, or None when the reply was dropped while waiting for it."""
        get = asyncio.ensure_future(queue.get())
        try:
            while True:
                done, _ = await asyncio.wait({get}, timeout=poll_s)
                if done:
                    return get.result()
                if self.drop_now(last_chance=False):
                    return None
        finally:
            if not get.done():
                get.cancel()
