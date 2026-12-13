"""Audio-driven talking avatar with SadTalker (OpenTalker/SadTalker, 512 model, full-image paste-back).

Turns a still image + any length of speech audio into an H.264 mp4 at the image's size (1080x960 for the
avatar), 30 fps, yuv420p, with the original audio muxed in. SadTalker renders the face crop at 25 fps;
this script resamples to 30 fps without changing duration or sync.

Usage (any Python works: if it is not the SadTalker venv, the script re-launches itself in it):

  python tools/avatar_sadtalker.py --image avatar-test/avatar_input_1080x960.png \
      --audio vo/full_take.wav --out out/avatar_sadtalker.mp4 [options]

Options (defaults are the settings chosen in avatar-test/sadtalker/REPORT.md):
  --enhancer none|gfpgan    GFPGAN v1.4 face restoration (default none: it pushes the cartoon toward a
                            photo-real face; see the report)
  --pose still|0..45        still = keep the source head pose, only expression and blinks animate (default;
                            needed for a clean full-image paste-back). A number = SadTalker pose_style with
                            head motion inside the face box.
  --expression-scale F      scale the audio-driven expression coefficients (default 1.4: at 1.0 the lips
                            barely part during speech on this caricature; 1.4 opens them visibly, still closed in pauses)
  --preprocess full|extfull SadTalker paste-back mode (default full)
  --batch-size N            face-render batch size (default 2)
  --fps 30                  output frame rate
  --interp dup|blend|mci    25->30 fps method: dup = ffmpeg fps filter, repeats every 5th frame (default);
                            blend/mci = ffmpeg minterpolate
  --size WxH                output size (default: the input image size, rounded down to even)
  --crf 16                  x264 quality of the final file
  --qa-dir DIR              also write frames_strip.jpg, mouth_strip.jpg, lipsync_plot.png and qa.json
                            (mouth opening from landmarks vs. audio RMS, Pearson r) into DIR
  --qa-only                 skip rendering; run the QA on an existing --out file (needs --qa-dir)
  --keep-temp               keep the work folder (SadTalker raw 25 fps output, 16 kHz wav)

Speed / memory measured on the RTX 5070 Ti (16 GB), defaults, no enhancer:
  10 s audio:  81 s total on an idle machine (face render 5.2 fps on the GPU, seamlessClone paste-back on the CPU);
               120-290 s while other jobs loaded the GPU/CPU.
  50 s audio: 498 s SadTalker under contention (render 381 s, paste 93 s) + encode; peak VRAM 5.4 GB allocated /
               8.1 GB reserved (flat: rendered frames are moved to RAM), peak RAM 11.3 GB.
  Budget ~8-10 s of compute per second of audio for the 45-60 s takes. --interp mci adds ~4.4 s per second
  of audio (CPU), so the default stays dup.
If CUDA runs out of memory (another model on the GPU), the render is retried up to 3 times, 60 s apart.

Paths: SadTalker code in avatar/tools/SadTalker (weights in its checkpoints/ and gfpgan/weights/),
venv in envs/avatar-sadtalker. Override with the SADTALKER_DIR / SADTALKER_PY environment variables.
"""
import argparse
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # .../free-avatar-test
SADTALKER_DIR = Path(os.environ.get("SADTALKER_DIR", ROOT / "avatar" / "tools" / "SadTalker")).resolve()
VENV_PY = Path(os.environ.get("SADTALKER_PY", ROOT / "envs" / "avatar-sadtalker" / "Scripts" / "python.exe"))


# ----------------------------------------------------------------------------------------------- helpers
def sh(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"command failed ({r.returncode}): {' '.join(map(str, cmd))}\n{r.stderr[-2000:]}")
    return r.stdout


def ffprobe_json(path):
    return json.loads(sh(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                          str(path)]))


def media_duration(path):
    return float(ffprobe_json(path)["format"]["duration"])


def video_info(path):
    info = ffprobe_json(path)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    num, den = v["r_frame_rate"].split("/")
    return {"w": int(v["width"]), "h": int(v["height"]), "fps": float(num) / float(den),
            "nb_frames": int(v.get("nb_frames", 0) or 0), "duration": float(info["format"]["duration"])}


