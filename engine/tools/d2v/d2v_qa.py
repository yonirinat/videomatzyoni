"""Checks, snapshots, render and delivery: `check`, `snap`, `render`."""
import datetime
import glob
import html
import json
import os
import re
import shutil
import subprocess

from d2v_common import Work, hf_cmd, load_json, need, read_text, run, safe_zone, save_json, tool_env, unit, write_text

NUM_RE = re.compile(r"\d[\d,.:/\-]*\d%?|\d%?")
MAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL_RE = re.compile(r"\b(?:https?://)?(?:www\.)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|co|il|gov|edu|app|dev|ai|me|info|biz|uk|de|fr|eu|us)(?:/[^\s<\"']*)?",
                    re.I)


# ------------------------------------------------------------------ facts
def _visible_text(project):
    """On-screen text of every scene composition (captions excluded) + count-up targets."""
    vis, targets = "", []
    for f in sorted(glob.glob(os.path.join(project, "compositions", "*.html"))):
        if os.path.basename(f) == "captions.html":
            continue
        src = read_text(f)
        js = " ".join(re.findall(r"<script[^>]*>(.*?)</script>", src, re.S))
        for m in re.finditer(r"\bcount\(\s*[\"'][^\"']+[\"']\s*,\s*([\d.]+)", js):
            v = float(m.group(1))
            dec = len(m.group(1).split(".")[1]) if "." in m.group(1) else 0
            targets.append(f"{v:,.{dec}f}")
        markup = re.sub(r"<(style|script)[^>]*>.*?</\1>|<!--.*?-->", " ", src, flags=re.S)
        for cid in re.findall(r"\bcount\(\s*[\"']#([\w-]+)", js):  # a counter's placeholder text is not shown
            markup = re.sub(r'(<[^>]+\bid="' + re.escape(cid) + r'"[^>]*>)[^<]*', r"\1", markup)
        markup = re.sub(r"<svg.*?</svg>", " ", markup, flags=re.S)
        vis += " " + html.unescape(re.sub(r"<[^>]+>", " ", markup))
    return vis + " " + " ".join(targets), targets


def _flat(s):
    return re.sub(r"\s+", " ", s)


def fact_check(W):
    """Every number, e-mail and web address shown (scenes + captions) must exist in the source."""
    src_text = _flat(read_text(os.path.join(W.source, "text.txt"))) if os.path.exists(os.path.join(W.source, "text.txt")) else ""
    facts = _flat(read_text(W.facts_p)) if os.path.exists(W.facts_p) else ""
    plan = W.plan()
    allow = set(map(str, plan.get("allow_tokens") or []))
    vis, targets = _visible_text(W.project)
    caps = " ".join(c["text"] for c in W.captions()) if os.path.exists(os.path.join(W.vo, "captions.json")) else ""
    shown = vis + " " + caps
    tokens = set(NUM_RE.findall(shown)) | set(MAIL_RE.findall(shown)) | set(m.group(0) for m in URL_RE.finditer(shown))
    src_nosep = src_text.replace(",", "")
    facts_nosep = facts.replace(",", "")

    def has(tok, text, text_nosep):
        """Whole-token match: '6' must not pass because the source says '16'."""
        if not tok[:1].isdigit():
            return tok.lower() in text.lower()
        # not glued to other digits ("6" vs "16", "1.5"); sentence punctuation around it is fine
        pre, post = r"(?<!\d)(?<!\d[.,])", r"(?![\d])(?![.,]\d)"
        return bool(re.search(pre + re.escape(tok) + post, text)
                    or re.search(pre + re.escape(tok.replace(",", "")) + post, text_nosep))

    rows, fails, soft = [], [], []
    for t in sorted(tokens, key=lambda x: (len(x), x)):
        t2 = t.rstrip(".:-/")
        if not t2:
            continue
        if t2 in allow:
            rows.append(("ALLOW", t2))
        elif has(t2, src_text, src_nosep):
            rows.append(("PASS", t2))
        elif has(t2, facts, facts_nosep):
            rows.append(("FACTS", t2))
            soft.append(t2)
        else:
            rows.append(("FAIL", t2))
            fails.append(t2)
    return rows, fails, soft, targets


