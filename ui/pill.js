// Floating Quick Command Pill (ui/pill.html): global-hotkey Spotlight overlay for Alfred.
// Connects to the same local core WebSocket (/ws), shows live context + streaming answers + inline approvals.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const CID = "pill_" + Math.random().toString(36).slice(2, 8);

function loadToken() {
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get("t")) {
    const t = h.get("t");
    history.replaceState(null, "", location.pathname);
    try { const c = JSON.parse(localStorage.getItem("alfredo") || "{}"); c.token = t; localStorage.setItem("alfredo", JSON.stringify(c)); } catch {}
    return t;
  }
  try { return JSON.parse(localStorage.getItem("alfredo") || "{}").token || ""; } catch { return ""; }
}

const token = loadToken();
const api = (path, opts = {}) => fetch(path, {
  ...opts,
  headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}), ...(opts.headers || {}) },
});

const q = $("q"), orb = $("orb"), body = $("body"), ctxLine = $("ctx-line"), micBtn = $("mic"), shotBtn = $("shot"), stopBtn = $("stop");
let ws = null, busy = false, listening = false, pending = [], streamText = "", steps = [], withShot = false, rec = null;

function setOrb(state) {
  orb.className = "orb" + (state ? " " + state : "");
}

function paintState() {
  stopBtn.hidden = !busy;
  if (!ws || ws.readyState !== 1) return setOrb("offline");
  if (pending.length) return setOrb("attention");
  if (listening) return setOrb("listening");
  if (busy) return setOrb("thinking");
  setOrb("");
}

function render(status = "", err = false) {
  const parts = [];
  if (status) parts.push(`<p class="status${err ? " err" : ""}">${esc(status)}</p>`);
  if (pending.length) {
    const a = pending[0];
    const diffHtml = a.diff ? `<pre class="diff-view" dir="ltr">${String(a.diff).slice(0, 1400).split("\n").map((line) => {
      const cls = line.startsWith("@@") ? "diff-hunk" : line.startsWith("+++") || line.startsWith("---") ? "diff-head" : line.startsWith("+") ? "diff-add" : line.startsWith("-") ? "diff-del" : "diff-ctx";
      return `<span class="diff-line ${cls}">${esc(line)}</span>`;
    }).join("\n")}</pre>` : (a.detail ? `<pre dir="ltr">${esc(String(a.detail).slice(0, 800))}</pre>` : "");
    parts.push(`<div class="appr"><h3>${esc(a.title)}${a.context ? ` · ${esc(a.context)}` : ""}</h3>
      ${diffHtml}
      <div class="acts"><button type="button" class="btn" id="ap-no">Don't run</button>
      ${a.risk === "high"
        ? `<button type="button" class="btn amber hold" id="ap-hold"><span class="fill"></span><span class="lbl">Hold to run</span></button>`
        : `<button type="button" class="btn amber" id="ap-yes">Run it</button>`}</div></div>`);
  }
  if (steps.length) parts.push(`<div class="steps">${steps.slice(-6).map((s) => `<span class="step">${esc(s)}</span>`).join("")}</div>`);
  if (streamText) parts.push(`<p class="reply" dir="auto">${esc(streamText)}</p>`);
  if (!parts.length) parts.push(`<p class="hint-empty">Type or speak. Try <b>"look at my screen"</b>, <b>"check the cluster"</b>, or <b>"focus mode 1 hour"</b>.</p>`);
  body.innerHTML = parts.join("");
  body.scrollTop = body.scrollHeight;
  $("ap-no")?.addEventListener("click", () => answer(pending[0]?.id, false));
  $("ap-yes")?.addEventListener("click", () => answer(pending[0]?.id, true));
  const holdBtn = $("ap-hold");
  if (holdBtn) {
    const fill = holdBtn.querySelector(".fill");
    let t = 0;
    const cancel = () => { clearTimeout(t); t = 0; holdBtn.classList.remove("holding"); fill.style.transitionDuration = "0.2s"; };
    const start = (e) => { e.preventDefault(); if (t) return; holdBtn.classList.add("holding"); fill.style.transitionDuration = "1.1s"; t = setTimeout(() => { cancel(); answer(pending[0]?.id, true); }, 1100); };
    holdBtn.addEventListener("pointerdown", start);
    ["pointerup", "pointerleave", "pointercancel", "blur"].forEach((ev) => holdBtn.addEventListener(ev, cancel));
  }
}

function answer(id, allow) {
  if (!id || !ws || ws.readyState !== 1) return;
  ws.send(JSON.stringify({ type: "approve", id, allow }));
  pending = pending.filter((x) => x.id !== id);
  paintState(); render();
}

async function refreshContext() {
  try {
    const r = await api("/api/desktop/context");
    if (!r.ok) return;
    const j = await r.json();
    const first = (j.text || "").split("\n").slice(0, 2).join(" · ");
    ctxLine.textContent = first || "Ready";
  } catch {
    ctxLine.textContent = "Ready";
  }
}

