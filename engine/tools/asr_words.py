"""Transcribe audio with word timestamps: faster-whisper + ivrit-ai/whisper-large-v3-turbo-ct2 (Hebrew).

Runs in envs/asr (faster-whisper, CUDA 12 cuBLAS/cuDNN from the nvidia-* wheels).

  envs/asr/Scripts/python.exe tools/asr_words.py <wav> [<wav> ...] [--glob "<work>/vo/att/*/raw.wav"] [--force]

Writes <wav-without-ext>.asr.json next to each file:
  {"model", "transcript", "words": [{"text", "start", "end", "prob"}], "duration"}
"""
import argparse
import glob
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

MODEL = "ivrit-ai/whisper-large-v3-turbo-ct2"


def _cuda_dlls():
    # cuBLAS / cuDNN DLLs shipped in the nvidia-cublas-cu12 / nvidia-cudnn-cu12 wheels
    site = os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")
    for sub in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
        b = os.path.join(site, sub, "bin")
        if os.path.isdir(b):
            os.add_dll_directory(b)
            os.environ["PATH"] = b + os.pathsep + os.environ.get("PATH", "")


def load(device):
    _cuda_dlls()
    from faster_whisper import WhisperModel
    t = time.time()
    if device == "cuda":
        m = WhisperModel(MODEL, device="cuda", compute_type="float16")
    else:
        m = WhisperModel(MODEL, device="cpu", compute_type="int8")
    print(f"{MODEL} on {device} loaded in {time.time()-t:.1f}s", flush=True)
    return m


def transcribe(m, path, prompt=None):
    segs, info = m.transcribe(path, language="he", task="transcribe", beam_size=5, word_timestamps=True,
                              vad_filter=False, condition_on_previous_text=False, initial_prompt=prompt,
                              temperature=0.0)
    words, texts = [], []
    for s in segs:
        texts.append(s.text.strip())
        for w in s.words or []:
            words.append({"text": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3),
                          "prob": round(w.probability, 3)})
    return {"model": MODEL, "transcript": " ".join(texts).strip(), "words": words,
            "duration": round(info.duration, 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--glob", action="append", default=[])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--device", default="cuda", choices=["cuda", "cpu"])
    ap.add_argument("--print", action="store_true", help="print the transcript")
    a = ap.parse_args()
    files = list(a.files)
    for g in a.glob:
        files += sorted(glob.glob(g))
    def stale(f):  # no transcript yet, or the take was regenerated after it (tts_takes --force)
        j = os.path.splitext(f)[0] + ".asr.json"
        return not os.path.exists(j) or os.path.getmtime(f) > os.path.getmtime(j)
    todo = [f for f in files if a.force or stale(f)]
    if not todo:
        print("nothing to transcribe")
        return
    try:
        m = load(a.device)
    except Exception as e:  # noqa: BLE001
        if a.device == "cuda":
            print(f"CUDA load failed ({e}); falling back to CPU int8")
            m = load("cpu")
        else:
            raise
    for f in todo:
        t = time.time()
        r = transcribe(m, f)
        with open(os.path.splitext(f)[0] + ".asr.json", "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False, indent=1)
        print(f"{f}: {len(r['words'])} words in {time.time()-t:.1f}s" + (f" | {r['transcript']}" if a.print else ""),
              flush=True)


if __name__ == "__main__":
    main()
