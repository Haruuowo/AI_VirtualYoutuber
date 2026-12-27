# Luna architecture

How the pieces fit together. For setup and launch steps see the [README](../README.md); for VRChat do's and don'ts see `.agents/skills/luna-vrchat/SKILL.md`.

## The big idea: one brain, many bodies

```
                ┌──────────────────────── luna/ (the brain) ────────────────────────┐
  events in ──► │ core/intent ─► core/director ─► brain.py ─► filter.py ─► voice.py  │ ──► speech + actions out
  (heard text,  │                    │              │  persona.json                  │
   chat, vision,│                    │              │  dataset_retriever (BM25 +     │
   world log)   │             core/speech_queue     │   long-term memory)            │
                │              (P0–P4 + TTL)        │                                │
                └───────────────────────────────────────────────────────────────────┘
                        ▲                                       │
                        │                                       ▼
       platforms/vrchat · web_stage · minecraft · desktop_studio · vercel_chat
```

Every platform imports the same `luna` package (`from luna import AIHandler, VoiceHandler`). Importing it loads the root `.env`, so a body works no matter where it's launched from. A body's job is only to:

1. **Sense:** turn what's happening (someone speaks, chat arrives, a player joins) into text for the brain.
2. **Act:** carry out what comes back: speak the line, and play the `[emo:]` face and `[action:]` move.

## The brain (`luna/`)

| File | What it does |
| --- | --- |
| `brain.py` | `AIHandler`. Builds the prompt (persona + recent memory + retrieved examples + facts about the speaker), calls Groq (model pool failover, then Gemini via `gemini_backup.py`, then local Ollama), and streams the reply sentence by sentence. Parses `[emo:X]` and `[action:Y]` tags out of the text. |
| `prompter.py` + `prompts/` | Luna's personality as three text files: `instructions/` (rules, allowed body tags), `characters/` (who she is, how she talks), `scenes/` (where she is). What people say is written as script lines, `[Kai]: hello`. Layout borrowed from Project J.A.I.son (jaison-core). Off: `LUNA_PROMPT_FILES=false`. |
| `persona.json` | Her name and her creator's name. |
| `reflection.py` | After a session she looks back once: one model request (quiet for `LUNA_REFLECT_QUIET_S`, or on quit / restart; at most `LUNA_REFLECT_DAILY_MAX` a day) reads Kai's lines and her answers and returns strict JSON. Valid entries become facts in `PersistentMemory`, open promises and lessons (a note of at most 240 characters on the turn), and best lines for training. Lines from or about other players never reach it. Every change is logged with before and after in `data/luna_memory_changes.jsonl`; `memory` / `undo <n>` in her console. Trigger for VRChat: `platforms/vrchat/reflect.py` (`LUNA_REFLECT`). |
| `dataset_retriever.py` | Zero-VRAM BM25 search over `datasets/sassy_neuro_dataset.jsonl` for example replies in her style, plus `PersistentMemory` (facts about people that survive restarts). |
| `filter.py` | Cleans replies before TTS: speaker labels, stage directions, banned words. |
| `voice.py` | `VoiceHandler`. TTS (Edge, Azure, ElevenLabs) optionally run through RVC voice conversion (`rvc_infer/`), with emotion-based prosody. Resamples to 48 kHz stereo and plays to a chosen device (VB-Cable for VRChat). |
| `core/speech_queue.py` | Priority queue with time-to-live: P0 critical → P4 idle banter. Stale lines are dropped instead of talking over someone. |
| `core/director.py` | `StreamDirector`. Decides what to respond to when many people talk at once (web stage, Minecraft). VRChat has its own conductor queue. |
| `core/intent.py` | Fast regex intent detection (is Luna mentioned, Minecraft commands). |
| `core/world_state.py` | Thread-safe snapshot of game state that gets injected into the prompt (Minecraft). |

### Reply contract

