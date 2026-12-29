"""Alfred keeps an eye on things without being asked, and without spending tokens:
plain checks of the cluster, this PC's disks and the projects folder.

It speaks up only when something changes: a new problem, or a problem that went away.
Every morning it gives a short briefing.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable

INTERVAL = int(os.environ.get("ALFREDO_WATCH_SECONDS", "180"))
BRIEF_AT = os.environ.get("ALFREDO_BRIEF_AT", "08:30")
# Watch a Kubernetes cluster? "on", "off", or "auto": only if kubectl is installed and has a current context.
WATCH_CLUSTER = os.environ.get("ALFREDO_WATCH_CLUSTER", "auto").strip().lower()
BAD_WAITING = {"CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError", "InvalidImageName"}


async def _run(*args: str, timeout: int = 25) -> tuple[int, str]:
    try:
        p = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
        return p.returncode or 0, out.decode(errors="replace")
    except (OSError, asyncio.TimeoutError):
        return 1, ""


async def cluster_enabled() -> bool:
    if WATCH_CLUSTER in ("off", "0", "no", "false"):
        return False
    if WATCH_CLUSTER in ("on", "1", "yes", "true"):
        return True
    if not shutil.which("kubectl"):
        return False
    code, out = await _run("kubectl", "config", "current-context", timeout=10)
    return code == 0 and bool(out.strip())


async def cluster_issues() -> tuple[dict[str, str], dict]:
    """({issue key: sentence}, summary) from the current kube context."""
    issues: dict[str, str] = {}
    summary = {"nodes": 0, "ready": 0, "pods": 0, "reachable": False}
    code, out = await _run("kubectl", "get", "nodes", "-o", "json")
    if code != 0 or not out:
        issues["cluster:unreachable"] = "I can't reach the Kubernetes cluster."
        return issues, summary
    summary["reachable"] = True
    for node in json.loads(out).get("items", []):
        name = node["metadata"]["name"]
        summary["nodes"] += 1
        ready = any(c["type"] == "Ready" and c["status"] == "True" for c in node["status"].get("conditions", []))
        if ready:
            summary["ready"] += 1
        else:
            issues[f"node:{name}"] = f"Node {name} is not Ready."
        for c in node["status"].get("conditions", []):
            if c["type"] in ("DiskPressure", "MemoryPressure", "PIDPressure") and c["status"] == "True":
                issues[f"node:{name}:{c['type']}"] = f"Node {name} reports {c['type']}."
    code, out = await _run("kubectl", "get", "pods", "-A", "-o", "json", timeout=40)
    if code == 0 and out:
        now = datetime.utcnow()
        for pod in json.loads(out).get("items", []):
            summary["pods"] += 1
            ns, name = pod["metadata"]["namespace"], pod["metadata"]["name"]
            st = pod.get("status", {})
            for cs in st.get("containerStatuses", []) or []:
                reason = (cs.get("state", {}).get("waiting") or {}).get("reason")
                if reason in BAD_WAITING:
                    issues[f"pod:{ns}/{name}"] = f"{ns}/{name} is in {reason} ({cs.get('restartCount', 0)} restarts)."
            if st.get("phase") == "Pending":
                started = pod["metadata"].get("creationTimestamp", "")
                try:
                    age = now - datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ")
                except ValueError:
                    age = timedelta(0)
                if age > timedelta(minutes=10):
                    issues[f"pod:{ns}/{name}"] = f"{ns}/{name} has been Pending for {int(age.total_seconds() // 60)} minutes."
    return issues, summary


def disk_issues() -> dict[str, str]:
    issues = {}
    for mount in ("/", str(Path.home())):
        try:
            u = shutil.disk_usage(mount)
        except OSError:
            continue
        pct = u.used / u.total * 100
        if pct >= 90:
            issues[f"disk:{mount}"] = f"The disk at {mount} is {pct:.0f}% full."
    return issues


async def projects(workdir: Path) -> list[dict]:
    """Every git repository in the projects folder, with its branch and what's unsaved."""
    out = []
    for d in sorted(p for p in workdir.iterdir() if (p / ".git").exists()):
        _, branch = await _run("git", "-C", str(d), "branch", "--show-current", timeout=5)
        _, status = await _run("git", "-C", str(d), "status", "--porcelain", timeout=10)
        _, ahead = await _run("git", "-C", str(d), "rev-list", "--count", "@{u}..HEAD", timeout=5)
        _, last = await _run("git", "-C", str(d), "log", "-1", "--format=%cr|%ct|%s", timeout=5)
        when, _, rest = last.strip().partition("|")
        ts, _, subject = rest.partition("|")
        out.append({"name": d.name, "branch": branch.strip() or "(detached)",
                    "changed": len([l for l in status.splitlines() if l.strip()]),
                    "ahead": int(ahead.strip()) if ahead.strip().isdigit() else 0,
                    "last": when, "ts": int(ts) if ts.isdigit() else 0, "subject": subject[:80]})
    return out


