// Alfred's own lock screen (lock.html): a clock, a greeting and four live cards over Alfred's night.
// Read-only and deliberately discreet, since anyone at the locked Mac can read it: no addresses,
// no costs, no commit messages. Timers, not requestAnimationFrame, because WebKit treats a window
// above the lock screen as hidden and stops rAF there.

const args = new URLSearchParams(location.hash.slice(1));
const TOKEN = args.get("t") || "";
if (args.get("main") === "1") document.body.classList.add("main");

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const gb = (b) => (b >= 1e12 ? `${(b / 1e12).toFixed(1)} TB` : `${(b / 1024 ** 3).toFixed(1)} GB`);
const pct = (u, t) => (t ? Math.round((u / t) * 100) : 0);

// ---- clock ----
const faDate = new Intl.DateTimeFormat("fa-IR-u-ca-persian", { weekday: "long", day: "numeric", month: "long" });
function tick() {
  const now = new Date();
  const hm = now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", hour12: false });
  $("time").innerHTML = `${esc(hm)}<span class="sec">${String(now.getSeconds()).padStart(2, "0")}</span>`;
  $("date").textContent = now.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
  $("fa").textContent = faDate.format(now);
  const h = now.getHours();
  part = h < 5 ? "night" : h < 12 ? "morning" : h < 17 ? "afternoon" : h < 22 ? "evening" : "night";
  setTimeout(tick, 1000 - (Date.now() % 1000) + 5);
}
let part = "evening";

// ---- butler's footnotes ----
const QUIPS = [ // the Mac's; the phone swaps in PHONE_QUIPS
  "The Mac is locked. I shall keep watch.",
  "Everything is where you left it, and I intend to keep it so.",
  "Touch ID, if you please. I don't open the door to strangers.",
  "The cave is quiet. Suspiciously so, but quiet.",
  "Should anything catch fire, I'll tell your phone first.",
  "Your containers are fed and watered.",
];
let q = Math.floor(Math.random() * QUIPS.length);
function quip() { $("quip").textContent = QUIPS[q++ % QUIPS.length]; }

