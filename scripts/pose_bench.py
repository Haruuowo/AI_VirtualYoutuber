"""
Pose bench: see Luna's poses on the avatar she really wears, without VRChat.

She streams three tracked points (head and two hands) and VRChat's own IK fills in elbows, spine and legs,
so whether a pose looks right depends on the avatar. This tool is the Python half of a bench that draws
her poses on the real model in the Unity avatar project:

    1. python scripts/pose_bench.py poses --fit <data/avatar_fit/avtr_....json> --out <bench>/poses.json
         samples her idle, her resting arm poses, talking, walking, the small habits and every action in
         luna.brain.VALID_ACTIONS that has a pose, with the body fit applied the way the live stream
         applies it (--no-fit: her poses as written).
    2. Unity (batch mode, editor closed) runs LunaPoseBench.Run on that file: it puts the head on each head
         target, solves both arms the way VRChat's 3-point IK does, renders the views and writes
         <bench>/<tag>/solved.json (where every joint ended up).
    3. python scripts/pose_bench.py sheet --dir <bench>/<tag> --out <bench>/<tag>.png [--only a,b,c]
         one picture: a column per pose, a row per view.
       python scripts/pose_bench.py metrics --dir <bench>/<tag> --torso <Yumeka_torso.json>
         elbow angle, where the elbow points and how far the hand is from the torso, per pose.

Nothing here talks to VRChat, SteamVR or the network. The Unity half and its pictures stay outside the
repository (the avatar's files are not ours to redistribute).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("VRCHAT_UNITY_CLIPS", "false")     # the bench shows her written poses, not a trial clip
from platforms.vrchat import body_fit  # noqa: E402
from platforms.vrchat import natural_motion  # noqa: E402
from platforms.vrchat.vr_tracker import VirtualVRPoseController, default_eye_height  # noqa: E402

T0 = 500.0
FPS = 60.0
POSED_ACTIONS = ("wave", "point", "stick", "clap", "cheer", "hug", "shrug_big", "sassy_react", "stare_smug",
                 "blush", "headpat", "boop", "high_five", "flex", "air_punch", "squat_bounce", "dance",
                 "look_around", "crouch", "sit_floor")
ACTION_MOMENTS = (0.5, 1.2, 2.0)          # seconds into an action (hug changes phase at 0.85 s)
SHEET_POSES = ("idle", "rest_hand_on_hip", "rest_hands_front", "rest_hands_behind", "talk", "walk_a",
               "wave@1.2", "point@1.2", "cheer@1.2", "clap@1.2", "hug@0.5", "hug@2.0", "shrug_big@1.2",
               "sassy_react@1.2", "stare_smug@1.2", "blush@1.2", "high_five@1.2", "flex@1.2")


def _controller(fit, eye, seed=3):
    vr = VirtualVRPoseController(natural=True, rng=random.Random(seed))
    vr.eye_height = eye
    vr.set_body_fit(fit)
    return vr


def _run(vr, t, seconds):
    """Advance the pose stream; returns (time, last frame as streamed)."""
    out = None
    for _ in range(max(1, int(round(seconds * FPS)))):
        t += 1.0 / FPS
        out = vr._poses_or_fallback(t)
    return t, out


def _quiet(vr):
    """No glance, fidget, weight shift or change of resting pose while a pose is being sampled."""
    idle = vr._idle
    idle._next_shift = idle._next_rest = idle._next_glance = idle._next_fidget = float("inf")
    idle._shift = (0.0, 0.0)


def _fresh(fit, eye):
    vr = _controller(fit, eye)
    t, _ = _run(vr, T0, 0.1)
    _quiet(vr)
    return vr, t


def sample_poses(fit=None, eye=None):
    """[{"name", "group", "f": 21 floats as streamed}] for everything she does with her arms."""
    eye = default_eye_height() if eye is None else eye
    rows = []

    def add(name, group, floats):
        rows.append({"name": name, "group": group, "f": [round(float(v), 5) for v in floats[:21]]})

    # standing still, arms at her sides, and her other resting arm poses
    vr, t = _fresh(fit, eye)
    t, f = _run(vr, t, 4.0)
    add("idle", "idle", f)
    for rest in natural_motion.REST_POSES:
        if rest == "sides":
            continue
        vr, t = _fresh(fit, eye)
        vr._idle.rest_pose, vr._idle._rest_side = rest, 1.0
        t, f = _run(vr, t, 4.0)
        add("rest_" + rest, "idle", f)
        if rest == "hand_on_hip":                   # the one resting pose that is not the same on both sides
            vr, t = _fresh(fit, eye)
            vr._idle.rest_pose, vr._idle._rest_side = rest, -1.0
            t, f = _run(vr, t, 4.0)
            add("rest_" + rest + "_left", "idle", f)

    # talking: the moment a stroke is highest, and the old made-up rhythm (chatbox only)
    vr, t = _fresh(fit, eye)
    t, _ = _run(vr, t, 1.0)
    env = [0.0] * 12 + [min(1.0, 0.25 + 0.75 * abs(math.sin(k / 9.0))) for k in range(240)]
    vr.set_speaking(True, voiced=True)
    vr._speech_env, vr._speech_start_ts = env, t
    vr._beats = natural_motion.plan_beats(env, FPS)
    vr._talk_lead = 1
    best = None
    for _ in range(200):
        t, f = _run(vr, t, 1.0 / FPS)
        if best is None or f[15] > best[15]:
            best = f
    add("talk", "idle", best)
    vr, t = _fresh(fit, eye)
    vr.set_speaking(True)
    t, f = _run(vr, t, 2.0)
    add("talk_chatbox", "idle", f)

    # walking: both ends of the arm swing
    vr, t = _fresh(fit, eye)
    vr.set_locomotion(forward=1.0)
    t, _ = _run(vr, t, 2.0)
    frames = []
    for _ in range(90):
        t, f = _run(vr, t, 1.0 / FPS)
        frames.append(f)
    add("walk_a", "idle", min(frames, key=lambda p: p[9]))      # left hand furthest forward
    add("walk_b", "idle", max(frames, key=lambda p: p[9]))

    # small habits
    for fidget in natural_motion.FIDGETS:
        if fidget == "neck_roll":
            continue
        vr, t = _fresh(fit, eye)
        t, _ = _run(vr, t, 3.0)
        idle = vr._idle
        idle.fidget, idle._fidget_side, idle._fidget_t0, idle._fidget_len = fidget, 1.0, t, 4.0
        t, f = _run(vr, t, 2.0)
        add("fidget_" + fidget, "fidget", f)

    # every action that has a pose
    for act in POSED_ACTIONS:
        vr, t = _fresh(fit, eye)
        t, _ = _run(vr, t, 1.0)
        begin = t
        vr.current_action, vr.action_started, vr.action_until = act, begin, begin + 3.0
        for moment in ACTION_MOMENTS:
            t, f = _run(vr, t, begin + moment - t)
            add(f"{act}@{moment}", "action", f)
    return rows


# Motion-capture clips (motion_clips.py): clip file -> the action it would play for, how long that action
# lasts, the moments to look at, and the code-made pose to compare with (None = there is none).
CLIP_TRIALS = (("vroid_wave", "wave", 2.6, (0.6, 1.3, 2.0), "wave"),
               ("vroid_peace", "peace", 2.6, (0.6, 1.3, 2.0), None),
               ("vroid_gun", "finger_gun", 2.6, (0.6, 1.2, 1.9), "point"),
               ("vroid_squat", "squat_bounce", 2.4, (0.5, 1.0, 1.9), "squat_bounce"),
               ("vroid_show", "show", 4.0, (0.9, 1.9, 3.3), None),
               ("vroid_spin", "spin", 5.0, (1.5, 2.6, 3.6), None))


def sample_clips(body, folder, idle="vroid_pose", eye=None):
    """Her clips the way the live stream plays them (clip, then the body fit), next to the code-made pose."""
    from platforms.vrchat import motion_clips
    eye = default_eye_height() if eye is None else eye
    found = motion_clips.load_clips(folder)
    rows = []

    def add(name, floats):
        rows.append({"name": name, "group": "clip", "f": [round(float(v), 5) for v in floats[:21]]})

    def controller(player):
        vr = VirtualVRPoseController(natural=True, rng=random.Random(3), clips=player)
        vr.eye_height = eye
        vr.set_body_fit(body)
        t, _ = _run(vr, T0, 0.1)
        _quiet(vr)
        return vr, t

    if idle in found:
        vr, t = controller(motion_clips.ClipPlayer(found, idle=idle, actions={}))
        begin = t
        for moment in (1.2, 2.4, 3.9, 6.0):
            t, f = _run(vr, t, begin + moment - t)
            add(f"{idle}@{moment}", f)
        vr, t = controller(None)
        t, f = _run(vr, t, 3.0)
        add("code_idle", f)
    for key, act, seconds, moments, code in CLIP_TRIALS:
        if key not in found:
            continue
        for name, player, action in ((key, motion_clips.ClipPlayer(found, idle=idle, actions={act: key}), act),
                                     ("code_" + str(code), None, code)):
            if action is None:
                continue
            vr, t = controller(player)
            t, _ = _run(vr, t, 1.0)
            begin = t
            vr.current_action, vr.action_started, vr.action_until = action, begin, begin + seconds
            for moment in (moments if player is not None else moments[1:2]):
                t, f = _run(vr, t, begin + moment - t)
                add(f"{name}@{moment}" if player is not None else name, f)
    return rows


def bench_settings(body, eye=None, show=(), hide=()):
    """What the Unity half needs to know about the avatar and about VRChat's handling of her controllers
    (the same numbers the body fit works with, so the bench and the fit cannot disagree)."""
    eye = default_eye_height() if eye is None else eye
    return {"avatar": body.name, "avatar_eye": body.eye_height, "stream_eye": eye,
            "scale": round(body_fit.tracking_scale(body, eye), 4),
            "hand_pitch": body.hand_pitch_deg, "wrist_back": body.wrist_back,
            "show": list(show), "hide": list(hide), "views": views_for(body)}


def views_for(body):
    """Front, her right side (the hand most gestures use) and from behind her left shoulder, framed from
    her knees to above a raised hand. az: 0 = from the front, 90 = from her left, 180 = from behind."""
    centre = round(body.eye_height * 0.79, 3)
    dist = round(body.eye_height * 3.1, 2)
    return [{"name": "front", "az": 0.0, "el": 0.0, "dist": dist, "y": centre},
            {"name": "side", "az": -90.0, "el": 0.0, "dist": dist, "y": centre},
            {"name": "rear", "az": 140.0, "el": 15.0, "dist": dist, "y": centre}]


def write_poses(path, body, fitted=True, eye=None, show=(), hide=(), note=""):
    """`body` is the avatar's fit; `fitted` False samples her poses as written (the fit switched off)."""
    eye = default_eye_height() if eye is None else eye
    data = {"note": note or ("fitted" if fitted else "as written")}
    data.update(bench_settings(body, eye, show, hide))
    data["poses"] = sample_poses(body if fitted else None, eye)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


