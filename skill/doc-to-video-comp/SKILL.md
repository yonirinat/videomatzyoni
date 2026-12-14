---
name: doc-to-video-comp
description: Make a vertical reel (1080x1920) in an app-tile motion-graphics style from a document, price quote, website, web app, article or social post: animated graphics built from real mobile-view screenshots, with the user's talking cartoon avatar (cloned voice, pill captions) in the bottom half or full screen without it, all on free local tools. Every session starts by asking the user which web content to capture (always in mobile view) and whether to add the avatar at the bottom. It gathers web references first, captures screens in the user's own Chrome, and checks the pronunciation before any text reaches the voice model. The narration in this release is Hebrew (see "Languages"); the user is addressed in their own language. Use it whenever the user wants a reel, short or promo with the avatar or "talking character", or a video about their projects, sites, quotes or posts, e.g. "doc to video comp", "make a reel about my projects", "capture my site and make a video of it", "a video about this post", "סרטון עם האווטאר", "רילס על הפרויקטים שלי", "תצלם את האתר ותעשה ממנו סרטון", "סרטון על הפוסט הזה", even if no format is named. Prefer it over plain doc-to-video whenever the avatar, live-site screenshots or this local pipeline is involved.
---

# Doc → Video, composite

The pieces in, one reel out:

```
two questions to the user (web content to capture? avatar at the bottom?)  → intake.json
documents / URLs / posts
  → web references (refs/REFS.md)
  → screenshots, always in mobile view (media/web)
  → script (vo_script.json), edited with the humanizer skill
  → niqqud + pronunciation gate (PRONUNCIATION.md, approved)
  → cloned voice (the clock)
  → avatar yes: kit scenes (top 1080x960) + JoyVASA avatar with a LatentSync mouth (bottom)
    avatar no:  full-screen scenes (1080x1920), no avatar
  → compose: pill captions, music, SFX, −14 LUFS
  → QA numbers
  → out/video.mp4
```

Everything runs in the **engine**: `C:\path\to\engine` (call it ENGINE).
- It holds the tools, the venvs (`envs/`), the models (`avatar/tools/`), the voice reference and the avatar image.
- Every video is a folder `ENGINE/work/<slug>/`.
- `ENGINE/work/ref_avatar` is the reference production. Its scenes, plan and measurements are the house style. Read from it and copy out of it, but don't edit it for a new video.
- `ENGINE/work/ref_full` is the reference for the full-screen version without an avatar: phone screenshots inside the scenes, `local/compose_full.py`. Read it and copy from it, the same way.

## Languages

- **Talk to the user in their language.** The questions, the report and every message are in the language the user writes in. The Hebrew wording in this file is the original; say the same thing in the user's language.
- **The narration in this release is Hebrew.** These parts are Hebrew-specific today:
  - `new_project.py` writes `"lang": "he", "dir": "rtl"` and Hebrew caption fonts into the plan;
  - the pronunciation gate vocalizes Hebrew (`nikud.py`, `pron_check.py`, `references/hebrew-voice.md`);
  - `tts_takes.py` calls the voice model with `language_id="he"`;
  - `asr_words.py` checks the takes with a Hebrew Whisper model, and `vo_select.py` compares Hebrew words;
  - `compose.py` writes the credits card in Hebrew.
- **Everything else is language-independent:** web references, mobile screenshots, the scene kit, the avatar, the lip sync, the music, the mix and the QA numbers. The voice model, Chatterbox Multilingual, speaks 23 languages.
- **If the user wants the narration in another language,** say plainly that the voice steps are not adapted to it yet, and name the places above. Don't run the Hebrew gate on text in another language, and don't promise a result that hasn't been measured. Adapting them is a change to the engine's tools; agree on it with the user first.

## Every session starts with two questions

The user asked for this: at the start of **every** session that uses this skill, before step 0, ask the two questions below. Ask even when the brief seems to answer them. Never decide either one yourself. Nothing else starts until both are answered: no project, no capture, no script.

Ask them together, in one `AskUserQuestion` call with two questions, in the user's language. The Hebrew wording is the original; the English is given next to it:

