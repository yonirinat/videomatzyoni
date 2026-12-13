"""Screenshots (and smooth-scroll clips) of real public web pages, for demo cards inside the video.

  python -I tools/webshot.py <work> <url> --out media/web/n8n.png [options]
      -> <work>/media/web/n8n.png (+ n8n.mp4 with --scroll-video) and an entry in <work>/media/web/web.json

Options
  --viewport 1280x800   CSS viewport for desktop shots (default 1280x800)
  --mobile              iPhone-like: 390x844 CSS px @3x, iOS Safari user agent, touch, mobile layout
  --scale N             device pixel ratio (default 2 desktop / 3 mobile): 1280x800 @2 -> 2560x1600 PNG
  --full                whole scrollable page instead of the first screen
  --selector CSS        only this element (first match), e.g. "main", "#pricing"
  --dark                prefers-color-scheme: dark (only pages that support it change)
  --wait S              extra seconds after load before shooting (default 2.0; animations/lazy images)
  --hide CSS            extra selectors to hide (comma separated), e.g. chat bubbles "#intercom-container"
  --scroll-video S      also record a smooth eased scroll of S seconds -> <out stem>.mp4, H.264 30 fps yuv420p
  --scroll-px PX        scroll distance in CSS px (default: min(page height, 300 px/s * S))
  --video-mode record|frames
                        record (default): Playwright screen recording, trimmed to the scroll, re-encoded with ffmpeg
                        frames: one screenshot per output frame at exact scroll positions (sharper text, slower;
                        page animations then run faster than real time)
  --video-scale N       pixel ratio of the video (default 1; frames mode honours it, record mode records at
                        viewport x N when the encoder allows)

Cookie / consent banners are never accepted: an explicit "reject all / decline / only necessary" button of a
known consent platform (OneTrust, Cookiebot, Didomi, Usercentrics, CookieYes, Complianz, Osano, Quantcast, ...) or of a
cookie dialog is clicked if present; then the common consent containers are hidden with injected CSS and page
scrolling is unlocked. What was done is printed and stored in web.json ("consent").
The note in web.json: "screenshot of a public page; content belongs to its owner".

Runs in envs/web (Playwright + Chromium); any other Python re-launches the script there. Setup (once):
  uv venv envs/web --python 3.11
  uv pip install --python envs/web/Scripts/python.exe playwright pillow
  envs/web/Scripts/python.exe -m playwright install --only-shell chromium
ffmpeg must be on PATH for --scroll-video.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = Path(os.environ.get("D2V_WEB_PY", ROOT / "envs" / "web" / "Scripts" / "python.exe"))
NOTE = "screenshot of a public page; content belongs to its owner"
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
             "Version/17.5 Mobile/15E148 Safari/604.1")

# Consent platforms: explicit reject / necessary-only buttons (never "accept").
REJECT_SELECTORS = [
    "#onetrust-reject-all-handler", ".ot-pc-refuse-all-handler", "#CybotCookiebotDialogBodyButtonDecline",
    "#CybotCookiebotDialogBodyLevelButtonLevelOptinDeclineAll", "#didomi-notice-disagree-button",
    "button[data-testid='uc-deny-all-button']", "button[data-cookiefirst-action='reject']", ".cky-btn-reject",
    "#cookie_action_close_header_reject", ".cmplz-btn.cmplz-deny", ".osano-cm-denyAll", ".iubenda-cs-reject-btn",
    ".fc-cta-do-not-consent", "#axeptio_btn_dismiss", "#hs-eu-decline-button", "#truste-consent-required",
    "#cookiescript_reject", ".cc-deny", "#CookieBoxSaveButton[data-necessary]", ".termly-styles-decline-button",
]
REJECT_TEXT = (r"^\s*(reject|decline|deny|refuse)( all| all cookies| cookies| optional cookies| non-essential"
               r"( cookies)?)?\s*$|^\s*(only|use only|accept only|allow only)( strictly)? (necessary|essential|required)"
               r"( cookies)?\s*$|^\s*(necessary|essential|required) (cookies )?only\s*$|^\s*continue without "
               r"(accepting|agreeing)\s*$|^\s*(alle )?ablehnen\s*$|^\s*(tout )?refuser\s*$|^\s*rechazar( todo)?\s*$"
               r"|^\s*i do not agree\s*$|^\s*do not consent\s*$|^\s*disagree\s*$")
HIDE_CSS = """
#onetrust-consent-sdk, #onetrust-banner-sdk, .onetrust-pc-dark-filter, #CybotCookiebotDialog,
#CybotCookiebotDialogBodyUnderlay, #didomi-host, #usercentrics-root, #usercentrics-cmp-ui, #cookiefirst-root,
.cky-consent-container, .cky-overlay, .cky-modal, #cmplz-cookiebanner-container, .cmplz-cookiebanner, .osano-cm-window,
.osano-cm-dialog, #truste-consent-track, #consent_blackbar, #qc-cmp2-container, .fc-consent-root,
[id^='sp_message_container'], #axeptio_overlay, #iubenda-cs-banner, .iubenda-cs-container, #hs-eu-cookie-confirmation,
#termly-code-snippet-support, #cookiescript_injected, #cookiescript_injected_wrapper, .cc-window, .cc-banner, .cc_banner,
#cookie-law-info-bar, .cookie-notice-container, #cookie-notice, #moove_gdpr_cookie_info_bar, #BorlabsCookieBox, .klaro,
#ccc, #ccc-overlay, #gdpr-cookie-message, .cookie-consent-banner, #cookie-consent-banner, #cookieConsent,
#cookie-banner, .cookie-banner, #cookiebanner, .cookiebanner, #consent-banner, .consent-banner, #gdpr-banner,
[aria-label*='cookie' i][role='dialog'], [aria-label*='consent' i][role='dialog'], [aria-describedby*='cookie' i][role='dialog'],
[role='dialog'][aria-modal='true'][class*='cookie' i], [role='dialog'][aria-modal='true'][class*='consent' i],
#__tealiumGDPRecModal, #__tealiumGDPRcpPrefs, .truste_overlay, .truste_box_overlay, #pandectes-banner
{ display: none !important; visibility: hidden !important; }
"""
# Generic sweep: fixed/sticky or high z-index elements whose id/class/aria-label say cookie/consent/gdpr.
GENERIC_JS = r"""
() => {
  const rx = /(cookie|consent|gdpr|\bcmp\b|cmp-|privacy-banner|privacy-notice|tracking-notice)/i;
  const out = [];
  for (const el of document.querySelectorAll('body *')) {
    const id = el.id || '', cls = (typeof el.className === 'string') ? el.className : '';
    const lab = el.getAttribute('aria-label') || '';
    if (!rx.test(id + ' ' + cls + ' ' + lab)) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    const r = el.getBoundingClientRect();
    if (r.width < 120 || r.height < 30) continue;
    const z = parseInt(cs.zIndex) || 0;
    const overlay = cs.position === 'fixed' || cs.position === 'sticky' || z >= 1000;
    if (!overlay) continue;
    // keep the page's own header/nav even if a class mentions privacy
    if (el.matches('header, nav, main, article') || el.querySelector('main, article')) continue;
    el.style.setProperty('display', 'none', 'important');
    out.push((el.tagName.toLowerCase()) + (id ? '#' + id : '') + (cls ? '.' + cls.trim().split(/\s+/).slice(0, 2).join('.') : ''));
  }
  return out;
}
"""
UNLOCK_JS = r"""
() => {
  const fixed = [];
  for (const el of [document.documentElement, document.body]) {
    if (!el) continue;
    const cs = getComputedStyle(el);
    if (cs.overflow === 'hidden' || cs.overflowY === 'hidden') {
      el.style.setProperty('overflow', 'visible', 'important');
      el.style.setProperty('overflow-y', 'visible', 'important');
      fixed.push(el.tagName.toLowerCase());
    }
    if (el === document.body && cs.position === 'fixed') {
      el.style.setProperty('position', 'static', 'important'); fixed.push('body-position');
    }
  }
  return fixed;
}
"""
CLICK_JS = r"""
([sels, rxs]) => {
  const rx = new RegExp(rxs, 'i');
  const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  for (const s of sels) {
    for (const el of document.querySelectorAll(s)) { if (vis(el)) { el.click(); return 'clicked ' + s; } }
  }
  const box = /(cookie|consent|gdpr|privacy|cmp)/i;
  const roots = [document];
  for (const h of document.querySelectorAll('*')) if (h.shadowRoot) roots.push(h.shadowRoot);
  for (const root of roots) {
    for (const el of root.querySelectorAll('button, a[role=button], [role=button], input[type=button], input[type=submit]')) {
      const t = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
      if (!t || t.length > 60 || !rx.test(t) || !vis(el)) continue;
      // must sit inside something that is about cookies/consent (or a dialog that mentions cookies)
      let p = el, ok = root !== document;
      for (let i = 0; i < 12 && p && !ok; i++, p = p.parentElement) {
        const s = (p.id || '') + ' ' + (typeof p.className === 'string' ? p.className : '') + ' ' + (p.getAttribute && (p.getAttribute('aria-label') || '') || '');
        if (box.test(s)) ok = true;
        if (!ok && p.getAttribute && (p.getAttribute('role') === 'dialog' || p.tagName === 'DIALOG') && /cookie/i.test(p.innerText || '')) ok = true;
      }
      if (ok) { el.click(); return 'clicked "' + t + '"'; }
    }
  }
  return '';
}
"""


CHALLENGE_JS = r"""
() => {
  const t = document.title || '', b = ((document.body && document.body.innerText) || '').slice(0, 4000);
  return /just a moment|attention required|security check|verify you are human|access denied/i.test(t)
    || !!document.querySelector('#challenge-form, #challenge-running, #cf-challenge-running, ' +
                                'iframe[src*="challenges.cloudflare.com"], iframe[src*="captcha"], #px-captcha')
    || /performing security verification|verify you are human|checking your browser|press (and|&) hold/i.test(b);
}
"""


class Blocked(RuntimeError):
    pass


# ----------------------------------------------------------------------------------------------- helpers
def wait_out_challenge(page, seconds):
    """A bot check is never clicked or solved here. Non-interactive checks clear by themselves; wait for that."""
    def blocked():
        try:
            return page.evaluate(CHALLENGE_JS)
        except Exception:  # noqa: BLE001  (navigating)
            return True
    if not blocked():
        return False
    print(f"  bot check on {page.url[:80]}: waiting up to {seconds:g} s for it to clear by itself (not clicking it)")
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        page.wait_for_timeout(1000)
        if not blocked():
            settle(page, 1.0)
            return True
    raise Blocked(f"{page.url} shows a bot check (e.g. Cloudflare 'verify you are human'). It is not bypassed: "
                  f"retry later, try --mobile, or use another source (press kit, logo + text card).")


def parse_viewport(s):
    try:
        w, h = (int(x) for x in s.lower().split("x"))
        return w, h
    except ValueError:
        raise SystemExit(f"--viewport must look like 1280x800 (got {s!r})")


def handle_consent(page, extra_hide):
    actions = []
    for _ in range(2):  # a first click can open a second layer ("are you sure?")
        clicked = ""
        for fr in page.frames:
            try:
                clicked = fr.evaluate(CLICK_JS, [REJECT_SELECTORS, REJECT_TEXT])
            except Exception:  # noqa: BLE001  (detached / cross-origin frames)
                continue
            if clicked:
                actions.append(clicked + ("" if fr == page.main_frame else f" (frame {fr.url[:60]})"))
                break
        if not clicked:
            break
        page.wait_for_timeout(900)
    css = HIDE_CSS + (f"\n{extra_hide} {{ display: none !important; }}" if extra_hide else "")
    page.add_style_tag(content=css)
    page.add_style_tag(content="html { scroll-behavior: auto !important; }")
    hidden = page.evaluate(GENERIC_JS)
    if hidden:
        actions.append("hid " + ", ".join(hidden[:6]))
    # consent dialogs often lock scrolling; only unlock when something consent-like was there
    if actions or page.evaluate("() => !!document.querySelector(" + json.dumps(
            ",".join(s.strip() for s in HIDE_CSS.split("{")[0].replace("\n", " ").split(",") if s.strip())) + ")"):
        unlocked = page.evaluate(UNLOCK_JS)
        if unlocked:
            actions.append("unlocked scrolling on " + "+".join(unlocked))
    return actions


def settle(page, wait_s):
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:  # noqa: BLE001
        pass
    page.wait_for_timeout(int(wait_s * 1000))


def prescroll(page, dist):
    """Walk down and back so lazy images/animations along the scroll path are loaded."""
    step = max(300, int(page.viewport_size["height"] * 0.8))
    y = 0
    while y < dist:
        y = min(dist, y + step)
        page.evaluate(f"window.scrollTo(0, {y})")
        page.wait_for_timeout(250)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(700)


def scroll_distance(page, a):
    max_scroll = page.evaluate("() => Math.max(0, document.documentElement.scrollHeight - innerHeight)")
    want = a.scroll_px if a.scroll_px else 300 * a.scroll_video
    return int(max(0, min(max_scroll, want))), int(max_scroll)


def ffmpeg(args):
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is not on PATH (needed for --scroll-video)")
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"ffmpeg failed: {r.stderr[-1500:]}")


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,r_frame_rate,nb_frames:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True)
    try:
        d = json.loads(r.stdout)
        s = d["streams"][0]
        return {"width": s["width"], "height": s["height"], "fps": s["r_frame_rate"],
                "duration": round(float(d["format"]["duration"]), 3)}
    except Exception:  # noqa: BLE001
        return {}


EASE_JS = "(t) => t < 0.5 ? 4*t*t*t : 1 - Math.pow(-2*t + 2, 3) / 2"  # ease-in-out cubic


# ----------------------------------------------------------------------------------------------- main work
def context_args(a, scale, record_dir=None, record_size=None):
    if a.mobile:
        vw, vh = 390, 844
        kw = dict(viewport={"width": vw, "height": vh}, screen={"width": vw, "height": vh}, device_scale_factor=scale,
                  is_mobile=True, has_touch=True, user_agent=IPHONE_UA)
    else:
        vw, vh = parse_viewport(a.viewport)
        kw = dict(viewport={"width": vw, "height": vh}, device_scale_factor=scale)
    kw.update(color_scheme="dark" if a.dark else "light", locale="en-US", timezone_id="UTC",
              reduced_motion="no-preference", ignore_https_errors=False)
    if record_dir:
        kw.update(record_video_dir=str(record_dir), record_video_size=record_size or {"width": vw, "height": vh})
    return kw, (vw, vh)


def open_page(browser, a, scale, record_dir=None, record_size=None):
    kw, vp = context_args(a, scale, record_dir, record_size)
    ctx = browser.new_context(**kw)
    page = ctx.new_page()
    t0 = time.monotonic()
    resp = page.goto(a.url, wait_until="domcontentloaded", timeout=60000)
    status = resp.status if resp else None
    settle(page, a.wait)
    wait_out_challenge(page, a.challenge_wait)
    consent = handle_consent(page, a.hide)
    page.wait_for_timeout(400)
    return ctx, page, t0, status, consent, vp


def take_screenshot(browser, a, out_png, scale):
    ctx, page, _, status, consent, vp = open_page(browser, a, scale)
    if a.full:
        prescroll(page, scroll_distance(page, argparse.Namespace(scroll_px=10 ** 7, scroll_video=0))[1])
    if a.selector:
        loc = page.locator(a.selector).first
        loc.wait_for(state="visible", timeout=15000)
        loc.scroll_into_view_if_needed()
        page.wait_for_timeout(300)
        loc.screenshot(path=str(out_png))
    else:
        page.screenshot(path=str(out_png), full_page=a.full)
    info = {"final_url": page.url, "title": page.title(), "http_status": status, "consent": consent}
    ctx.close()
    return info, vp


def record_scroll(browser, a, out_mp4, tmp):
    vs = max(1.0, a.video_scale)
    vw, vh = (390, 844) if a.mobile else parse_viewport(a.viewport)
    size = {"width": int(vw * vs) // 2 * 2, "height": int(vh * vs) // 2 * 2}
    ctx, page, t0, _, consent, _ = open_page(browser, a, a.scale or (3 if a.mobile else 2), tmp, size)
    dist, max_scroll = scroll_distance(page, a)
    prescroll(page, dist)
    dur_ms = int(a.scroll_video * 1000)
    start = time.monotonic() - t0
    page.evaluate(f"""() => new Promise(res => {{
        const ease = {EASE_JS}; const d = {dist}; const T = {dur_ms}; const s = performance.now();
        function f(now) {{ const t = Math.min(1, (now - s) / T); window.scrollTo(0, d * ease(t));
                          if (t < 1) requestAnimationFrame(f); else res(); }}
        requestAnimationFrame(f); }})""")
    page.wait_for_timeout(300)
    video = page.video
    ctx.close()  # finalises the webm
    webm = Path(video.path())
    ffmpeg(["-ss", f"{start:.3f}", "-i", str(webm), "-vf",
            "fps=30,tpad=stop_mode=clone:stop_duration=1,scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
            "-frames:v", str(int(round(a.scroll_video * 30))), "-c:v", "libx264", "-preset", "slow",
            "-crf", "16", "-movflags", "+faststart", "-an", str(out_mp4)])
    return {"scroll_px": dist, "page_scrollable_px": max_scroll, "video_mode": "record", "consent": consent}


def frames_scroll(browser, a, out_mp4, tmp):
    vs = max(1.0, a.video_scale)
    ctx, page, _, _, consent, _ = open_page(browser, a, vs)
    dist, max_scroll = scroll_distance(page, a)
    prescroll(page, dist)
    n = max(2, int(round(a.scroll_video * 30)))
    page.evaluate(f"window.__ease = {EASE_JS}")
    for i in range(n):
        y = page.evaluate(f"() => {{ const y = {dist} * window.__ease({i}/{n - 1}); window.scrollTo(0, y); return y; }}")
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        page.screenshot(path=str(tmp / f"f{i:05d}.png"))
    ctx.close()
    ffmpeg(["-framerate", "30", "-i", str(tmp / "f%05d.png"), "-vf",
            "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p", "-c:v", "libx264", "-preset", "slow", "-crf", "16",
            "-movflags", "+faststart", "-an", str(out_mp4)])
    return {"scroll_px": dist, "page_scrollable_px": max_scroll, "video_mode": "frames", "consent": consent}


def record_entry(work, entry):
    lj = Path(work).resolve() / "media" / "web" / "web.json"
    lj.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(lj.read_text(encoding="utf-8")) if lj.exists() else []
    data = [x for x in data if x.get("file") != entry["file"]] + [entry]
    lj.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return lj


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("work")
    ap.add_argument("url")
    ap.add_argument("--out", required=True, help="e.g. media/web/n8n.png (relative to <work>)")
    ap.add_argument("--viewport", default="1280x800")
    ap.add_argument("--mobile", action="store_true")
    ap.add_argument("--scale", type=float, default=None)
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--selector", default=None)
    ap.add_argument("--dark", action="store_true")
    ap.add_argument("--wait", type=float, default=2.0)
    ap.add_argument("--hide", default="", help="extra CSS selectors to hide, comma separated")
    ap.add_argument("--scroll-video", type=float, default=0.0, metavar="SECONDS")
    ap.add_argument("--scroll-px", type=int, default=0)
    ap.add_argument("--video-mode", choices=["record", "frames"], default="record")
    ap.add_argument("--video-scale", type=float, default=1.0)
    ap.add_argument("--no-png", action="store_true", help="with --scroll-video: skip the still screenshot")
    ap.add_argument("--challenge-wait", type=float, default=15.0,
                    help="seconds to let a bot-check page clear by itself before giving up (default 15)")
    a = ap.parse_args()

    if Path(sys.executable).resolve() != VENV_PY.resolve():
        if not VENV_PY.exists():
            sys.exit(f"Playwright venv not found: {VENV_PY} (see the setup lines at the top of this file)")
        sys.exit(subprocess.call([str(VENV_PY), "-I", str(Path(__file__).resolve()), *sys.argv[1:]]))
    sys.stdout.reconfigure(encoding="utf-8")
    from playwright.sync_api import sync_playwright

    if not a.url.startswith(("http://", "https://")):
        a.url = "https://" + a.url
    work = Path(a.work).resolve()
    out = Path(a.out) if Path(a.out).is_absolute() else work / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    scale = a.scale or (3 if a.mobile else 2)
    png = out.with_suffix(".png")
    mp4 = out.with_suffix(".mp4")
    want_png = not (a.no_png or out.suffix.lower() == ".mp4")
    if out.suffix.lower() == ".mp4" and not a.scroll_video:
        sys.exit("an .mp4 --out needs --scroll-video SECONDS")
    base = {"url": a.url, "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "note": NOTE,
            "mobile": a.mobile, "dark": a.dark}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--hide-scrollbars"])
        try:
            if want_png:
                info, vp = take_screenshot(browser, a, png, scale)
                from PIL import Image
                w, h = Image.open(png).size
                e = {"file": png.relative_to(work / "media" / "web").as_posix() if png.is_relative_to(
                    work / "media" / "web") else str(png), **base, "viewport": f"{vp[0]}x{vp[1]}@{scale:g}x",
                     "size": f"{w}x{h}", "full_page": a.full, "selector": a.selector, **info}
                lj = record_entry(work, e)
                print(f"saved {png} ({w}x{h}) | {info['title'][:60]!r} | consent: {'; '.join(info['consent']) or 'none found'}")
            if a.scroll_video:
                with tempfile.TemporaryDirectory(prefix="webshot_") as td:
                    fn = record_scroll if a.video_mode == "record" else frames_scroll
                    vinfo = fn(browser, a, mp4, Path(td))
                pr = probe(mp4)
                vw, vh = (390, 844) if a.mobile else parse_viewport(a.viewport)
                e = {"file": mp4.relative_to(work / "media" / "web").as_posix() if mp4.is_relative_to(
                    work / "media" / "web") else str(mp4), **base, "viewport": f"{vw}x{vh}",
                     "scroll_seconds": a.scroll_video, **vinfo, **pr}
                lj = record_entry(work, e)
                print(f"saved {mp4} ({pr.get('width')}x{pr.get('height')}, {pr.get('duration')} s, {pr.get('fps')} fps, "
                      f"scroll {vinfo['scroll_px']} px, {vinfo['video_mode']}) | consent: "
                      f"{'; '.join(vinfo['consent']) or 'none found'}")
        except Blocked as e:
            browser.close()
            sys.exit(f"BLOCKED: {e}")
        finally:
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass
    print(f"ledger: {lj}")


if __name__ == "__main__":
    main()
