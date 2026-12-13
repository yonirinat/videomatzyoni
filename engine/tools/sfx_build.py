"""Build the SFX library: tools/d2v_assets/sfx/*.wav + sfx.json + spectrograms/ + contact.png.

Sources (all CC0, downloaded without an account; licence checked on each pack page and in its License.txt):
  Kenney  (kenney.nl, CC0 1.0): Interface Sounds, UI Audio, Impact Sounds
  OpenGameArt "Keyboard Soundpack #1 [Typing and Single Keystrokes]" by unicaegames (CC0 1.0)
  Everything else is synthesized here with numpy/scipy (whooshes, swooshes, risers, bursts, pops, ticks,
  tick rolls, strike, notify, post, check, select, soft impacts): no third-party material.

  envs/music/Scripts/python.exe -I tools/sfx_build.py --kenney <dir with kenney packs> --oga <dir with the
      unicaegames pack> [--out tools/d2v_assets/sfx] [--only name,name]
  (any Python works: the script re-launches itself in envs/music.)
  <dir with kenney packs> must contain interface-sounds/, ui-audio/, impact-sounds/ (each with Audio/*.ogg) as
  extracted from the zips on the pack pages.

Processing, identical for every file:
  48 kHz, 16-bit WAV. Kenney / OGA sources stay mono, synthesized sounds are stereo.
  Trim: start = 5 ms before the first sample above -40 dB re the file peak (zeros are prepended when the
  sound starts at sample 0), end = 5 ms after the last sample above -60 dB re peak; 5 ms raised-cosine fade-in
  and fade-out, so the fades only touch the pre-roll / the -60 dB tail and never the attack.
  DC removed (20 Hz high-pass, zero phase).
  Loudness: every file is scaled so its MAXIMUM MOMENTARY LOUDNESS (ITU-R BS.1770 K-weighting, 400 ms window,
  10 ms hop, files shorter than 400 ms zero-padded) is -18 LUFS, then limited by gain only (no limiter) to a
  -1 dBTP true-peak ceiling (4x oversampled). Very short clicks/ticks hit the ceiling first and stay below
  -18 LUFS-M ("ceiling_limited": true in sfx.json). Result: all sounds are about equally loud at their loudest
  moment, so one mix volume per category works; the mix sets the relative levels.
  sfx.json also lists integrated LUFS (pyloudnorm, same padding) and a "sync_point_s": the moment to put on
  the visual event (onset for hits/clicks, envelope peak for whooshes, the end of the build for risers).
"""
import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = Path(os.environ.get("MUSIC_PY", ROOT / "envs" / "music" / "Scripts" / "python.exe"))
SR = 48000
TARGET_LUFS_M = -18.0
CEIL_DBTP = -1.0

KENNEY = {
    "interface-sounds": {"pack": "Kenney Interface Sounds", "url": "https://kenney.nl/assets/interface-sounds"},
    "ui-audio": {"pack": "Kenney UI Audio", "url": "https://kenney.nl/assets/ui-audio"},
    "impact-sounds": {"pack": "Kenney Impact Sounds", "url": "https://kenney.nl/assets/impact-sounds"},
}
OGA_KB = {"pack": "Keyboard Soundpack #1 [Typing and Single Keystrokes]",
          "url": "https://opengameart.org/content/keyboard-soundpack-1-typing-and-single-keystrokes",
          "author": "unicaegames (OpenGameArt)"}
CC0 = "CC0 1.0"
CC0_URL = "https://creativecommons.org/publicdomain/zero/1.0/"

import numpy as np  # noqa: E402  (the venv check happens in main before heavy work)


# ============================================================================================ DSP helpers
def rng_for(seed):
    return np.random.default_rng(seed)


def pink(n, rng):
    X = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    f[0] = f[1]
    X /= np.sqrt(f / f[1])
    y = np.fft.irfft(X, n)
    return y / (np.std(y) + 1e-12)


def white(n, rng):
    return rng.standard_normal(n)


def stereo_noise(n, rng, width=0.5, color="pink"):
    gen = pink if color == "pink" else white
    c, l, r = gen(n, rng), gen(n, rng), gen(n, rng)
    a, b = math.sqrt(1 - width), math.sqrt(width)
    return np.vstack([a * c + b * l, a * c + b * r])


def interp_exp(t, pts):
    """Piecewise exponential (log-linear) interpolation through [(t, value), ...] with t in 0..1."""
    tt = np.array([p[0] for p in pts])
    vv = np.log(np.array([p[1] for p in pts], dtype=float))
    return np.exp(np.interp(t, tt, vv))


def interp_lin(t, pts):
    return np.interp(t, [p[0] for p in pts], [p[1] for p in pts])


def tv_bandpass(x, fc, bw_oct, nfft=2048, hop=256):
    """Time-varying band-pass in the STFT domain: Gaussian in log-frequency around fc(t), FWHM bw_oct(t) octaves.
    x: [ch, n] (or [n]); fc, bw_oct: per-sample arrays."""
    from scipy.signal import stft, istft
    mono = x.ndim == 1
    X = x[None, :] if mono else x
    n = X.shape[1]
    f, t, Z = stft(X, SR, nperseg=nfft, noverlap=nfft - hop, boundary="even", padded=True)
    ts = np.clip((t * SR).astype(int), 0, n - 1)
    lf = np.log2(np.maximum(f, 10.0))[:, None]
    lc = np.log2(np.maximum(fc[ts], 20.0))[None, :]
    sig = (bw_oct[ts] / 2.3548)[None, :]
    M = np.exp(-0.5 * ((lf - lc) / sig) ** 2)
    _, y = istft(Z * M[None], SR, nperseg=nfft, noverlap=nfft - hop, boundary=True)
    y = y[:, :n]
    if y.shape[1] < n:
        y = np.pad(y, ((0, 0), (0, n - y.shape[1])))
    return y[0] if mono else y


def butter(x, kind, f, order=2):
    from scipy.signal import butter as bt, sosfilt
    sos = bt(order, f, btype=kind, fs=SR, output="sos")
    return sosfilt(sos, x, axis=-1)


def env_swell(n, peak, a_pow=2.0, d_pow=1.5, smooth_ms=4.0):
    t = np.linspace(0, 1, n)
    e = np.where(t < peak, (t / peak) ** a_pow, ((1 - t) / (1 - peak)) ** d_pow)
    k = max(1, int(smooth_ms / 1000 * SR))
    e = np.convolve(e, np.hanning(2 * k + 1) / np.hanning(2 * k + 1).sum(), mode="same")
    return e / e.max()


def env_exp(n, attack_s, tau_s):
    t = np.arange(n) / SR
    a = np.clip(t / max(attack_s, 1e-4), 0, 1)
    a = 0.5 - 0.5 * np.cos(np.pi * a)
    return a * np.exp(-np.maximum(t - attack_s, 0) / tau_s)


def pan(x, p):
    """x: [2, n] or [n]; p: per-sample or scalar in -1..1 (equal power, unity at centre)."""
    if x.ndim == 1:
        x = np.vstack([x, x])
    p = np.broadcast_to(np.asarray(p, dtype=float), (x.shape[1],))
    th = (p + 1) * np.pi / 4
    return np.vstack([x[0] * np.cos(th) * math.sqrt(2), x[1] * np.sin(th) * math.sqrt(2)])


