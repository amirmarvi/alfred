// Team tasks (core/alfredo/team.py): say what you want, pick who plans it, look the plan over (each step has a
// hardness, a model and an effort), start it, and watch every step work. One full-screen board, #team:
// the steps as a flow on one side, the chosen step (its log, its settings, a line to talk to it) on the other.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const HARD = ["easy", "medium", "hard", "expert"];
const EFFORT = { "": "Default effort", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max", ultra: "Ultra", persistent: "Persistent", minimal: "Minimal", none: "None" };
const TASK = { planning: "Planning", ready: "Ready to start", working: "Working", wrapping: "Checking the result", done: "Done", stuck: "Needs you", stopped: "Stopped", failed: "No plan" };
const STEP = { queued: "Not started", working: "Working", waiting: "Needs your go-ahead", done: "Done", failed: "Failed", stopped: "Stopped", skipped: "Skipped" };
const RUNNING = ["working", "waiting"], LIVE = ["planning", "working", "wrapping"];
const pillOf = { planning: "working", wrapping: "working", ready: "waiting", stuck: "waiting", skipped: "stopped" };
const pill = (st, words) => `<small class="pill task-${pillOf[st] || st}">${esc(words)}</small>`;
const span = (sec) => (sec < 60 ? `${Math.max(0, Math.round(sec))} s` : sec < 3600 ? `${Math.floor(sec / 60)} min ${Math.round(sec % 60)} s` : `${Math.floor(sec / 3600)} h ${Math.floor((sec % 3600) / 60)} min`);
const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));

