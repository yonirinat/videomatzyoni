"""`d2v.py genimage` / `d2v.py genmusic`: generated media through the Gemini API (Interactions).

genimage  Nano Banana (gemini-nano-banana-2.1): an image in the frame's aspect ratio, saved to
          media/downloads/ and cover-cropped into media/images/ like any other photo.
genmusic  Lyria (lyria-3.5, duration steered by the prompt; or lyria-3-clip-preview = 30 s): an
          instrumental bed, cut/normalised into media/music/ and set as plan.music (with the voice carve).

Both use the same key as the voice (gemin / GEMINI_API_KEY / GOOGLE_API_KEY), are logged in
media/credits.json as AI-generated with their prompt, and never send the key anywhere but Google.
Generated media is paid per call: generate once, then reuse the file.
"""
import argparse
import base64
import json
import os
import time
import urllib.error
import urllib.request

from d2v_common import Work, gemini_key, load_json, save_json, slugify

API = "https://generativelanguage.googleapis.com/v1beta"
REVISION = "2026-05-20"
IMAGE_MODEL = "gemini-nano-banana-2.1"
MUSIC_MODEL = "lyria-3.5"
VIDEO_MODEL = "gemini-omni-1.1-flash"
ASPECTS = ["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9", "1:4", "4:1"]


def _interact(body, key, retries=4, timeout=300):
    data = json.dumps(body).encode("utf-8")
    for k in range(retries):
        req = urllib.request.Request(API + "/interactions", data=data, method="POST",
                                     headers={"x-goog-api-key": key, "Content-Type": "application/json",
                                              "Api-Revision": REVISION})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:600]
            if e.code in (429, 500, 502, 503, 504) and k < retries - 1:
                time.sleep(5 * (k + 1))
                continue
            raise SystemExit(f"Gemini API HTTP {e.code}: {msg}")
    raise SystemExit("Gemini API: no response")


def _blobs(obj, kind):
    """Every base64 payload of a given media kind ("image" / "audio") anywhere in the response."""
    out = []
    if isinstance(obj, dict):
        mt = str(obj.get("mime_type") or obj.get("mimeType") or "")
        if isinstance(obj.get("data"), str) and (mt.startswith(kind + "/") or obj.get("type") == kind):
            out.append((mt, obj["data"]))
        for v in obj.values():
            out += _blobs(v, kind)
    elif isinstance(obj, list):
        for v in obj:
            out += _blobs(v, kind)
    return out