def jet(x, d_ms, mix):
    """Flanger: x + mix * x delayed by d_ms(t) (per-sample array). Gives the swept 'jet' colour of designed whooshes."""
    n = x.shape[-1]
    idx = np.arange(n) - d_ms * SR / 1000.0
    if x.ndim == 1:
        return x + mix * np.interp(idx, np.arange(n), x, left=0, right=0)
    return np.vstack([c + mix * np.interp(idx, np.arange(n), c, left=0, right=0) for c in x])


def reverb(x, rt60=0.6, wet=0.18, predelay=0.012, lp=6000.0, seed=0):
    """Synthetic stereo room: decorrelated exponentially decaying noise IR, low-passed; returns dry + wet (longer)."""
    from scipy.signal import fftconvolve
    if x.ndim == 1:
        x = np.vstack([x, x])
    rng = rng_for(seed + 991)
    m = int((rt60 * 1.1 + predelay) * SR)
    t = np.arange(m) / SR
    dec = np.exp(-6.9 * t / rt60)
    pd = int(predelay * SR)
    irs = []
    for _ in range(2):
        ir = rng.standard_normal(m) * dec
        ir[:pd] = 0
        ir = butter(ir, "lowpass", lp, 1)
        irs.append(ir / np.sqrt(np.sum(ir ** 2)))
    out = np.zeros((2, x.shape[1] + m - 1))
    out[:, : x.shape[1]] += x
    out[0] += wet * fftconvolve(x[0], irs[0])
    out[1] += wet * fftconvolve(x[1], irs[1])
    return out


def place(dst, src, t0):
    """Add src ([2,n] or [n]) into dst [2,N] at time t0 (s)."""
    if src.ndim == 1:
        src = np.vstack([src, src])
    i = int(round(t0 * SR))
    j = min(dst.shape[1], i + src.shape[1])
    if i < dst.shape[1]:
        dst[:, i:j] += src[:, : j - i]
    return dst


