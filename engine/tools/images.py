"""Free photos without an API key: Openverse, Wikimedia Commons, NASA Image Library.

  python -I tools/images.py search <work> "query" [--providers openverse,commons,nasa] [--limit 24]
      -> <work>/media/candidates/<slug>.json + <slug>.jpg (numbered contact sheet: LOOK at it)
  python -I tools/images.py get <work> <slug>:<n> --name city.jpg [--used-in scene-id]
      -> <work>/media/downloads/city.jpg + an entry in <work>/media/credits.json
  then crop it to the frame:  python -I tools/d2v/d2v.py image <work> <work>/media/downloads/city.jpg --out city.jpg

Rules enforced here:
- licences: CC0, Public Domain (PDM / PD / NASA), CC BY, CC BY-SA only. No NC, no ND.
- at least 1080 px on the short side (checked on the metadata and again on the downloaded file)
- titles/tags that suggest identifiable people or logos are dropped (portrait, person, logo, astronaut...);
  you still look at the contact sheet and reject people/logos the words did not reveal.
- every download records title, creator, licence, licence URL and source page (credits.json, same format as
  the doc-to-video ledger, plus "provider").
Openverse allows anonymous use with a rate limit (page_size <= 20 anonymously: larger returns HTTP 401): requests are spaced and 429s are retried with back-off.
Only Python's standard library is used (Pillow, if present, builds the contact sheet).
"""
import argparse
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
UA = "doc-to-video-free/1.0 (local video production tool; https://commons.wikimedia.org/wiki/Commons:API)"
STD_WIDTHS = [1280, 1920, 2560, 3840]  # Wikimedia's standard thumbnail steps (originals are rate-limited)
MIN_SHORT = 1080
BAD_WORDS = re.compile(r"\b(portrait|person|people|man|woman|men|women|girl|boy|child|children|kid|face|selfie|crowd|"
                       r"astronaut|crew|logo|logos|brand|trademark|insignia|emblem|meatball|wordmark|celebrity|"
                       r"actor|actress|politician|president|minister|headshot)\b", re.I)
_last = {}


