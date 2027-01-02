import { Drop } from "./drop.js";
import { makePanels } from "./panels.js";
import { makeTeam } from "./team.js";
import { makeSkills } from "./skills.js";
import { makeBoard } from "./board.js";
import { makeAtlas } from "./atlas.js";
import { makeVault } from "./vault.js";
import { makeMattermost } from "./mattermost.js";
import { makeCrew } from "./crew.js";
import { makeComputers } from "./computers.js";
import { startDeck } from "./deck.js";
import { makeCanvas, makeCmdK } from "./canvas.js";

const $ = (id) => document.getElementById(id);
const native = window.AlfredoNative || null;           // present inside the Android app
if (native) document.body.classList.add("is-native");
// Inside the native Linux app (linux/alfred-app): files save straight to ~/Downloads/Alfred, opened from here.
const desktopApp = window.AlfredDesktop || null;
if (desktopApp) document.body.classList.add("is-desktop-app");
// In a phone's browser, mostly the iPhone's Home Screen web app (no native shell there): pushes come
// through the service worker (sw.js, webpush.py) and the computer-only menu items hide.
const phoneWeb = !native && !desktopApp && (/iPhone|iPad|iPod|Android/.test(navigator.userAgent) ||
  (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1));
if (phoneWeb) document.body.classList.add("is-webapp");
const standalone = window.matchMedia?.("(display-mode: standalone)").matches || navigator.standalone === true;
const CID = Math.random().toString(36).slice(2, 10);    // this screen, so only it speaks its own answers

// ---------- config: where Alfred lives and our key to it ----------
let pendingPair = "";  // a code from the QR (#pair=123456): pair without typing (the relay address opens with it)
// the Linux screensaver window (#saver=1): desk mode, silent, closes at the first key or click. Read before
// loadConfig clears the address, and never saved, so the main window never turns into a screensaver.
const SAVER = new URLSearchParams(location.hash.slice(1)).get("saver") === "1";
// the Mac lock screen panel (#saver=1&lock=1): only the slides, on a clear page above the wallpaper
const cfg = loadConfig();
function loadConfig() {
  let c = {};
  try { c = JSON.parse(native ? native.getConfig() : localStorage.getItem("alfredo") || "{}"); } catch {}
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get("t")) {  // the computer's window is handed its token in the address; keep it, so a reload stays signed in
    c.token = h.get("t"); history.replaceState(null, "", location.pathname);
    if (!native) { try { localStorage.setItem("alfredo", JSON.stringify({ ...c, server: undefined })); } catch {} }
  }
  if (/^\d{6}$/.test(h.get("pair") || "")) { pendingPair = h.get("pair"); history.replaceState(null, "", location.pathname); }
  if (!native) c.server = location.origin;
  if (native) {  // the phone can be paired with several computers; one is in use (c.server / c.token)
    if (!Array.isArray(c.computers)) c.computers = c.server && c.token ? [{ id: newId(), name: hostOf(c.server), server: c.server, token: c.token }] : [];
    const cur = c.computers.find((x) => x.id === c.current) || c.computers[0];
    c.current = cur?.id || ""; c.server = cur?.server || c.server || ""; c.token = cur?.token || "";
  }
  c.lang = c.lang || "en-US";
  c.speak = c.speak !== false;
  c.followup = c.followup !== false;
  c.engine = c.engine || "alfred";   // "alfred": Whisper + Piper on the PC when it has them; "device": this screen's own speech
  return c;
}
function newId() { return Math.random().toString(36).slice(2, 10); }
function hostOf(url) { try { return new URL(url).hostname; } catch { return "Computer"; } }
function currentComputer() { return (cfg.computers || []).find((x) => x.id === cfg.current); }
function saveConfig() {
  if (native) { const cur = currentComputer(); if (cur) { cur.server = cfg.server; cur.token = cfg.token; } }
  const s = JSON.stringify(cfg);
  native ? native.setConfig(s) : localStorage.setItem("alfredo", s);
}
const api = (path, opts = {}) => fetch(cfg.server.replace(/\/$/, "") + path, {
  ...opts, headers: { "Content-Type": "application/json", ...(cfg.token ? { Authorization: "Bearer " + cfg.token } : {}), ...(opts.headers || {}) },
});

// ---------- the drop ----------
const drop = new Drop($("drop"), { onTap: () => { if (!ptt.held && !ptt.swallow) toggleListening(); } });
// tr is defined further down: the deck asks for words only after its first reading comes back
const deck = startDeck($("deck"), {
  api,
  tr: (s) => tr(s),
  onAsk: (prompt) => {
    if (SAVER) return;
    if (deskOn) setDesk(false);
    sayText(prompt);
  },
  onOpen: (what) => {
    if (SAVER) return;
    if (deskOn) setDesk(false);
    if (what === "reminders") panels.reminders();
    if (what === "agents") panels.agents();
  },
});
const haptic = (ms = 12) => { native ? native.vibrate(ms) : navigator.vibrate?.(ms); };

// ---------- greeting and state line ----------
const fa = () => cfg.lang.startsWith("fa");
function greet(name) {
  const now = new Date(), h = now.getHours(), d = now.getDay();
  const master = `Master ${name}`;
  let line;
  if (fa()) line = h < 5 ? `هنوز بیدارید، ارباب ${name}؟` : h < 12 ? `صبح بخیر، ارباب ${name}.` : h < 18 ? `عصر بخیر، ارباب ${name}.` : `شب بخیر، ارباب ${name}.`;
  else {
    const part = h < 5 ? "Still up" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
    const special = [
      [now.getMonth() === 11 && now.getDate() === 21, `The longest night, ${master}. I've kept the lamps lit.`],
      [h >= 23 || h < 5, `Still up, ${master}? The city can spare you for a few hours.`],
      [d === 5, `Friday, ${master}. Perhaps nothing brave goes to production today.`],
      [d === 1 && h < 12, `Monday, ${master}. The city stayed quiet in your absence.`],
      [Math.random() < 0.1, `The cave is in order, ${master}.`],
    ].find(([when]) => when);
    line = special ? special[1] : `${part}, ${master}.`;
  }
  $("greeting").textContent = line;
}
greet("there");
let busy = false, listening = false, speaking = false;
const pendingApprovals = [];
function setState(text) { $("state").textContent = (typeof tr === "function" ? tr(text) : text); }
function refreshState() {
  if (pendingApprovals.length) { drop.setState("attention"); setState("Waiting for your go-ahead."); }
  else if (listening) { drop.setState("listening"); }
  else if (speaking) { drop.setState("speaking"); setState("Speaking. Tap the drop to stop."); }
  else if (busy) { drop.setState("thinking"); setState(liveP ? liveP.text : "Working on it."); }
  else { drop.setState("idle"); setState(document.body.classList.contains("is-empty") ? "Tap the drop and say what you need." : "Tap the drop to talk."); }
  $("stop").hidden = !busy; $("send").hidden = busy;
  document.body.classList.toggle("is-busy", busy || listening);
  document.body.dataset.state = pendingApprovals.length ? "attention" : listening ? "listening" : speaking ? "speaking" : busy ? "thinking" : "idle";
  const stTag = $("cv-thread-state");
  if (stTag) stTag.textContent = pendingApprovals.length ? "Needs approval" : listening ? "Listening" : speaking ? "Speaking" : busy ? "Working" : "Ready";
}

// ---------- conversation rendering ----------
const log = $("log");
let current = null;     // the Alfred message being streamed
const acts = new Map(); // tool id -> element

