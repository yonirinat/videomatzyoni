"""Make the avatar picture from a photo of the user: a cartoon caricature for the bottom half of the reel.

Run from ENGINE with the system Python; the local provider re-launches itself in envs/inpaint.

  python -I tools/avatar_make.py <photo.jpg> --provider gemini|local
      [--takes 2] [--style "extra wording"] [--out inputs/caricature.jpg] [--seed 0] [--stage]

The user chooses the provider. Ask; never pick for them:
  gemini  Google's image model with the user's OWN key (GEMINI_API_KEY or GOOGLE_API_KEY).
          The photo is uploaded to Google. Output carries Google's SynthID watermark.
  local   FLUX.2 [klein] 4B (Apache-2.0) on the user's GPU. Nothing leaves the machine.
          The first run downloads the model (about 15 GB) into the Hugging Face cache; it needs about 13 GB of VRAM.

Each take is written next to --out as <name>-1.jpg, <name>-2.jpg ... Look at them, let the user pick one, then
frame it for the film (or pass --stage to do that for take 1 with the default crop):

  envs/matte/Scripts/python.exe -I tools/avatar_base.py inputs/caricature-1.jpg --out avatar/avatar_base.png

--stage never replaces an existing avatar/avatar_base.png: it writes a new file beside it.

Only a photo of the user themself, or of someone who agreed to it.
"""
import argparse
import base64
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL_PY = Path(os.environ.get("AVATAR_LOCAL_PY", ROOT / "envs" / "inpaint" / "Scripts" / "python.exe"))
MATTE_PY = Path(os.environ.get("MATTE_PY", ROOT / "envs" / "matte" / "Scripts" / "python.exe"))
LOCAL_MODEL = "black-forest-labs/FLUX.2-klein-4B"

# The avatar is animated from this one picture, so it has to be a clean, front-facing bust with the mouth closed.
# Measured on the first test (2026-12-14): naming an accessory in the prompt, even as "keep any glasses", made the local
# model add glasses that were not in the photo, and "simple top" replaced the shirt. So the prompt names no accessory.
PROMPT = (
    "Redraw the person in this photo as a friendly cartoon caricature in a clean 3D-illustration style. "
    "Keep the person exactly as they are in the photo: the same face shape, hairstyle, hair colour, skin tone, "
    "eyebrows, facial hair and clothes. Do not add any accessory that is not in the photo, and do not remove one that is. "
    "Slightly larger head, warm natural expression, mouth closed in a light smile, eyes open and looking at the camera. "
    "Front-facing, head and shoulders, centred, the whole head inside the frame with space above it. "
    "Plain single-colour light grey background, soft even studio light. No text, no logo, no watermark, no other people."
)


def out_paths(out, takes):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    return [out.with_name(f"{out.stem}-{i}{out.suffix or '.jpg'}") for i in range(1, takes + 1)]


def save_jpeg(data_or_image, dst):
    from PIL import Image
    import io
    im = data_or_image if hasattr(data_or_image, "save") else Image.open(io.BytesIO(data_or_image))
    im.convert("RGB").save(dst, quality=95)


def make_gemini(a, prompt, dsts):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "d2v"))
    import d2v_gen as g  # the engine's own Gemini helper: the key is read from the environment and never printed
    key = g._key()
    print("The photo is uploaded to Google's Gemini API with your own key.", file=sys.stderr)
    ext = Path(a.photo).suffix.lower().lstrip(".")
    photo = {"type": "image", "mime_type": "image/" + ("jpeg" if ext in ("jpg", "jpeg") else ext or "png"),
             "data": base64.b64encode(Path(a.photo).read_bytes()).decode("ascii")}
    for dst in dsts:
        t0 = time.time()
        res = g._interact({"model": a.model or g.IMAGE_MODEL, "input": [{"type": "text", "text": prompt}, photo],
                           "response_format": {"type": "image", "aspect_ratio": "1:1", "image_size": a.size}}, key)
        imgs = g._blobs(res, "image")
        if not imgs:
            raise SystemExit("no image in the response: " + " ".join(g._texts(res))[:400])
        raw = base64.b64decode(imgs[-1][1])
        try:
            save_jpeg(raw, dst)
        except ImportError:  # no Pillow in this Python: keep the bytes as they came
            dst = dst.with_suffix(".png" if "png" in imgs[-1][0] else ".jpg")
            dst.write_bytes(raw)
        print(f"wrote {dst} in {time.time() - t0:.0f}s (Gemini {a.model or g.IMAGE_MODEL}, SynthID watermark)")