# ── what the Unity half solved ───────────────────────────────────────────────────────────────────
def torso_gap(point, slices, radius=0.0):
    """Metres between a point (avatar space: x right, y up, z forward) and her torso with clothes, taken
    as an ellipse per measured slice. Negative = inside. None above or below the measured part."""
    x, y, z = point
    if not slices or y < slices[0]["y"] - 0.03 or y > slices[-1]["y"] + 0.03:
        return None
    s = min(slices, key=lambda row: abs(row["y"] - y))
    a = s["half_width"]
    b = (s["front"] - s["back"]) / 2.0
    cz = (s["front"] + s["back"]) / 2.0
    u, v = x / a, (z - cz) / b
    r = math.hypot(u, v)
    if r < 1e-6:
        return -min(a, b) - radius
    # distance along the ray from the centre: good enough for a gap of a few centimetres
    return (r - 1.0) * math.hypot(x, z - cz) / r - radius


def metrics(solved, torso=None):
    """Per pose and arm: elbow angle (180 = straight), reach share, how far behind the shoulder the elbow
    is, and the gaps from wrist, fingertips and elbow to her torso."""
    slices = (torso or {}).get("slices") or []
    rows = []
    for pose in solved["poses"]:
        row = {"name": pose["name"]}
        for side in ("l", "r"):
            arm = pose[side]
            sh, el, wr, tip = arm["shoulder"], arm["elbow"], arm["wrist"], arm["tip"]
            row[side] = {
                "elbow_deg": round(arm["elbow_deg"], 1),
                "reach": round(arm["reach"], 3),
                "miss": round(arm["miss"], 3),
                "elbow_behind": round(sh[2] - el[2], 3),
                "elbow_out": round(abs(el[0]) - abs(sh[0]), 3),
                "wrist_bend": round(arm["wrist_bend"], 1),
                "wrist_gap": _r(torso_gap(wr, slices, 0.025)),
                "tip_gap": _r(torso_gap(tip, slices, 0.008)),
                "elbow_gap": _r(torso_gap(el, slices, 0.035)),
            }
        rows.append(row)
    return rows


