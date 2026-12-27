# Plain Python: one tracks file that plays an idle with one-shot clips cutting in on it, cross-faded the way
# her avatar does it (the idle keeps running, a clip fades in over --blend-in seconds, and when it is over
# the idle starts again from its first frame and fades in over --blend-out seconds). For previews: render
# the result with preview_clip.py to see how clips join her idle, instead of each clip alone.
#   python join_tracks.py out.json --idle main_idle.json [--between 2.4] [--blend-in 0.4] [--blend-out 0.8] clip1.json clip2.json ...
import json, math, sys

args = sys.argv[1:]
def opt(name, default):
    if name in args:
        i = args.index(name); v = args[i + 1]; del args[i:i + 2]; return v
    return default
idle_path = opt("--idle", None)
between, blend_in, blend_out = float(opt("--between", 2.4)), float(opt("--blend-in", 0.4)), float(opt("--blend-out", 0.8))
out_path, clip_paths = args[0], args[1:]
load = lambda p: json.load(open(p, encoding="utf-8-sig"))
idle, clips = load(idle_path), [load(p) for p in clip_paths]
stride, fps = idle["stride"], idle["fps"]
for c in clips:
    assert c["bones"] == idle["bones"] and c["stride"] == stride and c["fps"] == fps, "the clips must be made for the same skeleton and rate"

def row(tr, f, loop):
    f = f % (tr["frames"] - 1) if loop else min(f, tr["frames"] - 1)      # an idle's last frame is its first again
    return tr["data"][f * stride:(f + 1) * stride]

def mix(a, b, k):
    out = [a[i] + (b[i] - a[i]) * k for i in range(3)]
    for o in range(3, stride, 4):
        qa, qb = a[o:o + 4], b[o:o + 4]
        dot = sum(x * y for x, y in zip(qa, qb))
        if dot < 0.0: qb, dot = [-v for v in qb], -dot
        if dot > 0.9995: q = [x + (y - x) * k for x, y in zip(qa, qb)]
        else:
            th = math.acos(dot); sa, sb = math.sin((1 - k) * th) / math.sin(th), math.sin(k * th) / math.sin(th)
            q = [x * sa + y * sb for x, y in zip(qa, qb)]
        n = math.sqrt(sum(v * v for v in q)) or 1.0
        out += [v / n for v in q]
    return out

data, frames, idle_f = [], 0, 0
def put(r):
    global frames
    data.extend(r); frames += 1
n_in, n_out = max(1, round(blend_in * fps)), max(1, round(blend_out * fps))
for i, clip in enumerate(clips):
    for _ in range(round((between + 0.45 * (i % 3)) * fps)):          # a different wait each time: the clip cuts in anywhere in the idle
        put(row(idle, idle_f, True)); idle_f += 1
    for f in range(clip["frames"]):
        r = row(clip, f, False)
        if f < n_in:
            r = mix(row(idle, idle_f, True), r, (f + 1) / n_in); idle_f += 1
        put(r)
    last, idle_f = row(clip, clip["frames"] - 1, False), 0
    for f in range(n_out):
        put(mix(last, row(idle, idle_f, True), (f + 1) / n_out)); idle_f += 1
for _ in range(round(between * fps)):
    put(row(idle, idle_f, True)); idle_f += 1
out = dict(idle); out.update(name=opt("--name", "joined"), frames=frames, seconds=(frames - 1) / fps, data=[round(v, 5) for v in data],
                             source="join_tracks.py: " + ", ".join(c["name"] for c in clips) + " on " + idle["name"])
json.dump(out, open(out_path, "w", encoding="utf-8"))
print("joined", frames, "frames,", round(out["seconds"], 1), "s:", out["source"])