def credit_check(W):
    cr = load_json(os.path.join(W.media, "credits.json"), [])
    vis, _ = _visible_text(W.project)
    # AI-generated media has no author to credit on screen; it is listed in CREDITS.md instead
    need_credit = [c for c in cr if not re.search(r"public domain|cc0|pd-|no restrictions|ai-generated|pexels license|pixabay content license", c.get("license", ""), re.I)]
    missing = [c for c in need_credit if c.get("author") and c["author"].split(",")[0].strip()[:24] not in vis]
    return need_credit, missing


def caption_fit(W):
    plan = W.plan()
    w, h = plan["format"]["width"], plan["format"]["height"]
    s = plan.get("safe") or safe_zone(w, h)
    k = unit(w, h)
    size = (plan.get("captions") or {}).get("size") or round(44 * k)
    room = w - 2 * s["side"] - 50 * k
    bad = []
    for c in W.captions():
        lines = (len(c["text"]) * size * 0.52) / room
        if lines > 2.0:
            bad.append(f'{c["text"]} (~{lines:.1f} lines)')
        if c["end"] - c["start"] < 0.6:
            bad.append(f'{c["text"]} (on screen only {c["end"] - c["start"]:.2f}s)')
    return bad


def cmd_check(a):
    W = Work(a.work)
    ok = True
    r = run(hf_cmd() + ["check", "--json"], cwd=W.project, check=False, capture=True, quiet=True)
    try:
        js = json.loads(r.stdout[r.stdout.index("{"):])
    except Exception:
        js = None
    if js is None:
        print((r.stdout or "")[-2500:], (r.stderr or "")[-1500:])
        ok = ok and r.returncode == 0
    else:
        items = []
        for sec, v in js.items():
            if isinstance(v, dict) and isinstance(v.get("findings"), list):
                items += [dict(f, _sec=sec) for f in v["findings"]]
        errs = [i for i in items if i.get("severity") == "error"]
        print(f"hyperframes check: {'OK' if js.get('ok') else 'FAILED'} | {len(errs)} error(s), "
              f"{len(items) - len(errs)} warning(s)/note(s)")
        zone = {}
        for it in items:
            if it.get("code") == "outside_safe_zone":  # TikTok/Reels/Shorts overlays: one line per scene
                m = re.search(r"safe area: (.*?)\.?$", it.get("message", ""))
                src = os.path.splitext(os.path.basename(it.get("sourceFile") or "?"))[0]
                zone.setdefault(src, []).append(f'"{(it.get("text") or it.get("selector", ""))[:28]}" ({m.group(1) if m else ""})')
                continue
            print(f"  - {it.get('severity', '')} {it.get('code', '')} [{it['_sec']}] {it.get('selector', '')} | "
                  f"{str(it.get('message', ''))[:260]}")
        for src, lst in zone.items():
            print(f"  - note outside_safe_zone [{src}] {len(lst)} text(s) under platform overlays: "
                  + "; ".join(lst[:3]) + (" ..." if len(lst) > 3 else ""))
        ok = ok and bool(js.get("ok", r.returncode == 0))
    rows, fails, soft, targets = fact_check(W)
    print(f"facts: {sum(1 for x in rows if x[0] == 'PASS')} found in the source, {len(soft)} only in facts.md, "
          f"{len(fails)} not found" + (f" | count-up targets {targets}" if targets else ""))
    for st, t in rows:
        if st != "PASS":
            print(f"  {st:5s} {t}")
    if soft:
        print("  (FACTS = transcribed from an image into facts.md: re-check those against the page image)")
    ok = ok and not fails
    need_credit, missing = credit_check(W)
    if missing:
        print("credits: attribution not on screen for:", "; ".join(f'{c["author"]} ({c["license"]})' for c in missing))
    elif need_credit:
        print(f"credits: {len(need_credit)} attribution(s) on screen")
    for b in caption_fit(W):
        print("caption:", b)
    lay = W.layout()
    lo, hi = W.plan().get("target_seconds", [0, 1e9])
    print(f"duration: {lay['total']:.2f}s (target {lo}-{hi}) | real audio: {lay.get('real_audio')}")
    print("CHECK", "PASS" if ok else "FAIL")
    if not ok:
        raise SystemExit(1)


