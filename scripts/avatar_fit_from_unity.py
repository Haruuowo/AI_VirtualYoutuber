"""
Turn the Unity avatar bench report into the body fit Luna uses for that avatar.

    python scripts/avatar_fit_from_unity.py "D:/Unity/Export/avatars/Yumeka_report.json" avtr_xxxxxxxx-...

The report is what LunaAvatarSetup.cs (in the Unity avatar project) writes when it measures an avatar:
eye position, bone positions and arm length. This keeps the five numbers body fit needs (see
platforms/vrchat/body_fit.py) and writes data/avatar_fit/<avatar_id>.json. The avatar id is the one
VRChat gave the upload (it is in the scene's Pipeline Manager and in Luna's log at "/avatar/change").

    --out <folder>   write somewhere other than data/avatar_fit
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
    ap.add_argument("--out", default=None, help="folder to write to (default: data/avatar_fit)")
    args = ap.parse_args(argv)
    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8-sig"))
        fit = body_fit.from_unity_report(report)
        path = body_fit.save(fit, args.avatar_id, Path(args.out) if args.out else None)
    except (OSError, ValueError) as e:
        print(f"Could not make a body fit: {e}")
        return 1
    ref = body_fit.REFERENCE
    share = (fit.arm_length / fit.eye_height) / (ref.arm_length / ref.eye_height)
    print(f"{fit.name or args.avatar_id}: eyes {fit.eye_height:.3f} m, arm {fit.arm_length:.3f} m, "
          f"shoulders {fit.shoulder_half_width * 2:.3f} m wide; her arms are {share * 100:.0f}% of the reference body's "
          f"for her height")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
