"""Alfred on Antigravity (Google's `agy` CLI, signed in with a Google account) instead of Claude.

Antigravity runs as `agy acp`: the Agent Client Protocol, JSON-RPC 2.0, one JSON object per line on
stdin/stdout. Alfred keeps one running per conversation and translates its `session/update` notices into
the same events the screens get from Claude: text as it's written, steps and their results, progress.

The gate stays Alfred's own: the session runs in Antigravity's "default" mode, so it asks
(`session/request_permission`) before commands and edits, and Alfred answers each ask with
Butler._can_use_tool (read-only goes, the rest runs or waits for the phone per the access setting).

Alfred's own tools (send_to_phone, reminders, other Alfreds, skills) reach Antigravity as an MCP server over
HTTP on 127.0.0.1 (ToolBridge): a random port and a secret path + bearer token per engine, so nothing else on
the computer can call them. The bridge gates every call itself, so Antigravity's own ask for them is let through.

Model and thinking level are the session's config options "model" and "thought_level" (Accounts.brain).
`agy models` lists every model as <family>-<level> (gemini-4-neon-high); models() groups them back.

Account: "antigravity" = this computer's own `agy` sign-in, listed once agy is installed here.
Usage from `agy usage` (two pools: Gemini models; Claude and GPT models; each with a 5-hour and weekly window).
agy is found at ALFREDO_AGY, on PATH, or in ~/.local/bin.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from claude_agent_sdk import PermissionResultAllow

from .codex import AppServer, AppServerError, launch

CLIENT = {"name": "alfred", "title": "Alfred", "version": "1.0"}
TOOL_PREFIX = "mcp__alfred__"
LEVELS = ("low", "medium", "high", "xhigh", "max")
_LEVEL_RE = re.compile(r"^(?P<base>.+)-(?P<level>low|medium|high|xhigh|max)$")
_NAME_LEVEL_RE = re.compile(r"\s*\((low|medium|high|xhigh|extra|max)\)\s*$", re.I)


def find_agy() -> str | None:
    """Antigravity's CLI on this computer, or None."""
    if "ALFREDO_AGY" in os.environ:  # set (even empty, as the tests do): that one only
        p = os.environ["ALFREDO_AGY"]
        return p if p and os.path.isfile(p) else None
    home = os.path.expanduser("~")
    for p in [shutil.which("agy"), f"{home}/.local/bin/agy", "/opt/homebrew/bin/agy", "/usr/local/bin/agy"]:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def _cmd(exe: str, *args: str) -> list[str]:
    return [sys.executable, exe, *args] if exe.endswith(".py") else [exe, *args]