# ------------------------------------------------------------------ snapshots
def cmd_snap(a):
    W = Work(a.work)
    lay = W.layout()
    if a.at:
        times = [float(x) for x in a.at.split(",")]
    else:  # each scene just after it lands, and just before it leaves
        times = []
        for s in lay["scenes"]:
            times += [s["start"] + min(1.2, s["dur"] * 0.35), s["start"] + s["dur"] - 0.45]
    times = sorted(set(round(min(max(0.05, t), lay["total"] - 0.05), 2) for t in times))
    outdir = os.path.join(W.snaps, datetime.datetime.now().strftime("%H%M%S"))
    run(hf_cmd() + ["snapshot", W.project, "--at", ",".join(map(str, times)), "--no-end", "--output", outdir,
                    "--timeout", "120000"], capture=True, quiet=True)
    files = sorted(glob.glob(os.path.join(outdir, "*.png")))
    print(f"{len(files)} snapshots in {outdir}")
    for f in files:
        print(" ", f)
    if files:  # one image with every still, labelled with its time: review it first, then zoom into PNGs
        from PIL import Image, ImageDraw
        ims = [Image.open(f).convert("RGB") for f in files]
        tw = 300
        th = round(tw * ims[0].height / ims[0].width)
        cols = min(5, len(ims))
        rows = (len(ims) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * (tw + 8), rows * (th + 30)), (32, 32, 32))
        d = ImageDraw.Draw(sheet)
        for i, (im, f) in enumerate(zip(ims, files)):
            x, y = (i % cols) * (tw + 8), (i // cols) * (th + 30)
            sheet.paste(im.resize((tw, th)), (x, y + 26))
            m = re.search(r"at-([\d.]+)s", os.path.basename(f))
            d.text((x + 6, y + 6), f"{m.group(1) if m else i}s", fill=(255, 255, 255))
        sp = os.path.join(outdir, "sheet.jpg")
        sheet.save(sp, quality=85)
        print("contact sheet:", sp)


# ------------------------------------------------------------------ render + deliver
def _probe(path):
    r = run([need("ffprobe"), "-v", "error", "-show_entries", "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate",
             "-of", "json", path], capture=True, quiet=True)
    j = json.loads(r.stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), {})
    au = next((s for s in j["streams"] if s["codec_type"] == "audio"), {})
    num, den = (v.get("r_frame_rate", "0/1").split("/") + ["1"])[:2]
    return {"duration": round(float(j["format"]["duration"]), 3), "mb": round(int(j["format"]["size"]) / 1048576, 2),
            "width": v.get("width"), "height": v.get("height"), "fps": round(float(num) / float(den or 1), 3),
            "video": v.get("codec_name"), "audio": au.get("codec_name")}


