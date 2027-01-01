"""Alfred's MCP Hub: attach any external MCP server (stdio, Streamable HTTP, or SSE) once,
and use its tools across every brain (Claude, Codex, Antigravity, OpenAI-compatible APIs)
through Alfred's own approval gate, risk classifier, and audit log.

Configuration lives in ``~/.config/alfredo/mcp.json`` (mode 0600, never sent raw to screens).
Each connected server runs inside a dedicated asyncio owner task so anyio cancel scopes inside
the MCP SDK always enter and exit on the same task, guaranteeing clean teardown and reconnects.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shlex
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from claude_agent_sdk import SdkMcpTool
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
TRANSPORTS = ("stdio", "http", "sse")
TRUSTS = ("ask", "readonly_free", "strict")
KEEP_SECRET = "__KEEP__"
EXT_PREFIX = "ext__"
ALFRED_PREFIX = "mcp__alfred__"
CONNECT_TIMEOUT = 25.0
CALL_TIMEOUT = 120.0
LONG_CALL_TIMEOUT = 600.0
_LONG_TOOL_RE = re.compile(r"(run_code|execute|render|train|build|notebook|colab|kernel)", re.I)
MAX_RESULT_CHARS = 24000

# Starter templates shown in the Integrations UI (no credentials embedded).
PRESETS: list[dict[str, Any]] = [
    {
        "id": "colab",
        "name": "Google Colab (GPU)",
        "description": "Connect to your Google Colab account & cloud GPU runtimes (T4 / L4 / A100) to run notebooks and Python code",
        "transport": "stdio",
        "command": "uvx",
        "args": ["git+https://github.com/googlecolab/colab-mcp"],
        "env_keys": [],
        "trust": "ask",
        "timeout_s": 600,
    },
    {
        "id": "github",
        "name": "GitHub",
        "description": "Issues, pull requests, repos and code search on GitHub",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-github"],
        "env_keys": ["GITHUB_PERSONAL_ACCESS_TOKEN"],
        "trust": "ask",
    },
    {
        "id": "postgres",
        "name": "PostgreSQL",
        "description": "Inspect schemas and run read-only SQL queries",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-postgres", "postgresql://user:pass@localhost:5432/dbname"],
        "env_keys": [],
        "trust": "readonly_free",
    },
    {
        "id": "playwright",
        "name": "Browser (Playwright)",
        "description": "Open web pages, take screenshots, inspect dashboards and interact with sites",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@playwright/mcp@latest"],
        "env_keys": [],
        "trust": "ask",
    },
    {
        "id": "fetch",
        "name": "Web Fetch",
        "description": "Fetch web pages and convert them to clean Markdown",
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-fetch"],
        "env_keys": [],
        "trust": "readonly_free",
    },
    {
        "id": "filesystem",
        "name": "Extra Folder",
        "description": "Expose an additional directory outside your projects folder",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "/path/to/folder"],
        "env_keys": [],
        "trust": "ask",
    },
    {
        "id": "remote",
        "name": "Remote MCP (HTTP)",
        "description": "Connect to any remote or self-hosted Streamable HTTP MCP endpoint",
        "transport": "http",
        "url": "https://example.com/mcp",
        "header_keys": ["Authorization"],
        "trust": "ask",
    },
]


def slugify(raw: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", str(raw or "").strip().lower()).strip("-_")
    return s[:32]


def _clean_tool_key(server_id: str, tool_name: str) -> str:
    """Stable, provider-safe tool name <= 48 chars (leaves room for mcp__alfred__ prefix <= 61 chars)."""
    clean_t = re.sub(r"[^a-zA-Z0-9_-]+", "_", tool_name).strip("_") or "tool"
    base = f"{EXT_PREFIX}{server_id}__{clean_t}"
    if len(base) <= 48:
        return base
    h = hashlib.sha256(f"{server_id}:{tool_name}".encode()).hexdigest()[:8]
    keep = max(4, 48 - len(f"{EXT_PREFIX}{server_id}__") - 9)
    return f"{EXT_PREFIX}{server_id}__{clean_t[:keep]}_{h}"


def _clean_kv(raw: Any, existing: dict[str, str] | None = None) -> dict[str, str]:
    """Validate an env/headers dict. KEEP_SECRET preserves the previous secret value."""
    prev = existing or {}
    if raw is None:
        return dict(prev)
    if not isinstance(raw, dict):
        raise ValueError("Environment variables and headers must be key-value maps.")
    out: dict[str, str] = {}
    for k, v in raw.items():
        key = str(k or "").strip()
        if not key or len(key) > 120 or "\n" in key or "\r" in key:
            continue
        if v is None:
            continue
        val = str(v)
        if val == KEEP_SECRET:
            if key in prev:
                out[key] = prev[key]
        else:
            out[key] = val
    return out


def validate_config(sid: str, data: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize one server configuration."""
    if not ID_RE.match(sid) or sid == "alfred":
        raise ValueError("Server id must be 1-32 lowercase letters, digits, '-' or '_' (and not 'alfred').")
    prev = existing or {}
    transport = str(data.get("transport", prev.get("transport", "stdio"))).strip().lower()
    if transport not in TRANSPORTS:
        raise ValueError(f"Transport must be one of: {', '.join(TRANSPORTS)}.")
    trust = str(data.get("trust", prev.get("trust", "ask"))).strip().lower()
    if trust not in TRUSTS:
        raise ValueError(f"Trust must be one of: {', '.join(TRUSTS)}.")
    name = str(data.get("name", prev.get("name", sid))).strip()[:60] or sid
    enabled = bool(data["enabled"]) if "enabled" in data else bool(prev.get("enabled", True))
    disabled = data.get("disabled_tools", prev.get("disabled_tools", []))
    if not isinstance(disabled, list):
        raise ValueError("disabled_tools must be a list of tool names.")
    disabled_clean = sorted({str(x).strip() for x in disabled if str(x).strip()})
    raw_timeout = data.get("timeout_s", prev.get("timeout_s"))
    timeout_s: float | None = None
    if raw_timeout not in (None, ""):
        try:
            tval = float(raw_timeout)
        except (TypeError, ValueError):
            raise ValueError("timeout_s must be a number of seconds between 10 and 1800.")
        if not (10 <= tval <= 1800):
            raise ValueError("timeout_s must be between 10 and 1800 seconds.")
        timeout_s = tval

    cfg: dict[str, Any] = {
        "name": name,
        "transport": transport,
        "enabled": enabled,
        "trust": trust,
        "disabled_tools": disabled_clean,
        "cached_tools": prev.get("cached_tools") or [],
    }
    if timeout_s is not None:
        cfg["timeout_s"] = timeout_s
    if transport == "stdio":
        command = str(data.get("command", prev.get("command", ""))).strip()
        if not command:
            raise ValueError("A stdio server needs a command (for example: npx, uvx, or python3).")
        raw_args = data.get("args", prev.get("args", []))
        if isinstance(raw_args, str):
            args = shlex.split(raw_args) if raw_args.strip() else []
        elif isinstance(raw_args, list):
            args = [str(a) for a in raw_args if str(a) != ""]
        else:
            raise ValueError("Args must be a list of strings or a command-line string.")
        cwd = str(data.get("cwd", prev.get("cwd", "")) or "").strip()
        cfg["command"] = command
        cfg["args"] = args
        cfg["env"] = _clean_kv(data.get("env"), prev.get("env") if prev.get("transport") == "stdio" else {})
        if cwd:
            cfg["cwd"] = cwd
    else:
        url = str(data.get("url", prev.get("url", ""))).strip()
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("An HTTP/SSE server needs a valid http:// or https:// URL.")
        cfg["url"] = url
        cfg["headers"] = _clean_kv(data.get("headers"), prev.get("headers") if prev.get("transport") != "stdio" else {})
    return cfg


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    """Read the first present field across MCP SDK v1 (camelCase) and v2 (snake_case) or dicts."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        for n in names:
            if n in obj and obj[n] is not None:
                return obj[n]
        return default
    for n in names:
        v = getattr(obj, n, None)
        if v is not None:
            return v
    return default


def _tool_info(t: Any) -> dict[str, Any]:
    ann = _attr(t, "annotations")
    read_only = bool(_attr(ann, "read_only_hint", "readOnlyHint", default=False))
    destructive = bool(_attr(ann, "destructive_hint", "destructiveHint", default=False))
    schema = _attr(t, "input_schema", "inputSchema")
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}
    return {
        "name": str(_attr(t, "name", default="")),
        "description": str(_attr(t, "description", default="") or "").strip()[:500],
        "inputSchema": schema,
        "readOnly": read_only and not destructive,
        "destructive": destructive,
    }


def _format_result(res: Any) -> dict[str, Any]:
    """Convert an MCP CallToolResult into Alfred's standard tool return shape."""
    items: list[dict[str, Any]] = []
    total = 0
    for block in _attr(res, "content", default=[]) or []:
        kind = _attr(block, "type")
        if kind == "text":
            txt = str(_attr(block, "text", default="") or "")
            if total + len(txt) > MAX_RESULT_CHARS:
                left = max(0, MAX_RESULT_CHARS - total)
                txt = txt[:left] + "\n… (truncated)"
            total += len(txt)
            items.append({"type": "text", "text": txt})
        elif kind == "image":
            mime = _attr(block, "mime_type", "mimeType", default="image/png")
            data = _attr(block, "data", default="")
            items.append({"type": "image", "data": data, "mimeType": mime})
        elif kind == "resource":
            r = _attr(block, "resource")
            txt = _attr(r, "text")
            uri = _attr(r, "uri", default="")
            items.append({"type": "text", "text": str(txt or f"[resource: {uri}]")[:MAX_RESULT_CHARS]})
        else:
            items.append({"type": "text", "text": json.dumps(block, default=str, ensure_ascii=False)[:4000]})
    structured = _attr(res, "structured_content", "structuredContent")
    if structured and not items:
        items.append({"type": "text", "text": json.dumps(structured, ensure_ascii=False)[:MAX_RESULT_CHARS]})
    if not items:
        items = [{"type": "text", "text": "Done."}]
    return {"content": items, "is_error": bool(_attr(res, "is_error", "isError", default=False))}