Alert = Callable[[str, str, str], Awaitable[None]]  # (level, text, kind)


class Watchdog:
    def __init__(self, workdir: Path, alert: Alert):
        self.workdir, self.alert = workdir, alert
        self.issues: dict[str, str] = {}
        self.summary: dict = {}
        self.checked_at: str | None = None
        # started after briefing time: today's briefing counts as given (no briefing on every restart)
        self._last_brief: str | None = datetime.now().strftime("%Y-%m-%d") if datetime.now().strftime("%H:%M") >= BRIEF_AT else None
        self._first = True
        self.on_issues = None  # async: every look's open issues (the crew's on-call, crewkit.py)
        self.more_brief = None  # what somebody else adds to the briefing

    @property
    def health(self) -> str:
        if any(k.startswith(("node:", "cluster:")) for k in self.issues):
            return "bad"
        return "warn" if self.issues else "ok"

    def state(self) -> dict:
        return {"health": self.health, "issues": list(self.issues.values()), "summary": self.summary, "checked_at": self.checked_at}

    async def check(self) -> None:
        if await cluster_enabled():
            issues, summary = await cluster_issues()
        else:  # no cluster on this computer: nothing to check, nothing to alarm about
            issues, summary = {}, {"enabled": False}
        issues |= disk_issues()
        new = {k: v for k, v in issues.items() if k not in self.issues}
        gone = {k: v for k, v in self.issues.items() if k not in issues}
        self.issues, self.summary = issues, summary
        self.checked_at = datetime.now().strftime("%H:%M")
        if self.on_issues:
            await self.on_issues(issues)
        if self._first:  # on start, report what's already wrong once, as one line
            self._first = False
            if issues:
                await self.alert(self.health, f"Already open when I started: {len(issues)} issue(s). " + " ".join(list(issues.values())[:3]), "watch")
            return
        for v in new.values():
            await self.alert("bad" if v.startswith(("Node", "I can't")) else "warn", v, "watch")
        if gone:
            await self.alert("ok", "Resolved: " + " ".join(gone.values()), "watch")

    async def briefing(self) -> str:
        await self.check()
        s = self.summary
        parts = []
        h = datetime.now().hour
        parts.append("Good morning." if h < 12 else "Here's your briefing.")
        if s.get("reachable"):
            parts.append(f"{s['ready']} of {s['nodes']} nodes are Ready, {s['pods']} pods running.")
        if self.issues:
            parts.append(f"{len(self.issues)} thing(s) need a look: " + " ".join(list(self.issues.values())[:4]))
        else:
            parts.append("Nothing in the cluster or on the disks needs you." if s.get("enabled", True) else "Nothing on this computer's disks needs you.")
        dirty = [p for p in await projects(self.workdir) if p["changed"] or p["ahead"]]
        if dirty:
            parts.append("Unsaved work in " + ", ".join(f"{p['name']} ({p['changed']} changed{', ' + str(p['ahead']) + ' unpushed' if p['ahead'] else ''})" for p in dirty[:5]) + ".")
        if self.more_brief and (more := self.more_brief()):
            parts.append(more)
        return " ".join(parts)

    async def run(self) -> None:
        while True:
            try:
                await self.check()
                today = datetime.now().strftime("%Y-%m-%d")
                if datetime.now().strftime("%H:%M") >= BRIEF_AT and self._last_brief != today:
                    self._last_brief = today
                    await self.alert(self.health, await self.briefing(), "briefing")
            except Exception as exc:  # the watchdog must never die
                await self.alert("warn", f"My watchdog tripped over something: {exc}", "watch")
            await asyncio.sleep(INTERVAL)
