# Luna's animations in Blender

Scripts that run inside Blender without opening its window (`blender -b ... --python <script> -- <args>`).
Blender is at `D:\blend\blender.exe` (5.3.1). Her model and every render stay under `D:\Unity\Export\blender`
and out of git: the model's licence forbids passing its files on.

| Script | What it does |
|---|---|
| `import_model.py <model.fbx> <out_dir>` | Loads her model, reports the skeleton, saves `yumeka.blend` and one still. Run once. |
| `preview_clip.py <tracks.json> <out_dir> <texture_dir> [stills]` | Plays a tracks file on her and renders stills plus an mp4. `LUNA_VIDEO=0` for stills only, `LUNA_CAM_DEG` / `LUNA_CAM_DIST` move the camera. |
| `make_idle.py <name> <out.json> [pose_source.json at_seconds]` | Authors an idle for her own skeleton and writes it as a tracks file. `main_idle` is built from nothing; `hip_idle`, `cute_idle` and `smug_idle` take a pose from another tracks file, hold it, and add a sway (`STYLES` in the script), with her feet and any hand resting on her kept in place. |
| `export_tracks.py <out.json> <name> [source.json]` | Writes a keyed animation in an open `.blend` as a tracks file; with a source file it reports the round-trip difference. |

A tracks file is what `LunaAnimSetup.cs` in the Unity project bakes into her avatar: per frame the hips offset, then
for every bone its world rotation away from the rest pose, in Unity's axes. Put it in
`D:\Unity\Export\avatars\anims\src` and list it in `Plan()` as a `"vroid"` entry (same loader).

Round trip checked on 27 Dec: Unity data to Blender and back differs by at most 0.455 degrees on any bone.

Her idles as built on 27 Dec:

- `main_idle`: no pose source.
- `hip_idle`: pose from `D:\Unity\Export\avatars\anims\src\vroid_model_pose.json` at 1.95 s (hand on her hip).
- `smug_idle`: the same pose and second as `hip_idle`; the arm on her hip is mirrored to the other side, so both hands are on her hips, with her chest out and chin up.
- `cute_idle`: pose from `D:\Unity\Export\blender\src\made_cute_idle.json` at 0 s (hands behind her back; `LunaMadeClips.cs` writes that file).

`preview_clip.py` also takes `LUNA_STILL_FRAMES=25,73` for stills at exact frames, and `LUNA_FACE` for the face she wears in the render: one of her avatar's face clips (a Unity `.anim`), or a JSON file `{name: clip path or {face shape: 0..100}}`. With several names in the file it renders one close-up of each instead of a video, which is how a new face is tried out before it goes on the avatar (`LunaFaceSetup.cs`, `Own`, then `LunaFaceSetup.BatchOwn`).

Example (the main idle):

```
D:\blend\blender.exe -b D:\Unity\Export\blender\yumeka.blend --python scripts\blender\make_idle.py -- main_idle D:\Unity\Export\blender\made\main_idle.json
D:\blend\blender.exe -b D:\Unity\Export\blender\yumeka.blend --python scripts\blender\preview_clip.py -- D:\Unity\Export\blender\made\main_idle.json D:\Unity\Export\blender\made D:\Unity\Projects\LunaAvatars\Assets\Yumeka\Texture 4
```
