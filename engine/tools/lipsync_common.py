"""Small shared helpers for the lip-sync tools (sync_metric.py, lipsync_eval.py, lipsync.py).

Pure standard library: safe to import from any venv.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # .../free-avatar-test


def log(tag, msg):
    print(f"[{tag} {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def gpu_free_mb():
    """Free / total VRAM of GPU 0 from nvidia-smi (None if nvidia-smi is missing)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free,memory.total,memory.used",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=20).stdout
        free, total, used = (int(x) for x in out.strip().splitlines()[0].split(","))
        return free, total, used
    except Exception:  # noqa: BLE001
        return None


def wait_gpu(need_mb, tag="gpu", timeout_s=3600, poll_s=15):
    """Block until nvidia-smi reports >= need_mb free (the GPU is shared with other jobs).
    Returns the free MB seen; raises TimeoutError after timeout_s."""
    t0 = time.time()
    warned = False
    while True:
        g = gpu_free_mb()
        if g is None:
            return None
        if g[0] >= need_mb:
            if warned:
                log(tag, f"GPU has {g[0]} MB free now, starting")
            return g[0]
        if time.time() - t0 > timeout_s:
            raise TimeoutError(f"GPU never had {need_mb} MB free within {timeout_s}s (last: {g[0]} MB free)")
        if not warned:
            log(tag, f"waiting for {need_mb} MB free VRAM (now {g[0]} of {g[1]} MB free)")
            warned = True
        time.sleep(poll_s)


def ffprobe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def video_info(path):
    j = ffprobe(path)
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    num, den = (int(x) for x in v["r_frame_rate"].split("/"))
    fps = num / den
    dur = float(v.get("duration") or j["format"]["duration"])
    nb = int(v["nb_frames"]) if v.get("nb_frames", "N/A") not in ("N/A", None) else int(round(dur * fps))
    has_audio = any(s["codec_type"] == "audio" for s in j["streams"])
    return {"w": int(v["width"]), "h": int(v["height"]), "fps": fps, "duration": dur, "frames": nb,
            "has_audio": has_audio, "pix_fmt": v.get("pix_fmt")}


def relaunch_in_venv(venv_py, script, env_extra=None):
    """Re-run `script` with the same argv in the given venv python (with -I), unless already there."""
    venv_py = Path(venv_py)
    if Path(sys.executable).resolve() == venv_py.resolve():
        return
    if not venv_py.exists():
        sys.exit(f"venv python not found: {venv_py}")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", **(env_extra or {}))
    sys.exit(subprocess.call([str(venv_py), "-I", str(Path(script).resolve()), *sys.argv[1:]], env=env))
