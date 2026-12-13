"""Check a voice reference recording before cloning it with Chatterbox.

Usage:  envs/tts/Scripts/python.exe tools/check_voice_ref.py <audio-or-video> [--json out.json]

Measures (it does not listen): speech duration, sample rate, effective bandwidth, noise floor in the
pauses, SNR, clipping, and how much energy sits in the pauses (music bed / room noise). Prints PASS or
the reasons to ask for a better recording:
  - speech shorter than 8 s
  - bandwidth like a phone call (little energy above 4 kHz)
  - noise floor in the pauses above -50 dBFS (noise, hum, music under the voice)
  - SNR below 30 dB
  - clipping
Echo/reverb is not measured reliably here: the report says so.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

import numpy as np
import soundfile as sf

sys.stdout.reconfigure(encoding="utf-8")


def load(path, sr=48000):
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-c:a", "pcm_f32le", tmp],
                   check=True)
    x, r = sf.read(tmp, dtype="float32")
    os.remove(tmp)
    return x, r


def native_rate(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,codec_name",
                        "-of", "json", path], capture_output=True, text=True)
    s = json.loads(r.stdout or "{}").get("streams", [{}])[0]
    return int(s.get("sample_rate", 0) or 0), s.get("codec_name", "?")


def db(x):
    return 20 * np.log10(np.maximum(x, 1e-9))


def analyse(path):
    nat_sr, codec = native_rate(path)
    x, sr = load(path)
    hop = int(0.02 * sr)
    win = int(0.05 * sr)
    n = max(1, (len(x) - win) // hop)
    frames = np.stack([x[i * hop:i * hop + win] for i in range(n)])
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    rms_db = db(rms)
    peak_db = rms_db.max()
    speech = rms_db > peak_db - 30          # frames within 30 dB of the loudest = speech
    quiet = rms_db < peak_db - 45           # pauses
    speech_s = speech.sum() * hop / sr
    # noise floor: 10th percentile of all frames (pauses dominate the low end)
    floor = float(np.percentile(rms_db, 10))
    speech_level = float(np.median(rms_db[speech])) if speech.any() else -120.0
    snr = speech_level - floor
    # spectrum over speech frames
    spec = np.abs(np.fft.rfft(frames[speech] * np.hanning(win), axis=1)) ** 2 if speech.any() else np.zeros((1, win // 2 + 1))
    p = spec.mean(axis=0)
    f = np.fft.rfftfreq(win, 1 / sr)
    tot = p.sum() + 1e-12
    cum = np.cumsum(p) / tot
    roll95 = float(f[np.searchsorted(cum, 0.95)])
    roll99 = float(f[np.searchsorted(cum, 0.99)])
    above4k_db = float(10 * np.log10(p[f > 4000].sum() / tot + 1e-12))
    # highest frequency still within 60 dB of the spectral peak (effective bandwidth)
    pdb = 10 * np.log10(p + 1e-20)
    ok = np.where(pdb > pdb.max() - 60)[0]
    bw = float(f[ok.max()]) if len(ok) else 0.0
    clip = float(np.mean(np.abs(x) > 0.999))
    # energy in pauses: digital silence (TTS) is < -80 dBFS; a music bed or room tone sits much higher
    pause_level = float(np.median(rms_db[quiet])) if quiet.any() else floor
    res = {
        "file": path, "codec": codec, "native_sample_rate": nat_sr, "duration_s": round(len(x) / sr, 2),
        "speech_s": round(speech_s, 2), "speech_level_dbfs": round(speech_level, 1),
        "noise_floor_dbfs": round(floor, 1), "pause_level_dbfs": round(pause_level, 1), "snr_db": round(snr, 1),
        "bandwidth_hz": round(bw), "rolloff95_hz": round(roll95), "rolloff99_hz": round(roll99),
        "energy_above_4k_db": round(above4k_db, 1), "clipped_fraction": round(clip, 5),
    }
    problems = []
    if speech_s < 8:
        problems.append(f"only {speech_s:.1f} s of speech (need >= 8 s; 10-15 s is best)")
    if nat_sr and nat_sr < 32000:
        problems.append(f"sample rate {nat_sr} Hz (record at 44.1 or 48 kHz)")
    if bw < 7000 or above4k_db < -30:
        problems.append(f"narrow bandwidth ({bw:.0f} Hz, {above4k_db:.0f} dB above 4 kHz): sounds like a phone call")
    if floor > -50:
        problems.append(f"noise floor {floor:.0f} dBFS in the pauses (noise, hum or music under the voice); want < -50")
    if snr < 30:
        problems.append(f"SNR {snr:.0f} dB (want >= 30)")
    if clip > 0.0005:
        problems.append(f"clipping in {clip*100:.2f}% of samples")
    res["problems"] = problems
    res["verdict"] = "PASS" if not problems else "ASK FOR A BETTER RECORDING"
    res["not_measured"] = "echo/reverb (no reliable automatic measure here) - judge by listening"
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--json")
    a = ap.parse_args()
    r = analyse(a.path)
    for k, v in r.items():
        print(f"{k:22s} {v}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False, indent=1)
