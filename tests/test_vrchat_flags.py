"""Every on/off switch reads its value the same way (platforms/vrchat/flags.py). No VRChat needed."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import crowd, face, games, group_gaze, hands, natural_motion, quiet_mode, skills, stay_close, touch, voices  # noqa: E402
from platforms.vrchat.flags import env_flag  # noqa: E402

NAME = "VRCHAT_TEST_SWITCH"
os.environ.pop(NAME, None)
assert env_flag(NAME) is True and env_flag(NAME, False) is False, "unset keeps the default"
for word in ("0", "false", "no", "off", " OFF ", "False"):
    os.environ[NAME] = word
    assert env_flag(NAME) is False and env_flag(NAME, False) is False, word
for word in ("1", "true", "yes", "on", " On ", "TRUE"):
    os.environ[NAME] = word
    assert env_flag(NAME) is True and env_flag(NAME, False) is True, word
for word in ("", "maybe", "2"):
    os.environ[NAME] = word
    assert env_flag(NAME) is True and env_flag(NAME, False) is False, f"{word!r} keeps the default"
os.environ.pop(NAME)
print("env_flag OK")

# "off" used to switch off only some of these: now it works for all of them
SWITCHES = {"VRCHAT_GAMES": games.games_enabled, "VRCHAT_TOUCH": touch.touch_enabled,
            "VRCHAT_GROUP_GAZE": group_gaze.group_gaze_enabled, "VRCHAT_STAY_ENGAGED": skills.stay_engaged_enabled,
            "VRCHAT_VOICE_ID": voices.voice_id_enabled, "VRCHAT_QUIET_MODE": quiet_mode.enabled, "VRCHAT_CROWD": crowd.enabled,
            "VRCHAT_NATURAL_MOTION": natural_motion.enabled, "VRCHAT_STAY_CLOSE": stay_close.enabled,
            "VRCHAT_FACE": face.enabled, "VRCHAT_HANDS": hands.enabled}
for name, check in SWITCHES.items():
    before = os.environ.pop(name, None)
    assert check() is True, f"{name} is on by default"
    for word in ("off", "false", "0", "no"):
        os.environ[name] = word
        assert check() is False, (name, word)
    os.environ.pop(name)
    if before is not None:
        os.environ[name] = before
print("\nALL FLAG TESTS PASSED")
