# videomatzyoni

<div dir="rtl">

**רילס אנכי בעברית, ממסמך או מאתר, עם כלים חינמיים שרצים על המחשב שלך.**

סקיל ל-Claude Code שמקבל מסמך, הצעת מחיר, אתר, אפליקציה או פוסט, ומפיק ממנו רילס 1080x1920: גרפיקה מונפשת שבנויה מצילומי מסך אמיתיים בתצוגת מובייל, קריינות בקול שלך, כתוביות ומוזיקה. אם רוצים, גם אוואטאר מדבר בחצי התחתון.

</div>

> **Status:** an as-is release of the author's working setup. The skill and the tools are here. The models, the Python environments and the example productions are not. Read "What is not in this repo" before you start.

## What it does

`doc-to-video-comp` is a Claude Code skill, plus the local tools it drives. One session takes documents or URLs in and gives one reel out:

```
two questions to the user (web content to capture? avatar at the bottom?)
documents / URLs / posts
  → web references
  → screenshots, always in mobile view
  → script
  → niqqud + pronunciation gate, approved before any text reaches the voice model
  → cloned voice (the voice sets the timing of everything else)
  → avatar yes: graphics on top (1080x960) + talking avatar below
    avatar no:  full-screen graphics (1080x1920)
  → compose: pill captions, music, sound effects, −14 LUFS
  → QA numbers
  → out/video.mp4
```

The skill measures instead of guessing: loudness, word error rate of every voice clip, lip-sync score, caption timing and caption contrast are reported as numbers.

## What is in this repo

| Path | What |
|---|---|
| `skill/doc-to-video-comp/` | `SKILL.md` and its `references/`: the workflow, the capture recipes, the Hebrew voice rules, the scene kit, the QA gates |
| `engine/tools/` | The tools the skill runs: project setup, mobile screenshots, niqqud check, voice takes, avatar, lip sync, music, compose, QA |
| `engine/tools/d2v/` | The document-to-video engine the composite builds on |
| `engine/tools/d2v_assets/` | Fonts, icons, the scene kit, scene templates and sound effects |

## What is not in this repo

- **Models and the upstream repositories.** About 25 GB on the author's machine.
- **Python environments.** About 53 GB on the author's machine, one environment per tool family (`envs/tts`, `envs/latentsync`, `envs/music` and others). The tools expect them under `engine/envs/<name>/Scripts/python.exe`.
- **A voice reference and an avatar image.** Bring your own: 10–15 seconds of clean speech, and your own avatar picture.
- **The reference productions.** The skill text points to `work/ref_avatar`, `work/ref_full` and `work/ref_gen` as examples to copy from. They hold private material and are not published. Without them `new_project.py` still creates a project, but with an empty `scenes/_examples/`.
- **An installer.** Setting up each upstream project follows that project's own instructions.

## Requirements

- Windows with PowerShell.
- An NVIDIA GPU. The author runs it on 16 GB of VRAM, one heavy job at a time.
- About 2 GB of free disk per video, on top of the models and environments.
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
| Hebrew niqqud | Phonikud |
| Speech check | faster-whisper |
| Graphics render | HyperFrames, with GSAP and optional three.js layers |

Check each project's licence yourself before any commercial use. One known limit: InsightFace, which JoyVASA and LatentSync use for face detection, is licensed for non-commercial use only.

## Your own Gemini key (optional)

Some optional steps call Google's Gemini API: generated images (`d2v genimage`), generated clips (`d2v genvideo`) and the Gemini voice provider. They read **your own** key from the environment variable `GEMINI_API_KEY` or `GOOGLE_API_KEY`.

1. Create a key in Google AI Studio.
2. Save it on your machine as an environment variable with one of those names.

No key is stored in this repo. The voice, the avatar, the music and the captions run locally and need no key.

## Install the skill

1. Copy `skill/doc-to-video-comp` into `~/.claude/skills/`.
2. Put `engine/` where the engine should live.
3. In `SKILL.md`, replace `C:\path\to\engine` with that path.

## Rules the skill keeps

- Screenshots are your data. It crops headers that show a name or an e-mail, pixelates third parties, and does not capture pages that list other people's data unless that data is redacted.
- It never signs in for you, never types a password, and never clicks anything that sends, posts, deletes, buys or changes settings.
- The vocalized Hebrew text is read and approved before the voice model sees it.
- It never deletes a model, an environment or your files without asking.

## Licence

- Code and skill text: MIT, see `LICENSE`.
- Fonts: SIL Open Font License 1.1. The licence texts and the sources are in `engine/tools/d2v_assets/fonts/`.
- Icons: Material Symbols, Apache-2.0.
- Sound effects: 35 are synthesized by `engine/tools/sfx_build.py`, the author's own work. 20 come from Kenney and OpenGameArt under CC0 1.0. The source of every file is listed in `engine/tools/d2v_assets/sfx/sfx.json`.
