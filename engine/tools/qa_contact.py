"""QA of the composed reel: what can be measured, measured (nothing here is "listened to").

  envs/matte/Scripts/python.exe -I tools/qa_contact.py <work> [--video out/video.mp4]
    -> out/qa/contact_sheet.jpg     one frame per second, with time stamps
       out/qa/contact_guides.jpg    the same with the guide lines: top 200 / bottom 300 (red), seam (gold),
                                    caption band (blue), mouth box (green)
       out/qa/qa.json + printed summary:
         - caption sync: voice onset (RMS of the voice master) vs. each caption's start
         - caption contrast: WCAG ratio of the caption ink vs. the frame behind the caption band
         - lip sync: correlation of mouth-box motion with the voice envelope, best lag in frames
         - geometry: caption band vs. the safe zones and the mouth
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
from d2v_common import Work, load_json, need  # noqa: E402

W_, H_ = 1080, 1920


def frames(video, fps, w, h, crop=None, gray=False):
    vf = []
    if crop:
        x0, y0, x1, y1 = crop
        vf.append(f"crop={x1 - x0}:{y1 - y0}:{x0}:{y0}")
    vf += [f"fps={fps}", f"scale={w}:{h}"]
    pix = "gray" if gray else "rgb24"
    r = subprocess.run([need("ffmpeg"), "-v", "error", "-i", video, "-vf", ",".join(vf), "-f", "rawvideo",
                        "-pix_fmt", pix, "-"], capture_output=True)
    ch = 1 if gray else 3
    n = len(r.stdout) // (w * h * ch)
    a = np.frombuffer(r.stdout[: n * w * h * ch], np.uint8)
    return a.reshape(n, h, w) if gray else a.reshape(n, h, w, 3)


def frame_at(video, t):
    r = subprocess.run([need("ffmpeg"), "-v", "error", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1", "-f",
                        "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(H_, W_, 3)


def audio(path, sr=16000):
    r = subprocess.run([need("ffmpeg"), "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                       capture_output=True)
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0, sr


def rel_lum(rgb):
    c = np.asarray(rgb, np.float64) / 255.0
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def font(size):
    for f in ("C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/arial.ttf"):
        if os.path.exists(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("--video")
    a = ap.parse_args()
    Wk = Work(a.work)
    plan, lay = Wk.plan(), Wk.layout()
    comp = load_json(os.path.join(Wk.renders, "compose.json"), {}) or {}
    c = dict({"caption_y": 960, "caption_size": 60, "mouth_y": 1460}, **(plan.get("compose") or {}))
    mx = c.get("mouth_x", 565)
    mouth_box = c.get("mouth_box") or [mx - 110, c["mouth_y"] - 60, mx + 110, c["mouth_y"] + 60]
    video = a.video or os.path.join(Wk.out, "video.mp4")
    qa = os.path.join(Wk.out, "qa")
    os.makedirs(qa, exist_ok=True)

    # 1) contact sheets, one frame per second
    tw, th = 216, 384
    fr = frames(video, 1, tw, th)
    cols = 8
    rows = (len(fr) + cols - 1) // cols
    sx = tw / W_
    band = comp.get("caption_band_px") or [c["caption_y"] - 75, c["caption_y"] + 75]
    for guides, name in ((False, "contact_sheet.jpg"), (True, "contact_guides.jpg")):
        sheet = Image.new("RGB", (cols * tw, rows * (th + 22)), (24, 24, 24))
        d = ImageDraw.Draw(sheet)
        for i, f in enumerate(fr):
            x, y = (i % cols) * tw, (i // cols) * (th + 22)
            im = Image.fromarray(f)
            if guides:
                g = ImageDraw.Draw(im)
                for yy, col in ((200, (255, 60, 60)), (H_ - 300, (255, 60, 60)), (960, (242, 181, 68))):
                    g.line([(0, yy * sx), (tw, yy * sx)], fill=col, width=1)
                g.rectangle([0, band[0] * sx, tw - 1, band[1] * sx], outline=(76, 195, 255))
                g.rectangle([mouth_box[0] * sx, mouth_box[1] * sx, mouth_box[2] * sx, mouth_box[3] * sx], outline=(80, 220, 120))
            sheet.paste(im, (x, y + 22))
            d.text((x + 4, y + 3), f"{i:>3d}s", fill=(255, 210, 90), font=font(15))
        sheet.save(os.path.join(qa, name), quality=88)

    # 2) caption sync: voice onset near each caption start (voice master = the clock)
    shown = os.path.join(Wk.renders, "captions_rendered.json")  # compose's on-screen list (onset-snapped, quiet left out)
    caps = load_json(shown) if os.path.exists(shown) else Wk.captions()
    vm = os.path.join(Wk.renders, "voice_master.wav")
    x, sr = audio(vm)
    hop = int(0.01 * sr)
    n = len(x) // hop
    env = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    thr = max(env.max() * 0.06, 1e-3)
    sync = []
    words, ends = [], []
    for cid, cl in lay["clips"].items():
        wj = load_json(os.path.join(Wk.vo, f"{cid}_words.json"), {}) or {}
        for w in wj.get("words", []):
            words.append(cl["start"] + w["start"])
            ends.append(cl["start"] + w["end"])
    words.sort()
    ends.sort()
    quiet = env < thr
    for cap in caps:
        ws = next((t for t in words if t >= cap["start"] - 0.05), None)  # first timed word of this caption
        # a real acoustic onset exists only after silence: >= 0.15 s below the threshold, then speech
        prev_end = max([e for st, e in zip(words, ends) if ws is not None and st < ws - 0.01], default=0.0)  # word before
        # the onset must belong to this caption's first word: a pause later inside the caption is not its start
        i0 = max(0, int(max(cap["start"] - 0.4, prev_end) * 100))
        i1 = int(((ws + 0.25) if ws is not None else cap["start"] + 0.6) * 100)
        onset = None
        for k in range(i0 + 15, min(i1, len(env))):
            if not quiet[k] and quiet[k - 15:k].all():
                onset = k / 100
                break
        sync.append({"text": cap["text"], "cap_start": cap["start"], "first_word": ws,
                     "voice_onset_after_silence": onset,
                     "lead_s": round(onset - cap["start"], 3) if onset is not None else None,
                     "word_lead_s": round(ws - cap["start"], 3) if ws is not None else None})
    leads = [s["lead_s"] for s in sync if s["lead_s"] is not None]

    # 3) caption contrast: caption ink vs. the brightest 10 % of the band behind it (worst case)
    pill = c.get("captions") == "pill"
    ink = (c.get("pill_ink", "#D44542") if pill else c.get("ink", "#FFFFFF")).lstrip("#")
    ink_l = rel_lum(np.array([int(ink[i:i + 2], 16) for i in (0, 2, 4)]))
    contrast = []
    for cap in caps:
        t = (cap["start"] + cap["end"]) / 2
        f = frame_at(video, t)
        if pill:
            # the pill is the background: its fill dominates the centre of the band (the red glyphs are the minority)
            yc = int(c.get("caption_y", 960))
            bg_l = float(np.median(rel_lum(f[yc - 20:yc + 20, W_ // 2 - 150:W_ // 2 + 150]).ravel()))
            hi, lo = max(ink_l, bg_l), min(ink_l, bg_l)
            contrast.append(round((hi + 0.05) / (lo + 0.05), 1))
            continue
        region = f[band[0]:band[1], 90:W_ - 90]
        lum = rel_lum(region).ravel()
        bg = lum[lum < 0.6]  # exclude the white caption glyphs themselves
        bg_l = float(np.percentile(bg, 90)) if len(bg) else float(np.median(lum))
        contrast.append(round((ink_l + 0.05) / (bg_l + 0.05), 1))

    # 4) lip sync: mouth-box motion vs. the voice envelope, best lag (frames)
    total = float(lay["total"])
    mb = frames(video, 30, (mouth_box[2] - mouth_box[0]) // 2 * 2, (mouth_box[3] - mouth_box[1]) // 2 * 2,
                crop=mouth_box, gray=True).astype(np.float32)
    nf = min(len(mb), int(total * 30))
    motion = np.abs(np.diff(mb[:nf], axis=0)).mean(axis=(1, 2))
    a_env = np.array([env[int(k / 30 * 100):int((k + 1) / 30 * 100)].mean() if int(k / 30 * 100) < len(env) else 0
                      for k in range(1, nf)])
    best = (None, -2.0)
    if len(motion) and motion.mean() >= 0.5 and a_env.std() > 1e-6:  # below 0.5 the mouth box only has encoder noise
        for lag in range(-8, 9):
            if lag >= 0:
                m, e = motion[lag:], a_env[:len(a_env) - lag]
            else:
                m, e = motion[:lag], a_env[-lag:]
            if len(m) > 30:
                r = float(np.corrcoef(m, e)[0, 1])
                if r > best[1]:
                    best = (lag, r)
    lip = {"mouth_box": mouth_box, "best_lag_frames": best[0], "corr": round(best[1], 3) if best[0] is not None else None,
           "motion_mean": round(float(motion.mean()), 3) if len(motion) else 0}

    # 5) geometry
    geo = {"caption_band": band, "inside_top_200": band[0] < 200, "inside_bottom_300": band[1] > H_ - 300,
           "over_mouth": band[1] > mouth_box[1]}
    res = {"video": video, "caption_sync": {"lead_s_min": min(leads) if leads else None,
                                            "lead_s_max": max(leads) if leads else None,
                                            "lead_s_median": float(np.median(leads)) if leads else None, "per_caption": sync},
           "caption_contrast_min": min(contrast) if contrast else None, "caption_contrast": contrast,
           "lip_sync": lip, "geometry": geo, "compose": comp}
    with open(os.path.join(qa, "qa.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print(f"contact sheets: {qa}")
    if leads:
        print(f"caption sync (captions that follow silence, n={len(leads)}): voice onset - caption start = "
              f"{min(leads):+.2f} .. {max(leads):+.2f} s (the caption should lead by 0.0-0.15 s)")
    wl = [x["word_lead_s"] for x in sync if x["word_lead_s"] is not None]
    if wl:
        print(f"caption sync (all {len(wl)} captions vs. ASR word times): {min(wl):+.2f} .. {max(wl):+.2f} s")
    if contrast:
        print(f"caption contrast (ink vs brightest 10% of the band): min {min(contrast)}:1 (aim >= 4.5:1)")
    if lip["corr"] is None:
        print(f"lip sync: the mouth box does not move (mean change {lip['motion_mean']}): a still avatar?")
    else:
        print(f"lip sync: best lag {lip['best_lag_frames']} frames, r={lip['corr']} (mouth motion vs voice energy; "
              f"lag 0..+2 and r >= 0.3 = in sync)")
    print(f"geometry: caption band {band} | top-200 {geo['inside_top_200']} | bottom-300 {geo['inside_bottom_300']} | "
          f"over mouth {geo['over_mouth']}")


if __name__ == "__main__":
    main()
