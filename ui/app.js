import { Drop } from "./drop.js";

const $ = (id) => document.getElementById(id);
const native = window.AlfredoNative || null;           // present inside the Android app
if (native) document.body.classList.add("is-native");
const CID = Math.random().toString(36).slice(2, 10);    // this screen, so only it speaks its own answers

// ---------- config: where Alfredo lives and our key to it ----------
const cfg = loadConfig();
function loadConfig() {
  let c = {};
  try { c = JSON.parse(native ? native.getConfig() : localStorage.getItem("alfredo") || "{}"); } catch {}
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get("t")) { c.token = h.get("t"); history.replaceState(null, "", location.pathname); }
  if (!native) c.server = location.origin;
  c.lang = c.lang || "en-US";
  c.speak = c.speak !== false;
  return c;
}
function saveConfig() {
  const s = JSON.stringify(cfg);
  native ? native.setConfig(s) : localStorage.setItem("alfredo", s);
}
const api = (path, opts = {}) => fetch(cfg.server.replace(/\/$/, "") + path, {
  ...opts, headers: { "Content-Type": "application/json", ...(cfg.token ? { Authorization: "Bearer " + cfg.token } : {}), ...(opts.headers || {}) },
});

// ---------- the drop ----------
const drop = new Drop($("drop"), { onTap: () => toggleListening() });
const haptic = (ms = 12) => { native ? native.vibrate(ms) : navigator.vibrate?.(ms); };

// ---------- greeting and state line ----------
function greet(name) {
  const h = new Date().getHours();
  const part = h < 5 ? "Still up" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  $("greeting").textContent = `${part}, ${name}.`;
}
greet("there");
let busy = false, listening = false, speaking = false;
const pendingApprovals = [];
function setState(text) { $("state").textContent = text; }
function refreshState() {
  if (pendingApprovals.length) { drop.setState("attention"); setState("Waiting for your go-ahead."); }
  else if (listening) { drop.setState("listening"); }
  else if (speaking) { drop.setState("speaking"); setState("Speaking. Tap the drop to stop."); }
  else if (busy) { drop.setState("thinking"); setState("Working on it."); }
  else { drop.setState("idle"); setState(document.body.classList.contains("is-empty") ? "Tap the drop and say what you need." : "Tap the drop to talk."); }
  $("stop").hidden = !busy; $("send").hidden = busy;
}

// ---------- conversation rendering ----------
const log = $("log");
let current = null;     // the Alfredo message being streamed
const acts = new Map(); // tool id -> element

function esc(s) { return s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function md(src) {
  const blocks = [];
  let s = esc(src).replace(/```[^\n]*\n([\s\S]*?)(```|$)/g, (_, code) => { blocks.push(code); return `\u0000${blocks.length - 1}\u0000`; });
  s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
  const out = [];
  for (const para of s.split(/\n{2,}/)) {
    const lines = para.split("\n");
    if (lines.every((l) => /^\s*[-*] /.test(l))) out.push("<ul>" + lines.map((l) => `<li dir="auto">${l.replace(/^\s*[-*] /, "")}</li>`).join("") + "</ul>");
    else if (lines.every((l) => /^\s*\d+[.)] /.test(l))) out.push("<ol>" + lines.map((l) => `<li dir="auto">${l.replace(/^\s*\d+[.)] /, "")}</li>`).join("") + "</ol>");
    else if (/^\u0000\d+\u0000$/.test(para.trim())) out.push(para.trim());
    else out.push(`<p dir="auto">${para.replace(/^#{1,4} /gm, "").replace(/\n/g, "<br>")}</p>`);
  }
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => `<pre dir="ltr"><code>${blocks[+i]}</code></pre>`);
}
function stick() { const near = log.scrollHeight - log.scrollTop - log.clientHeight < 160; return () => { if (near) log.scrollTop = log.scrollHeight; }; }
function add(el) { const s = stick(); log.append(el); document.body.classList.remove("is-empty"); s(); refreshState(); return el; }
function userMsg(text) { const d = document.createElement("div"); d.className = "msg user"; d.innerHTML = `<p dir="auto">${esc(text)}</p>`; return add(d); }
function note(text, err) { const d = document.createElement("p"); d.className = "note" + (err ? " err" : ""); d.textContent = text; return add(d); }
function alfredoMsg() { const d = document.createElement("div"); d.className = "msg alfredo streaming"; d._raw = ""; return add(d); }
function act(ev) {
  const d = document.createElement("details");
  d.className = "act";
  d.innerHTML = `<summary>${esc(ev.verb)} <span class="cmd" dir="ltr">${esc(ev.summary)}</span></summary><pre dir="ltr"></pre>`;
  acts.set(ev.id, d);
  return add(d);
}

