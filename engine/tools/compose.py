"""Final 1080x1920 composition: HyperFrames top half + talking avatar bottom half, captions on the seam,
voice + SFX mix, credits card. The voice is the clock: everything is laid out on vo/layout.json.

  python -I tools/compose.py fonts  <work>            static Heebo 800 / 700 + JetBrains Mono for libass (needs fontTools:
                                                      run with envs/matte/Scripts/python.exe)
  python -I tools/compose.py voice  <work>            renders/voice_master.wav (48 kHz mono, clips at their layout times)
                                                      -> drive the avatar with THIS file so the lips follow the final audio
  python -I tools/compose.py final  <work> [--top renders/x.mp4] [--avatar avatar/avatar.mp4] [--no-credits]
      -> out/video.mp4 (<= plan.max_mb), out/poster.png, out/captions.srt, out/voiceover.wav, renders/compose.json

plan.json keys read here (all optional):
  "compose": {"caption_size": 54, "caption_y": 960, "accent": "#F2B544", "ink": "#FFFFFF", "ai_badge": true,
              "lufs": -14, "true_peak": -1.5, "sfx_gain_db": 0, "poster_at": 1.2, "mouth_y": 1460,
              "credits_extra": [["section", "line"], ...]}
  "avatar": {"tool": "...", "license": "...", "note": "..."}   (named in the credits card)
  vo_script.json clips[].caption_emphasis: ["phrase", ...] -> those words are drawn in the accent colour
Captions must sit on the seam: never in the top 200 px or the bottom 300 px of the frame and never over the
mouth (mouth_y); `final` refuses a geometry that breaks this.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "d2v"))
from d2v_common import Work, load_json, save_json, need  # noqa: E402

W_, H_, HALF = 1080, 1920, 960
SAFE_TOP, SAFE_BOTTOM = 200, 300
BG = "#0B0B0D"
FONT_CAP, FONT_MONO = "HeeboCap", "JetMonoCap"


def ff(*args, cwd=None, capture=False, level="error"):
    cmd = [need("ffmpeg"), "-hide_banner", "-nostats", "-v", level, "-y", *map(str, args)]
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit("ffmpeg failed:\n" + r.stderr[-3000:])
    return r.stderr if capture else None


def probe(path):
    r = subprocess.run([need("ffprobe"), "-v", "error", "-show_entries",
                        "stream=codec_type,width,height,r_frame_rate:format=duration,size", "-of", "json", path],
                       capture_output=True, text=True)
    j = json.loads(r.stdout or "{}")
    v = next((s for s in j.get("streams", []) if s["codec_type"] == "video"), {})
    a = next((s for s in j.get("streams", []) if s["codec_type"] == "audio"), None)
    return {"w": v.get("width"), "h": v.get("height"), "fps": v.get("r_frame_rate"), "audio": a is not None,
            "dur": float(j.get("format", {}).get("duration", 0)), "mb": round(int(j.get("format", {}).get("size", 0)) / 2**20, 2)}


def ass_color(hexrgb, alpha=0):
    h = hexrgb.lstrip("#")
    return f"&H{alpha:02X}{h[4:6]}{h[2:4]}{h[0:2]}".upper()


def ass_time(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_text(s):
    return s.replace("\\", "/").replace("{", "(").replace("}", ")")


def cfg(plan):
    c = {"caption_size": 54, "caption_y": HALF, "accent": "#F2B544", "ink": "#FFFFFF", "ai_badge": True, "lufs": -14,
         "true_peak": -1.5, "sfx_gain_db": 0, "poster_at": 1.2, "mouth_y": 1460, "credits_extra": [],
         # "pill": the reference's caption (refs/ref4): heavy red text on a white rounded pill, revealed by a wipe from
         # the reading start; "seam": white text with a shadow (refs/ref1-2). Scenes with "seam_captions": false in
         # plan.scenes carry the words themselves (kinetic type), so their captions are left out.
         "captions": "seam", "pill_font": "HebHeavy-900.ttf", "pill_bg": "#FDFDFD", "pill_ink": "#D44542",
         # dark scenes: near-black pill with a thin grey rim (refs/ref4 f_32.5); light ones: white (f_8.2)
         "pill_bg_dark": "#0C0C0E", "pill_rim_dark": "#3C3C42", "pill_light_luma": 0.45,
         "pill_radius": 18, "pill_pad_x": 30, "pill_h": 1.42, "pill_margin": 60,
         # music bed (plan.music_bed.file in media/music; plan.music is d2v's own key): its loudness sits music_below_voice_db under the voice, and it
         # ducks a further duck_db while the voice speaks; renders/sfx_stem.wav (tools/kit_sfx.py) is mixed at sfx_stem_db
         "music_below_voice_db": 17, "duck_db": 6, "sfx_stem_db": 0}
    c.update(plan.get("compose") or {})
    return c


# ------------------------------------------------------------------ fonts
def cmd_fonts(a):
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer
    W = Work(a.work)
    fdir = os.path.join(W.media, "fonts")
    os.makedirs(fdir, exist_ok=True)

    def static(src, wght, family, out):
        f = TTFont(src)
        if "fvar" in f:
            f = instancer.instantiateVariableFont(f, {"wght": wght})
        for rec in f["name"].names:
            if rec.nameID in (1, 4, 16):
                rec.string = family
            elif rec.nameID == 6:
                rec.string = family.replace(" ", "")
            elif rec.nameID in (2, 17):
                rec.string = "Regular"
        f["OS/2"].usWeightClass = 400
        f["OS/2"].fsSelection = (f["OS/2"].fsSelection & ~0b100001) | 0b1000000  # REGULAR, not bold/italic
        f.save(os.path.join(fdir, out))
        print("font:", out, f"({family}, wght {wght})")

    def fetch(fam_key, lic="ofl"):
        import urllib.request
        api = f"https://api.github.com/repos/google/fonts/contents/{lic}/{fam_key}"
        files = json.loads(urllib.request.urlopen(urllib.request.Request(api, headers={"User-Agent": "d2v"})).read())
        pick = next(f for f in files if f["name"].endswith(".ttf") and "italic" not in f["name"].lower())
        dst = os.path.join(fdir, re.sub(r"\[.*?\]", "-VF", pick["name"]))
        if not os.path.exists(dst):
            urllib.request.urlretrieve(pick["download_url"], dst)
        return dst

    heebo = next(iter(glob.glob(os.path.join(fdir, "Heebo*VF*.ttf"))), None) or fetch("heebo")
    mono = next(iter(glob.glob(os.path.join(fdir, "JetBrainsMono*VF*.ttf"))), None) or fetch("jetbrainsmono")
    static(heebo, a.weight, FONT_CAP, "_cap_heebo.ttf")
    static(mono, 600, FONT_MONO, "_cap_mono.ttf")


# ------------------------------------------------------------------ voice master
def voice_master(W, lay, out):
    clips = sorted(lay["clips"].items(), key=lambda x: x[1]["start"])
    if not clips:
        raise SystemExit("layout has no clips")
    args = []
    for cid, _ in clips:
        args += ["-i", os.path.join(W.vo, f"{cid}.wav")]
    chains = "".join(f"[{i}:a]aresample=48000,adelay={int(round(c['start'] * 1000))}:all=1[a{i}];"
                     for i, (_, c) in enumerate(clips))
    mix = "".join(f"[a{i}]" for i in range(len(clips)))
    ff(*args, "-filter_complex",
       f"{chains}{mix}amix=inputs={len(clips)}:normalize=0,apad=whole_dur={lay['total']},atrim=0:{lay['total']}[o]",
       "-map", "[o]", "-ar", 48000, "-ac", 1, "-c:a", "pcm_s16le", out)


def cmd_voice(a):
    W = Work(a.work)
    lay = W.layout()
    out = os.path.join(W.renders, "voice_master.wav")
    os.makedirs(W.renders, exist_ok=True)
    voice_master(W, lay, out)
    print(f"voice master: {out} ({probe(out)['dur']:.2f}s, layout total {lay['total']}s)")


# ------------------------------------------------------------------ captions
def _words(s):
    return [re.sub(r"^[\"'(\[«]+|[\"'),.:;!?\]»]+$", "", w) for w in s.split()]


def emphasis_marks(W, caps):
    """{caption index: set(word index)} for words inside a clip's caption_emphasis phrases (matched across lines)."""
    script = W.script()
    emph = {c["id"]: c.get("caption_emphasis") or [] for c in script.get("clips", [])}
    marks = {}
    by_clip = {}
    for i, c in enumerate(caps):
        by_clip.setdefault(c["clip"], []).append(i)
    for cid, idxs in by_clip.items():
        seq = [(i, j, w) for i in idxs for j, w in enumerate(_words(caps[i]["text"]))]
        flat = [w for _, _, w in seq]
        for ph in emph.get(cid, []):
            p = _words(ph)
            found = False
            for s in range(len(flat) - len(p) + 1):
                if flat[s:s + len(p)] == p:
                    for k in range(s, s + len(p)):
                        marks.setdefault(seq[k][0], set()).add(seq[k][1])
                    found = True
            if not found:
                print(f"WARNING: caption_emphasis '{ph}' not found in the captions of {cid}")
    return marks


