# Luna's animations in Blender

Scripts that run inside Blender without opening its window (`blender -b ... --python <script> -- <args>`).
Blender is at `D:\blend\blender.exe` (5.3.1). Her model and every render stay under `D:\Unity\Export\blender`
and out of git: the model's licence forbids passing its files on.

| Script | What it does |
|---|---|
| `import_model.py <model.fbx> <out_dir>` | Loads her model, reports the skeleton, saves `yumeka.blend` and one still. Run once. |
| `preview_clip.py <tracks.json> <out_dir> <texture_dir> [stills]` | Plays a tracks file on her and renders stills plus an mp4. `LUNA_VIDEO=0` for stills only, `LUNA_CAM_DEG` / `LUNA_CAM_DIST` move the camera, `LUNA_CAM_X` / `LUNA_CAM_Z` aim it (for a close-up of a hand, with `LUNA_CAM_DIST=0.75`). |
| `make_idle.py <name> <out.json> [pose_source.json at_seconds]` | Authors an idle for her own skeleton and writes it as a tracks file. `main_idle` is built from nothing; `hip_idle`, `cute_idle` and `smug_idle` take a pose from another tracks file, hold it, and add a sway (`STYLES` in the script), with her feet and any hand resting on her kept in place. |
| `export_tracks.py <out.json> <name> [source.json]` | Writes a keyed animation in an open `.blend` as a tracks file; with a source file it reports the round-trip difference. |
| `luna_rig.py` | Not run by itself: what every `make_*.py` shares. Her skeleton and measurements, easing, a solver (`solve`: local rotations plus where her feet and hands should be), hand shapes (`fingers`: relaxed, open, fist, point, peace, soft), her everyday stand (`stand`: knees and toes a little in, elbows tucked, hands flared out beside her skirt; `FEET_IN`, `TOE_IN` and `KNEE_IN` set how much, and every clip that starts from the stand must be rebuilt after a change), follow-through (`fluid`: a clip written as `rig(...)` frames is played through soft springs, so a placed hand arrives with one small bounce and settles, its turn and her fingers trail her wrist, a hanging arm swings a little with her body, and nothing starts or stops on the same frame; `FLUID` holds the numbers), a check (`check_clip`: starts and ends in her stand, feet do not slide, nothing pops) and the writer (`write_tracks`). |
| `make_gestures.py <name or all> <out.json or folder>` | Her talking gestures (`talk_open`, `talk_both`, `talk_point`, `talk_chest`, `talk_peace`, `talk_fist`), the fidgets of her quiet moments (`idle_peace`, `idle_tap`, `idle_yes`), the `absolute_cinema` pose, and her own hello, "yay!" and dance (`luna_wave`, `luna_cheer`, `luna_dance`, 28 Dec: they replace the stiff Mixamo and stock clips; the dance is a loop and has no stand at its ends). Each one-shot starts and ends in `main_idle`'s first frame, with her breathing kept on, and is kept girly: elbows tucked (`TUCK`), hands at chest height, her chest tilting toward the hand, her weight on the other leg, a small bounce on each beat. Every one is written as it should go and then played through `luna_rig.fluid`, with `TAIL` seconds added for her arm to settle (`TUNE` makes one clip crisper, as for the fingertip tap). `LUNA_CLEAR=1` prints how close her hands come to her body. |
| `make_luna_clap.py`, `make_giggle.py`, `make_pout.py` `<out.json>` | Her clap, giggle and pout, made for her own body (each by its own agent, 27 Dec). |
| `fit_tracks.py <in.json> [<out.json>]` | Fits a motion made for another body (a VRoid preset) to hers: says how far her feet are under the floor and her hands inside her, then raises her, keeps a standing foot still and flat, and moves hands out of her head and torso. One argument = measure only. |
| `join_tracks.py <out.json> --idle main_idle.json clip1.json ...` | Plain Python: an idle with one-shot clips cross-faded in and out, the way her avatar plays them. For an honest preview of talking gestures. |
| `contact_sheet.py <out.png> "label=still.png" ... [--cols 4] [--crop l,t,r,b] [--width 1800]` | Plain Python: stills side by side with labels. |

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

`preview_clip.py` can also show words on a sign in front of her: `LUNA_SIGN="ABSOLUTE CINEMA|0.55|3.75|0.9"` (words, from second, to second, width in metres). On her avatar that sign is built by `LunaPropSetup.cs`.

The VRoid presets as they came are kept in `D:\Unity\Export\avatars\anims\src_as_made`; the fitted ones replaced them in `src` on 27 Dec (`fit_tracks.py` from `src_as_made` to `src`). Their terms (read again 27 Dec) allow changing them and forbid passing them on, changed or not, so both folders stay out of git.

Example (the main idle):

```
D:\blend\blender.exe -b D:\Unity\Export\blender\yumeka.blend --python scripts\blender\make_idle.py -- main_idle D:\Unity\Export\blender\made\main_idle.json
D:\blend\blender.exe -b D:\Unity\Export\blender\yumeka.blend --python scripts\blender\preview_clip.py -- D:\Unity\Export\blender\made\main_idle.json D:\Unity\Export\blender\made D:\Unity\Projects\LunaAvatars\Assets\Yumeka\Texture 4
```
