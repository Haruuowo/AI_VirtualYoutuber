# Blender, headless: import her model FBX, report its skeleton and materials, save a .blend, render one still.
import sys, os, math
import bpy
from mathutils import Vector

fbx, out_dir = sys.argv[sys.argv.index("--") + 1:][:2]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=fbx, automatic_bone_orientation=False, use_anim=False)
arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
meshes = [o for o in bpy.data.objects if o.type == "MESH"]
print("LUNA-BL armatures:", [(a.name, len(a.data.bones)) for a in arms])
print("LUNA-BL meshes:", [(m.name, len(m.data.vertices), len(m.data.shape_keys.key_blocks) if m.data.shape_keys else 0) for m in meshes])
arm = arms[0]
print("LUNA-BL armature scale/rot:", tuple(round(v, 4) for v in arm.scale), tuple(round(math.degrees(v), 1) for v in arm.rotation_euler))
names = [b.name for b in arm.data.bones]
print("LUNA-BL first bones:", names[:40])
lo, hi = Vector((1e9,) * 3), Vector((-1e9,) * 3)
for m in meshes:
    for c in m.bound_box:
        w = m.matrix_world @ Vector(c)
        lo = Vector(map(min, lo, w)); hi = Vector(map(max, hi, w))
print("LUNA-BL bounds:", tuple(round(v, 3) for v in lo), tuple(round(v, 3) for v in hi))
mats = sorted({s.material.name for m in meshes for s in m.material_slots if s.material})
print("LUNA-BL materials:", mats)
imgs = [(i.name, os.path.basename(i.filepath), i.has_data) for i in bpy.data.images]
print("LUNA-BL images:", imgs[:30])

# one still, front, flat lighting with textures if there are any
scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "FLAT"
scene.display.shading.color_type = "TEXTURE"
scene.render.resolution_x, scene.render.resolution_y = 640, 900
scene.render.film_transparent = False
height = hi.z - lo.z
cam_data = bpy.data.cameras.new("cam"); cam_data.type = "ORTHO"; cam_data.ortho_scale = height * 1.15
cam = bpy.data.objects.new("cam", cam_data); scene.collection.objects.link(cam)
cam.location = ((lo.x + hi.x) / 2, lo.y - 5.0, (lo.z + hi.z) / 2); cam.rotation_euler = (math.radians(90), 0, 0)
scene.camera = cam
world = bpy.data.worlds.new("w"); scene.world = world
scene.render.filepath = os.path.join(out_dir, "rest_front.png")
bpy.ops.render.render(write_still=True)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_dir, "yumeka.blend"))
print("LUNA-BL saved")
