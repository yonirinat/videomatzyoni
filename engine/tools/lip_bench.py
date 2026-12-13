"""One lip-sync yardstick for every talking-head clip: same landmarks, same audio envelope, same statistics.

  python -I tools/lip_bench.py --out avatar-test/lip_bench.json \
      joyvasa=avatar-test/joyvasa/clip.mp4 sadtalker=avatar-test/sadtalker/clip.mp4 ref3=refs/ref3.mp4 ...

Each clip goes through tools/avatar_sadtalker.py --qa-only (facexlib RetinaFace + AWing 68-point landmarks on every
frame, audio RMS taken from the clip itself), then here:
  r_all_best       mouth opening (inner lips / inter-ocular distance) vs audio RMS, best lag in -8..+8 frames
  r_speech_best    the same on SPEECH frames only (RMS within 30 dB of the loudest frame). This is the honest number:
                   closing the mouth in pauses inflates r_all by construction, r_speech shows whether the mouth follows
                   the syllables while talking.
  open_speech      mean / p90 inner-lip opening while talking;  open_silence: mean opening in silences
  face_frames      share of frames with a detected face (b-roll in the references lowers it)
A clip with music under the voice gets a weaker envelope, so a reference's r is a floor, not a ceiling.
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG = os.path.join(ROOT, "avatar-test", "avatar_input_1080x960.png")
AUD = os.path.join(ROOT, "avatar-test", "test_audio_10s.wav")


def lagged(a, b, lag):
    if lag > 0:
        a, b = a[lag:], b[:-lag]
    elif lag < 0:
        a, b = a[:lag], b[-lag:]
    m = ~np.isnan(a) & ~np.isnan(b)
    if m.sum() < 20 or a[m].std() == 0 or b[m].std() == 0:
        return float("nan")
    return float(np.corrcoef(a[m], b[m])[0, 1])


def best(a, b):
    rs = {l: lagged(a, b, l) for l in range(-8, 9)}
    l = max(rs, key=lambda k: -9 if np.isnan(rs[k]) else rs[k])
    return l, rs[l], rs[0]


def stats(qa):
    pf = qa["per_frame"]
    inner = np.array([np.nan if v is None else v for v in pf["inner"]], np.float64)
    rms = np.array(pf["rms"], np.float64)
    db = 20 * np.log10(np.maximum(rms, 1e-5) / max(rms.max(), 1e-5))
    speech = db > -30
    lag, r_best, r0 = best(inner, rms)
    sp_inner = np.where(speech, inner, np.nan)
    sp_rms = np.where(speech, rms, np.nan)
    slag, s_best, s0 = best(sp_inner, sp_rms)
    sil = ~speech & ~np.isnan(inner)
    spk = speech & ~np.isnan(inner)
    return {"frames": len(inner), "face_frames": round(float((~np.isnan(inner)).mean()), 3),
            "speech_frames": int(spk.sum()),
            "r_all_lag0": round(r0, 3), "r_all_best": round(r_best, 3), "lag_all": lag,
            "r_speech_lag0": round(s0, 3), "r_speech_best": round(s_best, 3), "lag_speech": slag,
            "open_speech_mean": round(float(inner[spk].mean()), 3) if spk.any() else None,
            "open_speech_p90": round(float(np.percentile(inner[spk], 90)), 3) if spk.any() else None,
            "open_silence_mean": round(float(inner[sil].mean()), 3) if sil.any() else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--qa-root", default=os.path.join(ROOT, "avatar-test", "_lip_bench"))
    ap.add_argument("--reuse", action="store_true", help="reuse an existing qa.json per clip")
    ap.add_argument("clips", nargs="+", help="name=path")
    a = ap.parse_args()
    res = {}
    for spec in a.clips:
        name, path = spec.split("=", 1)
        qd = os.path.join(a.qa_root, name)
        qj = os.path.join(qd, "qa.json")
        if not (a.reuse and os.path.exists(qj)):
            r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "tools", "avatar_sadtalker.py"), "--image", IMG,
                                "--audio", AUD, "--out", os.path.abspath(path), "--qa-only", "--qa-dir", qd],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            if r.returncode != 0 or not os.path.exists(qj):
                print(f"{name}: QA failed\n{r.stderr[-1500:]}")
                continue
        s = stats(json.load(open(qj, encoding="utf-8")))
        res[name] = {"file": path, **s}
        print(f"{name:12s} face {s['face_frames']:.0%} | all r={s['r_all_best']:+.2f} (lag {s['lag_all']:+d}) | "
              f"SPEECH r={s['r_speech_best']:+.2f} (lag {s['lag_speech']:+d}, lag0 {s['r_speech_lag0']:+.2f}) | "
              f"open speech {s['open_speech_mean']} p90 {s['open_speech_p90']} | silence {s['open_silence_mean']}")
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
