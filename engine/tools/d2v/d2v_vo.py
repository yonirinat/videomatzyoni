"""`d2v.py vo`: voiceover clips. Synthesize -> trim/tempo/loudness -> transcribe with word times ->
score against the script; each clip is retried and the best take wins.

Providers:
  gemini  Gemini TTS (streamed, inline vocal tags) + gemini-3.5-transcribe word timestamps. Needs a key in gemin / GEMINI_API_KEY.
  local   Offline preview voice (Windows SAPI / macOS `say`). No tags, no word times (captions are
          spread by character length). Good for checking timing and visuals before spending API calls.
"""
import base64
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

from d2v_common import (HOME, IS_WIN, SCRIPTS, Work, gemini_key, need, run, save_json, load_json, spoken_text,
                        tts_text, clip_segments, write_text)

STT_MODEL = "gemini-3.5-transcribe"
API = "https://generativelanguage.googleapis.com/v1beta"
SKIP_WORDS = {'ש"ח', "שח", "שקל", "שקלים", "אחוז", "percent", "dollars", "dollar", "usd", "ils", "nis", "eur", "euro", "euros"}


# "clean & clear" voice chain (plan.json -> voice.clean: true), for cloned voices that carry room tone or hiss:
# rumble cut, spectral denoise, tame boxiness, presence + air, de-ess, gentle compression
CLEAN = ("highpass=f=75,afftdn=nr=12:nf=-42:tn=1,"
         "equalizer=f=280:t=q:w=1.1:g=-2.5,equalizer=f=3200:t=q:w=1.3:g=2.5,highshelf=f=9000:g=2,"
         "deesser=i=0.35:m=0.5:f=0.5,acompressor=threshold=-22dB:ratio=2.5:attack=8:release=120:makeup=1.5,")


def _filter(tempo, clean=False):
    # trim leading/trailing silence but keep a little air so word onsets are never clipped,
    # speed up without changing pitch, optional clean-up chain, then broadcast-style loudness
    return ("silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.12,areverse,"
            "silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.15,areverse,"
            f"atempo={tempo},{CLEAN if clean else ''}loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000")


def _words_for_score(t):
    t = re.sub(r"[֑-ׇ]", "", t)
    out = []
    for w in t.split():
        if re.search(r"[\d₪$€£%]", w) or w.strip('.,:;!?"\'').lower() in SKIP_WORDS:
            continue  # numbers are spoken in words but transcribed/displayed in digits: not comparable
        w = re.sub(r"[^\w]", "", w).lower()
        if w:
            out.append(w)
    return out


def score(expected, got):
    a, b = _words_for_score(expected), _words_for_score(got)
    if not a:
        return 1.0
    return difflib.SequenceMatcher(a=a, b=b, autojunk=False).ratio()


# ------------------------------------------------------------------ providers
def synth_gemini(text, out, vcfg):
    tf = out + ".txt"
    write_text(tf, text)
    if not os.path.exists(os.path.join(HOME, "node_modules", "@google", "genai")):
        raise SystemExit("runtime not installed: run  python d2v.py setup")
    shutil.copyfile(os.path.join(SCRIPTS, "node", "tts_stream.mjs"), os.path.join(HOME, "tts_stream.mjs"))
    r = run(["node", os.path.join(HOME, "tts_stream.mjs"), "--text-file", tf, "--out", out,
             "--model", vcfg.get("model", "gemini-3.8-flash-lite-tts"), "--voice", vcfg.get("voice", "Sadaltager"),
             "--temperature", vcfg.get("temperature", 1)], cwd=HOME, check=False, capture=True, quiet=True)
    if r.returncode != 0:
        return (r.stderr or r.stdout).strip()[-400:]
    return None


