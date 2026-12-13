"""Chatterbox Multilingual takes: N takes per clip, in the user's voice, on the GPU.

Runs in envs/tts (chatterbox-tts 0.1.7 installed --no-deps, torch 2.7.1+cu128).

  envs/tts/Scripts/python.exe tools/tts_takes.py script <work> [--only v01,v02] [--takes 3] [--ref voice.wav]
  envs/tts/Scripts/python.exe tools/tts_takes.py text "<vocalized text>" --out test.wav [--ref voice.wav]

Takes go to <work>/vo/att/<id>-<k>/raw.wav (24 kHz, as the model outputs it) with meta.json:
seed, settings, seconds, generation time, and whether the model logged "forcing EOS token" (it stopped early).
The text sent is the clip's `tts` (already vocalized: Chatterbox's own Hebrew diacritizer, dicta_onnx, is not
installed, so the text reaches the model as written). The PerTh watermark Chatterbox embeds is kept.
Settings come from plan.json -> voice (exaggeration, cfg_weight, temperature, repetition_penalty, min_p, top_p).
"""
import argparse
import json
import logging
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

DEFAULTS = {"exaggeration": 0.5, "cfg_weight": 0.5, "temperature": 0.8, "repetition_penalty": 2.0, "min_p": 0.05,
            "top_p": 1.0}


class Catch(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.msgs = []

    def emit(self, rec):
        self.msgs.append(rec.getMessage())


def load_model():
    import torch
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS
    if not torch.cuda.is_available():
        raise SystemExit("CUDA is not available in envs/tts: refusing to run Chatterbox on the CPU")
    t = time.time()
    m = ChatterboxMultilingualTTS.from_pretrained(device="cuda")
    print(f"model loaded on {torch.cuda.get_device_name(0)} in {time.time()-t:.1f}s", flush=True)
    return m


def synth(m, text, ref, out, seed, settings):
    import torch
    import torchaudio
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    h = Catch()
    root = logging.getLogger()
    root.addHandler(h)
    t = time.time()
    try:
        wav = m.generate(text, language_id="he", audio_prompt_path=ref, **settings)
    finally:
        root.removeHandler(h)
    torch.cuda.synchronize()
    gen = time.time() - t
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    torchaudio.save(out, wav.cpu(), m.sr)
    secs = wav.shape[-1] / m.sr
    eos = [x for x in h.msgs if "forcing EOS" in x]
    return {"seed": seed, "seconds": round(secs, 3), "gen_seconds": round(gen, 2), "sr": m.sr,
            "forced_eos": bool(eos), "warnings": h.msgs[-5:], "settings": settings, "text": text, "ref": ref}


def cmd_script(a):
    work = os.path.abspath(a.work)
    with open(os.path.join(work, "vo_script.json"), encoding="utf-8-sig") as f:
        script = json.load(f)
    plan = {}
    if os.path.exists(os.path.join(work, "plan.json")):
        with open(os.path.join(work, "plan.json"), encoding="utf-8-sig") as f:
            plan = json.load(f)
    v = plan.get("voice") or {}
    ref = a.ref or v.get("ref")
    if not ref or not os.path.exists(ref):
        raise SystemExit(f"voice reference not found: {ref!r} (plan.json -> voice.ref or --ref)")
    settings = {k: v.get(k, d) for k, d in DEFAULTS.items()}
    takes = a.takes or v.get("takes", 3)
    only = set(filter(None, (a.only or "").split(",")))
    clips = [c for c in script["clips"] if not only or c["id"] in only]
    for c in clips:
        if not c.get("tts"):
            raise SystemExit(f"{c['id']}: no tts text - run tools/nikud.py script first")
        if c.get("nikud_check") not in (None, "OK"):
            raise SystemExit(f"{c['id']}: nikud check failed ({c['nikud_check']}) - fix vo_script.json first")
    m = load_model()
    m.prepare_conditionals(ref, exaggeration=settings["exaggeration"])
    log = []
    for c in clips:
        for k in range(1, takes + 1):
            d = os.path.join(work, "vo", "att", f"{c['id']}-{k}")
            out = os.path.join(d, "raw.wav")
            if os.path.exists(out) and not a.force:
                print(f"{c['id']} take {k}: exists (use --force to redo)")
                continue
            seed = (a.seed_base + 1000 * k + sum(map(ord, c["id"]))) % (2 ** 31)
            meta = synth(m, c["tts"], ref, out, seed, settings)
            meta.update({"id": c["id"], "take": k})
            with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=1)
            log.append(meta)
            print(f"{c['id']} take {k}: {meta['seconds']:.2f}s audio in {meta['gen_seconds']:.1f}s"
                  f"{'  FORCED EOS' if meta['forced_eos'] else ''}", flush=True)
    print(f"done: {len(log)} new takes")


def cmd_text(a):
    m = load_model()
    settings = dict(DEFAULTS)
    for k in DEFAULTS:
        if getattr(a, k, None) is not None:
            settings[k] = getattr(a, k)
    meta = synth(m, a.text, a.ref, a.out, a.seed, settings)
    with open(os.path.splitext(a.out)[0] + ".meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: meta[k] for k in ("seconds", "gen_seconds", "forced_eos", "warnings")}, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("script")
    s.add_argument("work")
    s.add_argument("--only")
    s.add_argument("--takes", type=int)
    s.add_argument("--ref")
    s.add_argument("--seed-base", type=int, default=7)
    s.add_argument("--force", action="store_true")
    s = sp.add_parser("text")
    s.add_argument("text")
    s.add_argument("--out", required=True)
    s.add_argument("--ref", required=True)
    s.add_argument("--seed", type=int, default=7)
    for k in DEFAULTS:
        s.add_argument("--" + k.replace("_", "-"), dest=k, type=float)
    a = ap.parse_args()
    {"script": cmd_script, "text": cmd_text}[a.cmd](a)
