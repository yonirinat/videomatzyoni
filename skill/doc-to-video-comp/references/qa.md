# QA gates: what is measured, the threshold, what to do

Report numbers, not impressions. Most gates are measured by the tools and printed at the end of `run.py finish`; the rest you check yourself on frames. Each value in the "reference" column was measured on `work/ref_avatar/out/video.mp4` (2026-12-12).

## Before the voice

| Gate | Threshold | Measured by | If it fails |
|---|---|---|---|
| Every fact, name and screen has a source | 100 % of rows in `refs/REFS.md` | You | Find the source, or ask the user; never guess |
| Official names | Same as the logo or site | You (Chrome / WebFetch) | Fix the script |
| Screenshots private-safe | No user name, e-mail, third-party data, admin lists | You, on `media/web/raw/_sheet.jpg` and each crop at full size | Re-crop / `--redact` / `--pixelate`; note it in REFS.md |
| Captions are spoken Hebrew | 0 LATIN/DIGIT | `pron_check.py` (gate error) | Write the words in Hebrew |
| Pronunciation approved | Every clip approved at its current text | `pron_check.py --gate` (exit 2 otherwise; `run.py voice` stops) | Read PRONUNCIATION.md, pin readings, `run.py pron --approve` |

## Voice

| Gate | Threshold | Reference | Measured by | If it fails |
|---|---|---|---|---|
| WER per clip | 0.00 | 0.00 on all 9 | faster-whisper in `vo_select.py` → `vo/takes.json` | Fix the caption or lexicon, `voice --only vXX --force` |
| Words per second | about 2.4–3.3 | 2.5–3.1 | `VO-REVIEW.md` | Shorten or rephrase the clip |
| Voice reference | `checkref` OK | OK (`voice_ref_clean.wav`) | `run.py checkref` | Ask for a cleaner 10–15 s recording |
| Content length | 25–45 s | 39.4 s | `vo/layout.json` total | Cut or add a clip |

## Top half (before render)

| Gate | Threshold | Measured by |
|---|---|---|
| Build + check | 0 errors | `run.py top` (d2v check). Expected warnings: composition size, `film_silent`, `first_frame_empty` |
| Readability | Screenshot text ≥ about 10 px after scaling; nothing in the outer 70 px at the sides or the top 200 px | You, on `d2v snap` stills |
| Rhythm | Something moves every 0.5–1 s; each item 4.5–6 s | You, on the stills and scene lengths |

## Finished video (`run.py finish` prints these)

| Gate | Threshold | Reference | Where |
|---|---|---|---|
| Size / fps | 1080x1920, 30 fps | ✓ | `renders/compose.json` |
| Loudness | −14 LUFS ±0.5 | −14.2 | compose.json `lufs` |
| Peak | ≤ −1.0 dBFS | −1.2 | compose.json `peak_dbfs` (the limiter holds the master 0.8 dB under the −1.5 target; AAC adds ~0.6 dB) |
| Music level | Bed ~7 dB under the voice | `music_db` −8.1 | compose.json |
| Caption lead after silence | +0.00 … +0.15 s | +0.07 … +0.10 | `out/qa/qa.json` `caption_sync` (qa_contact) |
| Caption contrast | ≥ 4.3:1 (aim 4.5) | 4.3 | qa.json `caption_contrast_min` |
| Caption geometry | Band 880–1040, not over the mouth, not in the top 200 or bottom 300 | ✓ | qa.json `geometry` |
| Compose problems | `[]` | `[]` | compose.json `problems` |
| SyncNet confidence | LSE-C ≥ 4 | 6.35 (JoyVASA alone: 2.35) | `out/qa/avatar_sync.json` |
| SyncNet offset | within ±1 frame (25 fps) | 0 | avatar_sync.json `offset` |
| Mouth on bilabials | Lips close on מ / ב / פ | ✓ | You: a mouth strip of frames at those words |
| File size | ≤ `plan.max_mb` (25 MB) | 12.6 MB | compose.json `mb` |

Note on `lip_bench` (`out/qa/avatar_lip.json`): its speech correlation `r` *under-reads* LatentSync output, because the mouth opens less (reference r = 0.14). It's useful to compare two JoyVASA runs, but it isn't a gate when LatentSync is on. SyncNet is the gate.

## Look at the frames (always)

The contact sheet (`out/qa/contact_sheet.jpg`) samples the video at intervals and misses short beats. Also extract frames at the beats you built, for example a screenshot step or the check marks popping:

```
ffmpeg -v error -ss <t> -i work/<slug>/out/video.mp4 -frames:v 1 -q:v 3 work/<slug>/out/qa/f_<t>.jpg
```

Check:
- the hook's first frame (it's the poster);
- each screenshot beat;
- the CTA notification;
- the credits card, for spelling and that it lists every source.

Also check the scenes whose length changed since the last version: animations bound to `WORD()` move with the voice, while hand-tuned offsets don't.

## What you can't measure: say so

- How the voice sounds: its timbre, whether it is like the user, its intonation.
- How the flagged words sound in the final takes.
- The music mood.

Name the clips and times for the user to listen to. Never write that you heard something.
