"""Shared paths, formats, text helpers and tool discovery for doc-to-video."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(SCRIPTS)
# shared runtime cache: node packages, ffmpeg/ffprobe copies, sampled springs
HOME = os.environ.get("D2V_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "doc-to-video")
IS_WIN = os.name == "nt"
EXE = ".exe" if IS_WIN else ""

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

# ------------------------------------------------------------------ formats
FORMATS = {
    "reel": (1080, 1920), "9:16": (1080, 1920), "story": (1080, 1920), "vertical": (1080, 1920),
    "shorts": (1080, 1920), "tiktok": (1080, 1920),
    "portrait": (1080, 1350), "4:5": (1080, 1350), "feed": (1080, 1350),
    "square": (1080, 1080), "1:1": (1080, 1080),
    "landscape": (1920, 1080), "16:9": (1920, 1080), "youtube": (1920, 1080), "horizontal": (1920, 1080),
}


def parse_format(s):
    s = (s or "reel").lower().strip()
    if s in FORMATS:
        w, h = FORMATS[s]
        return s, w, h
    m = re.fullmatch(r"(\d{3,4})\s*[x×*]\s*(\d{3,4})", s)
    if m:
        return "custom", int(m[1]), int(m[2])
    raise SystemExit(f"unknown format {s!r}: use reel | portrait | square | landscape | WxH")


def unit(w, h):
    """Design unit: 1.0 when the short side is 1080 px."""
    return min(w, h) / 1080.0


def safe_zone(w, h, profile="standard"):
    """Margins (px) kept clear of text, because platform UI covers them.

    standard: top/bottom bars of a 9:16 player (the usual brief: nothing in the top 200 / bottom 300 px).
    platform: the strict band where TikTok, Reels and Shorts overlay nothing (their buttons sit on the
              right, captions/usernames cover the bottom ~35%) - for ads or text-heavy posts.
    """
    k, r = unit(w, h), h / w
    if r >= 1.7 and profile == "platform":
        return {"top": round(288 * k), "bottom": round(672 * k), "side": round(120 * k),
                "left": round(120 * k), "right": round(192 * k)}
    if r >= 1.7:      # 9:16 reels / stories / shorts: top bar, bottom caption and buttons
        z = (200, 300, 60)
    elif r >= 1.2:    # 4:5 feed
        z = (90, 140, 60)
    elif r >= 0.9:    # 1:1
        z = (80, 110, 60)
    else:             # 16:9: classic ~5% title safe
        z = (60, 90, 96)
    return {"top": round(z[0] * k), "bottom": round(z[1] * k), "side": round(z[2] * k)}


# ------------------------------------------------------------------ json / files
def load_json(p, default=None):
    if not os.path.exists(p):
        if default is not None:
            return default
        raise SystemExit(f"missing file: {p}")
    with open(p, encoding="utf-8-sig") as f:
        return json.load(f)


def save_json(p, obj):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def write_text(p, s):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def read_text(p):
    with open(p, encoding="utf-8-sig") as f:
        return f.read()


class Work:
    """The per-video work folder."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        j = lambda *p: os.path.join(self.root, *p)
        self.plan_p = j("plan.json")
        self.script_p = j("vo_script.json")
        self.facts_p = j("facts.md")
        self.source = j("source")
        self.media = j("media")
        self.vo = j("vo")
        self.scenes = j("scenes")
        self.project = j("project")
        self.renders = j("renders")
        self.out = j("out")
        self.snaps = j("snaps")

    def plan(self):
        return load_json(self.plan_p)

    def script(self):
        return load_json(self.script_p)

    def layout(self):
        return load_json(os.path.join(self.vo, "layout.json"))

    def captions(self):
        return load_json(os.path.join(self.vo, "captions.json"))


# ------------------------------------------------------------------ tools
def tool_env():
    env = dict(os.environ)
    dirs = [os.path.join(HOME, "bin")]
    tj = os.path.join(HOME, "tools.json")
    if os.path.exists(tj):  # folders setup found ffmpeg/ffprobe in (used in place, not copied)
        with open(tj, encoding="utf-8") as f:
            dirs += json.load(f).get("bin_dirs", [])
    env["PATH"] = os.pathsep.join(dirs + [env.get("PATH", "")])
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def which(name):
    return shutil.which(name, path=tool_env()["PATH"])


