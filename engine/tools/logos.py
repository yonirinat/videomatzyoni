"""Real brand logos / app icons without API keys: Simple Icons (CC0 icon data) or the product's own website.

  python -I tools/logos.py <work> simple <slug> [--color hex|brand] --out media/logos/google.svg [--png [--size 512]]
      Simple Icons via the jsDelivr CDN (unpkg as fallback), single-colour 24x24 SVG filled with the brand colour
      unless --color overrides it. Unknown slugs print the closest titles/slugs.
  python -I tools/logos.py <work> site <url> --out media/logos/make.png [--min 256] [--png] [--brand "Make"]
      Official icon from the product's own site: <link rel=icon|apple-touch-icon|mask-icon>, the web-app manifest
      icons, /favicon.ico and /apple-touch-icon.png, og:image as last resort. Every candidate is downloaded and
      measured; the largest square full-colour PNG/SVG >= --min wins (a full-colour SVG counts as any size; Safari
      mask-icons are single-colour and only used when nothing else is big enough). SVG is saved as .svg unless
      --png (rasterised with Chromium from envs/web). ICO/WebP/JPEG are converted to PNG with Pillow.
  python -I tools/logos.py <work> list          -> print <work>/media/logos/logos.json

Both commands write/replace an entry in <work>/media/logos/logos.json: file, brand, source_url, method, license_note,
fetched_at (+ size, colour, picked candidate). Relative --out paths are resolved inside <work>.

Notes
- Simple Icons: icon data is CC0, but every mark stays a trademark of its owner; brands that asked to be removed
  (many big tech/finance marks) are not in Simple Icons -> use `site`. Some entries carry brand guidelines: the URL
  is copied into logos.json ("guidelines") so it can be checked before use.
- The site fetcher uses a plain, honest User-Agent. If a site refuses it (403/challenge page), it says so; do not
  try to get around bot protection - pick another source (Simple Icons, the brand's press kit page) instead.
- Only Python's standard library + Pillow (for measuring/converting rasters). --png on an SVG needs envs/web
  (Playwright + Chromium, set up for tools/webshot.py).
"""
import argparse
import difflib
import html.parser
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
UA = "doc-to-video-free/1.0 (local video production tool; https://github.com/simple-icons/simple-icons)"
ROOT = Path(__file__).resolve().parent.parent
WEB_PY = Path(os.environ.get("D2V_WEB_PY", ROOT / "envs" / "web" / "Scripts" / "python.exe"))
SI_VERSION = os.environ.get("SIMPLE_ICONS_VERSION", "latest")
SI_CDNS = ["https://cdn.jsdelivr.net/npm/simple-icons@{v}/{p}", "https://unpkg.com/simple-icons@{v}/{p}"]
MAX_BYTES = 8 * 1024 * 1024


