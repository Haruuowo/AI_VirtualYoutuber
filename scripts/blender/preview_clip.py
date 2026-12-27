# Blender, headless: play one of her motion tracks (the JSON LunaAnimSetup bakes from) on her model and
# render it as a video plus a few stills.   blender -b yumeka.blend --python preview_clip.py -- tracks.json out_dir tex_dir [stills]
import sys, os, json, math
import bpy
from mathutils import Quaternion, Vector, Matrix

args = sys.argv[sys.argv.index("--") + 1:]
tracks_path, out_dir, tex_dir = args[:3]
n_stills = int(args[3]) if len(args) > 3 else 6
tr = json.load(open(tracks_path, encoding="utf-8-sig"))
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
scene = bpy.context.scene

# her bones by the names the tracks use (VRM names -> this model's bones)
def bone_name(vrm: str) -> str:
    for side, tag in (("left", "_L"), ("right", "_R")):
        if vrm.startswith(side):
            part = vrm[len(side):]
            part = {"ThumbMetacarpal": "ThumbProximal", "ThumbProximal": "ThumbIntermediate", "Toes": "Toe"}.get(part, part)
            return part + tag
    return vrm[0].upper() + vrm[1:]

names = [bone_name(b) for b in tr["bones"]]
missing = [n for n in names if n not in arm.data.bones]
print("LUNA-BL bones in the tracks:", len(names), "missing on her:", missing)
col = {n: i for i, n in enumerate(names)}
rest = {b.name: b.matrix_local.to_quaternion() for b in arm.data.bones}
hips = arm.data.bones["Hips"]
print("LUNA-BL hips rest:", tuple(round(v, 3) for v in hips.head_local), "left hand:", tuple(round(v, 3) for v in arm.data.bones["Hand_L"].head_local),
      "toe:", tuple(round(v, 3) for v in arm.data.bones["Toe_L"].head_local))
scale = hips.head_local.z / tr["hips_height"] if tr.get("hips_height", 0) > 0.01 else 1.0
order = []                                   # parents before children
def walk(b):
    order.append(b)
    for c in b.children: walk(c)
for b in arm.data.bones:
    if b.parent is None: walk(b)

stride, frames, data = tr["stride"], tr["frames"], tr["data"]
mean_x = sum(data[f * stride] for f in range(frames)) / frames
mean_z = sum(data[f * stride + 2] for f in range(frames)) / frames
fps = int(round(tr["fps"]))
scene.render.fps = fps
scene.frame_start, scene.frame_end = 1, frames
for pb in arm.pose.bones:
    pb.rotation_mode = "QUATERNION"
ident = Quaternion()
for f in range(frames):
    o = f * stride
    delta = {}
    for b in order:
        if b.name in col:
            i = o + 3 + 4 * col[b.name]
            x, y, z, w = data[i:i + 4]
            d = Quaternion((w, x, z, -y))        # Unity (left-handed, y up, +z forward) -> Blender (z up, -y forward)
        else:
            d = delta[b.parent.name] if b.parent else ident
        delta[b.name] = d
        dp = delta[b.parent.name] if b.parent else ident
        pb = arm.pose.bones[b.name]
        q = rest[b.name].inverted() @ dp.inverted() @ d @ rest[b.name]
        pb.rotation_quaternion = q
        pb.keyframe_insert("rotation_quaternion", frame=f + 1)
    ux, uy, uz = data[o] - mean_x, data[o + 1], data[o + 2] - mean_z
    off = Vector((-ux, -uz, uy)) * scale
    pb = arm.pose.bones["Hips"]
    pb.location = rest["Hips"].inverted() @ off
    pb.keyframe_insert("location", frame=f + 1)

# flat textures so she looks like herself
tex = {"Yumeka_Body": "Yumeka_body.png", "Yumeka_Clothes": "Yumeka_clothes.png", "Yumeka_Face": "Yumeka_face.png",
       "Yumeka_Face_Transparent": "Yumeka_face.png", "Yumeka_Hair": "Yumeka_hair.png", "Yumeka_Hair_Transparent": "Yumeka_hair.png",
       "Yumeka_Wing_Transparent": "Yumeka_clothes.png"}
for mat in bpy.data.materials:
    f = tex.get(mat.name.split(".")[0])
    if not f or not os.path.exists(os.path.join(tex_dir, f)):
        continue
    mat.use_nodes = True
    nt = mat.node_tree
    img = nt.nodes.new("ShaderNodeTexImage")
    img.image = bpy.data.images.load(os.path.join(tex_dir, f), check_existing=True)
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf:
        nt.links.new(img.outputs["Color"], bsdf.inputs["Base Color"])
    nt.nodes.active = img
for o in bpy.data.objects:                   # the big-chest and underwear-only variants are not what she wears
    if o.type == "MESH" and o.name in os.environ.get("LUNA_HIDE", "Yumeka_Cos_Jacket").split(","):
        o.hide_render = True                 # Luna does not wear the jacket

# LUNA_FACE: the face she wears in the render. One of her avatar's face clips (a Unity .anim), or a JSON
# file {name: clip path or {face shape: 0..100}}: with several names it renders one still of each and no video.
def face_shapes(spec) -> dict:
    if isinstance(spec, dict):
        return {k: float(v) / 100.0 for k, v in spec.items()}
    shapes, value = {}, 0.0
    for line in open(spec, encoding="utf-8", errors="replace"):
        line = line.strip()
        if line.startswith("value:"):
            try: value = float(line.split(":", 1)[1])
            except ValueError: pass
        elif line.startswith("attribute: blendShape."):
            shapes[line.split("blendShape.", 1)[1]] = value / 100.0
    return shapes

