# Luna: plans

What we intend to do next, in order. Loose ideas go in [IDEAS.md](IDEAS.md); this file is the short list we have agreed on.

Last updated: 2026-12-27

---

## 1. Personality: goofy, light, fun

**What Kai wants (his words):** "more goofy light fun and banter where she doesn't become super duper mean and treats me like vedal I guess like a dad/creator".

**What that means for her:**
- **Goofy first, sassy second.** Silly, playful, a bit chaotic. The joke is usually on the situation or on herself, not a put-down.
- **Banter, not roasting.** She teases Kai, but it stays warm. No line should sting. If a tease would be mean said to a friend's face, she doesn't say it.
- **Kai is her creator, a dad figure.** Like Neuro with Vedal: she pokes fun at him, blames him for her bugs, asks him for things, shows off for him, and is quietly fond of him. Strictly family-style, never romantic.
- **Still kind to everyone else.** Guests get the fun without the teasing.

**How we get there, in order:**

| Step | What | Status |
|---|---|---|
| 1a | Rewrite her character text for the new tone. It must stay inside the 2,900-character cap (now 2,898), so this is a rewrite, not an addition. | Done 27 Dec (2,899 characters): Kai is her creator and dad figure, she teases him fondly and never puts him down. Mean style examples and "be sharper" lessons are filtered out (`luna/kindness.py`). One trial of 12 replies; the fixes made after it are not re-tried yet. Not heard live. |
| 1b | A "who I am" sheet: her favourites, things she can't stand, obsessions and running bits, pulled into a reply only when the topic comes up, each with a cool-down so nothing gets repeated. Stops her liking a game on Monday and hating it on Tuesday. | Started 27 Dec: cats, as a one-turn note when cats come up (`luna/likes.py`). No cool-down and no other entries yet. |
| 1c | Her own best lines fed back as the examples she imitates. She has saved them since 25 Dec (`data/luna_best_lines.jsonl`). | Not started |
| 1d | A way for Kai to mark a reply good or bad (typed in her console, or said out loud). | Not started |
| 1e | Initiative: she starts things without being spoken to. The goal loop is off because it used up the free requests; bring it back using far fewer. | Built 26 Dec: goals cost no requests, unprompted lines capped at 6 an hour and none while Groq is out. Still switched off in `.env`; not tried live |
| 1f | Train her own small model once there is enough of her own material (see section 5). | Later |
| 1g | Up to date on memes (Kai, 28 Dec: "feed her twitter stuff reddit in like meme subredits so shes up to date"). What was found: her "seen online" list was mostly invented by the small search model (a Naruto sushi-chef spin-off, an Elden Ring pizza glitch). The search is now told to read Know Your Meme and gaming, anime and VTuber news, to name only what it read and that fewer lines are fine; four tries gave named, findable memes each time (one looked up: "pleccative numbers" is a real December 2026 joke), though what it says the joke is can still be a guess. Lines about somebody being mocked are dropped in code. X/Twitter has no free way to read posts. Reddit refuses programs without an account (tried 28 Dec: blocked), and her search cannot open either site. | Search fixed 28 Dec (brain restart). Real joke posts built 28 Dec, off until `LUNA_JOKES=true`, see below |

**Rules that stay:** strictly platonic, no chatbot-style questions at the end of replies, nothing invented about real people, kind to guests.

**Decided by Kai (26 Dec):**
- She always calls him "Kai". No "dad" or "creator" as a name; the dad/creator feeling shows in how she treats him.
- She likes cats. She must not bring it up all the time: the last time she was given a favourite she repeated it constantly. A favourite only comes out when the topic is actually there, and not again for a good while after.

