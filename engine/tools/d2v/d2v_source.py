"""Source intake and media prep: `init`, `font`, `image`, `music`."""
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request

from d2v_common import (HOME, Work, is_rtl_text, load_json, need, parse_format, run, safe_zone, save_json,
                        slugify, write_text)

IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
OFFICE_EXT = {".docx", ".doc", ".pptx", ".ppt", ".odt", ".odp", ".rtf", ".key", ".pages"}
TEXT_EXT = {".txt", ".md"}
UA = "doc-to-video/1.0 (local video production tool)"


# ------------------------------------------------------------------ init
def _pdf(path, W, texts, pages, fonts):
    import fitz
    doc = fitz.open(path)
    stem = slugify(os.path.splitext(os.path.basename(path))[0]) or "doc"
    seen = set()
    for i, page in enumerate(doc, 1):
        t = page.get_text("text", sort=True)
        texts.append(f"=== {os.path.basename(path)} · page {i} ===\n{t.strip()}\n")
        z = min(3.0, max(1.0, 1600 / max(page.rect.width, page.rect.height)))
        pix = page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
        out = os.path.join(W.source, "pages", f"{stem}-p{i:02d}.png")
        pix.save(out)
        pages.append(out)
        for f in page.get_fonts():
            fonts.add(re.sub(r"^[A-Z]{6}\+", "", f[3]))
        for img in page.get_images(full=True):  # the document's own graphics: logos, photos
            xref = img[0]
            if xref in seen:
                continue
            seen.add(xref)
            try:
                px = fitz.Pixmap(doc, xref)
                if px.width < 300 or px.height < 200:
                    continue
                if px.n - px.alpha >= 4:
                    px = fitz.Pixmap(fitz.csRGB, px)
                px.save(os.path.join(W.source, "images", f"{stem}-p{i:02d}-x{xref}.png"))
            except Exception:
                pass


