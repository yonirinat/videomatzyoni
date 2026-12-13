"""One entry point for the free doc-to-video pipeline; every step runs in its own venv on the GPU.

  python -I tools/run.py checkref  <work>                        the reference recording: PASS or ask for a better one
  python -I tools/run.py testvoice <work> ["משפט לבדיקה"]        ONE sentence in the cloned voice -> out/voice-test.wav
  python -I tools/run.py pron      <work> [--only v01,v02] [--force] [--approve]
        niqqud only + PRONUNCIATION.md (what the model will say, in Latin letters); --approve records it as read
  python -I tools/run.py voice     <work> [--only v01,v02] [--force]
        niqqud (Phonikud + lexicon) -> pronunciation gate -> Chatterbox takes -> faster-whisper -> pick -> layout
  python -I tools/run.py top       <work>                        d2v build -> [kit SFX] -> check -> snap (LOOK at the sheet)
  python -I tools/run.py finish    <work> --to <project>/out     render top half -> voice master -> avatar ->
                                                                 compose -> QA -> deliver

The skill (~/.claude/skills/doc-to-video) is never touched: tools/d2v is a copy (with the vo_in_project flag).
plan.json -> "avatar": {"tool": "JoyVASA + LivePortrait", "license": "MIT", "python": "envs/avatar-joyvasa/Scripts/python.exe",
                        "script": "tools/avatar_joyvasa.py", "image": "avatar/avatar_base.png",
                        "args": ["--av-offset=-0.10"]}      (measured in avatar-test/COMPARISON.md)
plan.avatar.lipsync = {"tool": "LatentSync 1.5", "args": []}: after the avatar, tools/lipsync.py re-renders only the
mouth to follow the voice (avatar/avatar_ls.mp4; redone only when the avatar or the voice changed) and compose uses it.
finish also writes out/qa/avatar_sync.json (tools/sync_metric.py, SyncNet LSE-C/offset) and out/qa/avatar_lip.json (tools/lip_bench.py: face-tracked lip sync; needs envs/avatar-sadtalker).
Paths in plan.avatar are relative to the project root (the folder above tools/).
"""
import argparse
import json
import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T = os.path.join(ROOT, "tools")
ENV = {k: os.path.join(ROOT, "envs", k, "Scripts", "python.exe") for k in ("tts", "nikud", "asr", "matte")}
SYS_PY = sys.executable
TIMES = {}


def sh(cmd, step, check=True):
    print(f"\n=== {step}: {' '.join(os.path.basename(str(c)) if i == 0 else str(c) for i, c in enumerate(cmd))}", flush=True)
    t0 = time.time()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", HF_HUB_DISABLE_SYMLINKS_WARNING="1")
    r = subprocess.run([str(c) for c in cmd], env=env, cwd=ROOT)
    TIMES[step] = round(time.time() - t0, 1)
    if check and r.returncode != 0:
        raise SystemExit(f"{step} failed (exit {r.returncode})")
    return r.returncode


def _sha1(path):
    import hashlib
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def plan(work):
    return json.load(open(os.path.join(work, "plan.json"), encoding="utf-8-sig"))


def ref_of(work):
    ref = (plan(work).get("voice") or {}).get("ref")
    if not ref or not os.path.exists(ref):
        raise SystemExit("plan.json -> voice.ref: set the reference recording (WAV, 10-15 s of clean speech)")
    return ref


def cmd_checkref(a):
    sh([ENV["tts"], "-I", os.path.join(T, "check_voice_ref.py"), ref_of(a.work)], "check voice reference")


