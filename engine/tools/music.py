"""Local instrumental music bed: ACE-Step 1.5 (turbo 2B DiT + 5Hz LM 1.7B) -> 48 kHz stereo WAV at -16 LUFS.

Usage (any Python works: if it is not the music venv, the script re-launches itself in envs/music):

  python -I tools/music.py --out work/x/music/bed.wav --seconds 45 [--bpm 100] \
      [--style "modern minimal tech, soft synth plucks, light drums, uplifting, no vocals"] [--seed N] [--takes 3]

  python -I tools/music.py --analyze some.wav [more.wav ...]      # objective QA only (no generation)

Outputs (for --out bed.wav --takes 3):
  bed_take1.wav .. bed_take3.wav   every take: instrumental, 48 kHz stereo 16-bit, exactly --seconds long
                                   (generated ~5 s longer, leading near-silence trimmed, 1.5 s cosine fade-out),
                                   normalized to -16 LUFS integrated, true peak <= -1 dBTP (lookahead limiter
                                   only if a take would exceed it)
  bed_takeN.json / bed_takeN.png  settings, seed, ACE-Step LM metadata (caption it wrote, key, bpm), timings,
                                   VRAM peak, objective analysis; spectrogram + loudness + centroid + beat plot
  bed.wav / bed.json               copy of the best take by the objective score (see score() below) + a summary
                                   of all takes. Listen to all takes anyway: the score only catches faults.
With --takes 1 only bed.wav/.json/.png are written.

Options:
  --seconds S        output length (default 45). Generation length is S + 5 s (ACE-Step range 10..600 s).
  --bpm N            tempo given to ACE-Step (default 100). --key "G major" / --timesig 4 are optional too.
  --style TEXT       caption for ACE-Step, used verbatim (the LM still plans structure/metas and the audio codes).
  --cot-caption      let the 5Hz LM rewrite the caption (official default). Off here: in testing it turned
                     "minimal tech explainer, no vocals" into "tropical house ... chopped vocal samples".
                     The caption actually used is saved in the JSON (generation.lm_metadata).
  --seed N           seed of take 1; take i uses N+i-1 (default: random, recorded in the JSON).
  --lm 1.7B|none     5Hz LM planner (default 1.7B, the model the official repo ships; "none" = DiT only,
                     faster, usually less structured). --lm-backend vllm|pt (default vllm).
  --steps 8          turbo diffusion steps (official default 8).
  --offload          keep VAE/text encoder on the CPU when idle (lower VRAM, slower) in the "full" profile.
  --lufs -16         loudness target.  --fade 1.5  fade-out seconds.
  --no-whisper       skip the faster-whisper vocal check (it runs in envs/asr).
  --keep-raw         also keep the untrimmed, un-normalized ACE-Step output (<stem>_takeN_raw.wav).

GPU / fallback (the GPU may be shared with other jobs):
  --profile auto|full|lm-pt-offload|dit-only-offload   (default auto)
      full             LM 1.7B on nano-vllm + DiT, nothing offloaded. Measured peak 11.96 GB allocated /
                       12.44 GB reserved (45 s); started only with >= 12.5 GB free. ~4-7 s per 45 s take.
      lm-pt-offload    LM 1.7B on plain PyTorch + CPU offload; measured 8.61 / 8.67 GB, ~14 s per 25 s take.
      dit-only-offload no LM (DiT only) + CPU offload; measured 6.02 / 6.15 GB, ~4.4 s per 25 s take; less
                       structured music (no LM plan). Tried last whatever the free VRAM.
  auto picks the first profile that fits the free VRAM reported by nvidia-smi (--wait-gpu S waits up to S
  seconds for room for "full"). Each attempt runs in a fresh worker process; if it dies with CUDA
  out-of-memory or a CUDA fault (an "illegal memory access" poisons the process), the next profile is tried
  and the takes already finished are kept. The profile of every take is in its JSON ("generation.profile").

Vocal check (analysis.vocals), and its limits:
  1. faster-whisper medium (multilingual, language auto-detect, no VAD) transcribes the take. Segments with
     no_speech_prob < 0.3, avg_logprob > -1.2 and >= 3 words of which >= 50 % distinct count as
     "speech-like". Calibration (6 instrumental takes + 1 ACE-Step take with sung English lyrics): the sung
     lyrics came out word-for-word with no_speech 0.11 / logprob -0.81; instrumental hallucinations
     ("Thanks for watching!", "I'm going to go ahead and get started.", repeated Khmer glyphs) had
     no_speech >= 0.36, or logprob <= -1.6, or one repeated token. Limits: wordless vocals ("ooh", vocal
     chops, choirs) give no words and are NOT detected; heavily processed or buried vocals can be missed;
     non-English hallucinations remain possible. Listen before publishing.
  2. pitch_glide_ratio: pyin f0 (110-880 Hz) on the harmonic part; share of voiced frames whose pitch moves
     2-60 cents per 16 ms frame. It did NOT separate the sung control (0.23) from instrumentals (0.23-0.42:
     plucks with reverb and portamento score high), so it is reported for information only.
  likely_vocals = whisper speech-like segments exist (pitch_glide_ratio is reported, not used for the verdict).

Paths: ACE-Step code + checkpoints in audio/tools/ACE-Step-1.5 (checkpoints/ = official layout), venv in
envs/music. Override with ACESTEP_DIR / MUSIC_PY / ASR_PY environment variables. Runs offline
(HF_HUB_OFFLINE=1) once the checkpoints are present.
"""
import argparse
import json
import math
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # .../free-avatar-test
ACE_DIR = Path(os.environ.get("ACESTEP_DIR", ROOT / "audio" / "tools" / "ACE-Step-1.5")).resolve()
VENV_PY = Path(os.environ.get("MUSIC_PY", ROOT / "envs" / "music" / "Scripts" / "python.exe"))
ASR_PY = Path(os.environ.get("ASR_PY", ROOT / "envs" / "asr" / "Scripts" / "python.exe"))
SR = 48000
DEFAULT_STYLE = "modern minimal tech, soft synth plucks, light drums, uplifting, no vocals"
WHISPER_MODEL = "Systran/faster-whisper-medium"
EXTRA_GEN_S = 5.0

