r"""
avatar_joyvasa.py - audio-driven talking avatar from ONE still image.

Pipeline: JoyVASA (jdh-algo/JoyVASA, MIT) diffusion motion generator turns speech into LivePortrait
keypoint motion (expression + head pose); LivePortrait (KwaiVGI/LivePortrait, MIT) warps/renders the
face crop; the crop is pasted back (GPU) into the full-resolution source image and streamed to ffmpeg.
Works for any audio length (motion is generated in 4 s windows with overlap conditioning; frames are
streamed, nothing is held in RAM).

USAGE (PowerShell or Git Bash; always use the dedicated venv's python):

  C:\path\to\engine\envs\avatar-joyvasa\Scripts\python.exe ^
     C:\path\to\engine\tools\avatar_joyvasa.py ^
     --image  C:\path\avatar_1080x960.png ^
     --audio  C:\path\voice.wav ^
     --out    C:\path\clip.mp4 ^
     [--review] [--analyze]

  Output: H.264 yuv420p mp4 at the source image's exact size (e.g. 1080x960), --fps (default 30),
  duration = audio duration (rounded to whole frames), source audio muxed as AAC 192k.
  Also writes <out>_run.json (settings, timings, torch peak VRAM).
  Speed on RTX 5070 Ti (fp16): ~20 rendered fps -> a 60 s clip takes ~1.5-2 min + ~10 s model load.

What the script adds on top of plain JoyVASA (all switchable; see REPORT.md for the measurements):
  * audio dither (-50 dBFS noise, motion model input only): digital-silence input left the mouth hanging open
  * partial lip closing: the source has an open smile; --lip-close 0.35 of LivePortrait's lip-close retarget
    delta is added during speech (repo's full normalisation, 1.0, seals the lips even while talking)
  * silence gate: in pauses >= 0.25 s (and lead-in / tail silence) the lip-close strength ramps to 1.0
  * procedural blinks via LivePortrait eye retargeting (the generated motion had none for this face)
  * Gaussian-smoothed head pose (repo's EMA 0.01 freezes the head), 25 -> 30 fps keypoint interpolation,
    compensation of JoyVASA's 80 ms audio front pad, GPU paste-back, streaming ffmpeg encode

Useful options (defaults = settings validated on the caricature test):
  --fps 30              output frame rate (motion is generated at 25 fps and interpolated)
  --cfg-scale 2.5       classifier-free guidance on audio (repo README 2.0, gradio 4.0)
  --seed 42             diffusion seed (different seed = different head motion / expression)
  --lip-close 0.35      0..1 constant lip-close strength during speech (1.0 == repo --flag-normalize-lip)
  --no-silence-close    disable the silence gate;  --silence-db -40  --silence-min 0.25 tune it
  --blink-every 3.5     mean seconds between procedural blinks (0 = off); --blink-depth 1.0
  --dither-db -50       noise floor added to the motion model's audio (<= -200 disables)
  --lip-gain 1.0        gain on the 6 lip keypoints' motion around their mean (1.4 = bigger mouth moves)
  --driving-multiplier  global gain on all motion relative to the source (1.0 = as generated)
  --pose-mode smooth    head pose: 'smooth' (Gaussian, --pose-sigma 4 frames@25fps), 'repo' (EMA 0.01,
                        almost frozen), 'none' (frozen);  --pose-scale 1.0 scales head motion
  --av-offset 0.0       seconds; positive = mouth earlier relative to audio (try -0.08 if lips look early)
  --crop-scale 2.3      LivePortrait face-crop scale (bigger = more context, less face detail)
  --det-thresh 0.15     insightface face-detection threshold (lower it for very stylised faces)
  --fp32                render in fp32 instead of fp16
  --preset medium --crf 16   x264 settings
  --review              also write <out>_frames_strip.jpg (8 frames) and <out>_mouth_strip.jpg (16 mouths)
  --analyze             also write <out>_lipsync.csv and lip-sync numbers in <out>_run.json: per-frame mouth
                        opening (LivePortrait's 203-pt landmark model on every final frame) vs audio RMS
                        (Pearson r, best lag), lip opening in silences/speech, eye-open ratio + blink count
  --setup               download any missing model weights into the JoyVASA repo and exit

Requirements: the JoyVASA repo at ..\avatar\tools\JoyVASA (override with --repo or JOYVASA_REPO) with
pretrained_weights\ populated (run --setup once), ffmpeg/ffprobe on PATH, an NVIDIA GPU.
"""
import argparse
import json
import math
import os
import platform
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

