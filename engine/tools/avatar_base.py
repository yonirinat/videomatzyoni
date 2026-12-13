"""Cut the caricature out of its background and place it on a palette-matched stage (1080x960).

Runs in envs/matte (rembg).

  envs/matte/Scripts/python.exe tools/avatar_base.py <caricature.jpg> --out avatar/avatar_base.png
      [--model isnet-general-use|birefnet-general] [--crop x0,y0,x1,y1] [--bg 0B0B0D] [--glow F2B544]

The crop (in source pixels) frames head + shoulders + the gesturing hand at the 9:8 ratio of the bottom half.
The background is the film's bg colour with a warm radial glow behind the head and a soft floor shadow, so
the avatar half matches the stage above it (STYLE.md). Also writes <out>_cutout.png (RGBA) and
<out>_mask.png for checking the edges.
"""
import argparse
import os

import numpy as np
from PIL import Image, ImageFilter


def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def stage(w, h, bg, glow, cx, cy, r, strength):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx - cx) / r) ** 2 + ((yy - cy) / (r * 0.85)) ** 2)
    g = np.clip(1 - d, 0, 1) ** 2 * strength
    # gentle vignette towards the corners
    v = np.clip(np.sqrt(((xx - w / 2) / (w * 0.75)) ** 2 + ((yy - h / 2) / (h * 0.75)) ** 2), 0, 1) ** 2 * 0.35
    base = np.array(bg, np.float32)[None, None, :]
    col = np.array(glow, np.float32)[None, None, :]
    img = base * (1 - g[..., None]) + col * g[..., None]
    img = img * (1 - v[..., None])
    # fine noise against banding in the dark gradient (fixed seed: same plate every run)
    rng = np.random.default_rng(7)
    img += rng.normal(0, 1.2, img.shape)
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="isnet-general-use")
    ap.add_argument("--crop", default="150,200,1170,1107")
    ap.add_argument("--size", default="1080x960")
    ap.add_argument("--bg", default="0B0B0D")
    ap.add_argument("--glow", default="F2B544")
    ap.add_argument("--glow-strength", type=float, default=0.22)
    a = ap.parse_args()
    from rembg import new_session, remove
    src = Image.open(a.src).convert("RGB")
    cut = remove(src, session=new_session(a.model), post_process_mask=True)  # RGBA
    # drop small detached bits of the mask (e.g. a stray piece of a mic boom)
    from scipy import ndimage
    al = np.asarray(cut.getchannel("A"))
    lab, n = ndimage.label(al > 40)
    if n > 1:
        sizes = ndimage.sum(np.ones_like(lab), lab, index=range(1, n + 1))
        keep = {i + 1 for i, s in enumerate(sizes) if s >= 0.02 * sizes.max()}
        al = np.where(np.isin(lab, list(keep)), al, 0).astype(np.uint8)
        cut.putalpha(Image.fromarray(al))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    stem = os.path.splitext(a.out)[0]
    cut.save(stem + "_cutout.png")
    cut.getchannel("A").save(stem + "_mask.png")
    x0, y0, x1, y1 = map(int, a.crop.split(","))
    W, H = map(int, a.size.split("x"))
    c = cut.crop((x0, y0, x1, y1)).resize((W, H), Image.LANCZOS)
    alpha = c.getchannel("A")
    # where is the head? centre of the top part of the mask
    m = np.asarray(alpha) > 128
    ys, xs = np.nonzero(m)
    top = ys.min() if len(ys) else 0
    head = m[top:top + int(H * 0.35)]
    hy, hx = np.nonzero(head)
    cx = float(hx.mean()) if len(hx) else W / 2
    cy = top + H * 0.22
    plate = stage(W, H, hex2rgb(a.bg), hex2rgb(a.glow), cx, cy, W * 0.62, a.glow_strength)
    # soft contact shadow under the figure's outline (offset + blur), so it doesn't float
    sh = alpha.filter(ImageFilter.GaussianBlur(28)).point(lambda v: int(v * 0.55))
    dark = Image.new("RGB", (W, H), (0, 0, 0))
    plate = Image.composite(dark, plate, Image.eval(sh, lambda v: v))
    plate.paste(c, (0, 0), alpha)
    plate.save(a.out)
    print(f"wrote {a.out} ({W}x{H}), cutout + mask next to it; head centre x={cx:.0f}")


if __name__ == "__main__":
    main()
