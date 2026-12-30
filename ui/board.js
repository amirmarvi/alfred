// The task board (core/alfredo/board.py): the person's own tasks, the crew's and their Jira issues in three columns.
// A card is dragged, or moved from its own page; Jira's steps are asked for when there's more than one way.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const COL = { todo: "To do", doing: "Doing", done: "Done" };
const SRC = { "": "All", mine: "Mine", crew: "Crew", jira: "Jira" };
const PRI = ["low", "normal", "high", "urgent"];
const when = (at) => new Date(typeof at === "number" ? at * 1000 : at).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export function makeBoard({ api, toast, onAsk }) {
  const root = $("board"), main = $("board-main"), side = $("board-side"), count = $("board-count");
  let v = null, src = "", q = "", at = "", card = null, page = "", ask = null, found = null, adding = "", dirty = false, places = null;
  try { src = localStorage.getItem("alfred-board-src") || ""; } catch { /* private mode */ }

  const json = async (path, opt) => {
    const r = await api(path, opt).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (r?.status === 409) throw Object.assign(new Error(j.detail), { ways: j.options || [], fields: j.fields || [] });
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't reach the computer. Check the connection and try again.");
    return j;
  };
  const post = (what, data = {}) => json(`/api/board/${what}`, { method: "POST", body: JSON.stringify(data) });
  const find = (id) => v?.cards.find((c) => c.id === id) || found?.find((c) => c.id === id);

  async function load() { v = await json("/api/board"); badge(); if (!root.hidden) draw(); }
  function badge() { const n = v.cards.filter((c) => c.col !== "done" && c.due && c.due <= v.today).length; count.hidden = !n; count.textContent = n; }

  // ---------------- the columns
  const due = (c) => {
    if (!c.due) return "";
    const d = Math.round((new Date(c.due) - new Date(v.today)) / 864e5), done = c.col === "done";
    const words = d === 0 ? "Today" : d === 1 ? "Tomorrow" : d === -1 ? "Yesterday" : new Date(c.due + "T12:00").toLocaleDateString([], { day: "numeric", month: "short" });
    return `<span class="${!done && d < 0 ? "bd-late" : !done && d === 0 ? "bd-today" : ""}">${!done && d < 0 ? "Late, " : ""}${words}</span>`;
  };
  const tile = (c) => `<li><button class="bd-card ${c.src} ${c.hot ? "hot" : ""}" type="button" draggable="true" data-card="${esc(c.id)}" ${at === c.id ? "aria-current=true" : ""}>
    <span class="bd-title" dir="auto">${esc(c.title)}</span>
    <span class="bd-meta"><b dir="ltr">${c.src === "crew" ? "Crew" : esc(c.id)}</b>${due(c)}${c.checks?.[1] ? `<span>${c.checks[0]} of ${c.checks[1]}</span>` : ""}${c.who && c.src === "crew" ? `<span dir="auto">${esc(c.who)}</span>` : c.by && c.src === "crew" ? `<span dir="auto">from ${esc(c.by)}</span>` : ""}${c.status && c.status.toLowerCase() !== COL[c.col].toLowerCase() ? `<span dir="auto">${esc(c.status)}</span>` : ""}</span></button></li>`;
  function cards() {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    return v.cards.filter((c) => (!src || c.src === src) && words.every((w) => `${c.id} ${c.title} ${c.project} ${c.status} ${c.who} ${(c.labels || []).join(" ")}`.toLowerCase().includes(w)));
  }
  function draw() {
    const rows = cards(), keep = $("bd-cols")?.scrollLeft || 0, y = [...main.querySelectorAll(".bd-col ul")].map((x) => x.scrollTop);
    const typing = document.activeElement?.id, val = $("bd-new")?.value || "";
    main.innerHTML = `<div class="bd-bar">
        <div class="bd-tabs" role="group" aria-label="Show">${Object.entries(SRC).map(([k, w]) => `<button type="button" data-src="${k}" aria-pressed="${src === k}">${w}</button>`).join("")}</div>
        <input id="bd-q" type="search" placeholder="Search" aria-label="Search the board" value="${esc(q)}">
        ${v.jira.on ? `<button class="link" type="button" id="bd-find">Search all of Jira</button>` : ""}
        <button class="link" type="button" id="bd-jira">${v.jira.on ? "Jira settings" : "Connect Jira"}</button></div>
      ${v.jira.error ? `<p class="bd-err" role="status">${esc(v.jira.error)} Showing what Alfred knew ${v.jira.at ? when(v.jira.at) : "before"}. <button class="link" type="button" id="bd-again">Try again</button></p>` : ""}
      ${v.jira.more ? `<p class="hint" role="status">Showing the first ${v.jira.more} Jira issues. Narrow them in Jira settings, or search all of Jira.</p>` : ""}
      <div class="bd-cols" id="bd-cols">${Object.entries(COL).map(([k, w]) => { const list = rows.filter((c) => c.col === k);
        return `<section class="bd-col" data-col="${k}" aria-label="${w}"><h3>${w} <small>${list.length || ""}</small></h3>
          ${k === "todo" ? `<form id="bd-add"><input id="bd-new" placeholder="Add a task" aria-label="Add a task" dir="auto" maxlength="250" value="${esc(val)}"></form>` : ""}
          <ul>${list.map(tile).join("") || `<li class="empty">${k === "todo" ? (q || src ? "Nothing here." : "Nothing to do. Type above, or tell Alfred.") : k === "doing" ? "Drag a task here when you start it." : "What you finish stays here for two weeks."}</li>`}</ul></section>`; }).join("")}</div>`;
    $("bd-cols").scrollLeft = keep; main.querySelectorAll(".bd-col ul").forEach((x, i) => (x.scrollTop = y[i] || 0));
    if (["bd-q", "bd-new"].includes(typing)) { const e = $(typing); e?.focus(); e?.setSelectionRange(e.value.length, e.value.length); }
    main.querySelectorAll("[data-src]").forEach((b) => (b.onclick = () => { src = b.dataset.src; try { localStorage.setItem("alfred-board-src", src); } catch { /* fine */ } draw(); }));
    $("bd-q").oninput = (e) => { q = e.target.value; draw(); };
    $("bd-jira").onclick = () => open("jira"); if ($("bd-find")) $("bd-find").onclick = () => open("find");
    if ($("bd-again")) $("bd-again").onclick = () => go(() => post("refresh"));
    $("bd-add").onsubmit = (e) => { e.preventDefault(); const t = $("bd-new").value.trim(); if (!t) return; $("bd-new").value = ""; go(async () => { await post("add", { title: t }); if (src && src !== "mine") src = ""; }); };
    main.querySelectorAll("[data-card]").forEach((b) => {
      b.onclick = () => show(b.dataset.card);
      b.ondragstart = (e) => { e.dataTransfer.setData("text/plain", b.dataset.card); e.dataTransfer.effectAllowed = "move"; b.classList.add("drag"); };
      b.ondragend = () => b.classList.remove("drag");
    });
    main.querySelectorAll("[data-col]").forEach((x) => {
      x.ondragover = (e) => { e.preventDefault(); x.classList.add("over"); };
      x.ondragleave = (e) => { if (!x.contains(e.relatedTarget)) x.classList.remove("over"); };
      x.ondrop = (e) => { e.preventDefault(); x.classList.remove("over"); move(e.dataTransfer.getData("text/plain"), x.dataset.col); };
    });
  }
  async function go(fn, done = "") { try { const r = await fn(); await load(); if (done) toast(done); return r ?? true; } catch (e) { await load().catch(() => {}); msg(e.message); return null; } }
  const msg = (words) => { const p = $("bd-msg"); if (p) { p.textContent = words; p.classList.add("bad"); p.scrollIntoView({ block: "nearest" }); } else toast(words); };

  async function move(id, to, fields) {
    const c = find(id); if (!c || (c.col === to && !fields)) return;
    const was = c.col; if (COL[to]) { c.col = to; draw(); }
    try { await post("change", { id, to, fields }); ask = null; await load(); if (at === id) await show(id, true); }
    catch (e) {
      c.col = was; draw();
      if (e.ways) { ask = { id, text: e.message, ways: e.ways, fields: e.fields }; await show(id, true); } else msg(e.message);
    }
  }

  // ---------------- beside it: one card, a new Jira issue, Jira's settings, a search
  const shut = () => { at = page = ""; card = ask = null; dirty = false; root.classList.remove("bd-side-on"); side.innerHTML = ""; draw(); };
  async function show(id, stay = false) {
    if (!stay) { ask = null; }
    at = id; page = "card"; dirty = false; root.classList.add("bd-side-on"); draw();
    if (!stay) side.innerHTML = top(find(id)?.title || id) + `<p class="hint">Opening…</p>`; bindTop();
    try { const c = await json(`/api/board/card?id=${encodeURIComponent(id)}`); if (at === id && page === "card") { card = c; draw(); drawCard(); } } catch (e) { if (at === id) { side.innerHTML = top(find(id)?.title || id) + `<p class="hint" id="bd-msg">${esc(e.message)}</p>`; bindTop(); } }
  }
  const top = (words) => `<header class="bd-top"><h2 dir="auto">${esc(words)}</h2><button class="link" type="button" data-shut>Close</button></header>`;
  const bindTop = () => side.querySelectorAll("[data-shut]").forEach((b) => (b.onclick = shut));
  const fieldsHtml = (f) => f.map((x) => `<label>${esc(x.name)}${x.choices?.length ? `<select data-need="${esc(x.id)}"><option value="">Choose</option>${x.choices.map((c) => `<option>${esc(c)}</option>`).join("")}</select>` : `<input data-need="${esc(x.id)}">`}</label>`).join("");
  const needed = () => Object.fromEntries([...side.querySelectorAll("[data-need]")].map((x) => [x.dataset.need, x.value]));

  function drawCard() {
    const c = card, jira = c.src === "jira", mine = c.src === "mine", keepY = side.scrollTop;
    side.innerHTML = top(c.title) + `
      <p class="bd-sub">${jira ? `<a href="${esc(c.url)}" target="_blank" rel="noopener" dir="ltr">${esc(c.id)}</a> ${esc([c.type, c.project].filter(Boolean).join(" in "))}${c.by ? `, reported by ${esc(c.by)}` : ""}` : mine ? `${esc(c.id)}, only yours` : `With the crew${c.by ? `, from ${esc(c.by)}` : c.who ? `, given to ${esc(c.who)}` : ""}`}</p>
      ${ask ? `<div class="cr-ask"><p>${esc(ask.text)}</p>${ask.fields.length ? `<div class="cr-form">${fieldsHtml(ask.fields)}</div>` : ""}<div class="cr-acts">${ask.ways.map((w) => `<button class="btn ${ask.ways.length === 1 ? "amber" : ""}" type="button" data-way="${esc(w.id)}">${esc(ask.fields.length ? "Move to " + w.to : w.to)}</button>`).join("")}<button class="btn" type="button" id="bd-unask">Leave it</button></div></div>` : ""}
      <div class="bd-ways" role="group" aria-label="Where it is">${jira ? `<b>${esc(c.status)}</b>${c.ways.filter((w) => w.to !== c.status).map((w) => `<button type="button" data-way="${esc(w.id)}">${esc(w.to)}</button>`).join("")}` : Object.entries(COL).map(([k, w]) => (k === c.col ? `<b>${w}</b>` : `<button type="button" data-to="${k}">${w}</button>`)).join("")}</div>
      <div class="cr-acts bd-do"><button class="btn amber" type="button" id="bd-alfred">Let Alfred do it</button>${mine && v.jira.on ? `<button class="btn" type="button" id="bd-send">Send to Jira</button>` : ""}</div>
      <p class="tm-msg" id="bd-msg" role="alert"></p>
      <form class="cr-form" id="bd-form">
        <label>Title<input id="bd-title" value="${esc(c.title)}" dir="auto" maxlength="250"></label>
        <div class="cr-two"><label>Due<input id="bd-due" type="date" value="${esc(c.due)}"></label>
          ${mine ? `<label>Priority<select id="bd-pri">${PRI.map((p) => `<option value="${p}" ${p === c.priority ? "selected" : ""}>${p[0].toUpperCase() + p.slice(1)}</option>`).join("")}</select></label>` : jira ? `<label>Priority<input value="${esc(c.priority)}" disabled></label>` : "<span></span>"}</div>
        ${c.src === "crew" ? "" : `<label>Labels<input id="bd-labels" value="${esc((c.labels || []).join(", "))}" dir="auto"></label>`}
        <label>${jira ? "Description, in Jira" : "Notes"}<textarea id="bd-notes" rows="${Math.min(14, Math.max(4, String(c.notes || "").split("\n").length + 1))}" dir="auto">${esc(c.notes)}</textarea></label>
        ${jira ? `<label>Private notes, only here<textarea id="bd-private" rows="2" dir="auto">${esc(c.private)}</textarea></label>` : ""}
        <button class="btn bd-save" type="submit" hidden>Save changes</button></form>
      ${c.src === "crew" ? (c.checklist.length ? `<h3>Checklist</h3><ul class="bd-checks">${c.checklist.map((x) => `<li>${x.done ? "Done: " : ""}${esc(x.text)}</li>`).join("")}</ul>` : "") : `<h3>Checklist${jira ? ", only here" : ""}</h3><ul class="bd-checks">${c.checklist.map((x, i) => `<li><label class="vt-check"><input type="checkbox" data-check="${i}" ${x.done ? "checked" : ""}><span dir="auto">${esc(x.text)}</span></label><button class="link" type="button" data-uncheck="${i}">Remove</button></li>`).join("")}</ul><form id="bd-checkadd"><input id="bd-checknew" placeholder="Add a step" aria-label="Add a step" dir="auto"></form>`}
      ${c.subtasks?.length ? `<h3>Sub-tasks</h3><ul class="rows">${c.subtasks.map((s) => `<li><button class="row-btn" type="button" data-open="${esc(s.id)}"><span class="what" dir="auto">${esc(s.title)}</span><span class="how">${esc(s.id)}, ${esc(s.status)}</span></button></li>`).join("")}</ul>` : ""}
      ${c.links?.length ? `<h3>Linked</h3><ul class="rows">${c.links.map((s) => `<li><button class="row-btn" type="button" data-open="${esc(s.id)}"><span class="what" dir="auto">${esc(s.title)}</span><span class="how">${esc(s.how)} ${esc(s.id)}</span></button></li>`).join("")}</ul>` : ""}
      ${c.files?.length ? `<p class="hint">Files in Jira: ${c.files.map(esc).join(", ")}</p>` : ""}
      <h3>Comments</h3><ul class="cr-comments">${c.comments.map((m) => `<li><small>${esc(m.who)}, ${esc(when(m.at))}</small><p dir="auto">${esc(m.text)}</p></li>`).join("")}</ul>
      <form class="cr-form" id="bd-say"><textarea id="bd-comment" rows="2" placeholder="${jira ? "Comment in Jira" : "Write a comment"}" aria-label="Comment" dir="auto"></textarea><div class="cr-acts"><button class="btn" type="submit">Comment</button></div></form>
      ${jira ? `<form class="bd-time" id="bd-time"><label>Time spent${c.spent ? `, ${esc(c.spent)} so far` : ""}<input id="bd-log" placeholder="1h 30m" dir="ltr"></label><button class="btn" type="submit">Log it</button></form>` : ""}
      ${mine ? `<button class="link danger" type="button" id="bd-del">Delete this task</button>` : ""}`;
    side.scrollTop = keepY; bindTop();
    const change = (data, done) => go(async () => { await post("change", { id: c.id, ...data }); card = await json(`/api/board/card?id=${encodeURIComponent(c.id)}`); dirty = false; drawCard(); }, done);
    side.querySelectorAll("[data-way]").forEach((b) => (b.onclick = () => { const f = needed(); if (Object.values(f).some((x) => !x)) return msg("Fill in what Jira asks for."); move(c.id, b.dataset.way, Object.keys(f).length ? f : {}); }));
    side.querySelectorAll("[data-to]").forEach((b) => (b.onclick = () => move(c.id, b.dataset.to)));
    side.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => show(b.dataset.open)));
    if (ask) $("bd-unask").onclick = () => { ask = null; drawCard(); };
    $("bd-alfred").onclick = () => { close(); onAsk(`Do this task from my board: ${c.src === "crew" ? `"${c.title}" (${c.id})` : `${c.id} "${c.title}"`}. Read it in full with task_get first, move it to doing, do the work, then tell me what you did.`); };
    if ($("bd-send")) $("bd-send").onclick = () => sendForm(c);
    const form = $("bd-form"); form.oninput = () => { dirty = true; form.querySelector(".bd-save").hidden = false; };
    form.onsubmit = (e) => { e.preventDefault(); const d = {}, put = (id, k, was) => { const x = $(id); if (x && x.value !== was) d[k] = x.value; };
      put("bd-title", "title", c.title); put("bd-due", "due", c.due); put("bd-pri", "priority", c.priority); put("bd-labels", "labels", (c.labels || []).join(", ")); put("bd-notes", "notes", c.notes || ""); put("bd-private", "private", c.private || "");
      if (Object.keys(d).length) change(d, "Saved."); };
    const list = () => c.checklist.map((x) => ({ text: x.text, done: x.done }));
    side.querySelectorAll("[data-check]").forEach((x) => (x.onchange = () => { const l = list(); l[+x.dataset.check].done = x.checked; change({ checklist: l }); }));
    side.querySelectorAll("[data-uncheck]").forEach((x) => (x.onclick = () => change({ checklist: list().filter((_, i) => i !== +x.dataset.uncheck) })));
    if ($("bd-checkadd")) $("bd-checkadd").onsubmit = async (e) => { e.preventDefault(); const t = $("bd-checknew").value.trim(); if (t) { await change({ checklist: [...list(), { text: t, done: false }] }); $("bd-checknew")?.focus(); } };
    $("bd-say").onsubmit = (e) => { e.preventDefault(); const t = $("bd-comment").value.trim(); if (t) change({ comment: t }); };
    if (jira) $("bd-time").onsubmit = (e) => { e.preventDefault(); const t = $("bd-log").value.trim(); if (t) change({ log: t }, "Logged in Jira."); };
    if (mine) $("bd-del").onclick = (e) => { if (e.target.dataset.sure) go(async () => { await post("delete", { id: c.id }); shut(); }, "Deleted."); else { e.target.dataset.sure = 1; e.target.textContent = "Press again to delete it"; } };
  }

  async function sendForm(c) {
    page = "send"; root.classList.add("bd-side-on");
    side.innerHTML = top("Send to Jira") + `<p class="hint">Asking Jira for your projects…</p>`; bindTop();
    try { places ||= (await post("places")).projects; } catch (e) { side.innerHTML = top("Send to Jira") + `<p class="hint">${esc(e.message)}</p>`; return bindTop(); }
    let last = ""; try { last = localStorage.getItem("alfred-board-project") || ""; } catch { /* fine */ }
    side.innerHTML = top("Send to Jira") + `<p class="bd-sub" dir="auto">${esc(c.title)}</p><p class="hint">Its title, notes, date and labels go to Jira, assigned to you. The checklist stays here.</p>
      <form class="cr-form" id="bd-sendform"><label>Project<select id="bd-proj">${places.map((p) => `<option value="${esc(p.key)}" ${p.key === last ? "selected" : ""}>${esc(p.name)} (${esc(p.key)})</option>`).join("")}</select></label>
      <label>Type<select id="bd-kind"></select></label><div class="cr-form" id="bd-need"></div><p class="tm-msg" id="bd-msg" role="alert"></p><button class="btn amber" type="submit">Make the issue</button></form>`; bindTop();
    const kinds = async () => { $("bd-need").innerHTML = ""; try { const k = (await post("places", { project: $("bd-proj").value })).kinds.filter((x) => !x.sub); $("bd-kind").innerHTML = k.map((x) => `<option ${x.name.toLowerCase() === "task" ? "selected" : ""}>${esc(x.name)}</option>`).join(""); } catch (e) { msg(e.message); } };
    $("bd-proj").onchange = kinds; await kinds();
    $("bd-sendform").onsubmit = async (e) => { e.preventDefault(); const project = $("bd-proj").value;
      try { const r = await post("send", { id: c.id, project, kind: $("bd-kind").value, fields: needed() }); try { localStorage.setItem("alfred-board-project", project); } catch { /* fine */ } await load(); toast(`It's ${r.id} in Jira now.`); show(r.id); }
      catch (x) { if (x.fields?.length) $("bd-need").innerHTML = fieldsHtml(x.fields); msg(x.message); } };
  }

  function open(what) {
    page = what; at = ""; found = null; root.classList.add("bd-side-on"); draw();
    if (what === "find") {
      side.innerHTML = top("Search all of Jira") + `<form class="cr-form" id="bd-ff"><input id="bd-fq" type="search" placeholder="Words, a key like SHOP-31, or JQL" aria-label="Search Jira" dir="auto"><p class="tm-msg" id="bd-msg" role="alert"></p></form><ul class="rows" id="bd-found"></ul>`; bindTop(); $("bd-fq").focus();
      $("bd-ff").onsubmit = async (e) => { e.preventDefault(); $("bd-msg").textContent = ""; $("bd-found").innerHTML = `<li class="empty">Searching…</li>`;
        try { found = (await post("find", { query: $("bd-fq").value })).cards; $("bd-found").innerHTML = found.map((c) => `<li><button class="row-btn" type="button" data-open="${esc(c.id)}"><span class="what" dir="auto">${esc(c.title)}</span><span class="how">${esc([c.id, c.status, c.who].filter(Boolean).join(", "))}</span></button></li>`).join("") || `<li class="empty">Nothing found.</li>`; side.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => show(b.dataset.open))); }
        catch (x) { $("bd-found").innerHTML = ""; msg(x.message); } };
      return;
    }
    const j = v.jira;
    side.innerHTML = top("Jira") + (j.on ? `<p class="bd-sub">Connected to <a href="${esc(j.url)}" target="_blank" rel="noopener" dir="ltr">${esc(j.url)}</a> as ${esc(j.name)}. Checked ${j.at ? esc(when(j.at)) : "just now"}, and every minute.</p>
        <form class="cr-form" id="bd-jql"><label>Which issues to show (JQL)<textarea id="bd-jq" rows="4" dir="ltr" spellcheck="false">${esc(j.jql)}</textarea></label><p class="tm-msg" id="bd-msg" role="alert"></p>
        <div class="cr-acts"><button class="btn amber" type="submit">Save</button><button class="btn" type="button" id="bd-std">Back to the standard one</button></div></form><button class="link danger" type="button" id="bd-off">Disconnect Jira</button>`
      : j.off ? `<p class="hint">${esc(j.off)}</p>` : `<p class="hint">Your issues appear here beside your own tasks, and what you change goes straight to Jira. Works with Jira Cloud, Data Center and Server.</p>
        <form class="cr-form" id="bd-con" autocomplete="off"><label>Address<input id="bd-url" dir="ltr" placeholder="https://jira.example.com" value="${esc(j.preset)}" required></label>
        <label id="bd-mail" hidden>Your Atlassian email<input id="bd-email" type="email" dir="ltr" autocomplete="off"></label>
        <label><span id="bd-tokname">Personal access token</span><input id="bd-tok" type="password" dir="ltr" autocomplete="off" required></label>
        <p class="hint"><span id="bd-how"></span> It's kept on this computer, readable only by you.</p>
        <p class="tm-msg" id="bd-msg" role="alert"></p><button class="btn amber" type="submit">Connect</button></form>`); bindTop();
    if (j.on) {
      $("bd-std").onclick = () => ($("bd-jq").value = j.standard);
      $("bd-jql").onsubmit = (e) => { e.preventDefault(); go(() => post("show", { jql: $("bd-jq").value }), "Saved."); };
      $("bd-off").onclick = () => go(async () => { await post("disconnect"); places = null; shut(); }, "Jira is disconnected.");
    } else if ($("bd-con")) { $("bd-url").focus();
      const kind = () => { const cloud = /\.(atlassian\.net|jira\.com)(\/|$)/i.test($("bd-url").value.trim()); $("bd-mail").hidden = !cloud; $("bd-email").required = cloud; $("bd-tokname").textContent = cloud ? "API token" : "Personal access token";
        $("bd-how").innerHTML = cloud ? `Make one at <a href="https://id.atlassian.com/manage-profile/security/api-tokens" target="_blank" rel="noopener">id.atlassian.com</a>, Security, API tokens.` : "In Jira: your picture, Profile, Personal Access Tokens, Create token."; };
      kind(); $("bd-url").oninput = kind; $("bd-con").onsubmit = (e) => { e.preventDefault(); $("bd-msg").textContent = "Connecting…"; $("bd-msg").classList.remove("bad"); go(async () => { await post("connect", { url: $("bd-url").value, token: $("bd-tok").value, email: $("bd-mail").hidden ? "" : $("bd-email").value }); shut(); }, "Jira is connected."); }; }
  }

  const close = () => { root.hidden = true; shut0(); };
  const shut0 = () => { at = page = ""; card = ask = found = null; root.classList.remove("bd-side-on"); main.innerHTML = side.innerHTML = ""; };
  $("board-close").onclick = close;
  addEventListener("keydown", (e) => { if (e.key !== "Escape" || root.hidden || e.defaultPrevented) return; if (page) shut(); else close(); });
  return {
    async open(id = "") { root.hidden = false; main.innerHTML = `<p class="empty" style="padding:22px">Opening…</p>`; try { await load(); if (id) await show(id); } catch (e) { main.innerHTML = `<p class="empty" style="padding:22px">${esc(e.message)}</p>`; } $("board-close").focus({ preventScroll: true }); },
    close,
    async on(ev, replay) { if (ev.kind === "new" && !replay) toast(`${ev.title}: ${ev.text}`); await load().catch(() => {}); if (!root.hidden && page === "card" && !dirty && !side.contains(document.activeElement)) await show(at, true); },
  };
}