1. **"מאיזה תוכן ברשת להוציא צילומי מסך? הצילום תמיד בתצוגת מובייל."** (header: "צילומים")
   - In English: "Which web content should the screenshots come from? Shots are always in mobile view." (header: "Screenshots"). The options: "The site and the bot from the brief: <names>", "No web screenshots", "I'll send links now".
   - Options built from the brief: what it already names as the first option, for example "האתר והבוט מהבריף: <names>". Then "בלי צילומי רשת". The dialog adds "Other", where the user types URLs.
   - When the brief names nothing, the options are "אשלח קישורים עכשיו" and "בלי צילומי רשת". After "אשלח קישורים עכשיו", wait for the message with the links.
   - Every item must end up as an exact URL, post, app or bot name. A vague answer ("האתר שלי") gets one follow-up question in chat.
2. **"להוסיף את האוואטאר שלך בחצי התחתון?"** (header: "אוואטאר")
   - In English: "Add your avatar in the bottom half?" (header: "Avatar"). The options: "Yes, avatar at the bottom" and "No, full screen without the avatar".
   - "כן, אוואטאר למטה": the composite. Graphics in the top 1080x960, the talking avatar below.
   - "לא, מסך מלא בלי אוואטאר": graphics over the whole 1080x1920. Reference: `work/ref_full`.

**Resuming a work folder:** when `work/<slug>/intake.json` already exists, ask anyway. Its answers go first, as "כמו בפעם הקודמת: …", so keeping them takes one click.

**No dialog:** if `AskUserQuestion` isn't available, or the user is on Remote Control, ask in the message. Put each question in its own paragraph and end the turn.

**Record the answers** in `work/<slug>/intake.json` as soon as the project exists (step 1). Also add a line to `refs/REFS.md` → "החלטות":
```json
{"asked": "2026-12-13", "capture": ["https://example.org", "WhatsApp bot: <name>"], "mobile": true, "avatar": false}
```

What the answers change:

| Answer | Changes |
|---|---|
| Capture list | Steps 2–3 cover exactly these items, all in mobile view (step 3, `references/capture.md`). "בלי צילומי רשת" skips step 3: the video uses the documents, generated images and logos. |
| Avatar yes | Steps 1–10 as written, with step 9 (`finish`). `new_project.py` already makes the composite plan. |
| Avatar no | Step 1 turns the plan into full screen. Step 8 uses full-screen scenes. Step 9b replaces step 9. The report has no SyncNet numbers. |

## What the finished product is made of

Read `references/anatomy.md` before planning a new video. In short:

| Layer | Made by | Measured target |
|---|---|---|
| Top half 1080x960: app-tile wall, push-in to a tile, title card → header pill, panel with real screenshots, return + ✓, kinetic lines, statement, CTA comments sheet | HyperFrames scenes built with the kit (`K.*`) | Something changes every 0.5–1 s; each element appears 0.1–0.2 s before the voice says it |
| Bottom half 1080x960: talking avatar (only when the user said yes; otherwise the scenes fill 1080x1920) | JoyVASA + LivePortrait, then LatentSync 1.5 redraws only the mouth | SyncNet LSE-C ≥ 4, offset within ±1 frame |
| Seam captions: red Alef-Bold on a white or dark pill at y 880–1040 | compose.py (libass) | Caption leads the voice by 0.0–0.15 s; contrast ≥ 4.3:1 |
| Voice: the user's cloned Hebrew voice | Chatterbox Multilingual from `inputs/voice_ref_clean.wav`, Phonikud niqqud, faster-whisper check | WER 0 on every clip; vowels approved before TTS |
| Music bed + SFX | ACE-Step 1.5 (`tools/music.py`) ducked under the voice; kit sound cues → `kit_sfx.py` | Music 7 dB under the voice, ducks 5 dB more while it speaks; final −14 LUFS, peak ≤ −1 dBFS |
| Credits card: 6 s | compose.py from the plan (voice, avatar, lip-sync, music, fonts, `compose.credits_extra`) + `media/credits.json` (stock images) | Every licensed source and font listed. Third-party logos and screenshots of sites that are not the user's own go into `credits_extra` by hand |

## Ground rules, and why

- **Don't change `~/.claude/skills/doc-to-video`.** The engine runs its own copy (`tools/d2v`). Change only the engine's copies.
- **Measure; don't claim to have heard.** You can't listen. Report numbers: LUFS, WER, SyncNet, caption lead, contrast. Also report what frames show. For anything only ears can judge, such as the voice timbre or the music mood, say that the user should listen.
- **Don't trade quality for convenience.** If a tool, model, login or permission is missing, stop and say exactly what to install or connect, and why.
- **Get references from the web first, then write.**
  - Names, prices and claims come from the source or the live site, never from memory.
  - Example: an organisation the user named from memory was spelled differently on its own logo.
  - Every fact, name and screenshot gets a line in `refs/REFS.md`.