def run(cmd, cwd=None, check=True, capture=False, quiet=False, timeout=None):
    cmd = [str(c) for c in cmd]
    if not quiet:
        print("  $", " ".join(cmd)[:240])
    r = subprocess.run(cmd, cwd=cwd, env=tool_env(), capture_output=capture, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if check and r.returncode != 0:
        if capture:
            print((r.stdout or "")[-3000:])
            print((r.stderr or "")[-3000:])
        raise SystemExit(f"command failed ({r.returncode}): {' '.join(cmd)[:300]}")
    return r


def _first(paths):
    for p in paths:
        if p and os.path.exists(p):
            return p
    return None


def hf_cmd():
    """HyperFrames CLI: the installed skill's plugin-cli, else npx."""
    u = os.path.expanduser("~")
    cands = [os.path.join(u, ".claude", "skills", "hyperframes", "scripts", "plugin-cli.mjs")]
    cands += sorted(glob.glob(os.path.join(u, ".claude", "plugins", "cache", "*", "hyperframes", "*", "skills",
                                           "hyperframes", "scripts", "plugin-cli.mjs")), reverse=True)
    p = _first(cands)
    if p:
        return ["node", p]
    npx = shutil.which("npx")
    if not npx:
        raise SystemExit("HyperFrames CLI not found: install the hyperframes skill/plugin, or Node.js for npx")
    return [npx, "-y", "hyperframes@latest"]


def carve_script():
    u = os.path.expanduser("~")
    cands = [os.path.join(u, ".claude", "skills", "media-use", "audio", "scripts", "carve.mjs")]
    cands += sorted(glob.glob(os.path.join(u, ".claude", "plugins", "cache", "*", "hyperframes", "*", "skills",
                                           "media-use", "audio", "scripts", "carve.mjs")), reverse=True)
    return _first(cands)


def need(name):
    p = which(name)
    if not p:
        raise SystemExit(f"{name} not found. Run:  python {os.path.join(SCRIPTS, 'd2v.py')} setup")
    return p


# where the Gemini key may live, first match wins; "gemin" is this user's own variable name
KEY_VARS = ("gemin", "GEMINI_API_KEY", "GOOGLE_API_KEY")


def _win_saved_env(name):
    """A user/system variable saved in Windows (setx, or the Environment Variables dialog). Such variables
    reach only processes started after the change, so a running Claude session may not see them yet."""
    if not IS_WIN:
        return ""
    import winreg
    for root, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(root, sub) as k:
                v, _ = winreg.QueryValueEx(k, name)
                if str(v).strip():
                    return str(v).strip()
        except OSError:
            pass
    return ""


def gemini_key():
    """The Gemini API key, from the environment or Windows' saved variables. Never printed or written; it is
    put into this process' environment as GEMINI_API_KEY only, so the node TTS child inherits it."""
    key = ""
    for n in KEY_VARS:
        key = (os.environ.get(n) or "").strip() or _win_saved_env(n)
        if key:
            break
    if key:
        os.environ["GEMINI_API_KEY"] = key
    return key


def secret(*names):
    """A key from the environment or Windows' saved variables (never printed or stored)."""
    for n in names:
        v = (os.environ.get(n) or "").strip() or _win_saved_env(n)
        if v:
            return v
    return ""


def gemini_key_source():
    """Which variable holds the key (name only, for setup reports)."""
    for n in KEY_VARS:
        if (os.environ.get(n) or "").strip():
            return n
        if _win_saved_env(n):
            return n + " (saved in Windows)"
    return None


# ------------------------------------------------------------------ text helpers
NIQQUD = re.compile(r"[֑-ׇ]")


def norm_word(w):
    """Comparable form of a word: no niqqud, no punctuation, lower case (matches the JS nrm())."""
    return re.sub(r"[^\w]", "", NIQQUD.sub("", w)).lower()


def is_rtl_text(s):
    heb = len(re.findall(r"[֐-׿؀-ۿ]", s))
    lat = len(re.findall(r"[A-Za-z]", s))
    return heb > lat


def auto_split(text, max_chars=38):
    """Caption groups from one sentence: break after punctuation when the group is long enough."""
    out, cur = [], []
    for w in text.split():
        cand = " ".join(cur + [w])
        if cur and len(cand) > max_chars:
            out.append(" ".join(cur))
            cur = [w]
            continue
        cur.append(w)
        if re.search(r"[.,:;!?]$", w) and len(" ".join(cur)) >= max_chars * 0.45:
            out.append(" ".join(cur))
            cur = []
    if cur:
        out.append(" ".join(cur))
    return out


def clip_segments(clip):
    """(spoken words, words per caption group, caption display texts) for one VO clip.

    `spoken` may mark caption breaks with '|'. `groups` (optional) is what the captions show
    for each segment, e.g. digits where the voice says the number in words.
    """
    spoken = clip["spoken"]
    groups = clip.get("groups")
    if "|" in spoken:
        segs = [s.strip() for s in spoken.split("|") if s.strip()]
    elif groups and len(groups) == 1:
        segs = [spoken.strip()]
    elif groups:
        raise SystemExit(f"{clip['id']}: {len(groups)} caption groups - mark where each one starts in 'spoken' with '|'")
    else:
        segs = auto_split(spoken)
    disp = groups or segs
    if len(disp) != len(segs):
        raise SystemExit(f"{clip['id']}: {len(disp)} caption groups but {len(segs)} spoken segments - "
                         f"mark the breaks in 'spoken' with '|' so they line up")
    counts = [len(s.split()) for s in segs]
    words = " ".join(segs).split()
    return words, counts, disp


def spoken_text(clip):
    return re.sub(r"\s+", " ", clip["spoken"].replace("|", " ")).strip()


def tts_text(clip):
    return re.sub(r"\s+", " ", (clip.get("tts") or clip["spoken"]).replace("|", " ")).strip()


def slugify(s):
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()
    return s[:48]
