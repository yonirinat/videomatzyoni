"""doc-to-video: turn a PDF / image / document into a narrated, captioned video (HyperFrames).

  python d2v.py setup                                   one-time runtime (node packages, ffmpeg, springs)
  python d2v.py init <source...> --slug my-video [--format reel] [--work DIR] [--deliver DIR]
  python d2v.py font <work> "Rubik"                     fetch a Google Font into the work folder
  python d2v.py image <work> <photo> [--out name.jpg]   cover-crop a photo to the frame
  python d2v.py music <work> <track> --start 17 --dur 60   cut + level a music bed
  python d2v.py vo <work> [--only v01,v03] [--provider gemini|local] [--tempo 1.15]
  python d2v.py layout <work>                           scene lengths, word anchors, captions from the voice
  python d2v.py build <work>                            scenes/*.html -> HyperFrames project
  python d2v.py check <work>                            lint + fact check + caption fit
  python d2v.py snap <work> [--at 1.2,5.0]              PNG stills to look at
  python d2v.py render <work>                           MP4 + QA + poster + deliverables
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(prog="d2v.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)

    s = sp.add_parser("setup")
    s.add_argument("--force", action="store_true")

    s = sp.add_parser("init")
    s.add_argument("sources", nargs="+")
    s.add_argument("--slug")
    s.add_argument("--work")
    s.add_argument("--deliver")
    s.add_argument("--format", default="reel")
    s.add_argument("--fps", type=int, default=30)
    s.add_argument("--safe", default="standard", choices=["standard", "platform"],
                   help="platform = keep text out of TikTok/Reels/Shorts overlays (stricter)")
    s.add_argument("--lang")
    s.add_argument("--force", action="store_true", help="rewrite plan.json")

    s = sp.add_parser("font")
    s.add_argument("work")
    s.add_argument("family")

    s = sp.add_parser("image")
    s.add_argument("work")
    s.add_argument("input")
    s.add_argument("--out")
    s.add_argument("--over", type=float, default=1.1, help="size relative to the frame (headroom for a push-in)")
    s.add_argument("--focus", default="0.5,0.45", help="crop centre as x,y fractions")

    s = sp.add_parser("music")
    s.add_argument("work")
    s.add_argument("input")
    s.add_argument("--start", type=float, default=0)
    s.add_argument("--dur", type=float, default=0)
    s.add_argument("--name")
    s.add_argument("--volume", type=float, default=0.6)
    s.add_argument("--carve", type=float, default=0.5)

    s = sp.add_parser("footage", help="free stock video: search | get | screen (audience-checked)")
    s.add_argument("action", choices=["search", "get", "screen"])
    s.add_argument("work")
    s.add_argument("arg", help="search: the query | get: candidate number or provider:id | screen: a video file")
    s.add_argument("--provider", default="all", choices=["all", "pexels", "pixabay", "commons"])
    s.add_argument("--min", type=float, default=4, help="search: shortest usable clip (s)")
    s.add_argument("--limit", type=int, default=12)
    s.add_argument("--name")
    s.add_argument("--start", type=float, default=0)
    s.add_argument("--dur", type=float, default=0, help="get: seconds to keep (>= the scene + transition)")
    s.add_argument("--focus", type=float, default=0.5, help="get: horizontal crop position 0..1")
    s.add_argument("--used-in", dest="used_in", default="")
    s.add_argument("--no-screen", action="store_true")
    s.add_argument("--force", action="store_true", help="keep a clip the screening rejected (user decision only)")

    s = sp.add_parser("genimage", help="generate an image with Gemini (Nano Banana) into media/images/")
    s.add_argument("work")
    s.add_argument("--prompt", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--aspect", help="default: the frame's aspect ratio")
    s.add_argument("--size", default="2K", choices=["1K", "2K", "4K"])
    s.add_argument("--model", default="gemini-nano-banana-2.1")
    s.add_argument("--ref", action="append", help="reference image(s) for style/content (repeatable)")
    s.add_argument("--used-in", dest="used_in", default="")
    s.add_argument("--over", type=float, default=1.1)
    s.add_argument("--focus", default="0.5,0.45")
    s.add_argument("--no-crop", action="store_true", help="keep the raw file only (e.g. for a card, not full-bleed)")

    s = sp.add_parser("genvideo", help="generate a short clip with Gemini Omni Flash (from a prompt or a still)")
    s.add_argument("work")
    s.add_argument("--prompt", required=True, help="describe the motion and the camera; the image keeps the look")
    s.add_argument("--name", required=True)
    s.add_argument("--image", help="a still to bring to life (image-to-video)")
    s.add_argument("--aspect", choices=["9:16", "16:9"], help="default: the frame's")
    s.add_argument("--resolution", default="1080p", choices=["720p", "1080p"])
    s.add_argument("--model", default="gemini-omni-1.1-flash")
    s.add_argument("--no-crop", action="store_true", help="keep the clip's own shape (for a band or card)")
    s.add_argument("--focus", type=float, default=0.5)
    s.add_argument("--used-in", dest="used_in", default="")
    s.add_argument("--no-screen", action="store_true")
    s.add_argument("--force", action="store_true")

    s = sp.add_parser("genmusic", help="generate an instrumental music bed with Lyria and set it in plan.json")
    s.add_argument("work")
    s.add_argument("--prompt", required=True)
    s.add_argument("--name", default="music-bed")
    s.add_argument("--model", default="lyria-3.5", choices=["lyria-3.5", "lyria-3-clip-preview"])
    s.add_argument("--dur", type=float, default=0, help="seconds to ask for (default: film length + 3)")
    s.add_argument("--start", type=float, default=0, help="skip into the track (e.g. past a slow intro)")
    s.add_argument("--volume", type=float, default=0.45, help="render reports how far the bed sits under the voice")
    s.add_argument("--carve", type=float, default=0.5)

    s = sp.add_parser("vo")
    s.add_argument("work")
    s.add_argument("--only", default="")
    s.add_argument("--provider", choices=["gemini", "local"])
    s.add_argument("--tempo", type=float)
    s.add_argument("--tries", type=int, default=3)
    s.add_argument("--threshold", type=float, default=0.92)
    s.add_argument("--no-check", action="store_true", help="skip the transcription check (no word timings)")
    s.add_argument("--retime", action="store_true", help="re-process the chosen takes at a new --tempo (no new synthesis)")

    for n in ("layout", "build", "check"):
        s = sp.add_parser(n)
        s.add_argument("work")

    s = sp.add_parser("snap")
    s.add_argument("work")
    s.add_argument("--at", default="")

    s = sp.add_parser("render")
    s.add_argument("work")
    s.add_argument("--tag")
    s.add_argument("--quality", default="looks", choices=["draft", "looks", "delivery", "standard", "high"])
    s.add_argument("--crf", type=int)
    s.add_argument("--no-deliver", action="store_true", help="render + QA only")
    s.add_argument("--no-copy", action="store_true", help="do not copy deliverables to plan.deliver_dir")

    a = ap.parse_args()
    if a.cmd == "setup":
        from d2v_setup import cmd_setup as f
    elif a.cmd in ("init", "font", "image", "music"):
        import d2v_source as m
        f = getattr(m, "cmd_" + a.cmd)
    elif a.cmd == "footage":
        import d2v_footage as m
        a.query = a.cand = a.file = a.arg
        f = getattr(m, "cmd_" + a.action)
    elif a.cmd in ("genimage", "genmusic", "genvideo"):
        import d2v_gen as m
        f = getattr(m, "cmd_" + a.cmd)
    elif a.cmd == "vo":
        from d2v_vo import cmd_vo as f
    elif a.cmd == "layout":
        from d2v_layout import cmd_layout as f
    elif a.cmd == "build":
        from d2v_build import cmd_build as f
    else:
        import d2v_qa as m
        f = getattr(m, "cmd_" + a.cmd)
    f(a)


if __name__ == "__main__":
    main()
