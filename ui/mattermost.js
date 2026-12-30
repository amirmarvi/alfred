// Mattermost (core/alfredo/mattermost.py): the person's chats on the left, the open one on the right. Messages are read
// from the server each time; nothing is kept here after closing. Everything people write is shown as plain text.

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const time = (at) => new Date(at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const day = (at) => { const d = new Date(at * 1000), n = new Date(), y = new Date(Date.now() - 864e5);
  return d.toDateString() === n.toDateString() ? "Today" : d.toDateString() === y.toDateString() ? "Yesterday" : d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" }); };
const words = (s) => esc(s).replace(/https?:\/\/[^\s<]+[^\s<.,;:!?)\]]/g, (u) => (u.includes("&quot;") ? u : `<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`));
const NOTIFY = { me: "Messages to me and mentions", all: "Everything I haven't muted", off: "Nothing" };

export function makeMattermost({ api, toast, getFile }) {
  const root = $("mm"), body = $("mm-body"), count = $("mm-count");
  let v = null, at = "", page = "", q = "", posts = [], more = false, thread = "", people = [], hits = null, way = "login", asked = 0, later = 0, sending = false;
  const drafts = {};

  const json = async (path, opt) => {
    const r = await api(path, opt).catch(() => null), j = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) throw new Error(typeof j.detail === "string" ? j.detail : "Couldn't reach the computer. Check the connection and try again.");
    return j;
  };
  const post = (what, data = {}) => json(`/api/mattermost/${what}`, { method: "POST", body: JSON.stringify(data) });
  const chat = () => v?.chats.find((c) => c.id === at);
  const looking = () => !root.hidden && !document.hidden;

  function badge() { const n = (v?.chats || []).reduce((s, c) => s + (c.muted && !c.mentions ? 0 : c.mentions), 0); count.hidden = !n; count.textContent = n > 99 ? "99+" : n; }
  async function load() { v = await json("/api/mattermost"); badge(); }

  // ---------------- connecting
  function connect() {
    root.classList.remove("has-chat");
    if (v?.off) { body.innerHTML = `<p class="empty mm-none">${esc(v.off)}</p>`; return; }
    body.innerHTML = `<form class="vt-gate mm-gate" id="mm-form" autocomplete="off"><h2>Connect Mattermost</h2>
      <p>Alfred reads and writes there as you, and tells you here and on your phone when somebody needs you.</p>
      <label>Address<input id="mm-url" dir="ltr" placeholder="https://chat.example.com" value="${esc(v?.preset || "")}" required></label>
      <div class="bd-tabs" role="group" aria-label="How to sign in">${[["login", "Password"], ["token", "Access token"]].map(([k, w]) => `<button type="button" data-way="${k}" aria-pressed="${way === k}">${w}</button>`).join("")}</div>
      ${way === "login" ? `<label>Username or email<input id="mm-login" dir="ltr" autocomplete="off" required></label><label>Password<input id="mm-pw" type="password" dir="ltr" autocomplete="off" required></label>
        <label>Authenticator code, if you use one<input id="mm-code" dir="ltr" inputmode="numeric" autocomplete="off"></label><p class="hint">Alfred keeps the sign-in, not the password.</p>`
      : `<label>Personal access token<input id="mm-token" type="password" dir="ltr" autocomplete="off" required></label><p class="hint">In Mattermost: your picture, Profile, Security, Personal Access Tokens. If it isn't there, your admin has them turned off. Use the password instead.</p>`}
      <p class="tm-msg" id="mm-msg" role="alert"></p><button class="btn amber" type="submit">Connect</button></form>`;
    body.querySelectorAll("[data-way]").forEach((b) => (b.onclick = () => { const url = $("mm-url").value; way = b.dataset.way; connect(); $("mm-url").value = url; }));
    $("mm-form").onsubmit = async (e) => {
      e.preventDefault(); const b = e.target.querySelector("[type=submit]"), m = $("mm-msg"); b.disabled = true; m.classList.remove("bad"); m.textContent = "Connecting…";
      try { v = await post("connect", { url: $("mm-url").value, login: $("mm-login")?.value, password: $("mm-pw")?.value, code: $("mm-code")?.value, token: $("mm-token")?.value }); badge(); draw(); toast("Mattermost is connected."); }
      catch (x) { m.textContent = x.message; m.classList.add("bad"); b.disabled = false; }
    };
  }

  // ---------------- the list
  const row = (c) => `<button class="mm-chat ${c.unread && !c.muted ? "new" : ""}" type="button" data-chat="${esc(c.id)}" ${at === c.id && !page ? "aria-current=true" : ""}>
    <b dir="auto">${c.kind === "channel" || c.kind === "private" ? `<i aria-hidden="true">#</i>` : ""}${esc(c.name)}</b>
    ${c.mentions ? `<span class="cr-hot">${c.mentions}</span>` : c.unread && !c.muted ? `<span class="mm-dot" role="img" aria-label="${c.unread} new"></span>` : ""}</button>`;
  function list() {
    const box = $("mm-chats"); if (!box) return;
    const w = q.toLowerCase().split(/\s+/).filter(Boolean), fit = v.chats.filter((c) => w.every((x) => `${c.name} ${c.handle} ${c.user} ${c.team}`.toLowerCase().includes(x)));
    const direct = (c) => c.kind === "person" || c.kind === "group", parts = w.length ? [["Chats", fit]] : [["Unread", fit.filter((c) => c.unread && !c.muted)], ["People", fit.filter((c) => direct(c) && !(c.unread && !c.muted))], ["Channels", fit.filter((c) => !direct(c) && !(c.unread && !c.muted))]];
    const known = new Set(v.chats.filter((c) => c.kind === "person").map((c) => c.user)), rest = w.length ? people.filter((p) => !known.has(p.username)) : [];
    box.innerHTML = parts.filter(([, l]) => l.length).map(([t, l]) => `<h3>${t}</h3>${l.map(row).join("")}`).join("")
      + (rest.length ? `<h3>Start a chat</h3>${rest.map((p) => `<button class="mm-chat" type="button" data-person="${esc(p.id)}"><b dir="auto">${esc(p.name)}</b><small dir="ltr">@${esc(p.username)}</small></button>`).join("")}` : "")
      + (w.length ? `<button class="link mm-deep" type="button" id="mm-deep">Search messages for “${esc(q.trim())}”</button>` : "") || `<p class="empty">No chats yet. Type a name above to start one.</p>`;
    box.querySelectorAll("[data-chat]").forEach((b) => (b.onclick = () => show(b.dataset.chat)));
    box.querySelectorAll("[data-person]").forEach((b) => (b.onclick = async () => { try { const c = await post("direct", { id: b.dataset.person }); await load(); if (!v.chats.some((x) => x.id === c.id)) v.chats.unshift(c); q = $("mm-q").value = ""; show(c.id); } catch (e) { toast(e.message); } }));
    if ($("mm-deep")) $("mm-deep").onclick = deep;
    const n = $("mm-state"); n.textContent = v.error || (v.live ? "" : "No live connection. Looking every half minute."); n.hidden = !n.textContent;
  }
  function draw() {
    if (!v?.on) return connect();
    body.innerHTML = `<aside class="mm-list"><div class="mm-find"><input id="mm-q" type="search" placeholder="Find a person, channel or message" aria-label="Find a person, channel or message" value="${esc(q)}"></div>
      <p class="hint mm-state" id="mm-state" role="status" hidden></p><div id="mm-chats"></div><button class="link mm-set" id="mm-set" type="button">Settings</button></aside><div class="mm-main" id="mm-main"></div>`;
    $("mm-q").oninput = (e) => { q = e.target.value; people = []; list(); clearTimeout(later); const w = q.trim(); if (w.length > 1) later = setTimeout(async () => { try { const got = (await post("people", { words: w })).people; if (q.trim() === w) { people = got; list(); } } catch { /* the chats are still there */ } }, 250); };
    $("mm-q").onkeydown = (e) => { if (e.key === "Enter" && q.trim()) { const b = $("mm-chats").querySelector("[data-chat],[data-person]"); b ? b.click() : deep(); } };
    $("mm-set").onclick = () => { page = "set"; settings(); list(); };
    list(); page === "set" ? settings() : page === "hits" ? found() : talk();
  }

  // ---------------- one chat
  async function show(id, keep = false) {
    if (!keep) stash(); at = id; page = ""; thread = ""; posts = []; more = false; root.classList.add("has-chat"); list(); talk("Reading…");
    await read(true);
  }
  async function read(whole = false) {
    const id = at, n = ++asked;
    try {
      const got = await post("posts", { id }); if (id !== at || n !== asked || root.hidden) return;
      const old = whole ? [] : posts.filter((p) => got.posts.length && p.at < got.posts[0].at);
      more = old.length ? more : got.more; posts = [...old, ...got.posts];
      if (page || !$("mm-msgs")) return;
      lines(); const c = chat();
      if (looking() && (c?.unread || c?.mentions)) { v = await post("seen", { id }); badge(); list(); }
    } catch (e) { if (id === at && $("mm-msgs") && !page) posts.length ? toast(e.message) : ($("mm-msgs").innerHTML = `<p class="empty">${esc(e.message)}</p>`); }
  }
  const stash = () => { const t = $("mm-text"); if (t && at) drafts[at] = t.value; };
  function talk(note = "") {
    const main = $("mm-main"), c = chat();
    if (!c) { root.classList.remove("has-chat"); main.innerHTML = `<p class="empty mm-none">Choose a chat, or ask Alfred “what's new in Mattermost?”</p>`; return; }
    main.innerHTML = `<header class="mm-top"><button class="link mm-back" type="button">Back</button><div><h2 dir="auto">${c.handle ? "#" : ""}${esc(c.name)}</h2><p>${esc(c.user ? "@" + c.user : c.team)}${c.muted ? `${c.user || c.team ? ", " : ""}muted` : ""}</p></div></header>
      <div class="cr-msgs" id="mm-msgs" aria-live="polite">${note ? `<p class="empty">${esc(note)}</p>` : ""}</div>
      <form class="cr-say mm-say" id="mm-say"><p class="mm-re" id="mm-re" hidden></p><label class="btn mm-file">File<input type="file" id="mm-file" aria-label="Send a file"></label>
      <textarea id="mm-text" rows="1" dir="auto" placeholder="Write to ${esc(c.name)}" aria-label="Write to ${esc(c.name)}">${esc(drafts[at] || "")}</textarea><button class="btn amber" type="submit">Send</button></form>`;
    main.querySelector(".mm-back").onclick = () => { stash(); at = ""; list(); talk(); };
    $("mm-say").onsubmit = (e) => { e.preventDefault(); send(); };
    $("mm-text").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } };
    $("mm-file").onchange = (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) send(f); };
    if (posts.length) lines(); re();
    if (matchMedia("(pointer: fine)").matches) $("mm-text").focus();
  }
  function re() { const p = $("mm-re"), t = posts.find((x) => x.id === thread); if (!p) return; p.hidden = !thread;
    p.innerHTML = thread ? `<span dir="auto">Replying to ${esc(t?.who || "a message")}: ${esc((t?.text || "").slice(0, 90))}</span> <button class="link" type="button">Cancel</button>` : ""; if (thread) p.querySelector("button").onclick = () => { thread = ""; re(); }; }
  function lines(keep = null) {
    const box = $("mm-msgs"); if (!box) return;
    const low = box.scrollHeight - box.scrollTop - box.clientHeight < 80 || !box.querySelector(".cr-msg"), y = box.scrollTop; let d = "", by = "";
    box.innerHTML = (more ? `<button class="link mm-more" type="button" id="mm-more">Earlier messages</button>` : "") + (posts.map((p) => {
      const dd = day(p.at), head = dd !== d ? `<p class="cr-day">${dd}</p>` : ""; if (head) by = ""; d = dd;
      if (p.note) { by = ""; return head + `<p class="cr-day" dir="auto">${esc(p.text)}</p>`; }
      const name = !p.mine && by !== p.who && chat()?.kind !== "person" ? `<b class="mm-who" dir="auto">${esc(p.who)}</b>` : ""; by = p.who;
      const up = p.root && posts.find((x) => x.id === p.root);
      return head + `<div class="cr-msg ${p.mine ? "mine" : ""}">${name}${p.root ? `<span class="mm-up" dir="auto">${up ? `${esc(up.who)}: ${esc(up.text.slice(0, 80))}` : "Reply to an earlier message"}</span>` : ""}
        ${p.text ? `<p dir="auto">${words(p.text)}</p>` : ""}${p.files.map((f) => `<button class="cr-file" type="button" data-file="${esc(f.id)}"><b dir="auto">${esc(f.name)}</b><span>Get the file</span></button>`).join("")}
        <small>${time(p.at)}${p.edited ? ", edited" : ""}${p.marks.length ? ` · ${esc([...new Set(p.marks)].map((m) => m.replace(/_/g, " ")).join(", "))}` : ""} <button class="link mm-reply" type="button" data-re="${esc(p.root || p.id)}">Reply</button></small></div>`; }).join("") || `<p class="empty">No messages yet.</p>`);
    box.scrollTop = keep !== null ? box.scrollHeight - keep : low ? box.scrollHeight : y;
    box.querySelectorAll("[data-re]").forEach((b) => (b.onclick = () => { thread = b.dataset.re; re(); $("mm-text").focus(); }));
    box.querySelectorAll("[data-file]").forEach((b) => (b.onclick = () => { const f = posts.flatMap((p) => p.files).find((x) => x.id === b.dataset.file); getFile({ id: "mm-" + f.id, name: f.name, mime: f.mime }, b.querySelector("span")); }));
    if ($("mm-more")) $("mm-more").onclick = async (e) => { e.target.disabled = true; const id = at; try { const got = await post("posts", { id, before: posts[0].id }); if (id !== at) return; const from = box.scrollHeight - box.scrollTop; posts = [...got.posts, ...posts]; more = got.more; lines(from); } catch (x) { e.target.disabled = false; toast(x.message); } };
  }
  async function send(file = null) {
    const t = $("mm-text"), text = t.value.trim(), id = at, re_ = thread; if (sending || (!text && !file)) return;
    sending = true; const b = $("mm-say").querySelector("[type=submit]"); b.disabled = true;
    try {
      const files = file ? [(await json(`/api/mattermost/upload?chat=${encodeURIComponent(id)}&name=${encodeURIComponent(file.name)}`, { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } })).id] : [];
      const p = await post("send", { id, text, thread: re_, files }); drafts[id] = "";
      if (id === at && $("mm-text") && !page) { if ($("mm-text").value.trim() === text) $("mm-text").value = ""; thread = ""; re(); if (!posts.some((x) => x.id === p.id)) posts.push(p); lines(); $("mm-msgs").scrollTop = 1e9; }
    } catch (e) { toast(e.message); } finally { sending = false; b.disabled = false; }
  }

  // ---------------- searching, settings
  async function deep() { stash(); page = "hits"; at = ""; hits = null; root.classList.add("has-chat"); found(); const w = q.trim(); try { hits = (await post("search", { words: w })).posts; } catch (e) { hits = []; toast(e.message); } if (page === "hits" && !root.hidden) found(); }
  function found() {
    $("mm-main").innerHTML = `<header class="mm-top"><button class="link mm-back" type="button">Back</button><div><h2>Messages with “${esc(q.trim())}”</h2></div></header><div class="cr-scroll">${hits ? hits.map((p) => `<button class="mm-hit" type="button" data-chat="${esc(p.chat)}"><small dir="auto">${esc(p.who)} in ${esc(p.where)}, ${day(p.at)} ${time(p.at)}</small><span dir="auto">${esc(p.text.slice(0, 400))}</span></button>`).join("") || `<p class="empty">Nothing found.</p>` : `<p class="empty">Searching…</p>`}</div>`;
    $("mm-main").querySelector(".mm-back").onclick = () => { page = ""; talk(); };
    $("mm-main").querySelectorAll("[data-chat]").forEach((b) => (b.onclick = () => (v.chats.some((c) => c.id === b.dataset.chat) ? show(b.dataset.chat) : toast("You're not in that channel any more."))));
  }
  function settings() {
    stash(); root.classList.add("has-chat");
    $("mm-main").innerHTML = `<header class="mm-top"><button class="link mm-back" type="button">Back</button><div><h2>Mattermost settings</h2><p><span dir="ltr">${esc(v.url)}</span>, as ${esc(v.name)}</p></div></header><div class="cr-scroll">
      <label class="vt-line">Tell me about<select id="mm-notify">${Object.entries(NOTIFY).map(([k, w]) => `<option value="${k}" ${v.notify === k ? "selected" : ""}>${w}</option>`).join("")}</select></label>
      <p class="hint">On this screen and on your phone. Channels you muted in Mattermost stay quiet unless somebody names you.</p>
      <div class="cr-acts"><button class="link danger" type="button" id="mm-off">Disconnect</button></div>${v.how === "token" ? `<p class="hint">Delete the token in Mattermost too when you no longer need it.</p>` : ""}</div>`;
    $("mm-main").querySelector(".mm-back").onclick = () => { page = ""; at ? show(at, true) : talk(); };
    $("mm-notify").onchange = async (e) => { try { v = await post("notify", { notify: e.target.value }); toast("Saved."); } catch (x) { toast(x.message); } };
    $("mm-off").onclick = async () => { try { v = await post("disconnect"); at = page = q = ""; posts = []; badge(); draw(); toast("Mattermost is disconnected."); } catch (x) { toast(x.message); } };
  }

  const close = () => { stash(); root.hidden = true; body.innerHTML = ""; posts = []; hits = null; };
  $("mm-close").onclick = close;
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !root.hidden && !e.defaultPrevented) close(); });
  document.addEventListener("visibilitychange", () => { if (looking() && v?.on && at && !page) read(); });
  setTimeout(() => load().catch(() => {}), 4000);  // the number in the menu
  let pending = 0, touched = new Set();
  return {
    async open() { root.hidden = false; page = q = ""; body.innerHTML = `<p class="empty" style="padding:22px">Opening…</p>`; try { await load(); } catch (e) { body.innerHTML = `<p class="empty" style="padding:22px">${esc(e.message)}</p>`; return; } if (!chat()) at = ""; root.classList.toggle("has-chat", !!at); draw(); if (at) read(true); },
    close,
    showing: (ev) => looking() && !page && at === ev.chat,
    reset() { close(); v = null; at = ""; Object.keys(drafts).forEach((k) => delete drafts[k]); badge(); },
    /** Something happened there. Several at once are read once. */
    on(ev) { if (ev.chat) touched.add(ev.chat); clearTimeout(pending); pending = setTimeout(async () => { const t = touched; touched = new Set(); const was = v?.on; try { await load(); } catch { return; } if (root.hidden) return; if (was !== v.on) return draw(); if (!v.on) return; list(); if (at && !page && t.has(at)) read(); }, 200); },
  };
}
