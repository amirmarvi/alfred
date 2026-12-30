// Project maps and My day (core/alfredo/atlas.py, coach.py): each project as a picture you can walk through, and one main
// thing a day. The diagrams are plain HTML cards over SVG lines, so every part can be reached with the keyboard and read aloud.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const many = (n, one, more = one + "s") => `${n} ${n === 1 ? one : more}`;
const ago = (at) => { const d = Math.floor((Date.now() / 1000 - at) / 86400); return !at ? "never" : d < 1 ? "today" : d === 1 ? "yesterday" : d < 60 ? `${d} days ago` : `${Math.round(d / 30)} months ago`; };
const STATUS = { done: "Done", doing: "In progress", stuck: "Stuck", todo: "To do", unknown: "Not clear" };
const BY = { you: "Your ideas", alfred: "Alfred's ideas", scout: "From the internet" };
const BUSY = { read: "Reading the project", scout: "Looking on the internet", prepare: "Preparing the draft" };
const VIEWS = { map: "Map", ideas: "Ideas", path: "Path", state: "State", scout: "Scout", drafts: "Drafts" };
const DAYS = { mon: "Monday", tue: "Tuesday", wed: "Wednesday", thu: "Thursday", fri: "Friday", sat: "Saturday", sun: "Sunday" };
// a shape for each status, so it can be told without colour
const mark = (s) => `<svg class="at-mark ${s}" viewBox="0 0 16 16" aria-hidden="true">${{
  done: `<circle cx="8" cy="8" r="7" class="f"/><path d="M4.8 8.3l2.2 2.2 4.2-4.6" class="c"/>`, doing: `<circle cx="8" cy="8" r="6.2"/><path d="M8 4a4 4 0 010 8z" class="f"/>`,
  stuck: `<path d="M8 1.6l6.6 12H1.4z"/><path d="M8 6.2v3.4M8 11.4v.6"/>`, todo: `<circle cx="8" cy="8" r="6.2"/>`, unknown: `<circle cx="8" cy="8" r="6.2" stroke-dasharray="2.2 2.4"/>` }[s]}</svg>`;

// ---------------------------------------------------------------- where things go
// Left to right by what feeds what (top to bottom on a narrow screen); a loop in the links is cut where it closes.
function layers(nodes, links, bends) {
  const out = new Map(nodes.map((n) => [n.id, []])), state = {}, depth = {}, use = [];
  links.forEach((k) => out.get(k.a)?.push(k.b));
  const walk = (id) => { state[id] = 1; for (const b of out.get(id)) { if (state[b] === 1) continue; use.push([id, b]); if (!state[b]) walk(b); } state[id] = 2; };
  nodes.forEach((n) => state[n.id] || walk(n.id));  // in the map's own order: it begins where the project begins
  nodes.forEach((n) => (depth[n.id] = 0));
  for (let i = 0, moved = true; moved && i <= nodes.length; i++) { moved = false; for (const [a, b] of use) if (depth[b] < depth[a] + 1) { depth[b] = depth[a] + 1; moved = true; } }
  const fed = new Set(use.map((e) => e[1])), feeds = (id) => use.filter((e) => e[0] === id).map((e) => depth[e[1]]);
  nodes.forEach((n) => { if (!fed.has(n.id) && feeds(n.id).length) depth[n.id] = Math.min(...feeds(n.id)) - 1; });  // beside what they feed, not all in the first column
  const rows = []; nodes.forEach((n) => (rows[depth[n.id]] ||= []).push(n.id));
  if (bends) for (const [a, b] of [...use]) {  // a line past other columns gets its own lane there, so it never runs behind a card
    if (depth[b] - depth[a] < 2) continue;
    let from = a; use.splice(use.findIndex((e) => e[0] === a && e[1] === b), 1);
    const via = bends[`${a}>${b}`] = []; for (let d = depth[a] + 1; d < depth[b]; d++) { const id = `~${a}>${b}>${d}`; rows[d].push(id); via.push(id); use.push([from, id]); from = id; } use.push([from, b]);
  }
  const at = {}; rows.forEach((r) => r.forEach((id, i) => (at[id] = i)));
  for (let turn = 0; turn < 6; turn++) {  // neighbours side by side: fewer lines cross
    const list = turn % 2 ? [...rows].reverse() : rows;
    for (const r of list) {
      const mid = (id) => { const near = use.filter(([a, b]) => (turn % 2 ? a : b) === id).map(([a, b]) => at[turn % 2 ? b : a]); return near.length ? near.reduce((x, y) => x + y, 0) / near.length : at[id]; };
      const want = Object.fromEntries(r.map((id) => [id, mid(id)])); r.sort((a, b) => want[a] - want[b]); r.forEach((id, i) => (at[id] = i));
    }
  }
  return rows.filter(Boolean);
}
function place(nodes, links, saved, room) {
  const W = 212, H = 104, tall = room < 900, pos = {}, rows = [], bends = {};
  if (!tall) {
    const cols = layers(nodes, links, bends), size = (id) => (id[0] === "~" ? 26 : H + 30);
    cols.forEach((r, x) => { let y = -r.reduce((s, id) => s + size(id), 0) / 2; r.forEach((id) => { pos[id] = [x * (W + 68), y + (id[0] === "~" ? 13 : 15)]; y += size(id); }); });
    Object.entries(saved || {}).forEach(([id, p]) => { if (pos[id]) pos[id] = [...p]; });
    return { pos, W, H, tall, bends: Object.fromEntries(Object.entries(bends).map(([k, via]) => [k, via.map((id) => pos[id])])) };
  }
  for (const r of layers(nodes, links)) for (let i = 0, most = 2; i < r.length; i += most) rows.push(r.slice(i, i + most));
  const wide = Math.max(...rows.map((r) => r.length));
  rows.forEach((r, x) => r.forEach((id, i) => {
    const off = (wide - r.length) / 2 + i;
    pos[id] = [off * (W + 16), x * (H + 56)];
  }));
  return { pos, W, H, tall, bends };
}
function tree(p, room) {  // ideas: the project in the middle, a branch for each origin, ideas under ideas
  const kids = (id) => p.ideas.filter((i) => (i.parent || "") === id), one = room < 900, H = 62, W = one ? 220 : 236, nodes = [], links = [];
  const branch = (by, side) => {
    const roots = kids("").filter((i) => i.by === by); if (!roots.length) return null;
    let y = 0; const rows = [];
    const walk = (i, d) => { if (one) { rows.push({ i, d, y }); y += H + 14; kids(i.id).forEach((k) => walk(k, d + 1)); return; } const mine = kids(i.id), from = y; mine.forEach((k) => walk(k, d + 1)); if (!mine.length) y += H + 14; const mid = mine.length ? (from + y - H - 14) / 2 : from; rows.push({ i, d, y: mid }); };
    roots.forEach((r) => walk(r, 1));
    return { by, side, rows, h: y };
  };
  const all = [branch("you", 1), branch("alfred", one ? 1 : -1), branch("scout", one ? 1 : -1)].filter(Boolean), gap = 34;
  const total = (s) => all.filter((b) => b.side === s).reduce((n, b) => n + b.h + gap, -gap), high = Math.max(total(1), total(-1), H);
  const X = (d) => 26 + d * 30;
  nodes.push({ id: "root", x: one ? 0 : -100, y: one ? -96 : high / 2 - 28, w: 200, h: 56, cls: "root", html: `<span dir="auto">${esc(p.name)}</span>` });
  for (const s of [1, -1]) {
    let y = (high - total(s)) / 2;
    for (const b of all.filter((z) => z.side === s)) {
      if (one) y += 26;
      const bx = one ? 8 : s * 150 - (s < 0 ? 150 : 0), by = one ? y - 34 : y + b.h / 2 - 24;
      nodes.push({ id: "by-" + b.by, x: bx, y: by, w: 150, h: 34, cls: "branch", html: BY[b.by] }); links.push({ a: "root", b: "by-" + b.by });
      for (const r of b.rows) {
        nodes.push({ id: r.i.id, x: one ? X(r.d) : s > 0 ? 340 + (r.d - 1) * (W + 44) : -340 - W - (r.d - 1) * (W + 44), y: y + r.y, w: W, h: H, idea: r.i });
        links.push({ a: r.i.parent && p.ideas.some((x) => x.id === r.i.parent) ? r.i.parent : "by-" + b.by, b: r.i.id });
      }
      y += b.h + gap;
    }
  }
  return { nodes, links, one };
}