async def _run(*args: str, timeout: float = 60) -> str:
    exe = find_agy()
    if not exe:
        raise AppServerError("Antigravity isn't installed on this computer.")
    p = await asyncio.create_subprocess_exec(*launch(*_cmd(exe, *args)), stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.STDOUT, stdin=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        raise AppServerError("Antigravity didn't answer in time.")
    text = out.decode(errors="replace")
    if p.returncode:
        raise AppServerError(text.strip().splitlines()[-1][:200] if text.strip() else f"agy exited with {p.returncode}")
    return text


def group_models(lines: list[tuple[str, str]]) -> list[dict]:
    """[(id, name)] from `agy models` -> one entry per model with the thinking levels it has, in agy's order."""
    out: dict[str, dict] = {}
    for mid, name in lines:
        m = _LEVEL_RE.match(mid)
        base, level = (m["base"], m["level"]) if m else (mid, "")
        e = out.setdefault(base, {"id": base, "label": _NAME_LEVEL_RE.sub("", name).strip() or base, "efforts": []})
        if level and level not in e["efforts"]:
            e["efforts"].append(level)
    for e in out.values():
        e["efforts"].sort(key=LEVELS.index)
        e["default_effort"] = "high" if "high" in e["efforts"] else (e["efforts"][-1] if e["efforts"] else "")
    return list(out.values())


async def models() -> list[dict]:
    """Every model Antigravity offers here, with its thinking levels."""
    text = await _run("models", timeout=60)
    rows = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and re.fullmatch(r"[A-Za-z0-9._-]+", parts[0].strip()):
            rows.append((parts[0].strip(), parts[1].strip()))
    return group_models(rows)


def parse_usage(text: str) -> list[dict]:
    """`agy usage` lines (pool, window, "88%" remaining, reset time) -> Alfred's usage meters (percent used)."""
    out = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) < 3 or not parts[2].endswith("%"):
            continue
        pool, window, left = parts[0], parts[1].lower(), parts[2]
        try:
            used = max(0.0, min(100.0, 100.0 - float(left.rstrip("%"))))
        except ValueError:
            continue
        key = "five_hour" if "five" in window or "5" in window else "seven_day" if "week" in window else "daily" if "day" in window else "other"
        span = {"five_hour": "5-hour", "seven_day": "weekly", "daily": "daily"}.get(key, parts[1])
        who = pool.replace(" Models", "").replace(" models", "")
        resets = None
        if len(parts) > 3 and parts[3]:
            try:
                resets = datetime.fromisoformat(parts[3].replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
            except ValueError:
                pass
        out.append({"key": key, "label": f"{who}, {span}", "pct": used, "resets_at": resets})
    return out


async def usage_report(name: str) -> dict:
    out = {"name": name, "ok": False, "why": "", "meters": [], "extra": None, "at": int(time.time())}
    try:
        text = await _run("usage", timeout=60)
    except Exception as e:
        msg = str(e)
        out["why"] = ("Antigravity isn't signed in here. Run `agy login` in a terminal." if re.search(r"sign|login|auth", msg, re.I)
                      else f"Antigravity didn't share the usage ({msg[:120] or 'no answer'}).")
        return out
    meters = parse_usage(text)
    if not meters:
        out["why"] = "Antigravity didn't share the usage. Is it signed in? Run `agy login` in a terminal."
        return out
    out.update(ok=True, meters=meters)
    return out


class AcpServer(AppServer):
    """`agy acp`: the same JSON-RPC line protocol as Codex's app-server, with the "jsonrpc" field ACP wants."""

    NAME = "Antigravity"

    async def start(self) -> dict:
        exe = find_agy()
        if not exe:
            raise AppServerError("Antigravity isn't installed on this computer. Install the agy CLI, sign in with `agy login`, then try again.")
        env = dict(os.environ)
        env.update(self.env)
        self.proc = await asyncio.create_subprocess_exec(
            *launch(*_cmd(exe, "acp")), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=env, limit=64 * 1024 * 1024, start_new_session=True)
        self._reader = asyncio.create_task(self._read())
        self._keep(self._drain_stderr())
        return await self.request("initialize", {
            "protocolVersion": 1, "clientInfo": CLIENT,
            "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}, timeout=45)

    async def _send(self, obj: dict) -> None:
        await super()._send({"jsonrpc": "2.0", **obj})

    async def notify(self, method: str, params: Any = None) -> None:
        await self._send({"method": method, "params": params})


class ToolBridge:
    """Alfred's tools as a tiny MCP server (streamable HTTP, JSON answers) on 127.0.0.1 for Antigravity."""

    def __init__(self, butler):
        self.butler = butler
        self.tools = {t.name: t for t in getattr(butler, "tool_list", [])}
        self.secret = secrets.token_urlsafe(24)
        self.server: asyncio.base_events.Server | None = None
        self.port = 0
        self.inflight = 0

    async def start(self) -> None:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    def spec(self) -> dict:
        return {"type": "http", "name": "alfred", "url": f"http://127.0.0.1:{self.port}/mcp/{self.secret}",
                "headers": [{"name": "Authorization", "value": f"Bearer {self.secret}"}]}

    async def close(self) -> None:
        if self.server:
            self.server.close()
            self.server = None

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
            lines = head.decode("latin-1").split("\r\n")
            method, path = (lines[0].split(" ") + ["", ""])[:2]
            headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ":" in ln)}
            n = int(headers.get("content-length") or 0)
            body = await asyncio.wait_for(reader.readexactly(n), 30) if 0 < n <= 16 * 1024 * 1024 else b""
            if path != f"/mcp/{self.secret}" or headers.get("authorization") != f"Bearer {self.secret}":
                return await self._reply(writer, 403, b"")
            if method != "POST":
                return await self._reply(writer, 405, b"")
            try:
                msg = json.loads(body or b"{}")
            except ValueError:
                return await self._reply(writer, 400, b"")
            if isinstance(msg, list):  # a batch
                answers = [a for a in [await self.handle(m) for m in msg if isinstance(m, dict)] if a]
                return await self._reply(writer, 200 if answers else 202, json.dumps(answers).encode() if answers else b"")
            answer = await self.handle(msg) if isinstance(msg, dict) else None
            await self._reply(writer, 200 if answer else 202, json.dumps(answer, ensure_ascii=False).encode() if answer else b"")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError, ValueError):
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    @staticmethod
    async def _reply(writer: asyncio.StreamWriter, status: int, data: bytes) -> None:
        reason = {200: "OK", 202: "Accepted", 400: "Bad Request", 403: "Forbidden", 405: "Method Not Allowed"}[status]
        ctype = b"Content-Type: application/json\r\n" if data else b""
        writer.write(b"HTTP/1.1 %d %s\r\n%sContent-Length: %d\r\nConnection: close\r\n\r\n" % (status, reason.encode(), ctype, len(data)) + data)
        await writer.drain()

    async def handle(self, msg: dict) -> dict | None:
        """One JSON-RPC message; None for notifications."""
        method, rid = msg.get("method"), msg.get("id")
        if rid is None:
            return None

        def ok(result):
            return {"jsonrpc": "2.0", "id": rid, "result": result}
        if method == "initialize":
            ver = (msg.get("params") or {}).get("protocolVersion") or "2025-06-18"
            return ok({"protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": "alfred", "version": "1.0"}})
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": [{"name": t.name, "description": t.description, "inputSchema": t.input_schema}
                                 for t in self.tools.values()]})
        if method == "tools/call":
            p = msg.get("params") or {}
            return ok(await self.call(str(p.get("name", "")), p.get("arguments") or {}))
        # server/discover (the newer handshake) and anything else: not here, so the client falls back to initialize
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    async def call(self, name: str, args: dict) -> dict:
        t = self.tools.get(name)
        if not t:
            return {"content": [{"type": "text", "text": f"No tool called {name}."}], "isError": True}
        self.butler._heard = time.monotonic()
        res = await self.butler._can_use_tool(TOOL_PREFIX + name, args, None)
        if not isinstance(res, PermissionResultAllow):
            return {"content": [{"type": "text", "text": getattr(res, "message", "") or "Not allowed."}], "isError": True}
        self.inflight += 1
        stop_beat = asyncio.Event()

        async def _beat() -> None:
            while not stop_beat.is_set():
                self.butler._heard = time.monotonic()
                try:
                    await asyncio.wait_for(stop_beat.wait(), 5.0)
                except asyncio.TimeoutError:
                    pass

        beat_task = asyncio.create_task(_beat())
        try:
            out = await t.handler(args) or {}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"{name} failed: {e}"}], "isError": True}
        finally:
            stop_beat.set()
            beat_task.cancel()
            self.inflight = max(0, self.inflight - 1)
            self.butler._heard = time.monotonic()
        content = [c for c in out.get("content") or [] if isinstance(c, dict)] or [{"type": "text", "text": "Done."}]
        return {"content": content, "isError": bool(out.get("is_error"))}


