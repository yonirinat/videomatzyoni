"""`d2v.py layout`: the voice is the clock.

Scene lengths come from the real clip durations; every spoken word gets a time (Gemini word
timestamps aligned to the script, gaps filled by character length); captions come from the '|'
groups. Writes vo/layout.json, vo/captions.json and vo/captions.srt. Without audio yet, durations
are estimated so the visuals can be built and checked first.
"""
import difflib
import os
import re
import subprocess
import wave

from d2v_common import Work, clip_segments, load_json, norm_word, save_json, which, write_text


def _speech_span(path):
    """(duration, first sound, last sound) of a clip, via ffmpeg silencedetect."""
    with wave.open(path) as w:
        dur = w.getnframes() / w.getframerate()
    ff = which("ffmpeg")
    if not ff:
        return dur, 0.1, dur - 0.1
    r = subprocess.run([ff, "-hide_banner", "-i", path, "-af", "silencedetect=noise=-40dB:d=0.12", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    first = ends[0] if starts and starts[0] < 0.05 and ends else 0.0
    last = starts[-1] if starts and (len(ends) < len(starts) or ends[-1] >= dur - 0.05) else dur
    return dur, first, last


def clip_info(W, clip, wps):
    cid = clip["id"]
    spoken, counts, disp = clip_segments(clip)
    wav = os.path.join(W.vo, f"{cid}.wav")
    words_p = os.path.join(W.vo, f"{cid}_words.json")
    if os.path.exists(wav):
        dur, s0, s1 = _speech_span(wav)
        real = True
    else:
        est = len(spoken) / wps
        dur, s0, s1, real = est + 0.3, 0.12, est + 0.12, False
    times = [None] * len(spoken)
    matched = 0
    if real and os.path.exists(words_p):
        tw = [w for w in load_json(words_p)["words"] if w.get("start") is not None]
        sm = difflib.SequenceMatcher(a=[norm_word(w) for w in spoken], b=[norm_word(w["text"]) for w in tw], autojunk=False)
        for blk in sm.get_matching_blocks():
            for i in range(blk.size):
                w = tw[blk.b + i]
                times[blk.a + i] = (w["start"], w["end"])
                matched += 1
    # unknown words: spread between known neighbours by character length
    chars = [len(norm_word(w)) or 1 for w in spoken]
    known = [(i, t) for i, t in enumerate(times) if t]
    anchors = [(-1, (s0, s0))] + known + [(len(spoken), (s1, s1))]
    for (ia, ta), (ib, tb) in zip(anchors, anchors[1:]):
        gap = list(range(ia + 1, ib))
        if not gap:
            continue
        t0, t1 = ta[1], max(ta[1], tb[0])
        tot = sum(chars[i] for i in gap)
        acc = t0
        for i in gap:
            d = (t1 - t0) * chars[i] / tot
            times[i] = (acc, acc + d)
            acc += d
    return {"dur": round(dur, 3), "speech": [round(s0, 3), round(s1, 3)], "real": real, "matched": matched,
            "words": spoken, "counts": counts, "display": disp, "times": times}


def _srt_t(x):
    ms = int(round(max(0, x) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def cmd_layout(a):
    W = Work(a.work)
    plan, script = W.plan(), W.script()
    clips = {c["id"]: c for c in script["clips"]}
    wps = (plan.get("voice") or {}).get("est_words_per_sec", 2.8)
    info = {cid: clip_info(W, c, wps) for cid, c in clips.items()}
    used = []

    L = {"scenes": [], "clips": {}, "anchors": {}}
    t = 0.0
    for sc in plan["scenes"]:
        sid = sc["id"]
        lead, gap, tail = sc.get("lead", 0.25), sc.get("gap", 0.25), sc.get("tail", 0.35)
        entries = [e if isinstance(e, dict) else {"id": e} for e in sc.get("clips", [])]
        local, last_end = lead, 0.0
        anch = {"clips": {}, "words": {}, "wtext": {}, "groups": {}}
        for e in entries:
            cid = e["id"]
            if cid not in info:
                raise SystemExit(f"scene {sid}: clip {cid} is not in vo_script.json")
            if cid not in used:
                used.append(cid)
            local += e.get("pre", 0.0)
            i = info[cid]
            start, end = local, local + i["dur"]
            L["clips"][cid] = {"scene": sid, "start": round(t + start, 3), "local": round(start, 3), "dur": i["dur"]}
            anch["clips"][cid] = [round(start + i["speech"][0], 3), round(start + i["speech"][1], 3)]
            anch["words"][cid] = [[round(start + s, 3), round(start + en, 3)] for s, en in i["times"]]
            anch["wtext"][cid] = [norm_word(w) for w in i["words"]]
            k, gs = 0, []
            for n in i["counts"]:
                gs.append([round(start + i["times"][k][0], 3), round(start + i["times"][k + n - 1][1], 3)])
                k += n
            anch["groups"][cid] = gs
            local = max(start + e.get("min_slot", 0.0), end + gap)
            last_end = end
        if entries:
            dur = max(sc.get("min", 0.0), sc.get("dur", 0.0), last_end + tail)
        else:
            dur = sc.get("dur", sc.get("min", 3.0))
        L["scenes"].append({"id": sid, "start": round(t, 3), "dur": round(dur, 3)})
        L["anchors"][sid] = anch
        t += dur
    L["total"] = round(t, 3)
    L["real_audio"] = bool(used) and all(info[c]["real"] for c in used)
    L["timed_words"] = bool(used) and all(info[c]["matched"] for c in used)

    # captions, absolute times; one line on screen at a time, each readable for at least 0.7 s
    caps = []
    for cid in used:
        i, base = info[cid], L["clips"][cid]["start"]
        k = 0
        for g, n in zip(i["display"], i["counts"]):
            st, en = i["times"][k][0], i["times"][k + n - 1][1]
            text = re.sub(r"[.,:;]+$", "", g.strip())
            caps.append({"clip": cid, "text": text, "start": round(base + st - 0.08, 3), "end": round(base + en + 0.12, 3)})
            k += n
    caps.sort(key=lambda x: x["start"])
    for c in caps:
        c["end"] = max(c["end"], round(c["start"] + 0.7, 3))
    for x, y in zip(caps, caps[1:]):
        if x["end"] > y["start"] - 0.04:
            x["end"] = round(y["start"] - 0.04, 3)

    save_json(os.path.join(W.vo, "layout.json"), L)
    save_json(os.path.join(W.vo, "captions.json"), caps)
    write_text(os.path.join(W.vo, "captions.srt"),
               "".join(f"{n}\n{_srt_t(c['start'])} --> {_srt_t(c['end'])}\n{c['text']}\n\n" for n, c in enumerate(caps, 1)))

    unused = [c for c in clips if c not in used]
    print(f"total {L['total']:.2f}s | real audio: {L['real_audio']} | word timestamps: {L['timed_words']}")
    for s in L["scenes"]:
        print(f"  {s['id']:12s} {s['start']:6.2f} +{s['dur']:5.2f}")
    for cid in used:
        i = info[cid]
        print(f"  {cid:5s} dur {i['dur']:5.2f}  words timed {i['matched']}/{len(i['words'])}")
    if unused:
        print("WARNING: clips not placed in any scene:", ", ".join(unused))
    lo, hi = plan.get("target_seconds", [0, 1e9])
    if not lo <= L["total"] <= hi:
        print(f"WARNING: total {L['total']:.1f}s is outside the target {lo}-{hi}s "
              f"(shorten/lengthen the script, or change voice.tempo and re-run vo)")
