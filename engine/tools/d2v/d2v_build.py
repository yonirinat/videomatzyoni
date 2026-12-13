"""`d2v.py build`: plan + layout + authored scenes -> a HyperFrames project.

Scene sources live in <work>/scenes/<id>.html (a <style>, the markup, a <script>). The builder
wraps each one into compositions/<id>.html with the shared runtime (timeline, springs, timing
helpers bound to the voice), writes the captions composition and the root index.html, copies the
referenced assets, then re-applies media treatments and the music carve.
"""
import glob
import json
import os
import re
import shutil

from d2v_common import (HOME, Work, carve_script, hf_cmd, load_json, run, safe_zone, unit, write_text)
from d2v_fx import fx_composition, fx_config, make_sfx, sfx_tags

ASSET_DIRS = {"images": ("media", "images"), "pages": ("source", "pages"), "source": ("source", "images"),
              "fonts": ("media", "fonts"), "music": ("media", "music"), "video": ("media", "video"),
              # free-avatar-test kit: real logos (tools/logos.py), web captures (tools/webshot.py), glyph icons
              "logos": ("media", "logos"), "web": ("media", "web"), "icons": ("media", "icons")}
KIT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "d2v_assets", "kit")
PALETTE_DEFAULT = {"bg": "#111827", "surface": "#FFFFFF", "ink": "#FFFFFF", "ink_on_surface": "#111827",
                   "accent": "#F5B700", "accent2": "#3B82F6", "muted": "#C9CED8"}

# opt-in libraries, plan.libs = ["SplitText", "DrawSVGPlugin", ..., "three"]. GSAP's plugins are free under GSAP's
# standard licence (commercial use included); three.js is MIT. Without plan.libs the build is byte-identical to before.
GSAP_VER, THREE_VER = "3.15.0", "0.181.2"
GSAP_PLUGINS = ["CustomEase", "CustomWiggle", "CustomBounce", "SplitText", "DrawSVGPlugin", "MorphSVGPlugin",
                "MotionPathPlugin", "ScrambleTextPlugin", "TextPlugin", "Physics2DPlugin", "PhysicsPropsPlugin", "Flip"]
THREE_RT = r"""
  // ---- three.js layer (plan.libs "three"): drawn from the scene clock, so it is seek-safe.
  // THREE_LAYER("#sid-cv", async (THREE, canvas) => { ...build, await loader.loadAsync(...)...; return (t) => {...; r.render(scene, cam);}; })
  // t = scene seconds (0..SLOT). HyperFrames' own __hfThreeTime / hf-seek carry the GLOBAL time (measured: scene start
  // + local), so scenes never read them. The render waits on window.__hf.buildReady until setup resolves.
  const THREE_URL = "https://cdn.jsdelivr.net/npm/three@__THREE__/build/three.module.js";
  const THREE_LAYER = (canvas, setup, key = "three") => {
    let draw = null; const P3 = { t: 0 };
    tl.fromTo(P3, { t: 0 }, { t: SLOT, duration: SLOT, ease: "none", onUpdate: () => { if (draw) draw(P3.t); } }, 0);
    window.__hf = window.__hf || {}; window.__hf.buildReady = window.__hf.buildReady || {};
    window.__hf.buildReady[SCENE + "-" + key] = import(THREE_URL).then(async (THREE) => {
      draw = await setup(THREE, typeof canvas === "string" ? q(canvas) : canvas);
      draw(Math.min(tl.time(), SLOT));
    });
  };
"""


def _lib_head(plan):
    """<script> tags for plan.libs' GSAP plugins (+ registerPlugin), '' when there are none."""
    libs = list(plan.get("libs") or [])
    bad = [x for x in libs if x not in GSAP_PLUGINS and x != "three"]
    if bad:
        raise SystemExit(f"plan.libs: unknown {bad}; allowed: three, {', '.join(GSAP_PLUGINS)}")
    if ("CustomWiggle" in libs or "CustomBounce" in libs) and "CustomEase" not in libs:
        libs.append("CustomEase")  # both are built on CustomEase
    plug = [p for p in GSAP_PLUGINS if p in libs]  # GSAP_PLUGINS order: CustomEase first
    if not plug:
        return ""
    return ("".join(f'\n    <script src="https://cdn.jsdelivr.net/npm/gsap@{GSAP_VER}/dist/{p}.min.js"></script>'
                    for p in plug) + f"\n    <script>gsap.registerPlugin({', '.join(plug)});</script>")