function handle(ev, replay = false) {
  switch (ev.type) {
    case "hello":
      greet(ev.user);
      log.replaceChildren(); acts.clear(); current = null;
      document.body.classList.toggle("is-empty", !ev.history.length);
      ev.history.forEach((e) => handle(e, true));
      busy = ev.busy; pendingApprovals.length = 0;
      (ev.pending || []).forEach((p) => handle(p, true));
      log.scrollTop = log.scrollHeight;
      break;
    case "user": current = null; userMsg(ev.text); break;
    case "delta": {
      if (!current) current = alfredoMsg();
      const s = stick();
      current._raw += ev.text; current.innerHTML = md(current._raw); s();
      break;
    }
    case "text": // a finished block of Alfredo's words
      if (!current) current = alfredoMsg();
      current._raw = ev.text; current.innerHTML = md(ev.text); current.classList.remove("streaming");
      current = null;
      break;
    case "tool": current?.classList.remove("streaming"); current = null; act(ev); break;
    case "tool_result": {
      const d = acts.get(ev.id); if (!d) break;
      d.querySelector("pre").textContent = ev.output || "(no output)";
      if (!ev.ok) d.classList.add("failed");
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
    case "status":
      busy = ev.state === "thinking";
      if (!busy && current) { current.classList.remove("streaming"); current = null; }
      break;
    case "turn_end":
      busy = false;
      if (current) { current.classList.remove("streaming"); current = null; }
      if (!replay) { drop.ripple(0.06); if (ev.cid === CID && voiceTurn && cfg.speak) say(ev.text); }
      voiceTurn = false;
      break;
    case "cleared": log.replaceChildren(); acts.clear(); current = null; document.body.classList.add("is-empty"); break;
    case "error": note(ev.message, true); busy = false; break;
  }
  refreshState();
}

// ---------- approval sheet ----------
function showSheet() {
  const p = pendingApprovals[0];
  $("sheet").hidden = !p;
  if (!p) return refreshState();
  $("sheet-title").textContent = p.title;
  $("sheet-detail").textContent = p.detail;
  $("allow").focus({ preventScroll: true });
  refreshState();
}
function answer(allow) {
  const p = pendingApprovals[0]; if (!p) return;
  send({ type: "approve", id: p.id, allow });
  haptic(allow ? 20 : 10); if (allow) drop.ripple(0.14);
}
$("allow").onclick = () => answer(true);
$("deny").onclick = () => answer(false);

// ---------- connection ----------
let ws = null, retry = 0;
function conn(state, text) { const c = $("conn"); c.className = "conn " + state; c.querySelector("span").textContent = text; }
function connect() {
  if (!cfg.server || !cfg.token) return showSetup();
  const url = cfg.server.replace(/^http/, "ws").replace(/\/$/, "") + "/ws?token=" + encodeURIComponent(cfg.token);
  ws = new WebSocket(url);
  conn("", "Connecting");
  ws.onopen = () => { retry = 0; conn("on", "Connected"); };
  ws.onmessage = (m) => handle(JSON.parse(m.data));
  ws.onclose = (e) => {
    if (e.code === 4401) { cfg.token = ""; saveConfig(); conn("off", "Not paired"); return showSetup("This device is no longer paired. Pair it again."); }
    conn("off", "Offline");
    setTimeout(connect, Math.min(15000, 800 * 2 ** retry++));
  };
}
function send(obj) {
  if (ws?.readyState === 1) { ws.send(JSON.stringify(obj)); return true; }
  note("Alfredo is offline. Check the connection to your computer.", true); return false;
}
function sayText(text, viaVoice = false) {
  text = text.trim(); if (!text) return;
  voiceTurn = viaVoice;
  if (send({ type: "say", text, cid: CID, voice: viaVoice })) { busy = true; refreshState(); }
}

// ---------- composer ----------
const input = $("input");
input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(160, input.scrollHeight) + "px"; });
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("composer").requestSubmit(); } });
$("composer").onsubmit = (e) => { e.preventDefault(); sayText(input.value); input.value = ""; input.style.height = "auto"; };
$("stop").onclick = () => { send({ type: "interrupt" }); stopSpeaking(); };

// ---------- voice in ----------
let voiceTurn = false, recog = null, meter = null;
const langLabel = () => (cfg.lang.startsWith("fa") ? "فا" : "EN");
$("lang").textContent = langLabel();
$("lang").onclick = () => { cfg.lang = cfg.lang.startsWith("fa") ? "en-US" : "fa-IR"; $("lang").textContent = langLabel(); saveConfig(); haptic(8); };

window.__alfredo = {
  voice(event, payload) {
    if (event === "partial") setState(payload || "Listening…");
    else if (event === "level") drop.setLevel(payload);
    else if (event === "final") { endListening(); if (payload) sayText(payload, true); }
    else if (event === "end") endListening();
    else if (event === "error") { endListening(); setState(payload || "I didn't catch that. Tap and try again."); }
  },
  tts(event) { speaking = event === "start"; refreshState(); },
};

