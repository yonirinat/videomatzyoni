  // ================= app-tile kit (tools/d2v_assets/kit/kit.js) =================
  // Appended to every scene's runtime by tools/d2v/d2v_build.py when plan.json has "kit"; KIT = plan.kit.
  // A scene puts <div id="@@-k" class="k-root"></div> in its markup and builds everything with K.*.
  // Every visual state is a function of the scene clock (seek-safe): tweens are fromTo/set, and continuous
  // moves (camera, counters, typing) are keyframe tracks evaluated from one tween's progress.
  // K.* also records sound cues (window.__kitSfx: scene, name, at) that tools/kit_sfx.py collects for the mix.
  const K = (function () {
    const C = KIT || {};
    const R = q("#" + SCENE + "-k");
    if (!R) return null;  // a scene without <div id="@@-k" class="k-root"> does not use the kit
    let uid = 0;
    const mk = (tag, cls, parent, html) => {
      const e = document.createElement(tag);
      e.id = SCENE + "-k" + (uid++);
      if (cls) e.className = cls;
      if (html != null) e.innerHTML = html;
      (parent || R).appendChild(e);
      return e;
    };
    const $ = (e) => "#" + e.id;
    const CUE = (name, at, gain = 1) => {
      if (at >= 0 && at < SLOT) (window.__kitSfx = window.__kitSfx || []).push({ scene: SCENE, name, at: Math.round(at * 1000) / 1000, gain });
    };
    const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
    const isLatin = (s) => /^[\x20-\x7E -ɏ]+$/.test(String(s));
    const txt = (s) => isLatin(s) ? `<span class="k-lat">${esc(s)}</span>` : `<span class="k-he">${esc(s)}</span>`;
    const CHECK = '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.2 4.2L19 7" fill="none" stroke="#111" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';

    // ---- keyframe tracks: keys [{t, v:{...}, ease}] -> apply(values) on every frame
    const lerpKeys = (keys) => {
      const ks = keys.slice().sort((a, b) => a.t - b.t);
      return (t) => {
        if (t <= ks[0].t) return ks[0].v;
        for (let i = 1; i < ks.length; i++) {
          const b = ks[i];
          if (t <= b.t) {
            const a = ks[i - 1], span = b.t - a.t;
            const p = span > 0 ? gsap.parseEase(b.ease || "power3.inOut")((t - a.t) / span) : 1;
            const o = {};
            for (const k in b.v) o[k] = a.v[k] + (b.v[k] - a.v[k]) * p;
            return o;
          }
        }
        return ks[ks.length - 1].v;
      };
    };
    const track = (keys, apply) => {
      const val = lerpKeys(keys), px = { t: 0 };
      apply(val(0), 0, val);
      tl.fromTo(px, { t: 0 }, { t: SLOT, duration: SLOT, ease: "none", onUpdate: () => apply(val(px.t), px.t, val) }, 0);
      return val;
    };

    // ---- icons: tile.icon = "assets/…" (img) | {glyph:"assets/…svg", bg:"css gradient"} | {text:"M", bg}
    const icon = (t, cls) => {
      const ic = t && t.icon;
      if (!ic) return `<div class="${cls}"><div class="k-badge" style="background:linear-gradient(135deg,#4B5563,#1F2937)"></div></div>`;
      if (typeof ic === "string") return `<div class="${cls}"><img class="k-icon" src="${ic}"></div>`;
      if (ic.glyph) return `<div class="${cls}"><div class="k-badge" style="background:${ic.bg || "linear-gradient(135deg,#6D7CFF,#B05BFF)"}">` +
        `<div class="k-glyph" style="-webkit-mask-image:url(${ic.glyph});mask-image:url(${ic.glyph})"></div></div></div>`;
      if (ic.mask) return `<div class="${cls}"><div class="k-glyph" style="background:${ic.bg};-webkit-mask-image:url(${ic.mask});mask-image:url(${ic.mask})"></div></div>`;
      return `<div class="${cls}"><div class="k-badge" style="background:${ic.bg || "#333"};font:800 56px KLatin,sans-serif;color:#fff">${esc(ic.text || "")}</div></div>`;
    };

    // ---- the wall of app tiles (world coordinates: grid centre = 0,0)
    const G = Object.assign({ cols: 5, tile: 236, gap: 20, radius: 34 }, C.grid || {});
    const TILES = C.tiles || [];
    const PITCH = G.tile + G.gap, ROWS = Math.ceil(TILES.length / G.cols);
    const tpos = (i) => {
      const c = i % G.cols, r = Math.floor(i / G.cols), cc = RTL ? G.cols - 1 - c : c;
      return { x: (cc - (G.cols - 1) / 2) * PITCH, y: (r - (ROWS - 1) / 2) * PITCH };
    };
    const tix = (k) => {
      const i = typeof k === "number" ? k : TILES.findIndex((t) => t.id === k);
      if (i < 0 || i >= TILES.length) throw new Error(`K: no tile ${k} in plan.kit.tiles`);
      return i;
    };
    const tileOf = (k) => TILES[tix(k)];
    // a camera state {x,y,s}: "the world point x,y sits at the frame centre, scaled s"
    const camAt = (k, s, dy = 0) => { const p = tpos(tix(k)); return { x: p.x, y: p.y + dy, s }; };
    const OVERVIEW = Object.assign({ x: 0, y: 0, s: 1 }, C.overview || {});
    // where tile k (and its icon) lands on screen for camera v
    const screenOf = (k, v) => {
      const p = tpos(tix(k));
      const cx = W / 2 + (p.x - v.x) * v.s, cy = H / 2 + (p.y - v.y) * v.s, w = G.tile * v.s;
      return { cx, cy, w, h: w, icx: cx, icy: cy + (0.41 - 0.5) * G.tile * v.s, ics: v.s };
    };

    function grid(o = {}) {
      const layer = mk("div", "k-layer k-gridlayer"), world = mk("div", "k-world", layer);
      layer.setAttribute("data-layout-ignore", "");
      const els = TILES.map((t, i) => {
        const p = tpos(i), e = mk("div", "k-tile", world);
        Object.assign(e.style, { left: p.x - G.tile / 2 + "px", top: p.y - G.tile / 2 + "px", width: G.tile + "px", height: G.tile + "px" });
        e.innerHTML = icon(t, "k-tile-ic") + `<div class="k-tile-lb" data-layout-ignore>${txt(t.label || t.name)}</div><div class="k-tile-sel"></div><div class="k-tile-ck">${CHECK}</div>`;
        return e;
      });
      const dimEl = mk("div", "k-dim", layer);
      const g = { layer, world, els, dimEl };
      const setCam = (v) => { world.style.transform = `translate(${W / 2 - v.x * v.s}px,${H / 2 - v.y * v.s}px) scale(${v.s})`; };
      setCam(o.cam || OVERVIEW);
      // camera path: keys [{t, cam:{x,y,s}, ease}]; motion blur from the speed of the move
      g.camera = (keys, mblur = true) => {
        const ks = keys.map((k) => ({ t: k.t, v: { x: k.cam.x, y: k.cam.y, s: k.cam.s }, ease: k.ease }));
        g.cam = track(ks, (v, t, val) => {
          setCam(v);
          if (mblur) {
            const u = val(Math.max(0, t - 1 / 30));
            const sp = Math.hypot((v.x - u.x) * v.s, (v.y - u.y) * v.s) + Math.abs(v.s - u.s) * 400;
            world.style.filter = sp > 6 ? `blur(${Math.min(7, sp / 14).toFixed(2)}px)` : "none";
          }
        });
        for (let i = 1; i < ks.length; i++) {
          const d = ks[i].t - ks[i - 1].t, a = ks[i - 1].v, b = ks[i].v;
          if (d > 0.05 && (Math.hypot(a.x - b.x, a.y - b.y) > 60 || Math.abs(a.s - b.s) > 0.25)) CUE(d > 0.55 ? "whoosh_long" : "whoosh_short", ks[i - 1].t + 0.05);
        }
        return g.cam;
      };
      g.select = (k, at, sound = true) => {
        const s = els[tix(k)].querySelector(".k-tile-sel");
        tl.fromTo(s, { opacity: 0, scale: 1.12 }, { opacity: 1, scale: 1, duration: 0.22, ease: "power3.out" }, at);
        if (sound) CUE("select", at);
      };
      g.unselect = (k, at) => tl.to(els[tix(k)].querySelector(".k-tile-sel"), { opacity: 0, duration: 0.15 }, at);
      g.check = (k, at, sound = true) => {
        const c = els[tix(k)].querySelector(".k-tile-ck");
        if (at <= 0) { tl.set(c, { opacity: 1, scale: 1 }, 0); return; }
        tl.fromTo(c, { opacity: 0, scale: 0.3 }, { opacity: 1, duration: 0.12 }, at);
        tl.fromTo(c, { scale: 0.3 }, { scale: 1, duration: SD.pop, ease: SPRING.pop }, at);
        if (sound) CUE("check", at);
      };
      g.checked = (list) => list.forEach((k) => g.check(k, 0, false));
      // dim the wall behind text (to = 0..1)
      g.dim = (at, to = 1, d = 0.35, from = null) =>
        tl.fromTo(dimEl, { opacity: from == null ? 1 - to : from }, { opacity: to, duration: d, ease: "power2.inOut" }, at);
      g.fade = (sel, at, to, d = 0.25) => tl.to(sel, { opacity: to, duration: d, ease: "power2.inOut" }, at);
      // every tile but k fades (the push-in into one tile)
      g.isolate = (k, at, d = 0.3) => {
        const i = tix(k);
        tl.to(els.filter((_, j) => j !== i), { opacity: 0.0, duration: d, ease: "power2.in" }, at);
        tl.to(els[i].querySelector(".k-tile-lb"), { opacity: 0, duration: d * 0.6 }, at);
      };
      // opening burst: tiles fly out from the centre to their places, nearest first
      g.burst = (at, d = 0.75) => {
        els.forEach((e, i) => {
          const p = tpos(i), dist = Math.hypot(p.x, p.y), lag = Math.min(0.32, dist / 2600);
          tl.fromTo(e, { x: -p.x * 0.92, y: -p.y * 0.92, scale: 0.25, opacity: 0.55 },
            { x: 0, y: 0, scale: 1, opacity: 1, duration: d, ease: "expo.out" }, at + lag);
        });
        CUE("burst", at);
      };
      return g;
    }

    // ---- title card; o.from = {k, cam} matches the icon to where it sat in the pushed-in tile
    function title(o) {
      const t = o.tile != null ? tileOf(o.tile) : o;
      const L = mk("div", "k-layer k-title");
      const ghost = mk("div", "k-ghost k-lat", L, esc(o.n || ""));
      const num = mk("div", "k-tnum k-lat", L, esc(o.n || ""));
      const ic = mk("div", "k-tic", L, icon(t, "k-ticw").replace('class="k-ticw"', 'style="width:100%;height:100%"'));
      const name = mk("div", "k-tname", L, txt(o.name || t.name));
      const sub = mk("div", "k-tsub", L, o.sub || t.sub ? txt(o.sub || t.sub) : "");
      const at = o.at;
      const cd = (st, d) => (o.until != null ? Math.max(0.06, Math.min(d, o.until - st - 0.02)) : d);
      const bIn = (el, st, d, b) => { tl.fromTo(el, { opacity: 0, filter: `blur(${b}px)` }, { opacity: 1, filter: "blur(0px)", duration: cd(st, d), ease: "power3.out" }, st); };
      tl.set(L, { opacity: 1 }, at);
      if (o.from) {
        const s = screenOf(o.from.k, o.from.cam), k = (100 * s.ics) / 150;
        tl.fromTo(ic, { x: s.icx - W / 2, y: s.icy - 356, scale: k }, { x: 0, y: 0, scale: 1, duration: 0.42, ease: "expo.out" }, at);
      } else pop(ic, at, 0.6);
      bIn(name, at + 0.06, 0.3, 14);
      tl.fromTo(name, { scale: 1.08 }, { scale: 1, duration: cd(at + 0.06, 0.45), ease: "expo.out" }, at + 0.06);
      bIn(num, at + 0.1, 0.25, 8);
      bIn(sub, at + 0.2, 0.25, 8);
      tl.fromTo(ghost, { opacity: 0, scale: 1.15 }, { opacity: 1, scale: 1, duration: cd(at, 0.9), ease: "power2.out" }, at);
      CUE("whoosh_short", at);
      const T = { layer: L, icon: ic, name, num, sub, ghost };
      // -> header pill: the card leaves upward and shrinks while the pill appears
      T.toPill = (pill, at2) => {
        tl.to([num, sub, ghost], { opacity: 0, filter: "blur(8px)", duration: 0.16, ease: "power2.in" }, at2);
        tl.to(ic, { x: -110, y: 70 - 356, scale: 38 / 150, duration: 0.42, ease: "expo.inOut" }, at2);
        tl.to(name, { y: 70 - 470 - 26, scale: 0.29, duration: 0.42, ease: "expo.inOut" }, at2);
        tl.to([ic, name], { opacity: 0, duration: 0.1 }, at2 + 0.36);
        tl.set(L, { opacity: 0 }, at2 + 0.46);
        if (pill) tl.fromTo(pill, { opacity: 0 }, { opacity: 1, duration: 0.12 }, at2 + 0.34);
      };
      T.out = (at2) => { tl.to(L, { opacity: 0, filter: "blur(10px)", duration: 0.2, ease: "power2.in" }, at2); };
      return T;
    }

    // ---- header pill "01 · Name"
    function pill(parent, o) {
      const t = o.tile != null ? tileOf(o.tile) : o;
      return mk("div", "k-hpill", parent,
        icon(t, "k-hic") + (o.n ? `<span class="k-hnum k-lat">${esc(o.n)}</span>` : "") + `<span class="k-hname">${txt(o.name || t.name)}</span>`);
    }

    // ---- themed panel that slides up from the bottom; returns {layer, body, pill}
    function panel(o) {
      const L = mk("div", "k-layer k-panel k-th-" + (o.theme || "dark"));
      (o.glows || []).forEach((gl) => {
        const e = mk("div", "k-glow", L);
        Object.assign(e.style, { left: gl[0] + "px", top: gl[1] + "px", width: gl[2] + "px", height: gl[2] + "px", background: gl[3] });
      });
      const body = mk("div", "k-layer", L);
      const P = { layer: L, body };
      if (o.pill !== false) P.pill = pill(L, o);
      tl.set(L, { opacity: 1 }, o.at);
      tl.fromTo(L, { yPercent: 100, borderRadius: 56 }, { yPercent: 0, borderRadius: 0, duration: 0.55, ease: "expo.out" }, o.at);
      CUE("swoosh_up", o.at);
      // back into tile k of grid g (whose camera sits at cam after the move)
      P.shrinkTo = (g, k, at, cam, d = 0.42) => {
        const s = screenOf(k, cam), sc = s.h / H, side = (W - H) / 2;
        tl.set(g.layer, { opacity: 1 }, at);
        tl.fromTo(L, { x: 0, y: 0, scale: 1, clipPath: `inset(0px 0px 0px 0px round 0px)` },
          { x: s.cx - W / 2, y: s.cy - H / 2, scale: sc, clipPath: `inset(0px ${side}px 0px ${side}px round ${G.radius / sc}px)`,
            duration: d, ease: "power3.inOut" }, at);
        tl.to(L, { opacity: 0, duration: 0.14, ease: "power1.in" }, at + d - 0.04);
        tl.set(L, { display: "none" }, at + d + 0.12);  // gone, not just transparent (the layout check reads its text)
        CUE("whoosh_short", at);
      };
      P.out = (at, d = 0.2) => tl.to(L, { opacity: 0, duration: d }, at);
      return P;
    }

    // ---- a window (screenshot / video / html) inside a panel
    function win(parent, o) {
      const e = mk("div", "k-win" + (o.dark ? " k-dark" : ""), parent);
      Object.assign(e.style, { left: o.x + "px", top: o.y + "px", width: o.w + "px", height: o.h + "px" });
      if (o.radius != null) e.style.borderRadius = o.radius + "px";
      if (o.img) {
        const im = mk("img", "", e);
        im.src = o.img;
        if (o.fit) Object.assign(im.style, { width: "100%", height: "100%", objectFit: o.fit, objectPosition: o.pos || "top" });
        e.img = im;
      }
      if (o.html) e.insertAdjacentHTML("beforeend", o.html);
      if (o.at != null) arrive(e, o.at, o.from || { y: 70, scale: 0.96 });
      // slow scroll of a tall screenshot: y from 0 to -dy over [t0, t1]
      e.scroll = (t0, t1, dy, ease = "power1.inOut") => tl.fromTo(e.img, { y: 0 }, { y: -dy, duration: t1 - t0, ease }, t0);
      return e;
    }

    // ---- typing: text appears character by character into el (seek-safe), caret after it
    function type(el, text, at, cps = 16, sound = true) {
      const chars = Array.from(text), d = chars.length / cps, px = { n: 0 };
      const caret = '<span class="k-caret"></span>';
      el.innerHTML = caret;
      tl.fromTo(px, { n: 0 }, { n: chars.length, duration: d, ease: "none",
        onUpdate: () => { el.innerHTML = esc(chars.slice(0, Math.round(px.n)).join("")) + caret; } }, at);
      if (sound) CUE("typing", at, Math.min(1, d / 1.5));
      return at + d;
    }

    // ---- kinetic lines over the wall: [{text, at, size, red, slam}]
    function lines(arr, o = {}) {
      const box = mk("div", "k-lines", o.parent || R);
      if (o.top != null) Object.assign(box.style, { justifyContent: "flex-start", paddingTop: o.top + "px" });
      return arr.map((l) => {
        const e = mk("div", "k-line" + (l.red ? " k-red" : ""), box, txt(l.text).replace(/class="k-(he|lat)"/, ""));
        e.style.fontSize = (l.size || 84) + "px";
        if (l.slam) { slam(e, l.at, 1.35); CUE("impact_soft", l.at, 0.7); }
        else {
          tl.fromTo(e, { opacity: 0, filter: "blur(14px)", y: 16 }, { opacity: 1, filter: "blur(0px)", y: 0, duration: 0.3, ease: "power3.out" }, l.at);
          tl.set(e, { filter: "none" }, l.at + 0.31);
        }
        return e;
      });
    }
    const blurOut = (els, at, d = 0.22) =>
      tl.to(els, { opacity: 0, filter: "blur(14px)", duration: d, ease: "power2.in" }, at);

    // ---- giant number that ticks up (18, +13, 80)
    function big(o) {
      const e = mk("div", "k-big", o.parent || R);
      Object.assign(e.style, { fontSize: (o.size || 380) + "px", top: (o.y != null ? o.y : 180) + "px" });
      const pre = o.prefix || "", suf = o.suffix || "";
      if (o.to == null) {
        e.textContent = pre + (o.text || "") + suf;
        blurIn(e, o.at, 0.3, 16);
        tl.fromTo(e, { scale: 1.12 }, { scale: 1, duration: 0.5, ease: "expo.out" }, o.at);
        CUE("impact_soft", o.at);
        return e;
      }
      const px = { v: o.from || 0 }, d = Math.max(0.4, (o.end || o.at + 1) - o.at);
      e.textContent = pre + Math.round(px.v) + suf;
      tl.fromTo(e, { opacity: 0 }, { opacity: 1, duration: 0.12 }, o.at);
      tl.fromTo(px, { v: o.from || 0 }, { v: o.to, duration: d, ease: "power2.out",
        onUpdate: () => { e.textContent = pre + Math.round(px.v).toLocaleString("en-US") + suf; } }, o.at);
      tl.fromTo(e, { scale: 1.06 }, { scale: 1, duration: SD.price, ease: SPRING.price }, o.at + d);
      CUE("tick_roll", o.at, 0.8);
      CUE("impact_soft", o.at + d, 0.6);
      return e;
    }

    // ---- statement with a red strike drawn over the icon
    const CODE_SVG = '<svg viewBox="0 0 250 180"><g fill="none" stroke="#F2F0E8" stroke-width="15" stroke-linecap="round" stroke-linejoin="round">' +
      '<path d="M70 40 L20 90 L70 140"/><path d="M180 40 L230 90 L180 140"/><path d="M145 22 L105 158"/></g></svg>';
    function statement(o) {
      const box = mk("div", "k-stmt", o.parent || R);
      const ic = mk("div", "k-stmt-ic", box, o.svg || CODE_SVG);
      const words = String(o.text).split(" "), red = new Set(o.red || []);
      const tx = mk("div", "k-stmt-tx", box, words.map((w) => red.has(w) ? `<span style="color:var(--k-red)">${esc(w)}</span>` : esc(w)).join(" "));
      blurIn(ic, o.at, 0.3, 12);
      tl.fromTo(ic, { scale: 1.15 }, { scale: 1, duration: 0.5, ease: "expo.out" }, o.at);
      blurIn(tx, o.at + 0.12, 0.3, 12);
      if (o.strikeAt != null) {
        const s = mk("div", "", ic, '<svg viewBox="0 0 250 180" style="position:absolute;inset:0;width:100%;height:100%;overflow:visible">' +
          '<path d="M6 168 L244 12" fill="none" stroke="#D44542" stroke-width="17" stroke-linecap="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1"/></svg>');
        tl.fromTo(s.querySelector("path"), { attr: { "stroke-dashoffset": 1 } }, { attr: { "stroke-dashoffset": 0 }, duration: 0.28, ease: "power2.inOut" }, o.strikeAt);
        tl.fromTo(ic, { rotate: 0 }, { rotate: -4, duration: 0.3, ease: "power2.out" }, o.strikeAt);
        CUE("strike", o.strikeAt);
      }
      return { box, ic, tx };
    }

    // ---- 3D sweep across tilted screens: imgs [{src, w, h}], camera pans along x over [at, at+d]
    function sweep(o) {
      const L = mk("div", "k-layer", o.parent || R);
      const st = mk("div", "k-stage3d", L), row = mk("div", "k-row3d", st);
      const gap = o.gap || 60;
      let x = 0;
      const cards = o.imgs.map((im) => {
        const c = mk("div", "k-card3d", row, `<img src="${im.src}">`);
        Object.assign(c.style, { width: im.w + "px", height: im.h + "px", left: x + "px", top: -im.h / 2 + "px" });
        x += im.w + gap;
        return c;
      });
      const total = x - gap;
      const ry = o.rotateY != null ? o.rotateY : -24, rx = o.rotateX != null ? o.rotateX : 10;
      const from = RTL ? -total + (o.lead || 380) : -(o.lead || 380), to = RTL ? -(o.lead || 380) : -total + (o.lead || 380);
      tl.set(row, { rotateY: ry, rotateX: rx, z: -260 }, 0);
      tl.fromTo(row, { x: from }, { x: to, duration: o.d, ease: o.ease || "power2.inOut" }, o.at);
      tl.fromTo(L, { opacity: 0 }, { opacity: 1, duration: 0.2 }, o.at);
      CUE("whoosh_long", o.at + 0.1);
      return { layer: L, row, cards };
    }

    // ---- CTA: comments sheet, typing the keyword, posting, then a notification drops in
    function comments(o) {
      const L = mk("div", "k-layer", o.parent || R);
      if (o.backdrop !== false) L.style.background = "radial-gradient(900px 700px at 50% 0%,#17181C,#09090A 70%)";
      const sh = mk("div", "k-sheet", L, `<div class="k-sheet-grab"></div><div class="k-sheet-h">${esc(o.title || "תגובות")}</div>`);
      const rows = [];
      for (let i = 0; i < (o.rows != null ? o.rows : 3); i++) {
        const r = mk("div", "k-crow", sh, `<div class="k-cav"></div><div class="k-cbars"><div class="k-cbar" style="width:${28 + (i * 17) % 30}%"></div><div class="k-cbar" style="width:${62 + (i * 23) % 30}%;opacity:.7"></div></div>`);
        r.style.top = 100 + i * 104 + "px";
        rows.push(r);
      }
      const inp = mk("div", "k-input", sh, `<div class="k-cav" style="width:58px;height:58px;background:linear-gradient(135deg,#F2B544,#E8414B)"></div><div class="k-input-tx"></div>` +
        `<div class="k-send"><svg viewBox="0 0 24 24"><path d="M3 11.5L21 3l-6.5 18-3-7.5z" fill="#fff"/></svg></div>`);
      const it = inp.querySelector(".k-input-tx"), send = inp.querySelector(".k-send");
      tl.set(L, { opacity: 1 }, o.at);
      tl.fromTo(sh, { y: 700 }, { y: 0, duration: 0.55, ease: "expo.out" }, o.at);
      CUE("swoosh_up", o.at);
      const typed = type(it, o.word, o.typeAt, o.cps || 9);
      tl.to(send, { opacity: 1, duration: 0.12 }, typed);
      if (o.postAt != null) {
        // the typed comment becomes the first row
        const mine = mk("div", "k-crow", sh, `<div class="k-cav" style="background:linear-gradient(135deg,#F2B544,#E8414B)"></div>` +
          `<div style="flex:1"><div style="display:flex;align-items:center;gap:14px;font-size:26px;color:#8E8E94;margin-bottom:4px"><div class="k-cbar" style="width:130px;height:14px"></div>עכשיו</div>` +
          `<div style="font-size:40px;font-weight:700;color:#F4F4F2">${esc(o.word)}</div></div>` +
          `<svg viewBox="0 0 24 24" width="36" height="36"><path d="M12 20.5s-7.5-4.6-7.5-10.2A4.3 4.3 0 0 1 12 7.6a4.3 4.3 0 0 1 7.5 2.7c0 5.6-7.5 10.2-7.5 10.2z" fill="none" stroke="#8E8E94" stroke-width="2"/></svg>`);
        mine.style.top = "100px";
        tl.fromTo(mine, { opacity: 0, y: 40 }, { opacity: 1, y: 0, duration: 0.35, ease: "expo.out" }, o.postAt);
        if (rows.length) tl.to(rows, { y: 104, duration: 0.35, ease: "expo.out" }, o.postAt);
        tl.set(it, { opacity: 0 }, o.postAt);
        CUE("post", o.postAt);
      }
      let notif = null;
      if (o.notify) {
        const n = o.notify;
        notif = mk("div", "k-notif", L, `<div class="k-notif-ic">${n.icon ? `<img src="${n.icon}" style="width:100%;height:100%;object-fit:cover">` : ""}</div>` +
          `<div><div class="k-notif-t">${esc(n.title)}</div><div class="k-notif-b">${esc(n.body)}</div></div>`);
        tl.fromTo(notif, { opacity: 0, y: -170 }, { opacity: 1, y: 0, duration: 0.5, ease: "expo.out" }, n.at);
        CUE("notify", n.at);
      }
      return { layer: L, sheet: sh, input: it, notif };
    }

    // ---- red-on-white label pill (in-frame, for a demo window; the voice captions live on the seam)
    function label(o) {
      const e = mk("div", "", o.parent || R, `<span class="k-pill${o.dark ? " k-pill-dark" : ""}">${esc(o.text)}</span>`);
      Object.assign(e.style, { position: "absolute", left: "0", right: "0", top: o.y + "px", textAlign: "center" });
      const p = e.firstChild;
      tl.fromTo(p, { clipPath: WIPE, opacity: 1 }, { clipPath: SHOW, duration: 0.32, ease: "power2.out" }, o.at);
      if (o.out != null) tl.to(e, { opacity: 0, duration: 0.15 }, o.out);
      return e;
    }

    // ---- gold marker sweep under a title
    const highlight = (el, at, d = 0.4) => {
      tl.fromTo(el, { backgroundSize: "0% 100%" }, { backgroundSize: "100% 100%", duration: d, ease: "power2.inOut" }, at);
      CUE("strike", at, 0.5);
    };

    // ---- one tool/project on the wall, the reference's core loop:
    // [pan from the previous tile] -> select -> push in -> title card -> header pill + panel (the scene fills
    // S.P.body) -> the panel shrinks back into its tile -> check badge.
    // o: {k, n, tc (title on screen), pillAt, ret (return starts), startOn (the previous scene already panned to k),
    //     done [checked tiles], theme, glows, selAt, drift, next (tile to pan to after the check) | endCam}
    // Scenes meet on matched states: a scene with next:"x" ends on camAt("x", MID); the next one starts with startOn.
    function segment(g, o) {
      const MID = o.mid || 1.55, PUSH = o.push || 2.7, k = o.k;
      o = Object.assign({}, o, { pillAt: Math.max(o.pillAt, o.tc + (o.hold || 0.8)) });
      const start = o.startOn ? camAt(k, MID) : (o.startCam || OVERVIEW);
      g.checked(o.done || []);
      const pushAt = Math.max(0.05, o.tc - 0.55);
      const keys = [{ t: 0, cam: start }];
      const pre = o.drift ? { x: start.x, y: start.y, s: start.s * o.drift } : start;
      keys.push({ t: pushAt, cam: pre, ease: "power1.inOut" });
      keys.push({ t: o.tc, cam: camAt(k, PUSH), ease: "power3.in" });
      keys.push({ t: o.ret - 0.02, cam: camAt(k, PUSH) });
      keys.push({ t: o.ret, cam: camAt(k, MID), ease: "none" });
      const after = o.next != null ? camAt(o.next, MID) : o.endCam;
      if (after) {
        keys.push({ t: o.ret + 0.5, cam: camAt(k, MID) });
        keys.push({ t: Math.min(SLOT, o.ret + (o.next != null ? 0.95 : 1.15)), cam: after, ease: "power3.inOut" });
      }
      g.camera(keys);
      g.select(k, o.selAt != null ? o.selAt : Math.max(0.02, pushAt - 0.2), o.selSound !== false);
      g.isolate(k, o.tc - 0.3, 0.25);
      tl.set(g.layer, { opacity: 0 }, o.tc);
      const T = title({ n: o.n, tile: k, at: o.tc, until: o.pillAt, from: { k, cam: camAt(k, PUSH) }, name: o.name, sub: o.sub });
      const P = panel({ theme: o.theme, glows: o.glows, at: o.pillAt, n: o.n, tile: k, name: o.name });
      T.toPill(P.pill, o.pillAt);
      // the wall is whole again under the shrinking panel
      tl.set(g.els, { opacity: 1 }, o.ret - 0.03);
      tl.set(g.els[tix(k)].querySelector(".k-tile-lb"), { opacity: 1 }, o.ret - 0.03);
      P.shrinkTo(g, k, o.ret, camAt(k, MID));
      g.check(k, o.ret + 0.4);
      g.unselect(k, o.ret + 0.55);
      return { T, P, MID, PUSH, pushAt, pillAt: o.pillAt };
    }

    return { C, R, mk, $, CUE, txt, esc, track, lerpKeys, grid, title, pill, panel, win, type, lines, blurOut, big,
             statement, sweep, comments, label, highlight, icon, tileOf, tix, tpos, camAt, screenOf, segment, OVERVIEW, G };
  })();
