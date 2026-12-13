"""FLUX.1-dev inpainting of the hand (diffusers FluxInpaintPipeline, local HF cache, offline).

!! FLUX.1-dev weights: FLUX.1 [dev] Non-Commercial License. !!

Memory plan for a 16 GB card:
  phase 1: CLIP-L + T5-XXL in bf16 on the GPU -> encode the prompt -> free them
  phase 2: transformer quantized to bnb nf4 (~6.7 GB) + VAE, prompt embeddings passed in.

Works on a 768x768 crop (x 312..1080, y 192..960) at native resolution. Two modes:
  orig    : the crop with the hand, high strength (hand is regenerated from noise inside the mask)
  prefill : the crop with the LaMa fill already in the mask, moderate strength (texture/folds refine)
Every result is composited onto the untouched original with the feathered alpha of the chosen mask.

Run: envs/inpaint/Scripts/python.exe -I tools/nohand/flux_inpaint.py --mask noforearm
"""
import argparse
import gc
import json
import os
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
import torch
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "avatar" / "avatar_base.png"
MASKS = ROOT / "avatar-test" / "nohand" / "masks"
OUT = ROOT / "avatar-test" / "nohand" / "candidates"
FLUX = Path.home() / ".cache/huggingface/hub/models--black-forest-labs--FLUX.1-dev/snapshots/3de623fc3c33e44ffbe2bad470d0f45bccf2eb21"
CROP = (312, 192, 1080, 960)  # x0, y0, x1, y1 (768x768)

PROMPT = ("close-up of the torso of a cartoon man wearing a plain black polo shirt, matte black cotton "
          "pique fabric with soft natural folds and gentle shading, short sleeve with ribbed hem, nothing "
          "in front of the shirt, dark background, 3D animated Pixar style render, soft warm studio lighting")


