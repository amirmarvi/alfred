"""Read-only cluster tools for Alfred: cluster_health and find_logs.

They only run kubectl get/top/logs, so the gate lets them through without asking, and they boil the output
down to what matters. A small model can't read 3,000 lines of pod JSON; it can read twenty lines of findings.
Statuses are marked [ok] / [warn] / [bad], which make_document turns into coloured dots.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone

RESTARTS_WARN = 5
MAX_PODS = 10


class KubeError(RuntimeError):
    pass


def kubectl(args: list[str], context: str = "", timeout: int = 40, check: bool = True) -> str:
    cmd = ["kubectl", *(["--context", context] if context else []), *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise KubeError("kubectl isn't installed on this computer") from None
    except subprocess.TimeoutExpired:
        raise KubeError(f"kubectl {' '.join(args[:3])} took longer than {timeout}s") from None
    if check and r.returncode != 0:
        raise KubeError((r.stderr or r.stdout).strip()[:500] or f"kubectl {' '.join(args[:3])} failed")
    return r.stdout


def kjson(args: list[str], context: str = "", timeout: int = 40) -> dict:
    return json.loads(kubectl([*args, "-o", "json"], context, timeout) or "{}")


def _ts(s: str | None) -> float:
    if not s:
        return 0.0
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def ago(t: float) -> str:
    if not t:
        return "?"
    s = max(0, time.time() - t)
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return f"{int(s // n)}{unit} ago"
    return f"{int(s)}s ago"


def _qty(v: str) -> float:
    """CPU or memory quantity as a number (cores / bytes)."""
    m = re.fullmatch(r"([\d.]+)([a-zA-Z]*)", str(v).strip())
    if not m:
        return 0.0
    n, u = float(m[1]), m[2]
    mult = {"m": 1e-3, "n": 1e-9, "u": 1e-6, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12,
            "Ki": 1024, "Mi": 1024 ** 2, "Gi": 1024 ** 3, "Ti": 1024 ** 4, "": 1}
    return n * mult.get(u, 1)


def cluster_health(context: str = "", namespace: str = "") -> str:
    ctx = context or kubectl(["config", "current-context"], timeout=10).strip()
    ns = ["-n", namespace] if namespace else ["-A"]
    out = [f"Cluster: {ctx}" + (f", namespace {namespace}" if namespace else "") + f" (checked {time.strftime('%Y-%m-%d %H:%M')})"]
    problems = 0

    # Nodes
    nodes = kjson(["get", "nodes"], context).get("items", [])
    pods = kjson(["get", "pods", *ns], context, 60).get("items", [])
    top = {}
    raw = kubectl(["top", "nodes", "--no-headers"], context, 20, check=False)
    for ln in raw.splitlines():
        p = ln.split()
        if len(p) >= 5:
            top[p[0]] = (p[2], p[4])
    gpu_used: Counter = Counter()
    for p in pods:
        if p.get("status", {}).get("phase") in ("Running", "Pending"):
            for c in p.get("spec", {}).get("containers", []):
                g = (c.get("resources", {}).get("requests") or c.get("resources", {}).get("limits") or {}).get("nvidia.com/gpu")
                if g:
                    gpu_used[p["spec"].get("nodeName", "")] += int(_qty(g))
    rows, ready = [], 0
    for n in nodes:
        name = n["metadata"]["name"]
        conds = {c["type"]: c["status"] for c in n.get("status", {}).get("conditions", [])}
        ok = conds.get("Ready") == "True"
        ready += ok
        pressure = [t.replace("Pressure", "") for t, v in conds.items() if t.endswith("Pressure") and v == "True"]
        unsched = n.get("spec", {}).get("unschedulable")
        mark = "[ok]" if ok and not pressure and not unsched else "[bad]" if not ok else "[warn]"
        problems += mark != "[ok]"
        roles = ",".join(k.split("/", 1)[1] for k in n["metadata"].get("labels", {}) if k.startswith("node-role.kubernetes.io/")) or "-"
        cpu, mem = top.get(name, ("?", "?"))
        gpus = n.get("status", {}).get("allocatable", {}).get("nvidia.com/gpu")
        gpu = f"{gpu_used.get(name, 0)}/{gpus}" if gpus and gpus != "0" else "-"
        note = ("NotReady" if not ok else "") + (" pressure: " + ",".join(pressure) if pressure else "") + (" cordoned" if unsched else "")
        rows.append(f"| {name} | {roles} | {cpu} | {mem} | {gpu} | {mark} {note.strip() or 'Ready'} |")
    out.append(f"\n## Nodes: {ready} of {len(nodes)} ready\n| Node | Roles | CPU | Memory | GPUs used | Status |\n|---|---|---|---|---|---|")
    out += rows

    # Pods that need attention
    bad, old_restarts = [], 0
    for p in pods:
        md, st = p["metadata"], p.get("status", {})
        phase = st.get("phase")
        if phase == "Succeeded":
            continue
        cs = st.get("containerStatuses", []) or []
        restarts = sum(c.get("restartCount", 0) for c in cs)
        waiting = [c["state"]["waiting"].get("reason", "") for c in cs if c.get("state", {}).get("waiting")]
        last = max((_ts(c.get("lastState", {}).get("terminated", {}).get("finishedAt")) for c in cs), default=0)
        lastwhy = next((c["lastState"]["terminated"].get("reason", "") for c in cs if c.get("lastState", {}).get("terminated")), "")
        notready = phase == "Running" and any(not c.get("ready") for c in cs)
        fresh = last and time.time() - last < 86400  # restarts days ago are history, not a problem now
        if restarts >= RESTARTS_WARN and not fresh and not waiting and not notready and phase == "Running":
            old_restarts += 1
            continue
        if phase in ("Pending", "Failed", "Unknown") or waiting or notready or restarts >= RESTARTS_WARN:
            why = ", ".join(w for w in waiting if w) or (phase if phase != "Running" else "not ready" if notready else "")
            if restarts:
                why += f"{', ' if why else ''}{restarts} restarts" + (f", last {ago(last)}" + (f" ({lastwhy})" if lastwhy else "") if last else "")
            recent = last and time.time() - last < 6 * 3600
            mark = "[bad]" if waiting or phase in ("Failed", "Unknown") or notready or recent else "[warn]"
            bad.append((mark, f"| {md['namespace']} | {md['name']} | {mark} {why} | {st.get('reason') or ''} |"))
    bad.sort(key=lambda x: x[0] != "[bad]")
    problems += len(bad)
    running = sum(1 for p in pods if p.get("status", {}).get("phase") == "Running")
    out.append(f"\n## Pods: {running} running, {len(bad)} need attention")
    if bad:
        out.append("| Namespace | Pod | Problem | Note |\n|---|---|---|---|")
        out += [b for _, b in bad[:25]]
        if len(bad) > 25:
            out.append(f"(and {len(bad) - 25} more)")
    if old_restarts:
        out.append(f"({old_restarts} other pods restarted {RESTARTS_WARN}+ times, but not in the last day.)")

    # Deployments short of replicas
    short = []
    for d in kjson(["get", "deploy", *ns], context).get("items", []):
        want = d.get("spec", {}).get("replicas", 1) or 0
        have = d.get("status", {}).get("availableReplicas", 0) or 0
        if want and have < want:
            short.append(f"- [warn] {d['metadata']['namespace']}/{d['metadata']['name']}: {have} of {want} available")
    if short:
        problems += len(short)
        out.append("\n## Deployments short of replicas")
        out += short[:20]

    # Warning events, last hour, grouped
    ev = kjson(["get", "events", *ns, "--field-selector", "type=Warning"], context).get("items", [])
    groups: Counter = Counter()
    sample = {}
    for e in ev:
        t = _ts(e.get("lastTimestamp") or e.get("eventTime") or e.get("metadata", {}).get("creationTimestamp"))
        if t and time.time() - t > 3600:
            continue
        obj = e.get("involvedObject", {})
        k = (e.get("reason", ""), obj.get("namespace", ""), re.sub(r"-[a-z0-9]{8,10}(-[a-z0-9]{5})?$", "", obj.get("name", "")))
        groups[k] += e.get("count", 1) or 1
        sample[k] = (e.get("message") or "")[:160]
    if groups:
        out.append("\n## Warnings in the last hour")
        for (reason, nsn, obj), n in groups.most_common(10):
            out.append(f"- {reason} on {nsn}/{obj} ×{n}: {sample[(reason, nsn, obj)]}")

    # Storage
    pvc = [p for p in kjson(["get", "pvc", *ns], context).get("items", []) if p.get("status", {}).get("phase") != "Bound"]
    if pvc:
        problems += len(pvc)
        out.append("\n## Volume claims not bound")
        out += [f"- [bad] {p['metadata']['namespace']}/{p['metadata']['name']}: {p['status'].get('phase')}" for p in pvc[:15]]

    # Certificates (cert-manager), if installed
    try:
        certs = kjson(["get", "certificates.cert-manager.io", *ns], context, 20).get("items", [])
    except (KubeError, json.JSONDecodeError):
        certs = []
    soon = []
    for c in certs:
        t = _ts(c.get("status", {}).get("notAfter"))
        ready_c = any(x.get("type") == "Ready" and x.get("status") == "True" for x in c.get("status", {}).get("conditions", []))
        days = (t - time.time()) / 86400 if t else None
        if not ready_c or (days is not None and days < 14):
            soon.append(f"- {'[bad]' if not ready_c or (days or 0) < 3 else '[warn]'} {c['metadata']['namespace']}/{c['metadata']['name']}: "
                        + ("not ready" if not ready_c else f"expires in {days:.0f} days"))
    if soon:
        problems += len(soon)
        out.append("\n## Certificates")
        out += soon

    verdict = "[ok] Healthy: nothing needs attention." if not problems else f"[warn] {problems} thing(s) need attention."
    out.insert(1, verdict)
    return "\n".join(out)


NOISE = [(re.compile(r"\b\d{4}-\d\d-\d\d[T ][\d:.,]+(Z|[+-]\d\d:?\d\d)?\b"), "<time>"),
         (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
         (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{12,}\b", re.I), "<hex>"),
         (re.compile(r"'[^']{3,}'|\"[^\"]{3,}\""), "<text>"),
         (re.compile(r"\b\d+(\.\d+)*\b"), "<n>")]
PROBLEM = re.compile(r"error|exception|fatal|panic|fail|traceback|critical|warn|refused|timeout|timed out|denied|oom|killed", re.I)


def _message(line: str) -> str:
    """A JSON log line's message (and level), decoded; other lines as they are."""
    if line.startswith("{"):
        try:
            d = json.loads(line)
        except ValueError:
            return line
        if isinstance(d, dict):
            msg = next((str(d[k]) for k in ("message", "msg", "error", "err") if d.get(k)), "")
            lvl = next((str(d[k]) for k in ("level", "levelname", "severity") if d.get(k)), "")
            src = str(d.get("name") or d.get("logger") or "")
            if msg:
                return " ".join(x for x in (lvl.upper(), f"[{src}]" if src else "", msg) if x)
    return line