def cmd_testvoice(a):
    work = os.path.abspath(a.work)
    cmd_checkref(a)
    text = a.text or "שלום, זו בדיקה קצרה של הקול שלי לפני שמקליטים את כל התסריט."
    out = subprocess.run([ENV["nikud"], "-I", os.path.join(T, "nikud.py"), "text", text], capture_output=True,
                         text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    clean = next((l.split(":", 1)[1].strip() for l in out.stdout.splitlines() if l.startswith("clean:")), None)
    if not clean:
        raise SystemExit("niqqud failed:\n" + out.stdout + out.stderr)
    print("tts text:", clean)
    os.makedirs(os.path.join(work, "out"), exist_ok=True)
    raw = os.path.join(work, "out", "voice-test_raw.wav")
    sh([ENV["tts"], "-I", os.path.join(T, "tts_takes.py"), "text", clean, "--out", raw, "--ref", ref_of(work)],
       "chatterbox test sentence")
    sh([ENV["asr"], "-I", os.path.join(T, "asr_words.py"), raw, "--force", "--print"], "transcribe test sentence")
    print("\nexpected:", text, "\nlisten to:", raw, "(the transcript above is what Whisper heard)")


def cmd_pron(a):
    """niqqud only (no voice model): Phonikud + lexicon -> vo_script.json tts -> PRONUNCIATION.md [-> approve]"""
    work = os.path.abspath(a.work)
    only = ["--only", a.only] if a.only else []
    sh([ENV["nikud"], "-I", os.path.join(T, "nikud.py"), "script", os.path.join(work, "vo_script.json")] + only +
       (["--force"] if a.force else []), "niqqud")
    sh([SYS_PY, "-I", os.path.join(T, "pron_check.py"), work] + only + (["--approve"] if a.approve else []),
       "pronunciation check")


def cmd_voice(a):
    work = os.path.abspath(a.work)
    cmd_checkref(a)
    only = ["--only", a.only] if a.only else []
    sh([ENV["nikud"], "-I", os.path.join(T, "nikud.py"), "script", os.path.join(work, "vo_script.json")] + only +
       (["--force"] if a.force else []), "niqqud")
    vs = json.load(open(os.path.join(work, "vo_script.json"), encoding="utf-8"))
    bad = [c["id"] for c in vs["clips"] if c.get("nikud_check") != "OK" and (not a.only or c["id"] in a.only.split(","))]
    if bad:
        raise SystemExit(f"niqqud check failed for {bad}: fix nikud_lexicon.json / the caption, then re-run")
    # the voice model reads the niqqud literally and the ASR check cannot hear vowels: the text of every clip must
    # have been read (tools/pron_check.py, PRONUNCIATION.md) and approved before it is spoken
    if sh([SYS_PY, "-I", os.path.join(T, "pron_check.py"), work, "--gate"] + only, "pronunciation gate",
          check=False) != 0:
        raise SystemExit("read PRONUNCIATION.md (the Latin line is what the model will say), pin wrong readings in "
                         "nikud_lexicon.json, then: python -I tools/run.py pron <work> [--only ...] --approve")
    sh([ENV["tts"], "-I", os.path.join(T, "tts_takes.py"), "script", work] + only + (["--force"] if a.force else []),
       "chatterbox takes")
    sh([ENV["asr"], "-I", os.path.join(T, "asr_words.py"), "--glob", os.path.join(work, "vo", "att", "*", "raw.wav")],
       "faster-whisper")
    sh([ENV["tts"], "-I", os.path.join(T, "vo_select.py"), work] + only, "select + process takes")
    takes = json.load(open(os.path.join(work, "vo", "takes.json"), encoding="utf-8"))
    weak = [k for k, v in takes.items() if v.get("status") != "OK"]
    sh([SYS_PY, "-I", os.path.join(T, "d2v", "d2v.py"), "layout", work], "layout (the voice is the clock)")
    if weak:
        print(f"\n!! no take passed for {weak}: see VO-REVIEW.md, fix the niqqud/wording and run voice --only "
              f"{','.join(weak)} --force")


def cmd_top(a):
    work = os.path.abspath(a.work)
    d2v = os.path.join(T, "d2v", "d2v.py")
    sh([SYS_PY, "-I", d2v, "build", work], "build")
    if plan(work).get("kit"):  # also proves every kit scene script runs (a JS error stops here)
        sh([SYS_PY, "-I", os.path.join(T, "kit_sfx.py"), work], "kit SFX stem")
    rc = sh([SYS_PY, "-I", d2v, "check", work], "check", check=False)
    sh([SYS_PY, "-I", d2v, "snap", work], "snap")
    print(f"\nstills: {os.path.join(work, 'snaps')} (newest folder)")
    if rc:
        print(f"!! d2v check exit {rc}: read its ERROR lines above and fix them before finish "
              "(composition-size, film_silent and first_frame_empty warnings are expected here)")


def cmd_finish(a):
    work = os.path.abspath(a.work)
    p = plan(work)
    d2v = os.path.join(T, "d2v", "d2v.py")
    # the top half carries only the SFX stem (vo_in_project false), so d2v's "loudness -39 LUFS" warning is expected here:
    # the voice is mixed in by compose, which normalises the final file to -14 LUFS
    sh([SYS_PY, "-I", d2v, "build", work], "build (scenes -> compositions)")
    sh([SYS_PY, "-I", d2v, "render", work, "--no-deliver"], "render top half (HyperFrames)", check=False)
    sh([SYS_PY, "-I", os.path.join(T, "compose.py"), "voice", work], "voice master")
    if p.get("kit"):  # the kit scenes' sound cues -> renders/sfx_stem.wav (mixed by compose under the voice)
        sh([SYS_PY, "-I", os.path.join(T, "kit_sfx.py"), work], "kit SFX stem")
    av = p.get("avatar") or {}
    out_av = os.path.join(work, "avatar", "avatar.mp4")
    if not a.keep_avatar or not os.path.exists(out_av):
        if not av.get("script"):
            raise SystemExit("plan.json -> avatar.script / python / image: choose the avatar tool first")
        os.makedirs(os.path.dirname(out_av), exist_ok=True)
        py = os.path.join(ROOT, av["python"]) if av.get("python") else SYS_PY
        sh([py, os.path.join(ROOT, av["script"]), "--image", os.path.join(ROOT, av.get("image", "avatar/avatar_base.png")),
            "--audio", os.path.join(work, "renders", "voice_master.wav"), "--out", out_av] + list(av.get("args") or []),
           f"avatar ({av.get('tool')})")
    vm = os.path.join(work, "renders", "voice_master.wav")
    use_av = out_av
    ls = av.get("lipsync")  # {"tool": "LatentSync 1.5", "args": [...]}: re-render only the mouth over the avatar
    if ls:
        use_av = os.path.join(work, "avatar", "avatar_ls.mp4")
        src = {"video": _sha1(out_av), "audio": _sha1(vm), "args": list(ls.get("args") or [])}
        src_json = use_av + ".src.json"
        old = json.load(open(src_json, encoding="utf-8")) if os.path.exists(src_json) else None
        if old != src or not os.path.exists(use_av):  # the voice master is rewritten on every run: compare content
            sh([SYS_PY, "-I", os.path.join(T, "lipsync.py"), "--video", out_av, "--audio", vm, "--out", use_av]
               + src["args"], f"mouth re-render ({ls.get('tool', 'LatentSync')})")
            json.dump(src, open(src_json, "w", encoding="utf-8"), indent=1)
    sh([SYS_PY, "-I", os.path.join(T, "compose.py"), "final", work, "--avatar", use_av], "compose 1080x1920")
    sh([ENV["matte"], "-I", os.path.join(T, "qa_contact.py"), work], "QA (contact sheet + measurements)")
    # lip sync on the avatar itself, with face-tracked landmarks (qa_contact's fixed mouth box under-reads a moving head)
    sh([SYS_PY, "-I", os.path.join(T, "lip_bench.py"), "--out", os.path.join(work, "out", "qa", "avatar_lip.json"),
        "--qa-root", os.path.join(work, "renders", "lip_bench"), f"avatar={use_av}"],
       "lip sync (tracked landmarks)", check=False)
    # SyncNet LSE-C / offset (validated in avatar-test/lipsync/validate): the gate for the mouth re-render is
    # LSE-C >= 4 and |offset| <= 1 (lip_bench's opening-vs-loudness r under-reads LatentSync's smaller mouth)
    sj = os.path.join(work, "out", "qa", "avatar_sync.json")
    sh([SYS_PY, "-I", os.path.join(T, "sync_metric.py"), "--video", use_av, "--audio", vm, "--out", sj, "--quiet"],
       "lip sync (SyncNet)", check=False)
    if os.path.exists(sj):
        m = json.load(open(sj, encoding="utf-8"))
        ok = m.get("lse_c", 0) >= 4 and abs(m.get("offset", 99)) <= 1
        print(f"SyncNet: LSE-C {m.get('lse_c'):.2f}  LSE-D {m.get('lse_d'):.2f}  offset {m.get('offset')} frames (25 fps)"
              f"  -> {'OK' if ok else 'BELOW the gate (LSE-C >= 4, |offset| <= 1)'}")
    if a.to:
        extra = [os.path.join(ROOT, n) for n in ("STYLE.md", "PLAN.md") if os.path.exists(os.path.join(ROOT, n))]
        sh([SYS_PY, "-I", os.path.join(T, "compose.py"), "deliver", work, "--to", a.to, "--extra"] + extra, "deliver")
    with open(os.path.join(work, "renders", "timings.json"), "w", encoding="utf-8") as f:
        json.dump(TIMES, f, ensure_ascii=False, indent=1)
    print("\nstep timings (s):", json.dumps(TIMES, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    for name in ("checkref", "top"):
        s = sp.add_parser(name)
        s.add_argument("work")
    s = sp.add_parser("testvoice")
    s.add_argument("work")
    s.add_argument("text", nargs="?")
    s = sp.add_parser("pron")
    s.add_argument("work")
    s.add_argument("--only")
    s.add_argument("--force", action="store_true")
    s.add_argument("--approve", action="store_true")
    s = sp.add_parser("voice")
    s.add_argument("work")
    s.add_argument("--only")
    s.add_argument("--force", action="store_true")
    s = sp.add_parser("finish")
    s.add_argument("work")
    s.add_argument("--to")
    s.add_argument("--keep-avatar", action="store_true", help="reuse work/avatar/avatar.mp4 if it exists")
    a = ap.parse_args()
    {"checkref": cmd_checkref, "testvoice": cmd_testvoice, "pron": cmd_pron, "voice": cmd_voice, "top": cmd_top,
     "finish": cmd_finish}[a.cmd](a)