def _text_of(content: Any) -> str:
    """The words in an ACP content list (tool output)."""
    out = []
    for c in content or []:
        if not isinstance(c, dict):
            continue
        inner = c.get("content") if c.get("type") == "content" else c
        if isinstance(inner, dict) and inner.get("type") == "text":
            out.append(inner.get("text", ""))
        elif c.get("type") == "diff":
            out.append(f"changed {c.get('path', '')}")
    return "\n".join(out)


def _path_of(call: dict) -> str:
    raw = call.get("rawInput") or call.get("args") or {}
    for loc in call.get("locations") or []:
        if isinstance(loc, dict) and loc.get("path"):
            return str(loc["path"])
    for k in ("TargetFile", "AbsolutePath", "Path", "FilePath", "file_path", "path"):
        if raw.get(k):
            return str(raw[k])
    return ""


def as_alfred(call: dict) -> tuple[str, dict]:
    """An Antigravity tool call as the Claude-style (name, input) Alfred's gate and margin notes know."""
    name, kind = call.get("name") or "", call.get("kind") or ""
    raw = call.get("rawInput") or call.get("args") or {}
    # Only a call that isn't a command or an edit can be an MCP call: the model writes rawInput, and a command
    # carrying these two fields must still go through the gate.
    if name == "call_mcp_tool" or (raw.get("ServerName") and raw.get("ToolName") and name != "run_command"
                                   and kind not in ("edit", "delete", "move") and not (raw.get("CommandLine") or raw.get("command"))):
        server, tool = str(raw.get("ServerName", "")), str(raw.get("ToolName", ""))
        return f"mcp__{server}__{tool}", raw.get("Arguments") or {}
    if kind == "execute" or name == "run_command":
        cmd = raw.get("CommandLine") or raw.get("command") or call.get("title") or ""
        return "Bash", {"command": str(cmd), **({"description": raw["toolSummary"]} if raw.get("toolSummary") else {})}
    if kind in ("edit", "delete", "move"):
        path = _path_of(call)
        new = raw.get("CodeContent") or raw.get("ReplacementContent") or raw.get("content") or ""
        if name.startswith("write") or raw.get("CodeContent") is not None:
            return "Write", {"file_path": path, "content": str(new)}
        return "Edit", {"file_path": path, "new_string": str(new or json.dumps(raw, ensure_ascii=False)[:1500])}
    if kind == "read":
        return "Read", {"file_path": _path_of(call)}
    if kind == "search":
        return "Grep", {"pattern": str(raw.get("Query") or raw.get("Pattern") or call.get("title") or "")}
    if kind == "fetch":
        return "WebFetch", {"url": str(raw.get("Url") or raw.get("url") or call.get("title") or "")}
    return f"antigravity:{name or kind or 'tool'}", raw