- **Screenshots are always in mobile view.** The user asked for this: the reel is watched on a phone, and a mobile layout fills a vertical frame with larger text. Use `webshot.py --mobile`, the Chrome phone frame or a phone-shaped app window (step 3). Take a desktop shot only when the user asks for one by name.
- **Screenshots are the user's data. Treat them that way.**
  - Crop away headers that show the user's name or e-mail.
  - Never capture pages that list other people's data (admin lists, inboxes, CRM rows, comment threads) unless that data is redacted.
  - Pixelate third parties in social posts.
  - Never click anything that sends, posts, deletes, buys or changes settings. Navigate to read-only views instead.
- **Approve the niqqud before the voice model sees it.** The model reads the vowels literally, and the ASR check that follows can't hear vowels. "בּוּט" (but) and "בּוֹט" (bot) both transcribe as "בוט" with WER 0. Only reading the vocalized text catches this. That is why `run.py voice` refuses to run until `PRONUNCIATION.md` has been read and approved.
- **The voice is the clock.**
  - Scene lengths come from the voice layout.
  - Animations are timed with `WORD(clip, word)` and `CLIP(clip)`, never with fixed seconds.
  - If the voice changes, re-layout, rebuild, regenerate the avatar and recompose.
- **Licences:**
  - Images may be CC0, PD, CC BY or CC BY-SA only. No NC, no ND, no people and no logos in stock photos.
  - Real logos come from the brand's own site or Simple Icons and are credited.
  - The models in use are MIT, Apache-2.0 or OpenRAIL++.
  - InsightFace, used for face detection by JoyVASA and LatentSync, is non-commercial. Say so whenever the use is commercial.
- **Never delete a model, venv, cache or the user's files without asking first.** The GPU (16 GB) is shared: run one heavy job at a time (avatar, LatentSync, TTS, music) unless you have checked the free VRAM.

## Workflow

Commands run from ENGINE with the system Python: `python -I tools/...`. Each tool re-launches itself in its own venv.

### 0. Engine check (fast)

```
nvidia-smi --query-gpu=memory.used,memory.total --format=csv
python -I tools/run.py checkref work/ref_avatar      # the shared voice reference; after step 1 use work/<slug>
```
- Check the GPU memory, free disk space and the voice reference.
- A new video needs about 2 GB of disk.
- If `checkref` says FAIL, ask the user for a better recording: 10–15 s of clean speech in a quiet room.
- **No avatar picture yet?** `python -I tools/avatar_make.py <photo> --provider gemini|local` makes one from the user's own photo. Ask the user which provider, and never pick for them: `gemini` uploads the photo to Google and uses the user's own key; `local` is free and stays on the machine (FLUX.2 klein 4B, a 15 GB download on the first run). Show the user every take and let them choose one, then frame it with `tools/avatar_base.py`.

### 1. Intake: what the video shows

- **Know exactly what to show before you start.** If an item is named only vaguely ("the charity's site", "my last post") or a file isn't attached, ask for the URL, the name or the file's path. Don't pick one yourself. Pass files to `new_project.py` by their absolute path.
- **Start the project:**
  ```
  python -I tools/new_project.py <slug> <files...> --title "..."     # or: --brief "text + URLs"
  ```
  This creates `work/<slug>/` with the measured defaults: plan, fonts, icons, seed lexicon, `refs/REFS.md` and `scenes/_examples/`.
- **Write `intake.json`** with the two answers from the start of the session.
- **Avatar "no": make the plan full screen** before anything else is built, as in `work/ref_full/plan.json`:
  - `"format": {"name": "reel", "width": 1080, "height": 1920, "fps": 30}`;
  - `"safe": {"top": 269, "bottom": 672, "side": 65}` (Meta Reels);
  - `"avatar": null`.
  - Copy `work/ref_full/local/compose_full.py` to `work/<slug>/local/`. Rewrite its `credits_md()` for this video's sources: it still lists the reference video's images and the Gemini voice.
  - If `plan.compose.pill_ink` is dark (navy, black), set `plan.compose.pill_light_luma` to `0`. Otherwise dark scenes get the near-black pill, and the captions disappear (measured in ref_full).