DEFAULT_REPO = Path(__file__).resolve().parent.parent / "avatar" / "tools" / "JoyVASA"

WEIGHTS = [  # (hf repo, file in repo, local dir relative to <repo>/pretrained_weights)
    ("KwaiVGI/LivePortrait", "liveportrait/base_models/appearance_feature_extractor.pth", ""),
    ("KwaiVGI/LivePortrait", "liveportrait/base_models/motion_extractor.pth", ""),
    ("KwaiVGI/LivePortrait", "liveportrait/base_models/spade_generator.pth", ""),
    ("KwaiVGI/LivePortrait", "liveportrait/base_models/warping_module.pth", ""),
    ("KwaiVGI/LivePortrait", "liveportrait/landmark.onnx", ""),
    ("KwaiVGI/LivePortrait", "liveportrait/retargeting_models/stitching_retargeting_module.pth", ""),
    ("KwaiVGI/LivePortrait", "insightface/models/buffalo_l/2d106det.onnx", ""),
    ("KwaiVGI/LivePortrait", "insightface/models/buffalo_l/det_10g.onnx", ""),
    ("jdh-algo/JoyVASA", "motion_generator/motion_generator_hubert_chinese.pt", "JoyVASA"),
    ("jdh-algo/JoyVASA", "motion_template/motion_template.pkl", "JoyVASA"),
    ("TencentGameMate/chinese-hubert-base", "config.json", "chinese-hubert-base"),
    ("TencentGameMate/chinese-hubert-base", "preprocessor_config.json", "chinese-hubert-base"),
    ("TencentGameMate/chinese-hubert-base", "pytorch_model.bin", "chinese-hubert-base"),
]

LIP_IDX = [6, 12, 14, 17, 19, 20]  # LivePortrait implicit keypoints that JoyVASA drives absolutely


def log(msg):
    print(f"[avatar_joyvasa {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--image", help="source still image (png/jpg)")
    p.add_argument("--audio", help="driving speech (wav/mp3/m4a/... anything ffmpeg reads)")
    p.add_argument("--out", help="output .mp4 path")
    p.add_argument("--repo", default=os.environ.get("JOYVASA_REPO", str(DEFAULT_REPO)))
    p.add_argument("--setup", action="store_true", help="download missing weights and exit")
    p.add_argument("--fps", type=float, default=30.0)
    p.add_argument("--cfg-scale", type=float, default=2.5)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--lip-close", type=float, default=0.35,
                   help="0..1 fraction of LivePortrait's lip-close retargeting delta added to every frame")
    p.add_argument("--no-silence-close", action="store_true",
                   help="disable the silence gate (fully closed lips during pauses >= --silence-min)")
    p.add_argument("--silence-db", type=float, default=-40.0, help="silence threshold, dB below the loud level")
    p.add_argument("--silence-min", type=float, default=0.25, help="min pause length (s) for the silence gate")
    p.add_argument("--blink-every", type=float, default=3.5, help="mean seconds between procedural blinks; 0 = off")
    p.add_argument("--blink-depth", type=float, default=1.0, help="0..1 how far the eyes close in a blink")
    p.add_argument("--lip-normalize", action="store_true", help="same as --lip-close 1.0 (repo behaviour)")
    p.add_argument("--dither-db", type=float, default=-50.0,
                   help="white-noise floor (dBFS) added to the audio fed to the motion model; digital silence "
                        "is out-of-distribution for HuBERT and leaves the mouth hanging open. <= -200 disables")
    p.add_argument("--driving-option", choices=["expression-friendly", "pose-friendly"], default="expression-friendly")
    p.add_argument("--driving-multiplier", type=float, default=1.0)
    p.add_argument("--lip-gain", type=float, default=1.0)
    p.add_argument("--exp-sigma", type=float, default=0.0, help="Gaussian smoothing (25fps frames) on non-lip expression")
    p.add_argument("--pose-mode", choices=["smooth", "repo", "none"], default="smooth")
    p.add_argument("--pose-sigma", type=float, default=4.0, help="Gaussian sigma in 25fps frames for --pose-mode smooth")
    p.add_argument("--pose-scale", type=float, default=1.0)
    p.add_argument("--av-offset", type=float, default=0.0)
    p.add_argument("--no-pad-compensation", action="store_true", help="do not undo JoyVASA's 80 ms audio front pad")
    p.add_argument("--crop-scale", type=float, default=2.3)
    p.add_argument("--crop-vx", type=float, default=0.0)
    p.add_argument("--crop-vy", type=float, default=-0.125)
    p.add_argument("--det-thresh", type=float, default=0.15)
    p.add_argument("--no-stitching", action="store_true")
    p.add_argument("--fp32", action="store_true", help="render in fp32 (default fp16: ~1.4x faster, PSNR ~50 dB vs fp32)")
    p.add_argument("--crf", type=int, default=16)
    p.add_argument("--preset", default="medium")
    p.add_argument("--device-id", type=int, default=0)
    p.add_argument("--review", action="store_true")
    p.add_argument("--analyze", action="store_true")
    p.add_argument("--dump-motion", help="optional .npz path to save the generated 25fps motion")
    return p.parse_args()