function esc(s) { return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
// Markdown, line by line: headings, bullet and numbered lists (nested by indent), tables,
// code blocks, block quotes, bold, italic and inline code. Everything is escaped first.
function inline(t) {
  return t.replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[\s(])\*([^*\s][^*\n]*?)\*(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>")
    .replace(/(^|[\s(])_([^_\s][^_\n]*?)_(?=[\s).,;:!?]|$)/g, "$1<em>$2</em>");
}
function md(src) {
  const blocks = [];
  const text = esc(src).replace(/```[^\n]*\n([\s\S]*?)(```|$)/g, (_, code) => { blocks.push(code.replace(/\n$/, "")); return `\n\u0000${blocks.length - 1}\u0000\n`; });
  const lines = text.split("\n");
  const out = [];
  let para = [], list = null; // list: {type, items: [{depth, html}]}
  const flushPara = () => { if (para.length) out.push(`<p dir="auto">${inline(para.join("<br>"))}</p>`); para = []; };
  const flushList = () => {
    if (!list) return;
    const t = list.type;
    let html = "", cur = -1;
    for (const it of list.items) {
      if (it.depth > cur) while (cur < it.depth) { html += `<${t}>`; cur++; } // nested list opens inside the open item
      else { html += "</li>"; while (cur > it.depth) { html += `</${t}></li>`; cur--; } }
      html += `<li dir="auto">${inline(it.html)}`;
    }
    html += "</li>"; while (cur > 0) { html += `</${t}></li>`; cur--; } html += `</${t}>`;
    out.push(html); list = null;
  };
  const flush = () => { flushPara(); flushList(); };
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    let m;
    if (!l.trim()) { flush(); continue; }
    if ((m = l.trim().match(/^\u0000(\d+)\u0000$/))) { flush(); out.push(`<pre dir="ltr"><code>${blocks[+m[1]]}</code></pre>`); continue; }
    if (/^\s*\|.*\|\s*$/.test(l)) { // a table: this line and the ones after it
      flush();
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { rows.push(lines[i]); i++; }
      i--;
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));
      const body = rows.filter((r) => !/^\s*\|[\s:|-]+\|\s*$/.test(r)).map(cells);
      const [head, ...rest] = body;
      out.push(`<div class="table-wrap"><table><thead><tr>${head.map((c) => `<th dir="auto">${c}</th>`).join("")}</tr></thead><tbody>${rest.map((r) => `<tr>${r.map((c) => `<td dir="auto">${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    if ((m = l.match(/^\s*(#{1,4})\s+(.*)$/))) { flush(); out.push(`<h4 dir="auto">${inline(m[2].replace(/\s*#+\s*$/, ""))}</h4>`); continue; }
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(l)) { flush(); out.push("<hr>"); continue; }
    if ((m = l.match(/^\s*&gt;\s?(.*)$/))) { flush(); out.push(`<blockquote dir="auto">${inline(m[1])}</blockquote>`); continue; }
    if ((m = l.match(/^(\s*)([-*•]|\d+[.)])\s+(.*)$/))) {
      flushPara();
      const type = /\d/.test(m[2]) ? "ol" : "ul";
      const depth = Math.min(2, Math.floor(m[1].replace(/\t/g, "  ").length / 2));
      if (!list) list = { type, items: [] };
      list.items.push({ depth: list.items.length ? depth : 0, html: m[3] });
      continue;
    }
    if (list && /^\s{2,}\S/.test(l)) { list.items[list.items.length - 1].html += "<br>" + l.trim(); continue; } // continuation of an item
    flushList();
    para.push(l);
  }
  flush();
  return out.join("");
}
// The chat stays on its newest line while Alfred writes, whatever makes it grow (words, steps, pictures, a taller
// message box). Scroll up to read and it lets go; come back to the end, press Latest or send something, and it follows again.
let follow = true, lastTop = 0, handAt = -1e9;
const gap = () => log.scrollHeight - log.scrollTop - log.clientHeight;
function pin() { log.scrollTop = log.scrollHeight; lastTop = log.scrollTop; $("jump").hidden = true; }
function followAgain() { follow = true; pin(); }
// Phone keyboard: the app window shrinks to make room for it. Mark it on the body so the start screen folds the drop
// away and the message box stays above the keyboard (CSS: body.kb-open).
(() => {
  let tall = 0;
  const check = () => {
    const h = window.visualViewport ? visualViewport.height : innerHeight;
    if (h > tall) tall = h;
    const typing = /^(TEXTAREA|INPUT)$/.test((document.activeElement || {}).tagName || "");
    document.body.classList.toggle("kb-open", typing && h < tall * 0.8);
  };
  addEventListener("resize", check);
  if (window.visualViewport) visualViewport.addEventListener("resize", check);
  addEventListener("focusin", () => setTimeout(check, 250));
  addEventListener("focusout", () => setTimeout(check, 120));
  addEventListener("orientationchange", () => { tall = 0; setTimeout(check, 400); });
  check();
})();
const grown = new ResizeObserver(() => {
  if (!log.clientHeight) return;                                             // the chat isn't on screen (desk mode)
  if (performance.now() - handAt < 500) { follow = gap() < 24; return; }     // they opened a step: leave it under the pointer
  if (follow) pin(); else if (gap() > 80 && !document.body.classList.contains("is-empty")) $("jump").hidden = false;
});
grown.observe(log);
new MutationObserver((ms) => ms.forEach((m) => { m.addedNodes.forEach((n) => n.nodeType === 1 && grown.observe(n)); m.removedNodes.forEach((n) => n.nodeType === 1 && n.parentNode !== log && grown.unobserve(n)); })).observe(log, { childList: true });
log.addEventListener("scroll", () => {
  if (!log.clientHeight) return;
  const up = log.scrollTop < lastTop - 1; lastTop = log.scrollTop;
  if (up && gap() > 2) follow = false; else if (gap() < 24) { follow = true; $("jump").hidden = true; }
}, { passive: true });
log.addEventListener("click", (e) => { if (e.target.closest("summary, .steps-head")) handAt = performance.now(); }, true);
function add(el) { log.querySelector(".empty-state")?.remove(); if (!el.classList.contains("stepgroup")) foldSteps(); log.append(el); if (liveP) log.append(live); if (later.childElementCount) log.append(later); document.body.classList.remove("is-empty"); refreshState(); return el; }
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
function userMsg(text, ts, files) {
  const d = document.createElement("div"); d.className = "msg user";
  d.innerHTML = `${files?.length ? `<div class="msg-files"></div>` : ""}<p dir="auto">${esc(text)}</p>${ts ? `<time>${esc(clock(ts))}</time>` : ""}`;
  if (files?.length) {
    const box = d.querySelector(".msg-files");
    files.forEach((f) => box.append(attachThumb(f)));
  }
  return add(d);
}
const IMG_EXT_RE = /\.(png|jpe?g|gif|webp|bmp|svg|heic|heif|avif)$/i;
function isImageFile(name = "", mime = "") {
  return /^image\//i.test(mime || "") || IMG_EXT_RE.test(name || "");
}
// An attachment in a sent message: an image's thumbnail (fetched with the device key, so a blob URL), else a name chip.
const thumbCache = new Map();
const fileImgCache = new Map();
function attachThumb(f) {
  const isImg = isImageFile(f.name, f.mime);
  const el = document.createElement(isImg ? "button" : "span");
  el.className = isImg ? "att-thumb" : "att-chip";
  if (!isImg) { el.innerHTML = `<b>${esc((f.name.match(/\.([a-z0-9]{1,5})$/i) || [, "file"])[1].toUpperCase())}</b><span dir="auto">${esc(f.name)}</span>`; return el; }
  el.type = "button"; el.title = f.name; el.setAttribute("aria-label", f.name);
  const img = document.createElement("img"); img.alt = f.name; img.loading = "lazy"; el.append(img);
  const url = thumbCache.get(f.file) || api(`/api/uploads/${encodeURIComponent(f.file)}`).then((r) => r.ok ? r.blob() : Promise.reject()).then((b) => URL.createObjectURL(b));
  thumbCache.set(f.file, url);
  url.then((u) => { img.src = u; el.onclick = () => viewImage(u, f.name); }, () => { thumbCache.delete(f.file); el.classList.add("gone"); el.title = tr("That file is no longer available"); });
  return el;
}
function viewImage(url, name, onSave = null) {
  const v = document.createElement("div"); v.className = "img-view"; v.setAttribute("role", "dialog"); v.setAttribute("aria-label", name || "Image preview");
  v.innerHTML = `<div class="img-view-bar"><span class="img-view-name" dir="auto">${esc(name || "")}</span><div class="img-view-acts">${onSave ? `<button type="button" class="img-view-save">${native ? "Save" : "Download"}</button>` : ""}<button type="button" class="img-view-close" aria-label="Close">×</button></div></div><img alt="${esc(name || "")}" src="${url}">`;
  const close = () => { v.remove(); removeEventListener("keydown", esc_); };
  const esc_ = (e) => { if (e.key === "Escape") close(); };
  v.onclick = (e) => { if (e.target === v || e.target.closest(".img-view-close")) close(); };
  v.querySelector(".img-view-save")?.addEventListener("click", (e) => { e.stopPropagation(); onSave(); });
  addEventListener("keydown", esc_); document.body.append(v);
}
// a short confirmation at the bottom of the screen ("Copied")
let toastTimer = 0;
function toast(text) {
  const t = $("toast"); t.textContent = tr(text); t.classList.add("on");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("on"), 2200);
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch { const a = document.createElement("textarea"); a.value = text; document.body.append(a); a.select(); document.execCommand("copy"); a.remove(); }
  haptic(8); toast("Copied");
}
const COPY_ICON = `<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>`;
// a finished reply: a copy button for the whole of it, and one on each code block
function finish(el) {
  el.querySelectorAll("pre").forEach((pre) => {
    const b = document.createElement("button"); b.type = "button"; b.className = "code-copy"; b.innerHTML = COPY_ICON;
    b.setAttribute("aria-label", tr("Copy code")); b.onclick = () => copyText(pre.innerText); pre.append(b);
  });
  if (!el._raw?.trim()) return;
  const bar = document.createElement("div"); bar.className = "msg-tools";
  bar.innerHTML = `<button type="button" class="tool-btn">${COPY_ICON}<span>${esc(tr("Copy"))}</span></button>`;
  bar.querySelector("button").onclick = () => copyText(el._raw);
  el.append(bar);
}
function note(text, err) { const d = document.createElement("p"); d.className = "note" + (err ? " err" : ""); d.textContent = text; return add(d); }
function alfredoMsg() { const d = document.createElement("div"); d.className = "msg alfredo streaming"; d._raw = ""; return add(d); }
// after layout and fonts settle, so a long history opens at its newest line
function toBottom() {
  const go = () => { if (follow) pin(); };
  follow = true; go(); requestAnimationFrame(go); document.fonts?.ready.then(go); setTimeout(go, 400);
}
// What Alfred did on the computer. Steps in a row share one group; once Alfred moves on (says
// something, or the turn ends) a group of three or more folds into one line: "7 steps", tap to open.
let steps = null; // the group steps are going into now
function act(ev) {
  const d = document.createElement("details");
  d.className = "act running";
  d.innerHTML = `<summary><i class="op" aria-hidden="true"></i><span class="verb">${esc(ev.verb)}</span> <span class="cmd" dir="ltr">${esc(ev.summary)}</span></summary><pre dir="ltr"></pre>`;
  acts.set(ev.id, d);
  if (!steps || steps.parentNode !== log || steps.nextElementSibling && steps.nextElementSibling !== live && steps.nextElementSibling !== later) {
    steps = document.createElement("div"); steps.className = "stepgroup open";
    steps.innerHTML = `<button type="button" class="steps-head" aria-expanded="true"><i class="op" aria-hidden="true"></i><span class="steps-n"></span><span class="steps-last" dir="ltr"></span><svg class="caret" viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M2 4.5 6 8l4-3.5" fill="none" stroke="currentColor" stroke-width="1.6"/></svg></button><div class="steps-body"><div class="steps-inner"></div></div>`;
    const g = steps;
    g.querySelector(".steps-head").onclick = () => { const o = g.classList.toggle("open"); g.querySelector(".steps-head").setAttribute("aria-expanded", String(o)); };
    add(g);
  }
  steps.querySelector(".steps-inner").append(d);
  stepsLabel(steps);
  return d;
}
function stepsLabel(g) {
  const all = [...g.querySelectorAll(".act")], n = all.length, bad = all.filter((a) => a.classList.contains("failed")).length;
  const last = all[n - 1];
  g.classList.toggle("many", n >= 3);
  g.classList.toggle("failed", bad > 0);
  g.classList.toggle("running", all.some((a) => a.classList.contains("running")));
  g.querySelector(".steps-n").textContent = fa() ? `${n} قدم${bad ? `، ${bad} ناموفق` : ""}` : `${n} steps${bad ? `, ${bad} didn't work` : ""}`;
  g.querySelector(".steps-last").textContent = last ? `${last.querySelector(".verb").textContent} ${last.querySelector(".cmd").textContent}` : "";
}
function foldSteps() {
  if (!steps) return;
  stepsLabel(steps);
  if (steps.classList.contains("many")) { steps.classList.remove("open"); steps.querySelector(".steps-head").setAttribute("aria-expanded", "false"); }
  steps = null;
}

// ---------- live progress: what Alfred is doing right now, with a clock ----------
// The core sends `progress` {phase, text} as a turn moves: sending, thinking, writing, a step running,
// retrying after a dropped connection, or "slow" when Claude has said nothing for a while.
const live = document.createElement("div");
live.className = "live";
live.setAttribute("role", "status");
live.innerHTML = `<i aria-hidden="true"></i><span class="t" dir="auto"></span><span class="s"></span>`;
let liveP = null, liveStart = 0, liveTimer = null;
function liveTick() {
  const n = Math.floor((Date.now() - liveStart) / 1000);
  live.querySelector(".s").textContent = n >= 3 ? (n < 60 ? `${n}s` : `${Math.floor(n / 60)}m ${n % 60}s`) : "";
}
// Messages that haven't reached Alfred's hands yet: he's on something else, or the connection is away. They sit under
// the live line until he takes them up (the "user" event with the same id).
const later = document.createElement("div"); later.className = "later";
function waitingMsg(mid, text, files) {
  if ([...later.children].some((x) => x.dataset.mid === mid)) return;
  const d = document.createElement("div"); d.className = "msg user waits"; d.dataset.mid = mid;
  d.innerHTML = `<p dir="auto">${esc(text || (files || []).map((f) => f.name).join(", "))}</p><small></small>`;
  later.append(d); log.querySelector(".empty-state")?.remove(); log.append(later); document.body.classList.remove("is-empty"); laterWords();
}
function laterWords() { const on = ws?.readyState === 1; later.querySelectorAll("small").forEach((s) => (s.textContent = tr(on ? "Next, when he's done" : "Goes out when Alfred is back"))); }
function notWaiting(mid) { [...later.children].find((x) => x.dataset.mid === mid)?.remove(); if (!later.childElementCount) later.remove(); }
function showProgress(p) {
  if (!p) {
    liveP = null; live.remove(); clearInterval(liveTimer); liveTimer = null;
    return refreshState();
  }
  const changed = !liveP || liveP.phase !== p.phase || liveP.text !== p.text;
  if (changed && p.phase !== "slow") liveStart = Date.now(); // "slow" keeps counting from when the wait began
  liveP = p; live.dataset.phase = p.phase;
  live.querySelector(".t").textContent = tr(p.text) + "…";
  if (live.parentNode !== log || (live.nextSibling && live.nextSibling !== later)) log.insertBefore(live, later.parentNode === log ? later : null);
  liveTick();
  if (!liveTimer) liveTimer = setInterval(liveTick, 1000);
  refreshState();
}

function handle(ev, replay = false) {
  // a task's own steps live in its task view; only its go-aheads use the main sheet
  if (ev.task && (ev.type === "turn_end" || ev.type === "file")) return;
  switch (ev.type) {
    case "hello":
      showHands(ev.hands);
      userName = ev.user; greet(ev.user); checkVoice();
      if (ev.engine) engineName = engineOf(ev.engine);
      if (ev.watch) applyWatch(ev.watch);
      api("/api/accounts").then((r) => r.ok && r.json()).then((j) => j && setAccount(j)).catch(() => {});
      log.replaceChildren(); later.replaceChildren(); acts.clear(); current = null;
      document.body.classList.toggle("is-empty", !ev.history.length);
      steps = null; ev.history.forEach((e) => handle(e, true)); foldSteps(); $("jump").hidden = true;
      if (!ev.history.length) emptyState();
      if (!ev.busy) log.querySelectorAll(".act.running").forEach((d) => { d.classList.remove("running"); d.classList.add("done"); });
      busy = ev.busy; pendingApprovals.length = 0;
      (ev.pending || []).forEach((p) => handle(p, true));
      showProgress(ev.busy ? (ev.progress || { phase: "thinking", text: "Working on it" }) : null);
      (ev.waiting || []).forEach((w) => waitingMsg(w.mid, w.text, w.files));
      resend(ev);
      toBottom();
      teamCards.clear(); team.refresh(); crew.changed(); canvas?.refresh();
      break;
    case "queued": waitingMsg(ev.mid, ev.text, ev.files); break;
    case "got": unsent.delete(ev.mid); break;
    case "resumed": note(tr(ev.on ? "Alfred was restarted in the middle of this. He's carrying on." : "Alfred was restarted in the middle of this. Say \"carry on\" if you still want it.")); break;
    case "user":
      current = null; if (ev.mid) { unsent.delete(ev.mid); notWaiting(ev.mid); }
      if (ev.rule && ev.kind === "task") { const d = document.createElement("div"); d.className = "alert rule-run task-note"; d.innerHTML = `<i aria-hidden="true"></i><p dir="auto">${esc(ev.rule)} finished, ${esc(ev.at)}. <button class="link" type="button">Open the task</button></p>`; d.querySelector("button").onclick = () => panels.task(ev.task); add(d); }
      else if (ev.rule) { const d = document.createElement("div"); d.className = "alert rule-run"; d.innerHTML = `<i aria-hidden="true"></i><p dir="auto">Daily rule, ${esc(ev.at)}: <b>${esc(ev.rule)}</b></p>`; add(d); }
      else userMsg(ev.text, ev.ts, ev.files);
      break;
    case "rituals": if (!replay) renderRituals(ev.items); break;
    case "delta": {
      if (!current) current = alfredoMsg();
      current._raw += ev.text; current.innerHTML = md(current._raw);
      break;
    }
    case "text": // a finished block of Alfred's words
      if (!current) current = alfredoMsg();
      current._raw = ev.text; current.innerHTML = md(ev.text); current.classList.remove("streaming");
      finish(current); current = null;
      break;
    case "tool": current?.classList.remove("streaming"); current = null; act(ev); break;
    case "tool_result": {
      const d = acts.get(ev.id); if (!d) break;
      d.querySelector("pre").textContent = ev.output || "(no output)";
      d.classList.remove("running"); d.classList.add(ev.ok ? "done" : "failed");
      if (!ev.ok) d.querySelector(".verb").textContent = /declined|said no/i.test(ev.output || "") ? "Not run" : "Tried";
      const g = d.closest(".stepgroup"); if (g) stepsLabel(g);
      break;
    }
    case "approval":
      pendingApprovals.push(ev);
      if (!replay) { haptic(40); drop.ripple(0.1); }
      showSheet();
      break;
    case "approval_closed": {
      const i = pendingApprovals.findIndex((p) => p.id === ev.id);
      if (i >= 0) pendingApprovals.splice(i, 1);
      if (!ev.allowed) note(`Not run: ${ev.summary}`);
      showSheet();
      break;
    }
    case "progress": if (!replay) showProgress(ev); break;
    case "status":
      busy = ev.state === "thinking";
      if (!busy) showProgress(null);
      if (!busy && current) { current.classList.remove("streaming"); current = null; }
      break;
    case "turn_end":
      busy = false; showProgress(null); foldSteps();
      if (current) { current.classList.remove("streaming"); current = null; }
      if (!replay) {
        drop.ripple(0.06);
        if (ev.cid === CID && voiceTurn) { if (cfg.speak && ev.text) { followAfterSpeech = cfg.followup; say(ev.text); } else if (cfg.followup) setTimeout(startListening, 300); }
      }
      voiceTurn = false;
      break;
    case "alert": {
      if (ev.kind === "update") refreshUpdate();
      const d = document.createElement("div");
      d.className = `alert ${ev.level} ${ev.kind}`;
      d.innerHTML = `<i aria-hidden="true"></i><p dir="auto">${esc(ev.text)}</p>`;
      add(d);
      if (!replay) {
        haptic(ev.level === "bad" ? 60 : 20); drop.ripple(ev.level === "bad" ? 0.16 : 0.08);
        if (ev.kind === "briefing" && (deskOn || pendingBrief) && cfg.speak) say(ev.text);
        pendingBrief = false;
        refreshWatch();
      }
      break;
    }
    case "file": fileCard(ev, replay); break;
    case "reminder": reminderCard(ev, replay); break;
    case "reminders": if (!replay) panels.onReminders(); break;
    case "task": if (!replay) { panels.onTask(ev.task); taskCard(ev.task); } break;
    case "task_event": if (!replay) panels.onTaskEvent(ev.task, ev.entry); break;
    case "team": if (!replay) { team.onTeam(ev.team); teamCard(ev.team); canvas?.refresh(); } break;
    case "team_step": team.onStep(ev.team, ev.step); break;
    case "team_event": team.onEvent(ev.team, ev.step, ev.entry); break;
    case "team_gone": team.onGone(ev.team); teamCards.get(ev.team)?.remove(); teamCards.delete(ev.team); canvas?.refresh(); break;
    case "crew": if (ev.kind === "mattermost") { if (!replay && !mattermost.showing(ev)) { toast(`${ev.title}: ${ev.text}`.slice(0, 220)); haptic(20); } break; }
      if (!replay) { crew.changed(); canvas?.refresh(); if (!crew.showing(ev)) { toast(`${ev.title}: ${ev.text}`); haptic(20); } if (ev.ring) { chime(); haptic(400); if (cfg.speak && (deskOn || document.visibilityState === "visible")) say(`${ev.title}. ${ev.text}`); } } break;
    case "crew_changed": crew.changed(); canvas?.refresh(); break;
    case "vault": vault.on(ev); break;
    case "mattermost": if (!replay) mattermost.on(ev); break;
    case "skills": skills.on(ev); break;
    case "board": board.on(ev, replay); break;
    case "atlas": case "coach": case "radar": case "recall": case "workhub": case "meetings": case "nightshift": atlas.on(ev, replay); canvas?.refresh(); break;
    case "mode_changed":
      if (!replay) {
        if (ev.ui_mode === "canvas" || ev.ui_mode === "focus") canvas?.setMode(ev.ui_mode);
        if (ev.open_panel) atlas.open(ev.open_panel);
        toast(`Mode active: ${ev.name}`);
      }
      break;
    case "mcp_changed": panels.onMcp(); break;
    case "triggers_changed": panels.onTriggers(); break;
    case "focus_changed": panels.onFocus(); canvas?.refresh(); break;
    case "access": setAccess(ev.access); break;
    case "hands": showHands(ev); break;
    case "continuity":
      if (!replay) {
        if (ev.kind === "clipboard") toast(`Clipboard updated from ${ev.from}`);
        else if (ev.kind === "drop" && ev.item) toast(`AirDrop received: ${ev.item.name} from ${ev.item.from}`);
      }
      break;
    case "account": setAccount(ev); break;
    case "usage": setAccount(ev); panels.onUsage(ev); break;
    case "cleared": showProgress(null); log.replaceChildren(); acts.clear(); current = null; steps = null; document.body.classList.add("is-empty"); $("jump").hidden = true; emptyState(); break;
    case "error": note(ev.message, true); busy = false; break;
  }
  refreshState();
}

function renderDiff(diff) {
  return String(diff || "").split("\n").map((line) => {
    const cls = line.startsWith("@@") ? "diff-hunk"
      : line.startsWith("+++") || line.startsWith("---") ? "diff-head"
      : line.startsWith("+") ? "diff-add"
      : line.startsWith("-") ? "diff-del"
      : "diff-ctx";
    return `<span class="diff-line ${cls}">${esc(line)}</span>`;
  }).join("\n");
}

// ---------- approval sheet ----------
function showSheet() {
  const p = pendingApprovals[0];
  $("sheet").hidden = !p;
  if (!p) { wake(); return refreshState(); }
  const high = p.risk === "high";
  $("sheet").classList.toggle("high", high);
  $("sheet-kicker").textContent = high
    ? (p.context ? `This changes the cluster ${p.context}. Hold to confirm.` : "This one is hard to undo. Hold to confirm.")
    : "Alfred needs your go-ahead";
  if (p.task?.team) $("sheet-kicker").textContent += ` (Team task, ${p.task.from})`;
  if (p.task?.crew) $("sheet-kicker").textContent += ` (${p.task.from}'s task: ${p.task.title})`;
  $("sheet-title").textContent = p.title;
  const det = $("sheet-detail");
  if (p.diff) {
    det.classList.add("diff-view");
    det.innerHTML = renderDiff(p.diff);
  } else {
    det.classList.remove("diff-view");
    det.textContent = p.detail;
  }
  $("allow").hidden = high; $("hold").hidden = !high;
  (high ? $("hold") : $("allow")).focus({ preventScroll: true });
  refreshState();
}
function answer(allow) {
  const p = pendingApprovals[0]; if (!p) return;
  send({ type: "approve", id: p.id, allow });
  haptic(allow ? 20 : 10); if (allow) drop.ripple(0.14);
}
$("allow").onclick = () => answer(true);
// press and hold for high-risk actions: the fill takes 1.2 s, letting go early cancels
(() => {
  const btn = $("hold"), fill = btn.querySelector(".fill");
  let t = null, buzz = null;
  const cancel = () => { clearTimeout(t); clearInterval(buzz); t = null; btn.classList.remove("holding"); fill.style.transitionDuration = "0.2s"; };
  const start = (e) => {
    e.preventDefault(); if (t) return;
    btn.classList.add("holding"); fill.style.transitionDuration = "1.2s";
    buzz = setInterval(() => haptic(6), 200);
    t = setTimeout(() => { cancel(); haptic(50); answer(true); }, 1200);
  };
  btn.addEventListener("pointerdown", start);
  ["pointerup", "pointerleave", "pointercancel"].forEach((n) => btn.addEventListener(n, cancel));
  btn.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && !e.repeat) start(e); });
  btn.addEventListener("keyup", cancel);
})();
$("deny").onclick = () => answer(false);

