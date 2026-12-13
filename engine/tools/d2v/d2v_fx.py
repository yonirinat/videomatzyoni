"""Film-wide effects layer for `d2v.py build` (plan.json -> "fx").

    "fx": {
      "transition": "slash",      // between scenes: "slash" (skewed colour band + light edges), "flash", "none"
      "transition_color": "accent",   // palette key or a CSS colour
      "hud": {"label": "BRAND · LINE", "brackets": true},   // tech-frame corners + a small mono label
      "grain": 0.06,              // film grain opacity (0 = off)
      "vignette": 0.35,           // edge darkening (0 = off)
      "sfx": true                 // synthesized whoosh on every transition (no licence needed)
    }

Everything is deterministic (GSAP sets/tweens on one paused timeline), so the renderer can seek freely.
The layer is its own composition on a track between the scenes and the captions.
"""
import os
import random

from d2v_common import need, run, unit

FX_DEFAULT = {"transition": "slash", "transition_color": "accent", "hud": None, "grain": 0.05,
              "vignette": 0.3, "sfx": True}

# pink-noise grain tile (tiny inline SVG, tiled)
GRAIN_SVG = ("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='240' height='240'>"
             "<filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='2' stitchTiles='stitch'/>"
             "<feColorMatrix values='0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 0.9 0'/></filter>"
             "<rect width='100%' height='100%' filter='url(%23n)'/></svg>")


def fx_config(plan):
    fx = plan.get("fx")
    if not fx:
        return None
    return dict(FX_DEFAULT, **fx)


def _colour(plan, name):
    pal = plan.get("palette") or {}
    return pal.get(name, name)


def boundaries(lay):
    """Global times where one scene cuts to the next."""
    return [round(s["start"], 3) for s in lay["scenes"][1:]]


def fx_composition(plan, lay):
    """(css, body, js) for compositions/fx.html."""
    fx = fx_config(plan)
    w, h = plan["format"]["width"], plan["format"]["height"]
    k = unit(w, h)
    total = lay["total"]
    css, body, js = [], [], []

    g = float(fx.get("grain") or 0)
    if g > 0:
        css.append(f'#fx-grain{{position:absolute;inset:-{round(240*k)}px;background-image:url("{GRAIN_SVG}");'
                   f'background-size:{round(240*k)}px;opacity:{g};mix-blend-mode:overlay;}}')
        body.append('<div id="fx-grain" data-layout-ignore></div>')
        rnd = random.Random(7)
        n = int(total * 12)
        moves = ",".join(f"[{round(i / 12, 3)},{rnd.randint(0, 200)},{rnd.randint(0, 200)}]" for i in range(n))
        js.append(f"  [{moves}].forEach(([t, x, y]) => tl.set('#fx-grain', {{ x: -x * {k:.3f}, y: -y * {k:.3f} }}, t));")

    v = float(fx.get("vignette") or 0)
    if v > 0:
        css.append(f'#fx-vig{{position:absolute;inset:0;background:radial-gradient(ellipse 75% 62% at 50% 48%,'
                   f'transparent 55%,rgba(0,0,0,{v}) 100%);}}')
        body.append('<div id="fx-vig" data-layout-ignore></div>')

    hud = fx.get("hud")
    if hud:
        acc = _colour(plan, "accent")
        m, L, th = round(34 * k), round(54 * k), max(2, round(4 * k))
        css.append(f'.fx-br{{position:absolute;width:{L}px;height:{L}px;border-color:{acc};border-style:solid;border-width:0;opacity:0.85;}}')
        corners = {"tl": f"top:{m}px;left:{m}px;border-top-width:{th}px;border-left-width:{th}px;transform-origin:0 0;",
                   "tr": f"top:{m}px;right:{m}px;border-top-width:{th}px;border-right-width:{th}px;transform-origin:100% 0;",
                   "bl": f"bottom:{m}px;left:{m}px;border-bottom-width:{th}px;border-left-width:{th}px;transform-origin:0 100%;",
                   "br": f"bottom:{m}px;right:{m}px;border-bottom-width:{th}px;border-right-width:{th}px;transform-origin:100% 100%;"}
        if hud.get("brackets", True):
            for c, st in corners.items():
                body.append(f'<div class="fx-br" id="fx-br-{c}" style="{st}" data-layout-ignore></div>')
            js.append("  tl.fromTo('.fx-br', { scale: 0, opacity: 0 }, { scale: 1, opacity: 0.85, duration: 0.35, ease: 'power3.out', stagger: 0.05 }, 0.05);")
        if hud.get("label"):
            s = plan.get("safe") or {}
            top = round(s.get("top", 200 * k) - 52 * k)
            css.append(f'#fx-label{{position:absolute;top:{top}px;left:{s.get("left", s.get("side", 60))}px;display:flex;align-items:center;'
                       f'gap:{round(14*k)}px;font-family:{"monospace" if hud["label"].isascii() else "inherit"};font-size:{round(28*k)}px;font-weight:600;'
                       f'letter-spacing:{"0.12em" if hud["label"].isascii() else "0"};color:{acc};opacity:0.9;direction:ltr;}}'
                       f'#fx-label i{{display:block;width:{round(56*k)}px;height:{max(2, round(5*k))}px;background:{acc};transform-origin:0 50%;}}')
            body.append(f'<div id="fx-label" data-layout-ignore><i></i><span>{hud["label"]}</span></div>')
            js.append("  tl.fromTo('#fx-label i', { scaleX: 0 }, { scaleX: 1, duration: 0.4, ease: 'power3.inOut' }, 0.1);"
                      "\n  tl.fromTo('#fx-label span', { opacity: 0 }, { opacity: 1, duration: 0.3, ease: 'none' }, 0.3);")

    kind = fx.get("transition") or "none"
    if not isinstance(kind, str) or kind in ("zoom", "whip", "push", "fade"):
        kind = "none"  # blend transitions are done by the scenes themselves (build)
    col = _colour(plan, fx.get("transition_color") or "accent")
    bs = boundaries(lay)
    if kind == "slash" and bs:
        edge = max(4, round(12 * k))
        css.append(f'.fx-tr{{position:absolute;top:-25%;height:150%;left:-35%;width:170%;background:{col};transform:skewX(-14deg);'
                   f'border-left:{edge}px solid #fff;border-right:{edge}px solid #fff;opacity:0;}}')
        for i, _ in enumerate(bs):
            body.append(f'<div class="fx-tr" id="fx-tr-{i}" data-layout-ignore></div>')
        js.append(f"""  // slash transition: a skewed band sweeps along the reading direction and covers the cut for one frame
  const BS = {bs}, D = 1.9 * W * FWD;
  BS.forEach((b, i) => {{
    const el = "#fx-tr-" + i;
    tl.set(el, {{ opacity: 1, x: -D, skewX: -14 * FWD }}, Math.max(0, b - 0.17));
    tl.to(el, {{ x: 0, duration: 0.17, ease: "power2.in" }}, Math.max(0, b - 0.17));
    tl.to(el, {{ x: D, duration: 0.22, ease: "power2.out" }}, b);
    tl.set(el, {{ opacity: 0 }}, b + 0.23);
  }});""")
    elif kind == "flash" and bs:
        css.append(f'.fx-tr{{position:absolute;inset:0;background:{col};opacity:0;}}')
        for i, _ in enumerate(bs):
            body.append(f'<div class="fx-tr" id="fx-tr-{i}" data-layout-ignore></div>')
        js.append(f"""  const BS = {bs};
  BS.forEach((b, i) => {{
    const el = "#fx-tr-" + i;
    tl.fromTo(el, {{ opacity: 0 }}, {{ opacity: 0.92, duration: 0.07, ease: "power2.in" }}, Math.max(0, b - 0.07));
    tl.to(el, {{ opacity: 0, duration: 0.2, ease: "power2.out" }}, b);
  }});""")
    return "\n".join(css), "\n".join(body), "\n".join(js)


