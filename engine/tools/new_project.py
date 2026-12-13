r"""Start a new composite reel project (top half: kit scenes; bottom half: the talking avatar) with every setting that
was measured on the reference demo (work/ref_avatar), so a new video starts where the demo ended, not from d2v defaults.

  python -I tools/new_project.py <slug> [source files ...] [--brief "text / URLs"] [--title "..."] [--force]

  -> work/<slug>/   (d2v init: source/ pages + text, then the composite plan on top)
       plan.json             format 1080x960 top half, kit fonts (Alef + Google Sans), pill captions, -14 LUFS,
                             Chatterbox voice (inputs/voice_ref_clean.wav), JoyVASA avatar + LatentSync mouth,
                             music_bed null until tools/music.py makes one; kit.tiles and scenes empty: you fill them
       vo_script.json        empty clips list
       nikud_lexicon.json    readings already verified on earlier videos (בוט = bot, ...)
       pron_watch.txt        extra words the pronunciation check must flag (brands, names of this video)
       refs/REFS.md          the web references ledger (fill it BEFORE writing the script)
       media/web/raw/        Chrome screenshots (tools/chrome_shots.py grab)
       media/fonts, media/icons, media/images/logo_automatzyoni.jpg
       scenes/_examples/     the demo's scenes, to copy from (the build reads only scenes/<id>.html)
A file source (PDF, DOCX, image) goes through d2v init (pages rendered to source/pages). With no file, --brief is
written to source/brief.txt and used as the source.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = os.path.join(ROOT, "tools")
A = os.path.join(T, "d2v_assets")

PLAN = {
    "lang": "he", "dir": "rtl",
    "format": {"name": "custom", "width": 1080, "height": 960, "fps": 30},
    "safe": {"top": 200, "bottom": 90, "side": 70}, "safe_profile": "standard",
    "target_seconds": [25, 45], "max_mb": 25,
    "palette": {"bg": "#0A0A0B", "surface": "#141519", "ink": "#F2F0E8", "ink_on_surface": "#F2F0E8",
                "accent": "#D44542", "accent2": "#E3B45A", "muted": "#8E8E94"},
    "font": {"family": "Alef", "file": "Alef-Regular.ttf", "bold_file": "Alef-Bold.ttf"},
    "voice": {"provider": "chatterbox-multilingual",
              "ref": os.path.join(ROOT, "inputs", "voice_ref_clean.wav").replace("\\", "/"),
              "takes": 3, "target_wps": 2.8, "est_words_per_sec": 2.8, "exaggeration": 0.5, "cfg_weight": 0.5,
              "temperature": 0.8, "tempo": 1.25},
    "captions": {"style": "none"},  # the captions are burned in by compose (pill on the seam), not by d2v
    "scenes": [], "treatments": [], "poster_at": None, "vo_in_project": False, "fx": None, "music": None,
    "compose": {"caption_size": 64, "caption_y": 960, "mouth_y": 1460, "mouth_x": 565, "lufs": -14,
                "true_peak": -1.5, "poster_at": 1.2, "captions": "pill", "pill_font": "Alef-Bold.ttf",
                "credits_font": "Alef", "music_below_voice_db": 7, "duck_db": 5,
                "credits_extra": [["אפקטים", "Kenney / unicaegames (OpenGameArt) / CC0, ואפקטים שסונתזו מקומית"]]},
    "avatar": {"tool": "JoyVASA + LivePortrait", "license": "MIT",
               "note": "הדמות המדברת נוצרה והונפשה בבינה מלאכותית",
               "python": "envs/avatar-joyvasa/Scripts/python.exe", "script": "tools/avatar_joyvasa.py",
               "image": "avatar/avatar_base_nohand.png", "args": ["--av-offset=-0.10"],
               "lipsync": {"tool": "LatentSync 1.5 / ByteDance", "license": "Apache-2.0 (קוד), OpenRAIL++ (משקלות)",
                           "args": []}},
    "kit": {"fonts": [{"family": "KLatin", "file": "GoogleSans-VF.ttf", "weights": "400 700"},
                      {"family": "KHeb", "file": "Alef-Regular.ttf", "weights": "100 500"},
                      {"family": "KHeb", "file": "Alef-Bold.ttf", "weights": "600 900"}],
            "grid": {"cols": 5, "tile": 236, "gap": 20, "radius": 34}, "tiles": []},
    "music_bed": None,
}
LEXICON = {"בוט": "בּוֹט", "בוטים": "בּוֹטִים", "הכול": "הַכּוֹל", "אוטומציוני": "אוֹטוֹמַצְיוֹנִי",
           "מרתוני": "מָרָתוֹנִי",   # the brand: ma-ra-TO-ni (Phonikud gave mar-TO-ni)
           "כתבו": "כִּתְבוּ",       # the imperative "kitvu" of the CTA (Phonikud gave katvu = "they wrote")
           "בתגובות": "בִּתְגוּבוֹת",  # Phonikud put a stray dagesh in the tav
           "ציון": "צִיּוּן",         # a grade, tsi-YUN (Phonikud gave צִיּוֹן = the name Zion)
           "פודקאסט": "פּוֹדְקַאסְט",  # Phonikud dropped the dagesh after a comma: "fodkast"
           "משוב": "מָשׁוֹב",          # feedback, ma-SHOV (Phonikud gave מָשׁוּב = "mashuv")
           "בסיס": "בָּסִיס",           # base, BA-sis (Phonikud gave בְּסִיס = "besis")
           "סילבוס": "סִילַבּוּס", "הסילבוס": "הַסִּילַבּוּס"}   # syllabus, si-la-bus (Phonikud gave "silbus")
FONTS = {"Alef-Regular.ttf": "Alef-Regular.ttf", "Alef-Bold.ttf": "Alef-Bold.ttf", "Alef-OFL.txt": "Alef-OFL.txt",
         "GoogleSans[GRAD,opsz,wght].ttf": "GoogleSans-VF.ttf", "GoogleSans-OFL.txt": "GoogleSans-OFL.txt"}
REFS = """# מקורות ורפרנסים: {title}

