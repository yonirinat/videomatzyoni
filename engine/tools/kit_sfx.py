"""Sound effects for the kit scenes: collect the cues the scenes recorded, render one SFX stem.

  python -I tools/kit_sfx.py <work>      -> renders/kit_cues.json + renders/sfx_stem.wav (48 kHz stereo)

Every K.* move records a cue (window.__kitSfx: scene, name, at) while the scene script runs. This loads each built
composition (project/compositions/<scene>.html) in headless Chromium with GSAP, reads the cues, shifts them to film
time with vo/layout.json, and mixes the matching files from the SFX library (tools/d2v_assets/sfx/sfx.json, one
variant per cue, chosen deterministically) with ffmpeg. compose.py mixes the stem under the voice.
plan.json -> "kit_sfx": {"gain_db": 0, "mute": ["typing"], "gains": {"whoosh_long": -3}}   (all optional)
  "files": {"app_lecturer": "media/appaudio/lecturer_line.wav"}  a cue name played from a file of this project (relative
  to the work folder) instead of the library, starting exactly at the cue: e.g. a line of the app's own audio, placed
  in a scene with K.CUE("app_lecturer", CLIP("v06").end + 0.35). It goes into the SFX stem, not the voice master, so
  the avatar does not lip-sync it and it gets no seam caption.
Runs in envs/web (Playwright); re-launches itself there.
"""
import hashlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, "envs", "web", "Scripts", "python.exe")
if os.path.abspath(sys.executable).lower() != os.path.abspath(PY).lower() and os.path.exists(PY):
    sys.exit(subprocess.call([PY, "-I", os.path.abspath(__file__)] + sys.argv[1:]))
sys.stdout.reconfigure(encoding="utf-8")
LIB = os.path.join(ROOT, "tools", "d2v_assets", "sfx")
GSAP = "https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"
# cue name -> library categories to try, in order
ALIAS = {"whoosh_short": ["whoosh_short", "whoosh"], "whoosh_long": ["whoosh_long", "whoosh_short"],
         "swoosh_up": ["swoosh_up", "whoosh_short"], "pop": ["pop", "click"], "burst": ["burst", "whoosh_long"],
         "tick_roll": ["tick_roll", "tick"], "click": ["click", "pop"], "typing": ["typing"], "select": ["select", "click"],
         "check": ["check", "select"], "strike": ["strike", "whoosh_short"], "notify": ["notify", "pop"],
         "post": ["post", "pop"], "impact_soft": ["impact_soft", "impact"]}


def collect(work, scenes):
    from playwright.sync_api import sync_playwright
    out = []
    # the same libraries the build put in project/index.html (GSAP, plus plan.libs' plugins when there are any)
    head = f'<script src="{GSAP}"></script>'
    ip = os.path.join(work, "project", "index.html")
    if os.path.exists(ip):
        import re
        h = open(ip, encoding="utf-8").read().split("</head>", 1)[0]
        tags = re.findall(r"<script\b[^>]*>.*?</script>", h, re.S)
        if tags:
            head = "".join(tags)
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        for sid in scenes:
            src = open(os.path.join(work, "project", "compositions", f"{sid}.html"), encoding="utf-8").read()
            inner = src.split("<template>", 1)[-1].rsplit("</template>", 1)[0]
            pg.set_content(f'<!doctype html><html><head><meta charset="utf-8">{head}</head>'
                           f'<body><script>window.__timelines = {{}}; window.__kitSfx = [];</script>{inner}</body></html>',
                           wait_until="load")
            err = pg.evaluate("() => window.__timelines[%s] ? null : 'no timeline'" % json.dumps(sid))
            if err:
                raise SystemExit(f"scene {sid}: the script did not register its timeline (a JS error?)")
            out += pg.evaluate("() => window.__kitSfx")
        b.close()
    return out