RUNTIME = r"""
  const tl = gsap.timeline({ paused: true });
  const q = (s) => document.querySelector(s);
  const qa = (s) => Array.from(document.querySelectorAll(s));
  const W = __W__, H = __H__, SAFE = __SAFE__, SLOT = __SLOT__, A = __ANCH__, SCENE = "__SID__";
  // reading direction: FWD is the x sign of "forward" (-1 in RTL); WIPE hides an element on its start side
  const BLEND = __BLEND__;  // true: scenes overlap and leave through a real transition (plan.fx.transition)
  const RTL = __RTL__, FWD = RTL ? -1 : 1, WIPE = RTL ? "inset(0 0 0 100%)" : "inset(0 100% 0 0)", SHOW = "inset(0 0 0 0%)";
  // Motion (motion.dev) spring physics, sampled at build time into seek-safe GSAP eases
  const mk = (S) => (p) => { if (p <= 0) return 0; if (p >= 1) return 1; const x = p * (S.length - 1), i = Math.floor(x); return S[i] + (S[i + 1] - S[i]) * (x - i); };
  const SPRING = { __SPRINGS__ }, SD = { __SD__ };
  // never more than 3 reveals a second: space repeated reveals by at least STEP
  const STEP = 0.34;
  // ---- timing bound to the voice (scene-local seconds)
  const nrm = (s) => String(s).replace(/[֑-ׇ]/g, "").replace(/[^\p{L}\p{N}_]/gu, "").toLowerCase();
  const CLIP = (id) => { const c = A.clips[id]; if (!c) throw new Error(`clip ${id} is not voiced in scene ${SCENE}`); return { start: c[0], end: c[1] }; };
  const WORD = (id, which, edge = "start") => {
    const ws = A.words[id]; if (!ws) throw new Error(`clip ${id} is not voiced in scene ${SCENE}`);
    let i = which;
    if (typeof which !== "number") { const n = nrm(which); i = A.wtext[id].findIndex((w) => w === n); if (i < 0) i = A.wtext[id].findIndex((w) => w.startsWith(n)); }
    else if (which < 0) i = ws.length + which;
    if (i < 0 || i >= ws.length) throw new Error(`word ${which} not found in clip ${id}`);
    return edge === "end" ? ws[i][1] : ws[i][0];
  };
  const GROUP = (id, k, edge = "start") => {
    const gs = A.groups[id]; if (!gs) throw new Error(`clip ${id} is not voiced in scene ${SCENE}`);
    const g = gs[k < 0 ? gs.length + k : k]; if (!g) throw new Error(`group ${k} not in clip ${id}`);
    return edge === "end" ? g[1] : g[0];
  };
  // ---- motion helpers (opacity never springs; position/scale do)
  const arrive = (t, at, from = { y: 60 }, kind = "card") => {
    tl.fromTo(t, { opacity: 0, filter: "blur(8px)" }, { opacity: 1, filter: "blur(0px)", duration: 0.22, ease: "power2.out" }, at);
    tl.fromTo(t, { x: 0, y: 0, scale: 1, ...from }, { x: 0, y: 0, scale: 1, duration: SD[kind], ease: SPRING[kind] }, at);
  };
  const blurIn = (t, at, d = 0.22, b = 8) =>
    tl.fromTo(t, { opacity: 0, filter: "blur(" + b + "px)" }, { opacity: 1, filter: "blur(0px)", duration: d, ease: "power3.out" }, at);
  const pop = (t, at, from = 0.4) => {
    tl.fromTo(t, { opacity: 0 }, { opacity: 1, duration: 0.15, ease: "power2.out" }, at);
    tl.fromTo(t, { scale: from }, { scale: 1, duration: SD.pop, ease: SPRING.pop }, at);
  };
  const out = (t, at, d = 0.2) => tl.to(t, { opacity: 0, filter: "blur(8px)", duration: d, ease: "power2.in" }, at);
  const outAll = (at = SLOT - 0.22) => { if (!BLEND) out("#" + SCENE + "-stage", at); };
  const reveal = (sel, at, step = STEP, from = { y: 40 }) => qa(sel).forEach((el, k) => arrive(el, at + k * Math.max(step, STEP), from));
  // photo layer: opacity only (no filters on photos) and a slow push-in on the inner image
  const photoIn = (p, at = 0, d = 0.35, from = 1.1) => {
    tl.fromTo(p + "-ph", { opacity: 0 }, { opacity: 1, duration: d, ease: "power1.inOut" }, at);
    tl.fromTo(p + "-img", { scale: from }, { scale: 1, duration: SLOT, ease: "none" }, 0);
  };
  const photoOut = (p, at = SLOT - 0.22) => { if (!BLEND) tl.to([p + "-ph", p + "-scrim"], { opacity: 0, duration: 0.22, ease: "power2.in" }, at); };
  // count-up: the number appears and rolls over [start, end], then settles on a spring
  const count = (sel, to, start, end, o = {}) => {
    const el = q(sel), box = o.box ? q(o.box) : el, d = Math.max(0.5, end - start), st = { v: o.from || 0 };
    const dec = o.decimals || 0, loc = o.locale || "en-US";
    const f = (v) => Number(v).toLocaleString(loc, { minimumFractionDigits: dec, maximumFractionDigits: dec });
    tl.fromTo(box, { opacity: 0 }, { opacity: 1, duration: 0.15, ease: "power2.out" }, start);
    tl.fromTo(st, { v: o.from || 0 }, { v: to, duration: d, ease: "power2.out", onUpdate: () => { el.textContent = f(st.v); } }, start);
    tl.fromTo(box, { scale: 1.07 }, { scale: 1, duration: SD.price, ease: SPRING.price }, start + d);
    return start + d;
  };
  // ---- kinetic type (the "motion graphics showreel" vocabulary: fast, hard landings)
  // shake: a 3-frame jolt on x, ending at rest
  const shake = (t, at, amp = 9) => { const f = 1 / 30; [amp, -amp * 0.65, amp * 0.35, 0].forEach((x, k) => tl.set(t, { x }, at + k * f)); };
  // slam: arrives big and lands in ~0.25 s, then jolts (headlines, numbers, key words)
  const slam = (t, at, from = 1.45) => {
    tl.fromTo(t, { opacity: 0 }, { opacity: 1, duration: 0.05, ease: "none" }, at);
    tl.fromTo(t, { scale: from }, { scale: 1, duration: 0.24, ease: "power4.out" }, at);
    shake(t, at + 0.24);
  };
  // punch: a quick zoom pulse on something already on screen (emphasis on a beat)
  const punch = (t, at, amt = 1.08) => tl.fromTo(t, { scale: amt }, { scale: 1, duration: 0.32, ease: "power3.out" }, at);
  // whip: slides in fast along the reading direction with a smear of blur
  const whip = (t, at, dist = 260) => {
    tl.fromTo(t, { opacity: 0, x: -FWD * dist, filter: "blur(14px)" }, { opacity: 1, x: 0, filter: "blur(0px)", duration: 0.26, ease: "expo.out" }, at);
    tl.set(t, { filter: "none" }, at + 0.27);
  };
"""


