"""Check a JoyVASA clip made from avatar/avatar_base_nohand.png: the edited (hand) area must stay clean and static.

Writes avatar-test/nohand/clip_frames.png (4 frames + 2x crops of the edited area) and clip_verify.json.
Run: envs/inpaint/Scripts/python.exe -I tools/nohand/verify_clip.py
"""
import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
CLIP = ROOT / "avatar-test" / "nohand" / "clip_nohand.mp4"
STILL = ROOT / "avatar" / "avatar_base_nohand.png"
MASK = ROOT / "avatar" / "nohand_mask.png"
QA = ROOT / "avatar-test" / "nohand"
W, H = 1080, 960


def main():
    still = np.asarray(Image.open(STILL).convert("RGB")).astype(np.int16)
    mask = np.asarray(Image.open(MASK)) > 127
    ys, xs = np.where(mask)
    bx0, by0, bx1, by1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(CLIP), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)
    n = len(frames)
    reg = frames[:, by0:by1, bx0:bx1].astype(np.int16)
    sreg = still[by0:by1, bx0:bx1]
    m = mask[by0:by1, bx0:bx1]
    d_still = np.abs(reg - sreg[None]).max(-1)            # per-frame |frame - still| in the edited bbox
    temporal = reg.std(0).max(-1)                          # per-pixel std over time
    # pixels that actually move over time (temporal std > 6 levels), computed in row chunks to save RAM
    tstd = np.zeros((H, W), np.float32)
    for r in range(0, H, 120):
        tstd[r:r + 120] = frames[:, r:r + 120].astype(np.float32).std(0).max(-1)
    moving = tstd > 6
    my, mx_ = np.where(moving)
    out = {
        "frames": int(n), "edited_bbox_xyxy": [int(bx0), int(by0), int(bx1), int(by1)],
        "edited_mask_vs_still_mean_abs": round(float(d_still[:, m].mean()), 3),
        "edited_mask_vs_still_p99_abs": float(np.percentile(d_still[:, m], 99)),
        "edited_mask_temporal_std_mean": round(float(temporal[m].mean()), 3),
        "edited_mask_temporal_std_max": round(float(temporal[m].max()), 3),
        "moving_region_bbox_xyxy(temporal_std>6)": [int(mx_.min()), int(my.min()), int(mx_.max()) + 1, int(my.max()) + 1] if len(my) else None,
        "animated_px_inside_edited_mask": int((moving & mask).sum()),
    }
    idx = [0, n // 3, 2 * n // 3, n - 1]
    tiles = [Image.fromarray(frames[i]).resize((540, 480), Image.LANCZOS) for i in idx]
    crops = [Image.fromarray(frames[i][740:960, 560:1000]).resize((880, 440), Image.LANCZOS) for i in idx]
    sheet = Image.new("RGB", (540 * 4, 480 + 440 * 2), (255, 255, 255))
    for k, t in enumerate(tiles):
        sheet.paste(t, (540 * k, 0))
    for k, c in enumerate(crops):
        sheet.paste(c, (880 * (k % 2) + (0 if k % 2 == 0 else 20), 480 + 440 * (k // 2)))
    sheet.save(QA / "clip_frames.png")
    (QA / "clip_verify.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
