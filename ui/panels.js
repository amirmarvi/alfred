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

export function makePanels({ api, say, isDesktop, onRituals }) {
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

  async function activity() {
    const r = await api("/api/activity"); if (!r.ok) return fail("Activity and cost");
    const { today, audit } = await r.json();
    const cap = today.cap_usd ? ` of a $${today.cap_usd.toFixed(2)} daily cap` : "";
    const how = (a) => ({ auto: "Ran by itself (read-only)", allowed: `Allowed${a.by ? " on " + esc(a.by) : ""}`, denied: `Declined${a.by ? " on " + esc(a.by) : ""}`, timeout: "No answer, not run" }[a.decision] || esc(a.decision));
    const rows = audit.map((a) => `
      <li class="row ${esc(a.decision)}">
        <span class="when">${esc(time(a.ts))}</span>
        <span class="what" dir="ltr">${esc(a.summary)}</span>
        <span class="how">${how(a)}${a.risk === "high" ? ", high risk" : ""}${a.context ? `, on ${esc(a.context)}` : ""}</span>
      </li>`).join("");
    open("Activity and cost", `
      <div class="stats">
        <div><b>${today.turns}</b><span>requests today</span></div>
        <div><b>$${today.cost_usd.toFixed(2)}</b><span>spent today${cap}</span></div>
        <div><b>${Math.round((today.input + today.output) / 1000)}k</b><span>tokens today</span></div>
      </div>
      <h3>Every command and change, newest first</h3>
      ${rows ? `<ul class="rows">${rows}</ul>` : `<p class="empty">Nothing yet. Commands Alfred runs and changes you approve show up here.</p>`}`);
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

  async function devices() {
    const r = await api("/api/devices"); if (!r.ok) return fail("Devices");
    const { me, devices: list } = await r.json();
    open("Devices", `<p class="hint">Everything that can talk to Alfred.${isDesktop ? " Remove a phone you lost or gave away; it's locked out at once." : ""}</p><ul class="rows">${list.map((d) => `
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
  }

  // Claude accounts: a usage dashboard. One card per account, a bar per limit, one tap to switch.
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
    const reSign = a.kind === "token" ? `<button class="link" data-resign="${esc(a.name)}" type="button">Sign in again for usage</button>` : "";
    return `<li class="acct ${a.active ? "in-use" : ""}">
        <div class="acct-head">
          <div><span class="what">${esc(a.label)}</span>${a.active ? ` <small class="pill">in use</small>` : ""}
            ${who ? `<div class="how" dir="ltr">${esc(who)}</div>` : ""}</div>
          <div class="acct-actions">
            ${a.active ? "" : `<button class="link" data-use="${esc(a.name)}" type="button">Use this</button>`}
            ${reSign}
            ${isDesktop && !a.active && a.name !== "default" ? `<button class="link danger" data-remove="${esc(a.name)}" type="button">Remove</button>` : ""}
          </div>
        </div>
        ${body}
      </li>`;
  }
  let accountsOpen = false, lastView = null;
  function drawAccounts(view, msg = "") {
    lastView = view;
    open("Accounts and usage", `
      <p class="hint">Alfred runs on one of your Claude accounts. Switch when one runs low; the conversation carries on.</p>
      ${msg ? `<p class="hint" role="status">${esc(msg)}</p>` : ""}
      <ul class="accts">${view.accounts.map(card).join("")}</ul>
      <div class="panel-actions"><button class="btn ghost" id="acc-refresh" type="button">Refresh</button><button class="btn solid" id="acc-add" type="button">Add an account</button></div>`);
    accountsOpen = true;
    $("acc-add").onclick = () => addAccount();
    $("acc-refresh").onclick = () => accounts("", true);
    body.querySelectorAll("[data-use]").forEach((b) => (b.onclick = async () => {
      b.disabled = true; b.textContent = "Switching…";
      const res = await api("/api/accounts/active", { method: "POST", body: JSON.stringify({ name: b.dataset.use }) });
      accounts(res.ok ? "" : await detail(res, "Couldn't switch."));
    }));
    body.querySelectorAll("[data-resign]").forEach((b) => (b.onclick = () => addAccount("", b.dataset.resign)));
    body.querySelectorAll("[data-remove]").forEach((b) => (b.onclick = async () => {
      if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Tap again to remove"; return; }
      const res = await api("/api/accounts/remove", { method: "POST", body: JSON.stringify({ name: b.dataset.remove }) });
      accounts(res.ok ? "" : await detail(res, "Couldn't remove it."));
    }));
  }
  async function accounts(msg = "", force = false) {
    if (lastView && !force) drawAccounts(lastView, msg); // show at once, then fresh numbers
    else open("Accounts and usage", `<p class="hint">Checking every account's usage…</p>`);
    const r = await api("/api/usage" + (force ? "?force=1" : "")).catch(() => null);
    if (!r || !r.ok) return fail("Accounts and usage");
    drawAccounts(await r.json(), msg);
  }
  // Live: the core pushes fresh usage every few minutes.
  function onUsage(view) {
    lastView = view;
    if (accountsOpen && !drawer.hidden && $("acc-add")) drawAccounts(view);
  }
  // Adding an account: name it, sign in on claude.ai with the link, paste the code back.
  let loginPoll = 0;
  const detail = async (res, fallback) => (await res.json().catch(() => ({}))).detail || fallback;
  function addAccount(msg = "", preset = "") {
    clearInterval(loginPoll); accountsOpen = false;
    open("Add an account", `
      <p class="hint">Give it a name you'll recognise, like "personal" or "work".</p>
      ${msg ? `<p class="hint" role="alert">${esc(msg)}</p>` : ""}
      <input id="acc-name" dir="ltr" maxlength="40" placeholder="Name" aria-label="Account name" autocomplete="off" value="${esc(preset)}">
      <div class="panel-actions"><button class="btn ghost" id="acc-back" type="button">Back</button><button class="btn solid" id="acc-go" type="button">Continue</button></div>`);
    const name = $("acc-name"); name.focus();
    $("acc-back").onclick = () => accounts();
    const go = async () => {
      if (!name.value.trim()) return name.focus();
      $("acc-go").disabled = true; $("acc-go").textContent = "Getting the sign-in link…";
      const res = await api("/api/accounts/login", { method: "POST", body: JSON.stringify({ name: name.value.trim() }) });
      if (!res.ok) return addAccount(await detail(res, "Couldn't start the sign-in."));
      const st = await res.json();
      st.state === "waiting" ? signIn(st) : addAccount(st.error || "Couldn't start the sign-in.");
    };
    $("acc-go").onclick = go;
    name.onkeydown = (e) => { if (e.key === "Enter") go(); };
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
  function finished(st) {
    if (st.state === "done") return accounts(`Added ${st.name}. Tap "Use this" to switch to it.`, true);
    addAccount(st.error || "The sign-in didn't finish. Try again.");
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
  const reset = () => { lastView = null; accountsOpen = false; };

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

  return { activity, projects, memory, devices, accounts, onUsage, rituals, downloads, close, reset };
}