def setup_weights(repo: Path):
    from huggingface_hub import hf_hub_download
    w = repo / "pretrained_weights"
    for hf_repo, f, sub in WEIGHTS:
        dst = (w / sub / f) if sub else (w / f)
        if dst.exists() and dst.stat().st_size > 0:
            log(f"ok   {dst.relative_to(repo)} ({dst.stat().st_size/1e6:.1f} MB)")
            continue
        p = hf_hub_download(hf_repo, f, local_dir=str(w / sub) if sub else str(w))
        log(f"got  {p} ({os.path.getsize(p)/1e6:.1f} MB)")


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)


def gaussian_smooth(x, sigma, axis=0):
    """x: np array, smooth along axis with reflect padding"""
    import numpy as np
    if sigma <= 0:
        return x
    r = int(math.ceil(3 * sigma))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    x = np.moveaxis(x, axis, 0)
    pad = np.pad(x, [(r, r)] + [(0, 0)] * (x.ndim - 1), mode="reflect")
    out = np.zeros_like(x, dtype=np.float64)
    for i, kv in enumerate(k):
        out += kv * pad[i:i + x.shape[0]]
    return np.moveaxis(out.astype(x.dtype), 0, axis)


def interp_frames(arr, pos):
    """arr: (N, ...) motion at 25 fps; pos: float indices -> linear interpolation (clamped)"""
    import numpy as np
    pos = np.clip(pos, 0, arr.shape[0] - 1)
    i0 = np.floor(pos).astype(int)
    i1 = np.minimum(i0 + 1, arr.shape[0] - 1)
    w = (pos - i0).reshape((-1,) + (1,) * (arr.ndim - 1))
    return arr[i0] * (1 - w) + arr[i1] * w


