# videomatzyoni

**Vertical reels from a document or a site, with your own talking avatar, on free tools that run on your machine.**

A Claude Code skill that takes a document, a price quote, a website, a web app or a social post and turns it into a 1080x1920 reel: animated graphics built from real mobile-view screenshots, narration in your own cloned voice, captions and music, and, if you want it, a talking cartoon avatar of you in the bottom half.

> **Status:** an as-is release of the author's working setup. The skill, the tools and an installer are here. The installer downloads the models and builds the Python environments on your machine. It has been run in parts on the author's machine and **not yet from start to finish on a clean machine**, so expect rough edges. Read "What is not in this repo" before you start.

## What it does

`doc-to-video-comp` is a Claude Code skill, plus the local tools it drives. One session takes documents or URLs in and gives one reel out:

```
two questions to the user (web content to capture? avatar at the bottom?)
documents / URLs / posts
  → web references
  → screenshots, always in mobile view
  → script, edited with the humanizer skill so it does not read like machine text
  → pronunciation gate, approved before any text reaches the voice model
  → cloned voice (the voice sets the timing of everything else)
  → avatar yes: graphics on top (1080x960) + talking avatar below
    avatar no:  full-screen graphics (1080x1920)
  → compose: pill captions, music, sound effects, −14 LUFS
  → QA numbers
  → out/video.mp4
```

The skill measures instead of guessing: loudness, word error rate of every voice clip, lip-sync score, caption timing and caption contrast are reported as numbers.

## Languages

- **Claude talks to you in your language.** The questions, the approvals and the report follow the language you write in.
- **The narration in this release is Hebrew.** That is where the author uses it, and the voice steps are tuned and measured for it: a vowel-marking (niqqud) gate, a Hebrew speech check, Hebrew caption fonts, right-to-left layout.
- **Everything else does not depend on the language:** web references, mobile screenshots, the animated scenes, the avatar, the lip sync, the music, the mix, the QA numbers, the installer and the avatar-from-a-photo tool.
- **Another narration language** needs changes in these tools: `new_project.py` (language, direction, fonts), `nikud.py` and `pron_check.py` (the gate), `tts_takes.py` (the language sent to the voice model), `asr_words.py` and `vo_select.py` (the speech check), and `compose.py` (the credits text). The voice model itself, Chatterbox Multilingual, speaks 23 languages: ar, da, de, el, en, es, fi, fr, he, hi, it, ja, ko, ms, nl, no, pl, pt, ru, sv, sw, tr, zh. None of them except Hebrew has been run through this pipeline yet.

## What is in this repo

| Path | What |
|---|---|
| `skill/doc-to-video-comp/` | `SKILL.md` and its `references/`: the workflow, the capture recipes, the voice rules (Hebrew), the scene kit, the QA gates |
| `skill/humanizer/` | A copy of Siqi Chen's [Humanizer](https://github.com/blader/humanizer) skill (MIT, unchanged). The workflow edits every script with it before any text is voiced |
| `engine/tools/` | The tools the skill runs: project setup, mobile screenshots, niqqud check, voice takes, avatar, lip sync, music, compose, QA |
| `engine/tools/d2v/` | The document-to-video engine the composite builds on |
| `engine/tools/d2v_assets/` | Fonts, icons, the scene kit, scene templates and sound effects |
| `cli/` | The `videomatzyoni` command: `doctor`, `install`, `avatar` |
| `install/` | What the installer builds: the package list of every environment, the pinned commit of every upstream project, the model list and two small patches |

## What is not in this repo

- **Models and the upstream repositories.** About 25 GB on the author's machine. The installer downloads them from their own sources.
- **Python environments.** About 53 GB on the author's machine, one environment per tool family (`envs/tts`, `envs/latentsync`, `envs/music` and others). The installer builds them.
- **A voice reference and an avatar picture.** Bring your own: 10–15 seconds of clean speech. The avatar picture can be made from your photo, see below.
- **The reference productions.** The skill text points to `work/ref_avatar`, `work/ref_full` and `work/ref_gen` as examples to copy from. They hold private material and are not published. Without them `new_project.py` still creates a project, but with an empty `scenes/_examples/`.

## Requirements