# ============================================================================================ instruments
def tone(freq, dur, partials=((1, 1.0, 0.3),), attack=0.002, phase_rng=None):
    """Additive tone: partials = ((ratio, amp, decay_tau_s), ...)."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    for r, a, tau in partials:
        ph = phase_rng.uniform(0, 2 * np.pi) if phase_rng is not None else 0.0
        y += a * np.sin(2 * np.pi * freq * r * t + ph) * np.exp(-t / tau)
    at = np.clip(t / attack, 0, 1)
    return y * (0.5 - 0.5 * np.cos(np.pi * at))


def marimba(freq, dur=0.6, bright=1.0):
    y = tone(freq, dur, ((1, 1.0, 0.22), (3.93, 0.32 * bright, 0.05), (9.2, 0.08 * bright, 0.015), (2.0, 0.12, 0.1)),
             attack=0.0015)
    return y


def fm_bell(freq, dur=1.0, ratio=1.4, index=2.2, tau=0.5, itau=0.12):
    n = int(dur * SR)
    t = np.arange(n) / SR
    I = index * np.exp(-t / itau)
    y = np.sin(2 * np.pi * freq * t + I * np.sin(2 * np.pi * freq * ratio * t)) * np.exp(-t / tau)
    y += 0.25 * np.sin(2 * np.pi * freq * 2.01 * t) * np.exp(-t / (tau * 0.4))
    at = np.clip(t / 0.002, 0, 1)
    return y * (0.5 - 0.5 * np.cos(np.pi * at))


def chirp(f0, f1, dur, tau=None, attack=0.001, glide_s=None):
    n = int(dur * SR)
    t = np.arange(n) / SR
    g = glide_s or dur
    k = np.clip(t / g, 0, 1)
    f = f0 * (f1 / f0) ** k
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = np.sin(ph) + 0.15 * np.sin(2 * ph)
    env = np.exp(-t / tau) if tau else np.ones(n)
    at = np.clip(t / attack, 0, 1)
    return y * env * (0.5 - 0.5 * np.cos(np.pi * at))


def click_noise(dur, rng, hp=2000, tau=0.0015):
    n = int(dur * SR)
    y = butter(white(n, rng), "highpass", hp, 2) * np.exp(-np.arange(n) / SR / tau)
    return y


# ============================================================================================ designed sounds
def whoosh(dur, peak, f, bw, a_pow=2.0, d_pow=1.6, pan_ft=(-0.6, 0.6), width=0.5, jet_mix=0.35,
           air=0.4, body=0.2, rt60=0.35, wet=0.12, seed=1):
    """Band-passed noise whoosh. f/bw: (start, at peak, end) Hz / octaves. Envelope peak at `peak` (0..1)."""
    rng = rng_for(seed)
    n = int(dur * SR)
    t = np.linspace(0, 1, n)
    fc = interp_exp(t, [(0, f[0]), (peak, f[1]), (1, f[2])])
    bwo = interp_lin(t, [(0, bw[0]), (peak, bw[1]), (1, bw[2])])
    env = env_swell(n, peak, a_pow, d_pow)
    main = tv_bandpass(stereo_noise(n, rng, width), fc, bwo)
    main /= np.max(np.abs(main)) + 1e-9
    y = main * env
    if air:
        a_ = tv_bandpass(stereo_noise(n, rng, min(1, width + 0.3), "white"), np.minimum(fc * 2.6, 15000),
                         np.full(n, 1.4))
        a_ /= np.max(np.abs(a_)) + 1e-9
        y += air * a_ * env ** 2.2
    if body:
        b_ = tv_bandpass(stereo_noise(n, rng, 0.2), np.clip(fc / 5, 55, 400), np.full(n, 1.2))
        b_ /= np.max(np.abs(b_)) + 1e-9
        y += body * b_ * env ** 1.3
    if jet_mix:
        d = np.clip(2400.0 / fc, 0.25, 6.0)  # ms: comb notches follow the band
        y = jet(y, d, jet_mix)
    p = pan_ft[0] + (pan_ft[1] - pan_ft[0]) * (3 * t ** 2 - 2 * t ** 3)
    y = pan(y, p)
    y = reverb(y, rt60, wet, seed=seed)
    return y, {"sync_point_s": round(peak * dur, 3)}


def swoosh_up(dur, f_end=5000, tone_mix=0.12, seed=1, settle=0.0, width=0.6):
    """Card / sheet sliding up: band rises monotonically, quick stop, optional soft settle tick."""
    rng = rng_for(seed)
    n = int(dur * SR)
    t = np.linspace(0, 1, n)
    fc = interp_exp(t, [(0, 300), (0.8, f_end), (1, f_end * 1.1)])
    bwo = interp_lin(t, [(0, 1.6), (0.8, 1.1), (1, 1.0)])
    env = env_swell(n, 0.8, 1.6, 2.5)
    y = tv_bandpass(stereo_noise(n, rng, width), fc, bwo)
    y = y / (np.max(np.abs(y)) + 1e-9) * env
    if tone_mix:
        z = chirp(220, 880, dur) * env
        y += tone_mix * np.vstack([z, z])
    y = jet(y, np.clip(1800.0 / fc, 0.2, 5), 0.3)
    y = pan(y, interp_lin(t, [(0, -0.15), (1, 0.15)]))
    if settle:
        tk = tone(1900, 0.05, ((1, 1, 0.008), (2.7, 0.5, 0.005))) * settle
        y = place(np.pad(y, ((0, 0), (0, int(0.06 * SR)))), tk, dur * 0.92)
    y = reverb(y, 0.3, 0.1, seed=seed)
    return y, {"sync_point_s": round(0.8 * dur, 3)}


def riser_noise(dur=1.5, seed=1, tonal=0.35, f0=110):
    rng = rng_for(seed)
    n = int(dur * SR)
    t = np.linspace(0, 1, n)
    fc = interp_exp(t, [(0, 250), (1, 9000)])
    bwo = interp_lin(t, [(0, 2.2), (1, 0.9)])
    y = tv_bandpass(stereo_noise(n, rng, 0.7), fc, bwo)
    y /= np.max(np.abs(y)) + 1e-9
    rate = interp_exp(t, [(0, 4), (1, 18)])
    trem = 1 - 0.35 * (0.5 + 0.5 * np.sin(2 * np.pi * np.cumsum(rate) / SR))
    y *= trem
    if tonal:
        ts = np.arange(n) / SR
        f = f0 * 2 ** (2 * t)  # two octaves up
        z = np.zeros(n)
        for det in (-0.006, 0.0, 0.0065):
            ph = 2 * np.pi * np.cumsum(f * (1 + det)) / SR
            z += sum(np.sin(k * ph) / k for k in range(1, 7))
        z = butter(z, "lowpass", 3500, 2)
        z /= np.max(np.abs(z)) + 1e-9
        y += tonal * np.vstack([z, z])
    env = t ** 2.2
    k = int(0.025 * SR)
    env[-k:] *= np.linspace(1, 0, k) ** 0.5
    y *= env
    y = reverb(y, 0.9, 0.22, seed=seed)
    return y, {"sync_point_s": round(dur, 3)}


def riser_shepard(dur=1.2, seed=2):
    """Shepard-style tonal riser: octave-spaced sines sliding up under a fixed spectral bell, plus air."""
    rng = rng_for(seed)
    n = int(dur * SR)
    t = np.linspace(0, 1, n)
    base = 55.0
    y = np.zeros(n)
    shift = t * 1.0  # one octave of upward motion
    for k in range(8):
        pos = (k + shift) % 8  # octave position 0..8
        f = base * 2 ** pos
        w = np.exp(-0.5 * ((pos - 4.0) / 1.3) ** 2)
        ph = 2 * np.pi * np.cumsum(f) / SR
        y += w * (np.sin(ph) + 0.2 * np.sin(2 * ph))
    y /= np.max(np.abs(y)) + 1e-9
    air = tv_bandpass(stereo_noise(n, rng, 0.8), interp_exp(t, [(0, 1500), (1, 9000)]), np.full(n, 1.2))
    air /= np.max(np.abs(air)) + 1e-9
    s = np.vstack([y, y]) * 0.8 + 0.35 * air * t[None, :] ** 1.5
    env = t ** 1.8
    k = int(0.02 * SR)
    env[-k:] *= np.linspace(1, 0, k) ** 0.5
    s *= env
    s = pan(s, 0.0)
    s = reverb(s, 0.8, 0.2, seed=seed)
    return s, {"sync_point_s": round(dur, 3)}


def riser_reverse(dur=2.0, seed=3):
    """Reverse swell: a bright decaying noise hit played backwards (classic reverse-cymbal build)."""
    rng = rng_for(seed)
    n = int(dur * SR)
    ts = np.arange(n) / SR
    x = stereo_noise(n, rng, 0.8, "white")
    x = tv_bandpass(x, interp_exp(np.linspace(0, 1, n), [(0, 7000), (1, 2500)]), np.full(n, 2.2))
    x *= np.exp(-ts / 0.55)[None, :]
    x /= np.max(np.abs(x)) + 1e-9
    y = x[:, ::-1].copy()
    k = int(0.02 * SR)
    y[:, -k:] *= np.linspace(1, 0, k) ** 0.5
    y = reverb(y, 0.5, 0.12, seed=seed)
    return y, {"sync_point_s": round(dur, 3)}


def pop_bubble(f0, f1, tau=0.03, glide=0.025, click=0.12, seed=1):
    rng = rng_for(seed)
    y = chirp(f0, f1, tau * 6, tau=tau, attack=0.0006, glide_s=glide)
    c = click_noise(0.004, rng) * click
    y[: len(c)] += c
    y = pan(y, 0.0)
    y = reverb(y, 0.25, 0.08, seed=seed)
    return y, {"sync_point_s": 0.0}


def pop_soft(f=520, seed=2):
    y = tone(f, 0.25, ((1, 1, 0.045), (2, 0.25, 0.02), (3, 0.08, 0.01)), attack=0.001)
    n = len(y)
    t = np.arange(n) / SR
    y *= 1 + 0.6 * np.exp(-t / 0.006)  # a little extra snap
    y = reverb(pan(y, 0.0), 0.3, 0.1, seed=seed)
    return y, {"sync_point_s": 0.0}


def tick_wood(f=2100, seed=1, level=1.0):
    rng = rng_for(seed)
    y = tone(f, 0.04, ((1, 1, 0.006), (1.62, 0.5, 0.004), (2.4, 0.2, 0.0025)), attack=0.0003)
    c = click_noise(0.002, rng, hp=3000, tau=0.0007) * 0.4
    y[: len(c)] += c
    return y * level


def tick_roll(times, pitch_from=1.0, pitch_to=1.25, seed=1, src=None):
    """Sequence of ticks (synth or a resampled source tick) at `times` (s), rising pitch, small jitter."""
    from scipy.signal import resample_poly
    rng = rng_for(seed)
    total = times[-1] + 0.08
    out = np.zeros((2, int(total * SR)))
    for i, t0 in enumerate(times):
        k = i / max(1, len(times) - 1)
        p = pitch_from * (pitch_to / pitch_from) ** k
        lvl = 10 ** (rng.uniform(-1.5, 1.0) / 20)
        if src is None:
            tk = tick_wood(2100 * p, seed=seed + i) * lvl
        else:
            q = int(round(1000 / p))
            tk = resample_poly(src, q, 1000) * lvl
        pn = rng.uniform(-0.15, 0.15)
        place(out, pan(tk, pn), t0 + rng.uniform(-0.0012, 0.0012) + 0.002)
    out = reverb(out, 0.2, 0.06, seed=seed)
    return out, {"sync_point_s": round(times[-1], 3)}


def burst(seed=1, n_pops=14, thump=0.8, whoosh_lvl=0.6, f_lo=700, f_hi=2200, spread=0.07, dur=0.8,
          blip=False):
    rng = rng_for(seed)
    n = int(dur * SR)
    out = np.zeros((2, n))
    ts = np.arange(n) / SR
    if thump:
        f = 55 + 85 * np.exp(-ts / 0.03)
        th = np.sin(2 * np.pi * np.cumsum(f) / SR) * env_exp(n, 0.002, 0.09)
        th += 0.5 * butter(white(n, rng), "lowpass", 2500, 2) * np.exp(-ts / 0.012)
        out += thump * np.vstack([th, th])
    if whoosh_lvl:
        w = tv_bandpass(stereo_noise(n, rng, 0.9), interp_exp(np.linspace(0, 1, n), [(0, 3000), (0.4, 900), (1, 500)]),
                        np.full(n, 1.6))
        w /= np.max(np.abs(w)) + 1e-9
        out += whoosh_lvl * w * env_exp(n, 0.012, 0.13)[None, :]
    times = np.sort(np.clip(rng.exponential(spread, n_pops), 0.004, dur * 0.55))
    penta = np.array([0, 2, 4, 7, 9, 12, 14, 16])
    for t0 in times:
        if blip:
            fr = 880 * 2 ** (rng.choice(penta) / 12)
            p = tone(fr, 0.08, ((1, 1, 0.02), (3, 0.3, 0.01)), attack=0.0008)
        else:
            fr = math.exp(rng.uniform(math.log(f_lo), math.log(f_hi)))
            p = chirp(fr, fr * 1.6, 0.09, tau=rng.uniform(0.012, 0.024), attack=0.0006, glide_s=0.015)
        a = math.exp(-t0 / 0.28) * rng.uniform(0.45, 1.0)
        place(out, pan(p * a, rng.uniform(-0.85, 0.85)), t0)
    out = reverb(out, 0.5, 0.2, seed=seed)
    return out, {"sync_point_s": 0.0}


def strike(dur=0.45, seed=1, fcen=3000, squeak=0.12, rate=90, pan_ft=(-0.6, 0.6)):
    """Marker / pen line drawn across: friction-modulated band noise + faint felt squeak, panned along the stroke."""
    rng = rng_for(seed)
    n = int(dur * SR)
    t = np.linspace(0, 1, n)
    x = stereo_noise(n, rng, 0.3, "white")
    y = tv_bandpass(x, fcen * (1 + 0.25 * t), np.full(n, 1.3))
    y /= np.max(np.abs(y)) + 1e-9
    fr = np.abs(butter(white(n, rng), "lowpass", rate, 2))
    fr /= np.percentile(fr, 99) + 1e-9
    grain = 0.35 + 0.65 * np.clip(fr, 0, 1.3)
    env = np.minimum(1, np.arange(n) / (0.012 * SR)) * np.minimum(1, (n - np.arange(n)) / (0.035 * SR))
    env *= 1 - 0.25 * t
    y *= (grain * env)[None, :]
    if squeak:
        ts = np.arange(n) / SR
        fsq = 1700 * (1 + 0.04 * np.sin(2 * np.pi * 6.5 * ts) + 0.1 * t)
        sq = np.sin(2 * np.pi * np.cumsum(fsq) / SR) * grain * env
        y += squeak * np.vstack([sq, sq])
    tch = click_noise(0.004, rng, hp=1500, tau=0.0012) * 0.6
    y[:, : len(tch)] += tch
    y = pan(y, pan_ft[0] + (pan_ft[1] - pan_ft[0]) * t)
    y = reverb(y, 0.22, 0.07, seed=seed)
    return y, {"sync_point_s": 0.0}


def impact_soft(seed=1, f_end=45, f_start=115, tau=0.35, felt=0.5, sparkle=0.0, rt60=1.1, wet=0.22, dur=1.2):
    rng = rng_for(seed)
    n = int(dur * SR)
    ts = np.arange(n) / SR
    f = f_end + (f_start - f_end) * np.exp(-ts / 0.04)
    sub = np.sin(2 * np.pi * np.cumsum(f) / SR) * env_exp(n, 0.003, tau)
    fl = butter(white(n, rng), "lowpass", 1200, 2) * env_exp(n, 0.001, 0.035)
    body = butter(butter(white(n, rng), "highpass", 150, 2), "lowpass", 600, 2) * env_exp(n, 0.002, 0.12)
    y = sub + felt * fl / (np.max(np.abs(fl)) + 1e-9) + 0.3 * body / (np.max(np.abs(body)) + 1e-9)
    y = np.vstack([y, y])
    if sparkle:
        sp = tv_bandpass(stereo_noise(n, rng, 1.0, "white"), np.full(n, 8000.0), np.full(n, 1.2))
        sp = sp / (np.max(np.abs(sp)) + 1e-9) * env_exp(n, 0.003, 0.3)[None, :]
        y += sparkle * sp
    y = reverb(y, rt60, wet, lp=3500, seed=seed)
    return y, {"sync_point_s": 0.0}


def notify(notes, gap, timbre="marimba", seed=1, decay=0.35):
    out = np.zeros((2, int((gap * (len(notes) - 1) + 1.2) * SR)))
    for i, f in enumerate(notes):
        if timbre == "marimba":
            z = marimba(f, 0.9)
        elif timbre == "bell":
            z = fm_bell(f, 1.1, ratio=1.4, index=2.0, tau=decay * 2)
        else:  # soft pluck
            z = tone(f, 0.9, ((1, 1, decay), (2, 0.2, decay * 0.4), (3, 0.06, decay * 0.2)), attack=0.0015)
        place(out, pan(z, (-0.15, 0.15)[i % 2]), i * gap)
    out = reverb(out, 0.9, 0.22, seed=seed)
    return out, {"sync_point_s": 0.0}


def check_ding(seed=1):
    z = fm_bell(1760, 1.0, ratio=3.5, index=1.6, tau=0.35, itau=0.05)
    sp = tone(1760 * 5.4, 0.3, ((1, 1, 0.04),), attack=0.001)
    z[: len(sp)] += 0.15 * sp
    out = reverb(pan(z, 0.0), 0.7, 0.18, seed=seed)
    return out, {"sync_point_s": 0.0}


def select_soft(seed=1):
    z = tone(1568, 0.35, ((1, 1, 0.08), (0.5, 0.5, 0.11), (2, 0.08, 0.03)), attack=0.006)
    z = butter(z, "lowpass", 5000, 2)
    out = reverb(pan(z, 0.0), 0.4, 0.12, seed=seed)
    return out, {"sync_point_s": 0.0}


def post_swoosh_blip(seed=1):
    w, _ = swoosh_up(0.2, f_end=6500, tone_mix=0.0, seed=seed, width=0.7)
    b = chirp(1046.5, 1568, 0.25, tau=0.06, attack=0.001, glide_s=0.03)
    out = np.zeros((2, w.shape[1] + int(0.3 * SR)))
    place(out, w * 0.8, 0)
    place(out, pan(b * 0.7, 0.2), 0.17)
    out = reverb(out, 0.5, 0.14, seed=seed)
    return out, {"sync_point_s": 0.17}


def post_bloop(seed=2):
    rng = rng_for(seed)
    dur = 0.3
    n = int(dur * SR)
    t = np.linspace(0, 1, n)
    z = chirp(400, 1600, dur, attack=0.004, glide_s=0.13) * env_swell(n, 0.35, 1.2, 2.2)
    air = tv_bandpass(stereo_noise(n, rng, 0.6), interp_exp(t, [(0, 1500), (1, 7000)]), np.full(n, 1.4))
    air = air / (np.max(np.abs(air)) + 1e-9) * env_swell(n, 0.4, 1.5, 2)[None, :]
    out = np.vstack([z, z]) + 0.25 * air
    out = pan(out, interp_lin(t, [(0, -0.1), (1, 0.3)]))
    out = reverb(out, 0.5, 0.15, seed=seed)
    return out, {"sync_point_s": round(0.35 * dur, 3)}


def post_away(seed=3):
    w, _ = whoosh(0.34, 0.45, (900, 3500, 8000), (1.6, 1.2, 1.0), a_pow=1.5, d_pow=2.2, pan_ft=(0.0, 0.85),
                  width=0.5, jet_mix=0.25, air=0.5, body=0.0, rt60=0.4, wet=0.12, seed=seed)
    p, _ = pop_bubble(600, 1100, tau=0.025, seed=seed)
    out = np.zeros((2, max(w.shape[1], p.shape[1]) + 10))
    place(out, p * 0.55, 0)
    place(out, w, 0.01)
    return out, {"sync_point_s": 0.0}


# ============================================================================================ loudness / finishing
_KW = (np.array([1.53512485958697, -2.69169618940638, 1.19839281085285]),
       np.array([1.0, -1.69065929318241, 0.73248077421585]),
       np.array([1.0, -2.0, 1.0]), np.array([1.0, -1.99004745483398, 0.99007225036621]))


def kweight(x):
    from scipy.signal import lfilter
    b1, a1, b2, a2 = _KW
    return lfilter(b2, a2, lfilter(b1, a1, x, axis=-1), axis=-1)


def momentary_max(x):
    """Max momentary loudness (BS.1770, 400 ms window, 10 ms hop). x: [ch, n]."""
    w = int(0.4 * SR)
    if x.shape[1] < w:
        x = np.pad(x, ((0, 0), (0, w - x.shape[1])))
    y = kweight(x) ** 2
    c = np.cumsum(np.pad(y, ((0, 0), (1, 0))), axis=1)
    hop = int(0.01 * SR)
    idx = np.arange(0, x.shape[1] - w + 1, hop)
    ms = ((c[:, idx + w] - c[:, idx]) / w).sum(0)
    return float(-0.691 + 10 * np.log10(np.max(ms) + 1e-20))


def lufs_int(x):
    import pyloudnorm as pyln
    d = x.T
    if d.shape[0] < int(0.4 * SR):
        d = np.pad(d, ((0, int(0.4 * SR) - d.shape[0]), (0, 0)))
    v = pyln.Meter(SR).integrated_loudness(d)
    return None if not np.isfinite(v) else round(float(v), 2)


def tpk(x):
    from scipy.signal import resample_poly
    return 20 * np.log10(np.max(np.abs(resample_poly(x, 4, 1, axis=-1))) + 1e-12)


def finish(x):
    """DC removal, trim (onset -40 dB re peak minus 5 ms / tail -60 dB re peak plus 5 ms), 5 ms fades."""
    from scipy.signal import butter as bt, sosfiltfilt
    if x.ndim == 1:
        x = x[None, :]
    x = sosfiltfilt(bt(2, 20, btype="highpass", fs=SR, output="sos"), x, axis=1)
    a = np.max(np.abs(x), axis=0)
    pk = a.max()
    on = int(np.argmax(a > pk * 10 ** (-40 / 20)))
    last = len(a) - 1 - int(np.argmax(a[::-1] > pk * 10 ** (-60 / 20)))
    m = int(0.005 * SR)
    start = on - m
    shift = start  # seconds of the original removed from the front (negative = zeros prepended)
    if start < 0:
        x = np.pad(x, ((0, 0), (-start, 0)))
        last += -start
        on += -start
        start = 0
    end = min(x.shape[1], last + m + 1)
    y = x[:, start:end].copy()
    f = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, m))
    y[:, :m] *= f
    y[:, -m:] *= f[::-1]
    return y, shift


def loudness_normalize(x):
    L = momentary_max(x)
    g = TARGET_LUFS_M - L
    tp = tpk(x) + g
    limited = False
    if tp > CEIL_DBTP:
        g -= tp - CEIL_DBTP
        limited = True
    return x * 10 ** (g / 20), round(g, 2), limited


def write(path, x):
    import soundfile as sf
    sf.write(str(path), x.T.astype(np.float32), SR, subtype="PCM_16")


def load_src(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(SR),
                          "-af", "aresample=resampler=soxr", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).astype(np.float64)


def typing_excerpt(x, t_start, target, min_gap=0.025):
    """Cut ~target s of typing: start on a keystroke, end in the quietest short gap within +0.5 s of target
    (dense typing never drops to silence, so 'quiet' is relative to the take's own 20th percentile)."""
    hop = int(0.005 * SR)
    nf = len(x) // hop
    e = 20 * np.log10(np.sqrt(np.mean(x[: nf * hop].reshape(nf, hop) ** 2, axis=1)) + 1e-9)
    e -= e.max()
    thr_on = np.percentile(e, 60)
    on = [i for i in range(1, nf) if e[i] > thr_on and e[i - 1] <= thr_on]
    s = next(i for i in on if i * hop / SR >= t_start)
    need = max(1, int(min_gap * SR / hop))
    lo = s + int(target * SR / hop)
    hi = min(nf - need, lo + int(0.5 * SR / hop))
    win = np.convolve(e, np.ones(need) / need, mode="valid")  # mean level of each candidate gap
    j = lo + int(np.argmin(win[lo:hi]))
    return x[max(0, s * hop - int(0.008 * SR)): (j + need // 2) * hop]


# ============================================================================================ catalogue
def catalogue(kdir, odir):
    K = lambda pack, f: (Path(kdir) / pack / "Audio" / f)  # noqa: E731
    O = lambda f: (Path(odir) / f)  # noqa: E731
    items = []

    def src(name, cat, path, pack, desc, author="Kenney (Kenney Vleugels, kenney.nl)", proc=None):
        items.append(dict(name=name, category=cat, kind="source", path=path, pack=pack, author=author, desc=desc,
                          proc=proc))

    def syn(name, cat, fn, desc):
        items.append(dict(name=name, category=cat, kind="synth", fn=fn, desc=desc))

    # ---- whooshes / swooshes / risers (synthesized: no good CC0 pack source)
    syn("whoosh_short_01", "whoosh_short", lambda: whoosh(0.30, 0.62, (500, 3200, 900), (2.0, 1.4, 2.0), pan_ft=(-0.5, 0.5),
        jet_mix=0.3, air=0.5, body=0.15, rt60=0.25, wet=0.08, seed=11),
        "Short pass-by whoosh, band 0.5-3.2 kHz sweep, left-to-right, jet-flanged; general transition")
    syn("whoosh_short_02", "whoosh_short", lambda: whoosh(0.26, 0.72, (900, 5500, 1500), (1.5, 1.0, 1.5), a_pow=2.6,
        d_pow=1.2, pan_ft=(0.6, -0.6), jet_mix=0.3, air=0.45, body=0.1, rt60=0.22, wet=0.07, seed=12),
        "Fast bright whip with a late snap (see sync_point_s), right-to-left; camera whip / zoom into grid")
    syn("whoosh_short_03", "whoosh_short", lambda: whoosh(0.30, 0.55, (300, 1800, 500), (2.0, 1.5, 2.0), pan_ft=(-0.3, 0.4),
        jet_mix=0.5, air=0.25, body=0.5, rt60=0.25, wet=0.08, seed=13),
        "Darker, heavier swish with low body; push / slide transitions")
    syn("whoosh_short_04", "whoosh_short", lambda: whoosh(0.28, 0.5, (1500, 7000, 2500), (1.2, 0.9, 1.3), a_pow=1.8,
        d_pow=1.8, pan_ft=(-0.2, 0.2), width=0.7, jet_mix=0.2, air=0.6, body=0.0, rt60=0.2, wet=0.06, seed=14),
        "Airy high flick, narrow band (slightly tonal); small element flying in")
    syn("whoosh_long_01", "whoosh_long", lambda: whoosh(0.68, 0.6, (250, 2600, 600), (2.2, 1.5, 2.2), pan_ft=(-0.7, 0.7),
        jet_mix=0.45, air=0.45, body=0.3, rt60=0.4, wet=0.12, seed=21),
        "Long pass-by whoosh, 0.25-2.6 kHz sweep with jet comb, left-to-right; scene change")
    syn("whoosh_long_02", "whoosh_long", lambda: whoosh(0.62, 0.7, (400, 4200, 1100), (2.0, 1.3, 2.0), a_pow=2.4,
        d_pow=1.4, pan_ft=(0.7, -0.7), jet_mix=0.3, air=0.7, body=0.2, rt60=0.35, wet=0.12, seed=22),
        "Long bright whoosh building to a late peak, right-to-left; zoom-through")
    syn("whoosh_long_03", "whoosh_long", lambda: whoosh(0.74, 0.5, (180, 1500, 350), (2.2, 1.6, 2.2), a_pow=1.8,
        d_pow=1.8, pan_ft=(-0.5, 0.5), jet_mix=0.6, air=0.3, body=0.6, rt60=0.45, wet=0.14, seed=23),
        "Deep slow pass-by with sub body; big camera move / section change")
    syn("swoosh_up_01", "swoosh_up", lambda: swoosh_up(0.40, 5000, 0.12, seed=31),
        "Card / sheet sliding up: rising band 0.3-5 kHz plus faint rising tone, stops at 0.32 s")
    syn("swoosh_up_02", "swoosh_up", lambda: swoosh_up(0.32, 7000, 0.08, seed=32, width=0.7),
        "Quicker, brighter slide-up for small cards")
    syn("swoosh_up_03", "swoosh_up", lambda: swoosh_up(0.50, 4000, 0.15, seed=33, settle=0.35),
        "Slower slide-up ending with a soft settle tick (card lands in place)")
    syn("riser_01", "riser", lambda: riser_noise(1.5, seed=41),
        "1.5 s noise riser 0.25-9 kHz with accelerating tremolo and a detuned two-octave tonal glide; hits at the end")
    syn("riser_02", "riser", lambda: riser_shepard(1.2, seed=42),
        "1.2 s Shepard-style tonal riser (endless-rise illusion) with air; tension before a reveal")
    syn("riser_03", "riser", lambda: riser_reverse(1.5, seed=43),
        "1.5 s reverse swell (reversed bright noise hit), ends abruptly; build into a big number or logo")
    # ---- burst
    syn("burst_01", "burst", lambda: burst(seed=51),
        "Tiles bursting out of a logo: soft thump, outward whoosh, 14 scattered pitch-up pops across the stereo field")
    syn("burst_02", "burst", lambda: burst(seed=52, n_pops=22, thump=0.0, whoosh_lvl=0.45, f_lo=1200, f_hi=3500,
        spread=0.09), "Light confetti burst: 22 small high pops spreading out, no low thump")
    syn("burst_03", "burst", lambda: burst(seed=53, n_pops=10, thump=0.5, whoosh_lvl=0.5, spread=0.06, blip=True),
        "Musical burst: 10 pentatonic marimba-like blips scattered out with whoosh and small thump")
    # ---- pop
    src("pop_01", "pop", K("interface-sounds", "drop_002.ogg"), "interface-sounds",
        "Round 'blop' with downward glide; tile appearing")
    src("pop_02", "pop", K("interface-sounds", "drop_004.ogg"), "interface-sounds",
        "Upward-gliding 'bloop'; element popping in")
    syn("pop_03", "pop", lambda: pop_bubble(320, 820, tau=0.035, seed=61),
        "Bubble pop (sine 320->820 Hz in 25 ms) with tiny click; tile appearing")
    syn("pop_04", "pop", lambda: pop_soft(620, seed=62), "Soft round pluck-pop; subtle UI element appearing")
    # ---- tick / tick_roll
    src("tick_01", "tick", K("interface-sounds", "tick_002.ogg"), "interface-sounds", "Short bright tick; one counter step")
    src("tick_02", "tick", K("interface-sounds", "tick_001.ogg"), "interface-sounds", "Short tick, slightly longer ring")
    syn("tick_03", "tick", lambda: (reverb(pan(tick_wood(2100, seed=71), 0.0), 0.15, 0.04, seed=71), {"sync_point_s": 0.0}),
        "Synth woodblock tick (2.1 kHz); one counter step, matches tick_roll_01/02")
    syn("tick_roll_01", "tick_roll", lambda: tick_roll(list(np.arange(12) * 0.033), 1.0, 1.25, seed=81),
        "Fast counter roll: 12 woodblock ticks at 30/s over 0.4 s, pitch rising 4 semitones")
    syn("tick_roll_02", "tick_roll", lambda: tick_roll(list(np.cumsum(np.r_[0, 0.022 * (1 + 1.6 * np.linspace(0, 1, 10) ** 2)])),
        1.0, 1.15, seed=82), "Decelerating counter roll (11 ticks, slowing down): number counting up and landing")
    items.append(dict(name="tick_roll_03", category="tick_roll", kind="derived", path=K("interface-sounds", "tick_002.ogg"),
                      pack="interface-sounds", author="Kenney (Kenney Vleugels, kenney.nl)",
                      desc="Fast roll built from Kenney tick_002: 14 ticks at 32/s (0.43 s), pitch rising 3 semitones"))
    # ---- click
    src("click_01", "click", K("interface-sounds", "click_001.ogg"), "interface-sounds", "Clean UI click; tap / press")
    src("click_02", "click", K("ui-audio", "click3.ogg"), "ui-audio", "Recorded mechanical click; mouse click")
    src("click_03", "click", K("ui-audio", "switch7.ogg"), "ui-audio", "Crisp switch click with short room tail; toggle / tap")
    src("click_04", "click", K("ui-audio", "mouseclick1.ogg"), "ui-audio", "Small high mouse click; cursor click")
    # ---- typing
    src("typing_seq_01", "typing", O("Human Typing/human_vel-003.wav"), "oga-kb1",
        "Keyboard typing burst (human, medium speed); typing in a search box", author=OGA_KB["author"],
        proc=lambda x: typing_excerpt(x, 0.3, 1.4))
    src("typing_seq_02", "typing", O("Human Typing/human_vel-006.wav"), "oga-kb1",
        "Keyboard typing burst (human, fast)", author=OGA_KB["author"], proc=lambda x: typing_excerpt(x, 0.5, 1.3))
    src("typing_seq_03", "typing", O("Human Typing/human_vel-009.wav"), "oga-kb1",
        "Keyboard typing burst (human, light)", author=OGA_KB["author"], proc=lambda x: typing_excerpt(x, 0.2, 1.1))
    for i, k in enumerate(("001", "008", "017", "026"), 1):
        src(f"typing_key_0{i}", "typing", O(f"Single Keys/keypress-{k}.wav"), "oga-kb1",
            f"Single keyboard keystroke (keypress-{k})", author=OGA_KB["author"])
    # ---- select
    src("select_01", "select", K("interface-sounds", "select_002.ogg"), "interface-sounds", "Soft short pluck; highlight / hover")
    src("select_02", "select", K("interface-sounds", "select_001.ogg"), "interface-sounds", "Brighter short pluck; selection")
    syn("select_03", "select", lambda: select_soft(seed=91), "Soft sine highlight (G6 + G5), gentle attack; item highlighted")
    # ---- check
    syn("check_01", "check", lambda: notify([1046.5, 1568.0], 0.06, "marimba", seed=101),
        "Two-note marimba up (C6->G6, 60 ms apart); check mark appears")
    syn("check_02", "check", lambda: check_ding(seed=102), "Bright FM bell ding (A6) with sparkle; success badge")
    src("check_03", "check", K("interface-sounds", "glass_002.ogg"), "interface-sounds", "Short glassy tink; small check / tick-off")
    # ---- strike
    syn("strike_01", "strike", lambda: strike(0.45, seed=111), "Marker line drawn left-to-right (0.45 s): grainy felt-tip friction + faint squeak")
    syn("strike_02", "strike", lambda: strike(0.30, seed=112, fcen=3800, rate=120, squeak=0.08),
        "Fast thin strike-through (0.3 s), brighter")
    syn("strike_03", "strike", lambda: strike(0.60, seed=113, fcen=2300, rate=70, squeak=0.16, pan_ft=(-0.7, 0.7)),
        "Slow thick marker stroke (0.6 s), lower and rougher")
    # ---- notify
    syn("notify_01", "notify", lambda: notify([784.0, 1174.7], 0.11, "marimba", seed=121),
        "Two-note marimba notification (G5->D6); notification banner dropping in")
    syn("notify_02", "notify", lambda: notify([1318.5, 1760.0], 0.14, "bell", seed=122, decay=0.35),
        "Glassy two-tone FM bell (E6->A6); message received")
    syn("notify_03", "notify", lambda: notify([1046.5, 1318.5, 1568.0], 0.07, "pluck", seed=123, decay=0.3),
        "Soft three-note pluck arpeggio (C6-E6-G6); new comment / alert")
    # ---- post
    syn("post_01", "post", lambda: post_swoosh_blip(seed=131), "Sent: short swoosh-up then a rising blip at 0.17 s; comment posted")
    syn("post_02", "post", lambda: post_bloop(seed=132), "Sent 'bloop': pitched glide 400->1600 Hz with air; message sent")
    syn("post_03", "post", lambda: post_away(seed=133), "Pop then whoosh flying off to the right; post published / sent away")
    # ---- impact_soft
    syn("impact_soft_01", "impact_soft", lambda: impact_soft(seed=141),
        "Soft cinematic hit: sub drop 115->45 Hz, felt transient, 1.1 s dark tail; big number lands")
    syn("impact_soft_02", "impact_soft", lambda: impact_soft(seed=142, f_start=140, f_end=55, tau=0.25, felt=0.7,
        sparkle=0.18, rt60=0.9), "Tighter thud with a little high sparkle in the tail; number / stat lands")
    src("impact_soft_03", "impact_soft", K("impact-sounds", "impactSoft_heavy_000.ogg"), "impact-sounds",
        "Recorded soft heavy thud (~100 Hz), dry; subtle landing")
    return items


# ============================================================================================ analysis / plots
def describe_metrics(x):
    """Objective shape numbers: centroid at start/peak/end of the 10 ms envelope, flatness, stereo correlation."""
    from scipy.signal import stft
    mono = x.mean(0)
    f, t, Z = stft(mono, SR, nperseg=1024, noverlap=768)
    P = np.abs(Z) ** 2
    e = P.sum(0)
    cen = (f[:, None] * P).sum(0) / (e + 1e-20)
    live = e > e.max() * 1e-3
    pk = int(np.argmax(e))
    idx = np.nonzero(live)[0]
    fl = np.exp(np.mean(np.log(P[:, pk] + 1e-20))) / (np.mean(P[:, pk]) + 1e-20)
    out = {"centroid_start_hz": int(cen[idx[0]]), "centroid_peak_hz": int(cen[pk]), "centroid_end_hz": int(cen[idx[-1]]),
           "envelope_peak_s": round(float(t[pk]), 3), "spectral_flatness_at_peak": round(float(fl), 3)}
    if x.shape[0] == 2:
        out["lr_correlation"] = round(float(np.corrcoef(x[0], x[1])[0, 1]), 3)
    return out


def spectro_png(x, path, title):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from scipy.signal import spectrogram
    mono = x.mean(0)
    n = len(mono)
    f, t, S = spectrogram(np.pad(mono, (0, max(0, 2048 - n))), SR, nperseg=1024, noverlap=1024 - 96)
    S = 10 * np.log10(S + 1e-16)
    fig, ax = plt.subplots(2, 1, figsize=(9, 5.2), sharex=True, gridspec_kw={"height_ratios": [1, 2.4]})
    tt = np.arange(n) / SR
    for c, col in zip(x, ("tab:blue", "tab:orange")):
        ax[0].plot(tt, c, lw=0.5, color=col, alpha=0.8)
    ax[0].set_ylim(-1, 1)
    ax[0].set_ylabel("L/R")
    ax[1].pcolormesh(t, f, S, shading="auto", cmap="magma", vmin=S.max() - 90, vmax=S.max())
    ax[1].set_yscale("symlog", linthresh=300)
    ax[1].set_ylim(40, 22000)
    ax[1].set_ylabel("Hz")
    ax[1].set_xlabel("s")
    ax[0].set_title(title, fontsize=8)
    plt.tight_layout()
    plt.savefig(path, dpi=90)
    plt.close(fig)


def contact_png(entries, sfx_dir, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import soundfile as sf
    from scipy.signal import spectrogram
    cols = 7
    rows = (len(entries) + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(cols * 2.6, rows * 1.9))
    axes = np.atleast_2d(axes)
    for k, e in enumerate(entries):
        a = axes[k // cols, k % cols]
        d, _ = sf.read(str(sfx_dir / e["file"]), always_2d=True)
        mono = d.mean(1)
        f, t, S = spectrogram(np.pad(mono, (0, max(0, 2048 - len(mono)))), SR, nperseg=512, noverlap=448)
        S = 10 * np.log10(S + 1e-16)
        a.pcolormesh(t, f, S, shading="auto", cmap="magma", vmin=S.max() - 80, vmax=S.max())
        a.set_yscale("symlog", linthresh=300)
        a.set_ylim(40, 22000)
        a.set_xticks([]); a.set_yticks([])
        tag = "syn" if e["synthesized"] else ("kenney" if "kenney" in e["source_url"] else "oga")
        a.set_title(f"{e['name']}  {e['duration_s']:.2f}s\n{e['category']} | {tag} | {e['lufs_momentary_max']} LUFS-M",
                    fontsize=6.5)
    for k in range(len(entries), rows * cols):
        axes[k // cols, k % cols].axis("off")
    plt.tight_layout()
    plt.savefig(path, dpi=85)
    plt.close(fig)


# ============================================================================================ main
def build(a):
    import soundfile as sf  # noqa: F401
    out = Path(a.out).resolve()
    spec_dir = out / "spectrograms"
    out.mkdir(parents=True, exist_ok=True)
    spec_dir.mkdir(exist_ok=True)
    items = catalogue(a.kenney, a.oga)
    if a.only:
        keep = set(a.only.split(","))
        items = [i for i in items if i["name"] in keep]
    old = {}
    jpath = out / "sfx.json"
    if a.only and jpath.exists():
        old = {e["name"]: e for e in json.loads(jpath.read_text(encoding="utf-8"))["sounds"]}
    entries = []
    for it in items:
        sync = 0.0
        if it["kind"] == "synth":
            x, meta = it["fn"]()
            sync = meta.get("sync_point_s", 0.0)
        elif it["kind"] == "derived":
            tk = load_src(it["path"])
            x, meta = tick_roll(list(np.arange(14) * 0.031), 1.0, 1.19, seed=83, src=tk)
            sync = meta["sync_point_s"]
        else:
            x = load_src(it["path"])
            if it.get("proc"):
                x = it["proc"](x)
            x = x[None, :]
        x, start = finish(np.asarray(x, dtype=np.float64))
        if it["kind"] != "source":
            sync = sync - start / SR
        else:
            sync = 0.0
        a_ = np.max(np.abs(x), axis=0)
        onset = int(np.argmax(a_ > a_.max() * 10 ** (-30 / 20))) / SR
        sync = max(sync, onset) if it["kind"] != "source" else onset
        x, gain, limited = loudness_normalize(x)
        fn = f"{it['name']}.wav"
        write(out / fn, x)
        m = describe_metrics(x)
        e = {"name": it["name"], "file": fn, "category": it["category"],
             "duration_s": round(x.shape[1] / SR, 3), "channels": int(x.shape[0]), "sample_rate": SR,
             "peak_dbfs": round(20 * np.log10(np.max(np.abs(x)) + 1e-12), 2), "true_peak_dbtp": round(tpk(x), 2),
             "lufs_integrated": lufs_int(x), "lufs_momentary_max": round(momentary_max(x), 2),
             "gain_applied_db": gain, "ceiling_limited": limited, "sync_point_s": round(sync, 3),
             "synthesized": it["kind"] == "synth", "description": it["desc"]}
        if it["kind"] == "synth":
            e.update({"source_url": "tools/sfx_build.py (this project)", "pack": None,
                      "license": "own work: synthesized by tools/sfx_build.py, no third-party audio",
                      "license_url": None, "author": "synthesized in free-avatar-test (numpy/scipy)",
                      "derived_from": None})
        else:
            pk = it["pack"]
            meta = OGA_KB if pk == "oga-kb1" else KENNEY[pk]
            rel = Path(it["path"]).relative_to(Path(a.oga if pk == "oga-kb1" else Path(a.kenney) / pk)).as_posix()
            e.update({"source_url": meta["url"], "pack": meta["pack"], "license": CC0, "license_url": CC0_URL,
                      "author": it["author"], "derived_from": rel})
            if it["kind"] == "derived":
                e["description"] += " (sequenced/re-pitched in tools/sfx_build.py)"
        e["analysis"] = m
        if it["kind"] == "synth":
            title = (f"{fn}  {e['duration_s']}s  peak {e['peak_dbfs']} dBFS  {e['lufs_momentary_max']} LUFS-M  "
                     f"sync {e['sync_point_s']}s\ncentroid {m['centroid_start_hz']}->{m['centroid_peak_hz']}->"
                     f"{m['centroid_end_hz']} Hz, flatness@peak {m['spectral_flatness_at_peak']}, "
                     f"L/R corr {m.get('lr_correlation')}")
            spectro_png(x, spec_dir / f"{it['name']}.png", title)
        entries.append(e)
        print(f"{fn:22s} {e['category']:12s} {e['duration_s']:.3f}s pk {e['peak_dbfs']:6.2f} "
              f"M {e['lufs_momentary_max']:6.2f} I {e['lufs_integrated']} sync {e['sync_point_s']} "
              f"{'LIM' if limited else ''} {m}", flush=True)
    if old:
        names = {e["name"] for e in entries}
        entries = [old[n] for n in old if n not in names] + entries
    order = ["whoosh_short", "whoosh_long", "swoosh_up", "riser", "burst", "pop", "tick", "tick_roll", "click",
             "typing", "select", "check", "strike", "notify", "post", "impact_soft"]
    entries.sort(key=lambda e: (order.index(e["category"]) if e["category"] in order else 99, e["name"]))
    doc = {"version": 1, "sample_rate": SR, "format": "WAV PCM 16-bit; sources mono, synthesized stereo",
           "normalization": {"method": "max momentary loudness (BS.1770 K-weighted, 400 ms window, 10 ms hop; "
                                       "files < 400 ms zero-padded) scaled to target, then gain reduced if true peak "
                                       "(4x oversampled) would exceed the ceiling; no limiter/compressor",
                             "target_lufs_momentary_max": TARGET_LUFS_M, "true_peak_ceiling_dbtp": CEIL_DBTP},
           "trim": "start 5 ms before first sample > -40 dB re peak (zero pre-roll added if needed), end 5 ms after "
                   "last sample > -60 dB re peak; 5 ms raised-cosine fade-in/out; 20 Hz zero-phase high-pass",
           "sync_point": "seconds from file start to the moment that should coincide with the visual event",
           "white_noise_reference_flatness": round(float(describe_metrics(np.vstack([white(SR // 2, rng_for(0))] * 2))
                                                         ["spectral_flatness_at_peak"]), 3),
           "sounds": entries}
    jpath.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    contact_png(entries, out, out / "contact.png")
    print(f"\n{len(entries)} sounds -> {jpath}")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--kenney", required=True)
    p.add_argument("--oga", required=True)
    p.add_argument("--out", default=str(ROOT / "tools" / "d2v_assets" / "sfx"))
    p.add_argument("--only", default=None)
    a = p.parse_args()
    if Path(sys.executable).resolve() != VENV_PY.resolve():
        if not VENV_PY.exists():
            sys.exit(f"music venv python not found: {VENV_PY}")
        sys.exit(subprocess.call([str(VENV_PY), "-I", str(Path(__file__).resolve()), *sys.argv[1:]]))
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    build(a)


if __name__ == "__main__":
    main()