def _r(v):
    return None if v is None else round(v, 3)


def print_metrics(rows, only=None):
    print(f"{'pose':22s} | {'elbow°':>6s} {'reach':>5s} {'behind':>6s} {'wristB':>6s} {'wrGap':>6s} {'tipGap':>6s} {'elGap':>6s}"
          f" | (right arm; left arm follows)")
    for row in rows:
        if only and row["name"] not in only:
            continue
        cells = []
        for side in ("r", "l"):
            m = row[side]
            cells.append(f"{m['elbow_deg']:6.0f} {m['reach']:5.2f} {m['elbow_behind'] * 100:5.1f}c {m['wrist_bend']:6.0f} "
                         + " ".join(f"{'  --  ' if m[k] is None else f'{m[k] * 100:5.1f}c'}" for k in ("wrist_gap", "tip_gap", "elbow_gap")))
        print(f"{row['name']:22s} | " + " | ".join(cells))


def make_sheet(folder, out, only=None, views=None, cell_w=300, title="", wrap=0):
    """One picture: a column per pose, a row per view, from the pictures Unity rendered into `folder`.
    `wrap` > 0 starts a new band of rows after that many poses."""
    from PIL import Image, ImageDraw, ImageFont
    folder = Path(folder)
    solved = json.loads((folder / "solved.json").read_text(encoding="utf-8-sig"))
    names = [p["name"] for p in solved["poses"]]
    if only:
        names = [n for n in only if n in names]
    views = views or solved["views"]
    first = Image.open(folder / f"{_safe(names[0])}_{views[0]}.png")
    cell_h = round(cell_w * first.height / first.width)
    head = 30 if title else 0
    label_h = 22
    wrap = wrap if wrap > 0 else len(names)
    bands = [names[i:i + wrap] for i in range(0, len(names), wrap)]
    band_h = cell_h * len(views) + label_h
    sheet = Image.new("RGB", (cell_w * min(wrap, len(names)), head + band_h * len(bands)), (245, 246, 248))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("arial.ttf", 15)
        big = ImageFont.truetype("arialbd.ttf", 20)
    except OSError:
        font = big = ImageFont.load_default()
    if title:
        draw.text((8, 4), title, fill=(20, 20, 30), font=big)
    for b, band in enumerate(bands):
        top = head + b * band_h
        for c, name in enumerate(band):
            for r, view in enumerate(views):
                img = Image.open(folder / f"{_safe(name)}_{view}.png").convert("RGB").resize((cell_w, cell_h), Image.LANCZOS)
                sheet.paste(img, (c * cell_w, top + r * cell_h))
            draw.text((c * cell_w + 6, top + len(views) * cell_h + 3), name, fill=(20, 20, 30), font=font)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return sheet.size