// ---------------------------------------------------------------- a surface to walk on: drag, wheel, pinch, keys
function surface(el, { nodes, links, tall, bends = {}, onPick, onMove, picked, view }) {
  el.innerHTML = `<div class="at-stage" tabindex="0" role="group" aria-label="Diagram. Arrow keys move it, plus and minus zoom."><div class="at-world"><svg class="at-lines" aria-hidden="true"></svg>${nodes.map((n) =>
    `<${n.cls === "root" || n.cls === "branch" ? "div" : `button type="button" aria-pressed="${picked === n.id}"`} class="at-node ${n.cls || ""}" data-n="${esc(n.id)}" style="width:${n.w}px;height:${n.h}px">${n.html}</${n.cls === "root" || n.cls === "branch" ? "div" : "button"}>`).join("")}</div></div>
    <div class="at-zoom"><button type="button" data-z="in" aria-label="Closer">+</button><button type="button" data-z="out" aria-label="Further">−</button><button type="button" data-z="fit">Fit</button></div>`;
  const stage = el.querySelector(".at-stage"), world = el.querySelector(".at-world"), svg = el.querySelector("svg.at-lines"), by = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const box = Object.fromEntries([...el.querySelectorAll("[data-n]")].map((b) => [b.dataset.n, b]));
  let v = { x: 0, y: 0, k: 1 };
  const show = () => { world.style.transform = `translate(${v.x}px, ${v.y}px) scale(${v.k})`; Object.assign(view, v, { set: true }); };
  const curve = (a, b) => {
    const via = bends[`${a.id}>${b.id}`];
    if (via?.length && b.x > via.at(-1)[0] && a.x < via[0][0]) {  // along its lanes
      let x = a.x + a.w, y = a.y + a.h / 2, d = `M${x} ${y}`; const to = (x2, y2) => { const m = (x + x2) / 2; d += `C${m} ${y} ${m} ${y2} ${x2} ${y2}`; x = x2; y = y2; };
      for (const [l, t] of via) { to(l, t); d += `H${l + a.w}`; x = l + a.w; } to(b.x, b.y + b.h / 2); return d;
    }
    if (tall === "tree") { const x1 = a.x + 14, y1 = a.y + a.h, y2 = b.y + b.h / 2; return `M${x1} ${y1}V${y2 - 8}Q${x1} ${y2} ${x1 + 8} ${y2}H${b.x}`; }
    if (tall) { const x1 = a.x + a.w / 2, x2 = b.x + b.w / 2, down = b.y >= a.y, y1 = down ? a.y + a.h : a.y, y2 = down ? b.y : b.y + b.h, m = (y1 + y2) / 2; return `M${x1} ${y1}C${x1} ${m} ${x2} ${m} ${x2} ${y2}`; }
    if (b.x + b.w < a.x) {  // back to the beginning: around the outside, below everything
      const x1 = a.x + a.w, y1 = a.y + a.h / 2, x2 = b.x, y2 = b.y + b.h / 2, low = Math.max(...nodes.map((n) => n.y + n.h)) + 26, r = 12;
      return `M${x1} ${y1}h8q${r} 0 ${r} ${r}V${low - r}q0 ${r} ${-r} ${r}H${x2 - 8}q${-r} 0 ${-r} ${-r}V${y2 + r}q0 ${-r} ${r} ${-r}h8`;
    }
    const on = b.x + b.w / 2 >= a.x + a.w / 2, x1 = on ? a.x + a.w : a.x, x2 = on ? b.x : b.x + b.w, y1 = a.y + a.h / 2, y2 = b.y + b.h / 2, d = Math.max(28, Math.abs(x2 - x1) / 2) * (on ? 1 : -1);
    return `M${x1} ${y1}C${x1 + d} ${y1} ${x2 - d} ${y2} ${x2} ${y2}`;
  };
  const lines = () => {
    const near = picked && new Set([picked]);
    svg.innerHTML = links.map((k) => by[k.a] && by[k.b] ? `<path d="${curve(by[k.a], by[k.b])}" class="${near && (k.a === picked || k.b === picked) ? "on" : ""}"/>${k.why && (k.a === picked || k.b === picked) ? `<text x="${(by[k.a].x + by[k.a].w / 2 + by[k.b].x + by[k.b].w / 2) / 2}" y="${(by[k.a].y + by[k.b].y) / 2 + by[k.a].h / 2 - 7}">${esc(k.why)}</text>` : ""}` : "").join("");
  };
  const put = (n) => { box[n.id].style.transform = `translate(${n.x}px, ${n.y}px)`; };
  const span = () => ({ l: Math.min(...nodes.map((n) => n.x)), t: Math.min(...nodes.map((n) => n.y)), r: Math.max(...nodes.map((n) => n.x + n.w)), b: Math.max(...nodes.map((n) => n.y + n.h)) });
  const fit = () => {
    const s = span(), w = stage.clientWidth, h = stage.clientHeight, pad = w < 700 ? 16 : 44, k = Math.min(1.1, (w - pad * 2) / (s.r - s.l), (h - pad * 2) / (s.b - s.t)), small = w < 700 ? .72 : .58;
    v.k = Math.max(k, small); v.x = (w - (s.l + s.r) * v.k) / 2; v.y = (h - (s.t + s.b) * v.k) / 2;
    if ((s.b - s.t) * v.k > h - pad * 2) v.y = pad - s.t * v.k;   // too big to fit: begin at the beginning
    if ((s.r - s.l) * v.k > w - pad * 2) v.x = pad - s.l * v.k;
    show();
  };
  const zoom = (by, cx = stage.clientWidth / 2, cy = stage.clientHeight / 2) => { const k = Math.min(2, Math.max(.3, v.k * by)); v.x = cx - (cx - v.x) * (k / v.k); v.y = cy - (cy - v.y) * (k / v.k); v.k = k; show(); };
  nodes.forEach(put); lines();
  if (view.set) { v = { x: view.x, y: view.y, k: view.k }; show(); } else fit();
  const chosen = by[picked];
  if (chosen) {  // the side page took some of the room: keep the chosen one in sight
    const x = v.x + chosen.x * v.k, over = x + chosen.w * v.k + 16 - stage.clientWidth; if (over > 0) { v.x -= over; show(); } else if (x < 16) { v.x += 16 - x; show(); }
  }
  const xy = (e) => { const r = stage.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  const down = new Map(); let drag = null, far = 0, span0 = 0;
  stage.onpointerdown = (e) => {
    if (e.button) return;
    down.set(e.pointerId, xy(e)); far = 0; const n = e.target.closest("[data-n]"); drag = onMove && n && down.size === 1 && e.pointerType !== "touch" ? by[n.dataset.n] : null;
    if (down.size === 2) { const [a, b] = [...down.values()]; span0 = Math.hypot(a[0] - b[0], a[1] - b[1]); }
  };
  stage.onpointermove = (e) => {
    const was = down.get(e.pointerId); if (!was) return;
    const now = xy(e); far += Math.hypot(now[0] - was[0], now[1] - was[1]); down.set(e.pointerId, now);
    if (far < 5) return;
    if (!stage.hasPointerCapture(e.pointerId)) { stage.setPointerCapture(e.pointerId); stage.classList.add("moving"); }
    if (down.size === 2) { const [a, b] = [...down.values()], s = Math.hypot(a[0] - b[0], a[1] - b[1]); if (span0) zoom(s / span0, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2); span0 = s; return; }
    if (drag) { drag.x += (now[0] - was[0]) / v.k; drag.y += (now[1] - was[1]) / v.k; put(drag); lines(); } else { v.x += now[0] - was[0]; v.y += now[1] - was[1]; show(); }
  };
  stage.onpointerup = stage.onpointercancel = (e) => { if (!down.delete(e.pointerId)) return; stage.classList.remove("moving"); if (drag && far >= 5) onMove(drag.id, [Math.round(drag.x), Math.round(drag.y)]); drag = null; };
  stage.onclick = (e) => { if (far >= 5) { far = 0; return; } const n = e.target.closest("button[data-n]"); onPick(n ? n.dataset.n : ""); };
  stage.addEventListener("wheel", (e) => { e.preventDefault(); const [x, y] = xy(e); if (e.ctrlKey || !e.deltaX && Math.abs(e.deltaY) >= 40) zoom(Math.exp(-e.deltaY * (e.ctrlKey ? .01 : .0016)), x, y); else { v.x -= e.deltaX; v.y -= e.deltaY; show(); } }, { passive: false });
  stage.onkeydown = (e) => {
    const step = { ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60] }[e.key];
    if (step) { v.x += step[0]; v.y += step[1]; show(); } else if (e.key === "+" || e.key === "=") zoom(1.2); else if (e.key === "-") zoom(1 / 1.2); else if (e.key === "0") fit(); else return;
    e.preventDefault();
  };
  stage.addEventListener("focusin", (e) => {  // reached with Tab: bring it into sight
    const n = by[e.target.dataset?.n]; if (!n || !e.target.matches(":focus-visible")) return; stage.scrollTo(0, 0);
    const x = v.x + n.x * v.k, y = v.y + n.y * v.k; if (x < 10 || y < 10 || x + n.w * v.k > stage.clientWidth - 10 || y + n.h * v.k > stage.clientHeight - 10) { v.x += stage.clientWidth / 2 - x - n.w * v.k / 2; v.y += stage.clientHeight / 2 - y - n.h * v.k / 2; show(); }
  });
  el.querySelectorAll("[data-z]").forEach((b) => (b.onclick = () => ({ in: () => zoom(1.25), out: () => zoom(1 / 1.25), fit })[b.dataset.z]()));
}