// ---------- connection ----------
let ws = null, retry = 0;
function conn(state, text) {
  const c = $("conn"); c.className = "conn desktop-only " + state; c.querySelector("span").textContent = text;
  if (computersUI) { computersUI.paintChip(state); $("pc-chip").title = text; }
}
function connect() {
  if (!cfg.server || !cfg.token) return showSetup();
  const url = cfg.server.replace(/^http/, "ws").replace(/\/$/, "") + "/ws?token=" + encodeURIComponent(cfg.token);
  clearTimeout(reconnectTimer);
  const w = ws = new WebSocket(url);
  conn("", "Connecting");
  heard = Date.now();
  const again = (ms) => { clearTimeout(reconnectTimer); reconnectTimer = setTimeout(connect, ms); };
  // Soon while somebody is looking (a restart takes a few seconds), seldom while nobody is.
  const wait = () => Math.min(document.hidden ? 15000 : 2000, 400 * 2 ** retry++);
  const slow = setTimeout(() => { if (w.readyState === 0) { w.onclose = null; try { w.close(); } catch {} conn("off", "Offline"); again(wait()); } }, 8000); // no answer at all: don't wait minutes for the system to give up
  ws.onopen = () => { clearTimeout(slow); retry = 0; conn("on", "Connected"); laterWords(); refreshUpdate(); if (document.hidden) w.send(JSON.stringify({ type: "visible", on: false })); };
  ws.onmessage = (m) => { heard = Date.now(); const ev = JSON.parse(m.data); if (ev.type !== "tick") handle(ev); };
  ws.onclose = (e) => {
    clearTimeout(slow);
    if (e.code === 4401) { cfg.token = ""; saveConfig(); conn("off", "Not paired"); return showSetup("This device is no longer paired. Pair it again."); }
    if (e.code === 4503) {
      conn("off", "Guard paused");
      api("/api/health").then((r) => r.ok && r.json()).then((h) => {
        const why = h?.vpn?.why;
        setState(why ? `Alfred is paused: ${why}` : "Alfred is paused by your Network & Startup Guard. Open Menu → Network & Startup Guard to change or turn it off.");
      }).catch(() => setState("Alfred is paused by your Network & Startup Guard."));
      return again(5000);
    }
    if (e.code === 1012) restarting = true;
    conn("off", restarting ? "Restarting" : "Offline"); laterWords();
    if (busy) showProgress({ phase: "retrying", text: restarting ? "Alfred is restarting. He'll carry on" : "Lost the connection. Reconnecting" });
    again(wait());
  };
}
let restarting = false;
// What was said and not yet confirmed ("got"). After a new connection it goes out again; the core knows a message by its
// id and takes it once. A core from before that (no `acks` in its hello) only gets what surely never left.
const unsent = new Map();
function resend(hello) {
  restarting = false;
  for (const [mid, m] of [...unsent]) {
    if ((!hello.acks && m.out) || hello.history.some((e) => e.mid === mid)) { unsent.delete(mid); continue; }
    m.out = true; ws.send(JSON.stringify(m.obj)); waitingMsg(mid, m.obj.text, m.names);
    if (!hello.acks) unsent.delete(mid);
  }
}
// The computer sends a "tick" every 15 s (server.py _heartbeat). A connection that has heard nothing
// for STALE ms has quietly died (the phone changed networks, slept, the relay dropped it): reconnect
// at once, and the fresh hello brings back whatever was missed, instead of waiting for the next send.
const STALE = 40000;
let heard = Date.now();
function stale() { return ws?.readyState === 1 && Date.now() - heard > STALE; }
function revive() {
  if (ws?.readyState > 1 && !document.hidden && cfg.token && retry > 3) { retry = 2; connect(); return true; }  // somebody is looking again: now, not at the end of a long pause
  if (!ws || ws.readyState > 1 || !stale()) return false;
  ws.onclose = null; try { ws.close(); } catch {}
  clearTimeout(reconnectTimer); conn("", "Reconnecting"); connect();
  return true;
}
setInterval(revive, 5000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) revive(); });
window.addEventListener("online", () => { heard = 0; revive(); });
function send(obj) {
  const live = ws?.readyState === 1 && !stale();
  if (obj.type === "say") {  // never lost: it waits here for the connection, and for the core's "got"
    obj.mid = Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
    const names = tray.map((a) => ({ name: a.name || "file" }));
    unsent.set(obj.mid, { obj, out: live, names });
    if (live) ws.send(JSON.stringify(obj)); else { waitingMsg(obj.mid, obj.text, names); revive(); }
    return true;
  }
  if (live) { ws.send(JSON.stringify(obj)); return true; }
  if (stale() && revive()) {  // don't write into a dead socket: send it once the new one is open
    const w = ws; w.addEventListener("open", () => w.send(JSON.stringify(obj)), { once: true });
    return true;
  }
  note("Alfred is offline. Check the connection to your computer.", true); return false;
}
// Alfred at the mouse and keyboard (core hands.py): a bar on every screen, with Watch & Point live preview, Lock & Stop.
let handsWatchOn = false, handsWatchTimer = 0, handsWatchScreen = 1, handsScreens = 1;
async function pollHandsFrame() {
  if (!handsWatchOn) return;
  try {
    const r = await api(`/api/hands/frame?screen=${handsWatchScreen}`);
    if (r.ok) {
      const f = await r.json();
      if (f.image) $("hands-live-img").src = `data:image/jpeg;base64,${f.image}`;
      if (f.screens && f.screens !== handsScreens) { handsScreens = f.screens; drawHandsScreens(); }
    }
  } catch {}
  if (handsWatchOn) handsWatchTimer = setTimeout(pollHandsFrame, 550);
}
function drawHandsScreens() {
  const box = $("hands-live-screens"); if (!box) return;
  box.innerHTML = handsScreens > 1
    ? Array.from({ length: handsScreens }, (_, i) => `<button type="button" data-hscr="${i + 1}" aria-pressed="${handsWatchScreen === i + 1}">Screen ${i + 1}</button>`).join("")
    : "";
  box.querySelectorAll("[data-hscr]").forEach((b) => (b.onclick = () => { handsWatchScreen = +b.dataset.hscr; drawHandsScreens(); pollHandsFrame(); }));
}
function setHandsWatch(on) {
  handsWatchOn = !!on;
  clearTimeout(handsWatchTimer);
  const live = $("hands-live"), btn = $("hands-watch");
  if (live) live.hidden = !handsWatchOn;
  if (btn) btn.textContent = handsWatchOn ? "Hide" : "Watch";
  if (handsWatchOn) { drawHandsScreens(); pollHandsFrame(); }
}
function showHands(ev) {
  const bar = $("hands-bar"), on = ev && ev.state !== "off";
  document.body.classList.toggle("hands-on", !!on);
  bar.hidden = !on;
  if (!on) { setHandsWatch(false); return; }
  bar.dataset.state = ev.state;
  handsScreens = Math.max(1, ev.screens || 1);
  if (handsWatchOn) drawHandsScreens();
  $("hands-what").textContent = { starting: "Asking this computer for the screen", paused: "You have the mouse. He goes on when you let go", waiting: "Your turn. He goes on by himself afterwards" }[ev.state] || "Alfred is using the computer";
  $("hands-goal").textContent = ((ev.state === "waiting" && ev.need) || ev.goal || "") + (ev.relock ? " · will re-lock" : "");
}
$("hands-stop").onclick = () => send({ type: "interrupt" });
$("hands-watch")?.addEventListener("click", () => setHandsWatch(!handsWatchOn));
$("hands-lock")?.addEventListener("click", async () => {
  const r = await api("/api/remotelock/lock", { method: "POST" }).catch(() => null);
  toast(r?.ok ? "Locked computer." : "Couldn't lock.");
});
$("hands-live-img")?.addEventListener("click", async (e) => {
  const img = e.currentTarget, rect = img.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const rx = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
  const ry = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
  const dot = $("hands-live-dot");
  if (dot) { dot.style.left = `${rx * 100}%`; dot.style.top = `${ry * 100}%`; dot.hidden = false; setTimeout(() => (dot.hidden = true), 1200); }
  const r = await api("/api/hands/point", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rx, ry, screen: handsWatchScreen }) }).catch(() => null);
  if (r?.ok) { const j = await r.json(); toast(`Pointed Alfred to (${j.x}, ${j.y})`); }
});
const MAX_ATTACH = 6;
let tray = [];  // attachments staged above the message box until the user sends (see sendFile)
let pendingSend = false;
async function sayText(text, viaVoice = false) {
  text = text.trim();
  if (!text && !tray.length) return false;
  if (tray.some((a) => !a.file)) {
    if (pendingSend) return false;
    pendingSend = true;
    const sb = $("send"); if (sb) sb.disabled = true;
    toast("Finishing attachment upload…");
    try { await Promise.allSettled(tray.map((a) => a.promise).filter(Boolean)); }
    finally { pendingSend = false; if (sb) sb.disabled = false; }
  }
  const files = tray.map((a) => a.file).filter(Boolean);
  if (!text && !files.length) return false;
  voiceTurn = viaVoice;
  if (send({ type: "say", text, cid: CID, voice: viaVoice, ...(files.length ? { files } : {}) })) {
    followAgain();
    if (ws?.readyState === 1 && !busy) { busy = true; showProgress({ phase: "waiting", text: `Sending to ${engineName}` }); }
    clearTray(); return true;
  }
  return false;
}

// ---------- composer ----------
const input = $("input");
const defaultPlaceholder = input.placeholder;
input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(160, input.scrollHeight) + "px"; });
// On a phone (the Android app, or a touch screen without a mouse) Enter is a new line and the send
// button sends; on a computer Enter sends and Shift+Enter is a new line.
const enterIsNewline = !!native || (matchMedia("(pointer: coarse)").matches && !matchMedia("(any-pointer: fine)").matches);
if (enterIsNewline) input.setAttribute("enterkeyhint", "enter");
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !enterIsNewline) { e.preventDefault(); $("composer").requestSubmit(); } });
$("composer").onsubmit = async (e) => {
  e.preventDefault();
  const txt = input.value;
  if (await sayText(txt) !== false) { input.value = ""; input.style.height = "auto"; }
};
$("stop").onclick = () => { send({ type: "interrupt" }); stopSpeaking(); };
// Come back to Alfred's window and just type: the message box in front (the chat's, or a teammate's) takes the keys.
// Never on a phone (it would open the keyboard), never away from a field in use or an approval waiting for an answer.
const TALK_BOXES = ["mm-text", "cs-text", "crs-text", "cj-word", "tm-say", "task-say"];
const seen = (el) => !!el && el.getClientRects().length > 0;
const inField = () => { const a = document.activeElement; return !!a && seen(a) && (a.isContentEditable || a.matches("textarea, select, input:not([type=checkbox], [type=radio], [type=button], [type=file], [type=range])")); };
function talkBox() {
  if (enterIsNewline || seen($("sheet")) || seen($("menu")) || seen($("cmdk"))) return null;
  const top = (el) => { if (!seen(el) || el.disabled) return false; const r = el.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!hit && (hit === el || el.contains(hit)); };
  return TALK_BOXES.map($).find(top) || (![...document.querySelectorAll("[role=dialog]")].some(seen) && top(input) ? input : null);
}
let wokeAt = -1e9;
function wake() { if (document.hasFocus() && !inField()) talkBox()?.focus({ preventScroll: true }); }
addEventListener("focus", (e) => { if (e.target === window) { wokeAt = performance.now(); wake(); } });
// the click that brings the window forward lands on the page and takes the focus away again: give it back, unless it picked a control or some words
addEventListener("click", () => { if (performance.now() - wokeAt < 1200 && document.activeElement === document.body && getSelection().isCollapsed) wake(); });
addEventListener("keydown", (e) => {
  if (e.key.length !== 1 || e.key === " " || e.key === "/" || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented || document.activeElement !== document.body) return;
  wake();
});
addEventListener("load", () => setTimeout(wake, 60));

