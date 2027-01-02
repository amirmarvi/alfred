"""Alfred on Codex (OpenAI's coding agent, signed in with ChatGPT) instead of Claude.

Codex runs as `codex app-server`: JSON-RPC, one JSON object per line on stdin/stdout. Alfred keeps one
running per conversation and translates what it says into the same events the screens get from Claude:
text as it's written, steps and their results, progress, retries. The gate stays Alfred's own: Codex runs
with approval policy "untrusted", so it asks before anything not plainly safe, and Alfred answers each ask
with Butler._can_use_tool (read-only goes, the rest runs or waits for the phone per the access setting).
Alfred's own tools (send_to_phone, reminders, other Alfreds) are given to Codex as dynamic tools.

Accounts (accounts.py): "codex" is this computer's own Codex login (~/.codex); Alfred-made sign-ins live in
~/.config/alfredo/accounts/<id>/ (CODEX_HOME), added with ChatGPT's device-code sign-in (CodexLogin):
the screen shows a link and a one-time code, nothing is pasted back.

Codex is found at ALFREDO_CODEX, on PATH, in the VS Code / Cursor extension, or in the Codex app.

GapCode (GapGPT's build of Codex, `gapcode`) speaks the same protocol, so the same engine runs it: GapServer. Its account is
"gapcode", this computer's own sign-in (~/.gapcode). GapGPT serves GPT and Claude models on a GapCode key only to the coding
tools it names, and answers 403 to others. Alfred says who he is and keeps to the models it does serve him (gap_serves).
"""
from __future__ import annotations

import asyncio
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

from claude_agent_sdk import PermissionResultAllow

CLIENT = {"name": "alfred", "title": "Alfred", "version": "1.0"}
TOOL_PREFIX = "mcp__alfred__"  # Alfred's tools keep the names the gate and the margin notes know
WINDOW = {300: ("five_hour", "5-hour"), 10080: ("seven_day", "Weekly")}


def launch(*cmd: str) -> list[str]:
    """The same command, started without holding Alfred up. Starting a program waits until the system has let it run, and a virus
    scanner may read all of its 300 MB first: seconds in which nothing else in the core moves. So a tiny shell starts, at once, and
    becomes the program (same process, same pipes); the wait is its own."""
    return list(cmd) if sys.platform == "win32" else ["/bin/sh", "-c", 'exec "$@"', "sh", *cmd]


def _version(path: str) -> tuple:
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ()
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
    return tuple(map(int, m.groups())) if m else ()


_found: dict[str, str | None] = {}


