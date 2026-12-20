// The phone's computers: a chip in the bar (which computer, is it up, does another one need you)
// and a sheet to switch between them, add one, rename or remove one. Phone app only.
//
// Each computer is {id, name, server, token}. Status comes straight from each computer:
// /api/health (up, busy, VPN gate) and /api/events (approvals still waiting for a decision).

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/** "192.168.100.199" -> "http://192.168.100.199:47900" */
export function normalizeServer(raw) {
  let s = String(raw || "").trim().replace(/\/+$/, "");
  if (!s) return "";
  if (!/^https?:\/\//i.test(s)) s = "http://" + s;
  try {
    const u = new URL(s);
    if (!u.port && u.protocol === "http:") u.port = "47900";
    return u.origin;
  } catch { return ""; }
}

async function getJSON(url, token, ms = 4000) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), ms);
  try {
    const r = await fetch(url, { signal: ctl.signal, headers: token ? { Authorization: "Bearer " + token } : {} });
    return r.ok ? await r.json() : { _status: r.status };
  } finally { clearTimeout(t); }
}

/** {state: up|busy|closed|offline|unpaired, waiting: n, host} */
export async function probe(pc) {
  if (!pc.token) return { state: "unpaired", waiting: 0 };
  try {
    const h = await getJSON(pc.server + "/api/health");
    if (h.vpn && h.vpn.ok === false) return { state: "closed", waiting: 0, host: h.host };
    let waiting = 0;
    try {
      const ev = await getJSON(pc.server + "/api/events?since=0&wait=0", pc.token);
      if (ev._status === 401) return { state: "unpaired", waiting: 0, host: h.host };
      const open = new Set();
      for (const e of ev.events || []) {
        if (e.type === "approval") open.add(e.id);
        if (e.type === "approval_closed") open.delete(e.id);
      }
      waiting = open.size;
    } catch {}
    return { state: h.busy ? "busy" : "up", waiting, host: h.host };
  } catch { return { state: "offline", waiting: 0 }; }
}

const LABEL = { up: "Online", busy: "Working…", closed: "Closed · VPN down", offline: "Offline", unpaired: "Not paired", checking: "Checking…" };