def main():
    work = os.path.abspath(sys.argv[1])
    plan = json.load(open(os.path.join(work, "plan.json"), encoding="utf-8-sig"))
    lay = json.load(open(os.path.join(work, "vo", "layout.json"), encoding="utf-8"))
    cfg = plan.get("kit_sfx") or {}
    starts = {s["id"]: s["start"] for s in lay["scenes"]}
    cues = collect(work, [s["id"] for s in lay["scenes"]])
    lp = os.path.join(LIB, "sfx.json")
    lib = json.load(open(lp, encoding="utf-8")) if os.path.exists(lp) else []
    if not lib:
        print(f"WARNING: no SFX library at {lp}: the stem is silent")
    items = (lib.get("sounds") or lib.get("files") or []) if isinstance(lib, dict) else lib
    by_cat = {}
    for it in items:
        by_cat.setdefault(it["category"], []).append(it)
    R = os.path.join(work, "renders")
    os.makedirs(R, exist_ok=True)
    placed, missing = [], set()
    for i, c in enumerate(sorted(cues, key=lambda c: starts[c["scene"]] + c["at"])):
        if c["name"] in cfg.get("mute", []):
            continue
        own = (cfg.get("files") or {}).get(c["name"])
        if own:
            fp = os.path.join(work, own)
            if not os.path.exists(fp):
                raise SystemExit(f"plan.kit_sfx.files.{c['name']}: {fp} is missing")
            db = 20 * __import__("math").log10(max(1e-3, c.get("gain", 1))) + cfg.get("gains", {}).get(c["name"], 0)
            placed.append({"t": round(max(0.0, starts[c["scene"]] + c["at"]), 3), "scene": c["scene"], "cue": c["name"],
                           "file": fp, "db": round(db, 1)})
            continue
        cands = next((by_cat[k] for k in ALIAS.get(c["name"], [c["name"]]) if k in by_cat), None)
        if cands and c["name"] == "typing":  # a keyboard run, not a single key
            cands = [x for x in cands if x.get("duration_s", 1) >= 0.8] or cands
        if not cands:
            missing.add(c["name"])
            continue
        h = int(hashlib.md5(f"{c['scene']}{c['at']}{i}".encode()).hexdigest(), 16)
        f = cands[h % len(cands)]
        db = 20 * __import__("math").log10(max(1e-3, c.get("gain", 1))) + cfg.get("gain_db", 0) + cfg.get("gains", {}).get(c["name"], 0)
        # the library's sync_point_s (attack / centre of a whoosh) lands on the visual event
        placed.append({"t": round(max(0.0, starts[c["scene"]] + c["at"] - float(f.get("sync_point_s", 0))), 3),
                       "scene": c["scene"], "cue": c["name"],
                       "file": os.path.join(LIB, f["file"] if "file" in f else f["name"]), "db": round(db, 1)})
    json.dump({"cues": placed, "missing_categories": sorted(missing)}, open(os.path.join(R, "kit_cues.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    stem = os.path.join(R, "sfx_stem.wav")
    total = float(lay["total"])
    if not placed:
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo",
                        "-t", str(total), stem], check=True)
    else:
        args, fc = [], []
        for k, p in enumerate(placed):
            args += ["-i", p["file"]]
            ms = int(p["t"] * 1000)
            fc.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,volume={p['db']}dB,adelay={ms}|{ms}[a{k}]")
        mix = "".join(f"[a{k}]" for k in range(len(placed)))
        fc.append(f"{mix}amix=inputs={len(placed)}:normalize=0:duration=longest,apad=whole_dur={total},atrim=0:{total}[o]")
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y"] + args + ["-filter_complex", ";".join(fc), "-map", "[o]",
                        "-ar", "48000", "-c:a", "pcm_s16le", stem], check=True)
    print(f"{len(placed)} cues -> {stem}" + (f"  (no library sound for: {', '.join(sorted(missing))})" if missing else ""))


if __name__ == "__main__":
    main()
