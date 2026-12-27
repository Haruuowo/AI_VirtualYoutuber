# Blender, headless: write the armature's keyed animation as the tracks JSON LunaAnimSetup bakes from
# (per frame: hips offset from rest, then per bone the world rotation away from rest, Unity axes).
#   blender -b some.blend --python export_tracks.py -- out.json name [compare_with_source.json]
import sys, json, math
import bpy
from mathutils import Quaternion, Vector

args = sys.argv[sys.argv.index("--") + 1:]
out_path, name = args[:2]
compare = args[2] if len(args) > 2 else ""
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
scene = bpy.context.scene

def vrm_name(bone: str) -> str:
    side = {"_L": "left", "_R": "right"}.get(bone[-2:])
    if not side:
        return bone[0].lower() + bone[1:]
    part = bone[:-2]
    part = {"ThumbProximal": "ThumbMetacarpal", "ThumbIntermediate": "ThumbProximal", "Toe": "Toes"}.get(part, part)
    return side + part

BODY = ["Hips", "Spine", "Chest", "Neck", "Head"]
for s in ("_L", "_R"):
    BODY += [p + s for p in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toe")]
    BODY += [f + j + s for f in ("Thumb", "Index", "Middle", "Ring", "Little") for j in ("Proximal", "Intermediate", "Distal")]
bones = [b for b in BODY if b in arm.data.bones]
rest = {b: arm.data.bones[b].matrix_local.to_quaternion() for b in bones}
hips_rest = arm.data.bones["Hips"].head_local.copy()
stride = 3 + 4 * len(bones)
data = []
frames = scene.frame_end - scene.frame_start + 1
for f in range(scene.frame_start, scene.frame_end + 1):
    scene.frame_set(f)
    dg = bpy.context.evaluated_depsgraph_get()
    pose = arm.evaluated_get(dg).pose.bones
    o = pose["Hips"].matrix.translation - hips_rest
    data += [-o.x, o.z, -o.y]
    for b in bones:
        d = pose[b].matrix.to_quaternion() @ rest[b].inverted()
        data += [d.x, -d.z, d.y, d.w]
fps = scene.render.fps
tr = {"name": name, "source": "Blender (" + bpy.path.basename(bpy.data.filepath) + ")", "fps": float(fps), "seconds": round((frames - 1) / fps, 4),
      "hips_height": 0.0, "bones": [vrm_name(b) for b in bones], "stride": stride, "frames": frames, "data": [round(v, 5) for v in data]}
json.dump(tr, open(out_path, "w", encoding="utf-8"))
print("LUNA-BL wrote", out_path, frames, "frames,", len(bones), "bones")

if compare:
    src = json.load(open(compare, encoding="utf-8-sig"))
    col = {b: i for i, b in enumerate(src["bones"])}
    worst, where = 0.0, ""
    for f in range(min(frames, src["frames"])):
        for i, b in enumerate(tr["bones"]):
            if b not in col: continue
            a = data[f * stride + 3 + 4 * i: f * stride + 7 + 4 * i]
            s = src["data"][f * src["stride"] + 3 + 4 * col[b]: f * src["stride"] + 7 + 4 * col[b]]
            dot = abs(sum(x * y for x, y in zip(a, s)))
            ang = math.degrees(2 * math.acos(min(1.0, dot)))
            if ang > worst: worst, where = ang, f"{b} frame {f}"
    print("LUNA-BL round trip: worst rotation difference %.3f degrees (%s)" % (worst, where))
