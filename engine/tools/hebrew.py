"""Hebrew text helpers shared by the voice tools (pure Python, no dependencies).

- strip_niqqud / clean_phonikud: niqqud handling
- caption_words: the words of a caption ('|' breaks and punctuation removed)
- canon_tokens: comparable tokens, with spoken number-word runs collapsed to digits, so a transcript that
  writes "10" matches a script that says "עשר"
"""
import re
import unicodedata

# regular niqqud kept for the TTS: U+05B0..U+05BC (shva..dagesh), U+05C1/U+05C2 (shin/sin dots), U+05C7 (qamats qatan)
KEEP = set(range(0x05B0, 0x05BD)) | {0x05C1, 0x05C2, 0x05C7}
HEB_MARKS = re.compile(r"[֑-ׇ]")


def strip_niqqud(s):
    return HEB_MARKS.sub("", unicodedata.normalize("NFD", s)).replace("־", "־")


def clean_phonikud(s):
    """Keep only regular niqqud; drop cantillation, meteg/stress marks (e.g. U+05AB, U+05BD) and the '|'
    Phonikud puts between a prefix and its word."""
    s = unicodedata.normalize("NFD", s)
    out = []
    for ch in s:
        o = ord(ch)
        if 0x0591 <= o <= 0x05C7 and ch not in ("־", "׀", "׃", "׆"):  # marks (not punctuation)
            if o in KEEP:
                out.append(ch)
            continue
        if ch == "|":
            continue
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


PUNCT = re.compile(r"[^\wְ-ׇ%₪$€'\"״׳-]", re.U)


def caption_words(caption):
    """Words of a caption / tts line: '|' removed, niqqud removed, outer punctuation stripped."""
    t = strip_niqqud(caption.replace("|", " "))
    return [w for w in (re.sub(r"^[^\w%₪$€]+|[^\w%₪$€]+$", "", x) for x in t.split()) if w]


def norm(w):
    w = strip_niqqud(w).lower()
    w = w.replace("״", '"').replace("׳", "'")
    return re.sub(r"[^\w%₪$€]", "", w)


# ------------------------------------------------------------------ spoken numbers -> digits
UNITS = {
    "אחת": 1, "אחד": 1, "שתיים": 2, "שניים": 2, "שתי": 2, "שני": 2,
    "שלוש": 3, "שלושה": 3, "שלושת": 3, "ארבע": 4, "ארבעה": 4, "ארבעת": 4,
    "חמש": 5, "חמישה": 5, "חמשת": 5, "שש": 6, "שישה": 6, "ששת": 6,
    "שבע": 7, "שבעה": 7, "שבעת": 7, "שמונה": 8, "שמונת": 8, "תשע": 9, "תשעה": 9, "תשעת": 9,
}
TEN = {"עשר": 10, "עשרה": 10, "עשרת": 10}
TENS = {"עשרים": 20, "שלושים": 30, "ארבעים": 40, "חמישים": 50, "שישים": 60, "שבעים": 70, "שמונים": 80, "תשעים": 90}
HUNDREDS = {"מאה": 100, "מאתיים": 200}
THOUSANDS = {"אלף": 1000, "אלפיים": 2000}
MULT = {"מאות": 100, "אלפים": 1000, "מיליון": 1_000_000, "מיליונים": 1_000_000}
ALL = set(UNITS) | set(TEN) | set(TENS) | set(HUNDREDS) | set(THOUSANDS) | set(MULT)


def _num_word(w, first):
    """(value-word, had_vav) if w is a number word, allowing a leading ו (and, on the first word only,
    a prefix ב/ל/מ/ה/כ/ש)."""
    if w in ALL:
        return w, False
    if len(w) > 2 and w[0] == "ו" and w[1:] in ALL:
        return w[1:], True
    if first and len(w) > 2 and w[0] in "בלמהכש" and w[1:] in ALL:
        return w[1:], False
    return None, False


