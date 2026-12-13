r"""Lip-sync benchmark for one talking-head clip: sync, visemes, mouth image quality, contact sheet.

Any python works (re-launches itself in envs/syncnet). Nothing here listens to audio: every number is measured.

  # once per voice: word timings (ASR json from tools/asr_words.py) + Phonikud vowelization -> words json
  python -I tools/lipsync_eval.py words --asr src/voice_master.asr.json --out src/voice_master.words.json

  # one clip (t0 = where the clip starts in the voice the words json belongs to)
  python -I tools/lipsync_eval.py eval --clip out.mp4 --name latentsync15 --outdir avatar-test/lipsync/latentsync15 \
      --words src/voice_master.words.json --t0 12.5 [--baseline-dir avatar-test/lipsync/joyvasa_base] \
      [--same-motion] [--run-json run.json]

  # table + side-by-side mouth sheet of several evaluated dirs (first = baseline)
  python -I tools/lipsync_eval.py compare --out avatar-test/lipsync/COMPARE dirA dirB ...

eval writes <outdir>/metrics.json, <outdir>/mouth_sheet.jpg, sync.json, lip_bench.json (+ lip_bench/<name>/qa.json).
  sync      tools/sync_metric.py: SyncNet LSE-D / LSE-C (best offset), AV offset, LSE-C/LSE-D at offset 0
  lip_bench tools/lip_bench.py: 68-pt landmark mouth opening vs voice RMS (speech-only r, best lag)
  viseme    (opening = lip_bench inner-lip distance / inter-ocular distance, every frame)
            bilabial: words whose first consonant (after an optional one-letter prefix) is m / b / p
                      (Phonikud: mem, bet with dagesh, pe with dagesh) and that follow speech without a pause
                      (gap < 0.12 s, so a closed mouth cannot come from a pause). Measure = minimum opening in
                      [onset-0.06, onset+0.12] s (+0.10 s more when the bilabial follows a prefix).
                      control = the same window on words with no m/b/p/v/f in their first two consonants.
                      bilabial_auc = P(min opening at a bilabial < at a control word): 0.5 = no viseme
                      information, 1.0 = every bilabial closes more than every control.
                      bilabial_closed_rate = share of bilabials whose min opening < 25 % of the clip's own p90
                      opening while talking (control_closed_rate = same for control words; scale-free).
                      pixel_gap_*: a colour-based lip-gap measure calibrated on the JoyVASA mouth only (it reads
                      LatentSync's paler mouth interior as closed), kept for reference, not used in the table.
            open vowel: words whose first vowel is /a/ vs words whose first vowel is /i/ or /u/ (first consonant
                      not m/b/p): peak opening in [onset+0.03, min(end, onset+0.30)].
                      open_auc = P(peak opening at /a/ > at /i/,/u/).
            The windows are wider than the ASR word-timing error (~+-40 ms); small word counts make both AUCs
            noisy (n is reported).
  quality   mouth ROI from the SyncNet face track (centre +0.45 box-half below the box centre, 1.1 x 0.62
            box-halves), resampled to 192x108 gray:
              sharpness = mean variance of the Laplacian (higher = crisper)
              flicker   = mean |I(t) - (I(t-1)+I(t+1))/2| (second temporal difference: jitter/flicker, linear
                          motion cancels), 0-255 units
              upper_face_psnr / mouth_psnr vs the baseline clip (only with --same-motion: same head motion, so a
                          mouth-only pass should leave the upper face untouched)
            ratios vs the baseline dir are added when --baseline-dir is given.
  sheet     mouth crops (1.6 x 1.0 box-halves, native pixels) at fixed times: bilabial onsets and /a/ peaks.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lipsync_common import ROOT, log, relaunch_in_venv, video_info  # noqa: E402

VENV_PY = Path(os.environ.get("SYNCNET_PY", ROOT / "envs" / "syncnet" / "Scripts" / "python.exe"))
NIKUD_PY = ROOT / "envs" / "nikud" / "Scripts" / "python.exe"
TOOLS = ROOT / "tools"
TAG = "lipsync_eval"

# ------------------------------------------------------------------------------------------- Hebrew phones
DAGESH, SHVA = "ּ", "ְ"
V_A = {"ַ", "ָ", "ֲ"}          # patah, kamatz, hataf patah
V_E = {"ֵ", "ֶ", "ֱ"}          # tsere, segol, hataf segol
V_I = {"ִ"}                              # hiriq
V_O = {"ֹ", "ֺ", "ֳ"}          # holam, holam haser, hataf kamatz
V_U = {"ֻ"}                              # kubutz
PREFIX = set("והלשכבמ")


def letters(word):
    """[(letter, marks)] for a vocalized Hebrew word (accents and '|' dropped)."""
    out = []
    for ch in word:
        if "א" <= ch <= "ת":
            out.append([ch, set()])
        elif out and unicodedata.category(ch) == "Mn":
            out[-1][1].add(ch)
    return [(c, m) for c, m in out]


def phone_class(c, m):
    """'bilabial' (m, b, p), 'labiodental' (v, f), 'vowel' (shuruk / holam male as a vowel letter) or 'other'."""
    if c == "מ" or c == "ם":
        return "bilabial"
    if c in "בפ":
        return "bilabial" if DAGESH in m else "labiodental"
    if c in "ףפ":
        return "labiodental"
    if c == "ו":
        if DAGESH in m and not (m & (V_A | V_E | V_I | V_O | V_U | {SHVA})):
            return "vowel"  # shuruk
        if "ֹ" in m:
            return "vowel"  # holam male
        return "labiodental"  # consonant vav = /v/
    return "other"


def first_vowel(ls):
    for c, m in ls:
        if c == "ו" and DAGESH in m and not (m & (V_A | V_E | V_I | V_O | V_U)):
            return "u"
        for name, s in (("a", V_A), ("e", V_E), ("i", V_I), ("o", V_O), ("u", V_U)):
            if m & s:
                return name
    return None


def classify(word_vowelized):
    ls = letters(word_vowelized)
    if not ls:
        return {"cat": "none"}
    cls = [phone_class(c, m) for c, m in ls]
    cons = [(i, k) for i, k in enumerate(cls) if k != "vowel"]
    info = {"first_vowel": first_vowel(ls), "first_cons": cons[0][1] if cons else None}
    if cls[0] == "bilabial":
        info["cat"] = "bilabial"
        info["delay"] = 0.0
    elif cls[0] == "vowel" and cons and cons[0][1] == "bilabial" and cons[0][0] == 1:
        info["cat"] = "bilabial"
        info["delay"] = 0.08  # shuruk prefix "u-" before the closure
    elif ls[0][0] in PREFIX and len(cons) > 1 and cons[1][1] == "bilabial" and cons[1][0] <= 2:
        info["cat"] = "bilabial"
        info["delay"] = 0.10  # one prefix syllable before the closure
    elif not any(k in ("bilabial", "labiodental") for _, k in cons[:2]) and cls[0] != "vowel":
        info["cat"] = "control"
    else:
        info["cat"] = "other"
    return info


def cmd_words(a):
    asr = json.loads(Path(a.asr).read_text(encoding="utf-8"))
    words = asr["words"]
    text = " ".join(w["text"] for w in words)
    r = subprocess.run([str(NIKUD_PY), "-I", str(TOOLS / "nikud.py"), "text", text], capture_output=True,
                       text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    raw = next((l[6:].strip() for l in r.stdout.splitlines() if l.startswith("raw:")), None)
    if raw is None:
        sys.exit(f"nikud failed:\n{r.stdout}\n{r.stderr[-2000:]}")
    voc = raw.split()
    if len(voc) != len(words):
        log(TAG, f"warning: {len(voc)} vocalized tokens for {len(words)} ASR words; aligning by position")
    out = []
    for i, w in enumerate(words):
        v = voc[i] if i < len(voc) else ""
        out.append({"text": w["text"], "voc": v, "start": w["start"], "end": w["end"], **classify(v)})
    for i, w in enumerate(out):
        w["after_speech"] = i > 0 and (w["start"] - out[i - 1]["end"]) < 0.12
    Path(a.out).write_text(json.dumps({"source": str(a.asr), "words": out}, ensure_ascii=False, indent=1),
                           encoding="utf-8")
    n = {k: sum(1 for w in out if w["cat"] == k) for k in ("bilabial", "control", "other")}
    log(TAG, f"{len(out)} words -> {a.out} | {n}")


# ------------------------------------------------------------------------------------------- helpers
def run(cmd, log_path=None):
    t = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    if log_path:
        Path(log_path).write_text(r.stdout + "\n--- stderr ---\n" + r.stderr, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[:3]} failed ({r.returncode}):\n{r.stderr[-3000:]}")
    return r, time.time() - t


def auc(pos, neg):
    """P(pos > neg) with ties = 0.5."""
    if not pos or not neg:
        return None
    s = 0.0
    for p in pos:
        for q in neg:
            s += 1.0 if p > q else 0.5 if p == q else 0.0
    return round(s / (len(pos) * len(neg)), 3)


def viseme(qa, words, t0, dur, aperture=None):
    import numpy as np
    pf = qa["per_frame"]
    fps = qa["summary"]["fps"]
    op = np.array([np.nan if v is None else v for v in pf["inner"]], np.float64)
    gap = np.array(aperture if aperture is not None else [np.nan] * len(op), np.float64)
    n = len(op)

    def win(a_, b_, fn, sig=None):
        sig = op if sig is None else sig
        i0, i1 = max(0, int(np.floor(a_ * fps))), min(len(sig), int(np.ceil(b_ * fps)) + 1)
        seg = sig[i0:i1]
        seg = seg[~np.isnan(seg)]
        return float(fn(seg)) if len(seg) else None

    bil, ctl, va, viu, rows = [], [], [], [], []
    gbil, gctl = [], []
    for w in words:
        s, e = w["start"] - t0, w["end"] - t0
        if s < 0.1 or s > dur - 0.3:
            continue
        if w["cat"] in ("bilabial", "control") and w.get("after_speech"):
            d = w.get("delay", 0.0) if w["cat"] == "bilabial" else 0.0
            v = win(s - 0.06 + d, s + 0.12 + d, np.min)
            g = win(s - 0.06 + d, s + 0.12 + d, np.min, gap)
            if v is not None:
                (bil if w["cat"] == "bilabial" else ctl).append(v)
                if g is not None:
                    (gbil if w["cat"] == "bilabial" else gctl).append(g)
                rows.append({"t": round(s, 2), "word": w["text"], "cat": w["cat"], "min_open": round(v, 4),
                             "min_gap": None if g is None else round(g, 4)})
        if w.get("first_cons") != "bilabial" and w.get("first_vowel") in ("a", "i", "u"):
            v = win(s + 0.03, min(e, s + 0.30), np.max)
            if v is not None:
                (va if w["first_vowel"] == "a" else viu).append(v)
                rows.append({"t": round(s, 2), "word": w["text"], "cat": "vowel_" + w["first_vowel"],
                             "max_open": round(v, 4)})
    sp = np.array(pf["rms"])
    speech = 20 * np.log10(np.maximum(sp, 1e-5) / max(sp.max(), 1e-5)) > -30
    med = float(np.nanmedian(op[speech])) if speech.any() else float("nan")
    p90 = float(np.nanpercentile(op[speech], 90)) if speech.any() else float("nan")
    thr = CLOSED_FRAC * p90  # "closed" relative to the clip's own open range (scale-free across models)
    neg_bil = [-x for x in bil]
    neg_ctl = [-x for x in ctl]
    return {
        "bilabial_auc": auc(neg_bil, neg_ctl), "n_bilabial": len(bil), "n_control": len(ctl),
        "bilabial_min_open_median": round(float(np.median(bil)), 4) if bil else None,
        "control_min_open_median": round(float(np.median(ctl)), 4) if ctl else None,
        "bilabial_closure_ratio": round(float(np.median(bil)) / med, 3) if bil and med > 0 else None,
        "bilabial_closed_rate": round(float(np.mean(np.array(bil) < thr)), 3) if bil else None,
        "control_closed_rate": round(float(np.mean(np.array(ctl) < thr)), 3) if ctl else None,
        "closed_threshold": round(thr, 4),
        "pixel_gap_closed_rate_bilabial": round(float(np.mean(np.array(gbil) < GAP_CLOSED)), 3) if gbil else None,
        "pixel_gap_closed_rate_control": round(float(np.mean(np.array(gctl) < GAP_CLOSED)), 3) if gctl else None,
        "open_auc": auc(va, viu), "n_open_a": len(va), "n_close_iu": len(viu),
        "a_peak_open_median": round(float(np.median(va)), 4) if va else None,
        "iu_peak_open_median": round(float(np.median(viu)), 4) if viu else None,
        "speech_open_median": round(med, 4), "rows": rows,
    }


def roi_boxes(track, fps, n, kind):
    """Per-frame ROI (x0, y0, x1, y1) in source px from the 25 fps SyncNet track."""
    import numpy as np
    tt = np.arange(len(track["x"])) / track["fps"]
    t = np.arange(n) / fps
    x, y, s = (np.interp(t, tt, np.array(track[k])) for k in ("x", "y", "s"))
    if kind == "mouth":
        cx, cy, hw, hh = x, y + 0.45 * s, 0.55 * s, 0.31 * s
    elif kind == "sheet":
        cx, cy, hw, hh = x, y + 0.45 * s, 0.80 * s, 0.50 * s
    else:  # upper face: eyes + brows, untouched by a mouth-only pass
        cx, cy, hw, hh = x, y - 0.35 * s, 0.75 * s, 0.35 * s
    return np.stack([cx - hw, cy - hh, cx + hw, cy + hh], 1)


def frames_iter(video, w, h):
    import numpy as np
    pr = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(video), "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                          stdout=subprocess.PIPE)
    nbytes = w * h * 3
    while True:
        b = pr.stdout.read(nbytes)
        if len(b) < nbytes:
            break
        yield np.frombuffer(b, np.uint8).reshape(h, w, 3)
    pr.wait()


def crop(fr, box, size):
    import cv2
    import numpy as np
    x0, y0, x1, y1 = box
    sx, sy = size[0] / (x1 - x0), size[1] / (y1 - y0)
    M = np.array([[sx, 0, -x0 * sx], [0, sy, -y0 * sy]], np.float32)
    return cv2.warpAffine(fr, M, size, flags=cv2.INTER_AREA if sx < 1 else cv2.INTER_LINEAR,
                          borderMode=cv2.BORDER_REPLICATE)


def quality(clip, track, sheet_times, base_clip=None):
    """Sharpness / flicker in the mouth ROI; PSNR vs the baseline (same frame grid); mouth crops for the sheet."""
    import cv2
    import numpy as np
    vi = video_info(clip)
    n, fps = vi["frames"], vi["fps"]
    mb, ub, sb = (roi_boxes(track, fps, n, k) for k in ("mouth", "upper", "sheet"))
    sheet_idx = {min(n - 1, int(round(t * fps))): t for t in sheet_times}
    gray, lap, sheet, aperture = [], [], {}, []
    tt = np.arange(len(track["x"])) / track["fps"]
    track_xys = [np.interp(np.arange(n) / fps, tt, np.array(track[k])) for k in ("x", "y", "s")]
    psnr_m, psnr_u = [], []
    base = frames_iter(base_clip, vi["w"], vi["h"]) if base_clip else None
    for i, fr in enumerate(frames_iter(clip, vi["w"], vi["h"])):
        if i >= n:
            break
        g = cv2.cvtColor(crop(fr, mb[i], (192, 108)), cv2.COLOR_BGR2GRAY).astype(np.float32)
        gray.append(g)
        lap.append(float(cv2.Laplacian(g, cv2.CV_32F).var()))
        aperture.append(lip_gap(fr, track_xys[0][i], track_xys[1][i], track_xys[2][i]))
        if i in sheet_idx:
            sheet[i] = crop(fr, sb[i], (int(round(sb[i][2] - sb[i][0])), int(round(sb[i][3] - sb[i][1]))))
        if base is not None:
            bf = next(base, None)
            if bf is not None:
                for box, acc in ((mb[i], psnr_m), (ub[i], psnr_u)):
                    a_ = crop(fr, box, (192, 108)).astype(np.float32)
                    b_ = crop(bf, box, (192, 108)).astype(np.float32)
                    mse = float(((a_ - b_) ** 2).mean())
                    acc.append(99.0 if mse < 1e-6 else 10 * np.log10(255 ** 2 / mse))
    G = np.stack(gray)
    d2 = np.abs(G[1:-1] - 0.5 * (G[:-2] + G[2:])).mean((1, 2))
    d1 = np.abs(G[1:] - G[:-1]).mean((1, 2))
    q = {"mouth_sharpness": round(float(np.mean(lap)), 2), "mouth_flicker": round(float(d2.mean()), 3),
         "mouth_flicker_p95": round(float(np.percentile(d2, 95)), 3), "mouth_motion": round(float(d1.mean()), 3),
         "frames": len(gray)}
    q["aperture"] = [round(float(v), 4) for v in aperture]
    if psnr_m:
        q["mouth_psnr_vs_baseline"] = round(float(np.mean(psnr_m)), 2)
        q["upper_face_psnr_vs_baseline"] = round(float(np.mean(psnr_u)), 2)
    return q, sheet


def lip_gap(fr, x, y, bs):
    """Pixel 'mouth gap': share of dark-red (cavity) pixels in the central band between the lips.
    Calibrated on the JoyVASA avatar: closed lips (silence) ~0.06, open speech frames p10 ~0.13, so < 0.10 = closed.
    Colour-based, so a model that paints a very different mouth interior can shift it: check the sheets."""
    import cv2
    cx, cy = x, y + 0.45 * bs
    c = crop(fr, (cx - 0.38 * bs, cy - 0.16 * bs, cx + 0.38 * bs, cy + 0.16 * bs), (152, 64))[19:54, 23:129]
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[..., 0].astype(int), hsv[..., 1].astype(int), hsv[..., 2].astype(int)
    return float(((V < 75) & (S > 60) & ((H < 6) | (H > 168))).mean())


GAP_CLOSED = 0.10
CLOSED_FRAC = 0.25  # bilabial "closed": min inner-lip opening < 25 % of the clip's p90 opening while talking


def make_sheet(sheet, times, labels, path, title):
    from PIL import Image, ImageDraw
    import numpy as np
    keys = sorted(sheet)
    if not keys:
        return
    h = 220
    ims = []
    for k in keys:
        im = Image.fromarray(sheet[k][:, :, ::-1].copy())
        im = im.resize((int(im.width * h / im.height), h), Image.LANCZOS)
        ims.append((k, im))
    cols = 6
    cw = max(im.width for _, im in ims)
    rows = (len(ims) + cols - 1) // cols
    S = Image.new("RGB", (cols * cw, rows * (h + 20) + 26), (20, 20, 20))
    d = ImageDraw.Draw(S)
    d.text((6, 6), title, fill=(255, 220, 120))
    for j, (k, im) in enumerate(ims):
        x, y = (j % cols) * cw, 26 + (j // cols) * (h + 20)
        S.paste(im, (x, y + 20))
        t = sheet_times_lookup(times, k)
        d.text((x + 4, y + 4), f"{t:6.2f}s {labels.get(round(t, 3), '')}", fill=(230, 230, 230))
    S.save(path, quality=92)


def sheet_times_lookup(times, k):
    return times[k]


def pick_sheet_times(words, t0, dur):
    """6 bilabial onsets (closure expected) + 6 /a/ words (open mouth expected), fixed per voice segment."""
    bil = [w for w in words if w["cat"] == "bilabial" and 0.2 < w["start"] - t0 < dur - 0.3]
    va = [w for w in words if w.get("first_vowel") == "a" and w.get("first_cons") != "bilabial"
          and 0.2 < w["start"] - t0 < dur - 0.3]

    def spread(lst, k):
        if len(lst) <= k:
            return lst
        return [lst[int(round(i * (len(lst) - 1) / (k - 1)))] for i in range(k)]
    out = {}
    for w in spread(bil, 6):
        out[round(w["start"] - t0 + 0.03 + w.get("delay", 0.0), 3)] = "B:" + w["voc"][:0] + "bilabial"
    for w in spread(va, 6):
        out[round(w["start"] - t0 + 0.12, 3)] = "A:open"
    return dict(sorted(out.items()))


# ------------------------------------------------------------------------------------------- eval
def cmd_eval(a):
    od = Path(a.outdir)
    od.mkdir(parents=True, exist_ok=True)
    words = json.loads(Path(a.words).read_text(encoding="utf-8"))["words"] if a.words else []
    vi = video_info(a.clip)
    res = {"name": a.name, "clip": str(Path(a.clip).resolve()), "video": vi}
    if a.run_json and Path(a.run_json).exists():
        res["run"] = json.loads(Path(a.run_json).read_text(encoding="utf-8"))
    # 1) SyncNet
    sj = od / "sync.json"
    if not (a.reuse and sj.exists()):
        cmd = [sys.executable, "-I", str(TOOLS / "sync_metric.py"), "--video", a.clip, "--out", str(sj)]
        if a.audio:
            cmd += ["--audio", a.audio]
        run(cmd, od / "sync.log")
    s = json.loads(sj.read_text(encoding="utf-8"))
    res["sync"] = {k: s[k] for k in ("lse_d", "lse_c", "offset", "lse_d_at0", "lse_c_at0", "face_detect_rate")}
    # 2) lip_bench (68-pt landmarks)
    lb = od / "lip_bench.json"
    if not (a.reuse and lb.exists()):
        run([sys.executable, "-I", str(TOOLS / "lip_bench.py"), "--out", str(lb), "--qa-root", str(od / "lip_bench"),
             f"{a.name}={a.clip}"], od / "lip_bench.log")
    lbj = json.loads(lb.read_text(encoding="utf-8")).get(a.name)
    if not lbj:
        raise RuntimeError("lip_bench produced no result (see lip_bench.log)")
    res["lip_bench"] = {k: lbj[k] for k in ("r_speech_best", "lag_speech", "r_speech_lag0", "r_all_best", "lag_all",
                                            "open_speech_mean", "open_speech_p90", "open_silence_mean",
                                            "face_frames")}
    qa = json.loads((od / "lip_bench" / a.name / "qa.json").read_text(encoding="utf-8"))
    # 4) quality + sheet
    track = s["track"]
    if a.track_from:
        track = json.loads(Path(a.track_from).read_text(encoding="utf-8"))["track"]
    times = pick_sheet_times(words, a.t0, vi["duration"]) if words else {}
    base_clip = None
    if a.baseline_dir and a.same_motion:
        bm = json.loads((Path(a.baseline_dir) / "metrics.json").read_text(encoding="utf-8"))
        base_clip = bm["clip"]
    q, sheet = quality(a.clip, track, list(times), base_clip)
    aperture = q.pop("aperture")
    res["quality"] = q
    # 3) visemes
    if words:
        res["viseme"] = viseme(qa, words, a.t0, vi["duration"], aperture)
    (od / "per_frame.json").write_text(json.dumps({"fps": vi["fps"], "lip_gap": aperture}), encoding="utf-8")
    idx_t = {}
    for t in times:
        idx_t[min(vi["frames"] - 1, int(round(t * vi["fps"])))] = t
    make_sheet(sheet, idx_t, times, od / "mouth_sheet.jpg",
               f"{a.name}: mouth crops at bilabial onsets (B, should be closed) and /a/ words (A, should be open)")
    np_save = {k: v for k, v in sheet.items()}
    import numpy as np
    np.savez_compressed(od / "mouth_crops.npz", **{f"f{k:05d}": v for k, v in np_save.items()},
                        times=np.array([idx_t[k] for k in sorted(np_save)]))
    if a.baseline_dir:
        bm = json.loads((Path(a.baseline_dir) / "metrics.json").read_text(encoding="utf-8"))
        bq = bm["quality"]
        res["vs_baseline"] = {"baseline": bm["name"],
                              "sharpness_ratio": round(q["mouth_sharpness"] / bq["mouth_sharpness"], 3),
                              "flicker_ratio": round(q["mouth_flicker"] / bq["mouth_flicker"], 3)}
    (od / "metrics.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    v = res.get("viseme", {})
    log(TAG, f"{a.name}: LSE-C {res['sync']['lse_c']:.2f} LSE-D {res['sync']['lse_d']:.2f} off {res['sync']['offset']:+d} "
             f"(@0: C {res['sync']['lse_c_at0']:.2f}) | speech r {res['lip_bench']['r_speech_best']:+.2f} "
             f"lag {res['lip_bench']['lag_speech']:+d} | bilabial AUC {v.get('bilabial_auc')} (n {v.get('n_bilabial')}) "
             f"closed {v.get('bilabial_closed_rate')} vs ctl {v.get('control_closed_rate')} "
             f"open AUC {v.get('open_auc')} | sharp {q['mouth_sharpness']:.0f} flicker {q['mouth_flicker']:.2f}"
             + (f" | vs base sharp x{res['vs_baseline']['sharpness_ratio']} flicker x{res['vs_baseline']['flicker_ratio']}"
                if "vs_baseline" in res else ""))


# ------------------------------------------------------------------------------------------- compare
def cmd_compare(a):
    from PIL import Image, ImageDraw
    import numpy as np
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ms = [json.loads((Path(d) / "metrics.json").read_text(encoding="utf-8")) for d in a.dirs]
    base = ms[0]
    rows = []
    for m in ms:
        r = m.get("run", {})
        q, bq = m["quality"], base["quality"]
        rows.append({
            "name": m["name"], "lse_c": m["sync"]["lse_c"], "lse_d": m["sync"]["lse_d"], "offset": m["sync"]["offset"],
            "lse_c_at0": m["sync"]["lse_c_at0"], "lse_d_at0": m["sync"]["lse_d_at0"],
            "r_speech": m["lip_bench"]["r_speech_best"], "lag": m["lip_bench"]["lag_speech"],
            "r_speech_lag0": m["lip_bench"]["r_speech_lag0"],
            "open_speech": m["lip_bench"]["open_speech_mean"],
            "bilabial_auc": m.get("viseme", {}).get("bilabial_auc"), "open_auc": m.get("viseme", {}).get("open_auc"),
            "bil_closure": m.get("viseme", {}).get("bilabial_closure_ratio"),
            "bil_closed": m.get("viseme", {}).get("bilabial_closed_rate"),
            "ctl_closed": m.get("viseme", {}).get("control_closed_rate"),
            "sharp_x": round(q["mouth_sharpness"] / bq["mouth_sharpness"], 2),
            "flicker_x": round(q["mouth_flicker"] / bq["mouth_flicker"], 2),
            "upper_psnr": q.get("upper_face_psnr_vs_baseline"),
            "vram_gb": r.get("vram_peak_gb"), "s_per_s": r.get("s_per_s"), "licence": r.get("licence", ""),
        })
    (out / "compare.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    hdr = ["name", "lse_c", "lse_d", "offset", "lse_c_at0", "r_speech", "lag", "bilabial_auc", "bil_closed",
           "ctl_closed", "open_auc", "sharp_x", "flicker_x", "upper_psnr", "vram_gb", "s_per_s", "licence"]
    md = ["| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)]
    for r in rows:
        md.append("| " + " | ".join("" if r[h] is None else str(r[h]) for h in hdr) + " |")
    (out / "compare.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    # side-by-side mouth sheet: one row per model, same times
    crops = []
    for d in a.dirs:
        z = np.load(Path(d) / "mouth_crops.npz")
        keys = sorted(k for k in z.files if k.startswith("f"))
        crops.append(([z[k] for k in keys], list(z["times"])))
    h = 150
    ncol = max(len(c[0]) for c in crops)
    cw = int(h * 1.6)
    S = Image.new("RGB", (160 + ncol * cw, len(crops) * (h + 4) + 24), (18, 18, 18))
    d = ImageDraw.Draw(S)
    for j, t in enumerate(crops[0][1]):
        d.text((160 + j * cw + 4, 6), f"{t:.2f}s", fill=(255, 220, 120))
    for i, (ims, _) in enumerate(crops):
        y = 24 + i * (h + 4)
        d.text((6, y + h // 2), ms[i]["name"][:22], fill=(230, 230, 230))
        for j, im in enumerate(ims):
            p = Image.fromarray(im[:, :, ::-1].copy()).resize((cw, h), Image.LANCZOS)
            S.paste(p, (160 + j * cw, y))
    S.save(out / "compare_mouths.jpg", quality=92)
    log(TAG, f"wrote {out / 'compare.md'} and {out / 'compare_mouths.jpg'}")


def main():
    relaunch_in_venv(VENV_PY, __file__)
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    w = sp.add_parser("words")
    w.add_argument("--asr", required=True)
    w.add_argument("--out", required=True)
    e = sp.add_parser("eval")
    e.add_argument("--clip", required=True)
    e.add_argument("--name", required=True)
    e.add_argument("--outdir", required=True)
    e.add_argument("--audio")
    e.add_argument("--words")
    e.add_argument("--t0", type=float, default=0.0)
    e.add_argument("--baseline-dir")
    e.add_argument("--same-motion", action="store_true")
    e.add_argument("--track-from", help="sync.json whose face track defines the ROIs (e.g. the baseline's)")
    e.add_argument("--run-json")
    e.add_argument("--reuse", action="store_true")
    c = sp.add_parser("compare")
    c.add_argument("--out", required=True)
    c.add_argument("dirs", nargs="+")
    a = p.parse_args()
    {"words": cmd_words, "eval": cmd_eval, "compare": cmd_compare}[a.cmd](a)


if __name__ == "__main__":
    main()
