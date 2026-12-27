"""
Luna's body skills: the things her "will" (the autonomy goal picker) can choose to do.

Each skill is a small async routine built from moves she already has (approach_until,
follow mode, turns, wander steps, emotes). Skills only promise what her eyes can deliver:
YOLO sees the *nearest* person, so "approach_person" walks to whoever is in view,
not to someone by name.

Interruptible skills are cancelled the moment anyone talks to her (see run_skill);
movement primitives always stop the sticks when cancelled.
"""
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from platforms.vrchat.motion import FOLLOW_STOP_HR
from platforms.vrchat.flags import env_flag
from platforms.vrchat import initiative, lean_stare, rps, stare_prank, turn_size


@dataclass
class Skill:
    name: str
    description: str          # one line, shown to the goal picker
    run: Callable[["object"], Awaitable[None]]
    timeout: float
    interruptible: bool = True
    moves: bool = True        # False = allowed in chill mode
    silent: bool = False      # True = never a word about it, whoever picked the goal


def _sees_someone(luna, within_s: float = 0.8) -> bool:
    return time.time() - getattr(luna, "_last_person_seen_ts", 0.0) < within_s


async def _approach_person(luna):
    if not _sees_someone(luna):
        await _look_for_people(luna)
        if not _sees_someone(luna):
            return
    await luna.approach_until(FOLLOW_STOP_HR + 0.05, timeout=6.0)
    if _sees_someone(luna, 1.5):
        await luna.osc.perform("wave")


async def _follow_for_a_while(luna):
    snap = luna.world.snapshot()
    prev_mode, prev_desc = snap["mode"], snap.get("last_action") or snap["mode"]
    luna.world.set_behavior("follow", "tagging along")
    try:
        await asyncio.sleep(random.uniform(30.0, 60.0))
    finally:
        if luna.world.snapshot()["mode"] == "follow":   # nobody changed it meanwhile
            luna.world.set_behavior(prev_mode, prev_desc)


async def _look_for_people(luna):
    direction = random.choice((-1.0, 1.0))
    for _ in range(8):                      # ~ one full turn in steps
        if _sees_someone(luna, 0.5):
            return
        await luna.osc.turn(*turn_size.pulse(turn_size.STEP_DEG * direction, (0.45 * direction, 0.45)))
        await asyncio.sleep(0.5)            # let perception catch up


async def _explore(luna):
    for _ in range(random.randint(2, 4)):
        if await luna.facing_wall():
            await luna.osc.perform(random.choice(("turn_left", "turn_right")))
        else:
            await luna.osc.perform(random.choice(("wander_step", "wander_step", "look_around")))
        await asyncio.sleep(0.4)


async def _chill(luna):
    await luna.osc.perform(random.choice(("cutesy_idle", "stare_smug")))


_SHOW_OFF_BY_MOOD = {   # keyed on words in brain.AIHandler.moods
    "bouncy": ("happy_hop", "dance", "cheer"),
    "dramatic": ("spin", "cheer", "dance"),
    "teasing": ("point", "sassy_react", "stare_smug"),
    "smug": ("stare_smug", "dance", "point"),
}


async def _show_off(luna):
    mood = (getattr(luna.ai, "session_mood", "") or "").lower()
    options = next((v for k, v in _SHOW_OFF_BY_MOOD.items() if k in mood), ("dance", "cheer", "clap"))
    await luna.osc.perform(random.choice(options))


GAME_OFFER_PROMPT = ("[System: It's been quiet. Ask whoever is here if they want to play a quick game with you: "
                     "20 Questions, Would You Rather, or trivia. One short, playful line.]")


def game_offer_prompt() -> str:
    return GAME_OFFER_PROMPT.replace(", or trivia", ", trivia, or rock paper scissors") if rps.enabled() else GAME_OFFER_PROMPT


async def _offer_game(luna):
    """Suggests a game out loud (at most every 10 minutes, see GameManager.may_offer)."""
    now = time.time()
    luna.games.last_offer_ts = now
    luna._will_spoke_ts = now
    initiative.spent(luna, "a game offer", now)     # one of her few unprompted lines this hour
    luna.enqueue_prompt(game_offer_prompt(), ttl=8.0, tag="luna (game offer)", priority=luna.IDLE_PRIORITY)


async def _greet_newcomer(luna):
    await _look_for_people(luna)
    if _sees_someone(luna):
        await luna.approach_until(FOLLOW_STOP_HR, timeout=6.0)
        await luna.osc.perform("wave")


async def _lean(luna, run):
    """The in-avatar animation with its face, once she stands still. Ends with the prank."""
    osc = luna.osc
    while osc._walking():                       # osc.perform plays nothing over moving legs
        await asyncio.sleep(0.05)
    if not lean_stare.available(osc.anims):
        return
    run.leaning(time.time(), osc.anims.map.actions[lean_stare.ACTION].seconds)
    await osc.perform(lean_stare.ACTION)


