"""
Turn a VRM Animation file (.vrma) into a motion clip Luna can replay (data/motion_clips/<name>.json).

    python scripts/vrma_to_motion_clip.py "D:/Unity/Clips/VRoid/vrma/VRMA_02.vrma" --name greeting
    python scripts/vrma_to_motion_clip.py <folder with .vrma files>          # every file, named after the file

A .vrma is a glTF binary: a T-posed skeleton plus rotation tracks. This reads it directly (no Unity, no
extra packages), works out where the head and both wrists are 60 times a second, and writes the same JSON
that the Unity exporter writes (see platforms/vrchat/motion_clips.py for how it is played, and
VRCHAT_UNITY_CLIPS for the switch). Part of the motion trial; the clips themselves are not committed.

Spaces: glTF/VRM is right-handed, y up, the character faces +z (so its LEFT is +x). The JSON uses the
Unity exporter's space: x = the character's right, y up, +z forward. So (x, y, z) -> (-x, y, z).
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from pathlib import Path

FPS = 60.0
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "motion_clips"
_COMPONENT = {5120: ("b", 127.0), 5121: ("B", 255.0), 5122: ("h", 32767.0), 5123: ("H", 65535.0), 5126: ("f", None)}
_WIDTH = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}


# ── Small quaternion / vector helpers: quaternions are (x, y, z, w), as in glTF ──────────────────────
def q_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz)


def q_inv(q):
    return (-q[0], -q[1], -q[2], q[3])


def q_norm(q):
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    return tuple(c / n for c in q)


def q_rot(q, v):
    x, y, z, w = q
    vx, vy, vz = v
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return (vx + w * tx + (y * tz - z * ty), vy + w * ty + (z * tx - x * tz), vz + w * tz + (x * ty - y * tx))


def q_nlerp(a, b, t):
    if sum(x * y for x, y in zip(a, b)) < 0.0:
        b = tuple(-c for c in b)
    return q_norm(tuple(x + (y - x) * t for x, y in zip(a, b)))


def v_norm(v):
    n = math.sqrt(sum(c * c for c in v))
    return tuple(c / n for c in v) if n > 1e-9 else (0.0, 0.0, 0.0)


def q_look(forward):
    """Rotation that turns +z to `forward` with no roll (yaw about y, then pitch)."""
    fx, fy, fz = v_norm(forward)
    yaw, pitch = math.atan2(fx, fz), -math.asin(max(-1.0, min(1.0, fy)))
    qy = (0.0, math.sin(yaw / 2), 0.0, math.cos(yaw / 2))
    qx = (math.sin(pitch / 2), 0.0, 0.0, math.cos(pitch / 2))
    return q_mul(qy, qx)


# ── Reading the file ─────────────────────────────────────────────────────────────────────────────
def read_glb(path: Path):
    raw = path.read_bytes()
    if raw[:4] != b"glTF":
        raise ValueError("not a glTF binary file")
    doc, blob, pos = None, b"", 12
    while pos + 8 <= len(raw):
        size, kind = struct.unpack_from("<II", raw, pos)
        chunk = raw[pos + 8: pos + 8 + size]
        if kind == 0x4E4F534A:
            doc = json.loads(chunk.decode("utf-8"))
        elif kind == 0x004E4942:
            blob = chunk
        pos += 8 + size
    if doc is None:
        raise ValueError("no JSON chunk")
    return doc, blob


def accessor(doc, blob, index):
    acc = doc["accessors"][index]
    view = doc["bufferViews"][acc["bufferView"]]
    code, scale = _COMPONENT[acc["componentType"]]
    width = _WIDTH[acc["type"]]
    size = struct.calcsize(code) * width
    stride = view.get("byteStride") or size
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    rows = []
    for i in range(acc["count"]):
        vals = struct.unpack_from("<" + code * width, blob, start + i * stride)
        if scale is not None and acc.get("normalized"):
            vals = tuple(max(-1.0, v / scale) for v in vals)
        rows.append(vals if width > 1 else vals[0])
    return rows


class Track:
    def __init__(self, times, values, mode):
        self.times, self.mode = times, mode
        # CUBICSPLINE stores (in-tangent, value, out-tangent) per key: keep the values, blend linearly
        self.values = values[1::3] if mode == "CUBICSPLINE" else values

    def at(self, t, rotation):
        ts, vs = self.times, self.values
        if t <= ts[0]:
            return vs[0]
        if t >= ts[-1]:
            return vs[-1]
        lo, hi = 0, len(ts) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if ts[mid] <= t else (lo, mid)
        if self.mode == "STEP":
            return vs[lo]
        k = (t - ts[lo]) / ((ts[hi] - ts[lo]) or 1.0)
        return q_nlerp(vs[lo], vs[hi], k) if rotation else tuple(a + (b - a) * k for a, b in zip(vs[lo], vs[hi]))


def convert(path: Path, name: str | None = None) -> dict:
    doc, blob = read_glb(path)
    nodes = doc["nodes"]
    bones = doc.get("extensions", {}).get("VRMC_vrm_animation", {}).get("humanoid", {}).get("humanBones", {})
    need = ("head", "leftHand", "rightHand")
    if any(b not in bones for b in need):
        raise ValueError("no VRM humanoid head/hands in this file")
    idx = {b: bones[b]["node"] for b in bones}
    parent = {c: i for i, n in enumerate(nodes) for c in n.get("children", [])}
    if not doc.get("animations"):
        raise ValueError("no animation in this file")
    anim = doc["animations"][0]
    rot_tracks, pos_tracks, length = {}, {}, 0.0
    for ch in anim["channels"]:
        samp = anim["samplers"][ch["sampler"]]
        times = accessor(doc, blob, samp["input"])
        track = Track(times, accessor(doc, blob, samp["output"]), samp.get("interpolation", "LINEAR"))
        node, what = ch["target"].get("node"), ch["target"]["path"]
        if node is None or not times:
            continue
        length = max(length, times[-1])
        if what == "rotation":
            rot_tracks[node] = track
        elif what == "translation":
            pos_tracks[node] = track

    def world(node, t):
        """World (position, rotation) of a node at time t (None = the rest pose)."""
        chain = []
        while node is not None:
            chain.append(node)
            node = parent.get(node)
        p, r, s = (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), 1.0
        for n in reversed(chain):
            lp = tuple(nodes[n].get("translation", (0.0, 0.0, 0.0)))
            lr = tuple(nodes[n].get("rotation", (0.0, 0.0, 0.0, 1.0)))
            if t is not None:
                if n in pos_tracks:
                    lp = pos_tracks[n].at(t, False)
                if n in rot_tracks:
                    lr = rot_tracks[n].at(t, True)
            off = q_rot(r, tuple(c * s for c in lp))
            p = (p[0] + off[0], p[1] + off[1], p[2] + off[2])
            r = q_norm(q_mul(r, lr))
            s *= (nodes[n].get("scale") or (1.0,))[0]
        return p, r

    # Rest pose: a T-pose facing +z, the character's left arm along +x
    rest = {b: world(idx[b], None) for b in need}
    head_y = rest["head"][0][1]
    if rest["leftHand"][0][0] < 0.25 * head_y or abs(rest["leftHand"][0][1] - rest["rightHand"][0][1]) > 0.1:
        print(f"  warning: {path.name} does not rest in a T-pose; hand directions may be off", file=sys.stderr)
    unit = head_y / 1.40                       # a head joint sits about 1.40 m up on a 1.65 m character
    eye_local = (0.0, 0.065 * unit, 0.075 * unit)   # from the head joint to between the eyes, at rest

    def to_unity(v):
        return (-v[0], v[1], v[2])

    rows, eye_max, fwd_sum = [], 0.0, [0.0, 0.0, 0.0]
    count = max(2, int(round(length * FPS)) + 1)
    for i in range(count):
        t = min(length, i / FPS)
        hp, hr = world(idx["head"], t)
        d = q_mul(hr, q_inv(rest["head"][1]))                    # head turn relative to the T-pose
        eye = tuple(a + b for a, b in zip(hp, q_rot(d, eye_local)))
        row = [to_unity(eye), to_unity(q_rot(d, (0.0, 0.0, 1.0))), to_unity(q_rot(d, (0.0, 1.0, 0.0)))]
        for bone, side in (("leftHand", 1.0), ("rightHand", -1.0)):
            wp, wr = world(idx[bone], t)
            dh = q_mul(wr, q_inv(rest[bone][1]))
            row += [to_unity(wp), to_unity(q_rot(dh, (side, 0.0, 0.0))), to_unity(q_rot(dh, (0.0, -1.0, 0.0)))]
        rows.append(row)
        eye_max = max(eye_max, row[0][1])
        for k in range(3):
            fwd_sum[k] += row[1][k]
    # Same as the Unity exporter: take out the clip's average look direction so she keeps eye contact
    unlook = q_inv(q_look(tuple(fwd_sum)))
    frames = []
    for row in rows:
        row[1], row[2] = q_rot(unlook, row[1]), q_rot(unlook, row[2])
        frames.append([round(c, 4) for v in row for c in v])
    label = name or path.stem.lower()
    return {
        "name": label,
        "source": f"{path.name} (VRM Animation), converted by scripts/vrma_to_motion_clip.py",
        "credit": "Character animation credits to pixiv Inc.'s VRoid Project" if "vrma_" in path.stem.lower() else "",
        "fps": FPS, "length": round(length, 4),
        "eye_height": round(eye_max, 4), "bind_eye_height": round(head_y + eye_local[1], 4),
        "layout": "eye xyz, head forward xyz, head up xyz, then per hand (left, right): wrist xyz, "
                  "finger direction xyz, palm normal xyz",
        "frames": frames,
    }


def write(clip: dict, out_dir: Path = OUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / (clip["name"].lower().replace(" ", "_") + ".json")
    head = {k: v for k, v in clip.items() if k != "frames"}
    body = json.dumps(head, indent=2, ensure_ascii=False)[:-2] + ',\n  "frames": [\n'
    body += ",\n".join("    " + json.dumps(f) for f in clip["frames"]) + "\n  ]\n}\n"
    out.write_text(body, encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("source", help="a .vrma file, or a folder of them")
    ap.add_argument("--name", help="clip name (single file only); default: the file name")
    ap.add_argument("--out", default=str(OUT_DIR), help="folder to write to")
    args = ap.parse_args()
    src = Path(args.source)
    files = sorted(src.rglob("*.vrma")) if src.is_dir() else [src]
    if not files:
        print("no .vrma files found")
        return 1
    for f in files:
        try:
            clip = convert(f, args.name if len(files) == 1 else None)
        except Exception as e:
            print(f"skipped {f.name}: {type(e).__name__}: {e}")
            continue
        fr = clip["frames"]
        span = lambda i: f"{min(r[i] for r in fr):.2f}..{max(r[i] for r in fr):.2f}"  # noqa: E731
        print(f"{write(clip, Path(args.out)).name}: {len(fr)} frames, {clip['length']:.2f} s, eye "
              f"{clip['eye_height']:.2f} m, right wrist height {span(19)}, left {span(10)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
