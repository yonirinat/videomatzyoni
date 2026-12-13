# The finished product, taken apart

This is the reference production: `ENGINE/work/ref_avatar/out/video.mp4`, the version of 2026-12-12. It is a 45.4 s reel at 1080x1920 and 30 fps: 39.4 s of content followed by a 6 s credits card.

A new video reuses the same layers. What changes is the items, the screenshots, the script, and therefore the timing.

## 1. The frame

```
y=0     ┌──────────────────────────────┐
        │  TOP HALF 1080x960            │  HyperFrames render of the kit scenes (renders/<slug>-vN.mp4)
        │  app wall / title / panel /   │  safe area: top 200, sides 70; nothing important in the last 40 px
y=880   │  ── caption pill band ──      │  y 880-1040: red Alef-Bold on a pill, straddling the seam
y=960   ├──────────────────────────────┤
        │  BOTTOM HALF 1080x960         │  avatar/avatar_ls.mp4 (JoyVASA + LatentSync mouth)
        │  "AI · VOICE + AVATAR" badge  │  top-right of the bottom half (disclosure that voice and face are AI)
y=1460  │      mouth ~ (565, 1460)      │  compose checks that no caption covers the mouth
y=1920  └──────────────────────────────┘
then 6 s credits card (Alef): voice, avatar, lip-sync, music, fonts, effects, images
```

## 2. The timeline (scene by scene)

The scene lengths come from `vo/layout.json`, so the voice sets them. Each scene owns one or more voice clips.

| Scene | Time (s) | Voice | What is on screen | Kit parts |
|---|---|---|---|---|
| hook | 0.0–6.9 | "שמונים שיחות לקוח ביום. בכל מקום ראיתי אנשים טובים שמבזבזים שעות…" | Tiles burst out, a giant counter 0→80, then kinetic lines over the dimmed wall with one red slammed word ("שעות", "לבד") | `K.grid`, `g.burst`, `K.big`, `K.lines` (red/slam), `g.dim`, `K.blurOut`; `seam_captions:false` because the words are on screen |
| p1 | 6.9–15.5 | "אחת: בוט וואטסאפ לארגון ציבורי…" | Pan to the tile → push in → title card "01 בוט וואטסאפ" → header pill + panel → HTML-rebuilt WhatsApp chat with menu buttons → monday.com notification → shrink back to the tile + ✓ | `K.segment`, `K.win` (HTML), `K.type`, label |
| p2 | 15.5–21.2 | "שתיים: מרתוני. מעלים סיכום, והבינה המלאכותית בונה ממנו מבחן ובודקת את התשובות." | **Real screenshots** from the user's Chrome: the course dashboard (summary chip ring, push-in ×1.4, tap on "צור מבחן חדש") → 10 generated questions → the check marks pop one by one on "ובודקת" → the 100 ring | `K.segment`, `K.win`, image layers, per-element `tl.fromTo` on `WORD()` |
| p3 | 21.2–26.2 | "שלוש: אתר נגיש לעמותה, עם מערכת לניהול תוכן." | Title card → 3D sweep across tilted screenshots of the live site (desktop + mobile) | `K.segment`, `K.sweep` |
| stmt | 26.2–29.7 | "והכול בשפה פשוטה, בלי שום דבר טכני." | Kinetic lines over the dimmed site, a `</>` icon with a red strike | `K.statement`, `K.lines`; `seam_captions:false` |
| more | 29.7–33.2 | "ויש עוד: תזכורות, טפסים, תשלומים ודשבורדים." | Back to the wall: the tiles that were shown get ✓, the camera hops to the tiles being named | `g.checked`, `g.camera`, `g.select`, `K.big`/label |
| cta | 33.2–39.4 | "רוצים למצוא יחד תהליך אחד… כתבו לי שיחה בתגובות…" | A comments sheet slides up, a red pill "כתבו "שיחה"", the word is typed and posted, then a notification drops in from the channel's logo | `K.comments` (`notify`), `K.label` |
| credits | 39.4–45.4 | (music tail) | Credits card | compose |

