r"""Screenshots taken in the user's own Chrome (Claude in Chrome) -> files in the project, cropped and redacted.

Why: pages behind a login, bot-protected pages (Cloudflare) and social posts render only in the user's real
browser. Claude in Chrome's `computer {action: "screenshot", save_to_disk: true}` writes the frame as
~/.claude/projects/<project>/<session>/tool-results/mcp-claude-in-chrome-blob-<n>.jpg; this tool picks those
files up. Public pages that load anonymously are sharper with tools/webshot.py (Playwright, 2x pixel ratio).

  python -I tools/chrome_shots.py grab  <work> --name 01_dashboard [--url URL] [--kind site|app|quote|info|social]
                                        [--note "..."] [--n 1] [--max-age 900]
        newest not-yet-grabbed blob(s) -> <work>/media/web/raw/<name>.jpg (+ _2, _3 with --n), logged in
        <work>/media/web/shots.json (url, kind, time, blob, size). Take the screenshot first, then grab at once.
  python -I tools/chrome_shots.py import <work> <file.png|jpg> --name quote_p1 [--kind quote] [--note ...]
        a page that is not a Chrome shot (source/pages/<doc>-p01.png from d2v init, a file the user sent)
        -> media/web/raw/<name>.jpg, so grid / crop / --redact work on it the same way
  python -I tools/chrome_shots.py grid  <work> <name> [--step 50]
        <work>/media/web/raw/<name>_grid.jpg: the shot with a labelled pixel grid, to read crop/redact boxes from
  python -I tools/chrome_shots.py crop  <work> <name> --box x0,y0,x1,y1 --out mar_dash.png
                                        [--redact x0,y0,x1,y1 ...] [--pixelate x0,y0,x1,y1 ...] [--fill r,g,b]
                                        [--upscale 2]
        boxes are in the raw shot's pixels. --redact paints a box (default colour: the median of its border, so it
        disappears into a card), --pixelate makes text/faces unreadable (16-px blocks + blur). The redactions are
        applied BEFORE the crop and recorded in shots.json. Output -> <work>/media/web/<out>
  python -I tools/chrome_shots.py sheet <work>      contact sheet of every raw shot -> media/web/raw/_sheet.jpg
  python -I tools/chrome_shots.py list  <work>

Privacy (the tool records, you decide): crop away headers that show the user's name or e-mail unless the video
needs them; never capture a page that lists other people's data (admin lists, inboxes, CRM rows, comments) without
redacting it; pixelate third parties' names and faces in social posts.
"""
import argparse
import glob
import json
import os
import shutil
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
BLOBS = os.path.join(os.path.expanduser("~"), ".claude", "projects", "*", "*", "tool-results",
                     "mcp-claude-in-chrome-blob-*")


def _ledger(work):
    p = os.path.join(work, "media", "web", "shots.json")
    return p, (json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"shots": []})


def _save(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def _box(s):
    v = [int(round(float(x))) for x in s.split(",")]
    if len(v) != 4 or v[2] <= v[0] or v[3] <= v[1]:
        raise SystemExit(f"bad box {s!r}: x0,y0,x1,y1 with x1>x0, y1>y0")
    return v


def cmd_grab(a):
    from PIL import Image
    work = os.path.abspath(a.work)
    lp, led = _ledger(work)
    used = {s.get("blob") for s in led["shots"]}
    now = time.time()
    blobs = [b for b in glob.glob(BLOBS) if b not in used and now - os.path.getmtime(b) <= a.max_age]
    blobs.sort(key=os.path.getmtime, reverse=True)
    if len(blobs) < a.n:
        raise SystemExit(f"found {len(blobs)} new Chrome screenshot(s) from the last {a.max_age:.0f} s, need {a.n}: "
                         "take it with computer {action: 'screenshot', save_to_disk: true} and grab right after")
    picked = sorted(blobs[:a.n], key=os.path.getmtime)  # oldest first = the order they were taken
    raw = os.path.join(work, "media", "web", "raw")
    os.makedirs(raw, exist_ok=True)
    for i, b in enumerate(picked):
        name = a.name if a.n == 1 else f"{a.name}_{i + 1}"
        out = os.path.join(raw, name + ".jpg")
        if os.path.exists(out) and not a.force:
            raise SystemExit(f"{out} exists (use another --name or --force)")
        shutil.copy2(b, out)
        w, h = Image.open(out).size
        led["shots"] = [s for s in led["shots"] if s.get("name") != name]
        led["shots"].append({"name": name, "file": os.path.relpath(out, work).replace("\\", "/"), "url": a.url,
                             "kind": a.kind, "note": a.note, "size": [w, h], "blob": b,
                             "taken": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(b)))})
        print(f"{name}: {w}x{h} <- {os.path.basename(b)}")
    _save(lp, led)