ממלאים לפני כתיבת התסריט. כל עובדה, שם, מחיר או צילום מסך בסרטון צריכים שורה כאן.

## הפריטים בסרטון
| # | פריט | סוג (site / app / quote / info / social) | כתובת | השם הרשמי (כפי שמופיע בלוגו / באתר) | מה מראים | צילום |
|---|---|---|---|---|---|---|

## עובדות שאומתו ברשת
| עובדה בתסריט | מקור (URL) | מה בדיוק כתוב שם |
|---|---|---|

## תמונות ולוגואים
| קובץ | מקור | רישיון |
|---|---|---|

## פרטיות
מה נחתך או טושטש בצילומים, ולמה:
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("slug")
    ap.add_argument("sources", nargs="*")
    ap.add_argument("--brief")
    ap.add_argument("--title")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    work = os.path.join(ROOT, "work", a.slug)
    if os.path.exists(os.path.join(work, "plan.json")) and not a.force:
        raise SystemExit(f"{work} already has a plan.json (pick another slug, or --force to rewrite the plan)")
    os.makedirs(work, exist_ok=True)
    sources = [os.path.abspath(s) for s in a.sources]
    if a.brief or not sources:
        if not a.brief:
            raise SystemExit("give a source file or --brief \"what the video is about + the URLs\"")
        bp = os.path.join(work, "brief.txt")
        open(bp, "w", encoding="utf-8").write(a.brief.strip() + "\n")
        sources.append(bp)
    r = subprocess.run([sys.executable, "-I", os.path.join(T, "d2v", "d2v.py"), "init", *sources, "--slug", a.slug,
                        "--work", work, "--lang", "he", "--format", "reel"] + (["--force"] if a.force else []))
    if r.returncode:
        raise SystemExit("d2v init failed")
    pp = os.path.join(work, "plan.json")
    plan = json.load(open(pp, encoding="utf-8-sig"))
    keep = {k: plan[k] for k in ("slug", "deliver_dir") if k in plan}
    plan = dict(PLAN, title=a.title or a.slug, **keep)
    json.dump(plan, open(pp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    for d in ("media/fonts", "media/icons", "media/images", "media/web/raw", "media/music", "refs", "scenes/_examples"):
        os.makedirs(os.path.join(work, d), exist_ok=True)
    for src, dst in FONTS.items():
        shutil.copy2(os.path.join(A, "fonts", src), os.path.join(work, "media", "fonts", dst))
    for f in os.listdir(os.path.join(A, "icons")):
        shutil.copy2(os.path.join(A, "icons", f), os.path.join(work, "media", "icons", f))
    logo = os.path.join(ROOT, "inputs", "logo_automatzyoni.jpg")
    if os.path.exists(logo):
        shutil.copy2(logo, os.path.join(work, "media", "images", "logo_automatzyoni.jpg"))
    demo = os.path.join(ROOT, "work", "ref_avatar", "scenes")
    if os.path.isdir(demo):
        for f in os.listdir(demo):
            if f.endswith(".html"):
                shutil.copy2(os.path.join(demo, f), os.path.join(work, "scenes", "_examples", f))
    lp = os.path.join(work, "nikud_lexicon.json")
    if not os.path.exists(lp):
        json.dump(LEXICON, open(lp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    wp = os.path.join(work, "pron_watch.txt")
    if not os.path.exists(wp):
        open(wp, "w", encoding="utf-8").write("# words the pronunciation check must flag in this video: brands, "
                                              "names, products (one per line, without niqqud)\n")
    rp = os.path.join(work, "refs", "REFS.md")
    if not os.path.exists(rp):
        open(rp, "w", encoding="utf-8").write(REFS.format(title=plan["title"]))
    print(f"\nproject: {work}\nnext: fill refs/REFS.md (web references + Chrome shots), then facts.md, vo_script.json, "
          f"kit.tiles and scenes; python -I tools/run.py pron {work}")


if __name__ == "__main__":
    main()