Rhythm measured in the original style reference (`STYLE-TOP.md`):
- One item cycle lasts 4.5–6 s.
- The push-in takes about 0.9 s.
- The title card holds about 0.6 s, then turns into the pill in about 0.4 s.
- The return takes about 0.4 s, and the ✓ appears about 0.1 s after it.
- Something changes on screen every 0.5–1 s.

## 3. Sound

```
voice master   renders/voice_master.wav     clips placed at layout times (Chatterbox, cloned from inputs/voice_ref_clean.wav)
music bed      media/music/bed.wav          ACE-Step 1.5, 47 s, -16 LUFS; mixed 7 dB under the voice, sidechain duck 5 dB
SFX stem       renders/sfx_stem.wav         ~50 cues recorded by K.* (whoosh on push/return, pop, tick, type, check,
                                            notify, strike) from tools/d2v_assets/sfx (Kenney/OpenGameArt CC0 + synth)
master         renders/_master_audio.wav    loudnorm two-pass to -14 LUFS, limiter 0.8 dB under the -1.5 dBTP target
final          out/video.mp4 (AAC)          measured -14.2 LUFS, peak -1.2 dBFS (AAC adds ~0.6 dB overshoot)
```

## 4. Who made what (the chain of files)

| Output | Tool | Input |
|---|---|---|
| `source/pages/*.png`, `source/text.txt` | `d2v init`, via `new_project.py` | PDF / DOCX / image / brief |
| `refs/REFS.md` | you (WebSearch, WebFetch, Chrome) | the items |
| `media/web/raw/*.jpg`, `media/web/shots.json` | Claude in Chrome + `chrome_shots.py grab` | live pages in the user's browser |
| `media/web/*.png` | `chrome_shots.py crop` or `webshot.py` | raw shots |
| `media/logos/*`, `media/images/*` | `logos.py`, `images.py` | official sites, Openverse/Commons |
| `vo_script.json` (`tts`), `VO-SCRIPT.md` | `nikud.py` (Phonikud + `nikud_lexicon.json`) | captions |
| `PRONUNCIATION.md`, `pron_approved.json` | `pron_check.py` (via `run.py pron`) | `tts` |
| `vo/att/<clip>-<n>/raw.wav` | `tts_takes.py` (Chatterbox, 3 takes) | approved `tts` |
| `vo/vXX.wav`, `vo/vXX_words.json`, `vo/takes.json` | `asr_words.py` (faster-whisper ivrit-ai) + `vo_select.py` | takes |
| `vo/layout.json` | `d2v layout` | the chosen clips |
| `media/music/bed.wav` | `music.py` (ACE-Step) | length = layout + credits |
| `renders/<slug>-vN.mp4` | `d2v build` + `d2v render` (HyperFrames) | `scenes/*.html` + kit |
| `avatar/avatar.mp4` | `avatar_joyvasa.py` (JoyVASA + LivePortrait) | `avatar/avatar_base_nohand.png` + voice master |
| `avatar/avatar_ls.mp4` | `lipsync.py` (LatentSync 1.5, 256 px crop, sharpen 0.8) | avatar + voice master |
| `out/video.mp4` | `compose.py final` | top + avatar + ASS captions + audio |
| `out/qa/*` | `qa_contact.py`, `lip_bench.py`, `sync_metric.py` | the final video and the avatar |

## 5. Numbers to hit (measured on the reference)

| Measure | Value | Where it is reported |
|---|---|---|
| Content length | 25–45 s (reference: 39.4 s) | layout, compose |
| Loudness | −14 LUFS ±0.5; peak ≤ −1.0 dBFS | compose json |
| Voice clips | WER 0.00 each | `vo/takes.json`, voice log |
| Caption lead after a pause | +0.0…+0.15 s (reference: +0.07…+0.10) | qa_contact |
| Caption contrast | ≥ 4.3:1 (red on the pill) | qa_contact |
| SyncNet on the avatar | LSE-C ≥ 4 (reference: 6.35; JoyVASA alone: 2.35), offset within ±1 | `out/qa/avatar_sync.json` |
| Lips close on מ/ב/פ | Yes, by eye on a mouth strip at those words | frames |
| Compute | top render ~45 s, avatar ~70 s, LatentSync ~11 s per second of video, compose ~10 s | `renders/timings.json` |
