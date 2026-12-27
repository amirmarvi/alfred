// The night behind Alfred: a few slow motes of light, the same light as the logo and the website.
// Quiet on purpose: they drift while Alfred waits, quicken and brighten while it works, and take the
// amber of "needs your decision" while a go-ahead is open. One small 2D canvas, about 1% CPU;
// it stops when the window is hidden and draws a single still frame for reduced motion.

const TAU = Math.PI * 2;

function rng(seed) { // seeded, so the sky is the same every time Alfred opens
  return () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
}

export function startSky(canvas) {
  const ctx = canvas?.getContext("2d");
  if (!ctx) return;
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const body = document.body;
  let w = 0, h = 0, motes = [], raf = 0, last = 0, energy = 0, warm = 0;

  function build() {
    const dpr = Math.min(2, devicePixelRatio || 1);
    w = innerWidth; h = innerHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const r = rng(1912), n = Math.round(Math.min(150, Math.max(70, (w * h) / 9000)));
    motes = Array.from({ length: n }, () => {
      const z = r(); // depth: far motes are small, dim and slow
      return { x: r() * w, y: r() * h, z, a: r() * TAU, s: 0.4 + z * 1.6, tw: r() * TAU, cyan: r() < 0.34 };
    });
  }

  function frame(t) {
    const dt = Math.min(0.05, (t - (last || t)) / 1000); last = t;
    const busy = body.classList.contains("is-busy") || body.dataset.state === "thinking";
    energy += ((busy ? 1 : 0) - energy) * Math.min(1, dt * 1.5);
    warm += ((body.dataset.state === "attention" ? 1 : 0) - warm) * Math.min(1, dt * 2);
    ctx.clearRect(0, 0, w, h);
    const speed = 6 + energy * 22;
    for (const m of motes) {
      m.a += dt * (0.05 + m.z * 0.08) * (1 + energy * 2);
      m.y -= dt * speed * (0.25 + m.z);                 // a slow rise, like dust in lamplight
      m.x += Math.cos(m.a) * dt * (3 + m.z * 5);
      if (m.y < -4) { m.y = h + 4; m.x = (m.x * 7.3) % w; }
      if (m.x < -4) m.x = w + 4; else if (m.x > w + 4) m.x = -4;
      const tw = 0.55 + 0.45 * Math.sin(t / 1000 * (0.6 + m.z) + m.tw);
      const alpha = (0.10 + m.z * 0.38) * tw * (0.75 + energy * 0.5);
      const size = m.s * (1 + energy * 0.25);
      // amber only while Alfred waits for your decision; otherwise cyan and silver
      const c = m.cyan ? [79 + warm * 165, 216 - warm * 20, 255 - warm * 207] : [214 + warm * 30, 232 - warm * 36, 246 - warm * 198];
      const rgb = `${c[0] | 0},${c[1] | 0},${c[2] | 0}`;
      ctx.fillStyle = `rgba(${rgb},${alpha.toFixed(3)})`;
      ctx.beginPath(); ctx.arc(m.x, m.y, size, 0, TAU); ctx.fill();
      if (m.z > 0.82) { // the nearest few get a soft halo
        ctx.fillStyle = `rgba(${rgb},${(alpha * 0.18).toFixed(3)})`;
        ctx.beginPath(); ctx.arc(m.x, m.y, size * 4, 0, TAU); ctx.fill();
      }
    }
    raf = still.matches || document.hidden ? 0 : requestAnimationFrame(frame);
  }

  const go = () => { if (!raf) { last = 0; raf = requestAnimationFrame(frame); } };
  build(); frame(performance.now());
  addEventListener("resize", () => { build(); if (still.matches) frame(performance.now()); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && !still.matches) go(); });
  still.addEventListener?.("change", () => (still.matches ? frame(performance.now()) : go()));
}