- Windows with PowerShell.
- An NVIDIA GPU. The author runs it on 16 GB of VRAM, one heavy job at a time.
- About 90 GB of free disk for a full install, and about 2 GB per video.
- Node 18.15 or newer, git, ffmpeg and [uv](https://docs.astral.sh/uv/) on the PATH. uv brings the right Python for every environment.
- Claude Code for the skill, and Claude in Chrome for pages that need your own login.

## Built on

| Part | Project |
|---|---|
| Avatar motion | [JoyVASA](https://github.com/jdh-algo/JoyVASA), with LivePortrait |
| Mouth re-render | [LatentSync](https://github.com/bytedance/LatentSync) 1.5 |
| Lip-sync score | [syncnet_python](https://github.com/joonson/syncnet_python) |
| Music bed | [ACE-Step 1.5](https://github.com/ace-step/ACE-Step-1.5) |
| Alternative avatar back end | [SadTalker](https://github.com/OpenTalker/SadTalker) |
| Voice | Chatterbox Multilingual |
| Hebrew vowel marking (niqqud) | Phonikud |
| Speech check | faster-whisper (a Hebrew model in this release) |
| Graphics render | HyperFrames, with GSAP and optional three.js layers |

Check each project's licence yourself before any commercial use. One known limit: InsightFace, which JoyVASA and LatentSync use for face detection, is licensed for non-commercial use only.

## Your own Gemini key (optional)

Some optional steps call Google's Gemini API: generated images (`d2v genimage`), generated clips (`d2v genvideo`) and the Gemini voice provider. They read **your own** key from the environment variable `GEMINI_API_KEY` or `GOOGLE_API_KEY`.

1. Create a key in Google AI Studio.
2. Save it on your machine as an environment variable with one of those names.

No key is stored in this repo. The voice, the avatar, the music and the captions run locally and need no key.

## Install

Run it straight from GitHub with npx. Start with the check; it changes nothing:

```
npx github:yonirinat/videomatzyoni doctor
npx github:yonirinat/videomatzyoni install --dry-run
npx github:yonirinat/videomatzyoni install
```

`install` runs five steps, and each can be run alone with `--only`:

| Step | What it does |
|---|---|
| `skill` | Copies two skills into `~/.claude/skills/`: `doc-to-video-comp`, with your engine path written into it, and `humanizer` |
| `tools` | Copies the tools into the engine folder (default `~/videomatzyoni-engine`, or `--engine <dir>`) |
| `upstreams` | Clones JoyVASA, LatentSync, syncnet_python and ACE-Step 1.5 at the commits the author runs, and applies one small patch |
| `envs` | Builds eleven Python environments from the recorded package lists |
| `models` | Downloads the model weights, about 20 GB |

- It never replaces an existing skill or tools folder unless you add `--force`.
- A step that already finished is skipped, so after a failure you run the same command again.
- Extras: `--with sadtalker`, `--with ditto`, `--with latentsync16`, `--with avatar-local`.
- The Chatterbox voice model is downloaded the first time a voice is generated.

What has been checked so far, on the author's machine: `doctor`, the dry run, the `skill` and `tools` steps (the `skill` step again after `humanizer` was added, into an empty folder), two of the environments built from their lists and compared package by package, two model downloads, and both avatar providers. A full install from nothing has not been run yet.

## Your avatar from a photo

The avatar in the bottom half is a cartoon picture of you. Make it from one photo, and choose where the picture is made:

```
npx github:yonirinat/videomatzyoni avatar my-photo.jpg --provider gemini
npx github:yonirinat/videomatzyoni avatar my-photo.jpg --provider local
```

| Provider | Runs | Cost | Your photo |
|---|---|---|---|
| `gemini` | Google's image model, with your own key | Billed to your Google account | Is uploaded to Google |
| `local` | FLUX.2 [klein] 4B on your GPU, Apache-2.0 | Free. The first run downloads about 15 GB and needs about 13 GB of VRAM | Never leaves your machine |

Each run writes a few takes into `inputs/`. Look at them, pick one, and frame it for the film with `tools/avatar_base.py` (or add `--stage`). Use only your own photo, or one whose owner agreed.

Both providers were run once on the author's machine. Compare every take with the photo before you use it: a model can add or change details, such as glasses or the shirt.

## Rules the skill keeps

- Screenshots are your data. It crops headers that show a name or an e-mail, pixelates third parties, and does not capture pages that list other people's data unless that data is redacted.
- It never signs in for you, never types a password, and never clicks anything that sends, posts, deletes, buys or changes settings.
- The text is read and approved, with its vowel marks, before the voice model sees it.
- It never deletes a model, an environment or your files without asking.

## Licence

- Code and skill text: MIT, see `LICENSE`.
- `skill/humanizer/`: Humanizer by Siqi Chen, MIT. It is an unchanged copy; the source commit is recorded in `skill/humanizer/UPSTREAM.md`, and its licence text is in `skill/humanizer/LICENSE`.
- Fonts: SIL Open Font License 1.1. The licence texts and the sources are in `engine/tools/d2v_assets/fonts/`.
- Icons: Material Symbols, Apache-2.0.
- Sound effects: 35 are synthesized by `engine/tools/sfx_build.py`, the author's own work. 20 come from Kenney and OpenGameArt under CC0 1.0. The source of every file is listed in `engine/tools/d2v_assets/sfx/sfx.json`.
