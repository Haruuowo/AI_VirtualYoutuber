"""
The trigger for Luna's after-session look back, in her VRChat body (the logic is luna/reflection.py).

  - quiet_loop(): every 15 s; when nobody has talked to her for LUNA_REFLECT_QUIET_S and she is
    not speaking, not thinking and has no chat waiting, ONE model request looks back at the session.
  - before_exit(): the same once on `quit` / `restart` in her console. It waits at most
    SHUTDOWN_TIMEOUT_S (4 s) for the answer; without one the look back is skipped.
  - console(): `memory` lists her last memory changes, `undo <n>` takes change n back,
    `reflect` looks back right now (same minimum of talk, same daily cap).

The request goes through the brain's normal failover chain (AIHandler._call_llm) in a worker
thread; its answer is checked and applied on the event loop, so an answer that arrives after the
timeout is never applied and a shutdown can't cut a file write in half.

Off: LUNA_REFLECT=false. Then the brain has no reflector and every function here does nothing
(typed words go to her as chat, as before).
"""
from __future__ import annotations

import asyncio
import logging

from luna import reflection

log = logging.getLogger(__name__)
TICK_S = 15.0


def _reflector(luna):
    return getattr(getattr(luna, "ai", None), "reflection", None)


def _busy(luna) -> bool:
    """Speaking, working out a reply, or a line waiting in the conductor's queue."""
    return bool(luna.busy or luna.speaking or luna.events.qsize())


def _guests(luna) -> list[str]:
    try:
        return list(luna.world.other_players())
    except Exception:
        return []


async def _look_back(luna, r, why: str, timeout: float) -> bool:
    """One request, if there is enough new talk and today's cap allows it. True = a request was made."""
    job = r.begin(why, _guests(luna))
    if job is None:
        return False
    if why == "shutdown":
        print(f"[memory] one last look back at this session (at most {timeout:.0f} s)...", flush=True)
    try:
        raw = await asyncio.wait_for(
            asyncio.to_thread(luna.ai._call_llm, job.messages, reflection.ANSWER_TOKENS, 0.2), timeout)
    except asyncio.TimeoutError:
        print(r.failed(job, TimeoutError()))
        return True
    except Exception as e:
        print(r.failed(job, e))
        return True
    print(r.finish(job, raw))
    return True


async def tick(luna) -> bool:
    """One check of the quiet trigger."""
    r = _reflector(luna)
    if r is None:
        return False
    r.session.add_guests(_guests(luna))   # names only, in memory: lines that mention them are left out
    if not r.due(_busy(luna)):
        return False
    return await _look_back(luna, r, "quiet", reflection.CALL_TIMEOUT_S)


async def quiet_loop(luna, every: float = TICK_S):
    if _reflector(luna) is None:
        return
    while True:
        await asyncio.sleep(every)
        try:
            await tick(luna)
        except Exception:
            log.exception("look back failed")


async def before_exit(luna, timeout: float = reflection.SHUTDOWN_TIMEOUT_S):
    """On quit / restart: one last look back, never longer than `timeout`."""
    r = _reflector(luna)
    if r is None:
        return
    try:
        await _look_back(luna, r, "shutdown", timeout)
    except Exception:
        log.exception("look back failed")


async def console(luna, text: str) -> bool:
    """Her console commands. True = the line was a command (it must not reach her as chat)."""
    r = _reflector(luna)
    words = (text or "").lower().split()
    if r is None or not words:
        return False
    if words in (["memory"], ["mem"]):
        print(r.recent())
        return True
    if words[0] == "undo" and len(words) <= 2:
        number = words[1].lstrip("#") if len(words) == 2 else ""
        if len(words) == 2 and not number.isdigit():
            return False
        print(r.undo(int(number)) if number else "[memory] undo which change? 'memory' lists them, then: undo <n>")
        return True
    if words == ["reflect"]:
        if not await _look_back(luna, r, "asked", reflection.CALL_TIMEOUT_S):
            print(f"[memory] no look back: fewer than {reflection.MIN_EXCHANGES} new lines with "
                  f"{r.creator} that can be used, or today's requests are used up")
        return True
    return False
