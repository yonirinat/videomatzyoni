r"""SyncNet lip-sync score (LSE-D / LSE-C, as in Wav2Lip / LatentSync papers) for one talking-head clip.

  python -I tools/sync_metric.py --video clip.mp4 [--audio voice.wav] [--out metrics.json]
         [--audio-shift-frames K] [--start S --end E] [--save-crop crop.mp4] [--box x0,y0,x1,y1]

Any python works: the script re-launches itself in envs/syncnet (torch cu128, opencv, python_speech_features).

Method = joonson/syncnet_python (MIT code; weights syncnet_v2.model, VGG Oxford, research use), re-implemented
in memory so it needs no temp folders:
  1. video resampled to 25 fps (ffmpeg fps filter), S3FD face detection on every frame at scale 0.25,
     conf >= 0.9 (falls back to 0.5 for frames with no face), largest box; box centre/size median-filtered
     over 13 frames; crop = run_pipeline.py's crop (crop_scale 0.4: from 1 box-half above the centre to
     1.8 below, 2.8 box-halves wide), resized to 224x224, BGR.  (The original also re-encodes the crop as XVID
     and JPEG; skipped here.)
  2. audio 16 kHz mono int16 -> 13 MFCC at 100 Hz; 5-frame video windows vs 20-MFCC audio windows.
  3. for every AV offset in -vshift..+vshift (25-fps frames) the mean embedding distance over the clip:
       LSE-D = min over offsets of the mean distance        (lower = better)
       LSE-C = median over offsets - that minimum            (higher = better; "confidence")
       offset = SyncNet AV offset at the minimum. Convention: offset > 0 means the MOUTH IS LATE (audio leads);
                delaying the audio by K frames lowers the offset by K.
     The standard LSE numbers take the best offset, so they ignore a constant AV offset. lse_d_at0 / lse_c_at0
     are the same numbers at offset 0 (what the viewer actually sees).
  --audio-shift-frames K   delay the audio by K frames of 25 fps (negative = advance) before scoring
                           (validation: the reported offset must move by -K)
  --start / --end          score only this part of the clip (seconds)
  --save-crop              write the 224x224 face-crop video SyncNet saw (for a visual check)
  --box x0,y0,x1,y1        fixed face box in source pixels instead of S3FD (for faces S3FD cannot find)

Output JSON: lse_d, lse_c, offset, lse_d_at0, lse_c_at0, curve (mean distance + confidence per offset),
framewise confidence percentiles, face detection rate, settings.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lipsync_common import ROOT, log, relaunch_in_venv, video_info, wait_gpu  # noqa: E402

VENV_PY = Path(os.environ.get("SYNCNET_PY", ROOT / "envs" / "syncnet" / "Scripts" / "python.exe"))
REPO = Path(os.environ.get("SYNCNET_REPO", ROOT / "avatar" / "tools" / "syncnet_python"))
TAG = "sync_metric"


def parse():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--video", required=True)
    p.add_argument("--audio", help="audio to score against (default: the clip's own audio track)")
    p.add_argument("--out", help="metrics JSON path")
    p.add_argument("--vshift", type=int, default=15)
    p.add_argument("--audio-shift-frames", type=float, default=0.0)
    p.add_argument("--sweep", help="comma list of audio shifts (25-fps frames) scored on the same crops, "
                                    "e.g. -8,-4,0,4,8 or 'range' for -8..+8; result JSON gets a 'sweep' table")
    p.add_argument("--start", type=float, default=None)
    p.add_argument("--end", type=float, default=None)
    p.add_argument("--save-crop")
    p.add_argument("--box")
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--min-free-mb", type=int, default=1500)
    p.add_argument("--quiet", action="store_true")
    return p.parse_args()


def read_frames(video, w, h, start=None, end=None, scale=1.0):
    """Yield BGR uint8 frames at 25 fps (optionally downscaled)."""
    import numpy as np
    ow, oh = int(round(w * scale)) // 2 * 2, int(round(h * scale)) // 2 * 2
    cmd = ["ffmpeg", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(video)]
    if end is not None:
        cmd += ["-t", f"{end - (start or 0):.3f}"]
    vf = "fps=25" + (f",scale={ow}:{oh}:flags=area" if scale != 1.0 else "")
    cmd += ["-vf", vf, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    pr = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    n = ow * oh * 3
    while True:
        b = pr.stdout.read(n)
        if len(b) < n:
            break
        yield np.frombuffer(b, np.uint8).reshape(oh, ow, 3)
    pr.wait()


def read_audio(path, start=None, end=None):
    import numpy as np
    cmd = ["ffmpeg", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(path)]
    if end is not None:
        cmd += ["-t", f"{end - (start or 0):.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.int16).copy()


def medfilt(x, k=13):
    from scipy import signal
    return signal.medfilt(x, kernel_size=k) if len(x) >= k else x


def detect_boxes(video, info, a, dev):
    """S3FD on 25 fps frames at scale 0.25 (as run_pipeline.py). Returns (N,4) boxes in source px + det rate."""
    import numpy as np
    sys.path.insert(0, str(REPO))
    import detectors.s3fd as s3  # noqa: E402  (downloaded code, imported with -I and an explicit path)
    s3.PATH_WEIGHT = str(REPO / "detectors" / "s3fd" / "weights" / "sfd_face.pth")
    det = s3.S3FD(device=dev)
    boxes, found = [], []
    for fr in read_frames(video, info["w"], info["h"], a.start, a.end):
        rgb = fr[:, :, ::-1].copy()
        bb = det.detect_faces(rgb, conf_th=0.9, scales=[0.25])
        if len(bb) == 0:
            bb = det.detect_faces(rgb, conf_th=0.5, scales=[0.25])
        if len(bb) == 0:
            bb = det.detect_faces(rgb, conf_th=0.5, scales=[0.5])
        if len(bb):
            areas = (bb[:, 2] - bb[:, 0]) * (bb[:, 3] - bb[:, 1])
            boxes.append(bb[int(np.argmax(areas)), :4])
            found.append(True)
        else:
            boxes.append(np.full(4, np.nan))
            found.append(False)
    boxes = np.array(boxes, np.float64)
    found = np.array(found)
    if found.sum() == 0:
        raise RuntimeError("S3FD found no face in any frame; pass --box x0,y0,x1,y1")
    idx = np.arange(len(boxes))
    for c in range(4):  # fill missed frames by interpolation
        boxes[:, c] = np.interp(idx, idx[found], boxes[found, c])
    del det
    return boxes, float(found.mean())


def crops(video, info, boxes, a, cs=0.4):
    import cv2
    import numpy as np
    s = medfilt(np.maximum(boxes[:, 3] - boxes[:, 1], boxes[:, 2] - boxes[:, 0]) / 2)
    y = medfilt((boxes[:, 1] + boxes[:, 3]) / 2)
    x = medfilt((boxes[:, 0] + boxes[:, 2]) / 2)
    out = []
    for i, fr in enumerate(read_frames(video, info["w"], info["h"], a.start, a.end)):
        if i >= len(boxes):
            break
        bs = s[i]
        bsi = int(bs * (1 + 2 * cs))
        f = np.pad(fr, ((bsi, bsi), (bsi, bsi), (0, 0)), "constant", constant_values=(110, 110))
        my, mx = y[i] + bsi, x[i] + bsi
        face = f[int(my - bs):int(my + bs * (1 + 2 * cs)), int(mx - bs * (1 + cs)):int(mx + bs * (1 + cs))]
        out.append(cv2.resize(face, (224, 224)))
    track = {"fps": 25, "x": [round(float(v), 1) for v in x], "y": [round(float(v), 1) for v in y],
             "s": [round(float(v), 1) for v in s]}  # smoothed face-box centre and half-size, source px
    return np.stack(out), {"box_half_median_px": float(np.median(s)), "track": track}


def score(crop_frames, pcm, a, dev):
    import numpy as np
    import python_speech_features
    import torch
    sys.path.insert(0, str(REPO))
    from SyncNetInstance import SyncNetInstance, calc_pdist  # noqa: E402

    net = SyncNetInstance(device=dev)
    net.loadParameters(str(REPO / "data" / "syncnet_v2.model"))
    net.eval()
    S = getattr(net, "__S__")
    S.eval()

    mfcc = np.stack([np.array(i) for i in zip(*python_speech_features.mfcc(pcm, 16000))])  # (13, T)
    cct = torch.from_numpy(mfcc[None, None].astype(np.float32))
    im = torch.from_numpy(crop_frames.astype(np.float32)).permute(3, 0, 1, 2)[None]  # 1,3,T,224,224
    min_len = min(crop_frames.shape[0], math.floor(len(pcm) / 640))
    last = min_len - 5
    if last < 2 * a.vshift + 10:
        raise RuntimeError(f"clip too short for SyncNet: {min_len} frames")
    im_feat, cc_feat = [], []
    with torch.no_grad():
        for i in range(0, last, a.batch):
            r = range(i, min(last, i + a.batch))
            im_in = torch.cat([im[:, :, v:v + 5] for v in r], 0).to(dev)
            im_feat.append(S.forward_lip(im_in).cpu())
            cc_in = torch.cat([cct[:, :, :, v * 4:v * 4 + 20] for v in r], 0).to(dev)
            cc_feat.append(S.forward_aud(cc_in).cpu())
    im_feat, cc_feat = torch.cat(im_feat), torch.cat(cc_feat)
    dists = calc_pdist(im_feat, cc_feat, vshift=a.vshift)
    dstack = torch.stack(dists, 1)  # (2*vshift+1, N)
    mdist = dstack.mean(1)
    minval, minidx = torch.min(mdist, 0)
    med = torch.median(mdist)
    offset = a.vshift - int(minidx)
    fdist = dstack[int(minidx)].numpy()
    fconf = med.numpy() - fdist
    from scipy import signal
    fconfm = signal.medfilt(fconf, kernel_size=9)
    zero = a.vshift
    curve = [{"offset": a.vshift - k, "mean_dist": round(float(mdist[k]), 4),
              "conf": round(float(med - mdist[k]), 4)} for k in range(len(mdist))]
    curve.sort(key=lambda c: c["offset"])
    return {
        "lse_d": round(float(minval), 4), "lse_c": round(float(med - minval), 4), "offset": offset,
        "lse_d_at0": round(float(mdist[zero]), 4), "lse_c_at0": round(float(med - mdist[zero]), 4),
        "median_dist": round(float(med), 4),
        "framewise_conf": {"mean": round(float(fconf.mean()), 3), "p10": round(float(np.percentile(fconfm, 10)), 3),
                           "p50": round(float(np.percentile(fconfm, 50)), 3),
                           "p90": round(float(np.percentile(fconfm, 90)), 3)},
        "curve": curve, "frames_scored": int(last),
    }


def main():
    relaunch_in_venv(VENV_PY, __file__)
    a = parse()
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    import numpy as np
    import torch
    t0 = time.time()
    info = video_info(a.video)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    if dev == "cuda":
        wait_gpu(a.min_free_mb, TAG)
    if a.box:
        b = np.array([float(v) for v in a.box.split(",")])
        n = sum(1 for _ in read_frames(a.video, info["w"], info["h"], a.start, a.end, 0.125))
        boxes, det_rate = np.tile(b, (n, 1)), None
    else:
        boxes, det_rate = detect_boxes(a.video, info, a, dev)
    cf, cinfo = crops(a.video, info, boxes, a)
    pcm0 = read_audio(a.audio or a.video, a.start, a.end)

    def shifted(frames):
        k = int(round(frames * 640))
        if k > 0:
            return np.concatenate([np.zeros(k, np.int16), pcm0[:-k]])
        if k < 0:
            return np.concatenate([pcm0[-k:], np.zeros(-k, np.int16)])
        return pcm0
    pcm = shifted(a.audio_shift_frames)
    if a.save_crop:
        import cv2
        tmp = str(Path(a.save_crop).with_suffix(".noaudio.avi"))
        vw = cv2.VideoWriter(tmp, cv2.VideoWriter_fourcc(*"MJPG"), 25, (224, 224))
        for f in cf:
            vw.write(f)
        vw.release()
        wav = str(Path(a.save_crop).with_suffix(".tmp.wav"))
        import soundfile as sf
        sf.write(wav, pcm, 16000, subtype="PCM_16")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", tmp, "-i", wav, "-c:v", "libx264", "-crf", "16",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", a.save_crop], check=True)
        os.remove(tmp)
        os.remove(wav)
    res = score(cf, pcm, a, dev)
    if a.sweep:
        shifts = list(range(-8, 9)) if a.sweep == "range" else [float(v) for v in a.sweep.split(",")]
        res["sweep"] = []
        for sh in shifts:
            r = score(cf, shifted(sh), a, dev)
            res["sweep"].append({"audio_shift_frames": sh, "offset": r["offset"], "lse_c": r["lse_c"],
                                 "lse_d": r["lse_d"], "lse_c_at0": r["lse_c_at0"], "lse_d_at0": r["lse_d_at0"],
                                 "expected_offset": res["offset"] - sh})
            if not a.quiet:
                log(TAG, f"  audio shift {sh:+g}: offset {r['offset']:+d} (expected {res['offset'] - sh:+g}) "
                         f"LSE-C {r['lse_c']:.2f} | conf at offset 0 {r['lse_c_at0']:.2f}")
    res.update({"video": str(a.video), "audio": str(a.audio or a.video), "audio_shift_frames": a.audio_shift_frames,
                "start": a.start, "end": a.end, "face_detect_rate": det_rate, **cinfo,
                "seconds": round(time.time() - t0, 1),
                "method": "syncnet_python v2 (S3FD crop, 25 fps); offset>0 = mouth late"})
    if not a.quiet:
        log(TAG, f"{Path(a.video).name}: LSE-D {res['lse_d']:.3f}  LSE-C {res['lse_c']:.3f}  offset {res['offset']:+d} "
                 f"| at offset 0: LSE-D {res['lse_d_at0']:.3f} LSE-C {res['lse_c_at0']:.3f} "
                 f"| face det {det_rate if det_rate is None else round(det_rate, 3)} | {res['seconds']} s")
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    else:
        print(json.dumps({k: v for k, v in res.items() if k != "curve"}, indent=1))


if __name__ == "__main__":
    main()
