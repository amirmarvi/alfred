"""Event-driven automations ("when X happens, do Y") for Alfred.

Watches real local and remote conditions without burning tokens while everything is calm:
- folder:  new files matching a glob in a directory (e.g. PDFs landing in ~/Downloads)
- http:    HTTP(S) endpoint health, expected status, body substring, and TLS cert expiry
- docker:  local Docker containers entering unhealthy, restarting, dead, or non-zero exited states
- command: periodic check command firing on non-zero exit, non-empty output, or regex match

When a trigger fires, it runs either:
- "alert": instant notification via butler.alert (zero tokens, zero cost)
- "ask":   unattended read-only Butler turn (same strict read-only gate as daily rules)
- "both":  instant alert + read-only investigation turn

Every trigger is edge-triggered with a cooldown and daily run cap so a flapping service can never
spam notifications or burn through a daily budget. Stored in HOME/triggers.json (mode 0600).
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
import secrets
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

from .release import _tls

KINDS = ("folder", "http", "docker", "command")
ACTIONS = ("alert", "ask", "both")
CMD_MODES = ("fail", "output", "match")
MIN_INTERVAL = 10
MAX_INTERVAL = 86400
DEFAULT_INTERVAL = 60
DEFAULT_COOLDOWN = 300
DEFAULT_MAX_DAY = 10
KEEP_HISTORY = 20

PRESETS: list[dict[str, Any]] = [
    {
        "id": "downloads-pdf",
        "name": "Summarize new PDFs in Downloads",
        "kind": "folder",
        "path": "~/Downloads",
        "pattern": "*.pdf",
        "interval": 30,
        "cooldown": 30,
        "action": "ask",
        "prompt": "A new PDF arrived at {file}. Read it, summarize the key points and any amounts/dates in 3-5 short bullets.",
    },
    {
        "id": "http-uptime",
        "name": "Website / API health & TLS check",
        "kind": "http",
        "url": "https://example.com/healthz",
        "expect_status": 200,
        "tls_days": 14,
        "interval": 60,
        "cooldown": 600,
        "action": "alert",
        "message": "Endpoint issue on {url}: {event}",
    },
    {
        "id": "docker-crash",
        "name": "Docker container crash watcher",
        "kind": "docker",
        "container": "",
        "interval": 45,
        "cooldown": 300,
        "action": "both",
        "prompt": "Docker container alert: {event}. Check `docker logs --tail 80 {container}` and tell me the likely cause and safest fix.",
    },
    {
        "id": "git-check",
        "name": "Custom read-only command check",
        "kind": "command",
        "command": "df -h /",
        "on": "fail",
        "interval": 300,
        "cooldown": 900,
        "action": "alert",
        "message": "Check failed: {event}",
    },
]


def _render(template: str, ctx: dict[str, Any]) -> str:
    """Safe placeholder substitution (never raises on braces in outputs or filenames)."""
    out = str(template or "")
    for k, v in ctx.items():
        out = out.replace("{" + k + "}", str(v or ""))
    return out.strip()


def _clean_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def validate_trigger(data: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    prev = existing or {}
    kind = str(data.get("kind", prev.get("kind", ""))).strip().lower()
    if kind not in KINDS:
        raise ValueError(f"Trigger kind must be one of: {', '.join(KINDS)}.")
    action = str(data.get("action", prev.get("action", "alert"))).strip().lower()
    if action not in ACTIONS:
        raise ValueError(f"Trigger action must be one of: {', '.join(ACTIONS)}.")
    name = str(data.get("name", prev.get("name", ""))).strip()[:80]
    if not name:
        raise ValueError("Give this automation a short name.")
    enabled = bool(data["enabled"]) if "enabled" in data else bool(prev.get("enabled", True))
    interval = _clean_int(data.get("interval", prev.get("interval", DEFAULT_INTERVAL)), DEFAULT_INTERVAL, MIN_INTERVAL, MAX_INTERVAL)
    cooldown = _clean_int(data.get("cooldown", prev.get("cooldown", DEFAULT_COOLDOWN)), DEFAULT_COOLDOWN, 5, 86400)
    max_per_day = _clean_int(data.get("max_per_day", prev.get("max_per_day", DEFAULT_MAX_DAY)), DEFAULT_MAX_DAY, 1, 200)
    prompt = str(data.get("prompt", prev.get("prompt", "")) or "").strip()[:2000]
    message = str(data.get("message", prev.get("message", "")) or "").strip()[:500]
    notify_recovery = bool(data["notify_recovery"]) if "notify_recovery" in data else bool(prev.get("notify_recovery", True))

    if action in ("ask", "both") and not prompt:
        prompt = "Automation \"{name}\" triggered: {event}. Investigate read-only and summarize what matters."

    t: dict[str, Any] = {
        "id": prev.get("id") or ("tr_" + secrets.token_hex(5)),
        "name": name,
        "kind": kind,
        "enabled": enabled,
        "interval": interval,
        "cooldown": cooldown,
        "max_per_day": max_per_day,
        "action": action,
        "prompt": prompt,
        "message": message,
        "notify_recovery": notify_recovery,
        "created": prev.get("created") or int(time.time()),
        "last_checked": prev.get("last_checked"),
        "last_fired": prev.get("last_fired"),
        "last_event": prev.get("last_event") or "",
        "last_error": prev.get("last_error") or "",
        "state": prev.get("state") or "idle",  # idle | ok | triggered | error
        "fired_day": prev.get("fired_day") or "",
        "fired_today": int(prev.get("fired_today") or 0),
        "history": list(prev.get("history") or [])[-KEEP_HISTORY:],
    }

    if kind == "folder":
        raw_path = str(data.get("path", prev.get("path", ""))).strip()
        if not raw_path:
            raise ValueError("Folder trigger needs a folder path (for example ~/Downloads).")
        p = Path(os.path.expanduser(raw_path)).resolve()
        if not p.is_dir():
            raise ValueError(f"No folder at {p}.")
        t["path"] = str(p)
        t["pattern"] = str(data.get("pattern", prev.get("pattern", "*")) or "*").strip()[:120] or "*"
    elif kind == "http":
        url = str(data.get("url", prev.get("url", ""))).strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("HTTP trigger needs a valid http:// or https:// URL.")
        t["url"] = url
        t["expect_status"] = _clean_int(data.get("expect_status", prev.get("expect_status", 200)), 200, 100, 599)
        t["contains"] = str(data.get("contains", prev.get("contains", "")) or "").strip()[:300]
        t["timeout"] = _clean_int(data.get("timeout", prev.get("timeout", 10)), 10, 2, 60)
        t["tls_days"] = _clean_int(data.get("tls_days", prev.get("tls_days", 0)), 0, 0, 365)
    elif kind == "docker":
        t["container"] = str(data.get("container", prev.get("container", "")) or "").strip()[:120]
    elif kind == "command":
        cmd = str(data.get("command", prev.get("command", ""))).strip()
        if not cmd:
            raise ValueError("Command trigger needs a command to run.")
        on = str(data.get("on", prev.get("on", "fail"))).strip().lower()
        if on not in CMD_MODES:
            raise ValueError(f"Command mode must be one of: {', '.join(CMD_MODES)}.")
        match = str(data.get("match", prev.get("match", "")) or "").strip()[:300]
        if on == "match":
            if not match:
                raise ValueError("Mode 'match' requires a regular expression pattern.")
            try:
                re.compile(match)
            except re.error as e:
                raise ValueError(f"Invalid regex pattern: {e}") from None
        t["command"] = cmd
        t["on"] = on
        t["match"] = match
    return t


def _check_tls_days(host: str, port: int, timeout: float = 8.0) -> int | None:
    """Days left until TLS certificate expires, or None if unreadable."""
    try:
        ctx = _tls()
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                cert = ssock.getpeercert()
        not_after = cert.get("notAfter") if cert else None
        if not not_after:
            return None
        exp = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        return int((exp - datetime.now(timezone.utc)).total_seconds() // 86400)
    except Exception:
        return None


def _probe_http_sync(t: dict[str, Any]) -> tuple[bool, str]:
    """Return (problem_found, summary)."""
    url = t["url"]
    req = urllib.request.Request(url, headers={"User-Agent": "Alfred-Trigger/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=t["timeout"], context=_tls()) as resp:  # noqa: S310
            status = resp.status
            body = resp.read(200_000).decode("utf-8", "replace") if t.get("contains") else ""
    except urllib.error.HTTPError as e:
        return True, f"HTTP {e.code} from {url} (expected {t['expect_status']})"
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        return True, f"Unreachable ({getattr(e, 'reason', e)})"

    if status != t["expect_status"]:
        return True, f"HTTP {status} from {url} (expected {t['expect_status']})"
    if t.get("contains") and t["contains"] not in body:
        return True, f"Response from {url} did not contain '{t['contains']}'"

    parsed = urlparse(url)
    if parsed.scheme == "https" and t.get("tls_days", 0) > 0:
        days = _check_tls_days(parsed.hostname or "", parsed.port or 443, timeout=float(t["timeout"]))
        if days is not None and days < t["tls_days"]:
            return True, f"TLS certificate for {parsed.hostname} expires in {days} day(s)"
    return False, f"HTTP {status} OK"


async def _probe_docker(t: dict[str, Any]) -> tuple[dict[str, str], str]:
    """Return ({container_name: issue_summary}, overview)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker", "ps", "-a", "--format", "{{json .}}",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), 15.0)
    except (OSError, asyncio.TimeoutError) as e:
        raise RuntimeError(f"Could not query docker: {e}") from None
    if proc.returncode != 0:
        raise RuntimeError(err.decode("utf-8", "replace").strip()[:200] or "docker ps failed")
    filt = (t.get("container") or "").lower()
    issues: dict[str, str] = {}
    checked = 0
    for line in out.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        cname = str(row.get("Names") or row.get("ID") or "").strip()
        if filt and filt not in cname.lower():
            continue
        checked += 1
        st = str(row.get("Status") or "")
        state = str(row.get("State") or "").lower()
        low = st.lower()
        if state in ("restarting", "dead") or "unhealthy" in low or "oomkilled" in low:
            issues[cname] = f"Container {cname}: {st}"
        elif state == "exited":
            m = re.search(r"exited\s*\((\d+)\)", low)
            if m and m.group(1) != "0":
                issues[cname] = f"Container {cname} exited with code {m.group(1)} ({st})"
    return issues, f"Checked {checked} container(s)"