Every reply starts with `[emo:X]` and may contain one `[action:Y]`. The brain removes the tags before the text reaches TTS or the chatbox. Each body maps them to what it can do. Tags a body doesn't know are ignored.

## The VRChat body (`platforms/vrchat/`)

The main body. Luna runs as her own VRChat player on the same PC as the user:

```
 User's VRChat  --profile=0  OSC 9000→9001   (never touched)
 Luna's VRChat  --profile=1  OSC 9002→9003   ◄── osc.py sends, avatar_sense.py listens
                    ▲
           SteamVR + driver_luna.dll (virtual headset + 2 hands)
                    ▲  UDP 127.0.0.1:27015 (25 floats; VR mode only)
               vr_tracker.py (60 Hz poses)
```

`vrchat_luna.py` (`LunaInVRChat`) runs a set of asyncio loops at the same time:

| Loop | Role |
| --- | --- |
| Ears: `start_all_ears`, `_start_stt_listener` (your mic), `_start_world_ears_listener` (her own VRChat's sound) | Mic + other players' audio → Groq Whisper (Google STT fallback). `ear_gate.py` drops her own voice and yours coming back. |
| `chatbox_watch_loop` | Reads other players' chatbox bubbles with OCR, ignoring her own. |
| `perception_loop` / `vision_refresh_loop` | Screenshots her window: YOLO for people (fast, local), cloud VLM (Gemini / Qwen) for "what do you see?". |
| `conductor_loop` | The only place that speaks: takes one `LunaEvent` at a time from the queue (chat first, then events, then idle lines; each with a time limit), asks the brain, plays the voice and the action. |
| `solo_talk.idle_loop` | After 15-30 s of silence queues one line of her own (`solo_talk.py`: back-off, topic sparks, local model first). With `VRCHAT_SOLO_TALK=false` it runs the old `mind_loop` instead. |
| `body_loop` / `life_loop` | Idle motion, gestures while talking, playing actions. |
| `autonomy_loop` | Her "will": picks skills (roam, approach, follow, chill) when nobody is talking to her, without an LLM request (`initiative.py`). |
| `body_sense_loop` | Notices being stuck, seated or falling from her own avatar parameters. |
| `account_guard_loop`, `_auto_mute_luna_tab_loop` | Housekeeping: keep the right accounts, keep her own VRChat's sound turned down. |

Supporting modules:

| Module | What it does |
| --- | --- |
| `launcher.py` | Starts SteamVR and her VRChat (Profile 1), sets VRChat's saved settings, finds her process. `is_luna_cmdline` is the one check that keeps everything away from the user's Profile 0. |
| `flags.py` | `env_flag(name, default)`: every on/off switch reads its value the same way. |
| `quiet_mode.py` | "Stop talking" makes her go quiet until her name is said or a few minutes pass (`VRCHAT_QUIET_MODE`). |
| `one_reply.py` | In a group, when several lines are waiting for her: she answers one (the latest clearly said to her, Kai wins a tie), the others ride along in the room note, old "maybe" lines are dropped (`VRCHAT_ONE_REPLY`). One-on-one order is untouched. |
| `reply_guard.py` | Between picking a line and her first sound: if the person she is answering carries on talking (or a new line of theirs arrives), the reply is dropped unheard (stream closed, nothing voiced, nothing in memory), the line is re-queued once and answered together with what they added (`VRCHAT_DROP_STALE_REPLY`). |
| `ear_gate.py`, `turn_taking.py`, `hearing.py` | Whose voice a heard line was, waiting until people stop talking, and hints for speech-to-text. |
| `turn_end.py` | Finished or just pausing: 0.2 s into a silence on Kai's microphone a small local model (Smart Turn v3) judges the clip so far. Surely finished = the line ends after 0.25 s of silence instead of 0.45 s (only while his avatar's voice meter would show him carrying on), surely not = it stays open up to 1.5 s, else as before (`VRCHAT_TURN_END`: off by default, `log` only prints). It never writes or sends audio. |
| `talk_gate.py` | Ear mode "only while I talk in VRChat": push to talk as before; with VRChat's mic on Toggle a clip counts only when Kai's avatar voice meter held his talking level during it (`VRCHAT_TALK_METER`); a clip the meter half showed is sent to speech-to-text for a second opinion, and two understood lines the meter missed switch the rule off for two minutes, not for the session. Reads his VRChat's OSC output, never sends to it. |
| `stt_budget.py` | Keeps the microphone and her VRChat ears under Groq's speech-to-text requests a minute (`VRCHAT_STT_PER_MIN`, default 9): clips are graded sure / fair / weak, and the weakest go to the backup recogniser first (`VRCHAT_STT_BUDGET`). `hearing.Limits` names the limit Groq reports and rests a model that is out for longer. |
| `speech_check.py` (backup) | Same module, the Google fallback while Groq is rate limited: no confidence figures there, so the sound must convince on its own (`backup_doubt`), unconvincing clips are not sent at all (`VRCHAT_BACKUP_CHECK`); `hearing.BackupSpell` prints one line when the backup takes over and one when Groq is back. |
| `speech_check.py` | Was that really someone speaking? Drops a microphone clip when both speech-to-text and the sound itself doubt it (`VRCHAT_SPEECH_CHECK`), and notes every clip's figures in `data/logs/ears_*.jsonl`. |
| `osc.py` | OSC out: walking/turning sticks with eased movement, chatbox, avatar parameters (her face and fingers, through `face.py` and `hands.py`). |
| `mic_key.py` | Her talk key: opens her VRChat mic for each reply in either mic mode (Push to Talk or Toggle), checking her own mute state. |
| `vr_tracker.py` | Procedural head + hand poses for every action: hug, wave, clap, dance, ... (no leg trackers) |
| `natural_motion.py` | How she gets into those poses and what she does in between: springs with a wind-up and a small overshoot, a living idle (weight shifts, resting arm poses, glances, fidgets), hand strokes on stressed words, irregular listening nods. VR mode only. Off: `VRCHAT_NATURAL_MOTION=false`. |
| `vision.py` | Window capture (Win32 `PrintWindow`), YOLOv8n detection, wall avoidance, cloud vision. |
| `person_tracker.py` | Gives YOLO boxes IDs across frames so she stays locked on one person. |
| `eye_contact.py` | Keeps her person when the detector's number for them changes or it loses them for a few seconds, and works out where they are from her body in real degrees (her own glances cancel out; her view width is measured) (`VRCHAT_EYE_CONTACT`, `VRCHAT_VIEW_FOV`). |
| `eye_focus.py` | Both her eyes turn in to focus on the person she looks at (VRChat's `/tracking/eye/CenterPitchYawDist`) when her head sensors, the floor line or her tape measure say how far away they are, never nearer than 0.5 m; with no distance known, the parallel eyes as before. `VRCHAT_EYE_FOCUS`, default off (exactly the old messages) |
| `group_gaze.py` | On top of the tracker in a group: who gets her eyes (answering > addressed > heard), a minimum hold, listening glances, ignores far-away boxes (`VRCHAT_GROUP_GAZE`). |
| `people.py` / `attention.py` / `group_talk.py` | With 2+ other players: whose body, name and radar head is whose (tied on evidence only, in memory only); ONE current target (whoever spoke to her last, locked while she speaks, 2 s dwell and 2 s cooldown before a switch); and the glue that makes group_gaze, `face_speaker` and `radar_face` follow that target and never a neighbour's box. Prints `[group] with ...` (`VRCHAT_GROUP_TALK`, `VRCHAT_ATTENTION_DWELL_S`, `VRCHAT_ATTENTION_COOLDOWN_S`). |
| `ear_side.py` | Which side a voice came from (her VRChat's sound is stereo), trusted only after it matched known places. Lets a voice she cannot name pick "the one person on that side", and Kai's own mic-confirmed voice say which body is his (`VRCHAT_EAR_SIDE`, `VRCHAT_KAI_BY_VOICE`). |
| `reply_wording.py` | Each sentence before it is voiced: the addressee's name only when it does work, no account tags (`VRCHAT_REPLY_WORDING`). |
| `crowd.py` | Decides whether a line is hers to answer. One-on-one: the simple rules. With 2-3 other players (a small circle, `VRCHAT_CIRCLE`): she takes part, a line is hers unless clearly for someone else. With more (the rule that used to start at 2): decides whether an overheard line is answered or only remembered, and builds the short `[Room: ...]` note sent with her next reply (`VRCHAT_CROWD`). |
| `voices.py` | Speaker fingerprints (small ONNX model on CPU, in memory only) so lines in a group get a name or a stable "voice A" label (`VRCHAT_VOICE_ID`). |
| `motion.py` | Walking controller that learns its own stopping distance (saved to `data/luna_motion.json`). |
| `stay_close.py` | Keeps her with the person she is talking to: in a conversation the follow controller may only move her legs after a steady look at someone who really is far away, her body only turns to people at talking distance, and she only "searches" the side they left on (`VRCHAT_STAY_CLOSE`). A box that suddenly got smaller, took her person's number or is cut off by the edge of her view does not count as "they walked away". |
| `personal_space.py` | The last check on her forward stick (`osc.py` asks it for every walk: follow, hug walk-up, blind action steps). Keeps a tape measure in metres (her real speed added up; the person's distance from the floor line of a whole body, from how much their box grows as she steps, or short steps when neither is known) and stops her 0.7 m in front of people; her head sensors stop her about 1.1 m from anyone's head. Prints `[legs] ...` lines (`VRCHAT_PERSONAL_SPACE`). |
| `turn_size.py` | Sizes every body-turn pulse from how fast she really turns (150 degrees a second measured, then learned from `radar_face.py`'s pulses): a turn is asked for in degrees, covers 80 % of it, and nothing under 12 degrees turns her. Her camera's bearing must hold on one side for 0.6 s first (`VRCHAT_TURN_SIZE`, `VRCHAT_TURN_DEG_S`). |
| `stop_phrases.py` | What people say to make her stand still ("stop", "stay there", "don't follow me", "calm down"), and what is not an order to her at all ("I'll walk around for a while"). Used by `detect_movement_request` in `osc.py` (`VRCHAT_STOP_PHRASES`). |
| `skills.py` | Small async routines her autonomy can choose; cancelled when someone talks to her. `engaged_skills` stops her wandering off while someone is in view or talked recently (`VRCHAT_STAY_ENGAGED`). |
| `stare_prank.py` | Her walk-up stare: a rare goal of her will. Picks someone in view, walks right up (`approach_until`, with a nearer stop in `personal_space.py`), plays `lean_stare` for a few silent seconds, steps back. Gives up if they leave, she loses them or anyone talks to her (`VRCHAT_STARE_PRANK`). The in-place version is `lean_stare.py`. |
| `initiative.py` | Her initiative on scraps: picks her next goal with weighted dice (no LLM request; `VRCHAT_WILL_LLM=true` asks the LLM again) and keeps one budget for every line she says unprompted (`VRCHAT_INITIATIVE_PER_HOUR`, default 6; none while her brain is on a backup). |
| `mood.py` | Her lingering mood: her sentences' emotions add up to happy, smug, shy or grumpy (or calm) and fade within a few minutes. It tilts dice her body throws anyway: which idle comes next and which fidget (`avatar_anims.py`; the avatar file's `anims` > `moods`), never when or how often; and a neutral line may bring a giggle or pout (`emotes.py`, usual chance and gap). In memory only. `VRCHAT_MOOD`, default on; `VRCHAT_MOOD_FADE_S`, default 90. Pure. |
| `avatar_sense.py` | Listens on OSC 9003 for her avatar's parameters (contacts, Seated, Grounded, ...) and `/avatar/change`. |
| `avatar_profile.py` | Reads VRChat's OSC config for her current avatar (`LocalLow/VRChat/VRChat/OSC/usr_*/Avatars/<id>.json`) so `osc.py` only sends parameters the avatar has, as the right type. Also loads our own notes per avatar, `platforms/vrchat/avatars/<avatar id>.json` (face numbers, hand parameters, touch sensors): a new avatar is a new file, and one without a file gets no face, finger or touch messages. Says once when VRChat's saved list is older than the avatar (it lacks new parameters until the owner resets it) and reloads by itself. Reloads on avatar change. |
| `face.py` | Her `[emo:]` as a face on her avatar: one Int parameter picks an expression, shown for a few seconds and then back to the normal face with tracking eyes (`VRCHAT_FACE`). Pure; the emotion → face table is in the avatar file. |
| `avatar_anims.py` | Full-body animations inside her avatar: one synced Int `Luna/Anim` picks one (0 = tracked as usual). Action → animation is in the avatar file, what the avatar holds in `data/avatar_anims/<avatar id>.json` written by Unity. Console `anim`. `VRCHAT_AVATAR_ANIMS`, default off. While she talks in an idle that has them, small one-shot hand gestures cut in, picked by her mood (`VRCHAT_TALK_GESTURES`, default on); in its quiet moments her hands do something small now and then, a peace sign or her fingertips tapping (`VRCHAT_IDLE_FIDGETS`, default on). Pure. |
| `emotes.py` | Emotes her body adds to a reply by itself, since her prompt has no room for more tags: a giggle on "haha", a pout on "hmph", the "absolute cinema" pose with its sign, and now and then one from her mood alone. Animations inside her avatar, made in Blender (`scripts/blender`). `VRCHAT_EMOTES`, default on. An emote keeps its own face for as long as it plays, also mid-sentence (`VRCHAT_EMOTE_FACES`). Pure. |
| `body_pick.py` | She picks a gesture for her line herself: a short menu from the avatar file (`anims` > `choices`), one small question to the local Ollama model (never the cloud), one name or "none" back. Her voice never waits; limits live in Python; no usable answer = `emotes.py` decides as before. `VRCHAT_BODY_PICK`, default off. |
| `listen_react.py` | Silent reactions while she listens: a small word table (a laugh → giggle, a goodbye → wave) and, for lines she will not answer, `body_pick.py`. Never to her own voice. `VRCHAT_LISTEN_REACT`, default off. |
| `wall_sense.py` | Her wall rays: four VRChat raycasts on her avatar (front, front-left, front-right, floor) read as distances; `[walls]` lines always, stopping and turning at walls and edges behind `VRCHAT_WALLS` (default off). Distrusts rays that read nonsense; never holds her for long. Pure. |
| `hands.py` | Her fingers: a hand shape per gesture on the hand that makes it, relaxed when it ends, and a rare loose open hand while idle (`VRCHAT_HANDS`). Pure; the action → shape table is in the avatar file. |
| `touch.py` | Reacts to headpats, boops and slaps instantly (no LLM), then says one short line. Which avatar parameter is which touch comes from the avatar file (her current avatar has no touch sensors yet). |
| `head_radar.py` | Works out where the nearest other player's head is (direction and distance, in her head's frame) from six proximity sensors built into her avatar (`Radar/R L U D F B`, read through `avatar_sense.py`). Pure maths; `None` on an avatar without the sensors (`VRCHAT_HEAD_RADAR`). Not yet wired into her gaze or walking. |
| `body_fit.py` | Rewrites her two hand targets for the avatar she is wearing, as the last step of the pose stream in `vr_tracker.py`: resting arms hang at her sides, wrists stay outside her torso, hands at her head go beside it, and each hand continues a natural forearm so VRChat's IK bends the elbow the right way. Works from the avatar's measurements (Unity bench reports via `scripts/avatar_fit_from_unity.py` into `data/avatar_fit/<avatar_id>.json`) and from how VRChat treats a controller (arm-span scale, wrist offset, hand pitch: numbers in the same file). Poses can be drawn on the real model with `scripts/pose_bench.py`. No file for the worn avatar = poses unchanged. Off: `VRCHAT_BODY_FIT=false`. |
| `radar_face.py` | Turns her body to the head beside or behind her by those sensors (short pulses, looks again after each, learns her own turn speed, picks one side when they are straight behind), and holds back her camera's own body turns when the sensors know better (`side_for`). One other person in the room: that head is them. Several: only in a conversation, and never away from someone at talking distance in front of her. Prints `[turn] ...` lines (`VRCHAT_RADAR_FACE`). |
| `games.py`, `rps.py` | Voice mini-games. The game state lives in Python, and the brain only gets a short `[Game: ...]` note. `rps.py` (`VRCHAT_RPS`) is rock-paper-scissors: her throw is locked before she counts down, she says fixed lines and shows it with her hand (`rps_...` body moves, avatar file `hands` > `throws`). |
| `world_watcher.py` | Reads VRChat's `output_log` (read-only) to know the world and who joins or leaves. |
| `visits.py` | Recognises a returning friend: how often, when and where they last met (`data/luna_visits.json`: name, first, last, visits, world, nothing else) as one fact in a greeting she gives anyway. "Forget me" / console `forget <name>` erases (`VRCHAT_VISITS`). |
| `openvr_driver/` | C++ SteamVR driver (`driver_luna.cpp` → `driver_luna.dll`) and its installer. |

Most features are switched with `VRCHAT_*` env flags (see each module's docstring). New ones follow the same pattern.

### VR mode vs Desktop mode

| | VR mode (`start_vrchat.bat`, `--vr`) | Desktop mode (`start_vrchat_desktop.bat`) |
| --- | --- | --- |
| Arms and head | Live, from code (`vr_tracker.py` → driver): hugs that reach toward you, hand gestures while talking, head tilts toward the speaker | None: actions only change her face and fingers |
| Faces, eyes, walking, chatbox, voice | Yes | Yes (same OSC) |
| Cost | SteamVR + a tiny 854x480 virtual headset | Lighter: no SteamVR |

If `--vr` is asked for but SteamVR is missing or doesn't start, Luna falls back to Desktop mode (`VRCHAT_VR_FALLBACK=true`), and a `restart` keeps her there.

### Vision cost

Background looks (idle refresh, autonomous thoughts) compare a 32x18 thumbnail with the last view the cloud described (`SceneChangeGate` in `vision.py`). If nothing changed, she reuses that description instead of making another cloud call, and she always looks again after `VRCHAT_VISION_MAX_SKIP_S`. Questions like "what do you see?", a new world and logging in always get a real look.

## Other bodies

| Platform | Entry point | Notes |
| --- | --- | --- |
| `web_stage/` | `server.py` | Browser Live2D avatar with lip-sync and chat. `start_demo.bat`. |
| `desktop_studio/` | `app.py` | CustomTkinter control panel: persona, voice, keys, launch buttons. PyInstaller build. |
| `minecraft/` | `play_minecraft.py` | Node.js Mineflayer bot driven over HTTP; uses `world_state` + `intent`. |
| `vercel_chat/` | `api/chat.py` | Standalone serverless chatbot export. |

## Data and state

- `.env`: keys and settings (template: `.env.example`).
- `data/`: runtime state that persists across runs (`luna_motion.json`, `luna_trends.json`, `logs/`).
- `luna/datasets/`: style dataset and long-term memory file.

## Adding a new body

1. Create `platforms/<name>/` and import `AIHandler` / `VoiceHandler` from `luna`.
2. Turn its inputs into text plus a speaker name, and call the brain.
3. Map the `[emo:]` and `[action:]` tags to what the body can do. Ignore the rest.
4. Send speech through `SpeechQueue` if more than one thing can talk at once.
5. Keep logic you can test without the platform in its own module, with tests in `tests/`.
