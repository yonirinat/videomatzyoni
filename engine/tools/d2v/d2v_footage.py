"""`d2v.py footage`: free stock video for the scenes, screened for the audience before it is used.

  footage search WORK "aerial city sunset" [--provider all|pexels|pixabay|commons] [--min 5] [--limit 12]
      -> numbered candidates + a contact sheet of their thumbnails (look at it), media/footage/candidates.json
  footage get WORK <n | provider:id> --name city [--start 2] [--dur 6] [--focus 0.5] [--used-in brand] [--force]
      -> downloads, trims, crops to the frame (30 fps, no audio) into media/video/<name>.mp4, screens the
         result against the audience rules, logs the licence in media/credits.json
  footage screen WORK <file.mp4>      re-run the audience check on any clip

Providers: Pexels (PEXELS_API_KEY) and Pixabay (PIXABAY_API_KEY) - free keys, licences that need no
attribution; Wikimedia Commons (no key) - CC0 / public domain / CC BY only (an edited BY-SA clip would
make the whole video BY-SA). Keys are read like the Gemini key (environment or Windows' saved variables).

Audience: plan.json -> "audience": {"profile": "general" | "religious" | "children", "rules": [...],
"banned": [...]}. Two gates: banned words in a candidate's title/tags drop it at search time, and every
downloaded clip is checked frame by frame by Gemini against the profile's rules. You still look at the
contact sheet yourself: the checks reduce the risk, they don't replace an editor's eye.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from d2v_common import Work, gemini_key, load_json, need, run, save_json, secret, slugify, tool_env

UA = "doc-to-video/1.0 (local video production tool; https://commons.wikimedia.org/wiki/Commons:API)"
COMMONS = "https://commons.wikimedia.org/w/api.php"
SCREEN_MODEL = "gemini-3.8-flash"

GENERAL_RULES = [
    "no nudity, underwear or sexualised poses",
    "no violence, weapons, blood, accidents or disturbing imagery",
    "no drugs, smoking or drinking alcohol",
    "no readable brand logos, watermarks, burned-in text or subtitles",
    "no recognisable celebrities or politicians",
]
PROFILES = {
    "general": {"who": "a general adult audience", "rules": GENERAL_RULES,
                "banned": ["nude", "naked", "lingerie", "sexy", "gun", "weapon", "blood", "drugs", "smoking", "cigarette"]},
    "religious": {
        "who": "a Jewish religious and traditional audience (e.g. a religious council, Torah institutions, kosher-observant viewers)",
        "rules": GENERAL_RULES + [
            "modest dress only: no swimwear, bare shoulders, bare midriff, bare thighs, cleavage, tight or revealing clothing, shirtless men",
            "no food, drinks, eating, cooking, kitchens, restaurants, cafes, markets or groceries of any kind (kashrut sensitivity)",
            "no alcohol, wine, bars or pubs",
            "no symbols, buildings or worship of other religions (crosses, churches, Christmas, statues of deities)",
            "no romantic or physical contact between men and women, no couples embracing, no mixed dancing",
            "no nightlife, parties, beaches, swimming pools, gyms or fitness wear",
            "no pigs, no tattoos in focus",
        ],
        "banned": ["food", "eat", "eating", "meal", "dinner", "lunch", "breakfast", "restaurant", "cafe", "coffee", "cook",
                   "cooking", "kitchen", "bread", "cake", "pizza", "burger", "fruit", "vegetable", "market", "grocery",
                   "wine", "beer", "alcohol", "cocktail", "bar", "pub", "party", "club", "nightclub", "beach", "bikini",
                   "swim", "swimming", "swimsuit", "pool", "gym", "fitness", "yoga", "kiss", "kissing", "romance",
                   "romantic", "couple", "dating", "church", "cross", "christmas", "easter", "mosque", "buddha",
                   "pig", "pork", "sexy", "lingerie", "dance", "dancing", "tattoo", "shirtless", "nude", "naked"]},
    "children": {"who": "children and families", "rules": GENERAL_RULES + [
        "nothing scary, no horror, no dangerous stunts", "no romance", "no alcohol or adult settings"],
        "banned": ["horror", "scary", "zombie", "blood", "gun", "kiss", "wine", "beer", "bar", "party", "sexy"]},
}


# ------------------------------------------------------------------ helpers
def _get(url, headers=None, binary=False, tries=4, timeout=120):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
            return data if binary else json.loads(data.decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and k < tries - 1:
                ra = e.headers.get("Retry-After") if e.headers else None
                time.sleep(min(60, float(ra)) if ra and ra.replace(".", "", 1).isdigit() else 8 * (k + 1))
                continue
            raise _HTTPFail(f"HTTP {e.code}: {url[:140]}")
        except urllib.error.URLError as e:
            if k < tries - 1:
                time.sleep(3)
                continue
            raise SystemExit(f"network error: {e}")


class _HTTPFail(SystemExit):
    pass


def _clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).strip()


def audience(plan):
    a = plan.get("audience") or {}
    p = PROFILES.get(a.get("profile", "general"), PROFILES["general"])
    return {"profile": a.get("profile", "general"), "who": a.get("who") or p["who"],
            "rules": p["rules"] + list(a.get("rules") or []),
            "banned": sorted(set(p["banned"]) | {w.lower() for w in a.get("banned") or []})}


def _banned_hit(text, banned):
    words = set(re.findall(r"[a-z]+", text.lower()))
    return sorted(w for w in banned if w in words)


# ------------------------------------------------------------------ providers
def _pexels(q, key, orient, n):
    url = "https://api.pexels.com/videos/search?" + urllib.parse.urlencode(
        {"query": q, "per_page": min(40, n * 2), "orientation": orient, "size": "medium"})
    res = _get(url, {"Authorization": key})
    out = []
    for v in res.get("videos", []):
        files = [{"url": f["link"], "w": f.get("width") or 0, "h": f.get("height") or 0}
                 for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("link")]
        slug = urllib.parse.urlparse(v.get("url", "")).path.split("/")[-2] if v.get("url") else ""
        out.append({"id": f"pexels:{v['id']}", "title": slug.replace("-", " "), "tags": "", "page": v.get("url", ""),
                    "duration": v.get("duration") or 0, "w": v.get("width"), "h": v.get("height"),
                    "author": (v.get("user") or {}).get("name", ""), "license": "Pexels License (free, no attribution required)",
                    "license_url": "https://www.pexels.com/license/", "thumb": v.get("image"), "files": files})
    return out


def _pixabay(q, key, orient, n):
    url = "https://pixabay.com/api/videos/?" + urllib.parse.urlencode(
        {"key": key, "q": q, "per_page": max(3, min(50, n * 2)), "safesearch": "true"})
    res = _get(url)
    out = []
    for v in res.get("hits", []):
        vids = v.get("videos") or {}
        files = [{"url": f["url"], "w": f.get("width") or 0, "h": f.get("height") or 0}
                 for f in vids.values() if f.get("url")]
        thumb = (vids.get("medium") or vids.get("small") or {}).get("thumbnail")
        out.append({"id": f"pixabay:{v['id']}", "title": v.get("tags", ""), "tags": v.get("tags", ""), "page": v.get("pageURL", ""),
                    "duration": v.get("duration") or 0, "w": (vids.get("large") or {}).get("width"),
                    "h": (vids.get("large") or {}).get("height"), "author": v.get("user", ""),
                    "license": "Pixabay Content License (free, no attribution required)",
                    "license_url": "https://pixabay.com/service/license-summary/", "thumb": thumb, "files": files})
    return out


def _commons_ok(lic):
    l = lic.lower()
    if any(x in l for x in ("-nc", " nc", "-nd", " nd", "by-sa", "by sa", "fair use")):
        return False
    return "cc0" in l or "public domain" in l or l.startswith("pd") or "cc by" in l or "cc-by" in l


def _commons(q, n):
    params = {"action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
              "gsrsearch": f"{q} filetype:video", "gsrlimit": min(50, n * 3), "prop": "imageinfo|videoinfo",
              "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 480, "viprop": "derivatives|size"}
    res = _get(COMMONS + "?" + urllib.parse.urlencode(params))
    out = []
    for p in sorted((res.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0)):
        ii = (p.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata") or {}
        lic = _clean((md.get("LicenseShortName") or {}).get("value"))
        if not _commons_ok(lic):
            continue
        der = ((p.get("videoinfo") or [{}])[0].get("derivatives") or [])
        files = [{"url": d["src"], "w": d.get("width") or 0, "h": d.get("height") or 0} for d in der
                 if d.get("src") and ("mp4" in (d.get("type") or "") or "webm" in (d.get("type") or ""))]
        files.append({"url": ii.get("url"), "w": ii.get("width") or 0, "h": ii.get("height") or 0})
        out.append({"id": "commons:" + p["title"][5:], "title": p["title"][5:], "tags": _clean((md.get("Categories") or {}).get("value")),
                    "page": "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(p["title"].replace(" ", "_")),
                    "duration": float(ii.get("duration") or 0), "w": ii.get("width"), "h": ii.get("height"),
                    "author": _clean((md.get("Artist") or {}).get("value"))[:80], "license": lic,
                    "license_url": _clean((md.get("LicenseUrl") or {}).get("value")), "thumb": ii.get("thumburl"),
                    "files": files})
    return out


# ------------------------------------------------------------------ search
def _sheet(cands, out_path):
    from PIL import Image, ImageDraw
    cw, chh = 300, 300
    cols = 4
    rows = (len(cands) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cw, rows * (chh + 34)), (20, 20, 20))
    d = ImageDraw.Draw(sheet)
    for i, c in enumerate(cands):
        x, y = (i % cols) * cw, (i // cols) * (chh + 34)
        if c.get("_thumb"):
            try:
                im = Image.open(c["_thumb"]).convert("RGB")
                im.thumbnail((cw - 8, chh - 8))
                sheet.paste(im, (x + (cw - im.width) // 2, y + 4 + (chh - 8 - im.height) // 2))
            except Exception:
                pass
        d.text((x + 6, y + chh + 4), f"{i + 1}. {c['id'][:30]}", fill=(255, 220, 90))
        d.text((x + 6, y + chh + 18), f"{c['duration']:.0f}s {c.get('w')}x{c.get('h')}", fill=(200, 200, 200))
    sheet.save(out_path, quality=85)


def cmd_search(a):
    W = Work(a.work)
    plan = W.plan()
    aud = audience(plan)
    fw, fh = plan["format"]["width"], plan["format"]["height"]
    orient = "portrait" if fh > fw * 1.1 else "landscape" if fw > fh * 1.1 else "square"
    provs = ["pexels", "pixabay", "commons"] if a.provider == "all" else [a.provider]
    cands, notes = [], []
    for pv in provs:
        if pv == "pexels":
            k = secret("PEXELS_API_KEY", "pexels")
            if not k:
                notes.append("pexels: no PEXELS_API_KEY (free at pexels.com/api)")
                continue
            cands += _pexels(a.query, k, orient, a.limit)
        elif pv == "pixabay":
            k = secret("PIXABAY_API_KEY", "pixabay")
            if not k:
                notes.append("pixabay: no PIXABAY_API_KEY (free at pixabay.com/api/docs)")
                continue
            cands += _pixabay(a.query, k, orient, a.limit)
        else:
            cands += _commons(a.query, a.limit)
    kept, dropped = [], []
    for c in cands:
        hit = _banned_hit(" ".join([c["title"], c["tags"], c["page"]]), aud["banned"])
        if hit:
            dropped.append(f"{c['id']} ({', '.join(hit)})")
        elif c["duration"] and c["duration"] < a.min:
            dropped.append(f"{c['id']} (only {c['duration']:.0f}s)")
        else:
            kept.append(c)
    kept = kept[:a.limit]
    fdir = os.path.join(W.media, "footage", "thumbs")
    os.makedirs(fdir, exist_ok=True)
    for c in kept:
        if c.get("thumb"):
            p = os.path.join(fdir, slugify(c["id"])[:60] + ".jpg")
            try:
                if not os.path.exists(p):
                    open(p, "wb").write(_get(c["thumb"], binary=True))
                c["_thumb"] = p
            except SystemExit:
                pass
    db_p = os.path.join(W.media, "footage", "candidates.json")
    db = load_json(db_p, {})
    db.update({c["id"]: c for c in kept})
    db["_last"] = [c["id"] for c in kept]
    save_json(db_p, db)
    sheet = os.path.join(W.media, "footage", f"search-{slugify(a.query)[:40]}.jpg")
    if kept:
        _sheet(kept, sheet)
    print(f"audience: {aud['profile']} | {len(kept)} candidates, {len(dropped)} dropped")
    for i, c in enumerate(kept, 1):
        print(f"{i:2}. {c['id']}  {c['duration']:.0f}s  {c.get('w')}x{c.get('h')}  {c['author'][:30]} | {c['license'][:40]}\n    {c['title'][:90]}")
    if dropped:
        print("dropped:", "; ".join(dropped[:12]) + (" ..." if len(dropped) > 12 else ""))
    for n in notes:
        print("NOTE:", n)
    if kept:
        print(f"contact sheet: {sheet}  <- look at it before choosing")


# ------------------------------------------------------------------ screening
def screen(W, path, plan=None):
    """Gemini looks at 5 frames of the clip against the audience rules. Returns a verdict dict or None."""
    plan = plan or W.plan()
    key = gemini_key()
    if not key:
        print("NOTE: no Gemini key - the clip was not screened automatically; look at it yourself")
        return None
    aud = audience(plan)
    ff = need("ffmpeg")
    dur = _duration(path)
    tmp = tempfile.mkdtemp()
    parts = []
    for i in range(5):
        t = max(0.05, dur * (i + 0.5) / 5)
        f = os.path.join(tmp, f"f{i}.jpg")
        run([ff, "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1", "-vf", "scale=512:-2", f], quiet=True)
        if os.path.exists(f):
            parts.append({"type": "image", "mime_type": "image/jpeg", "data": base64.b64encode(open(f, "rb").read()).decode("ascii")})
    shutil.rmtree(tmp, ignore_errors=True)
    rules = "\n".join(f"- {r}" for r in aud["rules"])
    prompt = (f"These are 5 frames from a stock video clip that may be used in a promotional video for {aud['who']}.\n"
              f"Rules - any violation in any frame means the clip must be rejected:\n{rules}\n"
              "Be strict: if something is borderline or unclear, reject it. Answer with JSON only, no markdown:\n"
              '{"ok": true|false, "issues": ["short reason per violation"], "content": "one sentence: what the clip shows"}')
    from d2v_gen import _interact, _texts
    res = _interact({"model": SCREEN_MODEL, "input": parts + [{"type": "text", "text": prompt}]}, key, timeout=180)
    txt = " ".join(_texts(res))
    m = re.search(r"\{.*\}", txt, re.S)
    try:
        v = json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        v = None
    if not isinstance(v, dict) or "ok" not in v:
        print("WARNING: screening answer not understood - look at the clip yourself:", txt[:200])
        return None
    v["model"], v["profile"] = SCREEN_MODEL, aud["profile"]
    return v


def _duration(path):
    r = subprocess.run([need("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, env=tool_env())
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def fit_video(src, out, plan, start=0.0, dur=0.0, focus=0.5, crop=True):
    """Trim + cover-crop a clip to the frame (or keep its own shape with crop=False), 30 fps, no audio."""
    fw, fh = plan["format"]["width"], plan["format"]["height"]
    fps = plan["format"].get("fps", 30)
    fx = min(max(focus, 0.0), 1.0)
    vf = (f"scale={fw}:{fh}:force_original_aspect_ratio=increase,crop={fw}:{fh}:(iw-{fw})*{fx}:(ih-{fh})/2,"
          if crop else "scale=-2:'min(ih,1920)',") + f"fps={fps},format=yuv420p"
    cmd = [need("ffmpeg"), "-v", "error", "-y"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    if dur:
        cmd += ["-t", f"{dur:.3f}"]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    run(cmd + ["-i", src, "-vf", vf, "-an", "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-g", str(fps),
               "-keyint_min", str(fps), "-movflags", "+faststart", out], quiet=True)
    return _duration(out)


def cmd_screen(a):
    W = Work(a.work)
    v = screen(W, a.file)
    print(json.dumps(v, ensure_ascii=False, indent=1) if v else "not screened")


# ------------------------------------------------------------------ get
def _pick_file(files, fw, fh):
    target = min(fw, fh)
    ok = [f for f in files if min(f["w"] or 0, f["h"] or 0) >= target]
    pool = ok or files
    return min(pool, key=lambda f: (min(f["w"] or 0, f["h"] or 0) - target) if ok else -min(f["w"] or 0, f["h"] or 0))


def cmd_get(a):
    W = Work(a.work)
    plan = W.plan()
    db = load_json(os.path.join(W.media, "footage", "candidates.json"), {})
    cid = a.cand
    if cid.isdigit():
        last = db.get("_last") or []
        if not 1 <= int(cid) <= len(last):
            raise SystemExit(f"no candidate #{cid} in the last search")
        cid = last[int(cid) - 1]
    c = db.get(cid)
    if not c:
        raise SystemExit(f"unknown candidate {cid}: run footage search first")
    fw, fh = plan["format"]["width"], plan["format"]["height"]
    f = _pick_file(c["files"], fw, fh)
    rawdir = os.path.join(W.media, "footage", "raw")
    os.makedirs(rawdir, exist_ok=True)
    ext = os.path.splitext(urllib.parse.urlparse(f["url"]).path)[1] or ".mp4"
    raw = os.path.join(rawdir, slugify(cid)[:60] + ext)
    if not os.path.exists(raw) or os.path.getsize(raw) < 1024:
        # try the chosen rendition, then the others (Commons rate-limits its transcodes more than originals)
        order = [f] + sorted([x for x in c["files"] if x is not f], key=lambda x: -min(x["w"] or 0, x["h"] or 0))
        for k, cand in enumerate(order):
            print(f"downloading {cid} ({cand['w']}x{cand['h']}) ...")
            try:
                data = _get(cand["url"], binary=True, timeout=600, tries=3)
            except _HTTPFail as e:
                print("  ", e)
                if k == len(order) - 1:
                    raise SystemExit("could not download any rendition (rate-limited?) - try again in a minute")
                continue
            f = cand
            ext = os.path.splitext(urllib.parse.urlparse(f["url"]).path)[1] or ".mp4"
            raw = os.path.join(rawdir, slugify(cid)[:60] + ext)
            open(raw, "wb").write(data)
            break
    src_dur = _duration(raw)
    start = max(0.0, a.start)
    dur = a.dur or max(0.5, src_dur - start)
    if start + dur > src_dur + 0.05:
        raise SystemExit(f"the clip is {src_dur:.1f}s: --start {start} --dur {dur} runs past its end")
    name = slugify(a.name) or "clip"
    out = os.path.join(W.media, "video", name + ".mp4")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    fx = min(max(a.focus, 0.0), 1.0)
    vf = (f"scale={fw}:{fh}:force_original_aspect_ratio=increase,crop={fw}:{fh}:(iw-{fw})*{fx}:(ih-{fh})/2,"
          f"fps={plan['format'].get('fps', 30)},format=yuv420p")
    run([need("ffmpeg"), "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", raw, "-vf", vf, "-an",
         "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-g", "30", "-keyint_min", "30",
         "-movflags", "+faststart", out], quiet=True)  # a keyframe every second: fast seeking in preview/render
    if min(f["w"] or 0, f["h"] or 0) < min(fw, fh) * 0.75:
        print(f"WARNING: source is {f['w']}x{f['h']}: it will look soft at {fw}x{fh}")
    v = None if a.no_screen else screen(W, out, plan)
    if v is not None:
        print(f"screen ({v['profile']}): {'OK' if v['ok'] else 'REJECTED'} - {v.get('content', '')}")
        for i in v.get("issues") or []:
            print("   -", i)
        if not v["ok"] and not a.force:
            rej = os.path.join(W.media, "footage", "rejected")
            os.makedirs(rej, exist_ok=True)
            shutil.move(out, os.path.join(rej, name + ".mp4"))
            raise SystemExit("rejected for this audience (moved to media/footage/rejected/); pick another clip, "
                             "or --force only if the user decides it is fine")
    p = os.path.join(W.media, "credits.json")
    cr = [x for x in load_json(p, []) if x.get("file") != name + ".mp4"]
    cr.append({"file": name + ".mp4", "title": c["title"][:120], "used_in": a.used_in or "", "author": c["author"] or "unknown",
               "license": c["license"], "license_url": c.get("license_url", ""), "source": c["page"],
               "screened": None if v is None else {"ok": v["ok"], "profile": v["profile"], "model": v["model"]}})
    save_json(p, cr)
    print(f"video: {out} ({dur:.1f}s, {fw}x{fh}) -> use as assets/video/{name}.mp4 "
          f"(src {start:.1f}-{start + dur:.1f}s of {src_dur:.1f}s)")
