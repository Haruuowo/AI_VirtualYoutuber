# Luna: plans

What we intend to do next, in order. Loose ideas go in [IDEAS.md](IDEAS.md); this file is the short list we have agreed on.

Last updated: 2026-12-26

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
| 1a | Rewrite her character text for the new tone. It must stay inside the 2,900-character cap (now 2,898), so this is a rewrite, not an addition. | Not started |
| 1b | A "who I am" sheet: her favourites, things she can't stand, obsessions and running bits, pulled into a reply only when the topic comes up, each with a cool-down so nothing gets repeated. Stops her liking a game on Monday and hating it on Tuesday. | Not started. First entry: cats. |
| 1c | Her own best lines fed back as the examples she imitates. She has saved them since 25 Dec (`data/luna_best_lines.jsonl`). | Not started |
| 1d | A way for Kai to mark a reply good or bad (typed in her console, or said out loud). | Not started |
| 1e | Initiative: she starts things without being spoken to. The goal loop is off because it used up the free requests; bring it back using far fewer. | Built 26 Dec: goals cost no requests, unprompted lines capped at 6 an hour and none while Groq is out. Still switched off in `.env`; not tried live |
| 1f | Train her own small model once there is enough of her own material (see section 5). | Later |

**Rules that stay:** strictly platonic, no chatbot-style questions at the end of replies, nothing invented about real people, kind to guests.

**Decided by Kai (26 Dec):**
- She always calls him "Kai". No "dad" or "creator" as a name; the dad/creator feeling shows in how she treats him.
- She likes cats. She must not bring it up all the time: the last time she was given a favourite she repeated it constantly. A favourite only comes out when the topic is actually there, and not again for a good while after.

**Still open:** more for the sheet when Kai thinks of them (things she can't stand, one or two obsessions).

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
| 15 full-body animations inside her avatar. | Published 26 Dec; not tried live |
| Pick her standing idle (`anim 1` or `anim 2` in her console). | Kai to choose after a live look |
| Touch sensors (headpat, boop, slap, hug) and four wall rays (ahead, left, right, down ahead). | Built 26 Dec; needs one publish |
| Wall steering stays off until one live session has shown the readings are sane. | After the publish |
| More idles and emotes from Mixamo (Kai downloads, same steps as before). | Whenever wanted |
| A different avatar: possible if it comes with Unity files; a public in-game avatar would lose faces, fingers, sensors and animations. | No plan to change |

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
| Find out which longer Groq speech limit is being hit (the console now names it). | Next live session |
| Music getting through after a quiet minute (older gate rule left alone). | Watch for it |

---

## 7. Housekeeping

- Open the pull request from `luna-head-radar` to `main`.
- Remove the debug radar line from `.env` (those lines are hidden from the console now anyway).
- Clear out old agent work folders and bench renders (ask Kai before deleting anything never committed).
- A small speech glitch: sentences sometimes join with no space ("Which avatar?You mean").

---

## Next live session: what to look at

1. `anim` in her console: try the animations, compare idle 1 and 2.
2. Does she still answer "Kai." out of nowhere, or cut your sentences short?
3. Is the console easier to read? (`details` shows everything again.)
4. When Groq runs out, does the console say Gemini is answering?
5. After the sensor publish: headpat and boop reactions, and the `[walls]` readings in the log.
6. Initiative: does she do things on her own, and do the `[initiative]` lines stay at 6 an hour or fewer?
7. With two or three people: a `[group] the side she hears a voice on agreed` line (her ears passed their check), whether she looks at unnamed speakers, and whether she still says "Kai" in every reply.