def peak_ram_mb():
    """Peak working set of this process (Windows), or max RSS elsewhere."""
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        k32 = ctypes.WinDLL("kernel32")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        if k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.PeakWorkingSetSize / 2**20)
    except Exception:
        pass
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    except Exception:
        return None


class GpuSampler:
    """Polls nvidia-smi for total used GPU memory (all processes; per-process numbers are not
    available under Windows WDDM). peak - baseline ~= this run's footprint incl. CUDA context."""

    def __init__(self, period=0.5):
        self.period, self.samples, self._stop = period, [], threading.Event()
        self.baseline = self._read()
        self._t = threading.Thread(target=self._loop, daemon=True)

    @staticmethod
    def _read():
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10).stdout
            return int(out.strip().splitlines()[0])
        except Exception:
            return None

    def _loop(self):
        while not self._stop.is_set():
            v = self._read()
            if v is not None:
                self.samples.append(v)
            self._stop.wait(self.period)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self._t.join(timeout=5)

    @property
    def peak(self):
        return max(self.samples) if self.samples else None


def ensure_sadtalker_imports():
    os.chdir(SADTALKER_DIR)  # SadTalker loads ./checkpoints and gfpgan/weights relative to the cwd
    if str(SADTALKER_DIR) not in sys.path:
        sys.path.insert(0, str(SADTALKER_DIR))


STAGES = {}


def instrument_sadtalker():
    """Wrap SadTalker's stages with wall-clock timers (no behaviour change)."""
    import functools
    import src.facerender.animate as anim
    import src.test_audio2coeff as a2c
    import src.utils.preprocess as prep

    def timed(name, fn):
        if getattr(fn, "_timed", False):
            return fn

        @functools.wraps(fn)
        def w(*args, **kw):
            t = time.time()
            try:
                return fn(*args, **kw)
            finally:
                STAGES[name] = round(STAGES.get(name, 0.0) + time.time() - t, 2)
        w._timed = True
        return w

    prep.CropAndExtract.__init__ = timed("load_preprocess_models", prep.CropAndExtract.__init__)
    prep.CropAndExtract.generate = timed("face_detect_3dmm", prep.CropAndExtract.generate)
    a2c.Audio2Coeff.__init__ = timed("load_audio2coeff", a2c.Audio2Coeff.__init__)
    a2c.Audio2Coeff.generate = timed("audio2coeff", a2c.Audio2Coeff.generate)
    anim.AnimateFromCoeff.__init__ = timed("load_renderer", anim.AnimateFromCoeff.__init__)
    anim.AnimateFromCoeff.generate = timed("animate_total", anim.AnimateFromCoeff.generate)
    anim.make_animation = timed("face_render_gpu", anim.make_animation)
    anim.paste_pic = timed("paste_back_seamlessclone", anim.paste_pic)


# ----------------------------------------------------------------------------------------------- render
def run_sadtalker(image_png, wav16, result_dir, a):
    import torch

    ensure_sadtalker_imports()
    instrument_sadtalker()
    # note: torch.backends.cudnn.benchmark=True was tried; it doubled peak VRAM (5.3 -> 11 GB) and made the
    # 512 renderer slower on a 16 GB card shared with other models, so it stays off.
    argv = [str(SADTALKER_DIR / "inference.py"),
            "--driven_audio", str(wav16), "--source_image", str(image_png), "--result_dir", str(result_dir),
            "--checkpoint_dir", str(SADTALKER_DIR / "checkpoints"),
            "--preprocess", a.preprocess, "--size", "512", "--batch_size", str(a.batch_size),
            "--expression_scale", str(a.expression_scale)]
    if a.pose == "still":
        argv.append("--still")
    else:
        argv += ["--pose_style", str(int(a.pose))]
    if a.enhancer != "none":
        argv += ["--enhancer", a.enhancer]

    last_err = None
    for attempt in range(1, 4):
        old = sys.argv
        sys.argv = argv
        try:
            runpy.run_path(argv[0], run_name="__main__")
            last_err = None
            break
        except torch.cuda.OutOfMemoryError as e:  # another model may hold the GPU for a while
            last_err = e
            print(f"[avatar_sadtalker] CUDA OOM (attempt {attempt}/3); retrying in 60 s", flush=True)
            torch.cuda.empty_cache()
            time.sleep(60)
        finally:
            sys.argv = old
    if last_err is not None:
        raise last_err
    vids = sorted(Path(result_dir).glob("*.mp4"), key=lambda p: p.stat().st_mtime)
    if not vids:
        raise RuntimeError("SadTalker produced no video (face not detected in the image?)")
    return vids[-1]