- **Read the source like an editor.**
  - The PDF/DOCX pages are in `source/pages`, and the text is in `source/text.txt`.
  - List the **items** the video will show, usually 2–4. Examples: a bot, a web app, a site, a quote, a post.
  - For each item, note its **kind**:
    - `site`: a public website.
    - `app`: a web app behind a login.
    - `quote`: a price quote, as a PDF or a web page.
    - `info`: facts or an article from the web.
    - `social`: a post on Facebook, Instagram, LinkedIn, X or TikTok.
  - The kind decides how the item is captured (step 3).
- Write `facts.md`: every number, name and claim, with where it came from.
- **A quote has private figures.** Ask the user which ones may be said aloud or shown: the client's name, the total, VAT, payment terms. A quote is between the user and a client, so the default is to show the structure and hide the client.

### 2. Web references first (`refs/REFS.md`)

Before writing a single line of script, for every item:
1. **Find the official URL and the official name.**
   - Use WebSearch, or the URL the user gave.
   - Open the site and read the name from the logo or title.
   - Spelling mistakes in the brief are common.
2. **Verify each fact the script will state.**
   - Check prices, numbers, what the product does, dates.
   - Use the live page (WebFetch, or Chrome when the page needs a login).
   - Write the URL and the exact wording into the "עובדות שאומתו" table.
3. **Collect the visuals:**
   - The real logo or app icon (`tools/logos.py work/<slug> site <url> --out media/logos/x.png --png` or `... simple <slug> --out media/logos/x.svg`).
   - Open-licence photos only where a screenshot can't carry the scene (`tools/images.py search work/<slug> "query"`, look at the contact sheet, then `get`).
   - The look comes from `ENGINE/refs/ref4_top_example.mp4` and `STYLE-TOP.md`. Read it; don't invent a new style.
4. **Plan the shots.** For each item, decide which screens tell its story in 1–3 steps. For example: dashboard → generated test → 100 score. Also decide what must be cropped or redacted.

If something can't be verified, ask the user. Don't guess.

### 3. Capture: real screens into the project (`references/capture.md`)

Capture only the items from the first question, and always in mobile view.

| Kind | Tool | Notes |
|---|---|---|
| Public site that loads anonymously | `tools/webshot.py <work> <url> --mobile --out media/web/x.png` | iPhone viewport 390x844 CSS px @3x → 1170x2532 PNG, iOS user agent, touch; `--scroll-video --mobile` for a smooth scroll; sharpest result |
| Login, Cloudflare or a bot wall, web app, social post | Claude in Chrome in the user's own browser: the page inside a 390x844 same-origin phone frame (`references/capture.md` §3) → `tools/chrome_shots.py grab` | Mobile layout at exactly 390 CSS px, with the user's session. Measured: ≈500x1080 px phone in the shot. Don't use `resize_window` for this: Chrome stops at about 516 px wide, and the shot didn't follow the window |
| Desktop app or a WhatsApp bot | computer-use: the app window narrowed to a phone shape, zoom 150% → `tools/window_grab.ps1` → `chrome_shots.py import` | Single-pane phone layout; grabs only that window. Send only what the user approved (`references/capture.md` §4 "bot") |
| Quote as a PDF/DOCX | `d2v init` rendered the pages to `source/pages/<doc>-p01.png`…; bring each page you need in with `chrome_shots.py import <work> source/pages/<doc>-p01.png --name quote_p1 --kind quote` | Crop the price table and the totals; redact the client's name, phone, e-mail, ID and address unless the user said to show them. Scenes use only the redacted crop, never `assets/pages/…` (those pages are unredacted) |
| Info / article | Chrome or webshot of the headline and the key paragraph | Keep the source domain visible or credit it; mark the key sentence with `K.highlight` |

Then, for every raw shot:
1. **Open the raw JPG right after `grab`** and confirm it is the page you meant. `grab` takes the newest unused Chrome screenshot from any session in the last 15 minutes.
2. `chrome_shots.py grid <work> <name>` to read the pixel coordinates.
3. `chrome_shots.py crop <work> <name> --box ... [--redact ...] [--pixelate ...] --out <x>.png`.
4. `chrome_shots.py sheet <work>` and **look at the sheet**. Then open every image a scene will use at full size, including `webshot.py` PNGs: the sheet shows only the raw shots. Look for ads, chat bubbles and third-party content.