@dataclass
class ToolMeta:
    key: str               # ext__<sid>__<tool>
    server_id: str
    server_name: str
    tool_name: str
    description: str
    input_schema: dict[str, Any]
    trust: str
    read_only: bool
    destructive: bool


class _ServerConn:
    """Task-affine owner for one live MCP ClientSession.

    All enter/exit operations of the underlying transport happen inside `_task`, so anyio
    cancel scopes are never crossed across asyncio tasks.
    """

    def __init__(self, sid: str, cfg: dict[str, Any]):
        self.sid = sid
        self.cfg = cfg
        self.state = "connecting"  # connecting | connected | error | closed
        self.error = ""
        self.tools: list[dict[str, Any]] = []
        self.connected_at: float | None = None
        self._queue: asyncio.Queue[tuple[str, Any, asyncio.Future]] = asyncio.Queue()
        self._ready: asyncio.Future[list[dict[str, Any]]] = asyncio.get_running_loop().create_future()
        self._task: asyncio.Task = asyncio.create_task(self._run(), name=f"mcp-{sid}")

    @property
    def alive(self) -> bool:
        return self.state == "connected" and not self._task.done()

    async def wait_ready(self, timeout: float = CONNECT_TIMEOUT) -> list[dict[str, Any]]:
        try:
            return await asyncio.wait_for(asyncio.shield(self._ready), timeout)
        except asyncio.TimeoutError:
            self.state, self.error = "error", f"Timed out after {int(timeout)}s waiting for {self.cfg['name']}."
            await self.close()
            raise RuntimeError(self.error) from None

    async def call_tool(self, name: str, args: dict[str, Any], timeout: float = CALL_TIMEOUT) -> dict[str, Any]:
        if not self.alive:
            raise RuntimeError(self.error or f"{self.cfg['name']} is not connected.")
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        await self._queue.put(("call", (name, args, float(timeout)), fut))
        try:
            return await asyncio.wait_for(fut, float(timeout) + 5.0)
        except asyncio.TimeoutError:
            raise TimeoutError(f"Timed out after {int(timeout)}s waiting for {name}.") from None

    async def refresh_tools(self, timeout: float = CONNECT_TIMEOUT) -> list[dict[str, Any]]:
        if not self.alive:
            raise RuntimeError(self.error or f"{self.cfg['name']} is not connected.")
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        await self._queue.put(("list", float(timeout), fut))
        try:
            return await asyncio.wait_for(fut, float(timeout) + 5.0)
        except asyncio.TimeoutError:
            raise TimeoutError(f"Timed out after {int(timeout)}s refreshing tools.") from None

    async def close(self) -> None:
        if not self._task.done():
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            await self._queue.put(("stop", None, fut))
            try:
                await asyncio.wait_for(self._task, 5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                self._task.cancel()
                try:
                    await asyncio.wait_for(self._task, 2.0)
                except Exception:
                    pass
        self.state = "closed"

    async def _open_session(self, stack: AsyncExitStack) -> ClientSession:
        transport = self.cfg["transport"]
        if transport == "stdio":
            env = dict(os.environ)
            env.update(self.cfg.get("env") or {})
            params = StdioServerParameters(
                command=self.cfg["command"],
                args=list(self.cfg.get("args") or []),
                env=env,
                cwd=self.cfg.get("cwd") or None,
            )
            read, write = await stack.enter_async_context(stdio_client(params))
        elif transport == "http":
            headers = dict(self.cfg.get("headers") or {})
            http_client = await stack.enter_async_context(create_mcp_http_client(headers=headers or None))
            read, write, _ = await stack.enter_async_context(streamable_http_client(self.cfg["url"], http_client=http_client))
        elif transport == "sse":
            headers = dict(self.cfg.get("headers") or {})
            read, write = await stack.enter_async_context(sse_client(self.cfg["url"], headers=headers or None))
        else:
            raise ValueError(f"Unsupported transport: {transport}")
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        return session

    async def _run(self) -> None:
        try:
            async with AsyncExitStack() as stack:
                session = await self._open_session(stack)
                listed = await session.list_tools()
                self.tools = [_tool_info(t) for t in getattr(listed, "tools", None) or []]
                self.state = "connected"
                self.error = ""
                self.connected_at = time.time()
                if not self._ready.done():
                    self._ready.set_result(self.tools)

                inflight: set[asyncio.Task] = set()

                async def _exec_call(tname: str, targs: dict[str, Any], req_timeout: float, fut: asyncio.Future) -> None:
                    try:
                        res = await asyncio.wait_for(session.call_tool(tname, targs or {}), timeout=req_timeout)
                        if not fut.done():
                            fut.set_result(_format_result(res))
                    except asyncio.TimeoutError:
                        if not fut.done():
                            fut.set_exception(TimeoutError(
                                f"Timed out after {int(req_timeout)}s waiting for {tname} "
                                "(the remote task may still be running — check its output or run heavy jobs in the background)."
                            ))
                    except Exception as exc:
                        ename = exc.__class__.__name__
                        if ename in ("ClosedResourceError", "BrokenResourceError", "EndOfStream") or isinstance(exc, (BrokenPipeError, ConnectionError, EOFError)):
                            self.state = "error"
                            self.error = f"{self.cfg['name']} disconnected ({str(exc).strip() or ename})."
                        if not fut.done():
                            fut.set_exception(exc)

                async def _exec_list(req_timeout: float, fut: asyncio.Future) -> None:
                    try:
                        listed = await asyncio.wait_for(session.list_tools(), timeout=req_timeout)
                        self.tools = [_tool_info(t) for t in getattr(listed, "tools", None) or []]
                        if not fut.done():
                            fut.set_result(self.tools)
                    except asyncio.TimeoutError:
                        if not fut.done():
                            fut.set_exception(TimeoutError(f"Timed out after {int(req_timeout)}s listing tools."))
                    except Exception as exc:
                        if not fut.done():
                            fut.set_exception(exc)

                try:
                    while True:
                        op, payload, fut = await self._queue.get()
                        if op == "stop":
                            if not fut.done():
                                fut.set_result(None)
                            break
                        if op == "call":
                            tname, targs, req_timeout = payload
                            task = asyncio.create_task(_exec_call(tname, targs, req_timeout, fut))
                        elif op == "list":
                            req_timeout = float(payload or CONNECT_TIMEOUT)
                            task = asyncio.create_task(_exec_list(req_timeout, fut))
                        else:
                            continue
                        inflight.add(task)
                        task.add_done_callback(inflight.discard)
                finally:
                    for t in list(inflight):
                        t.cancel()
                    if inflight:
                        await asyncio.gather(*inflight, return_exceptions=True)
        except asyncio.CancelledError:
            self.state = "closed"
            if not self._ready.done():
                self._ready.set_exception(RuntimeError("Connection cancelled."))
            raise
        except Exception as exc:
            msg = str(exc).strip() or exc.__class__.__name__
            if hasattr(exc, "exceptions") and exc.exceptions:
                first = exc.exceptions[0]
                msg = str(first).strip() or first.__class__.__name__
            self.state = "error"
            self.error = msg[:300]
            if not self._ready.done():
                self._ready.set_exception(RuntimeError(self.error))
        finally:
            while not self._queue.empty():
                _, _, fut = self._queue.get_nowait()
                if not fut.done():
                    fut.set_exception(RuntimeError(self.error or f"{self.cfg['name']} disconnected."))


class McpHub:
    """Manages external MCP servers configured in ``~/.config/alfredo/mcp.json``."""

    def __init__(self, home: Path):
        self.home = home
        self.file = home / "mcp.json"
        self.servers: dict[str, dict[str, Any]] = {}
        self._conns: dict[str, _ServerConn] = {}
        self._errors: dict[str, str] = {}
        self._meta_by_key: dict[str, ToolMeta] = {}
        self._lock = asyncio.Lock()
        self.on_change: Any = None
        self._load()

    # ---- persistence (0600) ----
    def _load(self) -> None:
        if not self.file.exists():
            self.servers = {}
            return
        try:
            raw = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.servers = {}
            return
        servers = raw.get("servers") if isinstance(raw, dict) else {}
        if not isinstance(servers, dict):
            return
        for sid, data in servers.items():
            if not isinstance(data, dict):
                continue
            try:
                self.servers[sid] = validate_config(sid, data)
                if isinstance(data.get("cached_tools"), list):
                    self.servers[sid]["cached_tools"] = data["cached_tools"]
            except ValueError:
                continue

    def _save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"servers": self.servers}, indent=2, ensure_ascii=False))
        tmp.replace(self.file)

    # ---- lifecycle ----
    async def start(self) -> None:
        """Connect all enabled servers concurrently; one failing server never blocks startup."""
        enabled = [sid for sid, cfg in self.servers.items() if cfg.get("enabled")]
        if not enabled:
            self._rebuild_index()
            return
        await asyncio.gather(*(self._connect_quiet(sid) for sid in enabled))
        self._rebuild_index()

    async def close(self) -> None:
        conns = list(self._conns.values())
        self._conns.clear()
        if conns:
            await asyncio.gather(*(c.close() for c in conns), return_exceptions=True)

    async def _connect_quiet(self, sid: str) -> None:
        try:
            await self.connect(sid)
        except Exception:
            pass

    async def connect(self, sid: str) -> list[dict[str, Any]]:
        if sid not in self.servers:
            raise KeyError(sid)
        cfg = self.servers[sid]
        old = self._conns.pop(sid, None)
        if old:
            await old.close()
        conn = _ServerConn(sid, cfg)
        self._conns[sid] = conn
        try:
            tools = await conn.wait_ready()
            self._errors.pop(sid, None)
            cfg["cached_tools"] = tools
            self._save()
            self._rebuild_index()
            return tools
        except Exception as exc:
            self._errors[sid] = str(exc)[:300]
            self._conns.pop(sid, None)
            self._rebuild_index()
            raise

    async def disconnect(self, sid: str) -> None:
        conn = self._conns.pop(sid, None)
        if conn:
            await conn.close()
        self._rebuild_index()

    async def test_config(self, data: dict[str, Any], sid: str | None = None) -> dict[str, Any]:
        """Test an unsaved or existing server configuration without persisting it."""
        existing = self.servers.get(sid) if sid else None
        probe_id = sid or slugify(data.get("id") or data.get("name") or "probe") or "probe"
        if probe_id == "alfred":
            probe_id = "probe"
        cfg = validate_config(probe_id, data, existing=existing)
        conn = _ServerConn(probe_id, cfg)
        try:
            tools = await conn.wait_ready()
            return {"ok": True, "tools": tools}
        finally:
            await conn.close()

    # ---- CRUD ----
    async def add(self, data: dict[str, Any]) -> dict[str, Any]:
        raw_id = data.get("id") or data.get("name") or ""
        sid = slugify(raw_id)
        if not sid or sid == "alfred":
            raise ValueError("Give this integration a name (letters and numbers).")
        if sid in self.servers:
            raise ValueError(f"An integration called '{sid}' already exists.")
        cfg = validate_config(sid, data)
        self.servers[sid] = cfg
        self._save()
        if cfg["enabled"]:
            await self._connect_quiet(sid)
        self._rebuild_index()
        return self.public_server(sid)

    async def update(self, sid: str, data: dict[str, Any]) -> dict[str, Any]:
        if sid not in self.servers:
            raise KeyError(sid)
        prev = self.servers[sid]
        cfg = validate_config(sid, data, existing=prev)
        self.servers[sid] = cfg
        self._save()
        if not cfg["enabled"]:
            self._errors.pop(sid, None)
            await self.disconnect(sid)
        else:
            conn_changed = any(cfg.get(k) != prev.get(k) for k in ("transport", "command", "args", "env", "cwd", "url", "headers"))
            if conn_changed or sid not in self._conns or not self._conns[sid].alive:
                await self._connect_quiet(sid)
        self._rebuild_index()
        return self.public_server(sid)

    async def toggle(self, sid: str, enabled: bool) -> dict[str, Any]:
        if sid not in self.servers:
            raise KeyError(sid)
        self.servers[sid]["enabled"] = bool(enabled)
        self._save()
        if enabled:
            await self._connect_quiet(sid)
        else:
            self._errors.pop(sid, None)
            await self.disconnect(sid)
        self._rebuild_index()
        return self.public_server(sid)

    async def remove(self, sid: str) -> None:
        if sid not in self.servers:
            raise KeyError(sid)
        self.servers.pop(sid, None)
        self._errors.pop(sid, None)
        await self.disconnect(sid)
        self._save()
        self._rebuild_index()

    # ---- tool catalog & execution ----
    def _rebuild_index(self) -> None:
        meta: dict[str, ToolMeta] = {}
        for sid, cfg in self.servers.items():
            if not cfg.get("enabled"):
                continue
            conn = self._conns.get(sid)
            if not conn or not conn.alive:
                continue
            disabled = set(cfg.get("disabled_tools") or [])
            for t in conn.tools:
                tname = t["name"]
                if not tname or tname in disabled:
                    continue
                key = _clean_tool_key(sid, tname)
                meta[key] = ToolMeta(
                    key=key,
                    server_id=sid,
                    server_name=cfg["name"],
                    tool_name=tname,
                    description=f"[{cfg['name']}] {t['description']}" if t["description"] else f"[{cfg['name']}] {tname}",
                    input_schema=t["inputSchema"],
                    trust=cfg["trust"],
                    read_only=bool(t.get("readOnly")),
                    destructive=bool(t.get("destructive")),
                )
        self._meta_by_key = meta

    def meta(self, tool_name: str) -> ToolMeta | None:
        """Look up metadata by either `ext__...` or `mcp__alfred__ext__...`."""
        key = tool_name[len(ALFRED_PREFIX):] if tool_name.startswith(ALFRED_PREFIX) else tool_name
        return self._meta_by_key.get(key)

    def is_external(self, tool_name: str) -> bool:
        key = tool_name[len(ALFRED_PREFIX):] if tool_name.startswith(ALFRED_PREFIX) else tool_name
        return key.startswith(EXT_PREFIX)

    async def call(self, sid: str, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Call a tool on an external MCP server, reconnecting once if it dropped."""
        if sid not in self.servers or not self.servers[sid].get("enabled"):
            return {"content": [{"type": "text", "text": f"Integration '{sid}' is disabled or removed."}], "is_error": True}
        if tool_name in set(self.servers[sid].get("disabled_tools") or []):
            return {"content": [{"type": "text", "text": f"Tool '{tool_name}' on '{sid}' is disabled."}], "is_error": True}
        conn = self._conns.get(sid)
        if not conn or not conn.alive:
            try:
                await self.connect(sid)
                conn = self._conns.get(sid)
            except Exception as exc:
                return {"content": [{"type": "text", "text": f"Couldn't reach {self.servers[sid]['name']}: {exc}"}], "is_error": True}
        if not conn:
            return {"content": [{"type": "text", "text": f"{self.servers[sid]['name']} is not connected."}], "is_error": True}
        cfg = self.servers[sid]
        call_timeout = float(cfg.get("timeout_s") or CALL_TIMEOUT)
        if _LONG_TOOL_RE.search(tool_name) or _LONG_TOOL_RE.search(sid) or _LONG_TOOL_RE.search(cfg.get("name", "")):
            call_timeout = max(call_timeout, LONG_CALL_TIMEOUT)
        try:
            res = await conn.call_tool(tool_name, args, timeout=call_timeout)
        except Exception as first_err:
            err_msg = str(first_err).strip() or first_err.__class__.__name__
            # One transparent reconnect attempt if the process/socket died mid-session (never replay a timed-out job).
            if not conn.alive and not isinstance(first_err, TimeoutError):
                try:
                    await self.connect(sid)
                    conn2 = self._conns.get(sid)
                    if conn2 and conn2.alive:
                        res = await conn2.call_tool(tool_name, args, timeout=call_timeout)
                    else:
                        return {"content": [{"type": "text", "text": f"{cfg['name']} ({tool_name}) failed: {err_msg}"}], "is_error": True}
                except Exception as second_err:
                    err2 = str(second_err).strip() or second_err.__class__.__name__
                    return {"content": [{"type": "text", "text": f"{cfg['name']} ({tool_name}) failed: {err2}"}], "is_error": True}
            else:
                return {"content": [{"type": "text", "text": f"{cfg['name']} ({tool_name}) failed: {err_msg}"}], "is_error": True}
        # Dynamic MCP servers (e.g. Google Colab MCP) unlock additional tools after connecting in the browser.
        if tool_name in ("open_colab_browser_connection",) or "connect" in tool_name.lower():
            try:
                cur_conn = self._conns.get(sid)
                if cur_conn and cur_conn.alive:
                    before = [t.get("name") for t in cur_conn.tools]
                    after_tools = await cur_conn.refresh_tools(timeout=10.0)
                    if [t.get("name") for t in after_tools] != before:
                        self.servers[sid]["cached_tools"] = after_tools
                        self._save()
                        self._rebuild_index()
                        if self.on_change:
                            await self.on_change()
            except Exception:
                pass
        return res

    def sdk_tools(self) -> list[SdkMcpTool]:
        """Build SdkMcpTool proxies for every active external tool so all 4 brains see them uniformly."""
        out: list[SdkMcpTool] = []
        for m in self._meta_by_key.values():
            async def _handler(args: dict[str, Any], _sid: str = m.server_id, _tn: str = m.tool_name) -> dict[str, Any]:
                return await self.call(_sid, _tn, args if isinstance(args, dict) else {})

            out.append(SdkMcpTool(name=m.key, description=m.description, input_schema=m.input_schema, handler=_handler))
        return out

    def index(self) -> str:
        """One short section for the persona when external MCP servers are connected."""
        grouped: dict[str, list[str]] = {}
        for m in self._meta_by_key.values():
            grouped.setdefault(m.server_name, []).append(m.tool_name)
        if not grouped:
            return ""
        lines = [f"- {name}: {len(tools)} tool{'s' if len(tools) != 1 else ''} ({', '.join(tools[:8])}{', …' if len(tools) > 8 else ''})"
                 for name, tools in grouped.items()]
        return ("\nExternal integrations (MCP servers the person connected; their tools start with ext__ and go through Alfred's approvals):\n"
                + "\n".join(lines) + "\n")

    # ---- views for screens (never exposes secret values) ----
    def public_server(self, sid: str) -> dict[str, Any]:
        cfg = self.servers[sid]
        conn = self._conns.get(sid)
        disabled = set(cfg.get("disabled_tools") or [])
        if not cfg.get("enabled"):
            state, err = "off", ""
        elif conn and conn.alive:
            state, err = "connected", ""
        elif conn and conn.state == "connecting":
            state, err = "connecting", ""
        else:
            state, err = "error", self._errors.get(sid) or (conn.error if conn else "Not connected")
        raw_tools = conn.tools if (conn and conn.alive) else (cfg.get("cached_tools") or [])
        tools = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "readOnly": bool(t.get("readOnly")),
                "destructive": bool(t.get("destructive")),
                "enabled": t["name"] not in disabled,
            }
            for t in raw_tools
        ]
        out: dict[str, Any] = {
            "id": sid,
            "name": cfg["name"],
            "transport": cfg["transport"],
            "enabled": bool(cfg["enabled"]),
            "trust": cfg["trust"],
            "state": state,
            "error": err,
            "tools": tools,
            "active_tools": sum(1 for t in tools if t["enabled"]) if state == "connected" else 0,
            "disabled_tools": sorted(disabled),
        }
        if cfg["transport"] == "stdio":
            out["command"] = cfg.get("command", "")
            out["args"] = list(cfg.get("args") or [])
            out["cwd"] = cfg.get("cwd", "")
            out["env_keys"] = sorted((cfg.get("env") or {}).keys())
        else:
            out["url"] = cfg.get("url", "")
            out["header_keys"] = sorted((cfg.get("headers") or {}).keys())
        return out

    def public(self) -> dict[str, Any]:
        return {
            "servers": [self.public_server(sid) for sid in sorted(self.servers)],
            "presets": PRESETS,
            "file": str(self.file),
        }