def make_local(a, prompt, dsts):
    if Path(sys.executable).resolve() != LOCAL_PY.resolve():
        if not LOCAL_PY.exists():
            sys.exit(f"The local provider needs the 'inpaint' environment: {LOCAL_PY} was not found. "
                     "Build it with: videomatzyoni install --only envs --envs inpaint")
        sys.exit(subprocess.call([str(LOCAL_PY), "-I", str(Path(__file__).resolve()), *sys.argv[1:]]))
    import torch
    from diffusers import Flux2KleinPipeline
    from PIL import Image, ImageOps

    if not torch.cuda.is_available():
        sys.exit("The local provider needs an NVIDIA GPU with about 13 GB of free VRAM.")
    free_mb = torch.cuda.mem_get_info()[0] // (1024 * 1024)
    if free_mb < 11000:
        sys.exit(f"Only {free_mb} MB of VRAM is free; another job is holding the GPU. Run one heavy job at a time.")
    src = ImageOps.exif_transpose(Image.open(a.photo)).convert("RGB")
    src.thumbnail((1024, 1024))  # the reference keeps its own aspect ratio; the result is a square bust
    print(f"loading {a.model or LOCAL_MODEL} (the first run downloads about 15 GB)", file=sys.stderr)
    pipe = Flux2KleinPipeline.from_pretrained(a.model or LOCAL_MODEL, torch_dtype=torch.bfloat16)
    pipe.enable_model_cpu_offload()
    for i, dst in enumerate(dsts):
        t0 = time.time()
        im = pipe(image=src, prompt=prompt, height=1024, width=1024, guidance_scale=1.0, num_inference_steps=a.steps,
                  generator=torch.Generator(device="cuda").manual_seed(a.seed + i)).images[0]
        save_jpeg(im, dst)
        print(f"wrote {dst} in {time.time() - t0:.0f}s (FLUX.2 klein 4B, seed {a.seed + i})")


def main():
    p = argparse.ArgumentParser(description="Make the avatar picture from a photo.")
    p.add_argument("photo")
    p.add_argument("--provider", required=True, choices=["gemini", "local"],
                   help="gemini: your key, the photo goes to Google. local: free, on your GPU.")
    p.add_argument("--takes", type=int, default=2)
    p.add_argument("--style", default="", help="extra wording added to the built-in prompt")
    p.add_argument("--out", default=str(ROOT / "inputs" / "caricature.jpg"))
    p.add_argument("--size", default="2K", choices=["1K", "2K", "4K"], help="gemini only")
    p.add_argument("--steps", type=int, default=4, help="local only")
    p.add_argument("--seed", type=int, default=0, help="local only")
    p.add_argument("--model", default="", help="override the provider's default model")
    p.add_argument("--stage", action="store_true", help="also frame take 1 with tools/avatar_base.py")
    a = p.parse_args()
    if not Path(a.photo).is_file():
        sys.exit(f"photo not found: {a.photo}")
    if not 1 <= a.takes <= 6:
        sys.exit("--takes must be between 1 and 6")
    prompt = PROMPT + (" " + a.style.strip() if a.style.strip() else "")
    dsts = out_paths(a.out, a.takes)
    (make_gemini if a.provider == "gemini" else make_local)(a, prompt, dsts)
    print("Look at every take beside the photo before using one: likeness, nothing added (glasses, hat), same clothes, "
          "closed mouth, clean background.")
    if a.stage:
        if not MATTE_PY.exists():
            sys.exit(f"--stage needs the 'matte' environment: {MATTE_PY} was not found.")
        out = ROOT / "avatar" / "avatar_base.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists():  # an avatar is already in use: never replace it from here
            out = out.with_name(f"avatar_base-{dsts[0].stem}.png")
            print(f"avatar/avatar_base.png already exists and is left as it is; writing {out.name} instead", file=sys.stderr)
        sys.exit(subprocess.call([str(MATTE_PY), "-I", str(Path(__file__).resolve().parent / "avatar_base.py"),
                                  str(dsts[0]), "--out", str(out)]))


if __name__ == "__main__":
    main()
