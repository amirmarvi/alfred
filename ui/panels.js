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

  function rituals(list) {
    const rows = list.map((r, i) => `
      <li class="row ritual-edit">
        <input value="${esc(r.name)}" data-i="${i}" data-k="name" aria-label="Button label" placeholder="Button label">
        <textarea data-i="${i}" data-k="prompt" rows="2" dir="auto" aria-label="What Alfred should do" placeholder="What Alfred should do">${esc(r.prompt)}</textarea>
        <button class="link danger" data-del="${i}" type="button">Remove</button>
      </li>`).join("");
    open("Quick buttons", `
      <p class="hint">Each button sends its request to Alfred with one tap.</p>
      <ul class="rows">${rows}</ul>
      <div class="panel-actions"><button class="btn ghost" id="rit-add" type="button">Add a button</button><button class="btn solid" id="rit-save" type="button">Save buttons</button></div>`);
    const read = () => list.map((r, i) => ({
      name: body.querySelector(`[data-i="${i}"][data-k="name"]`)?.value ?? r.name,
      prompt: body.querySelector(`[data-i="${i}"][data-k="prompt"]`)?.value ?? r.prompt,
    }));
    body.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => { const cur = read(); cur.splice(+b.dataset.del, 1); rituals(cur); }));
    $("rit-add").onclick = () => rituals([...read(), { name: "", prompt: "" }]);
    $("rit-save").onclick = async () => {
      const r = await api("/api/rituals", { method: "PUT", body: JSON.stringify(read().filter((x) => x.name.trim() && x.prompt.trim())) });
      if (r.ok) { onRituals(await r.json()); close(); }
    };
  }

  return { activity, projects, memory, devices, rituals, close };
}
