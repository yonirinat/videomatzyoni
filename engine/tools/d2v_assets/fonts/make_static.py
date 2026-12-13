"""Rebuild the static font instances in this folder from the variable fonts (libass/ffmpeg need static fonts).

  envs/matte/Scripts/python.exe -I tools/d2v_assets/fonts/make_static.py

Each static file gets its own family name (nameID 1/4/6/16) so an ASS style can pick it by name without relying on
Bold/weight matching, e.g. Fontname "LatinSans 600" or "HebHeavy 900" (keep Bold=0 in the style: no faux bold).
"""
import sys
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

HERE = Path(__file__).resolve().parent
# (source variable font, output prefix, family prefix, {weight: extra axis pins})
JOBS = [
    ("GoogleSans[GRAD,opsz,wght].ttf", "LatinSans", "LatinSans", [400, 500, 600, 700], {"opsz": 18, "GRAD": 0}),
    ("Heebo[wght].ttf", "HebHeavy", "HebHeavy", [700, 800, 900], {}),
]
STYLE = {400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold", 800: "ExtraBold", 900: "Black"}


def set_names(f, family, psname, weight, source_note):
    name = f["name"]
    keep = {0, 3, 5, 7, 8, 9, 11, 12, 13, 14}  # copyright, unique id, version, trademark, vendor, designer, urls, license
    name.names = [n for n in name.names if n.nameID in keep]
    for nid, val in {1: family, 2: "Regular", 4: family, 6: psname, 16: family, 17: "Regular",
                     3: f"{psname};static instance of {source_note}"}.items():
        name.setName(val, nid, 3, 1, 0x409)
        name.setName(val, nid, 1, 0, 0)
    os2 = f["OS/2"]
    os2.usWeightClass = weight
    os2.fsSelection = (os2.fsSelection & ~0b1100001) | 0b1000000  # clear italic/bold, set REGULAR
    f["head"].macStyle = 0


def main():
    for src, prefix, fam, weights, pins in JOBS:
        for w in weights:
            vf = TTFont(HERE / src)
            axes = {a.axisTag for a in vf["fvar"].axes}
            loc = {"wght": w, **{k: v for k, v in pins.items() if k in axes}}
            loc.update({a.axisTag: a.defaultValue for a in vf["fvar"].axes if a.axisTag not in loc})
            st = instancer.instantiateVariableFont(vf, loc, inplace=False, updateFontNames=False)
            for t in ("STAT", "MVAR", "HVAR", "avar"):
                if t in st:
                    del st[t]
            set_names(st, f"{fam} {w}", f"{prefix}-{w}", w, f"{src} at " + ",".join(f"{k}={v:g}" for k, v in loc.items()))
            out = HERE / f"{prefix}-{w}.ttf"
            st.save(out)
            print(f"{out.name}: {STYLE.get(w, w)} ({out.stat().st_size / 1e6:.2f} MB) from {src} {loc}")


if __name__ == "__main__":
    sys.exit(main())
