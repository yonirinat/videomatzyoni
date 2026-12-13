# Motion libraries: GSAP plugins, three.js, generated backdrops

Opt-in tools for scenes that need more than the kit. They were proved on `ENGINE/work/ref_gen` (a full-screen
1080x1920 reel, no avatar), whose eight scenes are working examples: `work/ref_gen/scenes/s1.html` … `s8.html`.

## Contents
1. Turning them on (`plan.libs`)
2. GSAP plugins: what each is for
3. three.js layers (`THREE_LAYER`)
4. Generated backdrops and cut-out layers
5. Full-screen reels (no avatar)
6. Measured facts and traps

## 1. Turning them on

```json
"libs": ["CustomEase", "CustomWiggle", "SplitText", "DrawSVGPlugin", "MorphSVGPlugin", "MotionPathPlugin", "three"]
```
- `d2v build` adds one `<script>` per plugin (GSAP 3.15.0, jsDelivr) and a `gsap.registerPlugin(...)` to `project/index.html`.
  - `CustomWiggle` and `CustomBounce` pull in `CustomEase` by themselves.
  - Allowed names: `CustomEase`, `CustomWiggle`, `CustomBounce`, `SplitText`, `DrawSVGPlugin`, `MorphSVGPlugin`, `MotionPathPlugin`, `ScrambleTextPlugin`, `TextPlugin`, `Physics2DPlugin`, `PhysicsPropsPlugin`, `Flip`, `three`. Any other name stops the build.
- `"three"` adds the `THREE_LAYER` helper to every scene's runtime (section 3). Nothing is loaded until a scene calls it.
- **Without `plan.libs` the build is unchanged.** A copy of `work/ref_avatar` built with the old and the new `d2v_build.py` gave an empty `diff -r`.
- `tools/kit_sfx.py` loads the same `<head>` scripts from `project/index.html`, so plugin scenes don't fail its timeline check.
- **Licences:**
  - GSAP and all its plugins are free under GSAP's standard "no charge" licence (Webflow), commercial use included. The one exclusion is building a visual no-code animation tool that competes with Webflow.
  - three.js is MIT.
  - Neither needs a credit line.

## 2. GSAP plugins

| Plugin | Use it for | One line from the examples |
|---|---|---|
| SplitText | Words or letters arriving one by one | `const sp = new SplitText("#@@-q1t", { type: "words" }); tl.fromTo(sp.words, { y: 46, opacity: 0 }, { y: 0, opacity: 1, stagger: 0.09, duration: 0.42, ease: SPRING.card }, at);` |
| DrawSVGPlugin | A stroke drawn on: an outline, a connecting line | `tl.fromTo("#@@-line", { drawSVG: "0% 0%" }, { drawSVG: "0% 40%", duration: 0.4 }, t);` then `tl.to(... "0% 75%")` per step |
| MorphSVGPlugin | One icon turning into another (send → ✓) | `tl.to("#@@-arrow", { morphSVG: "#@@-check", duration: 0.45 }, t);` with the target path hidden (`visibility:hidden`) |
| MotionPathPlugin | An element travelling a curve | `motionPath: { path: [{x,y}, {x,y}, …], curviness: 1.4 }`, with an `onUpdate` that moves anything that follows it (the lens in s3) |
| CustomEase / CustomWiggle | A shake, a wobble, a custom curve | `const wig = CustomWiggle.create("@@-wig", { wiggles: 7, type: "easeOut" }); tl.fromTo("#@@-m1", { rotation: 0 }, { rotation: 22, duration: 0.9, ease: wig }, t);` |

**Hebrew / RTL:**
- `SplitText` with `type: "words"` keeps the RTL order, so the first word arrives on the right.
- `type: "chars"` works for Hebrew without niqqud ("ויש עוד" in s6). Don't use it on vocalized text, because the marks split away from their letters.
- Put punctuation that should not move (the "?" in s1) in its own `<span>` outside the split element.

**Not seek-safe: `ScrambleTextPlugin`.** It draws random glyphs, so the same frame differs from render to render. s2 decodes the name with a hashed glyph per (letter, frame) instead:
```js
const HEB = "אבגדהוזחטיכלמנסעפצקרשת";
const decode = (sel, at, d) => { const el = q(sel), fin = el.textContent, P = { p: 0 };
  tl.fromTo(P, { p: 0 }, { p: 1, duration: d, ease: "none", onUpdate: () => {
    const n = Math.floor(P.p * (fin.length + 1)), f = Math.floor(P.p * d * 30);
    el.textContent = fin.split("").map((c, i) => (i < n || c === " ") ? c : HEB[(i * 7 + f * 13) % HEB.length]).join(""); } }, at); };
```

## 3. three.js layers

```js
THREE_LAYER("#@@-cv", async (THREE, canvas) => {
  const r = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true });
  r.setPixelRatio(1); r.setSize(W, H, false); r.outputColorSpace = THREE.SRGBColorSpace;
  const scene = new THREE.Scene(), cam = new THREE.PerspectiveCamera(35, W / H, 0.1, 200);
  const tex = await new THREE.TextureLoader().loadAsync("assets/images/gen/s2b.png");   // literal path
  tex.colorSpace = THREE.SRGBColorSpace;
  // ...build...
  return (t) => { /* place everything from t = scene seconds */ r.render(scene, cam); };
});
```
- **How it runs:**
  - `THREE_LAYER` loads three.js 0.181.2 with `import()` and registers the setup on `window.__hf.buildReady`, so the render waits until the textures are in.
  - It then draws from a GSAP proxy tween on the scene's `tl`, so every frame is a pure function of `t`.
  - It needs a `<canvas id="@@-cv" width="1080" height="1920">` in the markup.
