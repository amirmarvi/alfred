// Skills (core/alfredo/skills.py): the person says what a piece of work is and how they want it, a brain of their choice
// writes the guide, they look it over, and from then on /its-name does it that way. Also the "/" list over the composer.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const when = (at) => new Date(at * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const EFFORT = { low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max", ultra: "Ultra", minimal: "Minimal", none: "None" };

export function makeSkills({ api, toast, md, onRun }) {
  const root = $("skills"), rail = $("skills-rail"), main = $("skills-main");
  let v = null, at = { page: "" }, models = null, people = null, form = {}, draft = null, writing = "", timer = 0;

  const json = async (path, opt) => {
    const r = await api(path, opt).catch(() => null);
    const j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't reach the computer. Check the connection and try again.");
    return j;
  };
  const post = (path, data = {}) => json(path, { method: "POST", body: JSON.stringify(data) });
  const get = (n) => v?.skills.find((s) => s.name === n);
  const msg = (words, bad = true) => { const p = $("sk-msg"); if (p) { p.textContent = words; p.classList.toggle("bad", bad); } else if (words) toast(words); };
  const load = async () => { v = await json("/api/skills"); return v; };

  function drawRail() {
    const row = (s) => `<button class="cr-tab" type="button" data-skill="${esc(s.name)}" ${at.name === s.name ? "aria-current=true" : ""}><span dir="auto">${esc(s.name)}</span></button>`;
    const mine = v.skills.filter((s) => s.own), rest = v.skills.filter((s) => !s.own);
    rail.innerHTML = `<button class="btn cr-invite" type="button" data-new>Make a skill</button>
      <h3>Yours</h3>${mine.map(row).join("") || `<p class="hint">None yet.</p>`}<h3>Built in</h3>${rest.map(row).join("")}`;
    rail.querySelector("[data-new]").onclick = () => go({ page: "new" });
    rail.querySelectorAll("[data-skill]").forEach((b) => (b.onclick = () => go({ page: "one", name: b.dataset.skill })));
  }
  function go(to) { at = to; if (to.page !== "draft") clearInterval(timer); draw(); }
  function draw() { drawRail(); main.scrollTop = 0; ({ new: maker, one, edit, draft: waiting })[at.page || "new"](); }

  // ---------------- making one
  function picker() {
    if (!models) { json("/api/team/models").then((m) => { models = m; if ($("sk-brain")) { $("sk-brain").innerHTML = picker(); bindPicker(); } }).catch(() => {}); return `<p class="hint">Asking your accounts which models they have…</p>`; }
    const ok = models.accounts.filter((a) => a.models.length); if (!ok.length) return `<p class="hint">The brain you're using now writes it.</p>`;
    form.who ||= { account: models.active.account, model: models.active.model || "", effort: models.active.effort || "" };
    const a = ok.find((x) => x.account === form.who.account) || ok[0], m = a.models.find((x) => x.id === form.who.model) || a.models[0];
    form.who = { account: a.account, model: m.id, effort: m.efforts.includes(form.who.effort) ? form.who.effort : "" };
    const opt = (val, words, on) => `<option value="${esc(val)}" ${on ? "selected" : ""}>${esc(words)}</option>`;
    return `<div class="tm-pick"><label><span>Written by</span><select data-w="account">${ok.map((x) => opt(x.account, x.label, x === a)).join("")}</select></label>
      <label><span>Model</span><select data-w="model">${a.models.map((x) => opt(x.id, x.label, x === m)).join("")}</select></label>
      <label><span>Effort</span><select data-w="effort" ${m.efforts.length ? "" : "disabled"}>${opt("", m.efforts.length ? "Default" : "No setting", !form.who.effort)}${m.efforts.map((e) => opt(e, EFFORT[e] || e, e === form.who.effort)).join("")}</select></label></div>`;
  }
  const bindPicker = () => main.querySelectorAll("[data-w]").forEach((s) => (s.onchange = () => { form.who[s.dataset.w] = s.value; if (s.dataset.w === "account") form.who.model = ""; $("sk-brain").innerHTML = picker(); bindPicker(); }));
  function maker() {
    main.innerHTML = `<div class="cr-scroll"><form class="cr-form sk-form" id="sk-form"><h2>Make a skill</h2>
      <p class="hint">Say it in your own words. A brain writes the steps, you look them over, and from then on Alfred does it that way each time.</p>
      <label>What should it do<textarea id="sk-what" rows="3" dir="auto" placeholder="For example: write the release notes of a project and put them in a PDF">${esc(form.what)}</textarea></label>
      <label>How do you want it done<textarea id="sk-how" rows="5" dir="auto" placeholder="Steps, tools, things to always or never do, tone, language, order">${esc(form.how)}</textarea></label>
      <label>An example of a good result (optional)<textarea id="sk-sample" rows="3" dir="auto">${esc(form.sample)}</textarea></label>
      ${v.talk ? `<label class="vt-check"><input type="checkbox" id="sk-talk" ${form.talk ? "checked" : ""}> Learn it from the conversation we're in now</label>` : ""}
      <div id="sk-brain">${picker()}</div><p class="tm-msg" id="sk-msg" role="alert"></p>
      <div class="cr-acts"><button class="btn amber" type="submit">Write the skill</button><button class="btn" type="button" id="sk-hand">Write it myself</button></div></form></div>`;
    bindPicker();
    const keep = () => { form.what = $("sk-what").value.trim(); form.how = $("sk-how").value.trim(); form.sample = $("sk-sample").value.trim(); form.talk = !!$("sk-talk")?.checked; };
    $("sk-hand").onclick = () => { keep(); draft = { name: "", description: "", guide: "## Inputs\nNone.\n\n## Steps\n1. \n\n## Rules\n- \n\n## Result\n\n## Done when\n- ", guesses: [], was: "" }; go({ page: "edit" }); };
    $("sk-form").onsubmit = (e) => { e.preventDefault(); keep(); start({ what: form.what, how: form.how, sample: form.sample, talk: form.talk, worker: form.who }, ""); };
  }
  async function start(data, was) {
    try { writing = (await post("/api/skills/write", data)).id; } catch (e) { return msg(e.message); }
    at = { page: "draft", name: was, since: Date.now(), back: was ? "one" : "new" }; draw();
  }
  function waiting() {
    main.innerHTML = `<div class="cr-scroll"><h2>${at.name ? "Changing the skill" : "Writing the skill"}</h2><p class="hint" id="sk-wait">This takes a minute or so. You can close this page; it's here when you come back.</p><p class="tm-msg" id="sk-msg" role="alert"></p></div>`;
    clearInterval(timer);
    const look = async () => {
      let d; try { d = await json(`/api/skills/draft/${writing}`); } catch (e) { return msg(e.message); }
      if (d.state === "writing" || at.page !== "draft") return;
      clearInterval(timer);
      if (d.state === "failed") { const back = at.back, name = at.name; go({ page: back, name }); return msg(d.error); }
      draft = { ...d.draft, name: at.name || d.draft.name, was: at.name || "" }; writing = ""; form = { who: form.who }; go({ page: "edit", name: draft.was });
    };
    timer = setInterval(look, 1500); look();
  }

  // ---------------- looking it over, changing it by hand
  function edit() {
    const d = draft, before = d.was && get(d.was);
    main.innerHTML = `<div class="cr-scroll"><form class="cr-form sk-form" id="sk-form"><h2>${d.was ? "Look over the change" : "Look it over"}</h2>
      ${d.guesses?.length ? `<div class="cr-ask"><p>It assumed this. Correct it below if it's wrong.</p><ul>${d.guesses.map((g) => `<li dir="auto">${esc(g)}</li>`).join("")}</ul></div>` : ""}
      <div class="cr-two"><label>Name<input id="sk-name" value="${esc(d.name)}" maxlength="60" required placeholder="release-notes"></label>
        <label>When Alfred uses it<input id="sk-desc" value="${esc(d.description)}" dir="auto" maxlength="200"></label></div>
      <label>The guide he follows<textarea id="sk-guide" rows="24" dir="auto" spellcheck="false" required>${esc(d.guide)}</textarea></label>
      <p class="tm-msg" id="sk-msg" role="alert"></p>
      <div class="cr-acts"><button class="btn amber" type="submit">Save</button><button class="btn" type="button" id="sk-no">${before ? "Leave it as it was" : "Throw it away"}</button></div></form></div>`;
    $("sk-no").onclick = () => { draft = null; go(before ? { page: "one", name: before.name } : { page: "new" }); };
    $("sk-form").onsubmit = async (e) => { e.preventDefault();
      try { const r = await post("/api/skills/save", { name: $("sk-name").value, description: $("sk-desc").value, guide: $("sk-guide").value, was: d.was }); draft = null; await load(); go({ page: "one", name: r.name }); toast("Saved."); } catch (x) { msg(x.message); } };
  }

  // ---------------- one skill: run it, change it, share it
  function one() {
    const s = get(at.name); if (!s) return go({ page: "new" });
    main.innerHTML = `<div class="cr-scroll sk-one"><h2>${esc(s.name)}</h2><p class="hint" dir="auto">${esc(s.description)}</p>
      <form class="cr-form sk-run" id="sk-run">${s.inputs.map((i, n) => `<label><span dir="auto">${esc(i.name)}${i.optional ? " (optional)" : ""}</span><input data-in="${n}" dir="auto" placeholder="${esc(i.what)}"></label>`).join("")}
        <label>${s.inputs.length ? "Anything else" : "Anything to add"} (optional)<input id="sk-extra" dir="auto"></label>
        <div class="cr-acts"><button class="btn amber" type="submit">Run it now</button><span class="hint">or type <code dir="ltr">/${esc(s.name)}</code> to Alfred</span></div></form>
      ${s.own ? `<form class="cr-form" id="sk-change"><label>Not quite the way you want it? Say what to change<textarea id="sk-note" rows="2" dir="auto"></textarea></label>
        <p class="tm-msg" id="sk-msg" role="alert"></p><div class="cr-acts"><button class="btn" type="submit">Change it</button><button class="btn" type="button" id="sk-edit">Edit it myself</button></div></form>` : `<p class="tm-msg" id="sk-msg" role="alert"></p><div class="cr-acts"><button class="btn" type="button" id="sk-edit">Make my own version</button></div>`}
      <h3>The guide</h3><div class="sk-guide" dir="auto">${md(s.guide)}</div>
      ${s.own ? `<div id="sk-old"></div><div class="cr-acts sk-end"><select id="sk-share" aria-label="Share with a teammate" hidden></select><button class="link danger" type="button" id="sk-del">Delete this skill</button></div>` : ""}</div>`;
    $("sk-run").onsubmit = (e) => { e.preventDefault();
      const vals = s.inputs.map((i, n) => [i.name, main.querySelector(`[data-in="${n}"]`).value.trim()]).filter(([, x]) => x).map(([k, x]) => `${k}: ${x}`), more = $("sk-extra").value.trim();
      close(); onRun(`/${s.name} ${[...vals, more].filter(Boolean).join(", ")}`.trim()); };
    $("sk-edit").onclick = () => { draft = { name: s.name, description: s.description, guide: s.guide, guesses: [], was: s.own ? s.name : "" }; go({ page: "edit", name: s.name }); };
    if (!s.own) return;
    $("sk-change").onsubmit = (e) => { e.preventDefault(); const t = $("sk-note").value.trim(); if (t) start({ name: s.name, change: t, worker: form.who }, s.name); };
    $("sk-del").onclick = async (e) => { if (!e.target.dataset.sure) { e.target.dataset.sure = 1; e.target.textContent = "Press again to delete it"; return; } try { await post("/api/skills/delete", { name: s.name }); await load(); go({ page: "new" }); toast("Deleted."); } catch (x) { msg(x.message); } };
    json(`/api/skills/${encodeURIComponent(s.name)}/versions`).then(({ versions: old }) => {
      const box = $("sk-old"); if (!box || at.name !== s.name || !old.length) return;
      box.innerHTML = `<h3>Older versions</h3>${old.map((o, n) => `<details class="skill"><summary><span class="what">${esc(when(o.at))}</span></summary><div class="sk-guide" dir="auto">${md(o.guide)}</div><button class="link" type="button" data-back="${n}">Go back to this one</button></details>`).join("")}`;
      box.querySelectorAll("[data-back]").forEach((b) => (b.onclick = async () => { const o = old[+b.dataset.back]; try { await post("/api/skills/save", { name: s.name, was: s.name, description: o.description, guide: o.guide }); await load(); draw(); toast("The older version is back."); } catch (x) { msg(x.message); } }));
    }).catch(() => {});
    (people ? Promise.resolve(people) : json("/api/crew").then((c) => (people = (c.people || []).filter((p) => p.state === "friend")))).then((ps) => {
      const box = $("sk-share"); if (!box || !ps.length) return;
      box.hidden = false; box.innerHTML = `<option value="">Share with a teammate…</option>${ps.map((p) => `<option value="${esc(p.pid)}">${esc(p.name)}</option>`).join("")}`;
      box.onchange = async () => { const p = ps.find((x) => x.pid === box.value); if (!p) return; try { await post("/api/crew/skills", { from_skill: s.name, name: s.name, description: s.description, members: [p.pid] }); toast(`Sent to ${p.name}. They choose whether to add it.`); } catch (x) { msg(x.message); } box.value = ""; };
    }).catch(() => {});
  }

  const close = () => { root.hidden = true; clearInterval(timer); main.innerHTML = rail.innerHTML = ""; };
  $("skills-close").onclick = close;
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !root.hidden && !e.defaultPrevented) close(); });

  // ---------------- "/" in the composer
  const input = $("input"), menu = $("slash"); let pick = 0, rows = [];
  const hide = () => { menu.hidden = true; rows = []; input.removeAttribute("aria-activedescendant"); };
  function choose(s) { input.value = `/${s.name} `; hide(); input.focus(); input.dispatchEvent(new Event("input", { bubbles: true })); }
  function list() {
    menu.innerHTML = rows.map((s, i) => `<button type="button" role="option" id="slash-${i}" aria-selected="${i === pick}" data-i="${i}"><b dir="ltr">/${esc(s.name)}</b><span dir="auto">${esc(s.inputs.length ? s.inputs.map((x) => x.name).join(", ") + ". " : "")}${esc(s.description)}</span></button>`).join("");
    input.setAttribute("aria-activedescendant", `slash-${pick}`);
    menu.querySelectorAll("[data-i]").forEach((b) => { b.onpointerdown = (e) => e.preventDefault(); b.onclick = () => choose(rows[+b.dataset.i]); });
    menu.querySelector("[aria-selected=true]")?.scrollIntoView({ block: "nearest" });
  }
  input.addEventListener("input", async () => {
    const m = /^\/([\w-]*)$/.exec(input.value); if (!m) return hide();
    if (!v || !m[1]) await load().catch(() => {});
    if (!v || !/^\/[\w-]*$/.test(input.value)) return hide();
    const w = input.value.slice(1).toLowerCase();
    rows = v.skills.filter((s) => s.name.includes(w)).sort((a, b) => b.own - a.own || !a.name.startsWith(w) - !b.name.startsWith(w)).slice(0, 8); pick = 0;
    if (!rows.length || (rows.length === 1 && rows[0].name === w)) return hide();
    menu.hidden = false; list();
  });
  input.addEventListener("keydown", (e) => {
    if (menu.hidden) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { pick = (pick + (e.key === "ArrowDown" ? 1 : rows.length - 1)) % rows.length; list(); }
    else if (e.key === "Enter" || e.key === "Tab") choose(rows[pick]);
    else if (e.key === "Escape") hide();
    else return;
    e.preventDefault(); e.stopImmediatePropagation();
  }, true);
  input.addEventListener("blur", () => setTimeout(hide, 150));

  return {
    async open(name = "") {
      root.hidden = false; main.innerHTML = `<p class="empty" style="padding:22px">Opening…</p>`;
      try { await load(); } catch (e) { main.innerHTML = `<p class="empty" style="padding:22px">${esc(e.message)}</p>`; return; }
      go(name ? { page: "one", name } : draft ? { page: "edit", name: draft.was } : writing ? { ...at, page: "draft" } : { page: "new" });
      $("skills-close").focus({ preventScroll: true });
    },
    close,
    async on(ev) {
      if (ev.draft && ev.draft === writing && root.hidden) toast("The skill is written. Open Skills to look it over.");
      if (!ev.draft) { await load().catch(() => {}); if (!root.hidden && at.page === "one" && !main.contains(document.activeElement)) draw(); else if (!root.hidden) drawRail(); }
    },
  };
}