def _rms(path, start, dur):
    r = subprocess.run([need("ffmpeg"), "-hide_banner", "-nostats", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path,
                        "-af", "astats=metadata=0:measure_overall=RMS_level", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=tool_env())
    m = re.search(r"Overall[\s\S]*?RMS level dB:\s*(-?[\d.]+|-inf)", r.stderr) or re.search(r"RMS level dB:\s*(-?[\d.]+|-inf)", r.stderr)
    return None if not m or m.group(1) == "-inf" else float(m.group(1))


def music_gap_db(mp4, lay, plan):
    """How far the music bed sits under the voice: RMS between lines (away from transition whooshes)
    vs RMS while speaking. None when there is no bed or no usable gap."""
    if not (plan.get("music") or {}).get("file") or not lay.get("real_audio"):
        return None
    spans = sorted((c["start"], c["start"] + c["dur"]) for c in lay["clips"].values())
    cuts = [s["start"] for s in lay["scenes"][1:]] if (plan.get("fx") or {}).get("sfx") else []
    gaps = [(a[1] + 0.05, b[0] - 0.05) for a, b in zip(spans, spans[1:]) if b[0] - a[1] >= 0.3]
    gaps = [(g0, g1) for g0, g1 in gaps if all(not (g0 - 0.45 < c < g1 + 0.3) for c in cuts)]
    if not gaps:
        return None
    gap = [x for x in (_rms(mp4, g0, g1 - g0) for g0, g1 in gaps[:6]) if x is not None]
    speech = [x for x in (_rms(mp4, a, b - a) for a, b in spans[:4]) if x is not None]
    if not gap or not speech:
        return None
    return round(sum(speech) / len(speech) - sum(gap) / len(gap), 1)


def _loudness(path):
    r = subprocess.run([need("ffmpeg"), "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    p = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", r.stderr)
    return (float(i[-1]) if i else None), (float(p[-1]) if p else None)


def _voiceover_mix(W, lay, out):
    clips = sorted(lay["clips"].items(), key=lambda x: x[1]["start"])
    if not clips:
        return
    ff = need("ffmpeg")
    cmd = [ff, "-v", "error", "-y"]
    for cid, _ in clips:
        cmd += ["-i", os.path.join(W.vo, f"{cid}.wav")]
    chains = "".join(f"[{i}:a]adelay={int(c['start'] * 1000)}:all=1[a{i}];" for i, (_, c) in enumerate(clips))
    mix = "".join(f"[a{i}]" for i in range(len(clips)))
    cmd += ["-filter_complex", f"{chains}{mix}amix=inputs={len(clips)}:normalize=0,apad=whole_dur={lay['total']}[o]",
            "-map", "[o]", "-ar", "48000", "-ac", "1", out]
    run(cmd, quiet=True)


def _poster(W, at, out):
    tmp = os.path.join(W.renders, "_poster_project")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(W.project, tmp, ignore=shutil.ignore_patterns("renders", ".hyperframes", "node_modules"))
    idx = os.path.join(tmp, "index.html")
    s = read_text(idx).replace('<div id="captions" ', '<div id="captions" data-hidden ', 1)
    write_text(idx, s)
    snap = os.path.join(W.renders, "_poster_snap")
    shutil.rmtree(snap, ignore_errors=True)
    run(hf_cmd() + ["snapshot", tmp, "--at", str(round(at, 2)), "--no-end", "--output", snap, "--timeout", "120000"],
        capture=True, quiet=True)
    pngs = sorted(glob.glob(os.path.join(snap, "*.png")))
    if pngs:
        shutil.copyfile(pngs[0], out)
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(snap, ignore_errors=True)


def _voice_line(W):
    v = W.plan().get("voice") or {}
    takes = load_json(os.path.join(W.vo, "takes.json"), {})
    if any(t.get("provider") == "local" for t in takes.values()):
        return "offline preview voice (system TTS) - a placeholder, not for delivery"
    return f"Gemini {v.get('model', '')}, voice {v.get('voice', '')}, tempo x{v.get('tempo', 1)}"


def _vo_script_md(W):
    plan, script = W.plan(), W.script()
    rows = [f"# Voiceover script - {plan.get('title', '')}", "",
            f"Voice: {_voice_line(W)}", ""]
    if "placeholder" in _voice_line(W):
        rows += ["The offline voice ignores the vocal tags (<...>) below; they take effect with the Gemini voice.", ""]
    rows += ["| clip | scene | captions | spoken (TTS input) |", "|---|---|---|---|"]
    for c in script["clips"]:
        caps = " / ".join(c.get("groups") or [c["spoken"]])
        rows.append(f"| {c['id']} | {c.get('scene', '')} | {caps.replace('|', '/')} | {(c.get('tts') or c['spoken']).replace('|', '/')} |")
    return "\n".join(rows) + "\n"


def _credits_md(W):
    plan = W.plan()
    cr = load_json(os.path.join(W.media, "credits.json"), [])
    v = plan.get("voice") or {}
    out = [f"# Credits - {plan.get('title', '')}", ""]
    if cr:
        out += ["| file | where | author | license | source |", "|---|---|---|---|---|"]
        out += [f"| {c.get('file', '')} | {c.get('used_in', '')} | {c.get('author', '')} | {c.get('license', '')} | {c.get('source', '')} |" for c in cr]
        out.append("")
    if plan.get("music"):
        out.append(f"Music bed: {plan['music']['file']} (see the table above for its license).")
    out.append(f"Voiceover: {_voice_line(W)}.")
    fx = plan.get("fx") or {}
    if fx.get("sfx"):
        out.append("Sound effects: synthesized with ffmpeg for this video (no third-party audio).")
    for line in plan.get("credits_extra") or []:   # e.g. the client's own photos, logos, earlier videos
        out.append(line)
    return "\n".join(out) + "\n"


def cmd_render(a):
    W = Work(a.work)
    plan, lay = W.plan(), W.layout()
    slug = plan.get("slug") or "video"
    fps = plan["format"].get("fps", 30)
    n = len(glob.glob(os.path.join(W.renders, f"{slug}-v*.mp4"))) + 1
    tag = a.tag or f"v{n}"
    mp4 = os.path.join(W.renders, f"{slug}-{tag}.mp4")
    os.makedirs(W.renders, exist_ok=True)
    cmd = hf_cmd() + ["render", W.project, "--fps", str(fps), "--format", "mp4", "--quality", a.quality, "-o", mp4, "--quiet"]
    if a.crf:
        cmd += ["--crf", str(a.crf)]
    run(cmd, timeout=3600)
    info = _probe(mp4)
    max_mb = plan.get("max_mb", 25)
    if max_mb and info["mb"] > max_mb:  # re-encode down to the size budget
        for crf in (22, 25, 28):
            smaller = mp4.replace(".mp4", f"-crf{crf}.mp4")
            run([need("ffmpeg"), "-v", "error", "-y", "-i", mp4, "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
                 "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", smaller], quiet=True)
            if _probe(smaller)["mb"] <= max_mb:
                os.replace(smaller, mp4)
                break
            os.remove(smaller)
        info = _probe(mp4)
    lufs, peak = _loudness(mp4)
    info.update({"lufs": lufs, "peak_dbfs": peak, "file": mp4})
    under = music_gap_db(mp4, lay, plan)
    if under is not None:
        info["music_under_voice_db"] = under
    rows, fails, soft, _ = fact_check(W)
    info["facts"] = {"pass": sum(1 for x in rows if x[0] == "PASS"), "facts_md": soft, "fail": fails}
    w, h = plan["format"]["width"], plan["format"]["height"]
    problems = []
    if (info["width"], info["height"]) != (w, h):
        problems.append(f"resolution {info['width']}x{info['height']} != {w}x{h}")
    if abs(info["duration"] - lay["total"]) > 0.25:
        problems.append(f"duration {info['duration']} vs layout {lay['total']}")
    if max_mb and info["mb"] > max_mb:
        problems.append(f"{info['mb']} MB > {max_mb} MB")
    if under is not None and not 9 <= under <= 22:
        problems.append(f"music bed {under} dB under the voice between lines (aim 12-18: "
                        f"{'raise' if under > 22 else 'lower'} music.volume)")
    if lufs is not None and not -18 <= lufs <= -12:
        problems.append(f"loudness {lufs} LUFS (aim -16..-14)")
    if fails:
        problems.append(f"numbers/contacts not in the source: {fails}")
    if "placeholder" in _voice_line(W):
        problems.append("the voice is the offline preview: run vo with the Gemini provider before delivery")
    if info.get("audio") is None and (plan.get("captions") or {}).get("style") != "none":
        problems.append("no audio: no voiceover yet (timings are estimates) - run vo + layout + build before delivery")
    info["problems"] = problems
    save_json(os.path.join(W.renders, f"{slug}-{tag}.qa.json"), info)
    print(json.dumps({k: v for k, v in info.items() if k != "facts"}, ensure_ascii=False))
    print("facts:", info["facts"])
    print("RENDER", "OK" if not problems else "WITH PROBLEMS: " + "; ".join(problems))
    if a.no_deliver:
        return

    # deliverables
    os.makedirs(W.out, exist_ok=True)
    final = os.path.join(W.out, f"{slug}.mp4")
    shutil.copyfile(mp4, final)
    first = lay["scenes"][0]
    at = plan.get("poster_at") or max(0.5, first["start"] + first["dur"] - 0.5)
    try:
        _poster(W, at, os.path.join(W.out, "poster.png"))
    except SystemExit as e:
        print("WARNING: poster failed:", e)
    for f in ("captions.srt", "captions.json"):
        shutil.copyfile(os.path.join(W.vo, f), os.path.join(W.out, f))
    if lay.get("real_audio"):
        _voiceover_mix(W, lay, os.path.join(W.out, "voiceover.wav"))
    if plan.get("music"):
        shutil.copyfile(os.path.join(W.media, "music", plan["music"]["file"]), os.path.join(W.out, "music-bed.wav"))
    write_text(os.path.join(W.out, "VO-SCRIPT.md"), _vo_script_md(W))
    write_text(os.path.join(W.out, "CREDITS.md"), _credits_md(W))
    save_json(os.path.join(W.out, "qa.json"), info)
    dd = plan.get("deliver_dir")
    if dd and not a.no_copy:
        if os.path.exists(os.path.join(dd, f"{slug}.mp4")):  # keep the previous delivery
            prev = os.path.join(dd, "previous", datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
            os.makedirs(prev, exist_ok=True)
            for f in os.listdir(dd):
                if os.path.isfile(os.path.join(dd, f)):
                    shutil.move(os.path.join(dd, f), os.path.join(prev, f))
        os.makedirs(dd, exist_ok=True)
        for f in os.listdir(W.out):
            if os.path.isfile(os.path.join(W.out, f)):
                shutil.copyfile(os.path.join(W.out, f), os.path.join(dd, f))
        print("delivered to:", dd)
    print("out:", W.out)
