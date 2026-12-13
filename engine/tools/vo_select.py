"""Pick the best Chatterbox take per clip, process it, and write the files the doc-to-video layout reads.

  envs/tts/Scripts/python.exe tools/vo_select.py <work> [--only v01,v02] [--wps 2.8]

Needs, per take: <work>/vo/att/<id>-<k>/raw.wav + raw.asr.json (tools/asr_words.py) + meta.json.

Selection (in this order):
  1. WER 0 between the faster-whisper transcript and the caption (niqqud and punctuation ignored; spoken
     numbers compared as numbers, so "עשר" == "10"; plan.json -> voice.asr_aliases for foreign words)
  2. a plausible length for the word count, i.e. not cut off: 1.6-4.2 words/s, the caption's last word is
     the transcript's last word, the audio doesn't end inside that word, and no long babble after it
  3. among those, the take closest to --wps (2.8 words per second)
Processing of the chosen take: trailing silence removed (the start is kept, so word times stay valid),
plan.json -> voice.tempo (0.9-1.25, default 1.0) applied with rubberband (pitch and formants kept; word times
and the pace check are scaled by it), two-pass loudnorm I=-16 TP=-1.5 LRA=11 (linear), resampled 24k -> 48k with soxr (no dither/noise).
Outputs: vo/<id>.wav, vo/<id>_words.json (one entry per caption word, timed from the transcript),
vo/raw/<id>.wav, vo/takes.json, VO-REVIEW.md (every take, the measures and the choice).
"""
import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys

import numpy as np
import soundfile as sf

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hebrew import caption_words, compare_tokens, norm, split_symbols  # noqa: E402

WPS_MIN, WPS_MAX = 1.6, 4.2


def apply_aliases(text, aliases):
    for canon, alts in (aliases or {}).items():
        for alt in alts if isinstance(alts, list) else [alts]:
            text = re.sub(rf"(?<!\w){re.escape(alt)}(?!\w)", canon, text)
    return text


def asr_tokens(asr, aliases):
    """Transcript words (punctuation stripped) with their times."""
    out = []
    for w in asr["words"]:
        t = apply_aliases(split_symbols(w["text"]), aliases)
        for piece in t.split():
            p = re.sub(r"^[^\w%₪$€]+|[^\w%₪$€]+$", "", piece)
            if p:
                out.append({"text": p, "start": w["start"], "end": w["end"]})
    return out


_FINALS = str.maketrans("ךםןףץ", "כמנפצ")


def _loose(t):
    """Spelling-only differences the ASR makes: final letters, a doubled yod/vav (מאנדיי / מאנדי)."""
    return re.sub(r"(י|ו)+", r"", t.translate(_FINALS))


def merge_splits(exp, got):
    """The ASR writes one caption word as two ("למאנדיי" -> "למאן די"): join a pair that only matches joined."""
    want = {_loose(t) for t, _ in exp}
    out, j = [], 0
    while j < len(got):
        if j + 1 < len(got) and _loose(got[j][0]) not in want and _loose(got[j][0] + got[j + 1][0]) in want:
            out.append((got[j][0] + got[j + 1][0], got[j][1]))
            j += 2
            continue
        out.append(got[j])
        j += 1
    return [(_loose(t), x) for t, x in out]


def wer(exp, got):
    a, b = [t for t, _ in exp], [t for t, _ in got]
    d = np.zeros((len(a) + 1, len(b) + 1), dtype=int)
    d[:, 0] = range(len(a) + 1)
    d[0, :] = range(len(b) + 1)
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            d[i, j] = min(d[i - 1, j] + 1, d[i, j - 1] + 1, d[i - 1, j - 1] + (a[i - 1] != b[j - 1]))
    return d[len(a), len(b)] / max(1, len(a)), int(d[len(a), len(b)])