export function makeTeam({ api, md, getFile }) {
  const root = $("team"), head = $("team-head"), body = $("team-body");
  let t = null;             // the task on the board; null = the list
  let sel = "plan";         // the step shown beside the flow
  let log = [], logFor = "";
  let models = null, asking = null;   // every account with its models
  let sig = "";             // what the step panel was drawn from
  let saving = Promise.resolve(true);
  let clock = 0;

  const json = async (path, opt) => {
    const r = await api(path, opt).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error(j.detail || "Couldn't reach the computer. Check the connection and try again.");
    return j;
  };
  const post = (path, data = {}) => json(path, { method: "POST", body: JSON.stringify(data) });
  const say = (words, bad = true) => { const p = $("team-msg"); if (p) { p.textContent = words || ""; p.classList.toggle("bad", bad); } };
  const step = (id) => (id === "plan" ? t.plan : t.steps.find((s) => s.id === id)) || t.plan;

  // ---------------- models: account, model, effort as three selects
  function loadModels(force = false) {
    if (!asking || force) asking = json(`/api/team/models${force ? "?force=1" : ""}`).then((j) => (models = j)).catch((e) => { asking = null; throw e; });
    return asking;
  }
  const account = (id) => models?.accounts.find((a) => a.account === id);
  const model = (w) => account(w.account)?.models.find((m) => m.id === w.model);
  const ENGINE = { claude: "Claude", codex: "Codex", antigravity: "Antigravity", api: "API" };
  const workerName = (w) => `${w.model ? model(w)?.label || w.model : w.account === "free" ? "Alfred's free model" : `${ENGINE[account(w.account)?.engine] || w.account} default`}${w.effort ? ` · ${EFFORT[w.effort] || w.effort}` : ""}`;
  function picker(w, name) {
    if (!models) return `<p class="hint" data-wait>Asking your accounts which models they have…</p>`;
    const usable = models.accounts.filter((a) => a.models.length);
    if (!usable.length) return `<p class="hint">None of your accounts can be used now. Look under Accounts and usage.</p>`;
    const a = account(w.account)?.models.length ? account(w.account) : usable[0];
    const m = a.models.find((x) => x.id === w.model) || a.models[0];
    const opt = (v, words, on) => `<option value="${esc(v)}" ${on ? "selected" : ""}>${esc(words)}</option>`;
    const older = a.models.filter((x) => x.more);
    return `<div class="tm-pick" data-picker="${esc(name)}">
      <label><span>Account</span><select data-k="account">${usable.map((x) => opt(x.account, x.label, x === a)).join("")}</select></label>
      <label><span>Model</span><select data-k="model">${a.models.filter((x) => !x.more).map((x) => opt(x.id, x.label, x === m)).join("")}
        ${older.length ? `<optgroup label="Older models">${older.map((x) => opt(x.id, x.label, x === m)).join("")}</optgroup>` : ""}</select></label>
      <label><span>Effort</span><select data-k="effort" ${m.efforts.length ? "" : "disabled"}>${opt("", m.efforts.length ? "Default" : "No setting", !w.effort)}${m.efforts.map((e) => opt(e, EFFORT[e] || e, e === w.effort)).join("")}</select></label>
      ${a.usage ? `<p class="hint">${esc(a.usage)}</p>` : ""}</div>`;
  }
  const picked = (el) => Object.fromEntries([...el.querySelectorAll("[data-k]")].map((s) => [s.dataset.k, s.value]));
  function bindPicker(where, onPick) {
    const el = where.querySelector("[data-picker]"); if (!el) return;
    el.querySelectorAll("select").forEach((s) => (s.onchange = () => {
      const w = picked(el), k = s.dataset.k;
      if (k === "account") w.model = account(w.account).models[0].id;
      const m = model(w);
      if (m && !m.efforts.includes(w.effort)) w.effort = "";
      el.outerHTML = picker(w, el.dataset.picker);
      bindPicker(where, onPick);
      where.querySelector(`[data-k="${k}"]`)?.focus();
      onPick?.(w);
    }));
  }

  // ---------------- the first page: a new task, and the ones there are
  async function home(msg = "") {
    t = null; sig = ""; logFor = "";
    head.innerHTML = `<h2>Team task</h2>`;
    body.className = "tm-home";
    body.innerHTML = `<p class="hint">Opening…</p>`;
    let v;
    try { v = await json("/api/team"); } catch (e) { body.innerHTML = `<p class="hint">${esc(e.message)}</p>`; return; }
    if (t) return;
    let goal = "", project = ""; try { ({ goal = "", project = "" } = JSON.parse(sessionStorage.getItem("alfred-team") || "{}")); } catch {}
    body.innerHTML = `
      <form id="tm-new">
        <label class="tm-goal"><span>What do you want done?</span>
          <textarea id="tm-goal" dir="auto" rows="5" placeholder="Add a dark theme to the shop, with a switch in the settings, and test it">${esc(goal)}</textarea></label>
        <label class="tm-line"><span>Where</span><select id="tm-project"><option value="">All projects</option>${v.projects.map((p) => `<option ${p === project ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></label>
        <h3>Who plans it</h3>
        <div id="tm-planner">${picker(planner(), "planner")}</div>
        <p class="hint">The planner looks around without changing anything, splits the work into steps and suggests a model for each. Nothing runs until you've seen the plan and started it.</p>
        <p id="team-msg" class="tm-msg bad" role="alert">${esc(msg)}</p>
        <div class="panel-actions"><button class="btn solid" id="tm-go" type="submit" ${models ? "" : "disabled"}>Make a plan</button></div>
      </form>
      <section><h3>Your team tasks</h3>
      ${v.items.length ? `<ul class="rows">${v.items.map((x) => `<li><button class="row-btn" type="button" data-open="${esc(x.id)}">
        <span class="what" dir="auto">${esc(x.title)} ${x.waiting ? pill("waiting", "Needs your go-ahead") : pill(x.state, TASK[x.state] || x.state)}</span>
        <span class="how">${x.steps ? `${x.done} of ${x.steps} steps done` : "No steps yet"}${x.project ? ` · ${esc(x.project)}` : ""} · ${esc(new Date(x.created * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }))}</span>
      </button></li>`).join("")}</ul>` : `<p class="hint">None yet.</p>`}</section>`;
    const keep = () => { try { sessionStorage.setItem("alfred-team", JSON.stringify({ goal: $("tm-goal").value, project: $("tm-project").value })); } catch {} };
    $("tm-goal").oninput = $("tm-project").onchange = keep;
    body.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => show(b.dataset.open)));
    const bindPlanner = () => bindPicker($("tm-planner"), (w) => { try { localStorage.setItem("alfred-planner", JSON.stringify(w)); } catch {} });
    bindPlanner();
    $("tm-new").onsubmit = async (e) => {
      e.preventDefault();
      const text = $("tm-goal").value.trim(); if (!text) return $("tm-goal").focus();
      const el = $("tm-planner").querySelector("[data-picker]"); if (!el) return;
      $("tm-go").disabled = true; $("tm-go").textContent = "Handing it over…"; say("");
      try {
        const got = await post("/api/team", { goal: text, project: $("tm-project").value, planner: picked(el) });
        try { sessionStorage.removeItem("alfred-team"); } catch {}
        open(got);
      } catch (err) { say(err.message); $("tm-go").disabled = false; $("tm-go").textContent = "Make a plan"; }
    };
    if (!models) loadModels().then(() => {
      if (!$("tm-planner")) return;
      $("tm-planner").innerHTML = picker(planner(), "planner"); bindPlanner(); $("tm-go").disabled = !$("tm-planner").querySelector("select");
    }).catch((e) => { if ($("tm-planner")) $("tm-planner").innerHTML = `<p class="hint">${esc(e.message)}</p>`; });
  }
  function planner() {
    let w = null; try { w = JSON.parse(localStorage.getItem("alfred-planner") || "null"); } catch {}
    return w && model(w) ? w : models?.active || { account: "", model: "", effort: "" };
  }

  // ---------------- one task
  async function show(id, stepId = "") {
    root.hidden = false; tick();
    try { open(await json(`/api/team/${encodeURIComponent(id)}`), stepId); } catch (e) { home(e.message); }
  }
  function open(task, stepId = "") {
    t = task; sel = stepId || t.steps.find((s) => s.state === "waiting" || s.state === "failed")?.id || t.steps.find((s) => s.state === "working")?.id || "plan";
    sig = ""; logFor = "";
    body.className = "tm-board";
    body.innerHTML = `<div class="tm-left"><p id="team-msg" class="tm-msg" role="status"></p><div class="tm-flow" id="tm-flow"></div></div><section class="tm-side" id="tm-side" aria-live="off"></section>`;
    draw();
    if (!models) loadModels().then(() => { if (t) { sig = ""; draw(); } }).catch(() => {});
  }
  function draw() { drawHead(); drawFlow(); drawStep(); }

  function drawHead() {
    const all = [t.plan, ...t.steps], used = all.reduce((n, s) => n + s.tokens, 0), cost = all.reduce((n, s) => n + s.cost, 0);
    const over = t.steps.filter((s) => ["done", "skipped"].includes(s.state)).length;
    const live = LIVE.includes(t.state);
    head.innerHTML = `<button class="link" id="tm-back" type="button">All tasks</button>
      <div class="tm-title"><h2 dir="auto">${esc(t.title)}</h2>
        <p>${pill(t.state, TASK[t.state] || t.state)} <span>${t.steps.length ? `${over} of ${t.steps.length} steps done` : ""}${used ? ` · ${tokens(used)} tokens` : ""}${cost ? ` · $${cost.toFixed(2)}` : ""}${t.project ? ` · ${esc(t.project)}` : ""}</span></p></div>
      <div class="tm-acts">
        ${live ? `<button class="btn ghost danger" id="tm-stop" type="button">Stop</button>` : `<button class="btn ghost danger" id="tm-del" type="button">Delete</button>`}
        ${t.state === "ready" ? `<button class="btn amber" id="tm-start" type="button">Start</button>` : ["stopped", "stuck"].includes(t.state) ? `<button class="btn amber" id="tm-start" type="button">Carry on</button>` : ""}
      </div>`;
    $("tm-back").onclick = () => home();
    const twice = (id, words, go) => { const b = $(id); if (b) b.onclick = () => { if (b.dataset.sure) return go(); b.dataset.sure = "1"; b.textContent = words; setTimeout(() => { if (b.isConnected) drawHead(); }, 4000); }; };
    twice("tm-stop", "Tap again to stop", () => act("stop"));
    twice("tm-del", "Tap again to delete", async () => { try { await post(`/api/team/${t.id}/delete`); home(); } catch (e) { say(e.message); } });
    const start = $("tm-start");
    if (start) start.onclick = async () => { start.disabled = true; if (await saving) await act("start"); if (start.isConnected) start.disabled = false; };
  }
  async function act(path, data) {
    say("");
    const id = t.id;
    try { const got = await post(`/api/team/${id}/${path}`, data); if (t?.id === id) { t = got; draw(); } return true; }
    catch (e) { say(e.message); return false; }
  }

  // The flow: a row per stage (a step sits below everything it needs), lines from each need.
  function stages() {
    const at = {}, find = (s) => (at[s.id] ??= s.needs.length ? 1 + Math.max(...s.needs.map((n) => find(step(n)))) : 0);
    const rows = []; t.steps.forEach((s) => (rows[find(s)] ||= []).push(s));
    return rows;
  }
  function node(s) {
    const plan = s.id === "plan", words = RUNNING.includes(s.state) || ["failed", "stopped", "queued"].includes(s.state) ? s.progress || STEP[s.state] : STEP[s.state];
    return `<button type="button" class="tm-node" data-step="${s.id}" data-state="${s.state}" aria-pressed="${s.id === sel}">
      <i class="tm-light" aria-hidden="true"></i>
      <b dir="auto">${plan ? (t.state === "done" ? "Plan and report" : "Plan") : esc(s.title)}</b>
      <span class="tm-who" dir="ltr">${esc(workerName(s.worker))}</span>
      ${plan ? "" : `<span class="tm-hard" data-hard="${s.hardness}" title="Hardness: ${s.hardness}"><i></i><i></i><i></i><i></i><em>${s.hardness}</em></span>`}
      <span class="tm-now" dir="auto">${esc(words)}</span><time data-from="${s.started || ""}" data-to="${s.ended || ""}"></time></button>`;
  }
  function drawFlow() {
    const flow = $("tm-flow"); if (!flow) return;
    const had = flow.contains(document.activeElement) ? document.activeElement.dataset.step : "";
    flow.innerHTML = `<svg class="tm-lines" aria-hidden="true"></svg><div class="tm-row">${node(t.plan)}</div>${stages().map((r) => `<div class="tm-row">${r.map(node).join("")}</div>`).join("")}
      ${t.state === "ready" ? `<button class="sw-add" id="tm-add" type="button"><span>+</span>Add a step</button>` : ""}`;
    flow.querySelectorAll("[data-step]").forEach((b) => {
      b.onclick = () => { sel = b.dataset.step; sig = ""; flow.querySelectorAll("[data-step]").forEach((x) => x.setAttribute("aria-pressed", x === b)); drawStep(); if (innerWidth < 900) $("tm-side").scrollIntoView({ behavior: "smooth" }); };
      b.addEventListener("pointerenter", () => flow.querySelectorAll(".tm-lines path").forEach((p) => p.classList.toggle("hi", p.dataset.from === b.dataset.step || p.dataset.to === b.dataset.step)));
      b.addEventListener("pointerleave", () => flow.querySelectorAll(".tm-lines path.hi").forEach((p) => p.classList.remove("hi")));
    });
    if (had) flow.querySelector(`[data-step="${had}"]`)?.focus({ preventScroll: true });
    if ($("tm-add")) $("tm-add").onclick = async () => {
      const last = t.steps[t.steps.length - 1];
      if (await savePlan([...t.steps, { id: "new", title: "New step", prompt: "Say what to do here.", hardness: "medium", needs: last ? [last.id] : [], worker: t.plan.worker }])) { sel = `s${t.steps.length}`; sig = ""; draw(); }
    };
    lines(); times();
  }
  function lines() {
    const flow = $("tm-flow"), svg = flow?.querySelector(".tm-lines"); if (!svg) return;
    const box = flow.getBoundingClientRect(), el = (id) => flow.querySelector(`[data-step="${id}"]`).getBoundingClientRect();
    svg.setAttribute("width", flow.scrollWidth); svg.setAttribute("height", flow.scrollHeight);
    const defs = `<defs><marker id="tm-arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M1 1.5L9 5L1 8.5Z" fill="currentColor"/></marker></defs>`;
    svg.innerHTML = defs + t.steps.flatMap((s) => (s.needs.length ? s.needs : ["plan"]).map((n) => {
      const a = el(n), b = el(s.id), x1 = a.left + a.width / 2 - box.left + flow.scrollLeft, x2 = b.left + b.width / 2 - box.left + flow.scrollLeft, y1 = a.bottom - box.top, y2 = b.top - box.top, m = (y1 + y2) / 2;
      const from = n === "plan" ? (t.state === "planning" ? "" : "done") : step(n).state;
      return `<path d="M${x1} ${y1}C${x1} ${m} ${x2} ${m} ${x2} ${y2}" data-from="${n}" data-to="${s.id}" marker-end="url(#tm-arr)" class="${RUNNING.includes(s.state) ? "live" : ["done", "skipped"].includes(from) ? "lit" : ""}"/>`;
    })).join("");
  }
  function times() {
    const now = Date.now() / 1000;
    body.querySelectorAll("time[data-from]").forEach((e) => { const a = +e.dataset.from; e.textContent = a ? span((+e.dataset.to || now) - a) : ""; });
  }

  // ---------------- the plan is changed on this side: the whole list goes back, checked by the computer
  function savePlan(steps) {
    const id = t.id;
    saving = saving.then(async () => {
      try {
        const got = await json(`/api/team/${id}/plan`, { method: "PUT", body: JSON.stringify({ steps }) });
        if (t?.id === id) { t = got; say(""); drawHead(); drawFlow(); }
        return true;
      } catch (e) { if (t?.id === id) { say(e.message); sig = ""; drawStep(true); } return false; }
    });
    const mine = saving;
    saving = saving.then(() => true); // one refused change (it's shown, and undone) doesn't hold up the next
    return mine;
  }
  const change = (id, fields) => savePlan(t.steps.map((s) => (s.id === id ? { ...s, ...fields } : s)));

  function drawStep(force = false) {
    const side = $("tm-side"); if (!side) return;
    if (sel !== "plan" && !t.steps.some((s) => s.id === sel)) sel = "plan";
    const s = step(sel), plan = sel === "plan", editing = t.state === "ready" && !plan;
    const now = JSON.stringify([t.id, sel, t.state, t.error, t.result, s.state, s.worker, s.tries, editing ? t.steps.map((x) => x.title) : 0, !!models]);
    if (now === sig && !force) return liveLine(s);
    const typing = side.contains(document.activeElement) && document.activeElement.matches("input,textarea,select") ? document.activeElement : null;
    if (editing && typing && !force && sig && JSON.parse(sig)[1] === sel && JSON.parse(sig)[2] === t.state) return; // don't pull the field from under them
    const draft = JSON.parse(sig || "[]")[1] === sel ? $("tm-say")?.value || "" : "";
    sig = now;
    const canPick = ["queued", "failed", "stopped"].includes(s.state) && !plan;
    const talk = plan ? (t.state === "ready" || t.state === "failed" ? "Ask for a change to the plan: split a step, use a lighter model…" : "")
      : s.tries && !["queued", "skipped"].includes(s.state) && !["wrapping"].includes(t.state) ? "Talk to this step: answer it, change course…" : "";
    side.innerHTML = `
      <header><h3 dir="auto">${plan ? "Plan" : esc(s.title)}</h3>${pill(s.state, plan && s.state === "done" ? "Done" : STEP[s.state] || s.state)}</header>
      ${plan && t.error ? `<p class="tm-msg bad">${esc(t.error)}</p>` : ""}
      ${plan && t.result ? `<div class="tm-report" dir="auto">${md(t.result)}</div>` : ""}
      ${plan && t.approach ? `<div class="tm-approach" dir="auto">${md(t.approach)}</div>` : ""}
      ${editing ? editor(s) : `
        ${canPick ? picker(s.worker, "step") : `<p class="hint">${esc(account(s.worker.account)?.label || s.worker.account)} · <span dir="ltr">${esc(workerName(s.worker))}</span></p>`}
        ${s.why ? `<p class="hint" dir="auto">${esc(s.why)}</p>` : ""}
        ${["failed", "stopped"].includes(s.state) && !plan ? `<p class="tm-msg bad" dir="auto">${esc(s.progress)}</p><div class="panel-actions"><button class="btn ghost" id="tm-skip" type="button">Skip it</button><button class="btn amber" id="tm-retry" type="button">Try again</button></div>` : ""}`}
      ${editing ? "" : `<p class="tprog ${RUNNING.includes(s.state) ? "live" : ""}" id="tm-prog"></p><div class="tlog tm-log" id="tm-log" tabindex="0" aria-label="What it did"></div>`}
      ${talk ? `<form class="tsay" id="tm-talk"><textarea id="tm-say" dir="auto" rows="2" placeholder="${esc(talk)}" aria-label="Message">${esc(draft)}</textarea></form>` : ""}
      <div class="panel-actions">
        ${editing && t.steps.length > 1 ? `<button class="btn ghost danger" id="tm-remove" type="button">Remove this step</button>` : ""}
        ${!plan && s.state === "queued" && ["working", "stuck", "stopped"].includes(t.state) ? `<button class="btn ghost" id="tm-skip" type="button">Skip it</button>` : ""}
        ${!plan && RUNNING.includes(s.state) ? `<button class="btn ghost danger" id="tm-halt" type="button">Stop this step</button>` : ""}
        ${talk ? `<button class="btn solid" form="tm-talk" type="submit" id="tm-send">${plan ? "Change the plan" : "Send"}</button>` : ""}</div>`;
    liveLine(s);
    if (editing) bindEditor(s); else {
      if (canPick) bindPicker(side, s.state === "queued" ? (worker) => act(`steps/${s.id}/assign`, { worker }) : null);
      loadLog();
    }
    const on = (id, go) => { if ($(id)) $(id).onclick = async (e) => { e.target.disabled = true; await go(); if (e.target.isConnected) e.target.disabled = false; }; };
    on("tm-skip", () => act(`steps/${s.id}/skip`));
    on("tm-halt", () => act(`steps/${s.id}/stop`));
    on("tm-retry", () => { const p = side.querySelector("[data-picker]"); return act(`steps/${s.id}/retry`, p ? { worker: picked(p) } : {}); });
    on("tm-remove", async () => { const list = t.steps.filter((x) => x.id !== s.id).map((x) => ({ ...x, needs: x.needs.filter((n) => n !== s.id) })); sel = "plan"; if (await savePlan(list)) { sig = ""; draw(); } });
    const form = $("tm-talk");
    if (form) {
      form.onsubmit = async (e) => {
        e.preventDefault();
        const text = $("tm-say").value.trim(); if (!text) return $("tm-say").focus();
        $("tm-send").disabled = true;
        if (await saving) { $("tm-say").value = ""; if (!(await act(plan ? "replan" : `steps/${s.id}/say`, { text })) && $("tm-say")) $("tm-say").value = text; }
        if ($("tm-send")) $("tm-send").disabled = false;
      };
      $("tm-say").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit(); } };
    }
  }
  function liveLine(s) { const p = $("tm-prog"); if (p) p.textContent = RUNNING.includes(s.state) ? s.progress : ""; }

  function editor(s) {
    return `<label class="tm-line"><span>Title</span><input id="tm-title" dir="auto" maxlength="90" value="${esc(s.title)}"></label>
      <label class="tm-goal"><span>What it's told to do</span><textarea id="tm-prompt" dir="auto" rows="8">${esc(s.prompt)}</textarea></label>
      <span class="tm-label" id="tm-hl">Hardness</span>
      <div class="effort-seg" role="radiogroup" aria-labelledby="tm-hl">${HARD.map((h) => `<button type="button" role="radio" aria-checked="${h === s.hardness}" data-hard="${h}">${h[0].toUpperCase() + h.slice(1)}</button>`).join("")}</div>
      <span class="tm-label">Who does it</span>${picker(s.worker, "step")}
      ${s.why ? `<p class="hint" dir="auto">The planner's reason: ${esc(s.why)}</p>` : ""}
      ${t.steps.length > 1 ? `<fieldset class="where"><legend>Starts after</legend>${t.steps.filter((x) => x.id !== s.id).map((x) => `<label class="check"><input type="checkbox" data-need="${x.id}" ${s.needs.includes(x.id) ? "checked" : ""}><span dir="auto">${esc(x.title)}</span></label>`).join("")}</fieldset>` : ""}`;
  }
  function bindEditor(s) {
    const side = $("tm-side");
    $("tm-title").onchange = (e) => change(s.id, { title: e.target.value.trim() || s.title });
    $("tm-prompt").onchange = (e) => change(s.id, { prompt: e.target.value });
    side.querySelectorAll("[data-hard]").forEach((b) => (b.onclick = () => { side.querySelectorAll("[data-hard]").forEach((x) => x.setAttribute("aria-checked", x === b)); change(s.id, { hardness: b.dataset.hard }); }));
    side.querySelectorAll("[data-need]").forEach((c) => (c.onchange = () => change(s.id, { needs: [...side.querySelectorAll("[data-need]:checked")].map((x) => x.dataset.need) })));
    bindPicker(side, (worker) => change(s.id, { worker }));
  }

  // ---------------- a step's log
  async function loadLog() {
    const key = `${t.id}/${sel}`;
    if (logFor !== key) { log = []; logFor = key; }
    fillLog();
    try {
      const got = await json(`/api/team/${t.id}/steps/${sel}/log?since=${log.length ? log[log.length - 1].n : 0}`);
      if (logFor !== key) return;
      got.log.forEach(keep); fillLog();
    } catch (e) { say(e.message); }
  }
  const keep = (e) => { if (!log.some((x) => x.n === e.n)) { log.push(e); log.sort((a, b) => a.n - b.n); return true; } return false; };
  function fillLog() {
    const el = $("tm-log"); if (!el) return;
    el.innerHTML = log.length ? "" : `<p class="hint">Nothing yet.</p>`;
    log.forEach((e) => entry(el, e));
    el.scrollTop = el.scrollHeight;
  }
  function entry(el, e) {
    const ev = e.ev, at = new Date(e.at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    const line = (cls, html) => `<p class="tstep ${cls}"><i></i><span>${html}</span></p>`;
    if (ev.type === "tool_result") {
      const d = [...el.querySelectorAll("details[data-tool]")].reverse().find((x) => x.dataset.tool === ev.id); if (!d) return;
      d.classList.add(ev.ok ? "ok" : "failed"); d.querySelector("pre").textContent = ev.output || "(no output)"; return;
    }
    const html = {
      user: () => `<div class="tmsg user"><p dir="auto">${esc(ev.text)}</p></div>`,
      text: () => `<div class="tmsg alfred" dir="auto">${md(sel === "plan" ? String(ev.text).replace(/```json[\s\S]*```/, "").trim() || "The plan, shown as steps." : ev.text)}</div>`,
      tool: () => `<details class="tm-tool" data-tool="${esc(ev.id)}"><summary><i></i><span>${esc(ev.verb)} <code dir="ltr">${esc(ev.summary)}</code></span><time>${at}</time></summary><pre dir="ltr">Running…</pre></details>`,
      approval: () => line("ask", `Asked for your go-ahead: ${esc(ev.title)}`),
      approval_closed: () => line(ev.allowed ? "" : "failed", `${ev.allowed ? "Allowed" : "Declined"}${ev.by ? ` by ${esc(ev.by)}` : ""}`),
      file: () => line("file", `Sent <b dir="auto">${esc(ev.name)}</b> <button class="link" type="button" data-file>Get it</button>`),
      error: () => line("failed", esc(ev.message)),
      alert: () => line("", esc(ev.text)),
    }[ev.type]?.();
    if (!html) return;
    el.insertAdjacentHTML("beforeend", html);
    const f = el.lastElementChild.querySelector("[data-file]"); if (f) f.onclick = () => getFile?.({ id: ev.id, name: ev.name, mime: ev.mime || "" }, f);
  }

  // ---------------- live, from the computer
  function onTeam(v) { if (root.hidden || t?.id !== v.id) return; t = v; draw(); }
  function onStep(id, v) {
    if (root.hidden || t?.id !== id) return;
    const s = step(v.id); if (s.id !== v.id) return;
    Object.assign(s, v);
    const n = $("tm-flow")?.querySelector(`[data-step="${v.id}"] .tm-now`); if (n) n.textContent = v.progress;
    if (sel === v.id) liveLine(s);
  }
  function onEvent(id, stepId, e) {
    if (root.hidden || logFor !== `${id}/${stepId}` || !keep(e)) return;
    const el = $("tm-log"); if (!el) return;
    if (log.length === 1) el.innerHTML = "";
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    entry(el, e); if (near) el.scrollTop = el.scrollHeight;
  }
  function tick() { clearInterval(clock); clock = setInterval(() => (root.hidden ? clearInterval(clock) : times()), 1000); }
  function close() { root.hidden = true; clearInterval(clock); }
  $("team-close").onclick = close;
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !root.hidden && $("sheet").hidden && !e.defaultPrevented) close(); });
  addEventListener("resize", () => { if (!root.hidden && t) lines(); });
  return {
    open: () => { root.hidden = false; tick(); home(); $("team-close").focus(); }, show, close, onTeam, onStep, onEvent,
    onGone: (id) => { if (!root.hidden && t?.id === id) home("That task was deleted."); },
    refresh: () => { if (!root.hidden && t) show(t.id, sel); },          // back after a lost connection
    reset: () => { close(); t = null; models = null; asking = null; },   // another computer
    words: TASK,
  };
}