# ----------------------------------------------------------------------------------------------- http
def fetch(url, tries=3, accept="*/*"):
    """GET url -> (bytes, final_url, content_type). Raises RuntimeError with a short reason."""
    last = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept,
                                                       "Accept-Language": "en-US,en;q=0.8"})
            with urllib.request.urlopen(req, timeout=40) as r:
                data = r.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise RuntimeError(f"response over {MAX_BYTES // 1e6:.0f} MB: {url[:120]}")
                return data, r.geturl(), (r.headers.get("Content-Type") or "").lower()
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code in (429, 500, 502, 503, 504) and k < tries - 1:
                time.sleep(3 * (k + 1))
                continue
            raise RuntimeError(f"{last} for {url[:140]}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = str(e)
            if k < tries - 1:
                time.sleep(2 * (k + 1))
                continue
    raise RuntimeError(f"network error ({last}) for {url[:140]}")


# ----------------------------------------------------------------------------------------------- ledger
def out_path(work, out):
    p = Path(out)
    return p if p.is_absolute() else Path(work).resolve() / p


def record(work, entry):
    lj = Path(work).resolve() / "media" / "logos" / "logos.json"
    lj.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(lj.read_text(encoding="utf-8")) if lj.exists() else []
    data = [x for x in data if x.get("file") != entry["file"]] + [entry]
    lj.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return lj


def rel_to_work(work, p):
    try:
        return Path(p).resolve().relative_to(Path(work).resolve() / "media" / "logos").as_posix()
    except ValueError:
        return str(p)


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


# ----------------------------------------------------------------------------------------------- svg -> png
def svg_to_png(svg_path, png_path, size):
    """Rasterise an SVG with headless Chromium (envs/web), transparent background, longest side = size."""
    if not WEB_PY.exists():
        raise SystemExit(f"--png needs the Playwright venv ({WEB_PY}); see tools/webshot.py for the setup commands")
    r = subprocess.run([str(WEB_PY), "-I", str(Path(__file__).resolve()), "_svg2png", str(svg_path), str(png_path),
                        str(size)], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise SystemExit(f"SVG rasterisation failed: {r.stderr[-800:]}")
    return r.stdout.strip()


def _svg2png_worker(svg_path, png_path, size):  # runs inside envs/web
    import base64
    from playwright.sync_api import sync_playwright
    size = int(size)
    b64 = base64.b64encode(Path(svg_path).read_bytes()).decode()
    html = (f"<html><body style='margin:0;background:transparent'><img id=i src='data:image/svg+xml;base64,{b64}' "
            f"style='display:block;max-width:{size}px;max-height:{size}px;width:{size}px;height:{size}px;"
            f"object-fit:contain'></body></html>")
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": size, "height": size})
        pg.set_content(html)
        pg.wait_for_function("document.getElementById('i').complete")
        pg.locator("#i").screenshot(path=str(png_path), omit_background=True)
        b.close()
    print(png_path)


# ----------------------------------------------------------------------------------------------- simple icons
def si_version():
    if SI_VERSION != "latest":
        return SI_VERSION
    try:
        d, _, _ = fetch(f"https://data.jsdelivr.com/v1/packages/npm/simple-icons/resolved?specifier={SI_VERSION}")
        return json.loads(d)["version"]
    except Exception:  # noqa: BLE001
        return "latest"


def si_get(ver, path):
    err = None
    for c in SI_CDNS:
        try:
            return fetch(c.format(v=ver, p=path))[0], c.format(v=ver, p=path)
        except RuntimeError as e:
            err = e
    raise RuntimeError(f"Simple Icons file not found on the CDNs ({path}): {err}")


def si_data(ver):
    cache = Path(tempfile.gettempdir()) / "d2v_simple_icons" / f"simple-icons-{ver}.json"
    if cache.exists() and ver != "latest":
        return json.loads(cache.read_text(encoding="utf-8"))
    raw, _ = si_get(ver, "data/simple-icons.json")
    data = json.loads(raw)
    data = data["icons"] if isinstance(data, dict) else data
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(data), encoding="utf-8")
    return data


def title_to_slug(t):  # same rules as simple-icons' titleToSlug
    t = t.lower()
    for a, b in {"+": "plus", ".": "dot", "&": "and", "đ": "d", "ħ": "h", "ı": "i", "ĸ": "k", "ŀ": "l", "ł": "l",
                 "ß": "ss", "ŧ": "t"}.items():
        t = t.replace(a, b)
    t = unicodedata.normalize("NFD", t)
    return re.sub(r"[^a-z0-9]", "", t)


def norm_hex(c):
    c = c.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{3}|[0-9a-fA-F]{6}", c):
        raise SystemExit(f"--color must be a hex colour like ff0000 or #fff, or 'brand' (got {c!r})")
    return "#" + c.upper()


def cmd_simple(a):
    ver = si_version()
    data = si_data(ver)
    want = title_to_slug(a.slug) if not re.fullmatch(r"[a-z0-9]+", a.slug) else a.slug
    icon = next((x for x in data if (x.get("slug") or title_to_slug(x["title"])) == want), None)
    if not icon:
        names = {(x.get("slug") or title_to_slug(x["title"])): x["title"] for x in data}
        close = difflib.get_close_matches(want, list(names), n=8, cutoff=0.5)
        close += [s for s, t in names.items() if want in s and s not in close][:8]
        hint = ", ".join(f"{s} ({names[s]})" for s in close[:10]) or "none"
        raise SystemExit(f"'{a.slug}' is not in Simple Icons {ver}. Closest: {hint}\n"
                         f"(removed/never-added brands: use `site <official url>` instead)")
    slug = icon.get("slug") or title_to_slug(icon["title"])
    raw, src_url = si_get(ver, f"icons/{slug}.svg")
    svg = raw.decode("utf-8")
    color = "#" + icon["hex"].upper() if a.color in (None, "brand") else norm_hex(a.color)
    svg = re.sub(r"<svg\b", f'<svg fill="{color}"', svg, count=1)
    out = out_path(a.work, a.out)
    if out.suffix.lower() not in (".svg", ".png"):
        out = out.with_suffix(".svg")
    out.parent.mkdir(parents=True, exist_ok=True)
    svg_file = out.with_suffix(".svg")
    svg_file.write_text(svg, encoding="utf-8")
    files = [svg_file]
    if a.png or out.suffix.lower() == ".png":
        png = out.with_suffix(".png")
        svg_to_png(svg_file, png, a.size)
        files.append(png)
    lic = icon.get("license")
    for f in files:
        entry = {"file": rel_to_work(a.work, f), "brand": icon["title"], "source_url": src_url,
                 "method": "simple-icons",
                 "license_note": f"Simple Icons data CC0; the mark is a trademark of {icon['title']}, used to "
                                 f"identify the product",
                 "fetched_at": now(), "color": color, "brand_hex": "#" + icon["hex"].upper(),
                 "simple_icons_version": ver, "icon_source": icon.get("source", "")}
        if icon.get("guidelines"):
            entry["guidelines"] = icon["guidelines"]
        if lic:
            entry["icon_license"] = lic
        if f.suffix == ".png":
            entry["size"] = f"{a.size}x{a.size}"
        lj = record(a.work, entry)
    print(f"saved {', '.join(str(f) for f in files)} | {icon['title']} | colour {color} | simple-icons {ver}")
    if icon.get("guidelines"):
        print(f"brand guidelines: {icon['guidelines']}")
    if lic:
        print(f"NOTE: this icon has its own licence entry: {lic}")
    print(f"ledger: {lj}")


# ----------------------------------------------------------------------------------------------- site icons
class HeadParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.metas, self.base, self.title, self._in_title = [], {}, None, "", False

    def handle_starttag(self, tag, attrs):
        d = {k.lower(): (v or "") for k, v in attrs}
        if tag == "link" and d.get("href"):
            self.links.append(d)
        elif tag == "meta":
            k = (d.get("property") or d.get("name") or "").lower()
            if k and d.get("content") and k not in self.metas:
                self.metas[k] = d["content"]
        elif tag == "base" and d.get("href") and not self.base:
            self.base = d["href"]
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title and len(self.title) < 200:
            self.title += data


def parse_sizes(s):
    out = []
    for tok in (s or "").lower().split():
        if tok == "any":
            out.append((10 ** 6, 10 ** 6))
        m = re.fullmatch(r"(\d+)x(\d+)", tok)
        if m:
            out.append((int(m.group(1)), int(m.group(2))))
    return out


def svg_info(data):
    """(w, h, colourful?) of an SVG; w/h from viewBox or width/height."""
    t = data[:200000].decode("utf-8", "replace")
    if "<svg" not in t:
        return None
    m = re.search(r'viewBox\s*=\s*["\']\s*([-\d.]+)[\s,]+([-\d.]+)[\s,]+([-\d.]+)[\s,]+([-\d.]+)', t)
    if m:
        w, h = float(m.group(3)), float(m.group(4))
    else:
        mw = re.search(r'<svg[^>]*\bwidth\s*=\s*["\']([\d.]+)', t)
        mh = re.search(r'<svg[^>]*\bheight\s*=\s*["\']([\d.]+)', t)
        w, h = (float(mw.group(1)), float(mh.group(1))) if mw and mh else (1.0, 1.0)
    colours = set(c.lower() for c in re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgb\([^)]*\)", t))
    colours |= set(re.findall(r'fill\s*=\s*["\'](\w+)["\']', t)) - {"none", "currentcolor"}
    return w, h, len(colours) >= 2 or "gradient" in t.lower() or "<image" in t


def measure(data, ctype, url):
    """-> dict(kind=svg|png|ico|jpeg|webp|gif, w, h, colourful) or None."""
    head = data[:16]
    if b"<svg" in data[:2000] or "svg" in ctype or url.lower().split("?")[0].endswith(".svg"):
        si = svg_info(data)
        if si:
            return {"kind": "svg", "w": si[0], "h": si[1], "colourful": si[2]}
    try:
        from PIL import Image
    except ImportError:
        raise SystemExit("Pillow is needed to measure icons: pip install pillow")
    try:
        im = Image.open(io.BytesIO(data))
        kind = (im.format or "").lower()
        if kind == "ico":
            sizes = sorted(im.info.get("sizes") or [im.size], key=lambda s: s[0] * s[1])
            w, h = sizes[-1]
        else:
            w, h = im.size
        return {"kind": kind or "raster", "w": w, "h": h, "colourful": True}
    except Exception:  # noqa: BLE001
        return None if not head.startswith(b"\x89PNG") else {"kind": "png", "w": 0, "h": 0, "colourful": True}


def manifest_icons(murl_in, seen, quiet=False):
    out = []
    try:
        raw, murl, _ = fetch(murl_in, tries=1, accept="application/manifest+json,application/json,*/*")
        man = json.loads(raw.decode("utf-8-sig"))
    except Exception as e:  # noqa: BLE001
        if not quiet:
            print(f"  manifest {murl_in}: {e}")
        return out
    for ic in (man.get("icons") or []) if isinstance(man, dict) else []:
        if ic.get("src"):
            purpose = ic.get("purpose", "any")
            u = urllib.parse.urljoin(murl, ic["src"])
            if u not in seen:
                seen.add(u)
                out.append({"url": u, "origin": "manifest" + ("-maskable" if "maskable" in purpose and
                                                               "any" not in purpose else ""),
                            "declared": parse_sizes(ic.get("sizes"))})
    return out


def collect_candidates(page_url, html_text, seen):
    """Icons the page declares (+ its manifests); og:image last. -> (candidates, brand guess)"""
    p = HeadParser()
    p.feed(html_text)
    base = urllib.parse.urljoin(page_url, p.base) if p.base else page_url
    cands = []

    def add(url, origin, declared=None, extra=None):
        u = urllib.parse.urljoin(base, url.strip())
        if not u.startswith(("http://", "https://")) or u in seen:
            return
        seen.add(u)
        cands.append({"url": u, "origin": origin, "declared": declared or [], **(extra or {})})

    manifests = []
    for l in p.links:
        rel = " ".join(l.get("rel", "").lower().split())
        if rel == "manifest":
            manifests.append(urllib.parse.urljoin(base, l["href"]))
        elif "mask-icon" in rel:
            add(l["href"], "mask-icon", parse_sizes(l.get("sizes")), {"mask_color": l.get("color", "")})
        elif "apple-touch-icon" in rel:
            add(l["href"], "apple-touch-icon", parse_sizes(l.get("sizes")))
        elif "icon" in rel.split() or rel in ("shortcut icon", "fluid-icon"):
            add(l["href"], "icon", parse_sizes(l.get("sizes")))
    for m in manifests:
        cands += manifest_icons(m, seen)
    for k in ("og:image", "twitter:image", "og:image:url"):
        if p.metas.get(k):
            add(p.metas[k], "og:image")
    brand = (p.metas.get("og:site_name") or p.metas.get("application-name") or p.metas.get("apple-mobile-web-app-title")
             or brand_from_title(p.title, page_url))
    return cands, brand


def brand_from_title(title, page_url):
    """'AI Workflow Automation Platform - n8n' -> 'n8n'; falls back to the domain name."""
    segs = [x.strip() for x in re.split(r"\s[|\-–—:·]\s", title or "") if x.strip()]
    if segs:
        best = min(segs, key=lambda x: len(x.split()))
        if len(best.split()) <= 3:
            return best
    host = urllib.parse.urlparse(page_url).netloc.split(":")[0]
    parts = [x for x in host.split(".") if x not in ("www", "app")]
    return (parts[-2] if len(parts) >= 2 else parts[0]).capitalize() if parts else host


ROOT_GUESSES = [("apple-touch-icon.png", "root-guess"), ("favicon.svg", "root-guess"), ("icon.svg", "root-guess"),
                ("android-chrome-512x512.png", "root-guess"), ("android-chrome-192x192.png", "root-guess"),
                ("favicon.ico", "root-guess"), ("safari-pinned-tab.svg", "mask-icon")]
ROOT_MANIFESTS = ["site.webmanifest", "manifest.webmanifest", "manifest.json"]


def root_candidates(page_url, seen):
    """Conventional icon paths at the site root, probed only when the page declares nothing big enough."""
    root = urllib.parse.urlunparse(urllib.parse.urlparse(page_url)[:2] + ("/", "", "", ""))
    out = []
    for path, origin in ROOT_GUESSES:
        u = root + path
        if u not in seen:
            seen.add(u)
            out.append({"url": u, "origin": origin, "declared": []})
    for m in ROOT_MANIFESTS:
        out += manifest_icons(root + m, seen, quiet=True)
    return out


ORIGIN_RANK = {"icon": 0, "manifest": 0, "apple-touch-icon": 1, "manifest-maskable": 2, "root-guess": 1,
               "mask-icon": 4, "og:image": 5}


def pick(cands, min_px):
    ok = [c for c in cands if c.get("m")]
    for c in ok:
        m = c["m"]
        ar = (m["w"] / m["h"]) if m["h"] else 0
        c["square"] = 0.9 <= ar <= 1.1
        c["scalable"] = m["kind"] == "svg"
        c["px"] = 10 ** 6 if c["scalable"] else min(m["w"], m["h"])
        mono = c["scalable"] and (c["origin"] == "mask-icon" or not m["colourful"])
        c["mono"] = mono
        c["big"] = c["px"] >= min_px
    # 1) square, big enough, full colour; prefer SVG, then by origin, then size
    tiers = [
        [c for c in ok if c["square"] and c["big"] and not c["mono"] and c["origin"] != "og:image"],
        [c for c in ok if c["square"] and c["big"] and c["mono"]],
        [c for c in ok if c["square"] and not c["mono"] and c["origin"] != "og:image"],
        [c for c in ok if c["origin"] == "og:image"],
        ok,
    ]
    for t in tiers:
        if t:
            return sorted(t, key=lambda c: (-c["px"], ORIGIN_RANK.get(c["origin"], 3)))[0]
    return None


def measure_all(cands):
    for c in cands:
        try:
            data, curl, ct = fetch(c["url"], tries=2)
            c["data"], c["ctype"], c["final"] = data, ct, curl
            c["m"] = measure(data, ct, curl)
        except RuntimeError as e:
            c["err"] = str(e)
        m = c.get("m")
        desc = f"{m['kind']} {m['w']:g}x{m['h']:g}{' mono' if m['kind'] == 'svg' and not m['colourful'] else ''}"             if m else c.get("err", "not an image")
        print(f"  [{c['origin']:17s}] {desc:22s} {c['url'][:110]}")


def cmd_site(a):
    url = a.url if re.match(r"https?://", a.url) else "https://" + a.url
    try:
        raw, final, ctype = fetch(url, accept="text/html,application/xhtml+xml,*/*;q=0.8")
    except RuntimeError as e:
        raise SystemExit(f"could not load {url}: {e}\n(if the site refuses scripted requests, do not work around it:"
                         f" use `simple`, or the brand's press-kit page)")
    text = raw.decode("utf-8", "replace")
    if re.search(r"cf-chl|challenge-platform|Just a moment\.\.\.|captcha", text[:20000], re.I) and "<link" not in text:
        raise SystemExit(f"{url} answered with a bot-check page; not bypassing it - use `simple` or another source")
    seen = set()
    cands, brand = collect_candidates(final, text, seen)
    print(f"{final}: {len(cands)} declared icon candidates")
    measure_all(cands)
    best = pick(cands, a.min)
    if not best or not (best["square"] and best["big"] and not best["mono"]):
        extra = root_candidates(final, seen)
        print(f"  nothing square/full-colour >= {a.min}px declared: probing {len(extra)} conventional root paths")
        measure_all(extra)
        cands += extra
    best = pick(cands, a.min)
    if not best:
        raise SystemExit("no usable icon found")
    m = best["m"]
    out = out_path(a.work, a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    notes = []
    if m["kind"] == "svg":
        svg_file = out.with_suffix(".svg")
        svg_file.write_bytes(best["data"])
        saved = svg_file
        if a.png:
            saved = out.with_suffix(".png")
            svg_to_png(svg_file, saved, max(a.min, a.size))
            size = f"{max(a.min, a.size)}x{max(a.min, a.size)} (from SVG)"
        else:
            size = f"vector (viewBox {m['w']:g}x{m['h']:g})"
            if out.suffix.lower() != ".svg":
                notes.append(f"best icon is an SVG: saved as {svg_file.name} (add --png to rasterise)")
    else:
        saved = out.with_suffix(".png")
        if m["kind"] == "png":
            saved.write_bytes(best["data"])
        else:
            from PIL import Image
            im = Image.open(io.BytesIO(best["data"]))
            if m["kind"] == "ico":
                im.size = max(im.info.get("sizes") or [im.size], key=lambda s: s[0] * s[1])
            im = im.convert("RGBA")
            im.save(saved)
        size = f"{m['w']}x{m['h']}"
    if not best["big"]:
        notes.append(f"WARNING: largest usable icon is {size}, under --min {a.min}px")
    if not best["square"]:
        notes.append("WARNING: picked image is not square (probably og:image) - crop before use")
    if best["mono"]:
        notes.append(f"NOTE: single-colour mask icon (site colour {best.get('mask_color') or 'n/a'})")
    domain = urllib.parse.urlparse(final).netloc
    domain = domain[4:] if domain.startswith("www.") else domain
    entry = {"file": rel_to_work(a.work, saved), "brand": a.brand or brand or domain, "source_url": best["final"],
             "method": "site",
             "license_note": f"official mark from {domain}, trademark of its owner, used nominatively",
             "fetched_at": now(), "size": size, "picked_from": best["origin"], "page_url": final,
             "candidates_considered": len(cands)}
    lj = record(a.work, entry)
    for n in notes:
        print(n)
    print(f"saved {saved} | {size} | from {best['origin']} {best['final'][:120]}")
    print(f"ledger: {lj}")


def cmd_list(a):
    lj = Path(a.work).resolve() / "media" / "logos" / "logos.json"
    print(lj.read_text(encoding="utf-8") if lj.exists() else "[]")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "_svg2png":
        _svg2png_worker(*sys.argv[2:5])
        sys.exit(0)
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("work", help="work folder (files land in <work>/media/logos/)")
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("simple", help="Simple Icons (CC0 icon data) by slug or title")
    s.add_argument("slug")
    s.add_argument("--color", default="brand", help="hex fill colour, or 'brand' (default)")
    s.add_argument("--out", required=True)
    s.add_argument("--png", action="store_true", help="also write a PNG next to the SVG")
    s.add_argument("--size", type=int, default=512, help="PNG size for --png (default 512)")
    w = sp.add_parser("site", help="official icon from the product's own website")
    w.add_argument("url")
    w.add_argument("--out", required=True)
    w.add_argument("--min", type=int, default=256, help="minimum square size in px (default 256)")
    w.add_argument("--png", action="store_true", help="rasterise an SVG result to PNG")
    w.add_argument("--size", type=int, default=512, help="PNG size when rasterising an SVG (default 512)")
    w.add_argument("--brand", default="")
    sp.add_parser("list", help="print logos.json")
    a = ap.parse_args()
    {"simple": cmd_simple, "site": cmd_site, "list": cmd_list}[a.cmd](a)