def synth_local(text, out, vcfg, lang):
    text = re.sub(r"<[^>]+>", " ", text)  # vocal tags are Gemini-only
    tf = out + ".txt"
    write_text(tf, text)
    if IS_WIN:
        ps = os.path.join(SCRIPTS, "sapi_tts.ps1")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps, "-TextFile", tf,
                            "-Out", out, "-Lang", lang, "-Voice", vcfg.get("local_voice", "")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.stdout.strip():
            print("   ", r.stdout.strip().splitlines()[-1])
        return None if r.returncode == 0 and os.path.exists(out) else (r.stderr or r.stdout)[-400:]
    say = shutil.which("say")
    if say:
        aiff = out + ".aiff"
        args = [say, "-o", aiff, "-f", tf] + (["-v", vcfg["local_voice"]] if vcfg.get("local_voice") else [])
        r = subprocess.run(args, capture_output=True, text=True)
        if r.returncode == 0:
            run([need("ffmpeg"), "-v", "error", "-y", "-i", aiff, out], quiet=True)
            return None
        return r.stderr[-400:]
    return "no local TTS engine (Windows SAPI or macOS say)"


# ------------------------------------------------------------------ transcription
def _find(obj, pred):
    if isinstance(obj, dict):
        if pred(obj):
            yield obj
        for v in obj.values():
            yield from _find(v, pred)
    elif isinstance(obj, list):
        for v in obj:
            yield from _find(v, pred)


def _secs(d):
    return float(str(d).rstrip("s")) if d is not None else None