def tail_babble(path, last_end):
    """Seconds of speech-level audio after the last transcribed word (the model kept talking)."""
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    hop = int(0.02 * sr)
    seg = x[int(last_end * sr):]
    if len(seg) < hop:
        return 0.0
    n = len(seg) // hop
    rms = np.sqrt((seg[:n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12)
    ref = np.sqrt((x ** 2).mean() + 1e-12)
    loud = rms > ref * 0.25  # within ~12 dB of the take's average level
    return round(float(loud.sum() * hop / sr), 2)


def evaluate(cap_words, take_dir, aliases, target, tempo=1.0):
    meta = json.load(open(os.path.join(take_dir, "meta.json"), encoding="utf-8"))
    asr = json.load(open(os.path.join(take_dir, "raw.asr.json"), encoding="utf-8"))
    raw = os.path.join(take_dir, "raw.wav")
    exp = compare_tokens(cap_words)
    toks = asr_tokens(asr, aliases)
    got = merge_splits(exp, compare_tokens([t["text"] for t in toks]))
    exp = [(_loose(t), x) for t, x in exp]
    w, edits = wer(exp, got)
    dur = meta["seconds"]
    if toks:
        s0, s1 = toks[0]["start"], toks[-1]["end"]
    else:
        s0, s1 = 0.0, 0.0
    speech = max(0.01, s1 - s0)
    wps_raw = len(cap_words) / speech
    wps = wps_raw * tempo  # the pace the listener hears after voice.tempo
    last_ok = bool(got) and bool(exp) and got[-1][0] == exp[-1][0]
    ends_inside = s1 >= dur - 0.03
    babble = tail_babble(raw, s1) if toks else 0.0
    reasons = []
    if edits:
        reasons.append(f"WER {w:.2f} ({edits} edit{'s' if edits > 1 else ''})")
    if not (WPS_MIN <= wps <= WPS_MAX):
        reasons.append(f"pace {wps:.2f} w/s outside {WPS_MIN}-{WPS_MAX}")
    if not last_ok:
        reasons.append("last word missing (cut off)")
    if ends_inside:
        reasons.append("audio ends inside the last word")
    if babble > 0.6:
        reasons.append(f"{babble:.1f}s of extra sound after the last word")
    return {"take": os.path.basename(take_dir), "dir": take_dir, "seed": meta.get("seed"), "seconds": dur,
            "speech": [round(s0, 2), round(s1, 2)], "wps": round(wps, 2), "wps_raw": round(wps_raw, 2),
            "wer": round(w, 3), "edits": edits,
            "forced_eos": meta.get("forced_eos"), "last_word_ok": last_ok, "babble_s": babble,
            "transcript": asr["transcript"], "pass": not reasons, "reasons": reasons,
            "pace_gap": round(abs(wps - target), 3), "asr_tokens": toks}


def timed_words(cap_words, toks):
    """One timed entry per caption word: align caption tokens with transcript tokens (numbers collapsed),
    spread a multi-word span over its time by character length, interpolate anything unmatched."""
    exp, got = compare_tokens(cap_words), compare_tokens([t["text"] for t in toks])
    times = [None] * len(cap_words)
    sm = difflib.SequenceMatcher(a=[t for t, _ in exp], b=[t for t, _ in got], autojunk=False)
    for blk in sm.get_matching_blocks():
        for i in range(blk.size):
            e_idx, g_idx = exp[blk.a + i][1], got[blk.b + i][1]
            st, en = toks[g_idx[0]]["start"], toks[g_idx[-1]]["end"]
            chars = [max(1, len(norm(cap_words[k]))) for k in e_idx]
            acc = st
            for k, c in zip(e_idx, chars):
                d = (en - st) * c / sum(chars)
                times[k] = [round(acc, 3), round(acc + d, 3)]
                acc += d
    # unmatched words: share the gap between known neighbours by character length
    s_first = toks[0]["start"] if toks else 0.1
    s_last = toks[-1]["end"] if toks else 0.1 + 0.36 * len(cap_words)
    known = [(i, t) for i, t in enumerate(times) if t]
    anchors = [(-1, [s_first, s_first])] + known + [(len(cap_words), [s_last, s_last])]
    for (ia, ta), (ib, tb) in zip(anchors, anchors[1:]):
        gap = list(range(ia + 1, ib))
        if not gap:
            continue
        t0, t1 = ta[1], max(ta[1], tb[0])
        chars = [max(1, len(norm(cap_words[i]))) for i in gap]
        acc = t0
        for i, c in zip(gap, chars):
            d = (t1 - t0) * c / sum(chars)
            times[i] = [round(acc, 3), round(acc + d, 3)]
            acc += d
    matched = sum(1 for blk in sm.get_matching_blocks() for _ in range(blk.size))
    return times, matched, len(exp)


def snap_to_pauses(times, wav, min_gap=0.12, reach=0.6):
    """Whisper word times drift around pauses (a pause gets absorbed into a neighbouring word). Where the
    processed audio has a real silence (>= min_gap below the speech threshold), the word nearest to the end of
    the silence starts there and the word before it ends at its start. Captions change at pauses, so this is
    where caption timing matters most. Returns (times, [moves in s])."""
    x, sr = sf.read(wav, dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    hop = int(0.01 * sr)
    n = len(x) // hop
    env = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12)
    thr = max(env.max() * 0.05, 10 ** (-48 / 20))
    quiet = env < thr
    loud = np.flatnonzero(~quiet)
    if not len(loud):
        return times, []
    times = [list(t) for t in times]
    moves = []
    first, last = loud[0], loud[-1]
    if times and abs(times[0][0] - first / 100) <= reach:
        moves.append(round(first / 100 - times[0][0], 3))
        times[0][0] = round(first / 100, 3)
    k = first
    while k < last:
        if quiet[k]:
            g0 = k
            while k < last and quiet[k]:
                k += 1
            if (k - g0) / 100 >= min_gap:
                t0, t1 = g0 / 100, k / 100
                j = min(range(1, len(times)), key=lambda i: abs(times[i][0] - t1), default=None)
                if j is not None and abs(times[j][0] - t1) <= reach:
                    moves.append(round(t1 - times[j][0], 3))
                    times[j][0] = round(max(t1 - 0.02, times[j - 1][0] + 0.05), 3)
                    times[j - 1][1] = round(min(max(times[j - 1][0] + 0.05, t0 + 0.02), times[j][0]), 3)
                    if times[j][1] <= times[j][0]:
                        times[j][1] = round(times[j][0] + 0.12, 3)
        k += 1
    return times, moves


def ff(*args):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit("ffmpeg failed: " + r.stderr[-800:])
    return r.stderr


def process(raw, out, tempo=1.0, end_s=None):
    """Trailing silence off, optional tempo (rubberband, pitch kept), two-pass linear loudnorm to -16 LUFS /
    -1.5 dBTP, soxr 24k -> 48k.

    end_s: the last transcribed word's end (raw time). Cut 0.25 s after it with a 60 ms fade: a forced-EOS take can
    trail low-level babble (measured on v06: 1.8 s at about -29 dB) that the -50 dB silence trim keeps.
    """
    trim = ""
    if end_s:
        cut = end_s + 0.25
        trim = f"atrim=0:{cut:.3f},afade=t=out:st={max(0.0, cut - 0.06):.3f}:d=0.06,"
    trim += "areverse,silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.15,areverse"
    if abs(tempo - 1.0) > 1e-3:
        trim += f",rubberband=tempo={tempo}:pitchq=quality:formant=preserved:window=standard"
    up = "aresample=48000:resampler=soxr:precision=28:dither_method=none"
    log = ff("-i", raw, "-af", f"{trim},{up},loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-")
    m = json.loads(log[log.rindex("{"):log.rindex("}") + 1])
    ln = (f"loudnorm=I=-16:TP=-1.5:LRA=11:linear=true:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}")
    ff("-y", "-i", raw, "-af", f"{trim},{up},{ln},{up}", "-ac", "1", "-c:a", "pcm_s16le", out)
    chk = ff("-i", out, "-af", "ebur128=peak=true", "-f", "null", "-")
    lufs = re.findall(r"I:\s+(-?[\d.]+) LUFS", chk)
    tp = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", chk)
    return {"lufs": float(lufs[-1]) if lufs else None, "true_peak": float(tp[-1]) if tp else None,
            "loudnorm_mode": m.get("normalization_type")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("--only")
    ap.add_argument("--wps", type=float)
    a = ap.parse_args()
    W = os.path.abspath(a.work)
    script = json.load(open(os.path.join(W, "vo_script.json"), encoding="utf-8-sig"))
    plan = json.load(open(os.path.join(W, "plan.json"), encoding="utf-8-sig")) if os.path.exists(
        os.path.join(W, "plan.json")) else {}
    v = plan.get("voice") or {}
    target = a.wps or v.get("target_wps", 2.8)
    tempo = float(v.get("tempo", 1.0))
    if not 0.9 <= tempo <= 1.25:
        raise SystemExit(f"voice.tempo {tempo}: keep it within 0.9-1.25 (beyond that the stretch is audible)")
    aliases = v.get("asr_aliases", {})
    only = set(filter(None, (a.only or "").split(",")))
    vo = os.path.join(W, "vo")
    os.makedirs(os.path.join(vo, "raw"), exist_ok=True)
    takes_p = os.path.join(vo, "takes.json")
    takes = json.load(open(takes_p, encoding="utf-8")) if os.path.exists(takes_p) else {}
    for c in script["clips"]:
        cid = c["id"]
        if only and cid not in only:
            continue
        cap = caption_words(c.get("caption") or c["spoken"])
        dirs = sorted(d for d in (os.path.join(vo, "att", x) for x in os.listdir(os.path.join(vo, "att"))
                                  if re.fullmatch(rf"{re.escape(cid)}-\d+", x))
                      if os.path.exists(os.path.join(d, "raw.asr.json")))
        if not dirs:
            print(f"{cid}: no transcribed takes")
            continue
        ev = [evaluate(cap, d, aliases, target, tempo) for d in dirs]
        ok = [e for e in ev if e["pass"]]
        if ok:
            best, status = min(ok, key=lambda e: e["pace_gap"]), "OK"
        else:
            best = min(ev, key=lambda e: (e["edits"], not e["last_word_ok"], e["pace_gap"]))
            status = "FAILED_ALL"
        times, matched, n_tok = timed_words(cap, best["asr_tokens"])
        times = [[round(t0 / tempo, 3), round(t1 / tempo, 3)] for t0, t1 in times]  # same clock as the processed wav
        out = os.path.join(vo, f"{cid}.wav")
        lv = process(os.path.join(best["dir"], "raw.wav"), out, tempo, end_s=(best.get("speech") or [0, 0])[1] or None)
        times, moves = snap_to_pauses(times, out)
        if moves:
            print(f"{cid}: {len(moves)} word boundaries snapped to pauses (max shift {max(moves, key=abs):+.2f}s)")
        shutil.copyfile(os.path.join(best["dir"], "raw.wav"), os.path.join(vo, "raw", f"{cid}.wav"))
        with open(os.path.join(vo, f"{cid}_words.json"), "w", encoding="utf-8") as f:
            json.dump({"id": cid, "transcript": best["transcript"],
                       "words": [{"text": w, "start": t[0], "end": t[1]} for w, t in zip(cap, times)],
                       "asr_words": best["asr_tokens"], "source": "faster-whisper " + "ivrit-ai/whisper-large-v3-turbo-ct2",
                       "aligned_tokens": f"{matched}/{n_tok}"}, f, ensure_ascii=False, indent=1)
        takes[cid] = {"provider": "chatterbox-multilingual", "status": status, "score": round(1 - best["wer"], 3),
                      "wer": best["wer"], "take": best["take"], "transcript": best["transcript"], "tempo": tempo,
                      "wps": best["wps"], "level": lv,
                      "all": [{k: e[k] for k in ("take", "seed", "seconds", "speech", "wps", "wer", "forced_eos",
                                                 "last_word_ok", "babble_s", "pass", "reasons", "transcript")} for e in ev]}
        flag = "" if status == "OK" else "  !! no take passed: fix the niqqud or the wording and re-generate"
        print(f"{cid}: chose {best['take']} (WER {best['wer']:.2f}, {best['wps']:.2f} w/s, {lv['lufs']} LUFS){flag}")
    with open(takes_p, "w", encoding="utf-8") as f:
        json.dump(takes, f, ensure_ascii=False, indent=1)
    write_review(W, script, takes, target)


def write_review(W, script, takes, target):
    rows = ["# VO-REVIEW - כל הגרסאות והבחירה", "",
            f"קריטריונים: WER 0 מול הכתובית (בלי ניקוד; מספרים מושווים כמספרים) → אורך סביר ולא קטוע "
            f"({WPS_MIN}–{WPS_MAX} מילים לשנייה, המילה האחרונה קיימת) → הקרוב ביותר ל-{target} מילים לשנייה.",
            "מה נמדד: תמלול חוזר (faster-whisper, ivrit-ai turbo), אורך, קצב, עוצמה. לא נשמע באוזן.", ""]
    for c in script["clips"]:
        t = takes.get(c["id"])
        if not t:
            continue
        rows += [f"## {c['id']} - {t['status']} - נבחר {t['take']}", "", f"כתובית: {c.get('caption', '')}", "",
                 "| take | seed | אורך (ש') | דיבור (ש') | מילים/ש' | WER | forced EOS | עבר | סיבות | תמלול |",
                 "|---|---|---|---|---|---|---|---|---|---|"]
        for e in t["all"]:
            mark = " ✅" if e["take"] == t["take"] else ""
            rows.append(f"| {e['take']}{mark} | {e['seed']} | {e['seconds']:.2f} | {e['speech'][0]:.2f}–{e['speech'][1]:.2f} | "
                        f"{e['wps']:.2f} | {e['wer']:.2f} | {'כן' if e['forced_eos'] else 'לא'} | "
                        f"{'כן' if e['pass'] else 'לא'} | {'; '.join(e['reasons']) or '-'} | {e['transcript']} |")
        lv = t.get("level") or {}
        tp = t.get("tempo", 1.0)
        rows += ["", f"אחרי עיבוד: tempo x{tp} (rubberband, גובה הצליל נשמר; מילים/ש' בטבלה = אחרי tempo), "
                     f"{lv.get('lufs')} LUFS, true peak {lv.get('true_peak')} dBTP, 48kHz.", ""]
    with open(os.path.join(W, "VO-REVIEW.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(rows) + "\n")


if __name__ == "__main__":
    main()
