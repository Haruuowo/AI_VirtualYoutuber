"""VRM Animation files -> Luna's motion clips (scripts/vrma_to_motion_clip.py). A made-up file; no VRChat, no Unity."""
import json
import math
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import vrma_to_motion_clip as v  # noqa: E402
from platforms.vrchat import motion_clips as mc  # noqa: E402

tmp = tempfile.TemporaryDirectory()
out = Path(tmp.name)
# hips(0) -> head(1), leftHand(2), rightHand(3); left hand swings from T-pose to hanging down in 1 s
nodes = [{"name": "hips", "translation": [0, 1.0, 0], "children": [1, 2, 3]},
         {"name": "head", "translation": [0, 0.4, 0]},
         {"name": "lh", "translation": [0.6, 0.3, 0]},
         {"name": "rh", "translation": [-0.6, 0.3, 0]}]
times = [0.0, 1.0]
h = math.sin(math.radians(-45)); c = math.cos(math.radians(-45))
rots = [(0, 0, 0, 1), (0, 0, h, c)]            # -90 deg about +z
yaw = [(0, 0, 0, 1), (0, math.sin(math.radians(10)), 0, math.cos(math.radians(10)))]   # head turns 20 deg
blob = struct.pack("<2f", *times) + b"".join(struct.pack("<4f", *q) for q in rots) + b"".join(struct.pack("<4f", *q) for q in yaw)
doc = {"asset": {"version": "2.0"}, "nodes": nodes, "scenes": [{"nodes": [0]}],
       "buffers": [{"byteLength": len(blob)}],
       "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 8}, {"buffer": 0, "byteOffset": 8, "byteLength": 32}, {"buffer": 0, "byteOffset": 40, "byteLength": 32}],
       "accessors": [{"bufferView": 0, "componentType": 5126, "count": 2, "type": "SCALAR"},
                     {"bufferView": 1, "componentType": 5126, "count": 2, "type": "VEC4"},
                     {"bufferView": 2, "componentType": 5126, "count": 2, "type": "VEC4"}],
       "animations": [{"channels": [{"sampler": 0, "target": {"node": 2, "path": "rotation"}}, {"sampler": 1, "target": {"node": 1, "path": "rotation"}}],
                       "samplers": [{"input": 0, "output": 1}, {"input": 0, "output": 2}]}],
       "extensions": {"VRMC_vrm_animation": {"humanoid": {"humanBones": {"hips": {"node": 0}, "head": {"node": 1}, "leftHand": {"node": 2}, "rightHand": {"node": 3}}}}}}
js = json.dumps(doc).encode(); js += b" " * (-len(js) % 4); blob += b"\0" * (-len(blob) % 4)
glb = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(blob)) + struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(blob), 0x004E4942) + blob
f = out / "synthetic.vrma"; f.write_bytes(glb)
clip = v.convert(f, "synthetic")
a, b = clip["frames"][0], clip["frames"][-1]
r = lambda xs: [round(x, 2) for x in xs]
near = lambda got, want: all(abs(g - w) < 0.02 for g, w in zip(got, want))   # noqa: E731
assert near(a[9:12], [-0.6, 1.3, 0.0]) and near(a[18:21], [0.6, 1.3, 0.0])      # left hand on the character's left = -x
assert r(a[12:15]) == [-1.0, 0.0, 0.0] and r(a[21:24]) == [1.0, 0.0, 0.0]         # T-pose fingers point outwards
assert r(a[15:18])[1] == -1.0 and r(a[24:27])[1] == -1.0                           # T-pose palms down
assert r(b[12:15]) == [0.0, -1.0, 0.0] and r(b[15:18]) == [1.0, 0.0, 0.0]         # hanging: fingers down, palm inward
yaw0 = math.degrees(math.atan2(a[3], a[5])); yaw1 = math.degrees(math.atan2(b[3], b[5]))
assert abs((yaw1 - yaw0) - (-20.0)) < 0.2, (yaw0, yaw1)   # a 20 deg turn to the character's left survives (mean removed)
assert abs(yaw0 + yaw1) < 0.5
v.write(clip, out)
assert json.loads((out / "synthetic.json").read_text())["frames"][0] == a
print("conversion OK")