export function makeComputers({ cfg, saveConfig, onSwitch, deviceName }) {
  const sheet = $("switcher"), body = $("sw-body"), title = $("sw-title"), chip = $("pc-chip");
  const status = {};            // id -> probe result
  let editing = false, view = "list", pollTimer = 0;

  const list = () => cfg.computers || [];
  const current = () => list().find((c) => c.id === cfg.current);

  // ---- the chip in the bar ----
  function paintChip(connState) {
    const cur = current();
    chip.querySelector(".pc-name").textContent = cur ? cur.name : "Add a computer";
    if (connState) chip.dataset.conn = connState;
    const others = list().filter((c) => c.id !== cfg.current).reduce((n, c) => n + (status[c.id]?.waiting || 0), 0);
    chip.classList.toggle("elsewhere", others > 0);
    chip.setAttribute("aria-label", `Computer: ${cur ? cur.name : "none"}${others ? `, ${others} waiting on another computer` : ""}. Switch computer`);
  }

  // ---- the sheet ----
  function open(v = "list", prefill = "", msg = "") {
    view = v; editing = false;
    sheet.hidden = false;
    document.body.classList.add("sw-open");
    if (v === "add") { renderAdd(prefill, prefill ? current()?.name || "" : ""); if (msg) $("sw-err").textContent = msg; }
    else render();
    if (v === "list") refresh();
  }
  function close() {
    sheet.hidden = true;
    document.body.classList.remove("sw-open");
    chip.focus({ preventScroll: true });
  }
  $("sw-backdrop").onclick = close;
  $("sw-close").onclick = close;
  sheet.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  chip.onclick = () => open("list");

  function render() {
    if (view === "add") return renderAdd();
    title.textContent = "Computers";
    $("sw-edit").hidden = !list().length;
    $("sw-edit").textContent = editing ? "Done" : "Edit";
    body.innerHTML = `
      <ul class="sw-list" role="list">${list().map(row).join("")}</ul>
      <button class="sw-add" type="button" id="sw-add"><span aria-hidden="true">+</span> Add a computer</button>`;
    $("sw-add").onclick = () => { view = "add"; render(); };
    body.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => go(b.dataset.go)));
    body.querySelectorAll("[data-name]").forEach((i) => (i.onchange = () => {
      const c = list().find((x) => x.id === i.dataset.name);
      if (c && i.value.trim()) { c.name = i.value.trim().slice(0, 40); saveConfig(); paintChip(); }
    }));
    body.querySelectorAll("[data-drop]").forEach((b) => (b.onclick = () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again"; return; }
      remove(b.dataset.drop);
    }));
  }

  function row(c) {
    const s = status[c.id] || { state: "checking", waiting: 0 };
    const here = c.id === cfg.current;
    const addr = c.server.replace(/^https?:\/\//, "").replace(/:47900$/, "");
    if (editing) return `
      <li class="sw-row editing ${here ? "here" : ""}">
        <span class="sw-light" data-state="${s.state}" aria-hidden="true"></span>
        <span class="sw-text"><input class="sw-rename" data-name="${esc(c.id)}" value="${esc(c.name)}" maxlength="40" aria-label="Name for ${esc(addr)}" dir="auto">
          <small dir="ltr">${esc(addr)}</small></span>
        <button class="link danger" data-drop="${esc(c.id)}" type="button">Remove</button>
      </li>`;
    return `
      <li><button class="sw-row ${here ? "here" : ""}" data-go="${esc(c.id)}" type="button" ${here ? 'aria-current="true"' : ""}>
        <span class="sw-light" data-state="${s.state}" aria-hidden="true"></span>
        <span class="sw-text"><b>${esc(c.name)}</b><small><span>${esc(LABEL[s.state])}</span> · <span dir="ltr">${esc(addr)}</span></small></span>
        ${s.waiting ? `<span class="sw-wait">${s.waiting} waiting</span>` : ""}
        ${here ? `<span class="sw-here">In use</span>` : `<span class="sw-go" aria-hidden="true">›</span>`}
      </button></li>`;
  }

  async function refresh() {
    await Promise.all(list().map(async (c) => {
      status[c.id] = await probe(c);
      if (!sheet.hidden && view === "list" && !editing) render();
    }));
    paintChip();
  }

  function go(id) {
    if (id === cfg.current) return close();
    const c = list().find((x) => x.id === id); if (!c) return;
    if (!c.token) { view = "add"; renderAdd(c.server, c.name); return; }
    close();
    onSwitch(c);
    paintChip("");
  }

  function remove(id) {
    cfg.computers = list().filter((x) => x.id !== id);
    delete status[id];
    if (id === cfg.current) {
      const next = cfg.computers[0];
      if (next) { saveConfig(); close(); onSwitch(next); }
      else { cfg.current = ""; cfg.server = ""; cfg.token = ""; saveConfig(); view = "add"; }
    } else saveConfig();
    paintChip(); render();
  }

  // ---- adding one: where is it, then the code ----
  function renderAdd(prefill = "", prename = "") {
    title.textContent = "Add a computer";
    $("sw-edit").hidden = true;
    body.innerHTML = `
      <form class="sw-form" id="sw-form" novalidate>
        <label class="sw-field"><span>Address</span>
          <input id="sw-addr" inputmode="url" dir="ltr" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="192.168.100.199" value="${esc(prefill.replace(/^https?:\/\//, "").replace(/:47900$/, ""))}">
        </label>
        <p class="sw-found" id="sw-found" aria-live="polite">On the computer, open Alfred's menu and choose Pair a phone. Use the address that starts with 192.168.100.</p>
        <label class="sw-field"><span>Pairing code</span>
          <input id="sw-code" class="sw-code" inputmode="numeric" dir="ltr" maxlength="6" placeholder="000000" autocomplete="one-time-code">
        </label>
        <label class="sw-field"><span>Name</span>
          <input id="sw-name" dir="auto" maxlength="40" placeholder="Mac, Office Linux…" value="${esc(prename)}" autocomplete="off">
        </label>
        <p class="err" id="sw-err" role="alert"></p>
        <div class="sw-actions">
          ${list().some((c) => c.token) ? `<button class="btn ghost" type="button" id="sw-back">Back</button>` : ""}
          <button class="btn solid" type="submit" id="sw-pair">Pair</button>
        </div>
      </form>`;
    const addr = $("sw-addr"), found = $("sw-found"), name = $("sw-name");
    let host = "", checkT = 0, nameTouched = !!prename;
    name.oninput = () => (nameTouched = true);
    const check = async () => {
      const server = normalizeServer(addr.value);
      if (!server) { found.className = "sw-found"; return; }
      found.className = "sw-found checking"; found.textContent = "Looking for Alfred…";
      try {
        const h = await getJSON(server + "/api/health", null, 4000);
        if (normalizeServer(addr.value) !== server) return;
        host = h.host || "";
        found.className = "sw-found ok";
        found.textContent = `Found ${host || "Alfred"}${h.vpn && h.vpn.ok === false ? " (closed: its VPN is down)" : ""}.`;
        if (!nameTouched && host) name.value = prettyName(host);
      } catch {
        if (normalizeServer(addr.value) !== server) return;
        found.className = "sw-found bad"; found.textContent = "Can't reach Alfred there yet. Check the address and that the VPN is on.";
      }
    };
    addr.oninput = () => { clearTimeout(checkT); checkT = setTimeout(check, 450); };
    if (prefill) check();
    $("sw-back") && ($("sw-back").onclick = () => { view = "list"; render(); refresh(); });
    $("sw-code").oninput = (e) => { e.target.value = e.target.value.replace(/\D/g, "").slice(0, 6); if (e.target.value.length === 6) name.focus(); };
    $("sw-form").onsubmit = async (e) => {
      e.preventDefault();
      const server = normalizeServer(addr.value), code = $("sw-code").value;
      const err = $("sw-err"); err.textContent = "";
      if (!server) { err.textContent = "Enter the computer's address."; return addr.focus(); }
      if (code.length !== 6) { err.textContent = "Enter the 6-digit code from the computer."; return $("sw-code").focus(); }
      $("sw-pair").disabled = true; $("sw-pair").textContent = "Pairing…";
      try {
        const r = await fetch(server + "/api/pair/redeem", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code, name: deviceName() }) });
        if (!r.ok) throw new Error(r.status === 429 ? "Too many tries. Make a new code on the computer." : "That code didn't work. Codes last 5 minutes and work once.");
        const token = (await r.json()).token;
        const label = (name.value.trim() || prettyName(host) || server.replace(/^https?:\/\//, "")).slice(0, 40);
        let c = list().find((x) => x.server === server);
        if (c) Object.assign(c, { token, name: label });
        else { c = { id: Math.random().toString(36).slice(2, 10), name: label, server, token }; (cfg.computers = cfg.computers || []).push(c); }
        saveConfig();
        status[c.id] = { state: "up", waiting: 0 };
        close();
        onSwitch(c);
      } catch (ex) {
        err.textContent = ex.message.startsWith("That") || ex.message.startsWith("Too") ? ex.message : `Can't reach ${server}. Is the VPN on?`;
        $("sw-pair").disabled = false; $("sw-pair").textContent = "Pair";
      }
    };
    (prefill ? $("sw-code") : addr).focus();
  }

  $("sw-edit").onclick = () => { editing = !editing; render(); };

  // Every so often, see whether another computer is waiting for a decision (the chip's amber dot).
  function poll() {
    clearInterval(pollTimer);
    pollTimer = setInterval(() => { if (!document.hidden && list().length > 1) refresh(); }, 45000);
    if (list().length > 1) refresh();
  }

  return { open, close, paintChip, poll, refresh };
}

function prettyName(host) {
  const h = String(host || "");
  if (/macbook|imac|mac-?mini|\bmac\b/i.test(h)) return "Mac";
  return h.replace(/[-_.]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 40);
}
