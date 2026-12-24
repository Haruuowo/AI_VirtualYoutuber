# Luna: natural, human-like movement (design)

Approved in chat on 24 Dec 2026 ("lets do it"). Branch: `luna-natural-movement`, cut from `luna-phases-0-3`.

## Why

In VR mode Luna reads as a robot cycling through poses. The goal is that she reads as a person hanging
out with you. The user also wants to try Unity and see what it can add.

## How she moves today

- VR mode: Python streams three points at 60 Hz (head, left hand, right hand) to the SteamVR driver
  (`platforms/vrchat/vr_tracker.py`). VRChat guesses the spine, elbows, hips and legs.
- Each `[action:x]` is a hand-written target pose with a sine wobble. Every channel glides to its target
  with the same first-order smoothing, so moves start abruptly, never overshoot and never settle.
- Arms mirror each other. Idle is one continuous sway. Talking moves both hands the whole time.
  Listening nods at a fixed rhythm.
- Desktop mode has no pose stream: only walking, turning and VRChat's stock emotes.

## Goals

1. Gestures have a wind-up, a small overshoot and a settle; the head leads, the hands follow, and the
   two hands do not arrive together.
2. No gesture plays exactly the same way twice.
3. Idle looks alive: weight shifts, changes of resting arm pose, short glances away, occasional fidgets,
   all at irregular times.
4. While talking, hand strokes land on stressed syllables and rest in between.
5. Listening nods come in irregular small clusters.
6. One switch, `VRCHAT_NATURAL_MOTION` (default on). Off gives today's motion exactly.
7. A throwaway Unity trial that shows whether real motion-capture clips beat the hand-written motion.

## Not goals

- Desktop mode. It has no pose stream, so none of this applies there.
- Hip, chest or leg trackers. Leg tracking was removed on 14 Dec as unused. VRChat's OSC tracker input
  could bring hips and chest back later; it needs a calibration step and is a separate decision.
- New `[action:x]` tags. The brain's action list does not change.
- Editing the avatar in Unity. That needs the avatar's project files and only helps Desktop mode.

## What would make this a failure

- She loses eye contact or starts turning on the spot again. Glances stay under 15 degrees and never
  run while she is listening or mid-gesture.
- Fidgets or glances fire while she is talking to someone, walking, hugging or being touched.
- The off switch does not restore today's motion.

## Constraints

- New logic goes in its own module with an offline test suite; `vr_tracker.py` only calls it.
- Pure and deterministic under test: time and the random source are passed in.
- No extra processes at runtime. The laptop already runs two VRChats, SteamVR and her voice.
- Never touch the user's own VRChat (profile 0, OSC 9000).

## Approaches considered

| Approach | Trade-off | Decision |
| --- | --- | --- |
| Humanise the hand-written motion in Python | No installs, testable offline, keeps every existing action. Still authored, not captured. | **Part 1** |
| Unity prepares motion-capture clips ahead of time; Python plays them | Real human motion for gestures and idles. Needs Unity installed and clips sourced. Nothing extra runs while she is live. | **Part 2, as a trial** |
| Unity runs live as her motion engine | Most literal "connect Unity". A third heavy program on one laptop, and two senders competing for her body. | Not chosen |
| Custom idle and emotes baked into the avatar | Only way to improve Desktop mode. Needs the avatar's Unity files; clips play the same every time. | Later, if the files exist |
| Hip and chest trackers through VRChat's OSC tracker input | Biggest structural gain (real weight shift and leaning). Needs calibration; was removed once as over-engineering. | Later |

## Part 1: design

New module `platforms/vrchat/natural_motion.py`, used by `VirtualVRPoseController` when
`VRCHAT_NATURAL_MOTION` is on.

- **Springs instead of one-speed gliding.** Each of the 18 pose channels follows its target with a
  slightly under-damped spring (position and velocity state). Head channels are stiffer than hand
  channels, vertical is a little stiffer than horizontal (hands travel in arcs), and the two hands get
  slightly different stiffness per gesture so one arrives first.
- **Wind-up.** For the first moments after a new action starts, the target is pushed a few percent the
  opposite way before the move.
- **Variation per gesture.** Each trigger draws a size scale, a lead hand and small hand offsets.
- **Idle life.** A scheduler that, only when she is idle, not speaking, not walking and not listening,
  produces: a weight shift every 5 to 14 s, a change of resting arm pose every 20 to 50 s, a short
  glance away every 6 to 14 s, and a fidget (touch cheek, fix hair, look at her hand, stretch, roll her
  neck) every 25 to 70 s.
- **Talking strokes.** The speech loudness curve that already drives her nods is scanned for peaks when
  an utterance starts. Each peak gets one hand stroke timed to land on it; between phrases her hands
  rest. One lead hand per utterance.
- **Listening nods.** Clusters of one to three nods at irregular gaps instead of a steady beat.

Left to the builder: the exact spring constants, ranges and fidget keyframes, tuned so the existing
body, gaze, walk and emotion suites still hold with the feature on.

## Part 2: Unity trial (throwaway)

1. With the user's go-ahead, install Unity Hub and one editor version (the one VRChat's tools use, so
   the install is reusable). The user signs in to Unity themself.
2. In Unity, put two motion-capture clips (a wave and a standing idle) on a humanoid figure and export
   the head and hand paths to a small data file.
3. Luna plays those files through the same pose stream, behind a trial switch, next to the Part 1
   versions.
4. The user compares them in VRChat. If the clips clearly win, a clip library becomes its own design.
   If not, the trial code is deleted.

If installing Unity turns out to be a problem, the same export can be done from open motion-capture
files without Unity; that is the fallback, not the plan.

## Checking it

- Offline: new `tests/test_vrchat_natural_motion.py`; all existing suites stay green.
- Off switch: with `VRCHAT_NATURAL_MOTION=false` the streamed poses match the current code for a fixed
  time sequence.
- Live: only the user can judge the look. Type `restart`, watch her idle, talk, listen and gesture.