def cmd_import(a):
    """a page that is not a Chrome screenshot (a PDF/DOCX page from source/pages, a file the user sent) -> raw/<name>.jpg,
    so grid / crop / redact work on it the same way"""
    from PIL import Image
    work = os.path.abspath(a.work)
    src = os.path.abspath(a.file)
    lp, led = _ledger(work)
    raw = os.path.join(work, "media", "web", "raw")
    os.makedirs(raw, exist_ok=True)
    out = os.path.join(raw, a.name + ".jpg")
    if os.path.exists(out) and not a.force:
        raise SystemExit(f"{out} exists (use another --name or --force)")
    im = Image.open(src).convert("RGB")
    im.save(out, quality=95, subsampling=0)
    led["shots"] = [s for s in led["shots"] if s.get("name") != a.name]
    led["shots"].append({"name": a.name, "file": os.path.relpath(out, work).replace("\\", "/"), "url": a.url,
                         "kind": a.kind, "note": a.note, "size": list(im.size), "source_file": src,
                         "taken": time.strftime("%Y-%m-%d %H:%M:%S")})
    _save(lp, led)
    print(f"{a.name}: {im.size[0]}x{im.size[1]} <- {src}")


def cmd_grid(a):
    from PIL import Image, ImageDraw
    work = os.path.abspath(a.work)
    src = os.path.join(work, "media", "web", "raw", a.name + ".jpg")
    im = Image.open(src).convert("RGB")
    d = ImageDraw.Draw(im)
    for x in range(0, im.width, a.step):
        major = x % (a.step * 2) == 0
        d.line([(x, 0), (x, im.height)], fill=(255, 0, 80) if major else (255, 150, 180), width=1)
        if major:
            d.text((x + 2, 2), str(x), fill=(255, 0, 80))
    for y in range(0, im.height, a.step):
        major = y % (a.step * 2) == 0
        d.line([(0, y), (im.width, y)], fill=(0, 120, 255) if major else (150, 190, 255), width=1)
        if major:
            d.text((2, y + 2), str(y), fill=(0, 120, 255))
    out = os.path.join(work, "media", "web", "raw", a.name + "_grid.jpg")
    im.save(out, quality=90)
    print(out, im.size)


def _border_median(im, b):
    import numpy as np
    x0, y0, x1, y1 = b
    arr = np.asarray(im)
    ring = np.concatenate([arr[max(y0 - 2, 0):y0, x0:x1].reshape(-1, 3), arr[y1:y1 + 2, x0:x1].reshape(-1, 3),
                           arr[y0:y1, max(x0 - 2, 0):x0].reshape(-1, 3), arr[y0:y1, x1:x1 + 2].reshape(-1, 3)])
    return tuple(int(v) for v in np.median(ring, axis=0)) if len(ring) else (255, 255, 255)