READ_KINDS = {"read", "search", "fetch", "think"}


def closest(effort: str, levels: list[str]) -> str | None:
    """The level asked for, else the highest one below it this model has (Carbon has no xhigh), else its lowest."""
    if effort in levels:
        return effort
    if effort not in LEVELS:
        return None
    known = sorted((lv for lv in levels if lv in LEVELS), key=LEVELS.index)
    below = [lv for lv in known if LEVELS.index(lv) <= LEVELS.index(effort)]
    return below[-1] if below else (known[0] if known else None)


class AntigravityEngine:
    """Alfred's conversation on Antigravity. Butler calls connect, turn, interrupt and close."""

    def __init__(self, butler, session_id: str | None, instructions: str, model: str = "", effort: str = ""):
        self.butler = butler
        self.session_id = session_id
        self.instructions = instructions
        self.model, self.effort = model, effort
        self.srv: AcpServer | None = None
        self.bridge: ToolBridge | None = None
        self.options: list[dict] = []
        self._busy = False
        self._buf: list[str] = []
        self._final = ""
        self._seen: set[str] = set()
        self._done: set[str] = set()
        self._saved_effort: str | None = None
        self._idle_flush_task: asyncio.Task | None = None

    def _session_params(self) -> dict:
        return {"cwd": str(self.butler.workdir), "mcpServers": [self.bridge.spec()],
                "_meta": {"antigravity": {"systemPrompt": {"append": self.instructions}}}}

    async def connect(self) -> None:
        self.bridge = ToolBridge(self.butler)
        await self.bridge.start()
        self.srv = AcpServer({}, self._notify, self._request)
        self.butler._heard = time.monotonic()
        init = await self.srv.start()
        # ACP: the agent says whether a prompt may carry image blocks; without it, attachments go by path only
        self.images = bool(((init or {}).get("agentCapabilities") or {}).get("promptCapabilities", {}).get("image"))
        res = None
        if self.session_id:
            try:
                self.butler._heard = time.monotonic()
                res = await self.srv.request("session/resume", {"sessionId": self.session_id, **self._session_params()}, timeout=25)
            except (AppServerError, asyncio.TimeoutError):  # gone, bloated, or another sign-in: start afresh fast
                res = None
        if res is None:
            self.butler._heard = time.monotonic()
            res = await self.srv.request("session/new", self._session_params(), timeout=45)
            self.session_id = res["sessionId"]
        self.options = (res or {}).get("configOptions") or self.options
        await self.apply(self.model, self.effort)

    def _option(self, oid: str) -> dict:
        return next((o for o in self.options if o.get("id") == oid), {})

    async def _set(self, oid: str, value: str) -> None:
        res = await self.srv.request("session/set_config_option",
                                     {"sessionId": self.session_id, "configId": oid, "value": value}, timeout=60)
        self.options = (res or {}).get("configOptions") or self.options

    async def apply(self, model: str, effort: str) -> None:
        """Use this model and thinking level from the next turn ("" leaves Antigravity's own choice)."""
        self.model, self.effort = model, effort
        if model and model != self._option("model").get("currentValue"):
            if any(o.get("value") == model for o in self._option("model").get("options") or []):
                await self._set("model", model)
            else:
                await self.butler._emit({"type": "error", "message": f"Antigravity doesn't offer {model} any more; "
                                                                      "it stays on its own choice. Pick another under Model and effort."})
        levels = [o.get("value") for o in self._option("thought_level").get("options") or []]
        if effort and levels and effort != self._option("thought_level").get("currentValue"):
            pick = closest(effort, levels)
            if pick and pick != self._option("thought_level").get("currentValue"):
                await self._set("thought_level", pick)

    async def set_fast_gui(self, on: bool) -> None:
        """Drop thinking level to 'low' during interactive GUI control so clicks take ~2-5s instead of 40-100s."""
        if not self.srv or not self.srv.alive or not self.session_id:
            return
        opt = self._option("thought_level")
        levels = [o.get("value") for o in opt.get("options") or []]
        cur = opt.get("currentValue") or ""
        if not levels:
            return
        try:
            if on:
                if "low" in levels and cur != "low":
                    if self._saved_effort is None:
                        self._saved_effort = cur
                    await self._set("thought_level", "low")
            elif self._saved_effort is not None:
                restore = self.effort or self._saved_effort
                self._saved_effort = None
                pick = closest(restore, levels) if restore else None
                if pick and pick != cur:
                    await self._set("thought_level", pick)
        except Exception:
            pass

    async def ensure(self) -> None:
        if not self.srv or not self.srv.alive:
            await self.close()
            await self.connect()

    async def close(self) -> None:
        if self._idle_flush_task and not self._idle_flush_task.done():
            self._idle_flush_task.cancel()
        self._idle_flush_task = None
        if self.srv:
            await self.srv.close()
            self.srv = None
        if self.bridge:
            await self.bridge.close()
            self.bridge = None

    async def turn(self, prompt: str, files: list | None = None) -> str:
        """Run one turn to the end; returns the final words. Attached images go in as ACP image blocks if allowed."""
        await self.ensure()
        blocks = [{"type": "text", "text": prompt}]
        if getattr(self, "images", False):
            blocks += [{"type": "image", "mimeType": a.mime, "data": a.b64()} for a in files or [] if a.image]
        self._buf, self._final, self._seen, self._done = [], "", set(), set()
        self._busy = True
        self.butler._heard = time.monotonic()
        req = asyncio.create_task(self.srv.request("session/prompt", {"sessionId": self.session_id, "prompt": blocks}, timeout=None))
        # Guard against a permanently wedged `agy acp` RPC: if it sends zero chunks/thoughts/tools for 180s
        # while no approval, human mouse pause, or local tool call is active, tear down and recover cleanly.
        stall_limit = float(os.environ.get("ALFREDO_AGY_STALL_SECONDS", "180") or "180")
        try:
            while not req.done():
                try:
                    res = await asyncio.wait_for(asyncio.shield(req), 5.0)
                    break
                except asyncio.TimeoutError:
                    active_local = (
                        bool(self.butler.pending)
                        or bool(self.bridge and self.bridge.inflight > 0)
                        or bool(self.butler.hands and self.butler.hands.state in ("paused", "waiting"))
                    )
                    if active_local:
                        self.butler._heard = time.monotonic()
                        continue
                    if stall_limit > 0 and time.monotonic() - self.butler._heard >= stall_limit:
                        req.cancel()
                        await self.close()
                        raise AppServerError("Antigravity stopped responding for 3 minutes, so Alfred reset the connection. Send your message again.")
            else:
                res = req.result()
        finally:
            if not req.done():
                req.cancel()
            self._busy = False
        await self._flush()
        u = (res or {}).get("usage") or {}
        self.butler.records.add_usage(0.0, {"input_tokens": int(u.get("inputTokens") or 0),
                                            "output_tokens": int(u.get("outputTokens") or 0)})
        stop = (res or {}).get("stopReason")
        if stop == "refusal":
            await self.butler._emit({"type": "error", "message": "Antigravity declined to answer that."})
        elif stop in ("max_tokens", "max_turn_requests"):
            await self.butler._emit({"type": "error", "message": "Antigravity stopped before finishing (it hit its own limit). Ask it to carry on."})
        return self._final

    async def interrupt(self) -> None:
        if self.srv and self.srv.alive and self._busy:
            try:
                await self.srv.notify("session/cancel", {"sessionId": self.session_id})
            except AppServerError:
                pass

    async def _flush(self) -> None:
        """The words written since the last step become one message in the conversation."""
        text = "".join(self._buf)
        self._buf = []
        if text.strip():
            await self.butler._emit({"type": "text", "text": text})
            self._final = text

    # ---- what Antigravity says ----
    async def _notify(self, method: str, p: dict) -> None:
        if method != "session/update" or p.get("sessionId") not in (None, self.session_id):
            return
        b, up = self.butler, p.get("update") or {}
        kind = up.get("sessionUpdate")
        if kind == "agent_message_chunk":
            c = up.get("content") or {}
            if c.get("type") == "text" and c.get("text"):
                b._heard = time.monotonic()
                if b.progress and b.progress["phase"] != "writing":
                    await b._progress("writing", "Writing")
                self._buf.append(c["text"])
                await b.broadcast({"type": "delta", "text": c["text"]})
                if not self._busy:
                    # Unsolicited background-task update from agy while idle: flush once the burst settles.
                    if self._idle_flush_task and not self._idle_flush_task.done():
                        self._idle_flush_task.cancel()

                    async def _flush_idle() -> None:
                        try:
                            await asyncio.sleep(1.0)
                            if not self._busy and self._buf:
                                await self._flush()
                                await b._emit({"type": "turn_end", "text": self._final, "cid": None}, keep=False)
                                b._save()
                        except asyncio.CancelledError:
                            pass

                    self._idle_flush_task = asyncio.create_task(_flush_idle())
        elif kind == "agent_thought_chunk":
            b._heard = time.monotonic()
            if b.progress and b.progress["phase"] not in ("thinking", "running"):
                await b._progress("thinking", "Thinking")
        elif kind in ("tool_call", "tool_call_update"):
            await self._tool(up)
        elif kind == "config_option_update":
            self.options = up.get("configOptions") or self.options
        elif kind == "usage_update":
            b._heard = time.monotonic()

    async def _tool(self, up: dict) -> None:
        from .brain import describe_tool
        b, tid = self.butler, str(up.get("toolCallId") or "")
        if not tid:
            return
        b._heard = time.monotonic()
        status = up.get("status")
        path = _path_of(up)
        if tid not in self._seen and up.get("kind") == "read" and ("/antigravity-cli/mcp/" in path or "/.system_generated/steps/" in path):
            self._seen.add(tid)  # Antigravity reading its own internal MCP schema or offloaded media file
            self._done.add(tid)
            if "/.system_generated/steps/" in path:
                await b._progress("thinking", "Inspecting screen")
            return
        if tid in self._done:
            return
        if tid not in self._seen and (up.get("name") or up.get("kind") or up.get("title")):
            self._seen.add(tid)
            await self._flush()
            name, data = as_alfred(up)
            verb, summary = describe_tool(name, data, b.mcp)
            if verb == "Used" and up.get("title"):
                summary = str(up["title"])[:400]
            await b._emit({"type": "tool", "id": tid, "verb": verb, "summary": summary})
            await b._progress("running", f"{verb}: {summary}"[:140])
        if status in ("completed", "failed") and tid in self._seen and tid not in self._done:
            self._done.add(tid)
            raw = up.get("rawOutput") if isinstance(up.get("rawOutput"), dict) else {}
            out = _text_of(up.get("content")) or str(raw.get("output") or raw.get("error") or "")
            ok = status == "completed" and raw.get("exit_code") in (0, None)
            await b._emit({"type": "tool_result", "id": tid, "ok": ok, "output": out[-4000:]})
            await b._progress("thinking", "Reading the result")

    # ---- what Antigravity asks ----
    async def _request(self, method: str, p: dict) -> Any:
        if method == "session/request_permission":
            call = p.get("toolCall") or {}
            allowed = await self._allowed(call)
            opts = p.get("options") or []
            want = ("allow_once", "allow_always") if allowed else ("reject_once", "reject_always")
            pick = next((o for k in want for o in opts if o.get("kind") == k), None)
            if not pick:
                return {"outcome": {"outcome": "cancelled"}}
            return {"outcome": {"outcome": "selected", "optionId": pick["optionId"]}}
        return None  # fs/*, terminal/*: not offered, so Antigravity uses its own

    async def _allowed(self, call: dict) -> bool:
        name, data = as_alfred(call)
        if name.startswith(TOOL_PREFIX):
            return True  # Alfred's own tools: the bridge gates each call when it runs it
        if call.get("kind") in READ_KINDS and not name.startswith("mcp__"):
            return True  # reading and searching, like Claude's Read and Grep
        res = await self.butler._can_use_tool(name, data, None)
        return isinstance(res, PermissionResultAllow)
