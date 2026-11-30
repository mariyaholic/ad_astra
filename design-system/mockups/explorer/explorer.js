/* Stereographic sky map in ICRS with east to the left. */
'use strict';
(() => {
  const D = Math.PI / 180;
  const $ = (s, r = document) => r.querySelector(s);
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

  const cv = $('#sky');
  const ctx = cv.getContext('2d');
  let W = 0, H = 0, DPR = 1;
  const HOME = { ra: 75 * D, dec: 18 * D, fov: 150 * D };
  const view = { ...HOME };
  const MIN_FOV = 0.25 / 60 * D, MAX_FOV = 200 * D;

  let SKY, dirty = true, frameId = null, hover = null, selected = null, anim = null, tour = null;
  let shownTargets = [], drawOrder = [];
  const fields = {}, images = {};
  // [on, label, group, swatch class, swatch colour]
  const layers = {
    mw: [true, 'Milky Way · Gaia counts', 'Sky', 'soft', 'linear-gradient(90deg,rgba(200,205,225,.15),rgba(214,220,240,.55))'],
    stars: [true, 'Bright stars · BSC5', 'Sky', 'soft', 'radial-gradient(circle,#fff 30%,transparent 35%) 0 0/8px 8px'],
    consts: [true, 'Constellation names', 'Sky', '', 'transparent'],
    lines: [true, 'Constellation lines · BSC5', 'Sky', '', 'rgba(186,200,224,.45)'],
    grid: [true, 'RA / Dec grid', 'Sky', '', 'rgba(150,170,210,.5)'],
    ref: [true, 'Ecliptic · galactic plane', 'Sky', 'dash', 'rgba(214,160,102,.8)'],
    patches: [true, 'Query footprints', 'Project', 'multi', ''],
    image: [true, 'Survey images', 'Project', 'soft', 'linear-gradient(135deg,#1b2a4a,#6c5a3a)'],
    gaia: [true, 'Gaia DR3 sources', 'Project', '', 'var(--svc-gaia)'],
  };
  const on = k => layers[k][0];
  const targetGroups = [
    ['leads', 'Active Unverified leads'], ['T2', 'T2 · pixel-vetting eligibility'],
    ['T1', 'T1 · follow-up gates'], ['T0', 'T0 · screening'],
    ['known', 'Known objects & reference fields'], ['tested', 'Earlier tests & null results'],
    ['other', 'Other targets'],
  ];
  const shownGroups = new Set(['leads', 'known']);
  const targetShown = t => selected === t || shownGroups.has(t.map_group);

  function orderMarkers() {
    const priority = t => Number(t === selected || t === hover || t.map_group === 'leads');
    drawOrder = shownTargets.slice().sort((a, b) => priority(b) - priority(a));
  }

  function updateTargetFilters() {
    hover = null; $('#tip').hidden = true;
    for (const target of shownTargets) {
      if (!targetShown(target)) target.screen = target._img = null;
    }
    shownTargets = SKY.targets.filter(targetShown);
    const ids = new Set(shownTargets.map(t => t.id));
    const groups = new Set(shownTargets.map(t => t.map_group));
    orderMarkers();
    $('#visible-count').textContent = `${shownTargets.length} / ${SKY.targets.length}`;
    for (const [group] of targetGroups) {
      const input = document.querySelector(`[data-target-group="${group}"]`);
      if (input) input.checked = shownGroups.has(group);
    }
    document.querySelectorAll('.rail button.t[data-id]').forEach(b => {
      b.hidden = !ids.has(b.dataset.id);
      if (b.dataset.id === selected?.id) b.setAttribute('aria-current', 'true');
      else b.removeAttribute('aria-current');
    });
    document.querySelectorAll('.rail h2[data-group]').forEach(h => {
      h.hidden = !groups.has(h.dataset.group);
    });
    $('#rail-empty').hidden = shownTargets.length !== 0;
    invalidate();
  }

  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const SVC_COL = {}, STATUS_COL = {}, fonts = {};

  // ------------------------------------------------------------ vectors & projection
  function vec(ra, dec, out = [0, 0, 0]) {
    const c = Math.cos(dec);
    out[0] = c * Math.cos(ra);
    out[1] = c * Math.sin(ra);
    out[2] = Math.sin(dec);
    return out;
  }
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const radec = p => [Math.atan2(p[1], p[0]) < 0 ? Math.atan2(p[1], p[0]) + 2 * Math.PI : Math.atan2(p[1], p[0]), Math.asin(Math.max(-1, Math.min(1, p[2])))];
  let C, E, N, scale, cosLimit, nearby;
  function setup() {
    C = vec(view.ra, view.dec);
    E = [-Math.sin(view.ra), Math.cos(view.ra), 0];
    N = [-Math.sin(view.dec) * Math.cos(view.ra), -Math.sin(view.dec) * Math.sin(view.ra), Math.cos(view.dec)];
    scale = (W / 2) / (2 * Math.tan(view.fov / 4));
    const diag = Math.hypot(W, H) / 2 / scale;          // stereographic radius of the corner
    cosLimit = Math.cos(Math.min(Math.PI * 0.92, 2 * Math.atan(diag / 2) + 2 * D));
    nearby = Math.cos(view.fov * 1.2);
  }
  const xy = [0, 0], xy2 = [0, 0];
  function projectXYZ(x, y, z, out) {
    const cc = x * C[0] + y * C[1] + z * C[2];
    if (cc < cosLimit) return null;
    const k = 2 / (1 + cc);
    out ??= [0, 0];
    out[0] = W / 2 - k * (x * E[0] + y * E[1] + z * E[2]) * scale;
    out[1] = H / 2 - k * (x * N[0] + y * N[1] + z * N[2]) * scale;
    return out;
  }
  const project = (p, out) => projectXYZ(p[0], p[1], p[2], out);
  function unproject(sx, sy) {
    const X = -(sx - W / 2) / scale, Y = -(sy - H / 2) / scale, rho = Math.hypot(X, Y);
    if (rho < 1e-12) return C.slice();
    const c = 2 * Math.atan(rho / 2), s = Math.sin(c) / rho, k = Math.cos(c);
    return [0, 1, 2].map(i => C[i] * k + (E[i] * X + N[i] * Y) * s);
  }
  // point offset from (ra,dec) by x east, y north (radians, gnomonic tangent plane)
  function offset(ra, dec, x, y) {
    const c = vec(ra, dec), e = [-Math.sin(ra), Math.cos(ra), 0], n = [-Math.sin(dec) * Math.cos(ra), -Math.sin(dec) * Math.sin(ra), Math.cos(dec)];
    const p = [0, 1, 2].map(i => c[i] + e[i] * x + n[i] * y), m = Math.hypot(...p);
    return p.map(v => v / m);
  }
  function keepUnder(p0, sx, sy) { // move the view so sky vector p0 sits under screen point (sx, sy)
    for (let i = 0; i < 3; i++) {
      setup();
      const [ra0, de0] = radec(p0), [ra1, de1] = radec(unproject(sx, sy));
      let dra = ra0 - ra1; if (dra > Math.PI) dra -= 2 * Math.PI; if (dra < -Math.PI) dra += 2 * Math.PI;
      view.ra = (view.ra + dra + 2 * Math.PI) % (2 * Math.PI);
      view.dec = Math.max(-89.9 * D, Math.min(89.9 * D, view.dec + (de0 - de1)));
    }
    setup();
  }

  // ------------------------------------------------------------ colour
  function kelvinRGB(T) { // blackbody approximation (Helland), good to a few per cent in hue
    const t = Math.max(1000, Math.min(40000, T)) / 100;
    let r = t <= 66 ? 255 : 329.698727446 * Math.pow(t - 60, -0.1332047592);
    let g = t <= 66 ? 99.4708025861 * Math.log(t) - 161.1195681661 : 288.1221695283 * Math.pow(t - 60, -0.0755148492);
    let b = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
    return [r, g, b].map(v => Math.max(0, Math.min(255, v)));
  }
  const teffFromBV = bv => 4600 * (1 / (0.92 * bv + 1.7) + 1 / (0.92 * bv + 0.62));           // Ballesteros 2012
  const teffFromBpRp = c => 5040 / (0.4929 + 0.5092 * c - 0.0353 * c * c);                     // Mucciarelli & Bellazzini 2020, dwarfs
  function starRGB(T, mix = 0.45) { const c = kelvinRGB(T); return c.map(v => Math.round(v * (1 - mix) + 255 * mix)); }
  const rgb = (c, a = 1) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;

  let glow, mwSprite;
  function sprite(inner, mid, outer, midpoint) {
    const canvas = h('canvas', { width: 64, height: 64 });
    const g = canvas.getContext('2d'), gr = g.createRadialGradient(32, 32, 0, 32, 32, 32);
    gr.addColorStop(0, inner);
    gr.addColorStop(midpoint, mid);
    gr.addColorStop(1, outer);
    g.fillStyle = gr;
    g.fillRect(0, 0, 64, 64);
    return canvas;
  }

  // ------------------------------------------------------------ formatting
  function hms(raDeg, prec = 1) {
    let h = ((raDeg % 360) + 360) % 360 / 15, hh = Math.floor(h), m = (h - hh) * 60, mm = Math.floor(m), s = (m - mm) * 60;
    if (+s.toFixed(prec) >= 60) { s = 0; mm += 1; } if (mm >= 60) { mm = 0; hh = (hh + 1) % 24; }
    return `${String(hh).padStart(2, '0')}ʰ${String(mm).padStart(2, '0')}ᵐ${s.toFixed(prec).padStart(prec ? prec + 3 : 2, '0')}ˢ`;
  }
  function dms(decDeg, prec = 0) {
    const sg = decDeg < 0 ? '−' : '+'; let d = Math.abs(decDeg), dd = Math.floor(d), m = (d - dd) * 60, mm = Math.floor(m), s = (m - mm) * 60;
    if (+s.toFixed(prec) >= 60) { s = 0; mm += 1; } if (mm >= 60) { mm = 0; dd += 1; }
    return `${sg}${String(dd).padStart(2, '0')}°${String(mm).padStart(2, '0')}′${s.toFixed(prec).padStart(prec ? prec + 3 : 2, '0')}″`;
  }
  function angle(deg) {
    if (deg >= 1) return `${+deg.toFixed(deg >= 10 ? 0 : 1)}°`;
    if (deg * 60 >= 1) return `${+(deg * 60).toFixed(deg * 60 >= 10 ? 0 : 1)}′`;
    return `${+(deg * 3600).toFixed(deg * 3600 >= 10 ? 0 : 1)}″`;
  }

  // ------------------------------------------------------------ canvas sizing & loop
  function resize() {
    const r = cv.getBoundingClientRect(); DPR = Math.min(2, window.devicePixelRatio || 1);
    W = r.width; H = r.height; cv.width = Math.round(W * DPR); cv.height = Math.round(H * DPR);
    invalidate();
  }
  function scheduleFrame() {
    if (SKY && !document.hidden && frameId === null) frameId = requestAnimationFrame(frame);
  }
  function invalidate() {
    dirty = true;
    scheduleFrame();
  }
  function frame(t) {
    frameId = null;
    if (anim) stepAnim(t);
    if (dirty) { dirty = false; draw(); }
    for (const fn of visibleRenditions.values()) fn(t);
    if (anim || visibleRenditions.size) scheduleFrame();
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      if (frameId !== null) cancelAnimationFrame(frameId);
      frameId = null;
    } else if (dirty || anim || visibleRenditions.size) {
      scheduleFrame();
    }
  });

  // ------------------------------------------------------------ drawing
  function polyline(pts, close = false) {
    let prevX, prevY, started = false;
    ctx.beginPath();
    for (const p of pts) {
      const s = project(p, xy);
      if (!s) { prevX = undefined; continue; }
      if (prevX === undefined || Math.abs(s[0] - prevX) > W * 0.6 || Math.abs(s[1] - prevY) > H * 0.6) ctx.moveTo(s[0], s[1]);
      else ctx.lineTo(s[0], s[1]);
      [prevX, prevY] = s;
      started = true;
    }
    if (close && started) ctx.closePath();
  }
  const fovDeg = () => view.fov / D;
  const smooth = (a, b, x) => { const t = Math.max(0, Math.min(1, (x - a) / (b - a))); return t * t * (3 - 2 * t); };

  function draw() {
    setup();
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const f = fovDeg();
    if (on('mw')) drawMW(f);
    if (on('grid')) drawGrid(f);
    if (on('ref')) drawRef();
    drawImages(f);
    if (on('lines')) drawConstLines(f);
    if (on('stars')) drawStars(f);
    if (on('gaia')) drawGaia(f);
    if (on('consts')) drawConsts(f);
    if (on('patches')) drawPatches();
    drawTargets();
    if (on('grid')) drawVernier();
    updateScale();
  }

  function drawVernier() {
    const edge = 0.5 / DPR;
    ctx.save();
    ctx.lineWidth = 1 / DPR;
    ctx.strokeStyle = 'rgba(232,188,114,.14)';
    ctx.strokeRect(edge, edge, W - 2 * edge, H - 2 * edge);
    ctx.strokeStyle = 'rgba(232,188,114,0.22)';
    ctx.beginPath();
    for (let tick = 24; tick < W; tick += 24) {
      const x = Math.round(tick * DPR) / DPR + edge;
      const length = tick % 120 === 0 ? 8 : 4;
      ctx.moveTo(x, edge); ctx.lineTo(x, edge + length);
      ctx.moveTo(x, H - edge); ctx.lineTo(x, H - edge - length);
    }
    ctx.stroke();
    ctx.restore();
  }

  function drawMW(f) {
    const a0 = smooth(3, 14, f);
    if (a0 <= 0 || !SKY.mw.length) return;
    const cell = 1.83 * D * scale * 1.9;
    ctx.globalCompositeOperation = 'lighter';
    const mw = SKY.mw;
    for (let i = 0; i < mw.length; i += 4) {
      const s = projectXYZ(mw[i], mw[i + 1], mw[i + 2], xy);
      if (!s) continue;
      if (s[0] < -cell || s[0] > W + cell || s[1] < -cell || s[1] > H + cell) continue;
      ctx.globalAlpha = a0 * mw[i + 3];
      ctx.drawImage(mwSprite, s[0] - cell, s[1] - cell, cell * 2, cell * 2);
    }
    ctx.globalAlpha = 1; ctx.globalCompositeOperation = 'source-over';
  }

  const decSteps = [30, 15, 10, 5, 2, 1, 30 / 60, 20 / 60, 10 / 60, 5 / 60, 2 / 60, 1 / 60, 30 / 3600, 10 / 3600];
  const raSteps = [30, 15, 7.5, 5, 2.5, 1.25, 0.5, 0.25, 0.125, 1 / 24, 1 / 48, 1 / 120, 1 / 240];
  const parallel = Array.from({ length: 161 }, () => [0, 0, 0]);
  const meridian = parallel.slice(0, 121);
  const gridStep = (f, steps) => steps.find(step => f / step >= 3.2) ?? steps.at(-1);
  function drawGrid(f) {
    const ds = gridStep(f, decSteps), rs = gridStep(f * Math.max(0.2, 1 / Math.max(0.05, Math.cos(view.dec))), raSteps);
    const wide = f > 40, span = f * 1.2;
    const dLo = wide ? -90 : Math.max(-90, view.dec / D - span), dHi = wide ? 90 : Math.min(90, view.dec / D + span);
    const raSpan = wide || Math.abs(view.dec / D) + span > 85 ? 180 : Math.min(180, span / Math.cos(view.dec));
    const r0 = view.ra / D - raSpan, r1 = view.ra / D + raSpan;
    ctx.lineWidth = 1; ctx.font = '11px ' + fonts.mono;
    ctx.strokeStyle = 'rgba(150,170,210,.16)'; ctx.fillStyle = 'rgba(170,185,215,.55)';
    const labDec = Math.max(dLo, Math.min(dHi, view.dec / D - f * 0.3));
    for (let d = Math.ceil(dLo / ds) * ds; d <= dHi + 1e-9; d += ds) {
      if (Math.abs(d) > 89.999) continue;
      for (let i = 0; i <= 160; i++) vec((r0 + (r1 - r0) * i / 160) * D, d * D, parallel[i]);
      ctx.strokeStyle = Math.abs(d) < 1e-9 ? 'rgba(150,170,210,.34)' : 'rgba(150,170,210,.16)';
      polyline(parallel); ctx.stroke();
      const s = project(vec((view.ra / D + f * 0.42 / Math.max(0.1, Math.cos(d * D))) * D, d * D));
      if (s && s[0] > 4 && s[1] > 12 && s[1] < H - 4) ctx.fillText(dms(d, 0).replace(/(′)00″$/, '$1').replace(/°00′$/, '°'), s[0] + 3, s[1] - 3);
    }
    ctx.strokeStyle = 'rgba(150,170,210,.16)';
    const rStart = Math.ceil(r0 / rs) * rs;
    for (let r = rStart; r <= r1 + 1e-9; r += rs) {
      for (let i = 0; i <= 120; i++) {
        const d = dLo + (dHi - dLo) * i / 120;
        vec(r * D, Math.max(-89.99, Math.min(89.99, d)) * D, meridian[i]);
      }
      polyline(meridian); ctx.stroke();
      const s = project(vec(r * D, labDec * D));
      if (s && s[0] > 4 && s[0] < W - 60) ctx.fillText(hms(r, 0).replace(/00ˢ$/, '').replace(/ʰ00ᵐ$/, 'ʰ'), s[0] + 3, s[1] + 13);
    }
  }

  const GAL = { ra: 192.85948 * D, dec: 27.12825 * D, l: 122.93192 * D };
  function galToVec(l, b) {
    const sd = Math.sin(GAL.dec) * Math.sin(b) + Math.cos(GAL.dec) * Math.cos(b) * Math.cos(GAL.l - l), dec = Math.asin(sd);
    const y = Math.cos(b) * Math.sin(GAL.l - l), x = Math.cos(GAL.dec) * Math.sin(b) - Math.sin(GAL.dec) * Math.cos(b) * Math.cos(GAL.l - l);
    return vec(GAL.ra + Math.atan2(y, x), dec);
  }
  const EPS = 23.4392911 * D;
  const eclToVec = lam => vec(Math.atan2(Math.sin(lam) * Math.cos(EPS), Math.cos(lam)), Math.asin(Math.sin(EPS) * Math.sin(lam)));
  let GAL_LINE, ECL_LINE;
  function drawRef() {
    ctx.lineWidth = 1.2; ctx.setLineDash([6, 5]);
    ctx.strokeStyle = 'rgba(214,160,102,.45)'; polyline(GAL_LINE); ctx.stroke();
    ctx.strokeStyle = 'rgba(120,170,230,.40)'; polyline(ECL_LINE); ctx.stroke();
    ctx.setLineDash([]);
    if (fovDeg() > 25) {
      ctx.font = 'italic 12px ' + fonts.serif;
      label(galToVec(0, 0), 'galactic centre', 'rgba(214,160,102,.8)');
      label(galToVec(Math.PI, 0), 'galactic anticentre', 'rgba(214,160,102,.8)');
      label(eclToVec(90 * D), 'ecliptic', 'rgba(120,170,230,.8)');
      label(eclToVec(270 * D), 'ecliptic', 'rgba(120,170,230,.8)');
    }
  }
  function label(p, text, col) { const s = project(p); if (!s) return; ctx.fillStyle = col; ctx.fillText(text, s[0] + 6, s[1] - 6); }

  function drawConstLines(f) {
    const alpha = 0.17 * smooth(5, 25, f);
    if (!alpha) return;
    const maxDistance = Math.max(W, H) * 0.75;
    ctx.lineWidth = 0.8;
    ctx.strokeStyle = `rgba(196,206,224,${alpha})`;
    ctx.beginPath();
    for (const [a, b] of SKY.const_lines || []) {
      const p = project(SKY.stars[a].v, xy), q = project(SKY.stars[b].v, xy2);
      if (p && q && Math.hypot(q[0] - p[0], q[1] - p[1]) < maxDistance) {
        ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]);
      }
    }
    ctx.stroke();
  }

  function drawStars(f) {
    const boost = Math.max(0.55, Math.min(2.4, Math.pow(60 / f, 0.45)));
    const vLim = f > 110 ? 5.2 : f > 60 ? 6.0 : 7;
    const labelV = f < 12 ? 5 : f < 40 ? 3.2 : f < 100 ? 2.0 : 1.2;
    ctx.font = '11px ' + fonts.sans;
    for (const s of SKY.stars) {
      if (s.V > vLim) continue;
      const p = project(s.v, xy); if (!p || p[0] < -8 || p[0] > W + 8 || p[1] < -8 || p[1] > H + 8) continue;
      const r = (0.45 + Math.max(0, 6.8 - s.V) * 0.36) * boost;
      if (s.V < 2.2) { ctx.globalAlpha = 0.5; ctx.drawImage(glow, p[0] - r * 3, p[1] - r * 3, r * 6, r * 6); ctx.globalAlpha = 1; }
      ctx.fillStyle = s.col; ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, 7); ctx.fill();
      if (s.label && s.V < labelV) { ctx.fillStyle = 'rgba(200,205,215,.55)'; ctx.fillText(s.label, p[0] + r + 3, p[1] + 3); }
    }
  }

  function drawConsts(f) {
    if (f < 14 || f > 170) return;
    const a = smooth(14, 30, f) * (1 - smooth(120, 170, f));
    ctx.font = `600 11px ${fonts.sans}`; ctx.fillStyle = `rgba(170,185,215,${0.38 * a})`; ctx.textAlign = 'center';
    for (const c of SKY.consts) { const p = project(c.v, xy); if (p) ctx.fillText(c.label, p[0], p[1]); }
    ctx.textAlign = 'left';
  }

  const targetVisibleAt = (t, f, fmax) => f < fmax && dot(t.v, C) > nearby;

  function surveyImage(t) {
    if (!images[t.id]) {
      const image = images[t.id] = new Image();
      image.onload = invalidate;
      image.src = t.image.file;
    }
    return images[t.id];
  }

  function drawImages(f) {
    if (!on('image')) return;
    for (const t of shownTargets) {
      t._img = null;
      if (!t.image || !targetVisibleAt(t, f, t.image.fov * 9)) continue;
      const a = 1 - smooth(t.image.fov * 3, t.image.fov * 9, f);
      if (a <= 0) continue;
      const im = surveyImage(t);
      if (!im.complete || !im.naturalWidth) continue;
      const c = project(t.v), n = project(vec(t.ra * D, (t.dec + 0.01) * D));
      if (!c || !n) continue;
      const ppd = Math.hypot(n[0] - c[0], n[1] - c[1]) / 0.01, S = t.image.fov * ppd;
      const rot = Math.atan2(n[0] - c[0], -(n[1] - c[1]));
      ctx.save(); ctx.translate(c[0], c[1]); ctx.rotate(rot); ctx.globalAlpha = a;
      ctx.drawImage(im, -S / 2, -S / 2, S, S);
      t._img = { c, rot, S };
      ctx.strokeStyle = 'rgba(232,228,220,.25)'; ctx.lineWidth = 1; ctx.strokeRect(-S / 2, -S / 2, S, S);
      if (S > 160) { ctx.fillStyle = 'rgba(232,228,220,.7)'; ctx.font = '11px ' + fonts.sans; ctx.fillText(t.image.short, -S / 2 + 4, S / 2 - 6); }
      ctx.restore();
    }
  }

  function drawGaia(f) {
    for (const t of shownTargets) {
      if (!t.field || !targetVisibleAt(t, f, Math.max(3, t.field.radius * 7))) continue;
      const fs = fields[t.id];
      if (!fs) { loadField(t); continue; }
      if (!fs.raw) continue;
      const a = 1 - smooth(t.field.radius * 3, t.field.radius * 7, f);
      const imgOn = on('image') && t.image && f < t.image.fov * 5;
      const gRef = Math.min(t.field.gmax + 1.5, 9 + Math.log2(Math.max(1, 30 / f)) * 1.6);
      for (let i = 0, j = 0; i < fs.n; i++, j += 3) {
        const p = projectXYZ(fs.v[j], fs.v[j + 1], fs.v[j + 2], xy);
        if (!p || p[0] < -5 || p[0] > W + 5 || p[1] < -5 || p[1] > H + 5) continue;
        const g = fs.g[i];
        const r = Math.max(0.35, (gRef - g) * 0.32 + 0.5);
        if (imgOn) {
          if (g > gRef - 2.5) continue;
          ctx.strokeStyle = `rgba(106,209,200,${0.42 * a})`; ctx.lineWidth = 0.8;
          ctx.beginPath(); ctx.arc(p[0], p[1], Math.max(3.5, r + 3), 0, 7); ctx.stroke();
        } else {
          ctx.globalAlpha = a * Math.min(1, Math.max(0.2, (gRef + 1 - g) / 3));
          ctx.fillStyle = fs.col[i]; ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, 7); ctx.fill();
          ctx.globalAlpha = 1;
        }
      }
      // proper motion of the target star: Gaia J2016.0 position vs the J2000.0 Sesame position
      if (t.central && f < 0.25) {
        const s0 = project(t.v), s1 = project(vec(t.central.ra2016 * D, t.central.dec2016 * D));
        if (s0 && s1 && Math.hypot(s1[0] - s0[0], s1[1] - s0[1]) > 6) {
          ctx.strokeStyle = 'rgba(255,207,122,.9)'; ctx.fillStyle = 'rgba(255,207,122,.9)'; ctx.lineWidth = 1.2;
          arrow(s0, s1);
          ctx.font = '11px ' + fonts.sans;
          ctx.fillText('J2000 → J2016 (proper motion)', s1[0] + 8, s1[1] + 4);
        }
      }
    }
  }
  function arrow(a, b) {
    const ang = Math.atan2(b[1] - a[1], b[0] - a[0]);
    ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(b[0], b[1]);
    ctx.lineTo(b[0] - 7 * Math.cos(ang - 0.4), b[1] - 7 * Math.sin(ang - 0.4));
    ctx.lineTo(b[0] - 7 * Math.cos(ang + 0.4), b[1] - 7 * Math.sin(ang + 0.4)); ctx.closePath(); ctx.fill();
  }

  function patchPath(p) {
    const pts = [];
    if (p.shape === 'circle') {
      const r = p.r * D;
      for (let i = 0; i <= 72; i++) { const a = i / 72 * 2 * Math.PI; pts.push(offset(p.ra * D, p.dec * D, Math.tan(r) * Math.sin(a), Math.tan(r) * Math.cos(a))); }
    } else {
      const w = Math.tan(p.w * D / 2), h = Math.tan(p.h * D / 2);
      const cs = [[-w, -h], [w, -h], [w, h], [-w, h], [-w, -h]];
      for (let k = 0; k < 4; k++) for (let i = 0; i < 8; i++) {
        const t = i / 8; pts.push(offset(p.ra * D, p.dec * D, cs[k][0] + (cs[k + 1][0] - cs[k][0]) * t, cs[k][1] + (cs[k + 1][1] - cs[k][1]) * t));
      }
      pts.push(pts[0]);
    }
    return pts;
  }
  function drawPatches() {
    ctx.font = '11px ' + fonts.sans;
    const placed = [];
    const place = (x, y, w) => { // nudge labels of coincident footprints apart
      for (let k = 0; k < 12; k++) {
        const yy = y + k * 14;
        if (!placed.some(r => Math.abs(r.y - yy) < 13 && x < r.x + r.w && x + w > r.x)) { placed.push({ x, y: yy, w }); return yy; }
      }
      return y;
    };
    for (const t of shownTargets) {
      if (dot(t.v, C) < nearby) continue;
      for (const p of t.patches) {
        const size = (p.r ? p.r * 2 : p.w) * D * scale;
        if (size < 5) continue;
        const col = SVC_COL[p.svc] || '#ccc', failed = !p.states.drive_only;
        ctx.strokeStyle = col; ctx.lineWidth = selected === t ? 1.6 : 1.1;
        ctx.setLineDash(failed ? [4, 4] : []);
        ctx.globalAlpha = Math.min(1, size / 30);
        polyline(p.path ??= patchPath(p), true);
        ctx.fillStyle = col; ctx.globalAlpha *= 0.06; ctx.fill(); ctx.globalAlpha = Math.min(1, size / 30); ctx.stroke();
        ctx.setLineDash([]);
        if (size > 90) {
          const top = project(offset(p.ra * D, p.dec * D, 0, Math.tan((p.r || p.h / 2) * D)));
          if (top) {
            const sv = SKY.services[p.svc] || p.svc, txt = `${sv} · ${p.what.replace(sv.replace(/^(NASA|ESA) /, '') + ' ', '')} · ${p.r ? 'r ' + angle(p.r) : angle(p.w) + ' □'}${failed ? ' · failed' : ''}`;
            const w = ctx.measureText(txt).width, x = top[0] - w / 2, y = place(x, top[1] - 5, w);
            ctx.fillStyle = col; ctx.shadowColor = 'rgba(0,0,0,.9)'; ctx.shadowBlur = 3; ctx.fillText(txt, x, y); ctx.shadowBlur = 0;
          }
        }
        ctx.globalAlpha = 1;
      }
    }
  }

  const markerArms = [[1, 0], [-1, 0], [0, 1], [0, -1]], solid = [], failedMarker = [3, 3];
  function drawTargets() {
    ctx.font = `600 12.5px ${fonts.sans}`;
    const labels = [];
    for (const t of drawOrder) {
      t.screen = null;
      const s = project(t.v, t.marker ??= [0, 0]); if (!s || s[0] < -20 || s[0] > W + 20 || s[1] < -20 || s[1] > H + 20) continue;
      t.screen = s;
      const col = STATUS_COL[t.status], hot = hover === t || selected === t;
      const R = hot ? 11 : 8.5;
      ctx.strokeStyle = col; ctx.lineWidth = hot ? 2 : 1.4;
      ctx.setLineDash(t.status === 'failed' ? failedMarker : solid);
      ctx.beginPath(); ctx.arc(s[0], s[1], R, 0, 7); ctx.stroke(); ctx.setLineDash(solid);
      ctx.beginPath();
      for (const [dx, dy] of markerArms) { ctx.moveTo(s[0] + dx * (R + 3), s[1] + dy * (R + 3)); ctx.lineTo(s[0] + dx * (R + 8), s[1] + dy * (R + 8)); }
      ctx.stroke();
      if (t.status === 'analysed') { ctx.fillStyle = col; ctx.beginPath(); ctx.arc(s[0], s[1], 2.4, 0, 7); ctx.fill(); }
      ctx.fillStyle = hot ? '#fff' : 'rgba(232,228,220,.88)';
      ctx.shadowColor = 'rgba(0,0,0,.9)'; ctx.shadowBlur = 4;
      const x = s[0] + R + 11, y = s[1], width = ctx.measureText(t.name).width;
      if (hot || !labels.some(l => Math.abs(l.y - y) < 17 && x < l.x + l.width && x + width > l.x)) {
        ctx.fillText(t.name, x, y + 4); labels.push({ x, y, width });
      }
      ctx.shadowBlur = 0;
    }
  }

  const nice = [90, 60, 30, 20, 10, 5, 2, 1, 30 / 60, 20 / 60, 10 / 60, 5 / 60, 2 / 60, 1 / 60, 30 / 3600, 10 / 3600, 5 / 3600, 1 / 3600];
  let lastScale, lastFov;
  function updateScale() {
    const f = fovDeg(), target = (W * 0.18) / scale / D; // degrees in ~18% of width
    if (scale === lastScale && f === lastFov) return;
    lastScale = scale;
    lastFov = f;
    const v = nice.find(n => n <= target) ?? nice.at(-1);
    $('#sb').style.width = `${v * D * scale}px`; $('#sb-l').textContent = angle(v);
    $('#ro-fov').textContent = `field ${angle(f)}`;
  }

  // ------------------------------------------------------------ data
  async function loadField(t, { retry = false } = {}) {
    if (fields[t.id] && !(retry && fields[t.id] === 'error')) return;
    fields[t.id] = 'loading';
    try {
      const response = await fetch(t.field.file);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const j = await response.json();
      const n = j.ra.length, v = new Float64Array(n * 3), col = new Array(n);
      for (let i = 0; i < n; i++) {
        v.set(vec(j.ra[i] * D, j.dec[i] * D), i * 3);
        col[i] = rgb(starRGB(j.bp_rp[i] == null ? 5600 : teffFromBpRp(Math.max(-0.3, Math.min(4.5, j.bp_rp[i]))), 0.35));
      }
      fields[t.id] = { n, v, col, g: j.g, bp_rp: j.bp_rp, raw: j };
    } catch (e) {
      fields[t.id] = 'error';
      console.warn('Gaia field load failed', t.id, e);
    }
    invalidate();
    if (lightbox?.targetId === t.id) lightbox.preview.replaceChildren(fieldPreview(t, 768));
    if (selected?.id !== t.id) return;
    if (!t.system && isCluster(t)) renderPanelExtras(t);
    const preview = $('#field-preview');
    if (preview) {
      preview.replaceChildren(fieldPreview(t, 360));
      $('#field-compare').hidden = fields[t.id] === 'error';
    }
  }

  // ------------------------------------------------------------ animation
  function slerp(a, b, t) {
    const d = Math.acos(Math.max(-1, Math.min(1, dot(a, b))));
    if (d < 1e-9) return a.slice();
    const s = Math.sin(d);
    if (Math.PI - d < 1e-6 || s < 1e-9) {
      if (t === 1) return b.slice();
      const ortho = Math.abs(a[0]) > 0.9 ? [-a[2], 0, a[0]] : [0, a[2], -a[1]];
      const length = Math.hypot(...ortho);
      const wa = Math.cos(t * d), wo = Math.sin(t * d);
      return a.map((v, i) => wa * v + wo * (ortho[i] / length));
    }
    const wa = Math.sin((1 - t) * d) / s, wb = Math.sin(t * d) / s;
    return [0, 1, 2].map(i => a[i] * wa + b[i] * wb);
  }
  function flyTo(ra, dec, fov, ms = 1800) {
    cancelFlight();
    const to = { v: vec(ra, dec), fov: Math.max(MIN_FOV, Math.min(MAX_FOV, fov)) };
    if (reduceMotion) { [view.ra, view.dec] = radec(to.v); view.fov = to.fov; invalidate(); return Promise.resolve(); }
    const from = { v: vec(view.ra, view.dec), fov: view.fov };
    const sep = Math.acos(Math.max(-1, Math.min(1, dot(from.v, to.v))));
    const peak = Math.max(from.fov, to.fov, Math.min(MAX_FOV * 0.7, sep * 1.6));
    return new Promise(res => {
      anim = { from, to, peak, t0: performance.now(), ms: ms + Math.min(1400, sep / D * 8), res };
      scheduleFrame();
    });
  }
  function cancelFlight() {
    const flight = anim;
    anim = null;
    flight?.res();
  }
  function stepAnim(now) {
    const a = anim, u = Math.min(1, (now - a.t0) / a.ms), e = u < 0.5 ? 4 * u * u * u : 1 - Math.pow(-2 * u + 2, 3) / 2;
    [view.ra, view.dec] = radec(slerp(a.from.v, a.to.v, e));
    const lf = Math.log(a.from.fov), lt = Math.log(a.to.fov), lp = Math.log(a.peak);
    const base = lf + (lt - lf) * e, bump = Math.max(0, lp - Math.max(lf, lt)) * Math.sin(Math.PI * e);
    view.fov = Math.exp(base + bump);
    dirty = true;
    if (u >= 1) cancelFlight();
  }

  // ------------------------------------------------------------ interaction
  let drag = null; const pointers = new Map();
  cv.addEventListener('pointerdown', e => {
    if (!SKY || !C) return;
    cv.setPointerCapture(e.pointerId); pointers.set(e.pointerId, [e.offsetX, e.offsetY]);
    stopTour();
    if (pointers.size === 1) drag = { p0: unproject(e.offsetX, e.offsetY), x: e.offsetX, y: e.offsetY, moved: false };
    else if (pointers.size === 2) { const [a, b] = [...pointers.values()]; drag = { pinch: Math.hypot(a[0] - b[0], a[1] - b[1]), fov: view.fov }; }
  });
  cv.addEventListener('pointermove', e => {
    if (!SKY || !C) return;
    const hadPointer = pointers.has(e.pointerId);
    if (hadPointer) pointers.set(e.pointerId, [e.offsetX, e.offsetY]);
    if (drag && drag.pinch && pointers.size === 2) {
      stopTour();
      const [a, b] = [...pointers.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, p0 = unproject(mx, my);
      view.fov = Math.max(MIN_FOV, Math.min(MAX_FOV, drag.fov * drag.pinch / d)); keepUnder(p0, mx, my); invalidate(); return;
    }
    if (drag && hadPointer && !drag.pinch) {
      if (Math.hypot(e.offsetX - drag.x, e.offsetY - drag.y) > 3) { drag.moved = true; cv.classList.add('dragging'); }
      if (drag.moved) { stopTour(); keepUnder(drag.p0, e.offsetX, e.offsetY); invalidate(); }
      return;
    }
    hoverAt(e.offsetX, e.offsetY);
  });
  const end = e => {
    pointers.delete(e.pointerId); cv.classList.remove('dragging');
    if (drag && !drag.pinch && !drag.moved && e.type === 'pointerup') {
      const t = hitTarget(e.offsetX, e.offsetY);
      if (t) select(t);
      else { const ti = hitImage(e.offsetX, e.offsetY); if (ti) openCompare(ti, 'side', cv); }
    }
    if (pointers.size === 0) drag = null;
  };
  cv.addEventListener('pointerup', end); cv.addEventListener('pointercancel', end);
  cv.addEventListener('pointerleave', () => { $('#ro-pos').textContent = '—'; $('#tip').hidden = true; });
  cv.addEventListener('wheel', e => {
    if (!SKY || !C) return;
    e.preventDefault(); stopTour();
    const p0 = unproject(e.offsetX, e.offsetY);
    view.fov = Math.max(MIN_FOV, Math.min(MAX_FOV, view.fov * Math.exp(e.deltaY * (e.deltaMode ? 0.05 : 0.0015))));
    keepUnder(p0, e.offsetX, e.offsetY); invalidate();
  }, { passive: false });
  cv.addEventListener('keydown', e => {
    if (!SKY || !C) return;
    const step = view.fov * 0.12;
    const k = { ArrowLeft: () => { view.ra += step / Math.max(0.1, Math.cos(view.dec)); }, ArrowRight: () => { view.ra -= step / Math.max(0.1, Math.cos(view.dec)); },
      ArrowUp: () => { view.dec = Math.min(89.9 * D, view.dec + step); }, ArrowDown: () => { view.dec = Math.max(-89.9 * D, view.dec - step); },
      '+': () => { view.fov = Math.max(MIN_FOV, view.fov / 1.4); }, '=': () => { view.fov = Math.max(MIN_FOV, view.fov / 1.4); },
      '-': () => { view.fov = Math.min(MAX_FOV, view.fov * 1.4); },
      Enter: () => { const t = nearestTarget(); if (t) select(t); } }[e.key];
    if (k) { e.preventDefault(); stopTour(); k(); view.ra = (view.ra + 2 * Math.PI) % (2 * Math.PI); invalidate(); }
  });
  document.addEventListener('keydown', e => {
    const active = document.activeElement;
    if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey && !lightbox &&
        !active?.matches('input, textarea, select') && !active?.isContentEditable) {
      e.preventDefault();
      const f = $('#find');
      f.focus();
      f.select();
      return;
    }
    if (e.key !== 'Escape') return;
    stopTour();
    if (lightbox) closeCompare();
    else if (!$('#panel').hidden) closePanel();
    else if (!$('#intro').hidden) hideIntro();
    else return;
    e.preventDefault();
  });
  $('.skip').addEventListener('click', e => { e.preventDefault(); cv.focus(); });
  function hitTarget(x, y) {
    let best = null, bd = 16;
    for (const t of shownTargets) if (t.screen && project(t.v, xy)) { const d = Math.hypot(t.screen[0] - x, t.screen[1] - y); if (d < bd) { bd = d; best = t; } }
    return best;
  }
  function hitImage(x, y) {
    if (!on('image')) return null;
    for (const t of shownTargets) {
      const m = t._img; if (!m || !t.image || fovDeg() > t.image.fov * 4) continue;
      const dx = x - m.c[0], dy = y - m.c[1], u = dx * Math.cos(-m.rot) - dy * Math.sin(-m.rot), v = dx * Math.sin(-m.rot) + dy * Math.cos(-m.rot);
      if (Math.abs(u) < m.S / 2 && Math.abs(v) < m.S / 2) return t;
    }
    return null;
  }
  function nearestTarget() { let b = null, bd = -2; for (const t of shownTargets) { const d = dot(t.v, C); if (d > bd) { bd = d; b = t; } } return b; }
  let tipSubject;
  function hoverAt(x, y) {
    const [ra, de] = radec(unproject(x, y));
    $('#ro-pos').textContent = `α ${hms(ra / D, fovDeg() < 1 ? 1 : 0)}  δ ${dms(de / D, fovDeg() < 1 ? 1 : 0)}  ICRS`;
    const t = hitTarget(x, y);
    if (t !== hover) {
      hover = t;
      orderMarkers();
      invalidate();
    }
    const image = !t && hitImage(x, y);
    cv.classList.toggle('pointing', !!t);
    cv.classList.toggle('zoomable', !!image);
    const tip = $('#tip'), subject = t || Boolean(image);
    tip.hidden = !subject;
    if (!subject) return;
    if (subject !== tipSubject) {
      if (t) describeTarget(t);
      tipSubject = subject;
      tip.replaceChildren(
        t ? h('b', {}, h('i', { class: `dot ${t.status}` }), t.name) : h('b', {}, 'Survey image'),
        h('span', {}, t ? t.statusShort : 'Select the image to open it.'));
    }
    tip.style.left = `${x + 16}px`;
    tip.style.top = `${y + 14}px`;
  }
  document.querySelectorAll('[data-zoom]').forEach(b => b.addEventListener('click', () => {
    stopTour(); const z = b.dataset.zoom;
    if (z === 'home') flyTo(HOME.ra, HOME.dec, HOME.fov, 1200);
    else flyTo(view.ra, view.dec, view.fov * (z === 'in' ? 1 / 2 : 2), 450);
  }));

  // ------------------------------------------------------------ UI: layers, rail, search, mode
  function buildUI() {
    const lg = h('div', { class: 'lg' });
    let group = null;
    for (const [k, [v, lab, grp, swc, swv]] of Object.entries(layers)) {
      if (grp !== group) {
        group = grp;
        lg.append(h('h4', {}, grp));
      }
      const i = h('input', { type: 'checkbox', role: 'switch' });
      const sw = h('span', { class: `sw ${swc}` });
      i.checked = v;
      i.addEventListener('change', () => { layers[k][0] = i.checked; invalidate(); });
      if (swc === 'soft') sw.style.background = swv;
      else if (swc !== 'multi') sw.style.borderTopColor = swv;
      lg.append(h('label', {}, i, lab, sw));
    }
    $('#layers').append(lg);
    const byGroup = new Map(targetGroups.map(([group]) => [group, []]));
    for (const target of SKY.targets) byGroup.get(target.map_group)?.push(target);
    const leads = byGroup.get('leads').slice().sort((a, b) => a.name.localeCompare(b.name));
    const shortcuts = new Set([...leads, ...SKY.targets.filter(t => t.id === 'wasp-12')]);
    const strip = $('#lead-strip');
    if (shortcuts.size) strip.append(h('span', { class: 'lead-strip-label' }, 'Leads'));
    for (const t of shortcuts) {
      const btn = h('button', { type: 'button', class: 'lead-pill', 'data-id': t.id }, t.name,
        t.id === 'wasp-12' ? h('small', { class: 'lead-control' }, 'control') : null);
      btn.addEventListener('click', () => {
        if (lightbox) closeCompare();
        select(t, { trigger: btn });
      });
      strip.append(btn);
    }
    const list = $('#rail-list'), groupControls = $('#target-groups');
    for (const [group, label] of targetGroups) {
      const targets = byGroup.get(group);
      if (targets.length) list.append(h('h2', { 'data-group': group }, label));
      for (const t of targets.sort((a, b) => a.ra - b.ra)) {
        const n = t.patches.length;
        list.append(railButton(t.name, t.status, n ? `${n} ▢` : '', b => select(t, { trigger: b }),
          { 'data-id': t.id }, `${n} query footprints`));
      }
      const input = h('input', { type: 'checkbox', 'data-target-group': group });
      input.addEventListener('change', () => {
        stopTour(); if (input.checked) shownGroups.add(group); else shownGroups.delete(group);
        updateTargetFilters();
      });
      groupControls.append(h('label', {}, input, `${label} (${targets.length})`));
    }
    list.append(h('p', { class: 'note', id: 'rail-empty' }, 'Use Targets shown to add a group, or search for a target.'));
    $('#target-default').addEventListener('click', e => {
      stopTour(); shownGroups.clear(); shownGroups.add('leads'); shownGroups.add('known');
      if (selected) closePanel(e.currentTarget);
      else updateTargetFilters();
    });
    $('#target-all').addEventListener('click', () => {
      stopTour(); targetGroups.forEach(([g]) => shownGroups.add(g)); updateTargetFilters();
    });
    updateTargetFilters();
    if (matchMedia('(max-width: 760px)').matches) $('#target-filters').open = false;
    if (SKY.campaigns.length) {
      list.append(h('h2', {}, 'Campaigns without a map position'));
      for (const r of SKY.campaigns) {
        list.append(railButton(r.title.replace(/ \(draft\)$/, ''), 'draft', r.status, b => openCampaign(r, b)));
      }
    }
    const options = $('#target-names');
    for (const t of SKY.targets) options.append(h('option', { value: t.name }));
    const goToTarget = e => {
      const q = e.target.value.trim().toLowerCase(), t = SKY.targets.find(x => x.name.toLowerCase() === q) || SKY.targets.find(x => x.name.toLowerCase().includes(q));
      if (q && t) { const trigger = e.target; trigger.value = ''; select(t, { trigger }); }
    };
    $('#find').addEventListener('change', goToTarget);
    $('#find').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); goToTarget(e); } });
    $('#rail-toggle').addEventListener('click', e => { const b = e.currentTarget; b.setAttribute('aria-expanded', b.getAttribute('aria-expanded') === 'true' ? 'false' : 'true'); });
    $('#mode').addEventListener('click', e => {
      const onN = document.body.classList.toggle('night'); e.currentTarget.setAttribute('aria-pressed', String(onN));
      try { localStorage.setItem('cyg-night', onN ? '1' : '0'); } catch (_) {}
    });
    try { if (localStorage.getItem('cyg-night') === '1') { document.body.classList.add('night'); $('#mode').setAttribute('aria-pressed', 'true'); } } catch (_) {}
    $('#intro-close').addEventListener('click', hideIntro);
    $('#tour').addEventListener('click', startTour);
    $('#p-close').addEventListener('click', () => closePanel());
    document.querySelectorAll('[data-open="sources"]').forEach(b => b.addEventListener('click', () => openSources(b)));
    const nT = SKY.targets.length, nP = SKY.targets.reduce((s, t) => s + t.patches.length, 0);
    const nA = SKY.targets.filter(t => t.status === 'analysed').length;
    $('#counts').textContent = `${nT} recorded positions · ${leads.length} active Unverified leads · ${nA} targets analysed · ${nP} query footprints`;
  }

  function railButton(label, status, count, click, attrs, title) {
    const b = h('button', { type: 'button', class: 't', ...attrs },
      h('span', { class: `dot ${status}` }), label, h('span', { class: 'n', title }, count || null));
    b.addEventListener('click', () => click(b));
    return b;
  }

  // ------------------------------------------------------------ tour
  async function startTour() {
    stopTour();
    hideIntro();
    const tf = $('#target-filters');
    if (tf) tf.open = false;
    const order = SKY.targets.filter(targetShown).sort((a, b) => (a.status === 'analysed' ? -1 : 0) - (b.status === 'analysed' ? -1 : 0) || a.ra - b.ra);
    const my = tour = { wake: null };
    for (const t of order) {
      await select(t, { fromTour: true });
      if (tour !== my) return;
      await new Promise(resolve => {
        const timer = setTimeout(resolve, reduceMotion ? 2500 : 5200);
        my.wake = () => { clearTimeout(timer); resolve(); };
      });
      my.wake = null;
      if (tour !== my) return;
    }
    tour = null;
  }
  function stopTour() {
    const current = tour;
    tour = null;
    current?.wake?.();
    cancelFlight();
  }

  // ------------------------------------------------------------ panel
  const h = (tag, attrs = {}, ...kids) => {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) { if (v == null) continue; if (k === 'class') el.className = v; else if (k === 'text') el.textContent = v; else el.setAttribute(k, v); }
    for (const k of kids.flat()) if (k != null) el.append(k.nodeType ? k : document.createTextNode(String(k)));
    return el;
  };
  function hideIntro({ focusMap = true } = {}) {
    $('#intro').hidden = true;
    const strip = $('#lead-strip');
    strip.hidden = !strip.querySelector('.lead-pill');
    if (focusMap) cv.focus();
  }
  function restoreFocus(trigger) {
    (trigger?.isConnected && trigger.getClientRects().length ? trigger : cv).focus({ preventScroll: true });
  }
  function setSelected(t) {
    selected = t;
    updateTargetFilters();
    for (const btn of $('#lead-strip').querySelectorAll('.lead-pill')) {
      if (btn.dataset.id === selected?.id) btn.setAttribute('aria-current', 'true');
      else btn.removeAttribute('aria-current');
    }
    const url = new URL(location.href);
    url.hash = t?.id || '';
    if (url.href !== location.href) history.replaceState(null, '', url);
  }
  let panelTrigger = null;
  function showPanel(trigger, focus = true) {
    panelTrigger = trigger;
    const panel = $('#panel');
    panel.hidden = false;
    panel.scrollTop = 0;
    document.body.classList.add('panel-open');
    if (focus) $('#p-close').focus({ preventScroll: true });
  }
  function closePanel(trigger = panelTrigger) {
    stopTour();
    $('#panel').hidden = true;
    document.body.classList.remove('panel-open');
    panelTrigger = null;
    clearRend();
    setSelected(null);
    restoreFocus(trigger);
  }
  function fitFov(t) { return t.field ? Math.max(0.12, t.field.radius * 2.6) : 0.4; }

  function select(t, { fromTour = false, trigger = cv } = {}) {
    if (!fromTour) stopTour();
    setSelected(t);
    hideIntro({ focusMap: false });
    if (t.field) loadField(t, { retry: true });
    renderPanel(t);
    const tf = $('#target-filters');
    if (tf && !fromTour) tf.open = false;
    showPanel(trigger, !fromTour);
    if (t.image) surveyImage(t);
    return flyTo(t.ra * D, t.dec * D, fitFov(t) * D, fromTour ? 2600 : 1800);
  }

  const KIND = { field: 'Benchmark field', tess: 'Star on the TESS target list', bench: 'Benchmark object', other: 'Engineering sample (JWST / HST)', analysis: 'Target of a recorded analysis' };
  const folds = t => (t.records || []).flatMap(r => (r.plots || []).filter(p => p.type === 'fold').map(p => ({ ...p, rec: r })));
  function describeTarget(t) {
    if (t.statusShort) return;
    const recs = t.records || [], done = recs.filter(r => r.status === 'completed');
    const products = new Set();
    if (!t.counts.drive_only) {
      for (const record of recs) for (const product of record.products || []) products.add(product.id);
    }
    const nOk = t.counts.drive_only || products.size, nBad = (t.counts.failed || 0) + (t.counts.excluded || 0);
    const outcomes = [...new Set(done.map(r => (OUTCOME[r.outcome] || r.outcome).toLowerCase()))].join(', ');
    t.statusShort = t.status === 'analysed' ? `Analysed · ${outcomes}` : t.status === 'planned' ? 'Analysis planned' : t.status === 'retrieved' ? `${nOk} products retrieved` : t.status === 'resolved' ? 'Position recorded' : 'Service probe';
    t.statusText = t.status === 'analysed'
      ? `Completed analyses (${done.length}) include ${done.map(r => r.kind).join(', ')}. The recorded outcomes are ${outcomes}. ${nOk} archive products were retrieved and checksummed.`
      : t.status === 'planned'
        ? `The recorded analysis status is ${recs.map(r => r.status).join(', ')}. The project retrieved ${nOk} archive products.`
      : t.status === 'retrieved'
          ? `The project retrieved and checksummed ${nOk} archive product${nOk === 1 ? '' : 's'}.${nBad ? ` ${nBad} request${nBad === 1 ? ' was' : 's were'} recorded as failed or excluded.` : ''} This baseline sample is awaiting analysis.`
          : t.status === 'resolved'
            ? 'The project recorded this position.'
            : `This service probe recorded ${nBad} failed or excluded requests and zero held products.`;
  }

  function renderPanel(t) {
    describeTarget(t);
    const P = $('#p-body'); P.replaceChildren();
    const tiers = ['T0', 'T1', 'T2', 'T3', 'T4'];
    const earned = tiers.indexOf(t.tier_audit?.tier);
    P.append(
      h('h2', { id: 'p-title' }, t.name),
      h('p', { class: 'kind' }, KIND[t.cat] + (t.system ? ` · ${t.system.planets.length} known planet${t.system.planets.length > 1 ? 's' : ''} in the NASA Exoplanet Archive` : '')),
      h('p', { class: 'coord' }, `α ${hms(t.ra, 2)}   δ ${dms(t.dec, 1)}`,
        h('small', {}, `${t.frame} · ${t.resolver}${t.resolved ? ' · resolved ' + t.resolved.replace('T', ' ').replace('Z', ' UTC') : ''}`)),
      h('p', { class: `status ${t.status}` }, t.statusText),
      t.dossier ? h('p', { class: 'note' }, h('a', { href: t.dossier.url }, 'Read the Unverified lead dossier')) : null,
      earned >= 0 ? h('div', { class: 'tier-gates' },
        h('ol', { class: 'tier-strip', 'aria-label': 'Earned analysis tier gates', role: 'list' }, tiers.map((tier, i) => {
          const state = i < earned ? 'reached' : i === earned ? 'current' : 'unreached';
          return h('li', { class: state, 'aria-current': i === earned ? 'step' : null }, tier,
            i === earned ? null : h('span', { class: 'vh' }, ` ${state}`));
        })),
        h('p', { class: 'note' }, 'The earned tier gate comes from saved sky records. Eligibility differs from confirmation.')) : null,
      t.tier_audit ? h('p', { class: 'note' }, `The ${t.tier_audit.run} audit records ${t.tier_audit.tier} eligibility. ${t.tier_audit.run_at ? 'The saved run used ' + t.tier_audit.run_at + '.' : 'The saved record lacks a checkpoint.'}`,
        t.tier_audit.blockers.length ? [h('br'), t.tier_audit.blockers.join('. ')] : null) : null,
      h('div', { class: 'zooms' },
        zoomBtn('Whole sky', () => flyTo(t.ra * D, t.dec * D, 140 * D)),
        zoomBtn('Constellation', () => flyTo(t.ra * D, t.dec * D, 25 * D)),
        zoomBtn('Field', () => flyTo(t.ra * D, t.dec * D, fitFov(t) * D)),
        t.central ? zoomBtn('Star (2′)', () => flyTo(t.ra * D, t.dec * D, 2 / 60 * D)) : null),
    );
    const rend = h('section', { id: 'rend' }); P.append(rend);
    if (t.records) P.append(recordsSection(t));
    if (t.image) P.append(imageSection(t));
    P.append(patchSection(t));
    P.append(sourceSection(t));
    renderPanelExtras(t);
  }
  function zoomBtn(label, fn) {
    const b = h('button', { type: 'button', class: 'btn' }, label);
    b.addEventListener('click', () => { stopTour(); fn(b); });
    return b;
  }

  const isCluster = t => t.cat === 'field' || /^(NGC|M)\s?\d/.test(t.name);
  function renderPanelExtras(t) {
    const rend = $('#rend'); if (!rend || selected !== t) return;
    clearRend(); rend.replaceChildren();
    if (t.system) rend.append(...systemRendition(t));
    else if (isCluster(t)) rend.append(clusterRendition(t));
    else if (t.central) rend.append(starRendition(t));
    else if (t.status === 'analysed') rend.append(h('p', { class: 'note' }, 'This analysis used archival light curves. The Explorer has no catalogue parameters for a system rendition.'));
    else if (t.cat === 'other') rend.append(h('p', { class: 'note' }, 'The project recorded this position for an archive access check.'));
  }

  // --- renditions -------------------------------------------------------
  function limbPainter(g, x, y, R, T, glowAmt = 1) {
    const c = starRGB(T, 0.18);
    const halo = g.createRadialGradient(x, y, R * 0.9, x, y, R * 2.6);
    halo.addColorStop(0, rgb(c, 0.28 * glowAmt));
    halo.addColorStop(1, rgb(c, 0));
    // Quadratic limb darkening with illustrative coefficients.
    const gr = g.createRadialGradient(x, y, 0, x, y, R);
    for (let i = 0; i <= 10; i++) {
      const r = i / 10, mu = Math.sqrt(Math.max(0, 1 - r * r)), I = 1 - 0.40 * (1 - mu) - 0.25 * (1 - mu) ** 2;
      gr.addColorStop(r, rgb(c.map((v, j) => Math.round(v * I * (j === 2 ? 0.92 + 0.08 * I : 1))), 1));
    }
    return () => {
      paintCircle(g, halo, x, y, R * 2.6);
      paintCircle(g, gr, x, y, R);
    };
  }
  function paintCircle(g, fill, x, y, radius) {
    g.fillStyle = fill;
    g.beginPath();
    g.arc(x, y, radius, 0, 7);
    g.fill();
  }
  function planetColour(teq) {
    if (teq == null) return [160, 160, 170];
    if (teq > 1800) return [70, 38, 30];
    if (teq > 1000) return [150, 110, 80];
    if (teq > 500) return [190, 170, 140];
    if (teq > 250) return [150, 175, 200];
    return [200, 215, 230];
  }
  function mkCanvas(w, hgt) {
    const c = h('canvas', { class: 'rend', width: w * 2, height: hgt * 2, role: 'img' });
    c.style.aspectRatio = `${w} / ${hgt}`;
    const g = c.getContext('2d'); g.scale(2, 2); return [c, g];
  }
  const renditions = new Map(), visibleRenditions = new Map();
  const renditionObserver = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
    for (const entry of entries) {
      const draw = renditions.get(entry.target);
      if (entry.isIntersecting && draw) visibleRenditions.set(entry.target, draw);
      else visibleRenditions.delete(entry.target);
    }
    if (visibleRenditions.size) scheduleFrame();
  }) : null;
  function clearRend() {
    renditionObserver?.disconnect();
    renditions.clear();
    visibleRenditions.clear();
  }
  function renderCanvas(canvas, draw) {
    draw(performance.now());
    if (reduceMotion) return;
    if (renditionObserver) {
      renditions.set(canvas, draw);
      renditionObserver.observe(canvas);
    } else {
      visibleRenditions.set(canvas, draw);
      scheduleFrame();
    }
  }

  function systemRendition(t) {
    const st = t.system.star, Ms = st.st_mass || 1, Rs = st.st_rad || 1, Ts = st.st_teff || 5700;
    const pls = t.system.planets.map(p => {
      const aDerived = p.a == null && p.P != null;
      return { ...p, aU: p.a != null ? p.a : Math.cbrt(Ms * (p.P / 365.25) ** 2), aDerived };
    }).filter(p => p.aU);
    const amax = Math.max(...pls.map(p => p.aU)), amin = Math.min(...pls.map(p => p.aU));
    const gamma = amax / amin > 14 ? 0.5 : 1;
    const W2 = 400, H2 = 300, cx = W2 / 2, cy = H2 / 2 - 8, Rmax = 128;
    const rOf = a => Rmax * Math.pow(a / amax, gamma);
    const starR = Math.max(2.5, rOf(Rs * 0.00465047));
    const rMaxE = Math.max(...pls.map(p => p.rade || 1));
    const pScale = 7 / rMaxE;
    const [c1, g1] = mkCanvas(W2, H2);
    c1.setAttribute('aria-label', `Top-down rendition of the ${t.system.host} system: ${pls.map(p => p.name).join(', ')}`);
    const Pmin = Math.min(...pls.map(p => p.P || 1e9));
    const daysPerSec = Pmin / 5;
    // Use a matching saved ephemeris where available and space the other planets for legibility.
    const jdNow = Date.now() / 86400000 + 2440587.5;
    const ephemerides = folds(t);
    const eph = p => ephemerides.find(f => p.P && Math.abs(f.period_days - p.P) / p.P < 1e-3);
    const phase0 = p => { const f = eph(p); return f ? ((((jdNow - f.t0_bjd) / f.period_days) % 1) + 1) % 1 : null; };
    const paintStar = limbPainter(g1, cx, cy, starR, Ts);
    const lit = rgb(starRGB(Ts, 0.3), 0.35);
    const orbits = pls.map((p, i) => ({
      r: rOf(p.aU), phase: phase0(p) ?? i * 0.137, period: p.P,
      radius: Math.max(1.8, (p.rade || 1) * pScale), colour: rgb(planetColour(p.teq)),
      label: p.name.replace(t.system.host, '').trim() || p.name,
    }));
    const start = performance.now();
    const drawSys = now => {
      const days = reduceMotion ? 0 : (now - start) / 1000 * daysPerSec;
      g1.clearRect(0, 0, W2, H2); g1.fillStyle = '#02030a'; g1.fillRect(0, 0, W2, H2);
      g1.strokeStyle = 'rgba(232,228,220,.18)'; g1.setLineDash([2, 4]);
      g1.beginPath(); g1.moveTo(cx, cy + 20); g1.lineTo(cx, H2 - 16); g1.stroke(); g1.setLineDash([]);
      g1.fillStyle = 'rgba(232,228,220,.5)'; g1.font = '10.5px ' + fonts.sans; g1.textAlign = 'center';
      g1.fillText('↓ to Earth', cx, H2 - 5);
      paintStar();
      for (const { r, phase, period, radius, colour, label } of orbits) {
        g1.strokeStyle = 'rgba(232,228,220,.22)'; g1.lineWidth = 1; g1.beginPath(); g1.arc(cx, cy, r, 0, 7); g1.stroke();
        const ang = Math.PI / 2 + 2 * Math.PI * (phase + (period ? days / period : 0));
        const x = cx + r * Math.cos(ang), y = cy + r * Math.sin(ang);
        paintCircle(g1, colour, x, y, radius);
        g1.fillStyle = lit; g1.beginPath(); g1.arc(x, y, radius, ang + Math.PI / 2, ang + 3 * Math.PI / 2); g1.fill();
        g1.fillStyle = 'rgba(232,228,220,.78)'; g1.textAlign = 'left'; g1.font = '10.5px ' + fonts.sans;
        g1.fillText(label, x + radius + 3, y - radius - 1);
      }
      g1.textAlign = 'left'; g1.fillStyle = 'rgba(232,228,220,.55)';
      g1.fillText(reduceMotion ? 'still frame' : `simulated time +${days.toFixed(1)} d`, 8, 14);
    };
    renderCanvas(c1, drawSys);
    const notes = [];
    notes.push(`Orbital radii and the star disc share a scale in AU${gamma !== 1 ? ' with a square-root stretch (the system spans ' + Math.round(amax / amin) + '× in distance)' : ''}. The renderer enlarges the planet discs for visibility and draws the largest (${rMaxE.toFixed(1)} R⊕) with a 7 px radius.`);
    const wasp = pls.find(p => phase0(p) != null);
    if (wasp) notes.push(`The initial phase of ${wasp.name} uses the ephemeris in “${eph(wasp).rec.title}” (P = ${eph(wasp).period_days} d) and a calendar time converted to Julian date without a barycentric correction.`);
    notes.push('The renderer sets illustrative starting phases where an ephemeris is unavailable and draws face-on circular orbits.');
    if (!st.st_rad) notes.push('The rendition assumes a stellar radius of 1 R☉.');
    if (pls.some(p => p.aDerived)) notes.push(`Where the archive lacks a semi-major axis, the rendition uses Kepler’s third law with the period and ${st.st_mass ? 'the published stellar mass' : 'an assumed stellar mass of 1 M☉'}.`);
    notes.push(`The star colour approximates a blackbody at ${st.st_teff ? 'the published effective temperature' : 'an assumed temperature of 5700 K'}. Equilibrium temperatures set the illustrative planet colours.`);
    const out = [h('h3', {}, 'System rendition from catalogue values'), h('figure', {}, c1, h('figcaption', {}, notes.join(' ')))];
    const tr = pls.filter(p => p.transits && p.rade);
    if (tr.length) out.push(transitRendition(t, tr, Rs, Ts));
    out.push(hostStarCard(t));
    out.push(h('h3', {}, 'Planet parameters'),
      h('p', { class: 'note' }, 'The NASA Exoplanet Archive composite table (pscomppars) can combine values for one planet from several papers. Measured values come from observations. Calculated values come from archive estimates or calculations. Derived values use arithmetic on archive values here. Expected traits follow general physics for the planet’s regime. The portraits use schematic colours, bands and textures. The archive values provide no surface or cloud maps.'),
      ...t.system.planets.map(planetCard));
    return out;
  }

  function transitRendition(t, tr, Rs, Ts) {
    const W2 = 400, H2 = 210, R = 84, cx = W2 / 2, cy = H2 / 2 - 4;
    const [c, g] = mkCanvas(W2, H2);
    c.setAttribute('aria-label', 'Transit geometry rendition, star and planet discs to scale');
    const ephemerides = folds(t);
    const pick = tr.find(p => ephemerides.some(f => Math.abs(f.period_days - p.P) / p.P < 1e-3)) || tr[0];
    const meas = ephemerides.filter(f => f.depth && Math.abs(f.period_days - pick.P) / pick.P < 1e-3);
    const k = pick.rade * 0.0091577 / Rs, bImp = pick.b != null && pick.b < 1 + k ? pick.b : null;
    const paintStar = limbPainter(g, cx, cy, R, Ts, 0.6);
    const ratio = `${pick.name}: Rp/R★ = ${k.toFixed(3)}  →  (Rp/R★)² = ${(k * k * 100).toFixed(2)} %`;
    const depths = meas.map(f => Math.round(f.depth.value * 1e6) + ' ppm').join(' · ');
    const start = performance.now();
    const drawT = now => {
      g.clearRect(0, 0, W2, H2); g.fillStyle = '#02030a'; g.fillRect(0, 0, W2, H2);
      paintStar();
      const u = reduceMotion ? 0.5 : ((now - start) / 7000) % 1;
      const x = cx + (u * 2 - 1) * (R + k * R + 30), y = cy + (bImp || 0) * R;
      paintCircle(g, '#000', x, y, Math.max(1.2, k * R));
      g.fillStyle = 'rgba(232,228,220,.6)'; g.font = '10.5px ' + fonts.sans;
      g.fillText(ratio, 8, 14);
      if (depths) g.fillText(`Project transit depths ${depths}`, 8, H2 - 8);
    };
    renderCanvas(c, drawT);
    const cap = [`The discs share a scale using the ${t.system.star.st_rad ? 'archive' : 'assumed'} stellar radius (R★ = ${(+Rs).toFixed(2)} R☉) and archive planet radius (Rp = ${pick.rade.toFixed(2)} R⊕). ${bImp != null ? `The planet crosses at the archive impact parameter b = ${bImp.toFixed(2)}.` : 'The rendition assumes a central crossing when a usable impact parameter is unavailable.'} It uses generic quadratic limb darkening.`];
    if (meas.length) {
      cap.push(...meas.map(f => `The ${f.label} depth is ${depthLabel(f.depth.value)} from ${f.depth.n_in} in-transit cadences (${f.depth.method}).`));
      cap.push('Limb darkening and impact parameter can make the measured depth differ from (Rp/R★)².');
    }
    return h('figure', {}, c, h('figcaption', {}, cap.join(' ')));
  }

  // --- planet portraits and characteristics -------------------------------------
  const TAG = { measured: 'measured', calculated: 'calculated', derived: 'derived', expected: 'expected' };
  const tag = k => h('span', { class: `tag tag-${k}` }, TAG[k]);
  function seeded(str) { let x = 2166136261; for (const c of str) x = Math.imul(x ^ c.charCodeAt(0), 16777619); return () => ((x = Math.imul(x ^ (x >>> 15), 2246822507) ^ Math.imul(x ^ (x >>> 13), 3266489909)) >>> 0) / 4294967296; }
  function sizeClass(pl) { const R = pl.rade; return R == null ? null : R < 1.6 ? 'rocky' : R < 4 ? 'subnep' : R < 8 ? 'neptune' : 'giant'; }
  function measuredTb(pl) {
    const e = (pl.spectra && pl.spectra.emission || []).filter(x => x.tb != null && !x.tb_lim);
    if (!e.length) return null;
    const v = e.map(x => x.tb).sort((a, b) => a - b);
    return { median: v[Math.floor(v.length / 2)], min: v[0], max: v[v.length - 1], n: v.length, refs: [...new Set(e.map(x => x.ref).filter(Boolean))] };
  }
  function basePalette(cls, teq) {
    const T = teq == null ? 500 : teq;
    if (cls === 'giant') return T > 2200 ? [[46, 30, 26], [62, 40, 32]] : T > 1300 ? [[78, 60, 50], [104, 82, 66]] : T > 600 ? [[176, 146, 104], [206, 180, 138]] : [[196, 184, 160], [222, 212, 190]];
    if (cls === 'neptune' || cls === 'subnep') return T > 1000 ? [[110, 94, 84], [132, 114, 100]] : T > 500 ? [[168, 166, 156], [186, 184, 176]] : [[132, 170, 200], [160, 192, 216]];
    return T > 1000 ? [[72, 62, 58], [96, 84, 76]] : [[128, 116, 104], [152, 140, 126]];
  }
  function planetPortrait(pl, size = 200) {
    const [c, g] = mkCanvas(size, size);
    const W2 = size * 2, img = g.createImageData(W2, W2), d = img.data, R = W2 * 0.4, cx = W2 / 2, cy = W2 / 2;
    const cls = sizeClass(pl) || 'subnep', [c0, c1] = basePalette(cls, pl.teq), rnd = seeded(pl.name);
    const ph = [rnd() * 6, rnd() * 6, rnd() * 6], craters = cls === 'rocky' ? Array.from({ length: 26 }, () => [rnd() * 2 - 1, rnd() * 2 - 1, 0.04 + rnd() * 0.16, rnd() * 0.5]) : [];
    const tb = measuredTb(pl), glowT = tb ? tb.median : null, glowC = glowT ? kelvinRGB(glowT) : null;
    const glowK = glowT ? Math.min(1.3, Math.pow(glowT / 2600, 4)) : 0;
    const L = [-0.78, -0.18, 0.6], Ln = Math.hypot(...L);
    for (let py = 0; py < W2; py++) for (let px = 0; px < W2; px++) {
      const x = (px - cx) / R, y = (py - cy) / R, r2 = x * x + y * y, i = (py * W2 + px) * 4;
      if (r2 > 1) { d[i + 3] = 0; continue; }
      const z = Math.sqrt(1 - r2), lat = Math.asin(-y), lon = Math.atan2(x, z);
      let m;
      if (cls === 'giant') m = 0.5 + 0.5 * Math.sin(lat * 9 + ph[0] + 0.35 * Math.sin(lon * 3 + lat * 4 + ph[1])) * (0.7 + 0.3 * Math.sin(lat * 23 + ph[2]));
      else if (cls === 'rocky') { m = 0.55 + 0.2 * Math.sin(lon * 5 + ph[0]) * Math.sin(lat * 4 + ph[1]); for (const [a, b, rr, dk] of craters) { const dd = Math.hypot(x - a, y - b); if (dd < rr) m -= dk * (1 - dd / rr); } }
      else m = 0.5 + 0.18 * Math.sin(lat * 5 + ph[0] + 0.2 * Math.sin(lon * 2 + ph[1]));
      m = Math.max(0, Math.min(1, m));
      const nd = Math.max(0, (x * L[0] + -y * L[1] + z * L[2]) / Ln);
      const light = 0.035 + 0.965 * Math.pow(nd, 0.85);
      const limb = cls === 'rocky' ? 0 : Math.pow(1 - z, 3) * 0.35 * Math.min(1, nd * 3);
      for (let k = 0; k < 3; k++) {
        let v = (c0[k] + (c1[k] - c0[k]) * m) * light + limb * [150, 185, 230][k];
        if (glowC) v = v * (1 - 0.35 * glowK * nd) + glowC[k] * glowK * Math.pow(nd, 1.6) * 0.42 * (0.75 + 0.25 * m);
        d[i + k] = Math.min(255, v);
      }
      d[i + 3] = r2 > 0.985 ? Math.round(255 * (1 - r2) / 0.015) : 255;
    }
    const tmp = document.createElement('canvas'); tmp.width = tmp.height = W2; tmp.getContext('2d').putImageData(img, 0, 0);
    g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, W2, W2); g.drawImage(tmp, 0, 0);
    c.setAttribute('aria-label', `Illustrative portrait of ${pl.name}`);
    return c;
  }
  function fact(label, value, basis, note) {
    return [h('dt', {}, label), h('dd', {}, h('span', { class: 'fv' }, value), basis ? tag(basis) : null, note ? h('span', { class: 'cnote' }, note) : null)];
  }
  const fmt = (v, d = 2) => v == null ? null : (+v).toFixed(d);
  const depthLabel = value => `${Math.round(value * 1e6).toLocaleString()} ppm (${(value * 100).toFixed(3)}%)`;
  function planetCard(pl) {
    const tb = measuredTb(pl), sp = pl.spectra || { catalogue: [], transmission: [], emission: [] };
    const facts = [];
    if (pl.rade != null) facts.push(...fact('Radius', `${fmt(pl.rade)} R⊕`, pl.transits ? 'measured' : 'calculated', pl.transits ? null : 'The archive estimates radii for non-transiting planets.'));
    if (pl.mass_e != null) facts.push(...fact(pl.mass_prov && /sin/i.test(pl.mass_prov) ? 'Minimum mass' : 'Mass', `${fmt(pl.mass_e, pl.mass_e < 10 ? 2 : 0)} M⊕`, /estimat|calc/i.test(pl.mass_prov || '') ? 'calculated' : 'measured', pl.mass_prov && pl.mass_prov !== 'Mass' ? `archive: ${pl.mass_prov}` : null));
    if (pl.P != null) facts.push(...fact('Orbit', `${pl.P < 100 ? fmt(pl.P, 3) : fmt(pl.P, 1)} d${pl.a != null ? ` · ${fmt(pl.a, 4)} AU` : ''}${pl.e ? ` · e ${fmt(pl.e)}` : ''}`, 'measured'));
    if (pl.b != null) facts.push(...fact('Impact parameter', fmt(pl.b), 'measured'));
    if (pl.teq != null) facts.push(...fact('Equilibrium temperature', `${Math.round(pl.teq)} K`, 'calculated', 'from stellar values and an assumed albedo'));
    if (pl.insol != null) facts.push(...fact('Irradiation', `${pl.insol >= 100 ? Math.round(pl.insol) : fmt(pl.insol, 1)} × Earth's`, 'calculated'));
    if (tb) facts.push(...fact('Dayside brightness temperature', tb.n > 1 ? `${Math.round(tb.min)}–${Math.round(tb.max)} K (median ${Math.round(tb.median)} K, ${tb.n} bands)` : `${Math.round(tb.median)} K`, 'measured', `eclipse photometry: ${tb.refs.join('; ')}`));
    for (const tr of pl.traits || []) if (tr.key !== 'density' || pl.dens != null) facts.push(...fact(tr.label, tr.value, tr.basis, tr.rule));
    const atm = [];
    const nT = sp.catalogue.filter(x => /trans/i.test(x.type)).length, nE = sp.catalogue.filter(x => /eclip|emis/i.test(x.type)).length;
    if (sp.catalogue.length) {
      const inst = [...new Set(sp.catalogue.map(x => x.instrument))].slice(0, 6).join(', ');
      atm.push(h('p', { class: 'atm' }, `${sp.catalogue.length} published spectra in the archive (${nT} transmission, ${nE} eclipse/emission), from ${inst}${sp.catalogue.length > 6 ? ' and others' : ''}.`));
      if (sp.transmission.length) atm.push(spectrumPlot(sp.transmission, 'transmission', pl.name));
      if (sp.emission.length) atm.push(spectrumPlot(sp.emission, 'emission', pl.name));
      if (sp.skipped) atm.push(h('p', { class: 'cnote' }, `The plot omits ${sp.skipped} archive transmission entries with implausible Rp/R★ values.`));
      const tb2 = h('tbody');
      for (const x of sp.catalogue) tb2.append(h('tr', {}, h('td', {}, x.type), h('td', {}, x.instrument), h('td', { class: 'num' }, x.wl[0] != null ? `${fmt(x.wl[0])}–${fmt(x.wl[1])} µm` : '—'),
        h('td', {}, x.bibcode ? h('a', { href: `https://ui.adsabs.harvard.edu/abs/${encodeURIComponent(x.bibcode)}/abstract`, rel: 'noopener', target: '_blank' }, x.authors) : x.authors)));
      atm.push(h('details', {}, h('summary', {}, 'All published spectra'), h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Type'), h('th', {}, 'Instrument'), h('th', {}, 'Range'), h('th', {}, 'Reference'))), tb2)));
      atm.push(h('p', { class: 'cnote' }, 'The archive tables provide measurements. Follow the paper references for interpretations about the molecules present.'));
    } else {
      atm.push(h('p', { class: 'cnote' }, 'The archive query returned zero atmospheric spectra for this planet on the fetch date.'));
    }
    const glow = tb ? `Dayside glow drawn from the measured brightness temperature (median ${Math.round(tb.median)} K).` : '';
    return h('article', { class: 'planet' },
      h('div', { class: 'pl-head' }, h('figure', { class: 'pl-portrait' }, planetPortrait(pl), h('figcaption', {}, `Illustration: ${sizeClass(pl) ? { rocky: 'rocky-size', subnep: 'sub-Neptune', neptune: 'Neptune-size', giant: 'giant' }[sizeClass(pl)] : 'size unknown'} palette keyed to ${pl.teq ? Math.round(pl.teq) + ' K' : 'unknown temperature'}. ${glow}`)),
        h('div', {}, h('h4', {}, pl.name), h('p', { class: 'rkind' }, `${pl.method || ''}${pl.year ? ', ' + pl.year : ''}${pl.transits ? ' · transits' : ''}`))),
      h('dl', { class: 'facts' }, ...facts),
      h('div', { class: 'atmos' }, h('h5', {}, 'Atmosphere · published observations'), ...atm));
  }
  const REFCOL = ['#f0c27a', '#6ad1c8', '#b99cff', '#ff8fa3', '#b6e06a', '#9fd3ff', '#f2b25c', '#e3906f', '#c9a6ff', '#8fd6a3'];
  function spectrumPlot(pts, kind, name) {
    const NS = 'http://www.w3.org/2000/svg', W2 = 440, H2 = 210, ml = 48, mr = 10, mt = 10, mb = 34;
    const el = (tg, at = {}) => { const e = document.createElementNS(NS, tg); for (const [k, v] of Object.entries(at)) e.setAttribute(k, v); return e; };
    const ok = pts.filter(p => p.depth != null && !p.lim);
    if (!ok.length) return h('p', { class: 'cnote' }, `The ${kind} entries contain only limits.`);
    const wls = ok.map(p => p.wl), lo = Math.log10(Math.min(...wls) * 0.85), hi = Math.log10(Math.max(...wls) * 1.15);
    const ys = ok.flatMap(p => [p.depth + (p.e1 || 0), p.depth - Math.abs(p.e2 || 0)]).sort((a, b) => a - b);
    const q = f => ys[Math.max(0, Math.min(ys.length - 1, Math.round(f * (ys.length - 1))))];
    let y0 = q(0.02), y1 = q(0.98); const pad = (y1 - y0) * 0.12 || 0.01; y0 -= pad; y1 += pad;
    const X = w => ml + (Math.log10(w) - lo) / (hi - lo) * (W2 - ml - mr), Y = v => mt + (1 - (v - y0) / (y1 - y0)) * (H2 - mt - mb);
    const svg = el('svg', { viewBox: `0 0 ${W2} ${H2}`, class: 'plot', role: 'img', 'aria-label': `${name} published ${kind} spectrum, ${ok.length} points` });
    svg.append(el('rect', { class: 'plot-frame', x: ml, y: mt, width: W2 - ml - mr, height: H2 - mt - mb }));
    for (const w of [0.3, 0.5, 1, 2, 3, 5, 10, 20]) if (Math.log10(w) > lo && Math.log10(w) < hi) {
      svg.append(el('line', { class: 'gridline', x1: X(w), x2: X(w), y1: mt, y2: H2 - mb }));
      const t = el('text', { class: 'tick', x: X(w), y: H2 - mb + 14, 'text-anchor': 'middle' }); t.textContent = w; svg.append(t);
    }
    for (let k = 0; k <= 3; k++) { const v = y0 + (y1 - y0) * k / 3; const t = el('text', { class: 'tick', x: ml - 5, y: Y(v) + 4, 'text-anchor': 'end' }); t.textContent = v.toFixed(kind === 'emission' ? 3 : 2); svg.append(t); }
    const xl = el('text', { class: 'axlab', x: ml + (W2 - ml - mr) / 2, y: H2 - 4, 'text-anchor': 'middle' }); xl.textContent = 'Wavelength (µm, log scale)'; svg.append(xl);
    const yl = el('text', { class: 'axlab', transform: `translate(11 ${mt + (H2 - mt - mb) / 2}) rotate(-90)`, 'text-anchor': 'middle' }); yl.textContent = kind === 'emission' ? 'Eclipse depth (%)' : 'Transit depth (%)'; svg.append(yl);
    const refs = [...new Set(ok.map(p => p.ref || 'unattributed'))], col = r => REFCOL[refs.indexOf(r) % REFCOL.length];
    const clip = el('clipPath', { id: `cp-${kind}-${name.replace(/\W/g, '')}` }); clip.append(el('rect', { x: ml, y: mt, width: W2 - ml - mr, height: H2 - mt - mb })); svg.append(clip);
    const gg = el('g', { 'clip-path': `url(#cp-${kind}-${name.replace(/\W/g, '')})` }); svg.append(gg);
    for (const p of ok) {
      const c2 = col(p.ref || 'unattributed'), x = X(p.wl), y = Y(p.depth);
      if (p.e1 != null || p.e2 != null) gg.append(el('line', { x1: x, x2: x, y1: Y(p.depth + (p.e1 || 0)), y2: Y(p.depth - Math.abs(p.e2 || 0)), stroke: c2, 'stroke-opacity': 0.55, 'stroke-width': 1 }));
      gg.append(el(p.from_ratror ? 'rect' : 'circle', p.from_ratror ? { x: x - 2, y: y - 2, width: 4, height: 4, fill: 'none', stroke: c2 } : { cx: x, cy: y, r: 2.4, fill: c2 }));
    }
    const legend = h('p', { class: 'legend' }, ...refs.map(r => { const pt = ok.find(p => (p.ref || 'unattributed') === r); const sw = h('i', {}); sw.style.background = col(r);
      return h('span', {}, sw, pt && pt.url ? h('a', { href: pt.url, rel: 'noopener', target: '_blank' }, r) : r); }));
    const nr = ok.filter(p => p.from_ratror).length;
    return h('figure', { class: 'spec' }, svg, legend, h('figcaption', {}, `The plot shows ${ok.length} ${kind} points from the NASA Exoplanet Archive. Colour identifies the paper, and bars show published uncertainties. ${nr ? `Open squares (${nr}) show (Rp/R★)² from the tabulated radius ratios without error bars. ` : ''}Differences in data reduction can shift the levels reported by each paper.`));
  }
  function hostStarCard(t) {
    const s0 = t.system.star, T = s0.st_teff || 5700;
    const [c, g] = mkCanvas(140, 140); g.fillStyle = '#02030a'; g.fillRect(0, 0, 140, 140); limbPainter(g, 70, 70, 44, T)();
    c.setAttribute('aria-label', `Colour rendition of ${t.system.host}`);
    const f = [];
    if (s0.spt) f.push(...fact('Spectral type', s0.spt, 'measured'));
    if (s0.st_teff) f.push(...fact('Temperature', `${Math.round(s0.st_teff)} K`, 'measured'));
    if (s0.st_rad) f.push(...fact('Radius · mass', `${fmt(s0.st_rad)} R☉ · ${fmt(s0.st_mass)} M☉`, 'measured'));
    if (s0.st_lum != null) f.push(...fact('Luminosity', `${(Math.pow(10, s0.st_lum)).toPrecision(2)} L☉`, 'measured', 'archive log L'));
    if (s0.st_met != null) f.push(...fact('Metallicity', `${s0.st_met >= 0 ? '+' : '−'}${fmt(Math.abs(s0.st_met))} ${s0.metratio || ''}`, 'measured', `${Math.pow(10, s0.st_met).toFixed(2)}× the Sun's heavy-element fraction`));
    if (s0.st_logg != null) f.push(...fact('Surface gravity', `log g ${fmt(s0.st_logg)}`, 'measured'));
    if (s0.st_age != null) f.push(...fact('Age', s0.st_age < 1 ? `${Math.round(s0.st_age * 1000)} Myr` : `${fmt(s0.st_age, 1)} Gyr`, 'measured', s0.st_age < 0.1 ? 'Stars this young often show spots and flares. The disc shows temperature and limb darkening.' : null));
    if (s0.st_rotp != null) f.push(...fact('Rotation', `${fmt(s0.st_rotp, 1)} d`, 'measured'));
    return h('article', { class: 'planet star' }, h('div', { class: 'pl-head' }, h('figure', { class: 'pl-portrait' }, c),
      h('div', {}, h('h4', {}, `Host star · ${t.system.host}`), h('p', { class: 'rkind' }, `The disc approximates a blackbody at ${s0.st_teff ? 'the published temperature' : 'an assumed 5700 K'}. It uses generic limb darkening and an illustrative size.`))),
      h('dl', { class: 'facts' }, ...f));
  }

  function starRendition(t) {
    const s = t.central, T = s.teff || (s.bp_rp != null ? teffFromBpRp(s.bp_rp) : 5700);
    const [c, g] = mkCanvas(400, 190);
    c.setAttribute('aria-label', `Colour rendition of ${t.name} from Gaia photometry`);
    g.fillStyle = '#02030a'; g.fillRect(0, 0, 400, 190);
    limbPainter(g, 110, 95, 58, T)();
    g.fillStyle = 'rgba(232,228,220,.8)'; g.font = '12px ' + fonts.sans;
    const lines = [`Gaia G = ${s.g.toFixed(2)}`, s.bp_rp != null ? `BP − RP = ${s.bp_rp.toFixed(2)}` : 'Gaia BP − RP unavailable',
      s.teff ? `T_eff (GSP-Phot) = ${s.teff} K` : s.bp_rp != null ? `T_eff ≈ ${Math.round(T / 10) * 10} K from BP − RP` : 'Assumed temperature of 5700 K',
      s.plx ? `parallax ${s.plx.toFixed(2)} mas (≈ ${Math.round(1000 / s.plx)} pc)` : ''];
    lines.forEach((l, i) => g.fillText(l, 210, 62 + i * 20));
    const basis = s.teff ? 'the Gaia GSP-Phot temperature'
      : s.bp_rp != null ? 'the temperature estimated from BP − RP (Mucciarelli & Bellazzini 2020 dwarf relation)' : 'an assumed 5700 K';
    return h('div', {}, h('h3', {}, 'Star rendition from Gaia DR3 photometry'), h('figure', {}, c,
      h('figcaption', {}, `The disc uses a blackbody approximation at ${basis} and an illustrative size. The distance estimate uses 1/parallax with zero-point correction omitted. ${t.system_note || 'The Explorer has no planet parameters for this star.'}`)));
  }

  function fieldStatus(t) {
    if (!t.field) return 'The saved inputs contain no Gaia field for this position.';
    if (fields[t.id] === 'error') return 'Gaia sources could not be loaded.';
    return fields[t.id]?.raw ? null : 'Loading Gaia sources…';
  }
  function fieldNotice(t, className) {
    const status = fieldStatus(t);
    if (!status) return null;
    if (fields[t.id] !== 'error') return h('span', { class: className, role: 'status' }, status);
    const retry = h('button', { type: 'button' }, 'Retry Gaia sources');
    retry.addEventListener('click', () => {
      retry.disabled = true;
      loadField(t, { retry: true });
    });
    return h('div', { class: `${className} field-error` }, h('span', { role: 'status' }, status), retry);
  }
  function clusterRendition(t) {
    const wrap = h('div', {}, h('h3', {}, 'Gaia DR3 colour–magnitude diagram'));
    const notice = fieldNotice(t, 'note');
    if (notice) { wrap.append(notice); return wrap; }
    const fs = fields[t.id];
    const W2 = 400, H2 = 320, ml = 40, mb = 30, mt = 10, mr = 10;
    const [c, g] = mkCanvas(W2, H2);
    const xs = fs.bp_rp, ys = fs.g, gmax = t.field.gmax;
    const x0 = -0.4, x1 = 3.2, y0 = Math.min(...ys) - 0.5, y1 = gmax + 0.3;
    const X = v => ml + (v - x0) / (x1 - x0) * (W2 - ml - mr), Y = v => mt + (v - y0) / (y1 - y0) * (H2 - mt - mb);
    g.fillStyle = '#02030a'; g.fillRect(0, 0, W2, H2);
    g.strokeStyle = 'rgba(232,228,220,.2)'; g.strokeRect(ml, mt, W2 - ml - mr, H2 - mt - mb);
    g.fillStyle = 'rgba(232,228,220,.55)'; g.font = '10.5px ' + fonts.sans; g.textAlign = 'center';
    for (let v = 0; v <= 3; v++) g.fillText(v, X(v), H2 - mb + 13);
    g.fillText('BP − RP (mag)', ml + (W2 - ml - mr) / 2, H2 - 4); g.textAlign = 'right';
    for (let v = Math.ceil(y0); v <= y1; v += 2) g.fillText(v, ml - 5, Y(v) + 4);
    g.save(); g.translate(11, mt + (H2 - mt - mb) / 2); g.rotate(-Math.PI / 2); g.textAlign = 'center'; g.fillText('G (mag)', 0, 0); g.restore();
    let n = 0;
    for (let i = 0; i < fs.n; i++) {
      if (xs[i] == null) continue; n++;
      g.fillStyle = fs.col[i]; g.globalAlpha = 0.8; g.beginPath(); g.arc(X(xs[i]), Y(ys[i]), 1.4, 0, 7); g.fill();
    }
    g.globalAlpha = 1;
    c.setAttribute('aria-label', `Colour–magnitude diagram of ${n} Gaia DR3 sources within ${t.field.radius}° of ${t.name}`);
    wrap.append(h('figure', {}, c, h('figcaption', {}, `The diagram shows ${n} Gaia DR3 sources with colour measurements from a query for up to the 6,000 brightest sources with G < ${gmax} within ${t.field.radius}° of ${t.name}. The sample includes field stars. Zoom in on the sky map to see the source positions.`)));
    return wrap;
  }

  // --- sections -----------------------------------------------------------
  const OUTCOME = { not_run: 'Not run', pipeline_check: 'Pipeline check', bounded_null: 'Bounded null', lead: 'Lead', candidate: 'Candidate' };
  const STATE = { passed: 'passed', failed: 'failed', inconclusive: 'inconclusive', not_tested: 'not tested' };
  function attachPlotCrosshair(figure, svg) {
    const { dataset, namespaceURI: ns } = svg;
    const [x0, x1, y0, y1, ml, mt, pw, ph] = ['x0', 'x1', 'y0', 'y1', 'ml', 'mt', 'pw', 'ph'].map(key => Number(dataset[key]));
    if (![x0, x1, y0, y1, ml, mt, pw, ph].every(Number.isFinite) || pw <= 0 || ph <= 0) return;
    const right = ml + pw, bottom = mt + ph;
    const crosshair = document.createElementNS(ns, 'g');
    const vertical = document.createElementNS(ns, 'line');
    const horizontal = document.createElementNS(ns, 'line');
    crosshair.setAttribute('class', 'plot-crosshair');
    crosshair.setAttribute('hidden', '');
    crosshair.setAttribute('aria-hidden', 'true');
    vertical.setAttribute('y1', mt);
    vertical.setAttribute('y2', bottom);
    horizontal.setAttribute('x1', ml);
    horizontal.setAttribute('x2', right);
    crosshair.append(vertical, horizontal);
    svg.append(crosshair);
    svg.setAttribute('tabindex', '0');
    svg.setAttribute('aria-keyshortcuts', 'ArrowLeft ArrowRight Escape');
    const prompt = 'Move the cursor or use the arrow keys to inspect plot coordinates.';
    const readout = h('p', { class: 'plot-readout', 'aria-live': 'polite' }, prompt);
    figure.append(readout);

    let x = ml + pw / 2, y = mt + ph / 2;
    const showAt = (localX, localY) => {
      x = Math.max(ml, Math.min(right, localX));
      y = Math.max(mt, Math.min(bottom, localY));
      const xVal = x0 + (x1 - x0) * (x - ml) / pw;
      const yVal = y0 + (y1 - y0) * (bottom - y) / ph;
      vertical.setAttribute('x1', x);
      vertical.setAttribute('x2', x);
      horizontal.setAttribute('y1', y);
      horizontal.setAttribute('y2', y);
      crosshair.removeAttribute('hidden');
      const time = xVal.toFixed(2).replace('-', '−');
      const coordinate = dataset.plotType === 'fold' ? `Δt ${time} ${dataset.xunit}` : `${dataset.xunit} ${time}`;
      const text = `${coordinate} · flux ${yVal.toFixed(4)}`;
      if (readout.textContent !== text) readout.textContent = text;
    };
    const clear = () => {
      crosshair.setAttribute('hidden', '');
      if (readout.textContent !== prompt) readout.textContent = prompt;
    };
    svg.addEventListener('pointermove', e => {
      const rect = svg.getBoundingClientRect(), box = svg.viewBox.baseVal;
      const css = getComputedStyle(svg);
      const left = parseFloat(css.borderLeftWidth), top = parseFloat(css.borderTopWidth);
      const width = rect.width - left - parseFloat(css.borderRightWidth);
      const height = rect.height - top - parseFloat(css.borderBottomWidth);
      const scale = Math.min(width / box.width, height / box.height);
      const localX = (e.clientX - rect.left - left - (width - box.width * scale) / 2) / scale + box.x;
      const localY = (e.clientY - rect.top - top - (height - box.height * scale) / 2) / scale + box.y;
      if (localX >= ml && localX <= right && localY >= mt && localY <= bottom) showAt(localX, localY);
      else clear();
    });
    svg.addEventListener('pointerleave', clear);
    svg.addEventListener('keydown', e => {
      if (e.key === 'Escape' && !crosshair.hasAttribute('hidden')) {
        e.preventDefault();
        e.stopPropagation();
        clear();
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault();
        showAt(x + (e.key === 'ArrowLeft' ? -1 : 1) * pw / 100, y);
      }
    });
  }

  function recordCard(r) {
    const card = h('article', { class: 'record' },
      h('header', {},
        h('span', { class: `chip st-${r.status}` }, r.status),
        h('span', { class: `chip oc-${r.outcome}` }, OUTCOME[r.outcome] || r.outcome),
        r.evidence ? h('span', { class: 'chip ev' }, r.evidence) : null,
        h('span', { class: 'rdate' }, r.date || 'not run')),
      h('h4', {}, r.title),
      h('p', { class: 'rkind' }, r.kind),
      h('p', {}, r.summary));
    for (const pl of r.plots || []) {
      const f = h('figure', { class: 'rplot' }); f.innerHTML = pl.svg; // built from the record's own CSV by cygnus.skyrecord
      attachPlotCrosshair(f, $('.plot', f));
      const bits = [pl.label + '.', `${pl.n.toLocaleString()} good cadences from ${pl.file}.`];
      if (pl.type === 'fold') bits.push(`Grey marks individual cadences and white marks 6-minute medians.${pl.veto_phase ? ` Shading marks a ±${pl.veto_phase} phase veto window.` : ''}`);
      if (pl.depth) bits.push(`The measured depth is ${depthLabel(pl.depth.value)} (${pl.depth.method}).`);
      f.append(h('figcaption', {}, bits.join(' ')));
      card.append(f);
    }
    if (r.checks && r.checks.length) {
      const tb = h('tbody');
      for (const c of r.checks) tb.append(h('tr', {}, h('td', {}, c.name, c.note ? h('span', { class: 'cnote' }, c.note) : null),
        h('td', {}, h('span', { class: `state s-${c.state}` }, STATE[c.state]), c.reported_as ? h('span', { class: 'cnote' }, `report: “${c.reported_as}”`) : null)));
      const n = st => r.checks.filter(c => c.state === st).length;
      card.append(h('details', { class: 'checks' },
        h('summary', {}, 'Checks ', ...['passed', 'failed', 'inconclusive', 'not_tested'].map(st => h('span', { class: `state s-${st}` }, `${n(st)} ${STATE[st]}`))),
        h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Check'), h('th', {}, 'State'))), tb)));
    }
    const paths = [['Spec', r.spec], ['Report', r.report], ['Search log', r.search_log], ['Record', r._path]].filter(x => x[1]);
    if (paths.length || (r.products || []).length) {
      card.append(h('dl', { class: 'kv' }, ...paths.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)]),
        ...(r.products || []).flatMap((pr, i) => [h('dt', {}, i ? '' : 'Products'), h('dd', {}, `${pr.archive} · ${pr.id}`)])));
    }
    return card;
  }
  function recordsSection(t) {
    const rs = t.records || [];
    return h('section', {}, h('h3', {}, `Analyses · ${rs.length} record${rs.length === 1 ? '' : 's'}`), ...rs.map(recordCard),
      h('p', { class: 'note' }, 'The Explorer copies each check state from the sky_record.json beside its report.'));
  }
  function openCampaign(r, trigger) {
    stopTour();
    setSelected(null);
    clearRend();
    const P = $('#p-body'); P.replaceChildren();
    P.append(h('h2', { id: 'p-title' }, r.title), recordCard(r),
      h('p', { class: 'note' }, 'A campaign needs a recorded target position to appear on the map.'));
    showPanel(trigger);
  }
  // The Gaia rendition uses the survey cutout's recorded centre, field of view and orientation.
  function renderField(t, size = 768) {
    const fs = fields[t.id];
    const c = document.createElement('canvas'); c.width = c.height = size;
    const g = c.getContext('2d');
    g.fillStyle = '#04060b'; g.fillRect(0, 0, size, size);
    const a0 = t.ra * D, d0 = t.dec * D, sd0 = Math.sin(d0), cd0 = Math.cos(d0);
    const pxPerRad = size / (t.image.fov * D);
    const gmax = t.field.gmax, j = fs.raw;
    g.globalCompositeOperation = 'lighter';
    const order = [...fs.g.keys()].sort((x, y) => fs.g[y] - fs.g[x]); // faint first
    for (const i of order) {
      const a = j.ra[i] * D, d = j.dec[i] * D, cosc = sd0 * Math.sin(d) + cd0 * Math.cos(d) * Math.cos(a - a0);
      if (cosc <= 0) continue;
      const xi = Math.cos(d) * Math.sin(a - a0) / cosc, eta = (cd0 * Math.sin(d) - sd0 * Math.cos(d) * Math.cos(a - a0)) / cosc;
      const x = size / 2 - xi * pxPerRad, y = size / 2 - eta * pxPerRad;
      if (x < -60 || x > size + 60 || y < -60 || y > size + 60) continue;
      const dm = Math.max(0, gmax - fs.g[i]), k = size / 768;       // magnitudes brighter than the faintest kept
      const col = starRGB(j.bp_rp[i] == null ? 5600 : teffFromBpRp(Math.max(-0.3, Math.min(4.5, j.bp_rp[i]))), 0.18);
      const Rc = (1.5 + 0.32 * dm + 0.03 * dm * dm) * k, core = Math.min(1, 0.3 + 0.075 * dm);
      let gr = g.createRadialGradient(x, y, 0, x, y, Rc * 1.6);
      gr.addColorStop(0, rgb([255, 255, 255], core)); gr.addColorStop(0.3, rgb(col, core * 0.95)); gr.addColorStop(1, rgb(col, 0));
      g.fillStyle = gr; g.beginPath(); g.arc(x, y, Rc * 1.6, 0, 7); g.fill();
      if (dm > 5) { // Illustrative halo for brighter stars.
        const Rh = Rc * (3 + 0.45 * dm), a = Math.min(0.28, 0.035 * (dm - 5));
        gr = g.createRadialGradient(x, y, Rc * 0.5, x, y, Rh);
        gr.addColorStop(0, rgb(col, a)); gr.addColorStop(0.35, rgb(col, a * 0.35)); gr.addColorStop(1, rgb(col, 0));
        g.fillStyle = gr; g.beginPath(); g.arc(x, y, Rh, 0, 7); g.fill();
      }
    }
    g.globalCompositeOperation = 'source-over';
    // Mark the Gaia query cone when its boundary lies within the frame.
    const rq = t.field.radius / t.image.fov * size;
    if (rq < size * 0.72) {
      g.save(); g.beginPath(); g.rect(0, 0, size, size); g.moveTo(size / 2 + rq, size / 2); g.arc(size / 2, size / 2, rq, 0, 2 * Math.PI, true); g.clip('evenodd');
      g.fillStyle = 'rgba(255,255,255,.035)'; g.fillRect(0, 0, size, size); g.restore();
      g.setLineDash([6, 6]); g.strokeStyle = 'rgba(106,209,200,.5)'; g.lineWidth = size / 768;
      g.beginPath(); g.arc(size / 2, size / 2, rq, 0, 7); g.stroke(); g.setLineDash([]);
    }
    return c;
  }

  function fieldPreview(t, size) {
    const notice = fieldNotice(t, 'empty');
    if (notice) return notice;
    const canvas = renderField(t, size);
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', `Generated rendition of the ${t.name} field from Gaia DR3 sources`);
    return canvas;
  }
  function imageSection(t) {
    const real = h('button', { type: 'button', class: 'pair-item', 'aria-label': `Open the survey image of ${t.name}` },
      h('img', { src: t.image.file, alt: `${t.image.short} image of the ${t.name} field`, loading: 'lazy' }), h('span', { class: 'pair-label' }, 'Survey image'));
    const compare = t.field ? h('button', { type: 'button', class: 'pair-open', id: 'field-compare',
      'aria-label': `Open the Gaia comparison for ${t.name}` }, h('span', { class: 'pair-label' }, 'Gaia DR3 rendition')) : null;
    const generated = compare ? h('div', { class: 'pair-item' },
      h('div', { class: 'field-preview', id: 'field-preview' }, fieldPreview(t, 360)), compare) : null;
    real.addEventListener('click', () => openCompare(t, 'side', real));
    if (compare) {
      compare.hidden = fields[t.id] === 'error';
      compare.addEventListener('click', () => openCompare(t, 'side', compare));
    }
    return h('section', {}, h('h3', {}, 'Survey image and Gaia rendition'), h('div', { class: 'pair' }, real, generated),
      h('div', { class: 'zooms' },
        t.field ? zoomBtn('Compare', b => openCompare(t, 'side', b)) : null,
        t.field ? zoomBtn('Blink', b => openCompare(t, 'blink', b)) : null,
        zoomBtn('Show on sky', () => flyTo(t.ra * D, t.dec * D, t.image.fov * 1.3 * D))),
      h('p', { class: 'note' }, `The ${t.image.source} cutout spans ${angle(t.image.fov)} with north up and east left. ${t.field ? `The Gaia rendition draws sources brighter than G = ${t.field.gmax} at their J2016.0 positions using catalogue brightness and estimated colours. ` : ''}The project retrieved the image on ${t.image.retrieved}. ${t.image.terms}.`));
  }

  // --- comparison viewer ---------------------------------------------------
  let lightbox = null;
  function clearBlink(box) {
    clearInterval(box.timer);
    box.timer = null;
  }
  function openCompare(t, mode, trigger) {
    stopTour();
    closeCompare();
    if (t.field) loadField(t, { retry: true });
    const lb = h('div', { class: 'lightbox', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'lb-title', id: 'lightbox' });
    const real = h('img', { src: t.image.file, alt: `${t.image.short} image of the ${t.name} field` });
    const preview = h('div', {}, fieldPreview(t, 768));
    const A = h('figure', { class: 'lb-a' }, real, h('figcaption', {}, `${t.image.short} · survey years ${/Pan-STARRS/.test(t.image.short) ? '2010–2014' : '1997–2001'}`));
    const B = h('figure', { class: 'lb-b' }, preview,
      t.field ? h('figcaption', {}, `Gaia DR3 rendition · ${t.field.n.toLocaleString()} sources with G < ${t.field.gmax} · J2016.0`) : null);
    const stage = h('div', { class: 'lb-stage' }, A, t.field ? B : null);
    const background = Array.from(document.body.children).filter(el => !el.inert);
    const box = lightbox = { lb, trigger, preview, background, targetId: t.id, timer: null };
    const slider = h('input', { type: 'range', min: '0', max: '100', value: '50', class: 'lb-slider', 'aria-label': 'Swipe position' });
    slider.addEventListener('input', () => stage.style.setProperty('--cut', slider.value + '%'));
    stage.style.setProperty('--cut', '50%');
    const swap = h('button', { type: 'button', class: 'lb-swap' }, 'Switch image');
    swap.addEventListener('click', () => stage.classList.toggle('show-b'));
    const setMode = m => {
      clearBlink(box);
      stage.className = `lb-stage mode-${m}`;
      lb.querySelectorAll('[data-mode]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.mode === m)));
      slider.hidden = m !== 'swipe';
      swap.hidden = m !== 'blink' || !reduceMotion;
      if (m === 'blink' && !reduceMotion) box.timer = setInterval(() => stage.classList.toggle('show-b'), 800);
    };
    const modes = h('div', { class: 'seg', role: 'group', 'aria-label': 'Comparison mode' },
      ...[['side', 'Side by side'], ['swipe', 'Swipe'], ['blink', 'Blink']].map(([m, l]) => {
        const b = h('button', { type: 'button', 'data-mode': m, 'aria-pressed': String(m === mode) }, l);
        b.addEventListener('click', () => setMode(m)); return b;
      }));
    const close = h('button', { type: 'button', class: 'lb-close', 'aria-label': 'Close comparison' }, '×');
    close.addEventListener('click', closeCompare);
    lb.append(h('div', { class: 'lb-card' },
      h('header', {}, h('div', {}, h('p', { class: 'kicker' }, `${angle(t.image.fov)} field · north up, east left`), h('h2', { id: 'lb-title' }, t.name)), t.field ? modes : null, close),
      stage, slider, swap,
      t.field ? h('p', { class: 'note' }, 'Blink alternates the survey cutout with the Gaia rendition at the same scale and orientation. The rendition draws only Gaia catalogue sources above the query’s brightness limit. Nebulosity, galaxies, faint stars, survey artefacts such as diffraction spikes and tile seams, and proper motion between epochs can all produce differences. This comparison is for inspection and provides no detection test.') : null));
    lb.addEventListener('click', e => { if (e.target === lb) closeCompare(); });
    background.forEach(el => { el.inert = true; });
    document.body.append(lb);
    setMode(t.field ? mode : 'single');
    close.focus();
  }
  function closeCompare() {
    if (!lightbox) return;
    const box = lightbox;
    lightbox = null;
    clearBlink(box);
    box.lb.remove();
    box.background.forEach(el => { el.inert = false; });
    restoreFocus(box.trigger);
  }

  function patchSection(t) {
    const box = h('section', {}, h('h3', {}, 'Archive query footprints'));
    if (!t.patches.length && !t.unshaped.length) { box.append(h('p', { class: 'note' }, 'The manifest lists no archive requests for this position.')); return box; }
    const tb = h('tbody');
    for (const p of t.patches) {
      const ok = p.states.drive_only || 0, bad = (p.states.failed || 0) + (p.states.excluded || 0);
      const sw = h('span', { class: 'svc' }); sw.style.borderColor = SVC_COL[p.svc];
      const query = h('button', { type: 'button', class: 'footprint-link', title: p.products.join('\n') }, p.what);
      query.addEventListener('click', () => {
        stopTour();
        flyTo(p.ra * D, p.dec * D, Math.max(0.6 / 60, (p.r ? p.r * 2 : p.w) * 1.8) * D);
      });
      const row = h('tr', {},
        h('td', {}, sw, SKY.services[p.svc] || p.svc),
        h('td', {}, query),
        h('td', { class: 'num' }, p.r ? `r ${angle(p.r)}` : `${angle(p.w)}²`),
        h('td', { class: 'num' }, `${ok}`, bad ? h('span', { class: 'st-failed' }, ` +${bad}✗`) : null));
      tb.append(row);
    }
    box.append(h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Archive'), h('th', {}, 'Query'), h('th', {}, 'Size'), h('th', {}, 'Held'))), tb),
      h('p', { class: 'note' }, 'Footprints use the shapes recorded in the Tier-1 manifest. Select a query to centre the map on its footprint. The ✗ marks failed or excluded requests. Dashed outlines mark footprints with no held products. The manifest lists the checksums for products in private storage.'));
    if (t.unshaped.length) box.append(h('p', { class: 'note' }, `The map omits ${t.unshaped.length} archived request${t.unshaped.length > 1 ? 's' : ''} with no recorded footprint size (${t.unshaped.map(u => u.id).join(', ')}).`));
    return box;
  }
  function sourceSection(t) {
    const d = h('details', {}, h('summary', {}, 'Sources for this panel'));
    const items = [`The position comes from ${t.resolved ? 'docs/tier1_pack/NAME_RESOLUTIONS.json' : 'the associated sky records'} (${t.resolver}, ${t.frame}).`];
    if (t.patches.length || t.unshaped.length) items.push('The archive queries come from docs/tier1_pack/MASTER_MANIFEST.csv.');
    if (t.field) items.push(`The Gaia DR3 field contains ${t.field.n} sources at epoch J2016.0, retrieved ${t.field.retrieved}.\n${t.field.query}`);
    if (t.image) items.push(`The project retrieved the ${t.image.source} image on ${t.image.retrieved}.`);
    if (t.system) items.push('The planet parameters come from the NASA Exoplanet Archive pscomppars table. data/PROVENANCE.json records the query.');
    if (t.dossier) items.push('A published collection includes the lead. Its dossier records the interpretation and evidence limits.');
    if (t.tier_audit) items.push(`docs/colab_runs/${t.tier_audit.run}/TIER_MARKS.json records eligibility and the tier used for the run. The source export dates to ${t.tier_audit.source_utc}.`);
    d.append(h('pre', {}, items.join('\n\n')));
    return h('section', {}, h('h3', {}, 'Provenance'), d);
  }
  function openSources(trigger) {
    stopTour();
    setSelected(null);
    clearRend();
    const P = $('#p-body'); P.replaceChildren();
    P.append(h('h2', { id: 'p-title' }, 'Sources'),
      h('p', {}, 'Project records supply target positions, query footprints and analyses. The map uses the following public catalogue extracts for its background layers and renditions.'));
    const ul = h('ul');
    for (const [k, v] of Object.entries(SKY.provenance)) ul.append(h('li', {}, h('strong', {}, k), ` — ${v.source}. ${v.rows != null ? v.rows + ' rows. ' : ''}Retrieved ${v.retrieved_utc}. ${v.terms || ''}`));
    P.append(ul, h('p', { class: 'note' }, `The map omits ${SKY.unassigned.length} requests without a recorded position, including table schemas, all-sky extracts and service probes (${SKY.unassigned.map(u => u.id).join(', ')}).`),
      h('p', { class: 'note' }, 'The map uses a stereographic projection in ICRS with east to the left. Gaia source positions use epoch J2016.0. Target panels list their recorded epochs. For stars with high proper motion, the closest zoom shows the offset between Gaia and Sesame positions.'));
    showPanel(trigger);
  }

  // ------------------------------------------------------------ boot
  function hashTargetId() {
    try { return decodeURIComponent(location.hash.slice(1)); } catch (_) { return ''; }
  }
  async function boot() {
    for (const k of ['mast', 'gaia', 'skyview', 'irsa', 'legacysurvey']) SVC_COL[k] = css(`--svc-${k}`);
    for (const k of ['analysed', 'planned', 'retrieved', 'failed']) STATUS_COL[k] = css(`--st-${k}`);
    for (const name of ['sans', 'serif', 'mono']) fonts[name] = css(`--${name}`);
    glow = sprite('rgba(255,255,255,1)', 'rgba(255,255,255,.45)', 'rgba(255,255,255,0)', 0.25);
    mwSprite = sprite('rgba(214,220,240,1)', 'rgba(200,205,225,.45)', 'rgba(190,195,215,0)', 0.5);
    GAL_LINE = Array.from({ length: 361 }, (_, i) => galToVec(i * D, 0));
    ECL_LINE = Array.from({ length: 361 }, (_, i) => eclToVec(i * D));
    const response = await fetch('data/sky.json');
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    SKY = await response.json();
    SKY.stars = SKY.stars.map(([ra, dec, V, bv, label]) => ({ v: vec(ra * D, dec * D), V, label, col: rgb(starRGB(bv == null ? 5800 : teffFromBV(Math.max(-0.4, Math.min(2, bv))), 0.5)) }));
    SKY.consts = SKY.consts.map(([, name, ra, dec]) => ({ label: name.toUpperCase().split('').join(' '), v: vec(ra * D, dec * D) }));
    let lo = Infinity, hi = -Infinity;
    const mw = new Float64Array(SKY.mw.length * 4);
    for (const [i, [ra, dec, n]] of SKY.mw.entries()) {
      const log = Math.log(n);
      lo = Math.min(lo, log);
      hi = Math.max(hi, log);
      mw.set(vec(ra * D, dec * D), i * 4);
      mw[i * 4 + 3] = log;
    }
    for (let i = 3; i < mw.length; i += 4) mw[i] = 0.30 * Math.pow((mw[i] - lo) / (hi - lo), 1.7);
    SKY.mw = mw;
    for (const t of SKY.targets) {
      t.v = vec(t.ra * D, t.dec * D);
      if (!t.records && Array.isArray(t.record_refs) && Array.isArray(SKY.records)) {
        t.records = t.record_refs.map(i => SKY.records[i]).filter(Boolean);
      }
      if (t.image) t.image.short = /PanSTARRS|Pan-STARRS/.test(t.image.source) ? 'Pan-STARRS1 DR1 colour' : '2MASS J H Ks colour';
    }
    buildUI(); resize(); setup();
    if (matchMedia('(max-width: 760px)').matches) $('#rail-toggle').setAttribute('aria-expanded', 'false');
    const id = hashTargetId(), t0 = SKY.targets.find(t => t.id === id);
    if (t0) select(t0);
    window.addEventListener('hashchange', () => {
      const id = hashTargetId(), t = SKY.targets.find(t => t.id === id);
      if (t && selected?.id !== t.id) {
        if (lightbox) closeCompare();
        stopTour();
        select(t);
      } else if (!id && (selected || lightbox)) {
        if (lightbox) closeCompare();
        if (selected) closePanel();
      }
    });
  }
  window.addEventListener('resize', resize);
  boot().catch(e => { console.error(e); $('#intro').append(h('p', { class: 'note' }, `The Explorer could not load the sky data (${e.message}).`)); });
})();