def _get(url, binary=False, tries=5, gap=1.0, host_gap=None):
    host = urllib.parse.urlparse(url).netloc
    wait = (host_gap or gap) - (time.time() - _last.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            _last[host] = time.time()
            return data if binary else json.loads(data.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and k < tries - 1:
                ra = e.headers.get("Retry-After")
                time.sleep(float(ra) if ra and ra.isdigit() else 5 * (k + 1))
                continue
            raise RuntimeError(f"HTTP {e.code} for {url[:140]}")
        except urllib.error.URLError as e:
            if k < tries - 1:
                time.sleep(3 * (k + 1))
                continue
            raise RuntimeError(f"network error {e} for {url[:140]}")


def _clean(s):
    s = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(s or ""))).strip()
    if "%" in s:  # some Openverse creators arrive URL-encoded (utf-8, latin-1 or %uXXXX)
        s = re.sub(r"%u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
        try:
            s = urllib.parse.unquote(s, encoding="utf-8", errors="strict")
        except UnicodeDecodeError:
            s = urllib.parse.unquote(s, encoding="latin-1")
    h = len(s) // 2
    if len(s) % 2 == 0 and h > 3 and s[:h] == s[h:]:  # Commons "Unknown authorUnknown author"
        s = s[:h]
    return s


def license_ok(lic):
    l = (lic or "").lower().replace("_", "-")
    if re.search(r"(^|[\s-])(nc|nd)([\s-]|$)", l) or "noncommercial" in l or "noderiv" in l or "fair use" in l:
        return False
    return bool(re.search(r"cc0|public domain|^pd|pdm|nasa|cc[ -]by", l))


# ------------------------------------------------------------------ providers
def openverse(q, limit):
    url = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode({
        "q": q, "license": "cc0,pdm,by,by-sa", "page_size": 20, "mature": "false",
        "category": "photograph,illustration,digitized_artwork", "size": "large"})
    res = _get(url, host_gap=3.5)
    out = []
    for r in res.get("results", []):
        if (r.get("source") or "") in SKIP_OPENVERSE_SOURCES or "img-thumbs" in (r.get("url") or ""):
            continue  # Openverse only links a 960 px thumbnail for these, and the CDN refuses scripts (403)
        lic = (r.get("license") or "").lower()
        ver = r.get("license_version") or ""
        lic_s = {"cc0": "CC0 1.0", "pdm": "Public Domain Mark 1.0"}.get(lic, f"CC {lic.upper()} {ver}".strip())
        out.append({"provider": "openverse/" + (r.get("source") or r.get("provider") or ""), "id": r.get("id"),
                    "title": _clean(r.get("title")) or "untitled", "author": _clean(r.get("creator")) or "unknown",
                    "license": lic_s, "license_url": r.get("license_url") or "",
                    "source": r.get("foreign_landing_url") or "", "url": r.get("url"),
                    "thumb": r.get("thumbnail") or r.get("url"), "width": r.get("width"), "height": r.get("height"),
                    "tags": " ".join(t.get("name", "") for t in (r.get("tags") or []))})
    return out


def commons(q, limit):
    api = "https://commons.wikimedia.org/w/api.php?"
    res = _get(api + urllib.parse.urlencode({
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
        "gsrsearch": f"{q} filetype:bitmap", "gsrlimit": min(50, limit * 3), "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 400}))
    pages = sorted((res.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    out = []
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata") or {}
        g = lambda k: _clean((md.get(k) or {}).get("value"))  # noqa: E731
        out.append({"provider": "commons", "id": p["title"], "title": p["title"][5:].rsplit(".", 1)[0],
                    "author": g("Artist") or "unknown", "license": g("LicenseShortName"), "license_url": g("LicenseUrl"),
                    "source": "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(p["title"].replace(" ", "_")),
                    "url": ii.get("url"), "thumb": ii.get("thumburl") or ii.get("url"), "width": ii.get("width"),
                    "height": ii.get("height"), "tags": g("Categories") + " " + g("ImageDescription")[:300],
                    "mime": ii.get("mime")})
    return out


def nasa(q, limit):
    res = _get("https://images-api.nasa.gov/search?" + urllib.parse.urlencode({"q": q, "media_type": "image"}))
    out = []
    for it in (res.get("collection") or {}).get("items", [])[: limit * 2]:
        d = (it.get("data") or [{}])[0]
        thumb = next((l["href"] for l in it.get("links") or [] if l.get("rel") == "preview"), None)
        nid = d.get("nasa_id")
        out.append({"provider": "nasa", "id": nid, "title": _clean(d.get("title")) or nid,
                    "author": _clean(d.get("photographer") or d.get("secondary_creator") or d.get("center")) or "NASA",
                    "license": "Public Domain (NASA media usage guidelines)",
                    "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
                    "source": f"https://images.nasa.gov/details/{urllib.parse.quote(nid or '')}", "url": None,
                    "thumb": thumb, "width": None, "height": None,
                    "tags": " ".join(d.get("keywords") or []) + " " + _clean(d.get("description"))[:300]})
    return out


SKIP_OPENVERSE_SOURCES = {"stocksnap"}
PROVIDERS = {"openverse": openverse, "commons": commons, "nasa": nasa}


def nasa_original(nid):
    res = _get(f"https://images-api.nasa.gov/asset/{urllib.parse.quote(nid)}")
    hrefs = [i["href"] for i in (res.get("collection") or {}).get("items", [])]
    for pref in ("~orig.", "~large.", "~medium."):
        for h in hrefs:
            if pref in h and re.search(r"\.(jpe?g|png|tif)$", h, re.I):
                return h.replace("http://", "https://")
    return None


# ------------------------------------------------------------------ commands
def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "q"


def cmd_search(a):
    media = os.path.join(os.path.abspath(a.work), "media", "candidates")
    os.makedirs(media, exist_ok=True)
    slug = slugify(a.query)
    per, notes = [], []
    for name in a.providers.split(","):
        cands = []
        try:
            got = PROVIDERS[name](a.query, a.limit)
        except Exception as e:  # noqa: BLE001
            notes.append(f"{name}: {e}")
            continue
        for c in got:
            if not license_ok(c["license"]):
                continue
            if c.get("mime") and not str(c["mime"]).startswith("image/"):
                continue
            w, h = c.get("width"), c.get("height")
            if w and h and min(w, h) < MIN_SHORT:
                continue
            if BAD_WORDS.search(c["title"] + " " + c.get("tags", "")):
                continue
            cands.append(c)
        per.append(cands)
    cands = [c for row in __import__("itertools").zip_longest(*per) for c in row if c][: a.limit]  # interleave
    for i, c in enumerate(cands, 1):
        c["n"] = i
    with open(os.path.join(media, slug + ".json"), "w", encoding="utf-8") as f:
        json.dump({"query": a.query, "candidates": cands}, f, ensure_ascii=False, indent=1)
    for c in cands:
        size = f"{c['width']}x{c['height']}" if c.get("width") else "size on download"
        print(f"{slug}:{c['n']:<3} [{c['provider']}] {c['title'][:60]} | {c['author'][:30]} | {c['license']} | {size}")
    for n in notes:
        print("note:", n)
    sheet = _sheet(cands, os.path.join(media, slug + ".jpg"))
    if sheet:
        print("contact sheet:", sheet)
    if not cands:
        print("no usable results: try simpler English keywords")


def _sheet(cands, out):
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    cols, tw, th = 6, 240, 240
    rows = (len(cands) + cols - 1) // cols
    if not rows:
        return None
    sheet = Image.new("RGB", (cols * tw, rows * th), (20, 20, 20))
    d = ImageDraw.Draw(sheet)
    for i, c in enumerate(cands):
        x, y = (i % cols) * tw, (i // cols) * th
        try:
            im = Image.open(io.BytesIO(_get(c["thumb"], binary=True, gap=0.4))).convert("RGB")
            im.thumbnail((tw - 8, th - 30))
            sheet.paste(im, (x + 4, y + 26))
        except Exception:  # noqa: BLE001
            pass
        d.rectangle([x, y, x + tw, y + 22], fill=(0, 0, 0))
        d.text((x + 6, y + 5), f"{c['n']} {c['provider'][:18]}", fill=(255, 210, 90))
    sheet.save(out, quality=85)
    return out


def cmd_get(a):
    W = os.path.abspath(a.work)
    slug, n = a.ref.rsplit(":", 1)
    data = json.load(open(os.path.join(W, "media", "candidates", slug + ".json"), encoding="utf-8"))
    c = next((x for x in data["candidates"] if x["n"] == int(n)), None)
    if not c:
        raise SystemExit(f"no candidate {a.ref}")
    if not license_ok(c["license"]):
        raise SystemExit(f"licence not allowed: {c['license']}")
    url = c.get("url")
    if c["provider"] == "nasa":
        url = nasa_original(c["id"])
    if c["provider"] == "commons" and c.get("width") and c.get("height"):
        w0, h0 = c["width"], c["height"]
        need = MIN_SHORT * w0 / h0 if w0 >= h0 else MIN_SHORT  # thumbnail width whose short side is >= 1080
        step = next((s for s in STD_WIDTHS if s >= max(need, 1920)), None)
        if step and step < w0:
            th = _get("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode({
                "action": "query", "format": "json", "prop": "imageinfo", "titles": c["id"], "iiprop": "url",
                "iiurlwidth": step}))
            url = next(iter(th["query"]["pages"].values()))["imageinfo"][0].get("thumburl") or url
    if not url:
        raise SystemExit("no downloadable original for this candidate")
    raw = _get(url, binary=True)
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        w, h = im.size
        if min(w, h) < MIN_SHORT:
            raise SystemExit(f"downloaded image is {w}x{h}: shorter side under {MIN_SHORT}px - pick another")
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
    except ImportError:
        w = h = None
    ext = os.path.splitext(a.name)[1].lower() or ".jpg"
    dst = os.path.join(W, "media", "downloads", a.name if ext else a.name + ".jpg")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(raw)
    cp = os.path.join(W, "media", "credits.json")
    cr = json.load(open(cp, encoding="utf-8")) if os.path.exists(cp) else []
    cr = [x for x in cr if x.get("file") != os.path.basename(dst)]
    cr.append({"file": os.path.basename(dst), "title": c["title"], "used_in": a.used_in, "author": c["author"],
               "license": c["license"], "license_url": c["license_url"], "source": c["source"],
               "provider": c["provider"], "size": f"{w}x{h}" if w else ""})
    with open(cp, "w", encoding="utf-8") as f:
        json.dump(cr, f, ensure_ascii=False, indent=1)
    print(f"saved {dst} ({w}x{h}) | {c['license']} | {c['author']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("search")
    s.add_argument("work")
    s.add_argument("query")
    s.add_argument("--providers", default="openverse,commons,nasa")
    s.add_argument("--limit", type=int, default=24)
    g = sp.add_parser("get")
    g.add_argument("work")
    g.add_argument("ref", help="<slug>:<n> from search")
    g.add_argument("--name", required=True)
    g.add_argument("--used-in", default="")
    a = ap.parse_args()
    {"search": cmd_search, "get": cmd_get}[a.cmd](a)
