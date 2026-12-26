"""Which motion clip each action plays (motion_clips.action_clips + vr_tracker.py), and the promise that
with clips off, or with an action's clip file missing, she moves exactly as the code-made poses do.
Clips here are made up on the spot: no pack file, no VRChat, nothing streamed."""
import json
import os
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["VRCHAT_UNITY_CLIPS"] = "false"       # whatever the machine's .env says while the modules load
from platforms.vrchat import motion_clips as mc  # noqa: E402
from platforms.vrchat import osc as osc_mod  # noqa: E402
from platforms.vrchat.vr_tracker import VirtualVRPoseController  # noqa: E402
import luna.brain as brain  # noqa: E402

for key in [k for k in os.environ if k.startswith("VRCHAT_CLIP_")] + ["VRCHAT_UNITY_CLIPS", "VRCHAT_BODY_FIT"]:
    os.environ.pop(key, None)                    # from here on: the defaults, clips off

T0, HZ = 500.0, 60.0

# ── which clip an action plays ─────────────────────────────────────────────
assert mc.DEFAULT_ACTIONS == {"wave": "waving", "squat_bounce": "vroid_squat", "finger_gun": "vroid_gun"}
assert set(mc.DEFAULT_ACTIONS) <= brain.VALID_ACTIONS
assert "spin" not in mc.DEFAULT_ACTIONS, "her spin is a turn of her whole body over OSC: a clip on top would turn her twice"
assert mc.action_clips({}) == mc.DEFAULT_ACTIONS
assert mc.action_clips({"VRCHAT_CLIP_WAVE": " vroid_wave "})["wave"] == "vroid_wave"
assert mc.action_clips({"VRCHAT_CLIP_SQUAT_BOUNCE": "other"})["squat_bounce"] == "other"
for off in ("none", "OFF", "None"):
    assert "wave" not in mc.action_clips({"VRCHAT_CLIP_WAVE": off}) and "finger_gun" in mc.action_clips({"VRCHAT_CLIP_WAVE": off})
assert mc.action_clips({"VRCHAT_CLIP_WAVE": "  "})["wave"] == "waving"
print("action clips OK")

# ── the new tag is known everywhere it has to be ───────────────────────────
assert "finger_gun" in brain.VALID_ACTIONS and "finger_gun" in osc_mod.GESTURE_SECONDS
told = (Path(__file__).resolve().parents[1] / "luna" / "prompts" / "instructions" / "default.txt").read_text(encoding="utf-8")
assert "[action:finger_gun]" in told
avatar = json.loads((Path(__file__).resolve().parents[1] / "platforms" / "vrchat" / "avatars"
                     / "avtr_83698850-8939-4a3d-8eaf-ac3c710f950c.json").read_text(encoding="utf-8"))
assert avatar["hands"]["actions"]["finger_gun"] == {"right": "gun"} and avatar["hands"]["shapes"]["gun"] == 6
print("finger gun tag OK")


# ── her body: off, or a clip file missing = exactly the code-made movement ──
def stream(act, clips=None, seed=5, frames=150):
    vr = VirtualVRPoseController(natural=True, rng=random.Random(seed), clips=clips)
    vr.eye_height = 1.568
    rows = []
    for k in range(frames):
        t = T0 + k / HZ
        if k == 30 and act != "idle":
            vr.current_action, vr.action_started, vr.action_until = act, t, t + 2.0
        rows.append(vr._poses_or_fallback(t))
    return rows, vr


def clip_file(folder, name, right_y):
    """A two-second clip that holds her right wrist at `right_y`."""
    frame = [0, 1.5, 0, 0, 0, 1, 0, 1, 0, -0.25, 0.9, 0.05, 0, -1, 0, 1, 0, 0, 0.22, right_y, 0.05, 0, -1, 0, -1, 0, 0]
    (folder / f"{name}.json").write_text(json.dumps({"name": name, "fps": 60, "length": 2.0, "eye_height": 1.5,
                                                    "frames": [frame] * 121}), encoding="utf-8")


ACTIONS = ["idle"] + sorted(brain.VALID_ACTIONS)
plain = {act: stream(act)[0] for act in ACTIONS}
assert stream("finger_gun")[1]._clips is None, "the switch is off: no clip player at all"
# without its clip a finger gun is her pointing arm (the hand shape is what differs)
assert plain["finger_gun"] != plain["idle"]
assert max(abs(a - b) for p, q in zip(plain["finger_gun"], plain["point"]) for a, b in zip(p[14:17], q[14:17])) < 0.05

with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    clip_file(folder, "something_else", 1.0)                          # a folder with clips, but none of hers
    found = mc.load_clips(folder)
    assert set(found) == {"something_else"}
    for act in ACTIONS:
        rows, _ = stream(act, mc.ClipPlayer(found, idle="vroid_pose", actions=mc.action_clips({})))
        assert rows == plain[act], f"{act}: a missing clip file must leave her code-made movement exactly as it is"

    clip_file(folder, "vroid_squat", 0.7)
    clip_file(folder, "vroid_gun", 1.3)
    found = mc.load_clips(folder)
    changed = set()
    for act in ACTIONS:
        rows, _ = stream(act, mc.ClipPlayer(found, idle="vroid_pose", actions=mc.action_clips({})))
        if rows != plain[act]:
            changed.add(act)
        assert rows[:30] == plain[act][:30], "nothing changes before the action starts"
    assert changed == {"squat_bounce", "finger_gun"}, changed      # only the actions whose clips are there
    rows, _ = stream("squat_bounce", mc.ClipPlayer(found, idle="vroid_pose", actions=mc.action_clips({"VRCHAT_CLIP_SQUAT_BOUNCE": "none"})))
    assert rows == plain["squat_bounce"], "VRCHAT_CLIP_SQUAT_BOUNCE=none: her code-made squat"

    # the switch in her body: on reads the folder and the settings, off never touches it
    real_dir = mc.CLIP_DIR
    try:
        mc.CLIP_DIR = folder
        assert VirtualVRPoseController(natural=True)._clips is None
        os.environ["VRCHAT_UNITY_CLIPS"] = "true"
        said = []
        import builtins
        real_print, builtins.print = builtins.print, lambda *a, **k: said.append(" ".join(str(x) for x in a))
        try:
            on = VirtualVRPoseController(natural=True)
        finally:
            builtins.print = real_print
        assert on._clips is not None and on._clips._actions == mc.DEFAULT_ACTIONS
        assert any("squat_bounce = vroid_squat" in s and "finger_gun = vroid_gun" in s and "wave" not in s.split("(")[-1] for s in said), said
    finally:
        mc.CLIP_DIR = real_dir
        os.environ.pop("VRCHAT_UNITY_CLIPS", None)
print(f"her body OK ({len(ACTIONS)} actions the same with clips off or missing)")

print("ALL CLIP ACTION CHECKS PASSED")
