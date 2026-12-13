"""Side-by-side 2x crops of the edited area for several candidates (method comparison).

Run: envs/inpaint/Scripts/python.exe -I tools/nohand/compare_sheet.py OUT.png cand1 cand2 ...
(candidate names refer to avatar-test/nohand/candidates/<name>.png; 'original' = avatar/avatar_base.png)
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
BOX = (560, 740, 1000, 960)
COLS = 2


def main():
    out, names = sys.argv[1], sys.argv[2:]
    tiles = []
    for n in names:
        p = ROOT / "avatar" / "avatar_base.png" if n == "original" else ROOT / "avatar-test" / "nohand" / "candidates" / f"{n}.png"
        im = Image.open(p).convert("RGB").crop(BOX)
        tiles.append((n, im.resize((im.width * 2, im.height * 2), Image.LANCZOS)))
    w, h = tiles[0][1].size
    rows = (len(tiles) + COLS - 1) // COLS
    sheet = Image.new("RGB", (COLS * (w + 6), rows * (h + 24)), (255, 255, 255))
    d = ImageDraw.Draw(sheet)
    for i, (n, im) in enumerate(tiles):
        x, y = (i % COLS) * (w + 6), (i // COLS) * (h + 24)
        sheet.paste(im, (x, y + 22))
        d.text((x + 6, y + 5), n, fill=(0, 0, 0))
    sheet.save(out)


if __name__ == "__main__":
    main()