// ---------- voice in ----------
let voiceTurn = false, recog = null, meter = null, followAfterSpeech = false, userName = "there", deskOn = false, pendingBrief = false;
const langLabel = () => (cfg.lang.startsWith("fa") ? "فا" : "EN");
$("lang").textContent = langLabel();
$("lang").onclick = () => { cfg.lang = cfg.lang.startsWith("fa") ? "en-US" : "fa-IR"; $("lang").textContent = langLabel(); saveConfig(); applyLang(); setAccess(access); haptic(8); };
const FA = {
  "Vault": "گاوصندوق",
  "Tasks": "کارها",
  "My day": "روز من",
  "Project maps": "نقشهٔ پروژه‌ها",
  "Tap the drop and say what you need.": "روی قطره بزن و بگو چه می‌خواهی.",
  "Tap the drop to talk.": "برای صحبت روی قطره بزن.",
  "Listening…": "گوش می‌دهم…",
  "Writing that down…": "دارم یادداشتش می‌کنم…",
  "Working on it.": "دارم انجامش می‌دهم.",
  "Working on it": "دارم انجامش می‌دهم",
  "Downloads": "دانلودها",
  "Reminders": "یادآورها", "Crew": "هم‌تیمی‌ها",
  "Agents": "دستیارها", "Team task": "کار گروهی",
  "Next, when he's done": "بعدی، وقتی کارش تمام شد", "Goes out when Alfred is back": "وقتی آلفرد برگردد فرستاده می‌شود",
  "Alfred is restarting. He'll carry on": "آلفرد دارد دوباره راه می‌افتد و ادامه می‌دهد", "Lost the connection. Reconnecting": "ارتباط قطع شد، دوباره وصل می‌شوم",
  "Alfred was restarted in the middle of this. He's carrying on.": "آلفرد وسط این کار دوباره راه افتاد و دارد ادامه می‌دهد.",
  "Saved to Downloads/Alfred": "در Downloads/Alfred ذخیره شد",
  "Sending to Claude": "در حال فرستادن به Claude",
  "Thinking": "در حال فکر کردن",
  "Writing": "در حال نوشتن",
  "Getting a step ready": "آماده کردن یک قدم",
  "Reading the result": "خواندن نتیجه",
  "Tidying up a long conversation": "مرتب کردن یک گفتگوی طولانی",
  "Claude is slow to answer. Still waiting": "Claude دیر جواب می‌دهد. هنوز منتظرم",
  "Sending to Codex": "در حال فرستادن به Codex",
  "Codex is slow to answer. Still waiting": "Codex دیر جواب می‌دهد. هنوز منتظرم",
  "Waiting for your go-ahead.": "منتظر تأیید تو هستم.",
  "Speaking. Tap the drop to stop.": "دارم حرف می‌زنم. برای قطع، روی قطره بزن.",
  "Or type to Alfred": "یا برای آلفرد بنویس",
  "Brief me now": "خلاصه‌ی وضعیت", "Projects": "پروژه‌ها", "Activity and cost": "فعالیت و هزینه",
  "What Alfred knows": "چیزهایی که آلفرد می‌داند", "Skills": "مهارت‌ها", "Integrations": "اتصال‌ها", "Automations": "خودکارسازی‌ها", "Calendar & Focus": "تقویم و تمرکز", "Past conversations": "گفتگوهای قبلی", "Model and effort": "مدل و میزان تلاش", "Conversation": "گفتگو", "Alfred": "آلفرد", "Access": "دسترسی", "Ask first": "اول بپرس", "Risky only": "فقط پرخطرها", "Full": "کامل", "Settings": "تنظیمات",
  "Read replies aloud": "خواندن پاسخ‌ها با صدا", "Keep listening after a reply": "گوش دادن بعد از پاسخ", "type": "نوشتن", "menu": "منو", "Latest": "تازه‌ترین",
  "Drop a file to send it to Alfred": "فایل را رها کنید تا برای آلفرد فرستاده شود", "Remove": "حذف", "Still sending the attachments. A moment…": "پیوست‌ها هنوز در حال ارسال‌اند. یک لحظه…", "Files up to 15 MB.": "فایل‌ها تا ۱۵ مگابایت.", "Up to 6 attachments in one message.": "حداکثر ۶ پیوست در یک پیام.", "That file is no longer available": "این فایل دیگر در دسترس نیست", "Attach images or files": "پیوست تصویر یا فایل", "Copied": "کپی شد", "What can I do for you?": "چه کاری برایتان انجام دهم؟", "Ask anything, or pick up where you left off:": "هر چه می‌خواهید بپرسید، یا از جایی که ماندید ادامه دهید:",
  "Ask anything: check the servers, find a file, write a report.": "هر چه می‌خواهید بپرسید: سرورها را بررسی کند، فایلی پیدا کند، گزارشی بنویسد.", "All past conversations": "همه‌ی گفتگوهای قبلی", "Couldn't open it. Check the connection.": "باز نشد. اتصال را بررسی کنید.", "Copy": "کپی", "Copy code": "کپی کد",
  "New conversation. The last one is in Past conversations.": "گفتگوی تازه. قبلی در گفتگوهای قبلی است.", "Couldn't change it. Check the connection.": "تغییر نکرد. اتصال را بررسی کنید.", "Setup guide": "راهنمای راه‌اندازی", "Check for updates": "بررسی به‌روزرسانی", "Devices": "دستگاه‌ها", "Desk mode": "حالت رومیزی",
  "New conversation": "گفت‌وگوی تازه", "Pair a phone": "اتصال گوشی", "Change server": "تغییر سرور",
  "Screensaver and lock screen": "محافظ صفحه و صفحه‌ی قفل",
  "Previous slide": "اسلاید قبلی", "Next slide": "اسلاید بعدی", "Pause slides": "توقف اسلایدها", "Play slides": "پخش اسلایدها", "This computer": "این کامپیوتر", "Projects": "پروژه‌ها",
  "Nodes": "نودها", "Busiest nodes": "پرکارترین نودها", "by memory": "بر اساس حافظه", "Node": "نود", "Pods": "پادها", "worker": "کارگر", "Containers": "کانتینرها", "Namespaces": "فضاها", "in all": "در کل",
  "Ready and running": "آماده و در حال اجرا", "Every workload has all its copies running.": "همه‌ی بارهای کاری همه‌ی نسخه‌هایشان را دارند.", "Some workloads are short of copies.": "بعضی بارهای کاری نسخه کم دارند.",
  "Restarts": "راه‌اندازی‌های دوباره", "Restarted most": "بیشترین راه‌اندازی دوباره", "since each pod started": "از شروع هر پاد", "Warnings": "هشدارها", "Latest warnings": "آخرین هشدارها",
  "No warnings in the cluster right now.": "الان هیچ هشداری در کلاستر نیست.", "Storage": "فضای ذخیره", "Volumes": "حجم‌ها", "bound": "وصل", "claimed by": "رزرو شده برای", "volumes": "حجم",
  "Services": "سرویس‌ها", "Web addresses": "نشانی‌های وب", "At a glance": "در یک نگاه", "Processor cores": "هسته‌های پردازنده", "cores": "هسته",
  "Load, 1 min": "بار، ۱ دقیقه", "Load, 5 min": "بار، ۵ دقیقه", "Load, 15 min": "بار، ۱۵ دقیقه", "Busiest programs": "پرکارترین برنامه‌ها", "Using the processor now": "در حال استفاده از پردازنده", "processes": "پردازه",
  "Programs": "برنامه‌ها", "Cache": "کش", "Free": "آزاد", "Swap": "سواپ", "Disks": "دیسک‌ها", "used": "پر", "free": "آزاد", "no address": "بدون نشانی",
  "Docker containers": "کانتینرهای داکر", "running": "در حال اجرا", "System": "سیستم", "Kernel": "کرنل", "Architecture": "معماری", "Processes": "پردازه‌ها", "charging": "در حال شارژ", "discharging": "در حال تخلیه", "full": "پر",
  "More projects": "پروژه‌های دیگر", "in the projects folder": "در پوشه‌ی پروژه‌ها", "unsaved": "تغییر ذخیره‌نشده", "clean": "تمیز", "to push": "برای پوش", "Next reminders": "یادآوری‌های بعدی", "now": "اکنون", "just now": "همین حالا",
  "Kubernetes": "کوبرنتیز", "nodes ready": "نود آماده", "Memory": "حافظه", "and": "و", "more": "تای دیگر", "pods": "پاد", "Busiest namespaces": "پرکارترین فضاها",
  "deployments ready": "دیپلوی آماده", "Most restarts": "بیشترین راه‌اندازی دوباره", "Running": "در حال اجرا", "Succeeded": "تمام‌شده", "Pending": "در انتظار", "Failed": "ناموفق", "Unknown": "نامعلوم",
  "Processor": "پردازنده", "Disk": "دیسک", "Processor, last few minutes": "پردازنده، چند دقیقه‌ی اخیر", "of": "از", "Up for": "روشن از", "Temperature": "دما", "Battery": "باتری", "Cores": "هسته",
  "Down": "دریافت", "Up": "ارسال", "Address": "نشانی", "Linked computers": "کامپیوترهای وصل", "in sync": "هماهنگ", "not reachable": "در دسترس نیست",
  "None yet. Link one from the menu: Computers.": "هنوز هیچ. از منو وصل کنید: کامپیوترها.", "Today": "امروز", "requests": "درخواست", "tokens read": "توکن خوانده", "tokens written": "توکن نوشته",
  "daily limit": "سقف روزانه", "Everything I watch is fine.": "همه‌ی چیزهایی که می‌پایم خوب است.", "Asks before": "می‌پرسد پیش از", "every change": "هر تغییر", "risky changes": "تغییرهای پرخطر", "nothing": "هیچ چیز",
  "Version": "نسخه", "day": "روز", "days": "روز", "h": "ساعت", "min": "دقیقه", "Cluster": "کلاستر", "Workloads": "بارکاری", "Computer": "کامپیوتر", "Network": "شبکه",
  "Run it": "اجرا کن", "Don't run": "اجرا نکن", "Hold to run": "برای اجرا نگه دار", "Stop": "توقف",
};
const tr = (s) => (fa() && FA[s]) || s;
function applyLang() {
  document.documentElement.lang = fa() ? "fa" : "en";
  document.documentElement.dir = fa() ? "rtl" : "ltr";
  document.querySelectorAll("[data-i18n]").forEach((el) => (el.textContent = tr(el.dataset.i18n)));
  deck.relabel();
  try { if (ritualList.length) renderRituals(); } catch {} // applyLang also runs at start, before the quick buttons exist
  $("input").placeholder = tr("Or type to Alfred");
  $("allow").textContent = tr("Run it"); $("deny").textContent = tr("Don't run");
  $("hold").querySelector(".label").textContent = tr("Hold to run"); $("stop").textContent = tr("Stop");
  greet(userName); refreshState();
  if (document.body.classList.contains("is-empty") && log.querySelector(".empty-state")) emptyState();
}

