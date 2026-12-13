r"""lipsync.py - re-render ONLY the mouth of an existing talking-head video so it follows a voice track.

Model: LatentSync (ByteDance, Apache-2.0 code, OpenRAIL++ weights; Whisper-tiny audio features = multilingual),
run frame-for-frame at the INPUT frame rate (no 25 fps resampling), with a full-resolution paste-back: only the
lower-face region LatentSync inpaints is replaced (feathered mask), every other pixel is the input pixel.
Head motion, blinks and expressions of the input (e.g. JoyVASA) are kept.

  python -I tools/lipsync.py --video in.mp4 --audio voice.wav --out out.mp4 [--model latentsync15|latentsync16]

Any python works: the script re-launches itself in envs/latentsync and runs the GPU work in a worker process
(a CUDA fault or out-of-memory cannot poison the caller; it waits for free VRAM because the GPU is shared).

Output: same width/height/fps/frame count as --video, H.264 yuv420p (--crf 14), --audio muxed as AAC 192 kB/s
(padded / trimmed to the video duration). Also <out>_run.json: settings, timings, VRAM peak, frames without a face.

Options:
  --model latentsync15   DEFAULT. 256 px face crop; benchmark on the avatar: SyncNet LSE-C 6.4 (JoyVASA 2.4),
                         3.9 GB VRAM peak, ~12 s compute per s of video.  latentsync16 = 512 px crop: measured
                         LSE-C 5.7, 7.5 GB, ~24 s/s, only slightly sharper on this avatar.
  --steps 20             DDIM steps.  --guidance 1.5  classifier-free guidance on audio (1.0 = off, faster).
  --seed 1247            noise seed.  --no-deepcache  disable DeepCache (slower, marginally different).
  --av-shift 0           seconds; positive = mouth earlier (audio features taken later). Default 0.
  --det-thresh 0.3       face-detection threshold (InsightFace SCRFD; stylised faces score low).
  --feather 0.06         paste-mask feather (fraction of the crop size); --erode 0.03
  --strength 1.0         blend of the generated mouth over the input (0..1)
  --mask face|mouth      paste region: LatentSync's lower-face mask (default) or a feathered lip ellipse
  --sharpen 0.8          unsharp mask on the generated face (LatentSync's 256 px decode is soft; 0 = off)
  --min-free-mb N        VRAM to wait for before starting (default: 5000 for 1.5, 9000 for 1.6)
  --crf 14 --preset medium
Weights (avatar/tools/LatentSync/checkpoints): v15/ and v16/ (latentsync_unet.pt, whisper/tiny.pt),
sd-vae-ft-mse/; face detector = InsightFace det_10g + 2d106det (non-commercial InsightFace weights).
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lipsync_common import ROOT, gpu_free_mb, log, video_info, wait_gpu  # noqa: E402

VENV_PY = Path(os.environ.get("LATENTSYNC_PY", ROOT / "envs" / "latentsync" / "Scripts" / "python.exe"))
REPO = Path(os.environ.get("LATENTSYNC_REPO", ROOT / "avatar" / "tools" / "LatentSync")).resolve()
TAG = "lipsync"
MODELS = {
    "latentsync15": {"config": "configs/unet/stage2.yaml", "ckpt": "checkpoints/v15/latentsync_unet.pt",
                     "whisper": "checkpoints/v15/whisper/tiny.pt", "min_free_mb": 5000},
    "latentsync16": {"config": "configs/unet/stage2_512.yaml", "ckpt": "checkpoints/v16/latentsync_unet.pt",
                     "whisper": "checkpoints/v16/whisper/tiny.pt", "min_free_mb": 9000},
}


def parse():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--video", required=True)
    p.add_argument("--audio", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--model", default="latentsync15", choices=sorted(MODELS))
    p.add_argument("--steps", type=int, default=20)
    p.add_argument("--guidance", type=float, default=1.5)
    p.add_argument("--seed", type=int, default=1247)
    p.add_argument("--no-deepcache", action="store_true")
    p.add_argument("--av-shift", type=float, default=0.0)
    p.add_argument("--det-thresh", type=float, default=0.3)
    p.add_argument("--feather", type=float, default=0.06)
    p.add_argument("--erode", type=float, default=0.03)
    p.add_argument("--strength", type=float, default=1.0)
    p.add_argument("--mask", choices=["face", "mouth"], default="face",
                   help="paste region: 'face' = LatentSync's whole inpainted lower face; 'mouth' = feathered ellipse "
                        "around the lips (beard/chin keep the input pixels)")
    p.add_argument("--mouth-scale", type=float, nargs=2, default=[1.6, 2.4], metavar=("W", "H"),
                   help="mouth ellipse size relative to the lip landmarks' width / height (min height 0.45 x width)")
    p.add_argument("--sharpen", type=float, default=0.8, help="unsharp-mask amount on the generated face (0 = off)")
    p.add_argument("--min-free-mb", type=int, default=None)
    p.add_argument("--crf", type=int, default=14)
    p.add_argument("--preset", default="medium")
    p.add_argument("--retries", type=int, default=2)
    p.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    return p.parse_args()


# ------------------------------------------------------------------------------------------- launcher
def launch(a):
    """Parent: run the worker in the venv, retry after waiting for VRAM if it dies (OOM / CUDA fault)."""
    if not VENV_PY.exists():
        sys.exit(f"LatentSync venv not found: {VENV_PY}")
    need = a.min_free_mb or MODELS[a.model]["min_free_mb"]
    argv = [a for a in sys.argv[1:] if a != "--worker"]
    for attempt in range(1, a.retries + 2):
        wait_gpu(need, TAG)
        cmd = [str(VENV_PY), "-I", str(Path(__file__).resolve()), *argv, "--worker"]
        r = subprocess.run(cmd, env=dict(os.environ, PYTHONIOENCODING="utf-8", HF_HUB_OFFLINE="1",
                                         PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True"))
        if r.returncode == 0:
            return 0
        log(TAG, f"worker failed (exit {r.returncode}), attempt {attempt}; free VRAM now {gpu_free_mb()}")
        time.sleep(20)
    return 1


# ------------------------------------------------------------------------------------------- worker
class FaceLandmarks:
    """InsightFace SCRFD (det_10g) + 2d106det on CPU onnxruntime; largest face; 106 landmarks."""

    def __init__(self, thresh):
        root = REPO / "checkpoints" / "auxiliary"
        try:
            from insightface.app import FaceAnalysis
        except ImportError:  # LivePortrait/JoyVASA vendors the same code
            sys.path.insert(0, str(ROOT / "avatar" / "tools" / "JoyVASA"))
            from src.utils.dependencies.insightface.app import FaceAnalysis  # noqa
        self.app = FaceAnalysis(name="buffalo_l", root=str(root), allowed_modules=["detection", "landmark_2d_106"],
                                providers=["CPUExecutionProvider"])
        self.app.prepare(ctx_id=-1, det_thresh=thresh, det_size=(512, 512))

    def __call__(self, rgb):
        faces = self.app.get(rgb[:, :, ::-1].copy())  # insightface expects BGR
        if not faces:
            return None
        f = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
        return f.landmark_2d_106.astype("float64")


def read_frames(path, w, h):
    import numpy as np
    pr = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          stdout=subprocess.PIPE)
    n = w * h * 3
    while True:
        b = pr.stdout.read(n)
        if len(b) < n:
            break
        yield np.frombuffer(b, np.uint8).reshape(h, w, 3)
    pr.wait()


def worker(a):
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    import cv2
    import numpy as np
    import torch
    t_start = time.time()
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    video, audio = str(Path(a.video).resolve()), str(Path(a.audio).resolve())
    vi = video_info(video)
    W, H, fps, N, dur = vi["w"], vi["h"], vi["fps"], vi["frames"], vi["frames"] / vi["fps"]
    m = MODELS[a.model]
    os.chdir(REPO)
    sys.path.insert(0, str(REPO))
    from omegaconf import OmegaConf
    from diffusers import AutoencoderKL, DDIMScheduler
    from latentsync.models.unet import UNet3DConditionModel
    from latentsync.pipelines.lipsync_pipeline import LipsyncPipeline
    from latentsync.whisper.audio2feature import Audio2Feature
    from latentsync.utils.affine_transform import AlignRestore
    from latentsync.utils.image_processor import load_fixed_mask

    torch.set_grad_enabled(False)
    # Windows WDDM silently spills CUDA allocations into system RAM when VRAM is full (it once reached 61 GB here
    # and starved other processes): cap this process at the VRAM that is actually free right now.
    g0 = gpu_free_mb()
    if g0:
        cap = max(2000, g0[0] - 600) / (g0[1])
        torch.cuda.set_per_process_memory_fraction(min(0.95, cap))
    cfg = OmegaConf.load(m["config"])
    res = cfg.data.resolution
    nf = cfg.data.num_frames
    dev = "cuda"
    dtype = torch.float16
    torch.cuda.reset_peak_memory_stats()
    tmp = Path(tempfile.mkdtemp(prefix="lipsync_"))
    timings = {}

    # 1) audio -> whisper features at the VIDEO frame rate
    t = time.time()
    wav16 = tmp / "a16.wav"
    pad = max(0.0, a.av_shift)
    af = f"apad,atrim=0:{dur + 1.0:.4f}"
    if a.av_shift > 0:  # mouth earlier = take audio features from later: drop the first av_shift seconds
        af = f"atrim=start={a.av_shift:.4f},asetpts=PTS-STARTPTS," + af
    elif a.av_shift < 0:
        af = f"adelay={-a.av_shift * 1000:.1f}:all=1," + af
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", audio, "-ac", "1", "-ar", "16000", "-af", af, str(wav16)],
                   check=True)
    enc = Audio2Feature(model_path=m["whisper"], device=dev, num_frames=nf,
                        audio_feat_length=list(cfg.data.audio_feat_length))
    feat = enc.audio2feat(str(wav16))
    chunks = enc.feature2chunks(feature_array=feat, fps=fps)
    if len(chunks) < N:
        chunks += [chunks[-1]] * (N - len(chunks))
    chunks = chunks[:N]
    del enc.model
    torch.cuda.empty_cache()
    timings["audio_s"] = round(time.time() - t, 1)
    del pad

    # 2) models
    t = time.time()
    scheduler = DDIMScheduler.from_pretrained("configs")
    vae = AutoencoderKL.from_pretrained("checkpoints/sd-vae-ft-mse", torch_dtype=dtype)
    vae.config.scaling_factor = 0.18215
    vae.config.shift_factor = 0
    unet, _ = UNet3DConditionModel.from_pretrained(OmegaConf.to_container(cfg.model), m["ckpt"], device="cpu")
    unet = unet.to(dtype=dtype)
    pipe = LipsyncPipeline(vae=vae, audio_encoder=enc, unet=unet, scheduler=scheduler).to(dev)
    pipe.vae.enable_slicing() if hasattr(pipe.vae, "enable_slicing") else None
    if not a.no_deepcache:
        from DeepCache import DeepCacheSDHelper
        helper = DeepCacheSDHelper(pipe=pipe)
        helper.set_params(cache_interval=3, cache_branch_id=0)
        helper.enable()
    pipe.unet.eval()
    timings["load_s"] = round(time.time() - t, 1)

    mask = load_fixed_mask(res, cfg.data.mask_image_path)  # (3,res,res) 1 = keep, 0 = inpaint (lower face)
    restorer = AlignRestore(resolution=res, device=dev)
    fw, fh = restorer.face_size  # aligned crop size in source-scale pixels (w, h)
    # paste mask in aligned-crop space: the inpainted region, eroded + feathered
    pm = (1.0 - mask[0].numpy()).astype(np.float32)
    pm = cv2.resize(pm, (fw, fh), interpolation=cv2.INTER_LINEAR)
    er = max(1, int(a.erode * fh))
    pm = cv2.erode(pm, np.ones((er, er), np.uint8))
    k = max(3, int(a.feather * fh) | 1)
    pm = cv2.GaussianBlur(pm, (k, k), 0) * a.strength
    det = FaceLandmarks(a.det_thresh)
    do_cfg = a.guidance > 1.0
    pipe.scheduler.set_timesteps(a.steps, device=dev)
    timesteps = pipe.scheduler.timesteps
    g = torch.Generator(device=dev).manual_seed(a.seed)
    noise = torch.randn((1, 4, 1, res // 8, res // 8), generator=g, device=dev, dtype=dtype)
    extra = pipe.prepare_extra_step_kwargs(g, 0.0)

    enc_cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
               "-r", f"{fps}", "-i", "-", "-c:v", "libx264", "-crf", str(a.crf), "-preset", a.preset,
               "-pix_fmt", "yuv420p", str(tmp / "v.mp4")]
    writer = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE)

    def norm(x):  # uint8 (f,h,w,c) -> float (-1..1) (f,c,h,w)
        return (torch.from_numpy(x).permute(0, 3, 1, 2).float() / 127.5 - 1.0)

    t = time.time()
    frames, faces, mats, ok, mouths = [], [], [], [], []

    def mouth_mask(pts):
        (x0, y0), (x1, y1) = pts.min(0), pts.max(0)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        hw = (x1 - x0) / 2 * a.mouth_scale[0]
        hh = max(y1 - y0, 0.45 * (x1 - x0)) / 2 * a.mouth_scale[1]
        mm = np.zeros((fh, fw), np.float32)
        cv2.ellipse(mm, (int(cx), int(cy)), (int(hw), int(hh)), 0, 0, 360, 1.0, -1)
        k2 = max(3, int(0.35 * hh) | 1)
        mm = cv2.GaussianBlur(mm, (k2, k2), 0)
        return np.minimum(mm, pm)
    last_lmk, ema, missing, done = None, None, 0, 0
    mask_t = mask[None].to(dev, dtype)  # (1,3,res,res)

    @torch.inference_mode()
    def flush():
        nonlocal done
        if not frames:
            return
        idx = [i for i, o in enumerate(ok) if o]
        outs = [f.copy() for f in frames]
        if idx:
            fx = np.stack([faces[i] for i in idx])
            pv = norm(fx).to(dev, dtype)                       # reference = the frame itself
            masked = pv * mask_t
            mlat, milat = pipe.prepare_mask_latents(mask_t[:, :1].expand(len(idx), 1, res, res).contiguous(), masked,
                                                    res, res, dtype, dev, g, do_cfg)
            rlat = pipe.prepare_image_latents(pv, dev, dtype, g, do_cfg)
            emb = torch.stack([chunks[done + i] for i in idx]).to(dev, dtype)
            if do_cfg:
                emb = torch.cat([torch.zeros_like(emb), emb])
            lat = noise.repeat(1, 1, len(idx), 1, 1) * pipe.scheduler.init_noise_sigma
            for tt in timesteps:
                inp = torch.cat([lat] * 2) if do_cfg else lat
                inp = pipe.scheduler.scale_model_input(inp, tt)
                inp = torch.cat([inp, mlat, milat, rlat], dim=1)
                npred = pipe.unet(inp, tt, encoder_hidden_states=emb).sample
                if do_cfg:
                    u, c = npred.chunk(2)
                    npred = u + a.guidance * (c - u)
                lat = pipe.scheduler.step(npred, tt, lat, **extra).prev_sample
            dec = pipe.decode_latents(lat)                     # (f,3,res,res) -1..1
            dec = dec * (1 - mask_t) + pv * mask_t
            dec = ((dec.float() / 2 + 0.5).clamp(0, 1) * 255).permute(0, 2, 3, 1).cpu().numpy()
            for j, i in enumerate(idx):
                face = cv2.resize(dec[j], (fw, fh), interpolation=cv2.INTER_CUBIC)
                if a.sharpen > 0:
                    bl = cv2.GaussianBlur(face, (0, 0), 1.2)
                    face = np.clip(face + a.sharpen * (face - bl), 0, 255)
                Minv = cv2.invertAffineTransform(mats[i])
                pf = cv2.warpAffine(face, Minv, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
                pmask = mouth_mask(mouths[i]) if a.mask == "mouth" else pm
                pmk = cv2.warpAffine(pmask, Minv, (W, H), flags=cv2.INTER_LINEAR, borderValue=0)[..., None]
                o = frames[i].astype(np.float32)
                outs[i] = np.clip(pmk * pf + (1 - pmk) * o, 0, 255).astype(np.uint8)
        for o in outs:
            writer.stdin.write(o.tobytes())
        done += len(frames)
        frames.clear(), faces.clear(), mats.clear(), ok.clear(), mouths.clear()

    for i, fr in enumerate(read_frames(video, W, H)):
        if i >= N:
            break
        lmk = det(fr)
        if lmk is None:
            lmk = last_lmk
            missing += 1
        if lmk is not None:
            last_lmk = lmk
            ema = lmk if ema is None else 0.5 * ema + 0.5 * lmk  # light smoothing: same matrix crops and pastes
            p3 = np.round([ema[[43, 48, 49, 51, 50]].mean(0), ema[101:106].mean(0), ema[[74, 77, 83, 86]].mean(0)])
            face, M = restorer.align_warp_face(fr.copy(), landmarks3=p3, smooth=True)
            M = M.squeeze(0).float().cpu().numpy()
            face = cv2.resize(face, (res, res), interpolation=cv2.INTER_LANCZOS4)
            mouth = (np.c_[ema[52:72], np.ones(20)] @ M.T)  # lip landmarks in aligned-crop pixels
            frames.append(fr), faces.append(face), mats.append(M), ok.append(True), mouths.append(mouth)
        else:
            frames.append(fr), faces.append(None), mats.append(None), ok.append(False), mouths.append(None)
        if len(frames) == nf:
            flush()
            if done % (nf * 10) == 0:
                log(TAG, f"{done}/{N} frames, {time.time() - t:.0f}s")
    flush()
    writer.stdin.close()
    writer.wait()
    timings["render_s"] = round(time.time() - t, 1)
    peak = torch.cuda.max_memory_reserved() / 2**30
    # 3) mux the voice
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(tmp / "v.mp4"), "-i", audio, "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-af", f"apad,atrim=0:{dur:.4f}", "-c:a", "aac", "-b:a", "192k",
                    "-t", f"{dur:.4f}", "-movflags", "+faststart", str(out)], check=True)
    total = time.time() - t_start
    run = {"model": a.model, "frames": done, "fps": fps, "duration_s": round(dur, 3), "frames_without_face": missing,
           "vram_peak_gb": round(peak, 2), "timings": timings, "total_s": round(total, 1),
           "s_per_s": round(total / dur, 2), "render_s_per_s": round(timings["render_s"] / dur, 2),
           "settings": {k: v for k, v in vars(a).items() if k != "worker"},
           "licence": "LatentSync code Apache-2.0, weights OpenRAIL++; InsightFace buffalo_l det/landmark weights "
                      "non-commercial research only"}
    Path(str(out.with_suffix("")) + "_run.json").write_text(json.dumps(run, indent=1), encoding="utf-8")
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    log(TAG, f"wrote {out} | {done} frames, {missing} without face | {total:.0f}s total "
             f"({run['s_per_s']} s per s of video) | VRAM peak {peak:.1f} GB")


def main():
    a = parse()
    if a.worker:
        worker(a)
        return
    sys.exit(launch(a))


if __name__ == "__main__":
    main()