def _safe(name):
    return name.replace("@", "_at_").replace(".", "_")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Luna's pose bench (Python half)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("poses", help="write the poses she would stream")
    p.add_argument("--fit", required=True, help="the avatar's fit file (data/avatar_fit/<avatar id>.json)")
    p.add_argument("--no-fit", action="store_true", help="her poses as written (the fit file then only describes the avatar)")
    p.add_argument("--show", default="", help="comma-separated renderer objects to switch on for the pictures (a jacket)")
    p.add_argument("--hide", default="", help="comma-separated renderer objects to switch off for the pictures")
    p.add_argument("--eye", type=float, default=None, help="streamed eye height (default: what the live stream uses)")
    p.add_argument("--out", required=True)
    c = sub.add_parser("clips", help="write the poses her motion clips give, next to the code-made ones")
    c.add_argument("--fit", required=True)
    c.add_argument("--clips", default=None, help="folder of clip files (default: data/motion_clips)")
    c.add_argument("--idle", default="vroid_pose")
    c.add_argument("--hide", default="")
    c.add_argument("--out", required=True)
    s = sub.add_parser("sheet", help="contact sheet from the Unity pictures")
    s.add_argument("--dir", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--only", default=None, help="comma-separated pose names (default: the standard sheet)")
    s.add_argument("--all", action="store_true")
    s.add_argument("--views", default=None)
    s.add_argument("--cell", type=int, default=300)
    s.add_argument("--title", default="")
    s.add_argument("--wrap", type=int, default=0, help="poses per band (default: all in one)")
    m = sub.add_parser("metrics", help="numbers from what Unity solved")
    m.add_argument("--dir", required=True)
    m.add_argument("--torso", default=None, help="<name>_torso.json from the Unity bench")
    m.add_argument("--only", default=None)
    m.add_argument("--json", default=None, help="also write the numbers here")
    args = ap.parse_args(argv)

    if args.cmd == "poses":
        path = Path(args.fit)
        fit = body_fit.load(path.stem, path.parent)
        if fit is None:
            print(f"Could not read a body fit from {path}")
            return 1
        names = lambda text: [n for n in text.split(",") if n]
        data = write_poses(args.out, fit, not args.no_fit, args.eye, names(args.show), names(args.hide))
        print(f"wrote {len(data['poses'])} poses ({data['note']}, streamed eye {data['stream_eye']:.3f} m, "
              f"avatar eye {data['avatar_eye']:.3f} m, tracking scale {data['scale']:.3f}) to {args.out}")
        return 0
    if args.cmd == "clips":
        path = Path(args.fit)
        fit = body_fit.load(path.stem, path.parent)
        if fit is None:
            print(f"Could not read a body fit from {path}")
            return 1
        data = {"note": "motion clips through the body fit"}
        data.update(bench_settings(fit, None, (), [n for n in args.hide.split(",") if n]))
        data["poses"] = sample_clips(fit, args.clips, args.idle)
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(data, indent=1), encoding="utf-8")
        print(f"wrote {len(data['poses'])} poses to {args.out}: " + ", ".join(p["name"] for p in data["poses"]))
        return 0
    if args.cmd == "sheet":
        only = None if args.all else (args.only.split(",") if args.only else list(SHEET_POSES))
        size = make_sheet(args.dir, args.out, only, args.views.split(",") if args.views else None, args.cell, args.title, args.wrap)
        print(f"wrote {args.out} ({size[0]}x{size[1]})")
        return 0
    solved = json.loads((Path(args.dir) / "solved.json").read_text(encoding="utf-8-sig"))
    torso = json.loads(Path(args.torso).read_text(encoding="utf-8-sig")) if args.torso else None
    rows = metrics(solved, torso)
    print_metrics(rows, args.only.split(",") if args.only else None)
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
