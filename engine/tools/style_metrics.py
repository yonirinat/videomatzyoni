"""Measure a reference reel: speech pace, pauses, visual change rate, shot lengths, colours.

  envs/tts/Scripts/python.exe tools/style_metrics.py <work/style/refN>   (needs audio.asr.json + frames/ at 2 fps)
"""
import glob
import json
import os
import sys

import numpy as np
from PIL import Image

sys.stdout.reconfigure(encoding="utf-8")


def speech(d):
    a = json.load(open(os.path.join(d, "audio.asr.json"), encoding="utf-8"))
    w = a["words"]
    if not w:
        return {}
    span = w[-1]["end"] - w[0]["start"]
    gaps = np.array([b["start"] - x["end"] for x, b in zip(w, w[1:])])
    long_p = gaps[gaps > 0.35]
    # speaking rate excluding pauses > 0.35 s
    talk = span - long_p.sum()
    return {"words": len(w), "span_s": round(span, 1), "wps_overall": round(len(w) / span, 2),
            "wps_while_talking": round(len(w) / talk, 2), "pauses_gt_0.35s": int(len(long_p)),
            "median_pause_s": round(float(np.median(long_p)), 2) if len(long_p) else 0,
            "first_word_s": round(w[0]["start"], 2)}


def visuals(d):
    fs = sorted(glob.glob(os.path.join(d, "frames", "f_*.jpg")))
    prev, diffs, lum, sat, hues = None, [], [], [], []
    for f in fs:
        im = Image.open(f).convert("RGB").resize((90, 160))
        a = np.asarray(im).astype(np.float32)
        if prev is not None:
            diffs.append(float(np.abs(a - prev).mean()))
        prev = a
        hsv = np.asarray(im.convert("HSV")).astype(np.float32)
        lum.append(float(a.mean()))
        sat.append(float(hsv[..., 1].mean()))
    diffs = np.array(diffs)
    # a "change" = a 0.5 s step whose mean pixel difference is clearly above the reel's quiet level
    thr = max(12.0, float(np.percentile(diffs, 50)) * 2.5)
    changes = np.where(diffs > thr)[0]
    dur = len(fs) / 2.0
    shots = np.diff(np.concatenate([[0], changes, [len(diffs)]])) / 2.0
    return {"seconds": dur, "visual_changes": int(len(changes)), "changes_per_10s": round(10 * len(changes) / dur, 1),
            "median_shot_s": round(float(np.median(shots)), 2), "mean_luma_0_255": round(float(np.mean(lum)), 1),
            "dark_frames_pct": round(100 * float(np.mean(np.array(lum) < 60)), 1),
            "mean_saturation_0_255": round(float(np.mean(sat)), 1), "change_threshold": round(thr, 1)}


def cuts(d):
    p = os.path.join(d, "cuts.txt")
    if not os.path.exists(p):
        return {}
    t = [float(x) for x in open(p).read().split()]
    return {"hard_cuts": len(t), "hard_cut_times": t}


if __name__ == "__main__":
    d = sys.argv[1]
    r = {"ref": os.path.basename(d), **speech(d), **visuals(d), **cuts(d)}
    print(json.dumps(r, ensure_ascii=False))
    json.dump(r, open(os.path.join(d, "metrics.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