def _texts(obj):
    out = []
    if isinstance(obj, dict):
        if obj.get("type") == "text" and isinstance(obj.get("text"), str):
            out.append(obj["text"])
        for v in obj.values():
            out += _texts(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _texts(v)
    return out


def _credit(W, entry):
    p = os.path.join(W.media, "credits.json")
    cr = [c for c in load_json(p, []) if c.get("file") != entry["file"]]
    cr.append(entry)
    save_json(p, cr)


def _key():
    k = gemini_key()
    if not k:
        raise SystemExit("No Gemini API key (gemin / GEMINI_API_KEY / GOOGLE_API_KEY): ask the user to set one")
    return k


def _frame_aspect(plan):
    w, h = plan["format"]["width"], plan["format"]["height"]
    r = w / h
    return min(ASPECTS, key=lambda a: abs(int(a.split(":")[0]) / int(a.split(":")[1]) - r))


def cmd_genimage(a):
    W = Work(a.work)
    plan = W.plan()
    key = _key()
    aspect = a.aspect or _frame_aspect(plan)
    name = slugify(a.name) or "gen-image"
    body = {"model": a.model, "input": a.prompt,
            "response_format": {"type": "image", "aspect_ratio": aspect, "image_size": a.size}}
    if a.ref:
        # reference images (style, a logo, a product) go in with the prompt
        parts = [{"type": "text", "text": a.prompt}]
        for r in a.ref:
            ext = os.path.splitext(r)[1].lower().lstrip(".")
            parts.append({"type": "image", "mime_type": "image/" + ("jpeg" if ext in ("jpg", "jpeg") else ext or "png"),
                          "data": base64.b64encode(open(r, "rb").read()).decode("ascii")})
        body["input"] = parts
    t0 = time.time()
    res = _interact(body, key)
    imgs = _blobs(res, "image")
    if not imgs:
        raise SystemExit("no image in the response: " + " ".join(_texts(res))[:400])
    mt, data = imgs[-1]
    ext = ".png" if "png" in mt else ".jpg"
    raw = os.path.join(W.media, "downloads", name + ext)
    os.makedirs(os.path.dirname(raw), exist_ok=True)
    open(raw, "wb").write(base64.b64decode(data))
    print(f"generated {raw} ({aspect}, {a.size}) in {time.time() - t0:.0f}s")
    _credit(W, {"file": name + ".jpg", "title": "AI-generated image", "used_in": a.used_in or "",
                "author": f"AI-generated with Gemini {a.model} (SynthID watermark)", "license": "AI-generated for this video",
                "source": "prompt: " + a.prompt[:300]})
    if not a.no_crop:
        from d2v_source import cmd_image
        cmd_image(argparse.Namespace(work=a.work, input=raw, out=name + ".jpg", over=a.over, focus=a.focus))


def cmd_genmusic(a):
    W = Work(a.work)
    plan = W.plan()
    key = _key()
    lay = load_json(os.path.join(W.vo, "layout.json"), {})
    need_s = a.dur or round((lay.get("total") or 40) + 3)
    prompt = a.prompt.strip()
    if "instrumental" not in prompt.lower():
        prompt += " Instrumental only, no vocals."
    if a.model.startswith("lyria-3.5") and "second" not in prompt.lower():
        prompt += f" About {int(need_s)} seconds long, with a clean ending."
    name = slugify(a.name) or "music-bed"
    t0 = time.time()
    res = _interact({"model": a.model, "input": prompt}, key, timeout=600)
    auds = _blobs(res, "audio")
    if not auds:
        raise SystemExit("no audio in the response: " + " ".join(_texts(res))[:400])
    mt, data = auds[-1]
    raw = os.path.join(W.media, "downloads", name + (".mp3" if "mpeg" in mt or "mp3" in mt else ".wav"))
    os.makedirs(os.path.dirname(raw), exist_ok=True)
    open(raw, "wb").write(base64.b64decode(data))
    print(f"generated {raw} in {time.time() - t0:.0f}s")
    _credit(W, {"file": name + ".wav", "title": "AI-generated music", "used_in": "music bed",
                "author": f"AI-generated with Gemini {a.model} (SynthID watermark)", "license": "AI-generated for this video",
                "source": "prompt: " + prompt[:300]})
    from d2v_source import cmd_music
    cmd_music(argparse.Namespace(work=a.work, input=raw, start=a.start, dur=0, name=name,
                                 volume=a.volume, carve=a.carve))


def cmd_genvideo(a):
    """Gemini Omni Flash: a short clip from a prompt, or a still brought to life (--image)."""
    from d2v_footage import fit_video, screen
    W = Work(a.work)
    plan = W.plan()
    key = _key()
    fw, fh = plan["format"]["width"], plan["format"]["height"]
    aspect = a.aspect or ("9:16" if fh > fw else "16:9")
    prompt = a.prompt.strip()
    if "no text" not in prompt.lower():
        prompt += " No text, no captions, no subtitles, no logos, no watermarks."
    name = slugify(a.name) or "gen-video"
    if a.image:
        ext = os.path.splitext(a.image)[1].lower().lstrip(".")
        mt = "image/" + ("jpeg" if ext in ("jpg", "jpeg") else ext or "png")
        inp = [{"type": "image", "mime_type": mt, "data": base64.b64encode(open(a.image, "rb").read()).decode("ascii")},
               {"type": "text", "text": prompt}]
    else:
        inp = prompt
    body = {"model": a.model, "input": inp,
            "response_format": {"type": "video", "aspect_ratio": aspect, "resolution": a.resolution}}
    t0 = time.time()
    res = _interact(body, key, timeout=1200)
    vids = _blobs(res, "video")
    if not vids:
        raise SystemExit("no video in the response: " + " ".join(_texts(res))[:400])
    raw = os.path.join(W.media, "downloads", name + ".mp4")
    os.makedirs(os.path.dirname(raw), exist_ok=True)
    open(raw, "wb").write(base64.b64decode(vids[-1][1]))
    out = os.path.join(W.media, "video", name + ".mp4")
    d = fit_video(raw, out, plan, crop=not a.no_crop, focus=a.focus)
    print(f"generated {raw} in {time.time() - t0:.0f}s -> {out} ({d:.1f}s) = assets/video/{name}.mp4")
    v = None if a.no_screen else screen(W, out, plan)
    if v is not None:
        print(f"screen ({v['profile']}): {'OK' if v['ok'] else 'REJECTED'} - {v.get('content', '')}")
        for i in v.get("issues") or []:
            print("   -", i)
        if not v["ok"] and not a.force:
            rej = os.path.join(W.media, "footage", "rejected")
            os.makedirs(rej, exist_ok=True)
            os.replace(out, os.path.join(rej, name + ".mp4"))
            raise SystemExit("rejected for this audience: rephrase the prompt (or --force only if the user decides)")
    _credit(W, {"file": name + ".mp4", "title": "AI-generated video", "used_in": a.used_in or "",
                "author": f"AI-generated with Gemini {a.model}" + (f" from {os.path.basename(a.image)}" if a.image else ""),
                "license": "AI-generated for this video", "source": "prompt: " + a.prompt[:300],
                "screened": None if v is None else {"ok": v["ok"], "profile": v["profile"], "model": v["model"]}})
