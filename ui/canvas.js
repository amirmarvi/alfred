// Spatial Canvas / Living Desk (ui/canvas.js):
// An architectural dot-grid drafting desk with draggable live cards (Mac & Cluster, Active Thread,
// Crew Live, Mission/Team DAG), curved periwinkle SVG connectors, pan/zoom, and a universal ⌘K palette.
// Zero build step; adapts automatically to a clean vertical card stack on phones (< 900px).

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const MOBILE = () => matchMedia("(max-width: 899px)").matches;
const STORAGE_KEY = "alfred-canvas-v3";

function ago(ts) {
  if (!ts) return "";
  const s = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (s < 45) return "now";
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

function initial(name) {
  return esc([...String(name || "?").trim()][0]?.toUpperCase() || "?");
}

function sparkPath(values, w, h) {
  if (!values || values.length < 2) return `M0 ${h * 0.65} L${w} ${h * 0.65}`;
  const peak = Math.max(25, ...values);
  const step = w / (values.length - 1);
  const pts = values.map((v, i) => [i * step, h - Math.max(2, (Math.min(v, peak) / peak) * (h - 6))]);
  let d = `M${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], mx = ((x0 + x1) / 2).toFixed(1);
    d += ` C${mx} ${y0.toFixed(1)} ${mx} ${y1.toFixed(1)} ${x1.toFixed(1)} ${y1.toFixed(1)}`;
  }
  return d;
}

export function makeCanvas({ api, onMode, onOpenCrew, onOpenTeam, onOpenDay, onOpenRadar, onOpenPanel, onAsk }) {
  const vp = $("canvas-vp");
  const board = $("canvas-board");
  const svg = $("canvas-links");
  const zoomBtn = $("cv-zoom");
  const logEl = $("log");
  const logHome = $("log-anchor");
  const threadSlot = $("cv-thread-slot");
  if (!vp || !board || !svg) return { setMode() {}, refresh() {}, mode: () => "focus", syncCrew() {}, syncOverview() {}, resetLayout() {} };

  let mode = loadMode();
  let zoom = 1, panX = 0, panY = 0, topZ = 10;
  let pos = loadPos();
  let crewData = null, overviewData = null, calData = null, teamsData = null, dayData = null, radarData = null;
  let pollTimer = 0;

  function loadMode() {
    try {
      const saved = localStorage.getItem("alfred-ui-mode");
      if (saved === "canvas" || saved === "focus") return saved;
    } catch {}
    return MOBILE() ? "focus" : "canvas";
  }

  function defaultPos() {
    const W = Math.max(920, vp.clientWidth || innerWidth);
    const H = Math.max(560, vp.clientHeight || innerHeight);
    const padX = Math.max(24, Math.round(W * 0.04));
    const threadW = Math.max(360, Math.min(480, Math.round(W * 0.37)));
    const crewW = Math.max(300, Math.min(395, Math.round(W * 0.30)));
    const dagW = Math.max(310, Math.min(415, Math.round(W * 0.31)));
    const threadX = Math.max(padX + 70, Math.round(W * 0.16));
    const rightX = Math.max(threadX + threadW + 44, W - Math.max(crewW, dagW) - padX);
    const threadY = Math.max(158, Math.round(H * 0.25));
    return {
      vitals: { x: padX, y: 18 },
      day:    { x: padX, y: 214 },
      thread: { x: threadX, y: threadY },
      crew:   { x: Math.min(rightX, W - crewW - 18), y: 34 },
      dag:    { x: Math.min(rightX + 10, W - dagW - 18), y: Math.max(268, Math.round(H * 0.54)) },
    };
  }

  function loadPos() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
      if (saved && saved.vitals && saved.day && saved.thread && saved.crew && saved.dag) return saved;
    } catch {}
    return defaultPos();
  }

  function savePos() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(pos)); } catch {}
  }

  function applyTransform() {
    if (MOBILE()) {
      board.style.transform = "";
      if (zoomBtn) zoomBtn.textContent = "100%";
      return;
    }
    board.style.transform = `translate(${panX}px, ${panY}px) scale(${zoom})`;
    if (zoomBtn) zoomBtn.textContent = `${Math.round(zoom * 100)}%`;
  }

  function applyCards() {
    if (MOBILE()) {
      board.querySelectorAll(".cv-card").forEach((c) => { c.style.left = ""; c.style.top = ""; });
      svg.innerHTML = "";
      return;
    }
    for (const [id, p] of Object.entries(pos)) {
      const el = board.querySelector(`[data-card="${id}"]`);
      if (el) { el.style.left = `${p.x}px`; el.style.top = `${p.y}px`; }
    }
    requestAnimationFrame(drawLinks);
  }

  const EDGES = [
    ["vitals", "b", "day", "t"],
    ["day", "r", "thread", "l"],
    ["vitals", "r", "thread", "t"],
    ["vitals", "r", "crew", "l"],
    ["thread", "r", "crew", "l"],
    ["thread", "r", "dag", "l"],
    ["crew", "b", "dag", "t"],
  ];

  function anchor(cardId, side) {
    const el = board.querySelector(`[data-card="${cardId}"]`);
    if (!el || el.hidden) return null;
    const x = parseFloat(el.style.left) || 0;
    const y = parseFloat(el.style.top) || 0;
    const w = el.offsetWidth, h = el.offsetHeight;
    if (!w || !h) return null;
    if (side === "l") return [x, y + h * 0.5];
    if (side === "r") return [x + w, y + h * 0.5];
    if (side === "t") return [x + w * 0.5, y];
    return [x + w * 0.5, y + h];
  }

  function ctrl(pt, side, dist) {
    if (side === "l") return [pt[0] - dist, pt[1]];
    if (side === "r") return [pt[0] + dist, pt[1]];
    if (side === "t") return [pt[0], pt[1] - dist];
    return [pt[0], pt[1] + dist];
  }

  function drawLinks() {
    if (MOBILE() || mode !== "canvas") { svg.innerHTML = ""; return; }
    const w = Math.max(board.scrollWidth, vp.clientWidth, 1600);
    const h = Math.max(board.scrollHeight, vp.clientHeight, 1000);
    svg.setAttribute("width", w);
    svg.setAttribute("height", h);
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    const out = [];
    for (const [aId, aSide, bId, bSide] of EDGES) {
      const a = anchor(aId, aSide), b = anchor(bId, bSide);
      if (!a || !b) continue;
      const dist = Math.max(55, Math.min(180, Math.hypot(b[0] - a[0], b[1] - a[1]) * 0.38));
      const c1 = ctrl(a, aSide, dist), c2 = ctrl(b, bSide, dist);
      out.push(`<path class="cv-edge" d="M${a[0].toFixed(1)} ${a[1].toFixed(1)} C${c1[0].toFixed(1)} ${c1[1].toFixed(1)} ${c2[0].toFixed(1)} ${c2[1].toFixed(1)} ${b[0].toFixed(1)} ${b[1].toFixed(1)}"/>`);
      out.push(`<circle class="cv-dot" cx="${a[0].toFixed(1)}" cy="${a[1].toFixed(1)}" r="3.4"/>`);
      out.push(`<circle class="cv-dot" cx="${b[0].toFixed(1)}" cy="${b[1].toFixed(1)}" r="3.4"/>`);
    }
    svg.innerHTML = out.join("");
  }

  // ---- dragging cards & panning empty canvas ----
  board.querySelectorAll(".cv-card").forEach((card) => {
    const id = card.dataset.card;
    const head = card.querySelector(".cv-head");
    if (!head) return;
    head.addEventListener("pointerdown", (e) => {
      if (MOBILE() || e.target.closest("button, a, input, select")) return;
      e.preventDefault();
      card.style.zIndex = String(++topZ);
      head.setPointerCapture(e.pointerId);
      const sx = e.clientX, sy = e.clientY;
      const ox = pos[id]?.x || 0, oy = pos[id]?.y || 0;
      card.classList.add("dragging");
      const onMove = (ev) => {
        pos[id] = {
          x: Math.max(-240, Math.round(ox + (ev.clientX - sx) / zoom)),
          y: Math.max(8, Math.round(oy + (ev.clientY - sy) / zoom)),
        };
        card.style.left = `${pos[id].x}px`;
        card.style.top = `${pos[id].y}px`;
        drawLinks();
      };
      const onUp = () => {
        card.classList.remove("dragging");
        head.removeEventListener("pointermove", onMove);
        head.removeEventListener("pointerup", onUp);
        head.removeEventListener("pointercancel", onUp);
        savePos();
      };
      head.addEventListener("pointermove", onMove);
      head.addEventListener("pointerup", onUp);
      head.addEventListener("pointercancel", onUp);
    });
  });

  vp.addEventListener("pointerdown", (e) => {
    if (MOBILE() || mode !== "canvas" || e.target.closest(".cv-card, button, a, input, textarea")) return;
    vp.setPointerCapture(e.pointerId);
    const sx = e.clientX, sy = e.clientY, ox = panX, oy = panY;
    vp.classList.add("panning");
    const onMove = (ev) => { panX = Math.round(ox + (ev.clientX - sx)); panY = Math.round(oy + (ev.clientY - sy)); applyTransform(); };
    const onUp = () => {
      vp.classList.remove("panning");
      vp.removeEventListener("pointermove", onMove);
      vp.removeEventListener("pointerup", onUp);
      vp.removeEventListener("pointercancel", onUp);
    };
    vp.addEventListener("pointermove", onMove);
    vp.addEventListener("pointerup", onUp);
    vp.addEventListener("pointercancel", onUp);
  });

  vp.addEventListener("wheel", (e) => {
    if (MOBILE() || mode !== "canvas") return;
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    const factor = e.deltaY > 0 ? 0.94 : 1.06;
    zoom = Math.max(0.68, Math.min(1.3, zoom * factor));
    applyTransform();
  }, { passive: false });

  if (zoomBtn) {
    zoomBtn.onclick = () => {
      if (zoom !== 1 || panX !== 0 || panY !== 0) {
        zoom = 1; panX = 0; panY = 0; applyTransform();
      } else {
        resetLayout();
      }
    };
  }

  function resetLayout() {
    zoom = 1; panX = 0; panY = 0;
    pos = defaultPos();
    savePos();
    applyTransform();
    applyCards();
  }

  // ---- live card renderers ----
  function renderVitals() {
    const body = $("cv-vitals-body");
    const dot = $("cv-vitals-dot");
    if (!body) return;
    const d = overviewData;
    const comp = d?.computer || {};
    const cl = d?.cluster || {};
    const cpuHist = comp.cpu_history || [];
    const memPct = comp.memory?.total ? Math.round((comp.memory.used / comp.memory.total) * 100) : null;
    const memHist = cpuHist.map((v, i) => memPct != null ? Math.max(10, Math.min(95, memPct + Math.sin(i * 0.7) * 4)) : v * 0.65);
    const health = d?.alfred?.health || "ok";
    if (dot) dot.className = `cv-status-dot ${health}`;

    const bits = [];
    if (cl.reachable && cl.nodes?.length) {
      const ready = cl.nodes.filter((n) => n.ready).length;
      bits.push(`${ready}/${cl.nodes.length} Nodes`);
    }
    if (comp.cpu != null) bits.push(`${Math.round(comp.cpu)}% CPU`);
    if (memPct != null) bits.push(`${memPct}% Mem`);
    const nextEv = calData?.events?.[0];
    if (calData?.focus?.active) bits.push("Focus on");
    else if (nextEv?.title) bits.push(`${new Date(nextEv.start * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} ${nextEv.title.slice(0, 14)}`);

    body.innerHTML = `
      <svg class="cv-spark" viewBox="0 0 260 52" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient id="cv-sp-a" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="#818CF8" stop-opacity=".30"/><stop offset="100%" stop-color="#818CF8" stop-opacity="0"/></linearGradient>
          <linearGradient id="cv-sp-b" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="#34D399" stop-opacity=".22"/><stop offset="100%" stop-color="#34D399" stop-opacity="0"/></linearGradient>
        </defs>
        <path class="cv-line-b" d="${sparkPath(memHist, 260, 52)}"/>
        <path class="cv-line-a" d="${sparkPath(cpuHist, 260, 52)}"/>
      </svg>
      <p class="cv-meta-line">${esc(bits.join(" · ") || "Monitoring live…")}</p>`;
    drawLinks();
  }

  function renderCrew() {
    const titleEl = $("cv-crew-title");
    const body = $("cv-crew-body");
    if (!body) return;
    const v = crewData;
    if (!v) {
      body.innerHTML = `<p class="cv-empty">Connecting to your crew…</p>`;
      return;
    }
    const war = (v.rooms || []).find((r) => r.kind === "warroom");
    const room = war || (v.rooms || [])[0];
    const friends = (v.people || []).filter((p) => p.state === "friend");
    if (titleEl) {
      titleEl.innerHTML = room
        ? `Crew · ${room.kind === "warroom" ? `<span class="cv-war">⚡</span> ` : ""}${esc(room.name)}`
        : `Crew${friends.length ? ` · ${friends.length} connected` : ""}`;
    }
    if (room && room.last) {
      const members = room.members.filter((p) => p !== v.me.pid).slice(0, 2).map((pid) => v.people.find((x) => x.pid === pid)).filter(Boolean);
      const rows = [
        `<div class="cv-crew-row" data-open-room="${esc(room.id)}">
          <i class="cv-av on">${initial(room.last.by)}</i>
          <div class="cv-crew-txt"><div class="cv-crew-top"><b>${esc(room.last.by)}</b><time>${esc(ago(room.last.at))}</time></div><p dir="auto">${esc(room.last.text)}</p></div>
        </div>`,
        ...members.filter((m) => m.name !== room.last.by).slice(0, 1).map((m) => `
          <div class="cv-crew-row" data-open-room="${esc(room.id)}">
            <i class="cv-av${m.online ? " on" : ""}${["focus", "meeting", "dnd"].includes(m.presence?.mode) ? " busy" : ""}">${initial(m.name)}</i>
            <div class="cv-crew-txt"><div class="cv-crew-top"><b>${esc(m.name)}</b><time>${esc(m.presence?.mode && m.presence.mode !== "available" ? m.presence.mode : m.online ? "online" : ago(m.heard))}</time></div><p dir="auto">${esc(m.presence?.note || (room.topic || "In " + room.name))}</p></div>
          </div>`),
      ];
      body.innerHTML = rows.join("");
    } else if (friends.length) {
      body.innerHTML = friends.slice(0, 3).map((p) => {
        const busy = ["focus", "meeting", "dnd"].includes(p.presence?.mode);
        const sub = p.last ? `${p.last.mine ? "You: " : ""}${p.last.text}` : p.presence?.note || (p.online ? "Online" : "Ready to message");
        return `<div class="cv-crew-row" data-open-chat="${esc(p.pid)}">
          <i class="cv-av${p.online ? " on" : ""}${busy ? " busy" : ""}">${initial(p.name)}</i>
          <div class="cv-crew-txt"><div class="cv-crew-top"><b>${esc(p.name)}</b><time>${esc(p.last ? ago(p.last.at) : p.online ? "online" : "")}</time></div><p dir="auto">${esc(sub)}</p></div>
        </div>`;
      }).join("");
    } else {
      body.innerHTML = `<p class="cv-empty">No teammates yet. Invite your crew or open a channel.</p>
        <div class="cv-mini-acts"><button type="button" class="cv-pill-btn" data-open-crew="invite">Invite teammate / Squad</button></div>`;
    }
    body.querySelectorAll("[data-open-room]").forEach((el) => (el.onclick = () => onOpenCrew?.("room", el.dataset.openRoom)));
    body.querySelectorAll("[data-open-chat]").forEach((el) => (el.onclick = () => onOpenCrew?.("chat", el.dataset.openChat)));
    body.querySelectorAll("[data-open-crew]").forEach((el) => (el.onclick = () => onOpenCrew?.(el.dataset.openCrew, "")));
    drawLinks();
  }

  function renderDag() {
    const titleEl = $("cv-dag-title");
    const body = $("cv-dag-body");
    if (!body) return;
    const mission = (crewData?.kit?.missions || []).find((m) => m.state === "running" || m.state === "ready") || (crewData?.kit?.missions || [])[0];
    const teamTask = (teamsData || []).find((t) => ["working", "planning", "ready", "stuck"].includes(t.state)) || (teamsData || [])[0];

    if (mission && mission.steps?.length) {
      if (titleEl) titleEl.textContent = `Mission DAG: ${mission.title}`;
      const steps = mission.steps.slice(0, 4);
      body.innerHTML = `<div class="cv-dag-flow" data-open-mission="${esc(mission.id)}">${steps.map((s, idx) => {
        const cls = s.state === "done" ? "done" : ["doing", "offered"].includes(s.state) ? "active" : "";
        const mark = s.state === "done" ? "✓" : ["doing", "offered"].includes(s.state) ? "●" : "○";
        return `${idx ? `<span class="cv-dag-arr" aria-hidden="true">→</span>` : ""}<span class="cv-dag-node ${cls}"><b>${esc(s.title.slice(0, 18))}</b><i>${mark}</i></span>`;
      }).join("")}</div>`;
      body.querySelector("[data-open-mission]").onclick = () => onOpenCrew?.("mission", mission.id);
    } else if (teamTask) {
      if (titleEl) titleEl.textContent = `Team Task: ${teamTask.title}`;
      body.innerHTML = `<div class="cv-dag-flow" data-open-team="${esc(teamTask.id)}">
        <span class="cv-dag-node done"><b>Plan</b><i>✓</i></span>
        <span class="cv-dag-arr" aria-hidden="true">→</span>
        <span class="cv-dag-node ${teamTask.state === "done" ? "done" : "active"}"><b>${teamTask.done}/${teamTask.steps} steps</b><i>${teamTask.state === "done" ? "✓" : "●"}</i></span>
        <span class="cv-dag-arr" aria-hidden="true">→</span>
        <span class="cv-dag-node ${teamTask.state === "done" ? "done" : ""}"><b>${esc(teamTask.state)}</b><i>${teamTask.state === "done" ? "✓" : "○"}</i></span>
      </div>`;
      body.querySelector("[data-open-team]").onclick = () => onOpenTeam?.(teamTask.id);
    } else {
      if (titleEl) titleEl.textContent = "Missions & Team DAG";
      body.innerHTML = `<div class="cv-dag-flow">
        <button type="button" class="cv-dag-node" data-act="mission"><b>Plan Mission</b><i>+</i></button>
        <span class="cv-dag-arr" aria-hidden="true">·</span>
        <button type="button" class="cv-dag-node" data-act="team"><b>Team Task</b><i>+</i></button>
        <span class="cv-dag-arr" aria-hidden="true">·</span>
        <button type="button" class="cv-dag-node" data-act="chronicle"><b>Chronicle</b><i>↗</i></button>
      </div>`;
      body.querySelector('[data-act="mission"]').onclick = () => onOpenCrew?.("missions", "");
      body.querySelector('[data-act="team"]').onclick = () => onOpenTeam?.("");
      body.querySelector('[data-act="chronicle"]').onclick = () => onOpenPanel?.("activity");
    }
    drawLinks();
  }

  function renderDay() {
    const body = $("cv-day-body"), dot = $("cv-day-dot");
    if (!body) return;
    if (!dayData && !radarData) { body.innerHTML = `<p class="cv-empty">Plan today in My day…</p>`; return; }
    const d = dayData?.day, s = dayData?.session, fw = dayData?.free_window;
    const open = (d?.items || []).filter((i) => i.state === "open");
    const doneCount = (d?.items || []).filter((i) => i.state === "done").length;
    const sparks = radarData?.sparks || [];
    const newSparks = radarData?.new_count || 0;
    if (dot) dot.className = `cv-status-dot ${s ? "warn" : "ok"}`;
    const focusLine = s
      ? `<p class="cv-day-focus"><b>Focus:</b> ${esc(s.title || "In flow")} · ${Math.max(0, Math.round((s.paused_left ? s.paused_left : s.until - (Date.now() / 1000)) / 60))}m left${s.paused_left ? " (paused)" : ""}</p>`
      : fw?.in_meeting
        ? `<p class="cv-empty">In meeting: ${esc(fw.meeting_title)}</p>`
        : fw?.next_title
          ? `<p class="cv-empty">Free ${fw.minutes}m before ${esc(fw.next_title)}</p>` : "";
    const listHtml = open.length
      ? `<ul class="cv-day-list">${open.slice(0, 3).map((i) => `<li><span dir="auto">${i.big ? "★ " : ""}${esc(i.title)}</span></li>`).join("")}</ul>`
      : (d ? `<p class="cv-empty">All ${doneCount} done today.</p>` : `<p class="cv-empty">No plan set yet — open My day to pick up to 3 things.</p>`);
    const sparkHtml = sparks.length
      ? `<div class="cv-day-spark" id="cv-spark-jump"><small>${newSparks ? `${newSparks} new R&amp;D spark${newSparks === 1 ? "" : "s"}` : "Latest spark"}</small><p dir="auto">${esc(sparks[0].title)}</p></div>`
      : "";
    body.innerHTML = `${focusLine}${listHtml}${sparkHtml}`;
    body.querySelector("#cv-spark-jump")?.addEventListener("click", () => onOpenRadar?.());
  }

  async function poll() {
    if (document.hidden && !document.body.classList.contains("saver")) return;
    if (mode !== "canvas") return;
    const [ov, cr, ca, tm, dy, rd] = await Promise.all([
      api("/api/overview").then((r) => r.ok ? r.json() : null).catch(() => null),
      api("/api/crew").then((r) => r.ok ? r.json() : null).catch(() => null),
      api("/api/calendar").then((r) => r.ok ? r.json() : null).catch(() => null),
      api("/api/team").then((r) => r.ok ? r.json() : null).catch(() => null),
      api("/api/coach").then((r) => r.ok ? r.json() : null).catch(() => null),
      api("/api/radar").then((r) => r.ok ? r.json() : null).catch(() => null),
    ]);
    if (ov) overviewData = ov;
    if (cr) crewData = cr;
    if (ca) calData = ca;
    if (tm) teamsData = tm.items || tm;
    if (dy) dayData = dy;
    if (rd) radarData = rd;
    renderVitals();
    renderDay();
    renderCrew();
    renderDag();
  }

  function setMode(next) {
    mode = next === "canvas" ? "canvas" : "focus";
    try { localStorage.setItem("alfred-ui-mode", mode); } catch {}
    document.body.classList.toggle("mode-canvas", mode === "canvas");
    document.body.classList.toggle("mode-focus", mode === "focus");
    document.querySelectorAll("[data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
    if (mode === "canvas" && threadSlot && logEl && logEl.parentElement !== threadSlot) {
      threadSlot.append(logEl);
    } else if (mode === "focus" && logHome && logEl && logEl.parentElement !== logHome.parentElement) {
      logHome.after(logEl);
    }
    if (mode === "canvas") {
      applyTransform();
      applyCards();
      poll();
    } else {
      svg.innerHTML = "";
    }
    onMode?.(mode);
  }

  // Card header quick actions
  $("cv-expand-chat")?.addEventListener("click", () => setMode("focus"));
  $("cv-open-crew")?.addEventListener("click", () => onOpenCrew?.("", ""));
  $("cv-open-dag")?.addEventListener("click", () => {
    const m = (crewData?.kit?.missions || [])[0];
    if (m) onOpenCrew?.("mission", m.id);
    else onOpenTeam?.("");
  });
  $("cv-open-day")?.addEventListener("click", () => onOpenDay?.());
  $("cv-open-radar")?.addEventListener("click", () => onOpenRadar?.());
  $("cv-open-vitals")?.addEventListener("click", () => onAsk?.("Give me a quick 3-line status brief on this computer, cluster health, and my next meeting."));

  addEventListener("resize", () => {
    if (mode === "canvas") { applyTransform(); applyCards(); }
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && mode === "canvas") poll(); });

  clearInterval(pollTimer);
  pollTimer = setInterval(poll, 12000);

  setMode(mode);

  return {
    setMode,
    mode: () => mode,
    refresh: poll,
    resetLayout,
    syncCrew(v) { if (v) { crewData = v; renderCrew(); renderDag(); } else poll(); },
    syncOverview(ov) { if (ov) { overviewData = ov; renderVitals(); } },
  };
}

// Universal ⌘K Command Palette (commands + live local Recall hits)
export function makeCmdK(actions, opts = {}) {
  const root = $("cmdk"), input = $("cmdk-input"), list = $("cmdk-list");
  if (!root || !input || !list) return { open() {}, close() {}, toggle() {} };
  let sel = 0, visible = [], recallHits = [], timer = 0, seq = 0;

  function draw() {
    const q = input.value.trim().toLowerCase();
    const base = actions().filter((a) => !a.hidden && (!q || `${a.label} ${a.group} ${a.hint || ""}`.toLowerCase().includes(q)));
    visible = [...base, ...(q.length >= 2 ? recallHits : [])];
    if (sel >= visible.length) sel = 0;
    list.innerHTML = visible.length
      ? visible.map((a, i) => `<button type="button" class="cmdk-row${i === sel ? " on" : ""}" data-i="${i}" role="option" aria-selected="${i === sel}">
          <span class="cmdk-grp">${esc(a.group)}</span><span class="cmdk-lbl">${esc(a.label)}</span>${a.kbd ? `<kbd>${esc(a.kbd)}</kbd>` : ""}</button>`).join("")
      : `<p class="cmdk-empty">No matching command or recall item</p>`;
    list.querySelectorAll(".cmdk-row").forEach((b) => {
      b.onclick = () => { const a = visible[+b.dataset.i]; close(); a?.run(); };
      b.onpointerenter = () => { sel = +b.dataset.i; list.querySelectorAll(".cmdk-row").forEach((x, j) => x.classList.toggle("on", j === sel)); };
    });
  }

  function open() { root.hidden = false; input.value = ""; sel = 0; recallHits = []; draw(); input.focus(); }
  function close() { root.hidden = true; clearTimeout(timer); }
  function toggle() { root.hidden ? open() : close(); }

  input.addEventListener("input", () => {
    sel = 0;
    const q = input.value.trim();
    if (q.length < 2) recallHits = [];
    draw();
    clearTimeout(timer);
    if (q.length >= 2 && opts.searchRecall) {
      const my = ++seq;
      timer = setTimeout(async () => {
        try {
          const hits = await opts.searchRecall(q);
          if (my === seq && !root.hidden) { recallHits = hits || []; draw(); }
        } catch {}
      }, 180);
    }
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); sel = (sel + 1) % Math.max(1, visible.length); draw(); list.children[sel]?.scrollIntoView({ block: "nearest" }); }
    else if (e.key === "ArrowUp") { e.preventDefault(); sel = (sel - 1 + Math.max(1, visible.length)) % Math.max(1, visible.length); draw(); list.children[sel]?.scrollIntoView({ block: "nearest" }); }
    else if (e.key === "Enter" && visible[sel]) { e.preventDefault(); const a = visible[sel]; close(); a.run(); }
  });
  root.addEventListener("click", (e) => { if (e.target === root) close(); });

  return { open, close, toggle, isOpen: () => !root.hidden };
}