def _caption_geom(plan):
    """(font size, bottom offset, frame-bottom margin the scenes' .stage keeps free) for the captions."""
    w, h = plan["format"]["width"], plan["format"]["height"]
    s = plan.get("safe") or safe_zone(w, h)
    c = plan.get("captions") or {}
    k = unit(w, h)
    size = c.get("size") or round((54 if c.get("style") == "karaoke" else 44) * k)
    bottom = c.get("bottom") or round(s["bottom"] + 40 * k)
    if c.get("style") == "none":
        return size, bottom, s["bottom"]
    return size, bottom, max(s["bottom"], round(bottom + 2 * 1.3 * size + 40 * k))


TRANS_IN = {
    "zoom": 'tl.fromTo(WR, { opacity: 0, scale: 1.3, filter: "blur(14px)" }, { opacity: 1, scale: 1, filter: "blur(0px)", duration: OV, ease: "power3.out" }, 0);\n    tl.set(WR, { filter: "none" }, OV + 0.02);',
    "whip": 'tl.fromTo(WR, { x: FWD * W, filter: "blur(22px)" }, { x: 0, filter: "blur(0px)", duration: OV, ease: "expo.inOut" }, 0);\n    tl.set(WR, { filter: "none" }, OV + 0.02);',
    "push": 'tl.fromTo(WR, { x: FWD * W }, { x: 0, duration: OV, ease: "power3.inOut" }, 0);',
    "fade": 'tl.fromTo(WR, { opacity: 0 }, { opacity: 1, duration: OV, ease: "none" }, 0);',
}
TRANS_OUT = {
    "zoom": 'tl.to(WR, { scale: 1.35, filter: "blur(14px)", duration: OV, ease: "power2.in" }, SLOT);',
    "whip": 'tl.to(WR, { x: -FWD * W, filter: "blur(22px)", duration: OV, ease: "expo.inOut" }, SLOT);',
    "push": 'tl.to(WR, { x: -FWD * W, duration: OV, ease: "power3.inOut" }, SLOT);',
    "fade": "",  # the incoming scene fades in over it
}


def _transition_js(sid, tin, tout, ov):
    """Only the moves this scene uses (static lint counts every tween it can see)."""
    lines = [TRANS_IN.get(tin or "", ""), TRANS_OUT.get(tout or "", "")]
    body = "\n    ".join(x for x in lines if x)
    if not body:
        return ""
    return (f'\n  // ---- scene transition (build-generated from plan.fx.transition: in={tin}, out={tout})\n'
            f'  (function () {{\n    const WR = "#{sid}-wrap", OV = {ov};\n    {body}\n  }})();\n')
BLEND_KINDS = ("zoom", "whip", "push", "fade")


def _transitions(plan, n):
    """Per-boundary blend transitions (cycled from fx.transition) and the overlap; ([], 0) for overlays/none."""
    fx = plan.get("fx") or {}
    kinds = fx.get("transition") or "none"
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if not any(k in BLEND_KINDS for k in kinds):
        return [], 0.0
    seq = [kinds[i % len(kinds)] for i in range(max(0, n - 1))]
    return [k if k in BLEND_KINDS else "fade" for k in seq], float(fx.get("overlap", 0.5))