PROFILES = {  # memory profiles; "full" uses the CLI settings (default LM 1.7B on vllm, no offload)
    "full": {"lm": None, "lm_backend": None, "offload": None, "min_free_gb": 12.5},  # measured peak 12.44 GB reserved
    "lm-pt-offload": {"lm": None, "lm_backend": "pt", "offload": True, "min_free_gb": 9.0},  # measured 8.67 GB
    "dit-only-offload": {"lm": "none", "lm_backend": None, "offload": True, "min_free_gb": 0.0},  # last resort; measured 6.15 GB
}
CHAIN = ["full", "lm-pt-offload", "dit-only-offload"]  # fallback order on CUDA OOM / CUDA faults


def log(*a):
    print(*a, flush=True)


# ----------------------------------------------------------------------------------------------- audio utils
def db(x):
    return 20 * math.log10(max(float(x), 1e-12))


def true_peak(x):
    """4x oversampled peak (dBTP approximation) of a [ch, n] array."""
    import numpy as np
    from scipy.signal import resample_poly
    up = resample_poly(x, 4, 1, axis=-1)
    return db(np.max(np.abs(up)))


def lufs(x, sr=SR):
    import numpy as np
    import pyloudnorm as pyln
    data = x.T if x.ndim == 2 else x
    if data.shape[0] < int(0.4 * sr):
        data = np.pad(data, ((0, int(0.4 * sr) - data.shape[0]),) + ((0, 0),) * (data.ndim - 1))
    return float(pyln.Meter(sr).integrated_loudness(data))


def limiter(x, ceiling_db=-1.0, sr=SR, look_ms=5.0):
    """Lookahead brickwall-ish limiter on [ch, n]: gain = smoothed min over +-look_ms of ceiling/peak."""
    import numpy as np
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    from scipy.signal import resample_poly
    n = x.shape[1]
    up = np.abs(resample_poly(x, 4, 1, axis=1)).max(0)
    pk = up[: n * 4].reshape(n, 4).max(1)
    ceil = 10 ** (ceiling_db / 20)
    g = np.minimum(1.0, ceil / np.maximum(pk, 1e-9))
    w = max(1, int(look_ms / 1000 * sr))
    g = minimum_filter1d(g, size=2 * w + 1)
    g = uniform_filter1d(g, size=w + 1)
    return x * g[None, :]


def normalize(x, target_lufs, ceiling_db=-1.0):
    """Gain to target integrated loudness; limiter if the true peak would exceed the ceiling."""
    info = {"limited": False}
    for _ in range(3):
        L = lufs(x)
        x = x * 10 ** ((target_lufs - L) / 20)
        tp = true_peak(x)
        if tp <= ceiling_db + 0.05:
            break
        info["limited"] = True
        x = limiter(x, ceiling_db - 0.3)
    info["lufs"] = round(lufs(x), 2)
    info["true_peak_dbtp"] = round(true_peak(x), 2)
    return x, info


def fit_length(x, seconds, fade_s, sr=SR, lead_db=-50.0, max_lead_s=3.0):
    """Trim leading near-silence (<= max_lead_s), cut to exactly `seconds`, 10 ms fade-in, cosine fade-out."""
    import numpy as np
    mono = x.mean(0)
    hop = int(0.01 * sr)
    nfr = len(mono) // hop
    rms = np.sqrt(np.mean(mono[: nfr * hop].reshape(nfr, hop) ** 2, axis=1) + 1e-12)
    loud = np.nonzero(20 * np.log10(rms) > lead_db)[0]
    lead = int(min(loud[0] * hop if len(loud) else 0, max_lead_s * sr))
    lead = max(0, lead - int(0.02 * sr))
    x = x[:, lead:]
    n = int(round(seconds * sr))
    looped = False
    if x.shape[1] < n:  # model returned less than asked: crossfade-loop the material (1 s crossfade)
        looped = True
        xf = int(1.0 * sr)
        while x.shape[1] < n:
            a, b = x, x
            ramp = np.linspace(0, 1, xf)[None, :]
            mid = a[:, -xf:] * np.cos(ramp * np.pi / 2) + b[:, :xf] * np.sin(ramp * np.pi / 2)
            x = np.concatenate([a[:, :-xf], mid, b[:, xf:]], axis=1)
    x = x[:, :n].copy()
    fi = int(0.01 * sr)
    x[:, :fi] *= np.linspace(0, 1, fi)[None, :]
    fo = int(fade_s * sr)
    x[:, -fo:] *= (0.5 * (1 + np.cos(np.linspace(0, np.pi, fo))))[None, :]
    return x, {"lead_trim_s": round(lead / sr, 3), "looped": looped}


