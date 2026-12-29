// The Drop: a blob of liquid mercury that is Alfred's face and its talk button.
// A closed curve of N points on springs, drawn as polished chrome.
// States: idle (breathes), listening (ripples with voice level), thinking (the
// reflection swirls), speaking (pulses), attention (amber rim: needs approval).

export class Drop {
  constructor(canvas, { onTap } = {}) {
    this.c = canvas;
    this.ctx = canvas.getContext("2d");
    this.N = 72;
    this.off = new Float32Array(this.N); // radial offset, in units of radius
    this.vel = new Float32Array(this.N);
    this.state = "idle";
    this.level = 0;          // 0..1 voice level, smoothed
    this.levelTarget = 0;
    this.BANDS = 16;
    this.bands = new Float32Array(this.BANDS);       // 0..1 live FFT frequency bands, smoothed
    this.bandTarget = new Float32Array(this.BANDS);
    this.hasSpectrum = false;
    this.t = 0;
    this.swirl = 0;
    this.amber = 0;          // 0..1, eased toward attention
    this.press = 0;          // squish while pressed
    this.pressed = false;
    this.drag = null;        // {angle, pull}
    this.health = "ok";
    this._shiver = 0;
    this.onTap = onTap;
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this._bind();
    this._resize();
    new ResizeObserver(() => this._resize()).observe(canvas);
    requestAnimationFrame((ts) => this._frame(ts));
  }

  setState(s) {
    this.state = s;
    if (s !== "listening" && s !== "speaking") {
      this.levelTarget = 0;
      this.hasSpectrum = false;
      this.bandTarget.fill(0);
    }
  }
  // How the world is: "ok" keeps the cool silver film; "warn" warms it; "bad" bruises it red
  // and sends a slow shiver through the metal every few seconds.
  setHealth(h) { this.health = h || "ok"; }
  setLevel(v) { this.levelTarget = Math.max(0, Math.min(1, v)); }
  setSpectrum(arr) {
    if (!arr || !arr.length) { this.hasSpectrum = false; this.bandTarget.fill(0); return; }
    this.hasSpectrum = true;
    const n = arr.length;
    for (let k = 0; k < this.BANDS; k++) {
      const idx = Math.min(n - 1, Math.floor((k / this.BANDS) * n));
      this.bandTarget[k] = Math.max(0, Math.min(1, arr[idx] || 0));
    }
  }

  // A jolt, for moments worth feeling: a message arriving, an approval granted.
  ripple(strength = 0.08) {
    for (let i = 0; i < this.N; i++) this.vel[i] += strength * Math.sin(i * 6 * Math.PI / this.N);
  }

  _resize() {
    const r = this.c.getBoundingClientRect();
    const dpr = Math.min(devicePixelRatio || 1, 3);
    this.c.width = Math.max(1, Math.round(r.width * dpr));
    this.c.height = Math.max(1, Math.round(r.height * dpr));
    this.w = r.width; this.h = r.height; this.dpr = dpr;
  }

