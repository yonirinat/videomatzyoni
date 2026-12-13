r"""Pronunciation gate: read the vocalized TTS text BEFORE it goes to the voice model, and approve it.

Why: the voice model reads the niqqud literally, and the ASR check after it cannot hear vowels (a take that says
"בּוּט" = "but" instead of "בּוֹט" = "bot" transcribes as "בוט" and passes with WER 0). So the vowels are checked
on the text: every word is transliterated to Latin letters (what the model will SAY), risky words are flagged,
and the voice step refuses to run until the current text of every clip has been approved.

  python -I tools/pron_check.py <work>                 report -> <work>/PRONUNCIATION.md (+ summary on stdout)
  python -I tools/pron_check.py <work> --approve [--only v01,v02]
                                                        record the current tts of those clips as checked
  python -I tools/pron_check.py <work> --gate [--only ...]
                                                        exit 2 if a clip has Latin/digits or unapproved text
  python -I tools/pron_check.py --word "בּוֹט"            transliterate one vocalized word or line

Flags (a flagged word is not an error: read its transliteration and either accept it or pin a reading in
<work>/nikud_lexicon.json, then run the niqqud step again):
  LATIN/DIGIT  the caption holds Latin letters or digits: write the spoken words in Hebrew (error)
  BARE         Phonikud left the word without niqqud
  WATCH        a loanword / tech term / brand from the watch list, <work>/pron_watch.txt or plan.kit.tiles names
  FOREIGN      spelling that marks a loanword: geresh (צ'אט), gershayim (CRM-like acronyms), double vav
  PINNED       taken from nikud_lexicon.json (shown so you can re-read it, not a problem)
Approvals live in <work>/pron_approved.json as {clip id: sha1 of its tts}; any change to the text re-opens it.
"""
import argparse
import hashlib
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hebrew import caption_words, strip_niqqud  # noqa: E402

# loanwords and tech terms that Phonikud has read (or can read) with the wrong vowels; extend per project in
# <work>/pron_watch.txt (one word per line)
WATCH = """בוט בוטים צ'אט צאט צ'טבוט וואטסאפ ווטסאפ אפליקציה אפליקציות אפ דשבורד סטארטאפ מאנדיי מנדיי גוגל
פייסבוק אינסטגרם טיקטוק לינקדאין יוטיוב אקסל אאוטלוק זום וובינר ווב אתר אונליין פרומפט ליד לידים קמפיין קמפיינים
סושיאל פוסט פוסטים רילס רילז סטורי סטוריז טמפלייט טמפלט אוטומציה אוטומציות אלגוריתם דיגיטל דיגיטלי מרקטינג
ביזנס פרימיום בלוג דומיין הוסטינג שופ קורס קורסים וידאו סרטון פודקאסט סטודיו בטא דמו לוגו פלטפורמה
סייבר דאטה קוד קודים API איי איי סי אר אם וויז פייפאל ביט פייבוקס סקייפ""".split()

LET = {"ב": ("b", "v"), "כ": ("k", "kh"), "ך": ("k", "kh"), "פ": ("p", "f"), "ף": ("p", "f")}
CONS = {"ג": "g", "ד": "d", "ה": "h", "ו": "v", "ז": "z", "ח": "kh", "ט": "t", "י": "y", "ל": "l", "מ": "m",
        "ם": "m", "נ": "n", "ן": "n", "ס": "s", "צ": "ts", "ץ": "ts", "ק": "k", "ר": "r", "ת": "t", "א": "", "ע": ""}
GERESH = {"ג": "j", "ז": "zh", "צ": "ch", "ץ": "ch", "ת": "th", "ט": "th", "ד": "dh"}
VOW = {"ֱ": "e", "ֲ": "a", "ֳ": "o", "ִ": "i", "ֵ": "e", "ֶ": "e", "ַ": "a",
       "ָ": "a", "ֹ": "o", "ֺ": "o", "ֻ": "u", "ׇ": "o"}
SHVA, DAGESH, SHIN, SIN, STRESS, METEG = "ְ", "ּ", "ׁ", "ׂ", "֫", "ֽ"


def _clusters(word):
    """[(letter, marks, geresh)] for one vocalized word."""
    out = []
    for ch in word:
        if "א" <= ch <= "ת":
            out.append([ch, "", False])
        elif out and ("֑" <= ch <= "ׇ"):
            out[-1][1] += ch
        elif out and ch in "'׳":
            out[-1][2] = True
    return out


