# Natural Movement Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In VR mode Luna's head and hands move like a person's (springy gestures, a living idle, hand strokes on stressed syllables, irregular nods), behind one off switch.

**Architecture:** A new pure module, `platforms/vrchat/natural_motion.py`, holds all the new logic (springs, variation, idle scheduler, nods, speech beats). `VirtualVRPoseController` in `platforms/vrchat/vr_tracker.py` calls it at five points inside `_compute_poses` when the switch is on; with the switch off the old code path runs untouched.

**Tech Stack:** Python 3 standard library only (`math`, `random`, `dataclasses`). Tests are standalone scripts (module-level `assert` + `print("... OK")`), run one at a time or through `python tests/run_vrchat_tests.py`. No pytest.

**Spec:** `docs/superpowers/specs/2026-12-24-natural-movement-design.md`. This plan covers Part 1. Part 2 (the Unity trial) is a throwaway spike that starts only after the user agrees to install Unity; see the last section.

## Global Constraints

- Switch: `VRCHAT_NATURAL_MOTION`, read with `env_flag` from `platforms/vrchat/flags.py`, default **on**. Off gives today's motion exactly (Task 1's golden test).
- Glances stay under 15 degrees (`MAX_GLANCE_DEG = 14.0`).
- Idle life (weight shifts, rest poses, glances, fidgets) runs only when she is idle, not speaking, not walking, not listening, not thinking. It never runs mid-gesture (which covers hugs and touch reactions).
- All new logic is pure: time and the random source are arguments. No `time.monotonic()` and no module-level `random` calls in `natural_motion.py`.
- Channel order everywhere is that of `_smooth_state`: `h_x, h_y, h_z, h_pitch, h_yaw, h_roll, l_x, l_y, l_z, l_pitch, l_yaw, l_roll, r_x, r_y, r_z, r_pitch, r_yaw, r_roll` (18 values). `_smooth_state` stays the list every other reader uses (`head_extra`, `head_yaw`).
- No new `[action:x]` tags; `VALID_ACTIONS` is unchanged. No new processes, no network, nothing sent to OSC port 9000.
- Existing suites stay green with the switch on. If one assertion measures the old filter's exact numbers and cannot hold with springs, build that one controller with `natural=False` and put the natural-mode equivalent in the new suite.
- Edits to existing files keep their CRLF line endings. Commit subjects: `Luna VRChat: <what she can now do>`, with the trailer `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`. Stage files by explicit path. Do not push.

## Review Focus

1. **A stalled frame loop** (the 60 Hz thread pauses for seconds, or the wrong-account guard pauses and resumes it): the pose stays finite, inside sane bounds, and does not snap. Test in Task 2.
2. **Eye contact over a long idle** (the spinning regression): with a person held at a fixed bearing and the gaze loop running through two minutes of glances, shifts and fidgets, her head never drifts off them and returns after every glance. Test in Task 3.
3. **A gesture triggered during a fidget or another gesture's wind-up** (touch reactions arrive at any time): the fidget ends at once with nothing stacked on the new gesture; the wind-up restarts from where the hands are. Tests in Tasks 2 and 3.
4. **Speech with a silent, flat or very short loudness curve**: no beats, no error, hands rest; with no curve at all the old talking overlay runs. Test in Task 4.
5. **Long busy stretches and long uptime**: after ten minutes of talking, idle events do not burst out all at once; with `t` in the millions of seconds the scheduler still fires. Test in Task 3.

---

### Task 1: The off switch and a baseline of today's motion

**Files:**
- Create: `platforms/vrchat/natural_motion.py`
- Modify: `platforms/vrchat/vr_tracker.py` (constructor only), `.env.example`, `tests/test_vrchat_flags.py`
- Test: `tests/test_vrchat_natural_motion.py`

**Interfaces:**
- Produces: `natural_motion.enabled() -> bool`; `VirtualVRPoseController(host="127.0.0.1", port=27015, natural: bool | None = None, rng: random.Random | None = None)` with attributes `self.natural: bool` (`enabled()` when `None`) and `self._rng: random.Random`.
- Produces for later tests: `scripted(vr) -> dict[int, list[float]]` in the test file.