def encode_final(raw_mp4, audio, out, dur, w, h, a):
    vf = []
    ri = video_info(raw_mp4)
    if (ri["w"], ri["h"]) != (w, h):
        vf.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos")
        vf.append(f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")
    if a.interp == "dup":
        vf.append(f"fps={a.fps}")
    elif a.interp == "blend":
        vf.append(f"minterpolate=fps={a.fps}:mi_mode=blend")
    else:
        vf.append(f"minterpolate=fps={a.fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
    vf.append("tpad=stop_mode=clone:stop_duration=1")  # SadTalker renders floor(dur*25) frames; cover the tail
    # a trailing fps filter is needed for tpad's padding to reach the encoder after minterpolate
    # (without it blend/mci ended 2 frames short: 1498/1500 at 50 s)
    vf.append(f"fps={a.fps}")
    vf.append("format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(raw_mp4), "-i", str(audio),
           "-map", "0:v:0", "-map", "1:a:0", "-vf", ",".join(vf),
           "-c:v", "libx264", "-preset", "slow", "-crf", str(a.crf), "-pix_fmt", "yuv420p", "-r", str(a.fps),
           "-c:a", "aac", "-b:a", "192k", "-t", f"{dur:.3f}", "-movflags", "+faststart", str(out)]
    sh(cmd)


# ----------------------------------------------------------------------------------------------- QA
def run_qa(clip, qa_dir, src_image=None, extra=None):
    """Mouth opening from 68-pt landmarks (facexlib RetinaFace + AWing FAN, the detector SadTalker itself
    uses) on every output frame, vs. the audio RMS envelope; plus contact sheets for a human reviewer."""
    import cv2
    import numpy as np
    import soundfile as sf
    import torch

    ensure_sadtalker_imports()
    from src.face3d.extract_kp_videos_safe import KeypointExtractor

    qa_dir = Path(qa_dir)
    qa_dir.mkdir(parents=True, exist_ok=True)
    vi = video_info(clip)
    fps, dur = vi["fps"], vi["duration"]
    n = vi["nb_frames"] or int(round(dur * fps))

    # audio envelope at the video frame times
    tmpd = Path(tempfile.mkdtemp(prefix="sadtalker_qa_"))
    try:
        wav = tmpd / "a.wav"
        sh(["ffmpeg", "-y", "-v", "error", "-i", str(clip), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
        y, sr = sf.read(str(wav), dtype="float32")
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)
    win = int(sr / fps)
    rms = np.zeros(n, np.float32)
    for i in range(n):
        c = int((i + 0.5) / fps * sr)
        seg = y[max(0, c - win): c + win]
        rms[i] = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
    rms_db = 20 * np.log10(np.maximum(rms, 1e-5) / max(rms.max(), 1e-5))

    kp = KeypointExtractor("cuda" if torch.cuda.is_available() else "cpu")

    def landmarks(rgb):
        try:
            lm = kp.extract_keypoint(rgb)
        except (IndexError, ValueError):  # no face found in this frame
            return None
        return None if lm is None or np.mean(lm) == -1 else np.asarray(lm, np.float32)

    def mouth_metrics(lm):
        eye_l, eye_r = lm[36:42].mean(0), lm[42:48].mean(0)
        iod = float(np.linalg.norm(eye_r - eye_l))
        inner = np.mean([np.linalg.norm(lm[66] - lm[62]), np.linalg.norm(lm[67] - lm[61]),
                         np.linalg.norm(lm[65] - lm[63])]) / iod
        outer = float(np.linalg.norm(lm[57] - lm[51])) / iod
        width = float(np.linalg.norm(lm[54] - lm[48])) / iod
        return float(inner), outer, width

    def eye_open(lm):  # eye aspect ratio, mean of both eyes
        def ear(e):
            return (np.linalg.norm(e[1] - e[5]) + np.linalg.norm(e[2] - e[4])) / (2 * np.linalg.norm(e[0] - e[3]))
        return float((ear(lm[36:42]) + ear(lm[42:48])) / 2)

    eye_box = []

    def eye_white(bgr, lm):  # fraction of bright, unsaturated pixels (sclera) in a fixed box around both eyes
        if not eye_box:  # fixed from the first detected frame: per-frame boxes jitter more than the lids move
            e = lm[36:48]
            (ex0, ey0), (ex1, ey1) = e.min(0), e.max(0)
            mx, my = (ex1 - ex0) * 0.1, (ey1 - ey0) * 0.6
            eye_box.extend([int(max(0, ey0 - my)), int(ey1 + my), int(max(0, ex0 - mx)), int(ex1 + mx)])
        y0_, y1_, x0_, x1_ = eye_box
        box = bgr[y0_:y1_, x0_:x1_]
        hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
        return float(((hsv[..., 2] > 170) & (hsv[..., 1] < 70)).mean())

    strip_idx = [min(n - 1, int(((k + 0.5) / 8) * n)) for k in range(8)]
    mouth_idx = [min(n - 1, int(((k + 0.5) / 16) * n)) for k in range(16)]
    keep = set(strip_idx) | set(mouth_idx)
    kept, lms = {}, []
    inner, outer, width, eye, white = (np.full(n, np.nan, np.float32) for _ in range(5))
    cap = cv2.VideoCapture(str(clip))
    i = 0
    while i < n:
        ok, bgr = cap.read()
        if not ok:
            break
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        lm = landmarks(rgb)
        lms.append(lm)
        if lm is not None:
            inner[i], outer[i], width[i] = mouth_metrics(lm)
            eye[i] = eye_open(lm)
            white[i] = eye_white(bgr, lm)
        if i in keep:
            kept[i] = bgr
        i += 1
    cap.release()
    n = i
    inner, outer, width, eye, white = inner[:n], outer[:n], width[:n], eye[:n], white[:n]
    rms, rms_db = rms[:n], rms_db[:n]
    # blinks: eye aspect ratio dipping under 60% of its median, counted once per dip
    eye_med = float(np.nanmedian(eye)) if np.any(~np.isnan(eye)) else float('nan')
    closed = np.nan_to_num(eye, nan=eye_med) < 0.6 * eye_med
    blink_starts = [k for k in range(n) if closed[k] and (k == 0 or not closed[k - 1])]
    # landmark models trained on real faces barely move on cartoon lids; the visible sclera is a better cue
    wmed = float(np.nanmedian(white)) if np.any(~np.isnan(white)) else float('nan')
    wr = np.nan_to_num(white, nan=wmed) / max(wmed, 1e-6)
    lid = wr < 0.955
    lid_events = []
    for k in range(n):
        if lid[k] and (k == 0 or not lid[k - 1]):
            j = k
            while j + 1 < n and lid[j + 1]:
                j += 1
            seg = wr[k:j + 1]
            lid_events.append({"t": round((k + int(np.argmin(seg))) / fps, 2), "min_ratio": round(float(seg.min()), 3)})
    detected = int(np.sum(~np.isnan(inner)))

    src_metrics = None
    if src_image is not None:
        s = cv2.imread(str(src_image))
        slm = landmarks(cv2.cvtColor(s, cv2.COLOR_BGR2RGB)) if s is not None else None
        if slm is not None:
            src_metrics = dict(zip(("inner", "outer", "width"), mouth_metrics(slm)))

    def pearson(a_, b_):
        m = ~np.isnan(a_) & ~np.isnan(b_)
        if m.sum() < 5 or np.std(a_[m]) == 0 or np.std(b_[m]) == 0:
            return float("nan")
        return float(np.corrcoef(a_[m], b_[m])[0, 1])

    def lagged(sig, env, lag):  # lag > 0: mouth follows the audio by `lag` frames
        if lag > 0:
            return pearson(sig[lag:], env[:-lag])
        if lag < 0:
            return pearson(sig[:lag], env[-lag:])
        return pearson(sig, env)

    lags = list(range(-8, 9))
    r_inner = {l: lagged(inner, rms, l) for l in lags}
    r_outer = {l: lagged(outer, rms, l) for l in lags}
    best_lag = max(lags, key=lambda l: (-1 if np.isnan(r_inner[l]) else r_inner[l]))

    # silence vs speech (silence = more than 30 dB under the loudest frame)
    speech = rms_db > -30
    first = int(np.argmax(speech)) if speech.any() else n
    last = n - 1 - int(np.argmax(speech[::-1])) if speech.any() else -1
    lead = np.arange(n) < first
    trail = np.arange(n) > last

    def mean_of(mask, sig):
        v = sig[mask & ~np.isnan(sig)]
        return float(v.mean()) if len(v) else None

    summary = {
        "clip": str(clip), "frames": n, "fps": fps, "duration_s": dur,
        "frames_with_landmarks": detected,
        "pearson_inner_lip_vs_rms_lag0": r_inner[0],
        "pearson_outer_lip_vs_rms_lag0": r_outer[0],
        "best_lag_frames_inner": best_lag, "pearson_inner_at_best_lag": r_inner[best_lag],
        "pearson_inner_by_lag": {str(k): v for k, v in r_inner.items()},
        "leading_silence_s": round(first / fps, 3), "trailing_silence_from_s": round((last + 1) / fps, 3),
        "inner_open_mean": {"leading_silence": mean_of(lead, inner), "speech": mean_of(speech, inner),
                            "trailing_silence": mean_of(trail, inner),
                            "speech_p90": float(np.nanpercentile(inner[speech], 90)) if speech.any() else None},
        "outer_open_mean": {"leading_silence": mean_of(lead, outer), "speech": mean_of(speech, outer),
                            "trailing_silence": mean_of(trail, outer)},
        "source_image_mouth": src_metrics,
        "blinks": {"count": len(blink_starts), "at_s": [round(k / fps, 2) for k in blink_starts],
                   "eye_aspect_ratio_median": eye_med, "eye_aspect_ratio_min": float(np.nanmin(eye)) if detected else None,
                   "sclera_dips": lid_events, "sclera_dip_count": len(lid_events),
                   "note": "count = landmark eye-aspect-ratio dips <60% of median; sclera_dips = visible eye-white "
                           "fraction <95.5% of median (catches partial lid drops on stylized eyes)"},
        "units": "lip distances divided by inter-ocular distance",
    }
    if extra:
        summary["run"] = extra
    (qa_dir / "qa.json").write_text(json.dumps({"summary": summary, "per_frame": {
        "t": [round(k / fps, 4) for k in range(n)], "inner": [None if np.isnan(v) else round(float(v), 4) for v in inner],
        "outer": [None if np.isnan(v) else round(float(v), 4) for v in outer],
        "eye": [None if np.isnan(v) else round(float(v), 4) for v in eye],
        "eye_white": [None if np.isnan(v) else round(float(v), 4) for v in white],
        "rms": [round(float(v), 5) for v in rms]}}, indent=1), encoding="utf-8")

    # --- contact sheets
    def label(img, text):
        cv2.putText(img, text, (6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3, cv2.LINE_AA)
        cv2.putText(img, text, (6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
        return img

    tw = 270
    th = int(round(vi["h"] * tw / vi["w"]))
    tiles = [label(cv2.resize(kept[k], (tw, th), interpolation=cv2.INTER_AREA), f"{k / fps:.2f}s")
             for k in strip_idx if k in kept]
    cv2.imwrite(str(qa_dir / "frames_strip.jpg"), np.hstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 90])

    good = [l for l in lms if l is not None]
    if good:
        med = np.median(np.stack([l[48:68] for l in good]), 0)
        cx, cy = med[:, 0].mean(), med[:, 1].mean()
        mw = med[:, 0].max() - med[:, 0].min()
        bw, bh = int(mw * 2.2), int(mw * 1.6)
        x0, y0 = int(max(0, cx - bw / 2)), int(max(0, cy - bh / 2))
        mt = []
        for k in mouth_idx:
            if k not in kept:
                continue
            c = kept[k][y0:y0 + bh, x0:x0 + bw]
            c = cv2.resize(c, (240, int(240 * c.shape[0] / c.shape[1])), interpolation=cv2.INTER_AREA)
            o = inner[k]
            bar = np.zeros((26, c.shape[1], 3), np.uint8)
            txt = f"{k / fps:.2f}s {rms_db[k]:.0f}dB o={o:.2f}" if not np.isnan(o) else f"{k / fps:.2f}s"
            mt.append(np.vstack([label(bar, txt), c]))
        if mt:
            rows = [np.hstack(mt[r * 8:(r + 1) * 8]) for r in range((len(mt) + 7) // 8)]
            if len(rows) > 1 and rows[-1].shape[1] != rows[0].shape[1]:
                pad = np.zeros((rows[-1].shape[0], rows[0].shape[1] - rows[-1].shape[1], 3), np.uint8)
                rows[-1] = np.hstack([rows[-1], pad])
            cv2.imwrite(str(qa_dir / "mouth_strip.jpg"), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 92])

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        t = np.arange(n) / fps
        fig, ax1 = plt.subplots(figsize=(12, 3.6), dpi=100)
        ax1.plot(t, inner, color="#c0392b", lw=1.4, label="inner-lip opening (landmarks)")
        ax1.plot(t, outer, color="#e67e22", lw=0.9, alpha=0.7, label="outer-lip opening")
        ax1.plot(t, eye, color="#7f8c8d", lw=0.8, alpha=0.8, label="eye aspect ratio (blinks dip)")
        if src_metrics:
            ax1.axhline(src_metrics["inner"], color="#c0392b", ls=":", lw=1, label="source image inner opening")
        ax1.set_xlabel("time (s)")
        ax1.set_ylabel("opening / inter-ocular")
        ax2 = ax1.twinx()
        ax2.fill_between(t, 0, rms, color="#2c7fb8", alpha=0.25, label="audio RMS")
        ax2.set_ylabel("audio RMS")
        ax1.set_title(f"SadTalker lip-sync proxy: Pearson r(inner, RMS) = {r_inner[0]:.2f} at lag 0, "
                      f"{r_inner[best_lag]:.2f} at best lag {best_lag:+d} frames")
        h1, l1 = ax1.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax1.legend(h1 + h2, l1 + l2, loc="upper right", fontsize=8)
        fig.tight_layout()
        fig.savefig(qa_dir / "lipsync_plot.png")
        plt.close(fig)
    except Exception as e:  # plotting is optional
        print(f"[avatar_sadtalker] plot skipped: {e}")
    return summary


# ----------------------------------------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--image", required=True)
    p.add_argument("--audio", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--enhancer", default="none", choices=["none", "gfpgan"])
    p.add_argument("--pose", default="still")
    p.add_argument("--expression-scale", type=float, default=1.4)
    p.add_argument("--preprocess", default="full", choices=["full", "extfull"])
    p.add_argument("--batch-size", type=int, default=2)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--interp", default="dup", choices=["dup", "blend", "mci"])
    p.add_argument("--size", default=None, help="WxH, default = input image size")
    p.add_argument("--crf", type=int, default=16)
    p.add_argument("--qa-dir", default=None)
    p.add_argument("--qa-only", action="store_true")
    p.add_argument("--keep-temp", action="store_true")
    a = p.parse_args()
    if a.pose != "still" and not (a.pose.isdigit() and 0 <= int(a.pose) <= 45):
        p.error("--pose must be 'still' or 0..45")

    # re-launch inside the SadTalker venv if needed
    if Path(sys.executable).resolve() != VENV_PY.resolve():
        if not VENV_PY.exists():
            sys.exit(f"SadTalker venv python not found: {VENV_PY}")
        sys.exit(subprocess.call([str(VENV_PY), str(Path(__file__).resolve()), *sys.argv[1:]]))

    # resolve now: SadTalker needs os.chdir(SADTALKER_DIR) later
    image, audio, out = Path(a.image).resolve(), Path(a.audio).resolve(), Path(a.out).resolve()
    a.qa_dir = str(Path(a.qa_dir).resolve()) if a.qa_dir else None
    for f in (image, audio):
        if not f.exists():
            sys.exit(f"not found: {f}")
    out.parent.mkdir(parents=True, exist_ok=True)

    if a.qa_only:
        if not a.qa_dir:
            p.error("--qa-only needs --qa-dir")
        s = run_qa(out, Path(a.qa_dir).resolve(), src_image=image)
        print(json.dumps({k: v for k, v in s.items() if k != "pearson_inner_by_lag"}, indent=1))
        return

    import cv2
    import torch

    src = cv2.imread(str(image), cv2.IMREAD_COLOR)
    if src is None:
        sys.exit(f"cannot read image: {image}")
    if a.size:
        w, h = (int(v) for v in a.size.lower().split("x"))
    else:
        h, w = src.shape[:2]
    w, h = w - w % 2, h - h % 2
    dur = media_duration(audio)

    work = Path(tempfile.mkdtemp(prefix=".sadtalker_work_", dir=str(out.parent)))
    run = {"image": str(image), "audio": str(audio), "audio_s": round(dur, 3), "out": str(out),
           "settings": {k: getattr(a, k) for k in ("enhancer", "pose", "expression_scale", "preprocess",
                                                    "batch_size", "fps", "interp", "crf")},
           "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu",
           "torch": torch.__version__}
    try:
        img_png = work / "source.png"  # SadTalker only accepts lower-case .png/.jpg; also drops alpha
        cv2.imwrite(str(img_png), src)
        wav16 = work / "audio16k.wav"
        sh(["ffmpeg", "-y", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            str(wav16)])

        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        with GpuSampler() as gs:
            raw = run_sadtalker(img_png, wav16, work / "result", a)
        t1 = time.time()
        encode_final(raw, audio, out, dur, w, h, a)
        t2 = time.time()
        run.update({
            "sadtalker_s": round(t1 - t0, 1), "encode_s": round(t2 - t1, 1), "total_s": round(t2 - t0, 1),
            "realtime_factor": round((t1 - t0) / dur, 2), "stages_s": dict(STAGES),
            "torch_peak_allocated_mb": round(torch.cuda.max_memory_allocated() / 2**20) if torch.cuda.is_available() else None,
            "torch_peak_reserved_mb": round(torch.cuda.max_memory_reserved() / 2**20) if torch.cuda.is_available() else None,
            "nvsmi_baseline_mb": gs.baseline, "nvsmi_peak_mb": gs.peak, "peak_ram_mb": peak_ram_mb(),
            "nvsmi_delta_mb": (gs.peak - gs.baseline) if (gs.peak and gs.baseline is not None) else None,
            "raw_video": video_info(raw), "final_video": video_info(out),
        })
        if a.keep_temp:
            run["work_dir"] = str(work)
        print("[avatar_sadtalker] run: " + json.dumps(run), flush=True)
        if a.qa_dir:
            torch.cuda.empty_cache()
            s = run_qa(out, Path(a.qa_dir).resolve(), src_image=image, extra=run)
            print("[avatar_sadtalker] qa: " + json.dumps({k: v for k, v in s.items()
                                                         if k not in ("pearson_inner_by_lag", "run")}), flush=True)
    finally:
        os.chdir(ROOT)
        if not a.keep_temp:
            shutil.rmtree(work, ignore_errors=True)
    print(f"[avatar_sadtalker] wrote {out}")


if __name__ == "__main__":
    main()