def main():
    args = parse_args()
    repo = Path(args.repo).resolve()
    if args.setup:
        setup_weights(repo)
        return
    if not (args.image and args.audio and args.out):
        sys.exit("--image, --audio and --out are required (or --setup)")

    # --- environment for the JoyVASA code -------------------------------------------------------
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")  # rich prints emoji; cp1255 console crashes
        except Exception:
            pass
    if platform.system() == "Windows":
        import pathlib
        pathlib.PosixPath = pathlib.WindowsPath  # JoyVASA checkpoint pickles PosixPath objects
    sys.path.insert(0, str(repo))
    import warnings
    warnings.filterwarnings("ignore")

    import numpy as np
    import cv2
    import torch
    import torch.nn.functional as F

    if not torch.cuda.is_available():
        sys.exit("CUDA GPU not available (need torch built for cu128 on RTX 50xx)")
    torch.cuda.set_device(args.device_id)
    log(f"torch {torch.__version__} | GPU: {torch.cuda.get_device_name(args.device_id)}")

    from src.config.inference_config import InferenceConfig
    from src.config.crop_config import CropConfig
    from src.live_portrait_wmg_wrapper import LivePortraitWrapper
    from src.utils.cropper import Cropper
    from src.utils.camera import get_rotation_matrix
    from src.utils.crop import prepare_paste_back
    from src.utils.helper import calc_motion_multiplier
    from src.utils.retargeting_utils import calc_lip_close_ratio, calc_eye_close_ratio

    t_start = time.time()
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmpdir = Path(tempfile.mkdtemp(prefix="joyvasa_"))

    # --- audio: decode to 16 kHz mono for the audio encoder ---------------------------------------
    wav16 = tmpdir / "audio16k.wav"
    run(["ffmpeg", "-v", "error", "-y", "-i", args.audio, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav16)])
    import soundfile as sf
    a16, _ = sf.read(str(wav16), dtype="float32")
    duration = len(a16) / 16000.0
    wav16_motion = wav16
    if args.dither_db > -200:
        rng = np.random.default_rng(args.seed)
        sf.write(str(tmpdir / "audio16k_dither.wav"),
                 a16 + rng.standard_normal(len(a16)).astype(np.float32) * 10 ** (args.dither_db / 20), 16000)
        wav16_motion = tmpdir / "audio16k_dither.wav"
    n_out = int(round(duration * args.fps))
    log(f"audio {duration:.3f} s -> {n_out} frames @ {args.fps} fps")

    # --- image ---------------------------------------------------------------------------------------
    img_bgr = cv2.imdecode(np.fromfile(args.image, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img_bgr is None:
        sys.exit(f"cannot read image {args.image}")
    img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    H, W = img_rgb.shape[:2]
    if H % 2 or W % 2:  # yuv420p needs even dimensions
        img_rgb = img_rgb[: H - H % 2, : W - W % 2].copy()
        log(f"WARNING: odd image size {W}x{H} cropped to {img_rgb.shape[1]}x{img_rgb.shape[0]}")
        H, W = img_rgb.shape[:2]

    # --- models ------------------------------------------------------------------------------------
    inf_cfg = InferenceConfig()
    inf_cfg.device_id = args.device_id
    inf_cfg.flag_use_half_precision = not args.fp32
    inf_cfg.flag_do_torch_compile = False
    crop_cfg = CropConfig()
    crop_cfg.det_thresh = args.det_thresh
    crop_cfg.scale = args.crop_scale
    crop_cfg.vx_ratio = args.crop_vx
    crop_cfg.vy_ratio = args.crop_vy
    crop_cfg.device_id = args.device_id

    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    wrapper = LivePortraitWrapper(inference_cfg=inf_cfg)
    cropper = Cropper(crop_cfg=crop_cfg)
    device = wrapper.device
    log(f"models loaded in {time.time()-t0:.1f} s")

    # --- source face -------------------------------------------------------------------------------
    crop_info = cropper.crop_source_image(img_rgb, crop_cfg)
    if crop_info is None:
        sys.exit("No face detected. Try --det-thresh 0.05 or a larger/clearer face.")
    source_lmk = crop_info["lmk_crop"]  # 203 landmarks in ORIGINAL image coords
    I_s = wrapper.prepare_source(crop_info["img_crop_256x256"])
    x_s_info = wrapper.get_kp_info(I_s)
    x_c_s = x_s_info["kp"]
    R_s = get_rotation_matrix(x_s_info["pitch"], x_s_info["yaw"], x_s_info["roll"])
    f_s = wrapper.extract_feature_3d(I_s)
    x_s = wrapper.transform_keypoint(x_s_info)
    src_lip_ratio = float(calc_lip_close_ratio(source_lmk[None])[0, 0])
    log(f"face found; source lip-open ratio {src_lip_ratio:.3f}")

    # LivePortrait lip retargeting: keypoint delta that brings the source's (open) mouth to lip-ratio 0.
    lip_close_full = None
    lip_close = 1.0 if args.lip_normalize else args.lip_close
    comb = wrapper.calc_combined_lip_ratio([0.0], source_lmk)
    if comb[0][0] >= inf_cfg.lip_normalize_threshold:
        lip_close_full = wrapper.retarget_lip(x_s, comb)
        log(f"source mouth open -> lip-close delta strength {lip_close} (speech), "
            f"{'1.0 in pauses' if not args.no_silence_close else 'no silence gate'}")

    # silence gate at output frame times: w=1 inside pauses >= silence_min, ramps of ~0.1 s
    n_win = max(1, int(round(16000 / args.fps)))
    rms_o = np.array([np.sqrt(np.mean(a16[max(0, int(k * 16000 / args.fps) - n_win // 2):
                                          int(k * 16000 / args.fps) + n_win // 2 + 1] ** 2) + 1e-12)
                      for k in range(n_out)])
    loud = np.percentile(rms_o, 95)
    silent = 20 * np.log10(rms_o / loud) < args.silence_db
    gate = np.zeros(n_out)
    if not args.no_silence_close:
        k = 0
        min_len = int(round(args.silence_min * args.fps))
        lead_in = int(round(0.10 * args.fps))  # start opening ~100 ms before speech resumes
        while k < n_out:
            if silent[k]:
                j = k
                while j < n_out and silent[j]:
                    j += 1
                if j - k >= min_len or k == 0 or j == n_out:
                    gate[k:max(k, j - lead_in) if j < n_out else j] = 1.0
                k = j
            else:
                k += 1
        gate = np.clip(gaussian_smooth(gate, 0.05 * args.fps), 0, 1)
    close_strength = lip_close + (1.0 - lip_close) * gate  # per output frame

    # procedural blinks (JoyVASA's motion contains none for this face): LivePortrait eye retargeting
    blink = np.zeros(n_out)
    eye_close_delta = None
    if args.blink_every > 0:
        c_s_eyes = calc_eye_close_ratio(source_lmk[None])
        eye_target = lambda r: wrapper.calc_combined_eye_ratio([[r]], source_lmk)  # noqa: E731
        eye_close_delta = (wrapper.retarget_eye(x_s, eye_target(0.0)) -
                           wrapper.retarget_eye(x_s, eye_target(float(c_s_eyes.mean()))))
        rng_b = np.random.default_rng(args.seed + 1)
        t_b = rng_b.uniform(0.8, 2.0)
        shape_t = np.array([0.0, 0.07, 0.12, 0.27])  # close 70 ms, hold 50 ms, open 150 ms
        shape_v = np.array([0.0, 1.0, 1.0, 0.0])
        while t_b < duration - 0.3:
            tt = np.arange(n_out) / args.fps - t_b
            inside = (tt >= 0) & (tt <= shape_t[-1])
            blink[inside] = np.maximum(blink[inside], np.interp(tt[inside], shape_t, shape_v))
            t_b += args.blink_every * rng_b.uniform(0.6, 1.4)
        blink *= args.blink_depth

    # --- motion generation (25 fps) ------------------------------------------------------------------
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    t0 = time.time()
    ns = SimpleNamespace(audio=str(wav16_motion), cfg_mode="incremental", cfg_cond=None,
                         cfg_scale=args.cfg_scale, is_smooth_motion=(args.pose_mode == "repo"))
    mot = wrapper.gen_motion_sequence(ns)
    m = mot["motion"]
    exp = np.concatenate([d["exp"] for d in m], 0).astype(np.float64)        # (N,21,3)
    scale = np.concatenate([d["scale"] for d in m], 0).astype(np.float64)    # (N,1)
    tr = np.concatenate([d["t"] for d in m], 0).astype(np.float64)           # (N,3)
    ang = np.concatenate([np.concatenate([d["pitch"], d["yaw"], d["roll"]], 1) for d in m], 0).astype(np.float64)  # (N,3) deg
    n25 = exp.shape[0]
    log(f"motion generated: {n25} frames @25fps in {time.time()-t0:.1f} s")

    if args.dump_motion:
        np.savez(args.dump_motion, exp=exp, scale=scale, t=tr, ang=ang)

    # pose post-processing
    if args.pose_mode == "smooth":
        ang = gaussian_smooth(ang, args.pose_sigma)
        tr = gaussian_smooth(tr, args.pose_sigma)
        scale = gaussian_smooth(scale, args.pose_sigma)
    elif args.pose_mode == "none":
        ang[:] = ang[0]
        tr[:] = tr[0]
        scale[:] = scale[0]
    if args.pose_scale != 1.0:
        ang = ang[0] + (ang - ang[0]) * args.pose_scale
        tr = tr[0] + (tr - tr[0]) * args.pose_scale
        scale = scale[0] + (scale - scale[0]) * args.pose_scale
    if args.exp_sigma > 0:
        non_lip = [i for i in range(21) if i not in LIP_IDX]
        exp[:, non_lip] = gaussian_smooth(exp[:, non_lip], args.exp_sigma)
    if args.lip_gain != 1.0:
        mu = exp[:, LIP_IDX].mean(0, keepdims=True)
        exp[:, LIP_IDX] = mu + (exp[:, LIP_IDX] - mu) * args.lip_gain

    # resample 25 fps -> output fps. JoyVASA pads 1280 samples (80 ms) of silence before the audio,
    # so motion frame j corresponds to audio time j/25 - 0.08 s.
    gen_fps = float(wrapper.fps)
    pad_s = 0.0 if args.no_pad_compensation else 1280 / 16000.0
    t_out = np.arange(n_out) / args.fps
    pos = (t_out + pad_s + args.av_offset) * gen_fps
    exp_o = interp_frames(exp, pos)
    scale_o = interp_frames(scale, pos)
    tr_o = interp_frames(tr, pos)
    ang_o = interp_frames(ang, pos)

    def T(x):
        return torch.from_numpy(np.ascontiguousarray(x)).float().to(device)

    # --- GPU paste-back setup ---------------------------------------------------------------------------
    M_c2o = crop_info["M_c2o"].astype(np.float64)
    M_o2c = np.linalg.inv(M_c2o)
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float64)
    u = M_o2c[0, 0] * xs + M_o2c[0, 1] * ys + M_o2c[0, 2]
    v = M_o2c[1, 0] * xs + M_o2c[1, 1] * ys + M_o2c[1, 2]
    dsize = crop_cfg.dsize  # 512
    grid = np.stack([u / (dsize - 1) * 2 - 1, v / (dsize - 1) * 2 - 1], -1)[None]
    grid_t = T(grid)
    mask = prepare_paste_back(inf_cfg.mask_crop, crop_info["M_c2o"], dsize=(W, H))  # HxWx3 in [0,1]
    mask_t = T(mask).permute(2, 0, 1)[None]
    src_t = T(img_rgb.astype(np.float32)).permute(2, 0, 1)[None]
    # bounding box of the pasted region (only that part changes): speeds up blending
    nz = np.argwhere(mask[..., 0] > 0)
    y0, x0 = nz.min(0)
    y1, x1 = nz.max(0) + 1

    # --- ffmpeg writer ---------------------------------------------------------------------------------
    vcodec = ["-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf), "-pix_fmt", "yuv420p",
              "-profile:v", "high", "-movflags", "+faststart"]
    ff_cmd = ["ffmpeg", "-v", "error", "-y",
              "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-framerate", f"{args.fps}", "-i", "-",
              "-i", args.audio, "-map", "0:v:0", "-map", "1:a:0", *vcodec,
              "-c:a", "aac", "-b:a", "192k", "-t", f"{n_out/args.fps:.6f}", str(out_path)]
    ff = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)
    q = queue.Queue(maxsize=16)

    def writer():
        while True:
            fr = q.get()
            if fr is None:
                break
            ff.stdin.write(fr.tobytes())

    wt = threading.Thread(target=writer, daemon=True)
    wt.start()

    analyze = args.analyze
    if analyze:  # run LivePortrait's 203-pt landmark model on the GPU (CPU onnxruntime is ~100-200 ms/frame)
        try:
            import onnx
            from onnx2torch import convert as onnx2torch_convert
            lmk_net = onnx2torch_convert(onnx.load(crop_cfg.landmark_ckpt_path)).to(device).eval()

            def _lmk_run_gpu(inp):
                with torch.no_grad():
                    return [o.float().cpu().numpy() for o in lmk_net(torch.from_numpy(inp).to(device))]
            cropper.human_landmark_runner._run = _lmk_run_gpu
        except Exception as e:  # noqa
            log(f"onnx2torch unavailable ({e}); landmark analysis on CPU (slow)")
    lip_series, eye_series = [], []
    prev_lmk = source_lmk.copy()
    review_frames = {}
    review_idx = set(np.linspace(0, n_out - 1, 8).round().astype(int).tolist()) if args.review else set()
    mouth_idx = set(np.linspace(0, n_out - 1, 16).round().astype(int).tolist()) if args.review else set()
    mouth_frames = {}

    # --- render loop ---------------------------------------------------------------------------------------
    R_d_0 = None
    x_d_0_new = None
    motion_multiplier = 1.0
    x_s_exp, x_s_scale, x_s_t = x_s_info["exp"], x_s_info["scale"], x_s_info["t"]
    exp0 = T(exp_o[0:1])
    scale0 = T(scale_o[0:1])
    t0v = T(tr_o[0:1])
    t_render = time.time()
    with torch.no_grad():
        for k in range(n_out):
            a = T(ang_o[k:k + 1])
            R_d = get_rotation_matrix(a[:, 0:1], a[:, 1:2], a[:, 2:3])
            if R_d_0 is None:
                R_d_0 = R_d
            R_new = (R_d @ R_d_0.permute(0, 2, 1)) @ R_s
            e = T(exp_o[k:k + 1])
            delta_new = x_s_exp + (e - exp0)
            delta_new[:, LIP_IDX, :] = e[:, LIP_IDX, :]
            scale_new = x_s_scale * (T(scale_o[k:k + 1]) / scale0)
            t_new = x_s_t + (T(tr_o[k:k + 1]) - t0v)
            t_new[..., 2] = 0
            x_d = scale_new * (x_c_s @ R_new + delta_new) + t_new
            if args.driving_option == "expression-friendly":
                if x_d_0_new is None:
                    x_d_0_new = x_d
                    motion_multiplier = calc_motion_multiplier(x_s, x_d_0_new)
                x_d = (x_d - x_d_0_new) * motion_multiplier + x_s
            if not args.no_stitching:
                x_d = wrapper.stitching(x_s, x_d)
            if lip_close_full is not None and close_strength[k] > 0:
                x_d = x_d + lip_close_full * float(close_strength[k])
            if eye_close_delta is not None and blink[k] > 0:
                x_d = x_d + eye_close_delta * float(blink[k])
            x_d = x_s + (x_d - x_s) * args.driving_multiplier
            out = wrapper.warp_decode(f_s, x_s, x_d)["out"].float()  # 1x3x512x512 in [0,1]
            warped = F.grid_sample(out.clamp(0, 1) * 255.0, grid_t[:, y0:y1, x0:x1], mode="bilinear",
                                   padding_mode="zeros", align_corners=True)
            frame = src_t.clone()
            mk = mask_t[:, :, y0:y1, x0:x1]
            frame[:, :, y0:y1, x0:x1] = mk * warped + (1 - mk) * src_t[:, :, y0:y1, x0:x1]
            fr = frame[0].permute(1, 2, 0).round().clamp(0, 255).to(torch.uint8).cpu().numpy()
            q.put(fr)
            if analyze:
                lmk = cropper.human_landmark_runner.run(fr, prev_lmk)
                prev_lmk = lmk
                lip_series.append(float(calc_lip_close_ratio(lmk[None])[0, 0]))
                eye_series.append(float(calc_eye_close_ratio(lmk[None])[0].mean()))
            if k in review_idx:
                review_frames[k] = cv2.resize(fr, (W // 4, H // 4), interpolation=cv2.INTER_AREA)
            if k in mouth_idx:
                mouth_frames[k] = fr
            if k % 100 == 0:
                log(f"frame {k}/{n_out}")
    q.put(None)
    wt.join()
    ff.stdin.close()
    rc = ff.wait()
    if rc != 0:
        sys.exit(f"ffmpeg failed ({rc})")
    t_render = time.time() - t_render
    peak_alloc = torch.cuda.max_memory_allocated() / 2**20
    peak_res = torch.cuda.max_memory_reserved() / 2**20
    total = time.time() - t_start
    log(f"rendered {n_out} frames in {t_render:.1f} s ({n_out/t_render:.1f} fps); total {total:.1f} s; "
        f"torch peak alloc {peak_alloc:.0f} MiB / reserved {peak_res:.0f} MiB")
    log(f"wrote {out_path}")

    stats = dict(frames=n_out, fps=args.fps, duration=duration, render_s=round(t_render, 2), total_s=round(total, 2),
                 torch_peak_alloc_mib=round(peak_alloc), torch_peak_reserved_mib=round(peak_res),
                 settings={k: v for k, v in vars(args).items()})

    stem = out_path.with_suffix("")
    # --- review strips -------------------------------------------------------------------------------------
    if args.review:
        keys = sorted(review_frames)
        cv2.imwrite(str(stem) + "_frames_strip.jpg",
                    cv2.cvtColor(np.concatenate([review_frames[k] for k in keys], 1), cv2.COLOR_RGB2BGR),
                    [cv2.IMWRITE_JPEG_QUALITY, 90])
        mouth_pts = source_lmk[[48, 66, 90, 102]] if source_lmk.shape[0] > 102 else source_lmk
        cx, cy = mouth_pts[:, 0].mean(), mouth_pts[:, 1].mean()
        mw = max(np.ptp(source_lmk[[48, 66], 0]) * 2.0, 120)
        mh = mw * 0.75
        cy += mh * 0.12  # include the chin, drop the nostrils
        mx0, my0 = int(max(cx - mw / 2, 0)), int(max(cy - mh / 2, 0))
        mx1, my1 = int(min(cx + mw / 2, W)), int(min(cy + mh / 2, H))
        tiles = []
        for k in sorted(mouth_frames):
            c = cv2.resize(mouth_frames[k][my0:my1, mx0:mx1], (240, int(240 * (my1 - my0) / (mx1 - mx0))))
            cv2.putText(c, f"{k/args.fps:.2f}s", (6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 0), 2)
            tiles.append(c)
        rows = [np.concatenate(tiles[i:i + 8], 1) for i in range(0, len(tiles), 8)]
        if len(rows) > 1 and rows[-1].shape[1] != rows[0].shape[1]:
            rows[-1] = np.pad(rows[-1], ((0, 0), (0, rows[0].shape[1] - rows[-1].shape[1]), (0, 0)))
        cv2.imwrite(str(stem) + "_mouth_strip.jpg", cv2.cvtColor(np.concatenate(rows, 0), cv2.COLOR_RGB2BGR),
                    [cv2.IMWRITE_JPEG_QUALITY, 90])
        log("wrote review strips")

    # --- lip-sync proxy ------------------------------------------------------------------------------------
    if analyze:
        hop = 16000 / args.fps
        rms = np.array([np.sqrt(np.mean(a16[int(k * hop):int((k + 1) * hop)] ** 2) + 1e-12) for k in range(n_out)])
        lip = np.array(lip_series)
        eye = np.array(eye_series)
        closed = eye < 0.5 * np.median(eye)  # blink = eye-open ratio below half of its median
        n_blinks = int(np.sum(closed[1:] & ~closed[:-1]) + (1 if closed[0] else 0))

        def pear(x, y):
            x = x - x.mean(); y = y - y.mean()
            return float((x * y).sum() / (np.sqrt((x * x).sum() * (y * y).sum()) + 1e-12))
        lags = {}
        for lag in range(-8, 9):  # lag>0: mouth trails audio by lag frames
            if lag >= 0:
                lags[lag] = pear(rms[: n_out - lag], lip[lag:])
            else:
                lags[lag] = pear(rms[-lag:], lip[: n_out + lag])
        best = max(lags, key=lags.get)
        rms_db = 20 * np.log10(rms / rms.max())
        silent = rms_db < -35
        speech = ~silent
        lead = np.argmax(speech) if speech.any() else n_out          # frames of leading silence
        trail = np.argmax(speech[::-1]) if speech.any() else n_out   # frames of trailing silence
        r2 = lambda v: round(float(v), 3)  # noqa: E731
        res = dict(pearson_rms_lag0=r2(lags[0]), best_lag_frames=best, best_lag_ms=round(best * 1000 / args.fps),
                   pearson_rms_best=r2(lags[best]),
                   pearson_logrms_lag0=r2(pear(np.log(rms + 1e-3), lip)),
                   # frames where the silence gate is off: measures JoyVASA's own audio->lip coupling
                   pearson_rms_ungated_frames=r2(pear(rms[gate < 0.01], lip[gate < 0.01])) if (gate < 0.01).sum() > 10 else None,
                   ungated_frames=int((gate < 0.01).sum()),
                   lip_open_source=r2(src_lip_ratio),
                   lip_open_leading_silence=r2(lip[:lead].mean()) if lead > 0 else None,
                   lip_open_trailing_silence=r2(lip[n_out - trail:].mean()) if trail > 0 else None,
                   lip_open_speech_mean=r2(lip[speech].mean()) if speech.any() else None,
                   lip_open_speech_p10_p90=[r2(np.percentile(lip[speech], 10)), r2(np.percentile(lip[speech], 90))]
                   if speech.any() else None,
                   eye_open_median=r2(np.median(eye)), eye_open_min=r2(eye.min()), blinks=n_blinks,
                   lags={str(k): r2(v) for k, v in lags.items()})
        stats["lipsync"] = res
        with open(str(stem) + "_lipsync.csv", "w") as f:
            f.write("frame,time_s,lip_open_ratio,eye_open_ratio,audio_rms_db,lip_close_strength\n")
            for k in range(n_out):
                f.write(f"{k},{k/args.fps:.4f},{lip[k]:.4f},{eye[k]:.4f},{rms_db[k]:.2f},{close_strength[k]:.3f}\n")
        log(f"lip-sync proxy: {json.dumps(res)}")
    with open(str(stem) + "_run.json", "w") as f:
        json.dump(stats, f, indent=2, default=str)
    try:
        for p in tmpdir.iterdir():
            p.unlink()
        tmpdir.rmdir()
    except Exception:
        pass


if __name__ == "__main__":
    main()
