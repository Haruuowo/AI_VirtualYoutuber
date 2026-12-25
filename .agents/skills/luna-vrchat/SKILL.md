---
name: luna-vrchat
description: >-
  Runbook and architecture guide for developing, debugging, testing, and
  launching Luna (AI Virtual YouTuber) in VRChat 6-DOF SteamVR mode, tuning her
  Gawr Gura RVC v2 voice, managing her Vedal & Neuro-sama persona/datasets, and
  building the custom OpenVR driver (`driver_luna.dll`). Use whenever working on
  Luna's VRChat agent, voice pipeline, 6-DOF body/gaze tracking, or relaunching
  her in VRChat.
---

# Luna AI Virtual YouTuber (VRChat 6-DOF Runbook)

## Dual-Account VRChat Setup (Single Laptop)

- **Main User (`DumAlcoholicPa3`)**: `--profile=0 --no-vr`, OSC `9000 -> 9001`. **NEVER** close, mute, or modify `--profile=0`.
- **Luna (`kairu!`)**: `--profile=1`, SteamVR 6-DOF 3-point mode, `854x480`, OSC `9002 -> 9003`, avatar `LUNA`, her own upload of Yumeka (`avtr_83698850-8939-4a3d-8eaf-ac3c710f950c`). What her code knows about an avatar is data: `platforms/vrchat/avatars/<avatar id>.json`.
- **Auto-Mute**: `vrchat_luna.py` automatically mutes ONLY `--profile=1` in Windows Volume Mixer via `pycaw` (`comtypes.CoInitialize()`).
- **World-Ears & Chatbox OCR**: Records only Luna's own VRChat process (`process_audio.py`, Windows process loopback; never Discord or the rest of the PC), with Kai's avatar voice and her own echo sorted out by `ear_gate.py`, plus `RapidOCR` (`rapidocr-onnxruntime`) for reading floating VRChat chatbox bubbles.
- **Phantom speech (`platforms/vrchat/speech_check.py`, `VRCHAT_SPEECH_CHECK`, default on)**: the microphone opens on any sound that lasts 0.3 s (typing, a voice next door, her own voice from the speakers) and Whisper always returns words, fitted to her last line if it was given as a hint. A mic clip is dropped only when two witnesses doubt it: Whisper's own figures (asked for with `verbose_json`) or text that reads like the end of a sentence, AND the sound (under 0.25 s of it, 15 dB under Kai's usual loudness, his avatar's voice meter flat, or Luna talking at the time). Do not regress: one witness alone never drops a line (a soft "stop" must be heard); her last line is a hint only for clips with 0.8 s of clear sound and never as an unfinished sentence (`hearing.py`). Every clip's figures go to `data/logs/ears_*.jsonl`; dropped ones show as `[mic] (not speech: ...)`.
- **EAC Note**: Easy Anti-Cheat blocks scripts from force-closing `VRChat.exe`. If Luna's VRChat window needs a full client restart (e.g., after registry changes), ask the user to click **X** on Luna's `854x480` window first.

## Launching & Verifying Luna

```powershell
# Launch Luna in VRChat 6-DOF VR mode with mic + world-ears + chatbox OCR
python -u platforms/vrchat/vrchat_luna.py --listen --vr
```

- Default autonomy mode is **`roam`**; in-game voice/chatbox commands switch modes:
  - `"chill"` / `"stay here"` -> `chill` (stationary gaze + expressions)
  - `"follow"` / `"follow me"` / `"come here"` -> `follow` (closed-loop curved following via `steer_walk`)
  - `"roam"` / `"wander"` -> `roam` (stays with whoever spoke to her in the last 90 s and only walks after them once they really walk away, see `stay_close.py`; otherwise explores & avoids walls)
- Always verify modified Python modules compile cleanly before relaunching:
  ```powershell
  python -m py_compile luna/brain.py platforms/vrchat/vr_tracker.py platforms/vrchat/vision.py platforms/vrchat/osc.py platforms/vrchat/vrchat_luna.py
  ```

## Key Architecture & Guardrails (Do Not Regress!)

### 1. SteamVR 6-DOF Driver (`platforms/vrchat/openvr_driver/`)
- **3-Point VR Default**: `driver_luna.cpp` exposes Oculus Rift HMD (`/proximity` = `true`, standing eye height `1.68m`) + Oculus Quest 2 Touch controllers.
- **No full-body tracking**: Python sends 25-float packets (head + hands + sticks) and `install_driver.py` always writes `enableFBT: false`. The driver source still has `LUNA-TRK-WAIST/LFOOT/RFOOT`; don't switch them on, since 6-point tracking freezes VRChat waiting for manual FBT calibration and nothing drives the trackers any more.
- **Smooth Turning**: `_configure_vrchat_registry_for_luna()` sets `VRC_INPUT_COMFORT_TURNING_h2182102264 = 0` so right-stick smooth turning works alongside left-stick walking.
- **Rebuild Driver** (only when editing `driver_luna.cpp`): run `platforms/vrchat/openvr_driver/build_and_install.bat` (Visual Studio 2022 x64).