def find_codex(fresh: bool = False) -> str | None:
    """The newest Codex on this computer, or None."""
    if os.environ.get("ALFREDO_CODEX"):
        return os.environ["ALFREDO_CODEX"]
    if "path" in _found and not fresh and (_found["path"] is None or os.access(_found["path"], os.X_OK)):
        return _found["path"]
    home = os.path.expanduser("~")
    places = [os.path.join(d, "codex") for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    places += [f"{home}/.local/bin/codex", "/opt/homebrew/bin/codex", "/usr/local/bin/codex", f"{home}/.npm-global/bin/codex",
               "/Applications/Codex.app/Contents/Resources/codex", f"{home}/Applications/Codex.app/Contents/Resources/codex"]
    for ext in (".vscode", ".vscode-server", ".cursor", ".windsurf"):
        places += glob.glob(f"{home}/{ext}/extensions/openai.chatgpt-*/bin/*/codex")
    real = [r for r in dict.fromkeys(map(os.path.realpath, places)) if os.path.isfile(r) and os.access(r, os.X_OK)]
    if len(real) > 1:  # asking one takes many seconds where a virus scanner reads the whole program first
        known = _versions(real)
        real = sorted((r for r in real if known[r]), key=lambda r: known[r], reverse=True)
    _found["path"] = real[0] if real else None
    return _found["path"]


def _versions(paths: list[str]) -> dict[str, tuple]:
    """Each program's version, remembered on disk for as long as the file stays the same."""
    keep = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "alfredo" / "codex-versions.json"
    try:
        old = json.loads(keep.read_text())
        old = old if isinstance(old, dict) else {}
    except (OSError, ValueError):
        old = {}
    new, out = {}, {}
    for p in paths:
        st = os.stat(p)
        key = f"{p}|{st.st_size}|{st.st_mtime_ns}"
        out[p] = tuple(old[key]) if isinstance(old.get(key), list) and old[key] else _version(p)
        if out[p]:
            new[key] = list(out[p])
    if new != old:
        try:
            keep.parent.mkdir(parents=True, exist_ok=True)
            tmp = keep.with_suffix(".tmp")
            tmp.write_text(json.dumps(new))
            tmp.replace(keep)
        except OSError:
            pass  # asked again next time
    return out


def find_gapcode() -> str | None:
    """GapCode on this computer, or None."""
    if "ALFREDO_GAPCODE" in os.environ:  # set (even empty, as the tests do): that one only
        return os.environ["ALFREDO_GAPCODE"] or None
    return shutil.which("gapcode") or shutil.which(str(gapcode_home() / "bin" / "gapcode"))


def gapcode_home() -> Path:
    return Path(os.environ.get("GAPCODE_HOME") or Path.home() / ".gapcode")


def gap_serves(model: str) -> bool:
    """Whether a GapCode key gives this model to Alfred (GPT and Claude are kept for GapGPT's list of coding tools)."""
    return not model.lower().startswith(("gpt-", "claude-"))


def default_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def iso(ts: int | float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None


def meters(snapshot: dict | None) -> list[dict]:
    """Codex rate-limit windows as Alfred's usage meters (same shape usage.py gives for Claude)."""
    out = []
    for w in ((snapshot or {}).get("primary"), (snapshot or {}).get("secondary")):
        if not isinstance(w, dict) or w.get("usedPercent") is None:
            continue
        mins = w.get("windowDurationMins") or 0
        key, lab = WINDOW.get(mins, (f"w{mins}", f"{round(mins / 60)}-hour" if mins and mins < 1440 else f"{round(mins / 1440)}-day"))
        out.append({"key": key, "label": lab, "pct": float(w["usedPercent"]), "resets_at": iso(w.get("resetsAt"))})
    return out


def limit_info(snapshot: dict) -> SimpleNamespace | None:
    """The tightest Codex window, in the shape Accounts.note_limit takes (like Claude's rate-limit event)."""
    ms = [m for m in meters(snapshot)]
    if not ms:
        return None
    worst = max(ms, key=lambda m: m["pct"])
    raw = next((w for w in (snapshot.get("primary"), snapshot.get("secondary"))
                if isinstance(w, dict) and float(w.get("usedPercent") or 0) == worst["pct"]), {})
    status = ("rejected" if snapshot.get("rateLimitReachedType") or worst["pct"] >= 100 else
              "allowed_warning" if worst["pct"] >= 80 else "allowed")
    return SimpleNamespace(status=status, rate_limit_type=worst["key"], utilization=worst["pct"] / 100,
                           resets_at=raw.get("resetsAt"))


def unwrap(command: str) -> str:
    """`/bin/bash -lc 'ls -la'` -> `ls -la`, so the gate sees the real command."""
    try:
        parts = shlex.split(command)
    except ValueError:
        return command
    if len(parts) == 3 and os.path.basename(parts[0]) in ("bash", "sh", "zsh") and parts[1] in ("-lc", "-c"):
        return parts[2]
    return command


class AppServerError(RuntimeError):
    pass


class AppServer:
    """One `codex app-server` process and its JSON-RPC line protocol."""

    NAME = "Codex"  # who's talking, in error messages (antigravity.AcpServer reuses this class)
    MISSING = "Codex isn't installed on this computer. Install it (npm i -g @openai/codex), then try again."
    MODEL = ""      # the model when none is chosen ("" = the program's own)

    @staticmethod
    def find() -> str | None:
        return find_codex()

    def __init__(self, env: dict[str, str] | None = None,
                 on_notify: Callable[[str, dict], Awaitable[None]] | None = None,
                 on_request: Callable[[str, dict], Awaitable[Any]] | None = None):
        self.env = env or {}
        self.on_notify = on_notify
        self.on_request = on_request
        self.proc: asyncio.subprocess.Process | None = None
        self._id = 0
        self._waiting: dict[int, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()
        self._reader: asyncio.Task | None = None
        self._stderr: list[str] = []
        self.closed = asyncio.Event()

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None and not self.closed.is_set()

    async def start(self) -> dict:
        exe = self.find()
        if not exe:
            raise AppServerError(self.MISSING)
        env = {k: v for k, v in os.environ.items() if k not in ("CODEX_HOME", "OPENAI_API_KEY")}
        env.update(self.env)
        cmd = [exe, "app-server"] if not exe.endswith(".py") else [sys.executable, exe, "app-server"]
        self.proc = await asyncio.create_subprocess_exec(
            *launch(*cmd), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=env, limit=64 * 1024 * 1024, start_new_session=True)
        self._reader = asyncio.create_task(self._read())
        self._keep(self._drain_stderr())
        info = await self.request("initialize", {"clientInfo": CLIENT, "capabilities": {"experimentalApi": True}}, timeout=60)
        await self._send({"method": "initialized"})
        return info

    def _keep(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _send(self, obj: dict) -> None:
        if not self.alive:
            raise AppServerError(f"{self.NAME} stopped. " + self.why())
        self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())
        await self.proc.stdin.drain()

    async def request(self, method: str, params: Any = None, timeout: float | None = 120) -> Any:
        self._id += 1
        rid = self._id
        fut = asyncio.get_running_loop().create_future()
        self._waiting[rid] = fut
        try:
            await self._send({"id": rid, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout) if timeout else await fut
        finally:
            self._waiting.pop(rid, None)

    def why(self) -> str:
        tail = [ln for ln in self._stderr[-5:] if ln.strip()]
        return tail[-1][:300] if tail else ""

    async def _drain_stderr(self) -> None:
        while self.proc and (line := await self.proc.stderr.readline()):
            self._stderr.append(line.decode(errors="replace").rstrip())
            del self._stderr[:-50]

    async def _read(self) -> None:
        try:
            while line := await self.proc.stdout.readline():
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "method" not in msg:  # a reply to one of ours
                    fut = self._waiting.get(msg.get("id"))
                    if fut and not fut.done():
                        if "error" in msg:
                            fut.set_exception(AppServerError((msg["error"] or {}).get("message") or f"{self.NAME} refused"))
                        else:
                            fut.set_result(msg.get("result"))
                elif "id" in msg:  # Codex asks us something (approval, tool call): answer without blocking the reader
                    self._keep(self._answer(msg))
                elif self.on_notify:
                    try:
                        await self.on_notify(msg["method"], msg.get("params") or {})
                    except Exception as e:  # one bad event must never stop the conversation
                        print(f"[alfred {self.NAME.lower()}] {msg['method']}: {e!r}", file=sys.stderr, flush=True)
        finally:
            self.closed.set()
            for fut in self._waiting.values():
                if not fut.done():
                    fut.set_exception(AppServerError(f"{self.NAME} stopped. " + self.why()))

    async def _answer(self, msg: dict) -> None:
        try:
            result = await self.on_request(msg["method"], msg.get("params") or {}) if self.on_request else None
            reply = {"id": msg["id"], "result": result} if result is not None else \
                {"id": msg["id"], "error": {"code": -32601, "message": f"Alfred doesn't handle {msg['method']}"}}
        except Exception as e:
            reply = {"id": msg["id"], "error": {"code": -32603, "message": str(e)[:300]}}
        try:
            await self._send(reply)
        except AppServerError:
            pass

    async def close(self) -> None:
        if self.proc and self.proc.returncode is None:
            try:
                self.proc.stdin.close()
                await asyncio.wait_for(self.proc.wait(), 3)
            except (asyncio.TimeoutError, OSError, ValueError):
                try:
                    self.proc.terminate()
                    await asyncio.wait_for(self.proc.wait(), 3)
                except (asyncio.TimeoutError, ProcessLookupError):
                    self.proc.kill()
        if self._reader:
            self._reader.cancel()
        for t in list(self._tasks):
            t.cancel()
        self.closed.set()


class GapServer(AppServer):
    """`gapcode app-server`: the same protocol, GapGPT's models."""

    NAME = "GapCode"
    MISSING = "GapCode isn't installed on this computer any more."
    MODEL = "deepseek-v4.1-flash"  # GapCode's own default is a GPT model, which its key doesn't give Alfred

    @staticmethod
    def find() -> str | None:
        return find_gapcode()


def server_of(kind: str) -> type[AppServer]:
    """The program that runs an account of this kind."""
    return GapServer if kind == "gapcode-default" else AppServer


async def probe(env: dict[str, str], server: type[AppServer] = AppServer) -> dict:
    """Who a Codex sign-in is and how much of its limits is used: {"email", "plan", "meters", "signed_in"}."""
    srv = server(env)
    try:
        await srv.start()
        acc = await srv.request("account/read", {"refreshToken": False}, timeout=30) or {}
        a = acc.get("account") or {}
        out = {"email": a.get("email") or "", "plan": a.get("planType") or "", "signed_in": bool(a), "meters": []}
        if a:
            lim = await srv.request("account/rateLimits/read", None, timeout=30) or {}
            out["meters"] = meters(lim.get("rateLimits"))
        return out
    finally:
        await srv.close()


class CodexEngine:
    """Alfred's conversation on Codex. Butler calls connect, turn, interrupt, compact and close."""

    def __init__(self, butler, env: dict[str, str], thread_id: str | None, instructions: str,
                 model: str = "", effort: str = "", server: type[AppServer] = AppServer):
        self.butler = butler
        self.server = server
        self.env = env
        self.model, self.effort = model, effort  # Model and effort for this account ("" = Codex's own)
        self.thread_id = thread_id
        self.instructions = instructions
        self.srv: AppServer | None = None
        self.turn_id: str | None = None
        self._done: asyncio.Future | None = None
        self._final = ""
        self._error = ""
        self._items: dict[str, dict] = {}
        self._usage = {"input_tokens": 0, "output_tokens": 0}
        self.tools = {t.name: t for t in getattr(butler, "tool_list", [])}

    def _thread_params(self) -> dict:
        return {"cwd": str(self.butler.workdir), "approvalPolicy": "untrusted", "sandbox": "danger-full-access",
                "developerInstructions": self.instructions,
                **({"model": self.model} if self.model else {})}

    async def connect(self) -> None:
        self.srv = self.server(self.env, self._notify, self._request)
        await self.srv.start()
        tools = [{"type": "function", "name": t.name, "description": t.description, "inputSchema": t.input_schema}
                 for t in self.tools.values()]
        res = None
        if self.thread_id:
            try:
                res = await self.srv.request("thread/resume", {"threadId": self.thread_id, "excludeTurns": True,
                                                               **self._thread_params()})
            except AppServerError:  # gone (another account's Codex, or deleted): start afresh
                res = None
        if res is None:
            res = await self.srv.request("thread/start", {**self._thread_params(), "dynamicTools": tools,
                                                          "serviceName": "alfred"})
        self.thread_id = res["thread"]["id"]

    async def ensure(self) -> None:
        if not self.srv or not self.srv.alive:
            if self.srv:
                await self.srv.close()
            await self.connect()

    async def close(self) -> None:
        if self.srv:
            await self.srv.close()
        if self._done and not self._done.done():
            self._done.set_result(None)

    async def turn(self, prompt: str, files: list | None = None) -> str:
        """Run one turn to the end; returns the final words. Attached images go in as `localImage` inputs."""
        await self.ensure()
        self._final, self._error, self._items = "", "", {}
        self._usage = {"input_tokens": 0, "output_tokens": 0}
        self._done = asyncio.get_running_loop().create_future()
        items = [{"type": "text", "text": prompt}] + [{"type": "localImage", "path": str(a.path)} for a in files or [] if a.image]
        res = await self.srv.request("turn/start", {"threadId": self.thread_id, "input": items,
                                                    **({"model": self.model} if self.model else {}),
                                                    **({"effort": self.effort} if self.effort else {})})
        self.turn_id = (res or {}).get("turn", {}).get("id")
        closed = asyncio.create_task(self.srv.closed.wait())
        try:
            await asyncio.wait({self._done, closed}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            closed.cancel()
            self.turn_id = None
        self.butler.records.add_usage(0.0, self._usage)
        if not self._done.done():
            raise AppServerError(f"{self.server.NAME} stopped in the middle of the answer. " + self.srv.why())
        if self._error:
            await self.butler._emit({"type": "error", "message": self._error})
        return self._final

    async def interrupt(self) -> None:
        if self.srv and self.srv.alive and self.turn_id:
            try:
                await self.srv.request("turn/interrupt", {"threadId": self.thread_id, "turnId": self.turn_id}, timeout=15)
            except (AppServerError, asyncio.TimeoutError):
                pass

    async def compact(self) -> None:
        await self.ensure()
        await self.srv.request("thread/compact/start", {"threadId": self.thread_id}, timeout=300)

    # ---- what Codex says ----
    async def _notify(self, method: str, p: dict) -> None:
        b = self.butler
        if p.get("threadId") not in (None, self.thread_id):
            return
        if method == "item/agentMessage/delta":
            b._heard = time.monotonic()
            if b.progress and b.progress["phase"] != "writing":
                await b._progress("writing", "Writing")
            await b.broadcast({"type": "delta", "text": p.get("delta", "")})
        elif method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta", "item/commandExecution/outputDelta"):
            b._heard = time.monotonic()
        elif method == "item/started":
            await self._started(p.get("item") or {})
        elif method == "item/completed":
            await self._completed(p.get("item") or {})
        elif method == "thread/tokenUsage/updated":
            last = (p.get("tokenUsage") or {}).get("last") or {}
            self._usage["input_tokens"] += int(last.get("inputTokens") or 0)
            self._usage["output_tokens"] += int(last.get("outputTokens") or 0)
        elif method == "account/rateLimits/updated":
            await b._on_codex_limit(p.get("rateLimits") or {})
        elif method == "error":
            err = p.get("error") or {}
            msg = err.get("message") or f"{self.server.NAME} had a problem"
            if p.get("willRetry"):
                await b._progress("retrying", f"{self.server.NAME} had a problem ({msg[:80]}). Trying again")
            else:
                self._error = msg
        elif method == "thread/compacted":
            await b._progress("thinking", "Tidying up a long conversation")
        elif method == "turn/completed":
            turn = p.get("turn") or {}
            if turn.get("status") == "failed" and not self._error:
                self._error = ((turn.get("error") or {}).get("message")) or f"{self.server.NAME} couldn't finish that."
            if self._done and not self._done.done():
                self._done.set_result(turn.get("status"))

    def _describe(self, item: dict) -> tuple[str, str] | None:
        from .brain import describe_tool
        kind = item.get("type")
        if kind == "commandExecution":
            return describe_tool("Bash", {"command": unwrap(item.get("command", ""))})
        if kind == "fileChange":
            paths = [c.get("path", "") for c in item.get("changes") or []]
            return "Edited", ", ".join(paths)[:400]
        if kind == "dynamicToolCall":
            return describe_tool(TOOL_PREFIX + item.get("tool", ""), item.get("arguments") or {}, self.butler.mcp)
        if kind == "mcpToolCall":
            return "Used", f"{item.get('server')}: {item.get('tool')}"
        if kind == "webSearch":
            return "Searched the web for", str(item.get("query") or "")[:400]
        if kind == "imageView":
            return "Looked at", str(item.get("path") or "")
        return None

    async def _started(self, item: dict) -> None:
        b, kind = self.butler, item.get("type")
        self._items[item.get("id", "")] = item
        if kind == "reasoning":
            await b._progress("thinking", "Thinking")
        elif kind == "agentMessage":
            await b._progress("writing", "Writing")
        elif kind == "contextCompaction":
            await b._progress("thinking", "Tidying up a long conversation")
        elif (d := self._describe(item)) and kind != "webSearch":
            await b._emit({"type": "tool", "id": item["id"], "verb": d[0], "summary": d[1]})
            await b._progress("running", f"{d[0]}: {d[1]}"[:140])
        elif kind == "webSearch":
            await b._progress("running", "Searching the web")

    async def _completed(self, item: dict) -> None:
        b, kind = self.butler, item.get("type")
        if kind == "agentMessage":
            text = item.get("text") or ""
            if text.strip():
                await b._emit({"type": "text", "text": text})
                self._final = text
            return
        if kind == "webSearch":  # its query is only known once it's done
            d = self._describe(item)
            await b._emit({"type": "tool", "id": item["id"], "verb": d[0], "summary": d[1]})
            await b._emit({"type": "tool_result", "id": item["id"], "ok": True, "output": ""})
            return
        if self._describe(item) is None:
            return
        ok, out = True, ""
        if kind == "commandExecution":
            out = item.get("aggregatedOutput") or ""
            ok = item.get("status") == "completed" and item.get("exitCode") in (0, None)
            if item.get("status") == "declined":
                out = out or "Not run."
        elif kind == "fileChange":
            ok = item.get("status") == "completed"
            out = "\n".join(f"{c.get('kind', {}).get('type', 'update') if isinstance(c.get('kind'), dict) else c.get('kind', '')} "
                            f"{c.get('path', '')}" for c in item.get("changes") or [])
        elif kind == "dynamicToolCall":
            ok = bool(item.get("success"))
            out = "\n".join(c.get("text", "") for c in item.get("contentItems") or [] if isinstance(c, dict))
        elif kind == "mcpToolCall":
            ok = not item.get("error")
            out = json.dumps(item.get("result") or item.get("error") or "", ensure_ascii=False)
        await b._emit({"type": "tool_result", "id": item["id"], "ok": ok, "output": str(out)[-4000:]})
        await b._progress("thinking", "Reading the result")

    # ---- what Codex asks ----
    async def _request(self, method: str, p: dict) -> Any:
        b = self.butler
        if method == "item/tool/call":
            return await self._call_tool(p.get("tool", ""), p.get("arguments") or {})
        if method in ("item/commandExecution/requestApproval", "execCommandApproval"):
            cmd = p.get("command")
            cmd = unwrap(" ".join(cmd) if isinstance(cmd, list) else str(cmd or ""))
            data = {"command": cmd, **({"description": p["reason"]} if p.get("reason") else {})}
            allowed = await self._gate("Bash", data)
            if method == "execCommandApproval":
                return {"decision": "approved" if allowed else "denied"}
            return {"decision": "accept" if allowed else "decline"}
        if method in ("item/fileChange/requestApproval", "applyPatchApproval"):
            changes = (self._items.get(p.get("itemId", "")) or {}).get("changes") or []
            if method == "applyPatchApproval":
                changes = [{"path": k, "diff": json.dumps(v)} for k, v in (p.get("fileChanges") or {}).items()]
            allowed = bool(changes)
            for c in changes or [{}]:
                kind = c.get("kind", {}).get("type") if isinstance(c.get("kind"), dict) else c.get("kind")
                name = "Write" if kind == "add" else "Edit"
                data = {"file_path": c.get("path", ""), "new_string" if name == "Edit" else "content": c.get("diff", "")}
                if not await self._gate(name, data):
                    allowed = False
                    break
            if method == "applyPatchApproval":
                return {"decision": "approved" if allowed else "denied"}
            return {"decision": "accept" if allowed else "decline"}
        if method == "mcpServer/elicitation/request":
            return {"action": "decline"}
        return None  # anything else: Codex is told Alfred doesn't do that

    async def _gate(self, name: str, data: dict) -> bool:
        res = await self.butler._can_use_tool(name, data, None)
        return isinstance(res, PermissionResultAllow)

    async def _call_tool(self, name: str, args: dict) -> dict:
        t = self.tools.get(name)
        if not t:
            return {"success": False, "contentItems": [{"type": "inputText", "text": f"No tool called {name}."}]}
        res = await self.butler._can_use_tool(TOOL_PREFIX + name, args, None)
        if not isinstance(res, PermissionResultAllow):
            return {"success": False, "contentItems": [{"type": "inputText", "text": getattr(res, "message", "") or "Not allowed."}]}
        try:
            out = await t.handler(args)
        except Exception as e:
            return {"success": False, "contentItems": [{"type": "inputText", "text": f"{name} failed: {e}"}]}
        items = []
        for c in (out or {}).get("content") or []:
            if c.get("type") == "text":
                items.append({"type": "inputText", "text": c.get("text", "")})
            elif c.get("type") == "image" and c.get("data"):
                items.append({"type": "inputImage", "imageUrl": f"data:{c.get('mimeType', 'image/png')};base64,{c['data']}"})
        return {"success": not (out or {}).get("is_error"), "contentItems": items or [{"type": "inputText", "text": "Done."}]}


class CodexLogin:
    """Adding a Codex account: ChatGPT's device-code sign-in in a fresh CODEX_HOME.

    The screens get a link and a one-time code; the person signs in on any device and types the code there.
    Codex stores the sign-in in that folder itself. Same status shape as login.Login, plus "code".
    """

    TIMEOUT = 900

    def __init__(self, accounts):
        self.accounts = accounts
        self.srv: AppServer | None = None
        self.task: asyncio.Task | None = None
        self._reset()

    def _reset(self) -> None:
        self.name, self.state, self.error, self.url, self.code = "", "idle", "", "", ""
        self.folder: Path | None = None
        self.login_id = ""
        self.started = 0.0
        self.announced = False

    def status(self) -> dict:
        if self.state == "waiting" and time.time() - self.started > self.TIMEOUT:
            self.cancel()
            self.state, self.error = "failed", "The sign-in took too long. Start again."
        return {"state": self.state, "name": self.name, "engine": "codex", "error": self.error,
                "url": self.url if self.state == "waiting" else "", "code": self.code if self.state == "waiting" else ""}

    async def start(self, name: str) -> dict:
        name = self.accounts.check_name(name)
        if self.state == "waiting":
            self.cancel()
        self._reset()
        self.name, self.state, self.started = name, "waiting", time.time()
        self.folder = self.accounts.new_codex_dir(name)
        done = asyncio.get_running_loop().create_future()

        async def notify(method: str, p: dict) -> None:
            if method == "account/login/completed" and not done.done():
                done.set_result(p)

        self.srv = AppServer({"CODEX_HOME": str(self.folder)}, notify)
        try:
            await self.srv.start()
            res = await self.srv.request("account/login/start", {"type": "chatgptDeviceCode"}, timeout=60)
        except (AppServerError, asyncio.TimeoutError) as e:
            await self._fail(str(e) or "Codex didn't start the sign-in.")
            return self.status()
        self.url, self.code, self.login_id = res.get("verificationUrl", ""), res.get("userCode", ""), res.get("loginId", "")
        self.task = asyncio.create_task(self._wait(done))
        return self.status()

    async def _wait(self, done: asyncio.Future) -> None:
        try:
            closed = asyncio.create_task(self.srv.closed.wait())
            await asyncio.wait({done, closed}, timeout=self.TIMEOUT, return_when=asyncio.FIRST_COMPLETED)
            closed.cancel()
            if not done.done():
                return await self._fail("The sign-in took too long, or Codex stopped. Start again.")
            p = done.result()
            if not p.get("success"):
                return await self._fail(f"ChatGPT didn't finish the sign-in ({p.get('error') or 'no reason given'}).")
            acc = await self.srv.request("account/read", {"refreshToken": False}, timeout=30) or {}
            a = acc.get("account") or {}
            await self.srv.close()
            self.accounts.add_codex(self.name, self.folder, a.get("email") or "", a.get("planType") or "")
            self.folder, self.state = None, "done"
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self._fail(f"The sign-in didn't finish: {e}")

    async def _fail(self, why: str) -> None:
        self.state, self.error = "failed", why
        if self.srv:
            await self.srv.close()
        if self.folder:
            self.accounts.drop_dir(self.folder)
            self.folder = None

    def cancel(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()
        if self.srv:
            asyncio.ensure_future(self.srv.close())
        if self.folder:
            self.accounts.drop_dir(self.folder)
            self.folder = None
        if self.state == "waiting":
            self.state = "idle"
