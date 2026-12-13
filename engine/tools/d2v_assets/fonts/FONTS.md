# Fonts for the ref4 graphic language (top half 1080x960)

All fonts here are SIL Open Font License 1.1, downloaded from github.com/google/fonts (the Google Fonts repo).
The licence text sits next to each font (`<Family>-OFL.txt`). No Reserved Font Names in any of them.

| Role | Family | Variable font (HTML `@font-face`) | Static instances (libass / ffmpeg captions) |
|---|---|---|---|
| Latin + numerals (primary) | **Google Sans** v14.000 | `GoogleSans[GRAD,opsz,wght].ttf` (wght 400-700, opsz 17-18, GRAD -50..200) | `LatinSans-400.ttf`, `LatinSans-500.ttf`, `LatinSans-600.ttf`, `LatinSans-700.ttf` |
| Latin, extra range (optional) | Google Sans Flex v5.000 | `GoogleSansFlex[ROND,opsz,slnt,wdth,wght].ttf` (wght 1-1000, wdth 25-151, opsz 1-144, ROND, slnt) | none (use it only in HTML) |
| Hebrew heavy headlines | **Heebo** | `Heebo[wght].ttf` (wght 100-900) | `HebHeavy-700.ttf`, `HebHeavy-800.ttf`, `HebHeavy-900.ttf` |

Sources
- Google Sans: https://github.com/google/fonts/tree/main/ofl/googlesans (upstream https://github.com/googlefonts/googlesans,
  release v14.000, commit 5c8f512c). Licence: OFL 1.1 (`GoogleSans-OFL.txt`). Trademark note: `GoogleSans-TRADEMARKS.txt`.
- Google Sans Flex: https://github.com/google/fonts/tree/main/ofl/googlesansflex (upstream
  https://github.com/googlefonts/googlesans-flex, release v5.000, commit cedf1e9c). Licence: OFL 1.1
  (`GoogleSansFlex-OFL.txt`). Trademark note: `GoogleSansFlex-TRADEMARKS.txt`.
- Heebo: https://github.com/google/fonts/tree/main/ofl/heebo (upstream https://github.com/googlefonts/heebo, commit
  76c7d538; original design by Oded Ezer). Licence: OFL 1.1 (`Heebo-OFL.txt`).

Licence notes
- OFL 1.1: free to use in videos/graphics, embed and bundle; the font files themselves may not be sold on their own.
  Keep the OFL text with the files if the folder is shared.
- "Google" / "Google Sans" / "Google Sans Flex" are trademarks of Google LLC (see the TRADEMARKS files): using the font
  is fine, but do not name our product, channel or a derived font after them and do not imply Google sponsorship.
  The static instances are therefore renamed `LatinSans <weight>` (the Heebo statics `HebHeavy <weight>` for symmetry).

## Static instances

Built with fontTools' instancer by `make_static.py` (re-run: `envs/matte/Scripts/python.exe -I tools/d2v_assets/fonts/make_static.py`).
Each file is its own family, so an ASS style picks it by name; keep `Bold=0` (no faux bold):

| File | ASS `Fontname` | Weight | Pinned axes |
|---|---|---|---|
| LatinSans-400.ttf | `LatinSans 400` | Regular | opsz 18, GRAD 0 |
| LatinSans-500.ttf | `LatinSans 500` | Medium (tile labels, sub-titles like "Google Flights") | opsz 18, GRAD 0 |
| LatinSans-600.ttf | `LatinSans 600` | SemiBold (giant numerals "18", "+13", card titles "Flight Deals") | opsz 18, GRAD 0 |
| LatinSans-700.ttf | `LatinSans 700` | Bold | opsz 18, GRAD 0 |
| HebHeavy-700.ttf | `HebHeavy 700` | Bold (small Hebrew lines, e.g. "בכל חודש") | - |
| HebHeavy-800.ttf | `HebHeavy 800` | ExtraBold (white headline lines, "שיכולים לחסוך לכם") | - |
| HebHeavy-900.ttf | `HebHeavy 900` | Black (red emphasis lines, "אלפי ₪", "קוד") | - |

Google Sans also contains Hebrew (and ~25 other scripts) up to 700, so `LatinSans` never shows tofu on a stray Hebrew
word; Heebo contains Latin and digits, but for Latin use LatinSans (that is what the reference uses).

ffmpeg / libass (verified, `compare/libass_static_test.png`):

```
ffmpeg -i in.mp4 -vf "subtitles=captions.ass:fontsdir=tools/d2v_assets/fonts" ...
Style: Num,LatinSans 600,420,&H00E8EEF2,...,0,0,0,0,100,100,6,0,1,0,0,8,...
Style: Heb,HebHeavy 900,150,&H003C45E8,...,0,0,0,0,100,100,0,0,1,0,0,8,...
```
libass prints harmless "Error opening memory font" warnings for the non-font files in this folder (`*.txt`, this file,
`make_static.py`); RTL order and Hebrew shaping come out right (libass with FriBidi/HarfBuzz in the gyan.dev build).

HTML (headless Chrome / HyperFrames):