def translit(word):
    """Latin reading of a vocalized Hebrew word, e.g. בּוֹט -> bot, בּוּט -> but, לָקוֹחַ -> lakoach."""
    cl = _clusters(word)
    s = []
    skip = False
    for i, (c, m, ger) in enumerate(cl):
        if skip:
            skip = False
            continue
        vow = "".join(VOW[x] for x in m if x in VOW)
        stress = "ˈ" if STRESS in m else ""
        last = i == len(cl) - 1
        prev = cl[i - 1][1] if i else ""
        if c == "ו" and not ger:
            if "ֹ" in m or "ֺ" in m:          # holam male
                s.append(stress + "o")
                continue
            if DAGESH in m and not vow:                  # shuruk
                s.append(stress + "u")
                continue
            if not m and i and any(x in prev for x in "ֹֻ"):
                continue                                 # mater after holam / kubuts: tokhen, hakol
            if i + 1 < len(cl) and cl[i + 1][0] == "ו" and not cl[i + 1][2] and DAGESH not in cl[i + 1][1]                     and "ֹ" not in cl[i + 1][1]:
                nxt = cl[i + 1][1]                       # double vav = one consonant v (vatsap)
                vow = vow or "".join(VOW[x] for x in nxt if x in VOW)
                skip = True
                s.append(stress + "v" + vow)
                continue
        if c == "י" and not vow and not ger and i and any(x in cl[i - 1][1] for x in "ִֵֶ"):
            continue                                     # mater lectionis after i/e
        if c == "י" and not m and i and cl[i - 1][0] == "י" and not cl[i - 1][1]:
            continue                                     # double yod = one y (mandey)
        if c == "ה" and last and not vow and DAGESH not in m:
            continue                                     # silent final he
        if ger and c in GERESH:
            con = GERESH[c]
        elif c in LET:
            con = LET[c][0] if DAGESH in m else LET[c][1]
        elif c == "ש":
            con = "s" if SIN in m else "sh"
        else:
            con = CONS.get(c, c)
        nxt_alef = i + 1 < len(cl) and cl[i + 1][0] in "אע" and any(x in VOW for x in cl[i + 1][1])
        # the article ה / the relative ש double the next letter, whose shva was the word's first one: vocal
        # (ha-me-lakhutit, she-me-khina); inside a word modern Hebrew drops it (mekablim, aplikatsya)
        forte = DAGESH in m and c not in "ו" and i == 1 and cl[0][0] in "הש" and any(x in VOW for x in prev)
        conj_u = i == 1 and cl[0][0] == "ו" and DAGESH in cl[0][1]   # u- before a word-initial shva: u-me-kablim
        if vow == "" and SHVA in m and not last and (i == 0 or METEG in m or forte or conj_u or (SHVA in prev and not nxt_alef)):
            vow = "e"                                     # vocal shva: word start, meteg, second of two
        if last and c in "חעה" and "ַ" in m:         # patach genuva: lakoach
            s.append(stress + "a" + con)
        else:
            s.append(stress + con + vow)
    return "".join(s)


def _key(w):
    return [(c, "".join(sorted(m.replace(STRESS, "").replace(METEG, ""))), g) for c, m, g in _clusters(w)]


def _words(text):
    return [w for w in re.split(r"[\s|]+", text) if re.search(r"[א-תA-Za-z0-9]", w)]


def _clean(w):
    return re.sub(r"^[^א-תA-Za-z0-9]+|[^א-תA-Za-z0-9֑-ׇ'׳\"״]+$", "", w)


def _sha(t):
    return hashlib.sha1(t.encode("utf-8")).hexdigest()


def load(work):
    vs = json.load(open(os.path.join(work, "vo_script.json"), encoding="utf-8"))
    lex_p = os.path.join(work, "nikud_lexicon.json")
    lex = json.load(open(lex_p, encoding="utf-8")) if os.path.exists(lex_p) else {}
    watch = set(WATCH)
    wp = os.path.join(work, "pron_watch.txt")
    if os.path.exists(wp):
        watch |= {l.strip() for l in open(wp, encoding="utf-8") if l.strip() and not l.startswith("#")}
    pp = os.path.join(work, "plan.json")
    if os.path.exists(pp):
        plan = json.load(open(pp, encoding="utf-8-sig"))
        for t in (plan.get("kit") or {}).get("tiles") or []:
            watch |= set(caption_words(t.get("name", "")))
    ap = os.path.join(work, "pron_approved.json")
    appr = json.load(open(ap, encoding="utf-8")) if os.path.exists(ap) else {}
    return vs, lex, watch, appr, ap


def _bare(w):
    return w and not re.search(r"[ְ-ׇּׁׂ]", w) and re.search(r"[א-ת]", w)


