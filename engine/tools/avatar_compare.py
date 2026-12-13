"""Compare talking-avatar clips made from the same image + the same audio: measured, not eyeballed only.

  envs/matte/Scripts/python.exe -I tools/avatar_compare.py --audio avatar-test/test_audio_10s.wav \
      --source avatar-test/avatar_input_1080x960.png --out avatar-test \
      joyvasa=avatar-test/joyvasa/clip.mp4 sadtalker=avatar-test/sadtalker/clip.mp4

Per clip (all at half resolution, 30 fps):
  lip_corr / lip_lag   correlation of mouth OPENING (darkness inside the mouth box) with the voice energy,
                       best lag in frames (+ = mouth after the sound). In sync: lag 0..+2, r as high as possible.
  closed_in_silence    mean mouth opening during silent stretches vs. during speech (lower ratio = mouth
                       closes when the voice stops; ~1.0 = it keeps flapping or never moves)
  eyes_drift           mean |frame - source| around the eyes (identity / style drift; blinks raise it a little)
  bg_flicker           mean frame-to-frame change in the background corners (paste-back seams, flicker)
  duration / fps / size
Writes <out>/compare_strip.jpg (6 frames per clip), <out>/compare_mouth.jpg (mouth close-ups over 2 s),
<out>/compare.json.
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "d2v"))
from d2v_common import need  # noqa: E402

# full-resolution boxes on the 1080x960 avatar plate (measured on avatar/avatar_base.png)
MOUTH = (505, 470, 625, 532)      # inner mouth
EYES = (420, 300, 720, 400)
CORNERS = [(0, 0, 160, 160), (920, 0, 1080, 160)]


def probe(path):
    r = subprocess.run([need("ffprobe"), "-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate:format=duration",
                        "-of", "json", path], capture_output=True, text=True)
    j = json.loads(r.stdout)
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    n, d = map(int, v["r_frame_rate"].split("/"))
    return {"w": v["width"], "h": v["height"], "fps": round(n / d, 3), "dur": float(j["format"]["duration"])}


def gray_frames(path, w=540, h=480):
    r = subprocess.run([need("ffmpeg"), "-v", "error", "-i", path, "-vf", f"fps=30,scale={w}:{h}", "-f", "rawvideo",
                        "-pix_fmt", "gray", "-"], capture_output=True)
    n = len(r.stdout) // (w * h)
    return np.frombuffer(r.stdout[: n * w * h], np.uint8).reshape(n, h, w).astype(np.float32)


def rgb_at(path, t, w=360, h=320):
    r = subprocess.run([need("ffmpeg"), "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1", "-vf",
                        f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    return Image.frombytes("RGB", (w, h), r.stdout)


def crop_at(path, t, box, scale=2):
    x0, y0, x1, y1 = box
    w, h = (x1 - x0) * scale, (y1 - y0) * scale
    r = subprocess.run([need("ffmpeg"), "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1", "-vf",
                        f"crop={x1 - x0}:{y1 - y0}:{x0}:{y0},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True)
    return Image.frombytes("RGB", (w, h), r.stdout)


def envelope(audio, n_frames):
    r = subprocess.run([need("ffmpeg"), "-v", "error", "-i", audio, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                       capture_output=True)
    x = np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768
    hop = 16000 // 30
    n = min(n_frames, len(x) // hop)
    e = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    return e


def best_lag(a, b, lags=range(-8, 9)):
    best = (0, -2.0)
    for lag in lags:
        if lag >= 0:
            x, y = a[lag:], b[: len(b) - lag]
        else:
            x, y = a[:lag], b[-lag:]
        n = min(len(x), len(y))
        if n > 30 and x[:n].std() > 1e-6 and y[:n].std() > 1e-6:
            r = float(np.corrcoef(x[:n], y[:n])[0, 1])
            if r > best[1]:
                best = (lag, r)
    return best


def half(box):
    return tuple(v // 2 for v in box)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("clips", nargs="+", help="name=path.mp4")
    a = ap.parse_args()
    src = np.asarray(Image.open(a.source).convert("L").resize((540, 480)), np.float32)
    res, names = {}, []
    for spec in a.clips:
        name, path = spec.split("=", 1)
        if not os.path.exists(path):
            print(f"{name}: missing {path}")
            continue
        names.append((name, path))
        info = probe(path)
        fr = gray_frames(path)
        env = envelope(a.audio, len(fr))
        n = min(len(fr), len(env))
        mx0, my0, mx1, my1 = half(MOUTH)
        opening = 255 - fr[:n, my0:my1, mx0:mx1].mean(axis=(1, 2))  # darker mouth = more open
        moving = float(opening.std()) >= 0.8  # below this the "mouth" only carries encoder noise
        lag, r = best_lag(opening, env[:n]) if moving else (None, None)
        speech = env[:n] > env[:n].max() * 0.08
        open_speech = float(opening[speech].mean()) if speech.any() else 0.0
        open_sil = float(opening[~speech].mean()) if (~speech).any() else 0.0
        base = float(np.percentile(opening, 5))
        ratio = round((open_sil - base) / (open_speech - base), 3) if moving and open_speech - base > 1.0 else None
        ex0, ey0, ex1, ey1 = half(EYES)
        eyes = float(np.abs(fr[:n, ey0:ey1, ex0:ex1] - src[ey0:ey1, ex0:ex1]).mean())
        flick = []
        for c in CORNERS:
            cx0, cy0, cx1, cy1 = half(c)
            flick.append(float(np.abs(np.diff(fr[:n, cy0:cy1, cx0:cx1], axis=0)).mean()))
        res[name] = {"file": path, **info, "mouth_moves": moving, "mouth_std": round(float(opening.std()), 2),
                     "lip_corr": round(r, 3) if r is not None else None, "lip_lag_frames": lag,
                     "closed_in_silence_ratio": ratio, "mouth_open_speech": round(open_speech - base, 2),
                     "eyes_drift": round(eyes, 2), "bg_flicker": round(float(np.mean(flick)), 3)}
        lip = f"lip r={r:.3f} lag={lag:+d}f" if r is not None else "mouth does not move"
        print(f"{name}: {lip} | silence/speech opening {ratio} | eyes drift {eyes:.2f} | "
              f"bg flicker {np.mean(flick):.3f} | {info['w']}x{info['h']} {info['fps']}fps {info['dur']:.2f}s")
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "compare.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    if not names:
        return
    times = [1.0, 2.5, 4.0, 5.5, 7.0, 8.5]
    fnt = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 18) if os.path.exists("C:/Windows/Fonts/consola.ttf") else None
    strip = Image.new("RGB", (360 * len(times), (320 + 26) * len(names)), (20, 20, 20))
    d = ImageDraw.Draw(strip)
    for i, (name, path) in enumerate(names):
        for j, t in enumerate(times):
            strip.paste(rgb_at(path, t), (j * 360, i * 346 + 26))
            d.text((j * 360 + 6, i * 346 + 4), f"{name} {t:.1f}s", fill=(255, 210, 90), font=fnt)
    strip.save(os.path.join(a.out, "compare_strip.jpg"), quality=90)
    mt = [2.0 + k * 0.2 for k in range(10)]
    mw, mh = (MOUTH[2] - MOUTH[0] + 80) * 2, (MOUTH[3] - MOUTH[1] + 60) * 2
    box = (MOUTH[0] - 40, MOUTH[1] - 30, MOUTH[2] + 40, MOUTH[3] + 30)
    ms = Image.new("RGB", (mw * len(mt), (mh + 26) * len(names)), (20, 20, 20))
    d = ImageDraw.Draw(ms)
    for i, (name, path) in enumerate(names):
        for j, t in enumerate(mt):
            ms.paste(crop_at(path, t, box), (j * mw, i * (mh + 26) + 26))
            d.text((j * mw + 4, i * (mh + 26) + 4), f"{name} {t:.1f}", fill=(255, 210, 90), font=fnt)
    ms.save(os.path.join(a.out, "compare_mouth.jpg"), quality=90)
    print("wrote", os.path.join(a.out, "compare_strip.jpg"), "and compare_mouth.jpg")


if __name__ == "__main__":
    main()