def write_wav(path, x, sr=SR):
    import soundfile as sf
    sf.write(str(path), x.T.astype("float32"), sr, subtype="PCM_16")


def read_wav(path):
    import numpy as np
    import soundfile as sf
    d, sr = sf.read(str(path), always_2d=True, dtype="float32")
    x = d.T
    if sr != SR:
        from scipy.signal import resample_poly
        g = math.gcd(sr, SR)
        x = resample_poly(x, SR // g, sr // g, axis=1).astype(np.float32)
    if x.shape[0] == 1:
        x = np.vstack([x, x])
    return x


# ----------------------------------------------------------------------------------------------- analysis
def whisper_check(paths, device="cuda"):
    """Run faster-whisper medium in envs/asr on all paths (one model load). Returns {path: result}."""
    code = r'''
import sys, os, json
sys.stdout.reconfigure(encoding="utf-8")
site = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
for sub in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
    b = os.path.join(site, sub, "bin")
    if os.path.isdir(b):
        os.add_dll_directory(b); os.environ["PATH"] = b + os.pathsep + os.environ.get("PATH", "")
from faster_whisper import WhisperModel
dev = sys.argv[1]
m = WhisperModel(sys.argv[2], device=dev, compute_type="float16" if dev == "cuda" else "int8")
out = {}
for p in sys.argv[3:]:
    segs, info = m.transcribe(p, beam_size=1, vad_filter=False, condition_on_previous_text=False, temperature=0.0)
    S = [dict(start=round(s.start, 2), end=round(s.end, 2), text=s.text.strip(),
              no_speech_prob=round(s.no_speech_prob, 3), avg_logprob=round(s.avg_logprob, 3)) for s in segs]
    out[p] = dict(language=info.language, language_probability=round(info.language_probability, 3), segments=S)
print("JSON" + json.dumps(out, ensure_ascii=False))
'''
    if not ASR_PY.exists():
        return {p: {"error": f"asr venv not found: {ASR_PY}"} for p in paths}
    for dev in ([device, "cpu"] if device == "cuda" else [device]):
        r = subprocess.run([str(ASR_PY), "-I", "-c", code, dev, WHISPER_MODEL, *map(str, paths)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        line = next((l for l in r.stdout.splitlines() if l.startswith("JSON")), None)
        if r.returncode == 0 and line:
            res = json.loads(line[4:])
            for v in res.values():
                v["device"] = dev
            return res
        log(f"whisper on {dev} failed: {r.stderr[-600:]}")
    return {p: {"error": "whisper failed"} for p in paths}


def vocal_verdict(w):
    if not w or "error" in w:
        return {"whisper": w, "speech_like_segments": None, "likely_vocals": None}
    import re
    hits = []
    for s in w.get("segments", []):
        words = re.findall(r"[^\W\d_]{2,}", s["text"].lower())
        varied = len(words) >= 3 and len(set(words)) / len(words) >= 0.5  # repeated-token loops are hallucinations
        if s["no_speech_prob"] < 0.3 and s["avg_logprob"] > -1.2 and varied:
            hits.append(s)
    return {"whisper_language": w.get("language"), "whisper_language_probability": w.get("language_probability"),
            "whisper_segments": w.get("segments"), "speech_like_segments": len(hits),
            "likely_vocals": bool(hits), "whisper_device": w.get("device")}


def pitch_glide_ratio(x):
    import numpy as np
    import librosa
    from scipy.signal import resample_poly
    mono = resample_poly(x.mean(0), 1, 3)  # 16 kHz
    harm = librosa.effects.harmonic(mono, margin=2.0)
    f0, voiced, prob = librosa.pyin(harm, fmin=110, fmax=880, sr=16000, frame_length=1024, hop_length=256)
    f0v = np.where(voiced, f0, np.nan)
    c = 1200 * np.log2(f0v / 110.0)
    d = np.abs(np.diff(c))
    ok = ~np.isnan(d)
    if ok.sum() < 20:
        return 0.0, float(np.mean(voiced))
    glide = (d[ok] > 2) & (d[ok] < 60)
    return float(glide.mean()), float(np.mean(voiced))


def analyze(x, sr=SR, bpm=None, fade_s=1.5, whisper=None, png=None, title=""):
    """Objective QA of a [2, n] float array. Returns a dict (JSON-able)."""
    import numpy as np
    import librosa
    n = x.shape[1]
    dur = n / sr
    mono = x.mean(0)
    out = {"duration_s": round(dur, 3), "sample_rate": sr, "channels": int(x.shape[0])}
    out["lufs_integrated"] = round(lufs(x, sr), 2)
    out["true_peak_dbtp"] = round(true_peak(x), 2)
    out["sample_peak_dbfs"] = round(db(np.max(np.abs(x))), 2)
    out["clipped_samples"] = int(np.sum(np.abs(x) >= 0.999))
    # stereo
    if x.shape[0] == 2:
        out["lr_correlation"] = round(float(np.corrcoef(x[0], x[1])[0, 1]), 3)
    # level over time: 100 ms windows, 50 ms hop, body = without first 0.5 s and the fade-out
    w, h = int(0.1 * sr), int(0.05 * sr)
    idx = np.arange(0, n - w, h)
    rms_db = np.array([db(np.sqrt(np.mean(mono[i:i + w] ** 2))) for i in idx])
    t_rms = (idx + w / 2) / sr
    body = (t_rms > 0.5) & (t_rms < dur - fade_s - 0.5)
    out["quietest_100ms_dbfs"] = round(float(rms_db[body].min()), 1) if body.any() else None
    out["p05_100ms_dbfs"] = round(float(np.percentile(rms_db[body], 5)), 1) if body.any() else None
    out["median_100ms_dbfs"] = round(float(np.median(rms_db[body])), 1) if body.any() else None
    # silences: 100 ms RMS below -50 dBFS for >= 0.5 s inside the body
    sil, run = [], None
    for t, v, b in zip(t_rms, rms_db, body):
        if b and v < -50:
            run = [t, t] if run is None else [run[0], t]
        else:
            if run and run[1] - run[0] >= 0.5:
                sil.append([round(run[0], 2), round(run[1], 2)])
            run = None
    if run and run[1] - run[0] >= 0.5:
        sil.append([round(run[0], 2), round(run[1], 2)])
    out["silences_ge_0p5s"] = sil
    # spectral centroid over time (per second means)
    y22 = librosa.resample(mono, orig_sr=sr, target_sr=22050)
    cen = librosa.feature.spectral_centroid(y=y22, sr=22050, n_fft=2048, hop_length=512)[0]
    tc = librosa.frames_to_time(np.arange(len(cen)), sr=22050, hop_length=512)
    per_s = [round(float(np.mean(cen[(tc >= s) & (tc < s + 1)])), 0) for s in range(int(dur))]
    out["centroid_hz"] = {"mean": round(float(cen.mean()), 0), "std": round(float(cen.std()), 0),
                          "min_1s": min(per_s) if per_s else None, "max_1s": max(per_s) if per_s else None,
                          "per_second": per_s}
    # tempo / beat regularity
    oenv = librosa.onset.onset_strength(y=y22, sr=22050, hop_length=512)
    tempo, beats = librosa.beat.beat_track(onset_envelope=oenv, sr=22050, hop_length=512,
                                           start_bpm=bpm or 120)
    tempo = float(np.atleast_1d(tempo)[0])
    bt = librosa.frames_to_time(beats, sr=22050, hop_length=512)
    ibi = np.diff(bt[(bt > 0.5) & (bt < dur - fade_s)])
    loc = librosa.feature.tempo(onset_envelope=oenv, sr=22050, hop_length=512, aggregate=None,
                                start_bpm=bpm or 120)
    ons = librosa.onset.onset_detect(onset_envelope=oenv, sr=22050, hop_length=512)
    beat = {"tempo_bpm": round(tempo, 1), "beats": int(len(bt)),
            "ibi_mean_s": round(float(ibi.mean()), 4) if len(ibi) else None,
            "ibi_cv": round(float(ibi.std() / ibi.mean()), 4) if len(ibi) > 2 else None,
            "local_tempo_std_bpm": round(float(np.std(loc)), 2),
            "local_tempo_range_bpm": [round(float(np.min(loc)), 1), round(float(np.max(loc)), 1)],
            "onsets_per_s": round(len(ons) / dur, 2)}
    if bpm:
        r = tempo / bpm
        fold = min((abs(math.log2(r * k)) for k in (0.5, 1, 2)))
        beat["requested_bpm"] = bpm
        beat["tempo_error_pct_octave_folded"] = round((2 ** fold - 1) * 100, 1)
        # beat_track can lock onto a dotted / triplet pulse (3:2, 4:3 of the real tempo): flag it separately
        mf = min((abs(math.log2(r * k)) for k in (2 / 3, 3 / 2, 3 / 4, 4 / 3)))
        beat["metrical_ratio_match"] = (round((2 ** mf - 1) * 100, 1) < 3 and beat["tempo_error_pct_octave_folded"] > 3)
    out["beat"] = beat
    # vocals
    v = vocal_verdict(whisper) if whisper is not None else {"likely_vocals": None, "note": "whisper skipped"}
    try:
        g, vf = pitch_glide_ratio(x)
        v["pitch_glide_ratio"] = round(g, 3)
        v["pyin_voiced_fraction"] = round(vf, 3)
    except Exception as e:  # noqa: BLE001
        v["pitch_glide_error"] = str(e)[:200]
    out["vocals"] = v
    if png:
        plot(x, sr, png, title, t_rms, rms_db, tc, cen, bt, out)
    return out


def plot(x, sr, png, title, t_rms, rms_db, tc, cen, bt, info):
    import numpy as np
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from scipy import signal
    mono = x.mean(0)
    f, t, S = signal.spectrogram(mono, sr, nperseg=4096, noverlap=3072, window="hann")
    S = 10 * np.log10(S + 1e-14)
    fig, ax = plt.subplots(3, 1, figsize=(16, 9), sharex=True, gridspec_kw={"height_ratios": [3, 1.2, 1]})
    ax[0].pcolormesh(t, f, S, shading="auto", cmap="magma", vmin=S.max() - 100, vmax=S.max())
    ax[0].set_yscale("symlog", linthresh=200)
    ax[0].set_ylim(30, 20000)
    ax[0].plot(tc, cen, color="cyan", lw=0.8, label="spectral centroid")
    ax[0].legend(loc="upper right", fontsize=8)
    ax[0].set_ylabel("Hz")
    b = info["beat"]
    vv = info["vocals"]
    ax[0].set_title(f"{title}  |  {info['lufs_integrated']} LUFS, TP {info['true_peak_dbtp']} dBTP, "
                    f"tempo {b['tempo_bpm']} bpm (ibi cv {b['ibi_cv']}), quietest 100ms "
                    f"{info['quietest_100ms_dbfs']} dBFS, vocals={vv.get('likely_vocals')} "
                    f"glide={vv.get('pitch_glide_ratio')}", fontsize=9)
    ax[1].plot(t_rms, rms_db, lw=0.7)
    ax[1].axhline(-31, color="green", ls="--", lw=0.7, label="-31 dBFS (ref4 floor)")
    ax[1].axhline(-50, color="red", ls=":", lw=0.7, label="-50 dBFS silence")
    ax[1].set_ylim(-70, 0)
    ax[1].set_ylabel("RMS 100ms dBFS")
    ax[1].legend(loc="lower left", fontsize=7)
    ax[2].vlines(bt, 0, 1, color="k", lw=0.6)
    ax[2].set_yticks([])
    ax[2].set_ylabel("beats")
    ax[2].set_xlabel("s")
    plt.tight_layout()
    plt.savefig(png, dpi=80)
    plt.close(fig)


def score(an):
    """Fault score (higher = better). Catches faults only; it does not judge musical taste."""
    s, why = 100.0, []
    v = an["vocals"]
    if v.get("likely_vocals"):
        s -= 60; why.append("whisper found speech-like segments")
    sil = sum(b - a for a, b in an["silences_ge_0p5s"])
    if sil:
        s -= min(40, 20 + 10 * sil); why.append(f"{sil:.1f}s of silence")
    q = an.get("quietest_100ms_dbfs")
    if q is not None and q < -40:
        s -= min(20, (-40 - q)); why.append(f"dips to {q} dBFS")
    b = an["beat"]
    te = b.get("tempo_error_pct_octave_folded")
    if te is not None and te > 3:
        if b.get("metrical_ratio_match"):  # probably a dotted/triplet pulse read by the beat tracker
            s -= 5; why.append(f"tracked tempo {b['tempo_bpm']} = 3:2/4:3 of requested (check by ear)")
        else:
            s -= min(20, te); why.append(f"tempo off by {te}%")
    if b.get("ibi_cv") is not None:
        s -= min(20, b["ibi_cv"] * 200)
        if b["ibi_cv"] > 0.03:
            why.append(f"irregular beat (ibi cv {b['ibi_cv']})")
    return round(s, 1), why


# ----------------------------------------------------------------------------------------------- generation
CUDA_FAIL = ("out of memory", "illegal memory access", "cuda error", "cublas_status", "cudnn_status",
             "cudaerrormemoryallocation", "outofmemoryerror")


def cuda_failure(e):
    s = (type(e).__name__ + " " + str(e)).lower()
    return any(k in s for k in CUDA_FAIL)


def setup_env(a):
    os.environ.setdefault("ACESTEP_CHECKPOINTS_DIR", str(ACE_DIR / "checkpoints"))
    os.environ["ACESTEP_PROJECT_ROOT"] = str(ACE_DIR)
    if not a.allow_download:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    if str(ACE_DIR) not in sys.path:
        sys.path.insert(0, str(ACE_DIR))
    os.chdir(ACE_DIR)


def run_worker(a):
    """One attempt with one memory profile, in its own process (a CUDA fault poisons the whole context).
    Writes raw_<k>.npy / raw_<k>.json per take into the work dir; exit 3 = CUDA resource failure."""
    import numpy as np
    work = Path(a.w_dir)
    prof = PROFILES[a.w_profile]
    lm = prof["lm"] or a.lm
    backend = prof["lm_backend"] or a.lm_backend
    offload = a.offload if prof["offload"] is None else prof["offload"]
    setup_env(a)
    try:
        import torch
        from acestep.handler import AceStepHandler
        from acestep.llm_inference import LLMHandler
        from acestep.inference import GenerationParams, GenerationConfig, generate_music
        t0 = time.time()
        dit = AceStepHandler()
        msg, ok = dit.initialize_service(project_root=str(ACE_DIR), config_path="acestep-v15-turbo",
                                         device="cuda", offload_to_cpu=offload)
        if not ok:
            raise RuntimeError(f"DiT init failed: {msg}")
        llm = LLMHandler()
        if lm != "none":
            msg, ok = llm.initialize(checkpoint_dir=os.environ["ACESTEP_CHECKPOINTS_DIR"],
                                     lm_model_path=f"acestep-5Hz-lm-{lm}", backend=backend, device="cuda",
                                     offload_to_cpu=offload)
            if not ok:
                raise RuntimeError(f"LM init failed: {msg}")
            backend = getattr(llm, "llm_backend", backend)
        load_s = round(time.time() - t0, 1)
    except Exception as e:  # noqa: BLE001
        log(f"[worker {a.w_profile}] load failed: {str(e)[:400]}")
        sys.exit(3 if cuda_failure(e) else 1)
    profile = {"name": a.w_profile, "lm": lm, "lm_backend": backend if lm != "none" else None,
               "offload_to_cpu": offload, "dit": "acestep-v15-turbo", "torch": torch.__version__,
               "gpu": torch.cuda.get_device_name(0)}
    log(f"[worker {a.w_profile}] models loaded in {load_s}s: {profile}")
    gen_seconds = min(600.0, max(10.0, a.seconds + EXTRA_GEN_S))
    for k in range(1, a.takes + 1):
        if (work / f"raw_{k}.npy").exists():
            continue
        seed = a.w_seed + k - 1
        log(f"take {k}/{a.takes}: seed {seed}, {gen_seconds:.1f}s, profile {a.w_profile} ...")
        params = GenerationParams(task_type="text2music", caption=a.style, lyrics="[Instrumental]",
                                  instrumental=True, bpm=a.bpm, keyscale=a.key or "",
                                  timesignature=a.timesig or "", duration=gen_seconds,
                                  inference_steps=a.steps, seed=seed, thinking=lm != "none",
                                  vocal_language="unknown", use_cot_caption=a.cot_caption,
                                  use_cot_language=False)
        cfg = GenerationConfig(batch_size=1, audio_format="wav", use_random_seed=False, seeds=[seed])
        try:
            torch.cuda.reset_peak_memory_stats()
            t1 = time.time()
            res = generate_music(dit, llm, params=params, config=cfg, save_dir=None)
            wall = time.time() - t1
            if not res.success or not res.audios:
                raise RuntimeError(f"generation failed: {res.error or res.status_message}")
        except Exception as e:  # noqa: BLE001
            log(f"[worker {a.w_profile}] take {k} failed: {str(e)[:400]}")
            sys.exit(3 if cuda_failure(e) else 1)
        au = res.audios[0]
        x = au["tensor"].float().cpu().numpy().astype(np.float32)
        meta = res.extra_outputs.get("lm_metadata") or {}
        tc = res.extra_outputs.get("time_costs") or {}
        info = {"seed": seed, "sample_rate": int(au.get("sample_rate", SR)), "profile": profile,
                "model_load_s": load_s, "generate_wall_s": round(wall, 2),
                "time_costs": {kk: round(float(v), 3) for kk, v in tc.items() if isinstance(v, (int, float))},
                "vram_peak_allocated_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
                "vram_peak_reserved_gb": round(torch.cuda.max_memory_reserved() / 1e9, 2),
                "nvidia_smi_used_mb_after": nvsmi_used_mb()[0],
                "lm_metadata": {kk: v for kk, v in meta.items() if kk != "audio_codes"} if isinstance(meta, dict)
                else meta}
        np.save(work / f"raw_{k}.npy", x)
        (work / f"raw_{k}.json").write_text(json.dumps(info, indent=1, ensure_ascii=False, default=str),
                                             encoding="utf-8")
        log(f"  done in {info['generate_wall_s']}s, VRAM peak {info['vram_peak_allocated_gb']} GB allocated / "
            f"{info['vram_peak_reserved_gb']} GB reserved")
    sys.exit(0)


def nvsmi_used_mb():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10)
        u, t = r.stdout.strip().splitlines()[0].split(",")
        return int(u), int(t)
    except Exception:  # noqa: BLE001
        return None, None


def free_gb():
    u, t = nvsmi_used_mb()
    return None if u is None else round((t - u) / 1024, 2)


def pick_profile(a):
    if a.profile != "auto":
        return a.profile
    t_end = time.time() + a.wait_gpu
    while True:
        f = free_gb()
        if f is None or f >= PROFILES["full"]["min_free_gb"]:
            return "full"
        if time.time() >= t_end:
            for name in CHAIN:
                if f >= PROFILES[name]["min_free_gb"]:
                    log(f"only {f} GB VRAM free (GPU shared): starting with profile '{name}'")
                    return name
        log(f"waiting for VRAM: {f} GB free, need {PROFILES['full']['min_free_gb']} GB for the full profile")
        time.sleep(15)


def run_generate(a):
    import numpy as np
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    stem = out.with_suffix("")
    base_seed = a.seed if a.seed is not None else random.randint(0, 2 ** 31 - 2 - a.takes)
    gen_seconds = min(600.0, max(10.0, a.seconds + EXTRA_GEN_S))
    commit = None
    try:
        commit = subprocess.run(["git", "-C", str(ACE_DIR), "rev-parse", "HEAD"], capture_output=True,
                                text=True).stdout.strip() or None
    except Exception:  # noqa: BLE001
        pass
    work = out.parent / f".{out.stem}_work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    used0, total = nvsmi_used_mb()
    t_all = time.time()
    start = pick_profile(a)
    attempts = []
    for name in CHAIN[CHAIN.index(start):]:
        f = free_gb()
        t0 = time.time()
        cmd = [str(VENV_PY), "-I", str(Path(__file__).resolve()), *sys.argv[1:], "--w-dir", str(work),
               "--w-profile", name, "--w-seed", str(base_seed)]
        rc = subprocess.call(cmd)
        attempts.append({"profile": name, "exit_code": rc, "seconds": round(time.time() - t0, 1),
                         "vram_free_gb_before": f})
        if rc == 0:
            break
        if rc != 3:
            sys.exit(f"music worker failed (exit {rc}); see the log above")
        log(f"CUDA resource failure with profile '{name}' ({f} GB free before); trying the next profile")
        time.sleep(10)
    else:
        sys.exit("all memory profiles failed (see the log); free the GPU or use --profile dit-only-offload")
    gen_total = round(time.time() - t_all, 1)

    # post-process + write
    takes = []
    for k in range(1, a.takes + 1):
        x = np.load(work / f"raw_{k}.npy").astype(np.float64)
        info = json.loads((work / f"raw_{k}.json").read_text(encoding="utf-8"))
        sr = info["sample_rate"]
        if sr != SR:
            from scipy.signal import resample_poly
            gg = math.gcd(sr, SR)
            x = resample_poly(x, SR // gg, sr // gg, axis=1)
        if x.shape[0] == 1:
            x = np.vstack([x, x])
        raw_stats = {"raw_seconds": round(x.shape[1] / SR, 3), "raw_sample_peak_dbfs": round(db(np.max(np.abs(x))), 2),
                     "raw_clipped_samples": int(np.sum(np.abs(x) >= 0.999)), "raw_lufs": round(lufs(x), 2)}
        p = Path(f"{stem}_take{k}.wav") if a.takes > 1 else out
        if a.keep_raw:
            write_wav(Path(f"{stem}_take{k}_raw.wav"), x)
        y, fit = fit_length(x, a.seconds, a.fade)
        y, norm = normalize(y, a.lufs)
        write_wav(p, y)
        takes.append({"path": p, "x": y, "info": info, "raw": raw_stats, "fit": fit, "norm": norm})
        log(f"wrote {p} ({a.seconds}s, {norm['lufs']} LUFS, TP {norm['true_peak_dbtp']} dBTP"
            f"{', limited' if norm['limited'] else ''})")
    shutil.rmtree(work, ignore_errors=True)

    # analysis (whisper in envs/asr, one load for all takes)
    t_an = time.time()
    wres = whisper_check([t["path"] for t in takes]) if not a.no_whisper else {}
    for t in takes:
        w = wres.get(str(t["path"])) if not a.no_whisper else None
        t["analysis"] = analyze(t["x"], bpm=a.bpm, fade_s=a.fade, whisper=w,
                                png=t["path"].with_suffix(".png"), title=t["path"].name)
        t["score"], t["score_notes"] = score(t["analysis"])
    an_s = round(time.time() - t_an, 1)

    settings = {"style": a.style, "seconds": a.seconds, "generated_seconds": gen_seconds, "bpm": a.bpm,
                "key": a.key, "timesig": a.timesig, "steps": a.steps, "lm": a.lm, "lm_backend": a.lm_backend,
                "lm_rewrites_caption": a.cot_caption,
                "offload": a.offload, "profile_requested": a.profile, "lyrics": "[Instrumental]",
                "instrumental": True, "target_lufs": a.lufs, "fade_out_s": a.fade, "takes": a.takes,
                "base_seed": base_seed,
                "model": {"repo": "https://github.com/ace-step/ACE-Step-1.5", "commit": commit,
                          "weights": "ACE-Step/Ace-Step1.5 on Hugging Face (acestep-v15-turbo, acestep-5Hz-lm-1.7B, "
                                     "Qwen3-Embedding-0.6B, vae)", "license": "MIT (code and weights)"}}
    timings = {"generation_phase_total_s": gen_total, "analysis_total_s": an_s, "attempts": attempts,
               "gpu_used_mb_before": used0, "gpu_total_mb": total}
    for k, t in enumerate(takes, 1):
        doc = {"file": str(t["path"]), "take": k, "seed": t["info"]["seed"], "settings": settings,
               "generation": {kk: vv for kk, vv in t["info"].items() if kk != "seed"}, "timings": timings,
               "raw": t["raw"], "fit": t["fit"], "normalize": t["norm"], "analysis": t["analysis"],
               "score": t["score"], "score_notes": t["score_notes"]}
        t["path"].with_suffix(".json").write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    best = max(takes, key=lambda t: t["score"])
    if a.takes > 1:
        shutil.copyfile(best["path"], out)
        shutil.copyfile(best["path"].with_suffix(".png"), out.with_suffix(".png"))
        summary = {"file": str(out), "chosen_take": takes.index(best) + 1, "chosen_from": str(best["path"]),
                   "choice_rule": "highest fault score (vocals, silences, dips, tempo error, beat irregularity); "
                                  "listen to all takes before publishing",
                   "settings": settings, "timings": timings,
                   "takes": [{"file": str(t["path"]), "seed": t["info"]["seed"], "score": t["score"],
                              "score_notes": t["score_notes"], "generate_wall_s": t["info"]["generate_wall_s"],
                              "model_load_s": t["info"]["model_load_s"],
                              "vram_peak_allocated_gb": t["info"]["vram_peak_allocated_gb"],
                              "vram_peak_reserved_gb": t["info"]["vram_peak_reserved_gb"],
                              "profile": t["info"]["profile"]["name"],
                              "lufs": t["analysis"]["lufs_integrated"], "true_peak": t["analysis"]["true_peak_dbtp"],
                              "tempo_bpm": t["analysis"]["beat"]["tempo_bpm"], "ibi_cv": t["analysis"]["beat"]["ibi_cv"],
                              "quietest_100ms_dbfs": t["analysis"]["quietest_100ms_dbfs"],
                              "likely_vocals": t["analysis"]["vocals"].get("likely_vocals"),
                              "pitch_glide_ratio": t["analysis"]["vocals"].get("pitch_glide_ratio"),
                              "lm_caption": (t["info"].get("lm_metadata") or {}).get("caption")} for t in takes]}
        out.with_suffix(".json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    log(f"\nchosen: take {takes.index(best) + 1} -> {out}")
    for k, t in enumerate(takes, 1):
        an = t["analysis"]
        log(f"  take {k}: seed {t['info']['seed']}, profile {t['info']['profile']['name']}, score {t['score']} "
            f"{t['score_notes']}, gen {t['info']['generate_wall_s']}s, VRAM {t['info']['vram_peak_allocated_gb']}/"
            f"{t['info']['vram_peak_reserved_gb']} GB, {an['lufs_integrated']} LUFS, TP {an['true_peak_dbtp']}, "
            f"tempo {an['beat']['tempo_bpm']} (cv {an['beat']['ibi_cv']}), quietest {an['quietest_100ms_dbfs']} "
            f"dBFS, vocals={an['vocals'].get('likely_vocals')} glide={an['vocals'].get('pitch_glide_ratio')}")


def run_analyze(a):
    files = [Path(f).resolve() for f in a.analyze]
    wres = whisper_check(files) if not a.no_whisper else {}
    for f in files:
        x = read_wav(f)
        an = analyze(x, bpm=a.bpm, fade_s=a.fade, whisper=wres.get(str(f)) if not a.no_whisper else None,
                     png=f.with_suffix(".analysis.png"), title=f.name)
        sc, notes = score(an)
        an["score"], an["score_notes"] = sc, notes
        f.with_suffix(".analysis.json").write_text(json.dumps(an, indent=1, ensure_ascii=False), encoding="utf-8")
        log(f"{f}: {an['lufs_integrated']} LUFS, TP {an['true_peak_dbtp']}, tempo {an['beat']['tempo_bpm']} "
            f"(cv {an['beat']['ibi_cv']}), quietest {an['quietest_100ms_dbfs']} dBFS, "
            f"vocals={an['vocals'].get('likely_vocals')}, score {sc} {notes}")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out")
    p.add_argument("--seconds", type=float, default=45.0)
    p.add_argument("--bpm", type=int, default=100)
    p.add_argument("--style", default=DEFAULT_STYLE)
    p.add_argument("--key", default=None)
    p.add_argument("--timesig", default=None)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--takes", type=int, default=1)
    p.add_argument("--lm", default="1.7B", choices=["1.7B", "0.6B", "4B", "none"],
                   help="5Hz LM size; only 1.7B is installed (0.6B/4B need --allow-download and more disk)")
    p.add_argument("--lm-backend", default="vllm", choices=["vllm", "pt"])
    p.add_argument("--cot-caption", action="store_true", help="let the LM rewrite the caption (official default)")
    p.add_argument("--steps", type=int, default=8)
    p.add_argument("--offload", action="store_true")
    p.add_argument("--lufs", type=float, default=-16.0)
    p.add_argument("--fade", type=float, default=1.5)
    p.add_argument("--no-whisper", action="store_true")
    p.add_argument("--keep-raw", action="store_true")
    p.add_argument("--allow-download", action="store_true", help="let ACE-Step fetch missing checkpoints")
    p.add_argument("--analyze", nargs="+", default=None, help="analyze existing WAV files instead of generating")
    p.add_argument("--profile", default="auto", choices=["auto", *CHAIN])
    p.add_argument("--wait-gpu", type=float, default=0.0, help="wait up to S seconds for VRAM for the full profile")
    p.add_argument("--w-dir", help=argparse.SUPPRESS)
    p.add_argument("--w-profile", help=argparse.SUPPRESS)
    p.add_argument("--w-seed", type=int, help=argparse.SUPPRESS)
    a = p.parse_args()
    if not a.analyze and not a.out:
        p.error("--out is required (or use --analyze)")
    if a.takes < 1:
        p.error("--takes must be >= 1")
    if not (5 <= a.seconds <= 590):
        p.error("--seconds must be 5..590")

    # re-launch inside the music venv if needed
    if Path(sys.executable).resolve() != VENV_PY.resolve():
        if not VENV_PY.exists():
            sys.exit(f"music venv python not found: {VENV_PY}")
        sys.exit(subprocess.call([str(VENV_PY), "-I", str(Path(__file__).resolve()), *sys.argv[1:]]))
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8")
    if a.w_dir:
        run_worker(a)
    elif a.analyze:
        a.analyze = [str(Path(f).resolve()) for f in a.analyze]
        run_analyze(a)
    else:
        a.out = str(Path(a.out).resolve())
        run_generate(a)


if __name__ == "__main__":
    main()