### 2. Natural 6-DOF Motion, Gaze & Facial Expressions
- **`platforms/vrchat/vr_tracker.py`**: 60 Hz UDP pose stream (`127.0.0.1:27015`, 25 floats; started in VR mode only). Uses `_organic()` 3-frequency non-harmonic idle waves, 2D head gaze (`set_gaze_target(offset_x, offset_y)`), and per-frame exponential smoothing across all 18 head/hand channels so poses never snap in 1 frame.
- **`platforms/vrchat/natural_motion.py`** (`VRCHAT_NATURAL_MOTION`, default on; `false` = the old motion exactly, pinned by a golden test): replaces that smoothing with per-channel springs (wind-up, overshoot, 3 m/s hand speed cap), and adds idle life, talking strokes planned from the speech loudness curve, and irregular nods. Do not regress: glances stay under 15 degrees; glances and fidgets never start while she talks, listens, thinks, walks, turns, gestures or is being touched (`TouchReactor` calls `vr_tracker.set_touched`), while her posture (weight on one leg, resting arms) holds through listening and thinking; `cutesy_idle` from `body_loop` is not a gesture; the gaze loop skips its neck correction and body-turn rule while `vr_tracker.looking_away()` (an idle glance must never turn her body); `set_speaking(True, voiced=True)` makes her wait with her hands down until the sentence's loudness curve arrives; if the new code raises on the pose thread it switches itself off and the old motion continues. Everything in the module is pure (time and the random source are passed in), tested by `tests/test_vrchat_natural_motion.py`.
- **`platforms/vrchat/vision.py`**: Local RTX 4060 CUDA YOLOv8-nano (`conf=0.12`, `imgsz=480`) + VRChat glowing nametag pill fallback returning `(found, offset_x, offset_y, height_ratio)` via `track_target_person_2d()`.
- **`platforms/vrchat/osc.py`**: Sends **both** SteamVR Touch thumbsticks and OSC `/input/*` axes/buttons. It knows no particular avatar: no parameter name is hard-coded there, and her avatar blinks by itself (no blink code).
- **`platforms/vrchat/face.py`** (`VRCHAT_FACE`, default on) and **`platforms/vrchat/hands.py`** (`VRCHAT_HANDS`, default on): her face and fingers. One synced Int `Luna/Face` picks an expression (0 = normal face with tracking eyes, 1..24 = one expression each); `Luna/HandL` / `Luna/HandR` pick a finger shape in VRChat's own numbering (0 relaxed .. 7 thumbs up). Which emotion gets which face and which action gets which hand shape is in `platforms/vrchat/avatars/<avatar id>.json`; an avatar without a file gets no such messages. Do not regress: faces are moments (a few seconds, then back to 0), never a resting mask; never heart eyes (anything named `heart` is dropped on load); `Be-` / `Tehepero` (tongue-out winks) are not in the emotion map; idle fingers are never a fist; only changes are sent. `osc.apply_emotion_face()` / `settle_look()` / `tick_look()` are the only entry points (a test fake of the OSC object needs all three). Check with `python tests/test_vrchat_face.py` and `python tests/test_vrchat_hands.py`.
- **Stale OSC list**: VRChat writes `LocalLow/VRChat/VRChat/OSC/usr_*/Avatars/<id>.json` only when it does not exist, so after re-publishing the avatar with new parameters the old list stays and VRChat ignores the new ones. `avatar_profile.ConfigWatch` prints one `[avatar] VRChat's saved OSC list ... lacks: ...` line and reloads by itself when the file changes. The fix is the owner's: in **Luna's** VRChat, Action Menu > Options > OSC > Reset Config, then pick the avatar again. Never delete files in that folder from code (it is shared with profile 0).
- **`platforms/vrchat/head_radar.py`** (`VRCHAT_HEAD_RADAR`, default on, does nothing on an avatar without the sensors): turns six `Head`-tagged proximity contact receivers on her own avatar (`Radar/R L U D F B`, 0.5 m out from her Head bone, 3 m radius, others only, local only) into the nearest player's direction and distance in her head's frame. The module's constants must match the receivers built in Unity. Maths only so far: not wired into gaze or walking.
- **`platforms/vrchat/body_fit.py`** (`VRCHAT_BODY_FIT`, default on, does nothing for an avatar without a file in `data/avatar_fit/`): her poses are written for ordinary adult proportions, so on an avatar with short arms the hands are moved to the same share of that avatar's reach from its own shoulder (last step in `vr_tracker.py`, hand positions only). After uploading a new avatar from the Unity project, run `python scripts/avatar_fit_from_unity.py <report.json> <avtr_id>`; the fit reloads on every `/avatar/change`.
- **`platforms/vrchat/personal_space.py`** (`VRCHAT_PERSONAL_SPACE`, default on): the last check on her forward stick. `hr` (how much of her picture a box fills) is NOT a distance: the detector often boxes only a head or upper body, and close up people are cut off by the frame, so "small box" used to mean "walk at them". Every forward push goes through `VRChatOSC._gated` -> `PersonalSpace.gate` (drive loop, `move()` blind steps). It stops her `STOP_M` (0.7 m) away by a tape measure in metres (her `VelocityMagnitude` added up; distance from the floor line of a whole body, else from box growth per metre walked, else short `HOP_M` steps), about 1.1 m from any head the sensors feel in front of her, on a stale look and when the picture jumps. Console: `[legs] walking toward person #N: <why>`, `[legs] stopped: <why>`. Never drive her legs around this gate. Check with `python tests/test_vrchat_personal_space.py` (her real perception loop in a geometric room).
- **`platforms/vrchat/radar_face.py`** (`VRCHAT_RADAR_FACE`, default on): her head sensors turn her BODY to the nearest head when it is within 2.5 m and more than 30 degrees off her forward for 0.6 s (`steer()` in the perception loop), and every camera-driven body turn (the idle "face them" turn, the search turn, `face_speaker`'s "turning left to find ...") first asks `side_for()`. Her turn pulses swing her about 150 degrees a second (measured from `data/logs/radar_*.jsonl`): a 0.4 s "small" turn is 60 degrees, which is how she used to end up with her back to someone 0.7 m in front of her. Signs: `Fix.yaw_deg` + = her right, `vr_tracker.head_yaw()` + = her LEFT, `osc.turn(speed > 0)` = right. The sensors know the NEAREST head only: with several people around she only follows them in a conversation and never away from someone at talking distance in front of her. Check with `python tests/test_vrchat_radar_face.py` (includes a replay of a live recording).
- **`platforms/vrchat/stay_close.py`** (`VRCHAT_STAY_CLOSE`, default on): in a conversation her legs only move after a steady look at someone far. It judges the UNSMOOTHED box size (the smoothed one turns a one-frame change of box into a fake "walking away"), and a box that suddenly shrank, was adopted under her person's number or is cut off by the frame edge must wait `CONVO_SUSPECT_S` (8 s) or never counts.

- **`platforms/vrchat/eye_contact.py`** (`VRCHAT_EYE_CONTACT`, default on): YOLO track numbers are NOT people (one person in the room gets a new number about ten times a minute). Her person is remembered by `EyeContact` (`reacquire` / `holding`), and their bearing from her body comes from `sight()` in real degrees with the head angle of the same frame. Do not go back to `screen offset - head_yaw / 34`: her view is 90 degrees wide (`GetProjectionRaw` in `driver_luna.cpp`), and that sum made her body follow her own thinking glance. Check with `python tests/test_vrchat_eye_contact.py` (closed-loop simulation).

### 3. Voice Pipeline (`luna/voice.py`, `luna/rvc_infer/converter.py`)
- Active `.env`: `TTS_ENGINE=gura` (`luna/models/rvc/GuraTalkV2.pth`), `EDGE_VOICE=en-US-AnaNeural`, `RVC_PITCH_SHIFT=0.0`, `RVC_PROTECT=0.33`.
- Uses parallel per-clause Edge TTS (`+2Hz..+13Hz`) concatenated in memory into **one single continuous RVC pass** on CUDA (`torch==2.10.0+cu128`), with 3-frame `medfilt` on voiced F0 and `155–410 Hz` pitch clamp to prevent voice cracks.
- **Do not** push F0 multipliers or Edge prosody above `+13Hz` (causes voice cracks), and keep VRChat registry noise suppression (`0`) and noise gate (`0.0` double) disabled.
- **Her talk key (`platforms/vrchat/mic_key.py`, `VRCHAT_MIC_CHECK`, default on):** VRChat's mic settings live in one registry key shared with Kai's own VRChat, so his Push to Talk / Toggle choice is hers too. She reads her own `MuteSelf` from her avatar's OSC output: an open mic is left alone, a muted one gets a press, and a mic still muted just before a sentence gets a second press. Pressing once per reply regardless (the old way, `VRCHAT_MIC_CHECK=false`) mutes her on every other reply in Toggle mode. When her voice goes missing, her own VRChat log (`output_log_*.txt` with `--profile=1`) lists `Mic Mode`, `Noise suppression` and the mic device near the top.

### 4. Brain, Personality & Datasets (`luna/brain.py`, `luna/prompter.py`, `luna/prompts/`, `luna/dataset_retriever.py`)
- **Persona**: casual, funny, a little sarcastic; teases Kai, stays on everyone else's side; strictly platonic (no flirting, no pet names); ends on statements. It lives in three text files, `luna/prompts/instructions|characters|scenes/*.txt` (layout from jaison-core), joined by `luna/prompter.py`. Keep the joined prompt under 2,900 characters.
- **Datasets**:
  - `luna/datasets/sassy_neuro_dataset.jsonl` (766 rows): CPU TF-IDF/BM25 retrieval injects top 2 matched + 1 curated few-shot examples into every prompt.
  - `luna/datasets/long_term_memory.json`: Auto-saves personal facts (`PersistentMemory`) across sessions.
- **LLM Failover**: Rotates across 4 separate Groq daily token pools (`qwen/qwen3.8-27b`, `openai/gpt-oss-safeguard-20b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`) before falling back to local Ollama. Rolling memory sent per request is capped at the last 6 messages to conserve daily tokens.