// ---------- files Alfred sends: a card to save and open ----------
function fmtSize(n) { return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`; }
// ---------- a reminder ringing: Done / Snooze right in the conversation ----------
function chime() {
  try {
    const ac = new (window.AudioContext || window.webkitAudioContext)();
    [[880, 0], [1175, 0.18], [880, 0.36]].forEach(([f, t]) => {
      const o = ac.createOscillator(), g = ac.createGain();
      o.frequency.value = f; o.type = "sine";
      g.gain.setValueAtTime(0.0001, ac.currentTime + t);
      g.gain.exponentialRampToValueAtTime(0.25, ac.currentTime + t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, ac.currentTime + t + 0.3);
      o.connect(g).connect(ac.destination); o.start(ac.currentTime + t); o.stop(ac.currentTime + t + 0.32);
    });
    setTimeout(() => ac.close(), 1200);
  } catch {}
}
function reminderCard(ev, replay) {
  // only where it should ring: this computer's windows (ev.here) or the phone app (ev.phone)
  if (ev.here === false && !native) return;
  if (ev.phone === false && native) return;
  const d = document.createElement("div");
  d.className = "alert reminder" + (ev.missed ? " missed" : "");
  const head = ev.missed ? `Reminder, missed at ${esc(ev.when)}` : `Reminder, ${esc(ev.when)}`;
  d.innerHTML = `<i aria-hidden="true"></i><div class="rem-body"><p class="rem-head">${head}${ev.repeat ? ` · ${esc(ev.repeat)}` : ""}${ev.from ? ` · <small>${esc(ev.from)}</small>` : ""}</p>
    <p dir="auto"><b>${esc(ev.text)}</b></p>
    <p class="rem-acts"><button type="button" class="link" data-a="done">Done</button><button type="button" class="link" data-a="10">Snooze 10 min</button><button type="button" class="link" data-a="60">1 hour</button></p></div>`;
  d.querySelectorAll("[data-a]").forEach((b) => (b.onclick = async () => {
    const a = b.dataset.a;
    const r = await api(`/api/reminders/${encodeURIComponent(ev.id)}/${a === "done" ? "done" : "snooze"}`, {
      method: "POST", body: JSON.stringify(a === "done" ? { occurrence: ev.occurrence } : { minutes: +a }) }).catch(() => null);
    const acts = d.querySelector(".rem-acts");
    acts.textContent = r && r.ok ? (a === "done" ? "Done." : `Snoozed ${a === "60" ? "1 hour" : "10 min"}.`) : r && r.status === 404 ? "Already gone." : "Couldn't reach the computer.";
  }));
  add(d);
  if (!replay) {
    chime(); haptic(80); drop.ripple(0.14);
    if (cfg.speak && (deskOn || document.visibilityState === "visible")) say((ev.missed ? "Missed reminder: " : "Reminder: ") + ev.text);
  }
}

// ---------- tasks handed to another computer: a live card in the conversation ----------
const taskCards = new Map();
function taskCard(t) {
  let d = taskCards.get(t.id);
  if (!d) {
    if (t.direction !== "out" && t.state !== "queued") return; // incoming ones: only announce when they arrive
    d = document.createElement("div"); d.className = "alert task-card";
    d.onclick = (e) => { if (e.target.closest("button")) panels.task(t.id); };
    taskCards.set(t.id, d); add(d);
  }
  const who = t.direction === "out" ? `Task on ${esc(t.to.name)}` : `Task from ${esc(t.from.name)}`;
  const st = { queued: "queued", working: "working", waiting: "needs your go-ahead", done: "done", failed: "failed", stopped: "stopped" }[t.state] || t.state;
  d.dataset.state = t.state;
  d.innerHTML = `<i aria-hidden="true"></i><div class="rem-body"><p class="rem-head">${who} · ${esc(st)}</p>
    <p dir="auto"><b>${esc(t.title)}</b></p>
    ${t.state === "done" || !t.progress ? "" : `<p class="task-prog">${esc(t.progress)}</p>`}
    <p class="rem-acts"><button type="button" class="link">Follow it</button></p></div>`;
}
// ---------- team tasks: a card in the conversation that opens the board (team.js) ----------
const teamCards = new Map();
function teamCard(t) {
  let d = teamCards.get(t.id);
  if (!d) {
    d = document.createElement("div"); d.className = "alert task-card";
    d.onclick = (e) => { if (e.target.closest("button")) team.show(t.id); };
    teamCards.set(t.id, d); add(d);
  }
  const over = t.steps.filter((s) => s.state === "done" || s.state === "skipped").length;
  const asks = [t.plan, ...t.steps].some((s) => s.state === "waiting");
  d.dataset.state = asks || t.state === "ready" || t.state === "stuck" ? "waiting" : ["planning", "wrapping"].includes(t.state) ? "working" : t.state;
  d.innerHTML = `<i aria-hidden="true"></i><div class="rem-body"><p class="rem-head">Team task · ${esc(asks ? "Needs your go-ahead" : team.words[t.state] || t.state)}</p>
    <p dir="auto"><b>${esc(t.title)}</b></p>
    ${t.steps.length ? `<p class="task-prog">${over} of ${t.steps.length} steps done</p>` : ""}
    <p class="rem-acts"><button type="button" class="link">${t.state === "ready" ? "Look at the plan" : "Open it"}</button></p></div>`;
}
async function taskFile(ev, btn) {
  btn.disabled = true; btn.textContent = "Getting it…";
  try {
    if (native && native.download) { native.download(ev.id, ev.name, ev.mime || ""); btn.textContent = "Saving to phone"; return; }
    if (desktopApp) { const r = await desktopApp.save(ev.id, ev.name); btn.textContent = r.ok ? "Saved to Downloads/Alfred" : "Couldn't save"; btn.disabled = false; return; }
    const r = await api(`/api/files/${encodeURIComponent(ev.id)}`);
    if (!r.ok) throw new Error();
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a"); a.href = url; a.download = ev.name; document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    btn.textContent = "Downloaded";
  } catch { btn.textContent = "Couldn't get it"; }
  btn.disabled = false;
}

function fileCard(ev, replay) {
  const d = document.createElement("div");
  const isImg = isImageFile(ev.name, ev.mime);
  d.className = "file" + (isImg ? " file-img" : "");
  d.dataset.id = ev.id;
  const ext = (ev.name.match(/\.([a-z0-9]{1,5})$/i) || [, "file"])[1].toUpperCase();
  if (isImg) {
    d.innerHTML = `<button type="button" class="file-preview loading" aria-label="View ${esc(ev.name)}"><img alt="${esc(ev.name)}" loading="lazy"></button>
      <div class="file-foot">
        <div class="file-meta"><b dir="auto">${esc(ev.name)}</b><span class="file-status">${fmtSize(ev.size)}${ev.note ? " · " + esc(ev.note) : ""}</span></div>
        <button type="button" class="file-btn">${native ? "Save to phone" : "Download"}</button>
      </div>`;
    const btn = d.querySelector(".file-btn");
    btn.onclick = () => saveFile(ev, d);
    const prev = d.querySelector(".file-preview");
    const img = prev.querySelector("img");
    const req = fileImgCache.get(ev.id) || api(`/api/files/${encodeURIComponent(ev.id)}`).then((r) => {
      if (!r.ok) throw new Error(r.status === 404 ? "gone" : "failed");
      return r.blob();
    }).then((b) => URL.createObjectURL(b));
    fileImgCache.set(ev.id, req);
    req.then((u) => {
      img.src = u;
      img.onload = () => { prev.classList.remove("loading"); if (follow) pin(); };
      prev.onclick = () => viewImage(u, ev.name, () => saveFile(ev, d));
    }, (err) => {
      fileImgCache.delete(ev.id);
      prev.remove();
      d.classList.remove("file-img");
      if (err?.message === "gone") {
        btn.hidden = true;
        d.querySelector(".file-status").textContent = "No longer on the computer. Ask Alfred to send it again.";
      }
    });
  } else {
    d.innerHTML = `<span class="file-ext" aria-hidden="true">${esc(ext)}</span>
      <div class="file-meta"><b dir="auto">${esc(ev.name)}</b><span class="file-status">${fmtSize(ev.size)}${ev.note ? " · " + esc(ev.note) : ""}</span></div>
      <button type="button" class="file-btn">${native ? "Save to phone" : "Download"}</button>`;
    d.querySelector(".file-btn").onclick = () => saveFile(ev, d);
  }
  add(d);
  if (!replay) haptic(30);
}
async function saveFile(ev, d) {
  const b = d.querySelector(".file-btn");
  b.disabled = true; b.textContent = "Saving…";
  if (native && native.download) { native.download(ev.id, ev.name, ev.mime || ""); return; } // answers through fileDone
  if (desktopApp) { const r = await desktopApp.save(ev.id, ev.name); return fileDone(ev.id, r.ok ? "ok" : r.why, r.path); }
  try {
    const r = await api(`/api/files/${encodeURIComponent(ev.id)}`);
    if (!r.ok) throw new Error(r.status === 404 ? "gone" : "failed");
    const blob = await r.blob();
    if (phoneWeb && navigator.canShare) {  // iPhone: the share sheet, with "Save to Files" and the apps that open it
      const file = new File([blob], ev.name, { type: ev.mime || blob.type || "application/octet-stream" });
      if (navigator.canShare({ files: [file] })) {
        try { await navigator.share({ files: [file] }); return fileDone(ev.id, "ok"); }
        catch (e) { if (e.name === "AbortError") return fileDone(ev.id, "ok"); } // otherwise fall back to a download
      }
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a"); a.href = url; a.download = ev.name; document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    fileDone(ev.id, "ok");
  } catch (e) { fileDone(ev.id, e.message === "gone" ? "gone" : "failed"); }
}
function fileDone(id, result, path) {
  const d = [...log.querySelectorAll(".file")].find((x) => x.dataset.id === id);
  if (!d) return;
  const b = d.querySelector(".file-btn"), st = d.querySelector(".file-status");
  if (desktopApp && result === "ok" && path) { // saved by the Linux app: open it or show it, right here
    d.classList.add("saved"); d.classList.remove("failed"); b.disabled = false;
    st.textContent = "Saved to Downloads/Alfred";
    b.textContent = "Open"; b.onclick = () => desktopApp.open(path);
    if (!d.querySelector(".file-reveal")) {
      const r = document.createElement("button"); r.type = "button"; r.className = "file-btn file-reveal"; r.textContent = "Show in folder";
      r.onclick = () => desktopApp.reveal(path); b.after(r);
    }
    return;
  }
  b.disabled = false;
  d.classList.toggle("saved", result === "ok");
  d.classList.toggle("failed", result !== "ok");
  if (result === "ok") { b.textContent = native ? "Open" : "Download again"; st.textContent = native ? "Saved to Downloads/Alfred" : "Downloaded"; haptic(20); }
  else if (result === "gone") { b.hidden = true; st.textContent = "No longer on the computer. Ask Alfred to send it again."; }
  else { b.textContent = "Try again"; st.textContent = "Couldn't save it. Check the connection and try again."; }
}

window.__alfredo = {
  updates() { refreshUpdate(); },
  fileDone(id, result) { fileDone(id, result); },
  bioDone(action, ok, sealed, err) { vault.onBioDone?.(action, ok, sealed, err); },
  quickAction(act) {
    if (act === "capture") $("capture")?.click();
    else if (act === "focus") {
      api("/api/calendar/focus", { method: "POST", body: JSON.stringify({ minutes: 60, reason: "Focus mode" }) })
        .then((r) => toast(r?.ok ? "Focus on for 1 hour." : "Couldn't turn on Focus."))
        .catch(() => toast("Couldn't turn on Focus."));
    }
  },
  recorded(b64, mime) { // the Android app's recording, on its way to Whisper
    rec = null;
    const bin = atob(b64), bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    drop.setLevel(0);
    transcribe(new Blob([bytes], { type: mime }));
  },
  voice(event, payload) {
    if (event === "partial") setState(payload || "Listening…");
    else if (event === "level") drop.setLevel(payload);
    else if (event === "final") { endListening(); if (payload) sayText(payload, true); }
    else if (event === "end") endListening();
    else if (event === "error") { send({ type: "talk", on: false }); endListening(); setState(payload || "I didn't catch that. Tap and try again."); }
  },
  tts(event) {
    speaking = event === "start"; refreshState();
    if (event === "end" && followAfterSpeech) { followAfterSpeech = false; setTimeout(startListening, 250); }
  },
  shake() { send({ type: "interrupt" }); stopSpeaking(); if (listening) (rec ? rec.cancel() : stopListening()); haptic(80); drop.ripple(0.2); setState("Stopped."); },
  listenNow() { if (!listening) startListening(); },
  // The computer's own shortcut, held down in any window (linux/alfred-app, GlobalShortcuts).
  ptt(on) { if (on) { ptt.global = true; pttDown(true); } else { pttUp(); ptt.global = false; } },
  lockPanel() { panels.phoneLockRefresh?.(); }, // back from Android's "Display over other apps" page
};

// ---------- push to talk: hold the microphone (or the drop, or the space bar, or the computer's own shortcut) and speak;
// letting go sends it. A short tap still listens until you go quiet.
const ptt = { down: false, held: false, swallow: false, timer: 0 };
const TAP_MS = 280;
function pttDown(now) {
  if (ptt.down) return;
  ptt.down = true; ptt.held = false;
  clearTimeout(ptt.timer);
  const go = () => {
    if (!ptt.down) return;
    if (speaking) stopSpeaking();
    if (listening) { rec ? rec.cancel() : stopListening(); endListening(); }
    ptt.held = true; document.body.classList.add("ptt");
    send({ type: "talk", on: true });
    startListening(true);
  };
  now ? go() : (ptt.timer = setTimeout(go, TAP_MS));
}
function pttUp(cancel) {
  if (!ptt.down) return false;
  ptt.down = false; clearTimeout(ptt.timer);
  if (!ptt.held) return false;           // it was a tap
  ptt.held = false; document.body.classList.remove("ptt");
  ptt.swallow = true; setTimeout(() => (ptt.swallow = false), 350);  // the click that follows a hold isn't a tap
  if (cancel) { send({ type: "talk", on: false }); rec ? rec.cancel() : stopListening(); }
  else stopListening();
  return true;
}
function pttButton(el, tap) {
  if (!el) return;
  el.addEventListener("pointerdown", (e) => { if (e.button) return; try { el.setPointerCapture(e.pointerId); } catch {} pttDown(); });
  el.addEventListener("pointerup", () => pttUp());
  el.addEventListener("pointercancel", () => pttUp(true));
  el.addEventListener("contextmenu", (e) => { if (ptt.down || ptt.swallow) e.preventDefault(); });
  if (tap) el.addEventListener("click", () => { if (!ptt.swallow) tap(); });
}
const typingIn = (t) => t?.closest?.("input, textarea, select, button, a, [contenteditable], [role=menuitemcheckbox], dialog[open]");
addEventListener("keydown", (e) => {
  if (e.key === "Escape" && ptt.held) { e.preventDefault(); return pttUp(true); }
  if (e.code !== "Space" || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
  const blank = e.target === input && !input.value;                       // nothing written yet: holding Space still talks
  if (!blank && typingIn(e.target)) return;
  e.preventDefault(); if (!e.repeat) pttDown(!blank);
});
addEventListener("keyup", (e) => { if (e.code === "Space") pttUp(); });
addEventListener("blur", () => { if (!ptt.global) pttUp(true); });

function toggleListening() {
  if (speaking) return stopSpeaking();
  if (pendingApprovals.length) return;
  listening ? stopListening() : startListening();
}
function startListening(hold = false) {
  haptic(15);
  listening = true; refreshState(); setState(hold ? "Listening… let go to send" : "Listening…");
  if (useHear()) return recordForWhisper(hold === true);
  if (native) return native.startListening(cfg.lang);
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { endListening(); return setState("Voice isn't available in this browser. Type instead."); }
  recog = new SR();
  recog.lang = cfg.lang; recog.interimResults = true; recog.continuous = hold === true;
  let finalText = "";
  recog.onresult = (e) => {
    let interim = "";
    for (const r of e.results) (r.isFinal ? (interim += r[0].transcript, finalText = interim) : (interim += r[0].transcript));
    setState(interim || finalText || "Listening…");
  };
  recog.onerror = (e) => window.__alfredo.voice("error", e.error === "no-speech" ? "I didn't hear anything. Tap and try again." : "The microphone isn't available.");
  recog.onend = () => window.__alfredo.voice("final", finalText);
  recog.start();
  startMeter();
}
function stopListening() { if (rec) return rec.finish(); native ? native.stopListening() : recog?.stop(); }

// ---------- Alfred's own ears and voice: Whisper and Piper on the PC ----------
let local = { hear: false, speak: {} }, rec = null, audioOut = null, speakSeq = 0;
async function checkVoice() {
  try { const r = await api("/api/voice"); if (r.ok) local = await r.json(); } catch {}
  voiceLabel();
}
// In the Android app the phone records (the page isn't a secure context there); an older app without
// that bridge falls back to the phone's own recognizer.
const canRecord = () => native ? typeof native.startRecording === "function" : !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
const useHear = () => cfg.engine === "alfred" && local.hear && canRecord();
const useSpeak = (lang) => cfg.engine === "alfred" && !!local.speak?.[lang];

// Record until the speaker goes quiet, then let Whisper on the PC write it down. Whisper picks the
// language itself, so Persian and English both work without touching the EN/فا button.
async function recordForWhisper(hold) {
  if (native && hold && typeof native.startHold === "function") {
    rec = { finish() { native.finishRecording(); }, cancel() { native.cancelRecording(); } };
    return native.startHold();
  }
  if (native) {
    rec = { finish() { native.finishRecording(); }, cancel() { native.cancelRecording(); } };
    return native.startRecording(); // answers through __alfredo.voice("level"/"error"/"end") and __alfredo.recorded()
  }
  let stream, early = "";  // let go before the microphone was ready
  rec = { finish() { early ||= "finish"; }, cancel() { early = "cancel"; } };
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
  catch { return window.__alfredo.voice("error", "Alfred needs the microphone to hear you. Allow it, or type instead."); }
  if (early) { stream.getTracks().forEach((t) => t.stop()); rec = null; return early === "cancel" ? window.__alfredo.voice("end") : window.__alfredo.voice("error", "Hold while you speak, then let go."); }
  const type = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"].find((t) => MediaRecorder.isTypeSupported(t)) || "";
  const mr = new MediaRecorder(stream, type ? { mimeType: type } : {});
  const chunks = [];
  const ac = new AudioContext(), an = ac.createAnalyser(); an.fftSize = 512; an.smoothingTimeConstant = 0.72;
  ac.createMediaStreamSource(stream).connect(an);
  const buf = new Uint8Array(an.fftSize), fbuf = new Uint8Array(an.frequencyBinCount);
  const t0 = performance.now();
  let heard = false, quietSince = t0, raf = 0, cancelled = false;
  const cleanup = () => { cancelAnimationFrame(raf); clearInterval(raf); drop.setSpectrum(null); stream.getTracks().forEach((t) => t.stop()); ac.close(); rec = null; };
  rec = {
    finish() { if (mr.state === "recording") mr.stop(); },
    cancel() { cancelled = true; this.finish(); },
  };
  const tick = () => {
    an.getByteTimeDomainData(buf);
    let sum = 0; for (const v of buf) sum += ((v - 128) / 128) ** 2;
    const level = Math.sqrt(sum / buf.length);
    drop.setLevel(level * 4);
    drop.setSpectrum(readBands(an, fbuf));
    const now = performance.now();
    if (level > 0.035) { heard = true; quietSince = now; }
    if (hold) { heard ||= now - t0 > 500; if (now - t0 > 120000) rec?.finish(); return; }  // as long as it's held; on a timer, since a hidden window draws no frames
    if ((heard && now - quietSince > 1400) || (!heard && now - t0 > 8000) || now - t0 > 30000) return rec?.finish();
    raf = requestAnimationFrame(tick);
  };
  mr.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  mr.onstop = () => {
    cleanup();
    if (cancelled) return window.__alfredo.voice("end");
    if (!heard) return window.__alfredo.voice("error", "I didn't hear anything. Tap and try again.");
    transcribe(new Blob(chunks, { type: mr.mimeType || "application/octet-stream" }));
  };
  mr.start();
  if (hold) raf = setInterval(tick, 50); else tick();
}
async function transcribe(blob) {
  setState("Writing that down…");
  try {
    const r = await api("/api/hear", { method: "POST", body: blob, headers: { "Content-Type": blob.type || "application/octet-stream" } });
    if (!r.ok) throw new Error();
    const j = await r.json();
    if (j.text) window.__alfredo.voice("final", j.text);
    else window.__alfredo.voice("error", "I didn't catch that. Tap and try again.");
  } catch { window.__alfredo.voice("error", "Couldn't reach Alfred's ears on the computer. Try again, or switch Voice to this device."); }
}

let speakAbort = null, ttsCtx = null, ttsRaf = 0;
function readBands(an, fbuf, count = 16) {
  an.getByteFrequencyData(fbuf);
  const bands = new Float32Array(count), maxBin = Math.min(fbuf.length, 96);
  for (let k = 0; k < count; k++) {
    const a = Math.floor(Math.pow(k / count, 1.45) * maxBin);
    const b = Math.max(a + 1, Math.floor(Math.pow((k + 1) / count, 1.45) * maxBin));
    let sum = 0;
    for (let i = a; i < b; i++) sum += fbuf[i];
    bands[k] = Math.min(1, (sum / ((b - a) * 255)) * 1.45);
  }
  return bands;
}
function attachTtsMeter(el) {
  cancelAnimationFrame(ttsRaf);
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return () => {};
    if (!ttsCtx || ttsCtx.state === "closed") ttsCtx = new AC();
    if (ttsCtx.state === "suspended") ttsCtx.resume().catch(() => {});
    const src = ttsCtx.createMediaElementSource(el);
    const an = ttsCtx.createAnalyser(); an.fftSize = 256; an.smoothingTimeConstant = 0.72;
    src.connect(an); an.connect(ttsCtx.destination);
    const fbuf = new Uint8Array(an.frequencyBinCount);
    const loop = () => {
      if (el.paused || el.ended) return;
      const bands = readBands(an, fbuf);
      let avg = 0; for (let k = 0; k < bands.length; k++) avg += bands[k];
      drop.setSpectrum(bands);
      drop.setLevel(Math.min(1, (avg / bands.length) * 1.8));
      ttsRaf = requestAnimationFrame(loop);
    };
    el.addEventListener("playing", () => { cancelAnimationFrame(ttsRaf); loop(); }, { once: true });
    return () => {
      cancelAnimationFrame(ttsRaf); drop.setSpectrum(null); drop.setLevel(0);
      try { src.disconnect(); an.disconnect(); } catch {}
    };
  } catch { return () => {}; }
}
function splitSentences(t) {
  const raw = (t.match(/[^.!?؟\n]+[.!?؟]?/g) || [t]).map((s) => s.trim()).filter(Boolean);
  const out = [];
  for (const s of raw) {
    if (out.length && (out[out.length - 1].length < 35 || out[out.length - 1].length + s.length < 180)) out[out.length - 1] += " " + s;
    else out.push(s);
  }
  return out.length ? out : [t];
}
async function speakLocal(t, lang) {
  const my = ++speakSeq;
  speakAbort?.abort();
  const ac = new AbortController();
  speakAbort = ac;
  const chunks = splitSentences(t);
  const fetchChunk = (s) => api("/api/speak", { method: "POST", body: JSON.stringify({ text: s, lang }), signal: ac.signal })
    .then(async (r) => { if (!r.ok) throw new Error("speak " + r.status); return URL.createObjectURL(await r.blob()); });
  let started = false;
  let nextReq = fetchChunk(chunks[0]);
  try {
    for (let i = 0; i < chunks.length; i++) {
      const prefetch = i + 1 < chunks.length ? fetchChunk(chunks[i + 1]) : null;
      if (prefetch) prefetch.catch(() => {});
      const url = await nextReq;
      nextReq = prefetch;
      if (my !== speakSeq) { URL.revokeObjectURL(url); if (prefetch) prefetch.then((u) => URL.revokeObjectURL(u)).catch(() => {}); return; }
      await new Promise((resolve, reject) => {
        audioOut = new Audio(url);
        const detach = attachTtsMeter(audioOut);
        const done = (fn, arg) => { detach(); URL.revokeObjectURL(url); audioOut = null; fn(arg); };
        audioOut.onplay = () => { if (!started) { started = true; window.__alfredo.tts("start"); } };
        audioOut.onended = () => done(resolve);
        audioOut.onerror = () => done(reject, new Error("audio"));
        audioOut.play().catch((e) => done(reject, e));
      });
    }
    if (my === speakSeq && started) window.__alfredo.tts("end");
  } catch (e) {
    if (my === speakSeq && started) window.__alfredo.tts("end");
    if (my === speakSeq && !started) throw e;
  }
}
function endListening() { listening = false; rec = null; stopMeter(); drop.setSpectrum(null); drop.setLevel(0); refreshState(); }
async function startMeter() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const ac = new AudioContext(), an = ac.createAnalyser(); an.fftSize = 512; an.smoothingTimeConstant = 0.72;
    ac.createMediaStreamSource(stream).connect(an);
    const buf = new Uint8Array(an.fftSize), fbuf = new Uint8Array(an.frequencyBinCount);
    meter = { stream, ac, raf: 0 };
    const tick = () => {
      an.getByteTimeDomainData(buf);
      let sum = 0; for (const v of buf) sum += ((v - 128) / 128) ** 2;
      drop.setLevel(Math.sqrt(sum / buf.length) * 4);
      drop.setSpectrum(readBands(an, fbuf));
      meter.raf = requestAnimationFrame(tick);
    };
    tick();
  } catch {}
}
function stopMeter() { if (!meter) return; cancelAnimationFrame(meter.raf); drop.setSpectrum(null); meter.stream.getTracks().forEach((t) => t.stop()); meter.ac.close(); meter = null; }

// ---------- voice out: a short spoken version, never code ----------
function spoken(text) {
  let t = text.replace(/```[\s\S]*?```/g, " ").replace(/`([^`]+)`/g, "$1").replace(/[*_#>|]/g, "").replace(/\s+/g, " ").trim();
  const parts = t.match(/[^.!?؟]+[.!?؟]?/g) || [t];
  let out = ""; for (const p of parts) { if ((out + p).length > 320) break; out += p; }
  return out || t.slice(0, 320);
}
function say(text) {
  if (SAVER) return; // the main window speaks; the screensaver stays silent
  const t = spoken(text); if (!t) return;
  const lang = /[\u0600-\u06FF]/.test(t) ? "fa-IR" : "en-US";
  if (useSpeak(lang.slice(0, 2))) return speakLocal(t, lang.slice(0, 2)).catch(() => deviceSay(t, lang));
  deviceSay(t, lang);
}
function deviceSay(t, lang) {
  if (native) return native.speak(t, lang);
  if (!window.speechSynthesis) return;
  const u = new SpeechSynthesisUtterance(t); u.lang = lang;
  u.onstart = () => window.__alfredo.tts("start"); u.onend = u.onerror = () => window.__alfredo.tts("end");
  speechSynthesis.speak(u);
}
function stopSpeaking() {
  speakSeq++;
  speakAbort?.abort(); speakAbort = null;
  cancelAnimationFrame(ttsRaf); drop.setSpectrum(null); drop.setLevel(0);
  if (audioOut) { audioOut.pause(); audioOut = null; }
  native ? native.stopSpeaking() : window.speechSynthesis?.cancel();
  speaking = false; refreshState();
}

// ---------- menu ----------
const menu = $("menu"), menuBtn = $("menu-btn");
const speakLabel = () => {
  menu.querySelector('[data-act="speak"]').setAttribute("aria-checked", String(!!cfg.speak));
  menu.querySelector('[data-act="followup"]').setAttribute("aria-checked", String(!!cfg.followup));
  voiceLabel();
};
function voiceLabel() {
  const b = menu.querySelector('[data-act="engine"]'); if (!b) return;
  const has = local.hear || Object.values(local.speak || {}).some(Boolean);
  b.hidden = !has;
  const mine = cfg.engine === "alfred";
  const ear = local.hear ? (local.engine === "tinyasr" ? "TinyASR" : "Whisper") : "";
  const hasSpeak = Object.values(local.speak || {}).some(Boolean);
  const mouth = hasSpeak ? (local.tts_engine === "gemini" ? "Gemini" : "Piper") : "";
  const parts = [ear, mouth].filter(Boolean);
  const detail = parts.length ? ` (${parts.join(fa() ? " و " : " + ")})` : "";
  b.textContent = fa() ? `صدا: ${mine ? "خود آلفرد" + detail : "این دستگاه"}` : `Voice: ${mine ? "Alfred's own" + detail : "this device's"}`;
}
speakLabel();
const team = makeTeam({ api, md, getFile: taskFile });
const crew = makeCrew({ api, getFile: taskFile, toast, copy: copyText, openTeam: (tid) => { crew.close(); team.show(tid); }, onCount: (n) => {
  $("crew-count").hidden = !n; $("crew-count").textContent = n; menuBtn.classList.toggle("has-news", n > 0);
  const pill = $("crew-pill-count"); if (pill) { pill.hidden = !n; pill.textContent = n; }
} });
const panels = makePanels({ api, say: (t) => sayText(t), isDesktop: !native && !phoneWeb, onRituals: renderRituals, computers: native ? () => cfg.computers || [] : null, md, getFile: taskFile,
  openTeam: (tid) => { panels.close(); team.show(tid); }, openCrew: (page, id) => { panels.close(); crew.open(page, id); } });
const vault = makeVault({ api, toast });
const mattermost = makeMattermost({ api, toast, getFile: taskFile });
// What the company turned off (core company.py) leaves the menu. Skills stay: the ready ones still work.
async function companyRules() {
  const c = await api("/api/company").then((r) => (r.ok ? r.json() : null)).catch(() => null); if (!c) return;
  for (const f of ["vault", "mattermost"]) document.querySelectorAll(`[data-act="${f}"]`).forEach((b) => (b.hidden = !c.problem && c.off.includes(f)));
}
setTimeout(companyRules, 3000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) companyRules(); });
const skills = makeSkills({ api, toast, md, onRun: (t) => sayText(t) });
const board = makeBoard({ api, toast, onAsk: (t) => sayText(t) });
const atlas = makeAtlas({ api, toast, md, lang: () => (fa() ? "Persian" : "English"), onAsk: (t) => sayText(t), onTasks: () => board.on({}, true) });
const canvas = makeCanvas({
  api,
  onMode: () => { if (follow) pin(); },   // the chat moved to another place on the page, which sends it back to its top
  onOpenCrew: (page, id) => crew.open(page, id),
  onOpenTeam: (tid) => (tid ? team.show(tid) : team.open()),
  onOpenDay: () => atlas.open("day"),
  onOpenRadar: () => atlas.open("radar"),
  onOpenPanel: (k) => { if (k === "activity") panels.activity(); },
  onAsk: (text) => sayText(text),
});
const cmdk = makeCmdK(() => [
  { group: "Workspace", label: "Spatial Canvas (Living Desk)", kbd: "Desk", run: () => canvas.setMode("canvas") },
  { group: "Workspace", label: "Focus Chat (Full thread)", kbd: "Chat", run: () => canvas.setMode("focus") },
  { group: "Workspace", label: "Reset Canvas card layout", run: () => { canvas.setMode("canvas"); canvas.resetLayout(); toast("Canvas layout reset."); } },
  { group: "Workspace", label: "Crew Hub (Rooms, Tasks, Missions)", run: () => crew.open() },
  { group: "Workspace", label: "Team Tasks (Multi-model DAG)", run: () => team.open() },
  { group: "Conversation", label: "New conversation", kbd: "⇧⌘O", run: () => newConversation() },
  { group: "Conversation", label: "Past conversations", run: () => panels.history() },
  { group: "Conversation", label: "Brief me now", run: () => { pendingBrief = true; setState("Putting your briefing together…"); api("/api/brief", { method: "POST" }).catch(() => {}); } },
  { group: "Alfred", label: "Activity & Cave Chronicle", run: () => panels.activity() },
  { group: "Alfred", label: "Calendar & Focus Mode", run: () => panels.calendar() },
  { group: "Alfred", label: "Automations & Triggers", run: () => panels.automations() },
  { group: "Alfred", label: "Integrations (MCP Hub)", run: () => panels.integrations() },
  { group: "Alfred", label: "Reminders", run: () => panels.reminders() },
  { group: "Alfred", label: "My day (plan, focus, week)", run: () => atlas.open("day") },
  { group: "Alfred", label: "Profile & R&D Radar (interests, sparks, world scan)", run: () => atlas.open("radar") },
  { group: "Alfred", label: "Recall & Library (search all chats, notes, PDFs, links)", run: () => atlas.open("recall") },
  { group: "Alfred", label: "Work Inbox (GitHub/GitLab PRs, CI & Email drafts)", run: () => atlas.open("workhub") },
  { group: "Alfred", label: "Meetings Co-Pilot (record, transcribe, action items)", run: () => atlas.open("meetings") },
  { group: "Alfred", label: "Night Shift & Morning Newspaper", run: () => atlas.open("nightshift") },
  { group: "Modes", label: "Mode: Deep Coding (90m Focus)", run: () => api("/api/modes/deep_code/activate", { method: "POST" }).catch(() => {}) },
  { group: "Modes", label: "Mode: Design & Video (60m Canvas)", run: () => api("/api/modes/creative/activate", { method: "POST" }).catch(() => {}) },
  { group: "Modes", label: "Mode: On-Call Incident (Alerts ON)", run: () => api("/api/modes/on_call/activate", { method: "POST" }).catch(() => {}) },
  { group: "Modes", label: "Mode: Evening Wind-Down", run: () => api("/api/modes/wind_down/activate", { method: "POST" }).catch(() => {}) },
  { group: "Alfred", label: "AirDrop & Universal Clipboard (Mac, Linux, Windows, Phone)", run: () => panels.continuity() },
  { group: "Settings", label: "Model Autopilot & Offline Local LLM (Ollama / MLX)", run: () => panels.autopilot() },
  { group: "Settings", label: "Network & Startup Guard (VPN, App, Host:Port, Wi-Fi, Command)", run: () => panels.gate() },
  { group: "Alfred", label: "Project maps (parts, ideas, Scout, drafts)", run: () => atlas.open() },
  { group: "Alfred", label: "Projects", run: () => panels.projects() },
  { group: "Alfred", label: "Tasks (yours, the crew's, Jira)", run: () => board.open() },
  { group: "Alfred", label: "Mattermost (chats and channels)", run: () => mattermost.open() },
  { group: "Alfred", label: "Vault (passwords, tokens, keys)", run: () => vault.open() },
  { group: "Alfred", label: "Skills & Runbooks", run: () => skills.open() },
  { group: "Alfred", label: "What Alfred knows (Memory)", run: () => panels.memory() },
  { group: "Alfred", label: "Linked computers & Agents", run: () => panels.agents() },
  { group: "Settings", label: "Accounts and usage", run: () => panels.accounts() },
  { group: "Settings", label: "Model and effort", run: () => panels.brain() },
  { group: "Settings", label: "Devices", run: () => panels.devices() },
  { group: "Settings", label: "Desk mode (ambient clock)", hidden: native || phoneWeb, run: () => setDesk(true) },
], {
  searchRecall: async (q) => {
    const r = await api(`/api/recall?q=${encodeURIComponent(q)}&limit=6`);
    if (!r.ok) return [];
    const j = await r.json();
    return (j.results || []).map((h) => ({
      group: `Recall · ${h.kind}`,
      label: h.title,
      hint: h.snippet,
      run: () => {
        if (h.kind === "project") atlas.open(h.ref);
        else if (h.kind === "spark") atlas.open("radar");
        else if (h.kind === "library") atlas.open("recall");
        else sayText(`Use recall_search to look up "${h.title}" and help me with it.`);
      },
    }));
  },
});
document.querySelectorAll("[data-mode]").forEach((b) => (b.onclick = () => canvas.setMode(b.dataset.mode)));
$("hud-crew-btn")?.addEventListener("click", () => crew.open());
$("mob-crew")?.addEventListener("click", () => crew.open());
$("cmdk-btn")?.addEventListener("click", () => cmdk.toggle());
$("mob-cmdk")?.addEventListener("click", () => cmdk.toggle());
pttButton($("mic-btn"), () => toggleListening());
pttButton($("drop"));
document.body.append(menu); // outside the bar: its glass blur would trap a fixed menu inside it
const menuItems = () => [...menu.querySelectorAll("button")].filter((b) => b.offsetParent !== null);
function openMenu(on) {
  if (on === !menu.hidden) return;
  menu.hidden = !on; $("menu-scrim").hidden = !on; menuBtn.setAttribute("aria-expanded", String(on));
  if (on) {
    refreshUpdate(true);  // a new version shows up in the menu without waiting for the hourly check
    menu.scrollTop = 0;
    setTimeout(() => { if (!menu.hidden && !menu.contains(document.activeElement)) menuItems()[0]?.focus({ preventScroll: true }); }, 60);
  } else if (menu.contains(document.activeElement)) menuBtn.focus();
}
menuBtn.onclick = () => openMenu(menu.hidden);
$("menu-scrim").onclick = () => openMenu(false);
document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target) && !menuBtn.contains(e.target)) openMenu(false); });
menu.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { e.preventDefault(); return openMenu(false); }
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
  e.preventDefault();
  const items = menuItems(), i = items.indexOf(document.activeElement);
  const next = e.key === "Home" ? 0 : e.key === "End" ? items.length - 1 : (i + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
  items[next]?.focus();
});
menu.onclick = async (e) => {
  const pick = e.target.closest("[data-access]");
  if (pick) {
    const r = await api("/api/access", { method: "PUT", body: JSON.stringify({ access: pick.dataset.access }) }).catch(() => null);
    const j = r?.ok ? await r.json() : null;
    if (j) { setAccess(j.access); haptic(8); } else toast("Couldn't change it. Check the connection.");
    return; // keep the menu open so the choice is visible
  }
  const a = e.target.closest("[data-act]")?.dataset.act; if (!a) return;
  if (a === "speak" || a === "followup") { cfg[a] = !cfg[a]; saveConfig(); speakLabel(); haptic(8); return; } // switches stay open
  openMenu(false);
  if (a === "new") newConversation();
  if (a === "engine") { cfg.engine = cfg.engine === "alfred" ? "device" : "alfred"; saveConfig(); voiceLabel(); openMenu(true); return; }
  if (a === "brief") { pendingBrief = true; setState("Putting your briefing together…"); api("/api/brief", { method: "POST" }).catch(() => {}); }
  if (a === "projects") panels.projects();
  if (a === "activity") panels.activity();
  if (a === "memory") panels.memory();
  if (a === "board") board.open();
  if (a === "atlas") atlas.open();
  if (a === "day") atlas.open("day");
  if (a === "radar") atlas.open("radar");
  if (a === "recall") atlas.open("recall");
  if (a === "workhub") atlas.open("workhub");
  if (a === "meetings") atlas.open("meetings");
  if (a === "nightshift") atlas.open("nightshift");
  if (a === "vault") vault.open();
  if (a === "mattermost") mattermost.open();
  if (a === "skills") skills.open();
  if (a === "integrations") panels.integrations();
  if (a === "automations") panels.automations();
  if (a === "history") panels.history();
  if (a === "welcome") panels.welcome();
  if (a === "reminders") panels.reminders();
  if (a === "calendar") panels.calendar();
  if (a === "agents") panels.agents();
  if (a === "team") team.open();
  if (a === "crew") crew.open();
  if (a === "devices") panels.devices();
  if (a === "account") panels.accounts();
  if (a === "brain") panels.brain();
  if (a === "downloads" && desktopApp) panels.downloads(desktopApp);
  if (a === "desk") setDesk(true);
  if (a === "saver") panels.saver();
  if (a === "remotelock") panels.remotelock();
  if (a === "continuity") panels.continuity();
  if (a === "autopilot") panels.autopilot();
  if (a === "gate") panels.gate();
  if (a === "notify") toggleNotify();
  if (a === "update") installUpdate();
  if (a === "checkupdate") checkForUpdate();
  if (a === "computers") computersUI?.open();
  if (a === "pair") {
    const r = await api("/api/pair/code", { method: "POST" });
    if (!r.ok) return note("Couldn't make a pairing code.", true);
    const j = await r.json();
    $("pair-addr").textContent = j.relay_url ? j.relay_url : j.addresses.join("  or  ");
    $("pair-code").textContent = j.code;
    $("pair-qr").innerHTML = j.qr || "";   // an SVG made by this computer's own Alfred
    $("pair-far").hidden = !j.relay_url;
    $("pair-iphone").hidden = !!j.relay_url || !j.addresses.length;
    if (j.addresses.length) $("pair-iphone-url").textContent = `${j.addresses[0].replace(/\/$/, "")}/iphone.html`;  // addresses are http://ip:port
    $("pair").hidden = false;
  }
};
$("pair-close").onclick = () => ($("pair").hidden = true);