def _value(words):
    total, cur, last = 0, 0, 0  # last = value of the word just added to cur (a multiplier applies to it)
    for w in words:
        if w in UNITS:
            last = UNITS[w]
            cur += last
        elif w in TEN:
            last = 10  # "עשר" alone, or the "-teen" after a unit ("אחת עשרה")
            cur += 10
        elif w in TENS:
            last = TENS[w]
            cur += last
        elif w in HUNDREDS:
            last = HUNDREDS[w]
            cur += last
        elif w in THOUSANDS:
            total += THOUSANDS[w]
            last = 0
        elif w == "מאות":  # "שלוש מאות" = 3 x 100
            cur += last * 99 if last else 100
            last = 0
        elif w == "אלפים":  # "ארבעת אלפים" / "עשרת אלפים" / "חמישים אלף"
            total += (cur or 1) * 1000
            cur, last = 0, 0
        elif w in ("מיליון", "מיליונים"):
            total += (cur or 1) * 1_000_000
            cur, last = 0, 0
    return total + cur


def canon_tokens(words):
    """Normalised tokens with each run of spoken number words collapsed into one digit token.
    Returns [(token, [indices of the source words it covers])]."""
    out, i, n = [], 0, len(words)
    nw = [norm(w) for w in words]
    while i < n:
        w = nw[i]
        if re.fullmatch(r"\d[\d,.]*", w):
            out.append((w.replace(",", ""), [i]))
            i += 1
            continue
        split_vav = (w == "ו" and i + 1 < n and re.fullmatch(r"\d+", nw[i + 1]) and out and out[-1][0].isdigit()
                     and int(out[-1][0]) % 10 ** len(nw[i + 1]) == 0)  # "2020", "ו", "4": a split "ו-4"
        if split_vav:
            out[-1] = (str(int(out[-1][0]) + int(nw[i + 1])), out[-1][1] + [i, i + 1])
            i += 2
            continue
        m = re.fullmatch(r"ו(\d+)", w)  # "2020, ו-4" as a transcript writes 2024
        if m and out and out[-1][0].isdigit() and int(out[-1][0]) % 10 ** len(m[1]) == 0:
            out[-1] = (str(int(out[-1][0]) + int(m[1])), out[-1][1] + [i])
            i += 1
            continue
        base, vav0 = _num_word(w, True)
        if base is None:
            out.append((w, [i]))
            i += 1
            continue
        run, idx = [base], [i]
        j = i + 1
        while j < n:
            b, vav = _num_word(nw[j], False)
            if b is None:
                break
            run.append(b)
            idx.append(j)
            j += 1
        # a bare "שני"/"שתי" etc. followed by a noun is still a number; keep it as digits
        v = _value(run)
        if vav0 and out and out[-1][0].isdigit() and int(out[-1][0]) % 10 ** len(str(v)) == 0:
            out[-1] = (str(int(out[-1][0]) + v), out[-1][1] + idx)  # "2020 וארבע"
        else:
            out.append((str(v), idx))
        i = j
    return out


SYMBOLS = {"%": "אחוז", "₪": "שקלים", "$": "דולר", "€": "אירו"}


def split_symbols(text):
    """'10%' -> '10 אחוז', '₪4,900' -> '4900 שקלים' (for transcripts that write symbols)."""
    t = text
    for s, word in SYMBOLS.items():
        t = re.sub(rf"(\d[\d,]*)\s*{re.escape(s)}", rf"\1 {word}", t)
        t = re.sub(rf"{re.escape(s)}\s*(\d[\d,]*)", rf"\1 {word}", t)
    return t


EQUIV = {"שקל": "שקלים", "ש\"ח": "שקלים", "שח": "שקלים", "אחוזים": "אחוז"}


def spelling(t):
    """Plene/defective spelling variants that are the same word: הכול/הכל, מייד/מיד, מצווה/מצוה.
    Deliberately narrow: a vav or yod that changes the word (בונה/בנה) is NOT folded."""
    t = re.sub(r"^(ו?[הבלמשכ]?)כול$", lambda m: m.group(1) + "כל", t)
    t = re.sub(r"(?<=.)יי", "י", t)
    t = re.sub(r"(?<=.)וו", "ו", t)
    return t


def compare_tokens(words):
    return [(spelling(EQUIV.get(t, t)), ix) for t, ix in canon_tokens(words)]