Note in `REFS.md` what was redacted and why. Before a URL goes into `REFS.md`, `credits_extra` or the report, strip any token or session id from its query string (quote links, magic links).

Never sign in for the user or type a password. If a page needs a login and the user's Chrome isn't signed in, stop and ask the user to sign in, then continue.

### 4. Script (`vo_script.json`)

- **Length:** 25–45 s, written like the reference:
  - **hook:** a number or a pain point;
  - **promise**;
  - **items one by one** ("אחת: … שתיים: …");
  - **statement:** what makes it special;
  - **"ויש עוד"**;
  - **CTA:** "כתבו לי X בתגובות" ("write X in the comments").
- **One clip per sentence:** `{id, scene, screen_text, caption, caption_emphasis}`.
  - `scene` must equal an `id` in `plan.scenes`.
  - `caption_emphasis` is a list of exact phrases from the caption, shown in the accent colour. A phrase that isn't found only warns.
  - Don't put private details from the source (`source/text.txt`, `facts.md`) into `caption` or `screen_text` unless the user agreed.
- **`caption`** holds the exact spoken words:
  - Hebrew letters only (the narration is Hebrew, see "Languages").
  - Numbers as words.
  - English product names written as they are said in Hebrew (וואטסאפ, מאנדיי).
  - `|` marks a caption line break.