- **Don't drive it from HyperFrames' `hf-seek` / `window.__hfThreeTime`.** They carry the global film time: measured `tl=0.50 hf=1.00` in a sub-composition that starts at 0.5 s.
- **No static `import` in a scene.** All of a scene's scripts are merged into one classic `<script>` (an IIFE), and since r150 three.js has no UMD build. `import()` inside the helper is the way in.
- **Time-based state only:** compute positions from `t` with smoothstep or ease functions, with no accumulated state between frames.
- Recipes:
  - **2.5D dolly (s2):** the backdrop is a textured plane 1.12× the view, and the camera pushes in from z 30.4 to 25.4. A cut-out keeps a fixed distance (`ph.position.z = cam.position.z - 18`), so the backdrop grows and the cut-out doesn't: parallax. Chat bubbles are `CanvasTexture` planes that pop in on `WORD()` times.
  - **Carousel (s6):** three cut-outs on a ring of radius 3.0, with the ring yaw `psi` set from the word times.
    - Each child's yaw must subtract the ring's yaw (`m.rotation.y = -wa * 0.45 - psi`), or an item rotates its back to the camera. With the default `FrontSide` it then vanishes. Use `side: THREE.DoubleSide` as well.
    - In RTL the next item waits on the right (`ang = i * 120°`, `psi` decreasing).

## 4. Generated backdrops and cut-out layers

- **Backdrops:** Z-Image Turbo (Open-Generative-AI's sd.cpp build, `open-generative-ai/_eval/zimg.py --batch jobs.json`).
  - One style suffix for every image keeps the film consistent.
  - The prompt ends with "No text, no letters, no numbers, no logos, no writing anywhere".
  - Output paths must be absolute: zimg resolves relative ones against `_eval`.
- **Look at every image before using it.** Image models get religious and symbolic objects wrong. Measured on this project:
  - The mezuzah came out as an intercom panel (1 of 1), and as a gold pen hanging on the wall (3 of 3).
  - Fix: ask for "a plain door frame with nothing mounted on it", and draw the object as an SVG overlay (s1), placed on coordinates read from a grid drawn over the image.
- **Cut-outs:** `rembg` with `isnet-general-use` in `envs/matte` (CPU). Trim to the alpha box plus a 24 px margin.
  - A base the same colour as the background is removed with it: the clay button lost its cream pedestal.
- **Layout:** the backdrop subject sits in the middle. Text goes in cream cards at y 290–560, and the band around the pill captions (y ≈ 1087–1173) stays clear.

## 5. Full-screen reels (no avatar)

- `plan.format` is 1080x1920, `plan.safe` is `{top: 269, bottom: 672, side: 65}` (Meta Reels), and `plan.avatar` is null.
- `compose.py final` is built for top + avatar. For full screen, the project has `local/compose_full.py`, which reuses `compose.py`'s functions without changing them:
  - voice master;
  - SFX stem;
  - ducked music bed;
  - two-pass loudnorm to −14 LUFS;
  - pill captions, with the light/dark choice measured at the caption band;
  - בס"ד and the AI label in the ASS layer.
- Captions stay inside the safe zone. The script refuses a band outside y 269–1248.

## 6. Measured facts and traps

| What | Measured |
|---|---|
| HyperFrames render, 4 s, 1080x1920, draft, three.js + 5 plugins | 17.4 s; GPU probe "hardware" (ANGLE D3D11, RTX 5070 Ti) |
| Z-Image 1088x1920 / 1024x1024 | ≈14.0 s / ≈7.5 s per image; VRAM peak 12,580 MiB (baseline 1,897) |
| Z-Image batch, 15 images / 6 images | 170.5 s / 83.5 s |
| rembg isnet, 6 cut-outs on CPU | 9.5 s |

- **The build's asset scanner reads literal paths only.** A template literal (`` `assets/images/gen/${f}.png` ``) stopped the build with "missing assets". Write each path out in full.
- **`d2v check` facts:** every number on screen must be in `source/text.txt` or `facts.md`. Step numbers (1, 2, 3) go into `plan.allow_tokens`.
- **A counter whose DOM starts at the final value** flashes it before counting. Start the element at 0, as s4 does.
- **Sound cues without the kit:** `K` is `null` in a scene that has no `<div id="@@-k" class="k-root">`, so `K.CUE` throws and the timeline is never registered. Such scenes record cues with a one-line helper that `tools/kit_sfx.py` reads the same way. ref_gen: 24 cues on 7 scenes, with s5 (mourning) silent on purpose.
  ```js
  const SFX = (name, at, gain = 1) => { if (at >= 0 && at < SLOT) (window.__kitSfx = window.__kitSfx || []).push({ scene: SCENE, name, at: Math.round(at * 1000) / 1000, gain }); };
  ```