async def _stare_prank(luna):
    """Walks right up to someone, leans in, stares, steps back (stare_prank.py decides, this moves her)."""
    run = stare_prank.begin(luna)
    if run is None:
        return
    walk = lean = None
    try:
        while not run.over:
            before = run.phase
            phase = run.step(time.time(), stare_prank.look(luna, run, walk is not None and not walk.done()))
            if phase == stare_prank.APPROACH and (walk is None or walk.done()):
                if stare_prank.may_walk(luna, run):
                    walk = asyncio.create_task(luna.approach_until(
                        stare_prank.STOP_HR, timeout=stare_prank.APPROACH_S,
                        near=(stare_prank.NEAR_M, stare_prank.HEAD_M, stare_prank.FRONT)))
            elif phase == stare_prank.STARE and before != phase:
                luna.motion.cancel()            # this is no example of where to stop for her other walks
                lean = asyncio.create_task(_lean(luna, run))
            elif phase == stare_prank.BACK and before != phase:
                await _end_lean(luna, lean)
                stare_prank.step_back(luna, run)
            await asyncio.sleep(0.1)
    finally:
        if not run.over:                        # cancelled by run_skill
            run.abort("someone is talking to her, or she has something to say" if luna._skill_should_stop() else "it was cut short")
        for task in (walk, lean):
            if task is not None and not task.done():
                task.cancel()
        _drop_lean(luna)
        if run.phase == stare_prank.ABORTED:
            stare_prank.step_back(luna, run)
        stare_prank.finish(luna, run)


async def _end_lean(luna, lean):
    if lean is not None and not lean.done():
        lean.cancel()
        await asyncio.gather(lean, return_exceptions=True)
    _drop_lean(luna)


def _drop_lean(luna):
    """The animation and its face off, if they are still on."""
    if luna.osc.anims is not None:
        luna.osc.anims.finish(lean_stare.ACTION)
    if getattr(luna.osc, "face", None) is not None:
        luna.osc.face.drop(lean_stare.ACTION)


SKILLS: dict[str, Skill] = {s.name: s for s in (
    Skill("approach_person", "walk up to the person you can see (or look for one first) and wave", _approach_person, 14.0),
    Skill("follow_for_a_while", "tag along behind whoever is near you for a bit", _follow_for_a_while, 65.0,
          interruptible=False),
    Skill("look_for_people", "turn around looking for someone to hang out with", _look_for_people, 9.0),
    Skill("explore", "wander a few steps around the world, avoiding walls", _explore, 12.0),
    Skill("chill", "stay where you are, relaxed, keeping eye contact", _chill, 4.0, moves=False),
    Skill("show_off", "do a little dance, cheer or emote that fits your mood", _show_off, 7.0, moves=False),
    Skill("offer_game", "ask whoever is here if they want to play a quick game with you", _offer_game, 3.0,
          moves=False),
    Skill(stare_prank.GOAL, "walk right up to someone, lean in and stare at their face for a few seconds without a word, "
          "as a joke", _stare_prank, 24.0, silent=True),
    Skill("greet_newcomer", "find the player who just joined, walk over and wave", _greet_newcomer, 16.0),
)}


ENGAGED_TALK_S = 120.0   # someone talked to her this recently: she's still in a conversation
IN_VIEW_S = 3.0          # YOLO saw a person this recently: someone is right in front of her
WITH_SOMEONE_M = 2.5     # a head this close by her head sensors: she is with someone
WALK_UP = ("approach_person", "follow_for_a_while", "greet_newcomer")   # goals that walk her at people


def stay_engaged_enabled() -> bool:
    """VRCHAT_STAY_ENGAGED=false: her will may wander off mid-conversation again (old behaviour)."""
    return env_flag("VRCHAT_STAY_ENGAGED")


def engaged_skills(names: list[str], seen_ago_s: float, talked_ago_s: float, near_m: float | None = None) -> list[str]:
    """
    Drops goals that turn her away from someone she's hanging out with: no wandering off while a
    person is in view or talked in the last 2 minutes, and no 'looking for people' with one in front of her.
    She does not start walking up to / tagging along behind people either (WALK_UP) while she is in
    a conversation or someone's head is within reach of her head sensors (`near_m`, metres; None =
    nobody / no sensors): she is with them already, and those walks took her into and past them.
    """
    in_view = seen_ago_s < IN_VIEW_S
    talking = talked_ago_s < ENGAGED_TALK_S
    with_someone = near_m is not None and near_m <= WITH_SOMEONE_M
    out = list(names)
    if in_view or talking or with_someone:
        out = [n for n in out if n != "explore"]
    if in_view or with_someone:
        out = [n for n in out if n != "look_for_people"]
    if talking or with_someone:
        out = [n for n in out if n not in WALK_UP]
    return out


async def run_skill(luna, name: str, should_stop: Callable[[], bool]) -> str:
    """Runs a skill with its time limit; interruptible ones are cancelled as soon as `should_stop()`.
    Returns 'done', 'interrupted', 'timeout' or 'error'."""
    skill = SKILLS[name]
    task = asyncio.create_task(skill.run(luna))
    deadline = time.monotonic() + skill.timeout
    result = "done"
    try:
        while not task.done():
            if skill.interruptible and should_stop():
                result = "interrupted"
                break
            if time.monotonic() > deadline:
                result = "timeout"
                break
            await asyncio.sleep(0.1)
        if task.done():
            if task.exception() is not None:
                result = "error"
            return result
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return result
    finally:
        luna.osc.stop_drive()