# Only part of a clip: the second half starts where the hand is half way down, and is half as long
half = v.convert(f, "half", start=0.5)
assert len(half["frames"]) == 31 and abs(half["length"] - 0.5) < 1e-6
mid = half["frames"][0]
assert abs(mid[12] - (-math.sqrt(0.5))) < 0.01 and abs(mid[13] - (-math.sqrt(0.5))) < 0.01, "fingers 45 degrees down at 0.5 s"
assert near(half["frames"][-1][9:], b[9:]), "the hands end where the whole clip ends"
head_yaw = [math.degrees(math.atan2(r[3], r[5])) for r in half["frames"]]
assert abs(head_yaw[0] + head_yaw[-1]) < 0.5, "the average look direction is taken from the part that is kept"
for bad in ({"start": 5.0}, {"start": 0.6, "end": 0.6}):
    try:
        v.convert(f, "none", **bad)
        raise SystemExit(f"an empty range must be refused: {bad}")
    except ValueError:
        pass
print("trimming OK")

# Straightening: these clips are full-body acting, and Luna only has a head and two hands. A character
# that leans forward for the whole clip would leave a hip-height hand far behind an upright body, so
# the clip's AVERAGE lean is taken out: head back over the hips at standing height, a hand at head
# height moves with the head, a hand at hip height stays by the hip. Movement within the clip is kept.
hips = [(0.0, 0.90, 0.10), (0.02, 0.90, 0.10)]
rows = [[(0.0, 1.20, 0.50), (0, 0, 1), (0, 1, 0), (-0.25, 0.90, 0.12), (0, -1, 0), (1, 0, 0), (0.25, 1.25, 0.55), (0, 1, 0), (0, 0, 1)],
        [(0.02, 1.22, 0.52), (0, 0, 1), (0, 1, 0), (-0.23, 0.90, 0.12), (0, -1, 0), (1, 0, 0), (0.27, 1.27, 0.57), (0, 1, 0), (0, 0, 1)]]
flat = v.straighten([[tuple(p) for p in r] for r in rows], hips, rest_offset=(0.0, 0.50, 0.0))
avg = lambda i, k: (flat[0][i][k] + flat[1][i][k]) / 2   # noqa: E731
assert abs(avg(0, 2)) < 1e-9 and abs(avg(0, 0)) < 1e-9, "on average her head is over her hips"
assert abs(avg(0, 1) - 1.40) < 1e-9, "at her standing height"
assert abs(avg(3, 2) - 0.02) < 1e-9 and abs(avg(3, 1) - 0.90) < 1e-9, "the hand by her hip stays by her hip"
assert abs(avg(6, 2) - 0.05) < 1e-9 and abs(avg(6, 1) - 1.45) < 1e-9, "the hand by her face stays by her face"
assert abs((flat[1][0][1] - flat[0][0][1]) - 0.02) < 1e-9 and abs((flat[1][6][0] - flat[0][6][0]) - 0.02) < 1e-9, "movement is kept"
assert flat[0][1] == (0, 0, 1) and flat[0][4] == (0, -1, 0), "directions are not touched"
upright = v.straighten([[tuple(p) for p in r] for r in rows], [(0.01, 0.9, 0.51)] * 2, rest_offset=(0.0, 0.31, 0.0))
assert abs(upright[0][3][2] - rows[0][3][2] + 0.51) < 1e-9 and abs(upright[0][3][1] - 0.90) < 1e-9, "an upright clip is only centred"
print("straightening OK")

# What it writes is what the player reads
clip = mc.load_clips(out)["synthetic"]
assert abs(clip.eye_height - 1.465) < 1e-3 and len(clip.sample(0.0)) == 27
not_glb = out / "junk.vrma"
not_glb.write_bytes(b"not a model")
try:
    v.convert(not_glb)
    raise SystemExit("a file that is not glTF must be refused")
except ValueError:
    pass
print("round trip OK")

# --arms: the recorded arm's shape, for a body with other proportions (body_fit.py rebuilds it on hers)
try:
    v.convert(f, "no_arms", arms=True)
    raise SystemExit("a file without arm bones cannot give an arm shape")
except ValueError:
    pass
# hips(0) -> head(1), left upper arm(2) -> lower arm(3) -> hand(4), right upper arm(5) -> lower arm(6) -> hand(7).
# In one second the left elbow bends 90 degrees (forearm forward) and the left hand turns 40 degrees on the forearm.
nodes = [{"name": "hips", "translation": [0, 1.0, 0], "children": [1, 2, 5]}, {"name": "head", "translation": [0, 0.4, 0]},
         {"name": "lu", "translation": [0.2, 0.3, 0], "children": [3]}, {"name": "ll", "translation": [0.3, 0, 0], "children": [4]},
         {"name": "lh", "translation": [0.3, 0, 0]},
         {"name": "ru", "translation": [-0.2, 0.3, 0], "children": [6]}, {"name": "rl", "translation": [-0.3, 0, 0], "children": [7]},
         {"name": "rh", "translation": [-0.3, 0, 0]}]