// ---------- updates of an installed Alfred (the .deb; release.py) ----------
// The Android app updates itself (native.updateStatus etc., Updates.java); elsewhere it's the computer's Alfred.
const nativeUpdates = !!(native && native.updateStatus);
async function refreshUpdate(fresh) {
  const item = menu.querySelector('[data-act="update"]');
  // fresh: ask the computer to check the hub now (it skips this if it checked moments ago)
  const s = nativeUpdates ? JSON.parse(native.updateStatus() || "{}")
    : await api("/api/update" + (fresh ? "/check" : ""), fresh ? { method: "POST" } : undefined)
        .then((r) => (r.ok ? r.json() : null)).catch(() => null);
  item.dataset.setup = s?.enabled && s.needs_key && !s.has_key ? "1" : "";
  item.hidden = !(s?.enabled && (s.available || item.dataset.setup));
  if (item.hidden) return;
  item.textContent = item.dataset.setup ? (fa() ? "تنظیم به‌روزرسانی‌ها" : "Set up updates")
    : fa() ? `به‌روزرسانی آلفرد به ${s.available}` : `Update Alfred to ${s.available}`;
}
async function setUpdateKey() {
  const key = prompt("Paste your update key from the Alfred download page (alfred.vayudev.ir, under Your update key):");
  if (!key) return;
  if (nativeUpdates) {
    const err = native.setUpdateKey(key);
    if (err) return note(err, true);
    note("Updates are set up. Checking for a new version…");
    return refreshUpdate();
  }
  const r = await api("/api/update/key", { method: "POST", body: JSON.stringify({ key }) }).catch(() => null);
  const j = r ? await r.json().catch(() => ({})) : {};
  if (!r?.ok) return note(j.detail || "Couldn't save the key.", true);
  note(j.available ? `Updates are set up. Version ${j.available} is ready to install.` : "Updates are set up. Alfred will tell you when there's a new version.");
  refreshUpdate();
}
// The phone app: its version in the menu, and "Check for updates" asks the hub now (Updates.check).
function showAppVersion() {
  const v = $("app-version"); if (!v || !nativeUpdates) return;
  const s = JSON.parse(native.updateStatus() || "{}");
  v.textContent = s.current || "";
}
if (nativeUpdates) showAppVersion();
function checkForUpdate() {
  if (!nativeUpdates || !native.checkUpdate) return note("This version of the app can't check by itself. Install the newest from alfred.vayudev.ir.", true);
  const before = JSON.parse(native.updateStatus() || "{}");
  if (!before.has_key) return setUpdateKey();
  native.checkUpdate();
  const n = note("Checking for a new version…");
  const started = Date.now();
  const t = setInterval(() => {
    const s = JSON.parse(native.updateStatus() || "{}");
    if (s.state === "checking" && Date.now() - started < 30000) return;
    if (Date.now() - started < 800) return;  // let the check begin
    clearInterval(t);
    refreshUpdate(); showAppVersion();
    if (s.error) n.replaceWith(note(s.error, true));
    else n.textContent = s.available ? `Version ${s.available} is ready (you have ${s.current}). Tap Update Alfred at the top of the menu.`
      : `You have the newest Alfred, ${s.current}.`;
  }, 400);
}
async function installUpdate() {
  const item = menu.querySelector('[data-act="update"]');
  if (item.dataset.setup) return setUpdateKey();
  if (nativeUpdates) {
    native.installUpdate();
    const n = note("Starting the download…");
    const mb = (b) => (b / 1048576).toFixed(1);
    const started = Date.now();
    let seen = false, idle = 0, gotAt = 0, asked = false;  // live progress (Updates.java resumes dropped downloads by itself), then Android's screen takes over
    const tick = () => {
      const s = JSON.parse(native.updateStatus() || "{}");
      const secs = Math.round((Date.now() - started) / 1000);
      if (s.state === "checking") n.textContent = "Checking for the newest version…";
      if (s.state === "downloading") {
        seen = true;
        const pct = s.total ? Math.floor((s.done * 100) / s.total) : 0;
        const via = s.via ? ` from ${s.via}` : "";
        n.textContent = (s.done ? `Downloading the update${via}… ${pct}% (${mb(s.done)} of ${mb(s.total)} MB)`
          : `Connecting${s.via ? " to " + s.via : ""}… ${secs}s`)
          + (s.attempt > 1 ? `, try ${s.attempt} of ${s.tries}` : "");
      } else if (s.state === "installing" || s.state === "confirm") {
        seen = true;
        if (!gotAt) gotAt = secs;  // the time it took, once, not a running clock
        if (s.state === "confirm" && !asked) {
          asked = true;
          native.confirmInstall?.();  // open Android's "Install?" from this window
          n.innerHTML = `Downloaded in ${gotAt}s. <button class="link" type="button">Install now</button>`;
          n.querySelector("button").onclick = () => native.confirmInstall?.();
        } else if (s.state === "installing") n.textContent = `Downloaded in ${gotAt}s. Getting it ready to install…`;
      }
      if (s.state === "error" || s.state === "needs_permission") { clearInterval(t); n.remove(); note(s.error, true); return; }
      if (s.state === "idle" && ++idle > 2) {
        clearInterval(t);
        if (!seen) { n.remove(); note(s.error || (s.available ? "The update didn't start. Try again." : "You already have the newest Alfred."), !!s.error); }
      }
      if (secs > 1800) clearInterval(t);
    };
    const t = setInterval(tick, 500);
    tick();
    return;
  }
  if (!confirm(`${item.textContent}? Alfred restarts when it's done, which takes about a minute.`)) return;
  note("Downloading the update…");
  const r = await api("/api/update/install", { method: "POST" }).catch(() => null);
  const j = r ? await r.json().catch(() => ({})) : {};
  if (!r?.ok) return note(j.detail || "The update didn't start.", true);
  item.hidden = true;
  note("Installing. Alfred will restart and reconnect by itself.");
}