async def _probe_command(t: dict[str, Any], workdir: Path) -> tuple[bool, str, str]:
    """Return (triggered, summary, output)."""
    argv = (["powershell", "-NoProfile", "-NonInteractive", "-Command", t["command"]]
            if sys.platform == "win32" else ["bash", "-lc", t["command"]])
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(workdir),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out_b, _ = await asyncio.wait_for(proc.communicate(), 30.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return True, "Command timed out after 30s", ""
    out = out_b.decode("utf-8", "replace").strip()[:4000]
    mode = t["on"]
    if mode == "fail":
        if proc.returncode != 0:
            return True, f"Exited with code {proc.returncode}" + (f": {out.splitlines()[-1][:160]}" if out else ""), out
        return False, "Exit 0 OK", out
    if mode == "output":
        if out:
            return True, f"Output: {out.splitlines()[0][:180]}", out
        return False, "No output", out
    if re.search(t["match"], out, re.M):
        return True, f"Matched /{t['match']}/", out
    return False, "No match", out


AlertFn = Callable[[str, str, str], Awaitable[None]]
RunRuleFn = Callable[[dict[str, Any]], Awaitable[None]]
BroadcastFn = Callable[[dict[str, Any]], Awaitable[None]]


class Triggers:
    """Background trigger evaluator and persistence store."""

    def __init__(self, home: Path, workdir: Path, alert: AlertFn, run_rule: RunRuleFn,
                 broadcast: BroadcastFn, allowed: Callable[[], bool] = lambda: True,
                 over_cap: Callable[[], bool] = lambda: False):
        self.home = home
        self.workdir = workdir
        self.alert = alert
        self.run_rule = run_rule
        self.broadcast = broadcast
        self.allowed = allowed
        self.over_cap = over_cap
        self.file = home / "triggers.json"
        self.items: dict[str, dict[str, Any]] = {}
        # Ephemeral runtime baselines (folder file snapshots, edge states)
        self._folder_seen: dict[str, dict[str, tuple[int, int]]] = {}
        self._active_bad: dict[str, set[str]] = {}
        self._next_at: dict[str, float] = {}
        self._load()

    def _load(self) -> None:
        if not self.file.exists():
            return
        try:
            raw = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for row in (raw.get("items") if isinstance(raw, dict) else []) or []:
            if not isinstance(row, dict):
                continue
            try:
                t = validate_trigger(row, existing=row)
                self.items[t["id"]] = t
            except ValueError:
                continue

    def _save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"items": list(self.items.values())}, indent=2, ensure_ascii=False))
        tmp.replace(self.file)

    async def _changed(self) -> None:
        self._save()
        await self.broadcast({"type": "triggers_changed"})

    # ---- CRUD ----
    def public(self) -> dict[str, Any]:
        rows = sorted(self.items.values(), key=lambda x: (-int(x["enabled"]), x["name"].lower()))
        return {"items": rows, "presets": PRESETS, "file": str(self.file)}

    async def add(self, data: dict[str, Any]) -> dict[str, Any]:
        t = validate_trigger(data)
        self.items[t["id"]] = t
        self._init_baseline(t)
        self._next_at[t["id"]] = time.monotonic() + t["interval"]
        await self._changed()
        return t

    async def update(self, tid: str, data: dict[str, Any]) -> dict[str, Any]:
        if tid not in self.items:
            raise KeyError(tid)
        prev = self.items[tid]
        t = validate_trigger(data, existing=prev)
        self.items[tid] = t
        if t["kind"] == "folder" and (t.get("path") != prev.get("path") or t.get("pattern") != prev.get("pattern")):
            self._folder_seen.pop(tid, None)
            self._init_baseline(t)
        self._next_at[tid] = time.monotonic() + t["interval"]
        await self._changed()
        return t

    async def toggle(self, tid: str, enabled: bool) -> dict[str, Any]:
        if tid not in self.items:
            raise KeyError(tid)
        t = self.items[tid]
        t["enabled"] = bool(enabled)
        if enabled:
            self._init_baseline(t)
            self._next_at[tid] = time.monotonic() + 2.0
        await self._changed()
        return t

    async def delete(self, tid: str) -> None:
        if tid not in self.items:
            raise KeyError(tid)
        self.items.pop(tid, None)
        self._folder_seen.pop(tid, None)
        self._active_bad.pop(tid, None)
        self._next_at.pop(tid, None)
        await self._changed()

    def _scan_folder(self, t: dict[str, Any]) -> dict[str, tuple[int, int]]:
        folder = Path(t["path"])
        pat = t.get("pattern") or "*"
        snap: dict[str, tuple[int, int]] = {}
        if not folder.is_dir():
            return snap
        for entry in folder.iterdir():
            if not entry.is_file() or entry.name.startswith("."):
                continue
            if not fnmatch.fnmatch(entry.name, pat):
                continue
            try:
                st = entry.stat()
                snap[str(entry)] = (st.st_size, int(st.st_mtime_ns))
            except OSError:
                continue
        return snap

    def _init_baseline(self, t: dict[str, Any]) -> None:
        if t["kind"] == "folder":
            self._folder_seen[t["id"]] = self._scan_folder(t)

    # ---- evaluation & firing ----
    def _can_fire(self, t: dict[str, Any], force: bool = False) -> tuple[bool, str]:
        if force:
            return True, ""
        now = time.time()
        today = time.strftime("%Y-%m-%d")
        if t.get("fired_day") != today:
            t["fired_day"], t["fired_today"] = today, 0
        if t["fired_today"] >= t["max_per_day"]:
            return False, f"daily limit ({t['max_per_day']}) reached"
        if t.get("last_fired") and (now - float(t["last_fired"])) < t["cooldown"]:
            return False, "in cooldown"
        return True, ""

    async def _fire(self, t: dict[str, Any], event_text: str, ctx: dict[str, Any], force: bool = False) -> bool:
        ok, _ = self._can_fire(t, force=force)
        if not ok:
            return False
        now = time.time()
        today = time.strftime("%Y-%m-%d")
        if t.get("fired_day") != today:
            t["fired_day"], t["fired_today"] = today, 0
        t["fired_today"] += 1
        t["last_fired"] = int(now)
        t["last_event"] = event_text[:300]
        t["state"] = "triggered"
        t["history"] = (t.get("history") or [])[-(KEEP_HISTORY - 1):] + [{"at": int(now), "event": event_text[:300]}]
        full_ctx = {"name": t["name"], "event": event_text, "file": "", "url": t.get("url", ""),
                    "container": t.get("container", ""), "output": "", **ctx}

        if t["action"] in ("alert", "both"):
            msg = _render(t["message"], full_ctx) if t.get("message") else f"{t['name']}: {event_text}"
            await self.alert("warn", msg, "trigger")
        if t["action"] in ("ask", "both") and not self.over_cap():
            prompt = _render(t["prompt"], full_ctx)
            await self.run_rule({"name": t["name"], "at": time.strftime("%H:%M"), "prompt": prompt, "kind": "trigger"})
        return True

    async def check_one(self, tid: str, force: bool = False) -> dict[str, Any]:
        """Evaluate one trigger now and fire if its condition transitioned (or matched)."""
        if tid not in self.items:
            raise KeyError(tid)
        t = self.items[tid]
        t["last_checked"] = int(time.time())
        t["last_error"] = ""
        fired = False
        summary = "OK"

        try:
            kind = t["kind"]
            if kind == "folder":
                if tid not in self._folder_seen:
                    self._folder_seen[tid] = self._scan_folder(t)
                    t["state"] = "ok"
                    summary = f"Baseline recorded ({len(self._folder_seen[tid])} files)"
                else:
                    prev = self._folder_seen[tid]
                    curr = self._scan_folder(t)
                    new_files = [p for p in curr if p not in prev]
                    self._folder_seen[tid] = curr
                    if new_files:
                        new_files.sort()
                        first = Path(new_files[0])
                        extra = f" (+{len(new_files) - 1} more)" if len(new_files) > 1 else ""
                        ev = f"New file {first.name} in {first.parent}{extra}"
                        fired = await self._fire(t, ev, {"file": str(first), "name": first.name}, force=force)
                        summary = ev
                    else:
                        t["state"] = "ok"
                        summary = f"No new files ({len(curr)} matching)"

            elif kind == "http":
                bad, msg = await asyncio.to_thread(_probe_http_sync, t)
                was_bad = "http" in self._active_bad.get(tid, set())
                summary = msg
                if bad:
                    self._active_bad[tid] = {"http"}
                    if not was_bad or force:
                        fired = await self._fire(t, msg, {"url": t["url"]}, force=force)
                    else:
                        t["state"] = "triggered"
                else:
                    if was_bad:
                        self._active_bad[tid] = set()
                        if t.get("notify_recovery"):
                            await self.alert("ok", f"Recovered: {t['name']} ({t['url']} is healthy again).", "trigger")
                    t["state"] = "ok"

            elif kind == "docker":
                issues, overview = await _probe_docker(t)
                prev_bad = self._active_bad.get(tid, set())
                curr_bad = set(issues.keys())
                new_bad = curr_bad - prev_bad
                resolved = prev_bad - curr_bad
                self._active_bad[tid] = curr_bad
                if new_bad or (force and curr_bad):
                    pick = sorted(new_bad or curr_bad)
                    ev = "; ".join(issues[c] for c in pick[:4])
                    fired = await self._fire(t, ev, {"container": pick[0]}, force=force)
                    summary = ev
                else:
                    if resolved and t.get("notify_recovery"):
                        await self.alert("ok", f"Recovered: Docker container(s) {', '.join(sorted(resolved))} healthy.", "trigger")
                    t["state"] = "triggered" if curr_bad else "ok"
                    summary = overview if not curr_bad else "; ".join(issues.values())

            elif kind == "command":
                bad, msg, out = await _probe_command(t, self.workdir)
                was_bad = "cmd" in self._active_bad.get(tid, set())
                summary = msg
                if bad:
                    self._active_bad[tid] = {"cmd"}
                    if not was_bad or force:
                        fired = await self._fire(t, msg, {"output": out}, force=force)
                    else:
                        t["state"] = "triggered"
                else:
                    if was_bad:
                        self._active_bad[tid] = set()
                        if t.get("notify_recovery"):
                            await self.alert("ok", f"Recovered: {t['name']} is back to normal.", "trigger")
                    t["state"] = "ok"

        except Exception as exc:
            t["state"] = "error"
            t["last_error"] = str(exc)[:300]
            summary = t["last_error"]

        await self._changed()
        return {"trigger": t, "fired": fired, "summary": summary}

    async def loop(self) -> None:
        """Poll due triggers gently every few seconds."""
        for t in self.items.values():
            if t.get("enabled"):
                self._init_baseline(t)
                self._next_at[t["id"]] = time.monotonic() + min(t["interval"], 15)
        while True:
            try:
                if self.allowed():
                    now = time.monotonic()
                    for tid, t in list(self.items.items()):
                        if not t.get("enabled"):
                            continue
                        due = self._next_at.get(tid, 0.0)
                        if now >= due:
                            self._next_at[tid] = now + t["interval"]
                            await self.check_one(tid)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[alfred triggers] {exc!r}", flush=True)
            await asyncio.sleep(5)
