"""What the desktop's motion deck shows: this computer and the Kubernetes cluster, as plain numbers.

Standard library only, so the installed packages need nothing new. Linux reads /proc and /sys; a Mac or
Windows PC gets what Python can tell without extra modules (disks, cores, load, memory where cheap).
CPU and network speeds are differences between two readings, so the first call takes a short sample.
The cluster is read with kubectl get/top (read-only), at most every CLUSTER_EVERY seconds.
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import platform
import shutil
import subprocess
import threading
import socket
import sys
import time
from collections import Counter, deque
from datetime import datetime, timezone
from pathlib import Path

from .watch import _run, cluster_enabled, projects

CLUSTER_EVERY = 30
DOCKER_EVERY = 20
PROJECTS_EVERY = 90
FIRST_WAIT = 2.0
REAL_FS = {"ext4", "ext3", "xfs", "btrfs", "vfat", "exfat", "ntfs", "ntfs3", "f2fs", "zfs", "fuseblk", "apfs"}
VIRTUAL_IF = ("lo", "veth", "docker", "br-", "virbr", "cali", "flannel", "cni", "tunl", "vxlan", "kube", "cilium")
HISTORY = 40  # CPU readings kept for the little line on the slide


def _read(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError:
        return ""


def _os_name() -> str:
    if sys.platform.startswith("linux"):
        for line in _read("/etc/os-release").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
        return "Linux"
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]}".strip()
    if sys.platform == "win32":
        return f"Windows {platform.release()}"
    return platform.system()


def _memory() -> dict | None:
    if sys.platform.startswith("linux"):
        info = {}
        for line in _read("/proc/meminfo").splitlines():
            key, _, rest = line.partition(":")
            parts = rest.split()
            if parts and parts[0].isdigit():
                info[key] = int(parts[0]) * 1024
        if "MemTotal" in info:
            total = info["MemTotal"]
            used = total - info.get("MemAvailable", info.get("MemFree", 0))
            swap = info.get("SwapTotal", 0)
            return {"total": total, "used": used, "swap_total": swap, "swap_used": swap - info.get("SwapFree", 0)}
    if sys.platform == "win32":
        class MS(ctypes.Structure):
            _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("pt", ctypes.c_ulonglong), ("pa", ctypes.c_ulonglong),
                        ("vt", ctypes.c_ulonglong), ("va", ctypes.c_ulonglong), ("ve", ctypes.c_ulonglong)]
        m = MS(); m.len = ctypes.sizeof(MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):  # type: ignore[attr-defined]
            return {"total": m.total, "used": m.total - m.avail}
    if sys.platform == "darwin":
        try:
            total = int(os.popen("sysctl -n hw.memsize").read().strip())
            pages = {}
            for line in os.popen("vm_stat").read().splitlines()[1:]:
                k, _, v = line.partition(":")
                if v.strip().rstrip(".").isdigit():
                    pages[k.strip()] = int(v.strip().rstrip("."))
            free = (pages.get("Pages free", 0) + pages.get("Pages inactive", 0) + pages.get("Pages speculative", 0)) * 4096
            return {"total": total, "used": max(0, total - free)}
        except (OSError, ValueError):
            return None
    return None


def _disks() -> list[dict]:
    seen, out = set(), []
    roots = ["C:\\"] if sys.platform == "win32" else ["/", str(Path.home())]
    for mount in roots:
        try:
            dev = os.stat(mount).st_dev
            if dev in seen:
                continue
            seen.add(dev)
            u = shutil.disk_usage(mount)
            out.append({"mount": "~" if mount == str(Path.home()) else mount, "total": u.total, "used": u.used})
        except OSError:
            continue
    return out


def _battery() -> dict | None:
    for d in sorted(Path("/sys/class/power_supply").glob("BAT*")) if sys.platform.startswith("linux") else []:
        cap = _read(str(d / "capacity")).strip()
        if cap.isdigit():
            return {"percent": int(cap), "status": _read(str(d / "status")).strip().lower() or "unknown"}
    return None


def _temperature() -> float | None:
    if not sys.platform.startswith("linux"):
        return None
    best = None
    for z in Path("/sys/class/thermal").glob("thermal_zone*"):
        kind, raw = _read(str(z / "type")).strip(), _read(str(z / "temp")).strip()
        if not raw.lstrip("-").isdigit():
            continue
        c = int(raw) / 1000
        if kind in ("x86_pkg_temp", "cpu-thermal", "k10temp", "coretemp"):
            return round(c, 1)
        if 0 < c < 120:
            best = max(best or 0, c)
    return round(best, 1) if best else None


def _uptime() -> float | None:
    raw = _read("/proc/uptime").split()
    if raw:
        return float(raw[0])
    if sys.platform == "win32":
        try:
            return ctypes.windll.kernel32.GetTickCount64() / 1000  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return None
    if sys.platform == "darwin":
        try:  # "{ sec = 1700000000, usec = 0 } ..."
            sec = os.popen("sysctl -n kern.boottime").read().split("sec =")[1].split(",")[0]
            return time.time() - int(sec)
        except (IndexError, ValueError, OSError):
            return None
    return None


def _cpu_times() -> tuple[int, int] | None:
    line = _read("/proc/stat").splitlines()[:1]
    if not line or not line[0].startswith("cpu "):
        return None
    v = [int(x) for x in line[0].split()[1:]]
    idle = v[3] + (v[4] if len(v) > 4 else 0)
    return sum(v) - idle, sum(v)


def _net_bytes() -> tuple[int, int] | None:
    rx = tx = 0
    lines = _read("/proc/net/dev").splitlines()[2:]
    if not lines:
        return None
    for line in lines:
        name, _, rest = line.partition(":")
        name = name.strip()
        if name.startswith(VIRTUAL_IF):
            continue
        f = rest.split()
        if len(f) >= 9:
            rx += int(f[0]); tx += int(f[8])
    return rx, tx


def _per_if_bytes() -> dict[str, tuple[int, int]]:
    out = {}
    for line in _read("/proc/net/dev").splitlines()[2:]:
        name, _, rest = line.partition(":")
        f = rest.split()
        if len(f) >= 9:
            out[name.strip()] = (int(f[0]), int(f[8]))
    return out


def _core_times() -> list[tuple[int, int]]:
    out = []
    for line in _read("/proc/stat").splitlines():
        if line.startswith("cpu") and line[3:4].isdigit():
            v = [int(x) for x in line.split()[1:]]
            idle = v[3] + (v[4] if len(v) > 4 else 0)
            out.append((sum(v) - idle, sum(v)))
    return out


def _proc_table() -> dict[int, tuple[str, int, int]]:
    """pid -> (name, CPU ticks so far, resident bytes), from /proc/<pid>/stat."""
    if not Path("/proc/1/stat").exists():
        return {}
    page = os.sysconf("SC_PAGE_SIZE")
    out = {}
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        raw = _read(str(p / "stat"))
        if ")" not in raw:
            continue
        name = raw[raw.index("(") + 1:raw.rindex(")")]
        f = raw[raw.rindex(")") + 2:].split()
        try:
            out[int(p.name)] = (name, int(f[11]) + int(f[12]), int(f[21]) * page)
        except (IndexError, ValueError):
            continue
    return out


def _mounts() -> list[dict]:
    if not sys.platform.startswith("linux"):
        return _disks()
    seen, out = set(), []
    for line in _read("/proc/mounts").splitlines():
        dev, mnt, fs = (line.split() + ["", "", ""])[:3]
        mnt = mnt.replace("\\040", " ")
        if fs not in REAL_FS or dev in seen or mnt.startswith(("/snap", "/var/lib/docker", "/run", "/boot/efi")):
            continue
        try:
            u = shutil.disk_usage(mnt)
        except OSError:
            continue
        if u.total < 1 << 30:  # smaller than 1 GB: a boot or recovery partition
            continue
        seen.add(dev)
        out.append({"mount": mnt, "fs": fs, "total": u.total, "used": u.used})
    return sorted(out, key=lambda d: -d["total"])[:6] or _disks()


def _interfaces() -> list[dict]:
    try:
        raw = subprocess.run(["ip", "-j", "addr"], capture_output=True, text=True, timeout=3).stdout
        items = json.loads(raw or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    out = []
    for it in items:
        name = it.get("ifname", "")
        if name.startswith(VIRTUAL_IF):
            continue
        v4 = [a["local"] for a in it.get("addr_info", []) if a.get("family") == "inet"]
        if not v4 and it.get("operstate") != "UP":
            continue
        out.append({"name": name, "up": it.get("operstate") in ("UP", "UNKNOWN") and bool(v4), "ipv4": v4,
                    "mac": it.get("address", ""), "mtu": it.get("mtu")})
    return out[:6]


class _Slow:
    """A reading that takes seconds (kubectl, docker, git): the first call waits; after that the last value
    comes back at once and a fresh one is read in the background once it is older than `every` seconds."""

    def __init__(self, every: float, read) -> None:
        self.every, self.read = every, read
        self.value, self.at = None, 0.0
        self.lock = asyncio.Lock()
        self.task: asyncio.Task | None = None

    async def get(self):
        if self.value is None:
            # the first reading can take ten seconds (every pod in the cluster): wait a little, and if it is
            # not there yet, the screen shows what is ready and gets the rest on its next poll
            task = self.task if self.task and not self.task.done() else asyncio.create_task(self._refresh())
            self.task = task
            try:
                await asyncio.wait_for(asyncio.shield(task), FIRST_WAIT)
            except asyncio.TimeoutError:
                return None
        elif time.monotonic() - self.at >= self.every and not self.lock.locked():
            asyncio.create_task(self._refresh())
        return self.value or None

    async def _refresh(self) -> None:
        async with self.lock:
            if self.value is not None and time.monotonic() - self.at < self.every:
                return
            try:
                self.value = await self.read()
            except Exception:  # a reading that fails shows as missing, never as an error on the screen
                self.value = self.value or {}
            self.at = time.monotonic()


class Machine:
    """Readings of this computer; CPU, process and network speeds are measured between two calls."""

    def __init__(self, workdir: Path | None = None) -> None:
        self.cpu_history: deque[float] = deque(maxlen=HISTORY)
        self._cpu, self._cores, self._net = _cpu_times(), _core_times(), _net_bytes()
        self._ifs, self._procs = _per_if_bytes(), _proc_table()
        self._at = time.monotonic()
        self._last: dict | None = None
        self._mutex = threading.Lock()
        self._cluster = _Slow(CLUSTER_EVERY, lambda: read_cluster_if_enabled())
        self._docker = _Slow(DOCKER_EVERY, read_docker)
        self._projects = _Slow(PROJECTS_EVERY, lambda: read_projects(workdir)) if workdir else None

    def _rates(self) -> dict:
        # Two screens asking at nearly the same moment would measure a gap of nothing: under a second
        # apart, the last measurement is the answer. The very first one takes a short sample.
        with self._mutex:
            if self._last is not None and time.monotonic() - self._at < 1.0:
                return self._last
            if self._last is None:
                time.sleep(max(0.0, 0.5 - (time.monotonic() - self._at)))
            self._last = self._measure()
            return self._last

    def _measure(self) -> dict:
        now, cpu, cores, net, ifs, procs = (time.monotonic(), _cpu_times(), _core_times(), _net_bytes(),
                                            _per_if_bytes(), _proc_table())
        dt = max(1e-3, now - self._at)
        out: dict = {"cpu": None, "cores": [], "net": None, "ifs": {}, "top_cpu": [], "top_mem": []}
        if cpu and self._cpu and cpu[1] > self._cpu[1]:
            out["cpu"] = round(100 * (cpu[0] - self._cpu[0]) / (cpu[1] - self._cpu[1]), 1)
        elif not cpu and hasattr(os, "getloadavg"):
            out["cpu"] = round(min(100.0, 100 * os.getloadavg()[0] / (os.cpu_count() or 1)), 1)
        if len(cores) == len(self._cores):
            out["cores"] = [round(100 * (b - pb) / (t - pt), 1) if t > pt else 0.0
                            for (b, t), (pb, pt) in zip(cores, self._cores)]
        if net and self._net:
            out["net"] = {"down": max(0, (net[0] - self._net[0]) / dt), "up": max(0, (net[1] - self._net[1]) / dt)}
        for name, (rx, tx) in ifs.items():
            if name in self._ifs:
                out["ifs"][name] = {"down": max(0, (rx - self._ifs[name][0]) / dt), "up": max(0, (tx - self._ifs[name][1]) / dt)}
        if procs:
            # grouped by program name: twenty browser processes are one browser
            tick, n = os.sysconf("SC_CLK_TCK"), os.cpu_count() or 1
            cpu_by, mem_by, count = Counter(), Counter(), Counter()
            for pid, (name, ticks, rss) in procs.items():
                prev = self._procs.get(pid)
                if prev and prev[0] == name and ticks >= prev[1]:
                    cpu_by[name] += (ticks - prev[1]) / tick / dt * 100 / n
                mem_by[name] += rss
                count[name] += 1
            out["top_cpu"] = [{"name": k, "cpu": round(v, 1), "count": count[k]} for k, v in cpu_by.most_common(5) if v > 0]
            out["top_mem"] = [{"name": k, "rss": v, "count": count[k]} for k, v in mem_by.most_common(5)]
        self._cpu, self._cores, self._net, self._ifs, self._procs, self._at = cpu, cores, net, ifs, procs, now
        if out["cpu"] is not None:
            self.cpu_history.append(out["cpu"])
        return out

    def computer(self, addresses: list[str]) -> dict:
        r = self._rates()
        mem = _memory()
        if mem and sys.platform.startswith("linux"):
            info = {l.split(":")[0]: int(l.split()[1]) * 1024 for l in _read("/proc/meminfo").splitlines() if l.split()[1:2] and l.split()[1].isdigit()}
            mem["cached"] = info.get("Cached", 0) + info.get("Buffers", 0) + info.get("SReclaimable", 0)
            mem["free"] = info.get("MemFree", 0)
        ifaces = _interfaces()
        for i in ifaces:
            i.update(r["ifs"].get(i["name"], {}))
        return {
            "host": socket.gethostname().split(".")[0], "os": _os_name(), "kernel": platform.release(),
            "arch": platform.machine(), "cores": os.cpu_count() or 0, "core_use": r["cores"],
            "load": [round(x, 2) for x in os.getloadavg()] if hasattr(os, "getloadavg") else None,
            "cpu": r["cpu"], "cpu_history": list(self.cpu_history), "memory": mem, "disks": _mounts(),
            "battery": _battery(), "temp": _temperature(), "uptime": _uptime(), "net": r["net"],
            "interfaces": ifaces, "addresses": addresses, "processes": len(self._procs) or None,
            "top_cpu": r["top_cpu"], "top_mem": r["top_mem"],
        }

    async def cluster(self) -> dict | None:
        return await self._cluster.get()

    async def docker(self) -> dict | None:
        return await self._docker.get()

    async def projects(self) -> list | None:
        return await self._projects.get() if self._projects else None


async def read_cluster_if_enabled() -> dict:
    return await read_cluster() if await cluster_enabled() else {}


async def read_docker() -> dict:
    if not shutil.which("docker"):
        return {}
    code, out = await _run("docker", "ps", "-a", "--format", "{{json .}}", timeout=8)
    if code != 0:
        return {}
    items = []
    for line in out.splitlines():
        try:
            c = json.loads(line)
        except ValueError:
            continue
        items.append({"name": c.get("Names", ""), "image": c.get("Image", ""), "state": c.get("State", ""),
                      "status": c.get("Status", "")})
    items.sort(key=lambda c: (c["state"] != "running", c["name"]))
    return {"total": len(items), "running": sum(c["state"] == "running" for c in items), "items": items[:8]}


async def read_projects(workdir: Path) -> list:
    rows = await projects(workdir) if workdir.is_dir() else []
    return sorted(rows, key=lambda p: -(p.get("ts") or 0))


def _age(ts: str) -> float | None:
    try:
        return time.time() - datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _ready_count(raw: str, want: str, have: str) -> dict | None:
    if not raw:
        return None
    items = json.loads(raw).get("items", [])
    ok = sum(1 for d in items if (d.get("status", {}).get(have) or 0) >= (d.get("status" if want.startswith("desired") else "spec", {}).get(want) or 0))
    return {"total": len(items), "ready": ok}


def _bytes_of(q: str) -> float:
    m = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
    for k in sorted(m, key=len, reverse=True):
        if q.endswith(k):
            try:
                return float(q[:-len(k)]) * m[k]
            except ValueError:
                return 0.0
    try:
        return float(q)
    except ValueError:
        return 0.0


async def read_cluster() -> dict:
    k = lambda *a, t=30: _run("kubectl", *a, timeout=t)
    ((_, ctx), (code, nodes_raw), (_, top), (pcode, pods_raw), (_, deps_raw), (_, sts_raw), (_, ds_raw),
     (_, pvc_raw), (_, svc_raw), (_, ing_raw), (_, ev_raw)) = await asyncio.gather(
        k("config", "current-context", t=10), k("get", "nodes", "-o", "json"), k("top", "nodes", "--no-headers", t=20),
        k("get", "pods", "-A", "-o", "json", t=40), k("get", "deployments", "-A", "-o", "json"),
        k("get", "statefulsets", "-A", "-o", "json"), k("get", "daemonsets", "-A", "-o", "json"),
        k("get", "pvc", "-A", "-o", "json"), k("get", "services", "-A", "-o", "json"),
        k("get", "ingress", "-A", "-o", "json"), k("get", "events", "-A", "--field-selector", "type=Warning", "-o", "json"))
    out: dict = {"context": ctx.strip(), "reachable": code == 0 and bool(nodes_raw), "nodes": [], "pods": 0,
                 "phases": {}, "namespaces": [], "restarts": [], "deployments": None, "containers": 0}
    if not out["reachable"]:
        return out
    usage = {}
    for line in top.splitlines():  # NAME CPU(cores) CPU% MEMORY(bytes) MEMORY%
        f = line.split()
        if len(f) >= 5 and f[2].endswith("%") and f[4].endswith("%"):
            usage[f[0]] = (int(f[2][:-1] or 0), int(f[4][:-1] or 0))
    for n in json.loads(nodes_raw).get("items", []):
        name, st = n["metadata"]["name"], n.get("status", {})
        labels = n["metadata"].get("labels", {})
        roles = sorted(k.split("/", 1)[1] for k in labels if k.startswith("node-role.kubernetes.io/") and "/" in k)
        cpu, mem = usage.get(name, (None, None))
        cap = st.get("capacity", {})
        out["nodes"].append({
            "name": name, "ready": any(c["type"] == "Ready" and c["status"] == "True" for c in st.get("conditions", [])),
            "roles": [r for r in roles if r], "cpu": cpu, "mem": mem,
            "version": st.get("nodeInfo", {}).get("kubeletVersion", ""),
            "os": st.get("nodeInfo", {}).get("osImage", ""), "cores": cap.get("cpu", ""),
            "memory": _bytes_of(cap.get("memory", "0")), "age": _age(n["metadata"].get("creationTimestamp")), "pods": 0})
    if pcode == 0 and pods_raw:
        phases, per_ns, per_node, restarts = Counter(), Counter(), Counter(), []
        for p in json.loads(pods_raw).get("items", []):
            ns, st = p["metadata"]["namespace"], p.get("status", {})
            phases[st.get("phase", "Unknown")] += 1
            per_ns[ns] += 1
            per_node[p.get("spec", {}).get("nodeName", "")] += 1
            cs = st.get("containerStatuses", []) or []
            out["containers"] += len(cs)
            r = sum(c.get("restartCount", 0) for c in cs)
            if r:
                restarts.append({"name": f"{ns}/{p['metadata']['name']}", "restarts": r})
        for n in out["nodes"]:
            n["pods"] = per_node.get(n["name"], 0)
        out["pods"] = sum(phases.values())
        out["phases"] = dict(phases)
        out["namespaces"] = [{"name": k, "pods": v} for k, v in per_ns.most_common(8)]
        out["namespace_count"] = len(per_ns)
        out["restarts"] = sorted(restarts, key=lambda x: -x["restarts"])[:5]
    out["deployments"] = _ready_count(deps_raw, "replicas", "availableReplicas")
    out["statefulsets"] = _ready_count(sts_raw, "replicas", "readyReplicas")
    out["daemonsets"] = _ready_count(ds_raw, "desiredNumberScheduled", "numberReady")
    if pvc_raw:
        items = json.loads(pvc_raw).get("items", [])
        by_class = Counter()
        for c in items:
            by_class[c.get("spec", {}).get("storageClassName") or "default"] += _bytes_of(c.get("status", {}).get("capacity", {}).get("storage", "0"))
        out["storage"] = {"claims": len(items), "bound": sum(c.get("status", {}).get("phase") == "Bound" for c in items),
                          "bytes": sum(by_class.values()), "classes": [{"name": k, "bytes": v} for k, v in by_class.most_common(4)]}
    if svc_raw:
        types = Counter(s.get("spec", {}).get("type", "ClusterIP") for s in json.loads(svc_raw).get("items", []))
        out["services"] = {"total": sum(types.values()), "types": dict(types)}
    if ing_raw:
        hosts = []
        for i in json.loads(ing_raw).get("items", []):
            for r in i.get("spec", {}).get("rules", []) or []:
                if r.get("host") and r["host"] not in hosts:
                    hosts.append(r["host"])
        out["ingress"] = {"hosts": len(hosts), "names": hosts[:6]}
    if ev_raw:
        evs = []
        for e in json.loads(ev_raw).get("items", []):
            when = e.get("lastTimestamp") or e.get("eventTime") or e.get("metadata", {}).get("creationTimestamp")
            obj = e.get("involvedObject", {})
            evs.append({"reason": e.get("reason", ""), "object": f"{obj.get('kind', '')} {obj.get('name', '')}".strip(),
                        "namespace": obj.get("namespace", ""), "message": (e.get("message") or "")[:140],
                        "count": e.get("count") or 1, "age": _age((when or "")[:19] + "Z") if when else None})
        evs.sort(key=lambda e: e["age"] if e["age"] is not None else 1e12)
        out["warnings"] = {"total": len(evs), "items": evs[:5]}
    return out
