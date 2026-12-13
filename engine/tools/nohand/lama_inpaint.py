"""LaMa (big-lama TorchScript, Apache-2.0) inpainting of the hand mask.

Writes candidates to avatar-test/nohand/candidates/lama_*.png (full 1080x960, already
composited onto the original with the feathered alpha, so pixels outside the mask are untouched).

Run: envs/inpaint/Scripts/python.exe -I tools/nohand/lama_inpaint.py --mask keep
"""
import argparse
import time
from pathlib import Path

import numpy as np
import torch
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "avatar" / "avatar_base.png"
MASKS = ROOT / "avatar-test" / "nohand" / "masks"
OUT = ROOT / "avatar-test" / "nohand" / "candidates"
WEIGHTS = Path.home() / ".cache" / "torch" / "hub" / "checkpoints" / "big-lama.pt"


def pad8(x):
    h, w = x.shape[-2:]
    ph, pw = (-h) % 8, (-w) % 8
    return np.pad(x, ((0, 0), (0, ph), (0, pw)), mode="symmetric")


def run_lama(model, img, mask, dev):
    """img HxWx3 uint8, mask HxW bool -> HxWx3 float 0..255"""
    h, w = mask.shape
    im = pad8(img.transpose(2, 0, 1).astype(np.float32) / 255.0)
    m = pad8(mask[None].astype(np.float32))
    with torch.inference_mode():
        out = model(torch.from_numpy(im)[None].to(dev), torch.from_numpy(m)[None].to(dev))
    out = out[0].permute(1, 2, 0).float().cpu().numpy()[:h, :w] * 255.0
    return out.clip(0, 255)


def composite(orig, filled, alpha):
    a = alpha[..., None]
    res = orig.astype(np.float64) * (1 - a) + filled.astype(np.float64) * a
    res = np.round(res).clip(0, 255).astype(np.uint8)
    res[alpha == 0] = orig[alpha == 0]  # bit-identical outside the mask
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mask", default="keep")
    mv = ap.parse_args().mask
    MASK, ALPHA = MASKS / f"{mv}_mask.png", MASKS / f"{mv}_alpha.png"
    OUT.mkdir(parents=True, exist_ok=True)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    t0 = time.time()
    model = torch.jit.load(str(WEIGHTS), map_location=dev).eval()
    print(f"loaded big-lama in {time.time()-t0:.1f}s on {dev}")
    img = np.asarray(Image.open(SRC).convert("RGB"))
    mask = np.asarray(Image.open(MASK)) > 127
    alpha = np.asarray(Image.open(ALPHA)).astype(np.float64) / 255.0
    H, W = mask.shape

    variants = {}
    t = time.time(); variants["lama_full"] = run_lama(model, img, mask, dev); print(f"full {time.time()-t:.2f}s")

    # crop around the hand (gives the model a tighter context at native scale)
    for name, (x0, y0, x1, y1) in {"lama_crop512": (W - 512, H - 512, W, H),
                                   "lama_crop384": (560, H - 384, 944, H)}.items():
        t = time.time()
        filled = img.astype(np.float64).copy()
        filled[y0:y1, x0:x1] = run_lama(model, img[y0:y1, x0:x1], mask[y0:y1, x0:x1], dev)
        variants[name] = filled
        print(f"{name} {time.time()-t:.2f}s")

    # downscale x0.5 -> lama -> upscale (LaMa was trained ~256-512px; large holes often look better)
    t = time.time()
    small = np.asarray(Image.fromarray(img).resize((W // 2, H // 2), Image.LANCZOS))
    msmall = np.asarray(Image.fromarray((mask * 255).astype(np.uint8)).resize((W // 2, H // 2), Image.BILINEAR)) > 0
    fs = run_lama(model, small, msmall, dev)
    up = np.asarray(Image.fromarray(fs.round().astype(np.uint8)).resize((W, H), Image.LANCZOS)).astype(np.float64)
    variants["lama_half"] = up
    print(f"half {time.time()-t:.2f}s")

    for name, filled in variants.items():
        res = composite(img, filled, alpha)
        Image.fromarray(res).save(OUT / f"{name}_{mv}.png")
        c = res[700:960, 540:1000]
        Image.fromarray(c).resize((c.shape[1] * 2, c.shape[0] * 2), Image.LANCZOS).save(OUT / f"{name}_{mv}_zoom2x.png")
    print("total", f"{time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
