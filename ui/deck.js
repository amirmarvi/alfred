// The desktop's motion deck: the cluster, this computer, the projects and Alfred's day, as slides under the
// drop (and large, beside the clock, in desk mode).
//
// Chapters hold slides; slides that have nothing to show (no cluster, no Docker) are left out. Moving to
// another slide is one motion: the old slide slides away in the direction of travel while a line of light
// sweeps across, the new one comes in from the other side, and its parts arrive a beat apart (--i). Inside a
// slide each object changes shape: columns fill, rings draw, gauges sweep, lines glide to new readings.
// Controls: previous / pause / next, the arrow keys, and a rail with one segment per slide (click to jump);
// the current segment fills while the slide holds, then the next one comes in.
// Data: GET /api/overview every 5 s while the deck is on screen. Reduced motion: no autoplay, no movement.

const HOLD_S = 8;
const POLL_MS = 5000;
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const wide = matchMedia("(min-width: 900px)"); // the phone has no room under the drop

function bytes(n, digits = 1) {
  if (n == null) return "—";
  const u = ["B", "KB", "MB", "GB", "TB", "PB"];
  let i = 0;
  while (n >= 1000 && i < u.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(n >= 100 || i === 0 ? 0 : digits)} ${u[i]}`;
}
const pct = (used, total) => (total ? Math.round((used / total) * 100) : 0);
const pad2 = (n) => String(n).padStart(2, "0");

// numbers glide from what they showed to the new value
function tween(el, to, fmt = (v) => Math.round(v)) {
  if (!el) return;
  const from = Number(el.dataset.v ?? 0);
  el.dataset.v = to;
  if (still() || from === to) { el.textContent = fmt(to); return; }
  const t0 = performance.now(), dur = 900;
  const step = (now) => {
    const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3);
    el.textContent = fmt(from + (to - from) * e);
    if (k < 1 && Number(el.dataset.v) === to) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function ago(sec, T) {
  if (sec == null) return "";
  if (sec < 90) return T("just now");
  const m = Math.round(sec / 60), h = Math.round(sec / 3600), d = Math.round(sec / 86400);
  return m < 60 ? `${m} ${T("min")}` : h < 48 ? `${h} ${T("h")}` : `${d} ${T("days")}`;
}
function since(sec, T) {
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  if (d) return `${d} ${T(d === 1 ? "day" : "days")} ${h} ${T("h")}`;
  return h ? `${h} ${T("h")} ${m} ${T("min")}` : `${m} ${T("min")}`;
}
const short = (name, n = 11) => (name.length <= n ? name : name.slice(0, n - 5) + "…" + name.slice(-3));
const bar = (v, i, cls = "") => `<span class="dk-bar ${cls}"><i style="--v:${Math.max(0, Math.min(1, v || 0))}"></i></span>`;
const ring = (v, i, label, sub) => `
  <figure class="dk-mini" style="--i:${i}"><svg viewBox="0 0 100 100" aria-hidden="true"><circle class="trk" cx="50" cy="50" r="42" pathLength="100"/>
    <circle class="val" cx="50" cy="50" r="42" pathLength="100" style="--v:${v}"/></svg>
    <figcaption><b>${label}</b><span>${sub}</span></figcaption></figure>`;
const head = (i, kicker, ctx = "") => `<header class="dk-head" style="--i:${i}"><span class="dk-kicker">${kicker}</span>${ctx ? `<span class="dk-ctx" title="${ctx}">${ctx}</span>` : ""}</header>`;
const act = (prompt) => `data-ask="${esc(prompt)}" role="button" tabindex="0" class="dk-act"`;
const openAct = (what) => `data-open="${esc(what)}" role="button" tabindex="0" class="dk-act"`;

// ---------- the slides: chapter, title, when it applies, how it is built, what changes while it holds ----------
const SLIDES = [
  // ----- cluster -----
  { id: "c-nodes", ch: "Cluster", title: "Nodes", when: (d) => d.cluster?.reachable,
    make: (d, T) => {
      const c = d.cluster, nodes = c.nodes.slice(0, 12);
      return `${head(0, esc(T("Kubernetes")), esc(c.context))}
        <div class="dk-big" style="--i:1"><span class="dk-frac" dir="ltr"><b data-k="ready">0</b><span>/${c.nodes.length}</span></span><em>${esc(T("nodes ready"))}</em></div>
        <ol class="dk-nodes ${nodes.length > 6 ? "many" : ""}">${nodes.map((n, i) => `
          <li class="dk-act${n.ready ? "" : " down"}" data-ask="${esc(`Check Kubernetes node ${n.name}: conditions, capacity, and busiest pods.`)}" role="button" tabindex="0" style="--i:${i + 2}" title="${esc(n.name)} — click to inspect">
            <span class="dk-col"><i class="m" style="--v:${(n.mem ?? 0) / 100}"></i><i class="c" style="--v:${(n.cpu ?? 0) / 100}"></i></span>
            <span class="dk-nn">${esc(short(n.name))}</span></li>`).join("")}</ol>
        <p class="dk-legend" style="--i:14"><span class="lm">${esc(T("Memory"))}</span><span class="lc">CPU</span></p>`;
    },
    fill: (el, d) => {
      tween(el.querySelector('[data-k="ready"]'), d.cluster.nodes.filter((n) => n.ready).length);
      el.querySelectorAll(".dk-nodes li").forEach((li, i) => {
        const n = d.cluster.nodes[i]; if (!n) return;
        li.querySelector(".m").style.setProperty("--v", (n.mem ?? 0) / 100);
        li.querySelector(".c").style.setProperty("--v", (n.cpu ?? 0) / 100);
      });
    } },
  { id: "c-busy", ch: "Cluster", title: "Busiest nodes", when: (d) => d.cluster?.reachable && d.cluster.nodes.some((n) => n.mem != null),
    make: (d, T) => {
      const rows = [...d.cluster.nodes].sort((a, b) => (b.mem ?? 0) - (a.mem ?? 0)).slice(0, 6);
      return `${head(0, esc(T("Busiest nodes")), esc(T("by memory")))}
        <div class="dk-table">
          <div class="dk-tr dk-th" style="--i:1"><span>${esc(T("Node"))}</span><span>CPU</span><span>${esc(T("Memory"))}</span><span>${esc(T("Pods"))}</span></div>
          ${rows.map((n, i) => `<div class="dk-tr dk-act" data-ask="${esc(`Check why Kubernetes node ${n.name} is using ${n.mem ?? "?"}% memory and ${n.cpu ?? "?"}% CPU.`)}" role="button" tabindex="0" style="--i:${i + 2}"><span class="nm" title="${esc(n.name)}">${esc(n.name)}<small>${esc(n.roles.join(", ") || T("worker"))}</small></span>
            <span class="cell">${bar((n.cpu ?? 0) / 100)}<em>${n.cpu ?? "—"}%</em></span>
            <span class="cell">${bar((n.mem ?? 0) / 100, 0, (n.mem ?? 0) >= 85 ? "hot" : "")}<em>${n.mem ?? "—"}%</em></span>
            <span class="n">${n.pods}</span></div>`).join("")}
        </div>`;
    } },
  { id: "c-pods", ch: "Cluster", title: "Pods", when: (d) => d.cluster?.reachable && d.cluster.pods,
    make: (d, T) => {
      const c = d.cluster, order = ["Running", "Succeeded", "Pending", "Failed", "Unknown"];
      let at = 0;
      const segs = order.filter((p) => c.phases[p]).map((p) => { const v = (c.phases[p] / c.pods) * 100, s = { p, v, at }; at += v; return s; });
      return `
        <div class="dk-ring" style="--i:0">
          <svg viewBox="0 0 120 120" aria-hidden="true"><circle class="trk" cx="60" cy="60" r="50" pathLength="100"/>
            ${segs.map((s, i) => `<circle class="dk-seg ${s.p.toLowerCase()}" cx="60" cy="60" r="50" pathLength="100" style="--len:${Math.max(0, s.v - 0.6)};--at:${s.at};--i:${i}"/>`).join("")}</svg>
          <div class="dk-ring-n"><b data-k="pods">0</b><span>${esc(T("pods"))}</span></div>
        </div>
        <div class="dk-side">
          <ul class="dk-phaselist">${segs.map((s, i) => `<li class="${s.p.toLowerCase()}" style="--i:${i + 1}"><span>${esc(T(s.p))}</span><b>${c.phases[s.p]}</b></li>`).join("")}</ul>
          <dl class="dk-facts" style="--i:6">
            <div><dt>${esc(T("Containers"))}</dt><dd>${c.containers}</dd></div>
            <div><dt>${esc(T("Namespaces"))}</dt><dd>${c.namespace_count ?? "—"}</dd></div>
          </dl>
        </div>`;
    },
    fill: (el, d) => tween(el.querySelector('[data-k="pods"]'), d.cluster.pods) },
  { id: "c-ns", ch: "Cluster", title: "Namespaces", when: (d) => d.cluster?.namespaces?.length,
    make: (d, T) => {
      const ns = d.cluster.namespaces, top = ns[0].pods || 1;
      return `${head(0, esc(T("Busiest namespaces")), `${d.cluster.namespace_count} ${esc(T("in all"))}`)}
        <ul class="dk-bars">${ns.map((n, i) => `<li style="--i:${i + 1}"><span class="nm" title="${esc(n.name)}">${esc(n.name)}</span>${bar(n.pods / top)}<span class="n">${n.pods}</span></li>`).join("")}</ul>`;
    } },
  { id: "c-ctl", ch: "Cluster", title: "Workloads", when: (d) => d.cluster?.deployments,
    make: (d, T) => {
      const c = d.cluster, kinds = [["deployments", "Deployments"], ["statefulsets", "StatefulSets"], ["daemonsets", "DaemonSets"]].filter(([k]) => c[k]);
      const all = kinds.every(([k]) => c[k].ready >= c[k].total);
      return `${head(0, esc(T("Ready and running")))}
        <div class="dk-minis">${kinds.map(([k, label], i) => {
          const x = c[k], v = x.total ? x.ready / x.total : 1;
          return `<div class="${x.ready < x.total ? "warn" : ""}">${ring(v, i + 1, `${x.ready}<small>/${x.total}</small>`, esc(label))}</div>`;
        }).join("")}</div>
        <p class="dk-health dk-act ${all ? "ok" : "warn"}" data-ask="${esc("Run cluster_health and summarize any degraded deployments, statefulsets, or daemonsets.")}" role="button" tabindex="0" style="--i:5"><i></i>${esc(all ? T("Every workload has all its copies running.") : T("Some workloads are short of copies."))}</p>`;
    } },
  { id: "c-restarts", ch: "Cluster", title: "Restarts", when: (d) => d.cluster?.restarts?.length,
    make: (d, T) => {
      const rs = d.cluster.restarts, top = rs[0].restarts || 1;
      return `${head(0, esc(T("Restarted most")), esc(T("since each pod started")))}
        <ul class="dk-bars wide">${rs.map((r, i) => {
          const [ns, name] = r.name.includes("/") ? r.name.split("/") : ["", r.name];
          return `<li ${act(`Check recent logs and restart reason for pod ${r.name} (${r.restarts} restarts).`)} style="--i:${i + 1}"><span class="nm" title="${esc(r.name)}">${esc(name)}<small>${esc(ns)}</small></span>${bar(r.restarts / top, 0, r.restarts >= 20 ? "hot" : "")}<span class="n">${r.restarts}</span></li>`;
        }).join("")}</ul>`;
    } },
  { id: "c-warn", ch: "Cluster", title: "Warnings", when: (d) => d.cluster?.warnings,
    make: (d, T) => {
      const w = d.cluster.warnings;
      if (!w.items.length) return `${head(0, esc(T("Warnings")))}<div class="dk-calm" style="--i:1"><svg viewBox="0 0 48 48" aria-hidden="true"><circle cx="24" cy="24" r="20"/><path d="M15 25l6 6 12-13"/></svg><p>${esc(T("No warnings in the cluster right now."))}</p></div>`;
      return `${head(0, esc(T("Latest warnings")), `${w.total} ${esc(T("in all"))}`)}
        <ul class="dk-events">${w.items.map((e, i) => `<li ${act(`Explain Kubernetes warning ${e.reason} on ${e.namespace}/${e.object}: ${e.message}`)} style="--i:${i + 1}"><b>${esc(e.reason)}</b><span class="obj" title="${esc(e.message)}">${esc(e.object)}<small>${esc(e.namespace)}</small></span><time>${esc(ago(e.age, T))}${e.count > 1 ? ` ×${e.count}` : ""}</time></li>`).join("")}</ul>`;
    } },
  { id: "c-storage", ch: "Cluster", title: "Storage", when: (d) => d.cluster?.storage?.claims,
    make: (d, T) => {
      const s = d.cluster.storage, top = s.classes[0]?.bytes || 1;
      return `${head(0, esc(T("Volumes")), `${s.bound}/${s.claims} ${esc(T("bound"))}`)}
        <div class="dk-big" style="--i:1"><b data-k="bytes">0</b><em>${esc(T("claimed by"))} ${s.claims} ${esc(T("volumes"))}</em></div>
        <ul class="dk-bars">${s.classes.map((c, i) => `<li style="--i:${i + 2}"><span class="nm" title="${esc(c.name)}">${esc(c.name)}</span>${bar(c.bytes / top)}<span class="n w">${bytes(c.bytes, 0)}</span></li>`).join("")}</ul>`;
    },
    fill: (el, d) => tween(el.querySelector('[data-k="bytes"]'), d.cluster.storage.bytes, (v) => bytes(v)) },
  { id: "c-svc", ch: "Cluster", title: "Services", when: (d) => d.cluster?.services,
    make: (d, T) => {
      const s = d.cluster.services, ing = d.cluster.ingress, types = Object.entries(s.types).sort((a, b) => b[1] - a[1]);
      let at = 0;
      return `${head(0, esc(T("Services")), `${s.total}`)}
        <div class="dk-stack" style="--i:1">${types.map(([k, v], i) => { const w = (v / s.total) * 100, x = at; at += w; return `<i class="t${i}" style="--w:${w};--x:${x};--i:${i}"></i>`; }).join("")}</div>
        <ul class="dk-keys" style="--i:2">${types.map(([k, v], i) => `<li class="t${i}"><span>${esc(k)}</span><b>${v}</b></li>`).join("")}</ul>
        ${ing ? `<p class="dk-kicker" style="--i:3">${esc(T("Web addresses"))} (${ing.hosts})</p>
        <ul class="dk-hosts">${ing.names.map((h, i) => `<li style="--i:${i + 4}">${esc(h)}</li>`).join("") || `<li style="--i:4">—</li>`}</ul>` : ""}`;
    } },

  // ----- this computer -----
  { id: "m-glance", ch: "This computer", title: "At a glance", when: () => true,
    make: (d, T) => {
      const m = d.computer;
      const gauge = (k, label, i) => `
        <figure class="dk-gauge" data-g="${k}" style="--i:${i}">
          <svg viewBox="0 0 100 100" aria-hidden="true"><circle class="trk" cx="50" cy="50" r="40" pathLength="100"/><circle class="val" cx="50" cy="50" r="40" pathLength="100" style="--v:0"/></svg>
          <figcaption><b data-k="${k}">0</b><small>%</small><span>${esc(T(label))}</span></figcaption></figure>`;
      return `${head(0, esc(m.os), esc(m.host))}
        <div class="dk-gauges">${gauge("cpu", "Processor", 1)}${gauge("mem", "Memory", 2)}${gauge("disk", "Disk", 3)}</div>
        <div class="dk-spark" style="--i:4"><svg viewBox="0 0 300 44" preserveAspectRatio="none" aria-hidden="true">
          <defs><linearGradient id="dk-sg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#4FD8FF" stop-opacity=".35"/><stop offset="1" stop-color="#4FD8FF" stop-opacity="0"/></linearGradient></defs>
          <path class="area" d=""/><path class="line" d=""/><circle class="now" r="2.6" cx="300" cy="44"/></svg><span>${esc(T("Processor, last few minutes"))}</span></div>`;
    },
    fill: (el, d) => {
      const m = d.computer, mem = m.memory, disk = m.disks?.[0];
      const vals = { cpu: m.cpu ?? 0, mem: mem ? pct(mem.used, mem.total) : 0, disk: disk ? pct(disk.used, disk.total) : 0 };
      for (const [k, v] of Object.entries(vals)) {
        const g = el.querySelector(`[data-g="${k}"]`);
        g.querySelector(".val").style.setProperty("--v", v / 100);
        g.classList.toggle("hot", v >= 90);
        tween(g.querySelector(`[data-k="${k}"]`), v);
      }
      spark(el.querySelector(".dk-spark svg"), m.cpu_history || []);
    } },
  { id: "m-cores", ch: "This computer", title: "Processor cores", when: (d) => d.computer.core_use?.length,
    make: (d, T) => {
      const m = d.computer;
      return `${head(0, `${m.cores} ${esc(T("cores"))}`, esc(m.arch))}
        <div class="dk-cores" style="--n:${m.core_use.length}">${m.core_use.map((v, i) => `<span style="--i:${Math.min(i + 1, 14)}"><i style="--v:${v / 100}"></i></span>`).join("")}</div>
        <div class="dk-trio" style="--i:15">${(m.load || []).map((v, i) => `<div><b>${v.toFixed(2)}</b><span>${esc(T(["Load, 1 min", "Load, 5 min", "Load, 15 min"][i]))}</span></div>`).join("")}</div>`;
    },
    fill: (el, d) => el.querySelectorAll(".dk-cores i").forEach((i, k) => i.style.setProperty("--v", (d.computer.core_use[k] ?? 0) / 100)) },
  { id: "m-procs", ch: "This computer", title: "Busiest programs", when: (d) => d.computer.top_cpu?.length,
    make: (d, T) => {
      const p = d.computer.top_cpu, top = Math.max(p[0].cpu, 1);
      return `${head(0, esc(T("Using the processor now")), `${d.computer.processes} ${esc(T("processes"))}`)}
        <ul class="dk-bars wide" data-list="cpu">${p.map((x, i) => `<li ${act(`Check why process "${x.name}" is using ${x.cpu.toFixed(1)}% CPU right now.`)} style="--i:${i + 1}"><span class="nm">${esc(x.name)}${x.count > 1 ? `<small>×${x.count}</small>` : ""}</span>${bar(x.cpu / top)}<span class="n w">${x.cpu.toFixed(1)}%</span></li>`).join("")}</ul>`;
    } },
  { id: "m-memory", ch: "This computer", title: "Memory", when: (d) => d.computer.memory,
    make: (d, T) => {
      // used = total minus what the system can hand out at once, so the cache it can take back is the rest above truly free
      const m = d.computer.memory, t = m.total || 1, apps = m.used, free = Math.min(m.free ?? 0, t - apps), cache = Math.max(0, t - apps - free);
      const tops = d.computer.top_mem || [], top = tops[0]?.rss || 1;
      return `${head(0, esc(T("Memory")), `${bytes(m.used)} ${esc(T("of"))} ${bytes(m.total, 0)}`)}
        <div class="dk-stack" style="--i:1"><i class="t0" style="--w:${(apps / t) * 100};--x:0;--i:0"></i><i class="t1" style="--w:${(cache / t) * 100};--x:${(apps / t) * 100};--i:1"></i></div>
        <ul class="dk-keys" style="--i:2"><li class="t0"><span>${esc(T("Programs"))}</span><b>${bytes(apps)}</b></li><li class="t1"><span>${esc(T("Cache"))}</span><b>${bytes(cache)}</b></li><li class="tf"><span>${esc(T("Free"))}</span><b>${bytes(free)}</b></li>
          ${m.swap_total ? `<li class="${m.swap_used / m.swap_total > 0.8 ? "warn" : ""}"><span>${esc(T("Swap"))}</span><b>${bytes(m.swap_used)}/${bytes(m.swap_total, 0)}</b></li>` : ""}</ul>
        <ul class="dk-bars wide">${tops.map((x, i) => `<li style="--i:${i + 3}"><span class="nm">${esc(x.name)}${x.count > 1 ? `<small>×${x.count}</small>` : ""}</span>${bar(x.rss / top)}<span class="n w">${bytes(x.rss)}</span></li>`).join("")}</ul>`;
    } },
  { id: "m-disks", ch: "This computer", title: "Disks", when: (d) => d.computer.disks?.length,
    make: (d, T) => `${head(0, esc(T("Disks")))}
      <ul class="dk-disks">${d.computer.disks.map((k, i) => { const p = pct(k.used, k.total); return `<li style="--i:${i + 1}" class="${p >= 90 ? "hot" : ""}">
        <div><b title="${esc(k.mount)}">${esc(k.mount)}</b><span>${esc(k.fs || "")}</span><em>${p}%</em></div>${bar(p / 100, 0, p >= 90 ? "hot" : "")}
        <small>${bytes(k.used, 0)} ${esc(T("used"))}, ${bytes(k.total - k.used, 0)} ${esc(T("free"))}</small></li>`; }).join("")}</ul>` },
  { id: "m-net", ch: "This computer", title: "Network", when: () => true,
    make: (d, T) => {
      const ifs = d.computer.interfaces || [];
      return `<div class="dk-flows">
          <div class="dk-flow down" style="--i:0"><svg viewBox="0 0 200 20" preserveAspectRatio="none" aria-hidden="true"><path d="M0 10 C50 2 150 18 200 10"/></svg><p><span>${esc(T("Down"))}</span><b data-k="down">—</b></p></div>
          <div class="dk-flow up" style="--i:1"><svg viewBox="0 0 200 20" preserveAspectRatio="none" aria-hidden="true"><path d="M0 10 C50 18 150 2 200 10"/></svg><p><span>${esc(T("Up"))}</span><b data-k="up">—</b></p></div>
        </div>
        <ul class="dk-ifs">${ifs.map((x, i) => `<li style="--i:${i + 2}" class="${x.up ? "on" : "off"}"><i></i><b>${esc(x.name)}</b><span>${esc(x.ipv4.join(", ") || T("no address"))}</span><small data-if="${esc(x.name)}"></small></li>`).join("")}</ul>`;
    },
    fill: (el, d) => {
      const n = d.computer.net;
      for (const k of ["down", "up"]) {
        const v = n ? n[k] : null, b = el.querySelector(`[data-k="${k}"]`);
        if (v == null) { b.textContent = "—"; continue; }
        tween(b, v, (x) => `${bytes(x)}/s`);
        const speed = Math.max(0.6, 4 - Math.log10(1 + v / 1024) * 1.1); // a quiet line loops in 4 s, a busy one in 0.6 s
        el.querySelector(`.dk-flow.${k}`).style.setProperty("--flow", `${speed.toFixed(2)}s`);
      }
      for (const x of d.computer.interfaces || []) {
        const s = el.querySelector(`[data-if="${CSS.escape(x.name)}"]`);
        if (s && x.down != null) s.textContent = `↓ ${bytes(x.down)}/s  ↑ ${bytes(x.up)}/s`;
      }
    } },
  { id: "m-docker", ch: "This computer", title: "Containers", when: (d) => d.docker?.total,
    make: (d, T) => {
      const k = d.docker;
      return `${head(0, esc(T("Docker containers")))}
        <div class="dk-big" style="--i:1"><span class="dk-frac" dir="ltr"><b data-k="run">0</b><span>/${k.total}</span></span><em>${esc(T("running"))}</em></div>
        <ul class="dk-ctrs">${k.items.map((c, i) => `<li class="dk-act ${c.state === "running" ? "on" : "off"}" data-ask="${esc(`Inspect Docker container ${c.name} (${c.image}, ${c.status}) and show its recent logs.`)}" role="button" tabindex="0" style="--i:${i + 2}"><i></i><b title="${esc(c.image)}">${esc(c.name)}</b><small>${esc(c.status)}</small></li>`).join("")}</ul>`;
    },
    fill: (el, d) => tween(el.querySelector('[data-k="run"]'), d.docker.running) },
  { id: "m-system", ch: "This computer", title: "System", when: () => true,
    make: (d, T) => {
      const m = d.computer;
      const facts = [["Computer", m.host], ["System", m.os], ["Kernel", m.kernel], ["Architecture", m.arch],
        ["Up for", m.uptime ? since(m.uptime, T) : null], ["Temperature", m.temp != null ? `${Math.round(m.temp)}°C` : null],
        ["Battery", m.battery ? `${m.battery.percent}%, ${T(m.battery.status)}` : null], ["Processes", m.processes ? String(m.processes) : null]]
        .filter(([, v]) => v);
      return `${head(0, esc(T("System")))}<dl class="dk-facts big">${facts.map(([k, v], i) => `<div style="--i:${i + 1}"><dt>${esc(T(k))}</dt><dd title="${esc(v)}">${esc(v)}</dd></div>`).join("")}</dl>`;
    } },

  // ----- projects -----
  ...[0, 1].map((page) => ({
    id: `p-list${page}`, ch: "Projects", title: page ? "More projects" : "Projects", when: (d) => (d.projects?.length || 0) > page * 6,
    make: (d, T) => {
      const rows = d.projects.slice(page * 6, page * 6 + 6);
      return `${head(0, esc(T(page ? "More projects" : "Projects")), `${d.projects.length} ${esc(T("in the projects folder"))}`)}
        <ul class="dk-projects">${rows.map((p, i) => `<li ${act(`Show git status, current branch, and the latest commits in project ${p.name}.`)} style="--i:${i + 1}">
          <b title="${esc(p.subject)}">${esc(p.name)}</b><span class="br">${esc(p.branch)}</span>
          <span class="st">${p.changed ? `<em class="warn">${p.changed} ${esc(T("unsaved"))}</em>` : `<em>${esc(T("clean"))}</em>`}${p.ahead ? ` <em>${p.ahead} ${esc(T("to push"))}</em>` : ""}</span>
          <time>${esc(p.last)}</time></li>`).join("")}</ul>`;
    } })),

  // ----- Alfred -----
  { id: "a-today", ch: "Alfred", title: "Today", when: () => true,
    make: (d, T) => {
      const a = d.alfred, t = a.today || {}, cap = t.cap_usd > 0 ? Math.min(1, t.cost_usd / t.cap_usd) : null;
      return `${head(0, esc(T("Today")), `${esc(a.account === "gapcode" ? "GapCode" : a.engine === "codex" ? "Codex" : "Claude")}, ${esc(a.account)}`)}
        <div class="dk-trio">
          <div style="--i:1"><b data-k="turns">0</b><span>${esc(T("requests"))}</span></div>
          <div style="--i:2"><b data-k="tin">0</b><span>${esc(T("tokens read"))}</span></div>
          <div style="--i:3"><b data-k="tout">0</b><span>${esc(T("tokens written"))}</span></div>
        </div>
        ${cap == null ? "" : `<div class="dk-cap" style="--i:4">${bar(cap)}<small>$${t.cost_usd.toFixed(2)} ${esc(T("of"))} $${t.cap_usd.toFixed(2)} ${esc(T("daily limit"))}</small></div>`}
        <p class="dk-health ${esc(a.health)}" style="--i:5"><i></i>${esc(a.issues?.length ? a.issues[0] : T("Everything I watch is fine."))}</p>
        <dl class="dk-facts" style="--i:6">
          <div><dt>${esc(T("Asks before"))}</dt><dd>${esc(T({ ask: "every change", risky: "risky changes", full: "nothing" }[a.access] || a.access))}</dd></div>
          <div><dt>${esc(T("Version"))}</dt><dd>${esc(a.version)}</dd></div>
        </dl>`;
    },
    fill: (el, d) => {
      const t = d.alfred.today || {}, k = (v) => (v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : String(Math.round(v)));
      tween(el.querySelector('[data-k="turns"]'), t.turns || 0);
      tween(el.querySelector('[data-k="tin"]'), t.input || 0, k);
      tween(el.querySelector('[data-k="tout"]'), t.output || 0, k);
    } },
  { id: "a-links", ch: "Alfred", title: "Linked computers", when: () => true,
    make: (d, T) => {
      const peers = d.alfred.peers || [];
      const ips = (d.computer.addresses || []).map((u) => u.replace(/^https?:\/\//, ""));
      return `${head(0, esc(T("Linked computers")), esc(ips.join(", ")))}
        <ul class="dk-peers">${peers.length ? peers.map((p, i) => `<li class="dk-act ${p.online ? "on" : "off"}" data-open="agents" role="button" tabindex="0" style="--i:${i + 1}"><i></i><span>${esc(p.name || p.id)}</span><small>${esc(p.online ? T("in sync") : (p.error || T("not reachable")))}</small></li>`).join("")
          : `<li class="none dk-act" data-open="agents" role="button" tabindex="0" style="--i:1">${esc(T("None yet. Link one from the menu: Computers."))}</li>`}</ul>`;
    } },
  { id: "a-rem", ch: "Alfred", title: "Next reminders", when: (d) => d.reminders?.length,
    make: (d, T) => `${head(0, esc(T("Next reminders")))}
      <ul class="dk-rems">${d.reminders.map((r, i) => `<li class="dk-act ${r.state}" data-open="reminders" role="button" tabindex="0" style="--i:${i + 1}"><time>${r.next ? new Date(r.next * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : esc(T("now"))}</time><span>${esc(r.text)}</span>${r.repeat && r.repeat !== "once" ? `<small>${esc(r.repeat)}</small>` : ""}</li>`).join("")}</ul>` },
];

export function startDeck(root, { api, tr, onError, onAsk, onOpen } = {}) {
  const T = (s) => (tr ? tr(s) : s);
  let data = null, list = [], at = 0, timer = null, playing = !still(), built = {};
  root.style.setProperty("--hold", `${HOLD_S}s`);

  root.innerHTML = `
    <div class="dk-top">
      <p class="dk-where"><button type="button" class="dk-ch" title="Jump to next chapter"></button><span class="dk-title"></span></p>
      <div class="dk-nav">
        <span class="dk-count" aria-hidden="true"><b></b><span></span></span>
        <button type="button" class="dk-btn" data-go="-1"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></button>
        <button type="button" class="dk-btn dk-play"><svg viewBox="0 0 24 24" aria-hidden="true"><path class="pause" d="M9 6v12M15 6v12"/><path class="play" d="M8 5.5v13l11-6.5z"/></svg></button>
        <button type="button" class="dk-btn" data-go="1"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7"/></svg></button>
      </div>
    </div>
    <div class="deck-stage" aria-live="off"><div class="dk-scan" aria-hidden="true"></div></div>
    <div class="dk-rail" role="tablist"></div>`;
  const stage = root.querySelector(".deck-stage"), rail = root.querySelector(".dk-rail");
  const prevB = root.querySelector('[data-go="-1"]'), nextB = root.querySelector('[data-go="1"]'), playB = root.querySelector(".dk-play");

  function labels() {
    prevB.setAttribute("aria-label", T("Previous slide")); nextB.setAttribute("aria-label", T("Next slide"));
    playB.setAttribute("aria-label", T(playing ? "Pause slides" : "Play slides"));
    prevB.title = prevB.getAttribute("aria-label"); nextB.title = nextB.getAttribute("aria-label"); playB.title = playB.getAttribute("aria-label");
    root.classList.toggle("paused", !playing);
  }

  function renderRail() {
    const ids = SLIDES.filter((s) => s.when(data)).map((s) => s.id);
    if (ids.join() === list.map((s) => s.id).join()) return false;
    const cur = list[at]?.id;
    list = SLIDES.filter((s) => ids.includes(s.id));
    at = Math.max(0, list.findIndex((s) => s.id === cur));
    let ch = null;
    rail.innerHTML = list.map((s, i) => {
      const gap = s.ch !== ch ? " ch" : ""; ch = s.ch;
      return `<button type="button" role="tab" class="dk-step${gap}" data-i="${i}" aria-label="${esc(T(s.ch))}: ${esc(T(s.title))}" title="${esc(T(s.title))}"><i></i></button>`;
    }).join("");
    return true;
  }

  function show(i, dir = 1) {
    if (!list.length) return;
    const n = list.length;
    i = ((i % n) + n) % n;
    const changed = i !== at || !stage.querySelector(".dk-slide.on");
    at = i;
    const s = list[at];
    root.querySelector(".dk-ch").textContent = T(s.ch);
    root.querySelector(".dk-title").textContent = T(s.title);
    root.querySelector(".dk-count b").textContent = pad2(at + 1);
    root.querySelector(".dk-count span").textContent = `/${pad2(n)}`;
    rail.querySelectorAll(".dk-step").forEach((b, j) => {
      b.setAttribute("aria-selected", j === at); b.classList.toggle("done", j < at);
      b.classList.remove("run"); b.tabIndex = j === at ? 0 : -1;
    });
    void rail.offsetWidth;
    if (playing) rail.children[at]?.classList.add("run");
    if (!changed) return;
    stage.style.setProperty("--dir", dir);
    const old = stage.querySelector(".dk-slide.on");
    if (old && old.dataset.id !== s.id) {
      old.classList.remove("on"); old.classList.add("out");
      setTimeout(() => old.classList.remove("out"), 650);
      if (!still()) { const scan = stage.querySelector(".dk-scan"); scan.classList.remove("go"); void scan.offsetWidth; scan.classList.add("go"); }
    }
    let el = built[s.id];
    if (!el) {
      el = document.createElement("div");
      el.className = `dk-slide dk-${s.id}`; el.dataset.id = s.id; el.setAttribute("role", "tabpanel");
      el.innerHTML = s.make(data, T); stage.append(el); built[s.id] = el;
      // the title is already above the slide: a first label that only repeats it says nothing
      el.querySelectorAll(".dk-head .dk-kicker").forEach((k) => { if (k.textContent.trim() === T(s.title)) k.textContent = ""; });
    }
    el.classList.remove("out");
    // two frames so the browser sees the start state (empty bars, slide off to the side) before it moves
    requestAnimationFrame(() => requestAnimationFrame(() => { el.classList.add("on"); s.fill?.(el, data); }));
  }

  const go = (delta) => show(at + delta, delta >= 0 ? 1 : -1);
  prevB.onclick = () => go(-1);
  nextB.onclick = () => go(1);
  playB.onclick = () => { playing = !playing; labels(); show(at); };
  root.querySelector(".dk-ch").onclick = () => {
    if (!list.length) return;
    const curCh = list[at]?.ch;
    for (let k = 1; k < list.length; k++) {
      const idx = (at + k) % list.length;
      if (list[idx].ch !== curCh) { show(idx, 1); return; }
    }
  };
  const triggerAct = (target) => {
    if (document.body.classList.contains("saver")) return;
    const el = target.closest?.(".dk-act");
    if (!el || !stage.contains(el)) return;
    if (el.dataset.ask && onAsk) onAsk(el.dataset.ask);
    else if (el.dataset.open && onOpen) onOpen(el.dataset.open);
  };
  stage.addEventListener("click", (e) => triggerAct(e.target));
  stage.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { const el = e.target.closest?.(".dk-act"); if (el) { e.preventDefault(); triggerAct(el); } } });
  rail.addEventListener("click", (e) => { const b = e.target.closest(".dk-step"); if (b) show(+b.dataset.i, +b.dataset.i >= at ? 1 : -1); });
  rail.addEventListener("animationend", (e) => { if (e.target.closest?.(".dk-step.run")) go(1); });
  root.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea")) return;
    const rtl = getComputedStyle(root).direction === "rtl";
    if (e.key === "ArrowRight") { go(rtl ? -1 : 1); e.preventDefault(); }
    if (e.key === "ArrowLeft") { go(rtl ? 1 : -1); e.preventDefault(); }
    if (e.key === " " && e.target === root) { playB.click(); e.preventDefault(); }
  });

  async function poll() {
    // the screensaver and the Mac lock screen panel may count as "hidden" to WebKit: they still show
    if ((document.hidden && !document.body.classList.contains("saver")) || !wide.matches) return;
    try {
      const r = await api("/api/overview");
      if (!r.ok) throw new Error(r.status);
      const fresh = await r.json();
      const first = !data;
      // what a slide is made of changed (a node added, another namespace on top): build those again
      if (data) for (const s of SLIDES) {
        if (s.fill && JSON.stringify(shape(s.id, data)) === JSON.stringify(shape(s.id, fresh))) continue;
        if (built[s.id] && !built[s.id].classList.contains("on")) { built[s.id].remove(); delete built[s.id]; }
      }
      data = fresh;
      root.hidden = false;
      const railChanged = renderRail();
      if (first || railChanged || !stage.querySelector(".dk-slide.on")) show(at);
      else { const s = list[at], el = built[s.id]; if (el?.classList.contains("on")) s.fill?.(el, data); }
    } catch (e) { onError?.(e); }
  }
  setTimeout(labels, 0); // the app's words are ready only after it has finished loading
  root.classList.toggle("paused", !playing);
  clearInterval(timer); poll(); timer = setInterval(poll, POLL_MS);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  wide.addEventListener("change", () => { if (wide.matches) poll(); });

  return {
    // after the language changes: every word is rebuilt in the new language
    relabel() { for (const id in built) { built[id].remove(); delete built[id]; } list = []; labels(); if (data) { renderRail(); show(at); } },
    refresh: poll,
  };
}

// The parts of the data a slide's layout depends on; when they change, the slide is built again next time.
function shape(id, d) {
  const c = d.cluster || {}, m = d.computer || {};
  return {
    "c-nodes": c.nodes?.map((n) => n.name), "m-glance": m.host, "m-cores": m.core_use?.length,
    "m-net": (m.interfaces || []).map((i) => i.name + i.ipv4), "m-docker": d.docker?.items?.map((x) => x.name + x.state),
    "c-pods": Object.keys(c.phases || {}), "c-storage": c.storage?.classes?.map((x) => x.name), "a-today": d.alfred?.health,
  }[id];
}

// The CPU line: readings come in from the right and the old line glides into the new one, never redrawn
// cold. The height scales to the recent peak (at least 20%), so a quiet computer still shows its rhythm.
function spark(svg, values) {
  if (!svg) return;
  const N = 40, pts = values.slice(-N);
  while (pts.length < N) pts.unshift(null);
  const prev = svg._pts || pts.map(() => null);
  svg._pts = pts;
  const top = Math.min(100, Math.max(20, ...pts.filter((v) => v != null).map((v) => v * 1.25)));
  const prevTop = svg._top || top;
  svg._top = top;
  const draw = (arr, scale) => {
    const xy = arr.map((v, i) => (v == null ? null : [(i / (N - 1)) * 300, 42 - (Math.min(scale, v) / scale) * 36])).filter(Boolean);
    if (!xy.length) return;
    if (xy.length === 1) xy.unshift([xy[0][0] - 8, xy[0][1]]);
    const d = xy.map(([x, y], i) => {
      if (!i) return `M${x.toFixed(1)} ${y.toFixed(1)}`;
      const [px, py] = xy[i - 1], cx = (px + x) / 2;
      return `C${cx.toFixed(1)} ${py.toFixed(1)} ${cx.toFixed(1)} ${y.toFixed(1)} ${x.toFixed(1)} ${y.toFixed(1)}`;
    }).join("");
    svg.querySelector(".line").setAttribute("d", d);
    svg.querySelector(".area").setAttribute("d", `${d}L300 44L${xy[0][0].toFixed(1)} 44Z`);
    svg.querySelector(".now").setAttribute("cy", xy[xy.length - 1][1].toFixed(1));
  };
  if (still()) return draw(pts, top);
  const t0 = performance.now();
  const step = (now) => {
    const k = Math.min(1, (now - t0) / 800), e = 1 - Math.pow(1 - k, 3);
    draw(pts.map((v, i) => (v == null ? null : prev[i] == null ? v : prev[i] + (v - prev[i]) * e)), prevTop + (top - prevTop) * e);
    if (k < 1 && svg._pts === pts) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
