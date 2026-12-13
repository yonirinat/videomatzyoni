"""`d2v.py setup`: one-time runtime cache (node packages, ffmpeg + ffprobe, Motion springs)."""
import json
import os
import shutil
import subprocess

from d2v_common import EXE, HOME, IS_WIN, SCRIPTS, gemini_key_source, hf_cmd, carve_script, run, save_json, which

NODE_DEPS = {"motion": "14.14.0", "@google/genai": "3.3.0", "mime": "4.1.2"}
CORE_FALLBACK = "0.9.56"


def _hf_version():
    try:
        r = subprocess.run(hf_cmd() + ["--version"], capture_output=True, text=True, timeout=120)
        v = (r.stdout or "").strip().splitlines()[-1].strip()
        return v if v[:1].isdigit() else None
    except Exception:
        return None


def _ffprobe_candidates():
    u = os.path.expanduser("~")
    c = [shutil.which("ffprobe")]
    if IS_WIN:
        c += [os.path.join(u, "scoop", "apps", "ffmpeg", "current", "bin", "ffprobe.exe"),
              r"C:\ProgramData\chocolatey\bin\ffprobe.exe",
              os.path.join(u, "AppData", "Local", "Microsoft", "WinGet", "Links", "ffprobe.exe"),
              r"C:\ffmpeg\bin\ffprobe.exe",
              os.path.join(u, "AppData", "Local", "Programs", "Stremio", "ffprobe.exe")]
        c += sorted(__import__("glob").glob(os.path.join(u, "AppData", "Local", "Microsoft", "WinGet", "Packages",
                                                          "*FFmpeg*", "*", "bin", "ffprobe.exe")))
    else:
        c += ["/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe", "/usr/bin/ffprobe"]
    return [x for x in c if x and os.path.exists(x)]


def _ffmpeg_candidates():
    c = [shutil.which("ffmpeg")]
    for p in _ffprobe_candidates():  # an ffprobe usually sits next to an ffmpeg
        c.append(os.path.join(os.path.dirname(p), "ffmpeg" + EXE))
    try:
        import imageio_ffmpeg  # pip install imageio-ffmpeg ships a static ffmpeg (no ffprobe)
        c.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    return [x for x in c if x and os.path.exists(x)]


def _link(src, name, bin_dirs):
    """Make `name` resolvable on the tool PATH: use its folder in place when the file already has the
    exact name, else copy it into HOME/bin under that name (Windows tools look up `ffmpeg.exe`)."""
    if os.path.basename(src).lower() == (name + EXE).lower():
        d = os.path.dirname(os.path.abspath(src))
        if d not in bin_dirs and d != os.path.join(HOME, "bin"):
            bin_dirs.append(d)
        return src
    dst = os.path.join(HOME, "bin", name + EXE)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
        shutil.copyfile(src, dst)
        if not IS_WIN:
            os.chmod(dst, 0o755)
    return dst


def _has_x264(ff):
    try:
        r = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=60)
        return "libx264" in r.stdout
    except Exception:
        return False


def sync_node_scripts():
    """Node scripts run from HOME so their imports resolve against HOME/node_modules."""
    for n in ("tts_stream.mjs", "springs.mjs"):
        shutil.copyfile(os.path.join(SCRIPTS, "node", n), os.path.join(HOME, n))


def cmd_setup(a):
    os.makedirs(os.path.join(HOME, "bin"), exist_ok=True)
    ok = True
    print("runtime cache:", HOME)

    # ffmpeg / ffprobe: HyperFrames render and the audio steps need both on PATH (ffmpeg with libx264)
    for stale in ("ffmpeg", "ffprobe"):  # re-discover every run
        p = os.path.join(HOME, "bin", stale + EXE)
        if os.path.exists(p):
            os.remove(p)
    tj = os.path.join(HOME, "tools.json")
    if os.path.exists(tj):
        os.remove(tj)
    bin_dirs = []
    ffs = [c for c in _ffmpeg_candidates() if _has_x264(c)]
    ff = ffs[0] if ffs else None
    fps = _ffprobe_candidates()
    fp = fps[0] if fps else None
    if ff:
        print("ffmpeg :", _link(ff, "ffmpeg", bin_dirs))
    else:
        ok = False
        print("ffmpeg : MISSING (or built without libx264)")
    if fp:
        print("ffprobe:", _link(fp, "ffprobe", bin_dirs))
    else:
        ok = False
        print("ffprobe: MISSING")
    save_json(tj, {"bin_dirs": bin_dirs})
    if not (ff and fp):
        print("  install one of:  scoop install ffmpeg  |  winget install Gyan.FFmpeg  |  brew install ffmpeg"
              "  (or pip install imageio-ffmpeg for ffmpeg only), then run setup again")

    # node packages
    node, npm = shutil.which("node"), shutil.which("npm")
    if not (node and npm):
        raise SystemExit("Node.js (node + npm) is required")
    core_v = _hf_version() or CORE_FALLBACK
    deps = dict(NODE_DEPS, **{"@hyperframes/core": core_v})
    pkg_p = os.path.join(HOME, "package.json")
    want = {"name": "doc-to-video-runtime", "private": True, "type": "module", "dependencies": deps}
    have = json.load(open(pkg_p, encoding="utf-8")) if os.path.exists(pkg_p) else {}
    missing = [d for d in deps if not os.path.exists(os.path.join(HOME, "node_modules", *d.split("/"), "package.json"))]
    if have.get("dependencies") != deps or missing or a.force:
        save_json(pkg_p, want)
        print("installing node packages:", ", ".join(f"{k}@{v}" for k, v in deps.items()))
        run([npm, "install", "--no-audit", "--no-fund", "--loglevel=error"], cwd=HOME)
    else:
        print("node packages: ok", ", ".join(f"{k}@{v}" for k, v in deps.items()))

    sync_node_scripts()
    r = run(["node", os.path.join(HOME, "springs.mjs")], cwd=HOME, capture=True, quiet=True)
    save_json(os.path.join(HOME, "springs.json"), json.loads(r.stdout))
    print("springs: ok (card, pop, price, soft)")

    print("hyperframes:", " ".join(hf_cmd()), "| version", core_v)
    print("carve.mjs  :", carve_script() or "not found (music ducking will be skipped)")
    for mod in ("fitz", "PIL"):
        try:
            __import__(mod)
            print(f"python {mod}: ok")
        except Exception:
            ok = False
            print(f"python {mod}: MISSING  -> pip install {'pymupdf' if mod == 'fitz' else 'pillow'}")
    src = gemini_key_source()
    print("Gemini key:", f"found in {src}" if src else
          "not found (set gemin / GEMINI_API_KEY; needed for the Gemini voice + word timings)")
    from d2v_common import secret
    for name, vars_ in (("Pexels (stock video)", ("PEXELS_API_KEY", "pexels")), ("Pixabay (stock video)", ("PIXABAY_API_KEY", "pixabay"))):
        print(f"{name}:", "key found" if secret(*vars_) else f"no key (optional: set {vars_[0]}; Wikimedia Commons works without one)")
    print("SETUP", "OK" if ok else "INCOMPLETE")