- [ ] **Step 1: Capture the baseline from the unmodified code.** Write this helper at the top of the new test file and run it once against the current `vr_tracker.py` to print the rows; paste them into the file as `GOLDEN = {...}`.

```python
T0 = 500.0
SAMPLE = (59, 150, 300, 420, 500, 600, 719)

def scripted(vr):
    vr.eye_height, rows = 1.57, {}
    for k in range(720):
        t = T0 + k / 60.0
        if k == 60:  vr.set_gaze_target(0.4, -0.2)
        if k == 120: vr.current_action, vr.action_started, vr.action_until = "wave", t, t + 2.0
        if k == 270: vr.set_locomotion(forward=0.8, turn=0.3)
        if k == 390: vr.reset_locomotion(); vr.set_listening(True)
        if k == 480: vr.set_listening(False); vr.set_thinking(True); vr.think_side = 1.0
        if k == 540: vr.set_thinking(False); vr.set_emotion("excited"); vr.speaking = True
        if k == 660: vr.speaking = False; vr.current_action, vr.action_started, vr.action_until = "hug", t, t + 3.0
        out = vr._compute_poses(t)
        if k in SAMPLE:
            rows[k] = [round(x, 5) for x in out]
    return rows
```

- [ ] **Step 2: Write the failing tests.**

```python
os.environ.pop("VRCHAT_NATURAL_MOTION", None)
assert nm.enabled() is True
os.environ["VRCHAT_NATURAL_MOTION"] = "false"
assert nm.enabled() is False and VirtualVRPoseController().natural is False
os.environ.pop("VRCHAT_NATURAL_MOTION")
assert VirtualVRPoseController().natural is True
got = scripted(VirtualVRPoseController(natural=False))
assert all(abs(a - b) < 1e-4 for k in SAMPLE for a, b in zip(got[k], GOLDEN[k])), "off switch = today's motion"
print("off switch OK")
```

Also add `"VRCHAT_NATURAL_MOTION": natural_motion.enabled` to the switch table in `tests/test_vrchat_flags.py`.

- [ ] **Step 3: Run** `python tests/test_vrchat_natural_motion.py`. Expected: fails on the import of `natural_motion`.
- [ ] **Step 4: Implement** `enabled()` (module docstring says what the feature is and that `VRCHAT_NATURAL_MOTION=false` turns it off) and the two constructor parameters. `natural=True` changes nothing yet. Add to `.env.example`: `# VRCHAT_NATURAL_MOTION=false   # back to the old one-speed poses (VR mode)`.
- [ ] **Step 5: Run** `python tests/test_vrchat_natural_motion.py` and `python tests/run_vrchat_tests.py`. Expected: `off switch OK`; every suite passes (35 suites).
- [ ] **Step 6: Commit** `Luna VRChat: has an off switch for her new movement` (no visible change yet).

---

### Task 2: Springs, wind-up and a different performance each time

**Files:**
- Modify: `platforms/vrchat/natural_motion.py`, `platforms/vrchat/vr_tracker.py`
- Test: `tests/test_vrchat_natural_motion.py`