- **`screen_text`** is what the graphics show (digits and Latin are fine there).
- **Edit the script with the `humanizer` skill before step 5.** It is installed next to this skill (`~/.claude/skills/humanizer`, a copy of Siqi Chen's Humanizer). Tell it who is speaking to whom, and give it the draft.
  - It looks for the marks of machine writing: a denial set up only to be corrected, a run-up before the point, a one-line moral after an example, a list padded to three, sales words. It keeps the facts, the numbers and the call to action.
  - Humanizer is written for English prose. For a script in another language, go through its pattern list yourself and rewrite in that language.
  - The hook, the numbered items and the CTA are choices of this format. Keep them.
  - After the edit, check the `caption` rules above again: the voice reads exactly what is written there.
- **Plan:** `plan.scenes` lists the clips per scene. `plan.kit.tiles` holds the wall: about 20 tiles, with the items' real icons among them. See `references/scenes.md`.

### 5. Niqqud and pronunciation gate (Hebrew narration; before any TTS)

```
python -I tools/run.py pron work/<slug>          # Phonikud + lexicon → vo_script tts → PRONUNCIATION.md
```
Read **every line** of `PRONUNCIATION.md`. The Latin line is what the model will say: `bot`, `vatsap`, `amuta ledugma`.
- **Flagged words** (WATCH, FOREIGN, BARE, names from the tiles) need a real decision. Compare each transliteration with how the word is actually said: the brand's own pronunciation, an English loanword, a name.
- **Names with no confirmed reading:** a person, an organisation, a product from the quote or the site. Ask the user in chat how each is said, and give the Latin reading so they can answer quickly. Pin it, then approve. Never approve a name on the Latin line alone.
- **A wrong reading:** pin the niqqud in `nikud_lexicon.json` (`{"בוט": "בּוֹט"}`) and run `pron` again.
- **Names of this video** (people, organisations, products) go into `pron_watch.txt`, so they are always flagged.
- **LATIN/DIGIT is an error.** Rewrite the caption in Hebrew words.
- **When every line reads right:** `python -I tools/run.py pron work/<slug> --approve`. It approves every clip, so after a change to one clip use `--approve --only vXX`.
- **Any later text change re-opens that clip.** The approval is a hash of the text.
- **Approving is your act.** It records that you read the vowels. The user's ear check of the takes still comes after the voice step (step 6).

Details, known traps and the lexicon policy are in `references/hebrew-voice.md`.

### 6. Voice

```
python -I tools/run.py voice work/<slug>        # gate → Chatterbox takes (3/clip) → faster-whisper → pick → layout
```
- **Every clip must come out "WER 0.00".**
  - A failed clip usually has a word the model swallowed or a number read wrongly.
  - Fix the caption or the lexicon, then run `voice --only vXX --force`, which re-runs the gate for that clip.
- **`VO-REVIEW.md`** lists the takes and their scores.
- **The layout** (`vo/layout.json`) now fixes the scene lengths.
- Tell the user they can listen to `vo/vXX.wav`; you can't judge timbre.

### 7. Music bed

```
python -I tools/music.py --out work/<slug>/media/music/bed.wav --seconds <layout total + 7> --takes 3   # 6 s credits card + 1 s tail
```
- Pick the best take by its objective score; never by claiming to have heard it.
- Set `plan.music_bed = {"file": "bed.wav", "credit": "מוזיקה: נוצרה מקומית עם ACE-Step 1.5 (רישיון MIT)", "source": "tools/music.py, seed N"}`.
- Use `music_bed`, not `music`: `music` is d2v's own key and would put the bed into the top render.

### 8. Scenes → build → check → look

- **Start from the closest scene in `scenes/_examples/`.** The patterns are hook, segment-with-screenshots, sweep, statement, more and cta. Recipes and the kit API are in `references/scenes.md`.
  - **Avatar "no":** start from `work/ref_full/scenes/` instead (full screen, safe zone y 269–1248). s2 has a three.js phone and s7 a CSS phone, both showing real mobile screenshots.
- **Use the screenshots from step 3** through `K.win` (one screen per voice beat) or `K.sweep` (several pages).
  - Reveal the result on the word that says it. Example: check marks pop on "ובודקת".
- **Need more than the kit?** For words split into letters, drawn lines, morphing icons, motion paths, 3D layers or a generated backdrop per beat, turn on `plan.libs` and follow `references/motion-libs.md`. Without `plan.libs` the build is unchanged.
- **Build and check:** `python -I tools/run.py top work/<slug>`. This builds and runs `check`; it does **not** render.
  - Read the `check` output: `top` keeps going after it and ends with "!! d2v check exit N" when there were problems. Fix every ERROR line.
  - Treat warnings as notes: the composition-size warnings, "film_silent" and "first_frame_empty" are expected here.
- **Look at the stills** that `d2v snap` writes to `work/<slug>/snaps/<HHMMSS>/` (the newest folder).

### 9. Finish: render, avatar, mouth, compose, QA

```
python -I tools/run.py finish work/<slug>      # add --keep-avatar only when the voice did NOT change
```
It runs, in order:
1. Build.
2. HyperFrames render of the top half.
3. Voice master.
4. Kit SFX stem.
5. JoyVASA avatar, about 1–1.5 min.
6. LatentSync mouth re-render, about 11 s of compute per second of video; it is skipped when the avatar and the voice hash are unchanged.
7. Compose to 1080x1920.
8. `qa_contact`, lip_bench and the SyncNet gate.

Then check the numbers against `references/qa.md`, and look at frames across the whole video, not just the sheet. The scenes that most often break: one whose layout got shorter, the screenshot steps, and the CTA.

### 9b. Finish without an avatar (the user answered "no")

`run.py finish` would build an avatar, so run the steps by hand:
```
python -I tools/run.py top work/<slug>                                     # build + check + snaps + SFX stem
python -I tools/d2v/d2v.py render work/<slug> --quality standard --no-deliver
python -I work/<slug>/local/compose_full.py work/<slug> --top work/<slug>/renders/<render>.mp4
envs/matte/Scripts/python.exe -I tools/qa_contact.py work/<slug>          # caption sync + contrast
```
- `compose_full.py` writes `out/video.mp4`, `out/poster.png`, `out/CREDITS.md` and `renders/compose.json`. Each run:
  - mixes the voice, SFX and the ducked music bed;
  - normalises the mix to −14 LUFS in two passes;
  - draws the pill captions inside y 269–1248;
  - adds בס"ד and the AI label.
- No credits card: the credits go into `out/CREDITS.md`. So the music bed (step 7) needs only `--seconds <layout total + 1>`.
- Targets are the same as `references/qa.md`, without SyncNet and lip sync. Measured on ref_full:
  - 35.63 s, −14.0 LUFS, peak −2.1 dBFS, music −7.4 dB;
  - captions lead the voice by +0.08 to +0.11 s;
  - lowest caption contrast 14.2:1.

### 10. Report back (in the user's language)

Send the video with SendUserFile (if it isn't available, give the absolute path of `out/video.mp4`), plus a side-by-side or a frame sheet when it helps. Say:
- What is in the video, and which real screens were captured, from where (all in mobile view), and whether it has the avatar, as the user chose.
- What was cropped or redacted. Also say that the full, uncropped Chrome screenshots are still on disk, in `media/web/raw` and in Claude's tool-results folder, in case the user wants them deleted. Don't delete them yourself.
- The measurements: length, LUFS/peak, caption lead, WER, and with the avatar also SyncNet LSE-C/offset.
- What the user should check by ear: the voice timbre and the pronunciation of the flagged words.
- Any open issue.

## Changing it after feedback

| The user says | Rerun from |
|---|---|
| A word is pronounced wrong | Lexicon → `pron --only vXX` → `--approve --only vXX` → `voice --only vXX --force` → `finish` (the avatar is rebuilt because the voice changed) |
| Change a sentence | `vo_script.json` → `pron --only vXX` → `--approve --only vXX` → `voice --only` → check scenes that use `WORD()` of that clip → `finish` |
| A visual or timing in one scene | `scenes/<id>.html` → `top` → `finish --keep-avatar` |
| New or better screenshots | Step 3 → scene → `finish --keep-avatar` |
| Music / loudness | `music.py` or `plan.compose` → `python -I tools/compose.py final work/<slug> --avatar work/<slug>/avatar/avatar_ls.mp4` |
| New voice recording | Copy to `inputs/`, `checkref`, set `plan.voice.ref`, back up `vo/`, then `pron` → `voice --force` → `finish` |
| Anything, in a full-screen video (no avatar) | The same rows, but every `finish` is step 9b: `top` → `d2v render` → `compose_full.py` → `qa_contact` |
| "Add the avatar" / "remove the avatar" | A different layout, not a tweak. Copy the work folder to a new slug and switch the plan (step 1). The scenes must be rebuilt for 1080x960 or 1080x1920. The voice, the approved niqqud, `media/` and the music can be reused |

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `run.py top` finished but the video did not change | `top` doesn't render; run `finish` |
| The render shows an old scene | `finish` builds first; if you rendered by hand, run `d2v build` first |
| Pronunciation gate exit 2 | Read `PRONUNCIATION.md`, fix, `pron --approve` |
| A take fails every time on a split word ("למאן די") | `vo_select` already joins ASR splits; otherwise rephrase |
| A babbling tail after the last word | `vo_select` cuts 0.25 s after the last ASR word; check the take |
| `compose` says peak above the limit | The limiter holds the master 0.8 dB under the target; if it persists, lower `compose.true_peak` |
| Captions come early after a pause | `snap_onsets` aligns them to the voice onset; check `qa_contact` |
| `chrome_shots grab` finds nothing | Take the screenshot with `save_to_disk: true` and grab within 15 min (`--max-age`) |
| Cloudflare page in webshot | Use Chrome (the user's session) instead |
| LatentSync waits forever | Another job holds the VRAM; it needs 5 GB free |

## Files in this skill

- `references/anatomy.md`: the reference production taken apart, layer by layer, with what made each part and the numbers.
- `references/capture.md`: web references and the mobile-view capture recipes per kind (webshot `--mobile`, the Chrome phone frame, phone-shaped app windows, privacy, crops).
- `references/hebrew-voice.md`: niqqud, the pronunciation gate, lexicon policy, known traps, ASR checks.
- `references/scenes.md`: kit API, scene recipes, how screenshots become a segment, timing rules.
- `references/qa.md`: every gate with its threshold, how it is measured and what to do when it fails.
- `references/motion-libs.md`: opt-in GSAP plugins and three.js layers (`plan.libs`, `THREE_LAYER`), generated backdrops with cut-out layers, full-screen reels without an avatar; measured facts and traps.

Companion skill: `humanizer` (`~/.claude/skills/humanizer`), used in step 4 to edit the script. It is Siqi Chen's Humanizer (MIT, https://github.com/blader/humanizer), installed by the same installer.

Engine tools this skill relies on (in `ENGINE/tools`): `new_project.py`, `chrome_shots.py`, `webshot.py`, `window_grab.ps1`, `logos.py`, `images.py`, `pron_check.py`, `nikud.py`, `run.py`, `music.py`, `lipsync.py`, `sync_metric.py`, `compose.py`, `qa_contact.py`, `d2v/`.