function toggleListening() {
  if (speaking) return stopSpeaking();
  if (pendingApprovals.length) return;
  listening ? stopListening() : startListening();
}
function startListening() {
  haptic(15);
  listening = true; refreshState(); setState("Listening…");
  if (native) return native.startListening(cfg.lang);
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { endListening(); return setState("Voice isn't available in this browser. Type instead."); }
  recog = new SR();
  recog.lang = cfg.lang; recog.interimResults = true; recog.continuous = false;
  let finalText = "";
  recog.onresult = (e) => {
    let interim = "";
    for (const r of e.results) (r.isFinal ? (finalText = r[0].transcript) : (interim += r[0].transcript));
    setState(interim || finalText || "Listening…");
  };
  recog.onerror = (e) => window.__alfredo.voice("error", e.error === "no-speech" ? "I didn't hear anything. Tap and try again." : "The microphone isn't available.");
  recog.onend = () => window.__alfredo.voice("final", finalText);
  recog.start();
  startMeter();
}
function stopListening() { native ? native.stopListening() : recog?.stop(); }
function endListening() { listening = false; stopMeter(); drop.setLevel(0); refreshState(); }
async function startMeter() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const ac = new AudioContext(), an = ac.createAnalyser(); an.fftSize = 512;
    ac.createMediaStreamSource(stream).connect(an);
    const buf = new Uint8Array(an.fftSize);
    meter = { stream, ac, raf: 0 };
    const tick = () => {
      an.getByteTimeDomainData(buf);
      let sum = 0; for (const v of buf) sum += ((v - 128) / 128) ** 2;
      drop.setLevel(Math.sqrt(sum / buf.length) * 4);
      meter.raf = requestAnimationFrame(tick);
    };
    tick();
  } catch {}
}
function stopMeter() { if (!meter) return; cancelAnimationFrame(meter.raf); meter.stream.getTracks().forEach((t) => t.stop()); meter.ac.close(); meter = null; }

// ---------- voice out: a short spoken version, never code ----------
function spoken(text) {
  let t = text.replace(/```[\s\S]*?```/g, " ").replace(/`([^`]+)`/g, "$1").replace(/[*_#>|]/g, "").replace(/\s+/g, " ").trim();
  const parts = t.match(/[^.!?؟]+[.!?؟]?/g) || [t];
  let out = ""; for (const p of parts) { if ((out + p).length > 320) break; out += p; }
  return out || t.slice(0, 320);
}
function say(text) {
  const t = spoken(text); if (!t) return;
  const lang = /[\u0600-\u06FF]/.test(t) ? "fa-IR" : "en-US";
  if (native) return native.speak(t, lang);
  if (!window.speechSynthesis) return;
  const u = new SpeechSynthesisUtterance(t); u.lang = lang;
  u.onstart = () => window.__alfredo.tts("start"); u.onend = u.onerror = () => window.__alfredo.tts("end");
  speechSynthesis.speak(u);
}
function stopSpeaking() { native ? native.stopSpeaking() : window.speechSynthesis?.cancel(); speaking = false; refreshState(); }

// ---------- menu ----------
const menu = $("menu"), menuBtn = $("menu-btn");
const speakLabel = () => (menu.querySelector('[data-act="speak"]').textContent = `Read replies aloud: ${cfg.speak ? "on" : "off"}`);
speakLabel();
menuBtn.onclick = () => { menu.hidden = !menu.hidden; menuBtn.setAttribute("aria-expanded", String(!menu.hidden)); };
document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target) && !menuBtn.contains(e.target)) { menu.hidden = true; menuBtn.setAttribute("aria-expanded", "false"); } });
menu.onclick = async (e) => {
  const a = e.target.dataset.act; if (!a) return;
  menu.hidden = true;
  if (a === "new") send({ type: "reset" });
  if (a === "speak") { cfg.speak = !cfg.speak; saveConfig(); speakLabel(); }
  if (a === "server") showSetup();
  if (a === "pair") {
    const r = await api("/api/pair/code", { method: "POST" });
    if (!r.ok) return note("Couldn't make a pairing code.", true);
    const j = await r.json();
    $("pair-addr").textContent = j.addresses.join("  or  ");
    $("pair-code").textContent = j.code;
    $("pair").hidden = false;
  }
};
$("pair-close").onclick = () => ($("pair").hidden = true);

// ---------- setup / pairing on this device ----------
function showSetup(msg = "") {
  $("setup").hidden = false;
  $("server").value = cfg.server || "http://172.20.21.22:47900";
  $("setup-err").textContent = msg;
  (native ? $("server") : $("code")).focus();
}
$("setup-form").onsubmit = async (e) => {
  e.preventDefault();
  if (native) cfg.server = $("server").value.trim().replace(/\/$/, "");
  const code = $("code").value.replace(/\D/g, "");
  $("setup-err").textContent = "";
  try {
    const r = await fetch(cfg.server + "/api/pair/redeem", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code, name: native ? native.deviceName() : navigator.platform }) });
    if (!r.ok) throw new Error(r.status === 429 ? "Too many tries. Make a new code on the computer." : "That code didn't work. Codes last 5 minutes and work once.");
    cfg.token = (await r.json()).token; saveConfig();
    $("setup").hidden = true; haptic(30); drop.ripple(0.15);
    ws?.close(); connect();
  } catch (err) {
    $("setup-err").textContent = err.message.startsWith("That") || err.message.startsWith("Too") ? err.message : `Can't reach ${cfg.server}. Is the VPN on?`;
  }
};

refreshState();
connect();