def composite(orig, filled, alpha):
    a = alpha[..., None]
    res = orig.astype(np.float64) * (1 - a) + filled.astype(np.float64) * a
    res = np.round(res).clip(0, 255).astype(np.uint8)
    res[alpha == 0] = orig[alpha == 0]
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mask", default="noforearm")
    ap.add_argument("--prefill", default="lama_full")       # LaMa candidate used for prefill mode
    ap.add_argument("--seeds", default="1,2,3,4")
    ap.add_argument("--configs", default="orig:1.0,orig:0.9,prefill:0.75,prefill:0.6")
    ap.add_argument("--steps", type=int, default=28)
    ap.add_argument("--guidance", type=float, default=5.0)
    ap.add_argument("--tag", default="")
    args = ap.parse_args()
    mv = args.mask
    dev = "cuda"
    log = {"prompt": PROMPT, "crop": CROP, "steps": args.steps, "guidance": args.guidance, "runs": []}

    img = np.asarray(Image.open(SRC).convert("RGB"))
    mask = np.asarray(Image.open(MASKS / f"{mv}_mask.png")) > 127
    alpha = np.asarray(Image.open(MASKS / f"{mv}_alpha.png")).astype(np.float64) / 255.0
    prefill_img = np.asarray(Image.open(OUT / f"{args.prefill}_{mv}.png").convert("RGB"))
    x0, y0, x1, y1 = CROP

    # ---- phase 1: prompt embeddings
    t0 = time.time()
    from diffusers import FluxPipeline
    from transformers import CLIPTextModel, CLIPTokenizer, T5EncoderModel, T5TokenizerFast
    te = CLIPTextModel.from_pretrained(FLUX, subfolder="text_encoder", torch_dtype=torch.bfloat16).to(dev)
    te2 = T5EncoderModel.from_pretrained(FLUX, subfolder="text_encoder_2", torch_dtype=torch.bfloat16).to(dev)
    tok = CLIPTokenizer.from_pretrained(FLUX, subfolder="tokenizer")
    tok2 = T5TokenizerFast.from_pretrained(FLUX, subfolder="tokenizer_2")
    enc = FluxPipeline(scheduler=None, vae=None, text_encoder=te, tokenizer=tok, text_encoder_2=te2,
                       tokenizer_2=tok2, transformer=None)
    with torch.inference_mode():
        pe, ppe, _ = enc.encode_prompt(prompt=PROMPT, prompt_2=PROMPT, device=dev, max_sequence_length=512)
    pe, ppe = pe.detach().clone(), ppe.detach().clone()
    del enc, te, te2
    gc.collect(); torch.cuda.empty_cache()
    log["t_encode_s"] = round(time.time() - t0, 1)
    print(f"prompt encoded in {log['t_encode_s']}s; vram {torch.cuda.memory_allocated()/2**30:.2f} GiB")

    # ---- phase 2: nf4 transformer + VAE
    t1 = time.time()
    from diffusers import AutoencoderKL, BitsAndBytesConfig, FlowMatchEulerDiscreteScheduler, FluxInpaintPipeline, FluxTransformer2DModel
    q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
    tr = FluxTransformer2DModel.from_pretrained(FLUX, subfolder="transformer", quantization_config=q, torch_dtype=torch.bfloat16)
    vae = AutoencoderKL.from_pretrained(FLUX, subfolder="vae", torch_dtype=torch.bfloat16)
    sch = FlowMatchEulerDiscreteScheduler.from_pretrained(FLUX, subfolder="scheduler")
    pipe = FluxInpaintPipeline(scheduler=sch, vae=vae, text_encoder=None, tokenizer=None, text_encoder_2=None,
                               tokenizer_2=None, transformer=tr)
    pipe.to(dev)
    log["t_load_transformer_s"] = round(time.time() - t1, 1)
    print(f"transformer loaded in {log['t_load_transformer_s']}s; vram {torch.cuda.memory_allocated()/2**30:.2f} GiB")

    mcrop = Image.fromarray((mask[y0:y1, x0:x1] * 255).astype(np.uint8))
    for cfg in args.configs.split(","):
        mode, strength = cfg.split(":")
        strength = float(strength)
        src = img if mode == "orig" else prefill_img
        icrop = Image.fromarray(src[y0:y1, x0:x1])
        for seed in [int(s) for s in args.seeds.split(",")]:
            t = time.time()
            g = torch.Generator(dev).manual_seed(seed)
            kw = dict(prompt_embeds=pe, pooled_prompt_embeds=ppe, image=icrop, mask_image=mcrop,
                      height=y1 - y0, width=x1 - x0, strength=strength, num_inference_steps=args.steps,
                      guidance_scale=args.guidance)
            try:
                with torch.inference_mode():
                    out = pipe(generator=g, **kw).images[0]
            except RuntimeError as e:  # cuDNN "unable to find an engine" under memory pressure (shared GPU)
                print("retry without cuDNN:", str(e)[:120], flush=True)
                gc.collect(); torch.cuda.empty_cache()
                torch.backends.cudnn.enabled = False
                g = torch.Generator(dev).manual_seed(seed)
                with torch.inference_mode():
                    out = pipe(generator=g, **kw).images[0]
                torch.backends.cudnn.enabled = True
            filled = img.astype(np.float64).copy()
            filled[y0:y1, x0:x1] = np.asarray(out.convert("RGB")).astype(np.float64)
            res = composite(img, filled, alpha)
            name = f"flux_{mode}{int(round(strength*100))}_g{args.guidance:g}_s{seed}{args.tag}_{mv}"
            Image.fromarray(res).save(OUT / f"{name}.png")
            c = res[700:960, 540:1000]
            Image.fromarray(c).resize((c.shape[1] * 2, c.shape[0] * 2), Image.LANCZOS).save(OUT / f"{name}_zoom2x.png")
            dt = time.time() - t
            log["runs"].append({"name": name, "mode": mode, "strength": strength, "seed": seed, "seconds": round(dt, 1)})
            print(f"{name}: {dt:.1f}s  peak vram {torch.cuda.max_memory_allocated()/2**30:.2f} GiB", flush=True)
    log["peak_vram_gib"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
    log["t_total_s"] = round(time.time() - t0, 1)
    (OUT / f"flux_log{args.tag}_{mv}.json").write_text(json.dumps(log, indent=2))
    print("total", log["t_total_s"], "s")


if __name__ == "__main__":
    main()
