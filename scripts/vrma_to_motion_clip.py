"""
Turn a VRM Animation file (.vrma) into a motion clip Luna can replay (data/motion_clips/<name>.json).

    python scripts/vrma_to_motion_clip.py "D:/Unity/Clips/VRoid/vrma/VRMA_02.vrma" --name greeting
    python scripts/vrma_to_motion_clip.py <folder with .vrma files>          # every file, named after the file
    python scripts/vrma_to_motion_clip.py VRMA_02.vrma --name vroid_wave --start 3.9   # only part of a clip
    python scripts/vrma_to_motion_clip.py VRMA_02.vrma --name vroid_wave_fit --start 3.9 --arms
        # the same, plus the recorded ARM SHAPE per frame: which way each arm reaches from its own shoulder,
        # how far it is extended, and how the hand wobbles on the forearm. On a measured avatar Luna then
        # rebuilds the arm on her own proportions (platforms/vrchat/body_fit.py); use it for gestures
        # recorded on a body shaped unlike hers (a hand beside a small head, on a short arm and a big head)
    python scripts/vrma_to_motion_clip.py VRMA_02.vrma --name vroid_wave_open --start 3.9 --arms --reach 1.75
        # the same with the arm opened up: every extension times 1.75 (never past a straight arm), for a
        # gesture recorded with the elbow tucked in that should read bigger on her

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


def straighten(rows, hips, rest_offset):
    """Takes a clip's AVERAGE lean out of it. `rows` are frames of nine xyz tuples (eye, 2 head
    directions, then wrist + 2 directions per hand), `hips` the hip position per frame, `rest_offset`
    where the eyes are from the hips when the character simply stands (all in the same space).

    These clips are full-body acting and Luna only has a head and two hands on an upright body. A
    character that leans forward for the whole clip would leave a hip-height hand far behind her. So the
    body is sheared straight: her head goes back to where it is over her hips when standing, a hand at
    head height moves with the head, a hand at hip height stays by the hip, anything between moves in
    proportion. Only the average is removed, so every movement inside the clip is kept."""
    n = float(len(rows))
    hx, hy, hz = (sum(h[k] for h in hips) / n for k in range(3))
    ex, ey, ez = (sum(r[0][k] for r in rows) / n for k in range(3))
    # where her head is from her hips on average, against where it is when she stands
    dx, dy, dz = (ex - hx) - rest_offset[0], (ey - hy) - rest_offset[1], (ez - hz) - rest_offset[2]
    span = ey - hy
    for r in rows:
        for i in (0, 3, 6):
            x, y, z = r[i]
            h = 1.0 if i == 0 else (max(0.0, min(1.0, (y - hy) / span)) if span > 1e-6 else 0.0)
            r[i] = (x - hx - h * dx, y - h * dy, z - hz - h * dz)
    return rows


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


_ARM_BONES = ("UpperArm", "LowerArm", "Hand")


def q_mean(quats):
    """The average of rotations that are close to each other."""
    first, total = quats[0], [0.0, 0.0, 0.0, 0.0]
    for q in quats:
        sign = -1.0 if sum(a * b for a, b in zip(q, first)) < 0.0 else 1.0
        for k in range(4):
            total[k] += sign * q[k]
    return q_norm(tuple(total))


def arm_shapes(world, rest, idx, times, open_by: float = 1.0) -> list:
    """One row per time: per hand (left, right) the direction from the shoulder to the wrist (output
    space), the arm's extension (wrist distance over the arm's length), and where the fingers and the
    thumb point as (along the fingers, toward the thumb, out of the palm) of the hand's AVERAGE pose on
    its forearm: its wobble, with whatever it holds for the whole clip taken out. The forearm's roll
    about its own length counts as the hand's (a wave is mostly that roll with the wrist bent back, and
    in these files the lower arm bone carries it)."""
    line = [0.0, 0.0, 0.0]
    per_side = []
    for bone, side in (("left", 1.0), ("right", -1.0)):
        upper, lower, hand = (idx[bone + part] for part in _ARM_BONES)
        upper_rest, fore_rest, hand_rest = q_inv(world(upper, None)[1]), q_inv(world(lower, None)[1]), q_inv(rest[bone + "Hand"][1])
        reach, turns = [], []
        for t in times:
            (s, sr), (e, er), (w, wr) = world(upper, t), world(lower, t), world(hand, t)
            for k in range(3):
                line[k] += s[k] * side
            length = math.dist(s, e) + math.dist(e, w)
            reach.append((tuple(b - a for a, b in zip(s, w)), math.dist(s, w) / length if length > 1e-9 else 1.0))
            # the hand's turn relative to the forearm's, both measured from the T-pose (arms along x) ...
            fore = q_mul(er, fore_rest)
            on_forearm = q_mul(q_inv(fore), q_mul(wr, hand_rest))
            # ... plus the forearm's roll about its own length, out of its turn relative to the upper arm
            bend = q_mul(q_inv(q_mul(sr, upper_rest)), fore)
            roll = q_norm((bend[0], 0.0, 0.0, bend[3])) if abs(bend[0]) + abs(bend[3]) > 1e-9 else (0.0, 0.0, 0.0, 1.0)
            turns.append(q_mul(roll, on_forearm))
        per_side.append((side, reach, turns, q_inv(q_mean(turns))))
    # a character that stands turned for the whole clip: her own body faces forward
    yaw = math.atan2(-line[2], line[0])
    unturn = (0.0, math.sin(-yaw / 2.0), 0.0, math.cos(-yaw / 2.0))
    rows = []
    for i in range(len(times)):
        row = []
        for side, reach, turns, unmean in per_side:
            x, y, z = v_norm(q_rot(unturn, reach[i][0]))
            wobble = q_mul(unmean, turns[i])
            f, t = q_rot(wobble, (side, 0.0, 0.0)), q_rot(wobble, (0.0, 0.0, 1.0))    # T-pose: thumbs forward, palms down
            row += [-x, y, z, min(1.0, reach[i][1] * open_by), side * f[0], f[2], -f[1], side * t[0], t[2], -t[1]]
        rows.append([round(c, 4) for c in row])
    return rows


def open_animation(path: Path):
    """Reads a .vrma: (humanoid bone name -> node, world(node, t) -> (position, rotation) with t None = the
    rest pose, the animation's length in seconds). glTF space: y up, the character faces +z."""
    doc, blob = read_glb(path)
    nodes = doc["nodes"]
    bones = doc.get("extensions", {}).get("VRMC_vrm_animation", {}).get("humanoid", {}).get("humanBones", {})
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

    return idx, world, length


def convert(path: Path, name: str | None = None, start: float = 0.0, end: float | None = None, arms: bool = False,
            reach: float = 1.0) -> dict:
    idx, world, length = open_animation(path)
    need = ("head", "leftHand", "rightHand")
    if any(b not in idx for b in need):
        raise ValueError("no VRM humanoid head/hands in this file")
    if arms and any(side + part not in idx for side in ("left", "right") for part in _ARM_BONES):
        raise ValueError("no upper arm / lower arm bones in this file: it cannot give an arm shape")

    # Rest pose: a T-pose facing +z, the character's left arm along +x
    rest = {b: world(idx[b], None) for b in need}
    head_y = rest["head"][0][1]
    if rest["leftHand"][0][0] < 0.25 * head_y or abs(rest["leftHand"][0][1] - rest["rightHand"][0][1]) > 0.1:
        print(f"  warning: {path.name} does not rest in a T-pose; hand directions may be off", file=sys.stderr)
    unit = head_y / 1.40                       # a head joint sits about 1.40 m up on a 1.65 m character
    eye_local = (0.0, 0.065 * unit, 0.075 * unit)   # from the head joint to between the eyes, at rest

    def to_unity(v):
        return (-v[0], v[1], v[2])

    # Only part of the clip, if asked: many of these are little performances with one usable gesture in them
    start = max(0.0, min(float(start), length))
    end = length if end is None else max(start, min(float(end), length))
    if end - start < 2.0 / FPS:
        raise ValueError(f"nothing left between {start:.2f} s and {end:.2f} s (the clip is {length:.2f} s long)")
    rows, hips, fwd_sum = [], [], [0.0, 0.0, 0.0]
    count = max(2, int(round((end - start) * FPS)) + 1)
    times = [min(end, start + i / FPS) for i in range(count)]
    for t in times:
        hp, hr = world(idx["head"], t)
        d = q_mul(hr, q_inv(rest["head"][1]))                    # head turn relative to the T-pose
        eye = tuple(a + b for a, b in zip(hp, q_rot(d, eye_local)))
        row = [to_unity(eye), to_unity(q_rot(d, (0.0, 0.0, 1.0))), to_unity(q_rot(d, (0.0, 1.0, 0.0)))]
        for bone, side in (("leftHand", 1.0), ("rightHand", -1.0)):
            wp, wr = world(idx[bone], t)
            dh = q_mul(wr, q_inv(rest[bone][1]))
            row += [to_unity(wp), to_unity(q_rot(dh, (side, 0.0, 0.0))), to_unity(q_rot(dh, (0.0, -1.0, 0.0)))]
        rows.append(row)
        hips.append(to_unity(world(idx["hips"], t)[0]) if "hips" in idx else (row[0][0], 0.0, row[0][2]))
        for k in range(3):
            fwd_sum[k] += row[1][k]
    # Same as the Unity exporter: take out the clip's average look direction so she keeps eye contact
    unlook = q_inv(q_look(tuple(fwd_sum)))
    upright_eye = head_y + eye_local[1]
    rest_eye = tuple(a + b for a, b in zip(rest["head"][0], eye_local))
    rest_hips = world(idx["hips"], None)[0] if "hips" in idx else (rest_eye[0], 0.0, rest_eye[2])
    straighten(rows, hips, to_unity(tuple(a - b for a, b in zip(rest_eye, rest_hips))))
    eye_max = max(upright_eye, max(row[0][1] for row in rows))   # she never rises above standing height
    frames = []
    for row in rows:
        row[1], row[2] = q_rot(unlook, row[1]), q_rot(unlook, row[2])
        frames.append([round(c, 4) for v in row for c in v])
    label = name or path.stem.lower()
    shape = {}
    if arms:
        shape = {"arms_layout": "per hand (left, right): direction from the shoulder to the wrist xyz, extension "
                                "(wrist distance over arm length), then where the fingers and the thumb point as "
                                "(along, toward the thumb, out of the palm) of the hand's average pose on its forearm",
                 "arms": arm_shapes(world, rest, idx, times, reach if math.isfinite(reach) and reach > 0.0 else 1.0)}
        if shape["arms"] and reach != 1.0:
            shape["arms_reach"] = reach
    return {
        "name": label,
        "source": f"{path.name} (VRM Animation), converted by scripts/vrma_to_motion_clip.py",
        "credit": "Character animation credits to pixiv Inc.'s VRoid Project" if "vrma_" in path.stem.lower() else "",
        "fps": FPS, "length": round(end - start, 4),
        "eye_height": round(eye_max, 4), "bind_eye_height": round(upright_eye, 4),
        "layout": "eye xyz, head forward xyz, head up xyz, then per hand (left, right): wrist xyz, "
                  "finger direction xyz, palm normal xyz",
        "frames": frames,
        **shape,
    }


def write(clip: dict, out_dir: Path = OUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / (clip["name"].lower().replace(" ", "_") + ".json")
    head = {k: v for k, v in clip.items() if k not in ("frames", "arms")}
    body = json.dumps(head, indent=2, ensure_ascii=False)[:-2] + ',\n  "frames": [\n'
    body += ",\n".join("    " + json.dumps(f) for f in clip["frames"]) + "\n  ]"
    if "arms" in clip:
        body += ',\n  "arms": [\n' + ",\n".join("    " + json.dumps(f) for f in clip["arms"]) + "\n  ]"
    body += "\n}\n"
    out.write_text(body, encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("source", help="a .vrma file, or a folder of them")
    ap.add_argument("--name", help="clip name (single file only); default: the file name")
    ap.add_argument("--start", type=float, default=0.0, help="seconds into the clip to start at")
    ap.add_argument("--end", type=float, default=None, help="seconds into the clip to stop at")
    ap.add_argument("--arms", action="store_true",
                    help="also write the recorded arm shape, so a measured avatar gets the arm rebuilt on its own proportions")
    ap.add_argument("--reach", type=float, default=1.0,
                    help="with --arms: multiply how far the arms are extended (1.75 opens a tucked-in gesture); default 1 = as recorded")
    ap.add_argument("--out", default=str(OUT_DIR), help="folder to write to")
    args = ap.parse_args()
    src = Path(args.source)
    files = sorted(src.rglob("*.vrma")) if src.is_dir() else [src]
    if not files:
        print("no .vrma files found")
        return 1
    for f in files:
        try:
            clip = convert(f, args.name if len(files) == 1 else None, args.start, args.end, args.arms, args.reach)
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
