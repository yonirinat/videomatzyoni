"""Build the hand-removal mask for avatar/avatar_base.png.

Outputs (never touches the input), per variant name V:
  avatar-test/nohand/masks/V_mask.png     binary mask (255 = pixels that may change)
  avatar-test/nohand/masks/V_alpha.png    feathered composite alpha (0 outside the mask)
  avatar-test/nohand/masks/V_protect.png  protected pixels (logo + text [+ forearm strip])
  avatar-test/nohand/masks/V_overlay.png  2x overlay for review
  avatar-test/nohand/masks/V_info.json
(finalize.py copies the chosen V_mask.png to avatar/nohand_mask.png)

Run: envs/inpaint/Scripts/python.exe -I tools/nohand/make_mask.py --variant keep --dilate 14
     envs/inpaint/Scripts/python.exe -I tools/nohand/make_mask.py --variant noforearm --no-forearm-keep
"""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "avatar" / "avatar_base.png"
QA = ROOT / "avatar-test" / "nohand" / "masks"

ap = argparse.ArgumentParser()
ap.add_argument("--variant", default="keep")
ap.add_argument("--dilate", type=int, default=14)
ap.add_argument("--no-forearm-keep", action="store_true")
ARGS = ap.parse_args()
DILATE = ARGS.dilate                                      # px around the hand silhouette
FEATHER = 6                                               # px soft ramp at the outer edge
TEXT_GUARD = 1                                            # px ring kept original around logo/text glyphs


def disk(r):
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def main():
    QA.mkdir(parents=True, exist_ok=True)
    a = np.asarray(Image.open(SRC).convert("RGB")).astype(np.int32)
    R, G, B = a[..., 0], a[..., 1], a[..., 2]
    H, W = R.shape
    yy, xx = np.mgrid[0:H, 0:W]

    # 1) skin segmentation in the lower-right region (hand is skin-toned on a near-black shirt)
    roi = (xx >= 590) & (xx < 990) & (yy >= 760)
    skin = (roi & (R >= 60) & (R - B >= 28) & (R >= G)).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(skin, 8)
    k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    hand = (lab == k).astype(np.uint8)

    # 2) forearm strip below the sleeve hem (bottom-right) stays: an arm hanging in the sleeve
    #    naturally shows skin under the hem. Hem bottom is at y~952, sleeve opening x~862..966.
    fk = ((yy >= 938) & (xx >= 866) & (xx <= 970) & (R >= 50) & (R - B >= 20)).astype(np.uint8)
    fk = cv2.morphologyEx(fk, cv2.MORPH_CLOSE, disk(2))
    nf, labf, stf, _ = cv2.connectedComponentsWithStats(fk, 8)
    forearm_keep = np.zeros((H, W), bool)
    for i in range(1, nf):  # components touching the bottom edge = forearm below the hem
        if stf[i, cv2.CC_STAT_TOP] + stf[i, cv2.CC_STAT_HEIGHT] >= H:
            forearm_keep |= (labf == i)
    forearm_keep = cv2.dilate(forearm_keep.astype(np.uint8), disk(1)).astype(bool) & (xx >= 866)
    if ARGS.no_forearm_keep:
        forearm_keep[:] = False

    # 3) solid hand silhouette: close finger gaps, fill holes
    solid = cv2.morphologyEx(hand, cv2.MORPH_CLOSE, disk(6))
    ff = solid.copy()
    pad = np.zeros((H + 2, W + 2), np.uint8)
    cv2.floodFill(ff, pad, (0, 0), 1)
    holes = (ff == 0)
    solid = (solid.astype(bool) | holes)
    solid &= ~forearm_keep

    # 4) logo + text protection (bright, low-saturation pixels in the logo box, not the hand)
    mx, mn = a.max(-1), a.min(-1)
    near_hand = cv2.dilate(hand, disk(1)).astype(bool)
    logo = (xx >= 570) & (xx <= 715) & (yy >= 715) & (yy <= 852) & (mx >= 85) & ((mx - mn) < 50) & ~near_hand
    # keep only components of decent size (drop stray grey pixels)
    n2, lab2, st2, _ = cv2.connectedComponentsWithStats(logo.astype(np.uint8), 8)
    logo_clean = np.zeros_like(logo)
    for i in range(1, n2):
        if st2[i, cv2.CC_STAT_AREA] >= 4:
            logo_clean |= (lab2 == i)
    ring = cv2.dilate(logo_clean.astype(np.uint8), disk(TEXT_GUARD)).astype(bool) & ~logo_clean
    # ring pixels tinted by the fingertip's warm spill (dark, R-B high, close to the hand) are shirt,
    # not glyph: let them be repainted, otherwise an orange line stays under the letters.
    d_hand = cv2.distanceTransform((1 - hand).astype(np.uint8), cv2.DIST_L2, 5)
    warm_ring = ring & (R - B >= 10) & (mx < 70) & (d_hand <= 12)
    protect_logo = logo_clean | (ring & ~warm_ring)
    protect = protect_logo | forearm_keep

    # 5) dilate, subtract protection
    mask = cv2.dilate(solid.astype(np.uint8), disk(DILATE)).astype(bool) & ~protect

    # 6) feathered alpha: 1 on the hand core (+spill), ramp to 0 at the mask's outer edge.
    d_in = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5)  # distance to outside
    ramp = np.clip(d_in / FEATHER, 0, 1)
    ramp = ramp * ramp * (3 - 2 * ramp)  # smoothstep
    core = cv2.dilate(solid.astype(np.uint8), disk(max(DILATE - FEATHER, 1))).astype(bool) & mask
    alpha = np.where(core, 1.0, ramp) * mask
    # anything that is hand skin itself must be fully replaced
    assert np.all(alpha[solid & mask] == 1.0)

    V = ARGS.variant
    Image.fromarray((mask * 255).astype(np.uint8)).save(QA / f"{V}_mask.png")
    Image.fromarray(np.round(alpha * 255).astype(np.uint8)).save(QA / f"{V}_alpha.png")
    Image.fromarray((protect * 255).astype(np.uint8)).save(QA / f"{V}_protect.png")

    vis = a.astype(np.float32).copy()
    vis[mask] = 0.55 * vis[mask] + 0.45 * np.array([0, 255, 0])
    vis[protect] = 0.5 * vis[protect] + 0.5 * np.array([255, 0, 255])
    c = vis[700:960, 540:1000].clip(0, 255).astype(np.uint8)
    Image.fromarray(c).resize((c.shape[1] * 2, c.shape[0] * 2), Image.NEAREST).save(QA / f"{V}_overlay.png")

    ys, xs = np.where(mask)
    info = {
        "variant": V, "forearm_keep": not ARGS.no_forearm_keep,
        "dilate_px": DILATE, "feather_px": FEATHER, "text_guard_px": TEXT_GUARD,
        "hand_skin_px": int(hand.sum()), "solid_px": int(solid.sum()),
        "mask_px": int(mask.sum()), "mask_bbox_xyxy": [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1],
        "protect_logo_px": int(protect_logo.sum()), "forearm_keep_px": int(forearm_keep.sum()),
        "mask_overlaps_logo": int((mask & logo_clean).sum()),
        "warm_ring_px_released": int(warm_ring.sum()),
    }
    (QA / f"{V}_info.json").write_text(json.dumps(info, indent=2))
    print(json.dumps(info))


if __name__ == "__main__":
    main()