def make_sfx(dst_dir):
    """Synthesize the effect sounds with ffmpeg (noise and sine maths: no licence involved)."""
    os.makedirs(dst_dir, exist_ok=True)
    ff = need("ffmpeg")
    whoosh = os.path.join(dst_dir, "whoosh.wav")
    if not os.path.exists(whoosh):
        # pink noise, band-limited, swelling in and snapping out: peak at 0.30 s
        run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.5:c=pink:r=48000:a=0.8",
             "-af", "highpass=f=350,lowpass=f=5200,afade=t=in:st=0:d=0.30:curve=exp,afade=t=out:st=0.30:d=0.2,"
                    "aecho=0.7:0.4:35:0.25,volume=2.2",
             "-ac", "1", "-c:a", "pcm_s16le", whoosh], quiet=True)
    hit = os.path.join(dst_dir, "hit.wav")
    if not os.path.exists(hit):
        run([ff, "-v", "error", "-y", "-f", "lavfi", "-i",
             "aevalsrc=0.9*sin(2*PI*t*(150-240*t))*exp(-10*t):s=48000:d=0.4",
             "-ac", "1", "-c:a", "pcm_s16le", hit], quiet=True)
    return {"whoosh": whoosh, "hit": hit}


def sfx_tags(plan, lay):
    """<audio> clips for the transition whooshes (peak on the cut) and optional hits (plan.fx.hits = [t, ...])."""
    fx = fx_config(plan)
    if not fx or not fx.get("sfx"):
        return []
    tags = []
    vol = fx.get("sfx_volume", 0.32)
    kinds = fx.get("transition") or "none"
    blend = any(k in ("zoom", "whip", "push", "fade") for k in (kinds if isinstance(kinds, list) else [kinds]))
    if kinds != "none":
        shift = float(fx.get("overlap", 0.5)) / 2 if blend else 0.0   # the whoosh peaks mid-transition
        for i, b in enumerate(boundaries(lay)):
            st = max(0.0, round(b + shift - 0.30, 3))
            tags.append(f'      <audio id="sfx-w{i}" class="clip" src="assets/sfx/whoosh.wav" data-start="{st}" '
                        f'data-duration="0.5" data-track-index="6" data-volume="{vol}"></audio>')
    for i, t in enumerate(fx.get("hits") or []):
        tags.append(f'      <audio id="sfx-h{i}" class="clip" src="assets/sfx/hit.wav" data-start="{round(float(t), 3)}" '
                    f'data-duration="0.4" data-track-index="7" data-volume="{fx.get("hit_volume", 0.4)}"></audio>')
    return tags
