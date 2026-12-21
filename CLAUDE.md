# Luna (AI VTuber / VRChat companion)

Python (asyncio) + one C++ OpenVR driver. Windows only in practice (Win32 capture, pycaw, WASAPI, SteamVR).

- `luna/` is the **brain**, shared by every platform: LLM, persona, memory, voice, speech queue.
- `platforms/<name>/` are **bodies** that feed events in and act on what the brain says. VRChat (`platforms/vrchat/`) is the main one and where most work happens.

Architecture overview: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Idea backlog: [IDEAS.md](IDEAS.md).

## Skills to load

- `.agents/skills/luna-vrchat/SKILL.md`: VRChat runbook (two-account setup, OpenVR driver, OSC, launch, guardrails). Read it before touching `platforms/vrchat/`.
- `.claude/skills/ai-engineer/SKILL.md`: brain/voice/vision contracts (`[emo:]` / `[action:]` tags, streaming, failover, latency).

## Commands

```powershell
pip install -r requirements.txt
python tests/run_vrchat_tests.py                 # all offline suites: no VRChat, audio or API calls
python tests/test_vrchat_body.py                 # one suite (each test file runs standalone)
python -m py_compile luna/brain.py platforms/vrchat/vrchat_luna.py   # quick syntax check before relaunch
python scripts/chat.py                           # terminal chat with the brain (--voice optional)
python platforms/vrchat/vrchat_luna.py --vr --listen   # Luna in VRChat (what start_vrchat.bat runs)
python platforms/vrchat/vrchat_luna.py --listen        # Desktop mode, no SteamVR (start_vrchat_desktop.bat)
python platforms/vrchat/vrchat_luna.py --list-devices  # audio device names
```

- `scripts/eval_hallucination.py` calls Groq for real. Don't run it as part of routine testing.
- Typing `restart` in Luna's console exits with code 3; the `.bat` launchers then start a fresh brain with `--resume` while VRChat stays open. `Restart_Luna_Brain.bat` does the same from outside.
- OpenVR driver: `platforms/vrchat/openvr_driver/build_and_install.bat` (needs MSVC). Build outputs (`.obj/.lib/.exp`) are gitignored; only `driver_luna.dll` is committed.

## Rules

- **Never touch the user's own VRChat** (`--profile=0`, OSC 9000→9001). Luna is `--profile=1`, OSC 9002→9003. Don't close, mute or send OSC to profile 0.
- **New features ship behind an env flag**, read with `env_flag(...)` from `platforms/vrchat/flags.py` (plain `os.getenv` for values), and say in the module docstring how to turn them off. Risky ones default **off**; safe ones default on (`VRCHAT_TOUCH`, `VRCHAT_GAMES`, `VRCHAT_CROWD`, ...). Add new keys to `.env.example` when users need to set them.
- **Brain→body tags:** adding an `[action:x]` means updating `VALID_ACTIONS` in `luna/brain.py`, the tag list in `luna/prompts/instructions/default.txt`, and every body that runs it (`vr_tracker.py`, `osc.py`, web stage). Unknown tags must be a no-op, never spoken or crash.
- **Keep logic testable without VRChat.** Pure logic goes in its own module (see `motion.py`, `games.py`, `person_tracker.py`) with a `tests/test_vrchat_*.py` suite; the runner picks up new `test_vrchat_*.py` files automatically.
- Game/state that must not drift (scores, secrets, counters) lives in Python, not in the LLM prompt.
- In VRChat everything she says goes through one conductor queue in `vrchat_luna.py` (`LunaEvent` with `P_CHAT` / `P_EVENT` / `P_IDLE` and a TTL; only `conductor_loop` speaks), so late lines are dropped rather than interrupting. The web stage and Minecraft use `luna/core/speech_queue.py` for the same job.
- Her personality is text, not code: `luna/prompts/` (instructions, characters, scenes), joined by `luna/prompter.py`. Keep the joined prompt under 2,900 characters; her long-term memory is `luna/datasets/long_term_memory.json`.
- `vrchat_luna.py` is still ~2,300 lines. Put new behaviour in a new module and wire it in, rather than growing that file. Starting SteamVR / her VRChat lives in `launcher.py`.
- Secrets live in `.env` (gitignored). Never commit it or print keys.
- Persistent runtime data goes in `data/` (`luna_motion.json`, `luna_trends.json`, ...).

## Commits

Commit subjects follow `Luna VRChat: <what she can now do>` (plain, user-facing). Work happens on feature branches; `main` is the PR target.
