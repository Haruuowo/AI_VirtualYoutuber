# Luna's animations in Blender

Scripts that run inside Blender without opening its window (`blender -b ... --python <script> -- <args>`).
Blender is at `D:\blend\blender.exe` (5.3.1). Her model and every render stay under `D:\Unity\Export\blender`
and out of git: the model's licence forbids passing its files on.

| Script | What it does |
|---|---|
| `import_model.py <model.fbx> <out_dir>` | Loads her model, reports the skeleton, saves `yumeka.blend` and one still. Run once. |
| `preview_clip.py <tracks.json> <out_dir> <texture_dir> [stills]` | Plays a tracks file on her and renders stills plus an mp4. `LUNA_VIDEO=0` for stills only, `LUNA_CAM_DEG` / `LUNA_CAM_DIST` move the camera. |
| `make_idle.py <name> <out.json>` | Authors an idle for her own skeleton (layered motion, feet planted) and writes it as a tracks file. |
| `export_tracks.py <out.json> <name> [source.json]` | Writes a keyed animation in an open `.blend` as a tracks file; with a source file it reports the round-trip difference. |

A tracks file is what `LunaAnimSetup.cs` in the Unity project bakes into her avatar: per frame the hips offset, then
for every bone its world rotation away from the rest pose, in Unity's axes. Put it in
`D:\Unity\Export\avatars\anims\src` and list it in `Plan()` as a `"vroid"` entry (same loader).

Round trip checked on 27 Dec: Unity data to Blender and back differs by at most 0.455 degrees on any bone.

Example (the main idle):

```
D:\blend\blender.exe -b D:\Unity\Export\blender\yumeka.blend --python scripts\blender\make_idle.py -- main_idle D:\Unity\Export\blender\made\main_idle.json
D:\blend\blender.exe -b D:\Unity\Export\blender\yumeka.blend --python scripts\blender\preview_clip.py -- D:\Unity\Export\blender\made\main_idle.json D:\Unity\Export\blender\made D:\Unity\Projects\LunaAvatars\Assets\Yumeka\Texture 4
```