// ---- cards ----
function spark(hist) {
  if (!hist?.length) return "";
  const w = 200, h = 38, n = hist.length, pts = hist.map((v, i) => `${((i / (n - 1 || 1)) * w).toFixed(1)},${(h - 2 - (Math.min(100, v) / 100) * (h - 4)).toFixed(1)}`);
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"><defs><linearGradient id="sg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#4FD8FF" stop-opacity=".35"/><stop offset="1" stop-color="#4FD8FF" stop-opacity="0"/></linearGradient></defs>
    <polygon fill="url(#sg)" points="0,${h} ${pts.join(" ")} ${w},${h}"/><polyline fill="none" stroke="#4FD8FF" stroke-width="1.5" points="${pts.join(" ")}"/></svg>`;
}
const meter = (label, used, total, text) => {
  const p = pct(used, total);
  return `<div class="meter"><div class="row"><span>${esc(label)}</span><b>${esc(text ?? `${p}%`)}</b></div><div class="bar"><i class="${p >= 90 ? "hot" : ""}" style="width:${p}%"></i></div></div>`;
};
const ago = (ts) => {
  const s = Date.now() / 1000 - ts;
  return s < 3600 ? `${Math.max(1, Math.round(s / 60))}m` : s < 86400 ? `${Math.round(s / 3600)}h` : `${Math.round(s / 86400)}d`;
};

const CARDS = [
  { when: (d) => d.computer, make: (d) => {
      const c = d.computer, m = c.memory || {}, disk = c.disks?.[0];
      return `<h3>This computer</h3><h2>${esc(c.host || "Mac")}</h2><div class="meters">
        ${meter("Processor", c.cpu ?? 0, 100, `${Math.round(c.cpu ?? 0)}%`)}
        ${m.total ? meter("Memory", m.used, m.total, `${gb(m.used)} of ${gb(m.total)}`) : ""}
        ${disk ? meter("Disk", disk.used, disk.total, `${gb(disk.total - disk.used)} free`) : ""}
        ${c.battery?.percent != null ? meter("Battery", c.battery.percent, 100) : ""}</div>${spark(c.cpu_history)}`;
    } },
  { when: (d) => d.cluster?.reachable, make: (d) => {
      const c = d.cluster, ready = c.nodes.filter((n) => n.ready).length, run = c.phases?.Running ?? 0;
      return `<h3>The city</h3><h2>${esc(c.context || "Kubernetes")}</h2>
        <div class="big">${ready}<small>/ ${c.nodes.length} nodes ready</small></div>
        <div class="meters" style="margin-top:14px">${c.pods ? meter("Pods running", run, c.pods, `${run} of ${c.pods}`) : ""}</div>
        <div class="chips">${c.nodes.slice(0, 10).map((n) => `<span class="${n.ready ? "" : "off"}">${esc(n.name)}</span>`).join("")}</div>
        ${c.warnings ? `<p class="sub" style="margin:10px 0 0">${c.warnings} warning${c.warnings === 1 ? "" : "s"} lately</p>` : ""}`;
    } },
  { when: (d) => d.reminders?.length, make: (d) => `<h3>Coming up</h3><h2>Reminders</h2><ul class="list">${d.reminders.map((r) =>
      `<li><span class="dot ${r.state === "ringing" ? "bad" : ""}"></span><span>${esc(r.text)}</span><time>${r.next ? new Date(r.next * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false }) : "now"}</time></li>`).join("")}</ul>` },
  { when: (d) => d.docker?.total, make: (d) => {
      const k = d.docker;
      return `<h3>Docker</h3><h2>Containers</h2><div class="big">${k.running}<small>/ ${k.total} running</small></div>
        <div class="chips">${k.items.map((c) => `<span class="${c.state === "running" ? "" : "off"}">${esc(c.name)}</span>`).join("")}</div>`;
    } },
  { when: (d) => d.projects?.length, make: (d) => `<h3>The workshop</h3><h2>Projects</h2><ul class="list">${d.projects.slice(0, 5).map((p) =>
      `<li><span class="dot ${p.changed ? "" : ""}" style="${p.changed ? "background:var(--amber);box-shadow:0 0 10px var(--amber)" : ""}"></span><span>${esc(p.name)}</span><em>${p.changed ? `${p.changed} edited · ` : ""}${p.ts ? ago(p.ts) : ""}</em></li>`).join("")}</ul>` },
  { when: (d) => d.alfred, make: (d) => {
      const a = d.alfred, peers = a.peers || [];
      return `<h3>Alfred</h3><h2>${a.health === "ok" ? "All in order" : "Needs a look"}</h2>
        <div class="big">${a.today?.turns ?? 0}<small>conversations today</small></div>
        ${peers.length ? `<div class="chips">${peers.map((p) => `<span class="${p.online ? "" : "off"}">${esc(p.name)}</span>`).join("")}</div>` : `<p class="sub" style="margin:12px 0 0">Engine: ${esc(a.engine)}</p>`}`;
    } },
];

let last = null, seenAt = 0;
function render(d) {
  const picked = CARDS.filter((c) => { try { return c.when(d); } catch { return false; } }).slice(0, 4);
  const box = $("cards");
  box.style.setProperty("--n", picked.length || 1);
  const html = picked.map((c, i) => { try { return `<article class="card" style="--i:${i}">${c.make(d)}</article>`; } catch { return ""; } }).join("");
  if (box.dataset.keys !== String(picked.length)) { box.innerHTML = html; box.dataset.keys = String(picked.length); }
  else [...box.children].forEach((el, i) => { const tmp = document.createElement("div"); tmp.innerHTML = html; const n = tmp.children[i]; if (n) el.innerHTML = n.innerHTML; });

  const a = d.alfred || {}, issues = a.issues?.length || 0;
  $("host").textContent = d.computer?.host ? `· ${d.computer.host}` : "";
  $("topstat").innerHTML = `<span><span class="dot ${a.health === "ok" ? "" : "bad"}"></span>${a.health === "ok" ? "All well" : "Attention"}</span>`
    + (d.cluster?.reachable ? `<span>City <i>${d.cluster.nodes.filter((n) => n.ready).length}/${d.cluster.nodes.length}</i></span>` : "")
    + (d.docker?.total ? `<span>Docker <i>${d.docker.running}/${d.docker.total}</i></span>` : "");
  $("hello").textContent = `Good ${part}. ${issues ? `${issues === 1 ? "One thing wants" : `${issues} things want`} your eye when you're back.` : "All is well in the cave."}`;
}
function seen() {
  const s = Math.round((Date.now() - seenAt) / 1000);
  $("seen").textContent = !seenAt ? "Alfred is watching" : s < 90 ? `Updated ${s}s ago` : `Updated ${ago(seenAt / 1000)} ago`;
}
async function poll() {
  try {
    const r = await fetch("/api/overview", { headers: { Authorization: `Bearer ${TOKEN}` }, cache: "no-store" });
    if (r.ok) { last = await r.json(); seenAt = Date.now(); render(last); }
  } catch { /* the core is restarting: keep the last picture */ }
  setTimeout(poll, 20000);
}

// ---- motes: Alfred's slow light, timer-driven ----
function sky() {
  const cv = $("sky"), ctx = cv.getContext("2d");
  let w, h, motes;
  const build = () => {
    const dpr = Math.min(2, devicePixelRatio || 1);
    w = innerWidth; h = innerHeight; cv.width = w * dpr; cv.height = h * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    let s = 1912; const r = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
    motes = Array.from({ length: Math.round(Math.min(140, (w * h) / 11000)) }, () => { const z = r(); return { x: r() * w, y: r() * h, z, a: r() * 6.28, tw: r() * 6.28, cyan: r() < 0.4 }; });
  };
  let prev = performance.now();
  const frame = () => {
    if (document.body.classList.contains("aod") || document.body.classList.contains("blank")) { prev = performance.now(); setTimeout(frame, 1000); return; }
    const t = performance.now(), dt = Math.min(0.1, (t - prev) / 1000); prev = t;
    ctx.clearRect(0, 0, w, h);
    for (const m of motes) {
      m.a += dt * (0.05 + m.z * 0.08); m.y -= dt * 7 * (0.25 + m.z); m.x += Math.cos(m.a) * dt * (3 + m.z * 5);
      if (m.y < -4) { m.y = h + 4; m.x = (m.x * 7.3) % w; }
      const al = (0.1 + m.z * 0.4) * (0.55 + 0.45 * Math.sin(t / 1000 * (0.6 + m.z) + m.tw));
      ctx.fillStyle = m.cyan ? `rgba(79,216,255,${al.toFixed(3)})` : `rgba(214,232,246,${al.toFixed(3)})`;
      ctx.beginPath(); ctx.arc(m.x, m.y, 0.4 + m.z * 1.6, 0, 6.283); ctx.fill();
    }
    setTimeout(frame, 50);
  };
  build(); addEventListener("resize", build); frame();
}

// ---- the phone (Android's LockActivity opens lock.html#phone=1) ----
// No token and no fetch here: the app hands over its brief of every paired computer (Brief.java)
// through window.AlfredoLock, and calls window.__lock() whenever a fresher one arrives.
const PHONE = args.get("phone") === "1" && window.AlfredoLock;
const PHONE_QUIPS = [
  "The phone is locked. I shall keep watch.",
  "Every computer accounted for, sir.",
  "Your fingerprint, if you please. I don't open the door to strangers.",
  "The cave is quiet. Suspiciously so, but quiet.",
  "Should anything catch fire, you'll hear it from me first.",
];
function phoneRender(b) {
  const pcs = b.computers || [], others = b.others || [], c = b.cluster, rems = b.reminders || [];
  const state = (p) => (!p.online ? "off" : p.health === "ok" && !p.issues ? "" : "bad");
  const mini = (label, v) => v == null ? "" : `<div class="mini"><span>${label}</span><b>${v}%</b><div class="bar"><i class="${v >= 90 ? "hot" : ""}" style="width:${Math.min(100, v)}%"></i></div></div>`;
  const cards = pcs.map((p) => `<article class="card pc ${p.online ? "" : "away"}">
      <div class="pchead"><span class="dot ${state(p)}"></span><h2>${esc(p.name)}</h2><em>${!p.online ? "out of reach" : p.issues ? `${p.issues} issue${p.issues === 1 ? "" : "s"}` : p.health === "ok" ? "all in order" : "needs a look"}</em></div>
      ${p.online || p.cpu != null ? `<div class="minis">${mini("CPU", p.cpu)}${mini("RAM", p.mem)}${mini("Disk", p.disk)}${mini("Battery", p.battery)}</div>` : ""}
      ${!p.online ? `<p class="sub">${p.seen ? `Last heard ${ago(p.seen / 1000)} ago` : "Not heard from yet"}</p>` : p.docker_all ? `<p class="sub">Docker ${p.docker_run}/${p.docker_all} running</p>` : ""}
    </article>`);
  if (c?.nodes) cards.push(`<article class="card"><h3>The city</h3><div class="pchead"><span class="dot ${c.ready < c.nodes ? "bad" : ""}"></span><h2>${esc(c.context || "Kubernetes")}</h2></div>
      <p class="sub">${c.ready}/${c.nodes} nodes ready${c.pods ? ` · ${c.run}/${c.pods} pods running` : ""}${c.warnings ? ` · ${c.warnings} warning${c.warnings === 1 ? "" : "s"}` : ""}${c.stale ? " · as last seen" : ""}</p></article>`);
  if (rems.length) cards.push(`<article class="card"><h3>Coming up</h3><ul class="list">${rems.map((r) =>
      `<li><span class="dot ${r.state === "ringing" ? "bad" : ""}"></span><span>${esc(r.text)}</span><time>${r.next && r.state !== "ringing" ? new Date(r.next * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false }) : "now"}</time></li>`).join("")}</ul></article>`);
  if (others.length) cards.push(`<article class="card"><h3>Also linked</h3><div class="chips" style="margin-top:0">${others.map((o) => `<span class="${o.online ? "" : "off"}">${esc(o.name)}</span>`).join("")}</div></article>`);
  if (!cards.length) cards.push(`<article class="card"><h3>Alfred</h3><p class="sub">Gathering the brief from your computers…</p></article>`);
  const box = $("cards"), html = cards.join("");
  if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }

  const bad = pcs.filter((p) => state(p)).length + (c && c.ready < c.nodes ? 1 : 0);
  const up = pcs.filter((p) => p.online).length;
  $("host").textContent = "";
  $("topstat").innerHTML = `<span><span class="dot ${bad ? "bad" : ""}"></span>${up}/${pcs.length} online</span>`
    + (b.at ? `<span><i>${new Date(b.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })}</i></span>` : "");
  $("hello").textContent = `Good ${part}. ${bad ? `${bad === 1 ? "One thing wants" : `${bad} things want`} your eye.` : "All is well in the cave."}`;
  seenAt = b.at || 0;
  seen();
  aodRender(b, state);
}
// The Always On brief: one dim line per computer, the city if it's unwell or always one line, the next reminder.
function aodRender(b, state) {
  const pcs = b.computers || [], c = b.cluster, r = (b.reminders || [])[0];
  const line = (cls, name, text) => `<div><i class="${cls}"></i><b>${esc(name)}</b><em>${esc(text)}</em></div>`;
  const rows = pcs.slice(0, 4).map((p) => line(state(p), p.name,
    !p.online ? "away" : p.issues ? `${p.issues} issue${p.issues === 1 ? "" : "s"}` : p.cpu != null ? `cpu ${p.cpu}% · ram ${p.mem ?? "–"}%` : "well"));
  if (c?.nodes) rows.push(line(c.ready < c.nodes ? "bad" : "", "City", `${c.ready}/${c.nodes} nodes`));
  if (r) rows.push(line("", r.state === "ringing" || !r.next ? "Now" : new Date(r.next * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }), r.text));
  const html = rows.join("") || `<div><em>Alfred is gathering the brief…</em></div>`;
  if ($("aod-lines").dataset.html !== html) { $("aod-lines").innerHTML = html; $("aod-lines").dataset.html = html; }
}
function aodClock() {
  const now = new Date();
  $("aod-time").textContent = now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", hour12: false });
  $("aod-date").innerHTML = `${esc(now.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }))}<span class="fa" dir="rtl">${esc(faDate.format(now))}</span>`;
  // against burn-in: a few pixels somewhere else each minute
  document.body.style.setProperty("--dx", `${Math.round(Math.random() * 28 - 14)}px`);
  document.body.style.setProperty("--dy", `${Math.round(Math.random() * 40 - 20)}px`);
}
let mode = "full";
function phone() {
  document.body.classList.add("phone");
  window.__mode = (m) => {
    mode = m;
    document.body.classList.toggle("aod", m === "aod");
    document.body.classList.toggle("blank", m === "blank");
    if (m === "aod") aodClock();
  };
  (function minute() { if (mode === "aod") aodClock(); setTimeout(minute, 60000 - (Date.now() % 60000) + 50); })();
  let lastTap = 0;
  addEventListener("click", () => { // the Always On: a double tap opens the full page (single touches in a pocket don't)
    if (mode !== "aod") return;
    const t = Date.now(); if (t - lastTap < 400) window.AlfredoLock.wake(); lastTap = t;
  });
  window.__lock = () => { try { phoneRender(JSON.parse(window.AlfredoLock.brief() || "{}")); } catch { /* keep the last picture */ } };
  window.__lock();
  setInterval(() => { window.AlfredoLock.refresh(); window.__lock(); }, 30000); // Java limits it to every 5 min on the Always On
  // Swipe up (or tap the hint): Android's own PIN / fingerprint takes over; Alfred never opens the phone itself.
  let y0 = null;
  addEventListener("touchstart", (e) => { y0 = e.touches[0].clientY; }, { passive: true });
  addEventListener("touchend", (e) => {
    if (y0 != null && Math.abs(y0 - e.changedTouches[0].clientY) > 70) (mode === "full" ? window.AlfredoLock.unlock() : window.AlfredoLock.wake());
    y0 = null;
  });
  $("unlock").onclick = (e) => { e.stopPropagation(); window.AlfredoLock.unlock(); };
}

tick(); seen(); setInterval(seen, 5000); sky();
if (PHONE) { QUIPS.splice(0, QUIPS.length, ...PHONE_QUIPS); phone(); } else poll();
quip(); setInterval(quip, 45000);