about_y = lambda deg: (0, math.sin(math.radians(deg / 2)), 0, math.cos(math.radians(deg / 2)))   # noqa: E731
blob = struct.pack("<2f", 0.0, 1.0) + b"".join(struct.pack("<4f", *q) for q in ((0, 0, 0, 1), about_y(-90), (0, 0, 0, 1), about_y(40)))
doc = {"asset": {"version": "2.0"}, "nodes": nodes, "scenes": [{"nodes": [0]}], "buffers": [{"byteLength": len(blob)}],
       "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 8}, {"buffer": 0, "byteOffset": 8, "byteLength": 32},
                       {"buffer": 0, "byteOffset": 40, "byteLength": 32}],
       "accessors": [{"bufferView": 0, "componentType": 5126, "count": 2, "type": "SCALAR"},
                     {"bufferView": 1, "componentType": 5126, "count": 2, "type": "VEC4"},
                     {"bufferView": 2, "componentType": 5126, "count": 2, "type": "VEC4"}],
       "animations": [{"channels": [{"sampler": 0, "target": {"node": 3, "path": "rotation"}}, {"sampler": 1, "target": {"node": 4, "path": "rotation"}}],
                       "samplers": [{"input": 0, "output": 1}, {"input": 0, "output": 2}]}],
       "extensions": {"VRMC_vrm_animation": {"humanoid": {"humanBones": {
           "hips": {"node": 0}, "head": {"node": 1}, "leftUpperArm": {"node": 2}, "leftLowerArm": {"node": 3}, "leftHand": {"node": 4},
           "rightUpperArm": {"node": 5}, "rightLowerArm": {"node": 6}, "rightHand": {"node": 7}}}}}}
js = json.dumps(doc).encode(); js += b" " * (-len(js) % 4); blob += b"\0" * (-len(blob) % 4)
f2 = out / "arms.vrma"
f2.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(blob)) + struct.pack("<II", len(js), 0x4E4F534A) + js
               + struct.pack("<II", len(blob), 0x004E4942) + blob)
assert "arms" not in v.convert(f2, "plain_arms"), "only when asked for"
shaped = v.convert(f2, "with_arms", arms=True)
assert shaped["frames"] == v.convert(f2, "with_arms")["frames"], "the frames are the same either way"
assert len(shaped["arms"]) == len(shaped["frames"]) and all(len(row) == mc.ARM_FLOATS for row in shaped["arms"])
a, b = shaped["arms"][0], shaped["arms"][-1]
k, c20, s20 = math.sqrt(0.5), math.cos(math.radians(20)), math.sin(math.radians(20))
assert near(a[0:4], [-1, 0, 0, 1.0]), a[0:4]                       # straight out to the character's left, fully extended
assert near(b[0:4], [-k, 0, k, k]), b[0:4]                         # elbow at 90 degrees: wrist out and forward, 71% extended
assert near(a[10:20], [1, 0, 0, 1.0, 1, 0, 0, 0, 1, 0]) and near(b[10:20], a[10:20])     # the right arm never moves
# the hand's wobble on the forearm, around its own average: 20 degrees toward the thumb, then 20 away from it
assert near(a[4:10], [c20, s20, 0, -s20, c20, 0]), a[4:10]
assert near(b[4:10], [c20, -s20, 0, s20, c20, 0]), b[4:10]
# --reach: a gesture recorded close to the body can be opened up; an arm is never longer than an arm
wide = v.convert(f2, "wide", arms=True, reach=1.2)["arms"]
assert abs(wide[-1][3] - 1.2 * k) < 0.02 and wide[0][3] == 1.0 and near(wide[-1][0:3], b[0:3]) and near(wide[-1][4:10], b[4:10])
got = mc.load_clip(v.write(shaped, out))
assert got.has_arms and near(got.arms_at(0.0)[0][0], [-1, 0, 0])
print("arm shape OK")

tmp.cleanup()
print("\nALL VRMA CONVERTER CHECKS PASSED")