export function makeAtlas({ api, toast, md, lang, onAsk, onTasks }) {
  const root = $("atlas"), rail = $("at-rail"), main = $("at-main"), side = $("at-side"), count = $("atlas-count");
  let list = null, p = null, day = null, at = "day", tab = "map", pick = "", views = {}, poll = 0, tick = 0, picks = [], openDraft = "", dirty = false, turn = 0;

  const json = async (path, body) => {
    const r = await api(path, body ? { method: "POST", body: JSON.stringify(body) } : undefined).catch(() => null), j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't reach the computer. Check the connection and try again.");
    return j;
  };
  const post = (what, data = {}) => json(`/api/atlas/${what}`, { project: at, lang: lang(), ...data });
  const coach = (what, data = {}) => json(`/api/coach/${what}`, data);
  async function act(fn, done = "") { try { const r = await fn(); dirty = false; await load(); if (done) toast(done); return r ?? true; } catch (e) { await load().catch(() => {}); toast(e.message); return null; } }

  async function load() {
    const me = ++turn, want = at;
    const [l, d] = await Promise.all([json("/api/atlas"), want === "day" ? json("/api/coach") : want === "new" ? null : json(`/api/atlas/p/${want}`).catch((e) => ({ lost: e.message }))]);
    if (me !== turn || want !== at) return;
    list = l; badge(); if (root.hidden) return;
    if (want === "day") day = d; else if (d?.lost) { at = "day"; return load(); } else p = d;
    draw();
    clearTimeout(poll); if (list.projects.some((x) => x.busy)) poll = setTimeout(() => !root.hidden && note(), 2000);
  }
  async function note() {  // what the brain is reading just now, without drawing everything again
    const l = await json("/api/atlas").catch(() => null); if (!l || root.hidden) return;
    const c = l.projects.find((x) => x.id === at), el = $("at-note"); if (el && c?.busy) el.textContent = c.note || "Beginning";
    poll = setTimeout(() => !root.hidden && note(), 2000);
    if (!l.projects.some((x) => x.busy)) { clearTimeout(poll); load().catch(() => {}); }
  }
  function badge() { const n = list.projects.reduce((s, c) => s + c.news, 0); count.hidden = !n; count.textContent = n; }

  // ---------------------------------------------------------------- the page
  function draw() {
    root.querySelector(".tm-head h2").textContent = at === "day" ? "My day" : "Project maps";
    rail.innerHTML = `<button class="cr-tab" type="button" data-at="day" ${at === "day" ? "aria-current=true" : ""}><span>My day</span></button><h3>Projects</h3>
      ${list.projects.map((c) => `<button class="cr-tab at-proj ${c.state}" type="button" data-at="${c.id}" ${at === c.id ? "aria-current=true" : ""}><span dir="auto">${esc(c.name)}</span>
        <small>${c.busy ? "Working" : c.news ? many(c.news, "new idea") : c.state === "paused" ? "Paused" : c.stuck ? `${c.stuck} stuck` : c.last ? ago(c.last) : ""}</small></button>`).join("")}
      <button class="cr-tab" type="button" data-at="new" ${at === "new" ? "aria-current=true" : ""}><span>Add a project</span></button>`;
    rail.querySelectorAll("[data-at]").forEach((b) => (b.onclick = () => go(b.dataset.at)));
    if (dirty && main.contains(document.activeElement)) return;  // they're writing: leave the page alone
    clearInterval(tick); root.classList.toggle("bd-side-on", !!pick && at !== "day" && at !== "new");
    if (at === "day") today(); else if (at === "new") adding(); else project();
  }
  function go(to, view = "") { if (to !== at) { pick = ""; openDraft = ""; dirty = false; views = {}; if (view !== tab) tab = view || "map"; } else if (view) tab = view; at = to; rail.querySelectorAll("[data-at]").forEach((b) => b.toggleAttribute("aria-current", b.dataset.at === to)); if (to === "day" ? !day : to !== "new" && p?.id !== to) main.innerHTML = `<p class="empty at-pad">Opening…</p>`; load().catch((e) => { main.innerHTML = `<p class="empty at-pad">${esc(e.message)}</p>`; }); }
  const on = (sel, fn, ev = "onclick") => main.querySelectorAll(sel).forEach((b) => (b[ev] = (e) => fn(b, e)));

  // ---------------------------------------------------------------- one project
  function project() {
    const c = p.card, f = p.facts || {}, mapped = p.nodes.length > 0, typing = document.activeElement?.id;
    const n = { ideas: p.ideas.length, scout: c.news, drafts: p.drafts.filter((d) => d.state === "ready").length };
    main.innerHTML = `<header class="at-top"><div class="at-name"><h2 dir="auto">${esc(p.name)}</h2><p dir="auto">${esc(p.goal || p.about || (p.folder ? "Not read yet" : ""))}</p></div>
        ${c.busy ? `<div class="at-busy" role="status"><b>${BUSY[c.busy]}</b><span id="at-note" dir="auto">${esc(c.note || "Beginning")}</span></div><button class="btn" type="button" id="at-stop">Stop</button>`
          : mapped ? `<button class="btn" type="button" id="at-read">${p.behind ? `Update the map (${many(p.behind, "file")} changed)` : "Read again"}</button>` : ""}</header>
      ${p.error && !c.busy ? `<p class="bd-err" role="status">${esc(p.error)}</p>` : ""}${c.gone ? `<p class="bd-err" role="status">The folder isn't there any more: ${esc(p.folder)}</p>` : ""}
      <nav class="bd-tabs at-tabs" aria-label="Views">${Object.entries(VIEWS).map(([k, w]) => `<button type="button" data-tab="${k}" aria-pressed="${tab === k}">${w}${n[k] ? ` <small>${n[k]}</small>` : ""}</button>`).join("")}</nav>
      <div class="at-view" id="at-view"></div>`;
    on("[data-tab]", (b) => { tab = b.dataset.tab; pick = ""; dirty = false; views = {}; draw(); });
    if ($("at-read")) $("at-read").onclick = read; if ($("at-stop")) $("at-stop").onclick = () => act(() => post("stop"));
    ({ map, ideas, path, state, scout, drafts })[tab]($("at-view"), c, f);
    sidePanel(); if (typing && $(typing) && main.contains($(typing))) { const e = $(typing); e.focus(); e.setSelectionRange?.(e.value.length, e.value.length); }
  }
  const read = () => act(() => post("read"));
  const unread = (el, c) => { el.innerHTML = c.busy ? `<div class="at-empty"><h3>Alfred is reading</h3><p>This takes a few minutes. You can close this and go on; he tells you when it's done.</p></div>`
    : `<div class="at-empty"><h3>This project has no map yet</h3><p>${p.folder ? "Alfred reads the folder once, the way a new colleague would, and draws its parts, how they connect, where it stands and what comes next. He leaves out files that look like secrets, and changes nothing." : "Alfred draws a first map from what you wrote. Everything on it is a guess until you say otherwise."}</p>
      <button class="btn amber" type="button" id="at-first">Draw the map</button></div>`; if ($("at-first")) $("at-first").onclick = read; };

  function map(el, c) {
    if (!p.nodes.length) return unread(el, c);
    const nx = p.next || {}, task = p.next_task?.text === nx.text;
    el.className = "at-view at-fill";
    el.innerHTML = `${nx.text ? `<div class="at-next"><div><small>Next step</small><b dir="auto">${esc(nx.text)}</b><span dir="auto">${esc(nx.why)}</span></div>
      <button class="btn" type="button" id="at-ntask" ${task ? "disabled" : ""}>${task ? "On your board" : "Make it a task"}</button><button class="btn amber" type="button" id="at-ndo">Begin with Alfred</button></div>` : ""}
      <div class="at-canvas" id="at-canvas"></div><div class="at-key">${Object.entries(STATUS).filter(([k]) => p.nodes.some((n) => n.status === k)).map(([k, w]) => `<span>${mark(k)}${w}</span>`).join("")}${p.nodes.some((n) => !n.sure) ? `<span><i class="at-guess"></i>A guess</span>` : ""}
        <button class="link" type="button" id="at-part">Add a part</button>${Object.keys(p.pos).length ? `<button class="link" type="button" id="at-tidy">Tidy up</button>` : ""}</div>`;
    const box = $("at-canvas"), { pos, W, H, tall, bends } = place(p.nodes, p.links, p.pos, innerWidth);
    surface(box, { tall, bends, links: p.links, picked: pick, view: (views.map ||= {}), onPick: choose, onMove: tall ? null : (id, xy) => { p.pos[id] = xy; post("change", { pos: { [id]: xy } }).catch((e) => toast(e.message)); },
      nodes: p.nodes.map((n) => ({ id: n.id, x: pos[n.id][0], y: pos[n.id][1], w: W, h: H, cls: `${n.status} ${n.sure ? "" : "guess"} ${pick === n.id ? "picked" : ""}`,
        html: `<span class="at-t">${mark(n.status)}<b dir="auto">${esc(n.title)}</b></span><span class="at-w" dir="auto">${esc(n.what)}</span><span class="sr-only">${STATUS[n.status]}${n.sure ? "" : ", a guess"}</span>` })) });
    if ($("at-ndo")) { $("at-ndo").onclick = () => ask(`Let's do the next step of ${p.name}: ${nx.text}`); $("at-ntask").onclick = () => act(() => post("task", { what: nx.text }), "It's on your board."); }
    $("at-part").onclick = () => choose("new"); if ($("at-tidy")) $("at-tidy").onclick = () => { views = {}; act(() => post("change", { tidy: true })); };
  }
  function choose(id) { if (id === pick) id = ""; pick = id; dirty = false; draw(); }
  const ask = (t) => { close(); onAsk(t); };

  // ---------------- the chosen part or idea
  function sidePanel() {
    if (!pick) { side.innerHTML = ""; return; }
    const i = p.ideas.find((x) => x.id === pick), n = p.nodes.find((x) => x.id === pick), title = (id) => p.nodes.find((x) => x.id === id)?.title;
    if (!i && !n && pick !== "new") { pick = ""; root.classList.remove("bd-side-on"); side.innerHTML = ""; return; }
    const head = (w) => `<div class="bd-top"><b>${w}</b><button class="link" type="button" id="at-shut">Close</button></div>`;
    if (i) {
      const under = p.ideas.filter((x) => x.id !== i.id);
      side.innerHTML = head(BY[i.by].replace("Your ideas", "Your idea").replace("ideas", "idea")) + `<form class="cr-form" id="at-form"><label>Idea<textarea id="ai-t" rows="2" dir="auto" maxlength="160">${esc(i.title)}</textarea></label>
        <label>Why, or how<textarea id="ai-w" rows="5" dir="auto">${esc(i.why)}</textarea></label><label>Belongs under<select id="ai-p"><option value="">Nothing, it stands alone</option>${under.map((x) => `<option value="${x.id}" ${x.id === i.parent ? "selected" : ""}>${esc(x.title)}</option>`).join("")}</select></label>
        <button class="btn" type="submit">Save</button></form>${i.url ? `<p class="hint">Found at <a href="${esc(i.url)}" target="_blank" rel="noopener noreferrer" dir="ltr">${esc(new URL(i.url).hostname)}</a></p>` : ""}
        <h3>Do something with it</h3><div class="cr-acts"><button class="btn" type="button" id="ai-task" ${i.task ? "disabled" : ""}>${i.task ? `Task ${esc(i.task)}` : "Make it a task"}</button><button class="btn" type="button" id="ai-plan">Have Alfred plan it</button>
        <button class="btn" type="button" id="ai-ask">Talk it over</button></div><button class="link danger" type="button" id="ai-del">Let this idea go</button>`;
      $("at-form").onsubmit = (e) => { e.preventDefault(); act(() => post("idea", { id: i.id, title: $("ai-t").value, why: $("ai-w").value, parent: $("ai-p").value }), "Saved."); };
      $("ai-task").onclick = () => act(() => post("task", { id: i.id }), "It's on your board.");
      $("ai-plan").onclick = () => { pick = ""; tab = "drafts"; act(() => post("prepare", { ask: `Plan this idea: is it worth it for this project, how to do it step by step, and what could go wrong.\n${i.title}\n${i.why}` })); };
      $("ai-ask").onclick = () => ask(`Let's talk about an idea for ${p.name}: ${i.title}. What speaks for it, what against, and how would we begin?`);
      $("ai-del").onclick = () => { const kids = p.ideas.filter((x) => x.parent === i.id).length; if (kids && !$("ai-del").dataset.sure) { $("ai-del").dataset.sure = 1; $("ai-del").textContent = `Let it go with the ${many(kids, "idea")} under it?`; return; } pick = ""; act(() => post("idea", { id: i.id, delete: true })); };
    } else {
      const src = (s) => `<li><code dir="ltr">${esc(s)}</code></li>`, x = n || { title: "", what: "", status: "todo", src: [] }, near = n ? p.links.filter((k) => k.a === n.id || k.b === n.id) : [];
      side.innerHTML = head(n ? "Part" : "A new part") + (n ? `<h2 class="at-h" dir="auto">${esc(n.title)}</h2><p class="at-status">${mark(n.status)}${STATUS[n.status]}${n.why ? `<span dir="auto">${esc(n.why)}</span>` : ""}</p>${n.sure ? "" : `<p class="hint">Alfred isn't sure about this one: no file shows it.</p>`}<p dir="auto">${esc(n.what)}</p>
        ${near.length ? `<h3>Connected with</h3><ul class="at-near">${near.map((k) => `<li><button class="link" type="button" data-go="${k.a === n.id ? k.b : k.a}">${k.a === n.id ? "Feeds" : "Needs"} <b dir="auto">${esc(title(k.a === n.id ? k.b : k.a))}</b></button>${k.why ? `<span dir="auto">${esc(k.why)}</span>` : ""}</li>`).join("")}</ul>` : ""}
        ${n.src.length ? `<h3>Seen in</h3><ul class="at-src">${n.src.map(src).join("")}</ul>` : ""}<div class="cr-acts"><button class="btn" type="button" id="ap-ask">Ask Alfred about it</button></div>` : "") + `
        ${n ? `<details class="at-fix"><summary>Put it right</summary>` : ""}<form class="cr-form" id="at-form"><label>Name<input id="ap-t" dir="auto" maxlength="60" value="${esc(x.title)}" required></label><label>What it does<textarea id="ap-w" rows="3" dir="auto" maxlength="400">${esc(x.what)}</textarea></label>
        <label>Status<select id="ap-s">${Object.entries(STATUS).map(([k, w]) => `<option value="${k}" ${k === x.status ? "selected" : ""}>${w}</option>`).join("")}</select></label>${n ? "" : `<label>Fed by<select id="ap-l"><option value="">Nothing yet</option>${p.nodes.map((y) => `<option value="${y.id}">${esc(y.title)}</option>`).join("")}</select></label>`}
        <p class="hint">What you write here stays when Alfred reads the project again.</p><button class="btn" type="submit">Save</button></form>${n ? `<button class="link danger" type="button" id="ap-del">Take it off the map</button></details>` : ""}`;
      $("at-form").onsubmit = (e) => { e.preventDefault(); const was = n || {}, d = { id: n?.id || "", title: $("ap-t").value, what: $("ap-w").value, link: $("ap-l")?.value }; if ($("ap-s").value !== was.status) d.status = $("ap-s").value; if (d.title === was.title) delete d.title; if (d.what === was.what) delete d.what; if (!n) pick = ""; act(() => post("part", d), "Saved."); };
      if (n) { $("ap-ask").onclick = () => ask(`Explain the part "${n.title}" of ${p.name}: how it works, what's weak in it and what you'd do next.`); $("ap-del").onclick = () => { pick = ""; act(() => post("part", { id: n.id, delete: true })); }; }
      side.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => choose(b.dataset.go)));
    }
    $("at-shut").onclick = () => choose(""); side.querySelectorAll("form").forEach((x) => (x.oninput = () => (dirty = true)));
  }

  function ideas(el) {
    el.className = "at-view at-fill";
    el.innerHTML = `<form class="at-add" id="at-idea"><input id="at-newidea" placeholder="Write an idea, however small" aria-label="A new idea" dir="auto" maxlength="160"><button class="btn" type="submit">Add</button></form>
      ${p.ideas.length ? `<div class="at-canvas" id="at-canvas"></div>` : `<div class="at-empty"><h3>No ideas yet</h3><p>Write one above, or tell Alfred while you talk: "an idea for ${esc(p.name)}: …". He writes it here in your words.</p></div>`}`;
    $("at-idea").onsubmit = (e) => { e.preventDefault(); const t = $("at-newidea").value.trim(); if (!t) return; $("at-newidea").value = ""; views = {}; act(() => post("idea", { title: t })); };
    if (!p.ideas.length) return;
    const t = tree(p, innerWidth);
    surface($("at-canvas"), { tall: t.one ? "tree" : false, links: t.links, picked: pick, view: (views.ideas ||= {}), onPick: choose, onMove: null, nodes: t.nodes.map((n) => n.idea ? { ...n, cls: `idea ${n.idea.task ? "tasked" : ""} ${n.idea.by} ${pick === n.id ? "picked" : ""}`, html: `<b dir="auto">${esc(n.idea.title)}</b>${n.idea.task ? `<small>${esc(n.idea.task)}</small>` : ""}` } : n) });
  }

  function path(el, c) {
    if (!p.path.length) return p.nodes.length ? (el.innerHTML = `<div class="at-empty"><h3>No path yet</h3><p>Tell Alfred the goal, then read the project again.</p></div>`) : unread(el, c);
    const here = p.path.findIndex((m) => m.state !== "done");
    el.innerHTML = `<ol class="at-path">${p.path.map((m, i) => `<li class="${m.state} ${i === here ? "here" : ""}"><div class="at-stop">${mark(m.state)}</div>${i === here ? `<small class="at-here">You are here</small>` : ""}<h3 dir="auto">${esc(m.title)}</h3>
      <ul>${m.steps.map((s) => `<li class="${s.done ? "done" : ""}"><span dir="auto">${esc(s.t)}</span>${s.done ? `<span class="sr-only"> (done)</span>` : ""}</li>`).join("")}</ul></li>`).join("")}<li class="goal"><div class="at-stop"></div><small class="at-here">The goal</small><h3 dir="auto">${esc(p.goal)}</h3></li></ol>`;
  }

  function state(el, c, f) {
    const top = Math.max(1, ...(f.weeks || [])), stuck = p.nodes.filter((n) => n.status === "stuck"), unit = f.git ? "commit" : "changed file";
    const src = (r) => r.src.length ? `<small dir="ltr">${r.src.map(esc).join(", ")}</small>` : `<small>A guess: no file shows it</small>`;
    el.innerHTML = `<div class="at-state"><section>${p.summary ? `<p class="at-sum" dir="auto">${esc(p.summary)}</p>` : ""}
        ${f.weeks ? `<h3>The last 12 weeks</h3><div class="at-weeks" role="img" aria-label="${esc(f.weeks.map((n, i) => `${11 - i} weeks ago ${n}`).join(", "))}">${f.weeks.map((n, i) => `<i style="height:${n ? Math.max(6, Math.round(100 * n / top)) : 0}%" title="${i === 11 ? "This week" : `${many(11 - i, "week")} ago`}: ${many(n, unit)}"></i>`).join("")}</div><div class="at-wk"><span>12 weeks ago</span><span>Most in a week: ${many(top, unit)}</span><span>Now</span></div>
        <dl class="at-facts"><div><dt>Last change</dt><dd>${ago(f.last)}</dd></div>${f.git ? `<div><dt>Not saved in git</dt><dd class="${f.unsaved ? "warn" : ""}">${f.unsaved ? many(f.unsaved, "file") : "Everything is"}</dd></div><div><dt>Not sent yet</dt><dd>${f.unpushed ? many(f.unpushed, "commit") : "Nothing"}</dd></div><div><dt>Branch</dt><dd dir="ltr">${esc(f.branch || "none")}</dd></div>` : ""}<div><dt>Files</dt><dd>${f.files}</dd></div><div><dt>Mostly</dt><dd>${(f.kinds || []).slice(0, 2).map(([k]) => esc(k)).join(", ") || "other"}</dd></div></dl>` : ""}</section>
      <section>${stuck.length ? `<h3>Stuck</h3><ul class="at-list">${stuck.map((n) => `<li>${mark("stuck")}<span><b dir="auto">${esc(n.title)}</b><span dir="auto">${esc(n.why || n.what)}</span></span></li>`).join("")}</ul>` : ""}
        ${p.risks.length ? `<h3>Worth watching</h3><ul class="at-list">${p.risks.map((r) => `<li><span><span dir="auto">${esc(r.text)}</span>${src(r)}</span></li>`).join("")}</ul>` : ""}
        <h3>About this project</h3><form class="cr-form" id="at-set"><label>The goal, in your words<textarea id="as-goal" rows="2" dir="auto" maxlength="400" placeholder="${esc(p.goal || "What should be true when it's finished?")}">${esc(p.mine?.goal || "")}</textarea></label>
        <label>What Alfred should know<textarea id="as-about" rows="3" dir="auto" placeholder="Who it's for, what matters, what's decided">${esc(p.about)}</textarea></label>
        <label class="vt-check"><input type="checkbox" id="as-night" ${p.night ? "checked" : ""}><span>Keep the map fresh at night, when files changed</span></label><label>Turns of the brain a day, at most<input id="as-limit" type="number" min="1" max="50" value="${p.limit}"></label><p class="hint">${many(p.used, "turn")} used today. Reading, looking on the internet and preparing take one each.</p>
        <button class="btn" type="submit">Save</button></form><div class="cr-acts"><button class="btn" type="button" id="as-pause">${p.state === "paused" ? "Take it up again" : "Pause this project"}</button><button class="btn danger" type="button" id="as-del">Remove the map</button></div><p class="hint" id="as-say">Paused projects stay quiet: no suggestions, nothing at night.</p></section></div>`;
    const form = $("at-set"); form.oninput = () => (dirty = true);
    form.onsubmit = (e) => { e.preventDefault(); act(() => post("change", { goal: $("as-goal").value, about: $("as-about").value, night: $("as-night").checked, limit: $("as-limit").value }), "Saved."); };
    $("as-pause").onclick = () => act(() => post("change", { state: p.state === "paused" ? "active" : "paused" }));
    $("as-del").onclick = async () => { const b = $("as-del"); if (!b.dataset.sure) { b.dataset.sure = 1; b.textContent = "Yes, remove it"; $("as-say").textContent = "The map, its ideas and drafts are deleted. The project's own files stay."; return; } try { await post("remove"); go("day"); } catch (e) { toast(e.message); } };
  }

  function scout(el, c) {
    const news = p.scouted.filter((s) => s.state === "new"), later = p.scouted.filter((s) => s.state === "later");
    const card = (s) => `<article class="at-found"><h3 dir="auto">${esc(s.title)}</h3><p dir="auto">${esc(s.what)}</p><dl><div><dt>Why it fits</dt><dd dir="auto">${esc(s.why)}</dd></div><div><dt>Against it</dt><dd dir="auto">${esc(s.against || "Nothing said")}</dd></div><div><dt>Work</dt><dd>${{ small: "Small", medium: "Medium", big: "Big" }[s.effort]}</dd></div></dl>
      <p class="hint"><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer" dir="ltr">${esc(new URL(s.url).hostname)}</a> ${esc(s.source)}</p><div class="cr-acts"><button class="btn amber" type="button" data-say="keep" data-id="${s.id}">Keep it</button>${s.state === "new" ? `<button class="btn" type="button" data-say="later" data-id="${s.id}">Not now</button>` : ""}<button class="btn" type="button" data-say="never" data-id="${s.id}">Nothing like this</button></div></article>`;
    el.innerHTML = p.off ? `<div class="at-empty"><p>${esc(p.off)}</p></div>` : `<div class="at-state at-scout"><section>${news.map(card).join("") || `<div class="at-empty"><h3>${p.scout_at ? "Nothing new" : "Alfred can look around for you"}</h3><p>${p.scout_at ? `Last looked ${ago(p.scout_at)}. He brings only what's worth your time, and sometimes that's nothing.` : "He searches the internet for fresh ideas and opens the pages himself. At most three a week, each with its source and an honest reason against it."}</p></div>`}
        ${later.length ? `<details class="at-fix"><summary>Not now (${later.length})</summary>${later.map(card).join("")}</details>` : ""}</section>
      <section><form class="cr-form" id="at-top"><label>What he may search for, one subject a line<textarea id="at-topics" rows="6" dir="auto" placeholder="tea shop marketing">${esc(p.topics.join("\n"))}</textarea></label><p class="hint">Only these subjects${p.plain ? ` and one sentence ("${esc(p.plain)}")` : ""} leave this computer. Whoever searches never sees your files, and a search with the project's name in it is refused.</p>
        <label class="vt-check"><input type="checkbox" id="at-weekly" ${p.scout ? "checked" : ""}><span>Look around every week by himself</span></label><div class="cr-acts"><button class="btn" type="submit">Save</button><button class="btn amber" type="button" id="at-look" ${c.busy || !p.left ? "disabled" : ""}>Look now</button></div><p class="hint">${p.left ? `Room for ${many(p.left, "more idea")} this week.` : "That's this week's three ideas."}</p></form></section></div>`;
    on("[data-say]", (b) => act(() => post("judge", { id: b.dataset.id, say: b.dataset.say }), { keep: "Kept with your ideas.", later: "Put aside.", never: "He'll remember that." }[b.dataset.say]));
    if (!$("at-top")) return; $("at-top").oninput = () => (dirty = true);
    const save = () => post("change", { topics: $("at-topics").value, scout: $("at-weekly").checked });
    $("at-top").onsubmit = (e) => { e.preventDefault(); act(save, "Saved."); };
    $("at-look").onclick = () => act(async () => { if (dirty) await save(); await post("scout"); });
  }

  function drafts(el, c) {
    const d = p.drafts.find((x) => x.id === openDraft);
    if (d?.text) {
      el.innerHTML = `<div class="at-doc"><button class="link" type="button" id="ad-back">All drafts</button><p class="hint" dir="auto">${esc(d.ask)}</p><div class="cr-acts"><button class="btn amber" type="button" id="ad-do">Have Alfred do it</button><button class="btn" type="button" id="ad-copy">Copy</button><button class="btn danger" type="button" id="ad-del">Delete</button></div>
        <p class="hint">Nothing in the project has changed. Alfred does it in the conversation and asks as usual.</p><div class="msg-md at-md" dir="auto">${md(d.text)}</div></div>`;
      $("ad-back").onclick = () => { openDraft = ""; draw(); }; $("ad-copy").onclick = () => navigator.clipboard.writeText(d.text).then(() => toast("Copied."), () => toast("Couldn't copy it."));
      $("ad-do").onclick = () => ask(`Do what the draft ${d.id} for ${p.name} says (projects_map has its text): ${d.ask.split("\n")[0].slice(0, 160)}`); $("ad-del").onclick = () => { openDraft = ""; act(() => post("drop", { id: d.id })); };
      return;
    }
    el.innerHTML = `<div class="at-doc"><form class="cr-form" id="at-prep"><label>What should Alfred prepare?<textarea id="at-ask" rows="3" dir="auto" placeholder="A plan for the payment page, with the files to change"></textarea></label><div class="cr-acts"><button class="btn amber" type="submit" ${c.busy ? "disabled" : ""}>Prepare it now</button><button class="btn" type="button" id="at-tonight">Leave it for tonight</button></div>
        <p class="hint">He reads the project and writes a draft: a plan, an answer or a first version. Nothing changes until you say yes.</p></form>
      <ul class="at-drafts">${[...p.drafts].reverse().map((x) => `<li>${x.state === "ready" ? `<button type="button" data-draft="${x.id}"><b dir="auto">${esc(x.ask.split("\n").filter(Boolean).slice(0, 2).join(" "))}</b><span>Ready, ${ago(x.at)}</span></button>` : `<div><b dir="auto">${esc(x.ask)}</b><span>Waiting for tonight. <button class="link" type="button" data-drop="${x.id}">Cancel</button></span></div>`}</li>`).join("")}</ul></div>`;
    const go1 = (tonight) => { const t = $("at-ask").value.trim(); if (!t) return $("at-ask").focus(); act(() => post("prepare", { ask: t, tonight }), tonight ? "He'll have it in the morning." : ""); };
    $("at-prep").oninput = () => (dirty = true); $("at-prep").onsubmit = (e) => { e.preventDefault(); go1(false); }; $("at-tonight").onclick = () => go1(true);
    on("[data-draft]", (b) => { openDraft = b.dataset.draft; draw(); main.scrollTop = 0; }); on("[data-drop]", (b) => act(() => post("drop", { id: b.dataset.drop })));
  }

  // ---------------------------------------------------------------- add a project
  function adding() {
    main.innerHTML = `<div class="at-doc"><h2 class="at-h">Add a project</h2><p class="hint">Any kind: code, a book, a shop, a study, a house to build.</p>
      ${list.unmapped.length ? `<h3>Folders in ${esc(list.workdir)}</h3><div class="at-folders">${list.unmapped.map((n) => `<button type="button" data-folder="${esc(n)}" dir="auto">${esc(n)}</button>`).join("")}</div>` : ""}
      <h3>Another folder</h3><form class="at-add" id="an-f"><input id="an-folder" dir="ltr" placeholder="~/Documents/Book" aria-label="The folder"><button class="btn" type="submit">Add</button></form>
      <h3>Only an idea so far</h3><form class="cr-form" id="an-i"><label>Name<input id="an-name" dir="auto" maxlength="80" required></label><label>What it's about<textarea id="an-about" rows="4" dir="auto" required placeholder="What you want to make, for whom, and why"></textarea></label><button class="btn" type="submit">Add</button></form></div>`;
    const add = async (d) => { try { const r = await post("add", d); dirty = false; go(r.id); } catch (e) { toast(e.message); } };
    on("[data-folder]", (b) => add({ folder: b.dataset.folder })); main.oninput = null;
    $("an-f").onsubmit = (e) => { e.preventDefault(); if ($("an-folder").value.trim()) add({ folder: $("an-folder").value.trim() }); }; $("an-i").onsubmit = (e) => { e.preventDefault(); add({ name: $("an-name").value, about: $("an-about").value }); };
    ["an-f", "an-i"].forEach((x) => ($(x).oninput = () => (dirty = true)));
  }

  // ---------------------------------------------------------------- my day
  function today() {
    const d = day.day, s = day.session, items = d?.items || [], open = items.filter((i) => i.state === "open"), late = new Date().toTimeString().slice(0, 5) >= day.evening, w = day.week;
    const hello = new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
    const row = (i) => `<li class="${i.state} ${i.big ? "big" : ""}"><button type="button" class="at-tick" data-tick="${esc(i.id)}" aria-pressed="${i.state === "done"}" aria-label="${i.state === "done" ? "Not done after all" : "Done"}: ${esc(i.title)}" ${["open", "done"].includes(i.state) ? "" : "disabled"}>${mark(i.state === "done" ? "done" : "todo")}</button>
      <span><b dir="auto">${esc(i.title)}</b>${i.why ? `<small dir="auto">${esc(i.why)}</small>` : ""}${i.state === "moved" ? "<small>Tomorrow</small>" : i.state === "dropped" ? "<small>Let go for today</small>" : ""}</span>${i.state === "open" && !s ? `<button class="btn" type="button" data-focus="${esc(i.id)}">Focus</button>` : ""}</li>`;
    picks = picks.filter((id) => id.startsWith("+") || day.suggest.some((x) => x.id === id));
    const chosen = (id) => picks.indexOf(id);
    main.innerHTML = `<div class="at-doc at-day"><p class="at-date">${esc(hello)}</p>
      ${s ? `<section class="at-focus" aria-label="Focus session"><svg viewBox="0 0 120 120" aria-hidden="true"><circle cx="60" cy="60" r="54"/><circle cx="60" cy="60" r="54" class="go" id="at-ring" pathLength="100"/></svg><div><b id="at-left" role="timer"></b><p dir="auto">${esc(s.title || "Focus")}</p><button class="btn" type="button" id="at-end">Stop here</button><p class="hint">Notifications wait; reminders and questions still come through.${day.held ? ` ${many(day.held, "notification")} waiting.` : ""}</p></div></section>` : ""}
      ${d ? `<h2 class="at-h">${!open.length && items.every((i) => i.state === "done") ? "All done. The rest of the day is yours." : "Today"}</h2><ul class="at-today">${items.map(row).join("")}</ul>
          ${s || !open.length ? "" : `<div class="at-mins"><span>Focus for</span>${[25, 45, 90].map((m) => `<button type="button" data-min="${m}" aria-pressed="${m === mins}">${m} min</button>`).join("")}</div>`}
          <div class="cr-acts"><button class="btn" type="button" id="at-again">Choose again</button>${open.length && !d.reviewed ? `<button class="btn ${late ? "amber" : ""}" type="button" id="at-close-day">Close the day</button>` : ""}</div><div id="at-review"></div>`
        : `<h2 class="at-h">What makes today a good day?</h2><p class="hint">Choose up to three. The first is the main one; the others only if there's time.</p>
          <ul class="at-picks">${day.suggest.map((x) => `<li><button type="button" data-pick="${esc(x.id)}" aria-pressed="${chosen(x.id) >= 0}"><i>${chosen(x.id) >= 0 ? chosen(x.id) + 1 : ""}</i><span><b dir="auto">${esc(x.title)}</b><small dir="auto">${esc(x.why[0].toUpperCase() + x.why.slice(1))}</small></span></button></li>`).join("")}
            ${picks.filter((x) => x.startsWith("+")).map((x) => `<li><button type="button" data-pick="${esc(x)}" aria-pressed="true"><i>${chosen(x) + 1}</i><span><b dir="auto">${esc(x.slice(1))}</b><small>New</small></span></button></li>`).join("")}</ul>
          <form class="at-add" id="at-else"><input id="at-other" placeholder="${day.suggest.length ? "Something else" : "Write the one thing that matters today"}" aria-label="Something else for today" dir="auto" maxlength="200"><button class="btn" type="submit">Add</button></form>
          <div class="cr-acts"><button class="btn amber" type="button" id="at-plan" ${picks.length ? "" : "disabled"}>This is my day</button></div>`}
      ${day.put_off.map((x) => `<section class="at-off"><p><b dir="auto">${esc(x.title)}</b> has moved ${x.times} times. That usually means it's too big, or not that important.</p><div class="cr-acts"><button class="btn" type="button" data-small="${esc(x.title)}" data-id="${esc(x.id)}">Make it smaller with Alfred</button><button class="btn" type="button" data-settle="keep" data-id="${esc(x.id)}">Keep it</button><button class="btn" type="button" data-settle="drop" data-id="${esc(x.id)}">Let it rest</button></div></section>`).join("")}
      <h3>This week</h3><p class="at-week">${w.planned ? `${w.done} of ${many(w.planned, "planned thing")} done.` : "Nothing was planned yet."}${w.minutes ? ` ${w.minutes >= 60 ? `${Math.floor(w.minutes / 60)} h ${w.minutes % 60} min` : `${w.minutes} min`} of focus.` : ""}</p>
      <div class="at-cols">${[["Moved", w.moved, (x) => (x.git ? many(x.n, "commit") : "")], ["Quiet", w.quiet, (x) => `${x.days} days`], ["Stuck", w.stuck, (x) => x.parts.join(", ")]].map(([h, rows, say]) => rows.length ? `<section><h4>${h}</h4><ul>${rows.map((x) => `<li><button class="link" type="button" data-open="${x.id}"><b dir="auto">${esc(x.name)}</b></button> <small dir="auto">${esc(say(x))}</small></li>`).join("")}</ul></section>` : "").join("")}</div>
      ${w.quiet.length > 2 ? `<p class="hint">Many projects are waiting. Pausing the ones that can wait makes the rest lighter: open one, then State.</p>` : ""}
      <details class="at-fix"><summary>How Alfred helps with the day</summary><form class="cr-form" id="at-how"><label class="vt-check"><input type="checkbox" id="ah-on" ${day.on ? "checked" : ""}><span>Suggest the day in the morning briefing, and look back in the evening</span></label>
        <label>Evening look back at<input id="ah-eve" type="time" value="${esc(day.evening)}"></label><label>The week, on<select id="ah-week">${Object.entries(DAYS).map(([k, x]) => `<option value="${k}" ${k === day.weekday ? "selected" : ""}>${x}</option>`).join("")}</select></label><p class="hint">He goes by your tasks and project maps only. He doesn't watch your screen or your programs.</p><button class="btn" type="submit">Save</button></form></details></div>`;
    on("[data-pick]", (b) => { const i = chosen(b.dataset.pick); if (i >= 0) picks.splice(i, 1); else if (picks.length < 3) picks.push(b.dataset.pick); else return toast("Three is enough for one day."); today(); main.querySelector(`[data-pick="${CSS.escape(b.dataset.pick)}"]`)?.focus(); });
    on("[data-tick]", (b) => act(() => coach("done", { id: b.dataset.tick, on: b.getAttribute("aria-pressed") !== "true" })));
    on("[data-focus]", (b) => act(() => coach("focus", { id: b.dataset.focus, minutes: mins }))); on("[data-min]", (b) => { mins = +b.dataset.min; today(); });
    on("[data-open]", (b) => go(b.dataset.open, "state")); on("[data-settle]", (b) => act(() => coach("settle", { id: b.dataset.id, say: b.dataset.settle })));
    on("[data-small]", (b) => { coach("settle", { id: b.dataset.id, say: "keep" }).catch(() => {}); ask(`I keep putting off "${b.dataset.small}". Help me cut it into a first step I can finish in ten minutes.`); });
    if ($("at-else")) $("at-else").onsubmit = (e) => { e.preventDefault(); const t = $("at-other").value.trim(); if (!t) return; if (picks.length >= 3) return toast("Three is enough for one day."); picks.push("+" + t); today(); $("at-other").focus(); };
    if ($("at-plan")) $("at-plan").onclick = () => act(async () => { await coach("plan", { items: picks.map((x) => (x.startsWith("+") ? { title: x.slice(1) } : { id: x })) }); picks = []; onTasks(); });
    if ($("at-again")) $("at-again").onclick = () => { picks = items.filter((i) => i.state === "open").map((i) => i.id); day.suggest = [...items.filter((i) => i.state === "open").map((i) => ({ id: i.id, title: i.title, why: "it's on today's list" })), ...day.suggest]; day.day = null; today(); };
    if ($("at-end")) $("at-end").onclick = () => act(() => coach("stop"));
    if ($("at-close-day")) $("at-close-day").onclick = () => review(open);
    $("at-how").onsubmit = (e) => { e.preventDefault(); act(() => coach("settings", { on: $("ah-on").checked, evening: $("ah-eve").value, weekday: $("ah-week").value }), "Saved."); };
    if (s) { const skew = Date.now() / 1000 - s.now, all = s.until - s.at, run = () => { const left = Math.max(0, s.until - (Date.now() / 1000 - skew)), el = $("at-left"); if (!el) return clearInterval(tick); el.textContent = `${Math.floor(left / 60)}:${String(Math.floor(left % 60)).padStart(2, "0")}`; $("at-ring").style.strokeDasharray = `${100 * left / all} 100`; if (!left) { clearInterval(tick); setTimeout(() => !root.hidden && load().catch(() => {}), 21000); } }; run(); tick = setInterval(run, 1000); }
  }
  let mins = 45;
  function review(open) {
    const say = Object.fromEntries(open.map((i) => [i.id, "tomorrow"]));
    const show = () => { $("at-review").innerHTML = `<section class="at-off"><h3>What happens with the rest?</h3><ul class="at-rev">${open.map((i) => `<li><b dir="auto">${esc(i.title)}</b><span class="bd-tabs">${[["done", "Done"], ["tomorrow", "Tomorrow"], ["drop", "Let it go"]].map(([k, x]) => `<button type="button" data-rev="${k}" data-id="${esc(i.id)}" aria-pressed="${say[i.id] === k}">${x}</button>`).join("")}</span></li>`).join("")}</ul><button class="btn amber" type="button" id="at-fin">Good night</button></section>`;
      on("[data-rev]", (b) => { say[b.dataset.id] = b.dataset.rev; show(); }); $("at-fin").onclick = () => act(() => coach("review", { choices: say }), "The day is closed."); };
    show(); $("at-review").scrollIntoView({ block: "nearest" });
  }

  const close = () => { root.hidden = true; clearInterval(tick); clearTimeout(poll); pick = openDraft = ""; dirty = false; root.classList.remove("bd-side-on"); main.innerHTML = side.innerHTML = ""; };
  $("atlas-close").onclick = close;
  addEventListener("keydown", (e) => { if (e.key !== "Escape" || root.hidden || e.defaultPrevented) return; if (pick) choose(""); else close(); });
  let late = 0; addEventListener("resize", () => { if (root.hidden || at === "day" || at === "new" || dirty) return; clearTimeout(late); late = setTimeout(() => { views = {}; if (list && p) draw(); }, 200); });
  return {
    open(to = "") { root.hidden = false; at = to || (at === "day" && list?.projects.length ? list.projects[0].id : at); if (!to && !list) at = "first"; $("atlas-close").focus({ preventScroll: true }); main.innerHTML = `<p class="empty at-pad">Opening…</p>`;
      if (at !== "first") return go(at);
      json("/api/atlas").then((l) => { list = l; at = ""; go(l.projects[0]?.id || "new"); }).catch((e) => { at = "day"; main.innerHTML = `<p class="empty at-pad">${esc(e.message)}</p>`; }); },
    close,
    on(ev, replay) { if (replay) return; if (ev.gone && ev.id === at) at = "day"; if (!root.hidden || ev.finished) load().catch(() => {}); if (ev.finished && root.hidden === false && ev.id === at) toast(ev.ok ? { read: "The map is ready.", scout: "Scout is back.", prepare: "The draft is ready." }[ev.finished] : "That didn't work out."); },
  };
}
