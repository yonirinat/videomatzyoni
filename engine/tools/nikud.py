"""Vocalize the TTS text with Phonikud and keep the three text layers consistent.

Runs in envs/nikud (phonikud-onnx). Model: Phonikud/phonikud-onnx -> phonikud-1.0.int8.onnx (Hugging Face).

  envs/nikud/Scripts/python.exe tools/nikud.py script <work>/vo_script.json [--only v01,v02] [--force]
  envs/nikud/Scripts/python.exe tools/nikud.py text "משפט לבדיקה"

For every clip in vo_script.json:
  caption  (you write)  the spoken words, no niqqud, '|' = caption line break, numbers as words
  screen_text (you write) what the scene shows (digits as in the source)
  tts      (this tool)  Phonikud(caption) -> cleaned to regular niqqud -> lexicon overrides
  spoken   (this tool)  = caption (the field the doc-to-video layout reads)
A clip whose tts was edited by hand keeps it (tts_locked: true) unless --force.

Manual fixes for names, foreign terms, numbers and acronyms go in <work>/nikud_lexicon.json:
  {"אוטומציוני": "אוֹטוֹמַצְיוֹנִי", "AI": "אֵיי אַיי"}
Keys are matched on the unvocalized word (exact, then without a one-letter prefix ו/ה/ב/ל/מ/ש/כ).
Every run re-checks that tts without niqqud says exactly the caption's words, and writes VO-SCRIPT.md.
"""
import argparse
import json
import os
import re
import sys
import unicodedata

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hebrew import caption_words, clean_phonikud, strip_niqqud  # noqa: E402

REPO, FILE = "Phonikud/phonikud-onnx", "phonikud-1.0.int8.onnx"
_model = None


def model():
    global _model
    if _model is None:
        from huggingface_hub import hf_hub_download
        from phonikud_onnx import Phonikud
        _model = Phonikud(hf_hub_download(REPO, FILE))
    return _model


def vocalize(text):
    raw = model().add_diacritics(text)
    return raw, clean_phonikud(raw)


def load_lexicon(work):
    p = os.path.join(work, "nikud_lexicon.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8-sig") as f:
        return {unicodedata.normalize("NFC", k): unicodedata.normalize("NFC", v) for k, v in json.load(f).items()
                if not k.startswith("_")}


def apply_lexicon(tts, lex):
    if not lex:
        return tts, []
    used = []
    toks = re.split(r"(\s+)", tts)
    for i, t in enumerate(toks):
        if not t.strip():
            continue
        m = re.match(r"^([^\w֐-׿]*)(.*?)([^\w֐-׿]*)$", t)
        pre, word, post = m.groups()
        plain = strip_niqqud(word)
        if plain in lex:
            toks[i] = pre + lex[plain] + post
            used.append(plain)
        elif len(plain) > 2 and plain[0] in "והבלמשכ" and plain[1:] in lex:
            # keep the vocalized prefix letter as Phonikud wrote it
            pfx = re.match(r"^.[֑-ׇ]*", word).group(0)
            toks[i] = pre + pfx + lex[plain[1:]] + post
            used.append(plain)
    return "".join(toks), used


def check_clip(c):
    """Problems with one clip's three layers (empty list = consistent)."""
    probs = []
    cap = caption_words(c.get("caption", ""))
    tts = caption_words(c.get("tts", ""))
    if cap != tts:
        probs.append(f"tts words != caption words: {tts} vs {cap}")
    if re.search(r"[֑-ׇ]", c.get("caption", "")):
        probs.append("caption has niqqud")
    if re.search(r"[֑-ׇ]", c.get("screen_text", "")):
        probs.append("screen_text has niqqud")
    if re.search(r"\d", c.get("caption", "")):
        probs.append("caption has digits: numbers are written as words in caption/tts")
    bad = [ch for ch in unicodedata.normalize("NFD", c.get("tts", ""))
           if 0x0591 <= ord(ch) <= 0x05C7 and not (0x05B0 <= ord(ch) <= 0x05BC or ord(ch) in (0x05C1, 0x05C2, 0x05C7, 0x05BE))]
    if bad:
        probs.append("tts has marks other than regular niqqud: " + " ".join(f"U+{ord(b):04X}" for b in sorted(set(bad))))
    if "|" in c.get("tts", ""):
        probs.append("tts contains '|'")
    return probs


def md_escape(s):
    return (s or "").replace("|", "¦").replace("\n", " ")


def write_vo_script_md(work, script, path=None):
    path = path or os.path.join(work, "VO-SCRIPT.md")
    rows = ["# VO-SCRIPT - שלוש שכבות הטקסט", "",
            "`¦` = מעבר שורה בכתובית (בקובץ: `|`). `caption` זהה במילים ל-`tts` בלי הניקוד.", "",
            "| id | screen_text (מסך) | caption (כתובית) | tts (Chatterbox, מנוקד) | בדיקה |",
            "|---|---|---|---|---|"]
    for c in script["clips"]:
        p = check_clip(c)
        rows.append(f"| {c['id']} | {md_escape(c.get('screen_text'))} | {md_escape(c.get('caption'))} | "
                    f"{md_escape(c.get('tts'))} | {'OK' if not p else '; '.join(p)} |")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")
    return path


def cmd_script(a):
    p = a.path
    work = os.path.dirname(os.path.abspath(p))
    with open(p, encoding="utf-8-sig") as f:
        script = json.load(f)
    lex = load_lexicon(work)
    only = set(filter(None, (a.only or "").split(",")))
    bad = 0
    for c in script["clips"]:
        if "caption" not in c:
            c["caption"] = c.get("spoken", "")
        c["caption"] = strip_niqqud(c["caption"]).strip()
        c["spoken"] = c["caption"]  # the doc-to-video layout reads 'spoken'
        if only and c["id"] not in only:
            pass
        elif c.get("tts_locked") and not a.force:
            pass
        else:
            plain = re.sub(r"\s+", " ", c["caption"].replace("|", " ")).strip()
            raw, clean = vocalize(plain)
            tts, used = apply_lexicon(clean, lex)
            c["tts_phonikud_raw"] = raw
            c["tts"] = tts
            c["lexicon_used"] = used
        probs = check_clip(c)
        c["nikud_check"] = probs or "OK"
        bad += bool(probs)
        print(f"{c['id']}: {c['tts']}" + (f"   !! {probs}" if probs else ""))
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(script, f, ensure_ascii=False, indent=1)
    md = write_vo_script_md(work, script)
    print(f"wrote {p} and {md}" + (f" | {bad} clip(s) need a fix" if bad else " | all clips consistent"))


def cmd_text(a):
    raw, clean = vocalize(a.text)
    print("raw:  ", raw)
    print("clean:", clean)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("script")
    s.add_argument("path")
    s.add_argument("--only")
    s.add_argument("--force", action="store_true")
    s = sp.add_parser("text")
    s.add_argument("text")
    a = ap.parse_args()
    {"script": cmd_script, "text": cmd_text}[a.cmd](a)
