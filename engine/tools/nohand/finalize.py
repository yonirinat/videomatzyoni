"""Promote a chosen candidate to avatar/avatar_base_nohand.png and write the QA sheets.

  avatar/avatar_base_nohand.png          final image (RGB PNG, same format as the input: no ICC/gamma chunks)
  avatar/nohand_mask.png                 the binary mask that was used (255 = allowed to change)
  avatar-test/nohand/before_after.png    full frame, before | after
  avatar-test/nohand/zoom2x_before_after.png   2x crop of the edited area, before | after
  avatar-test/nohand/zoom4x_text.png     4x: logo text above the former fingertips, before | after
  avatar-test/nohand/zoom4x_sleeve.png   4x: sleeve hem / former wrist, before | after
  avatar-test/nohand/diff_map.png        |after-before| x8 (full frame) with the mask outline in green
  avatar-test/nohand/diff_zoom2x.png     same, 2x crop of the edited area
  avatar-test/nohand/verify.json         pixel checks (changed outside mask must be 0)

Run: envs/inpaint/Scripts/python.exe -I tools/nohand/finalize.py --candidate <name> --mask noforearm
"""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "avatar" / "avatar_base.png"
DST = ROOT / "avatar" / "avatar_base_nohand.png"
DST_MASK = ROOT / "avatar" / "nohand_mask.png"
QA = ROOT / "avatar-test" / "nohand"
CAND = QA / "candidates"
MASKS = QA / "masks"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def side(a, b, scale=1, gap=6, labels=("before", "after")):
    A = Image.fromarray(a).resize((a.shape[1] * scale, a.shape[0] * scale), Image.LANCZOS if scale > 1 else Image.NEAREST)
    B = Image.fromarray(b).resize((b.shape[1] * scale, b.shape[0] * scale), Image.LANCZOS if scale > 1 else Image.NEAREST)
    out = Image.new("RGB", (A.width * 2 + gap, A.height + 28), (255, 255, 255))
    out.paste(A, (0, 28)); out.paste(B, (A.width + gap, 28))
    d = ImageDraw.Draw(out)
    d.text((8, 7), labels[0], fill=(0, 0, 0)); d.text((A.width + gap + 8, 7), labels[1], fill=(0, 0, 0))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--mask", default="noforearm")
    args = ap.parse_args()

    src_sha_before = sha(SRC)
    before = np.asarray(Image.open(SRC).convert("RGB"))
    after = np.asarray(Image.open(CAND / f"{args.candidate}.png").convert("RGB"))
    mask = np.asarray(Image.open(MASKS / f"{args.mask}_mask.png")) > 127
    protect = np.asarray(Image.open(MASKS / f"{args.mask}_protect.png")) > 127
    assert before.shape == after.shape == (960, 1080, 3)

    # write the final image exactly like the input format (8-bit RGB PNG, no extra chunks)
    Image.fromarray(after, "RGB").save(DST, format="PNG", optimize=False)
    shutil.copyfile(MASKS / f"{args.mask}_mask.png", DST_MASK)

    reread = np.asarray(Image.open(DST))
    src_info, dst_info = Image.open(SRC).info, Image.open(DST).info
    changed = np.any(reread != before, axis=-1)
    diff = np.abs(reread.astype(int) - before.astype(int))
    v = {
        "candidate": args.candidate, "mask_variant": args.mask,
        "size": list(Image.open(DST).size), "mode": Image.open(DST).mode,
        "src_mode": Image.open(SRC).mode, "src_info_keys": sorted(src_info), "dst_info_keys": sorted(dst_info),
        "mask_px": int(mask.sum()), "mask_pct_of_frame": round(100 * mask.mean(), 3),
        "changed_px_total": int(changed.sum()),
        "changed_px_outside_mask": int((changed & ~mask).sum()),
        "changed_px_in_protected_logo_text": int((changed & protect).sum()),
        "max_abs_diff_outside_mask": int(diff[~mask].max()),
        "mean_abs_diff_inside_mask": round(float(diff[mask].mean()), 2),
        "src_sha256_unchanged": src_sha_before == sha(SRC),
        "src_sha256": src_sha_before, "dst_sha256": sha(DST),
    }
    assert v["changed_px_outside_mask"] == 0 and v["changed_px_in_protected_logo_text"] == 0

    # ---- QA sheets
    side(before, reread).save(QA / "before_after.png")
    box = (560, 740, 1000, 960)
    cb, ca = before[box[1]:box[3], box[0]:box[2]], reread[box[1]:box[3], box[0]:box[2]]
    side(cb, ca, 2).save(QA / "zoom2x_before_after.png")
    t = (600, 800, 730, 880)
    side(before[t[1]:t[3], t[0]:t[2]], reread[t[1]:t[3], t[0]:t[2]], 4).save(QA / "zoom4x_text.png")
    s = (760, 860, 1000, 960)
    side(before[s[1]:s[3], s[0]:s[2]], reread[s[1]:s[3], s[0]:s[2]], 4).save(QA / "zoom4x_sleeve.png")

    dm = np.clip(diff.max(-1) * 8, 0, 255).astype(np.uint8)
    dmap = np.stack([dm] * 3, -1)
    edge = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)).astype(bool)
    dmap[edge] = (0, 255, 0)
    Image.fromarray(dmap).save(QA / "diff_map.png")
    c = dmap[box[1]:box[3], box[0]:box[2]]
    Image.fromarray(c).resize((c.shape[1] * 2, c.shape[0] * 2), Image.NEAREST).save(QA / "diff_zoom2x.png")

    (QA / "verify.json").write_text(json.dumps(v, indent=2))
    print(json.dumps(v, indent=2))


if __name__ == "__main__":
    main()
