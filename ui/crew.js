// The crew (core/alfredo/crew.py): teammates' Alfreds. Who's there, what's on whose list, and talking to them.
// One full-screen board, #crew: a rail (your list, asked of others, shared lists, people) and the chosen one beside it.
// On a narrow screen the rail is the first page and the rest opens over it.

import { makeKit } from "./crewkit.js";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const OVER = ["done", "cancelled"];
const WORK = { working: "Alfred is on it", waiting: "The Alfreds are talking", asking: "Alfred needs your answer" };
const STATE = { offered: "Waiting for a yes", open: "On the list", doing: "In progress", done: "Done", declined: "Said no", cancelled: "Cancelled" };
const BUSY = ["working", "waiting", "asking"];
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

export function makeCrew({ api, getFile, toast, copy, onCount }) {
  const root = $("crew"), rail = $("crew-rail"), main = $("crew-main");
  let v = null, at = { page: "mine" }, msgs = [], msgsFor = "", job = null, jobFor = "", choices = null, timer = 0, loading = null, again = false, drawn = "";

  const json = async (path, opt) => {
    const r = await api(path, opt).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't reach the computer. Check the connection and try again.");
    return j;
  };
  const post = (path, data = {}) => json(path, { method: "POST", body: JSON.stringify(data) });
  const act = (id, what, data) => run(() => post(`/api/crew/items/${encodeURIComponent(id)}/${what}`, data));
  async function run(fn) { try { const r = await fn(); await load(); return r ?? true; } catch (e) { toast(e.message); return null; } }

  const who = (pid) => (pid === v.me.pid ? "You" : v.people.find((p) => p.pid === pid)?.name || v.lists.find((l) => l.names[pid])?.names[pid] || "Someone");
  const friends = () => v.people.filter((p) => p.state === "friend");
  const offers = () => v.items.filter((i) => i.mine && i.state === "offered");
  const answers = () => v.items.filter((i) => i.owned && !i.mine && (i.proposed || i.passto || i.state === "declined"));
  const asks = () => v.items.filter((i) => i.work?.state === "asking");
  const startable = (i) => i.mine && i.by !== v.me.pid && i.kind === "task" && !OVER.includes(i.state) && !BUSY.includes(i.work?.state) && friends().some((p) => p.pid === i.by);
  const asking = () => v.people.filter((p) => p.state === "asking");
  const initial = (n) => esc([...String(n).trim()][0]?.toUpperCase() || "?");
  const face = (p) => `<i class="cr-face${p.online ? " on" : ""}" aria-hidden="true">${initial(p.name)}</i>`;

  // ---------------- what's new, from the computer
  async function load() {
    if (loading) { again = true; return loading; }
    loading = (async () => {
      do {
        again = false;
        v = await json("/api/crew");
        if (at.page === "chat" && !root.hidden) { msgs = (await json(`/api/crew/people/${at.id}/messages`)).items; msgsFor = at.id; }
        if (at.page === "item" && !root.hidden) {
          const i = v.items.find((x) => x.id === at.id), id = at.id;
          job = i?.work ? await json(`/api/crew/jobs/${id}`).catch(() => null) : null; jobFor = id;
          if (i && startable(i) && !choices) choices = await json("/api/crew/jobs").catch(() => null);
        }
      } while (again);
    })();
    try { await loading; } finally { loading = null; }
    onCount(kit.count() + asking().length + offers().length + answers().length + asks().length + friends().reduce((n, p) => n + p.unread, 0));
    if (!root.hidden) draw();
  }
  const quietly = () => load().catch(() => {});

  // ---------------- the rail
  function drawRail() {
    const open = v.items.filter((i) => !OVER.includes(i.state));
    const mine = open.filter((i) => i.mine), asked = open.filter((i) => i.owned && !i.mine && i.who);
    const tab = (page, id, words, n, hot = 0) => `<button type="button" class="cr-tab" data-page="${page}" data-id="${esc(id)}" ${at.page === page && (at.id || "") === id ? 'aria-current="page"' : ""}>
      <span dir="auto">${esc(words)}</span>${hot ? `<b class="cr-hot">${hot}</b>` : n ? `<small>${n}</small>` : ""}</button>`;
    rail.innerHTML = `${kit.urgent()}
      ${asking().map((p) => `<section class="cr-ask"><p><b dir="auto">${esc(p.name)}</b> wants to join your crew.</p>
        <p class="cr-code">Safety code <span dir="ltr">${p.code}</span></p>
        <div class="cr-acts"><button class="btn amber" type="button" data-yes="${p.pid}">Let them in</button><button class="btn" type="button" data-no="${p.pid}">No</button></div></section>`).join("")}
      <nav aria-label="Lists">${tab("mine", "", "My list", mine.length, offers().length + asks().filter((i) => i.mine).length)}${tab("asked", "", "Asked of others", asked.length, answers().length + asks().filter((i) => !i.mine).length)}
      ${v.lists.map((l) => tab("list", l.id, l.name, open.filter((i) => i.list === l.id).length)).join("")}</nav>
      ${friends().length ? `<button class="link cr-new" type="button" data-page="newlist">New shared list</button>` : ""}
      ${kit.tabs(tab)}
      <h3>People</h3>
      <div class="cr-people">${v.people.filter((p) => ["friend", "asked"].includes(p.state)).map((p) => `<button type="button" class="cr-person" data-page="chat" data-id="${p.pid}" ${at.page === "chat" && at.id === p.pid ? 'aria-current="page"' : ""}>
        ${face(p)}<span class="cr-pname" dir="auto">${esc(p.name)}</span>${p.unread ? `<b class="cr-hot msg">${p.unread}</b>` : ""}
        <span class="cr-last" dir="auto">${p.state === "asked" ? "Waiting for them to say yes" : p.last ? esc((p.last.mine ? "You: " : "") + p.last.text) : p.online ? "Online" : "Say hello"}</span></button>`).join("") || `<p class="hint">Nobody yet. Invite a teammate, or paste the invitation they sent you.</p>`}</div>
      <button class="btn cr-invite" type="button" data-page="invite">Add a teammate</button>
      ${v.split ? `<p class="hint">Alfred on ${esc(v.split)} has a crew of its own, so the two aren't joined. Remove the teammates on one of them to share a crew.</p>` : ""}
      ${v.hub.state === "needs_key" ? `<p class="hint">Without your Alfred key, teammates are only reachable on the same network or VPN. Add it under Accounts and usage.</p>`
        : v.hub.state === "error" ? `<p class="hint">Can't reach the hub now. Teammates on your network or VPN still work.</p>` : ""}`;
    kit.wireAll(rail);
    rail.querySelectorAll("[data-page]").forEach((b) => (b.onclick = () => go(b.dataset.page, b.dataset.id || "")));
    rail.querySelectorAll("[data-yes]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/people/${b.dataset.yes}/accept`)); }));
    rail.querySelectorAll("[data-no]").forEach((b) => (b.onclick = () => { b.disabled = true; run(() => post(`/api/crew/people/${b.dataset.no}/remove`)); }));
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
  function drawItems() {
    const l = at.page === "list" ? v.lists.find((x) => x.id === at.id) : null;
    if (at.page === "list" && !l) return go("mine", "", false);
    main.innerHTML = `${top(at.page === "mine" ? "My list" : at.page === "asked" ? "Asked of others" : l.name,
      l ? `${esc(l.members.map(who).join(", "))}${l.owned ? ` <button class="link" type="button" data-page="editlist" data-id="${l.id}">Change</button>` : ""}` : at.page === "mine" && friends().length && items().some((i) => ["open", "doing"].includes(i.state)) ? `<button class="link" type="button" data-page="handoff">Hand work over</button>` : "")}
      <div class="cr-scroll">${at.page === "asked" && !friends().length ? `<p class="hint cr-empty">Add a teammate first, then ask them for something here.</p>` : addForm()}<div id="cr-items">${rows(items())}</div></div>`;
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

  // ---------------- a task the two Alfreds do together
  function jobBox(i) {
    const w = i.work, other = esc(who(w?.role === "ask" ? i.who : i.by));
    if (startable(i)) return `<section class="cr-joint"><h3>${w ? "Alfred stopped" : "Let Alfred do it"}</h3>${w?.q ? `<p class="hint" dir="auto">${esc(w.q)}</p>` : ""}
      <p class="hint">${choices ? `${esc(choices.brain)} works on it here. ` : ""}${i.job ? `He asks ${other}'s Alfred what's unclear, and you when it's yours to decide.` : `${other} answers his questions themselves.`} ${choices?.asks_out ? `${esc(choices.brain)} can read files on this computer without asking, so every message he sends waits for your yes, and so does every change.` : "He can only read the folder you pick, and every command or change waits for your yes."}</p>
      <form id="cj-start" class="cr-form"><label>Folder he may read<select id="cj-folder"><option value="">None</option>${(choices?.projects || []).map((n) => `<option>${esc(n)}</option>`).join("")}</select></label>
      <label>Anything he should know (optional)<textarea id="cj-text" dir="auto" rows="2" maxlength="4000"></textarea></label>
      <div class="cr-acts"><button class="btn ${i.state === "offered" ? "amber" : "solid"}" type="submit">${i.state === "offered" ? "Accept and let Alfred do it" : w ? "Start again" : "Let Alfred do it"}</button></div></form>${jobLog(i, other)}</section>`;
    if (!w) return i.job && !i.mine && !OVER.includes(i.state) ? `<p class="hint">Your Alfred answers ${esc(who(i.who))}'s Alfred about this one, and asks you when he can't.</p>` : "";
    const line = w.state === "working" ? esc(w.doing || "Thinking") : { waiting: `Waiting for ${other}${w.ai ? "'s Alfred" : ""}`, asking: "Needs your answer", done: "Finished", stopped: esc(w.q || "Stopped") }[w.state];
    return `<section class="cr-joint"><h3>${w.role === "do" ? `Alfred, with ${other}'s Alfred` : `Your Alfred and ${other}'s`}</h3><p class="cr-now ${w.state}" role="status" dir="auto">${line}</p>${jobLog(i, other)}
      ${w.state === "asking" ? `<p class="cr-q" dir="auto">${esc(w.q)}</p>` : ""}
      ${w.state !== "done" ? `<form id="cj-say" class="cr-say"><textarea id="cj-word" dir="auto" rows="1" maxlength="4000" aria-label="${w.state === "asking" ? "Your answer" : "Tell Alfred something"}" placeholder="${w.state === "asking" ? "Your answer" : "Tell Alfred something"}" required></textarea><button class="btn ${w.state === "asking" ? "amber" : ""}" type="submit">Send</button></form>` : ""}
      ${BUSY.includes(w.state) ? `<div class="cr-acts"><button class="btn" type="button" id="cj-stop">Stop Alfred</button></div>` : ""}</section>`;
  }
  function jobLog(i, other) {
    const log = jobFor === i.id && job ? job.log : [];
    const by = { us: "Your Alfred", them: `${other}'s Alfred`, me: "You" };
    return log.length ? `<ol class="cr-talk" id="cj-log">${log.map((l) => (l.by === "step" ? `<li class="step" dir="auto">${esc(l.text)}</li>` : `<li class="${l.by}"><b>${by[l.by]}</b> <small>${clock(l.at)}</small><p dir="auto">${esc(l.text)}</p></li>`)).join("")}</ol>` : "";
  }
  function wireJob(i) {
    const send = (what, data) => run(() => post(`/api/crew/jobs/${encodeURIComponent(i.id)}/${what}`, data));
    const s = $("cj-start"), t = $("cj-say"), x = $("cj-stop"), l = $("cj-log");
    if (l) l.scrollTop = l.scrollHeight;
    if (s) s.onsubmit = async (e) => { e.preventDefault(); const b = s.querySelector("[type=submit]"); b.disabled = true; if (!await send("start", { folder: $("cj-folder").value, text: $("cj-text").value })) b.disabled = false; };
    if (t) t.onsubmit = async (e) => { e.preventDefault(); const text = $("cj-word").value.trim(); if (!text) return; $("cj-word").value = ""; if (!await send("say", { text }) && $("cj-word")) $("cj-word").value = text; };
    if (x) x.onclick = () => { x.disabled = true; send("stop", {}); };
  }

  function drawItem() {
    const i = v.items.find((x) => x.id === at.id);
    if (!i) return go("mine", "", false);
    const can = (k) => i.can.includes(k), edit = can("edit");
    const l = v.lists.find((x) => x.id === i.list);
    const people = l ? l.members.map((p) => [p, who(p)]) : [[v.me.pid, "You"], ...friends().map((p) => [p.pid, p.name])];
    main.innerHTML = `${top(i.title, `${STATE[i.state]}${i.why ? `: ${esc(i.why)}` : ""} · ${i.who ? `${esc(who(i.who))}${i.by !== i.who ? `, asked by ${esc(who(i.by))}` : ""}` : "nobody has it yet"}${l ? ` · ${esc(l.name)}` : ""}`)}
      <div class="cr-scroll"><ul class="cr-rows">${row(i)}</ul>${kit.onItem(i)}${jobBox(i)}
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
    wire(main); wireJob(i); kit.wireItem(i);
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
    const seen = p.state === "asked" ? "Waiting for them to say yes" : p.online ? `Online, ${p.route === "hub" ? "through the hub" : "directly"}` : p.heard ? `Last seen ${when(p.heard)}` : "Offline";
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
    main.innerHTML = `${top("Add a teammate")}<div class="cr-scroll cr-form">
      <form id="ci-name"><label>Your name, as they'll see it<span class="cr-line"><input id="cn-name" dir="auto" maxlength="60" value="${esc(v.me.name)}" required><button class="btn" type="submit">Save</button></span></label></form>
      <h3>Invite someone</h3><div id="ci-mine"><button class="btn solid" type="button" id="ci-make">Make an invitation</button></div>
      <h3>Got an invitation?</h3><form id="ci-look"><label>Paste it here<textarea id="ci-link" dir="ltr" rows="3" required></textarea></label><div class="cr-acts"><button class="btn" type="submit">Look at it</button></div></form>
      <div id="ci-seen"></div></div>`;
    wire(main);
    $("ci-name").onsubmit = (e) => { e.preventDefault(); run(() => post("/api/crew/name", { name: $("cn-name").value })).then((ok) => ok && toast("Saved")); };
    $("ci-make").onclick = async (e) => {
      e.target.disabled = true;
      try {
        const inv = await post("/api/crew/invite");
        $("ci-mine").innerHTML = `<div class="cr-qr">${inv.qr}</div><p class="hint">Send it to one person. It works once, for two days, and you still say yes before they're in.</p>
          <div class="cr-acts"><button class="btn solid" type="button" id="ci-copy">Copy the invitation</button></div>`;
        const svg = $("ci-mine").querySelector("svg");   // drawn at its own size: without a viewBox, a smaller box would crop it
        if (svg && !svg.getAttribute("viewBox")) svg.setAttribute("viewBox", `0 0 ${parseFloat(svg.getAttribute("width"))} ${parseFloat(svg.getAttribute("height"))}`);
        $("ci-copy").onclick = () => copy(inv.link);
      } catch (err) { toast(err.message); e.target.disabled = false; }
    };
    $("ci-look").onsubmit = async (e) => {
      e.preventDefault(); const link = $("ci-link").value;
      try {
        const p = await post("/api/crew/look", { link });
        $("ci-seen").innerHTML = p.known ? `<p class="hint">You and ${esc(p.name)} are already connected.</p>` : `<section class="cr-ask"><p>This is from <b dir="auto">${esc(p.name)}</b>.</p><p class="cr-code">Safety code <span dir="ltr">${p.code}</span></p>
          <div class="cr-acts"><button class="btn amber" type="button" id="ci-join">Join ${esc(p.name)}'s crew</button></div></section>`;
        if (!p.known) $("ci-join").onclick = async (ev) => { ev.target.disabled = true; if (await run(() => post("/api/crew/join", { link }))) { toast("Asked. They'll say yes on their side."); go("chat", p.pid); } else ev.target.disabled = false; };
      } catch (err) { $("ci-seen").innerHTML = `<p class="hint bad" role="alert">${esc(err.message)}</p>`; }
    };
  }

  const kit = makeKit({ view: () => v, post, run, esc, who, friends, when, clock, top, go, wire, toast, main });

  // ---------------- drawing without losing what's being typed
  const PAGES = { mine: drawItems, asked: drawItems, list: drawItems, item: drawItem, chat: drawChat, person: drawPerson, newlist: drawListForm, editlist: drawListForm, invite: drawInvite,
    handoff: () => kit.drawHandoff(), ask: () => kit.drawAsk(), keys: () => kit.drawKeys(), key: () => kit.drawKey(at.id), duty: () => kit.drawDuty(), missions: () => kit.drawMissions(), mission: () => kit.drawMission(at.id) };
  function draw(fresh = false) {
    root.classList.toggle("at-rail", at.page === "rail");
    const { now, ...rest } = v, sig = JSON.stringify([rest, at.page, at.id, at.page === "chat" ? msgs : at.page === "item" ? [job, choices] : 0, Math.floor(now / 60)]);
    if (!fresh && (sig === drawn || root.querySelector(".holding"))) return;   // a finger is on a button: later
    drawn = sig;
    drawRail();
    if (at.page === "rail") { main.innerHTML = ""; return; }
    const page = PAGES[at.page];
    if (fresh) { page(); return; }
    if (["invite", "newlist", "editlist", "person", "handoff"].includes(at.page)) return;   // forms: nothing in them changes by itself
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
    if (page === "rail" && !matchMedia("(max-width: 800px)").matches) page = "mine";
    at = { page, id };
    if (page === "chat" && msgsFor !== id) msgs = [];
    draw(true);
    if (["chat", "item"].includes(page) && fetch) await quietly();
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
      go(page || (matchMedia("(max-width: 800px)").matches ? "rail" : "mine"), id);
      $("crew-close").focus({ preventScroll: true });
    },
    close, changed: quietly, showing: (ev) => !root.hidden && !document.hidden && at.page === "chat" && at.id === ev.pid,
    reset: () => { close(); v = null; msgs = []; msgsFor = ""; drawn = ""; onCount(0); },
  };
}