**Interfaces:**
- Consumes: `self.natural`, `self._rng` (Task 1).
- Produces:
  - `class SpringBank`: `reset() -> None`; `set_lead_hand(lead: int) -> None` (`-1` left leads, `+1` right leads, `0` neither; the other hand's stiffness is multiplied by `0.86`); `step(state: list[float], target: list[float], dt: float) -> None` (in place).
  - `@dataclass(frozen=True) class Variation`: `size: float`, `lead: int`, `l_offset: tuple[float, float, float]`, `r_offset: tuple[float, float, float]`.
  - `draw_variation(rng: random.Random) -> Variation`: size uniform in `[0.92, 1.08]`, lead in `(-1, 1)`, each offset axis uniform in `[-0.015, 0.015]` metres.
  - `wind_up(start: list[float], goal: list[float], elapsed: float) -> list[float]`.
  - Constants: `WINDUP_S = 0.14`, `WINDUP_BACK = 0.07`, `WINDUP_MIN_TRAVEL = 0.12`, `REACH_ACTIONS = ("point", "stick", "boop", "high_five", "hug")`, `HEIGHT_ACTIONS = ("crouch", "sit_floor")`.

Spring per channel, semi-implicit Euler: `v += (w*w*(target - x) - 2*z*w*v) * h; x += v * h`, with `dt` clamped to `0.1` and split into sub-steps `h <= 1/120`. Starting values (`w` in rad/s, `z` damping ratio), to be tuned so the existing suites hold:

| Channels | w | z |
| --- | --- | --- |
| head position | 9.0 | 0.85 |
| head rotation | 11.0 | 0.80 |
| hand x, z | 10.0 | 0.68 |
| hand y | 11.5 | 0.68 |
| hand rotation | 10.0 | 0.75 |

`wind_up`: for each hand, when `elapsed < WINDUP_S` and that hand's straight-line travel from `start` to `goal` exceeds `WINDUP_MIN_TRAVEL`, its three position channels become `start + (goal - start) * -WINDUP_BACK`; every other channel is `goal`.

- [ ] **Step 1: Write the failing tests.**

```python
bank, s = nm.SpringBank(), [0.0] * 18
tgt = [0.0] * 18; tgt[13] = 0.5                         # right hand y jumps 50 cm
ys = []
for _ in range(120):
    bank.step(s, tgt, 1 / 60); ys.append(s[13])
assert ys[2] - ys[1] > ys[1] - ys[0] > 0, "eases in: speeds up at the start"
assert 0.505 < max(ys) < 0.55 and abs(ys[-1] - 0.5) < 0.004, "small overshoot, then settles"
head = []; bank2, s2 = nm.SpringBank(), [0.0] * 18; t2 = [0.0] * 18; t2[4] = 20.0; t2[13] = 0.5
for _ in range(20):
    bank2.step(s2, t2, 1 / 60); head.append((s2[4] / 20.0, s2[13] / 0.5))
assert head[9][0] > head[9][1], "head leads the hands"
bank3, s3 = nm.SpringBank(), [0.0] * 18; bank3.set_lead_hand(1); t3 = [0.0] * 18; t3[7] = t3[13] = 0.5
for _ in range(12): bank3.step(s3, t3, 1 / 60)
assert s3[13] > s3[7] + 0.01, "the lead hand arrives first"
# Review Focus 1: a stalled loop
bank.step(s, tgt, 3.0); bank.step(s, [9.9] * 18, 0.5)
assert all(math.isfinite(x) and abs(x) < 12 for x in s)
v = [nm.draw_variation(random.Random(i)) for i in range(50)]
assert len({x.size for x in v}) > 40 and all(0.92 <= x.size <= 1.08 and x.lead in (-1, 1) for x in v)
start = [0.0] * 18; goal = [0.0] * 18; goal[13] = 0.5; goal[7] = 0.05
w = nm.wind_up(start, goal, 0.05)
assert abs(w[13] + 0.035) < 1e-9 and w[7] == 0.05 and nm.wind_up(start, goal, 0.2) == goal
```

Controller-level, with `natural=True, rng=random.Random(1)` and the action set by hand as in `scripted`:

```python
def run_action(seed, act="wave", frames=150):       # returns rows of _smooth_state
    ...
a, b = run_action(1), run_action(2)
assert max(abs(x - y) for x, y in zip(a[60], b[60])) > 0.005, "no two waves are the same"
assert a[4][13] < a[0][13], "hand dips back before it rises (wind-up)"
c = run_action(1, act="high_five"); d = run_action(2, act="high_five")
assert max(abs(c[90][i] - d[90][i]) for i in (12, 13, 14)) < 0.02, "reaches still aim at the person"
# Review Focus 3: a second gesture 0.05 s into the first restarts the wind-up from where the hands are
```

- [ ] **Step 2: Run** the suite. Expected: fails with `AttributeError: SpringBank`.
- [ ] **Step 3: Implement** the three pieces in `natural_motion.py`.
- [ ] **Step 4: Wire into `vr_tracker.py`** (only when `self.natural`):
  - `trigger_pose` draws `self._variation = draw_variation(self._rng)`, calls `set_lead_hand(self._variation.lead)` and clears `self._windup_start`.
  - In `_compute_poses`, keep a copy of the idle base hand targets before the action branch. After the branch, for actions not in `REACH_ACTIONS` or `HEIGHT_ACTIONS`, hand position targets become `base + (target - base) * size + offset`. When the action ends, `set_lead_hand(0)`.
  - The first frame of a new action snapshots `_smooth_state` as `_windup_start`; `wind_up` is applied to the target (in the same coordinate frame as `_smooth_state`, i.e. after the eye-height shift).
  - Replace the exponential blend with `self._springs.step(self._smooth_state, target, dt_frame)`.
- [ ] **Step 5: Run** the new suite and `python tests/run_vrchat_tests.py`. Tune the table until the body, gaze, walk and emotion suites pass with the switch on (see Global Constraints for the fallback). Expected: all suites pass; `off switch OK` still prints.
- [ ] **Step 6: Commit** `Luna VRChat: gestures wind up, overshoot and settle, and no two are the same`.

---

### Task 3: A living idle and irregular listening nods

**Files:**
- Modify: `platforms/vrchat/natural_motion.py`, `platforms/vrchat/vr_tracker.py`
- Test: `tests/test_vrchat_natural_motion.py`

**Interfaces:**
- Consumes: springs from Task 2 (idle deltas are targets; the springs do the easing).
- Produces:
  - `class IdleLife`: `__init__(rng: random.Random)`; `update(t: float, calm: bool) -> list[float]` (18 additive deltas in the authored pose coordinates; all zeros when not calm); `fidget: str | None`; `rest_pose: str`.
  - `class ListenNods`: `__init__(rng)`; `value(t: float, listening: bool) -> float` in `[0, 1]`.
  - Constants: `MAX_GLANCE_DEG = 14.0`, `RESUME_QUIET_S = 2.5`, `FIDGETS = ("touch_cheek", "fix_hair", "look_at_hand", "stretch", "neck_roll")`, `REST_POSES = ("sides", "hand_on_hip", "hands_front", "hands_behind")`.

Schedule (each timer redrawn from the same `rng` after it fires):

| Event | Gap | What it adds |
| --- | --- | --- |
| weight shift | 5 to 14 s | head x `±0.018..0.040` m (usually the other side), head z `±0.012`, head roll `x * 55` deg, both hands follow `x * 0.6` |
| rest pose | 20 to 50 s | weights sides 0.40, hand_on_hip 0.25, hands_front 0.20, hands_behind 0.15 |
| glance | 6 to 14 s, lasting 0.45 to 1.3 s | head yaw `±7..14` deg, head pitch `-4..5` deg |
| fidget | 25 to 70 s, lasting 1.8 to 3.2 s | keyframed hand and head deltas with a smooth in and out |

Rest pose hand positions (authored coordinates; default hands are `(∓0.23, 1.19, -0.16)`): hand_on_hip one side `(±0.24, 1.16, -0.06)`; hands_front `(∓0.05, 1.10, -0.22)`; hands_behind `(∓0.08, 1.12, 0.08)`. Fidget peaks: touch_cheek one hand `(±0.10, 1.56, -0.16)`, head roll 6 toward it; fix_hair one hand `(±0.16, 1.70, -0.06)` with a 2 cm stroke, head roll 5 away; look_at_hand one hand `(±0.10, 1.38, -0.30)`, head pitch -12, yaw 6 toward it; stretch both hands `(∓0.30, 1.86, -0.10)`, head pitch 8; neck_roll head roll -12 then +12.

Fidgets are drawn from a shuffled bag (each of the five once before any repeats), a rest pose change never picks the current pose, and a glance does not start during a fidget.

Rules: no glance or fidget starts within `RESUME_QUIET_S` of `calm` becoming true; when `calm` turns false the running fidget and glance are dropped at once (deltas go to zero, rest pose kept for later); a busy stretch pushes every timer to at least `RESUME_QUIET_S` after it ends, so nothing queues up. The first weight shift is at least 5 s after construction, the first glance 6 s, the first fidget 25 s.

Nods: first cluster 0.4 to 1.2 s after listening starts, later gaps 1.6 to 4.5 s; 1, 2 or 3 nods (weights 0.45, 0.40, 0.15); each nod a 0.42 s `sin²` pulse with height 0.6 to 1.0, later nods in a cluster times 0.7.

- [ ] **Step 1: Write the failing tests.**

```python
life = nm.IdleLife(random.Random(3))
seen_f, seen_r, glances, t = set(), set(), 0, 1000.0
prev_yaw = 0.0
for k in range(60 * 600):                                   # ten calm minutes
    d = life.update(t + k / 60, calm=True)
    assert len(d) == 18 and abs(d[4]) <= nm.MAX_GLANCE_DEG and abs(d[0]) <= 0.041
    seen_f.add(life.fidget); seen_r.add(life.rest_pose)
    glances += (prev_yaw == 0.0 and d[4] != 0.0); prev_yaw = d[4]
assert seen_f >= set(nm.FIDGETS) and seen_r >= set(nm.REST_POSES)
assert 30 <= glances <= 110, glances                       # every 6 to 14 s
assert life.update(t + 700, calm=False) == [0.0] * 18 and life.fidget is None
# Review Focus 5: ten busy minutes, then calm: nothing for 2.5 s, then no burst
busy = nm.IdleLife(random.Random(4))
for k in range(600): busy.update(5000.0 + k, calm=False)
for k in range(149):                                        # 2.5 s
    d = busy.update(5600.0 + k / 60, calm=True)
    assert d[4] == 0.0 and busy.fidget is None, "nothing starts right after a busy stretch"
far = nm.IdleLife(random.Random(5))                         # t in the millions
assert any(far.update(3.0e6 + k / 60, True)[0] != 0.0 for k in range(60 * 20))
nods = nm.ListenNods(random.Random(6))
vals = [nods.value(10 + k / 60, True) for k in range(60 * 30)]
starts = [k for k in range(1, len(vals)) if vals[k - 1] == 0.0 < vals[k]]
gaps = [b - a for a, b in zip(starts, starts[1:])]
assert max(vals) <= 1.0 and len(starts) >= 8 and max(gaps) - min(gaps) > 30, "nods are not a metronome"
assert nods.value(50.0, False) == 0.0
```

Controller-level (Review Focus 2 and 3), reusing the closed loop from `tests/test_vrchat_gaze.py` (person fixed at `PERSON_YAW`, `nudge_gaze(..., head_extra=vr.head_extra())` every 6th frame):

```python
# 120 simulated idle seconds with natural=True: head yaw never more than MAX_GLANCE_DEG + 4 from the person,
# and within 3 deg of them 1.5 s after each glance ends
# trigger "wave" while life.fidget is not None: next frame life.fidget is None, and the wave's right-hand
# height at 1.0 s is within 0.03 of a wave triggered from plain idle with the same seed
# idle deltas are zero while speaking, while walking (set_locomotion(forward=0.8)), while listening, while thinking
```

- [ ] **Step 2: Run** the suite. Expected: fails with `AttributeError: IdleLife`.
- [ ] **Step 3: Implement** `IdleLife` and `ListenNods`.
- [ ] **Step 4: Wire into `vr_tracker.py`** (only when `self.natural`): after the idle base pose and before the action branch, add `self._idle.update(t, calm)` where `calm = act == "idle" and not self.speaking and not self.listening and not self.thinking and self._walk_amp < 0.03`; replace the fixed-rate nod with `self._nods.value(t, self.listening and not self.speaking)`.
- [ ] **Step 5: Run** the new suite and `python tests/run_vrchat_tests.py`. Expected: all pass.
- [ ] **Step 6: Commit** `Luna VRChat: shifts her weight, glances away and fidgets when idle, and nods like a listener`.

---

### Task 4: Hand strokes on stressed syllables

**Files:**
- Modify: `platforms/vrchat/natural_motion.py`, `platforms/vrchat/vr_tracker.py`
- Test: `tests/test_vrchat_natural_motion.py`

**Interfaces:**
- Consumes: `self._speech_env`, `self._speech_start_ts`, `self._speech_fps` (already in the controller).
- Produces:
  - `@dataclass(frozen=True) class Beat`: `t: float` (seconds from the start of the audio), `strength: float`.
  - `plan_beats(env: Sequence[float], fps: float) -> list[Beat]`: a beat at each local maximum with value `>= 0.55`, at least `0.38` s after the previous beat, and at least `0.18` above the lowest value in the `0.25` s before it.
  - `stroke(beats: list[Beat], t_rel: float) -> float`: for the beat nearest in time, rises smoothly from 0 at `beat.t - 0.16` to `strength` at `beat.t`, then falls smoothly to 0 by `beat.t + 0.32`; 0 elsewhere.
  - `pick_lead(rng: random.Random) -> int`: `+1` right (0.55), `-1` left (0.20), `0` both (0.25).

Talking pose when beats exist: resting talk hands `l = (-0.22, 1.22, -0.22)`, `r = (0.22, 1.24, -0.22)`. With `s = stroke(...) * emo_gain`: the lead hand moves `+0.16*s` up, `0.10*s` forward and `0.07*s` outward; the other hand 35% of that (both hands 100% when lead is 0); head pitch `-5*s`. The existing loudness-driven head motion stays at half strength. When the loudness has been under `0.12` for `0.4` s the hands return to the idle hand position.

- [ ] **Step 1: Write the failing tests.**

```python
fps = 60.0
env = [0.05] * 240
for centre in (30, 75, 150):                                # three stressed syllables
    for i in range(-6, 7): env[centre + i] = max(env[centre + i], 0.95 - abs(i) * 0.1)
beats = nm.plan_beats(env, fps)
assert [round(b.t * fps) for b in beats] == [30, 75, 150]
assert nm.stroke(beats, 30 / fps) > 0.9 and nm.stroke(beats, 110 / fps) == 0.0
assert 0.0 < nm.stroke(beats, (30 - 5) / fps) < nm.stroke(beats, 30 / fps), "the hand is already moving before the beat"
# Review Focus 4
assert nm.plan_beats([], fps) == [] and nm.plan_beats([0.0] * 300, fps) == []
assert nm.plan_beats([0.8] * 300, fps) == [] and nm.plan_beats([0.9] * 5, fps) == []
leads = [nm.pick_lead(random.Random(i)) for i in range(400)]
assert leads.count(1) > leads.count(0) > leads.count(-1) > 0
```

Controller-level with `natural=True`: feed the same three-peak curve through `vr._speech_env` (set `_speech_start_ts` to the simulated start and pass matching `t`):

```python
# the lead hand's height peaks within 0.12 s of each beat and is lower between beats than at them
# between frames 100 and 130 (a pause) both hands are within 0.04 of the resting talk height
# excited (emo_gain 1.45) lifts higher at the beat than sad (0.55)
# speaking with no curve (vr._speech_env = []) gives the same pose as natural=False for the overlay channels' targets
```

- [ ] **Step 2: Run** the suite. Expected: fails with `AttributeError: plan_beats`.
- [ ] **Step 3: Implement** the three functions.
- [ ] **Step 4: Wire into `vr_tracker.py`** (only when `self.natural`): `set_speech_envelope` stores `self._beats = plan_beats(...)` and `self._talk_lead = pick_lead(self._rng)`; `set_speaking(False)` clears them; the talking overlay uses the pose above when `self._beats` is non-empty and the old overlay otherwise.
- [ ] **Step 5: Run** the new suite and `python tests/run_vrchat_tests.py`. Expected: all pass.
- [ ] **Step 6: Commit** `Luna VRChat: her hands land on the words she stresses and rest in between`.

---

### Task 5: Docs and the hand-over for a live look

**Files:**
- Modify: `docs/ARCHITECTURE.md` (one row in the VRChat module table), `.agents/skills/luna-vrchat/SKILL.md` (one line under the body section), `IDEAS.md` (move the idea to Done with the commits; add "hip and chest trackers through VRChat's OSC tracker input" to Someday)

- [ ] **Step 1:** Make the three edits.
- [ ] **Step 2: Run** `python -m py_compile platforms/vrchat/natural_motion.py platforms/vrchat/vr_tracker.py` and `python tests/run_vrchat_tests.py`. Expected: no output from the first; all suites pass.
- [ ] **Step 3: Commit** `Luna VRChat: docs describe her natural movement and how to turn it off`.
- [ ] **Step 4: Tell the user** what to look at after `restart` in VR mode: stand in front of her for two minutes (idle), talk to her (nods, then strokes while she answers), ask for a wave twice (not identical), and confirm she never turns away or loses them. Name the off switch.

---

## After this plan: the Unity trial (spike, not planned in detail)

Starts only when the user says yes to installing Unity. Before asking, state the installer's file name, source and size. The user signs in to Unity themself. The trial exports a wave and a standing idle as head and hand paths, plays them through the same pose stream behind a trial switch, and is deleted or redesigned after the user has compared them with Part 1.