def _rrect(x0, y0, x1, y1, r):
    """ASS drawing path of a rounded rectangle (cubic corners)."""
    k = round(r * 0.5523)
    return (f"m {x0 + r} {y0} l {x1 - r} {y0} b {x1 - r + k} {y0} {x1} {y0 + r - k} {x1} {y0 + r} "
            f"l {x1} {y1 - r} b {x1} {y1 - r + k} {x1 - r + k} {y1} {x1 - r} {y1} "
            f"l {x0 + r} {y1} b {x0 + r - k} {y1} {x0} {y1 - r + k} {x0} {y1 - r} "
            f"l {x0} {y0 + r} b {x0} {y0 + r - k} {x0 + r - k} {y0} {x0 + r} {y0}")


def pill_font(W, c):
    """(path, family name) of the pill caption font in media/fonts."""
    from PIL import ImageFont
    p = os.path.join(W.media, "fonts", c["pill_font"])
    if not os.path.exists(p):
        raise SystemExit(f"captions 'pill' need media/fonts/{c['pill_font']} (a static heavy Hebrew font): copy it from "
                         f"tools/d2v_assets/fonts/")
    fam, style = ImageFont.truetype(p, int(c["caption_size"])).getname()
    c["_pill_bold"] = "bold" in (style or "").lower()  # static Bold file (Alef-Bold): libass picks it with Bold=-1
    return p, fam


