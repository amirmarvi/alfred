// The crew (core/alfredo/crew.py): teammates' Alfreds. Who's there, what's on whose list, and talking to them.
// One full-screen board, #crew: a rail (your list, asked of others, shared lists, people) and the chosen one beside it.
// On a narrow screen the rail is the first page and the rest opens over it.

import { makeKit } from "./crewkit.js";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const OVER = ["done", "cancelled"];
const WORK = { working: "Alfred is on it", waiting: "The Alfreds are talking", asking: "Alfred needs your answer", review: "Ready for your review" };
const STATE = { offered: "Waiting for a yes", open: "On the list", doing: "In progress", done: "Done", declined: "Said no", cancelled: "Cancelled" };
const BUSY = ["working", "waiting", "asking", "review"];
const TICK = { sending: "Sending", hub: "Waiting for their computer", delivered: "Delivered" };
const size = (n) => (n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`);
const clock = (at) => new Date(at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const sameDay = (a, b) => a.toDateString() === b.toDateString();
function when(at) {
  const d = new Date(at * 1000), now = new Date(), next = new Date(now); next.setDate(now.getDate() + 1);
  const day = sameDay(d, now) ? "Today" : sameDay(d, next) ? "Tomorrow" : d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
  return `${day} ${clock(at)}`;
}
const local = (at) => { const d = new Date(at * 1000); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); };
const epoch = (v) => (v ? new Date(v).getTime() / 1000 : null);

export function makeCrew({ api, getFile, toast, copy, onCount, openTeam }) {
  const root = $("crew"), rail = $("crew-rail"), main = $("crew-main");
  let v = null, at = { page: "now" }, msgs = [], msgsFor = "", roomMsgs = [], roomFor = "", job = null, jobFor = "", choices = null, localSkills = null, viewMode = "list", timer = 0, loading = null, again = false, drawn = "";

  const json = async (path, opt) => {
    const r = await api(path, opt).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't reach the computer. Check the connection and try again.");
    return j;
  };
  const post = (path, data = {}) => json(path, { method: "POST", body: JSON.stringify(data) });
  const act = (id, what, data) => run(() => post(`/api/crew/items/${encodeURIComponent(id)}/${what}`, data));
  async function run(fn) { try { const r = await fn(); await load(); return r ?? true; } catch (e) { toast(e.message); return null; } }

  const who = (pid) => (pid === v.me.pid ? "You" : v.people.find((p) => p.pid === pid)?.name || v.lists.find((l) => l.names[pid])?.names[pid] || v.rooms?.find((r) => r.names?.[pid])?.names[pid] || "Someone");
  const friends = () => v.people.filter((p) => p.state === "friend");
  const offers = () => v.items.filter((i) => i.mine && i.state === "offered");
  const answers = () => v.items.filter((i) => i.owned && !i.mine && (i.proposed || i.passto || i.state === "declined"));
  const asks = () => v.items.filter((i) => i.work?.state === "asking" || i.work?.state === "review");
  const startable = (i) => i.mine && i.by !== v.me.pid && i.kind === "task" && !OVER.includes(i.state) && !BUSY.includes(i.work?.state) && friends().some((p) => p.pid === i.by);
  const asking = () => v.people.filter((p) => p.state === "asking");
  const pendingSkills = () => (v.skills || []).filter((s) => !s.owned && !s.accepted);
  const rooms = () => v.rooms || [];
  const roomUnread = () => rooms().reduce((n, r) => n + (r.unread || 0), 0);
  const nowCount = () => kit.count() + asking().length + offers().length + answers().length + asks().length + pendingSkills().length;
  const initial = (n) => esc([...String(n).trim()][0]?.toUpperCase() || "?");
  const PRES_LABEL = { available: "Available", focus: "Focus", meeting: "In a meeting", away: "Away", dnd: "Do not disturb" };
  const presTag = (pr) => {
    if (!pr) return "";
    const bits = [];
    if (pr.mode && pr.mode !== "available") bits.push(`${PRES_LABEL[pr.mode] || pr.mode}${pr.note ? `: ${pr.note}` : ""}`);
    if (pr.on_duty) bits.push("On call");
    return bits.join(" · ");
  };
  const face = (p) => {
    const busy = ["focus", "meeting", "dnd"].includes(p.presence?.mode);
    return `<i class="cr-face${p.online ? " on" : ""}${busy ? " busy" : ""}" aria-hidden="true">${initial(p.name)}</i>`;
  };

  // ---------------- what's new, from the computer
  async function load() {
    if (loading) { again = true; return loading; }
    loading = (async () => {
      do {
        again = false;
        v = await json("/api/crew");
        if (at.page === "chat" && !root.hidden) { msgs = (await json(`/api/crew/people/${at.id}/messages`)).items; msgsFor = at.id; }
        if (at.page === "room" && !root.hidden) { roomMsgs = (await json(`/api/crew/rooms/${at.id}/messages`)).items; roomFor = at.id; }
        if (at.page === "skills" && !root.hidden && !localSkills) { localSkills = (await json("/api/skills").catch(() => ({ skills: [] }))).skills || []; }
        if (at.page === "item" && !root.hidden) {
          const i = v.items.find((x) => x.id === at.id), id = at.id;
          job = i?.work ? await json(`/api/crew/jobs/${id}`).catch(() => null) : null; jobFor = id;
          if (i && startable(i) && !choices) choices = await json("/api/crew/jobs").catch(() => null);
        }
      } while (again);
    })();
    try { await loading; } finally { loading = null; }
    onCount(nowCount() + roomUnread() + friends().reduce((n, p) => n + p.unread, 0));
    if (!root.hidden) draw();
  }
  const quietly = () => load().catch(() => {});

  // ---------------- the rail (4 pillars: Now, Work, Rooms, Operations)
  function drawRail() {
    const open = v.items.filter((i) => !OVER.includes(i.state));
    const mine = open.filter((i) => i.mine), asked = open.filter((i) => i.owned && !i.mine && i.who);
    const tab = (page, id, words, n, hot = 0) => `<button type="button" class="cr-tab" data-page="${page}" data-id="${esc(id)}" ${at.page === page && (at.id || "") === id ? 'aria-current="page"' : ""}>
      <span dir="auto">${esc(words)}</span>${hot ? `<b class="cr-hot">${hot}</b>` : n ? `<small>${n}</small>` : ""}</button>`;
    rail.innerHTML = `${kit.urgent()}
      <nav aria-label="Command Center">${tab("now", "", "Now · Inbox", 0, nowCount())}</nav>
      <h3>Work</h3>
      <nav aria-label="Lists">${tab("mine", "", "My list", mine.length, offers().length + asks().filter((i) => i.mine).length)}${tab("asked", "", "Asked of others", asked.length, answers().length + asks().filter((i) => !i.mine).length)}
      ${v.lists.map((l) => tab("list", l.id, l.name, open.filter((i) => i.list === l.id).length)).join("")}
      ${kit.missionTab(tab)}</nav>
      ${friends().length ? `<button class="link cr-new" type="button" data-page="newlist">New shared list</button>` : ""}
      <h3>Rooms</h3>
      <nav aria-label="Channels">${rooms().map((r) => `<button type="button" class="cr-tab${r.kind === "warroom" ? " war" : ""}" data-page="room" data-id="${esc(r.id)}" ${at.page === "room" && at.id === r.id ? 'aria-current="page"' : ""}>
        <span dir="auto">${r.kind === "warroom" ? "⚡ " : ""}${esc(r.name)}</span>${r.unread ? `<b class="cr-hot msg">${r.unread}</b>` : `<small>${r.members.length}</small>`}</button>`).join("")}</nav>
      ${friends().length ? `<button class="link cr-new" type="button" data-page="newroom">New channel</button>` : ""}
      <div class="cr-people">${v.people.filter((p) => ["friend", "asked"].includes(p.state)).map((p) => {
        const pt = presTag(p.presence);
        return `<button type="button" class="cr-person" data-page="chat" data-id="${p.pid}" ${at.page === "chat" && at.id === p.pid ? 'aria-current="page"' : ""}>
        ${face(p)}<span class="cr-pname" dir="auto">${esc(p.name)}</span>${p.unread ? `<b class="cr-hot msg">${p.unread}</b>` : ""}
        <span class="cr-last" dir="auto">${p.state === "asked" ? "Waiting for them to say yes" : pt ? esc(pt) : p.last ? esc((p.last.mine ? "You: " : "") + p.last.text) : p.online ? "Online" : "Say hello"}</span></button>`;
      }).join("") || `<p class="hint">Nobody yet. Invite a teammate, or paste the invitation they sent you.</p>`}</div>
      <button class="btn cr-invite" type="button" data-page="invite">Add a teammate / Squad</button>
      ${kit.opsTabs(tab, pendingSkills().length)}
      ${v.split ? `<p class="hint">Alfred on ${esc(v.split)} has a crew of its own, so the two aren't joined. Remove the teammates on one of them to share a crew.</p>` : ""}
      ${v.hub.state === "needs_key" ? `<p class="hint">Without your Alfred key, teammates are only reachable on the same network or VPN. Add it under Accounts and usage.</p>`
        : v.hub.state === "error" ? `<p class="hint">Can't reach the hub now. Teammates on your network or VPN still work.</p>` : ""}`;
    kit.wireAll(rail);
    rail.querySelectorAll("[data-page]").forEach((b) => (b.onclick = () => go(b.dataset.page, b.dataset.id || "")));
    rail.querySelectorAll("[data-yes]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/people/${b.dataset.yes}/accept`)); }));
    rail.querySelectorAll("[data-no]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/people/${b.dataset.no}/remove`)); }));
  }

  // ---------------- Pillar 1: Now (Unified Command Center)
  function drawNow() {
    const needItems = [...offers(), ...answers(), ...asks()];
    const seen = new Set(), uniqItems = needItems.filter((i) => (seen.has(i.id) ? false : (seen.add(i.id), true)));
    const pSkills = pendingSkills();
    const joinCards = asking().map((p) => `<section class="cr-ask"><p><b dir="auto">${esc(p.name)}</b> wants to join your crew.</p>
      <p class="cr-code">Safety code <span dir="ltr">${p.code}</span></p>
      <div class="cr-acts"><button class="btn amber" type="button" data-yes="${p.pid}">Let them in</button><button class="btn" type="button" data-no="${p.pid}">No</button></div></section>`).join("");
    const skillCards = pSkills.map((s) => `<section class="cr-ask"><p><b dir="auto">${esc(s.by_name)}</b> shared runbook <b dir="ltr">${esc(s.name)}</b></p>
      <p class="cr-note" dir="auto">${esc(s.description)}</p>
      <div class="cr-acts"><button class="btn amber" type="button" data-skacc="${esc(s.id)}">Accept &amp; install</button><button class="btn" type="button" data-page="skills">Preview</button></div></section>`).join("");
    const urg = kit.urgent();
    const warRooms = rooms().filter((r) => r.kind === "warroom");
    const empty = !urg && !joinCards && !uniqItems.length && !skillCards && !warRooms.length;
    const myPr = v.me.presence || { mode: "available", note: "" };
    main.innerHTML = `${top("Now · Command Center", empty ? "All quiet across your crew" : `${nowCount()} item${nowCount() === 1 ? "" : "s"} needing you`)}
      <div class="cr-scroll">
        <form id="cr-pres" class="cr-pres"><label>Your status <select id="cr-pmode">${Object.entries(PRES_LABEL).map(([m, w]) => `<option value="${m}" ${myPr.mode === m ? "selected" : ""}>${w}</option>`).join("")}</select></label>
          <input id="cr-pnote" dir="auto" maxlength="80" placeholder="Status note (optional)" value="${esc(myPr.note || "")}">
          <button class="btn" type="submit">Update</button></form>
        ${urg}${joinCards}${skillCards}
        ${warRooms.length ? `<h3>Active War Rooms</h3><ul class="cr-rows ask">${warRooms.map((r) => `<li class="cr-row cr-mrow"><button class="cr-what" type="button" data-page="room" data-id="${esc(r.id)}"><span class="cr-title" dir="auto">⚡ ${esc(r.name)}</span><span class="cr-meta">${esc(r.topic || `${r.members.length} members`)}${r.unread ? ` · ${r.unread} unread` : ""}</span></button></li>`).join("")}</ul>` : ""}
        ${uniqItems.length ? `<h3>Tasks needing your answer</h3><ul class="cr-rows ask">${uniqItems.map(row).join("")}</ul>` : ""}
        ${empty ? `<p class="hint cr-empty">Everything is caught up. Jump into a list, open a channel, or start a mission:</p>
          <div class="cr-acts">${friends().length ? `<button class="btn" type="button" data-page="newroom">New channel</button><button class="btn" type="button" data-page="missions">Plan a mission</button><button class="btn" type="button" data-page="ask">Ask the crew</button>` : `<button class="btn solid" type="button" data-page="invite">Add your first teammate</button>`}<button class="btn" type="button" data-page="mine">My list</button></div>` : ""}
      </div>`;
    wire(main); kit.wireAll(main);
    main.querySelectorAll("[data-yes]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/people/${b.dataset.yes}/accept`)); }));
    main.querySelectorAll("[data-no]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/people/${b.dataset.no}/remove`)); }));
    main.querySelectorAll("[data-skacc]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/skills/${encodeURIComponent(b.dataset.skacc)}/accept`)).then((ok) => ok && toast("Runbook installed to Alfred's skills.")); }));
    if ($("cr-pres")) $("cr-pres").onsubmit = async (e) => {
      e.preventDefault();
      if (await run(() => post("/api/crew/presence", { mode: $("cr-pmode").value, note: $("cr-pnote").value }))) toast("Status updated for your crew.");
    };
  }

  // ---------------- tasks
  function row(i) {
    const late = i.due && i.due < v.now && !OVER.includes(i.state);
    const can = (k) => i.can.includes(k), over = OVER.includes(i.state);
    const people = i.mine ? (i.by !== v.me.pid ? `from ${esc(who(i.by))}` : "") : i.who ? esc(who(i.who)) : "Nobody yet";
    const box = can("done") && i.state !== "offered" && i.state !== "declined"
      ? `<button class="cr-box${over ? " on" : ""}" type="button" role="checkbox" aria-checked="${over}" aria-label="Done: ${esc(i.title)}" data-act="${over ? "reopen" : "done"}" data-id="${i.id}"></button>` : `<span class="cr-box off" aria-hidden="true"></span>`;
    let ask = "";
    if (i.mine && i.state === "offered") ask = i.proposed ? `<p class="cr-note">You suggested ${when(i.proposed)}. Waiting for ${esc(who(i.owner))}.</p>`
      : `<div class="cr-acts"><button class="btn amber" type="button" data-act="accept" data-id="${i.id}">Accept</button>
        ${i.job && startable(i) && at.page !== "item" ? `<button class="btn" type="button" data-page="item" data-id="${i.id}">Let Alfred do it</button>` : ""}<button class="btn" type="button" data-other="${i.id}">Another time</button><button class="btn" type="button" data-act="decline" data-id="${i.id}">Decline</button></div>`;
    else if (i.owned && !i.mine && i.passto && !over) ask = `<div class="cr-acts"><button class="btn amber" type="button" data-page="item" data-id="${i.id}">Would like to hand it over</button></div>`;
    else if (i.owned && i.proposed) ask = `<p class="cr-note">${esc(who(i.who))} suggests ${when(i.proposed)}.</p><div class="cr-acts"><button class="btn amber" type="button" data-act="agree" data-id="${i.id}">Agree</button><button class="btn" type="button" data-page="item" data-id="${i.id}">Change it</button></div>`;
    else if (can("take") && !over) ask = `<div class="cr-acts"><button class="btn" type="button" data-act="take" data-id="${i.id}">I'll do it</button></div>`;
    if (i.work?.state === "asking" && at.page !== "item") ask += `<div class="cr-acts"><button class="btn amber" type="button" data-page="item" data-id="${i.id}">Answer Alfred</button></div>`;
    if (i.work?.state === "review" && at.page !== "item") ask += `<div class="cr-acts"><button class="btn amber" type="button" data-page="item" data-id="${i.id}">Review deliverable</button></div>`;
    return `<li class="cr-row${over ? " over" : ""}">${box}<button class="cr-what" type="button" data-page="item" data-id="${i.id}">
      <span class="cr-title" dir="auto">${esc(i.title)}</span>
      <span class="cr-meta">${[i.kind === "reminder" ? "Reminder" : "", i.due ? `<span class="${late ? "late" : ""}">${when(i.due)}</span>` : "", people,
        !i.mine && i.who && !over ? STATE[i.state] : i.state === "doing" ? "In progress" : "", i.checklist.length ? `${i.checklist.filter((c) => c.done).length}/${i.checklist.length}` : "",
        kit.nudged(i), i.comments.length ? `${i.comments.length} comment${i.comments.length > 1 ? "s" : ""}` : "", BUSY.includes(i.work?.state) ? `<span class="cr-live ${i.work.state}">${WORK[i.work.state]}</span>` : "", i.waiting ? "Not sent yet" : ""].filter(Boolean).join(" · ")}</span></button>${ask}</li>`;
  }
  function items() {
    if (at.page === "mine") return v.items.filter((i) => i.mine);
    if (at.page === "asked") return v.items.filter((i) => i.owned && !i.mine && i.who);
    if (at.page === "chat") return v.items.filter((i) => !i.list && i.members.includes(at.id));
    return v.items.filter((i) => i.list === at.id);
  }
  function rows(all) {
    const need = (i) => i.work?.state === "asking" || (i.mine && i.state === "offered") || kit.nudged(i) || (i.owned && !i.mine && (i.proposed || i.passto || i.state === "declined"));
    const first = all.filter(need), open = all.filter((i) => !need(i) && !OVER.includes(i.state));
    const over = all.filter((i) => OVER.includes(i.state)).sort((a, b) => b.updated - a.updated).slice(0, 30);
    return `${first.length ? `<h3>Needs your answer</h3><ul class="cr-rows ask">${first.map(row).join("")}</ul>` : ""}
      ${open.length ? `<ul class="cr-rows">${open.map(row).join("")}</ul>` : first.length ? "" : `<p class="hint cr-empty">${at.page === "asked" ? "Nothing is with anyone else right now." : "Nothing here. Add the first one above."}</p>`}
      ${over.length ? `<details class="cr-over"><summary>Finished (${over.length})</summary><ul class="cr-rows">${over.map(row).join("")}</ul></details>` : ""}`;
  }
  function addForm() {
    const l = at.page === "list" ? v.lists.find((x) => x.id === at.id) : null;
    const people = l ? l.members.map((p) => [p, who(p)]) : [[v.me.pid, "You"], ...friends().map((p) => [p.pid, p.name])];
    const pick = at.page === "asked" ? friends()[0]?.pid : l ? "" : v.me.pid;
    return `<form class="cr-add" id="cr-add"><input id="cr-title" dir="auto" maxlength="300" autocomplete="off" aria-label="What needs doing" placeholder="${at.page === "asked" ? "Ask someone to…" : "Add something to do…"}" required>
      <div class="cr-line"><label>For <select id="cr-who">${l ? `<option value="">Anyone</option>` : ""}${people.map(([p, n]) => `<option value="${esc(p)}" ${p === pick ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>
      <label>By <input id="cr-due" type="datetime-local"></label>
      <label class="cr-kind"><input id="cr-rem" type="checkbox"> Just a reminder</label>
      <label class="cr-kind" id="cr-joint" hidden><input id="cr-job" type="checkbox" checked> Our Alfreds can work on it</label><button class="btn" type="submit">Add</button></div></form>`;
  }
  function kanban(all) {
    const cols = [
      ["offered", "Waiting for yes", all.filter((i) => i.state === "offered")],
      ["open", "On the list", all.filter((i) => i.state === "open")],
      ["doing", "In progress", all.filter((i) => i.state === "doing")],
      ["done", "Done", all.filter((i) => i.state === "done").sort((a, b) => b.updated - a.updated).slice(0, 12)],
    ];
    return `<div class="cr-board cr-kanban">${cols.map(([st, label, list]) => `<section><h3>${label} (${list.length})</h3>
      ${list.map((i) => `<article class="cr-part ${st}"><button class="cr-what" type="button" data-page="item" data-id="${i.id}">
        <span class="cr-title" dir="auto">${esc(i.title)}</span>
        <span class="cr-meta">${[i.who ? esc(who(i.who)) : "Unassigned", i.due ? when(i.due) : "", i.work?.state && BUSY.includes(i.work.state) ? WORK[i.work.state] : ""].filter(Boolean).join(" · ")}</span>
      </button></article>`).join("") || `<p class="hint">—</p>`}</section>`).join("")}</div>`;
  }
  function drawItems() {
    const l = at.page === "list" ? v.lists.find((x) => x.id === at.id) : null;
    if (at.page === "list" && !l) return go("mine", "", false);
    const subParts = [
      l ? `${esc(l.members.map(who).join(", "))}${l.owned ? ` <button class="link" type="button" data-page="editlist" data-id="${l.id}">Change</button>` : ""}` : "",
      at.page === "mine" && friends().length && items().some((i) => ["open", "doing"].includes(i.state)) ? `<button class="link" type="button" data-page="handoff">Hand work over</button>` : "",
      `<button class="link" type="button" id="cr-viewmode">${viewMode === "kanban" ? "List view" : "Kanban board"}</button>`,
    ].filter(Boolean).join(" · ");
    main.innerHTML = `${top(at.page === "mine" ? "My list" : at.page === "asked" ? "Asked of others" : l.name, subParts)}
      <div class="cr-scroll">${at.page === "asked" && !friends().length ? `<p class="hint cr-empty">Add a teammate first, then ask them for something here.</p>` : addForm()}<div id="cr-items">${viewMode === "kanban" ? kanban(items()) : rows(items())}</div></div>`;
    $("cr-viewmode").onclick = () => { viewMode = viewMode === "kanban" ? "list" : "kanban"; draw(true); };
    const f = $("cr-add");
    if (f) {
      const joint = () => { const p = v.people.find((x) => x.pid === $("cr-who").value); $("cr-joint").hidden = !p?.can.includes("job") || $("cr-rem").checked; };
      $("cr-who").onchange = $("cr-rem").onchange = joint; joint();
    }
    if (f) f.onsubmit = async (e) => {
      e.preventDefault();
      const b = f.querySelector("[type=submit]"); b.disabled = true;
      const ok = await run(() => post("/api/crew/items", { title: $("cr-title").value, who: $("cr-who").value || null, due: epoch($("cr-due").value), list: l?.id,
        kind: $("cr-rem").checked ? "reminder" : "task", job: !$("cr-joint").hidden && $("cr-job").checked, tz: Intl.DateTimeFormat().resolvedOptions().timeZone }));
      b.disabled = false;
      if (ok) { f.reset(); $("cr-who").onchange(); $("cr-title").focus(); }
    };
    wire(main);
  }
  function wire(el) {
    el.querySelectorAll("[data-act]").forEach((b) => (b.onclick = () => { b.disabled = true; act(b.dataset.id, b.dataset.act, b.dataset.item ? { item: b.dataset.item, done: b.getAttribute("aria-checked") !== "true" } : {}).then((ok) => { if (!ok) b.disabled = false; }); }));
    el.querySelectorAll("[data-page]").forEach((b) => (b.onclick = () => go(b.dataset.page, b.dataset.id || "")));
    el.querySelectorAll("[data-other]").forEach((b) => (b.onclick = () => {
      const i = v.items.find((x) => x.id === b.dataset.other), box = b.parentElement;
      box.innerHTML = `<input type="datetime-local" aria-label="Another time" value="${local(i.due || v.now + 86400)}"><button class="btn amber" type="button">Suggest it</button>`;
      const [input, go2] = box.children; input.focus();
      go2.onclick = () => act(i.id, "propose", { due: epoch(input.value) });
    }));
  }
  const top = (title, sub = "", back = "") => `<header class="cr-top"><button class="icon-btn cr-back" type="button" data-page="${back || "rail"}" aria-label="Back"><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M15 5l-7 7 7 7" fill="none" stroke="currentColor" stroke-width="1.8"/></svg></button>
    <div><h2 dir="auto">${esc(title)}</h2>${sub ? `<p>${sub}</p>` : ""}</div></header>`;

  // ---------------- a task the two Alfreds do together (CrewJobs 2.0)
  const CAP_LABEL = { edit: "Edit in folders", readonly_cmd: "Read-only shell", tests: "Run tests" };
  function jobBox(i) {
    const w = i.work, other = esc(who(w?.role === "ask" ? i.who : i.by));
    if (startable(i)) {
      const projs = choices?.projects || [];
      const models = choices?.models || [];
      return `<section class="cr-joint"><h3>${w ? "Alfred stopped" : "Let Alfred do it"}</h3>${w?.q ? `<p class="hint" dir="auto">${esc(w.q)}</p>` : ""}
      <p class="hint">${choices ? `${esc(choices.brain)} works on it here. ` : ""}${i.job ? `He asks ${other}'s Alfred what's unclear, and you when it's yours to decide.` : `${other} answers his questions themselves.`} ${choices?.asks_out ? `${esc(choices.brain)} can read files on this computer without asking, so every message he sends waits for your yes, and so does every change.` : "He reads only the folders you pick, never secret-looking files; everything outside your chosen leases waits for your yes."}</p>
      <form id="cj-start" class="cr-form">
        ${projs.length ? `<fieldset><legend>Folders he may read</legend><div class="cr-caps">${projs.map((n) => `<label class="cr-chip"><input type="checkbox" class="cj-fld" value="${esc(n)}"><span>${esc(n)}</span></label>`).join("")}</div></fieldset>` : ""}
        <fieldset><legend>Scoped capability leases (optional)</legend><div class="cr-caps">
          <label class="cr-chip"><input type="checkbox" class="cj-cap" value="edit"><span>Edit inside chosen folders</span></label>
          <label class="cr-chip"><input type="checkbox" class="cj-cap" value="readonly_cmd"><span>Read-only commands</span></label>
          <label class="cr-chip"><input type="checkbox" class="cj-cap" value="tests"><span>Run local tests</span></label>
        </div></fieldset>
        ${models.length ? `<label>Model for this job<select id="cj-model"><option value="">Default (${esc(choices?.brain || "active brain")})</option>${models.map((m) => `<option value="${esc(`${m.account}\t${m.model}\t${(m.efforts || [])[0] || ""}`)}">${esc(m.account_label)} · ${esc(m.label)}</option>`).join("")}</select></label>` : ""}
        <label class="cr-opt"><input type="checkbox" id="cj-review"><span><b>Review deliverable before sending</b><br>Alfred pauses with his final report so you can review or edit it before ${other} receives it.</span></label>
        <label>Anything he should know (optional)<textarea id="cj-text" dir="auto" rows="2" maxlength="4000"></textarea></label>
        <div class="cr-acts"><button class="btn ${i.state === "offered" ? "amber" : "solid"}" type="submit">${i.state === "offered" ? "Accept and let Alfred do it" : w ? "Start again" : "Let Alfred do it"}</button></div></form>${jobLog(i, other)}</section>`;
    }
    if (!w) return i.job && !i.mine && !OVER.includes(i.state) ? `<p class="hint">Your Alfred answers ${esc(who(i.who))}'s Alfred about this one, and asks you when he can't.</p>` : "";
    const line = w.state === "working" ? esc(w.doing || "Thinking") : { waiting: `Waiting for ${other}${w.ai ? "'s Alfred" : ""}`, asking: "Needs your answer", review: "Deliverable ready for your review", done: "Finished", stopped: esc(w.q || "Stopped") }[w.state];
    const badges = [...(w.folders || []).map((f) => `📁 ${f}`), ...(w.caps || []).map((c) => `🔑 ${CAP_LABEL[c] || c}`), w.worker ? `🧠 ${w.worker.model}` : ""].filter(Boolean);
    return `<section class="cr-joint"><h3>${w.role === "do" ? `Alfred, with ${other}'s Alfred` : `Your Alfred and ${other}'s`}</h3>
      <p class="cr-now ${w.state === "review" ? "asking" : w.state}" role="status" dir="auto">${line}</p>
      ${badges.length ? `<p class="cr-note">${badges.map(esc).join(" · ")}</p>` : ""}
      ${jobLog(i, other)}
      ${w.state === "asking" ? `<p class="cr-q" dir="auto">${esc(w.q)}</p>` : ""}
      ${w.state === "review" ? `<div class="cr-review"><label>Deliverable report to ${other}<textarea id="cj-draft" dir="auto" rows="5" maxlength="4000">${esc(w.draft || "")}</textarea></label>
        <div class="cr-acts"><button class="btn amber" type="button" id="cj-approve">Approve &amp; send to ${other}</button></div></div>` : ""}
      ${w.state !== "done" ? `<form id="cj-say" class="cr-say"><textarea id="cj-word" dir="auto" rows="1" maxlength="4000" aria-label="${w.state === "review" ? "Ask Alfred to revise" : w.state === "asking" ? "Your answer" : "Tell Alfred something"}" placeholder="${w.state === "review" ? "Ask Alfred to revise his deliverable…" : w.state === "asking" ? "Your answer" : "Tell Alfred something"}" required></textarea><button class="btn ${w.state === "asking" ? "amber" : ""}" type="submit">${w.state === "review" ? "Revise" : "Send"}</button></form>` : ""}
      ${BUSY.includes(w.state) ? `<div class="cr-acts"><button class="btn" type="button" id="cj-stop">Stop Alfred</button></div>` : ""}</section>`;
  }
  function jobLog(i, other) {
    const log = jobFor === i.id && job ? job.log : [];
    const by = { us: "Your Alfred", them: `${other}'s Alfred`, me: "You" };
    return log.length ? `<ol class="cr-talk" id="cj-log">${log.map((l) => (l.by === "step" ? `<li class="step" dir="auto">${esc(l.text)}</li>` : `<li class="${l.by}"><b>${by[l.by]}</b> <small>${clock(l.at)}</small><p dir="auto">${esc(l.text)}</p></li>`)).join("")}</ol>` : "";
  }
  function wireJob(i) {
    const send = (what, data) => run(() => post(`/api/crew/jobs/${encodeURIComponent(i.id)}/${what}`, data));
    const s = $("cj-start"), t = $("cj-say"), x = $("cj-stop"), ap = $("cj-approve"), l = $("cj-log");
    if (l) l.scrollTop = l.scrollHeight;
    if (s) s.onsubmit = async (e) => {
      e.preventDefault();
      const b = s.querySelector("[type=submit]"); b.disabled = true;
      const folders = [...s.querySelectorAll(".cj-fld:checked")].map((c) => c.value);
      const caps = [...s.querySelectorAll(".cj-cap:checked")].map((c) => c.value);
      const mv = $("cj-model")?.value || "";
      const [account, model, effort] = mv ? mv.split("\t") : ["", "", ""];
      const payload = { folder: folders[0] || "", folders, caps, review: Boolean($("cj-review")?.checked), text: $("cj-text").value };
      if (account && model) payload.worker = { account, model, effort: effort || "" };
      if (!await send("start", payload)) b.disabled = false;
    };
    if (ap) ap.onclick = async () => { ap.disabled = true; if (!await send("approve", { text: $("cj-draft")?.value || "" })) ap.disabled = false; else toast("Deliverable approved and sent."); };
    if (t) t.onsubmit = async (e) => { e.preventDefault(); const text = $("cj-word").value.trim(); if (!text) return; $("cj-word").value = ""; if (!await send("say", { text }) && $("cj-word")) $("cj-word").value = text; };
    if (x) x.onclick = () => { x.disabled = true; send("stop", {}); };
  }

  function hybridBox(i) {
    if (!i.mine || i.kind !== "task" || OVER.includes(i.state) || !v.kit) return "";
    const lnk = v.kit.team_links?.[i.id];
    if (lnk) return `<section class="cr-how cr-hybrid"><p><b>Local multi-model Team Task</b> · ${esc(lnk.state)}${lnk.synced ? " · synced" : ""}</p>
      <div class="cr-acts">${openTeam && lnk.state !== "gone" ? `<button class="btn solid" type="button" id="ch-open">Open Team Task</button>` : ""}
      ${lnk.state === "done" && !lnk.synced ? `<button class="btn amber" type="button" id="ch-sync">Sync report &amp; mark done</button>` : ""}</div></section>`;
    const projs = v.kit.projects || [];
    return `<details class="cr-over cr-hybrid"><summary>Run locally as a multi-model Team Task</summary>
      <form id="ch-form" class="cr-form"><p class="hint">Splits this Crew task across multiple local AI models on your computer and feeds the final summary back to your crew.</p>
      <label>Project folder<select id="ch-proj"><option value="">Workspace root</option>${projs.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join("")}</select></label>
      <label class="cr-opt"><input type="checkbox" id="ch-auto" checked><span>Auto-mark this Crew task done when the Team Task finishes</span></label>
      <div class="cr-acts"><button class="btn solid" type="submit">Plan Team Task</button></div></form></details>`;
  }
  function wireHybrid(i) {
    const lnk = v.kit?.team_links?.[i.id];
    if ($("ch-open") && lnk && openTeam) $("ch-open").onclick = () => openTeam(lnk.tid);
    if ($("ch-sync")) $("ch-sync").onclick = async (e) => { e.target.disabled = true; if (await run(() => post("/api/crew/kit/team_sync", { id: i.id, done: true }))) toast("Synced result to crew."); else e.target.disabled = false; };
    if ($("ch-form")) $("ch-form").onsubmit = async (e) => {
      e.preventDefault();
      const b = $("ch-form").querySelector("[type=submit]"); b.disabled = true;
      const r = await run(() => post("/api/crew/kit/team_task", { id: i.id, project: $("ch-proj").value, auto_done: $("ch-auto").checked }));
      if (r?.got?.tid && openTeam) openTeam(r.got.tid);
      else if (!r) b.disabled = false;
    };
  }

  function drawItem() {
    const i = v.items.find((x) => x.id === at.id);
    if (!i) return go("mine", "", false);
    const can = (k) => i.can.includes(k), edit = can("edit");
    const l = v.lists.find((x) => x.id === i.list);
    const people = l ? l.members.map((p) => [p, who(p)]) : [[v.me.pid, "You"], ...friends().map((p) => [p.pid, p.name])];
    main.innerHTML = `${top(i.title, `${STATE[i.state]}${i.why ? `: ${esc(i.why)}` : ""} · ${i.who ? `${esc(who(i.who))}${i.by !== i.who ? `, asked by ${esc(who(i.by))}` : ""}` : "nobody has it yet"}${l ? ` · ${esc(l.name)}` : ""}`)}
      <div class="cr-scroll"><ul class="cr-rows">${row(i)}</ul>${kit.onItem(i)}${jobBox(i)}${hybridBox(i)}
      ${i.checklist.length ? `<ul class="cr-check">${i.checklist.map((c) => `<li><button class="cr-box${c.done ? " on" : ""}" type="button" role="checkbox" aria-checked="${c.done}" aria-label="${esc(c.text)}" data-act="check" data-id="${i.id}" data-item="${c.id}" ${can("check") ? "" : "disabled"}></button><span dir="auto">${esc(c.text)}</span></li>`).join("")}</ul>` : ""}
      ${edit ? `<form id="cr-edit" class="cr-form"><label>What<input id="ce-title" dir="auto" maxlength="300" value="${esc(i.title)}" required></label>
        <div class="cr-two"><label>For<select id="ce-who">${l ? `<option value="">Anyone</option>` : ""}${people.map(([p, n]) => `<option value="${esc(p)}" ${p === i.who ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>
        <label>By<input id="ce-due" type="datetime-local" value="${i.due ? local(i.due) : ""}"></label></div>
        <label>Notes<textarea id="ce-notes" dir="auto" rows="3" maxlength="4000">${esc(i.notes)}</textarea></label>
        <label>Checklist, one per line<textarea id="ce-check" dir="auto" rows="3">${esc(i.checklist.map((c) => c.text).join("\n"))}</textarea></label>
        <div class="cr-acts"><button class="btn" type="submit">Save</button></div></form>` : i.notes ? `<p class="cr-notes" dir="auto">${esc(i.notes)}</p>` : ""}
      <div class="cr-acts">${can("start") && i.state === "open" ? `<button class="btn" type="button" data-act="start" data-id="${i.id}">Start on it</button>` : ""}
        ${can("cancel") && !OVER.includes(i.state) ? `<button class="btn" type="button" data-act="cancel" data-id="${i.id}">Cancel it</button>` : ""}
        ${can("delete") ? `<button class="btn danger" type="button" data-act="delete" data-id="${i.id}">Delete</button>` : ""}</div>
      <h3>Comments</h3><ul class="cr-comments">${i.comments.map((c) => `<li><b dir="auto">${esc(who(c.by))}</b> <small>${when(c.at)}</small><p dir="auto">${esc(c.text)}</p></li>`).join("")}</ul>
      <form id="cr-comment" class="cr-say"><input id="cc-text" dir="auto" maxlength="1000" autocomplete="off" aria-label="Comment" placeholder="Add a comment" required><button class="btn" type="submit">Send</button></form></div>`;
    wire(main); wireJob(i); wireHybrid(i); kit.wireItem(i);
    $("cr-comment").onsubmit = async (e) => { e.preventDefault(); const t = $("cc-text").value; $("cc-text").value = ""; if (!await act(i.id, "comment", { text: t })) $("cc-text").value = t; };
    if (edit) $("cr-edit").onsubmit = (e) => {
      e.preventDefault();
      const texts = $("ce-check").value.split("\n").map((s) => s.trim()).filter(Boolean), left = [...i.checklist];
      const checklist = texts.map((t) => { const n = left.findIndex((c) => c.text === t); return n < 0 ? { text: t } : left.splice(n, 1)[0]; });
      const fields = { title: $("ce-title").value, notes: $("ce-notes").value, checklist, who: $("ce-who").value || null };
      if ($("ce-due").value !== (i.due ? local(i.due) : "")) fields.due = epoch($("ce-due").value);
      act(i.id, "edit", { fields }).then((ok) => ok && toast("Saved"));
    };
  }

  // ---------------- one person
  function drawChat() {
    const p = v.people.find((x) => x.pid === at.id && ["friend", "asked"].includes(x.state));
    if (!p) return go("mine", "", false);
    const open = items().filter((i) => !OVER.includes(i.state));
    const pt = presTag(p.presence);
    const seen = p.state === "asked" ? "Waiting for them to say yes" : `${p.online ? `Online, ${p.route === "hub" ? "through the hub" : "directly"}` : p.heard ? `Last seen ${when(p.heard)}` : "Offline"}${pt ? ` · ${pt}` : ""}`;
    let day = "";
    main.innerHTML = `${top(p.name, `${seen} <button class="link" type="button" data-page="person" data-id="${p.pid}">Settings</button>`)}
      ${open.length ? `<details class="cr-between" ${at.between ? "open" : ""}><summary>${open.length} between you</summary><ul class="cr-rows">${open.map(row).join("")}</ul></details>` : ""}
      <div class="cr-msgs" id="cr-msgs" role="log">${(msgsFor === p.pid ? msgs : []).map((m) => {
        const mine = m.by === v.me.pid, d = new Date(m.at * 1000).toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
        const sep = d !== day ? `<p class="cr-day">${esc((day = d))}</p>` : "";
        return `${sep}<div class="cr-msg${mine ? " mine" : ""}">${m.file ? `<button class="cr-file" type="button" data-file="${esc(m.id)}"><b dir="auto">${esc(m.file.name)}</b><span>${size(m.file.size)} · Save</span></button>` : ""}
          ${m.text ? `<p dir="auto">${esc(m.text)}</p>` : ""}<small>${m.alfred ? "Sent by Alfred · " : ""}${clock(m.at)}${mine ? ` · ${TICK[m.state] || ""}` : ""}</small></div>`;
      }).join("") || `<p class="hint cr-empty">${p.state === "asked" ? "You can write once they've said yes." : msgsFor === p.pid ? "No messages yet." : "Opening…"}</p>`}</div>
      <form id="cr-say" class="cr-say"><label class="icon-btn" title="Send a file"><input type="file" id="cs-file" aria-label="Send a file" ${p.state === "friend" ? "" : "disabled"}><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M12 5v14M5 12h14" fill="none" stroke="currentColor" stroke-width="1.8"/></svg></label>
        <textarea id="cs-text" dir="auto" rows="1" maxlength="8000" aria-label="Message" placeholder="Write to ${esc(p.name)}" ${p.state === "friend" ? "" : "disabled"}></textarea><button class="btn" type="submit" ${p.state === "friend" ? "" : "disabled"}>Send</button></form>`;
    wire(main);
    const d = main.querySelector(".cr-between"); if (d) d.ontoggle = () => (at.between = d.open);
    main.querySelectorAll("[data-file]").forEach((b) => (b.onclick = () => { const m = msgs.find((x) => x.id === b.dataset.file); getFile({ id: m.id, name: m.file.name, mime: m.file.mime || "" }, b.querySelector("span")); }));
    const el = $("cr-msgs"); el.scrollTop = el.scrollHeight;
    if (p.unread && !document.hidden) post(`/api/crew/people/${p.pid}/read`).catch(() => {});
    const t = $("cs-text");
    t.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(hover: hover)").matches) { e.preventDefault(); $("cr-say").requestSubmit(); } };
    $("cr-say").onsubmit = async (e) => {
      e.preventDefault(); const text = t.value.trim(); if (!text) return;
      t.value = ""; if (!await run(() => post(`/api/crew/people/${p.pid}/say`, { text })) && $("cs-text")) $("cs-text").value = text;
    };
    $("cs-file").onchange = async (e) => {
      const f = e.target.files[0]; if (!f) return;
      if (f.size > 15 * 1024 * 1024) return toast("Files up to 15 MB");
      toast("Sending the file…");
      await run(() => json(`/api/crew/people/${p.pid}/file`, { method: "POST", body: f, headers: { "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(f.name) } }));
    };
  }
  function drawPerson() {
    const p = v.people.find((x) => x.pid === at.id); if (!p) return go("mine", "", false);
    main.innerHTML = `${top(p.name, "", "chat")}<div class="cr-scroll">
      <label class="cr-opt"><input type="checkbox" id="cp-auto" ${p.auto ? "checked" : ""}><span><b>Accept what they ask without asking me</b><br>Their tasks and reminders go straight onto your list and ring.</span></label>
      <label class="cr-opt"><input type="checkbox" id="cp-jobs" ${p.jobs ? "checked" : ""}><span><b>Let Alfred start on their tasks by himself</b><br>When they offer a task to both Alfreds, yours accepts it and begins, without a project folder. Commands and changes still wait for your yes.</span></label>
      ${p.can.includes("job") ? "" : `<p class="hint">${esc(p.name)}'s Alfred needs an update before the two Alfreds can work together.</p>`}
      <h3>Safety code</h3><p class="cr-bigcode" dir="ltr">${p.code}</p><p class="hint">Read it to each other once. If ${esc(p.name)} sees the same numbers, nobody is in between.</p>
      <p class="hint">${esc(p.name)} can send you messages, files, tasks and reminders. They can't open your computer or see anything you haven't shared. Their Alfred reaches yours only about a task you offered to both, or one you let Alfred do.</p>
      <div class="cr-acts"><button class="btn danger" type="button" id="cp-out">Remove from the crew</button></div></div>`;
    main.querySelector("[data-page]").dataset.id = p.pid; wire(main);
    $("cp-auto").onchange = (e) => run(() => post(`/api/crew/people/${p.pid}/trust`, { auto: e.target.checked }));
    $("cp-jobs").onchange = (e) => run(() => post(`/api/crew/people/${p.pid}/trust`, { jobs: e.target.checked }));
    const b = $("cp-out"); b.onclick = async () => {
      if (!b.dataset.sure) { b.dataset.sure = 1; b.textContent = `Really remove ${p.name}?`; return; }
      if (await run(() => post(`/api/crew/people/${p.pid}/remove`))) go("mine");
    };
  }

  // ---------------- group channels, war rooms & shared runbooks
  function drawRoom() {
    const r = rooms().find((x) => x.id === at.id);
    if (!r) return go("now", "", false);
    let day = "";
    const membersTxt = r.members.map((p) => who(p)).join(", ");
    main.innerHTML = `${top((r.kind === "warroom" ? "⚡ " : "") + r.name,
      `${esc(r.topic ? r.topic + " · " : "")}${esc(membersTxt)}${r.owned ? ` <button class="link" type="button" data-page="editroom" data-id="${esc(r.id)}">Settings</button>` : ""}`)}
      <div class="cr-msgs" id="cr-msgs" role="log">${(roomFor === r.id ? roomMsgs : []).map((m) => {
        const mine = m.by === v.me.pid, d = new Date(m.at * 1000).toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
        const sep = d !== day ? `<p class="cr-day">${esc((day = d))}</p>` : "";
        return `${sep}<div class="cr-msg${mine ? " mine" : ""}${m.system ? " sys" : ""}">
          ${mine ? "" : `<small><b dir="auto">${esc(m.name || who(m.by))}</b></small>`}
          <p dir="auto">${esc(m.text)}</p>
          <small>${m.alfred ? "Sent by Alfred · " : ""}${clock(m.at)}</small></div>`;
      }).join("") || `<p class="hint cr-empty">${roomFor === r.id ? "No messages in this room yet." : "Opening…"}</p>`}</div>
      <form id="cr-roomsay" class="cr-say">
        <textarea id="crs-text" dir="auto" rows="1" maxlength="8000" aria-label="Message" placeholder="Message ${esc(r.name)}"></textarea>
        <button class="btn" type="submit">Send</button></form>`;
    wire(main);
    const el = $("cr-msgs"); el.scrollTop = el.scrollHeight;
    if (r.unread && !document.hidden) post(`/api/crew/rooms/${encodeURIComponent(r.id)}/read`).catch(() => {});
    const t = $("crs-text");
    t.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(hover: hover)").matches) { e.preventDefault(); $("cr-roomsay").requestSubmit(); } };
    $("cr-roomsay").onsubmit = async (e) => {
      e.preventDefault(); const text = t.value.trim(); if (!text) return;
      t.value = ""; if (!await run(() => post(`/api/crew/rooms/${encodeURIComponent(r.id)}/say`, { text })) && $("crs-text")) $("crs-text").value = text;
    };
  }

  function drawRoomForm() {
    const r = at.page === "editroom" ? rooms().find((x) => x.id === at.id) : null;
    main.innerHTML = `${top(r ? r.name : "New channel", "", r ? "room" : "now")}<form class="cr-scroll cr-form" id="crm-form">
      <label>Channel name<input id="crm-name" dir="auto" maxlength="60" placeholder="#ops" value="${esc(r?.name || "")}" required></label>
      <label>Topic (optional)<input id="crm-topic" dir="auto" maxlength="200" placeholder="Deployments, alerts and quick syncs" value="${esc(r?.topic || "")}"></label>
      ${r ? "" : `<label class="cr-opt"><input type="checkbox" id="crm-war"><span><b>Incident War Room</b><br>Highlights the room in amber and rings members when opened.</span></label>`}
      <fieldset><legend>Members</legend>${friends().map((p) => `<label class="cr-opt"><input type="checkbox" value="${p.pid}" ${!r || r.members.includes(p.pid) ? "checked" : ""}><span dir="auto">${esc(p.name)}</span></label>`).join("")}</fieldset>
      <div class="cr-acts"><button class="btn solid" type="submit">${r ? "Save" : "Create channel"}</button>${r ? `<button class="btn danger" type="button" id="crm-del">Delete channel</button>` : ""}</div></form>`;
    if (r) main.querySelector("[data-page]").dataset.id = r.id;
    wire(main);
    $("crm-form").onsubmit = async (e) => {
      e.preventDefault();
      const members = [...main.querySelectorAll("fieldset :checked")].map((c) => c.value);
      const payload = { name: $("crm-name").value, topic: $("crm-topic").value, members, ...(r ? {} : { kind: $("crm-war").checked ? "warroom" : "channel" }) };
      const res = await run(() => post(r ? `/api/crew/rooms/${encodeURIComponent(r.id)}` : "/api/crew/rooms", payload));
      if (res) go("room", r ? r.id : res.id);
    };
    if (r) $("crm-del").onclick = async (e) => {
      if (!e.target.dataset.sure) { e.target.dataset.sure = 1; e.target.textContent = "Really delete for everyone?"; return; }
      if (await run(() => post(`/api/crew/rooms/${encodeURIComponent(r.id)}`, { delete: true }))) go("now");
    };
  }

  function drawSkills() {
    const shared = v.skills || [];
    const mine = localSkills || [];
    main.innerHTML = `${top("Crew runbooks", "Shared Alfred skills for the whole team")}<div class="cr-scroll">
      <p class="hint">Share any runbook or skill with your crew. Teammates review and accept it once; then their Alfred automatically uses it too.</p>
      ${shared.length ? `<ul class="cr-comments">${shared.map((s) => `<li>
        <small>${s.owned ? "Shared by you" : `From ${esc(s.by_name)}`}${s.accepted ? " · Installed" : " · Waiting for your yes"}</small>
        <p><b dir="ltr">${esc(s.name)}</b> — <span dir="auto">${esc(s.description)}</span></p>
        <details><summary>Read runbook</summary><pre class="cr-cmd" dir="auto">${esc(s.guide)}</pre></details>
        <div class="cr-acts">${!s.accepted ? `<button class="btn amber" type="button" data-skacc="${esc(s.id)}">Accept &amp; install</button>` : ""}
          <button class="btn danger" type="button" data-skrm="${esc(s.id)}">${s.owned ? "Unshare" : "Dismiss"}</button></div></li>`).join("")}</ul>` : `<p class="hint cr-empty">No shared runbooks yet.</p>`}
      ${friends().length ? `<form id="cr-skform" class="cr-form cr-how"><h3>Share a runbook with the crew</h3>
        ${mine.length ? `<label>Copy from one of your skills (optional)<select id="csk-pick"><option value="">Write a new one…</option>${mine.map((s) => `<option value="${esc(s.name)}">${esc(s.name)} — ${esc(s.description.slice(0, 60))}</option>`).join("")}</select></label>` : ""}
        <label>Name<input id="csk-name" dir="ltr" maxlength="60" placeholder="deploy-shop" required></label>
        <label>When Alfred should use it<input id="csk-desc" dir="auto" maxlength="200" placeholder="Deploying the shop service safely to production" required></label>
        <label>Steps (Markdown)<textarea id="csk-guide" dir="auto" rows="4" maxlength="16000" required></textarea></label>
        <fieldset><legend>Share with</legend>${friends().map((p) => `<label class="cr-opt"><input type="checkbox" class="csk-m" value="${p.pid}" checked><span dir="auto">${esc(p.name)}</span></label>`).join("")}</fieldset>
        <div class="cr-acts"><button class="btn solid" type="submit">Share runbook</button></div></form>` : ""}
    </div>`;
    wire(main);
    main.querySelectorAll("[data-skacc]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/skills/${encodeURIComponent(b.dataset.skacc)}/accept`)).then((ok) => ok && toast("Runbook installed to Alfred's skills.")); }));
    main.querySelectorAll("[data-skrm]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/skills/${encodeURIComponent(b.dataset.skrm)}/remove`)); }));
    const pick = $("csk-pick");
    if (pick) pick.onchange = () => {
      const s = mine.find((x) => x.name === pick.value);
      if (!s) return;
      $("csk-name").value = s.name; $("csk-desc").value = s.description; $("csk-guide").value = s.guide;
    };
    const f = $("cr-skform");
    if (f) f.onsubmit = async (e) => {
      e.preventDefault();
      const members = [...main.querySelectorAll(".csk-m:checked")].map((c) => c.value);
      if (!members.length) return toast("Choose at least one teammate");
      const ok = await run(() => post("/api/crew/skills", { name: $("csk-name").value, description: $("csk-desc").value, guide: $("csk-guide").value, members }));
      if (ok) { toast("Runbook shared."); f.reset(); }
    };
  }

  // ---------------- lists and invitations
  function drawListForm() {
    const l = at.page === "editlist" ? v.lists.find((x) => x.id === at.id) : null;
    main.innerHTML = `${top(l ? l.name : "New shared list")}<form class="cr-scroll cr-form" id="cl-form"><label>Name<input id="cl-name" dir="auto" maxlength="60" value="${esc(l?.name || "")}" required></label>
      <fieldset><legend>Who's in it</legend>${friends().map((p) => `<label class="cr-opt"><input type="checkbox" value="${p.pid}" ${l?.members.includes(p.pid) ? "checked" : ""}><span dir="auto">${esc(p.name)}</span></label>`).join("")}</fieldset>
      <p class="hint">Everyone in the list sees and adds to all of it.</p>
      <div class="cr-acts"><button class="btn" type="submit">${l ? "Save" : "Make the list"}</button>${l ? `<button class="btn danger" type="button" id="cl-del">Delete the list</button>` : ""}</div></form>`;
    wire(main);
    $("cl-form").onsubmit = async (e) => {
      e.preventDefault();
      const members = [...main.querySelectorAll("fieldset :checked")].map((c) => c.value);
      const r = await run(() => post(l ? `/api/crew/lists/${l.id}` : "/api/crew/lists", { name: $("cl-name").value, members }));
      if (r) go("list", l ? l.id : r.id);
    };
    if (l) $("cl-del").onclick = async (e) => {
      if (!e.target.dataset.sure) { e.target.dataset.sure = 1; e.target.textContent = "Really delete it, for everyone?"; return; }
      if (await run(() => post(`/api/crew/lists/${l.id}`, { delete: true }))) go("mine");
    };
  }
  function drawInvite() {
    const myRooms = rooms().filter((r) => r.owned);
    const myLists = v.lists.filter((l) => l.owned);
    main.innerHTML = `${top("Add a teammate or Squad")}<div class="cr-scroll cr-form">
      <form id="ci-name"><label>Your name, as they'll see it<span class="cr-line"><input id="cn-name" dir="auto" maxlength="60" value="${esc(v.me.name)}" required><button class="btn" type="submit">Save</button></span></label></form>
      <h3>Invite someone</h3>
      <label class="cr-opt"><input type="checkbox" id="ci-sqon"><span><b>Squad invitation (multi-use)</b><br>Let several teammates join with one link and automatically add them to chosen channels and shared lists once you approve them.</span></label>
      <div id="ci-sqbox" class="cr-form" hidden>
        <div class="cr-two"><label>Squad name<input id="ci-sqname" dir="auto" maxlength="60" placeholder="Core Platform"></label>
        <label>Max people<input id="ci-squses" type="number" min="2" max="50" value="10"></label></div>
        ${myRooms.length ? `<fieldset><legend>Auto-add to channels</legend>${myRooms.map((r) => `<label class="cr-opt"><input type="checkbox" class="ci-sqr" value="${esc(r.id)}" checked><span dir="auto">${esc(r.name)}</span></label>`).join("")}</fieldset>` : ""}
        ${myLists.length ? `<fieldset><legend>Auto-add to shared lists</legend>${myLists.map((l) => `<label class="cr-opt"><input type="checkbox" class="ci-sql" value="${esc(l.id)}" checked><span dir="auto">${esc(l.name)}</span></label>`).join("")}</fieldset>` : ""}
      </div>
      <div id="ci-mine"><button class="btn solid" type="button" id="ci-make">Make an invitation</button></div>
      <h3>Got an invitation?</h3><form id="ci-look"><label>Paste it here<textarea id="ci-link" dir="ltr" rows="3" required></textarea></label><div class="cr-acts"><button class="btn" type="submit">Look at it</button></div></form>
      <div id="ci-seen"></div></div>`;
    wire(main);
    $("ci-sqon").onchange = () => ($("ci-sqbox").hidden = !$("ci-sqon").checked);
    $("ci-name").onsubmit = (e) => { e.preventDefault(); run(() => post("/api/crew/name", { name: $("cn-name").value })).then((ok) => ok && toast("Saved")); };
    $("ci-make").onclick = async (e) => {
      e.target.disabled = true;
      try {
        const sq = $("ci-sqon").checked;
        const payload = sq ? {
          squad: $("ci-sqname").value.trim() || "Squad",
          uses: +$("ci-squses").value || 10,
          rooms: [...main.querySelectorAll(".ci-sqr:checked")].map((c) => c.value),
          lists: [...main.querySelectorAll(".ci-sql:checked")].map((c) => c.value),
        } : {};
        const inv = await post("/api/crew/invite", payload);
        $("ci-mine").innerHTML = `<div class="cr-qr">${inv.qr}</div><p class="hint">${sq ? `Squad link for up to ${inv.uses} teammates (valid 2 days). You still say yes before anyone is in, then they auto-join your chosen channels and lists.` : "Send it to one person. It works once, for two days, and you still say yes before they're in."}</p>
          <div class="cr-acts"><button class="btn solid" type="button" id="ci-copy">Copy the invitation</button></div>`;
        const svg = $("ci-mine").querySelector("svg");
        if (svg && !svg.getAttribute("viewBox")) svg.setAttribute("viewBox", `0 0 ${parseFloat(svg.getAttribute("width"))} ${parseFloat(svg.getAttribute("height"))}`);
        $("ci-copy").onclick = () => copy(inv.link);
      } catch (err) { toast(err.message); e.target.disabled = false; }
    };
    $("ci-look").onsubmit = async (e) => {
      e.preventDefault(); const link = $("ci-link").value;
      try {
        const p = await post("/api/crew/look", { link });
        $("ci-seen").innerHTML = p.known ? `<p class="hint">You and ${esc(p.name)} are already connected.</p>` : `<section class="cr-ask"><p>This is from <b dir="auto">${esc(p.name)}</b>${p.squad ? ` (${esc(p.squad)})` : ""}.</p><p class="cr-code">Safety code <span dir="ltr">${p.code}</span></p>
          <div class="cr-acts"><button class="btn amber" type="button" id="ci-join">Join ${esc(p.name)}'s crew</button></div></section>`;
        if (!p.known) $("ci-join").onclick = async (ev) => { ev.target.disabled = true; if (await run(() => post("/api/crew/join", { link }))) { toast("Asked. They'll say yes on their side."); go("chat", p.pid); } else ev.target.disabled = false; };
      } catch (err) { $("ci-seen").innerHTML = `<p class="hint bad" role="alert">${esc(err.message)}</p>`; }
    };
  }

  const kit = makeKit({ view: () => v, post, run, esc, who, friends, when, clock, top, go, wire, toast, main, openTeam });

  // ---------------- drawing without losing what's being typed
  const PAGES = { now: drawNow, mine: drawItems, asked: drawItems, list: drawItems, item: drawItem, chat: drawChat, person: drawPerson,
    room: drawRoom, newroom: drawRoomForm, editroom: drawRoomForm, skills: drawSkills, newlist: drawListForm, editlist: drawListForm, invite: drawInvite,
    handoff: () => kit.drawHandoff(), ask: () => kit.drawAsk(), keys: () => kit.drawKeys(), key: () => kit.drawKey(at.id), duty: () => kit.drawDuty(), standup: () => kit.drawStandup(), missions: () => kit.drawMissions(), mission: () => kit.drawMission(at.id) };
  function draw(fresh = false) {
    root.classList.toggle("at-rail", at.page === "rail");
    const { now, ...rest } = v, sig = JSON.stringify([rest, at.page, at.id, viewMode, at.page === "chat" ? msgs : at.page === "room" ? roomMsgs : at.page === "item" ? [job, choices] : 0, Math.floor(now / 60)]);
    if (!fresh && (sig === drawn || root.querySelector(".holding"))) return;   // a finger is on a button: later
    drawn = sig;
    drawRail();
    if (at.page === "rail") { main.innerHTML = ""; return; }
    const page = PAGES[at.page];
    if (fresh) { page(); return; }
    if (["invite", "newlist", "editlist", "newroom", "editroom", "person", "handoff", "standup"].includes(at.page)) return;   // forms: nothing in them changes by itself
    const active = main.contains(document.activeElement) ? document.activeElement.id : "";
    const kept = [...main.querySelectorAll("input[id], textarea[id], select[id]")].filter((e) => e.type !== "file")
      .map((e) => [e.id, e.type === "checkbox" ? e.checked : e.value, e.defaultValue, e.selectionStart]);
    const opened = main.querySelector(".cr-over")?.open, rota = [...main.querySelectorAll(".cr-rota li")].map((x) => x.dataset.pid);
    const scroll = main.querySelector(".cr-scroll")?.scrollTop, old = $("cr-msgs"), up = old && old.scrollHeight - old.scrollTop - old.clientHeight > 80 ? old.scrollTop : null;
    page();
    for (const [id, val, was, caret] of kept) {
      const e = $(id); if (!e || !main.contains(e)) continue;
      if (e.type === "checkbox") e.checked = val; else if (e.tagName === "SELECT" || val !== was) e.value = val;
      if (id === active) { e.focus({ preventScroll: true }); try { e.setSelectionRange(caret, caret); } catch {} }
    }
    for (const pid of rota) { const li = main.querySelector(`.cr-rota li[data-pid="${pid}"]`); if (li) li.parentElement.append(li); }
    if (opened) { const d = main.querySelector(".cr-over"); if (d) d.open = true; }
    if (scroll) { const s = main.querySelector(".cr-scroll"); if (s) s.scrollTop = scroll; }
    if (up !== null && $("cr-msgs")) $("cr-msgs").scrollTop = up;
  }
  async function go(page, id = "", fetch = true) {
    if (page === "rail" && !matchMedia("(max-width: 800px)").matches) page = "now";
    at = { page, id };
    if (page === "chat" && msgsFor !== id) msgs = [];
    if (page === "room" && roomFor !== id) roomMsgs = [];
    draw(true);
    if (["chat", "room", "item", "skills"].includes(page) && fetch) await quietly();
  }

  function close() { root.hidden = true; clearInterval(timer); }
  $("crew-close").onclick = close;
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !root.hidden && $("sheet").hidden && !e.defaultPrevented) close(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && !root.hidden) quietly(); });
  return {
    async open(page = "", id = "") {
      root.hidden = false; clearInterval(timer); timer = setInterval(quietly, 30000);
      main.innerHTML = `<p class="hint cr-empty">Opening…</p>`;
      try { await load(); } catch (e) { main.innerHTML = `<p class="hint cr-empty">${esc(e.message)}</p>`; return; }
      go(page || (matchMedia("(max-width: 800px)").matches ? "rail" : nowCount() > 0 ? "now" : "mine"), id);
      $("crew-close").focus({ preventScroll: true });
    },
    close, changed: quietly, showing: (ev) => !root.hidden && !document.hidden && ((at.page === "chat" && at.id === ev.pid) || (at.page === "room" && at.id === ev.room)),
    reset: () => { close(); v = null; msgs = []; msgsFor = ""; roomMsgs = []; roomFor = ""; localSkills = null; drawn = ""; onCount(0); },
  };
}