def cmd_crop(a):
    from PIL import Image, ImageDraw, ImageFilter
    work = os.path.abspath(a.work)
    lp, led = _ledger(work)
    src = os.path.join(work, "media", "web", "raw", a.name + ".jpg")
    im = Image.open(src).convert("RGB")
    d = ImageDraw.Draw(im)
    for r in a.redact or []:
        b = _box(r)
        fill = tuple(int(v) for v in a.fill.split(",")) if a.fill else _border_median(im, b)
        d.rectangle(b, fill=fill)
    for r in a.pixelate or []:
        b = _box(r)
        reg = im.crop(b)
        w, h = reg.size
        small = reg.resize((max(1, w // 16), max(1, h // 16)), Image.BILINEAR)
        im.paste(small.resize((w, h), Image.NEAREST).filter(ImageFilter.GaussianBlur(3)), b[:2])
    box = _box(a.box) if a.box else [0, 0, im.width, im.height]
    out_im = im.crop(box)
    if a.upscale and a.upscale != 1:
        out_im = out_im.resize((round(out_im.width * a.upscale), round(out_im.height * a.upscale)), Image.LANCZOS)
    out = os.path.join(work, "media", "web", a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    out_im.save(out)
    for s in led["shots"]:
        if s.get("name") == a.name:
            s.setdefault("crops", [])
            s["crops"] = [c for c in s["crops"] if c.get("out") != a.out]
            s["crops"].append({"out": a.out, "box": box, "redact": a.redact or [], "pixelate": a.pixelate or [],
                               "upscale": a.upscale or 1, "size": list(out_im.size)})
    _save(lp, led)
    print(f"{a.out}: {out_im.width}x{out_im.height} (box {box}, {len(a.redact or [])} redacted, "
          f"{len(a.pixelate or [])} pixelated)")


def cmd_sheet(a):
    from PIL import Image, ImageDraw
    work = os.path.abspath(a.work)
    raw = os.path.join(work, "media", "web", "raw")
    files = [f for f in sorted(glob.glob(os.path.join(raw, "*.jpg"))) if not os.path.basename(f).startswith("_")
             and not f.endswith("_grid.jpg")]
    if not files:
        raise SystemExit("no raw shots yet")
    tw, cols = 480, 3
    thumbs = []
    for f in files:
        im = Image.open(f).convert("RGB")
        im = im.resize((tw, round(im.height * tw / im.width)))
        thumbs.append((os.path.basename(f), im))
    th = max(t.height for _, t in thumbs) + 24
    rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * th), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    for i, (n, t) in enumerate(thumbs):
        x, y = (i % cols) * tw, (i // cols) * th
        sheet.paste(t, (x, y + 24))
        d.text((x + 6, y + 6), n, fill=(255, 220, 0))
    out = os.path.join(raw, "_sheet.jpg")
    sheet.save(out, quality=88)
    print(out)


def cmd_list(a):
    _, led = _ledger(os.path.abspath(a.work))
    for s in led["shots"]:
        crops = ", ".join(c["out"] for c in s.get("crops", []))
        print(f"{s['name']:<18} {s.get('kind') or '-':<7} {s['size'][0]}x{s['size'][1]}  {s.get('url') or '-'}"
              f"{'  -> ' + crops if crops else ''}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    g = sp.add_parser("grab")
    g.add_argument("work")
    g.add_argument("--name", required=True)
    g.add_argument("--url")
    g.add_argument("--kind", choices=["site", "app", "quote", "info", "social"])
    g.add_argument("--note")
    g.add_argument("--n", type=int, default=1)
    g.add_argument("--max-age", type=float, default=900)
    g.add_argument("--force", action="store_true")
    g = sp.add_parser("import")
    g.add_argument("work")
    g.add_argument("file")
    g.add_argument("--name", required=True)
    g.add_argument("--url")
    g.add_argument("--kind", choices=["site", "app", "quote", "info", "social"])
    g.add_argument("--note")
    g.add_argument("--force", action="store_true")
    g = sp.add_parser("grid")
    g.add_argument("work")
    g.add_argument("name")
    g.add_argument("--step", type=int, default=50)
    g = sp.add_parser("crop")
    g.add_argument("work")
    g.add_argument("name")
    g.add_argument("--box")
    g.add_argument("--out", required=True)
    g.add_argument("--redact", action="append")
    g.add_argument("--pixelate", action="append")
    g.add_argument("--fill")
    g.add_argument("--upscale", type=float)
    for n in ("sheet", "list"):
        g = sp.add_parser(n)
        g.add_argument("work")
    a = ap.parse_args()
    {"grab": cmd_grab, "import": cmd_import, "grid": cmd_grid, "crop": cmd_crop, "sheet": cmd_sheet, "list": cmd_list}[a.cmd](a)