def analyse(work, only=None):
    vs, lex, watch, appr, ap = load(work)
    lex_keys = {k: v for k, v in lex.items() if not k.startswith("_")}
    rows = []
    for c in vs["clips"]:
        if only and c["id"] not in only:
            continue
        cap, tts = c.get("caption", ""), c.get("tts", "")
        raw = c.get("tts_phonikud_raw", "")
        errs, flags = [], []
        for w in caption_words(cap):
            if re.search(r"[A-Za-z0-9]", w):
                errs.append((w, "LATIN/DIGIT"))
        tw = [_clean(w) for w in _words(tts)]
        rw = [_clean(w) for w in _words(raw.replace("|", ""))] if raw else []
        if len(rw) != len(tw):
            rw = []
        # the raw Phonikud word carries stress and vocal-shva marks; use it only where it is the same reading as
        # the text the model gets (a lexicon override or cleaning changes the vowels)
        rw = [r if r and _key(r) == _key(t) else t for r, t in zip(rw, tw)] or tw
        for i, w in enumerate(tw):
            base = strip_niqqud(w).replace("'", "").replace("׳", "")
            core = strip_niqqud(w)
            reasons = []
            if _bare(w):
                reasons.append("BARE")
            stem = base[1:] if len(base) > 3 and base[0] in "ובכלמשה" else base
            if base in watch or stem in watch:
                reasons.append("WATCH")
            if re.search(r"['׳\"״]", core) or "וו" in base:
                reasons.append("FOREIGN")
            pinned = core in lex_keys or (len(core) > 2 and core[1:] in lex_keys)
            if pinned:
                reasons.append("PINNED")
            if reasons:
                flags.append({"word": w, "reads": translit(rw[i]), "why": reasons})
        rows.append({"id": c["id"], "caption": cap, "tts": tts, "reads": " ".join(translit(w) for w in rw),
                     "errors": errs, "flags": flags, "approved": appr.get(c["id"]) == _sha(tts) and bool(tts),
                     "sha": _sha(tts)})
    return rows, appr, ap


def report(work, rows):
    md = ["# הגייה: בדיקה לפני הקריינות", "",
          "כל שורה כאן היא מה שמודל הדיבור יקרא. התעתיק הלטיני מראה איך הניקוד יישמע (sh=ש, kh=ח/כ רפה, ˈ=הטעמה).",
          "מילה מסומנת: קרא את התעתיק. אם הוא שגוי, קבע ניקוד ב-`nikud_lexicon.json` והרץ שוב את שלב הניקוד.",
          "בסוף: `python -I tools/run.py pron <work> --approve`.", ""]
    for r in rows:
        md += [f"## {r['id']} {'✅ אושר' if r['approved'] else '⏳ לא אושר'}", "",
               f"- כתובית: {r['caption']}", f"- למודל: {r['tts']}", f"- נשמע: `{r['reads']}`", ""]
        for w, why in r["errors"]:
            md.append(f"- ❌ **{w}** ({why}): לכתוב במילים עבריות")
        if r["flags"]:
            md += ["| מילה | נשמע | סיבה |", "|---|---|---|"]
            md += [f"| {f['word']} | `{f['reads']}` | {', '.join(f['why'])} |" for f in r["flags"]]
        md.append("")
    open(os.path.join(work, "PRONUNCIATION.md"), "w", encoding="utf-8").write("\n".join(md))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("work", nargs="?")
    p.add_argument("--only")
    p.add_argument("--approve", action="store_true")
    p.add_argument("--gate", action="store_true")
    p.add_argument("--word")
    a = p.parse_args()
    if a.word:
        print(" ".join(f"{w} -> {translit(w)}" for w in _words(a.word)))
        return
    if not a.work:
        p.error("work folder needed")
    work = os.path.abspath(a.work)
    only = set(a.only.split(",")) if a.only else None
    rows, appr, ap = analyse(work, only)
    report(work, rows)
    n_err = sum(len(r["errors"]) for r in rows)
    for r in rows:
        mark = "OK " if r["approved"] else "-- "
        risky = [f"{f['word']}={f['reads']}({'/'.join(x for x in f['why'] if x != 'PINNED') or 'pinned'})"
                 for f in r["flags"]]
        print(f"{mark}{r['id']}: {r['reads']}")
        for w, why in r["errors"]:
            print(f"     ERROR {why}: {w}")
        if risky:
            print("     check: " + "  ".join(risky))
    print(f"-> {os.path.join(work, 'PRONUNCIATION.md')}")
    if a.approve:
        if n_err:
            raise SystemExit(f"{n_err} word(s) with Latin letters/digits: write them in Hebrew first")
        for r in rows:
            appr[r["id"]] = r["sha"]
        json.dump(appr, open(ap, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"approved {len(rows)} clip(s): {', '.join(r['id'] for r in rows)}")
    elif a.gate:
        todo = [r["id"] for r in rows if not r["approved"]]
        if n_err or todo:
            print(f"PRONUNCIATION GATE: {n_err} error(s); not approved: {', '.join(todo) or '-'}")
            sys.exit(2)
        print("PRONUNCIATION GATE: OK")


if __name__ == "__main__":
    main()