def _kit_css(plan):
    """free-avatar-test: plan.kit -> the app-tile kit CSS and its fonts (KLatin / KHeb)."""
    kit = plan.get("kit")
    if not kit:
        return ""
    faces = "".join('@font-face{font-family:"%s";src:url("assets/fonts/%s") format("truetype");'
                    'font-weight:%s;font-style:normal;font-display:block;}\n' % (f["family"], f["file"], f.get("weights", "100 900"))
                    for f in kit.get("fonts", []))
    return faces + open(os.path.join(KIT_DIR, "kit.css"), encoding="utf-8").read()


def _base_css(plan):
    f = plan.get("font") or {}
    fam = f.get("family") or "sans-serif"
    face = ""
    if f.get("file"):
        reg_w = "400" if f.get("bold_file") else f.get("weights", "100 900")
        face = (f'@font-face{{font-family:"{fam}";src:url("assets/fonts/{f["file"]}") format("truetype");'
                f'font-weight:{reg_w};font-style:normal;font-display:block;}}\n')
        if f.get("bold_file"):  # static family: a real Bold for 600-900
            face += (f'@font-face{{font-family:"{fam}";src:url("assets/fonts/{f["bold_file"]}") format("truetype");'
                     f'font-weight:600 900;font-style:normal;font-display:block;}}\n')
    p = dict(PALETTE_DEFAULT, **(plan.get("palette") or {}))
    w, h = plan["format"]["width"], plan["format"]["height"]
    s = plan.get("safe") or safe_zone(w, h)
    var = "".join(f"--{k.replace('_', '-')}:{v};" for k, v in p.items())
    return face + f"""
#root{{position:absolute;inset:0;direction:{plan.get('dir', 'ltr')};font-family:"{fam}",system-ui,sans-serif;color:var(--ink);overflow:hidden;
  {var}--start-x:{'100%' if plan.get('dir') == 'rtl' else '0%'};--w:{w}px;--h:{h}px;--u:{unit(w, h):.4f}px;--safe-top:{s['top']}px;--safe-bottom:{s['bottom']}px;--safe-side:{s['side']}px;
  --safe-left:{s.get('left', s['side'])}px;--safe-right:{s.get('right', s['side'])}px;--stage-bottom:{_caption_geom(plan)[2]}px;
  --stage-top:{plan.get('stage_top') or s['top']}px;}}
#root *{{box-sizing:border-box;margin:0;padding:0;}}
.ltr{{direction:ltr;unicode-bidi:isolate;display:inline-block;}}
.num{{font-variant-numeric:tabular-nums;}}
.accent{{color:var(--accent);}}
.stage{{position:absolute;top:var(--stage-top);bottom:var(--stage-bottom);left:var(--safe-left);right:var(--safe-right);
  display:flex;flex-direction:column;justify-content:center;gap:calc(36 * var(--u));}}
.ph{{position:absolute;inset:0;overflow:hidden;opacity:0;}}
.ph-img{{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;transform-origin:50% 40%;}}
.scrim{{position:absolute;inset:0;}}
"""


def _ltr_runs(t):
    """Isolate Latin/digit runs so they read correctly inside RTL text."""
    return re.sub(r"[0-9A-Za-z₪$€£@][0-9A-Za-z%,.@/₪$€£\-]*[0-9A-Za-z%₪$€£]|[0-9A-Za-z]",
                  lambda m: f'<span class="ltr" dir="ltr">{m.group(0)}</span>', t)


def _parse_scene(src):
    css = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", src, re.S))
    js = "\n".join(re.findall(r"<script[^>]*>(.*?)</script>", src, re.S))
    body = re.sub(r"<style[^>]*>.*?</style>|<script[^>]*>.*?</script>", "", src, flags=re.S)
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S).strip()  # template notes stay out of the film
    return css, body, js