// ---------- the iPhone web app: notifications while it's closed (Web Push, iOS 16.4+ from the Home Screen) ----------
const canPush = !native && !desktopApp && window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
let swReg = null;
if (!native && !desktopApp && window.isSecureContext && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js", { scope: "./" }).then((r) => { swReg = r; refreshNotify(); }).catch(() => {});
}
// The computer sends pushes only to screens that aren't showing Alfred right now.
document.addEventListener("visibilitychange", () => { if (ws?.readyState === 1) ws.send(JSON.stringify({ type: "visible", on: !document.hidden })); });
const b64ToBytes = (s) => { const b = atob((s + "=".repeat((4 - (s.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/")); return Uint8Array.from(b, (c) => c.charCodeAt(0)); };
async function refreshNotify() {
  const item = menu.querySelector('[data-act="notify"]');
  item.hidden = !(canPush && swReg);
  if (item.hidden) return;
  const sub = await swReg.pushManager.getSubscription().catch(() => null);
  const on = !!sub && Notification.permission === "granted";
  item.dataset.on = on ? "1" : "";
  item.textContent = fa() ? `اعلان‌ها: ${on ? "روشن" : "خاموش"}` : `Notifications: ${on ? "on" : "off"}`;
}
async function toggleNotify() {
  if (!swReg) return note(phoneWeb && !standalone ? "On iPhone, add Alfred to the Home Screen first (Share, then Add to Home Screen), and open it from there." : "Notifications aren't available here.", true);
  const item = menu.querySelector('[data-act="notify"]');
  if (item.dataset.on) {
    const sub = await swReg.pushManager.getSubscription();
    if (sub) { await api("/api/push/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => {}); await sub.unsubscribe(); }
    note("Notifications are off on this phone.");
    return refreshNotify();
  }
  const perm = await Notification.requestPermission();
  if (perm !== "granted") return note("Notifications are blocked. Allow them in Settings, Notifications, Alfred.", true);
  try {
    const k = await (await api("/api/push/key")).json();
    const sub = await swReg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(k.key) });
    const r = await api("/api/push/subscribe", { method: "POST", body: JSON.stringify({ subscription: sub.toJSON() }) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "the computer said no");
    const t = await api("/api/push/test", { method: "POST" });
    note(t.ok ? "Notifications are on. A test one is on its way." : "Notifications are on, but the test didn't arrive. Check the connection.", !t.ok);
  } catch (e) { note(`Couldn't turn notifications on: ${e.message || e}`, true); }
  refreshNotify();
}

// ---------- setup / pairing on this device ----------
function showSetup(msg = "") {
  if (computersUI) return computersUI.open("add", cfg.server, msg); // the phone pairs in the switcher
  $("setup").hidden = false;
  $("code").value = "";
  $("setup-err").textContent = msg;
  $("code").focus();
}

// ---------- computers (phone): the chip in the bar and the switcher (computers.js) ----------
const computersUI = native ? makeComputers({ cfg, saveConfig, onSwitch: switchTo, deviceName: () => native.deviceName() }) : null;
let reconnectTimer = 0;
/** Move to another computer in place: its conversation, approvals, settings and quick buttons. */
function switchTo(c) {
  cfg.current = c.id; cfg.server = c.server; cfg.token = c.token; saveConfig();
  document.body.classList.add("is-switching");
  clearTimeout(reconnectTimer);
  if (ws) { ws.onclose = null; ws.close(); ws = null; }
  pendingApprovals.length = 0; showSheet();
  panels.close(); panels.reset(); team.reset(); crew.reset(); mattermost.reset(); teamCards.clear();
  lastUsage = {};
  setTimeout(() => {
    log.replaceChildren(); acts.clear(); current = null; document.body.classList.add("is-empty");
    retry = 0; connect();
    refreshSide();
    computersUI.paintChip("");
    haptic(18); drop.ripple(0.12);
    setTimeout(() => document.body.classList.remove("is-switching"), 60);
  }, 180);
}
function refreshSide() {
  api("/api/access").then((r) => r.ok && r.json()).then((j) => j && setAccess(j.access)).catch(() => {});
  api("/api/usage").then((r) => r.ok && r.json()).then((j) => j && setAccount(j)).catch(() => {});
// the screensaver: the GNOME extension on Linux, Alfred.app on the Mac; never offered on a phone
// on the phone: Alfred on the lock screen (LockActivity) and the Always On brief widget, both native
if (native?.lockStatus) { $("saver-item").hidden = false; const it = $("saver-item"); it.dataset.i18n = it.textContent = "Lock screen and Always On"; }
if (!native) api("/api/screensaver").then((r) => r.ok && r.json()).then((j) => { if (j?.gnome || j?.mac) $("saver-item").hidden = false; }).catch(() => {});
  loadRituals(); refreshWatch();
}
async function redeem(code) {
  const r = await fetch(cfg.server + "/api/pair/redeem", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code, name: phoneName() }) });
  if (!r.ok) throw new Error(r.status === 429 ? "Too many tries. Make a new code on the computer." : "That code didn't work. Codes last 5 minutes and work once.");
  cfg.token = (await r.json()).token; saveConfig();
  $("setup").hidden = true; haptic(30); drop.ripple(0.15);
  ws?.close(); connect();
}
function phoneName() {
  const ua = navigator.userAgent;
  return /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) ? "iPad" : /Android/.test(ua) ? "Android phone" : navigator.platform || "Phone";
}
const pairError = (err) => (err.message.startsWith("That") || err.message.startsWith("Too") ? err.message : `Can't reach ${cfg.server}.`);
$("setup-form").onsubmit = async (e) => {
  e.preventDefault();
  $("setup-err").textContent = "";
  try { await redeem($("code").value.replace(/\D/g, "")); } catch (err) { $("setup-err").textContent = pairError(err); }
};
/** Opened from the computer's QR code: pair at once, no typing. */
async function autoPair(code) {
  setState("Pairing with your computer…");
  try { await redeem(code); } catch (err) { showSetup(pairError(err) + " Type a new code from the computer."); }
}

// ---------- how much Alfred may do without asking ----------
let access = "risky";
function setAccess(a) {
  access = a;
  const label = { full: ["Never asks. Everything is still logged.", "هیچ‌وقت نمی‌پرسد. همه‌چیز ثبت می‌شود."], risky: ["Asks only before risky actions.", "فقط قبل از کارهای پرخطر می‌پرسد."], ask: ["Asks before every change.", "قبل از هر تغییر می‌پرسد."] }[a];
  menu.querySelectorAll("[data-access]").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.access === a)));
  $("access-hint").textContent = label ? label[fa() ? 1 : 0] : "";
}
api("/api/access").then((r) => r.ok && r.json()).then((j) => j && setAccess(j.access)).catch(() => {});

