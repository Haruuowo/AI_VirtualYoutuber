"""
Turn a VRM Animation file (.vrma) into whole-body bone tracks for Unity (not for Luna's pose stream).

    python scripts/vrma_to_bone_tracks.py VRMA_02.vrma --name vroid_greeting --start 3.9 --out D:/Unity/Export/avatars/anims/src

The Unity project has no VRM importer, so the editor script LunaAnimSetup.cs bakes these tracks into
humanoid animation clips itself: it poses the avatar's own skeleton frame by frame and lets Unity read
the pose back as muscle values. Those clips go INSIDE her avatar and are played by her whole body
(platforms/vrchat/avatar_anims.py picks one by number over OSC), unlike the head-and-hands clips of
scripts/vrma_to_motion_clip.py.

What is written, per frame: how far the hips have moved from where they rest, and for every humanoid
bone how far it has turned from the T-pose, measured in the world (so it can be put on a skeleton
whose bones are built differently). Unity's space: x = the character's right, y up, z forward.
The output is derived from the motion file: it stays out of git, like the clips.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vrma_to_motion_clip as v  # noqa: E402

FPS = 30.0


def tracks(path: Path, name: str | None = None, start: float = 0.0, end: float | None = None, fps: float = FPS) -> dict:
    idx, world, length = v.open_animation(path)
    if "hips" not in idx:
        raise ValueError("no hips in this file")
    start = max(0.0, min(float(start), length))
    end = length if end is None else max(start, min(float(end), length))
    if end - start < 2.0 / fps:
        raise ValueError(f"nothing left between {start:.2f} s and {end:.2f} s (the clip is {length:.2f} s long)")
    bones = sorted(idx)
    rest = {b: world(idx[b], None) for b in bones}
    unrest = {b: v.q_inv(rest[b][1]) for b in bones}
    count = max(2, int(round((end - start) * fps)) + 1)
    data = []
    for i in range(count):
        t = min(end, start + i / fps)
        hp = world(idx["hips"], t)[0]
        d = [hp[k] - rest["hips"][0][k] for k in range(3)]
        row = [-d[0], d[1], d[2]]                                   # glTF -> Unity: x is mirrored
        for b in bones:
            x, y, z, w = v.q_norm(v.q_mul(world(idx[b], t)[1], unrest[b]))
            row += [x, -y, -z, w]                                   # a rotation seen in the mirror
        data += [round(c, 5) for c in row]
    return {"name": name or path.stem.lower(), "source": path.name, "fps": fps, "seconds": round((count - 1) / fps, 4),
            "hips_height": round(rest["hips"][0][1], 5), "bones": bones, "stride": 3 + 4 * len(bones), "frames": count,
            "data": data}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("source", help="a .vrma file")
    ap.add_argument("--name", help="animation name; default: the file name")
    ap.add_argument("--start", type=float, default=0.0, help="seconds into the clip to start at")
    ap.add_argument("--end", type=float, default=None, help="seconds into the clip to stop at")
    ap.add_argument("--out", required=True, help="folder to write to (outside the repository)")
    args = ap.parse_args()
    clip = tracks(Path(args.source), args.name, args.start, args.end)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / (clip["name"] + ".json")
    target.write_text(json.dumps(clip), encoding="utf-8")
    print(f"{target.name}: {clip['frames']} frames, {clip['seconds']:.2f} s, {len(clip['bones'])} bones")
    return 0


if __name__ == "__main__":
    sys.exit(main())