function connect() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/ws?token=${encodeURIComponent(token)}`);
  ws.onopen = () => { paintState(); refreshContext(); };
  ws.onclose = () => { paintState(); ctxLine.textContent = "Reconnecting…"; setTimeout(connect, 2000); };
  ws.onmessage = (e) => {
    let ev; try { ev = JSON.parse(e.data); } catch { return; }
    if (ev.type === "hello") {
      busy = !!ev.busy; pending = ev.pending || [];
      paintState(); render(busy ? (ev.progress?.text || "Working…") : "");
    } else if (ev.type === "status") {
      busy = ev.state === "thinking"; paintState();
    } else if (ev.type === "progress") {
      render(ev.text || "Working…");
    } else if (ev.type === "delta") {
      streamText += ev.text || ""; render();
    } else if (ev.type === "text") {
      streamText = ev.text || streamText; render();
    } else if (ev.type === "tool") {
      steps.push(`${ev.verb || "Used"} ${ev.summary || ""}`.trim()); render();
    } else if (ev.type === "approval") {
      pending.push(ev); paintState(); render();
    } else if (ev.type === "approval_closed") {
      pending = pending.filter((x) => x.id !== ev.id); paintState(); render();
    } else if (ev.type === "error") {
      render(ev.message || "Something went wrong.", true);
    } else if (ev.type === "turn_end") {
      busy = false; if (ev.text) streamText = ev.text; paintState(); render();
    }
  };
}

async function submit(captureScreen = false) {
  const text = q.value.trim();
  if (!text && !captureScreen) return;
  if (!ws || ws.readyState !== 1) return render("Not connected to Alfred.", true);
  q.value = "";
  streamText = ""; steps = []; busy = true; paintState();
  let prompt = text;
  if (captureScreen || withShot) {
    withShot = false; shotBtn.classList.remove("on");
    render("Capturing screen…");
    const r = await api("/api/desktop/screenshot", { method: "POST" }).catch(() => null);
    const j = r?.ok ? await r.json().catch(() => ({})) : null;
    if (j?.path) {
      const where = j.app ? ` (${j.app}${j.title ? " — " + j.title : ""})` : "";
      prompt = `Here is a screenshot of my screen${where}: ${j.path}. ${text || "Look at it and tell me what matters."}`;
    }
  }
  render("Sending to Alfred…");
  ws.send(JSON.stringify({ type: "say", text: prompt, cid: CID }));
}

$("form").onsubmit = (e) => { e.preventDefault(); submit(false); };
q.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { e.preventDefault(); window.AlfredPill?.hide?.(); }
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(true); }
});
shotBtn.onclick = () => { withShot = !withShot; shotBtn.classList.toggle("on", withShot); q.focus(); };
stopBtn.onclick = () => { ws?.readyState === 1 && ws.send(JSON.stringify({ type: "interrupt" })); };
$("expand").onclick = () => { if (window.AlfredPill?.expand) window.AlfredPill.expand(); else location.href = "/"; };

// Hold to talk, let go to send; a tap starts and a second tap sends. Alfred's own ears on the computer write it down.
let stream = null, downAt = 0, wantStop = false;
async function talk() {
  if (listening) return;
  listening = true; wantStop = false; micBtn.classList.add("on"); paintState();
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
  catch { hush(); return render("Alfred needs the microphone to hear you.", true); }
  const type = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4"].find((x) => MediaRecorder.isTypeSupported(x)) || "";
  const parts = [];
  rec = new MediaRecorder(stream, type ? { mimeType: type } : {});
  rec.ondataavailable = (e) => e.data.size && parts.push(e.data);
  rec.onstop = async () => {
    const blob = new Blob(parts, { type: rec?.mimeType || type || "application/octet-stream" });
    hush();
    try {
      const r = await api("/api/hear", { method: "POST", body: blob, headers: { "Content-Type": blob.type } });
      const j = r.ok ? await r.json() : {};
      if (!j.text) return render("I didn't catch that. Hold the button while you speak.", true);
      q.value = j.text; submit(false);
    } catch { render("Couldn't reach Alfred's ears.", true); }
  };
  rec.start();
  if (wantStop) rec.stop();
}
function hush() { stream?.getTracks().forEach((x) => x.stop()); stream = rec = null; listening = false; micBtn.classList.remove("on"); paintState(); }
function talkEnd() { wantStop = true; if (rec?.state === "recording") rec.stop(); }
micBtn.addEventListener("pointerdown", (e) => { e.preventDefault(); if (listening) { downAt = 0; return talkEnd(); } downAt = performance.now(); talk(); });
["pointerup", "pointercancel"].forEach((n) => micBtn.addEventListener(n, () => { if (downAt && performance.now() - downAt > 350) talkEnd(); downAt = 0; }));

window.__pillFocus = () => {
  q.focus(); q.select(); refreshContext();
};

connect();