**Still open:** more for the sheet when Kai thinks of them (things she can't stand, one or two obsessions).

**Real joke posts (1g, built 28 Dec, off by default):** `luna/joke_feed.py` reads the week's top posts of two open Lemmy communities (`showerthoughts` and `dadjokes` on lemmy.world), keeps only short clean text, and with `LUNA_JOKES=true` about a third of her idle thoughts are one of them: a shower thought with her own ruling on it, or a joke told with its punchline. Each post is used once. The first real read gave 17 posts; five of those were then filtered out by hand-found rules (a crude pun, a named celebrity, a disability joke, war, crime). The filter is a word list and can still miss something, which is why it is off until Kai turns it on. Not done: using them in replies ("tell me a joke"), and a second check by her local model. Background on the sources: two free ways to give her real jokes people posted this week. (a) Reddit itself, if Kai registers a free "script" app with his own Reddit account and puts its id and secret in `.env`: the full r/Showerthoughts and r/dadjokes. (b) Without any account: Lemmy, an open Reddit-like site whose communities can be read freely (tried 28 Dec: `showerthoughts` and `dadjokes` on lemmy.world answer, only a few posts a day, and some are political or sad, so they need a filter). Picture memes are no use either way: she would only get the caption. Either source would feed her idle talk (as topic sparks) and her replies (as notes).

**29 Dec:** Kai turned the joke feed on (`LUNA_JOKES=true` in his `.env`).

**Manga marks (built 29 Dec, needs one publish, on by default):** the free BOOTH item Manga Marks by EclipseForge (eight manga symbols next to her head; Kai downloaded it) is on her avatar through Modular Avatar 1.20.2 and NDMF 1.15.4 (`Packages/`, from the author's package server, checksums matched the official listing). `LunaMangaSetup.cs` put the prefab on her and ran a trial build: parameters, menu and layers arrive, her own layers are still there, synced memory 78 of 256 bits, pre-publish check passes. `platforms/vrchat/manga_marks.py` shows a mark for a moment from what she already feels and does (annoyed: anger mark, surprised: "!", curious: "?" or light bulb, sad: sweat drop, excited or dancing: music note, a slap: anger mark, a boop: "!"), at most one every 10 s and the same one every 40 s. The heart is never used; Zzz is not brought by anything yet. Off: `VRCHAT_MANGA_MARKS=false`. The item's files and Modular Avatar stay out of git (no redistribution). After the publish her VRChat needs Action Menu > Options > OSC > Reset Config once, or the new parameters are ignored. Not seen in VRChat yet; VRChat shows particles of non-friends only to people who chose "Show Avatar". To take Modular Avatar out again: delete the two `nadena.dev.*` folders and restore `vpm-manifest.json` from `D:\Unity\Export\avatars\backup\`.

**Chat bubble detector (built 29 Dec, off by default):** `platforms/vrchat/chatbox_detect.py` runs kein5's `vrct-vox-chatbox-detector` (Hugging Face, MIT, one 20 MB ONNX file in `data/models/chatbox/`, not in git) on frames where her reader found possible chat, and keeps only text inside a bubble it found, so signs and menus stop counting as chat. `VRCHAT_CHATBOX_DETECT=log` only prints what it would drop; `true` drops it. About 0.5 s a frame on the processor, about 25 ms with `VRCHAT_CHATBOX_DETECT_DEVICE=gpu`. Only checked on a blank frame and with stand-ins: no real VRChat frame with a bubble was available. Try `log` first. Next candidate: Gureumi's VRChat avatar and name tag detector (AGPL-3.0, gated; Kai's access request is pending) to replace the general person detector behind her eyes.

---

## 2. Talking with a group

Kai wants her to converse naturally with other people, not only with him.

| What | Status |
|---|---|
| Tell Kai apart from everyone else: his words are certain (his own microphone); which body is his is a best guess. An owner tag on Kai's avatar would make it certain, if he has its Unity files. | Words: certain (his microphone). Body: built 26 Dec, from the side his voice comes from; acts only once her ears pass a live check. Not tried live |
| Look at people she cannot name. 9 of 10 guest lines came in as "Someone nearby" and none got her eyes. The piece that works out which side a voice came from (`ear_side.py`) is written but not connected. | Built 26 Dec: eyes go to the one person on that side, or a short glance if nobody is there. Acts only once her ears pass a live check. Not tried live |
| Group reply wording: she says "Kai" in nearly every reply, answers lines about her as if they were to her, and reads account tags aloud. | Built 26 Dec; not tried live |
| Live session with 2 or 3 people to see the small-circle rules built on 26 Dec. | Waiting for a session |

---

## 3. Her brain's supply of replies

| What | Status |
|---|---|
| Groq free pools: about 300 replies a day, refilling slowly. | In place |
| Gemini as an extra pool when Groq runs out. Passed a 10-line character test at about 1 second a reply. | Done 26 Dec; daily allowance of the key not known yet |
| Small local model as the last resort (slow, weaker in character). | Done 26 Dec |
| A counter in her console showing how many requests are left. | Not started |
| Pay per use on Groq, if long sessions still run out. | Kai's decision |

---

## 4. Her body

| What | Status |
|---|---|
| Full-body animations inside her avatar (16 now). The VRoid ones play right since the arms-only layer was removed. | Seen live 27 Dec |
| Three idles: a main one with her hands down (`anim 19`, 3 to 5 minutes), and two changes from it, 1 to 2 minutes each, after which she returns to the main one: hand on hip held with a hip sway (`anim 18`) and hands behind her back (`anim 17`). An idle fades in over 0.8 s. She keeps the idle while she talks and while she turns; only walking or an arm gesture ends it, and it is back in about a second. All three were re-made in Blender the same evening (section 4b). | The maths versions were published 27 Dec 16:46; the Blender versions need one more publish and a restart of her VRChat. Not seen live |
| Lean and stare (`anim 16`): she bends toward you slowly, creeps closer, straightens up. Her body decides when. | Built 27 Dec; needs the publish below |
| Her hands move while she talks: six small gestures (`anim 21` to `26`: one hand out, both hands, a raised finger, a hand on her chest, a peace sign, two little fists) cut in on her main idle, picked by her mood, and she goes back to the idle after each. The other idles keep still while she talks. Off: `VRCHAT_TALK_GESTURES=false`. | Built 27 Dec; needs the publish below |
| Emotes her body adds by itself (no new brain tags): a giggle behind her hand when she says "haha" (`anim 29`), a pout with a foot stamp on "hmph" (`anim 30`), and the "absolute cinema" pose with the words on a sign in front of her when she says it (`anim 27`). Now and then her mood alone brings a giggle or a pout. An emote wears its own face for as long as it plays, also while she talks (every other gesture leaves her face to the sentence); off: `VRCHAT_EMOTE_FACES=false`. Off: `VRCHAT_EMOTES=false`. | Built 27 Dec; needs the publish below |
| A clap made for her own body (`anim 28`): her palms meet, five quick claps. It replaces the stock clap that was broken. | Built 27 Dec; needs the publish below |
| The seven VRoid emotes fitted to her body. Measured before: her feet were 2 to 3.5 cm under the floor in four of them, and fingertips up to 7 cm inside her head or chest in five. Now her feet are on the floor and her hands stay outside her. Her skirt is not part of this (it swings on its own in VRChat). | Built 27 Dec; needs the publish below |
| Ten more faces on her avatar (26 to 35: two giggles, two pouts, three surprised, three deadpan). Giggle, pout and the cinema pose wear one each already; the rest wait for Kai's pick from the sheet (`D:\Unity\Export\blender\made\faces\pick_faces.png`). A pick is a change in her notes only, no publish. | Built 27 Dec; needs the publish below |
| Her hands in quiet moments: in her main idle, about twice a minute, a peace sign beside her face with one foot popping up behind her (`anim 31`), her index fingertips tapping together with a shy sway (`anim 32`) or two little "yes!" fists in front of her chest with a bounce (`anim 33`), then back to the idle. Never while she talks. The peace sign and the fist come with a smile. The held idles (hip, cute, smug) keep their hands as they are. Off: `VRCHAT_IDLE_FIDGETS=false`; pace: `VRCHAT_IDLE_FIDGET_S`. | Built 27 Dec; needs the publish below |
| A girlier, cuter body (Kai, 27 Dec: "more girly", "more cutesy"): her stand has knees and toes a little in, elbows tucked, hands flared out beside her skirt and a little more hip sway; her talking gestures keep the elbows at her ribs and the hands at chest height, with a head and chest tilt, a hip pop and a small bounce on each beat. All fourteen clips that start from her stand were rebuilt on it (main idle, six talking gestures, three fidgets, clap, giggle, pout, cinema pose). The held idles (hip, cute, smug), the VRoid emotes and the stock ones are as they were. Going back: the old clips are in `D:\Unity\Export\avatars\backup\src_before_girly`. | Built 27 Dec; needs the publish below |
| Less robotic (Kai, 27 Dec: "more fluid like not robotic"): her main idle and her ten gestures are now played through a follow-through pass (`luna_rig.fluid`). A hand she raises goes up a little quicker, arrives with one small bounce and settles; how it is turned, and her fingers, trail her wrist; it comes down looser than it went up; her other arm sways a little with her body; her hips and chest ease into each lean. Each gesture is 0.35 s longer, for the settle. The clap, giggle and pout keep their own hand-made timing. Going back: `D:\Unity\Export\avatars\backup\src_before_fluid`. | Built 27 Dec; needs the publish below |
| Her own wave, cheer and dance (Kai, 28 Dec: the non-VRoid animations "are so stiff", and the greeting "kinda snaps to her saying hello"). The snap came from the VRoid greeting taking her whole body and head over in a quarter second from a different stance. Her wave is now `luna_wave` (`anim 34`): hand up beside her cheek with the elbow in, a quick little wave, a lean in and a head tilt; it starts and ends in her stand, fades in over 0.4 s and her head stays on the person. `luna_cheer` (`anim 35`): a small dip, both arms up in a V, three bounces on her toes. `luna_dance` (`anim 36`, loops): hips left and right once a second, paws at her chest, then arms swaying overhead. The stiff Mixamo and stock clips are off her avatar (1 happy_idle, 3 waving, 4 waving_both, 12 dance, 13 cheer, 14 clap, 15 backflip); their numbers stay unused and nothing else was renumbered. The VRoid greeting is still `anim 6`. | Built 28 Dec; needs a publish, then a restart of her VRChat and her brain |
| No blush, and a wink for her peace sign (Kai, 28 Dec: "give the idle peace a different face", "Don't give her the blush pls"). Eight of the avatar's own faces reddened her cheeks (Big_Smile, Joy, Niya, Waru, Puku-, Angry, Be-, Tehepero); on her avatar each now plays a copy without that (`LunaFaceSetup.cs`, `NoBlush`; the avatar's own clips are untouched). Her notes no longer switch the separate blush on for soft lines, a headpat or the blush gesture. Three winks were added (faces 36 to 38: `Wink`, `Wink_Grin`, `Wink_Smile`); her peace sign wears `Wink`. Another pick is a change in her notes only. Where the blush used to be the whole reaction (a soft line, a headpat) she now shows a gentle smile of her own (`Soft_Smile`, face 39) or Nagomi. | Built 28 Dec; the same publish as the wave |
| Pat faces and a gentle cheek touch (Kai, 28 Dec, on a BOOTH touch gimmick: "remove the provocative parts and make the pat face and head"). Nothing from that package is used; it is built on her own sensors. A head pat now shows happy closed eyes (`Pat_Happy`, face 40) or Nagomi. Two new sensors, `Touch/CheekL` and `Touch/CheekR`, feel a hand or finger that rests on a cheek: the eye on that side squeezes shut (`Cheek_L` 41, `Cheek_R` 42), both cheeks at once give her `><_Hau` face, and she says one short line. A slap or a nose boop passes those sensors too, so a cheek touch only counts after 0.35 s and never right after one of those. | Built 28 Dec; the same publish. Live: check the cheek balls sit where a hand lands |
| Why two publishes failed on 27 Dec evening ("Avatar validation failed"): the picture of her "absolute cinema" sign had mip maps without "Streaming Mip Maps", which VRChat's builder refuses. Fixed in `LunaPropSetup.cs`; the avatar check (`LunaAnimCheck.Batch`) now runs the builder's own texture test, so this shows before a publish. | Fixed 27 Dec |
| After every publish Luna's VRChat has to be restarted (close her window, run `start_vrchat.bat`): it keeps wearing the old build until then, and restarting only her brain is not enough. | Published 27 Dec 14:59; her VRChat was closed, so the next start loads it |
| Touch sensors (headpat, boop, slap, hug) and four wall rays (ahead, left, right, down ahead). | Built 26 Dec; needs one publish |
| Wall steering stays off until one live session has shown the readings are sane. | After the publish |
| More idles and emotes from Mixamo (Kai downloads, same steps as before). | Whenever wanted |
| A different avatar: possible if it comes with Unity files; a public in-game avatar would lose faces, fingers, sensors and animations. | No plan to change |

---

## 4b. Polishing her animations (Blender)

**Why:** the clips made so far are built from numbers in a Unity script and checked on still pictures. That is enough for a pose, not for motion that has to feel right. Blender is where a clip can be played, scrubbed and adjusted by eye.

**What Blender is for here, and what it is not:**
- For: making and fixing animation clips on her own skeleton, and fitting preset motions (VRoid, Mixamo) to her short body.
- Not for: replacing Unity. Every clip still goes Blender -> Unity -> publish, because VRChat only takes avatars from Unity.
- Not needed for: when she does something, how long, or which face goes with it. That is Python and stays there.

**Before Blender (no install):**
1. Kai publishes and restarts her VRChat, then looks at `anim 16`, `anim 17`, the idle changes and her talking. What still looks off goes in a list here; that list decides the work below.
2. Moving previews: Unity renders each clip as a short GIF, so a clip can be judged before a publish instead of after.
3. Softer changes between idles: a longer cross-fade inside the avatar (0.25 s now) so she does not snap from one to the next.
4. Walk up, then lean: she steps to about a metre from the person before `lean_stare` starts.

**Where it stands (27 Dec, evening):** Blender 5.3.1 is installed at `D:\blend` and the pipeline works both ways. Scripts and a README are in `scripts/blender/`; her model as a `.blend` and all renders are under `D:\Unity\Export\blender`. A round trip (Unity data to Blender and back) differs by at most 0.455 degrees on any bone. Her three idles were re-made there and are baked into her avatar project, waiting for a publish: `main_idle` (weight settling from leg to leg), `hip_idle` (the hand-on-hip pose held, only her hips swaying left and right), `cute_idle` (hands behind her back, shoulders rocking). A fourth was added the same evening on Kai's request: `smug_idle` (`anim 20`: both hands on her hips, chest out, chin up, a slow weight shift), which wears a smug face for its whole turn while she is quiet (`VRCHAT_IDLE_FACE=false` turns the face off). That face is new too: "Smug_Quiet", a quiet smug smile Kai picked from a sheet of twelve, mixed from the avatar's own face shapes and added as face 25 (`LunaFaceSetup.cs`, `Own`); it is also the first choice for her smug lines now. More faces can be mixed and previewed in Blender the same way before they go on the avatar. Each can be watched as a video before publishing. Later that evening the rest of the list was made the same way and baked in: six talking gestures, a clap, a giggle and a pout (each emote by its own agent), the "absolute cinema" pose with its sign, and all seven VRoid emotes fitted to her body with a new script (`fit_tracks.py`). Finger shapes (open, fist, point, peace) are part of the rig library now and used in the gestures and the pout. Her main idle then got three small fidgets with them for its quiet moments (a peace sign, fingertips tapping together, a "yes!" fist); the held idles (hip, cute, smug) keep their hands as they are. The VRoid pack's terms were read again first: changing the motions is allowed, passing them on is not, so they stay out of git. None of this has been seen live yet.

**Setting Blender up (once):**
5. Blender from blender.org, the portable zip (about 400 MB, free, no installer) into `D:\Blender`. Needs Kai's OK for the download.
6. Her model into Blender from the FBX already in the Unity project. It stays on D: and out of git (her licence forbids passing the files on).
7. Round trip with one clip that exists (`cute_idle`): Blender -> FBX -> Unity -> her animation layer -> the avatar check. Nothing new is animated until this works end to end.

**What to make, in this order (change it after step 1):**
| Clip | Why |
|---|---|
| 2 or 3 talking gestures (one hand moving at chest height, small) | She keeps her idle while talking now, so her arms are still. These bring the life back without both hands going up. **Made 27 Dec (six).** |
| Idle polish: breathing, a weight shift, a hair tuck | The idles are what she does most of the time. |
| Clap, giggle, pout | Asked for on 27 Dec; the VRoid pack has none. **Made 27 Dec.** |
| VRoid clips fitted better (thighs clipping, the squat) | Seen live on 26 Dec. **Feet and hands fitted 27 Dec; thighs through her skirt are left to her skirt's own swing in VRChat.** |

**Who animates (decided 27 Dec):** Claude does all of it; Kai and his friend do no Blender work. So:
- Claude scripts the clips in Blender (it runs without its window, like Unity does now) and shows Kai a moving preview of each.
- Where a scripted clip is not good enough, Claude fits a free motion-capture preset to her body instead of animating from nothing.
- Kai's part stays: say what looks off, sign in where a download needs his account, and publish.

**What to expect:**
- Better: motion that flows (eased starts and stops, overlap between body parts), clips judged by watching them move, presets that fit her short body instead of clipping, and gestures made for her instead of borrowed.
- Not better: when she moves and why (Python decides), her face and fingers (already on the avatar), her tracking while walking. Blender changes none of those.
- Honest limit: scripted clips from Claude will look tidy, not hand-animated. The jump in quality comes from someone adjusting by eye, or from good motion-capture presets cleaned up.

**What it costs and what it gives:**
| Step | Cost | Gain |
|---|---|---|
| GIF previews from Unity | No install. About an hour of Claude's work. | Fewer publishes thrown away; Kai sees motion before it goes live. |
| Longer cross-fade between idles, walk-up before the lean | No install. One publish. | The snapping goes; the lean reads as "coming to you". |
| Blender set up and the round trip proven | Free. About 400 MB on D:. One session, and it can fail on the first try (bone names, scale, facing). | Every later clip can be seen and tuned before Unity. |
| Each new or polished clip | Scripted: minutes to build, one publish. By hand: an evening per clip for a beginner. | One more thing she can do that looks made for her. |
| Every publish | A few minutes of Kai's time, then her VRChat restarted. Upload size grows a little per clip (the avatar is about 10 MB). | - |
| Risk | A bad export can twist her arms or legs. The avatar check and the backups in `D:\Unity\Export\avatars\backup` catch and undo that. | - |

Money: nothing here has to be bought. Paid packs exist (below) and are optional.

**Where else animations can come from (looked up 27 Dec):**
| Source | What | Cost and terms | Fit for her |
|---|---|---|---|
| VRoid official pack (BOOTH) | The 7 we use | Free; terms on the product page | Already in |
| Mixamo | Hundreds of motion-capture clips, many idles and gestures | Free with an Adobe sign-in | Realistic, not anime; needs fitting in Blender |
| Quaternius Universal Animation Library 1 and 2 | 120+ game animations (walk, sit, emotes) as FBX | Free, CC0 (no conditions) | Game-style; a few emotes and sits could be useful |
| Bandai Namco Research motion dataset (GitHub) | About 3,000 captured moves in styles (happy, proud, tired...) as BVH | Free, non-commercial only; sources disagree on whether changing them is allowed, so read the licence file first | Stylised walks and gestures; needs Blender to convert |
| BOOTH, searching "VRMA" or "VRM Animation" with the free filter | Small sets by hobby creators (bows, reactions, a free trial capture set) | Mixed: some free, each with its own terms, often no redistribution | Closest to the VRoid pack in style; check each page |
| BOOTH paid sets, for reference | "Anime's Cute Pose set" (1,400 yen), "100STYLE Idle Pack" (300 yen, 100 standing idles), "Idle Lady & Girl" | Paid; no redistribution | The best match for the anime look, if Kai ever wants to spend |
| MMD dance motions (VMD) | Thousands of dances | Free, but most creators forbid use outside MMD or on other models | Only with a creator's clear permission |

BOOTH downloads need Kai's own sign-in; Claude can find and read the pages but not download from them.

**Rules that stay:** each new clip needs a publish. No new `[action:x]` tags (her prompt is full), so new clips hang on existing actions or on her body's own timing, each behind an env flag. The VRoid pack's terms get read again before any of its clips is edited. The avatar stays private.

---

## 4c. Doing things of her own free will (27 Dec)

Kai: "how would Luna use this on her own free will how did vedal do that". What is public about Neuro: her moves are ready-made animations that get switched on; Vedal's game kit gives her a menu of actions (a name and a one-line description each) and she picks one or none; nobody outside knows how her VRChat body is driven. Luna already had tags in her replies, word cues and dice. Added on top, all merged on `luna-head-radar`, none seen in VRChat yet:

| What | Switch | State |
|---|---|---|
| A mood that lingers: her last minute or two of talking leaves her happy, smug, shy or a bit sulky, fading over a few minutes. It makes a matching idle or fidget three times as likely (never sooner or more often), and a plain line can bring a giggle or pout that fits the mood. | `VRCHAT_MOOD=false` turns it off | On |
| She picks her own gesture for a reply from a short menu (giggle, pout, shy fingertips, little "yes!" fists, wave, clap, cheer, peace pose), by asking the small model on this PC (`llama3.2:3b`, kept in `D:\Ollama\models`). Never delays her voice; a slow or missing answer falls back to the old dice. Tried on the real model on 27 Dec. Shown the menu directly it never said "none" ("The capital of Australia is Canberra" got a gesture), so she now asks herself a yes/no question first ("does this line call for a gesture?"), and sad or worried lines are a "no" (it had made little "yes!" fists at "I'm sorry, that sounds really hard"). With that: on 20 lines the wording had never seen, 20 of 20 plain or sad lines left alone and 20 of 20 lines with a feeling let through; on 24 messy speech-style lines 22 or 23 of 24 left alone. The gesture she then picks fits about two times in three (she likes the shy fingertips too much and misses some waves). A whole pick takes 0.3 to 0.8 s with VRChat closed; not yet timed with VRChat and her voice sharing the graphics card. | `VRCHAT_BODY_PICK=true` (in `.env` since 27 Dec). Ollama has to be running when she starts. | On to try live |
| Silent reactions while she listens: giggles along with a laugh, waves at a goodbye, claps at good news, shy fingertips at a compliment, a pout when teased. Instant word rules for any line, the picker only for lines she will not answer. What others say never leaves this PC for this. Lines of one word do nothing (speech recognisers invent lone "bye" and "thank you"). | `VRCHAT_LISTEN_REACT=true` (in `.env` since 27 Dec) | On to try live |
| The walk-up stare (Kai: "she would just randomly goes to ur face stare at you", "Kinda what Neuro does"): after half a minute with nobody talking to her she picks someone she can see, walks right up, leans in and stares for a few seconds without a word, then steps back. Gives up if they walk away; ends at once when spoken to; at least 4 minutes apart; not the same person twice in a row. Only tried in a simulated room. | `VRCHAT_STARE_PRANK=false` turns it off | On |
| Eyes that focus on the person in front of her, using the distance she already estimates. VRChat's documentation says a positive eye pitch looks DOWN; her code today treats it as up, so her eyes' up and down may be reversed today. Look at that before leaving this on. | `VRCHAT_EYE_FOCUS=true` turns it on | Off until looked at live |
| She notices a returning friend, lightly, inside the greeting she would give anyway ("oh, you again"). Kept per player name: first and last time together, number of visits, last world. Never their words or voices. "Luna, forget me" or `forget <name>` in her console erases it. Open: should "forget me" also clear her older friend notes in her long-term memory? | `VRCHAT_VISITS=false` turns it off | On |
| Rock-paper-scissors with her real hand: say "rock paper scissors" or "play rps". Best of three; her throw is drawn and locked in Python before she counts down; in VR mode she holds up a fist, an open hand or a peace sign beside her face (Desktop mode: she only says it). "Stop" ends it, a minute of silence ends it quietly. Known limit: a friend's one-word answer within about a second of her own line can be taken for her echo and has to be said again (Kai's microphone is not affected); letting those through would also let her own "paper!" count as their throw. | `VRCHAT_RPS=false` turns it off | On |
| Finished or just pausing: a small free model on this PC (Smart Turn v3.2, BSD licence) judges from the sound whether you are done, so she answers a finished sentence about 0.2 s sooner and waits through a mid-sentence pause. The 8.7 MB model file is in `data/models/smart_turn/` since 27 Dec (downloaded with Kai's OK from the maker's Hugging Face page, checksum matched). Tried on six clips of the Windows computer voice: three finished sentences all judged finished, two of three cut-off ones judged not finished, about 55 ms an answer with VRChat closed (answers slower than 100 ms are ignored). Not yet heard on Kai's own voice. | `VRCHAT_TURN_END=log` is in `.env` since 27 Dec: it only prints what it would have done. `true` makes it act. | Print-only |
| A photo when asked: not built. VRChat documents how to take a photo and close its camera from outside, but not how to open it, and users report it cannot be done. One test settles it: with her camera closed, send `/usercamera/Mode` 1 to HER port 9002 and see whether it opens. | | On hold |

### Ideas from other VRChat AI characters (research, 27 Dec)

Project Gabriel Remastered (open source) is the best reference. Its licence is AGPL with extra terms on its persona: we take ideas and write our own code and prompts, never copy its files. Where Luna is already ahead: knowing who is speaking, real eye contact and personal space, looking only at her own window, starting things herself within minutes, keeping only Kai's lines in her look-back. Its sample prompt tells the character to deny being an AI: we do not copy that; Luna says she is an AI when asked.

Worth building, best first (not started):
1. Bring up an open promise the moment Kai walks in (small).
2. A size gag: she shrinks or grows for a few seconds and always goes back (VRChat supports this officially; untested with her SteamVR driver).
3. Smarter wandering on the wall sensors she already has (keep a turn for a second or two, turn around after two wall hits, notice pushing without moving). Needs the wall sensors seen live first.
4. She finishes a story or punchline: small noises do not cut her off; Kai, her name and stop phrases always do.
5. World memory without a map: visits and one short note of her own per world ("the one with the mirror maze").
6. Lessons that get stronger when they keep proving true and fade when they do not.
7. Knowing where she stands, for "meet me at the mirror": a hidden strip on her avatar that encodes her position, read from her own window, then named spots, then a walked map. Large, needs a publish, and one test first (does the strip survive in her window in VR mode?).
Also liked by Kai from the first research pass and still open: moving to the beat of music.

VRChat's rules, as the researcher read them (wording not double-checked): the OSC control Luna uses is an official feature; the Terms forbid "automated means" of using the platform, which read literally could cover an AI-run account, while the Community Guidelines only ban bots used for abuse; no official word on AI characters either way. Safest: friends or invite instances, Kai present, "AI" in her bio, no mass friending, stop when asked.

---

## 5. Training her own model (later)

She does not need viewers for this. What it needs is a few hundred examples of "someone said this, the ideal Luna reply is that".

**Where the examples come from:**
- her own VRChat sessions (already logged) and her saved best lines;
- Kai marking replies good or bad (step 1d);
- a stronger model rewriting her weak replies into what she should have said;
- lines Kai writes by hand;
- terminal chats, for topics that never come up in VRChat.

**Rules:** only Kai's lines and her own replies go in; other players' words stay out. About 100 to 200 well-chosen examples is the target; quality matters more than volume.

**Steps when ready:** collect and curate, train on Google Colab (Kai signs in and clicks Run), load the result into Ollama on the D: drive, test it against the same 10 lines used for Gemini.

**Know before starting:** training fixes character, not speed. The model still runs on this PC next to two VRChats.

---

## 6. Hearing

| What | Status |
|---|---|
| Noise no longer heard as "Kai."; a noisy room no longer uses up speech-to-text; the voice gate comes back after music trips it. | Done 26 Dec; not tried live |
| Which Groq speech limit is hit: 100 requests a day on each Whisper model, both used up 12 minutes into a session. | Found 27 Dec |
| Her own recogniser on this PC (Whisper, free) takes over when Groq is out; then Gemini; Google last. | Works live: on 27 Dec it took over at 03:06 and heard whole sentences ("Hi, is that the mirror?") |
| Music getting through after a quiet minute (older gate rule left alone). | Watch for it |

---

## 7. Housekeeping

- Open the pull request from `luna-head-radar` to `main`.
- Remove the debug radar line from `.env` (those lines are hidden from the console now anyway).
- Clear out old agent work folders and bench renders (ask Kai before deleting anything never committed).
- A small speech glitch: sentences sometimes join with no space ("Which avatar?You mean").

---

## Next live session: what to look at

1. After the publish and her VRChat restart: `anim 16` (slow lean), `anim 17`, `anim off`, then stand still and talk to her. Does she keep her idle while talking, and change idle after a few minutes without snapping?
2. Does she still answer "Kai." out of nowhere, or cut your sentences short?
3. Is the console easier to read? (`details` shows everything again.)
4. When Groq runs out, does the console say Gemini is answering? And for hearing: `[ears] ... listening with her own recogniser`, with your whole sentences coming through.
5. After the sensor publish: headpat and boop reactions, and the `[walls]` readings in the log.
6. Initiative: does she do things on her own, and do the `[initiative]` lines stay at 6 an hour or fewer?
7. With two or three people: a `[group] the side she hears a voice on agreed` line (her ears passed their check), whether she looks at unnamed speakers, and whether she still says "Kai" in every reply.
8. After the publish with the new animations: in her console `anim luna_clap`, `anim giggle`, `anim pout`, `anim absolute_cinema` (do the words show, the right way round, only during the pose?), then `anim off`, stand still and talk to her: do her hands move a little while she talks, and do her feet sit on the floor in the VRoid emotes (`anim 6`, `anim 11`)? Say something with "haha" in it to her: does she giggle with her giggle face while she talks? Then leave her alone in her main idle for a minute or two: do her hands do something small (`anim idle_peace`, `anim idle_tap`, `anim idle_yes` play them at once)? And with the girlier stand: does it look right from the side and while she walks off and stops, and in the little bounces does a sliver of thigh show through the front of her skirt (it does in the Blender previews, where her skirt is stiff; in VRChat her skirt has leg colliders)?
9. Her own free will (brain restart only, no publish): after a few teasing lines, does the console say `[mood] smug`, and does she take her smug stand or do a peace sign in the next quiet moments? Stay silent near her for a few minutes (free-roam mode): does she walk up, lean in and stare, then step back (`[will] stare prank` lines; `VRCHAT_STARE_PRANK_GAP_S=30` makes it come sooner)? How close does her face end up, and does she stop at once when you speak?
10. With `VRCHAT_LISTEN_REACT=true`: laugh out loud near her, say "okay good night everyone", tell her she is cute: giggle, wave, shy fingertips? Does she ever react to nothing?
11. With `VRCHAT_EYE_FOCUS=true`: stand 1 m and then 0.5 m in front of her (do her eyes meet yours without crossing?), then clearly higher and lower than her (do they go the right way? compare with the switch off).
12. Second visit of a friend: a light "oh, you again", not a report of dates and counts; no extra greetings when she walks into a full world; `[visits] ... erased` after "Luna, forget me".
13. With `VRCHAT_TURN_END=log` (set): count the "would have cut you off" lines over a session before setting it to `true`.
14. Rock-paper-scissors (VR mode): say "Luna, let's play rock paper scissors", answer "I had rock", and watch her right hand on "Shoot!": do the fist, open hand and peace sign read clearly? Say "stop" during a countdown. Then have a friend answer very quickly, to see how often their word is lost.
15. With `VRCHAT_BODY_PICK=true`: does she gesture at the right moments, never at plain or sad lines, and does the console show `[body] her own pick for this line: ...`?
16. After the 28 Dec publish: say hello and goodbye (does her wave come up smoothly, with her eyes staying on you?), then `anim luna_cheer`, `anim luna_dance`, `anim off`. Do her feet stay put in the cheer, and does the dance loop without a jump every 8 s?
