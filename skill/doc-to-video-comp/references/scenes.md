# Scenes: the kit, the recipes, screenshots into motion

## Contents
1. How a scene runs
2. Timing helpers (the voice is the clock)
3. The kit API (`K.*` and the wall `g`)
4. Recipes: hook / item segment / screenshot steps / sweep / statement / more / cta
5. Tiles and the plan
6. Continuity between scenes
7. Checklist before `finish`

GSAP plugins (SplitText, DrawSVG, MorphSVG, MotionPath, CustomWiggle) and three.js layers are opt-in through `plan.libs`; see `motion-libs.md`.

The full source is `ENGINE/tools/d2v_assets/kit/kit.js` (≈440 lines) and `kit.css`. Read them when a recipe here isn't enough. The look and rhythm spec is `ENGINE/STYLE-TOP.md`. Every new project gets the reference scenes in `work/<slug>/scenes/_examples/`.

## 1. How a scene runs

- `scenes/<id>.html` is a fragment: `<style>`, `<div id="@@-k" class="k-root"></div>` and `<script>`.
  - `@@` becomes the scene id.
  - Class names that start with `@@-` are private to the scene.
- The build (`d2v build`, run by `run.py top` or `finish`) wraps each fragment and appends the kit runtime. Inside the script you have `K`, `tl` (the scene's GSAP timeline), `SLOT` (the scene length in seconds), `SCENE`, `WORD()` and `CLIP()`.
- **Don't reuse the runtime's names.** The wrapper already declares helpers such as `mk`, `arrive`, `blurIn`, `pop`, `reveal` and `count`. A `const mk = …` in a scene is a syntax error, and the build only says "the script did not register its timeline". Give your own elements other names (`mark`, `zm`, `ring`).
- **Everything must be seek-safe**, because the renderer jumps to any frame.
  - Use `tl.fromTo` and `tl.set` at absolute times.
  - Never use `tl.to` on a property that nothing set before.
  - Never use `setTimeout`, `Math.random()` without a seed, or CSS transitions.
- **Assets:** write the path literally in the script. `assets/<dir>/x` maps to the project: `web` → `media/web` (screenshots and crops), `logos` → `media/logos`, `icons` → `media/icons`, `images` → `media/images`, `pages` → `source/pages` (the rendered pages of a PDF/DOCX). These pages are unredacted: never use them for a quote or anything with personal details; use the redacted crop in `web`. The build copies only the paths it finds written literally. A path built from pieces (`"chk" + i`) isn't copied: write the array out in full, as `CHK` in `_examples/p2.html` does.
- **Canvas:** 1080x960. The safe area is top 200, sides 70 and bottom 90; the bottom 80 px sit under the seam captions.

## 2. Timing helpers

```js
WORD("v05", "סיכום")          // start time (s, scene clock) of the first word that matches, in clip v05
WORD("v05", "סיכום", "end")   // its end
WORD("v01", 0)                // the first word of the clip (index)
CLIP("v06").start / .end      // the clip's span in this scene
SLOT                          // scene length
```

- Words match without niqqud or prefixes, as faster-whisper wrote them (`vo/vXX_words.json`).
- If a word isn't found, the build fails and names it. Pick a neighbouring word instead.
- **Lead:**
  - Visuals appear 0.1–0.2 s *before* the word (`WORD(...) - 0.12`).
  - A big slam or a reveal comes 0.05–0.08 s before.
  - A camera push starts about 0.55 s before the title.
- **Never use fixed seconds** for anything tied to speech. A new voice take moves every word.

## 3. The kit API

**The wall:** `const g = K.grid();` builds the tile wall from `plan.kit.tiles`. Coordinates are world coordinates, with the grid centre at 0,0.

| Call | Does |
|---|---|
| `g.camera([{t, cam:{x,y,s}, ease}], sound?)` | Keyframed camera (pan/zoom); `K.OVERVIEW` is the full-wall view; `K.camAt(k, s)` frames tile k at zoom s |
| `g.burst(at, d)` | Tiles fly in from the centre (hook) |
| `g.dim(at, to, d, from)` | Dim the wall (for lines or statements over it) |
| `g.select(k, at)` / `g.unselect(k, at)` | Selection ring on a tile |
| `g.check(k, at)` / `g.checked([k...])` | ✓ badge (animated / already there) |
| `g.isolate(k, at, d)` | Fade the other tiles |

**The item loop:** `K.segment(g, o)` does pan → select → push in → title card → header pill + themed panel → (your content in `S.P.body`) → shrink back into the tile → ✓.

Options:
- `k`: the tile id.
- `n`: "01".
- `tc`: when the title card lands.
- `pillAt`: when the title turns into the header pill and the panel opens.
- `ret`: when the panel starts to shrink back.
- `startOn`: the previous scene ended framed on this tile.
- `done`: tiles that already have a ✓.
- `theme`: "dark" | "light" | "navy" | ….
- `glows: [[x, y, size, colour]]`.
- `next`: the tile to pan to after the ✓, or `endCam`.
- `name` / `sub`: override the tile name on the card.

It returns `{T, P, MID, PUSH, pushAt, pillAt}`. `P.body` is the 1080x960 layer to fill.

**Content:**

| Call | Use |
|---|---|
| `K.win(parent, {x, y, w, h, img?, at, dark?, radius?})` | A window (screenshot, or an empty frame you fill); pops in at `at` |
| `K.sweep({parent, at, d, imgs:[{src, w, h}], gap, lead})` | 3D pan across tilted screenshots (desktop + mobile) |
| `K.type(el, text, at, cps, sound)` | Typing with a caret |
| `K.lines([{text, at, size, red, slam}], {top, parent})` | Kinetic lines (white; one red slammed word) |
| `K.big({from, to, at, end, size, y, prefix, suffix})` | Giant number that ticks up |
| `K.statement({...})` | A statement with a red strike over an icon (default `</>`) |
| `K.comments({at, word, typeAt, postAt, notify:{at, title, body, icon}})` | CTA comments sheet, typing, post, notification |
| `K.label({parent, text, y, at, out, dark})` | Red-on-white pill inside the frame |
| `K.highlight(el, at, d)` | Gold marker sweep under text |
| `K.blurOut(els, at, d)` | Blur-fade a set of elements |
| `K.mk(tag, cls, parent, html)` | Make your own element (then animate with `tl.fromTo`) |
| `K.CUE(name, at, gain)` | Add a sound cue |

Cue names:
- motion: `whoosh_short`, `whoosh_long`, `swoosh_up`;
- interface: `pop`, `click`, `select`, `typing`, `post`, `notify`;
- results: `check`, `tick_roll`, `impact_soft`, `burst`, `strike`.

The kit adds most of the cues by itself (push, return, check, typing). Add your own only for your own elements, at a gain of about 0.6–0.8.

## 4. Recipes

**hook** (`_examples/hook.html`):
1. `g.burst` and a slow camera drift that ends on `K.OVERVIEW`.
2. `g.dim`, then `K.big` for the number in the first sentence.
3. `K.lines` for the pain sentence, with one red `slam` word.
4. `blurOut`, then undim the wall at the end.

Set `"seam_captions": false` in `plan.scenes` for this scene: the words are already on screen.

**item segment with screenshot steps** (`_examples/p2.html`). This is the main pattern for a *site*, *app*, *quote* or *post*:
1. `K.segment(...)`, with `tc` a little before the item's name and `pillAt` about 0.4 s before the first beat.
2. **Beat 1:** a `K.win` without `img`, plus a zoom layer that holds the screenshot.
   - Elements you mark (a ring, a tap ripple) go *inside* the zoom layer, so they move with it.
   - Push in ×1.3–1.5 toward the region the voice names. `transformOrigin` is that region.
3. **Beat 2:** cross to the next screen on its word. Old window: `opacity 0, scale 0.94, y -30`. New window: `K.win` with `img`, 0.08 s later, plus `whoosh_short`.
4. **Beat 3:** reveal the result on its word. Pop the pieces that were cut out of the "before" image (check marks, a score, a total) with a stagger of 0.05–0.06 s, then `check`, `tick_roll` and a final `impact_soft`.
5. `ret` = about `CLIP(...).end - 0.2`.

Size math:
- A crop that is W px wide, shown at 780, scales by `k = 780 / W`.
- Every coordinate you measured on the crop is multiplied by `k`.
- Keep `k ≥ 0.7`, or zoom in.
- **Screenshots are mobile now** (the user's rule). In the top half, a window shows a crop of the section the voice names, not the whole tall page. A 1170 px `webshot --mobile` crop at 780 px is `k` 0.67, and phone text is large enough for that. For the whole phone, use a portrait `K.win` of about 300x650 and push in ×1.4 on the beat.
- **Full screen (no avatar):** show the phone big, as in `work/ref_full/scenes/s7.html`:
  - a CSS phone 756x1278 with a 720x1242 screen;
  - screens cross-fade on their words;
  - an SVG overlay in the screenshot's own pixels (`viewBox` = crop size) holds the rings and the tap.
  - Or the three.js phone with a canvas texture in `s2.html`.

**quote:**
- Use only the redacted crops in `assets/web/` (made with `chrome_shots.py import` + `crop --redact`), never `assets/pages/…`, which are the raw pages.
- Beat 1: the document page with the client details redacted.
- Beat 2: zoom to the line items (`K.highlight` under the key line).
- Beat 3: the total pops with `K.big`, or a ring on the total and `impact_soft`.
- Never show a signature or an approve button being pressed.

**social post:**
- Beat 1: the post card.
- Beat 2: zoom to the text or the media.
- Beat 3: the counters, or a comment typed with `K.type` if the post is the user's own CTA.

**site sweep** (`_examples/p3.html`):
- `K.sweep` inside the segment, across 2–4 screenshots. Use mobile cards of about 250x540, all of them mobile. The old desktop 760x475 card is used only when the user asked for desktop shots.
- Run it from the organisation's name to the end of the clip.

**statement** (`_examples/stmt.html`): `g.dim`, `K.statement`, `K.lines`. Set `seam_captions: false`.

**more** (`_examples/more.html`):
- Back to the wall, with the shown items `checked`.
- The camera hops to each tile as the voice names it (`g.select` on its `WORD`).
- A label with the number or "ויש עוד".

**cta** (`_examples/cta.html`):
1. The checked wall; one tile picked, then gone on "להעלים".
2. `K.comments` with the keyword.
3. The notification from the user's logo (`assets/images/logo_automatzyoni.jpg`).
4. `K.label` with "כתבו ״X״".

## 5. Tiles and the plan

- `plan.kit.tiles` holds about 20 tiles (a 5x4 wall): `{id, name, label?, icon}`.
  - `icon` is `"assets/logos/x.png"`, `{glyph: "assets/icons/x.svg", bg: "linear-gradient(...)"}` or `{text: "M", bg}`.
- Put the video's items among them, with their real icons from `logos.py`.
  - **Put every tile a scene names (segments, "ויש עוד", the CTA's checks) in the three middle columns.** At the overview the two outer columns are cut by the frame edge, so a tile there is named while half off-screen. Columns run right to left: list index `i` sits in column `i % 5`, with column 0 on the right. Fill the rest with believable automation tiles; the reference's set is in `ENGINE/work/ref_avatar/plan.json`.
- **Glyph icons:** Material Symbols, 17 of them in `media/icons`. Add more from the same set.
- **Scenes in the plan:** `plan.scenes` = `[{id, clips:[{id, pre?, quiet?}], lead, gap, tail, seam_captions?}]`.
  - `lead` / `tail` add air before or after the voice.
  - `pre` adds a pause before a clip.
  - `quiet: [a, b]` (seconds) is a window with no captions.

## 6. Continuity

Scenes meet on matched states, so the cut is invisible:
- A segment with `next: "x"` ends framed on tile x at the `MID` zoom. The next scene starts with `startOn: true` on k = x.
- A segment that ends on `endCam: K.OVERVIEW` is followed by a scene that starts on `K.OVERVIEW`.
- The hook ends on the clean, undimmed wall at `K.OVERVIEW`.
- `done` lists every tile already checked in earlier scenes.

## 7. Before `finish`

- `run.py top work/<slug>` passes with no errors. Expected warnings: composition size, `film_silent`, `first_frame_empty`.
- `d2v snap` stills: every scene shows its content at the beats.
  - No text is cut at the safe edges.
  - Screenshots are readable (text at least 10 px after scaling).
  - Nothing private is visible.
- No asset path is built from pieces.
- Changing a clip's words means checking every `WORD()` that names a word from it.
