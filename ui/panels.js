// The drawers behind the menu: what Alfred did, what it costs, what it knows,
// the projects it can open, the phones that can reach it, and the one-tap rituals.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const ago = (unix) => {
  if (!unix) return "never";
  const m = Math.round((Date.now() / 1000 - unix) / 60);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
};
const time = (iso) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export function makePanels({ api, say, isDesktop, onRituals, computers = null, md = esc, getFile = null, openTeam = null, openCrew = null }) {
  const drawer = $("drawer");
  const body = $("drawer-body");
  function open(title, html) {
    $("drawer-title").textContent = title;
    body.innerHTML = html;
    drawer.hidden = false;
    $("drawer-close").focus();
  }
  const close = () => (drawer.hidden = true);
  $("drawer-close").onclick = close;
  drawer.addEventListener("click", (e) => { if (e.target === drawer) close(); });
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !drawer.hidden) close(); });
  const fail = (what) => open(what, `<p class="empty">Couldn't load this from the computer. Check the connection and try again.</p>`);

  async function activity(msg = "", tab = "chronicle", filterKind = "all", query = "") {
    const qs = new URLSearchParams();
    if (filterKind && filterKind !== "all") qs.set("kind", filterKind);
    if (query) qs.set("q", query);
    const [r, ur, cr] = await Promise.all([
      api("/api/activity"),
      api("/api/undo").catch(() => null),
      api(`/api/chronicle${qs.toString() ? `?${qs}` : ""}`).catch(() => null),
    ]);
    if (!r.ok) return fail("Activity and cost");
    const { today, audit } = await r.json();
    const undoItems = ur && ur.ok ? (await ur.json()).items || [] : [];
    const chron = cr && cr.ok ? (await cr.json()).items || [] : [];
    const cap = today.cap_usd ? ` of a $${today.cap_usd.toFixed(2)} daily cap` : "";
    const how = (a) => ({ auto: "Ran by itself (read-only)", allowed: `Allowed${a.by ? " on " + esc(a.by) : ""}`, denied: `Declined${a.by ? " on " + esc(a.by) : ""}`, timeout: "No answer, not run" }[a.decision] || esc(a.decision));
    const undoRows = undoItems.slice(0, 10).map((u) => `
      <li class="row mcp-card">
        <div class="mcp-head">
          <span class="what" dir="ltr">${esc(u.name)} ${u.undone ? `<small class="pill engine">Undone</small>` : `<small class="pill ok">${u.existed ? "Edited" : "Created"}</small>`}</span>
          <span class="how" dir="ltr">${esc(u.path)} · ${esc(ago(u.at))}</span>
        </div>
        ${u.undone ? "" : `<div class="mcp-acts"><button class="link danger" type="button" data-undo="${esc(u.id)}">Undo change</button></div>`}
      </li>`).join("");
    const rows = audit.map((a) => `
      <li class="row ${esc(a.decision)}">
        <span class="when">${esc(time(a.ts))}</span>
        <span class="what" dir="ltr">${esc(a.summary)}</span>
        <span class="how">${how(a)}${a.risk === "high" ? ", high risk" : ""}${a.context ? `, on ${esc(a.context)}` : ""}</span>
      </li>`).join("");
    const KINDS = [["all", "All"], ["action", "Actions"], ["undo", "File edits"], ["crew", "Crew"], ["trigger", "Automations"], ["team", "Team tasks"]];
    const chronRows = chron.map((e) => `
      <li class="chr-item chr-${esc(e.kind)}${e.risk === "high" ? " high" : ""}">
        <i class="chr-dot" aria-hidden="true"></i>
        <div class="chr-body">
          <div class="chr-top"><span class="chr-title" dir="auto">${esc(e.title)}</span><time>${esc(ago(e.at))}</time></div>
          ${e.detail ? `<p class="chr-detail" dir="auto">${esc(e.detail)}</p>` : ""}
          <div class="chr-acts">
            ${e.badge ? `<small class="pill">${esc(e.badge)}</small>` : ""}
            ${e.undo_id ? `<button class="link danger" type="button" data-undo="${esc(e.undo_id)}">Undo change</button>` : ""}
            ${e.team_id && openTeam ? `<button class="link" type="button" data-chr-team="${esc(e.team_id)}">Open Team task</button>` : ""}
            ${e.crew_item && openCrew ? `<button class="link" type="button" data-chr-crew="${esc(e.crew_item)}">Open in Crew</button>` : ""}
          </div>
        </div>
      </li>`).join("");
    open("Activity & Cave Chronicle", `
      <div class="stats">
        <div><b>${today.turns}</b><span>requests today</span></div>
        <div><b>$${today.cost_usd.toFixed(2)}</b><span>spent today${cap}</span></div>
        <div><b>${Math.round((today.input + today.output) / 1000)}k</b><span>tokens today</span></div>
      </div>
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      <div class="chr-tabs" role="tablist">
        <button type="button" class="btn ${tab === "chronicle" ? "solid" : "ghost"}" data-acttab="chronicle">Cave Chronicle</button>
        <button type="button" class="btn ${tab === "audit" ? "solid" : "ghost"}" data-acttab="audit">Audit &amp; Undo</button>
      </div>
      ${tab === "chronicle" ? `
        <form id="chr-search" class="chr-bar">
          <input id="chr-q" type="search" dir="auto" placeholder="Filter timeline…" value="${esc(query)}">
          <button class="btn ghost" type="submit">Filter</button>
        </form>
        <div class="chr-chips">${KINDS.map(([k, w]) => `<button type="button" class="chr-chip${filterKind === k ? " on" : ""}" data-chrkind="${k}">${w}</button>`).join("")}</div>
        ${chronRows ? `<ol class="chr-list">${chronRows}</ol>` : `<p class="empty">Nothing matches in the Cave Chronicle yet.</p>`}
      ` : `
        ${undoRows ? `<h3>Recent file changes (one-tap Undo)</h3><ul class="rows">${undoRows}</ul>` : ""}
        <h3>Every command and change, newest first</h3>
        ${rows ? `<ul class="rows">${rows}</ul>` : `<p class="empty">Nothing yet. Commands Alfred runs and changes you approve show up here.</p>`}
      `}`);
    body.querySelectorAll("[data-acttab]").forEach((b) => (b.onclick = () => activity("", b.dataset.acttab, filterKind, query)));
    body.querySelectorAll("[data-chrkind]").forEach((b) => (b.onclick = () => activity("", "chronicle", b.dataset.chrkind, $("chr-q")?.value || "")));
    if ($("chr-search")) $("chr-search").onsubmit = (e) => { e.preventDefault(); activity("", "chronicle", filterKind, $("chr-q").value.trim()); };
    body.querySelectorAll("[data-chr-team]").forEach((b) => (b.onclick = () => openTeam && openTeam(b.dataset.chrTeam)));
    body.querySelectorAll("[data-chr-crew]").forEach((b) => (b.onclick = () => openCrew && openCrew("item", b.dataset.chrCrew)));
    body.querySelectorAll("[data-undo]").forEach((b) => (b.onclick = async () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again to revert file"; return; }
      b.disabled = true;
      const res = await api(`/api/undo/${encodeURIComponent(b.dataset.undo)}`, { method: "POST" }).catch(() => null);
      if (!res || !res.ok) return activity(await detail(res, "Couldn't undo that change."), tab, filterKind, query);
      const j = await res.json();
      activity(j.message || "Reverted.", tab, filterKind, query);
    }));
  }

  async function projects() {
    const r = await api("/api/projects"); if (!r.ok) return fail("Projects");
    const list = await r.json();
    open("Projects", `<p class="hint">Tap one and Alfred picks up where you left off.</p><ul class="rows">${list.map((p) => `
      <li><button class="row-btn" type="button" data-project="${esc(p.name)}">
        <span class="what">${esc(p.name)} <small dir="ltr">${esc(p.branch)}</small></span>
        <span class="how">${p.changed ? `${p.changed} unsaved change${p.changed > 1 ? "s" : ""}` : "Clean"}${p.ahead ? `, ${p.ahead} not pushed` : ""}${p.last ? `, last commit ${esc(p.last)}` : ""}</span>
      </button></li>`).join("")}</ul>`);
    body.querySelectorAll("[data-project]").forEach((b) => (b.onclick = () => {
      close();
      say(`Let's work on ${b.dataset.project}. Read its CLAUDE.md or README, check its git state, and tell me in a few lines where we left off and what's next.`);
    }));
  }

  async function memory() {
    const r = await api("/api/memory"); if (!r.ok) return fail("What Alfred knows");
    const { text } = await r.json();
    open("What Alfred knows", `
      <p class="hint">One fact per line. Alfred adds to this when you tell it something worth keeping, like "remember that staging is hana-stg". Edit it freely.</p>
      <textarea id="mem" dir="auto" rows="12" placeholder="Nothing yet.">${esc(text)}</textarea>
      <div class="panel-actions"><button class="btn solid" id="mem-save" type="button">Save notes</button></div>`);
    $("mem-save").onclick = async () => {
      const ok = (await api("/api/memory", { method: "PUT", body: JSON.stringify({ text: $("mem").value }) })).ok;
      $("mem-save").textContent = ok ? "Saved" : "Couldn't save";
      setTimeout(() => ($("mem-save").textContent = "Save notes"), 1600);
    };
  }

  // Past conversations (core/alfredo/conversations.py): "New conversation" keeps the old one here.
  // Search by any word; tap one to carry on with it (the brain remembers it too).
  async function history(q = "") {
    const r = await api("/api/conversations?q=" + encodeURIComponent(q)); if (!r.ok) return fail("Past conversations");
    const { items } = await r.json();
    const when = (t) => new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    const rows = items.map((c) => `
      <li class="conv"><button class="row-btn" type="button" data-conv="${esc(c.id)}">
        <span class="what" dir="auto">${esc(c.title)}</span>
        ${c.match && c.match !== c.title ? `<span class="how match" dir="auto">${esc(c.match)}</span>` : ""}
        <span class="how">${esc(when(c.updated))}, ${c.messages} message${c.messages === 1 ? "" : "s"}</span>
      </button><button class="link danger" type="button" data-forget="${esc(c.id)}" aria-label="Delete ${esc(c.title)}">Delete</button></li>`).join("");
    const empty = q ? `Nothing found for "${esc(q)}".`
      : "Nothing here yet. When you start a new conversation, the one before is kept here.";
    if (!drawer.hidden && $("conv-q")) {  // searching: keep the box (and the keyboard) where it is
      $("conv-list").innerHTML = rows || `<p class="empty">${empty}</p>`;
    } else {
      open("Past conversations", `
        <input id="conv-q" type="search" dir="auto" placeholder="Search your conversations" aria-label="Search your conversations" autocomplete="off" value="${esc(q)}">
        <p class="hint" id="conv-note" role="status">Tap one to carry on where you left off. The conversation you're in now is kept too.</p>
        <ul class="rows" id="conv-list">${rows || `<p class="empty">${empty}</p>`}</ul>`);
      let wait = 0;
      $("conv-q").oninput = () => { clearTimeout(wait); wait = setTimeout(() => history($("conv-q").value.trim()), 250); };
    }
    body.querySelectorAll("[data-conv]").forEach((b) => (b.onclick = async () => {
      const res = await api(`/api/conversations/${b.dataset.conv}/open`, { method: "POST" }).catch(() => null);
      if (res?.ok) return close();  // the screen redraws with it (the core sends "hello")
      const j = res ? await res.json().catch(() => ({})) : {};
      $("conv-note").textContent = j.detail || "Couldn't open it. Check the connection and try again.";
    }));
    body.querySelectorAll("[data-forget]").forEach((b) => (b.onclick = async () => {
      if (!confirm("Delete this conversation for good?")) return;
      const res = await api(`/api/conversations/${b.dataset.forget}/delete`, { method: "POST" }).catch(() => null);
      if (res?.ok) b.closest("li").remove();
    }));
  }

  // External MCP integrations (core/alfredo/mcp_hub.py): one setup works across Claude, Codex, Antigravity and API brains.
  const MCP_TRUST = { ask: "Follows Access", readonly_free: "Read-only runs freely", strict: "Always ask" };
  let mcpOpen = false, mcpFormOpen = false;
  async function integrations(msg = "") {
    mcpFormOpen = false;
    const r = await api("/api/mcp").catch(() => null);
    if (!r || !r.ok) return fail("Integrations");
    const v = await r.json();
    mcpOpen = true;
    const editable = !!v.editable;
    const cardHtml = (s) => {
      const stPill = s.state === "connected" ? `<small class="pill ok">Connected · ${s.active_tools} tool${s.active_tools === 1 ? "" : "s"}</small>`
        : s.state === "connecting" ? `<small class="pill task-working">Connecting</small>`
        : s.state === "error" ? `<small class="pill task-failed">Error</small>`
        : `<small class="pill engine">Off</small>`;
      const target = s.transport === "stdio" ? [s.command, ...(s.args || [])].join(" ") : s.url;
      const toolsList = s.tools.length ? `<details class="skill mcp-tools"><summary><span>Tools (${s.tools.length})</span></summary>
        <ul class="mcp-tool-list">${s.tools.map((t) => `<li>
          <label class="mcp-tool-row"><input type="checkbox" data-mcptool="${esc(s.id)}" data-tname="${esc(t.name)}" ${t.enabled ? "checked" : ""} ${editable ? "" : "disabled"}>
            <span><b dir="ltr">${esc(t.name)}</b>${t.destructive ? ` <small class="pill task-failed">destructive</small>` : t.readOnly ? ` <small class="pill ok">read-only</small>` : ""}${t.description ? `<small>${esc(t.description)}</small>` : ""}</span>
          </label></li>`).join("")}</ul></details>` : "";
      return `<li class="row mcp-card">
        <div class="mcp-head"><span class="what" dir="auto">${esc(s.name)} ${stPill} <small class="pill engine">${esc(s.transport)}</small></span>
          <span class="how"><code dir="ltr">${esc(target)}</code> · ${esc(MCP_TRUST[s.trust] || s.trust)}</span></div>
        ${s.error ? `<p class="hint err" dir="auto">${esc(s.error)}</p>` : ""}
        ${toolsList}
        <div class="mcp-acts">
          <button class="link" type="button" data-mcptoggle="${esc(s.id)}" data-on="${s.enabled ? "0" : "1"}">${s.enabled ? "Turn off" : "Turn on"}</button>
          ${s.enabled ? `<button class="link" type="button" data-mcprecon="${esc(s.id)}">Reconnect</button>` : ""}
          ${editable ? `<button class="link" type="button" data-mcpedit="${esc(s.id)}">Edit</button>
            <button class="link danger" type="button" data-mcpdel="${esc(s.id)}">Remove</button>` : ""}
        </div></li>`;
    };
    open("Integrations", `
      <p class="hint">Connect MCP servers once and use their tools on every brain (Claude, Codex, Antigravity, and API models), all through Alfred's approvals and audit log.</p>
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      ${v.servers.length ? `<ul class="rows">${v.servers.map(cardHtml).join("")}</ul>`
        : `<p class="empty">No integrations yet. Add GitHub, PostgreSQL, Playwright, or any stdio/HTTP MCP server.</p>`}
      ${editable ? `<div class="panel-actions"><button class="btn solid" type="button" id="mcp-add">Add integration</button></div>`
        : `<p class="hint">Add or edit integrations from this computer's Alfred window. You can turn existing ones on or off from here.</p>`}
      <p class="hint"><small>Stored in <code dir="ltr">${esc(v.file)}</code> (0600; secrets are never sent back to screens).</small></p>`);
    body.querySelector("#mcp-add")?.addEventListener("click", () => mcpForm(v, null));
    body.querySelectorAll("[data-mcpedit]").forEach((b) => (b.onclick = () => {
      const srv = v.servers.find((x) => x.id === b.dataset.mcpedit);
      if (srv) mcpForm(v, srv);
    }));
    body.querySelectorAll("[data-mcptoggle]").forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      const r2 = await api(`/api/mcp/${encodeURIComponent(b.dataset.mcptoggle)}/toggle`, { method: "POST", body: JSON.stringify({ enabled: b.dataset.on === "1" }) }).catch(() => null);
      integrations(r2?.ok ? (b.dataset.on === "1" ? "Connected." : "Turned off.") : await detail(r2, "Couldn't update that integration."));
    }));
    body.querySelectorAll("[data-mcprecon]").forEach((b) => (b.onclick = async () => {
      b.disabled = true; b.textContent = "Connecting…";
      const r2 = await api(`/api/mcp/${encodeURIComponent(b.dataset.mcprecon)}/test`, { method: "POST" }).catch(() => null);
      integrations(r2?.ok ? "Reconnected and refreshed tools." : await detail(r2, "Couldn't connect."));
    }));
    body.querySelectorAll("[data-mcpdel]").forEach((b) => (b.onclick = async () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again to remove"; return; }
      b.disabled = true;
      const r2 = await api(`/api/mcp/${encodeURIComponent(b.dataset.mcpdel)}/delete`, { method: "POST" }).catch(() => null);
      integrations(r2?.ok ? "Removed." : await detail(r2, "Couldn't remove it."));
    }));
    body.querySelectorAll("[data-mcptool]").forEach((cb) => (cb.onchange = async () => {
      const sid = cb.dataset.mcptool;
      const srv = v.servers.find((x) => x.id === sid); if (!srv) return;
      const dis = new Set(srv.disabled_tools || []);
      if (cb.checked) dis.delete(cb.dataset.tname); else dis.add(cb.dataset.tname);
      cb.disabled = true;
      const r2 = await api(`/api/mcp/${encodeURIComponent(sid)}`, { method: "PUT", body: JSON.stringify({ disabled_tools: [...dis] }) }).catch(() => null);
      if (r2?.ok) srv.disabled_tools = [...dis];
      cb.disabled = false;
    }));
  }

  function mcpForm(view, srv) {
    mcpOpen = false; mcpFormOpen = true;
    const isNew = !srv;
    const init = srv || { name: "", transport: "stdio", trust: "ask", command: "", args: [], cwd: "", url: "", env_keys: [], header_keys: [] };
    const kvRow = (k = "", v = "", kept = false) => `<div class="mcp-kv">
      <input type="text" class="kv-k" dir="ltr" placeholder="NAME" value="${esc(k)}">
      <input type="password" class="kv-v" dir="ltr" autocomplete="off" placeholder="${kept ? "Keep existing secret" : "value"}" data-kept="${kept ? "1" : ""}" value="${esc(v)}">
      <button type="button" class="link danger kv-rm" aria-label="Remove">×</button></div>`;
    const initialKeys = (init.transport === "stdio" ? init.env_keys : init.header_keys) || [];
    open(isNew ? "Add integration" : `Edit ${init.name}`, `
      ${isNew && view.presets?.length ? `<div class="mcp-presets"><p class="hint">Quick templates:</p>
        <div class="mcp-chips">${view.presets.map((p) => `<button type="button" class="chip" data-preset="${esc(p.id)}" title="${esc(p.description)}">${esc(p.name)}</button>`).join("")}</div></div>` : ""}
      <form id="mcp-form" class="mcp-form">
        <label><span>Name</span><input id="mf-name" dir="auto" maxlength="60" placeholder="GitHub" value="${esc(init.name)}" required></label>
        <div class="mcp-two">
          <label><span>Transport</span><select id="mf-tr">
            <option value="stdio" ${init.transport === "stdio" ? "selected" : ""}>Local command (stdio)</option>
            <option value="http" ${init.transport === "http" ? "selected" : ""}>Remote HTTP (streamable)</option>
            <option value="sse" ${init.transport === "sse" ? "selected" : ""}>Remote SSE (legacy)</option>
          </select></label>
          <label><span>Approvals</span><select id="mf-trust">
            <option value="ask" ${init.trust === "ask" ? "selected" : ""}>Follow Access setting</option>
            <option value="readonly_free" ${init.trust === "readonly_free" ? "selected" : ""}>Read-only runs freely</option>
            <option value="strict" ${init.trust === "strict" ? "selected" : ""}>Always ask</option>
          </select></label>
        </div>
        <div id="mf-stdio">
          <label><span>Command</span><input id="mf-cmd" dir="ltr" placeholder="npx" value="${esc(init.command || "")}"></label>
          <label><span>Arguments</span><input id="mf-args" dir="ltr" placeholder="-y @modelcontextprotocol/server-github" value="${esc((init.args || []).map((a) => (/\s/.test(a) ? JSON.stringify(a) : a)).join(" "))}"></label>
          <label><span>Working folder (optional)</span><input id="mf-cwd" dir="ltr" placeholder="Leave blank for default" value="${esc(init.cwd || "")}"></label>
        </div>
        <div id="mf-remote" hidden>
          <label><span>Server URL</span><input id="mf-url" dir="ltr" type="url" placeholder="https://example.com/mcp" value="${esc(init.url || "")}"></label>
        </div>
        <div class="mcp-kv-box">
          <div class="mcp-kv-head"><span id="mf-kv-label">${init.transport === "stdio" ? "Environment variables" : "HTTP headers"}</span>
            <button type="button" class="link" id="mf-kv-add">+ Add</button></div>
          <div id="mf-kvs">${initialKeys.map((k) => kvRow(k, "", true)).join("")}</div>
        </div>
        <p class="hint" id="mf-status" role="status"></p>
        <div class="panel-actions">
          <button type="button" class="btn ghost" id="mf-back">Back</button>
          <button type="button" class="btn" id="mf-test">Test connection</button>
          <button type="submit" class="btn solid" id="mf-save">${isNew ? "Add" : "Save"}</button>
        </div>
      </form>`);
    const bindRm = (el) => el.querySelectorAll(".kv-rm").forEach((b) => (b.onclick = () => b.closest(".mcp-kv").remove()));
    const syncTr = () => {
      const tr = $("mf-tr").value;
      $("mf-stdio").hidden = tr !== "stdio";
      $("mf-remote").hidden = tr === "stdio";
      $("mf-kv-label").textContent = tr === "stdio" ? "Environment variables" : "HTTP headers";
    };
    const collect = () => {
      const tr = $("mf-tr").value;
      const kv = {};
      body.querySelectorAll("#mf-kvs .mcp-kv").forEach((row) => {
        const k = row.querySelector(".kv-k").value.trim();
        const vEl = row.querySelector(".kv-v");
        const v = vEl.value;
        if (!k) return;
        kv[k] = !v && vEl.dataset.kept === "1" ? "__KEEP__" : v;
      });
      const out = { name: $("mf-name").value.trim(), transport: tr, trust: $("mf-trust").value };
      if (tr === "stdio") { out.command = $("mf-cmd").value.trim(); out.args = $("mf-args").value.trim(); out.cwd = $("mf-cwd").value.trim(); out.env = kv; }
      else { out.url = $("mf-url").value.trim(); out.headers = kv; }
      return out;
    };
    bindRm($("mf-kvs"));
    syncTr();
    $("mf-tr").onchange = syncTr;
    $("mf-kv-add").onclick = () => { $("mf-kvs").insertAdjacentHTML("beforeend", kvRow()); bindRm($("mf-kvs")); $("mf-kvs").lastElementChild.querySelector(".kv-k").focus(); };
    $("mf-back").onclick = () => integrations();
    body.querySelectorAll("[data-preset]").forEach((b) => (b.onclick = () => {
      const p = view.presets.find((x) => x.id === b.dataset.preset); if (!p) return;
      $("mf-name").value = p.name;
      $("mf-tr").value = p.transport;
      $("mf-trust").value = p.trust || "ask";
      $("mf-cmd").value = p.command || "";
      $("mf-args").value = (p.args || []).map((a) => (/\s/.test(a) ? JSON.stringify(a) : a)).join(" ");
      $("mf-url").value = p.url || "";
      const keys = p.transport === "stdio" ? (p.env_keys || []) : (p.header_keys || []);
      $("mf-kvs").innerHTML = keys.map((k) => kvRow(k, "", false)).join("");
      bindRm($("mf-kvs"));
      syncTr();
    }));
    $("mf-test").onclick = async () => {
      const st = $("mf-status"), btn = $("mf-test");
      btn.disabled = true; st.className = "hint"; st.textContent = "Testing connection…";
      const payload = collect(); if (!isNew) payload.sid = srv.id;
      const r2 = await api("/api/mcp/test", { method: "POST", body: JSON.stringify(payload) }).catch(() => null);
      btn.disabled = false;
      if (!r2 || !r2.ok) { st.className = "hint err"; st.textContent = await detail(r2, "Couldn't connect to that server."); return; }
      const j = await r2.json();
      const names = (j.tools || []).slice(0, 6).map((t) => t.name).join(", ");
      st.textContent = `Connected! Found ${(j.tools || []).length} tool${(j.tools || []).length === 1 ? "" : "s"}${names ? `: ${names}${(j.tools || []).length > 6 ? ", …" : ""}` : ""}.`;
    };
    $("mcp-form").onsubmit = async (e) => {
      e.preventDefault();
      const st = $("mf-status"), btn = $("mf-save");
      btn.disabled = true; st.className = "hint"; st.textContent = "Saving and connecting…";
      const payload = collect();
      const r2 = await api(isNew ? "/api/mcp" : `/api/mcp/${encodeURIComponent(srv.id)}`, { method: isNew ? "POST" : "PUT", body: JSON.stringify(payload) }).catch(() => null);
      if (!r2 || !r2.ok) { btn.disabled = false; st.className = "hint err"; st.textContent = await detail(r2, "Couldn't save that integration."); return; }
      integrations(isNew ? "Integration added." : "Saved.");
    };
  }
  function onMcp() { if (mcpOpen && !mcpFormOpen && !drawer.hidden && $("drawer-title").textContent === "Integrations") integrations(); }

  // Event-driven automations (core/alfredo/triggers.py): folder, HTTP/TLS, Docker, and command watchers.
  const TR_ACT = { alert: "Alert only", ask: "Ask Alfred (read-only)", both: "Alert + Ask Alfred" };
  let trigOpen = false, trigFormOpen = false;
  async function automations(msg = "") {
    trigFormOpen = false;
    const r = await api("/api/triggers").catch(() => null);
    if (!r || !r.ok) return fail("Automations");
    const v = await r.json();
    trigOpen = true;
    const cardHtml = (t) => {
      const stPill = !t.enabled ? `<small class="pill engine">Off</small>`
        : t.state === "triggered" ? `<small class="pill task-waiting">Triggered</small>`
        : t.state === "error" ? `<small class="pill task-failed">Error</small>`
        : `<small class="pill ok">Watching</small>`;
      const target = t.kind === "folder" ? `${t.path} (${t.pattern || "*"})`
        : t.kind === "http" ? `${t.url}${t.tls_days ? ` · TLS ≥ ${t.tls_days}d` : ""}`
        : t.kind === "docker" ? (t.container ? `container: ${t.container}` : "all Docker containers")
        : `${t.command} (on ${t.on})`;
      return `<li class="row mcp-card">
        <div class="mcp-head"><span class="what" dir="auto">${esc(t.name)} ${stPill} <small class="pill engine">${esc(t.kind)}</small></span>
          <span class="how"><code dir="ltr">${esc(target)}</code> · ${esc(TR_ACT[t.action] || t.action)} · every ${t.interval}s · ${t.fired_today}/${t.max_per_day} today</span></div>
        ${t.last_error ? `<p class="hint err" dir="auto">${esc(t.last_error)}</p>` : t.last_event ? `<p class="hint" dir="auto">Last: ${esc(t.last_event)}${t.last_fired ? ` (${esc(ago(t.last_fired))})` : ""}</p>` : ""}
        <div class="mcp-acts">
          <button class="link" type="button" data-trrun="${esc(t.id)}">Check now</button>
          <button class="link" type="button" data-trtoggle="${esc(t.id)}" data-on="${t.enabled ? "0" : "1"}">${t.enabled ? "Pause" : "Resume"}</button>
          <button class="link" type="button" data-tredit="${esc(t.id)}">Edit</button>
          <button class="link danger" type="button" data-trdel="${esc(t.id)}">Remove</button>
        </div></li>`;
    };
    open("Automations", `
      <p class="hint">Watch folders, websites/TLS certificates, Docker containers, or checks at zero token cost. Alfred alerts you—or runs a safe read-only investigation—only when something happens.</p>
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      ${v.items.length ? `<ul class="rows">${v.items.map(cardHtml).join("")}</ul>`
        : `<p class="empty">No automations yet. Add one below, or just ask Alfred: "watch https://... for downtime".</p>`}
      <div class="panel-actions"><button class="btn solid" type="button" id="tr-add">Add automation</button></div>`);
    body.querySelector("#tr-add").onclick = () => triggerForm(v, null);
    body.querySelectorAll("[data-tredit]").forEach((b) => (b.onclick = () => {
      const it = v.items.find((x) => x.id === b.dataset.tredit);
      if (it) triggerForm(v, it);
    }));
    body.querySelectorAll("[data-trrun]").forEach((b) => (b.onclick = async () => {
      b.disabled = true; b.textContent = "Checking…";
      const r2 = await api(`/api/triggers/${encodeURIComponent(b.dataset.trrun)}/run`, { method: "POST" }).catch(() => null);
      if (!r2 || !r2.ok) return automations(await detail(r2, "Check failed."));
      const j = await r2.json();
      automations(`Checked: ${j.summary}${j.fired ? " (fired)" : ""}`);
    }));
    body.querySelectorAll("[data-trtoggle]").forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      const r2 = await api(`/api/triggers/${encodeURIComponent(b.dataset.trtoggle)}/toggle`, { method: "POST", body: JSON.stringify({ enabled: b.dataset.on === "1" }) }).catch(() => null);
      automations(r2?.ok ? (b.dataset.on === "1" ? "Resumed." : "Paused.") : await detail(r2, "Couldn't update it."));
    }));
    body.querySelectorAll("[data-trdel]").forEach((b) => (b.onclick = async () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again to remove"; return; }
      b.disabled = true;
      const r2 = await api(`/api/triggers/${encodeURIComponent(b.dataset.trdel)}/delete`, { method: "POST" }).catch(() => null);
      automations(r2?.ok ? "Removed." : await detail(r2, "Couldn't remove it."));
    }));
  }

  function triggerForm(view, t) {
    trigOpen = false; trigFormOpen = true;
    const isNew = !t;
    const it = t || { name: "", kind: "http", action: "alert", interval: 60, cooldown: 300, max_per_day: 10,
      path: "~/Downloads", pattern: "*", url: "", expect_status: 200, contains: "", tls_days: 14,
      container: "", command: "", on: "fail", match: "", prompt: "", message: "" };
    open(isNew ? "Add automation" : `Edit ${it.name}`, `
      ${isNew && view.presets?.length ? `<div class="mcp-presets"><p class="hint">Quick templates:</p>
        <div class="mcp-chips">${view.presets.map((p) => `<button type="button" class="chip" data-tpreset="${esc(p.id)}">${esc(p.name)}</button>`).join("")}</div></div>` : ""}
      <form id="tr-form" class="mcp-form">
        <label><span>Name</span><input id="tf-name" dir="auto" maxlength="80" placeholder="Watch API health" value="${esc(it.name)}" required></label>
        <div class="mcp-two">
          <label><span>Watch</span><select id="tf-kind">
            <option value="folder" ${it.kind === "folder" ? "selected" : ""}>Folder (new files)</option>
            <option value="http" ${it.kind === "http" ? "selected" : ""}>Website / API (HTTP & TLS)</option>
            <option value="docker" ${it.kind === "docker" ? "selected" : ""}>Docker containers</option>
            <option value="command" ${it.kind === "command" ? "selected" : ""}>Shell check command</option>
          </select></label>
          <label><span>When it fires</span><select id="tf-act">
            <option value="alert" ${it.action === "alert" ? "selected" : ""}>Alert only (zero tokens)</option>
            <option value="ask" ${it.action === "ask" ? "selected" : ""}>Ask Alfred (read-only)</option>
            <option value="both" ${it.action === "both" ? "selected" : ""}>Alert + Ask Alfred</option>
          </select></label>
        </div>
        <div id="tf-folder" class="mcp-two" hidden>
          <label><span>Folder path</span><input id="tf-path" dir="ltr" placeholder="~/Downloads" value="${esc(it.path || "")}"></label>
          <label><span>File pattern</span><input id="tf-pat" dir="ltr" placeholder="*.pdf" value="${esc(it.pattern || "*")}"></label>
        </div>
        <div id="tf-http" hidden>
          <label><span>URL</span><input id="tf-url" dir="ltr" type="url" placeholder="https://example.com/healthz" value="${esc(it.url || "")}"></label>
          <div class="mcp-two" style="margin-top:8px">
            <label><span>Expected HTTP status</span><input id="tf-status" type="number" min="100" max="599" value="${it.expect_status ?? 200}"></label>
            <label><span>Warn if TLS expires in (days)</span><input id="tf-tls" type="number" min="0" max="365" value="${it.tls_days ?? 0}"></label>
          </div>
          <label style="margin-top:8px"><span>Body must contain (optional)</span><input id="tf-contains" dir="ltr" placeholder="ok" value="${esc(it.contains || "")}"></label>
        </div>
        <div id="tf-docker" hidden>
          <label><span>Container filter (blank = all)</span><input id="tf-cont" dir="ltr" placeholder="postgres" value="${esc(it.container || "")}"></label>
        </div>
        <div id="tf-command" hidden>
          <label><span>Check command</span><input id="tf-cmd" dir="ltr" placeholder="df -h /" value="${esc(it.command || "")}"></label>
          <div class="mcp-two" style="margin-top:8px">
            <label><span>Trigger when</span><select id="tf-on">
              <option value="fail" ${it.on === "fail" ? "selected" : ""}>Non-zero exit code</option>
              <option value="output" ${it.on === "output" ? "selected" : ""}>Any output printed</option>
              <option value="match" ${it.on === "match" ? "selected" : ""}>Output matches regex</option>
            </select></label>
            <label><span>Regex (for match)</span><input id="tf-match" dir="ltr" placeholder="ERROR|FATAL" value="${esc(it.match || "")}"></label>
          </div>
        </div>
        <div class="mcp-two">
          <label><span>Check every (seconds)</span><input id="tf-int" type="number" min="10" max="86400" value="${it.interval ?? 60}"></label>
          <label><span>Cooldown (seconds)</span><input id="tf-cool" type="number" min="5" max="86400" value="${it.cooldown ?? 300}"></label>
        </div>
        <label id="tf-msg-wrap"><span>Alert message (optional; supports {event}, {file}, {url})</span>
          <input id="tf-msg" dir="auto" maxlength="500" placeholder="{name}: {event}" value="${esc(it.message || "")}"></label>
        <label id="tf-prompt-wrap"><span>Prompt for Alfred (supports {event}, {file}, {url}, {container}, {output})</span>
          <textarea id="tf-prompt" dir="auto" rows="3" maxlength="2000" placeholder="Investigate {event} and summarize what needs attention.">${esc(it.prompt || "")}</textarea></label>
        <p class="hint" id="tf-err" role="alert"></p>
        <div class="panel-actions">
          <button type="button" class="btn ghost" id="tf-back">Back</button>
          <button type="submit" class="btn solid" id="tf-save">${isNew ? "Add" : "Save"}</button>
        </div>
      </form>`);
    const sync = () => {
      const k = $("tf-kind").value, a = $("tf-act").value;
      for (const x of ["folder", "http", "docker", "command"]) $(`tf-${x}`).hidden = x !== k;
      $("tf-msg-wrap").hidden = a === "ask";
      $("tf-prompt-wrap").hidden = a === "alert";
    };
    sync();
    $("tf-kind").onchange = $("tf-act").onchange = sync;
    $("tf-back").onclick = () => automations();
    body.querySelectorAll("[data-tpreset]").forEach((b) => (b.onclick = () => {
      const p = view.presets.find((x) => x.id === b.dataset.tpreset); if (!p) return;
      $("tf-name").value = p.name; $("tf-kind").value = p.kind; $("tf-act").value = p.action;
      $("tf-int").value = p.interval ?? 60; $("tf-cool").value = p.cooldown ?? 300;
      if (p.path !== undefined) $("tf-path").value = p.path;
      if (p.pattern !== undefined) $("tf-pat").value = p.pattern;
      if (p.url !== undefined) $("tf-url").value = p.url;
      if (p.expect_status !== undefined) $("tf-status").value = p.expect_status;
      if (p.tls_days !== undefined) $("tf-tls").value = p.tls_days;
      if (p.container !== undefined) $("tf-cont").value = p.container;
      if (p.command !== undefined) $("tf-cmd").value = p.command;
      if (p.on !== undefined) $("tf-on").value = p.on;
      $("tf-msg").value = p.message || ""; $("tf-prompt").value = p.prompt || "";
      sync();
    }));
    $("tr-form").onsubmit = async (e) => {
      e.preventDefault();
      const k = $("tf-kind").value;
      const payload = {
        name: $("tf-name").value.trim(), kind: k, action: $("tf-act").value,
        interval: +$("tf-int").value || 60, cooldown: +$("tf-cool").value || 300,
        message: $("tf-msg").value.trim(), prompt: $("tf-prompt").value.trim(),
      };
      if (k === "folder") { payload.path = $("tf-path").value.trim(); payload.pattern = $("tf-pat").value.trim() || "*"; }
      if (k === "http") { payload.url = $("tf-url").value.trim(); payload.expect_status = +$("tf-status").value || 200; payload.tls_days = +$("tf-tls").value || 0; payload.contains = $("tf-contains").value.trim(); }
      if (k === "docker") { payload.container = $("tf-cont").value.trim(); }
      if (k === "command") { payload.command = $("tf-cmd").value.trim(); payload.on = $("tf-on").value; payload.match = $("tf-match").value.trim(); }
      $("tf-save").disabled = true; $("tf-err").textContent = "";
      const r2 = await api(isNew ? "/api/triggers" : `/api/triggers/${encodeURIComponent(t.id)}`, { method: isNew ? "POST" : "PUT", body: JSON.stringify(payload) }).catch(() => null);
      if (!r2 || !r2.ok) { $("tf-save").disabled = false; $("tf-err").className = "hint err"; $("tf-err").textContent = await detail(r2, "Couldn't save that automation."); return; }
      automations(isNew ? "Automation added." : "Saved.");
    };
  }
  function onTriggers() { if (trigOpen && !trigFormOpen && !drawer.hidden && $("drawer-title").textContent === "Automations") automations(); }

  // Calendar & Focus (core/alfredo/calendar_sync.py): ICS feeds, macOS Calendar.app, and Focus/DND timer.
  let calOpen = false;
  const evTime = (e) => {
    const s = new Date(e.start * 1000), end = new Date(e.end * 1000);
    const day = s.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
    if (e.all_day) return `${day} · All day`;
    const hm = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return `${day} · ${hm(s)}–${hm(end)}`;
  };
  async function calendar(msg = "", force = false) {
    const r = await api(`/api/calendar${force ? "?force=1" : ""}`).catch(() => null);
    if (!r || !r.ok) return fail("Calendar & Focus");
    const v = await r.json();
    calOpen = true;
    const foc = v.focus || {};
    const untilTxt = foc.until ? new Date(foc.until * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
    open("Calendar & Focus", `
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      <section class="mcp-card" style="padding-bottom:12px;border-bottom:1px solid var(--hair);margin-bottom:14px">
        <div class="mcp-head">
          <span class="what">Focus mode ${foc.active ? `<small class="pill task-waiting">On${untilTxt ? ` until ${esc(untilTxt)}` : ""}</small>` : `<small class="pill engine">Off</small>`}</span>
          <span class="how">${foc.active ? esc(foc.reason || "Quiet time") : "Let Alfred know when you're in deep work or a meeting."}</span>
        </div>
        <div class="mcp-chips">
          <button class="chip" type="button" data-focus="30">30 min</button>
          <button class="chip" type="button" data-focus="60">1 hour</button>
          <button class="chip" type="button" data-focus="120">2 hours</button>
          ${foc.manual ? `<button class="chip" type="button" data-focus="0">End Focus</button>` : ""}
        </div>
      </section>
      <h3>Upcoming (next 3 days) <button class="link" type="button" id="cal-refresh" style="margin-inline-start:8px;font-weight:400">Refresh</button></h3>
      ${v.events.length ? `<ul class="rows">${v.events.map((e) => `<li class="row">
        <span class="what" dir="auto">${esc(e.title)}</span>
        <span class="how">${esc(evTime(e))}${e.location ? ` · ${esc(e.location)}` : ""}${e.source ? ` · ${esc(e.source)}` : ""}</span>
      </li>`).join("")}</ul>` : `<p class="empty">No upcoming events. Add an .ics feed below${v.macos_available ? " or turn on macOS Calendar" : ""}.</p>`}
      <h3>Calendars</h3>
      ${v.macos_available ? `<label class="saver-row" style="margin-bottom:10px"><span><b>macOS Calendar app</b><small>Read events directly from Apple Calendar on this Mac.</small></span>
        <input type="checkbox" id="cal-mac" ${v.use_macos ? "checked" : ""}></label>` : ""}
      ${v.feeds.length ? `<ul class="rows">${v.feeds.map((f) => `<li class="row mcp-card">
        <div class="mcp-head"><span class="what" dir="auto">${esc(f.name)}</span>
          <span class="how" dir="ltr">${esc(f.url_masked)}</span></div>
        ${f.error ? `<p class="hint err">${esc(f.error)}</p>` : ""}
        <div class="mcp-acts"><button class="link danger" type="button" data-caldel="${esc(f.id)}">Remove</button></div>
      </li>`).join("")}</ul>` : ""}
      <form id="cal-add" class="mcp-form" style="margin-top:12px">
        <label><span>Add private iCal (.ics) feed</span>
          <input id="cal-name" dir="auto" maxlength="60" placeholder="Work (Google / iCloud / Nextcloud)" required></label>
        <input id="cal-url" dir="ltr" type="url" placeholder="https://calendar.google.com/calendar/ical/…/basic.ics" required>
        <p class="hint" id="cal-err" role="alert"></p>
        <div class="panel-actions"><button class="btn solid" type="submit" id="cal-save">Add calendar</button></div>
      </form>`);
    body.querySelectorAll("[data-focus]").forEach((b) => (b.onclick = async () => {
      const m = +b.dataset.focus;
      await api("/api/calendar/focus", { method: "POST", body: JSON.stringify(m ? { minutes: m, reason: "Focus mode" } : { clear: true }) });
      calendar(m ? `Focus on for ${m} minutes.` : "Focus turned off.");
    }));
    body.querySelector("#cal-refresh").onclick = () => calendar("Refreshed.", true);
    body.querySelector("#cal-mac")?.addEventListener("change", async (e) => {
      await api("/api/calendar/macos", { method: "POST", body: JSON.stringify({ enabled: e.target.checked }) });
      calendar(e.target.checked ? "macOS Calendar enabled." : "macOS Calendar disabled.");
    });
    body.querySelectorAll("[data-caldel]").forEach((b) => (b.onclick = async () => {
      await api(`/api/calendar/feeds/${encodeURIComponent(b.dataset.caldel)}/delete`, { method: "POST" });
      calendar("Calendar removed.");
    }));
    body.querySelector("#cal-add").onsubmit = async (e) => {
      e.preventDefault();
      $("cal-save").disabled = true; $("cal-err").textContent = "";
      const res = await api("/api/calendar/feeds", { method: "POST", body: JSON.stringify({ name: $("cal-name").value.trim(), url: $("cal-url").value.trim() }) }).catch(() => null);
      if (!res || !res.ok) { $("cal-save").disabled = false; $("cal-err").className = "hint err"; $("cal-err").textContent = await detail(res, "Couldn't add that feed."); return; }
      calendar("Calendar added.");
    };
  }
  function onFocus() { if (calOpen && !drawer.hidden && $("drawer-title").textContent === "Calendar & Focus") calendar(); }

  // First run on a new computer: pick a brain, connect the phone, a short tour. Shown once (app.js decides when),
  // and again from the menu: Setup guide.
  const WELCOME = "alfred-welcome";
  function welcome(step = "brain", msg = "") {
    localStorage.setItem(WELCOME, step);
    accountsOpen = false;
    const dots = ["brain", "phone", "tour"].map((s) => `<i class="${s === step ? "on" : ""}"></i>`).join("");
    const nav = (back, next, label = "Next") => `<div class="panel-actions">
        ${back ? `<button class="btn ghost" type="button" data-wstep="${back}">Back</button>` : `<button class="btn ghost" type="button" data-wdone>Skip</button>`}
        <button class="btn solid" type="button" ${next === "done" ? "data-wdone" : `data-wstep="${next}"`}>${label}</button></div>`;
    if (step === "brain") {
      open("Welcome to Alfred", `<div class="wdots">${dots}</div>
        <p class="hint">First, Alfred's brain: what does the thinking. Pick one; you can add others and switch any time from <b>Accounts and usage</b>.</p>
        ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
        <ul class="choices">
          <li><button class="row-btn" type="button" data-wpick="free"><span class="what">Alfred's brain <small>(included)</small></span>
            <span class="how">A model we host, with a daily allowance. Paste the key from your page on the Alfred site.</span></button></li>
          <li><button class="row-btn" type="button" data-wpick="claude"><span class="what">My Claude account</span>
            <span class="how">Sign in with Claude (Pro or Max). The strongest at work on your computer.</span></button></li>
          <li><button class="row-btn" type="button" data-wpick="codex"><span class="what">My ChatGPT account (Codex)</span>
            <span class="how">Sign in with ChatGPT. Needs Codex installed on this computer.</span></button></li>
          <li><button class="row-btn" type="button" data-wpick="key"><span class="what">My own API key</span>
            <span class="how">Anthropic, OpenAI, DeepSeek, OpenRouter or another. You pay the service for what you use.</span></button></li>
        </ul>${nav("", "phone")}`);
    } else if (step === "phone") {
      open("Welcome to Alfred", `<div class="wdots">${dots}</div>
        <p class="hint">Now your phone, so you can talk to Alfred from anywhere in the house or office.</p>
        <div id="wqr" class="wqr"><p class="hint">Making a code…</p></div>${nav("brain", "tour")}`);
      api("/api/pair/code", { method: "POST" }).then((r) => r.ok && r.json()).then((j) => {
        const box = $("wqr"); if (!box) return;
        if (!j) { box.innerHTML = `<p class="hint">Couldn't make a pairing code. Use <b>Pair a phone</b> in the menu later.</p>`; return; }
        box.innerHTML = `${j.qr ? `<div class="qr" aria-hidden="true">${j.qr}</div>` : ""}
          ${j.relay_url ? `<p class="hint"><b>Any phone:</b> point the camera at the code. It opens Alfred and pairs, at home or away.<br>
          <b>Alfred for Android:</b> or enter this address and code in the app.</p>` : `<p class="hint"><b>iPhone or any phone:</b> point the camera at the code, open the page and follow it.<br>
          <b>Alfred for Android:</b> enter this address and code in the app.</p>`}
          <p class="pair-addr" dir="ltr">${esc(j.relay_url || j.addresses.join("  or  "))}</p><p class="pair-code" dir="ltr">${esc(j.code)}</p>
          <p class="hint">The code works once, for 5 minutes. No phone now? Skip this; it's in the menu: <b>Pair a phone</b>.</p>`;
      });
    } else {
      open("Welcome to Alfred", `<div class="wdots">${dots}</div>
        <ul class="tour">
          <li><b>Talk or type.</b> Hold the drop to speak, or type below. Ask for anything on this computer: "check the cluster", "make a PDF of this week's commits", "remind me at 5".</li>
          <li><b>You stay in charge.</b> Before Alfred changes anything, it asks you, here or on your phone. Set how careful it is in the menu: <b>Access</b>.</li>
          <li><b>More in the menu.</b> <b>Skills</b> (what it does well), <b>Reminders</b>, <b>Projects</b>, and <b>Accounts and usage</b> to see your allowance.</li>
        </ul>${nav("phone", "done", "Start")}`);
    }
    body.querySelectorAll("[data-wstep]").forEach((b) => (b.onclick = () => welcome(b.dataset.wstep)));
    body.querySelectorAll("[data-wdone]").forEach((b) => (b.onclick = () => { localStorage.setItem(WELCOME, "done"); close(); }));
    body.querySelectorAll("[data-wpick]").forEach((b) => (b.onclick = () => {
      const k = b.dataset.wpick;
      if (k === "free") freeKey(); else if (k === "key") addAccount("", "", "key"); else addAccount("", "", k);
    }));
  }
  const inWelcome = () => { const s = localStorage.getItem(WELCOME); return s && s !== "done"; };

  // Reach from anywhere (the relay, core/alfredo/relay.py): what each state means, in plain words.
  const RELAY_SAYS = {
    off: "Off. Your phone reaches Alfred only on the same network or the VPN.",
    needs_key: "Needs your Alfred account key, the one from alfred.vayudev.ir.",
    connecting: "Connecting to alfred.vayudev.ir…",
    on: "On. Your phone reaches this computer from anywhere at this address:",
    plan: "Your Alfred plan doesn't include this. It's part of Pro.",
    key: "alfred.vayudev.ir didn't accept your key. Check it in Accounts and usage.",
    limit: "You have the most computers your plan allows. Forget one at alfred.vayudev.ir/account.",
    forgotten: "Getting a new address…",
    error: "Can't reach alfred.vayudev.ir right now. Trying again.",
  };
  function relayCard(rl) {
    if (!rl) return "";
    const on = rl.enabled;
    return `<section class="relay"><h3>Reach from anywhere</h3>
      <p class="hint">${esc(RELAY_SAYS[rl.state] || RELAY_SAYS.error)}</p>
      ${rl.state === "on" && rl.url ? `<p class="pair-addr" dir="ltr"><a href="${esc(rl.url)}" target="_blank" rel="noopener">${esc(rl.url)}</a></p>
        ${isDesktop ? `<p class="hint">Use <b>Pair a phone</b> and scan the code: it pairs through this address.</p>` : ""}` : ""}
      ${rl.state === "error" && rl.error ? `<p class="hint" dir="ltr"><small>${esc(rl.error)}</small></p>` : ""}
      ${isDesktop ? `<p>${rl.state === "needs_key" ? `<button class="btn" type="button" data-relaykey>Add your key</button> ` : ""}
        <button class="btn${on ? "" : " solid"}" type="button" data-relay="${on ? "0" : "1"}">${on ? "Turn off" : "Turn on"}</button>
        ${rl.state === "on" ? `<button class="btn" type="button" data-relaypair>Pair a phone</button>` : ""}</p>
      <p class="hint"><small>Your phone still needs to be paired with this computer. alfred.vayudev.ir only passes the traffic along.</small></p>` : ""}
    </section>`;
  }
  async function devices(poll = 0) {
    const [r, rr] = await Promise.all([api("/api/devices"), api("/api/relay").catch(() => null)]);
    if (!r.ok) return fail("Devices");
    const { me, devices: list } = await r.json();
    const rl = rr && rr.ok ? await rr.json() : null;
    open("Devices", `${relayCard(rl)}<p class="hint">Everything that can talk to Alfred.${isDesktop ? " Remove a phone you lost or gave away; it's locked out at once." : ""}</p><ul class="rows">${list.map((d) => `
      <li class="row">
        <span class="what">${esc(d.name)}${d.id === me ? " <small>(this one)</small>" : ""}</span>
        <span class="how">${d.kind === "desktop" ? "This computer" : "Phone"}, paired ${esc(ago(d.paired))}, last seen ${esc(ago(d.seen))}</span>
        ${isDesktop && d.kind !== "desktop" ? `<button class="link danger" data-revoke="${esc(d.id)}" type="button">Remove</button>` : ""}
      </li>`).join("")}</ul>`);
    body.querySelectorAll("[data-revoke]").forEach((b) => (b.onclick = async () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again to remove"; return; }
      await api(`/api/devices/${b.dataset.revoke}/revoke`, { method: "POST" });
      devices();
    }));
    body.querySelectorAll("[data-relay]").forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      await api("/api/relay", { method: "POST", body: JSON.stringify({ enabled: b.dataset.relay === "1" }) });
      devices(10);
    }));
    body.querySelector("[data-relaykey]")?.addEventListener("click", () => freeKey());
    body.querySelector("[data-relaypair]")?.addEventListener("click", () => { close(); document.querySelector('[data-act="pair"]')?.click(); });
    // just turned on: watch it connect (a few seconds), as long as the panel is still open
    if (poll > 0 && rl && rl.enabled && ["connecting", "needs_key", "error", "forgotten"].includes(rl.state)) {
      setTimeout(() => { if (body.querySelector(".relay")) devices(poll - 1); }, 1500);
    }
  }

  // Claude and Codex accounts: a usage dashboard. One card per account, a bar per limit, one tap to switch.
  const until = (iso) => {
    if (!iso) return "";
    const m = Math.round((new Date(iso) - Date.now()) / 60000);
    if (m <= 0) return "resets now";
    const d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60), mm = m % 60;
    return "resets in " + (d ? `${d} d ${h} h` : h ? `${h} h ${mm} min` : `${mm} min`);
  };
  const level = (pct) => (pct >= 90 ? "crit" : pct >= 75 ? "warn" : "ok");
  function meter(m) {
    const pct = Math.max(0, Math.min(100, m.pct));
    return `<div class="meter ${level(m.pct)}">
        <div class="meter-head"><span>${esc(m.label)}</span><b>${Math.round(m.pct)}%</b></div>
        <div class="meter-bar" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(pct)}" aria-label="${esc(m.label)}"><i style="width:${pct}%"></i></div>
        <div class="meter-foot">${esc(until(m.resets_at))}</div>
      </div>`;
  }
  function card(a) {
    const u = a.usage || {};
    const who = [a.email, a.plan && a.plan[0].toUpperCase() + a.plan.slice(1)].filter(Boolean).join(" · ");
    const body = u.ok || u.stale
      ? `<div class="meters">${(u.meters || []).map(meter).join("")}</div>
         ${u.extra ? `<p class="hint">Extra usage: ${u.extra.used ?? 0} of ${u.extra.limit ?? "?"} ${esc(u.extra.currency)} (${Math.round(u.extra.pct)}%)</p>` : ""}
         ${u.stale ? `<p class="hint">Last known numbers. ${esc(u.why)}</p>` : ""}`
      : `<p class="hint">${esc(u.why || "Checking…")}</p>`;
    const reSign = a.kind === "token" ? `<button class="link" data-resign="${esc(a.name)}" type="button">Sign in again for usage</button>`
      : a.kind === "hub" ? `<button class="link" data-freekey type="button">${a.has_key ? "Change key" : "Paste your key"}</button>` : "";
    const brainBox = a.kind === "hub" ? "" : `<div class="acct-brain" data-acct-brain="${esc(a.name)}">
          <div class="acct-brain-controls">
            <select class="acct-model-sel" data-acct-model="${esc(a.name)}" aria-label="Model for ${esc(a.label)}">
              <option value="${esc(a.model || "")}">${esc(a.model || "Default model")} (loading…)</option>
            </select>
            <select class="acct-effort-sel" data-acct-effort="${esc(a.name)}" aria-label="Effort for ${esc(a.label)}">
              <option value="${esc(a.effort || "")}">${esc(a.effort ? (EFFORT[a.effort] || a.effort) : "Default effort")}</option>
            </select>
            <span class="acct-brain-status" data-acct-bstatus="${esc(a.name)}"></span>
          </div>
          <button class="link" data-brain="${esc(a.name)}" type="button">More</button>
        </div>`;
    return `<li class="acct ${a.active ? "in-use" : ""}">
        <div class="acct-head">
          <div><span class="what">${esc(a.label)}</span> <small class="pill engine ${a.engine === "codex" || a.engine === "antigravity" ? "codex" : a.engine === "api" ? "free" : ""}">${a.kind === "hub" ? "Free" : a.kind === "gapcode-default" ? "GapCode" : ENGINE[a.engine] || (a.kind === "apikey" ? "Claude API" : "Claude")}</small>${a.active ? ` <small class="pill">in use</small>` : ""}
            ${who ? `<div class="how" dir="ltr">${esc(who)}</div>` : ""}</div>
          <div class="acct-actions">
            ${a.active ? "" : `<button class="link" data-use="${esc(a.name)}" type="button">Use this</button>`}
            ${reSign}
            ${isDesktop && !a.active && a.name !== "default" && a.kind !== "codex-default" && a.kind !== "gapcode-default" && a.kind !== "hub" ? `<button class="link danger" data-remove="${esc(a.name)}" type="button">Remove</button>` : ""}
          </div>
        </div>
        ${brainBox}
        ${a.kind === "gapcode-default" ? gapBox : ""}
        ${body}
      </li>`;
  }
  // Open in GapCode: the person's own session in a terminal window on the computer, with every model GapCode has.
  const gapBox = `<div class="acct-brain acct-gap" data-gap hidden>
          <div class="acct-brain-controls">
            <select class="acct-model-sel" id="gap-project" aria-label="Project to open in GapCode"></select>
            <select class="acct-model-sel" id="gap-model" aria-label="Model to open GapCode with"></select>
          </div>
          <button class="link" id="gap-open" type="button">Open in GapCode</button>
          <small id="gap-status" role="status">Opens GapCode itself in a terminal on the computer, for you to use. GPT and Claude work there.</small>
        </div>`;
  async function bindGap() {
    const box = body.querySelector("[data-gap]");
    if (!box) return;
    const r = await api("/api/gapcode").catch(() => null);
    if (!r || !r.ok || !box.isConnected) return;
    const got = await r.json();
    const P = $("gap-project"), M = $("gap-model"), say = $("gap-status"), go = $("gap-open");
    const opt = (v, t) => `<option value="${esc(v)}">${esc(t)}</option>`;
    P.innerHTML = opt("", "All projects") + got.projects.map((n) => opt(n, n)).join("");
    M.innerHTML = opt("", "GapCode's default") + got.models.map((m) => opt(m.id, m.label)).join("");
    const keep = (sel, key) => {
      const was = localStorage.getItem(key);
      if (was && [...sel.options].some((o) => o.value === was)) sel.value = was;
      sel.onchange = () => localStorage.setItem(key, sel.value);
    };
    keep(P, "alfred.gap.project"); keep(M, "alfred.gap.model");
    box.hidden = false;
    go.onclick = async () => {
      go.disabled = true; say.textContent = "Opening…";
      const res = await api("/api/gapcode/open", { method: "POST", body: JSON.stringify({ project: P.value, model: M.value }) }).catch(() => null);
      go.disabled = false;
      say.textContent = res && res.ok ? "GapCode is open in a terminal on the computer." : res ? await detail(res, "Couldn't open it.") : "Couldn't reach the computer.";
    };
  }
  const ENGINE = { codex: "Codex", antigravity: "Antigravity", api: "API" };
  const EFFORT = { low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max", ultra: "Ultra", persistent: "Persistent", minimal: "Minimal", none: "None" };
  const brainLine = (a) => `Model: ${a.model || "default"} · Effort: ${a.effort ? EFFORT[a.effort] || a.effort : "default"}`;
  let accountsOpen = false, lastView = null;
  const brainCache = new Map(); // account name -> /api/accounts/brain payload

  function bindInlineBrain(name, info) {
    const mSel = body.querySelector(`[data-acct-model="${CSS.escape(name)}"]`);
    const eSel = body.querySelector(`[data-acct-effort="${CSS.escape(name)}"]`);
    const stEl = body.querySelector(`[data-acct-bstatus="${CSS.escape(name)}"]`);
    if (!mSel || !eSel) return;
    const models = info.models || [];
    const curModel = info.model || "";
    const curEffort = info.effort || "";

    const renderModels = () => {
      const opts = [];
      const hasCur = models.some((m) => m.id === curModel);
      if (curModel && !hasCur) opts.push(`<option value="${esc(curModel)}" selected>${esc(curModel)}</option>`);
      for (const m of models) {
        const lbl = m.id ? `${m.label} (${m.id})` : (m.label || "Default");
        opts.push(`<option value="${esc(m.id)}"${m.id === curModel ? " selected" : ""}>${esc(lbl)}</option>`);
      }
      if (!opts.length) opts.push(`<option value="${esc(curModel)}" selected>${esc(curModel || "Default")}</option>`);
      mSel.innerHTML = opts.join("");
    };

    const renderEfforts = (selModel, selEffort) => {
      const found = models.find((m) => m.id === selModel);
      const effs = found ? (found.efforts || []) : (models.length ? [] : ["low", "medium", "high"]);
      if (!effs.length) {
        eSel.hidden = true;
        eSel.innerHTML = `<option value="">Default</option>`;
        return;
      }
      eSel.hidden = false;
      const validEffort = effs.includes(selEffort) ? selEffort : "";
      eSel.innerHTML = ["", ...effs].map((e) =>
        `<option value="${esc(e)}"${e === validEffort ? " selected" : ""}>${e ? esc(EFFORT[e] || e) : "Default effort"}</option>`
      ).join("");
    };

    renderModels();
    renderEfforts(curModel, curEffort);

    const saveInline = async () => {
      const nextModel = mSel.value;
      const nextEffort = eSel.hidden ? "" : eSel.value;
      mSel.disabled = true; eSel.disabled = true;
      if (stEl) stEl.textContent = "Saving…";
      const res = await api("/api/accounts/brain", {
        method: "POST",
        body: JSON.stringify({ name, model: nextModel, effort: nextEffort }),
      }).catch(() => null);
      mSel.disabled = false; eSel.disabled = false;
      if (!res || !res.ok) {
        if (stEl) stEl.textContent = res ? await detail(res, "Error") : "Offline";
        return;
      }
      const got = await res.json();
      const updated = { ...info, model: got.model, effort: got.effort };
      brainCache.set(name, updated);
      if (brainView && brainView.name === name) brainView = updated;
      const acctObj = (lastView?.accounts || []).find((x) => x.name === name);
      if (acctObj) { acctObj.model = got.model; acctObj.effort = got.effort; }
      if (stEl) { stEl.textContent = "Saved"; setTimeout(() => { if (stEl.textContent === "Saved") stEl.textContent = ""; }, 2000); }
    };

    mSel.onchange = () => {
      renderEfforts(mSel.value, eSel.hidden ? "" : eSel.value);
      saveInline();
    };
    eSel.onchange = () => saveInline();
  }

  function hydrateInlineBrains(view, force = false) {
    for (const a of view.accounts || []) {
      if (a.kind === "hub") continue;
      const cached = brainCache.get(a.name);
      if (cached && !force) {
        bindInlineBrain(a.name, { ...cached, model: a.model || "", effort: a.effort || "" });
        continue;
      }
      api(`/api/accounts/brain?name=${encodeURIComponent(a.name)}${force ? "&force=1" : ""}`)
        .then((r) => (r && r.ok ? r.json() : null))
        .then((info) => {
          if (!info || !accountsOpen) return;
          brainCache.set(a.name, info);
          bindInlineBrain(a.name, info);
        })
        .catch(() => {});
    }
  }

  function drawAccounts(view, msg = "", forceBrains = false) {
    lastView = view;
    open("Accounts and usage", `
      <p class="hint">Alfred runs on one of these: its free brain (included, with a daily allowance), your own Claude, Codex (ChatGPT) or Antigravity (Google) account, or your own API key (pay as you go). Switch accounts or pick any model and effort right here; the conversation carries on.</p>
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      <ul class="accts">${view.accounts.map(card).join("")}</ul>
      <div class="panel-actions"><button class="btn ghost" id="acc-refresh" type="button">Refresh</button><button class="btn solid" id="acc-add" type="button">Add an account</button>
      ${inWelcome() ? `<button class="btn solid" id="acc-welcome" type="button">Continue setup</button>` : ""}</div>`);
    accountsOpen = true;
    hydrateInlineBrains(view, forceBrains);
    bindGap();
    if ($("acc-welcome")) $("acc-welcome").onclick = () => welcome("phone");
    $("acc-add").onclick = () => addAccount();
    $("acc-refresh").onclick = () => accounts("", true);
    body.querySelectorAll("[data-use]").forEach((b) => (b.onclick = async () => {
      b.disabled = true; b.textContent = "Switching…";
      const res = await api("/api/accounts/active", { method: "POST", body: JSON.stringify({ name: b.dataset.use }) });
      accounts(res.ok ? "" : await detail(res, "Couldn't switch."));
    }));
    body.querySelectorAll("[data-resign]").forEach((b) => (b.onclick = () => addAccount("", b.dataset.resign)));
    body.querySelectorAll("[data-freekey]").forEach((b) => (b.onclick = () => freeKey()));
    body.querySelectorAll("[data-brain]").forEach((b) => (b.onclick = () => brain(b.dataset.brain)));
    body.querySelectorAll("[data-remove]").forEach((b) => (b.onclick = async () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again to remove"; return; }
      const res = await api("/api/accounts/remove", { method: "POST", body: JSON.stringify({ name: b.dataset.remove }) });
      accounts(res.ok ? "" : await detail(res, "Couldn't remove it."));
    }));
  }
  // Model and effort for one account (the active one from the menu). Each brain says what it has (/api/accounts/brain).
  let brainView = null;
  async function brain(name = "", msg = "", force = false) {
    accountsOpen = false;
    if (!lastView) { const r = await api("/api/accounts").catch(() => null); if (r && r.ok) lastView = await r.json(); }
    const acct = (lastView?.accounts || []).find((a) => a.name === (name || lastView?.active));
    const title = acct ? acct.label : "this account";
    if (!brainView || brainView.name !== name || force) {
      open("Model and effort", `<p class="hint">Asking ${esc(title)} which models it has…</p>`);
      const r = await api(`/api/accounts/brain?name=${encodeURIComponent(name)}${force ? "&force=1" : ""}`).catch(() => null);
      if (!r || !r.ok) return fail("Model and effort");
      brainView = await r.json();
      if (!name) name = brainView.name;
    }
    const v = brainView;
    const label = (lastView?.accounts || []).find((a) => a.name === v.name)?.label || v.name;
    if (!v.can_choose) {
      return open("Model and effort", `<p class="hint">${esc(v.why)}</p>
        <div class="panel-actions"><button class="btn ghost" id="brain-back" type="button">Back</button></div>`), ($("brain-back").onclick = () => accounts());
    }
    let pick = { model: v.model, effort: v.effort };
    const known = v.models.some((m) => m.id === pick.model);
    const draw = () => {
      const m = v.models.find((x) => x.id === pick.model);
      const efforts = m ? m.efforts : v.models.length ? [] : ["low", "medium", "high", "xhigh", "max"];
      if (pick.effort && efforts.length && !efforts.includes(pick.effort)) pick.effort = "";
      const row = (x) => `<li><button class="row-btn" type="button" role="radio" aria-checked="${x.id === pick.model}" data-pick="${esc(x.id)}">
          <span class="what">${esc(x.label)}${x.id ? ` <small dir="ltr">${esc(x.id)}</small>` : ""}</span>${x.note ? `<span class="how">${esc(x.note)}</span>` : ""}</button></li>`;
      const main = v.models.filter((x) => !x.more), more = v.models.filter((x) => x.more);
      $("brain-models").innerHTML = `<ul class="rows brain-list" role="radiogroup" aria-label="Model">${main.map(row).join("")}</ul>
        ${more.length ? `<details class="brain-more" ${more.some((x) => x.id === pick.model) ? "open" : ""}><summary>Older models</summary><ul class="rows brain-list" role="radiogroup">${more.map(row).join("")}</ul></details>` : ""}`;
      $("brain-efforts").innerHTML = efforts.length || !v.models.length
        ? `<h3>Effort</h3><div class="effort-seg" role="radiogroup" aria-label="Effort">${["", ...efforts].map((e) => `<button type="button" role="radio" aria-checked="${e === pick.effort}" data-effort="${e}">${e ? esc(EFFORT[e] || e) : "Default"}</button>`).join("")}</div>
           <p class="hint">${m && m.default_effort ? `Default for this model: ${esc(EFFORT[m.default_effort] || m.default_effort)}. ` : ""}More effort thinks longer and uses more of the allowance.</p>`
        : `<p class="hint">This model has no effort setting.</p>`;
      $("brain-models").querySelectorAll("[data-pick]").forEach((b) => (b.onclick = () => { pick.model = b.dataset.pick; $("brain-custom").value = ""; draw(); }));
      $("brain-efforts").querySelectorAll("[data-effort]").forEach((b) => (b.onclick = () => { pick.effort = b.dataset.effort; draw(); }));
    };
    open("Model and effort", `
      <p class="hint">For <b>${esc(label)}</b> (${esc(ENGINE[v.engine] || "Claude")}). It takes effect from the next message; the conversation carries on.</p>
      ${msg || v.why ? `<p class="hint" role="status">${esc(msg || v.why)}</p>` : ""}
      <div id="brain-models"></div>
      <div id="brain-efforts"></div>
      <label class="field">Or type a model <input id="brain-custom" dir="ltr" autocomplete="off" spellcheck="false" placeholder="model id" value="${known ? "" : esc(pick.model)}"></label>
      <div class="panel-actions sticky-actions"><button class="btn ghost" id="brain-back" type="button">Back</button><button class="btn ghost" id="brain-refresh" type="button">Refresh</button><button class="btn solid" id="brain-save" type="button">Save</button></div>`);
    draw();
    $("brain-custom").oninput = (e) => { if (e.target.value.trim()) { pick.model = e.target.value.trim(); draw(); } };
    $("brain-back").onclick = () => accounts();
    $("brain-refresh").onclick = () => brain(v.name, "", true);
    $("brain-save").onclick = async () => {
      const btn = $("brain-save"); btn.disabled = true; btn.textContent = "Saving…";
      const res = await api("/api/accounts/brain", { method: "POST", body: JSON.stringify({ name: v.name, model: pick.model, effort: pick.effort }) }).catch(() => null);
      if (!res || !res.ok) { btn.disabled = false; btn.textContent = "Save"; const why = res ? await detail(res, "Couldn't save it.") : "Couldn't reach the computer.";
        const st = body.querySelector('[role="status"]'); if (st) st.textContent = why; else $("brain-models").insertAdjacentHTML("beforebegin", `<p class="hint" role="status">${esc(why)}</p>`); return; }
      const got = await res.json();
      brainView = { ...v, model: got.model, effort: got.effort };
      brainCache.set(v.name, brainView);
      const mm = v.models.find((x) => x.id === got.model);
      accounts(`${label}: ${mm ? mm.label : got.model || "default model"}, ${got.effort ? (EFFORT[got.effort] || got.effort).toLowerCase() : "default"} effort.`, true);
    };
  }
  // The free brain opens with the person's key from the download site (the same one that fetches updates).
  function freeKey(msg = "") {
    accountsOpen = false;
    open("Alfred's free brain", `
      <p class="hint">Alfred's free brain runs on a model we host, with a daily allowance. It opens with your personal key:
        sign in on the Alfred download site, copy the key under <b>Your key</b>, and paste it here. The same key fetches Alfred's updates.</p>
      ${msg ? `<p class="hint" role="alert">${esc(msg)}</p>` : ""}
      <input id="free-key" dir="ltr" placeholder="ak_..." aria-label="Your key" autocomplete="off" spellcheck="false">
      <div class="panel-actions"><button class="btn ghost" id="free-back" type="button">Back</button><button class="btn solid" id="free-save" type="button">Save</button></div>`);
    const k = $("free-key"); k.focus();
    $("free-back").onclick = () => accounts();
    const save = async () => {
      if (!k.value.trim()) return k.focus();
      $("free-save").disabled = true; $("free-save").textContent = "Saving…";
      const res = await api("/api/update/key", { method: "POST", body: JSON.stringify({ key: k.value.trim() }) });
      if (!res.ok) return freeKey(await detail(res, "Couldn't save that key."));
      accounts("Saved. The free brain is ready.", true);
    };
    $("free-save").onclick = save;
    k.onkeydown = (e) => { if (e.key === "Enter") save(); };
  }
  async function accounts(msg = "", force = false) {
    if (lastView && !force) drawAccounts(lastView, msg); // show at once, then fresh numbers
    else open("Accounts and usage", `<p class="hint">Checking every account's usage…</p>`);
    const r = await api("/api/usage" + (force ? "?force=1" : "")).catch(() => null);
    if (!r || !r.ok) return fail("Accounts and usage");
    drawAccounts(await r.json(), msg, force);
  }
  // Live: the core pushes fresh usage every few minutes.
  function onUsage(view) {
    lastView = view;
    if (accountsOpen && !drawer.hidden && $("acc-add")) drawAccounts(view);
  }
  // Adding an account: name it, sign in on claude.ai with the link, paste the code back.
  let loginPoll = 0;
  const detail = async (res, fallback) => (await res.json().catch(() => ({}))).detail || fallback;
  let addEngine = "claude";
  function addAccount(msg = "", preset = "", engine = addEngine) {
    clearInterval(loginPoll); accountsOpen = false; addEngine = engine;
    if (engine === "key") return addKey(msg, preset);
    const codexOk = !lastView || lastView.codex_installed !== false;
    open("Add an account", `
      <div class="seg" role="radiogroup" aria-label="Which kind of account">
        <button type="button" role="radio" data-engine="claude" aria-checked="${engine === "claude"}">Claude</button>
        <button type="button" role="radio" data-engine="codex" aria-checked="${engine === "codex"}">Codex (ChatGPT)</button>
        <button type="button" role="radio" data-engine="key" aria-checked="false">Your own API key</button>
      </div>
      <p class="hint">${engine === "codex"
        ? (codexOk ? "Sign in with the ChatGPT account whose Codex Alfred should use." : "Codex isn't installed on this computer yet. Install it first (npm i -g @openai/codex), then add the account.")
        : "Sign in with the Claude account Alfred should use."} Give it a name you'll recognise, like "personal" or "work".</p>
      ${msg ? `<p class="hint" role="alert">${esc(msg)}</p>` : ""}
      <input id="acc-name" dir="ltr" maxlength="40" placeholder="Name" aria-label="Account name" autocomplete="off" value="${esc(preset)}">
      <div class="panel-actions"><button class="btn ghost" id="acc-back" type="button">Back</button><button class="btn solid" id="acc-go" type="button">Continue</button></div>`);
    const name = $("acc-name"); name.focus();
    body.querySelectorAll("[data-engine]").forEach((b) => (b.onclick = () => addAccount("", name.value, b.dataset.engine)));
    $("acc-back").onclick = () => accounts();
    const go = async () => {
      if (!name.value.trim()) return name.focus();
      $("acc-go").disabled = true; $("acc-go").textContent = "Getting the sign-in link…";
      const res = await api("/api/accounts/login", { method: "POST", body: JSON.stringify({ name: name.value.trim(), engine }) });
      if (!res.ok) return addAccount(await detail(res, "Couldn't start the sign-in."), name.value, engine);
      const st = await res.json();
      if (st.state !== "waiting") return addAccount(st.error || "Couldn't start the sign-in.", name.value, engine);
      st.engine === "codex" ? signInCodex(st) : signIn(st);
    };
    $("acc-go").onclick = go;
    name.onkeydown = (e) => { if (e.key === "Enter") go(); };
  }
  // Your own API key: pay as you go, billed by the service. Checked with the service before it's saved.
  const PROVIDERS = [["anthropic", "Anthropic (Claude)", "sk-ant-api..."], ["openai", "OpenAI", "sk-..."],
    ["deepseek", "DeepSeek", "sk-..."], ["openrouter", "OpenRouter", "sk-or-..."], ["custom", "Other (OpenAI-compatible)", "key"]];
  let keyForm = { provider: "anthropic", name: "", url: "" };
  function addKey(msg = "", preset = "") {
    const f = keyForm; if (preset) f.name = preset;
    const ph = PROVIDERS.find((p) => p[0] === f.provider)[2];
    open("Add an account", `
      <div class="seg" role="radiogroup" aria-label="Which kind of account">
        <button type="button" role="radio" data-engine="claude" aria-checked="false">Claude</button>
        <button type="button" role="radio" data-engine="codex" aria-checked="false">Codex (ChatGPT)</button>
        <button type="button" role="radio" data-engine="key" aria-checked="true">Your own API key</button>
      </div>
      <p class="hint">Pay as you go: the service bills you for what Alfred uses. Anthropic runs Alfred on Claude with all its tools;
        the others run it the way the free brain runs. The key stays on this computer.</p>
      ${msg ? `<p class="hint" role="alert">${esc(msg)}</p>` : ""}
      <label class="field">Service <select id="key-prov">${PROVIDERS.map((p) => `<option value="${p[0]}" ${p[0] === f.provider ? "selected" : ""}>${esc(p[1])}</option>`).join("")}</select></label>
      <input id="key-name" dir="ltr" maxlength="40" placeholder="Name, like work-api" aria-label="Account name" autocomplete="off" value="${esc(f.name)}">
      ${f.provider === "custom" ? `<input id="key-url" dir="ltr" placeholder="https://api.example.com/v1" aria-label="Address" autocomplete="off" value="${esc(f.url)}">` : ""}
      <input id="key-key" dir="ltr" type="password" placeholder="${esc(ph)}" aria-label="API key" autocomplete="off" spellcheck="false">
      <div id="key-models"></div>
      <div class="panel-actions"><button class="btn ghost" id="acc-back" type="button">Back</button><button class="btn solid" id="key-go" type="button">Check key</button></div>`);
    const keep = () => { f.name = $("key-name").value; if ($("key-url")) f.url = $("key-url").value; };
    body.querySelectorAll("[data-engine]").forEach((b) => (b.onclick = () => { keep(); addAccount("", $("key-name").value, b.dataset.engine); }));
    $("key-prov").onchange = (e) => { keep(); f.provider = e.target.value; addKey(); };
    $("acc-back").onclick = () => accounts();
    $("key-name").focus();
    let checked = null;
    const payload = () => ({ provider: f.provider, name: $("key-name").value.trim(), key: $("key-key").value.trim(),
      url: $("key-url") ? $("key-url").value.trim() : "", model: $("key-model") ? $("key-model").value : "" });
    $("key-go").onclick = async () => {
      const b = $("key-go"), d = payload();
      if (!d.name) return $("key-name").focus();
      if (!d.key) return $("key-key").focus();
      b.disabled = true;
      if (!checked && f.provider !== "anthropic") {
        b.textContent = "Checking…";
        const res = await api("/api/accounts/key/check", { method: "POST", body: JSON.stringify(d) });
        if (!res.ok) { keep(); return addKey(await detail(res, "Couldn't check the key.")); }
        checked = await res.json();
        const models = checked.models.length ? checked.models : [checked.suggested].filter(Boolean);
        $("key-models").innerHTML = models.length
          ? `<label class="field">Model <select id="key-model">${models.map((m) => `<option ${m === checked.suggested ? "selected" : ""}>${esc(m)}</option>`).join("")}</select></label>`
          : `<input id="key-model" dir="ltr" placeholder="Model name" aria-label="Model">`;
        b.disabled = false; b.textContent = "Save"; return;
      }
      b.textContent = "Saving…";
      const res = await api("/api/accounts/key", { method: "POST", body: JSON.stringify(payload()) });
      if (!res.ok) { keep(); return addKey(await detail(res, "Couldn't save the key.")); }
      keyForm = { provider: "anthropic", name: "", url: "" };
      accounts(`Added ${d.name}. Tap "Use this" to switch to it.`, true);
    };
  }
  function signIn(st, msg = "") {
    accountsOpen = false;
    open("Add an account", `
      <ol class="steps">
        <li>Open the sign-in page and sign in with the Claude account you want as <b>${esc(st.name)}</b>.<br>
          <a class="btn solid" href="${esc(st.url)}" target="_blank" rel="noopener">Open sign-in page</a>
          <button class="link" id="acc-copy" type="button">Copy link</button></li>
        <li>Claude shows a code. Copy it and paste it here.</li>
      </ol>
      ${msg ? `<p class="hint" role="alert">${esc(msg)}</p>` : ""}
      <input id="acc-code" dir="ltr" placeholder="Paste the code" aria-label="Code from the sign-in page" autocomplete="off" spellcheck="false">
      <div class="panel-actions"><button class="btn ghost" id="acc-cancel" type="button">Cancel</button><button class="btn solid" id="acc-save" type="button">Add account</button></div>`);
    $("acc-copy").onclick = async () => { try { await navigator.clipboard.writeText(st.url); $("acc-copy").textContent = "Copied"; } catch { $("acc-copy").textContent = "Couldn't copy"; } };
    $("acc-cancel").onclick = async () => { clearInterval(loginPoll); await api("/api/accounts/login/cancel", { method: "POST" }); accounts(); };
    const save = async () => {
      const code = $("acc-code").value.trim(); if (!code) return $("acc-code").focus();
      clearInterval(loginPoll);
      $("acc-save").disabled = true; $("acc-save").textContent = "Checking…";
      const res = await api("/api/accounts/login/code", { method: "POST", body: JSON.stringify({ code }) });
      if (!res.ok) return signIn(st, await detail(res, "Couldn't check that code."));
      finished(await res.json());
    };
    $("acc-save").onclick = save;
    $("acc-code").onkeydown = (e) => { if (e.key === "Enter") save(); };
    // Signing in with a browser on the computer itself may finish without a code.
    clearInterval(loginPoll);
    loginPoll = setInterval(async () => {
      if (drawer.hidden) return clearInterval(loginPoll);
      const r = await api("/api/accounts/login").catch(() => null);
      const s = r && r.ok && (await r.json());
      if (s && s.state !== "waiting") { clearInterval(loginPoll); finished(s); }
    }, 2500);
  }
  // Codex: ChatGPT's device sign-in. Open the page on any device, sign in, type the code; Alfred notices by itself.
  function signInCodex(st) {
    accountsOpen = false;
    open("Add a Codex account", `
      <ol class="steps">
        <li>Open the sign-in page (on this phone or any device) and sign in with the ChatGPT account you want as <b>${esc(st.name)}</b>.<br>
          <a class="btn solid" href="${esc(st.url)}" target="_blank" rel="noopener">Open sign-in page</a>
          <button class="link" id="acc-copy" type="button">Copy link</button></li>
        <li>When it asks for a code, enter this one:
          <div class="device-code" dir="ltr">${esc(st.code)}</div>
          <button class="link" id="acc-copy-code" type="button">Copy code</button></li>
        <li>That's all. This screen moves on by itself once ChatGPT says yes.</li>
      </ol>
      <p class="hint" role="status">Waiting for the sign-in…</p>
      <div class="panel-actions"><button class="btn ghost" id="acc-cancel" type="button">Cancel</button></div>`);
    const copy = (id, text) => async () => { try { await navigator.clipboard.writeText(text); $(id).textContent = "Copied"; } catch { $(id).textContent = "Couldn't copy"; } };
    $("acc-copy").onclick = copy("acc-copy", st.url);
    $("acc-copy-code").onclick = copy("acc-copy-code", st.code);
    $("acc-cancel").onclick = async () => { clearInterval(loginPoll); await api("/api/accounts/login/cancel", { method: "POST" }); accounts(); };
    clearInterval(loginPoll);
    loginPoll = setInterval(async () => {
      if (drawer.hidden) return clearInterval(loginPoll);
      const r = await api("/api/accounts/login").catch(() => null);
      const s = r && r.ok && (await r.json());
      if (s && s.state !== "waiting") { clearInterval(loginPoll); finished(s); }
    }, 2500);
  }
  function finished(st) {
    if (st.state === "done") return accounts(`Added ${st.name}. Tap "Use this" to switch to it.`, true);
    addAccount(st.error || "The sign-in didn't finish. Try again.", st.name || "", st.engine || addEngine);
  }

  const DAYS = [["mon", "M"], ["tue", "T"], ["wed", "W"], ["thu", "T"], ["fri", "F"], ["sat", "S"], ["sun", "S"]];
  function rituals(list) {
    const rows = list.map((r, i) => {
      const on = new Set(r.days && r.days.length ? r.days : DAYS.map(([d]) => d));
      return `
      <li class="row ritual-edit">
        <input value="${esc(r.name)}" data-i="${i}" data-k="name" aria-label="Button label" placeholder="Button label">
        <textarea data-i="${i}" data-k="prompt" rows="2" dir="auto" aria-label="What Alfred should do" placeholder="What Alfred should do">${esc(r.prompt)}</textarea>
        <div class="rule" data-i="${i}">
          <label class="rule-at"><span>Daily at</span><input type="time" data-i="${i}" data-k="at" value="${esc(r.at || "")}" aria-label="Run by itself every day at"></label>
          <span class="rule-days" ${r.at ? "" : "hidden"}>${DAYS.map(([d, l]) => `<button type="button" class="day${on.has(d) ? " on" : ""}" data-day="${d}" aria-pressed="${on.has(d)}" aria-label="${d}">${l}</button>`).join("")}</span>
        </div>
        <button class="link danger" data-del="${i}" type="button">Remove</button>
      </li>`;
    }).join("");
    open("Quick buttons", `
      <p class="hint">Each button sends its request to Alfred with one tap. Give it a time and it also runs by itself on those days, read-only, and the answer comes to your phone. These belong to this computer only.</p>
      <ul class="rows">${rows}</ul>
      <div class="panel-actions"><button class="btn ghost" id="rit-add" type="button">Add a button</button><button class="btn solid" id="rit-save" type="button">Save buttons</button></div>`);
    const read = () => list.map((r, i) => {
      const at = body.querySelector(`[data-i="${i}"][data-k="at"]`)?.value ?? r.at ?? "";
      const days = [...body.querySelectorAll(`.rule[data-i="${i}"] .day.on`)].map((b) => b.dataset.day);
      return {
        name: body.querySelector(`[data-i="${i}"][data-k="name"]`)?.value ?? r.name,
        prompt: body.querySelector(`[data-i="${i}"][data-k="prompt"]`)?.value ?? r.prompt,
        ...(at ? { at, days: days.length ? days : DAYS.map(([d]) => d) } : {}),
      };
    });
    body.querySelectorAll(".day").forEach((b) => (b.onclick = () => { b.classList.toggle("on"); b.setAttribute("aria-pressed", b.classList.contains("on")); }));
    body.querySelectorAll('[data-k="at"]').forEach((t) => (t.oninput = () => { t.closest(".rule").querySelector(".rule-days").hidden = !t.value; }));
    body.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { const cur = read(); cur.splice(+b.dataset.del, 1); rituals(cur); }));
    $("rit-add").onclick = () => rituals([...read(), { name: "", prompt: "" }]);
    $("rit-save").onclick = async () => {
      const r = await api("/api/rituals", { method: "PUT", body: JSON.stringify(read().filter((x) => x.name.trim() && x.prompt.trim())) });
      if (r.ok) { onRituals(await r.json()); close(); }
    };
  }

  // Another computer: forget what this one showed.
  const reset = () => { lastView = null; accountsOpen = false; brainView = null; };

  // Files Alfred sent that the Linux app saved into ~/Downloads/Alfred, newest first.
  async function downloads(app) {
    const { folder, files } = await app.list();
    const size = (n) => n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`;
    open("Downloads", `
      <p class="hint">Files from Alfred, saved in <span dir="ltr">${esc(folder.replace(/^\/home\/[^/]+/, "~"))}</span>.</p>
      ${files.length ? `<ul class="rows">${files.map((f, i) => `
        <li class="row dl">
          <span class="what" dir="auto">${esc(f.name)}</span>
          <span class="how">${size(f.size)}, ${ago(f.mtime)}</span>
          <span class="dl-acts"><button class="link" type="button" data-open="${i}">Open</button><button class="link" type="button" data-reveal="${i}">Show in folder</button></span>
        </li>`).join("")}</ul>` : `<p class="empty">Nothing saved yet. Files Alfred sends you show up here once you save them.</p>`}
      <div class="panel-actions"><button class="btn ghost" id="dl-folder" type="button">Open the folder</button></div>`);
    body.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => app.open(files[b.dataset.open].path)));
    body.querySelectorAll("[data-reveal]").forEach((b) => (b.onclick = () => app.reveal(files[b.dataset.reveal].path)));
    $("dl-folder").onclick = () => app.folder();
  }

  // ---- reminders: plain alarms, rung by the computers themselves, synced between them ----
  const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const when = (unix) => {
    if (!unix) return "";
    const d = new Date(unix * 1000), now = new Date();
    const day = d.toDateString() === now.toDateString() ? "Today"
      : d.toDateString() === new Date(now.getTime() + 864e5).toDateString() ? "Tomorrow"
      : d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
    return `${day} ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
  };
  const localInput = (unix) => { const d = new Date(unix * 1000 - new Date(unix * 1000).getTimezoneOffset() * 60000); return d.toISOString().slice(0, 16); };
  const REPEATS = [
    ["", "Once"], ["day", "Every day"], ["weekdays", "Weekdays (Mon–Fri)"], ["week", "Every week"],
    ["month", "Every month"], ["year", "Every year"], ["hour", "Every few hours"],
  ];
  const repeatKey = (rep) => !rep ? "" : rep.every === "day" && rep.days && rep.days.join() === "mon,tue,wed,thu,fri" ? "weekdays" : rep.every;
  let remOpen = false, remView = null;
  const STATE = { ringing: "Ringing", waiting: "", paused: "Paused", over: "Rang", done: "Done" };

  function remRow(r) {
    const next = r.next ? when(r.next) : r.last_rang ? `rang ${when(r.last_rang)}` : when(r.at);
    const tag = STATE[r.state];
    return `<li class="row rem ${esc(r.state)}">
        <span class="what" dir="auto">${esc(r.text)}</span>
        <span class="how">${esc(next)}${r.repeat_label ? `, ${esc(r.repeat_label)}` : ""}${r.where ? ` · rings on ${esc(r.where_label)}` : ""}${r.snooze && r.next === r.snooze ? " (snoozed)" : ""}${tag ? ` · <b>${esc(tag)}</b>` : ""}${r.from ? ` · <small>set on ${esc(r.from)}</small>` : ""}</span>
        <span class="rem-acts">
          ${r.state === "ringing" ? `<button class="link" data-rdone="${esc(r.id)}" type="button">Done</button><button class="link" data-rsnooze="${esc(r.id)}" type="button">Snooze 10 min</button>` : ""}
          ${r.state === "waiting" || r.state === "paused" ? `<button class="link" data-rpause="${esc(r.id)}" data-paused="${r.paused ? 1 : 0}" type="button">${r.paused ? "Resume" : "Pause"}</button>` : ""}
          <button class="link" data-redit="${esc(r.id)}" type="button">Edit</button>
          <button class="link danger" data-rdel="${esc(r.id)}" type="button">Delete</button>
        </span>
      </li>`;
  }
  function peerRow(p) {
    return `<li class="row peer">
        <span class="what">${esc(p.name || p.id)} <small class="pill ${p.online ? "ok" : "off"}">${p.online ? "in sync" : "not reached"}</small></span>
        <span class="how" dir="ltr">${esc(p.url)}${p.ok ? `, last synced ${esc(ago(p.ok))}` : ""}${p.error ? ` · ${esc(p.error)}` : ""}</span>
        <button class="link danger" data-unlink="${esc(p.id)}" type="button">Unlink</button>
      </li>`;
  }
  function drawReminders(v, msg = "") {
    remView = v; remOpen = true;
    const live = v.items.filter((r) => r.state !== "done" && r.state !== "over");
    const past = v.items.filter((r) => r.state === "done" || r.state === "over").slice(0, 20);
    open("Reminders", `
      <p class="hint">They ring by themselves on every linked computer and your phone, with Done and Snooze. Just tell Alfred, "remind me at 9 to call Morris", or add one here.</p>
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      ${live.length ? `<ul class="rows">${live.map(remRow).join("")}</ul>` : `<p class="empty">No reminders waiting.</p>`}
      <div class="panel-actions"><button class="btn solid" id="rem-add" type="button">Add a reminder</button></div>
      ${past.length ? `<details class="rem-past"><summary>Finished (${past.length})</summary><ul class="rows">${past.map(remRow).join("")}</ul></details>` : ""}
      <h3>Linked computers</h3>
      <p class="hint">This is <b>${esc(v.computer.name)}</b>. Linked computers keep one list between them, directly, without Claude.</p>
      ${v.peers.length ? `<ul class="rows">${v.peers.map(peerRow).join("")}</ul>` : `<p class="empty">Not linked with any other computer yet.</p>`}
      <div class="panel-actions">
        ${computers && computers().length > 1 ? `<button class="btn solid" id="rem-linkall" type="button">Link all my computers</button>` : ""}
        <button class="btn ghost" id="rem-code" type="button">Show a link code</button>
        <button class="btn ghost" id="rem-enter" type="button">Enter a code</button>
      </div>
      <div id="rem-link"></div>`);
    $("rem-add").onclick = () => editReminder(null);
    body.querySelectorAll("[data-rdone]").forEach((b) => (b.onclick = () => remAct(`/api/reminders/${b.dataset.rdone}/done`)));
    body.querySelectorAll("[data-rsnooze]").forEach((b) => (b.onclick = () => remAct(`/api/reminders/${b.dataset.rsnooze}/snooze`, { minutes: 10 })));
    body.querySelectorAll("[data-rpause]").forEach((b) => (b.onclick = () => remAct(`/api/reminders/${b.dataset.rpause}`, { paused: b.dataset.paused !== "1" }, "PUT")));
    body.querySelectorAll("[data-redit]").forEach((b) => (b.onclick = () => editReminder(v.items.find((r) => r.id === b.dataset.redit))));
    body.querySelectorAll("[data-rdel]").forEach((b) => (b.onclick = () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again to delete"; return; }
      remAct(`/api/reminders/${b.dataset.rdel}/delete`);
    }));
    body.querySelectorAll("[data-unlink]").forEach((b) => (b.onclick = async () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again to unlink"; return; }
      const r = await api(`/api/peers/${b.dataset.unlink}/remove`, { method: "POST" });
      reminders(r.ok ? "Unlinked. Each computer keeps the reminders it has now." : await detail(r, "Couldn't unlink."));
    }));
    $("rem-code").onclick = async () => {
      const r = await api("/api/peers/invite", { method: "POST" });
      if (!r.ok) return reminders(await detail(r, "Couldn't make a code."));
      const j = await r.json();
      $("rem-link").innerHTML = `<p class="hint">On the other computer, open Reminders, tap "Enter a code", and give it this computer's address and the code. Good for 5 minutes.</p>
        <p class="pair-code" dir="ltr">${esc(j.code)}</p><p class="hint" dir="ltr">${j.addresses.map(esc).join("  or  ")}</p>`;
    };
    $("rem-enter").onclick = () => {
      $("rem-link").innerHTML = `<p class="hint">The other computer's address and the code it shows under "Show a link code".</p>
        <input id="rem-url" dir="ltr" placeholder="Address, like 192.168.100.199:47900" aria-label="Other computer's address" autocomplete="off">
        <input id="rem-pin" dir="ltr" inputmode="numeric" maxlength="6" placeholder="6-digit code" aria-label="Link code" autocomplete="off">
        <div class="panel-actions"><button class="btn solid" id="rem-link-go" type="button">Link</button></div>`;
      $("rem-url").focus();
      $("rem-link-go").onclick = async () => {
        $("rem-link-go").disabled = true; $("rem-link-go").textContent = "Linking…";
        const r = await api("/api/peers/link", { method: "POST", body: JSON.stringify({ url: $("rem-url").value, code: $("rem-pin").value }) });
        reminders(r.ok ? `Linked with ${(await r.json()).name}. Reminders sync within a minute.` : await detail(r, "Couldn't link."));
      };
    };
    const all = $("rem-linkall");
    if (all) all.onclick = async () => {
      all.disabled = true; all.textContent = "Linking…";
      reminders(await linkAll());
    };
  }
  async function remAct(path, payload, method = "POST") {
    const r = await api(path, { method, ...(payload ? { body: JSON.stringify(payload) } : {}) });
    reminders(r.ok ? "" : await detail(r, "Couldn't do that."));
  }
  async function reminders(msg = "") {
    if (remView) drawReminders(remView, msg);
    else open("Reminders", `<p class="hint">Fetching the reminders…</p>`);
    const r = await api("/api/reminders").catch(() => null);
    if (!r || !r.ok) return fail("Reminders");
    drawReminders(await r.json(), msg);
  }
  async function editReminder(r) {
    remOpen = false;
    if (!remView) { const res = await api("/api/reminders").catch(() => null); if (res && res.ok) remView = await res.json(); }
    const at = r ? (r.next || r.at) : Math.ceil(Date.now() / 1000 / 300) * 300 + 3600;
    const key = repeatKey(r?.repeat);
    open(r ? "Change reminder" : "New reminder", `
      <textarea id="rem-text" dir="auto" rows="2" maxlength="300" placeholder="What should I remind you?" aria-label="Reminder">${esc(r?.text || "")}</textarea>
      <label class="field"><span>When</span><input id="rem-at" type="datetime-local" value="${localInput(at)}"></label>
      <label class="field"><span>Repeat</span><select id="rem-rep">${REPEATS.map(([k, l]) => `<option value="${k}"${k === key ? " selected" : ""}>${l}</option>`).join("")}</select></label>
      <label class="field" id="rem-n-wrap" ${key === "hour" ? "" : "hidden"}><span>Every how many hours</span><input id="rem-n" type="number" min="1" max="48" value="${r?.repeat?.n || 2}"></label>
      <fieldset class="where"><legend>Rings on</legend>
        ${[{ id: "phone", name: "Phone" }, ...(remView?.computers || [])].map((c) => `
          <label class="check"><input type="checkbox" value="${esc(c.id)}" ${!r?.where || r.where.includes(c.id) ? "checked" : ""}><span>${esc(c.name || c.id)}${c.id === remView?.computer?.id ? " <small>(this computer)</small>" : ""}</span></label>`).join("")}
      </fieldset>
      <p class="hint" role="alert" id="rem-err"></p>
      <div class="panel-actions"><button class="btn ghost" id="rem-back" type="button">Back</button><button class="btn solid" id="rem-save" type="button">${r ? "Save" : "Set reminder"}</button></div>`);
    $("rem-text").focus();
    $("rem-rep").onchange = () => ($("rem-n-wrap").hidden = $("rem-rep").value !== "hour");
    $("rem-back").onclick = () => reminders();
    $("rem-save").onclick = async () => {
      const text = $("rem-text").value.trim(); if (!text) return $("rem-text").focus();
      const t = new Date($("rem-at").value).getTime() / 1000;
      if (!t) return ($("rem-err").textContent = "Pick a date and time.");
      const k = $("rem-rep").value;
      const repeat = !k ? null : k === "weekdays" ? { every: "day", days: ["mon", "tue", "wed", "thu", "fri"] }
        : k === "hour" ? { every: "hour", n: +$("rem-n").value || 1 } : { every: k };
      const boxes = [...body.querySelectorAll(".where input")];
      const picked = boxes.filter((b) => b.checked).map((b) => b.value);
      if (!picked.length) return ($("rem-err").textContent = "Pick at least one place for it to ring.");
      const payload = { text, at: t, repeat, tz: ZONE, where: picked.length === boxes.length ? null : picked };
      const res = r ? await api(`/api/reminders/${r.id}`, { method: "PUT", body: JSON.stringify(payload) })
        : await api("/api/reminders", { method: "POST", body: JSON.stringify(payload) });
      if (!res.ok) return ($("rem-err").textContent = await detail(res, "Couldn't save it."));
      const saved = await res.json();
      reminders(`${r ? "Changed" : "Set"}: rings ${when(saved.next) || "now"}.`);
    };
  }
  // Live: any computer's change arrives here through the core.
  function onReminders() {
    if (remOpen && !drawer.hidden && $("rem-add")) reminders();
  }
  // The phone knows every computer it's paired with: link each pair, so they sync with each other.
  async function linkAll() {
    const list = computers();
    const call = (c, path, opts = {}) => fetch(c.server.replace(/\/$/, "") + path, {
      ...opts, headers: { "Content-Type": "application/json", Authorization: "Bearer " + c.token },
    });
    const info = await Promise.all(list.map(async (c) => {
      try {
        const r = await call(c, "/api/peers"); if (!r.ok) return null;
        const j = await r.json(); return { c, id: j.computer.id, peers: new Set(j.peers.map((p) => p.id)) };
      } catch { return null; }
    }));
    const up = info.filter(Boolean), done = [], failed = [];
    for (let i = 0; i < up.length; i++) for (let j = i + 1; j < up.length; j++) {
      const a = up[i], b = up[j];
      if (a.id === b.id || a.peers.has(b.id)) continue;
      try {
        const inv = await call(b.c, "/api/peers/invite", { method: "POST" });
        if (!inv.ok) throw new Error(await detail(inv, "no code"));
        const { code } = await inv.json();
        const r = await call(a.c, "/api/peers/link", { method: "POST", body: JSON.stringify({ url: b.c.server, code }) });
        if (!r.ok) throw new Error(await detail(r, "couldn't link"));
        a.peers.add(b.id); done.push(`${a.c.name} ↔ ${b.c.name}`);
      } catch (e) { failed.push(`${a.c.name} ↔ ${b.c.name}: ${e.message}`); }
    }
    const off = list.length - up.length;
    return [done.length ? `Linked ${done.join(", ")}.` : failed.length ? "" : "All your computers were already linked.",
      failed.length ? `Couldn't link ${failed.join("; ")}.` : "", off ? `${off} computer${off > 1 ? "s" : ""} didn't answer.` : ""].filter(Boolean).join(" ");
  }

  // ---- other Alfreds: who's there, what they're doing, tasks handed between them ----
  const TSTATE = { queued: "Queued", working: "Working", waiting: "Needs your go-ahead", done: "Done", failed: "Failed", stopped: "Stopped" };
  let agentsOpen = false, taskOpen = null, taskView = null;
  const pill = (st) => `<small class="pill task-${esc(st)}">${esc(TSTATE[st] || st)}</small>`;
  function taskRow(t) {
    const who = t.direction === "out" ? `to ${esc(t.to.name)}` : `from ${esc(t.from.name)}`;
    return `<li><button class="row-btn task-row" type="button" data-task="${esc(t.id)}">
        <span class="what" dir="auto">${esc(t.title)} ${pill(t.state)}</span>
        <span class="how">${who}, ${esc(ago(t.created))}${t.progress && t.state !== "done" ? ` · ${esc(t.progress)}` : ""}</span>
      </button></li>`;
  }
  function agentCard(a, me) {
    const status = !a.online ? `not reachable${a.error ? `: ${esc(a.error)}` : ""}` : a.busy ? `busy: ${esc(a.doing || "working")}` : "idle";
    return `<li class="row agent">
        <span class="what">${esc(a.name)} ${me ? "<small>(this computer)</small>" : `<small class="pill ${a.online ? "ok" : "off"}">${a.online ? "online" : "offline"}</small>`}</span>
        <span class="how">${esc(a.machine || "")}${a.machine ? " · " : ""}${status}${a.tasks_running ? ` · ${a.tasks_running} task${a.tasks_running > 1 ? "s" : ""} running` : ""}</span>
        ${!me && a.online ? `<button class="link" data-give="${esc(a.id)}" data-name="${esc(a.name)}" type="button">Give it a task</button>` : ""}
      </li>`;
  }
  async function agents(msg = "") {
    taskOpen = null;
    open("Agents", `<p class="hint">Checking on your Alfreds…</p>`);
    const r = await api("/api/agents").catch(() => null);
    if (!r || !r.ok) return fail("Agents");
    const v = await r.json();
    agentsOpen = true;
    open("Agents", `
      <p class="hint">Your Alfreds on each computer. Ask any of them to hand work to another ("ask the Linux PC to build the app"), or give one a task here, then follow it and talk to it.</p>
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      <ul class="rows">${agentCard(v.me, true)}${v.peers.map((a) => agentCard(a, false)).join("")}</ul>
      ${v.peers.length ? "" : `<p class="empty">No other computers linked yet. Link them under Reminders, then they show up here.</p>`}
      <h3>Tasks</h3>
      ${v.tasks.length ? `<ul class="rows">${v.tasks.map(taskRow).join("")}</ul>` : `<p class="empty">No tasks yet.</p>`}`);
    body.querySelectorAll("[data-task]").forEach((b) => (b.onclick = () => task(b.dataset.task)));
    body.querySelectorAll("[data-give]").forEach((b) => (b.onclick = () => giveTask(b.dataset.give, b.dataset.name)));
  }
  function giveTask(id, name) {
    agentsOpen = false;
    open(`A task for ${name}`, `
      <p class="hint">Say it as you'd say it to Alfred there. It runs on ${esc(name)} as its own conversation; anything that needs a go-ahead asks you.</p>
      <textarea id="give-text" dir="auto" rows="5" placeholder="Pull the alfred repo, build the Android app and send me the APK"></textarea>
      <p class="hint" role="alert" id="give-err"></p>
      <div class="panel-actions"><button class="btn ghost" id="give-back" type="button">Back</button><button class="btn solid" id="give-go" type="button">Hand it over</button></div>`);
    $("give-text").focus();
    $("give-back").onclick = () => agents();
    $("give-go").onclick = async () => {
      const text = $("give-text").value.trim(); if (!text) return $("give-text").focus();
      $("give-go").disabled = true; $("give-go").textContent = "Handing over…";
      const r = await api("/api/agents/tasks", { method: "POST", body: JSON.stringify({ to: id, task: text }) });
      if (!r.ok) { $("give-go").disabled = false; $("give-go").textContent = "Hand it over"; return ($("give-err").textContent = await detail(r, "Couldn't hand it over.")); }
      task((await r.json()).id);
    };
  }
  function entryHtml(t, e) {
    const ev = e.ev;
    switch (ev.type) {
      case "user": return `<div class="tmsg user"><p dir="auto">${esc(ev.text)}</p></div>`;
      case "text": return `<div class="tmsg alfred">${md(ev.text)}</div>`;
      case "tool": return `<p class="tstep" data-tool="${esc(ev.id)}"><i></i>${esc(ev.verb)} <span dir="ltr">${esc(ev.summary)}</span></p>`;
      case "tool_result": return ev.ok ? "" : `<p class="tstep failed"><i></i>That step failed</p>`;
      case "approval": {
        const open = (taskView?.pending || []).some((a) => a.id === ev.id);
        return `<div class="tappr ${open ? "open" : ""}"><p><b>${esc(ev.title)}</b>${ev.risk === "high" ? " <small class=\"pill off\">high risk</small>" : ""}</p>
          <pre dir="ltr">${esc(String(ev.detail || "").slice(0, 600))}</pre>
          ${open ? (ev.risk === "high" && t.direction === "out" ? `<p class="hint">High risk: approve it on your phone (open Alfred there and hold to run).</p>`
            : `<p class="rem-acts"><button class="link" data-appr="${esc(ev.id)}" data-allow="1" type="button">Run it</button><button class="link danger" data-appr="${esc(ev.id)}" data-allow="0" type="button">Don't run</button></p>`) : ""}</div>`;
      }
      case "approval_closed": return `<p class="tstep ${ev.allowed ? "" : "failed"}"><i></i>${ev.allowed ? "Allowed" : "Declined"}${ev.by ? ` by ${esc(ev.by)}` : ""}</p>`;
      case "file": return `<p class="tstep file"><i></i>Sent <b dir="auto">${esc(ev.name)}</b> <button class="link" data-file="${esc(ev.id)}" data-fname="${esc(ev.name)}" data-mime="${esc(ev.mime || "")}" type="button">${getFile ? "Get it" : ""}</button></p>`;
      case "error": return `<p class="tstep failed"><i></i>${esc(ev.message)}</p>`;
      case "alert": return `<p class="tstep"><i></i>${esc(ev.text)}</p>`;
      default: return "";
    }
  }
  function drawTask(t, msg = "") {
    taskView = t; taskOpen = t.id; agentsOpen = false;
    const who = t.direction === "out" ? `on ${esc(t.to.name)}, asked from here` : `here, asked by ${esc(t.from.name)}`;
    const live = ["queued", "working", "waiting"].includes(t.state);
    open(t.title, `
      <p class="hint">${pill(t.state)} Running ${who}, ${esc(ago(t.created))}.</p>
      <p class="tprog ${live ? "live" : ""}" id="task-prog">${esc(live ? t.progress || "" : t.state === "done" ? "Finished" : t.progress || "")}</p>
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      <div class="tlog" id="task-log">${t.log.map((e) => entryHtml(t, e)).join("")}</div>
      <div class="tsay"><textarea id="task-say" dir="auto" rows="2" placeholder="Talk to this task: answer it, change course…" aria-label="Message to the task"></textarea>
        <div class="panel-actions">
          <button class="btn ghost" id="task-back" type="button">All tasks</button>
          ${live ? `<button class="btn ghost danger" id="task-stop" type="button">Stop</button>` : ""}
          <button class="btn solid" id="task-send" type="button">Send</button>
        </div></div>`);
    const log = $("task-log"); log.scrollTop = log.scrollHeight;
    bindTask(t);
  }
  function bindTask(t) {
    body.querySelectorAll("[data-appr]").forEach((b) => (b.onclick = async () => {
      b.parentElement.textContent = "Sending…";
      const r = await api(`/api/agents/tasks/${t.id}/approve`, { method: "POST", body: JSON.stringify({ id: b.dataset.appr, allow: b.dataset.allow === "1" }) });
      if (!r.ok) task(t.id, await detail(r, "Couldn't send that."));
    }));
    body.querySelectorAll("[data-file]").forEach((b) => (b.onclick = () => getFile && getFile({ id: t.direction === "out" ? `${t.id}~${b.dataset.file}` : b.dataset.file, name: b.dataset.fname, mime: b.dataset.mime }, b)));
    const back = $("task-back"); if (back) back.onclick = () => agents();
    const stop = $("task-stop"); if (stop) stop.onclick = async () => {
      if (stop.dataset.sure !== "1") { stop.dataset.sure = "1"; stop.textContent = "Tap again to stop"; return; }
      const r = await api(`/api/agents/tasks/${t.id}/stop`, { method: "POST" });
      task(t.id, r.ok ? "Asked it to stop." : await detail(r, "Couldn't stop it."));
    };
    const send = $("task-send"); if (send) send.onclick = async () => {
      const text = $("task-say").value.trim(); if (!text) return $("task-say").focus();
      send.disabled = true;
      const r = await api(`/api/agents/tasks/${t.id}/say`, { method: "POST", body: JSON.stringify({ text }) });
      send.disabled = false;
      if (r.ok) $("task-say").value = ""; else task(t.id, await detail(r, "Couldn't send it."));
    };
  }
  async function task(id, msg = "") {
    const r = await api(`/api/agents/tasks/${encodeURIComponent(id)}`).catch(() => null);
    if (!r || !r.ok) return fail("Task");
    drawTask(await r.json(), msg);
  }
  // Live, from the core: a task changed, or took a step.
  function onTask(t) {
    if (taskOpen === t.id && !drawer.hidden && taskView) {
      const stateChanged = taskView.state !== t.state || JSON.stringify(taskView.pending) !== JSON.stringify(t.pending);
      Object.assign(taskView, t);
      if (stateChanged) return drawTask(taskView);
      const pr = $("task-prog"); if (pr) pr.textContent = t.progress || "";
    } else if (agentsOpen && !drawer.hidden) agents();
  }
  function onTaskEvent(tid, entry) {
    if (taskOpen !== tid || drawer.hidden || !taskView) return;
    if (taskView.log.some((e) => e.n === entry.n)) return;
    taskView.log.push(entry);
    const log = $("task-log"); if (!log) return;
    const near = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    log.insertAdjacentHTML("beforeend", entryHtml(taskView, entry));
    bindTask(taskView);
    if (near) log.scrollTop = log.scrollHeight;
  }

  // The Linux screensaver (desk mode while you're away) and Alfred on the lock screen: GNOME extension
  // alfred@vayudev.ir, settings in ~/.config/alfredo/screensaver.json through /api/screensaver.
  async function saver(msg = "") {
    if (window.AlfredoNative?.lockStatus) return phoneLock(msg);
    const r = await api("/api/screensaver"); if (!r.ok) return fail("Screensaver and lock screen");
    drawSaver(await r.json(), msg);
  }
  function drawSaver(v, msg = "") {
    const mins = (list, cur, never) => list.map((m) => `<option value="${m}"${m === cur ? " selected" : ""}>${m ? `${m} min` : never}</option>`).join("");
    const mac = !!v.mac;
    const note = mac
      ? `<p class="hint">Runs while Alfred is open on this Mac (its window can stay closed). Leave the Mac alone for ${v.after_min} minutes to see it. macOS keeps its own lock screen: apps can't show anything on it.</p>`
      : !v.available
      ? `<p class="hint err">The GNOME part isn't installed on this computer. Install Alfred again (or run <code>linux/install.sh</code>), then log out and back in once.</p>`
      : !v.active
        ? `<p class="hint">Log out and back in once to start it: GNOME only loads a new extension at login.</p>`
        : `<p class="hint">Running. Leave the computer alone for ${v.after_min} minutes to see it.</p>`;
    const blank = mac
      ? (v.display_sleep_after && v.display_sleep_after < v.after_min * 60
        ? `<p class="hint err">The Mac turns its display off after ${Math.round(v.display_sleep_after / 60)} min, before the screensaver starts. Change it in System Settings: Lock Screen, "Turn display off".</p>` : "")
      : v.gnome_blank_after && v.gnome_blank_after < v.after_min * 60
      ? `<p class="hint err">GNOME turns the screen off after ${Math.round(v.gnome_blank_after / 60)} min, before the screensaver starts. Change it in Settings: Power, Screen Blank.</p>` : "";
    open("Screensaver and lock screen", `
      ${msg ? `<p class="hint">${esc(msg)}</p>` : ""}
      <form class="saver-form" id="saver-form">
        <label class="saver-row"><span><b>Desk mode while I'm away</b><small>Alfred's desk mode fills the screen; the first touch brings your windows back.</small></span>
          <input type="checkbox" name="enabled" ${v.enabled ? "checked" : ""}></label>
        <label class="saver-row"><span><b>Start after</b></span><select name="after_min">${mins([1, 2, 3, 5, 10, 15, 20, 30], v.after_min)}</select></label>
        <label class="saver-row"><span><b>Lock the computer after</b><small>Counted from your last touch. Your ${mac ? "Mac" : "Linux"} password opens it, as always.</small></span>
          <select name="lock_after_min">${mins([0, 5, 10, 15, 20, 30, 45, 60], v.lock_after_min, "Never")}</select></label>
        <label class="saver-row"><span><b>Alfred on the lock screen</b><small>Live slides ${mac ? "above the Mac's lock screen" : "beside GNOME's password box"}. Anyone at the locked screen can read them.</small></span>
          <input type="checkbox" name="lock_screen" ${v.lock_screen ? "checked" : ""}></label>
      </form>
      ${note}${blank}`);
    const form = body.querySelector("#saver-form");
    form.onchange = async () => {
      const f = new FormData(form);
      const payload = { enabled: f.has("enabled"), lock_screen: f.has("lock_screen"), after_min: +f.get("after_min"), lock_after_min: +f.get("lock_after_min") };
      const r = await api("/api/screensaver", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      if (!r.ok) return drawSaver(v, "Couldn't save that. Check the connection.");
      const nv = await r.json();
      drawSaver(nv, nv.lock_after_min !== payload.lock_after_min ? "It locks only after the screensaver has started, so the lock time moved to match." : "Saved.");
    };
  }

  // The phone: Alfred above Android's lock screen (LockActivity) and the brief widget (BriefWidget), which
  // Samsung's One UI can place on the lock screen and the Always On Display. Settings live on the phone.
  let phoneLockOpen = false;
  function phoneLock(msg = "") {
    const n = window.AlfredoNative;
    let v = {};
    try { v = JSON.parse(n.lockStatus()); } catch { /* old app */ }
    phoneLockOpen = true;
    const row = (name, title, help, on) => `<label class="saver-row"><span><b>${title}</b><small>${help}</small></span><input type="checkbox" name="${name}" ${on ? "checked" : ""}></label>`;
    const needOverlay = (v.on || v.aod) && !v.allowed;
    open("Lock screen and Always On", `
      ${msg ? `<p class="hint">${esc(msg)}</p>` : ""}
      <form class="saver-form" id="plock-form">
        ${row("live", "Brief on the Always On Display", v.samsung
          ? "Samsung's own AOD and lock screen, in the Now Bar: a dark line or two about your computers, kept fresh. Needs One UI 8 (Android 16)."
          : "A Live Update on the lock screen and Always On Display (Android 16).", v.live)}
        ${row("aod", "Alfred's own Always On", "For phones without the Now Bar: when the screen goes off, a black screen at the lowest brightness with the time and a short brief. Dark in your pocket or face down; press power on it to rest until you next unlock. Uses more battery than Samsung's AOD; off below 15 % unless charging.", v.aod)}
        ${row("on", "Alfred on the lock screen", "The full night page above the phone's lock when you wake it. Swipe up and your PIN or fingerprint opens the phone, as always.", v.on)}
      </form>
      ${v.live && !v.android16 ? `<p class="hint err">This phone runs Android 15 or older, so Samsung can't put it in the Now Bar: it stays an ordinary quiet notification. "Alfred's own Always On" works here.</p>` : ""}
      ${v.live && v.android16 && !v.promotable ? `<p class="hint err">Live updates are switched off for Alfred.</p><p><button type="button" class="btn amber" id="plock-live">Turn them on</button></p>` : ""}
      ${v.live && v.diag ? (() => {
        // What Android reports about the brief (LiveBrief.diag), so a missing Now Bar chip can be traced.
        const d = v.diag, y = (b) => (b ? "yes" : "no");
        const why = d.error ? "The check itself failed." : !d.notifications ? "Notifications are off for this Alfred."
          : !d.computers ? "No computer's brief has arrived yet, so there's nothing to show. Pair a computer, or wait a minute."
          : !d.posted ? "The brief notification isn't showing. Turn this switch off and on again."
          : !d.promotable ? "Live updates are off for this Alfred."
          : !d.shape_ok ? "Android doesn't accept the notification's shape as a Live Update."
          : !d.promoted ? "Android hasn't promoted it to a Live Update."
          : "Android has it as a Live Update. If the Now Bar still doesn't show it, Samsung is filtering it out.";
        return `<p class="hint">Check: ${esc(why)}</p><p class="hint" dir="ltr" style="font-family:monospace;font-size:12px">posted ${y(d.posted)} · shape ${y(d.shape_ok)} · promoted ${y(d.promoted)} · live ${y(d.promotable)} · notif ${y(d.notifications)} · ch ${d.channel} · pcs ${d.computers} · sdk ${d.sdk} · ${esc(d.package || "")}${d.error ? " · " + esc(d.error) : ""}</p>`;
      })() : ""}
      ${needOverlay ? `<p class="hint err">Android needs "Display over other apps" for Alfred first: it's what lets Alfred appear when the screen goes off.</p>
        <p><button type="button" class="btn amber" id="plock-allow">Allow it</button></p>` : ""}
      <p style="display:flex;gap:10px;flex-wrap:wrap"><button type="button" class="btn" id="plock-aodprev">Preview Always On</button><button type="button" class="btn" id="plock-preview">Preview lock screen</button></p>
      <p class="hint">Anyone holding the phone can read these, so they never show addresses, costs or commit messages.${v.samsung ? " If you use Alfred's own Always On, you may want Samsung's AOD off (Settings, Lock screen and AOD) so the two don't take turns." : ""}</p>
      <h3 style="margin:22px 0 4px;font-weight:500">Home screen widget</h3>
      <p class="hint">The <b>Alfred brief</b> widget: a line per computer, the city and your next reminder.</p>
      <p><button type="button" class="btn" id="plock-widget">${v.widgets ? "Add another" : "Add the widget"}</button></p>`);
    const form = body.querySelector("#plock-form");
    form.onchange = (e) => {
      const name = e.target.name, on = e.target.checked;
      if (name === "live") n.setLiveBrief(on);
      if (name === "aod") n.setAlwaysOn(on);
      if (name === "on") n.setLockScreen(on);
      if (on && name !== "live" && !v.allowed) return n.allowLockScreen();
      phoneLock(!on ? "Off." : name === "live" ? (v.android16 ? "On. Lock the phone and look at the Always On Display." : "On.") : name === "aod" ? "On. Turn the screen off to see it." : "On. Lock the phone to see it.");
    };
    body.querySelector("#plock-allow")?.addEventListener("click", () => n.allowLockScreen());
    body.querySelector("#plock-live")?.addEventListener("click", () => n.liveSettings());
    body.querySelector("#plock-preview").onclick = () => n.previewLockScreen();
    body.querySelector("#plock-aodprev").onclick = () => n.previewAlwaysOn?.();
    body.querySelector("#plock-widget").onclick = () => {
      if (!n.pinBriefWidget()) phoneLock("This launcher can't add widgets for apps. Long-press the home screen, Widgets, Alfred, Alfred brief.");
    };
  }
  const phoneLockRefresh = () => { if (phoneLockOpen && !drawer.hidden && $("drawer-title").textContent === "Lock screen and Always On") phoneLock(); };

  // Cross-platform remote unlock & automatic re-lock (macOS, Linux, Windows).
  async function remotelock(msg = "") {
    const r = await api("/api/remotelock");
    if (!r.ok) return fail("Remote unlock");
    drawRemoteLock(await r.json(), msg);
  }
  function drawRemoteLock(v, msg = "") {
    const platName = v.platform === "darwin" ? "Mac" : v.platform === "windows" ? "Windows PC" : "Linux PC";
    const statusLine = `This ${platName} is currently <b>${v.locked ? "locked" : "unlocked"}</b>. `
      + `Local unlock path: <b>${v.ready ? "ready" : "not configured yet"}</b>.`
      + (v.vault_exists ? (v.vault_unlocked ? (v.vault_ready ? ` Vault item <code>${esc(v.vault_item)}</code> found.` : ` Vault item <code>${esc(v.vault_item)}</code> not found yet.`) : " Vault is currently locked.") : " Create a Vault first.");
    open("Remote unlock", `
      ${msg ? `<p class="hint">${esc(msg)}</p>` : ""}
      <p class="hint">${statusLine}</p>
      <form class="saver-form" id="rl-form">
        <label class="saver-row"><span><b>Allow remote unlock</b><small>When this ${platName} is locked and you ask from your phone, Alfred asks for your approval, unlocks it with your Vault login, runs the task, and re-locks it.</small></span>
          <input type="checkbox" name="enabled" ${v.enabled ? "checked" : ""}></label>
        <label class="saver-row"><span><b>Re-lock automatically when done</b><small>Locks the computer again as soon as Alfred finishes using the mouse and keyboard.</small></span>
          <input type="checkbox" name="auto_relock" ${v.auto_relock ? "checked" : ""}></label>
        <label class="saver-row"><span><b>Vault item name</b><small>Login item in your encrypted Vault holding this computer's username &amp; password.</small></span>
          <input type="text" name="vault_item" value="${esc(v.vault_item)}" style="max-width:190px"></label>
        <label class="saver-row"><span><b>Method</b><small>Auto uses Screen Sharing (Mac), loginctl/VNC (Linux), or VNC/tscon (Windows).</small></span>
          <select name="method">${["auto", "rfb", "loginctl", "tscon"].map((m) => `<option value="${m}"${v.method === m ? " selected" : ""}>${m}</option>`).join("")}</select></label>
        <label class="saver-row"><span><b>Local VNC / Screen Sharing port</b><small>Strictly localhost (127.0.0.1) only.</small></span>
          <input type="number" name="port" min="1" max="65535" value="${esc(String(v.port || 5900))}" style="max-width:96px"></label>
      </form>
      <p style="display:flex;gap:10px;flex-wrap:wrap;margin-top:12px">
        <button type="button" class="btn primary" id="rl-save">Save</button>
        <button type="button" class="btn" id="rl-lock">Lock ${platName} now</button>
        <button type="button" class="btn" id="rl-refresh">Check status</button>
      </p>
      <p class="hint" style="margin-top:12px">${esc(v.setup_hint || "")}</p>`);
    const form = body.querySelector("#rl-form");
    body.querySelector("#rl-save").onclick = async () => {
      const f = new FormData(form);
      const payload = {
        enabled: f.has("enabled"),
        auto_relock: f.has("auto_relock"),
        vault_item: String(f.get("vault_item") || "").trim(),
        method: String(f.get("method") || "auto"),
        port: +(f.get("port") || 5900),
      };
      const r = await api("/api/remotelock", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        return drawRemoteLock(v, d.detail || "Couldn't save that.");
      }
      remotelock("Saved.");
    };
    body.querySelector("#rl-lock").onclick = async () => {
      const r = await api("/api/remotelock/lock", { method: "POST" });
      const d = await r.json().catch(() => ({}));
      remotelock(r.ok ? (d.message || "Locked.") : (d.detail || "Couldn't lock."));
    };
    body.querySelector("#rl-refresh").onclick = () => remotelock();
  }

  // Cross-OS Continuity: Universal Clipboard & Instant AirDrop (Mac, Linux, Windows, Phone)
  async function continuity(msg = "") {
    const r = await api("/api/continuity");
    if (!r.ok) return fail("AirDrop & Clipboard");
    drawContinuity(await r.json(), msg);
  }
  function drawContinuity(v, msg = "") {
    const peers = v.peers || [], drops = v.drops || [];
    const targetOpts = `<option value="here">This computer (${esc(v.me || "here")})</option>`
      + peers.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}${p.online ? "" : " (offline)"}</option>`).join("");
    open("AirDrop & Universal Clipboard", `
      ${msg ? `<p class="hint">${esc(msg)}</p>` : ""}
      <p class="hint">Share clipboard text and drop files privately across your paired phone and linked Mac / Linux / Windows computers.</p>
      <h3 style="margin:14px 0 6px;font-weight:500">Universal Clipboard</h3>
      <p style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px">
        <button type="button" class="btn amber" id="ct-pull">Pull ${esc(v.me || "computer")} clipboard here</button>
      </p>
      <form class="cr-form" id="ct-clip-form">
        <textarea id="ct-clip-txt" rows="3" dir="auto" placeholder="Paste or type text to beam to a computer's clipboard…">${esc(v.last_clip?.text || "")}</textarea>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <select id="ct-clip-target">${targetOpts}</select>
          <button type="submit" class="btn">Push to clipboard</button>
        </div>
      </form>
      <h3 style="margin:18px 0 6px;font-weight:500">Instant File Drop (AirDrop)</h3>
      <form class="cr-form" id="ct-drop-form">
        <input type="file" id="ct-drop-file">
        <input type="text" id="ct-drop-note" dir="auto" placeholder="Optional note">
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
          <select id="ct-drop-target">${targetOpts}</select>
          <button type="submit" class="btn amber">Drop file</button>
        </div>
      </form>
      <h3 style="margin:18px 0 6px;font-weight:500">Recent Drops (${drops.length})</h3>
      ${drops.length ? `<ul class="list">${drops.map((d) => `<li class="row"><div class="grow"><b dir="auto">${esc(d.name)}</b><small>${Math.max(1, Math.round(d.size / 1024))} KB · from ${esc(d.from)}${d.note ? ` · ${esc(d.note)}` : ""}</small></div>
        <button type="button" class="btn" data-ct-dl="${esc(d.id)}" data-ct-name="${esc(d.name)}">Save</button>
        <button type="button" class="btn" data-ct-del="${esc(d.id)}">×</button></li>`).join("")}</ul>` : `<p class="hint">No dropped files yet.</p>`}`);
    body.querySelector("#ct-pull").onclick = async () => {
      const r = await api("/api/continuity/clipboard");
      const j = await r.json().catch(() => ({}));
      if (!r.ok) return continuity(j.detail || "Couldn't read clipboard.");
      body.querySelector("#ct-clip-txt").value = j.text || "";
      try { await navigator.clipboard.writeText(j.text || ""); toast("Copied computer's clipboard!"); } catch { toast("Loaded clipboard text below."); }
    };
    body.querySelector("#ct-clip-form").onsubmit = async (e) => {
      e.preventDefault();
      const text = body.querySelector("#ct-clip-txt").value;
      const target = body.querySelector("#ct-clip-target").value;
      const r = await api("/api/continuity/clipboard", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, target }) });
      const j = await r.json().catch(() => ({}));
      continuity(r.ok ? `Sent clipboard to ${j.peer || j.where}.` : (j.detail || "Failed."));
    };
    body.querySelector("#ct-drop-form").onsubmit = async (e) => {
      e.preventDefault();
      const f = body.querySelector("#ct-drop-file").files?.[0];
      if (!f) return toast("Choose a file first.");
      const target = body.querySelector("#ct-drop-target").value;
      const note = body.querySelector("#ct-drop-note").value.trim();
      const r = await api("/api/continuity/drop", {
        method: "POST",
        headers: { "Content-Type": f.type || "application/octet-stream", "X-Filename": encodeURIComponent(f.name), "X-Note": encodeURIComponent(note), "X-Target": encodeURIComponent(target) },
        body: await f.arrayBuffer(),
      });
      const j = await r.json().catch(() => ({}));
      continuity(r.ok ? `Dropped ${f.name}${j.peer ? ` to ${j.peer}` : ""}.` : (j.detail || "Drop failed."));
    };
    body.querySelectorAll("[data-ct-dl]").forEach((b) => (b.onclick = async () => {
      const r = await api(`/api/continuity/drop/${encodeURIComponent(b.dataset.ctDl)}`);
      if (!r.ok) return toast("Couldn't download file.");
      const blob = await r.blob(), u = URL.createObjectURL(blob), a = document.createElement("a");
      a.href = u; a.download = b.dataset.ctName || "file"; a.click(); setTimeout(() => URL.revokeObjectURL(u), 5000);
    }));
    body.querySelectorAll("[data-ct-del]").forEach((b) => (b.onclick = async () => {
      await api(`/api/continuity/drop/${encodeURIComponent(b.dataset.ctDel)}`, { method: "DELETE" });
      continuity("Removed.");
    }));
  }

  // Smart Model Autopilot & Offline Local LLM (Ollama, LM Studio, MLX)
  async function autopilot(msg = "") {
    const [r, ms] = await Promise.all([api("/api/autopilot"), api("/api/media/status").then((x) => x.ok ? x.json() : null).catch(() => null)]);
    if (!r.ok) return fail("Model Autopilot");
    const v = await r.json();
    const accOpts = (cur) => `<option value="">Keep current</option>` + (v.accounts || []).map((a) => `<option value="${esc(a)}"${a === cur ? " selected" : ""}>${esc(a)}</option>`).join("");
    const rts = v.local_runtimes || [];
    open("Model Autopilot & Offline LLM", `
      ${msg ? `<p class="hint">${esc(msg)}</p>` : ""}
      <p class="hint">Route quick questions to cheap/free or local models and reserve your best brain for coding &amp; deep architecture — plus one-click offline Ollama / LM Studio / MLX attachment.</p>
      <form class="saver-form" id="ap-form">
        <label class="saver-row"><span><b>Routing mode</b><small>Auto switches accounts before each turn; Suggest only tracks recommendations.</small></span>
          <select id="ap-mode">${["off", "suggest", "auto"].map((x) => `<option value="${x}"${v.mode === x ? " selected" : ""}>${x}</option>`).join("")}</select></label>
        <label class="saver-row"><span><b>Quick tasks</b><small>Reminders, summaries, translations</small></span><select id="ap-fast">${accOpts(v.fast_account)}</select></label>
        <label class="saver-row"><span><b>Coding &amp; debugging</b><small>Code edits, PRs, scripts</small></span><select id="ap-code">${accOpts(v.code_account)}</select></label>
        <label class="saver-row"><span><b>Deep architecture</b><small>Hard design, security audits</small></span><select id="ap-deep">${accOpts(v.deep_account)}</select></label>
        <label class="saver-row"><span><b>Offline fallback</b><small>Local Ollama / MLX model when offline</small></span><select id="ap-off">${accOpts(v.offline_account)}</select></label>
      </form>
      <p style="margin-top:10px"><button type="button" class="btn amber" id="ap-save">Save routing</button></p>
      ${v.last ? `<p class="hint">Last route: <b>${esc(v.last.tier)}</b> → <code>${esc(v.last.account)}</code> (${esc(v.last.reason)}).</p>` : ""}
      <h3 style="margin:18px 0 6px;font-weight:500">Detected Local Offline LLMs (127.0.0.1)</h3>
      ${rts.map((rt) => `<div class="row" style="margin-bottom:8px"><div class="grow"><b>${esc(rt.label)}</b> <small>${rt.online ? `online · ${rt.models.length} model(s)` : "not running"}</small>
        ${rt.models.length ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px">${rt.models.slice(0, 6).map((m) => `<button type="button" class="btn" data-ap-att="${esc(rt.id)}|${esc(m)}">Attach ${esc(m)}</button>`).join("")}</div>` : ""}</div></div>`).join("")}
      <h3 style="margin:18px 0 6px;font-weight:500">Media Studio Status</h3>
      <p class="hint">${ms?.available ? `ffmpeg ready (${esc(ms.ffmpeg)}) · voice subtitles: ${ms.voice_ready ? "ready" : "download voice model"}` : esc(ms?.install_hint || "Install ffmpeg to enable headless video editing.")}</p>`);
    body.querySelector("#ap-save").onclick = async () => {
      const payload = { mode: body.querySelector("#ap-mode").value, fast_account: body.querySelector("#ap-fast").value, code_account: body.querySelector("#ap-code").value, deep_account: body.querySelector("#ap-deep").value, offline_account: body.querySelector("#ap-off").value };
      const res = await api("/api/autopilot", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      autopilot(res.ok ? "Saved." : "Couldn't save.");
    };
    body.querySelectorAll("[data-ap-att]").forEach((b) => (b.onclick = async () => {
      const [runtime, model] = b.dataset.apAtt.split("|");
      const res = await api("/api/autopilot/attach", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ runtime, model, offline_fallback: true }) });
      const j = await res.json().catch(() => ({}));
      autopilot(res.ok ? `Attached local account "${j.account}" (${model})!` : (j.detail || "Failed."));
    }));
  }

  // Configurable Network & Startup Guard (macOS, Linux, Windows — OFF by default)
  async function gate(msg = "") {
    const r = await api("/api/gate");
    if (!r.ok) return fail("Network & Startup Guard");
    const data = await r.json();
    const cfg = data.config || {};
    const st = data.status || {};
    const disc = data.discovered || {};
    const vpnApps = disc.vpn_apps || [];
    const runApps = disc.running_apps || [];
    const activeVpns = disc.active_vpns || [];
    const kinds = [
      ["any_vpn", "Any active VPN / tunnel"],
      ["app", "Specific app or process running"],
      ["host_port", "Host & port reachable (proxy / server)"],
      ["openvpn", "OpenVPN Connect tunnel"],
      ["wifi", "Specific Wi-Fi network (SSID)"],
      ["command", "Custom read-only check command"],
    ];
    const curKind = cfg.kind && cfg.kind !== "none" ? cfg.kind : "any_vpn";
    const statusBadge = !cfg.enabled
      ? `<b>OFF</b> — Alfred runs freely without any VPN or app requirement.`
      : st.ok
        ? `<b style="color:#4ade80">ON · Ready</b> — ${esc(st.detail || st.label || "Check passed")}`
        : `<b style="color:#f59e0b">ON · Paused</b> — ${esc(st.why || "Required check isn't ready yet.")}`;

    open("Network & Startup Guard", `
      ${msg ? `<p class="hint">${esc(msg)}</p>` : ""}
      <p class="hint">Optionally require a VPN, specific app, reachable proxy/server, Wi-Fi network, or read-only system check before Alfred runs. Off by default — choose whatever fits your machine (${esc(disc.platform || "this computer")}).</p>
      <div class="row" style="margin:10px 0 14px;padding:10px 12px;border-radius:10px;background:rgba(255,255,255,.04)">
        <div class="grow">${statusBadge}</div>
        ${cfg.enabled ? `<button type="button" class="btn" id="gt-quick-off">Turn off</button>` : ""}
      </div>
      <form class="saver-form" id="gt-form">
        <label class="saver-row"><span><b>Enable startup guard</b><small>When off, Alfred never blocks or launches any VPN.</small></span>
          <input type="checkbox" id="gt-enabled"${cfg.enabled ? " checked" : ""}></label>
        <label class="saver-row"><span><b>What to check</b><small>Pick what must be active before Alfred runs.</small></span>
          <select id="gt-kind">${kinds.map(([k, lbl]) => `<option value="${k}"${curKind === k ? " selected" : ""}>${esc(lbl)}</option>`).join("")}</select></label>

        <div id="gt-f-app" style="margin-top:8px">
          <label class="saver-row"><span><b>App / process name</b><small>e.g. WireGuard, Tailscale, Cloudflare WARP, ClashX, OpenVPN Connect</small></span>
            <input type="text" id="gt-app" value="${esc(cfg.app || "")}" placeholder="e.g. WireGuard"></label>
          ${vpnApps.length ? `<div class="hint" style="margin:6px 0 4px">Detected VPN &amp; network apps on this computer:</div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px">${vpnApps.map((a) => `<button type="button" class="btn" data-gt-pick-app="${esc(a.name)}">${a.running ? "● " : ""}${esc(a.label || a.name)}</button>`).join("")}</div>` : ""}
          ${runApps.length ? `<details style="margin:6px 0 8px"><summary class="hint" style="cursor:pointer">Pick from currently running apps (${runApps.length})</summary>
            <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px">${runApps.map((nm) => `<button type="button" class="btn" data-gt-pick-app="${esc(nm)}">${esc(nm)}</button>`).join("")}</div></details>` : ""}
        </div>

        <div id="gt-f-hp" style="margin-top:8px">
          <label class="saver-row"><span><b>Host</b><small>Hostname or IP (e.g. 127.0.0.1 or internal host)</small></span>
            <input type="text" id="gt-host" value="${esc(cfg.host || "")}" placeholder="127.0.0.1"></label>
          <label class="saver-row"><span><b>Port</b><small>TCP port 1–65535 (e.g. 7890, 10808, 1209)</small></span>
            <input type="number" id="gt-port" min="0" max="65535" value="${cfg.port ? Number(cfg.port) : ""}" placeholder="7890"></label>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin:4px 0 8px">
            <button type="button" class="btn" data-gt-hp="127.0.0.1:7890">Local proxy :7890</button>
            <button type="button" class="btn" data-gt-hp="127.0.0.1:10808">V2Ray :10808</button>
            <button type="button" class="btn" data-gt-hp="127.0.0.1:2080">Nekoray :2080</button>
          </div>
        </div>

        <div id="gt-f-ovpn" style="margin-top:4px">
          <label class="saver-row"><span><b>Auto-launch OpenVPN Connect when down</b><small>macOS only. Leave off if you want to connect manually.</small></span>
            <input type="checkbox" id="gt-auto"${cfg.auto_launch ? " checked" : ""}></label>
        </div>

        <div id="gt-f-wifi" style="margin-top:8px">
          <label class="saver-row"><span><b>Wi-Fi network (SSID)</b><small>${disc.wifi ? `Current Wi-Fi: ${esc(disc.wifi)}` : "Enter your Wi-Fi name"}</small></span>
            <input type="text" id="gt-wifi" value="${esc(cfg.wifi || "")}" placeholder="Office-WiFi"></label>
          ${disc.wifi ? `<p style="margin:4px 0 8px"><button type="button" class="btn" id="gt-use-wifi">Use current Wi-Fi (${esc(disc.wifi)})</button></p>` : ""}
        </div>

        <div id="gt-f-cmd" style="margin-top:8px">
          <label class="saver-row"><span><b>Read-only check command</b><small>Exit 0 = allow Alfred. Destructive commands are rejected.</small></span>
            <input type="text" id="gt-cmd" value="${esc(cfg.command || "")}" placeholder="e.g. pgrep -x tailscaled"></label>
        </div>

        <label class="saver-row" style="margin-top:8px"><span><b>Display label (optional)</b><small>Shown on the pause screen if the check fails.</small></span>
          <input type="text" id="gt-label" value="${esc(cfg.label || "")}" placeholder="e.g. Work VPN"></label>
      </form>

      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px">
        <button type="button" class="btn amber" id="gt-save">Save guard</button>
        <button type="button" class="btn" id="gt-test">Test check now</button>
      </div>
      <p class="hint" id="gt-test-out" style="margin-top:8px"></p>

      <h3 style="margin:18px 0 6px;font-weight:500">Detected right now on this computer</h3>
      <p class="hint">Active VPN / tunnels: ${activeVpns.length ? activeVpns.map((x) => `<code>${esc(x)}</code>`).join(", ") : "none detected"}${disc.wifi ? ` · Wi-Fi: <code>${esc(disc.wifi)}</code>` : ""}</p>
    `);

    const kindSel = body.querySelector("#gt-kind");
    const syncFields = () => {
      const k = kindSel.value;
      body.querySelector("#gt-f-app").hidden = !(k === "app" || k === "openvpn");
      body.querySelector("#gt-f-hp").hidden = !(k === "host_port" || k === "openvpn");
      body.querySelector("#gt-f-ovpn").hidden = k !== "openvpn";
      body.querySelector("#gt-f-wifi").hidden = k !== "wifi";
      body.querySelector("#gt-f-cmd").hidden = k !== "command";
    };
    kindSel.onchange = syncFields;
    syncFields();

    const readPayload = () => ({
      enabled: body.querySelector("#gt-enabled").checked,
      kind: body.querySelector("#gt-enabled").checked ? kindSel.value : (kindSel.value || "none"),
      app: body.querySelector("#gt-app").value.trim(),
      host: body.querySelector("#gt-host").value.trim(),
      port: Number(body.querySelector("#gt-port").value || 0),
      wifi: body.querySelector("#gt-wifi").value.trim(),
      command: body.querySelector("#gt-cmd").value.trim(),
      label: body.querySelector("#gt-label").value.trim(),
      auto_launch: body.querySelector("#gt-auto").checked,
    });

    body.querySelectorAll("[data-gt-pick-app]").forEach((b) => (b.onclick = () => {
      body.querySelector("#gt-app").value = b.dataset.gtPickApp;
      body.querySelector("#gt-enabled").checked = true;
    }));
    body.querySelectorAll("[data-gt-hp]").forEach((b) => (b.onclick = () => {
      const [h, p] = b.dataset.gtHp.split(":");
      body.querySelector("#gt-host").value = h;
      body.querySelector("#gt-port").value = p;
      body.querySelector("#gt-enabled").checked = true;
    }));
    const useWifi = body.querySelector("#gt-use-wifi");
    if (useWifi) useWifi.onclick = () => {
      body.querySelector("#gt-wifi").value = disc.wifi || "";
      body.querySelector("#gt-enabled").checked = true;
    };
    const quickOff = body.querySelector("#gt-quick-off");
    if (quickOff) quickOff.onclick = async () => {
      const res = await api("/api/gate", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...readPayload(), enabled: false }) });
      gate(res.ok ? "Guard turned off. Alfred runs freely now." : "Couldn't turn off guard.");
    };
    body.querySelector("#gt-test").onclick = async () => {
      const out = body.querySelector("#gt-test-out");
      out.textContent = "Testing…";
      const payload = { ...readPayload(), enabled: true, kind: kindSel.value };
      const res = await api("/api/gate/test", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) { out.textContent = j.detail || "Invalid configuration."; return; }
      out.textContent = j.ok ? `✓ Pass: ${j.detail || j.label || "Ready"}` : `✗ Would block: ${j.why || "Not ready"}`;
    };
    body.querySelector("#gt-save").onclick = async () => {
      const res = await api("/api/gate", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(readPayload()) });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) return (body.querySelector("#gt-test-out").textContent = j.detail || "Couldn't save.");
      gate(j.config?.enabled ? (j.status?.ok ? "Saved — check passed!" : `Saved — currently paused (${j.status?.why || "waiting"}).`) : "Saved — guard is OFF.");
    };
  }

  return { phoneLockRefresh, activity, projects, memory, integrations, onMcp, automations, onTriggers, calendar, onFocus, history, saver, remotelock, continuity, autopilot, gate, welcome, devices, accounts, brain, onUsage, rituals, downloads, reminders, onReminders,
    agents, task, onTask, onTaskEvent, close, reset: () => { reset(); remView = null; remOpen = false; agentsOpen = false; taskOpen = null; mcpOpen = false; mcpFormOpen = false; trigOpen = false; trigFormOpen = false; calOpen = false; } };
}