def transcribe(wav_path, key, retries=4):
    """Word timestamps from gemini-3.5-transcribe (Interactions API)."""
    body = {
        "model": STT_MODEL,
        "input": [{"type": "audio", "data": base64.b64encode(open(wav_path, "rb").read()).decode("ascii"),
                   "mime_type": "audio/wav"}],
        "generation_config": {"transcription_config": {"mode": {"type": "verbatim", "timestamp_granularities": ["word"]}}},
    }
    data = json.dumps(body).encode("utf-8")
    for k in range(retries):
        req = urllib.request.Request(API + "/interactions", data=data, method="POST",
                                     headers={"x-goog-api-key": key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                res = json.loads(r.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:600]
            if e.code in (429, 500, 502, 503, 504) and k < retries - 1:
                time.sleep(4 * (k + 1))
                continue
            raise RuntimeError(f"transcribe HTTP {e.code}: {msg}")
    words = [{"text": w.get("text", ""), "start": _secs(w.get("start_offset")), "end": _secs(w.get("end_offset"))}
             for w in _find(res, lambda d: "start_offset" in d and "text" in d)]
    texts = [d.get("text") for d in _find(res, lambda d: d.get("type") == "text" and isinstance(d.get("text"), str))]
    return {"transcript": texts[-1] if texts else " ".join(w["text"] for w in words), "words": words}


# ------------------------------------------------------------------ command
def cmd_vo(a):
    W = Work(a.work)
    plan, script = W.plan(), W.script()
    vcfg = dict(plan.get("voice") or {})
    provider = a.provider or vcfg.get("provider", "gemini")
    tempo = a.tempo or vcfg.get("tempo", 1.15)
    tries = a.tries
    key = gemini_key()
    if provider == "gemini" and not key:
        raise SystemExit("No Gemini API key: looked for gemin, GEMINI_API_KEY, GOOGLE_API_KEY in the environment and "
                         "in Windows' saved variables. Ask the user to set one (never write it to a file), "
                         "or use --provider local for a preview voice.")
    ff = need("ffmpeg")
    only = set(filter(None, a.only.split(","))) if a.only else None
    clips = [c for c in script["clips"] if not only or c["id"] in only]
    if not clips:
        raise SystemExit("no clips to voice: fill vo_script.json first")
    for c in clips:
        clip_segments(c)  # validates '|' segments against display groups before any API call
    os.makedirs(os.path.join(W.vo, "raw"), exist_ok=True)
    takes_p = os.path.join(W.vo, "takes.json")
    takes = load_json(takes_p, {})
    if getattr(a, "retime", False):
        # same takes, new speed: re-process the chosen raw takes and re-time their words (no new synthesis)
        for c in clips:
            cid = c["id"]
            raw = os.path.join(W.vo, "raw", f"{cid}.wav")
            if not os.path.exists(raw):
                raise SystemExit(f"{cid}: no chosen take in vo/raw/ - run vo without --retime first")
            wav = os.path.join(W.vo, f"{cid}.wav")
            run([ff, "-v", "error", "-y", "-i", raw, "-af", _filter(tempo, vcfg.get("clean", False)), "-ac", "1", "-c:a", "pcm_s16le", wav], quiet=True)
            got, sc = "", None
            if key and not a.no_check:
                tr = transcribe(wav, key)
                save_json(os.path.join(W.vo, f"{cid}_words.json"), {"id": cid, **tr})
                got, sc = tr["transcript"], score(" ".join(clip_segments(c)[2]), tr["transcript"])
            takes.setdefault(cid, {}).update({"tempo": tempo, "transcript": got or takes.get(cid, {}).get("transcript", ""),
                                              "score": None if sc is None else round(sc, 3)})
            print(f"{cid} retimed at x{tempo} score {'-' if sc is None else f'{sc:.2f}'}")
        save_json(takes_p, takes)
        return
    for c in clips:
        cid = c["id"]
        expected = " ".join(clip_segments(c)[2])  # what the captions show: compare like with like
        best = None
        for k in range(1, tries + 1):
            d = os.path.join(W.vo, "att", f"{cid}-{k}")
            os.makedirs(d, exist_ok=True)
            raw, wav = os.path.join(d, "raw.wav"), os.path.join(d, f"{cid}.wav")
            err = synth_gemini(tts_text(c), raw, vcfg) if provider == "gemini" else \
                synth_local(tts_text(c), raw, vcfg, plan.get("lang", "en"))
            if err:
                print(f"{cid} try{k} TTS failed: {err}")
                continue
            run([ff, "-v", "error", "-y", "-i", raw, "-af", _filter(tempo, vcfg.get("clean", False)), "-ac", "1", "-c:a", "pcm_s16le", wav], quiet=True)
            words_p = os.path.join(d, f"{cid}_words.json")
            sc, got = None, ""
            if provider == "gemini" and not a.no_check:
                try:
                    tr = transcribe(wav, key)
                except Exception as e:
                    print(f"{cid} try{k} transcribe failed: {e}")
                    tr = None
                if tr:
                    save_json(words_p, {"id": cid, **tr})
                    got = tr["transcript"]
                    sc = score(expected, got)
            print(f"{cid} try{k} score {'-' if sc is None else f'{sc:.2f}'} | {got or spoken_text(c)}")
            rank = -1 if sc is None else sc
            if not best or rank > best[0]:
                best = (rank, d, got, sc)
            if sc is None or sc >= a.threshold:
                break
        if not best:
            raise SystemExit(f"{cid}: no usable take")
        _, d, got, sc = best
        shutil.copyfile(os.path.join(d, "raw.wav"), os.path.join(W.vo, "raw", f"{cid}.wav"))
        shutil.copyfile(os.path.join(d, f"{cid}.wav"), os.path.join(W.vo, f"{cid}.wav"))
        wj = os.path.join(d, f"{cid}_words.json")
        final_wj = os.path.join(W.vo, f"{cid}_words.json")
        if os.path.exists(wj):
            shutil.copyfile(wj, final_wj)
        elif os.path.exists(final_wj):
            os.remove(final_wj)  # stale timings from an older take would misplace the captions
        takes[cid] = {"provider": provider, "score": None if sc is None else round(sc, 3),
                      "take": os.path.basename(d), "transcript": got, "tempo": tempo}
        save_json(takes_p, takes)
    weak = {k: v["score"] for k, v in takes.items() if v.get("score") is not None and v["score"] < a.threshold}
    print("chosen:", {k: v.get("score") for k, v in takes.items()})
    if weak:
        print("WEAK TAKES (re-run with --only, or rephrase the line):", weak)
