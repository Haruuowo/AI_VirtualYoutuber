"""
Turn the Unity avatar bench report into the body fit Luna uses for that avatar.

    python scripts/avatar_fit_from_unity.py "D:/Unity/Export/avatars/Yumeka_report.json" avtr_xxxxxxxx-... \
        --torso "D:/Unity/Export/avatars/Yumeka_torso.json"

The report is what LunaAvatarSetup.cs (in the Unity avatar project) writes when it measures an avatar:
eye position, bone positions and arm length; its torso report holds slices of her torso with clothes.
This keeps what body fit needs (see platforms/vrchat/body_fit.py) and writes
data/avatar_fit/<avatar_id>.json. The avatar id is the one VRChat gave the upload (it is in the scene's
Pipeline Manager and in Luna's log at "/avatar/change").

    --torso <file>   the torso slices (without them her hands are not kept out of her body)
    --head <file>    solved.json of a pose bench run (scripts/pose_bench.py): it holds the width of her head
                     (without it a hand raised to her head is not moved out from a big head)
    --out <folder>   write somewhere other than data/avatar_fit

Numbers already corrected by hand in an existing file (tracking_scale, hand_pitch_deg, wrist_back,
clearance, hang_*) are kept when the file is made again; --fresh starts over from the defaults.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import body_fit  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Unity avatar report -> Luna body fit")
    ap.add_argument("report", help="<name>_report.json written by the Unity avatar bench")
    ap.add_argument("avatar_id", help="the avatar's VRChat id (avtr_...)")
    ap.add_argument("--torso", default=None, help="<name>_torso.json written by the Unity avatar bench")
    ap.add_argument("--head", default=None, help="solved.json written by the pose bench (for head_half_width)")
    ap.add_argument("--out", default=None, help="folder to write to (default: data/avatar_fit)")
    ap.add_argument("--fresh", action="store_true", help="do not keep numbers corrected by hand in the existing file")
    args = ap.parse_args(argv)
    try:
        root = Path(args.out) if args.out else None
        report = json.loads(Path(args.report).read_text(encoding="utf-8-sig"))
        torso = json.loads(Path(args.torso).read_text(encoding="utf-8-sig")) if args.torso else None
        head = json.loads(Path(args.head).read_text(encoding="utf-8-sig")).get("head_half_width", 0.0) if args.head else 0.0
        kept = None if args.fresh else body_fit.hand_corrections(args.avatar_id, root)
        fit = body_fit.from_unity_report(report, torso, kept, head)
        path = body_fit.save(fit, args.avatar_id, root)
    except (OSError, ValueError) as e:
        print(f"Could not make a body fit: {e}")
        return 1
    print(f"{fit.name or args.avatar_id}: eyes {fit.eye_height:.3f} m, arm {fit.arm_length:.3f} m, "
          f"shoulders {fit.shoulder_half_width * 2:.3f} m wide, head {fit.head_half_width * 2:.3f} m wide, {len(fit.torso)} torso slices; "
          f"resting arms hang {fit.hang_out_deg:.0f} degrees out from her sides")
    if kept:
        print("kept from the existing file: " + ", ".join(f"{k}={v}" for k, v in sorted(kept.items())))
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
