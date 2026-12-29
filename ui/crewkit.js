// What a crew does together (core/alfredo/crewkit.py): questions, missions, on call, second keys, handing work over.
// Pages of the crew board; crew.js draws the frame and gives them their tools.

const $ = (id) => document.getElementById(id);
const PART = { later: "Not yet", offered: "Waiting for a yes", open: "On the list", doing: "In progress", done: "Done", declined: "Said no", cancelled: "Cancelled" };
const HOW = { fine: "On track", late: "Running late", blocked: "Blocked" };

export function makeKit({ view, post, run, esc, who, friends, when, clock, top, go, wire, toast, main, openTeam }) {
  const k = () => view().kit;
  const me = () => view().me.pid;
  const send = (what, data) => run(() => post(`/api/crew/kit/${what}`, data));
  const able = () => friends().filter((p) => k().mates.includes(p.pid));
  const unable = () => friends().filter((p) => !k().mates.includes(p.pid));
  const update = () => (unable().length ? `<p class="hint">${esc(unable().map((p) => p.name).join(", "))} can join in once their Alfred is updated.</p>` : "");

  const ringing = () => k().alarms.filter((a) => a.state === "ringing" && (!a.mine || a.told.at(-1) === me()));
  const keys = () => k().keys.filter((x) => !x.mine);
  const dutyAsks = () => Object.entries(k().duty_in).filter(([, s]) => s === "asked").map(([p]) => p);
  const openAsks = () => k().asks.filter((a) => !a.mine && a.state === "open");
  const nudges = () => Object.entries(k().follow).filter(([, f]) => f.asking).map(([id]) => id);
  const ready = () => k().missions.filter((m) => m.mine && m.state === "ready");
  const count = () => (k() ? ringing().length + keys().length + dutyAsks().length + openAsks().length + nudges().length + ready().length : 0);

  // ---------------- the rail
  function urgent() {
    if (!k()) return "";
    return ringing().map((a) => `<section class="cr-ask alarm"><p><b>Alarm: you're on call</b></p><p dir="auto">${esc(a.mine ? Object.values(a.issues).join(" ") : a.text)}</p>
        <div class="cr-acts"><button class="btn amber" type="button" data-take="${a.id}">I'll take it</button><button class="btn" type="button" data-pass="${a.id}">I can't</button><button class="btn" type="button" data-page="duty">Details</button></div></section>`).join("")
      + keys().map((x) => `<section class="cr-ask"><p><b dir="auto">${esc(who(x.by))}</b> needs your key.</p><p class="cr-code" dir="auto">${esc(x.title)}</p><div class="cr-acts"><button class="btn amber" type="button" data-page="key" data-id="${x.id}">Look at it</button></div></section>`).join("")
      + dutyAsks().map((p) => `<section class="cr-ask"><p><b dir="auto">${esc(who(p))}</b> asks you to be on call.</p><p class="cr-code">Their Alfred would ring you when something he watches breaks.</p>
        <div class="cr-acts"><button class="btn amber" type="button" data-duty="${p}">Agree</button><button class="btn" type="button" data-noduty="${p}">No</button></div></section>`).join("");
  }
  const missionTab = (tab) => (k() ? tab("missions", "", "Missions", k().missions.filter((m) => m.state === "running").length, ready().length) : "");
  const opsTabs = (tab, pendingSkills = 0) => (k() ? `<h3>Operations &amp; Runbooks</h3><nav aria-label="Operations">${tab("ask", "", "Ask the crew", 0, openAsks().length)}
    ${tab("duty", "", "On call", k().alarms.filter((a) => a.state !== "over").length, ringing().length)}${tab("keys", "", "Two keys", 0, keys().length)}${tab("standup", "", "Daily standup", k().set.standup ? 1 : 0)}${tab("skills", "", "Runbooks", (view().skills || []).length, pendingSkills)}</nav>` : "");
  const tabs = (tab) => missionTab(tab) + opsTabs(tab);
  function wireAll(el) {
    const on = (attr, fn) => el.querySelectorAll(`[data-${attr}]`).forEach((b) => (b.onclick = () => { b.disabled = true; fn(b.dataset[attr]).then((ok) => { if (!ok) b.disabled = false; }); }));
    on("take", (id) => send("take", { id, yes: true })); on("pass", (id) => send("take", { id, yes: false }));
    on("duty", (pid) => send("agree_duty", { pid, yes: true })); on("noduty", (pid) => send("agree_duty", { pid, yes: false }));
    on("close", (id) => send("close", { id }));
    on("warroom", async (id) => { const r = await send("war_room", { id }); if (r?.got?.id) go("room", r.got.id); return r; });
    on("writeup", async (id) => { const ok = await send("write_up", { id }); if (ok) toast("Alfred is writing it, in your conversation."); return ok; });
    el.querySelectorAll("[data-openteam]").forEach((b) => (b.onclick = () => openTeam && openTeam(b.dataset.openteam)));
    el.querySelectorAll("[data-turn]").forEach((b) => hold(b, () => send("key", { id: b.dataset.turn, yes: true }).then((ok) => { if (ok) { toast("Your key is given."); go("keys"); } })));
  }
  // press and hold, as for every dangerous action
  function hold(btn, done) {
    const fill = btn.querySelector(".fill"); let t = 0;
    const cancel = () => { clearTimeout(t); t = 0; btn.classList.remove("holding"); fill.style.transitionDuration = "0.2s"; };
    const start = (e) => { e.preventDefault(); if (t) return; btn.classList.add("holding"); fill.style.transitionDuration = "1.2s"; t = setTimeout(() => { cancel(); btn.disabled = true; done(); }, 1200); };
    btn.addEventListener("pointerdown", start);
    ["pointerup", "pointerleave", "pointercancel", "blur"].forEach((n) => btn.addEventListener(n, cancel));
    btn.addEventListener("keydown", (e) => { if ((e.key === "Enter" || e.key === " ") && !e.repeat) start(e); });
    btn.addEventListener("keyup", cancel);
  }
  const page = (title, sub, body) => { main.innerHTML = `${top(title, sub)}<div class="cr-scroll">${body}</div>`; wire(main); wireAll(main); };
  const opt = (id, on, title, text) => `<label class="cr-opt"><input type="checkbox" id="${id}" ${on ? "checked" : ""}><span><b>${title}</b><br>${text}</span></label>`;
  const pick = (cls, people, chosen) => people.map((p) => `<label class="cr-opt"><input type="checkbox" class="${cls}" id="${cls}-${p.pid}" value="${p.pid}" ${chosen.includes(p.pid) ? "checked" : ""}><span dir="auto">${esc(p.name)}</span></label>`).join("");
  const picked = (cls) => [...main.querySelectorAll(`.${cls}:checked`)].map((c) => c.value);

  // ---------------- on a task: how it's going
  function onItem(i) {
    const f = k()?.follow[i.id];
    if (["done", "cancelled"].includes(i.state)) return "";
    if (i.owned && i.passto) return `<section class="cr-ask"><p>${esc(who(i.who))} would like to hand this to <b dir="auto">${esc(i.names?.[i.passto] || who(i.passto))}</b>.${i.why ? ` ${esc(i.why)}` : ""}</p><div class="cr-acts"><button class="btn amber" type="button" data-act="agree" data-id="${i.id}">Agree</button><button class="btn" type="button" data-keep="${i.id}">Keep it with ${esc(who(i.who))}</button></div></section>`;
    if (i.mine && i.by !== me() && k()?.mates.includes(i.by) && ["open", "doing"].includes(i.state))
      return `<section class="${f?.asking ? "cr-ask" : "cr-how"}"><p>${f?.asking ? `<b dir="auto">${esc(who(i.by))}</b> asks how it's going.` : f?.how ? `You told ${esc(who(i.by))}: ${HOW[f.how].toLowerCase()}.` : `Tell ${esc(who(i.by))} how it's going`}</p>
        <input id="ck-word" dir="auto" maxlength="500" autocomplete="off" aria-label="A word about it" placeholder="A word about it (optional)">
        <div class="cr-acts">${Object.entries(HOW).map(([h, w]) => `<button class="btn" type="button" data-how="${h}" data-id="${i.id}">${w}</button>`).join("")}</div></section>`;
    if (i.owned && !i.mine && f?.how) return `<p class="cr-now ${f.how === "blocked" ? "asking" : ""}">${esc(who(i.who))}: ${HOW[f.how].toLowerCase()}${f.text ? `. ${esc(f.text)}` : ""} <small>${when(f.at)}</small></p>`;
    return "";
  }
  function wireItem(i) {
    main.querySelectorAll("[data-how]").forEach((b) => (b.onclick = () => send("status", { id: i.id, how: b.dataset.how, text: $("ck-word").value }).then((ok) => ok && toast("Told them."))));
    main.querySelectorAll("[data-keep]").forEach((b) => (b.onclick = () => run(() => post(`/api/crew/items/${encodeURIComponent(i.id)}/edit`, { fields: { who: i.who } }))));
  }
  const nudged = (i) => (k()?.follow[i.id]?.asking ? "Asks how it's going" : "");

  // ---------------- handing work over
  function drawHandoff() {
    const mine = view().items.filter((i) => i.mine && ["open", "doing"].includes(i.state));
    page("Hand work over", "", !mine.length || !friends().length ? `<p class="hint cr-empty">${friends().length ? "You have no open work to hand over." : "Add a teammate first."}</p>` : `<form id="ck-hand" class="cr-form">
      <label>To<select id="ck-to">${friends().map((p) => `<option value="${p.pid}">${esc(p.name)}</option>`).join("")}</select></label>
      <fieldset><legend>What</legend>${mine.map((i) => `<label class="cr-opt"><input type="checkbox" class="ck-item" id="ckh-${i.id}" value="${i.id}" checked><span dir="auto">${esc(i.title)}${i.by !== me() ? `<br><small>${esc(who(i.by))} has to agree first</small>` : ""}</span></label>`).join("")}</fieldset>
      <label>A word to go with it (optional)<textarea id="ck-note" dir="auto" rows="2" maxlength="1000" placeholder="I'm off tomorrow"></textarea></label>
      <p class="hint">Where each task stands goes along: its checklist, notes and comments. They choose what to accept.</p>
      <div class="cr-acts"><button class="btn solid" type="submit">Hand over</button></div></form>`);
    const f = $("ck-hand"); if (f) f.onsubmit = async (e) => {
      e.preventDefault(); const items = picked("ck-item"); if (!items.length) return toast("Choose at least one task");
      const r = await send("handoff", { to: $("ck-to").value, items, note: $("ck-note").value });
      if (r) { toast([r.got.given && `${r.got.given} offered`, r.got.asked && `${r.got.asked} waiting for a yes from whoever gave it`, r.got.kept.length && `${r.got.kept.length} kept: they aren't in that list`].filter(Boolean).join(", ")); go("mine"); }
    };
  }

  // ---------------- ask the crew
  function drawAsk() {
    const s = k().set, folders = s.folders.length;
    page("Ask the crew", "", `${able().length ? `<form id="ck-ask" class="cr-add"><textarea id="ck-q" dir="auto" rows="2" maxlength="2000" aria-label="Your question" placeholder="Where do the nightly backups go?" required></textarea>
        <div class="cr-line"><label>To <select id="ck-askto"><option value="">Everyone</option>${able().map((p) => `<option value="${p.pid}">${esc(p.name)}</option>`).join("")}</select></label><button class="btn" type="submit">Ask</button></div></form>` : `<p class="hint cr-empty">Nobody to ask yet.</p>`}${update()}
      ${openAsks().map((a) => `<form class="cr-ask" data-reply="${a.id}"><p><b dir="auto">${esc(who(a.by))}</b> asks:</p><p dir="auto">${esc(a.text)}</p><textarea id="ckr-${a.id}" dir="auto" rows="2" maxlength="4000" aria-label="Your answer"></textarea>
        <div class="cr-acts"><button class="btn amber" type="submit">Answer</button><button class="btn" type="button" data-dunno="${a.id}">I don't know</button></div></form>`).join("")}
      <ul class="cr-comments">${k().asks.filter((a) => a.mine || a.state !== "open").map((a) => `<li><small>${a.mine ? "You" : esc(who(a.by))} asked, ${when(a.at)}</small><p dir="auto"><b>${esc(a.text)}</b></p>
        ${a.answers.map((x) => (x.know ? `<p dir="auto"><small>${x.by === me() ? (x.alfred ? "Your Alfred" : "You") : esc(who(x.by)) + (x.alfred ? "'s Alfred" : "")}</small><br>${esc(x.text)}</p>` : x.alfred ? `<p class="cr-note">${esc(who(x.by))}'s Alfred couldn't find it and asked ${esc(who(x.by))}.</p>` : `<p class="cr-note">${esc(who(x.by))} doesn't know.</p>`)).join("")
          || `<p class="cr-note">${a.mine ? "No answer yet." : a.state === "looking" ? "Your Alfred is looking." : a.state === "passed" ? "You didn't know." : ""}</p>`}</li>`).join("")}</ul>
      <details class="cr-over" id="ck-share" ${s.share ? "open" : ""}><summary>What your Alfred may answer from: ${s.share && (folders || s.about) ? `${folders} folder${folders === 1 ? "" : "s"}${s.about ? " and your note" : ""}` : "nothing, you answer yourself"}</summary>
        <form id="ck-shareform" class="cr-form">${opt("ck-on", s.share, "Let Alfred answer teammates by himself", "He reads only what you choose here, never files that look like secrets, and passes the question to you when he can't find it.")}
        ${k().projects.length ? `<fieldset><legend>Folders</legend>${k().projects.map((n) => `<label class="cr-opt"><input type="checkbox" class="ck-folder" id="ckf-${esc(n)}" value="${esc(n)}" ${s.folders.includes(n) ? "checked" : ""}><span>${esc(n)}</span></label>`).join("")}</fieldset>` : ""}
        <label>A note for the crew<textarea id="ck-about" dir="auto" rows="4" maxlength="4000" placeholder="What teammates often ask you">${esc(s.about)}</textarea></label>
        <p class="hint">Anyone in your crew can ask, so share only what all of them may know.</p><div class="cr-acts"><button class="btn" type="submit">Save</button></div></form></details>`);
    const f = $("ck-ask"); if (f) f.onsubmit = async (e) => { e.preventDefault(); const text = $("ck-q").value, to = $("ck-askto").value; $("ck-q").value = ""; if (!await send("ask", { text, to: to ? [to] : null }) && $("ck-q")) $("ck-q").value = text; };
    main.querySelectorAll("[data-reply]").forEach((x) => (x.onsubmit = (e) => { e.preventDefault(); const text = $(`ckr-${x.dataset.reply}`).value.trim(); if (text) send("reply", { id: x.dataset.reply, text }); }));
    main.querySelectorAll("[data-dunno]").forEach((b) => (b.onclick = () => send("reply", { id: b.dataset.dunno, text: "" })));
    $("ck-shareform").onsubmit = async (e) => { e.preventDefault(); if (await send("set", { share: $("ck-on").checked, folders: picked("ck-folder"), about: $("ck-about").value })) toast("Saved"); };
  }

  // ---------------- two keys (M-of-N quorum)
  function drawKeys() {
    const s = k().set, wait = k().keys.filter((x) => x.mine);
    page("Two keys", "", `${wait.map((x) => `<section class="cr-how"><p>Waiting for ${esc(x.to.map(who).join(x.need > 1 ? ", " : " or "))}${x.need > 1 ? ` (${(x.yes_by || []).length} of ${x.need} keys given)` : ""}: <span dir="auto">${esc(x.title)}</span></p></section>`).join("")}
      ${keys().map((x) => `<section class="cr-ask"><p><b dir="auto">${esc(who(x.by))}</b> needs your key${x.need > 1 ? ` (${x.need} keys needed)` : ""}: ${esc(x.title)}</p><div class="cr-acts"><button class="btn amber" type="button" data-page="key" data-id="${x.id}">Look at it</button></div></section>`).join("")}
      <p>Your Alfred's dangerous actions wait for teammate keys, after your own yes. They see exactly what would run and hold a button to agree. No answer in 15 minutes means no.</p>
      ${able().length ? `<form id="ck-keys" class="cr-form">${opt("ck-kon", s.keys, "Ask for teammate keys", "In every conversation on this computer, even when Alfred has full access.")}
        <fieldset><legend>Who can give a key</legend>${pick("ck-kw", able(), s.keys_with)}</fieldset>
        <div class="cr-two"><label>Quorum needed<select id="ck-kquorum">
          <option value="1" ${(s.keys_quorum || 1) === 1 ? "selected" : ""}>1 key (any one)</option>
          <option value="2" ${s.keys_quorum === 2 ? "selected" : ""}>2 keys (2-of-N)</option>
          <option value="3" ${s.keys_quorum === 3 ? "selected" : ""}>3 keys (3-of-N)</option>
        </select></label>
        <label>For<select id="ck-kscope"><option value="cluster" ${s.keys_scope === "cluster" ? "selected" : ""}>Changes to a cluster</option><option value="high" ${s.keys_scope === "high" ? "selected" : ""}>Everything risky: clusters, deleting, sudo, restarts, ssh</option></select></label></div>
        <p class="hint">Passwords and tokens in a command are hidden before it's sent. Incoming key requests survive restarts until their 15-minute window expires.</p>
        <div class="cr-acts"><button class="btn" type="submit">Save</button></div></form>` : `<p class="hint">Add a teammate first.</p>`}${update()}`);
    const f = $("ck-keys"); if (f) f.onsubmit = async (e) => { e.preventDefault(); if (await send("set", { keys: $("ck-kon").checked, keys_with: picked("ck-kw"), keys_scope: $("ck-kscope").value, keys_quorum: +$("ck-kquorum").value || 1 })) toast("Saved"); };
  }
  function drawKey(id) {
    const x = keys().find((y) => y.id === id);
    if (!x) return page("Two keys", "", `<p class="hint cr-empty">This one isn't waiting any more.</p>`);
    page(`${who(x.by)} needs your key`, `Asked ${clock(x.at)}${x.context ? ` · on ${esc(x.context)}` : ""}`, `<p dir="auto">${esc(x.title)}</p><pre class="cr-cmd" dir="ltr" tabindex="0">${esc(x.detail)}</pre>
      ${x.explained ? `<h3>What it would do, says your Alfred</h3><p class="cr-notes" dir="auto">${esc(x.explained)}</p><p class="hint">Alfred can be wrong. If you're unsure, ask ${esc(who(x.by))}.</p>` : `<button class="btn" type="button" id="ck-explain">Have Alfred explain it</button>`}
      <div class="cr-acts cr-turn"><button class="btn amber hold" type="button" data-turn="${x.id}"><span class="fill"></span><span class="label">Hold to give your key</span></button><button class="btn" type="button" id="ck-nokey">No</button></div>`);
    if ($("ck-explain")) $("ck-explain").onclick = async (e) => { e.target.disabled = true; e.target.textContent = "Alfred is reading it…"; await send("explain", { id }); };
    $("ck-nokey").onclick = async () => { if (await send("key", { id, yes: false })) go("keys"); };
  }

  // ---------------- on call
  function drawDuty() {
    const s = k().set, all = [{ pid: me(), name: "You" }, ...able()], order = [...s.rota.map((p) => all.find((x) => x.pid === p)).filter(Boolean), ...all.filter((p) => !s.rota.includes(p.pid))];
    const state = (p) => (p.pid === me() || !s.rota.includes(p.pid) || !s.duty ? "" : k().duty_ok[p.pid] ? "agreed" : k().duty_ok[p.pid] === false ? "said no" : "hasn't agreed yet");
    const alarm = (a) => `<li><small>${a.mine ? "" : `From ${esc(who(a.by))} · `}${when(a.at)}</small><p dir="auto"><b>${esc(a.mine ? Object.values(a.issues).join(" ") : a.text)}</b></p>
      <p class="cr-now ${a.state === "ringing" ? "asking" : ""}">${a.state === "ringing" ? `Ringing${a.mine && a.told.length ? ` ${a.told.at(-1) === me() ? "you" : esc(who(a.told.at(-1)))}` : ""}` : a.state === "taken" ? `${esc(a.mine ? who(a.who) : a.who)} has it` : "Over"}</p>
      ${a.cause ? `<p dir="auto"><small>Likely cause, Alfred's guess</small><br>${esc(a.cause)}</p>` : ""}${a.detail ? `<details><summary>Last log lines</summary><pre class="cr-cmd" dir="ltr" tabindex="0">${esc(a.detail)}</pre></details>` : ""}
      ${a.mine ? `<details><summary>What happened</summary><ul class="cr-line-up">${a.line.map(([t, w]) => `<li><small>${clock(t)}</small> ${esc(w)}</li>`).join("")}</ul></details>` : ""}
      <div class="cr-acts">${ringing().includes(a) ? `<button class="btn amber" type="button" data-take="${a.id}">I'll take it</button><button class="btn" type="button" data-pass="${a.id}">I can't</button>` : ""}
      ${a.room ? `<button class="btn" type="button" data-page="room" data-id="${esc(a.room)}">Open War Room</button>` : a.state !== "over" ? `<button class="btn" type="button" data-warroom="${a.id}">Open War Room</button>` : ""}
      ${a.mine && a.state !== "over" ? `<button class="btn" type="button" data-close="${a.id}">Close it</button>` : ""}${a.mine && a.report ? `<button class="btn" type="button" data-writeup="${a.id}">Have Alfred write the report</button>` : ""}</div></li>`;
    page("On call", s.duty && k().on_duty ? `${k().on_duty === me() ? "You're" : `${esc(who(k().on_duty))} is`} on call now` : "", `
      ${k().alarms.length ? `<ul class="cr-comments">${k().alarms.map(alarm).join("")}</ul>` : ""}
      ${Object.entries(k().duty_in).filter(([, x]) => x === "yes").map(([p]) => `<p class="hint">You take ${esc(who(p))}'s alarms. <button class="link" type="button" data-noduty="${p}">Stop</button></p>`).join("")}
      <p>When something breaks in the cluster or on the disks this computer watches, Alfred rings whoever is on call. If they don't take it in time, he rings the next one.</p>
      <form id="ck-duty" class="cr-form">${opt("ck-don", s.duty, "Ring people about what this computer watches", "Turn it on on one computer only, or everyone is rung twice.")}
        <fieldset><legend>Who, in this order</legend><ul class="cr-rota">${order.map((p) => `<li data-pid="${p.pid}"><label class="cr-opt"><input type="checkbox" class="ck-ro" id="ckd-${p.pid}" value="${p.pid}" ${s.rota.includes(p.pid) ? "checked" : ""}><span dir="auto">${esc(p.name)}${state(p) ? ` <small>${state(p)}</small>` : ""}</span></label><button class="btn" type="button" data-up aria-label="Move ${esc(p.name)} up">Up</button></li>`).join("")}</ul></fieldset>
        <div class="cr-two"><label>Each one's turn lasts<select id="ck-every"><option value="week" ${s.every === "week" ? "selected" : ""}>A week</option><option value="day" ${s.every === "day" ? "selected" : ""}>A day</option></select></label>
        <label>Minutes before the next is rung<input id="ck-min" type="number" min="1" max="60" value="${s.minutes}"></label></div>
        ${opt("ck-dskip", s.duty_skip_focus !== false, "Route around Focus, Meetings, and DND", "Rings available teammates on the rota first; falls back to busy teammates if nobody else is free.")}
        <p class="hint">Teammates are asked first; nobody is rung who hasn't agreed. They get what broke and the last log lines, with passwords and tokens hidden.</p>
        <div class="cr-acts"><button class="btn" type="submit">Save</button></div></form>${update()}`);
    main.querySelectorAll("[data-up]").forEach((b) => (b.onclick = () => { const li = b.parentElement; if (li.previousElementSibling) li.previousElementSibling.before(li); b.focus(); }));
    $("ck-duty").onsubmit = async (e) => { e.preventDefault(); if (await send("set", { duty: $("ck-don").checked, duty_skip_focus: $("ck-dskip").checked, rota: picked("ck-ro"), every: $("ck-every").value, minutes: +$("ck-min").value || 5 })) toast("Saved"); };
  }

  // ---------------- auto daily standup
  const DAYS = [["mon", "Mon"], ["tue", "Tue"], ["wed", "Wed"], ["thu", "Thu"], ["fri", "Fri"], ["sat", "Sat"], ["sun", "Sun"]];
  function drawStandup() {
    const s = k().set, rooms = view().rooms || [], days = s.standup_days || ["mon", "tue", "wed", "thu", "fri"];
    page("Daily standup", s.standup ? `Auto-posts at ${s.standup_at || "09:30"}` : "Off", `
      <p>Zero-token daily standup built from your Crew tasks, blockers, and presence — posted automatically into a crew channel on your schedule.</p>
      <form id="ck-suform" class="cr-form">
        ${opt("ck-suon", s.standup, "Post daily standup automatically", "Posts once per selected weekday at your chosen local time.")}
        <div class="cr-two">
          <label>Target channel<select id="ck-suroom"><option value="">Choose a channel…</option>${rooms.map((r) => `<option value="${esc(r.id)}" ${s.standup_room === r.id ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select></label>
          <label>Time (local)<input id="ck-suat" type="time" value="${esc(s.standup_at || "09:30")}"></label>
        </div>
        <fieldset><legend>Days</legend><div class="cr-caps">${DAYS.map(([d, w]) => `<label class="cr-chip"><input type="checkbox" class="ck-suday" value="${d}" ${days.includes(d) ? "checked" : ""}><span>${w}</span></label>`).join("")}</div></fieldset>
        <div class="cr-acts"><button class="btn solid" type="submit">Save schedule</button></div>
      </form>
      <section class="cr-how"><h3>Preview &amp; post now</h3>
        <textarea id="ck-sutext" dir="auto" rows="6" maxlength="4000" placeholder="Loading preview…"></textarea>
        <div class="cr-acts"><button class="btn" type="button" id="ck-suref">Refresh preview</button>
          <button class="btn amber" type="button" id="ck-supost" ${rooms.length ? "" : "disabled"}>Post standup now</button></div>
      </section>`);
    const loadPrev = async () => { const r = await post("/api/crew/kit/standup_preview", {}).catch(() => null); if (r?.got?.text && $("ck-sutext")) $("ck-sutext").value = r.got.text; };
    loadPrev();
    $("ck-suref").onclick = loadPrev;
    $("ck-suform").onsubmit = async (e) => {
      e.preventDefault();
      if (await send("set", { standup: $("ck-suon").checked, standup_room: $("ck-suroom").value, standup_at: $("ck-suat").value || "09:30", standup_days: picked("ck-suday") })) toast("Standup schedule saved.");
    };
    $("ck-supost").onclick = async (e) => {
      const room = $("ck-suroom").value || s.standup_room;
      if (!room) return toast("Choose a channel first");
      e.target.disabled = true;
      const r = await send("standup_post", { room, text: $("ck-sutext").value });
      if (r) { toast("Standup posted."); go("room", room); } else e.target.disabled = false;
    };
  }

  // ---------------- missions
  const MSTATE = { planning: "Alfred is planning it", ready: "Look over the plan, then start it", running: "Under way", done: "Finished", stopped: "Stopped", failed: "No plan yet" };
  function drawMissions() {
    page("Missions", "", `${able().length ? `<form id="ck-mission" class="cr-form cr-add"><label>One goal<textarea id="ck-goal" dir="auto" rows="2" maxlength="4000" placeholder="Release 2.0 by Thursday" required></textarea></label>
      <fieldset><legend>With</legend>${pick("ck-mw", able(), able().map((p) => p.pid))}</fieldset>
      <label>Who's good at what (optional)<textarea id="ck-mnote" dir="auto" rows="2" maxlength="2000"></textarea></label>
      <div class="cr-acts"><button class="btn" type="submit">Plan it</button></div></form>` : `<p class="hint cr-empty">A mission needs at least one teammate.</p>`}${update()}
      <ul class="cr-rows">${k().missions.map((m) => { const done = m.steps.filter((s) => s.state === "done").length;
        return `<li class="cr-row cr-mrow"><button class="cr-what" type="button" data-page="mission" data-id="${m.id}"><span class="cr-title" dir="auto">${esc(m.title)}</span><span class="cr-meta">${m.mine ? "" : `${esc(who(m.by))} · `}${MSTATE[m.state]}${m.state === "running" ? ` · ${done} of ${m.steps.length} done` : ""}</span></button></li>`; }).join("")}</ul>`);
    const f = $("ck-mission"); if (f) f.onsubmit = async (e) => {
      e.preventDefault(); const people = picked("ck-mw"); if (!people.length) return toast("Choose at least one teammate");
      const r = await send("mission", { goal: $("ck-goal").value, people, notes: $("ck-mnote").value }); if (r) go("mission", r.got.id);
    };
  }
  function drawMission(id) {
    const m = k().missions.find((x) => x.id === id); if (!m) return go("missions", "", false);
    const name = (p) => (p === me() ? "You" : m.names?.[p] || who(p)), plan = m.mine && m.state === "ready";
    // columns: a part stands after everything it needs
    const at = {}; for (let n = 0; n < m.steps.length; n++) for (const s of m.steps) at[s.id] = Math.max(0, ...s.needs.map((x) => (at[x] ?? 0) + 1));
    const cols = []; for (const s of m.steps) (cols[at[s.id]] ||= []).push(s);
    page(m.title, MSTATE[m.state] + (m.state === "running" ? ` · ${m.steps.filter((s) => s.state === "done").length} of ${m.steps.length} done` : ""), `
      ${m.error ? `<p class="hint bad">${esc(m.error)}</p>` : ""}${m.how && plan ? `<p dir="auto">${esc(m.how)}</p>` : ""}${m.report ? `<h3>How it went</h3><p class="cr-notes" dir="auto">${esc(m.report)}</p>` : ""}
      ${m.state === "planning" ? `<p class="cr-now working" role="status">Splitting it between ${esc(m.people.map(name).join(", "))}</p>` : ""}
      <div class="cr-dag-wrap" id="cr-dag-wrap"><svg class="cr-dag-lines" aria-hidden="true"></svg>
      <div class="cr-board">${cols.map((c, n) => `<section><h3>${n ? "Then" : "First"}</h3>${c.map((s) => `<article class="cr-part ${plan ? "" : s.state}" data-msid="${esc(s.id)}"><p dir="auto"><b>${esc(s.title)}</b></p>
        ${plan ? `<label>For <select id="ckm-${s.id}" data-step="${s.id}">${m.people.map((p) => `<option value="${p}" ${p === s.who ? "selected" : ""}>${esc(name(p))}</option>`).join("")}</select></label>
          <label class="cr-opt"><input type="checkbox" id="ckma-${s.id}" data-ai="${s.id}" ${s.alfred ? "checked" : ""}><span>Our Alfreds can work on it</span></label><details><summary>What to do</summary><p dir="auto">${esc(s.prompt)}</p></details>${s.due ? `<p class="cr-note">By ${when(new Date(s.due).getTime() / 1000)}</p>` : ""}<button class="link" type="button" data-drop="${s.id}">Take it out</button>`
        : `<p class="cr-meta" dir="auto">${esc(name(s.who))} · ${PART[s.state] || esc(s.state)}</p>${s.report ? `<p class="cr-note" dir="auto">${esc(s.report.slice(0, 300))}</p>` : ""}${view().items.some((i) => i.id === s.item) ? `<button class="link" type="button" data-page="item" data-id="${esc(s.item)}">Open the task</button>` : ""}${k().team_links?.[s.item] && openTeam && k().team_links[s.item].state !== "gone" ? ` · <button class="link" type="button" data-openteam="${esc(k().team_links[s.item].tid)}">Team task (${esc(k().team_links[s.item].state)})</button>` : ""}`}</article>`).join("")}</section>`).join("")}</div></div>
      ${plan || (m.mine && m.state === "failed") ? `<form id="ck-replan" class="cr-say"><input id="ck-change" dir="auto" maxlength="2000" autocomplete="off" aria-label="Change the plan" placeholder="Change the plan: Sara does the tests" required><button class="btn" type="submit">Plan again</button></form>` : ""}
      ${m.state === "running" && m.steps.some((s) => s.state === "declined") ? `<p class="hint">Somebody said no to a part. Open that task and give it to someone else, or cancel it so the rest can go on.</p>` : ""}
      ${plan ? `<p class="hint">Starting makes a shared list and offers each person their part; everyone still accepts their own.</p>` : ""}
      <div class="cr-acts">${plan ? `<button class="btn amber" type="button" id="ck-launch">Start the mission</button>` : ""}${m.mine ? `<button class="btn ${m.state === "running" ? "danger" : ""}" type="button" id="ck-mstop">${m.state === "running" ? "Stop the mission" : "Remove it"}</button>` : ""}</div>`);
    const edit = (step, data) => send("step", { id, step, ...data });
    const drawDag = () => {
      const wrap = $("cr-dag-wrap"), svg = wrap?.querySelector(".cr-dag-lines");
      if (!wrap || !svg) return;
      if (matchMedia("(max-width: 800px)").matches) { svg.innerHTML = ""; return; }
      const box = wrap.getBoundingClientRect();
      svg.setAttribute("width", wrap.scrollWidth); svg.setAttribute("height", wrap.scrollHeight);
      const byId = Object.fromEntries(m.steps.map((x) => [x.id, x]));
      const defs = `<defs><marker id="cr-arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M1 1.5L9 5L1 8.5Z" fill="currentColor"/></marker></defs>`;
      const paths = m.steps.flatMap((s) => (s.needs || []).map((nid) => {
        const aEl = wrap.querySelector(`[data-msid="${nid}"]`), bEl = wrap.querySelector(`[data-msid="${s.id}"]`);
        if (!aEl || !bEl) return "";
        const a = aEl.getBoundingClientRect(), b = bEl.getBoundingClientRect();
        const x1 = a.right - box.left + wrap.scrollLeft, y1 = a.top + a.height / 2 - box.top;
        const x2 = b.left - box.left + wrap.scrollLeft, y2 = b.top + b.height / 2 - box.top;
        const dx = Math.max(24, Math.abs(x2 - x1) * 0.45);
        const cls = ["doing", "offered"].includes(s.state) ? "live" : s.state === "declined" ? "bad" : byId[nid]?.state === "done" ? "lit" : "";
        return `<path d="M${x1} ${y1}C${x1 + dx} ${y1} ${x2 - dx} ${y2} ${x2} ${y2}" class="${cls}" data-from="${nid}" data-to="${s.id}" marker-end="url(#cr-arr)"/>`;
      })).join("");
      svg.innerHTML = defs + paths;
    };
    requestAnimationFrame(drawDag);
    const wrap = $("cr-dag-wrap");
    if (wrap) {
      wrap.querySelectorAll("[data-msid]").forEach((card) => {
        const sid = card.dataset.msid;
        card.addEventListener("pointerenter", () => wrap.querySelectorAll(".cr-dag-lines path").forEach((p) => p.classList.toggle("hi", p.dataset.from === sid || p.dataset.to === sid)));
        card.addEventListener("pointerleave", () => wrap.querySelectorAll(".cr-dag-lines path.hi").forEach((p) => p.classList.remove("hi")));
      });
      new ResizeObserver(() => { if (wrap.isConnected) drawDag(); }).observe(wrap);
    }
    main.querySelectorAll("[data-step]").forEach((x) => (x.onchange = () => edit(x.dataset.step, { who: x.value })));
    main.querySelectorAll("[data-ai]").forEach((x) => (x.onchange = () => edit(x.dataset.ai, { alfred: x.checked })));
    main.querySelectorAll("[data-drop]").forEach((x) => (x.onclick = () => edit(x.dataset.drop, { drop: true })));
    if ($("ck-replan")) $("ck-replan").onsubmit = (e) => { e.preventDefault(); const text = $("ck-change").value; $("ck-change").value = ""; send("replan", { id, text }); };
    if ($("ck-launch")) $("ck-launch").onclick = async (e) => { e.target.disabled = true; if (!await send("launch", { id })) e.target.disabled = false; };
    if ($("ck-mstop")) $("ck-mstop").onclick = async (e) => {
      if (m.state === "running" && !e.target.dataset.sure) { e.target.dataset.sure = 1; e.target.textContent = "Really stop it? Open parts are cancelled for everyone"; return; }
      if (await send("stop_mission", { id }) && m.state !== "running") go("missions");
    };
  }
  return { count, urgent, tabs, missionTab, opsTabs, wireAll, onItem, wireItem, nudged, drawHandoff, drawAsk, drawKeys, drawKey, drawDuty, drawStandup, drawMissions, drawMission };
}
