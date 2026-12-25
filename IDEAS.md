# Ideas

A parking lot for ideas about Luna. Drop anything here, even half-baked. Move an idea between sections as it matures, and record what happened to it so we don't re-debate it later.

**How to add one:** copy the template below into the right section. Keep it short. The *why* matters more than the *how*.

```markdown
### <Short title>
- **Added:** YYYY-MM-DD
- **Area:** brain / memory / voice / vision / VRChat / studio / stream / tooling
- **Why:** what problem it solves or what it would make better
- **Notes:** rough approach, links, open questions
```

---

## 🔥 Next up
Ideas we actually want to do soon.

### Live-test and tune group mode
- **Added:** 2026-12-12
- **Area:** VRChat
- **Why:** group handling (crowd rules, group gaze, voice fingerprints) is built and passes offline tests, but has not been tried with real people yet.
- **Notes:** after a session with 2+ friends, read `data/logs/` for:
  - `[voice-id]` lines: scores for the same person should sit well above `VRCHAT_VOICE_MATCH` (0.55) and different people below `VRCHAT_VOICE_NEW` (0.35). Only tested on synthetic voices so far.
  - `[world-ears] (reason: "...")` lines: was anything said to her dropped, or side talk answered?
  - `balance` values in the `[voice-id]` lines against where the speaker stood: if left/right is reliable, use it to bind voices to nametags and to aim her eyes at an unnamed speaker.
  - Still open: VRChat's blue nametag glow while someone talks could confirm the speaker by sight (needs one screenshot of a talking player to get the colour).

---

## 💡 Inbox
New ideas that haven't been sorted yet. Dump them here first.

_(empty)_

---

## 🧊 Someday / maybe
Good ideas that aren't a priority right now. Saved for the future.

### Custom idle pose and extra emotes in Unity
- **Added:** 2026-12-03
- **Area:** VRChat
- **Why:** a custom resting pose and more emote clips than VRChat's built-in 8, which matters most in Desktop mode
- **Notes:** needs the avatar's source files (.unitypackage). Use VRChat Creator Companion to set up Unity and the SDK, add clips to the Action/FX layer, then re-upload. Canned clips play the same every time, so VR-mode hugs and gestures stay better. New clips can be hooked up through her avatar file, `platforms/vrchat/avatars/<avatar id>.json`. From the "AI VTuber Setup Guide" artifact.

### Hip and chest trackers through VRChat's OSC tracker input
- **Added:** 2026-12-24
- **Area:** VRChat
- **Why:** her spine, hips and legs are guessed by VRChat from head and hands only; real hip and chest targets would let her lean, sit and shift weight with her whole body
- **Notes:** VRChat accepts up to 8 OSC trackers (`/tracking/trackers/<n>/position` and `/rotation`: hip, chest, feet, knees, elbows). Needs a calibration step in VRChat. Leg tracking through the driver was removed on 14 Dec as unused, so decide this separately. Send only to Luna's port (9002).

---

## ✅ Done
Ideas that shipped. Add the commit or PR.

- **Avatar auto-discovery** from VRChat's OSC avatar .json: only sends parameters she has, reloads on avatar swap
- **Desktop "light mode"**: `start_vrchat_desktop.bat`, automatic fallback when SteamVR can't start (the old avatar's built-in emotes went away with it)
- **Cheaper vision**: background looks skip the cloud when the view hasn't changed

- **Moves like a person** (2026-12-24): gestures wind up, overshoot and settle and never repeat exactly; idle weight shifts, glances and fidgets; hand strokes on stressed words; irregular nods. Off: `VRCHAT_NATURAL_MOTION=false` — `natural_motion.py`, `c0a4785`, `72924fd`, `7d312ba`
- **Calm in a crowd** (2026-12-12, not committed yet): with 2+ other players she answers what is said to her and only listens to the rest, remembers the room talk for her next reply, waits for a longer gap, keeps group replies to one sentence — `crowd.py`
- **Knows where to look in a group** (2026-12-12): gaze priorities, minimum hold, listening glances, ignores far-away avatars — `group_gaze.py`
- **Tells voices apart** (2026-12-12): voice fingerprints give group lines a name or a stable "voice A" label — `voices.py`
- **Full-body tracking support** (off by default), calibrate command, leg moves — `8ed5866`
- **Body awareness** (stuck / seated / falling) and voice mini-games — `623e6be`
- **Fluid walk, reaching hands, seven new body moves** — `a4bb4a7`
- **Turns to and locks onto whoever is talking** — `f4737a2`

---

## 🗑️ Dropped
Ideas we decided against. Say why so we don't revisit them by accident.

_(empty)_