def _office_to_pdf(path, outdir):
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        for c in (r"C:\Program Files\LibreOffice\program\soffice.exe", "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
            if os.path.exists(c):
                soffice = c
    if not soffice:
        return None
    subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", outdir, path], capture_output=True)
    pdf = os.path.join(outdir, os.path.splitext(os.path.basename(path))[0] + ".pdf")
    return pdf if os.path.exists(pdf) else None


def _palette(pages, n=16):
    """Dominant colours (by area) plus accent colours (saturated, used sparingly - often only in text)."""
    from PIL import Image
    if not pages:
        return []
    tiles = []
    for p in pages[:8]:
        im = Image.open(p).convert("RGB")
        im.thumbnail((480, 480))
        tiles.append(im)
    w = sum(t.width for t in tiles)
    h = max(t.height for t in tiles)
    sheet = Image.new("RGB", (w, h), (255, 255, 255))
    x = 0
    for t in tiles:
        sheet.paste(t, (x, 0))
        x += t.width

    def entry(r, g, b, share, role):
        mx, mn = max(r, g, b), min(r, g, b)
        return {"hex": f"#{r:02X}{g:02X}{b:02X}", "share": round(share, 4), "role": role,
                "luma": round((0.2126 * r + 0.7152 * g + 0.0722 * b) / 255, 2),
                "sat": round((mx - mn) / mx, 2) if mx else 0}

    q = sheet.quantize(colors=n, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()
    counts = sorted(q.getcolors(), reverse=True)
    total = sum(c for c, _ in counts)
    out = [entry(*pal[i * 3: i * 3 + 3], c / total, "area") for c, i in counts if c / total >= 0.004]
    # accents: strongly saturated, not too dark pixels only (anti-aliased edges blend toward the
    # background and lose saturation, so they fall out) - then cluster them
    px = [p for p in sheet.getdata() if max(p) > 110 and (max(p) - min(p)) / max(p) > 0.58]
    if len(px) > 30:
        acc = Image.new("RGB", (len(px), 1))
        acc.putdata(px)
        aq = acc.quantize(colors=4, method=Image.Quantize.MEDIANCUT)
        ap = aq.getpalette()
        for c, i in sorted(aq.getcolors(), reverse=True):
            if c / len(px) > 0.08:
                out.append(entry(*ap[i * 3: i * 3 + 3], c / (sheet.width * sheet.height), "accent"))
    return out


def _guess_roles(pal):
    """A starting palette from the document's own colors; the author refines it in plan.json."""
    area = [c for c in pal if c.get("role") == "area"]
    dark = [c for c in area if c["luma"] < 0.3]
    light = [c for c in area if c["luma"] > 0.85]
    vivid = [c for c in pal if c.get("role") == "accent"]
    bg = dark[0]["hex"] if dark else "#111827"
    return {"bg": bg, "surface": light[0]["hex"] if light else "#FFFFFF", "ink": "#FFFFFF",
            "ink_on_surface": bg, "accent": vivid[0]["hex"] if vivid else "#F5B700",
            "accent2": vivid[1]["hex"] if len(vivid) > 1 else "#3B82F6", "muted": "#C9CED8"}


def _hebrew_reversed(text):
    """PDFs in visual order put final letters (ך ם ן ף ץ) at word starts."""
    words = re.findall(r"[\u05D0-\u05EA]{2,}", text)
    start = sum(1 for w in words if w[0] in "ךםןףץ")
    end = sum(1 for w in words if w[-1] in "ךםןףץ")
    return len(words) > 20 and start > end


def _image_name(path, taken):
    """An ASCII file name for an image source. Names in Hebrew/Arabic etc. slugify to nothing (or to a bare
    number), so those become image-N; collisions get a suffix."""
    base = slugify(os.path.splitext(os.path.basename(path))[0])
    if not re.search(r"[a-z]", base):
        base = "image-" + (base or str(len(taken) + 1))
    names = {os.path.splitext(os.path.basename(t))[0] for t in taken}
    name, k = base, 2
    while name in names:
        name, k = f"{base}-{k}", k + 1
    return name


def cmd_init(a):
    srcs = [os.path.abspath(s) for s in a.sources]
    for s in srcs:
        if not os.path.exists(s):
            raise SystemExit(f"no such file: {s}")
    first = srcs[0]
    slug = slugify(a.slug or os.path.splitext(os.path.basename(first))[0]) or \
        "video-" + datetime.datetime.now().strftime("%Y%m%d-%H%M")
    root = a.work or os.path.join(os.path.expanduser("~"), "Videos", "doc-to-video", slug)
    W = Work(root)
    for d in (W.source, os.path.join(W.source, "pages"), os.path.join(W.source, "images"),
              os.path.join(W.media, "images"), os.path.join(W.media, "music"), os.path.join(W.media, "fonts"),
              W.vo, W.scenes, W.project, W.renders, W.out):
        os.makedirs(d, exist_ok=True)

    texts, pages, fonts, notes = [], [], set(), []
    for s in srcs:
        ext = os.path.splitext(s)[1].lower()
        dst = os.path.join(W.source, os.path.basename(s))
        if os.path.abspath(s) != os.path.abspath(dst):
            shutil.copyfile(s, dst)
        if ext == ".pdf":
            _pdf(s, W, texts, pages, fonts)
        elif ext in IMG_EXT:
            from PIL import Image
            out = os.path.join(W.source, "pages", _image_name(s, pages) + ".png")
            Image.open(s).convert("RGB").save(out)
            notes.append(f"{os.path.basename(s)} -> source/pages/{os.path.basename(out)}")
            pages.append(out)
            notes.append(f"{os.path.basename(s)}: image - read it visually and transcribe its facts into facts.md")
        elif ext in OFFICE_EXT:
            pdf = _office_to_pdf(s, W.source)
            if pdf:
                _pdf(pdf, W, texts, pages, fonts)
            else:
                notes.append(f"{os.path.basename(s)}: could not convert (no LibreOffice) - export it to PDF and run init again")
        elif ext in TEXT_EXT:
            texts.append(f"=== {os.path.basename(s)} ===\n" + open(s, encoding="utf-8-sig").read())
        else:
            notes.append(f"{os.path.basename(s)}: unsupported type {ext}")

    alltext = "\n".join(texts)
    write_text(os.path.join(W.source, "text.txt"), alltext)
    pal = _palette(pages)
    save_json(os.path.join(W.source, "palette.json"), pal)
    rtl = is_rtl_text(alltext) if alltext.strip() else bool(a.lang and a.lang in ("he", "ar"))
    lang = a.lang or ("he" if rtl else "en")
    if lang in ("he", "ar"):
        rtl = True
    if rtl and _hebrew_reversed(alltext):
        notes.append("Hebrew text looks reversed (visual-order PDF): trust the page images over text.txt")

    fname, w, h = parse_format(a.format)
    if not os.path.exists(W.plan_p) or a.force:
        plan = {
            "title": slug, "slug": slug, "lang": lang, "dir": "rtl" if rtl else "ltr",
            "format": {"name": fname, "width": w, "height": h, "fps": a.fps},
            "safe": safe_zone(w, h, a.safe),
            "safe_profile": a.safe,
            "target_seconds": [30, 60],
            "max_mb": 25,
            "deliver_dir": a.deliver or os.path.join(os.path.dirname(first), slug + "-video"),
            "palette": _guess_roles(pal),
            "font": {"family": "Rubik" if rtl else "Inter", "file": None, "weights": "300 900"},
            "voice": {"provider": "gemini", "model": "gemini-3.8-flash-lite-tts", "voice": "Sadaltager",
                      "temperature": 1, "tempo": 1.15, "est_words_per_sec": 2.8},
            "captions": {"style": "plain"},
            "scenes": [],
            "music": None,
            "treatments": [],
            "poster_at": None,
        }
        save_json(W.plan_p, plan)
    if not os.path.exists(W.script_p):
        save_json(W.script_p, {"clips": []})

    print("work folder :", W.root)
    print("format      :", f"{w}x{h} ({fname})", "| lang", lang, "| dir", "rtl" if rtl else "ltr")
    print("pages       :", len(pages), "->", os.path.join(W.source, "pages"))
    print("text        :", len(alltext), "chars ->", os.path.join(W.source, "text.txt"))
    print("doc images  :", len(glob.glob(os.path.join(W.source, "images", "*"))))
    print("doc fonts   :", ", ".join(sorted(fonts)) or "-")
    print("palette     :", " ".join(f"{c['hex']}({c['share']:.0%})" for c in pal if c["role"] == "area")[:200])
    print("accents     :", " ".join(f"{c['hex']}({c['share']:.2%})" for c in pal if c["role"] == "accent") or "-")
    for n in notes:
        print("NOTE:", n)


# ------------------------------------------------------------------ font
def _get(url, binary=False, tries=4):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                return data if binary else data.decode("utf-8")
        except Exception as e:
            if k == tries - 1:
                raise SystemExit(f"download failed: {url}: {e}")
            time.sleep(2 * (k + 1))


def cmd_font(a):
    """Fetch a Google Fonts family (OFL / Apache) into media/fonts and set it in plan.json."""
    W = Work(a.work)
    plan = W.plan()
    fam = a.family.strip()
    key = re.sub(r"[^a-z0-9]", "", fam.lower())
    files = None
    for lic in ("ofl", "apache", "ufl"):
        try:
            files = json.loads(_get(f"https://api.github.com/repos/google/fonts/contents/{lic}/{key}", tries=1))
            break
        except SystemExit:
            continue
    if not files:
        raise SystemExit(f"{fam}: not found in github.com/google/fonts")
    ttf = [f for f in files if f["name"].endswith(".ttf") and "italic" not in f["name"].lower()]
    var = [f for f in ttf if "[" in f["name"]]
    pick = var[0] if var else next((f for f in ttf if "regular" in f["name"].lower()), ttf[0] if ttf else None)
    if not pick:
        raise SystemExit(f"{fam}: no TTF files")
    name = re.sub(r"\[.*?\]", "-VF", pick["name"])
    dst = os.path.join(W.media, "fonts", name)
    open(dst, "wb").write(_get(pick["download_url"], binary=True))
    font = {"family": fam, "file": name, "weights": "400"}
    if var:  # the real weight axis, so CSS never asks for a weight the font doesn't have
        try:
            from PIL import ImageFont
            ax = next(x for x in ImageFont.truetype(dst, 20).get_variation_axes()
                      if str(x.get("name", "")).lower().startswith(("weight", "wght")) or x.get("name") == b"Weight")
            font["weights"] = f"{int(ax['minimum'])} {int(ax['maximum'])}"
        except Exception:
            font["weights"] = "100 900"
    else:  # static family: Regular for 400, Bold for 700
        bold = next((f for f in ttf if re.search(r"-Bold\.ttf$", f["name"])), None)
        if bold:
            open(os.path.join(W.media, "fonts", bold["name"]), "wb").write(_get(bold["download_url"], binary=True))
            font["bold_file"] = bold["name"]
    plan["font"] = font
    save_json(W.plan_p, plan)
    hi = int(font["weights"].split()[-1]) if not font.get("bold_file") else 700
    print(f"font: {fam} -> {dst} ({'variable' if var else 'static'}), weights {font['weights'] if var else '400' + (' + 700' if font.get('bold_file') else '')}, set in plan.json")
    if hi < 800:
        print(f"NOTE: heaviest weight is {hi}; the templates use 800 for headlines - it will render as {hi}")


# ------------------------------------------------------------------ image
def cmd_image(a):
    """Cover-crop an image to the video frame (with headroom for a slow push-in) as a JPEG."""
    from PIL import Image, ImageOps
    W = Work(a.work)
    plan = W.plan()
    fw, fh = plan["format"]["width"], plan["format"]["height"]
    tw, th = round(fw * a.over), round(fh * a.over)
    im = ImageOps.exif_transpose(Image.open(a.input)).convert("RGB")
    fx, fy = (float(v) for v in a.focus.split(","))
    scale = max(tw / im.width, th / im.height)
    if scale > 1.6:
        print(f"WARNING: source is small ({im.width}x{im.height}); it will look soft at {tw}x{th}")
    im = im.resize((max(tw, round(im.width * scale)), max(th, round(im.height * scale))), Image.LANCZOS)
    x = min(max(0, round(im.width * fx - tw / 2)), im.width - tw)
    y = min(max(0, round(im.height * fy - th / 2)), im.height - th)
    im = im.crop((x, y, x + tw, y + th))
    out = a.out or os.path.join(W.media, "images", slugify(os.path.splitext(os.path.basename(a.input))[0]) + ".jpg")
    if not os.path.isabs(out):
        out = os.path.join(W.media, "images", out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    im.save(out, quality=88, optimize=True)
    print(f"image: {out} ({tw}x{th}) -> use as assets/images/{os.path.basename(out)}")


# ------------------------------------------------------------------ music
def cmd_music(a):
    """Cut a section of a (license-checked) track into the music bed and register it in plan.json."""
    W = Work(a.work)
    plan = W.plan()
    ff = need("ffmpeg")
    name = a.name or slugify(os.path.splitext(os.path.basename(a.input))[0]) or "music"
    dst = os.path.join(W.media, "music", name + ".wav")
    cmd = [ff, "-v", "error", "-y"]
    if a.start:
        cmd += ["-ss", str(a.start)]
    if a.dur:
        cmd += ["-t", str(a.dur)]
    cmd += ["-i", a.input, "-af", "loudnorm=I=-15:TP=-1.5:LRA=11,aresample=48000", "-ac", "2", "-c:a", "pcm_s16le", dst]
    run(cmd)
    plan["music"] = {"file": os.path.basename(dst), "volume": a.volume, "fade_in": 0.5, "fade_out": 2.5,
                     "carve": a.carve}
    save_json(W.plan_p, plan)
    print(f"music: {dst} set as the bed (volume {a.volume}, carve {a.carve})")
