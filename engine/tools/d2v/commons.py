"""Wikimedia Commons search + download with license filtering and a credits ledger.

  python commons.py search "hanukkah menorah night" [--audio] [--limit 20]
  python commons.py get "File:Some photo.jpg" --work <work> [--name menorah.jpg] [--used-in open] [--width 1920]

Images: CC0, public domain, CC BY, CC BY-SA (BY-SA: a modified image stays BY-SA - credit it).
Audio (music beds): CC0, public domain and CC BY only. BY-SA music synced to video would put the
whole video under BY-SA, so it is filtered out. Every download is appended to <work>/media/credits.json.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from d2v_common import Work, load_json, save_json, slugify  # noqa: E402

API = "https://commons.wikimedia.org/w/api.php"
UA = "doc-to-video/1.0 (local video production tool; https://commons.wikimedia.org/wiki/Commons:API)"
STD_WIDTHS = [330, 500, 960, 1280, 1920, 2560, 3840]  # Commons serves standard thumbnail widths


def _get(url, binary=False, tries=5):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            time.sleep(1.0)  # be polite: Commons rate-limits bursts
            return data if binary else json.loads(data.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and k < tries - 1:
                time.sleep(6 * (k + 1))
                continue
            raise SystemExit(f"HTTP {e.code}: {url[:160]}")


def _clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def _license_ok(lic, audio):
    l = lic.lower()
    if "nc" in l.split() or "-nc" in l or "nd" in l.split() or "-nd" in l or "fair use" in l:
        return False
    if "cc0" in l or "public domain" in l or l.startswith("pd"):
        return True
    if "cc by-sa" in l or "cc-by-sa" in l:
        return not audio
    return "cc by" in l or "cc-by" in l


def _info(titles, width=None):
    params = {"action": "query", "format": "json", "prop": "imageinfo", "titles": "|".join(titles),
              "iiprop": "url|size|mime|extmetadata"}
    if width:
        params["iiurlwidth"] = width
    return _get(API + "?" + urllib.parse.urlencode(params))


def cmd_search(a):
    ft = "filetype:audio" if a.audio else "filetype:bitmap"
    params = {"action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
              "gsrsearch": f"{a.query} {ft}", "gsrlimit": min(50, a.limit * 2), "prop": "imageinfo",
              "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 500}
    res = _get(API + "?" + urllib.parse.urlencode(params))
    pages = sorted((res.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    shown = 0
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata") or {}
        lic = _clean((md.get("LicenseShortName") or {}).get("value"))
        if not _license_ok(lic, a.audio):
            continue
        art = _clean((md.get("Artist") or {}).get("value"))[:60]
        dur = ""
        if a.audio:
            dur = " | " + _clean((md.get("Length") or {}).get("value") or "")
        print(f"{p['title']}\n   {ii.get('width')}x{ii.get('height')} {ii.get('mime')} | {lic} | {art}{dur}\n   preview: {ii.get('thumburl') or ii.get('url')}")
        shown += 1
        if shown >= a.limit:
            break
    if not shown:
        print("no results with a usable license")


def cmd_get(a):
    W = Work(a.work)
    title = a.title if a.title.startswith("File:") else "File:" + a.title
    res = _info([title])
    p = next(iter(res["query"]["pages"].values()))
    if "imageinfo" not in p:
        raise SystemExit(f"not found: {title}")
    ii = p["imageinfo"][0]
    md = ii.get("extmetadata") or {}
    lic = _clean((md.get("LicenseShortName") or {}).get("value"))
    audio = ii.get("mime", "").startswith(("audio", "application/ogg", "video/ogg"))
    if not _license_ok(lic, audio):
        raise SystemExit(f"license not usable here: {lic!r}")
    url = ii["url"]
    if not audio and ii.get("width", 0) > a.width:
        w = next((s for s in STD_WIDTHS if s >= a.width), STD_WIDTHS[-1])
        th = _info([title], w)
        url = next(iter(th["query"]["pages"].values()))["imageinfo"][0].get("thumburl") or url
    ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower() or ".bin"
    name = a.name or (slugify(os.path.splitext(title[5:])[0]) + ext)
    sub = "music" if audio else "downloads"
    dst = os.path.join(W.media, sub, name)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    open(dst, "wb").write(_get(url, binary=True))
    credits_p = os.path.join(W.media, "credits.json")
    cr = [c for c in load_json(credits_p, []) if c.get("title") != title]
    cr.append({"file": name, "title": title, "used_in": a.used_in or "",
               "author": _clean((md.get("Artist") or {}).get("value")) or "unknown",
               "license": lic, "license_url": _clean((md.get("LicenseUrl") or {}).get("value")),
               "source": "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))})
    save_json(credits_p, cr)
    print(f"saved {dst}\n  {lic} | {cr[-1]['author']}")
    if not audio:
        print(f"  next: python d2v.py image {W.root} \"{dst}\" --out {os.path.splitext(name)[0]}.jpg  (crop to the frame)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("search")
    s.add_argument("query")
    s.add_argument("--audio", action="store_true")
    s.add_argument("--limit", type=int, default=12)
    g = sp.add_parser("get")
    g.add_argument("title")
    g.add_argument("--work", required=True)
    g.add_argument("--name")
    g.add_argument("--used-in", default="")
    g.add_argument("--width", type=int, default=1920)
    a = ap.parse_args()
    {"search": cmd_search, "get": cmd_get}[a.cmd](a)