let lastUsage = {};
let engineName = "Claude";  // what Alfred runs on now: Claude, Codex or the free brain (accounts.py)
function engineOf(e) { return e === "codex" ? "Codex" : e === "antigravity" ? "Antigravity" : e === "api" ? "Alfred's free brain" : "Claude"; }
let welcomeChecked = false;
function setAccount(pub) {
  const a = pub.accounts?.find((x) => x.active);
  if (!a) return;
  // A new computer with no working brain yet: the welcome guide, once (menu: Setup guide brings it back).
  if (!welcomeChecked && !native && !phoneWeb) {
    welcomeChecked = true;
    const seen = localStorage.getItem("alfred-welcome");
    if (!seen && a.kind === "hub" && !a.has_key) panels.welcome();
    else if (seen && seen !== "done") panels.welcome(seen);
  }
  engineName = a.kind === "gapcode-default" ? "GapCode" : a.kind === "hub" ? "Alfred's free brain" : a.engine === "api" ? a.label : engineOf(a.engine);
  if (a.usage) lastUsage[a.name] = a.usage;
  const u = lastUsage[a.name];
  const worst = u?.meters?.filter((m) => m.key === "five_hour" || m.key === "seven_day" || m.key === "daily").sort((x, y) => y.pct - x.pct)[0];
  const pct = worst ? ` (${Math.round(worst.pct)}%)`
    : a.limit && a.limit.utilization != null && !(a.limit.resets_at * 1000 < Date.now()) ? ` (${Math.round(a.limit.utilization * 100)}%)` : "";
  menu.querySelector('[data-act="account"]').textContent = (fa() ? "حساب: " : "Account: ") + a.label + pct;
}
api("/api/accounts").then((r) => r.ok && r.json()).then((j) => j && setAccount(j)).catch(() => {});
api("/api/usage").then((r) => r.ok && r.json()).then((j) => j && setAccount(j)).catch(() => {});

// ---------- quick buttons ----------
let ritualList = [];
function renderRituals(list) {
  ritualList = list || ritualList;
  const bar = $("rituals");
  bar.replaceChildren(...ritualList.map((r) => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "chip"; b.textContent = r.name; b.dir = "auto";
    if (r.at) { const t = document.createElement("small"); t.className = "chip-at"; t.textContent = r.at; b.append(t); b.title = `Runs by itself at ${r.at}`; }
    b.onclick = () => { haptic(10); sayText(r.prompt); };
    return b;
  }));
  const edit = document.createElement("button");
  edit.type = "button"; edit.className = "chip ghost"; edit.textContent = fa() ? "ویرایش" : "Edit";
  edit.setAttribute("aria-label", "Edit quick buttons");
  edit.onclick = () => panels.rituals(ritualList.map((r) => ({ ...r })));
  bar.append(edit);
}
async function loadRituals() { try { const r = await api("/api/rituals"); if (r.ok) renderRituals(await r.json()); } catch {} }

// ---------- send a file or photo ----------
$("attach").onclick = () => $("file").click();
$("capture").onclick = async () => {
  const btn = $("capture"); btn.disabled = true;
  const n = note(fa() ? "در حال گرفتن تصویر صفحه…" : "Looking at your screen…");
  try {
    const r = await api("/api/desktop/screenshot", { method: "POST" });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.detail || "Couldn't capture the screen.");
    const where = j.app ? ` (${j.app}${j.title ? " — " + j.title : ""})` : "";
    n.textContent = (fa() ? "تصویر صفحه گرفته شد" : "Captured screen") + where + ".";
    const ask = input.value.trim(); input.value = "";
    sayText(`Here is a screenshot of my screen${where}: ${j.path}. ${ask || "Look at it and tell me what matters."}`);
  } catch (err) {
    n.textContent = err.message || "Couldn't capture the screen."; n.classList.add("err");
  } finally { btn.disabled = false; }
};
// Before anything is said, the chat column offers the last few conversations (wide screens only).
async function emptyState() {
  if (!matchMedia("(min-width: 900px)").matches) return;
  const r = await api("/api/conversations").catch(() => null);
  const items = r?.ok ? (await r.json()).items.slice(0, 3) : [];
  if (!document.body.classList.contains("is-empty")) return;
  const when = (t) => new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
  const d = document.createElement("div"); d.className = "empty-state";
  d.innerHTML = `<h2>${esc(tr("What can I do for you?"))}</h2>
    <p>${esc(tr(items.length ? "Ask anything, or pick up where you left off:" : "Ask anything: check the servers, find a file, write a report."))}</p>
    ${items.length ? `<ul>${items.map((c) => `<li><button type="button" data-conv="${esc(c.id)}"><b dir="auto">${esc(c.title)}</b><small>${esc(when(c.updated))}</small></button></li>`).join("")}</ul>
    <button type="button" class="link" data-all>${esc(tr("All past conversations"))}</button>` : ""}`;
  d.querySelectorAll("[data-conv]").forEach((b) => (b.onclick = async () => {
    const res = await api(`/api/conversations/${b.dataset.conv}/open`, { method: "POST" }).catch(() => null);
    if (!res?.ok) toast((res && (await res.json().catch(() => ({}))).detail) || "Couldn't open it. Check the connection.");
  }));
  d.querySelector("[data-all]")?.addEventListener("click", () => panels.history());
  log.querySelector(".empty-state")?.remove(); log.append(d);
}
function newConversation() {
  if (document.body.classList.contains("is-empty")) return input.focus();
  if (send({ type: "reset" })) toast("New conversation. The last one is in Past conversations.");
}
$("jump").onclick = followAgain;
addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.activeElement?.isContentEditable;
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === "k") { e.preventDefault(); cmdk.toggle(); return; }
  if (mod && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); newConversation(); return; }
  if (e.key === "/" && !typing && !mod && $("drawer").hidden && $("sheet").hidden && !cmdk.isOpen()) { e.preventDefault(); input.focus(); }
});
$("file").onchange = () => { const fs = [...$("file").files]; $("file").value = ""; fs.forEach(sendFile); };
let dragDepth = 0;
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
addEventListener("dragenter", (e) => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth++; $("dropzone").hidden = false; });
addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
addEventListener("dragleave", (e) => { if (!hasFiles(e)) return; if (--dragDepth <= 0) { dragDepth = 0; $("dropzone").hidden = true; } });
addEventListener("drop", (e) => {
  if (!hasFiles(e)) return; e.preventDefault(); dragDepth = 0; $("dropzone").hidden = true;
  [...e.dataTransfer.files].forEach(sendFile);
});
input.addEventListener("paste", (e) => {
  const fs = [...(e.clipboardData?.files || [])]; if (!fs.length) return;
  e.preventDefault();
  fs.forEach((f, i) => sendFile(f.name && f.name !== "image.png" ? f : new File([f], `pasted-${Date.now()}-${i}.png`, { type: f.type })));
});
// Attachments wait in the tray above the message box (uploaded in the background) and stay parked there
// while the user writes their prompt, just like ChatGPT/Claude: tap to preview, removable, multi-file.
function renderTray() {
  const t = $("attach-tray");
  t.hidden = !tray.length; t.innerHTML = "";
  input.placeholder = tray.length ? (fa() ? "دربارهٔ فایل یا تصویر بنویس و ارسال کن…" : "Add a message about your attachment…") : defaultPlaceholder;
  tray.forEach((a) => {
    const isImg = Boolean(a.url);
    const c = document.createElement("div");
    c.className = "tray-item" + (isImg ? " is-img" : " is-doc") + (a.file ? "" : " loading");
    if (isImg) {
      const btn = document.createElement("button");
      btn.type = "button"; btn.className = "tray-prev"; btn.setAttribute("aria-label", `Preview ${a.name}`);
      const img = document.createElement("img"); img.alt = a.name; img.src = a.url;
      btn.append(img);
      btn.onclick = () => viewImage(a.url, a.name);
      c.append(btn);
    } else {
      const ext = (a.name.match(/\.([a-z0-9]{1,5})$/i) || [, "file"])[1].toUpperCase();
      c.innerHTML = `<b>${esc(ext)}</b><span class="tray-name" dir="auto">${esc(a.name)}</span>`;
    }
    c.title = a.name;
    const x = document.createElement("button"); x.type = "button"; x.className = "tray-x"; x.textContent = "×";
    x.setAttribute("aria-label", `${tr("Remove")} ${a.name}`);
    x.onclick = (e) => { e.stopPropagation(); tray = tray.filter((o) => o !== a); if (a.url) URL.revokeObjectURL(a.url); renderTray(); };
    c.append(x); t.append(c);
  });
  if (tray.length && tray.length < MAX_ATTACH) {
    const plus = document.createElement("button");
    plus.type = "button"; plus.className = "tray-add"; plus.textContent = "+";
    plus.setAttribute("aria-label", tr("Attach another image or file"));
    plus.onclick = () => $("file").click();
    t.append(plus);
  }
}
function clearTray() { tray.forEach((a) => a.url && URL.revokeObjectURL(a.url)); tray = []; renderTray(); }  // the sent message's thumbnails load from the computer
async function maybeShrinkPhoto(f) {
  if (!isImageFile(f.name, f.type) || f.size <= 10 * 1024 * 1024) return f;
  try {
    const bmp = await createImageBitmap(f);
    const scale = Math.min(1, 2048 / Math.max(bmp.width, bmp.height));
    const cv = document.createElement("canvas");
    cv.width = Math.max(1, Math.round(bmp.width * scale));
    cv.height = Math.max(1, Math.round(bmp.height * scale));
    cv.getContext("2d").drawImage(bmp, 0, 0, cv.width, cv.height);
    bmp.close?.();
    const blob = await new Promise((res) => cv.toBlob(res, "image/jpeg", 0.86));
    if (blob && blob.size < f.size) {
      const base = f.name.replace(/\.[^.]+$/, "") || "photo";
      return new File([blob], `${base}.jpg`, { type: "image/jpeg" });
    }
  } catch {}
  return f;
}
async function sendFile(raw) {
  if (tray.length >= MAX_ATTACH) return note(tr("Up to 6 attachments in one message."), true);
  const f = await maybeShrinkPhoto(raw);
  if (f.size > 15 * 1024 * 1024) return note(tr("Files up to 15 MB."), true);
  const isImg = isImageFile(f.name, f.type);
  const a = { name: f.name || "attachment", mime: f.type || (isImg ? "image/jpeg" : ""), url: isImg ? URL.createObjectURL(f) : "", file: "", promise: null };
  tray.push(a); renderTray();
  a.promise = (async () => {
    try {
      const r = await api("/api/upload", { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(a.name) } });
      if (!r.ok) throw 0;
      a.file = (await r.json()).file;
      if (!tray.includes(a)) return;  // removed while it was uploading
      renderTray();
      input.focus({ preventScroll: true });
    } catch {
      tray = tray.filter((o) => o !== a); if (a.url) URL.revokeObjectURL(a.url); renderTray();
      note(`Couldn't upload ${a.name}. Check the connection.`, true);
    }
  })();
  await a.promise;
}

// ---------- the world's health, in the drop ----------
let watch = null;
function applyWatch(w) {
  watch = w; drop.setHealth(w.health);
  const s = w.summary || {};
  $("hud-cluster").textContent = s.enabled === false ? "No cluster" : s.reachable ? `${s.ready}/${s.nodes} nodes · ${s.pods} pods` : (w.health === "ok" ? "Quiet" : "Unreachable");
  $("hud-cluster").dataset.health = w.health;
  $("hud-checked").textContent = w.checked_at || "—";
  if (deskOn) renderDesk();
}
async function refreshWatch() { try { const r = await api("/api/status"); if (r.ok) applyWatch(await r.json()); } catch {} }
setInterval(refreshWatch, 60000);
function tickClock() { $("hud-time").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
tickClock(); setInterval(tickClock, 15000);

// ---------- desk mode: the window as an ambient object ----------
function renderDesk() {
  const now = new Date();
  $("desk-clock").textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (!watch) return;
  const s = watch.summary || {};
  $("desk-status").textContent = watch.issues.length
    ? watch.issues.slice(0, 3).join(" ")
    : (s.reachable ? `All ${s.ready} of ${s.nodes} nodes Ready. ${s.pods} pods. Nothing needs you.` : "Everything's quiet.");
}
let deskTimer = null;
function setDesk(on) {
  deskOn = on; document.body.classList.toggle("desk-mode", on); $("desk").hidden = !on;
  clearInterval(deskTimer);
  if (on) { renderDesk(); deskTimer = setInterval(renderDesk, 15000); document.documentElement.requestFullscreen?.().catch(() => {}); }
  else if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
}
addEventListener("keydown", (e) => { if (e.key === "Escape" && deskOn && !SAVER) setDesk(false); });
if (SAVER) {
  document.body.classList.add("saver");
  setDesk(true);
  const wake = () => window.AlfredDesktop?.saverOff?.();
  addEventListener("keydown", wake); addEventListener("pointerdown", wake);
}

applyLang();
refreshState();
computersUI?.paintChip(""); computersUI?.poll();
if (pendingPair && !native && !cfg.token) autoPair(pendingPair); else connect();
loadRituals();
if (new URLSearchParams(location.search).get("listen") === "1") setTimeout(() => window.__alfredo.listenNow(), 800);