  _bind() {
    const c = this.c;
    let start = null;
    const angleOf = (e) => {
      const r = c.getBoundingClientRect();
      return Math.atan2(e.clientY - (r.top + r.height / 2), e.clientX - (r.left + r.width / 2));
    };
    const distOf = (e) => {
      const r = c.getBoundingClientRect();
      return Math.hypot(e.clientX - (r.left + r.width / 2), e.clientY - (r.top + r.height / 2)) / (Math.min(r.width, r.height) * 0.3);
    };
    c.addEventListener("pointerdown", (e) => {
      c.setPointerCapture(e.pointerId);
      this.pressed = true;
      start = { x: e.clientX, y: e.clientY, at: performance.now() };
    });
    c.addEventListener("pointermove", (e) => {
      if (!start) return;
      const moved = Math.hypot(e.clientX - start.x, e.clientY - start.y);
      if (moved > 8) this.drag = { angle: angleOf(e), pull: Math.min(0.55, Math.max(0, distOf(e) - 0.7)) };
    });
    const end = (e) => {
      if (!start) return;
      const moved = Math.hypot(e.clientX - start.x, e.clientY - start.y);
      const dt = performance.now() - start.at;
      this.pressed = false;
      if (this.drag) { // let go of a stretch: it snaps back and wobbles
        const i0 = this._indexAt(this.drag.angle);
        for (let k = -6; k <= 6; k++) this.vel[(i0 + k + this.N) % this.N] -= this.drag.pull * 0.5 * Math.cos(k / 6 * Math.PI / 2);
        this.drag = null;
      }
      if (moved < 12 && dt < 600 && e.type === "pointerup") { this.ripple(0.12); this.onTap?.(); }
      start = null;
    };
    c.addEventListener("pointerup", end);
    c.addEventListener("pointercancel", end);
    c.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this.ripple(0.12); this.onTap?.(); }
    });
  }

  _indexAt(a) { return ((Math.round((a / (2 * Math.PI)) * this.N) % this.N) + this.N) % this.N; }

  _frame(ts) {
    const dt = Math.min(0.05, (ts - (this._last || ts)) / 1000) || 0.016;
    this._last = ts;
    this.t += dt;
    this._step(dt);
    this._draw();
    requestAnimationFrame((t) => this._frame(t));
  }

  _step(dt) {
    const { N, off, vel } = this;
    const calm = this.reduced ? 0.25 : 1;
    this.level += (this.levelTarget - this.level) * Math.min(1, dt * 12);
    const bandRate = Math.min(1, dt * 16);
    for (let k = 0; k < this.BANDS; k++) this.bands[k] += (this.bandTarget[k] - this.bands[k]) * bandRate;
    this.amber += ((this.state === "attention" ? 1 : 0) - this.amber) * Math.min(1, dt * 3);
    this.press += ((this.pressed ? 1 : 0) - this.press) * Math.min(1, dt * 14);
    if (this.health === "bad" && !this.reduced && (this._shiver += dt) > 4.5) { this._shiver = 0; this.ripple(0.05); }
    const spin = this.state === "thinking" ? 2.4 : this.state === "speaking" ? 0.9 + this.level * 1.1 : 0.25;
    this.swirl += dt * spin * calm;

    for (let i = 0; i < N; i++) {
      const a = (i / N) * Math.PI * 2;
      let target = 0;
      // breathing: two slow waves that never quite repeat
      target += 0.018 * Math.sin(this.t * 0.9 + a * 2) + 0.012 * Math.sin(this.t * 0.53 - a * 3);
      if (this.state === "listening") {
        if (this.hasSpectrum) {
          const sym = Math.abs((i / N) * 2 - 1);
          const pos = sym * (this.BANDS - 1), lo = Math.floor(pos), hi = Math.min(this.BANDS - 1, lo + 1);
          const e = this.bands[lo] * (1 - (pos - lo)) + this.bands[hi] * (pos - lo);
          target += e * 0.19 + this.level * 0.05 * Math.sin(a * 4 + this.t * 8);
        } else {
          target += this.level * 0.16 * Math.sin(a * 5 + this.t * 9) + this.level * 0.06;
        }
      } else if (this.state === "thinking") {
        target += 0.035 * Math.sin(a * 3 - this.t * 4);
      } else if (this.state === "speaking") {
        if (this.hasSpectrum) {
          const sym = Math.abs((i / N) * 2 - 1);
          const pos = sym * (this.BANDS - 1), lo = Math.floor(pos), hi = Math.min(this.BANDS - 1, lo + 1);
          const e = this.bands[lo] * (1 - (pos - lo)) + this.bands[hi] * (pos - lo);
          target += e * 0.15 + this.level * 0.04 * Math.cos(a * 3 - this.t * 6);
        } else {
          const beat = Math.max(0, Math.sin(this.t * 7.5)) ** 3;
          target += 0.05 * beat + 0.02 * Math.sin(a * 4 + this.t * 5);
        }
      } else if (this.state === "attention") {
        target += 0.03 * Math.sin(this.t * 3);
      }
      if (this.drag) {
        const d = Math.atan2(Math.sin(a - this.drag.angle), Math.cos(a - this.drag.angle));
        target += this.drag.pull * Math.exp(-(d * d) / 0.12);
      }
      target -= this.press * 0.07;
      target *= calm;
      // spring toward target, plus coupling to neighbours (surface tension)
      const l = off[(i - 1 + N) % N], r = off[(i + 1) % N];
      const acc = (target - off[i]) * 90 + (l + r - 2 * off[i]) * 140;
      vel[i] = (vel[i] + acc * dt) * Math.pow(0.02, dt);
    }
    for (let i = 0; i < N; i++) off[i] += vel[i] * dt;
  }

  _draw() {
    const { ctx, dpr, w, h, N, off } = this;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.3;
    const dark = true; // Alfred lives at night

    const pts = [];
    for (let i = 0; i < N; i++) {
      const a = (i / N) * Math.PI * 2;
      const rr = R * (1 + off[i]) * (1 + this.press * 0.04 * Math.sin(a * 2 + Math.PI / 2));
      pts.push([cx + Math.cos(a) * rr, cy + Math.sin(a) * rr * (1 - this.press * 0.05)]);
    }
    const path = new Path2D();
    for (let i = 0; i < N; i++) { // smooth closed curve through midpoints
      const p = pts[i], q = pts[(i + 1) % N];
      const mx = (p[0] + q[0]) / 2, my = (p[1] + q[1]) / 2;
      if (i === 0) path.moveTo(mx, my); else path.quadraticCurveTo(p[0], p[1], mx, my);
    }
    const p0 = pts[0], q0 = pts[1];
    path.quadraticCurveTo(p0[0], p0[1], (p0[0] + q0[0]) / 2, (p0[1] + q0[1]) / 2);

    // contact shadow, so it sits on the surface instead of floating as a sticker
    ctx.save();
    const sh = ctx.createRadialGradient(cx, cy + R * 1.18, 0, cx, cy + R * 1.18, R * 1.1);
    sh.addColorStop(0, dark ? "rgba(0,0,0,.55)" : "rgba(28,31,43,.22)");
    sh.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = sh;
    ctx.beginPath(); ctx.ellipse(cx, cy + R * 1.18, R * 1.05, R * 0.2, 0, 0, Math.PI * 2); ctx.fill();
    ctx.restore();

    // chrome: an environment "horizon" reflected in the metal, rotated by the swirl
    ctx.save();
    ctx.clip(path);
    const sw = Math.sin(this.swirl) * 0.35;
    const g = ctx.createLinearGradient(cx - R * sw, cy - R, cx + R * sw, cy + R);
    if (dark) {
      // obsidian: black glass with a gunmetal sheen, lit from above by the moon
      // an energy core: deep glass with cold blue light caught at top and bottom
      g.addColorStop(0.00, "#E0E7FF"); g.addColorStop(0.24, "#4F5A8E");
      g.addColorStop(0.46, "#161925"); g.addColorStop(0.56, "#0B0D14");
      g.addColorStop(0.80, "#2C3354"); g.addColorStop(1.00, "#818CF8");
    } else {
      g.addColorStop(0.00, "#FFFFFF"); g.addColorStop(0.32, "#C4CAD6");
      g.addColorStop(0.48, "#4A5162"); g.addColorStop(0.54, "#262A36");
      g.addColorStop(0.78, "#8C93A3"); g.addColorStop(1.00, "#EEF0F5");
    }
    ctx.fillStyle = g;
    ctx.fillRect(cx - R * 2, cy - R * 2, R * 4, R * 4);

    // thin-film iridescence near the rim: the only colour the metal has
    if (ctx.createConicGradient) {
      const cg = ctx.createConicGradient(this.swirl * 0.6, cx, cy);
      const film = this.health === "bad" ? ["#F87171", "#F5B8D9", "#EF4444", "#F87171"]
        : this.health === "warn" ? ["#FBBF24", "#C4B5FD", "#F5B8D9", "#FBBF24"]
        : ["#818CF8", "#1E2235", "#A5B4FC", "#818CF8"];
      film.forEach((col, k) => cg.addColorStop(k / (film.length - 1), col));
      ctx.globalCompositeOperation = "soft-light";
      ctx.globalAlpha = 0.45 + this.level * 0.35;
      ctx.fillStyle = cg;
      ctx.fill(path);
      ctx.globalCompositeOperation = "source-over";
      ctx.globalAlpha = 1;
    }

    // a window reflection: the bright highlight that makes it read as liquid
    const hx = cx - R * 0.38 + Math.cos(this.swirl) * R * 0.08, hy = cy - R * 0.45;
    const hl = ctx.createRadialGradient(hx, hy, 0, hx, hy, R * 0.55);
    hl.addColorStop(0, "rgba(235,240,250,.78)"); hl.addColorStop(0.35, "rgba(235,240,250,.22)"); hl.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = hl;
    ctx.beginPath(); ctx.ellipse(hx, hy, R * 0.42, R * 0.22, -0.5, 0, Math.PI * 2); ctx.fill();
    ctx.restore();

    // rim: hairline edge; warms to amber when Alfred needs a decision
    ctx.save();
    ctx.lineWidth = 1.25;
    const a = this.amber;
    ctx.strokeStyle = a > 0.01 ? `rgba(245,158,11,${0.30 + 0.65 * a})` : (dark ? `rgba(129,140,248,${0.35 + this.level * 0.5})` : "rgba(28,31,43,.18)");
    if (a > 0.01) { ctx.shadowColor = "rgba(245,158,11,.7)"; ctx.shadowBlur = 18 * a; ctx.lineWidth = 1.25 + 1.5 * a; }
    else if (dark) { ctx.shadowColor = "rgba(129,140,248,.75)"; ctx.shadowBlur = 10 + this.level * 22; }
    ctx.stroke(path);
    ctx.restore();

    // audio-reactive harmonic halo: blooms outside the liquid chrome during live voice in/out
    const fallbackSpeak = (this.state === "speaking" && !this.hasSpectrum) ? (0.32 + 0.34 * (Math.max(0, Math.sin(this.t * 7.5)) ** 2)) : 0;
    const energy = Math.min(1, Math.max(this.level * 1.45, fallbackSpeak));
    if (!this.reduced && (this.state === "listening" || this.state === "speaking") && energy > 0.04) {
      ctx.save();
      const hpts = [];
      for (let i = 0; i < N; i++) {
        const a = (i / N) * Math.PI * 2;
        const sym = Math.abs((i / N) * 2 - 1);
        const pos = sym * (this.BANDS - 1), lo = Math.floor(pos), hi = Math.min(this.BANDS - 1, lo + 1);
        const b = this.hasSpectrum
          ? (this.bands[lo] * (1 - (pos - lo)) + this.bands[hi] * (pos - lo))
          : energy * (0.55 + 0.45 * Math.sin(a * 6 + this.t * 7));
        const hr = R * (1.16 + 0.24 * b + 0.05 * energy);
        hpts.push([cx + Math.cos(a) * hr, cy + Math.sin(a) * hr]);
      }
      const halo = new Path2D();
      for (let i = 0; i < N; i++) {
        const p = hpts[i], q = hpts[(i + 1) % N];
        const mx = (p[0] + q[0]) / 2, my = (p[1] + q[1]) / 2;
        if (i === 0) halo.moveTo(mx, my); else halo.quadraticCurveTo(p[0], p[1], mx, my);
      }
      const hp0 = hpts[0], hq0 = hpts[1];
      halo.quadraticCurveTo(hp0[0], hp0[1], (hp0[0] + hq0[0]) / 2, (hp0[1] + hq0[1]) / 2);
      ctx.lineWidth = 1.15;
      ctx.strokeStyle = this.state === "speaking"
        ? `rgba(165,180,252,${(0.20 + 0.48 * energy).toFixed(3)})`
        : `rgba(129,140,248,${(0.20 + 0.52 * energy).toFixed(3)})`;
      ctx.shadowColor = "rgba(129,140,248,.55)";
      ctx.shadowBlur = 12 * energy;
      ctx.stroke(halo);
      ctx.restore();
    }
  }
}