def _wrap(plan, sid, slot, anch, css, body, js, springs, tin=None, tout=None, ov=0.0, blend=False, kit=False):
    w, h = plan["format"]["width"], plan["format"]["height"]
    rt = (RUNTIME.replace("__W__", str(w)).replace("__H__", str(h))
          .replace("__SAFE__", json.dumps(plan.get("safe") or safe_zone(w, h)))
          .replace("__SLOT__", str(slot)).replace("__ANCH__", json.dumps(anch, ensure_ascii=False))
          .replace("__SID__", sid).replace("__RTL__", "true" if plan.get("dir") == "rtl" else "false")
          .replace("__SPRINGS__", ", ".join(f'{k}: mk({json.dumps(v["samples"])})' for k, v in springs.items()))
          .replace("__SD__", ", ".join(f'{k}: {v["durationSec"]}' for k, v in springs.items()))
          .replace("__BLEND__", "true" if blend else "false"))
    if kit and plan.get("kit"):  # free-avatar-test: the app-tile kit (K.*) before the scene code
        rt += ("\n  const KIT = " + json.dumps(plan["kit"], ensure_ascii=False) + ";\n"
               + open(os.path.join(KIT_DIR, "kit.js"), encoding="utf-8").read())
        css = _kit_css(plan) + "\n" + css
    if "three" in (plan.get("libs") or []):
        rt += THREE_RT.replace("__THREE__", THREE_VER)
    if blend:
        js = js + _transition_js(sid, tin, tout, ov)
        body = f'<div id="{sid}-wrap" class="scene-wrap">\n{body}\n</div>'
        css = ".scene-wrap{position:absolute;inset:0;transform-origin:50% 50%;}\n" + css
    return f"""<template>
<style>
{_base_css(plan)}
{css}
</style>
<div id="root" data-composition-id="{sid}" data-width="{w}" data-height="{h}">
{body}
</div>
<script>
(function () {{
{rt}
  // ---------------- scene
{js}
  window.__timelines["{sid}"] = tl;
}})();
</script>
</template>
"""


def _caption_words(lay, caps):
    """Per caption line, [start, end] of each displayed word: the voice's word timings when the counts
    match (spoken digits vs words can differ), else the line's speech spread by character length."""
    sc_start = {s["id"]: s["start"] for s in lay["scenes"]}
    out = []
    for c in caps:
        toks = c["text"].split()
        info = lay["clips"].get(c["clip"]) or {}
        ws = []
        if info.get("scene") in sc_start:
            sid = info["scene"]
            ws = [[sc_start[sid] + a, sc_start[sid] + b]
                  for a, b in (lay["anchors"].get(sid, {}).get("words", {}).get(c["clip"]) or [])]
            ws = [x for x in ws if c["start"] - 0.02 <= x[0] < c["end"]]
        if toks and len(ws) == len(toks):
            out.append(ws)
            continue
        a = ws[0][0] if ws else c["start"] + 0.08
        b = ws[-1][1] if ws else c["end"] - 0.12
        n = sum(len(t) for t in toks) or 1
        acc, res = a, []
        for t in toks:
            d = (b - a) * len(t) / n
            res.append([acc, acc + d])
            acc += d
        out.append(res)
    return out