worn = []
def wear(label, spec):
    for kb in worn: kb.value = 0.0
    del worn[:]
    shapes = face_shapes(spec)
    missing = {k for k, v in shapes.items() if v > 0}
    for o in bpy.data.objects:
        for kb in (o.data.shape_keys.key_blocks if o.type == "MESH" and o.data.shape_keys else []):
            if kb.name in shapes:
                kb.value = shapes[kb.name]; worn.append(kb); missing.discard(kb.name)
    print("LUNA-BL face", label, ":", sum(v > 0 for v in shapes.values()), "shapes on" + (", NOT on her model: %s" % sorted(missing) if missing else ""))

face = os.environ.get("LUNA_FACE", "")
faces = {}
if face.lower().endswith(".json"):
    faces = json.load(open(face, encoding="utf-8"))
elif face:
    faces = {os.path.basename(face): face}
if len(faces) == 1:
    wear(*next(iter(faces.items())))

# LUNA_SIGN="WORDS|from_s|to_s[|width m|height m|metres in front of her]": words on a flat sign in front of her for
# that stretch of the clip. Her avatar has such a sign for "absolute cinema" (Unity: LunaPropSetup.cs); this shows it here.
sign = os.environ.get("LUNA_SIGN", "")
if sign:
    part = sign.split("|")
    words, t0, t1 = part[0], float(part[1]), float(part[2])
    width, up, front = [float(part[i]) if len(part) > i else d for i, d in ((3, 0.95), (4, 0.86), (5, 0.30))]
    font_path = "C:/Windows/Fonts/arialbd.ttf"
    font = bpy.data.fonts.load(font_path) if os.path.exists(font_path) else None
    for label, color, grow, behind in (("sign", (1, 1, 1, 1), 0.0, 0.0), ("sign_edge", (0, 0, 0, 1), 0.035, 0.004)):
        cu = bpy.data.curves.new(label, "FONT")
        cu.body, cu.align_x, cu.align_y, cu.offset = words, "CENTER", "CENTER", grow
        if font: cu.font = font
        mat = bpy.data.materials.new(label); mat.diffuse_color = color; cu.materials.append(mat)
        ob = bpy.data.objects.new(label, cu); scene.collection.objects.link(ob)
        ob.rotation_euler = (math.radians(90), 0, 0)                   # upright, facing where she faces
        ob.location = (0.0, -front + behind, up)
        bpy.context.view_layer.update()
        size = width / max(ob.dimensions.x, 1e-6) if label == "sign" else size
        f0, f1 = 1 + round(t0 * fps), 1 + round(t1 * fps)
        for at, k in ((f0 - 1, 0.0), (f0 + 3, 1.12), (f0 + 6, 1.0), (f1, 1.0), (f1 + 2, 0.0)):     # it pops in, and is gone when she lets go
            ob.scale = (size * k,) * 3
            ob.keyframe_insert("scale", frame=max(1, at))

scene.render.engine = "BLENDER_WORKBENCH"
sh = scene.display.shading
sh.light = "FLAT"; sh.color_type = "TEXTURE"; sh.show_object_outline = False
scene.view_settings.view_transform = "Standard"
scene.world = scene.world or bpy.data.worlds.new("w")
scene.world.color = (0.72, 0.78, 0.9)
scene.render.film_transparent = False
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 540, 720, 100
cam = scene.camera
if cam is None:
    cd = bpy.data.cameras.new("cam"); cam = bpy.data.objects.new("cam", cd); scene.collection.objects.link(cam); scene.camera = cam
cam.data.type = "PERSP"; cam.data.lens = 70
ang = math.radians(float(os.environ.get("LUNA_CAM_DEG", "20")))
dist = float(os.environ.get("LUNA_CAM_DIST", "3.1"))
def aim(target, rise=0.25):
    cam.location = target + Vector((math.sin(ang) * dist, -math.cos(ang) * dist, rise))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
aim(Vector((float(os.environ.get("LUNA_CAM_X", "0.0")), 0.0, float(os.environ.get("LUNA_CAM_Z", "0.68")))))     # LUNA_CAM_X: her left is +

name = tr["name"] + os.environ.get("LUNA_TAG", "")       # a tag keeps a second render of the same clip apart
os.makedirs(out_dir, exist_ok=True)
picks = [int(x) for x in os.environ.get("LUNA_STILL_FRAMES", "").split(",") if x.strip()]     # exact frames instead of an even spread
picks = picks or [1 + round(k * (frames - 1) / max(1, n_stills - 1)) for k in range(n_stills)]
if len(faces) > 1:                           # a sheet of faces: one still of each, in the order of the file
    scene.frame_set(picks[0])
    bpy.context.view_layer.update()
    aim(arm.matrix_world @ arm.pose.bones["Head"].head + Vector((0.0, 0.0, 0.075)), rise=0.0)     # the camera on her face
    scene.render.image_settings.file_format = "PNG"
    for i, (label, spec) in enumerate(faces.items()):
        wear(label, spec)
        scene.render.filepath = os.path.join(out_dir, f"{name}_face_{i:02d}.png")
        bpy.ops.render.render(write_still=True)
    print("LUNA-BL done", len(faces), "faces")
    sys.exit(0)
for k, at in enumerate(picks):
    scene.frame_set(at)
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = os.path.join(out_dir, f"{name}_still_{k}.png")
    bpy.ops.render.render(write_still=True)
if os.environ.get("LUNA_VIDEO", "1") == "1":
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = "VIDEO"       # Blender 5: video is its own media type
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"; scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "MEDIUM"
    scene.render.filepath = os.path.join(out_dir, f"{name}_")
    bpy.ops.render.render(animation=True)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_dir, f"{name}.blend"))
print("LUNA-BL done", name, frames, "frames at", fps, "fps")