def band_luma(video, t, y0=820, h=140):
    """Mean luminance 0..1 of the band just above the seam in the top render at time t."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", video, "-frames:v", "1", "-vf",
                        f"crop=1080:{h}:0:{y0},scale=108:{max(1, h // 10)},format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    b = r.stdout
    return (sum(b) / len(b) / 255.0) if b else 0.0


def pill_events(W, c, caps):
    """The reference's caption: a rounded pill fades in, the red text is wiped in from the reading start.
    The pill follows the picture behind it: white on light scenes, near-black with a thin grey rim on dark ones."""
    from PIL import ImageFont
    path, _ = pill_font(W, c)
    size = int(c["caption_size"])
    font = ImageFont.truetype(path, size)
    yc = int(c["caption_y"])
    h = round(size * float(c["pill_h"]))
    y0, y1 = yc - h // 2, yc + h - h // 2
    ev = []
    for cap in caps:
        text = cap["text"]
        w = font.getlength(text)
        fs = size
        room = W_ - 2 * int(c["pill_margin"]) - 2 * int(c["pill_pad_x"])
        if w > room:  # too long for one pill: this caption only gets a smaller font
            fs = int(size * room / w)
            w = ImageFont.truetype(path, fs).getlength(text)
        x0, x1 = round(W_ / 2 - w / 2 - c["pill_pad_x"]), round(W_ / 2 + w / 2 + c["pill_pad_x"])
        st, en = ass_time(cap["start"]), ass_time(cap["end"])
        shape = _rrect(x0, y0, x1, y1, int(c["pill_radius"]))
        top = c.get("_top")
        luma = band_luma(top, (cap["start"] + cap["end"]) / 2) if top else 1.0
        cap["pill"], cap["luma"] = ("light" if luma >= float(c["pill_light_luma"]) else "dark"), round(luma, 3)
        fill = ass_color(c["pill_bg"] if cap["pill"] == "light" else c["pill_bg_dark"])
        rim = "\\bord0" if cap["pill"] == "light" else f"\\bord2\\3c{ass_color(c['pill_rim_dark'])}"
        ev.append(f"Dialogue: 0,{st},{en},Pill,,0,0,0,,{{\\an7\\pos(0,7)\\p1\\bord0\\shad0\\1c&H000000&\\1a&HB0&\\blur10"
                  f"\\fad(90,60)}}{shape}")
        ev.append(f"Dialogue: 1,{st},{en},Pill,,0,0,0,,{{\\an7\\pos(0,0)\\p1{rim}\\shad0\\1c{fill}"
                  f"\\fad(90,60)\\fscx94\\fscy94\\org({W_ // 2},{yc})\\t(0,160,\\fscx100\\fscy100)}}{shape}")
        # the wipe: a clip that opens from the right edge (RTL reading start) to the whole pill
        ev.append(f"Dialogue: 2,{st},{en},CapP,,0,0,0,,{{\\an5\\pos({W_ // 2},{yc + round(size * 0.04)})\\fs{fs}"
                  f"\\clip({x1},{y0},{x1},{y1})\\t(40,320,\\clip({x0},{y0},{x1},{y1}))\\fad(0,60)}}{ass_text(text)}")
    return ev


def snap_onsets(W, caps, c):
    """A caption whose first word follows a pause starts caption_lead s before the voice actually starts.

    ASR word starts land inside the pause before a word (measured on this demo: 0.16-0.22 s early on 4 of 14
    such captions), so those captions flashed up ~0.3 s before the word. The voice master decides instead, with
    the same rule as qa_contact: 10 ms RMS, speech = within 24 dB of the peak, an onset = speech after >= 0.15 s
    below it, searched from the previous word's end up to 0.25 s after the caption's first ASR word.
    """
    vm = os.path.join(W.renders, "voice_master.wav")
    if not os.path.exists(vm):
        return caps
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", vm, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True).stdout
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    n = len(x) // 160
    env = np.sqrt((x[: n * 160].reshape(n, 160) ** 2).mean(1) + 1e-12)
    quiet = env < max(env.max() * 0.06, 1e-3)
    lay = W.layout()
    starts, ends = [], []
    for cid, cl in lay["clips"].items():
        for w in (load_json(os.path.join(W.vo, f"{cid}_words.json"), {}) or {}).get("words", []):
            starts.append(cl["start"] + w["start"])
            ends.append(cl["start"] + w["end"])
    lead = float(c.get("caption_lead", 0.08))
    for i, cap in enumerate(caps):
        ws = next((t for t in sorted(starts) if t >= cap["start"] - 0.05), None)
        if ws is None:
            continue
        prev_end = max([e for st, e in zip(starts, ends) if st < ws - 0.01], default=0.0)
        k0, k1 = max(0, int(max(cap["start"] - 0.4, prev_end) * 100)), min(n, int((ws + 0.25) * 100))
        onset = next((k / 100 for k in range(k0 + 15, k1) if not quiet[k] and quiet[k - 15:k].all()), None)
        if onset is None or onset - lead <= cap["start"] + 0.04:
            continue
        old = cap["start"]
        cap["start_asr"], cap["start"] = old, round(onset - lead, 3)
        if i and old - caps[i - 1]["end"] < 0.1:  # back-to-back groups: the previous one stays up until this one
            caps[i - 1]["end"] = cap["start"]
    return caps


def caption_events(W, plan, c):
    caps = snap_onsets(W, W.captions(), c)
    lay = W.layout()
    quiet = {s["id"] for s in plan.get("scenes", []) if s.get("seam_captions") is False}
    if quiet:  # those scenes show the words themselves
        caps = [x for x in caps if (lay["clips"].get(x["clip"]) or {}).get("scene") not in quiet]
    # a clip entry {"id": "v03", "quiet": [0, 1]} drops those caption groups only (kinetic type carries them)
    qg = {c_["id"]: set(c_["quiet"]) for s in plan.get("scenes", []) for c_ in s.get("clips", [])
          if isinstance(c_, dict) and c_.get("quiet")}
    if qg:
        seen, keep = {}, []
        for x in caps:
            i = seen.get(x["clip"], 0)
            seen[x["clip"]] = i + 1
            if i not in qg.get(x["clip"], ()):
                keep.append(x)
        caps = keep
    if c["captions"] == "pill":
        return pill_events(W, c, caps), caps
    marks = emphasis_marks(W, caps)
    acc, ink = ass_color(c["accent"]), ass_color(c["ink"])
    ev = []
    for i, cap in enumerate(caps):
        toks = cap["text"].split()
        out = []
        for j, t in enumerate(toks):
            t = ass_text(t)
            out.append(f"{{\\c{acc}}}{t}{{\\c{ink}}}" if j in marks.get(i, ()) else t)
        pop = r"{\fad(60,40)\fscx88\fscy88\t(0,130,\fscx100\fscy100)}"
        ev.append(f"Dialogue: 1,{ass_time(cap['start'])},{ass_time(cap['end'])},Cap,,0,0,0,,{pop}{' '.join(out)}")
    return ev, caps


def credit_lines(W, plan, c):
    rows = []  # (kind, text): kind h=heading, s=section, l=line, n=note
    rows.append(("h", "קרדיטים"))
    cr = load_json(os.path.join(W.media, "credits.json"), []) or []
    if cr:
        rows.append(("s", "תמונות"))
        for x in cr:
            title = x.get("title") or x.get("file")
            title = title if len(title) <= 58 else title[:56] + "…"
            rows.append(("l", f"{title} / {x.get('author') or 'unknown'} / {x.get('license')}"))
    rows.append(("s", "קריינות"))
    rows.append(("l", "Chatterbox Multilingual / Resemble AI / MIT"))
    rows.append(("n", "הקול נוצר בבינה מלאכותית (שיבוט קול) ומסומן ב-PerTh watermark"))
    av = plan.get("avatar") or {}
    rows.append(("s", "אווטאר"))
    if av.get("tool"):
        rows.append(("l", f"{av['tool']} / {av.get('license', '')}".rstrip(" /")))
    ls = av.get("lipsync") or {}
    if ls.get("tool"):
        rows.append(("l", f"{ls['tool']} / {ls.get('license', '')}".rstrip(" /")))
    rows.append(("n", av.get("note") or "הדמות המדברת נוצרה והונפשה בבינה מלאכותית"))
    music = plan.get("music_bed") or {}
    if music.get("credit"):
        rows.append(("s", "מוזיקה"))
        rows.append(("l", music["credit"]))
    rows.append(("s", "גופנים"))
    for line in font_credits(plan, c):
        rows.append(("l", line))
    for sec, line in c.get("credits_extra") or []:
        rows.append(("s", sec))
        rows.append(("l", line))
    return rows


FONT_CREDITS = {"Alef": "Alef / HaGilda, Mushon Zer-Aviv / OFL 1.1", "Heebo": "Heebo / Oded Ezer, Meir Sadan / OFL 1.1",
                "GoogleSans": "Google Sans / Google / OFL 1.1", "JetBrains": "JetBrains Mono / JetBrains / OFL 1.1"}


def font_credits(plan, c):
    """The font families the video actually uses: plan.font, plan.kit.fonts, the pill and credits fonts."""
    files = [(plan.get("font") or {}).get("file", "")] + [f["file"] for f in (plan.get("kit") or {}).get("fonts", [])]
    files += [c.get("pill_font", "") if c.get("captions") == "pill" else "Heebo", c.get("credits_font") or "Heebo JetBrains"]
    used = " ".join(files)
    return [v for k, v in FONT_CREDITS.items() if k in used]


def credits_events(rows, t0, c):
    style = {"h": ("CrH", 86), "s": ("CrS", 64), "l": ("CrL", 46), "n": ("CrN", 46)}
    per_line = {"h": 22, "s": 40, "l": 50, "n": 56}  # characters that fit in 920 px at each style's size
    ys, y = [], 0
    for k, text in rows:
        if k == "s" and ys:
            y += 26
        ys.append(y)
        y += style[k][1] * max(1, -(-len(text) // per_line[k]))  # a wrapped row takes its real height
    content_h = y
    win_top, win_bottom = 250, H_ - 320          # the card's text stays out of the top 200 / bottom 300 px
    scroll = content_h > win_bottom - win_top
    hold_in, hold_out, speed = 1.0, 1.4, 220.0   # starts already readable, rolls only as far as it must
    if scroll:
        dist = content_h - (win_bottom - win_top)
        # a card only a little taller than the window scrolls a few px: still give it the full 6 s to be read
        dur = max(6.0, round(hold_in + dist / speed + hold_out, 2))
    else:
        dur = 6.0
    ev = []
    for (k, text), yy in zip(rows, ys):
        st = style[k][0]
        txt = ass_text(text)
        if scroll:
            y_start = win_top + yy
            y_end = y_start - dist
            # lines that start below the window are clipped to it, so nothing shows in the bottom band
            clip = f"\\clip(0,{win_top - 40},{W_},{win_bottom + 10})"
            tag = (f"{{\\an8{clip}\\move(540,{y_start},540,{y_end},{int(hold_in * 1000)},"
                   f"{int((hold_in + dist / speed) * 1000)})}}")
        else:
            top = (H_ - content_h) / 2
            tag = f"{{\\an8\\pos(540,{int(top + yy)})\\fad(350,300)}}"
        ev.append(f"Dialogue: 0,{ass_time(t0)},{ass_time(t0 + dur)},{st},,0,0,0,,{tag}{txt}")
    return ev, dur


def write_ass(path, plan, c, events):
    size = int(c["caption_size"])
    ink, acc = ass_color(c["ink"]), ass_color(c["accent"])
    muted = ass_color("#9C9CA6")
    outline, shadow = ass_color("#000000"), ass_color("#000000", 0x60)
    cf = c.get("credits_font")
    crh, crs, crl, crn = (cf, cf, cf, cf) if cf else (FONT_CAP, FONT_CAP, FONT_MONO, FONT_CAP)
    hb = -1 if cf else 0  # a static family (Alef) needs Bold=-1 to pick its Bold file; HeeboCap is already heavy
    pb = -1 if c.get("_pill_bold") else 0
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W_}
PlayResY: {H_}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{FONT_CAP},{size},{ink},{ink},{outline},{shadow},0,0,0,0,100,100,0,0,1,{max(3, size // 14)},3,5,90,90,0,-1
Style: Badge,{FONT_MONO},26,{muted},{muted},{outline},{shadow},0,0,0,0,100,100,0,0,1,1.5,0,7,0,0,0,-1
Style: CrH,{crh},70,{acc},{acc},{outline},{shadow},{hb},0,0,0,100,100,0,0,1,0,0,8,80,80,0,-1
Style: CrS,{crs},44,{ink},{ink},{outline},{shadow},{hb},0,0,0,100,100,0,0,1,0,0,8,80,80,0,-1
Style: CrL,{crl},30,{ink},{ink},{outline},{shadow},0,0,0,0,100,100,0,0,1,0,0,8,80,80,0,-1
Style: CrN,{crn},32,{muted},{muted},{outline},{shadow},0,0,0,0,100,100,0,0,1,0,0,8,80,80,0,-1
Style: Pill,{FONT_CAP},20,{ink},{ink},{outline},{shadow},0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,-1
Style: CapP,{c.get('_pill_family') or FONT_CAP},{size},{ass_color(c['pill_ink'])},{ass_color(c['pill_ink'])},{outline},{shadow},{pb},0,0,0,100,100,0,0,1,0,0,5,60,60,0,-1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write(head + "\n".join(events) + "\n")


def check_geometry(c):
    size, y = int(c["caption_size"]), int(c["caption_y"])
    half_h = size * 1.25  # two lines at most, centred on caption_y
    top, bottom = y - half_h, y + half_h
    bad = []
    if top < SAFE_TOP:
        bad.append(f"caption top {top:.0f} px is inside the top {SAFE_TOP} px")
    if bottom > H_ - SAFE_BOTTOM:
        bad.append(f"caption bottom {bottom:.0f} px is inside the bottom {SAFE_BOTTOM} px")
    if bottom > c["mouth_y"] - 60:
        bad.append(f"caption bottom {bottom:.0f} px reaches the mouth (y {c['mouth_y']})")
    return (round(top), round(bottom)), bad


# ------------------------------------------------------------------ audio
def loudnorm_two_pass(src, dst, I, TP, LRA=11):
    err = ff("-i", src, "-af", f"loudnorm=I={I}:TP={TP}:LRA={LRA}:print_format=json", "-f", "null", "-", capture=True,
             level="info")
    m = json.loads(err[err.rindex("{"):err.rindex("}") + 1])
    ff("-i", src, "-af",
       f"loudnorm=I={I}:TP={TP}:LRA={LRA}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
       f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,"
       f"aresample=48000:resampler=soxr,"
       # AAC adds up to ~0.6 dB of overshoot (measured: master -1.4 dBTP -> -0.8 in the mp4), so the master's peaks are
       # held 0.8 dB under the true-peak target; level=0 keeps alimiter from raising the gain
       f"alimiter=limit={10 ** ((TP - 0.8) / 20):.4f}:attack=1:release=60:level=0",
       "-ar", 48000, "-c:a", "pcm_s16le", dst)


def measure(path):
    err = ff("-i", path, "-af", "ebur128=peak=true", "-f", "null", "-", capture=True, level="info")
    i = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    p = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", err)
    return (float(i[-1]) if i else None), (float(p[-1]) if p else None)


# ------------------------------------------------------------------ final
def cmd_final(a):
    W = Work(a.work)
    plan, lay = W.plan(), W.layout()
    c = cfg(plan)
    total = float(lay["total"])
    fps = plan.get("format", {}).get("fps", 30)
    R = W.renders
    os.makedirs(R, exist_ok=True)
    os.makedirs(W.out, exist_ok=True)

    (cap_top, cap_bottom), bad = check_geometry(c)
    if bad:
        raise SystemExit("caption geometry refused: " + "; ".join(bad))

    top = a.top or max(glob.glob(os.path.join(R, f"{plan.get('slug', 'video')}-v*.mp4")) +
                       glob.glob(os.path.join(R, f"{plan.get('slug', 'video')}-*.mp4")), key=os.path.getmtime, default=None)
    if not top or not os.path.exists(top):
        raise SystemExit("no top-half render: run d2v.py render <work> --no-deliver (or pass --top)")
    avatar = a.avatar or os.path.join(W.root, "avatar", "avatar.mp4")
    if not os.path.exists(avatar):
        raise SystemExit(f"no avatar video at {avatar}: drive the avatar with renders/voice_master.wav first")
    ti, ai = probe(top), probe(avatar)
    if (ti["w"], ti["h"]) != (W_, HALF):
        raise SystemExit(f"top render is {ti['w']}x{ti['h']}, expected {W_}x{HALF}")
    for name, inf in (("top", ti), ("avatar", ai)):
        if inf["dur"] < total - 0.5:
            print(f"WARNING: {name} is {inf['dur']:.2f}s, layout {total:.2f}s: the last frame is held")

    # 1) audio: voice master (the clock) + render audio stem (SFX / music), normalised once at the end
    voice = os.path.join(R, "voice_master.wav")
    voice_master(W, lay, voice)
    rows = credit_lines(W, plan, c)
    cr_ev, cr_dur = credits_events(rows, total, c) if not a.no_credits else ([], 0.0)
    full = round(total + cr_dur, 3)
    mix = os.path.join(R, "_mix.wav")
    # inputs: voice (the clock), the render's own audio (d2v fx SFX), the kit SFX stem, the music bed (ducked under the voice)
    ins, fc, legs = ["-i", voice], ["[0:a]aformat=channel_layouts=stereo,aresample=48000,asplit=2[v][vk]"], ["[v]"]
    if ti["audio"]:
        ins += ["-i", top]
        fc.append(f"[{len(ins) // 2 - 1}:a]aresample=48000,aformat=channel_layouts=stereo,volume={float(c['sfx_gain_db'])}dB,"
                  f"atrim=0:{total}[s]")
        legs.append("[s]")
    stem = os.path.join(R, "sfx_stem.wav")
    if plan.get("kit") and os.path.exists(stem):
        ins += ["-i", stem]
        fc.append(f"[{len(ins) // 2 - 1}:a]aresample=48000,aformat=channel_layouts=stereo,volume={float(c['sfx_stem_db'])}dB,"
                  f"atrim=0:{total}[k]")
        legs.append("[k]")
    mus = (plan.get("music_bed") or {}).get("file")
    music_db = None
    if mus:
        mp = os.path.join(W.media, "music", mus)
        if not os.path.exists(mp):
            raise SystemExit(f"plan.music_bed.file: {mp} is missing (tools/music.py writes it)")
        v_lufs, m_lufs = measure(voice)[0], measure(mp)[0]
        music_db = round(v_lufs - float(c["music_below_voice_db"]) - m_lufs, 1)
        ins += ["-i", mp]
        ratio = 10 ** (float(c["duck_db"]) / 20)
        fc.append(f"[{len(ins) // 2 - 1}:a]aresample=48000,aformat=channel_layouts=stereo,volume={music_db}dB,"
                  f"atrim=0:{total},afade=t=out:st={max(0, total - 1.5)}:d=1.5[m0]")
        # ducking: the voice keys a compressor on the bed (about duck_db of reduction while words are spoken)
        fc.append(f"[m0][vk]sidechaincompress=threshold=0.02:ratio={max(2, round(ratio * 2, 1))}:attack=15:release=320:"
                  f"makeup=1[m]")
        legs.append("[m]")
    else:
        fc.append("[vk]anullsink")
    fc.append(f"{''.join(legs)}amix=inputs={len(legs)}:normalize=0:duration=first,apad=whole_dur={full}[o]")
    ff(*ins, "-filter_complex", ";".join(fc), "-map", "[o]", "-ar", 48000, "-c:a", "pcm_s16le", mix)
    master = os.path.join(R, "_master_audio.wav")
    loudnorm_two_pass(mix, master, c["lufs"], c["true_peak"])

    # 2) subtitles: seam captions + AI badge + credits card, one ASS file
    c["_top"] = top
    ev, caps = caption_events(W, plan, c)
    if c["captions"] == "pill":
        c["_pill_family"] = pill_font(W, c)[1]
    save_json(os.path.join(R, "captions_rendered.json"), caps)  # what is on screen (quiet groups left out), for QA
    ev = [e.replace(",Cap,,0,0,0,,{", f",Cap,,0,0,0,,{{\\an5\\pos(540,{int(c['caption_y'])})", 1) for e in ev]
    if c["ai_badge"]:
        ev.append(f"Dialogue: 0,{ass_time(0)},{ass_time(total)},Badge,,0,0,0,,{{\\an9\\pos(1032,{HALF + 92})\\alpha&H40&}}AI · VOICE + AVATAR")  # below the caption band
    ass_path = os.path.join(R, "final.ass")
    write_ass(ass_path, plan, c, ev + cr_ev)

    # 3) video: stack, captions, credits tail; size budget from plan.max_mb
    max_mb = float(plan.get("max_mb", 25))
    vk = int(min(9000, max_mb * 8192 * 0.93 / full - 192))
    bg = BG.lstrip("#")
    fc = (f"[0:v]fps={fps},scale={W_}:{HALF},setsar=1,tpad=stop_mode=clone:stop_duration={total},trim=0:{total},setpts=PTS-STARTPTS[t];"
          f"[1:v]fps={fps},scale={W_}:{HALF}:force_original_aspect_ratio=decrease,pad={W_}:{HALF}:(ow-iw)/2:(oh-ih)/2:color=0x{bg},"
          f"setsar=1,tpad=stop_mode=clone:stop_duration={total},trim=0:{total},setpts=PTS-STARTPTS[b];"
          f"[t][b]vstack=inputs=2[m];")
    if cr_dur:
        fc += f"color=c=0x{bg}:s={W_}x{H_}:r={fps}:d={cr_dur}[cr];[m][cr]concat=n=2:v=1:a=0[m2];"
    else:
        fc += "[m]null[m2];"
    rel_ass = os.path.relpath(ass_path, W.root).replace("\\", "/")
    rel_fonts = os.path.relpath(os.path.join(W.media, "fonts"), W.root).replace("\\", "/")
    fc += f"[m2]ass={rel_ass}:fontsdir={rel_fonts},format=yuv420p[v]"
    final = os.path.join(W.out, "video.mp4")
    import time
    t0 = time.time()
    for attempt in range(3):
        ff("-i", os.path.abspath(top), "-i", os.path.abspath(avatar), "-i", os.path.abspath(master), "-filter_complex", fc,
           "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-preset", "slow", "-crf", 19, "-maxrate", f"{vk}k",
           "-bufsize", f"{vk * 2}k", "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", fps,
           "-c:a", "aac", "-b:a", "192k", "-ar", 48000, "-t", full, "-movflags", "+faststart",
           os.path.abspath(final), cwd=W.root)
        info = probe(final)
        if info["mb"] <= max_mb:
            break
        vk = int(vk * max_mb / info["mb"] * 0.95)
        print(f"{info['mb']} MB > {max_mb} MB: re-encoding at {vk} kb/s")
    enc_s = round(time.time() - t0, 1)

    # 4) deliverables next to the video
    shutil.copyfile(voice, os.path.join(W.out, "voiceover.wav"))
    srt = os.path.join(W.vo, "captions.srt")
    if os.path.exists(srt):
        shutil.copyfile(srt, os.path.join(W.out, "captions.srt"))
    ff("-ss", c["poster_at"], "-i", final, "-frames:v", 1, os.path.join(W.out, "poster.png"))
    lufs, peak = measure(final)
    info = probe(final)
    report = {"video": final, "top": top, "avatar": avatar, "layout_total": total, "credits_s": cr_dur,
              "duration": info["dur"], "size": f"{info['w']}x{info['h']}", "fps": info["fps"], "mb": info["mb"],
              "lufs": lufs, "peak_dbfs": peak, "video_kbps_cap": vk, "encode_s": enc_s, "music_db": music_db,
              "captions_style": c["captions"],
              "caption_band_px": [cap_top, cap_bottom], "captions": len(caps), "mouth_y": c["mouth_y"]}
    problems = []
    if abs(info["dur"] - full) > 0.15:
        problems.append(f"duration {info['dur']:.2f} vs {full:.2f}")
    if info["mb"] > max_mb:
        problems.append(f"{info['mb']} MB > {max_mb} MB")
    if lufs is not None and abs(lufs - c["lufs"]) > 1.0:
        problems.append(f"loudness {lufs} LUFS (target {c['lufs']})")
    if peak is not None and peak > c["true_peak"] + 0.6:
        problems.append(f"peak {peak} dBFS")
    report["problems"] = problems
    save_json(os.path.join(R, "compose.json"), report)
    with open(os.path.join(W.out, "CREDITS.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(credits_md(W, plan, c))
    print(json.dumps(report, ensure_ascii=False, indent=1))
    print("COMPOSE", "OK" if not problems else "WITH PROBLEMS: " + "; ".join(problems))


def credits_md(W, plan, c):
    """CREDITS.md: every image with title / creator / licence / licence link / source, then voice, avatar, fonts."""
    cr = load_json(os.path.join(W.media, "credits.json"), []) or []
    out = ["# CREDITS", "", "## תמונות", ""]
    if cr:
        out += ["| קובץ | כותרת | יוצר | רישיון | קישור לרישיון | מקור | איפה בסרטון |", "|---|---|---|---|---|---|---|"]
        for x in cr:
            out.append(f"| {x.get('file')} | {x.get('title')} | {x.get('author')} | {x.get('license')} | "
                       f"{x.get('license_url') or '-'} | {x.get('source')} | {x.get('used_in') or '-'} |")
    else:
        out.append("אין תמונות חיצוניות.")
    av = plan.get("avatar") or {}
    out += ["", "## קריינות", "",
            "- Chatterbox Multilingual (`chatterbox-tts` 0.1.7) / Resemble AI / MIT - https://github.com/resemble-ai/chatterbox",
            "- הקול נוצר בבינה מלאכותית (שיבוט קול מהקלטת ייחוס). בקובץ נשאר ה-watermark של Resemble (PerTh), כפי שהספרייה מטמיעה אותו.",
            "- ניקוד: Phonikud (`phonikud-onnx`, Phonikud/phonikud-onnx) / תמלול לבדיקה: faster-whisper + ivrit-ai/whisper-large-v3-turbo-ct2",
            "", "## אווטאר", "",
            f"- {av.get('tool') or '-'}{(' / ' + av['license']) if av.get('license') else ''}",
            *([f"- {av['lipsync']['tool']} / {av['lipsync'].get('license', '')} (סנכרון שפתיים: רינדור מחדש של אזור הפה)"]
              if (av.get("lipsync") or {}).get("tool") else []),
            f"- {av.get('note') or 'הדמות המדברת נוצרה והונפשה בבינה מלאכותית.'}",
            "", "## גופנים", ""] + [f"- {x}" for x in font_credits(plan, c)]
    music = plan.get("music_bed") or {}
    if music.get("credit"):
        out += ["", "## מוזיקה", "", f"- {music['credit']}"]
    for sec, line in c.get("credits_extra") or []:
        out += ["", f"## {sec}", "", f"- {line}"]
    return "\n".join(out) + "\n"


def cmd_deliver(a):
    """Copy the deliverables of a work folder to the project's out/ (video, poster, srt, voiceover, the .md files)."""
    W = Work(a.work)
    dst = os.path.abspath(a.to)
    os.makedirs(dst, exist_ok=True)
    names = ["video.mp4", "poster.png", "captions.srt", "voiceover.wav", "CREDITS.md"]
    for n in names:
        src = os.path.join(W.out, n)
        if not os.path.exists(src):
            raise SystemExit(f"missing {src}: run compose final first")
        shutil.copyfile(src, os.path.join(dst, n))
    for n in ("VO-SCRIPT.md", "VO-REVIEW.md"):
        if os.path.exists(os.path.join(W.root, n)):
            shutil.copyfile(os.path.join(W.root, n), os.path.join(dst, n))
    qa = os.path.join(W.out, "qa")
    if os.path.isdir(qa):
        shutil.copytree(qa, os.path.join(dst, "qa"), dirs_exist_ok=True)
    for n in a.extra or []:
        shutil.copyfile(n, os.path.join(dst, os.path.basename(n)))
    print("delivered to", dst, "|", ", ".join(sorted(os.listdir(dst))))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    f = sp.add_parser("fonts")
    f.add_argument("work")
    f.add_argument("--weight", type=int, default=800)
    v = sp.add_parser("voice")
    v.add_argument("work")
    x = sp.add_parser("final")
    x.add_argument("work")
    x.add_argument("--top")
    x.add_argument("--avatar")
    x.add_argument("--no-credits", action="store_true")
    d = sp.add_parser("deliver")
    d.add_argument("work")
    d.add_argument("--to", required=True)
    d.add_argument("--extra", nargs="*", help="more files to copy (STYLE.md, PLAN.md ...)")
    a = ap.parse_args()
    {"fonts": cmd_fonts, "voice": cmd_voice, "final": cmd_final, "deliver": cmd_deliver}[a.cmd](a)