def _shape(line: str) -> str:
    s = line
    for rx, rep in NOISE:
        s = rx.sub(rep, s)
    return s[:200]


def _pods_for(target: str, namespace: str, context: str) -> list[dict]:
    if "=" in target:
        sel = target
    else:
        try:
            return [kjson(["get", "pod", target, "-n", namespace], context)]
        except KubeError:
            pass
        sel = ""
        for kind in ("deployment", "statefulset", "daemonset", "job"):
            try:
                obj = kjson(["get", kind, target, "-n", namespace], context)
            except KubeError:
                continue
            labels = obj.get("spec", {}).get("selector", {}).get("matchLabels", {})
            if labels:
                sel = ",".join(f"{k}={v}" for k, v in labels.items())
                break
        if not sel:
            raise KubeError(f"No pod, deployment, statefulset, daemonset or job called {target} in {namespace}")
    return kjson(["get", "pods", "-n", namespace, "-l", sel], context).get("items", [])


def find_logs(namespace: str, target: str, since: str = "1h", pattern: str = "", context: str = "",
              container: str = "") -> str:
    if not re.fullmatch(r"\d+[smhd]", since or ""):
        since = "1h"
    if since.endswith("d"):
        since = f"{int(since[:-1]) * 24}h"
    try:
        rx = re.compile(pattern, re.I) if pattern else PROBLEM
    except re.error as e:
        raise KubeError(f"pattern isn't a valid regular expression: {e}") from None
    pods = _pods_for(target, namespace, context)
    if not pods:
        return f"No pods found for {target} in {namespace}."
    scanned, hits = 0, []
    groups: Counter = Counter()
    first, last = {}, {}
    notes = []
    for p in pods[:MAX_PODS]:
        name = p["metadata"]["name"]
        cargs = ["-c", container] if container else ["--all-containers"]
        text = kubectl(["logs", name, "-n", namespace, *cargs, f"--since={since}", "--tail=5000", "--timestamps"],
                       context, 60, check=False)
        restarted = sum(c.get("restartCount", 0) for c in p.get("status", {}).get("containerStatuses", []) or [])
        if restarted:
            prev = kubectl(["logs", name, "-n", namespace, *cargs, "--previous", "--tail=30"], context, 30, check=False)
            if prev.strip():
                notes.append(f"\nLast lines before {name} restarted ({restarted} restarts):\n```\n"
                             + "\n".join(ln[:240] for ln in prev.strip().splitlines()[-15:]) + "\n```")
        for ln in text.splitlines():
            scanned += 1
            msg = _message(ln.split(" ", 1)[1] if " " in ln and ln[:4].isdigit() else ln)
            if rx.search(msg):
                k = _shape(msg)
                groups[k] += 1
                stamp = ln.split(" ", 1)[0][:19].replace("T", " ") if ln[:4].isdigit() else ""
                first.setdefault(k, (stamp, name, msg[:300]))
                last[k] = stamp
                hits.append(k)
    what = f"lines matching /{pattern}/" if pattern else "errors and warnings"
    head = (f"{target} in {namespace}: {len(pods)} pod(s){' (looked at ' + str(MAX_PODS) + ')' if len(pods) > MAX_PODS else ''}, "
            f"{scanned} log lines in the last {since}, {len(hits)} {what}, in {len(groups)} kinds.")
    out = [head]
    for k, n in groups.most_common(15):
        stamp, pod, msg = first[k]
        out.append(f"- ×{n}, {stamp or '?'} to {last[k] or '?'} ({pod}): {msg}")
    if len(groups) > 15:
        out.append(f"(and {len(groups) - 15} more kinds)")
    if not groups:
        out.append(f"No {what}.")
    return "\n".join(out + notes)