```css
@font-face { font-family: "LatinSans"; src: url("GoogleSans[GRAD,opsz,wght].ttf") format("truetype"); font-weight: 400 700; }
@font-face { font-family: "HebHeavy";  src: url("Heebo[wght].ttf") format("truetype"); font-weight: 100 900; }
.num   { font-family: "LatinSans"; font-weight: 600; letter-spacing: 0.01em; }
.label { font-family: "LatinSans"; font-weight: 500; color: #c9cdd2; }
.heb   { font-family: "HebHeavy", "LatinSans"; font-weight: 900; direction: rtl; }
```
PIL on this machine has no raqm (no Hebrew shaping/bidi): render Hebrew through Chrome or libass, not PIL.

## Why these are the closest to the reference

Method: every candidate was rendered in headless Chrome, scaled to the ink bounding box of the matching crop from
`refs/ref4_frames/fonts.png` / the ref4 frames, and compared as glyph masks (IoU, 1.0 = identical) plus ink density
(stroke weight). Numbers: `compare/scores.json`. Images: `compare/*.png`.

### Latin: Google Sans (chosen), weights 600 for display, 500 for labels

Google Sans *and* Google Sans Flex are both officially on Google Fonts under OFL, so the open look-alikes
(Outfit, DM Sans, Plus Jakarta Sans, ...) were not needed. The reference is set in the Google Sans design itself:
- single-storey `g` with the open tail, `t` with the slanted cut, round `D`/`e`, the flagged `1`, the double-bowl `8` and
  the geometric `3` in "18", "+13", "Flight Deals", "Google Flights", "Antigravity" all match glyph for glyph
  (`compare/latin_compare.png`).
- Google Sans (the text family, opsz 18) fits the reference masks better than Google Sans Flex at display opsz:
  "Flight Deals" IoU 0.88 vs 0.84, "+13" 0.82-0.83 vs 0.69-0.77, "18" 0.68-0.71 vs 0.69-0.73 (a tie; Flex draws a
  larger, higher "+" and slightly tighter display spacing). The small-label scores in scores.json are not meaningful
  (16 px antialiased text in a 720p frame does not threshold cleanly). Ink density says SemiBold: "Flight Deals" 0.315 at 600 vs 0.335 in
  the reference, "18" 0.446 vs 0.450, "+13" 0.325 vs 0.340.
- Remaining differences are layout, not typeface: the reference tracks the big numerals a little wider (add ~0.01-0.03em
  letter-spacing on "18"), and its small tile labels are rendered at ~16 px in a 720p video (softer, greyer).
- Google Sans Flex is kept for HTML when a weight above 700, a width change or a rounded (ROND) variant is wanted.

### Hebrew: Heebo 900 (Black) for the red lines, 800 for white headline lines

Candidates rendered (all OFL, all have Hebrew + ₪): Heebo 800/900, Noto Sans Hebrew 800/900, Assistant 800, Rubik 800/900,
Secular One, Open Sans 800, M PLUS 1p Black, Google Sans 700, Fredoka 700 (`compare/hebrew_candidates.png`,
`compare/hebrew_candidates_2.png`). Mean IoU over "שיכולים לחסוך לכם", "אלפי ₪", "בלי לכתוב קוד":

| Font | IoU (3 lines) | mean |
|---|---|---|
| **Heebo 900** | 0.78 / 0.80 / 0.91 | **0.83** |
| Heebo 800 | 0.79 / 0.78 / 0.88 | 0.82 |
| Rubik 900 | 0.66 / 0.67 / 0.68 | 0.67 |
| Rubik 800 | 0.58 / 0.70 / 0.71 | 0.66 |
| Assistant 800 | 0.45 / 0.74 / 0.74 | 0.64 |
| Open Sans 800 | 0.48 / 0.77 / 0.64 | 0.63 |
| Noto Sans Hebrew 900 | 0.45 / 0.61 / 0.77 | 0.61 |
| Secular One | 0.71 / 0.43 / 0.60 | 0.58 |
| M PLUS 1p Black | 0.46 / 0.49 / 0.61 | 0.52 |

Heebo is in practice the reference face (`compare/hebrew_heebo900_overlay.png`: red = reference only, green = Heebo only,
yellow = both; almost everything is yellow): the square, low-contrast letters, the flat-topped vertical lamed with a
straight diagonal, the kuf with a detached straight descender, the rounded outer corner of bet/kaf/final-mem and the
heavy two-part ₪ all coincide. Ink density: "בלי לכתוב קוד" 0.321 (Heebo 900) vs 0.324 (reference); the white
line "שיכולים לחסוך לכם" sits between 800 (0.319) and 900 (0.343) vs 0.334, so use 800-900 there and 900 for the red
emphasis line. Rubik is the runner-up look but its soft rounded corners and curved lamed read differently; Noto Sans
Hebrew/Assistant/Open Sans are narrower with more stroke contrast; Secular One is a lighter, single-weight face.

## Alef (הגופן העברי של הפרויקט מ-2026-12-12)

- `Alef-Regular.ttf`, `Alef-Bold.ttf`: מ-github.com/google/fonts, בתיקייה `ofl/alef`, גרסה 1.002.
- זכויות: HaGilda ו-Mushon Zer-Aviv. רישיון SIL OFL 1.1 (`Alef-OFL.txt`).
- יש רק שני משקלים, 400 ו-700. בדפדפן, `font-weight` מ-600 עד 900 מקבל את הקובץ Bold. ב-libass, סגנון עם Bold=-1 בוחר את Alef Bold.