def _captions(plan, caps, springs, cap_words=None):
    w, h = plan["format"]["width"], plan["format"]["height"]
    s = plan.get("safe") or safe_zone(w, h)
    c = plan.get("captions") or {}
    k = unit(w, h)
    size, bottom, _ = _caption_geom(plan)
    rtl = plan.get("dir") == "rtl"
    style = c.get("style", "plain")
    if style == "karaoke":
        # bold words with a shadow, no box; the word being said lights up in the accent colour and pops
        pal = dict(PALETTE_DEFAULT, **(plan.get("palette") or {}))
        hi, ink = c.get("highlight") or pal["accent"], c.get("color", "#FFFFFF")
        css = f"""
.cap{{position:absolute;left:{s.get('left', s['side'])}px;right:{s.get('right', s['side'])}px;bottom:{bottom}px;text-align:center;opacity:0;visibility:hidden;}}
.cap-pill{{display:inline-block;max-width:100%;font-size:{size}px;line-height:1.25;text-wrap:balance;font-weight:800;color:{ink};
  text-shadow:0 {round(3*k)}px 0 rgba(0,0,0,0.35),0 {round(6*k)}px {round(24*k)}px rgba(0,0,0,0.8);}}
.cap .w{{display:inline-block;transform-origin:50% 70%;margin-inline:0.05em;}}
"""
        lines = []
        for i, x in enumerate(caps):
            toks = x["text"].split()
            parts = [f'<span class="w" id="cap-{i}-{j}">{_ltr_runs(t) if rtl else t}</span>' for j, t in enumerate(toks)]
            if rtl:
                # consecutive Latin words inside an RTL line would be laid out right-to-left ("Success Customer"):
                # keep each run of Latin tokens in one LTR-isolated group, word spans (and their timings) intact
                latin = [bool(re.fullmatch(r"[0-9A-Za-z@₪$€£][0-9A-Za-z%,.:;!?@/₪$€£\-]*", t)) for t in toks]
                grouped, j = [], 0
                while j < len(toks):
                    if latin[j] and j + 1 < len(toks) and latin[j + 1]:
                        k2 = j
                        while k2 < len(toks) and latin[k2]:
                            k2 += 1
                        grouped.append('<span dir="ltr" style="unicode-bidi:isolate;display:inline-block">' + " ".join(parts[j:k2]) + '</span>')
                        j = k2
                    else:
                        grouped.append(parts[j])
                        j += 1
                parts = grouped
            spans = " ".join(parts)
            lines.append(f'<div class="cap" id="cap-{i}"><span class="cap-pill">{spans}</span></div>')
        body = "\n".join(lines)
        data = json.dumps([[round(x["start"], 3), round(x["end"], 3), [[round(a, 3), round(b, 3)] for a, b in ws]]
                           for x, ws in zip(caps, cap_words or [[] for _ in caps])])
        js = f"""  const CAPS = {data};
  CAPS.forEach(([st, en, ws], i) => {{
    const g = "#cap-" + i;
    tl.set(g, {{ opacity: 1, visibility: "visible" }}, st);
    tl.fromTo(g + " .cap-pill", {{ y: 14, scale: 0.94 }}, {{ y: 0, scale: 1, duration: 0.22, ease: "power3.out" }}, st);
    ws.forEach(([a, b], j) => {{
      const el = "#cap-" + i + "-" + j;
      tl.set(el, {{ color: "{hi}" }}, a);
      // immediateRender off: words not yet said must stay at scale 1, or they swell into the gaps
      tl.fromTo(el, {{ scale: 1.16 }}, {{ scale: 1, duration: 0.2, ease: "power2.out", immediateRender: false }}, a);
      tl.set(el, {{ color: "{ink}" }}, Math.min(b, en));
    }});
    tl.set(g, {{ opacity: 0, visibility: "hidden" }}, en);
  }});"""
        return css, body, js
    if style == "brand":
        pill = (f"padding:{round(12*k)}px {round(30*k)}px {round(14*k)}px;border-radius:{round(24*k)}px;"
                f"background:color-mix(in srgb,var(--bg) 86%,transparent);border:{max(1, round(2*k))}px solid "
                f"color-mix(in srgb,var(--accent) 45%,transparent);font-weight:600;color:var(--ink);"
                f"box-shadow:0 {round(10*k)}px {round(30*k)}px rgba(0,0,0,0.3);transform-origin:50% 100%;")
    else:  # plain subtitles: white on translucent grey, no animation
        pill = (f"padding:{round(8*k)}px {round(22*k)}px {round(10*k)}px;border-radius:{round(6*k)}px;"
                f"background:{c.get('background', 'rgba(40,40,40,0.62)')};font-weight:500;color:{c.get('color', '#FFFFFF')};")
    css = f"""
.cap{{position:absolute;left:{s.get('left', s['side'])}px;right:{s.get('right', s['side'])}px;bottom:{bottom}px;text-align:center;opacity:0;visibility:hidden;}}
.cap-pill{{display:inline-block;max-width:100%;font-size:{size}px;line-height:1.3;text-wrap:balance;{pill}}}
"""
    body = "\n".join(f'<div class="cap" id="cap-{i}"><span class="cap-pill">{_ltr_runs(x["text"]) if rtl else x["text"]}</span></div>'
                     for i, x in enumerate(caps))
    times = json.dumps([[round(x["start"], 3), round(x["end"], 3)] for x in caps])
    if style == "brand":
        js = f"""  const CAPS = {times};
  CAPS.forEach(([st, en], i) => {{
    const g = "#cap-" + i;
    tl.set(g, {{ visibility: "visible" }}, st);
    tl.fromTo(g, {{ opacity: 0 }}, {{ opacity: 1, duration: 0.12, ease: "power2.out" }}, st);
    tl.fromTo(g + " .cap-pill", {{ scale: 0.9, y: 12 }}, {{ scale: 1, y: 0, duration: SD.pop, ease: SPRING.pop }}, st);
    tl.to(g, {{ opacity: 0, duration: 0.12, ease: "power2.in" }}, en - 0.12);
    tl.set(g, {{ visibility: "hidden" }}, en);
  }});"""
    else:
        js = f"""  const CAPS = {times};
  // plain subtitles: each line simply appears and disappears
  CAPS.forEach(([st, en], i) => {{
    const g = "#cap-" + i;
    tl.set(g, {{ opacity: 1, visibility: "visible" }}, st);
    tl.set(g, {{ opacity: 0, visibility: "hidden" }}, en);
  }});"""
    return css, body, js


def _copy_assets(W, refs):
    """Copy every assets/<kind>/<file> the compositions reference from its work-folder home."""
    missing = []
    for kind, name in sorted(refs):
        if kind not in ASSET_DIRS:
            continue
        src = os.path.join(W.root, *ASSET_DIRS[kind], name)
        dst = os.path.join(W.project, "assets", kind, name)
        if not os.path.exists(src):
            missing.append(f"assets/{kind}/{name} (expected at {src})")
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src) or os.path.getsize(dst) != os.path.getsize(src):
            shutil.copyfile(src, dst)
    if missing:
        raise SystemExit("missing assets:\n  " + "\n  ".join(missing))


def cmd_build(a):
    W = Work(a.work)
    plan = W.plan()
    lib_head = _lib_head(plan)  # validates plan.libs before anything is written
    lay_p = os.path.join(W.vo, "layout.json")
    if not os.path.exists(lay_p):
        raise SystemExit("no vo/layout.json: run  d2v.py layout  first")
    lay, caps = W.layout(), W.captions()
    sp_p = os.path.join(HOME, "springs.json")
    if not os.path.exists(sp_p):
        raise SystemExit("no springs.json: run  d2v.py setup  first")
    springs = load_json(sp_p)
    w, h, fps = plan["format"]["width"], plan["format"]["height"], plan["format"].get("fps", 30)
    P = W.project
    os.makedirs(os.path.join(P, "compositions"), exist_ok=True)
    sc_by_id = {s["id"]: s for s in lay["scenes"]}
    plan_ids = [s["id"] for s in plan["scenes"]]
    if plan_ids != [s["id"] for s in lay["scenes"]]:
        raise SystemExit("plan.json scenes changed since the last layout: run  d2v.py layout  again")

    refs, html_all, warnings = set(), "", []
    trans, ov = _transitions(plan, len(plan_ids))
    blend = bool(trans)
    host_dur = {sid: round(sc_by_id[sid]["dur"] + (ov if blend and i < len(plan_ids) - 1 else 0), 3)
                for i, sid in enumerate(plan_ids)}
    for i, sid in enumerate(plan_ids):
        sp = os.path.join(W.scenes, f"{sid}.html")
        if not os.path.exists(sp):
            raise SystemExit(f"missing scene source: {sp}")
        css, body, js = _parse_scene(open(sp, encoding="utf-8").read().replace("@@", sid)
                                     .replace("__SCENE_DUR__", str(host_dur[sid])))
        for m in re.finditer(r'id="([^"]+)"', body):
            if not m.group(1).startswith(sid + "-"):
                warnings.append(f"{sid}: id '{m.group(1)}' should start with '{sid}-' (ids are global across scenes)")
        tin = trans[i - 1] if blend and i > 0 else None
        tout = trans[i] if blend and i < len(plan_ids) - 1 else None
        html = _wrap(plan, sid, sc_by_id[sid]["dur"], lay["anchors"].get(sid, {}), css, body, js, springs,
                     tin, tout, ov, blend, kit=True)
        write_text(os.path.join(P, "compositions", f"{sid}.html"), html)
        html_all += html

    with_caps = (plan.get("captions") or {}).get("style") != "none"
    if with_caps:
        ccss, cbody, cjs = _captions(plan, caps, springs, _caption_words(lay, caps))
        write_text(os.path.join(P, "compositions", "captions.html"),
                   _wrap(plan, "captions", lay["total"], {}, ccss, cbody, cjs, springs))
    fx = fx_config(plan)
    if fx:
        fcss, fbody, fjs = fx_composition(plan, lay)
        write_text(os.path.join(P, "compositions", "fx.html"),
                   _wrap(plan, "fx", lay["total"], {}, fcss, fbody, fjs, springs))
    keep = plan_ids + (["captions"] if with_caps else []) + (["fx"] if fx else [])
    for f in glob.glob(os.path.join(P, "compositions", "*.html")):  # drop scenes no longer in the plan
        if os.path.splitext(os.path.basename(f))[0] not in keep:
            os.remove(f)

    # audio: one <audio> per voiced clip (grouped as the voiceover), plus the music bed
    audio = []
    # free-avatar-test: plan.json -> "vo_in_project": false leaves the voice out of the HyperFrames render (the
    # final mix is assembled in ffmpeg by tools/compose.py; the render's audio is then the SFX stem only)
    if lay.get("real_audio") and plan.get("vo_in_project", True):
        os.makedirs(os.path.join(P, "assets", "vo"), exist_ok=True)
        for cid, c in lay["clips"].items():
            shutil.copyfile(os.path.join(W.vo, f"{cid}.wav"), os.path.join(P, "assets", "vo", f"{cid}.wav"))
            audio.append(f'      <audio id="vo-{cid}" class="clip" src="assets/vo/{cid}.wav" data-start="{c["start"]}" '
                         f'data-duration="{c["dur"]}" data-track-index="4" data-volume="{plan.get("vo_volume", 0.8)}" '
                         f'data-audio-group="voiceover"></audio>')
    sfx = sfx_tags(plan, lay)
    if sfx:
        made = make_sfx(os.path.join(W.media, "sfx"))
        os.makedirs(os.path.join(P, "assets", "sfx"), exist_ok=True)
        for f in made.values():
            shutil.copyfile(f, os.path.join(P, "assets", "sfx", os.path.basename(f)))
        audio.extend(sfx)
    mus = plan.get("music")
    if mus and mus.get("file"):
        refs.add(("music", mus["file"]))
        audio.append(f'      <audio id="music" class="clip" src="assets/music/{mus["file"]}" data-start="0" '
                     f'data-duration="{lay["total"]}" data-track-index="5" data-volume="{mus.get("volume", 0.6)}" '
                     f'data-fade-in="{mus.get("fade_in", 0.5)}" data-fade-out="{mus.get("fade_out", 2.5)}"></audio>')
    if plan.get("font", {}).get("file"):
        refs.add(("fonts", plan["font"]["file"]))
        if plan["font"].get("bold_file"):
            refs.add(("fonts", plan["font"]["bold_file"]))
    else:
        warnings.append("no font file in plan.json: run  d2v.py font <work> <Family>  (falls back to system-ui)")
    for f in (plan.get("kit") or {}).get("fonts", []):
        refs.add(("fonts", f["file"]))
    for m in re.finditer(r"assets/(images|pages|source|fonts|video|logos|web|icons)/([^\"')\s>]+)", html_all):
        refs.add((m.group(1), m.group(2)))
    _copy_assets(W, refs)

    pal = dict(PALETTE_DEFAULT, **(plan.get("palette") or {}))
    hosts = "\n".join(
        f'      <div id="{s["id"]}" data-composition-id="{s["id"]}" data-composition-src="compositions/{s["id"]}.html" '
        f'data-start="{s["start"]}" data-duration="{host_dur[s["id"]]}" data-track-index="1" data-track-kind="graphics" '
        f'data-width="{w}" data-height="{h}"></div>' for s in lay["scenes"])
    if fx:
        hosts += (f'\n      <div id="fx" data-composition-id="fx" data-composition-src="compositions/fx.html" '
                  f'data-start="0" data-duration="{lay["total"]}" data-track-index="2" data-track-kind="graphics" '
                  f'data-width="{w}" data-height="{h}" style="z-index:5;pointer-events:none;"></div>')
    if with_caps:
        hosts += (f'\n      <div id="captions" data-composition-id="captions" data-composition-src="compositions/captions.html" '
                  f'data-start="0" data-duration="{lay["total"]}" data-track-index="3" data-track-kind="captions" '
                  f'data-width="{w}" data-height="{h}" style="z-index:10;"></div>')
    if audio:
        hosts += ('\n      <hf-audio-group id="voiceover"></hf-audio-group>\n'
                  if lay.get("real_audio") and plan.get("vo_in_project", True) else "\n") + "\n".join(audio)
    ground = plan.get("ground_css") or (f"radial-gradient({round(w*0.7)}px {round(h*0.32)}px at 0% 0%, "
                                         f"color-mix(in srgb, {pal['accent']} 9%, transparent), transparent 70%), {pal['bg']}")
    index = f"""<!doctype html>
<html lang="{plan.get('lang', 'en')}">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={w}, height={h}" />
    <title>{plan.get('title', 'video')}</title>
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>{lib_head}
    <style>
      * {{ margin: 0; padding: 0; box-sizing: border-box; }}
      html, body {{ margin: 0; width: {w}px; height: {h}px; overflow: hidden; background: {pal['bg']}; }}
      #root {{ position: relative; width: 100%; height: 100%; }}
      #ground {{ position: absolute; inset: 0; background: {ground}; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{lay['total']}" data-width="{w}" data-height="{h}" data-fps="{fps}">
      <div id="ground" data-layout-ignore></div>
{hosts}
    </div>
    <script>
      const tl = gsap.timeline({{ paused: true }});
      window.__timelines["main"] = tl;
    </script>
  </body>
</html>
"""
    write_text(os.path.join(P, "index.html"), index)
    print(f"built {len(plan_ids)} scenes + captions ({len(caps)} lines) | {lay['total']:.2f}s | {w}x{h}@{fps}")

    hf = hf_cmd()
    for t in plan.get("treatments") or []:
        run(hf + ["media-treatment", "--file", f"compositions/{t['scene']}.html", "--selector", t["selector"],
                  "--grading", json.dumps(t["grading"]), "--apply", "--json"], cwd=P, capture=True, quiet=True)
        print(f"treatment: {t['scene']} {t['selector']} {json.dumps(t['grading'])}")
    if mus and mus.get("file") and lay.get("real_audio") and mus.get("carve", 0.5):
        cs = carve_script()
        if cs:
            # carve.mjs finds the voices itself (ids vo-*); it needs ffmpeg, which run() puts on PATH
            r = run(["node", cs, "--comp", "index.html", "--bed", "music", "--strength", mus.get("carve", 0.5)],
                    cwd=P, check=False, capture=True, quiet=True)
            msg = ((r.stdout or "") + (r.stderr or "")).strip()
            if r.returncode != 0 or "--dry-run" in msg or "could not" in msg:
                print("WARNING: the music carve failed - the bed is NOT ducked under the voice: " + msg[-400:])
            else:
                print("carve:", (msg.splitlines() or ["done"])[-1])
        else:
            print("WARNING: carve.mjs not found - the music is not ducked under the voice")
    for wmsg in warnings:
        print("WARNING:", wmsg)
