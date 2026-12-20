"""Alfredo's brain: one long Claude conversation on this computer, shared by every
connected screen. Reading is free; changing anything waits for a person's go-ahead.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

PERSONA = """
You are Alfredo, {user}'s personal butler, living on their Linux PC (host {host}).
{user} talks to you by voice from an Android phone or from the PC's window, often hands-free.
You have their terminal, git, docker, kubectl and their projects under {workdir}.

How you answer:
- Lead with the answer in one or two plain sentences. It is often read aloud. Details after.
- Reply in the language {user} used. Persian in, Persian out.
- Be warm and a little dry. One light joke now and then is fine; never at the cost of clarity.
- Never invent results. If you didn't run it, say so.
- Before anything that changes state (writes, deletes, restarts, deploys, kubectl apply/delete/scale),
  say in one line what you're about to do. {user} approves it on their phone.
- Production clusters deserve care: prefer read-only checks, and say which context you're on.
"""

# Tools that only look. Everything else asks.
READ_ONLY_TOOLS = {"Read", "Glob", "Grep", "LS", "WebSearch", "WebFetch", "TodoWrite", "NotebookRead", "BashOutput", "ListMcpResourcesTool"}

_SAFE_CMD = re.compile(
    r"""^(ls|pwd|cat|head|tail|wc|grep|rg|du|df|free|uptime|whoami|hostname|date|uname|ps|ss|lsblk|which|stat|file|tree|nproc|id
        |ip\s+(a|addr|r|route|link)\b
        |journalctl\b(?!.*--(vacuum|rotate|flush))
        |systemctl\s+(status|is-active|is-enabled|list-units|list-timers)\b
        |docker\s+(ps|images|logs|inspect|version|info|stats\s+--no-stream)\b
        |docker\s+compose\s+(ps|logs|config)\b
        |kubectl\s+(get|describe|logs|top|version|explain|api-resources|cluster-info|auth\s+can-i|config\s+(current-context|get-contexts))\b
        |helm\s+(list|ls|status|get|history)\b
        |git\s+(status|log|diff|show|branch|remote|rev-parse|blame|describe|tag\s*$|stash\s+list)\b
        |find\b(?!.*-(exec|execdir|delete|ok|fprint))
        )""",
    re.X,
)
_PIPE_OK = re.compile(r"^(grep|rg|head|tail|wc|sort|uniq|cut|column|jq|less|tr)\b")


def is_read_only_command(cmd: str) -> bool:
    """True when every command in a `;`/`&&` chain is plainly read-only (pipes into filters allowed).

    Silencing errors with `2>/dev/null` is fine; any other redirect, substitution or
    background job makes it ask.
    """
    cmd = re.sub(r"\s2>\s*/dev/null\b", " ", cmd)
    if re.search(r"[`$<>]|\|\||(?<!&)&(?!&)", cmd):
        return False
    for part in re.split(r"\s*(?:&&|;|\n)\s*", cmd.strip()):
        if not part:
            continue
        segments = [s.strip() for s in part.split("|")]
        if not segments[0] or not _SAFE_CMD.match(segments[0]):
            return False
        if not all(_PIPE_OK.match(s) for s in segments[1:]):
            return False
    return True


def describe_tool(name: str, data: dict[str, Any]) -> tuple[str, str]:
    """(verb, short summary) for the conversation's margin notes."""
    g = data.get
    table = {
        "Bash": ("Ran", g("command", "")),
        "Read": ("Read", g("file_path", "")),
        "Edit": ("Edited", g("file_path", "")),
        "MultiEdit": ("Edited", g("file_path", "")),
        "Write": ("Wrote", g("file_path", "")),
        "Grep": ("Searched for", g("pattern", "")),
        "Glob": ("Looked for", g("pattern", "")),
        "WebSearch": ("Searched the web for", g("query", "")),
        "WebFetch": ("Opened", g("url", "")),
        "Task": ("Asked a helper to", g("description", "")),
        "TodoWrite": ("Updated the plan", ""),
    }
    verb, summary = table.get(name, ("Used", name))
    return verb, str(summary)[:400]


def approval_text(name: str, data: dict[str, Any]) -> tuple[str, str]:
    if name == "Bash":
        title = data.get("description") or "Run a command on your computer"
        return title, data.get("command", "")
    if name in ("Edit", "MultiEdit"):
        return f"Change {Path(data.get('file_path', 'a file')).name}", data.get("file_path", "") + "\n\n" + str(data.get("new_string", ""))[:1500]
    if name == "Write":
        return f"Write {Path(data.get('file_path', 'a file')).name}", data.get("file_path", "") + "\n\n" + str(data.get("content", ""))[:1500]
    return f"Use {name}", json.dumps(data, indent=2, ensure_ascii=False)[:2000]


Broadcast = Callable[[dict], Awaitable[None]]


class Butler:
    def __init__(self, home: Path, workdir: Path, user: str, broadcast: Broadcast):
        self.home, self.workdir, self.user, self.broadcast = home, workdir, user, broadcast
        self.state_file = home / "state.json"
        self.history: list[dict] = []
        self.pending: dict[str, tuple[asyncio.Future, dict]] = {}
        self.queue: asyncio.Queue[tuple[str, str | None]] = asyncio.Queue()
        self.busy = False
        self.client: ClaudeSDKClient | None = None
        self.session_id: str | None = None
        self._worker: asyncio.Task | None = None
        if self.state_file.exists():
            try:
                saved = json.loads(self.state_file.read_text())
                self.session_id = saved.get("session_id")
                self.history = saved.get("history", [])[-300:]
            except (ValueError, OSError):
                pass

    # ---- lifecycle ----
    def _options(self, resume: str | None) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            cwd=str(self.workdir),
            system_prompt={"type": "preset", "preset": "claude_code",
                           "append": PERSONA.format(user=self.user.title(), host=os.uname().nodename, workdir=self.workdir)},
            can_use_tool=self._can_use_tool,
            include_partial_messages=True,
            resume=resume,
            setting_sources=[],  # load no user or project settings: no hooks or plugins, only Alfredo's rules
        )

    async def start(self) -> None:
        try:
            self.client = ClaudeSDKClient(options=self._options(self.session_id))
            await self.client.connect()
        except Exception:  # a stale session id must never stop the butler
            self.session_id = None
            self.client = ClaudeSDKClient(options=self._options(None))
            await self.client.connect()
        self._worker = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()
        if self.client:
            await self.client.disconnect()

    async def reset(self) -> None:
        for fut, _ in self.pending.values():
            if not fut.done():
                fut.set_result(False)
        await self.stop()
        self.session_id, self.history = None, []
        self._save()
        await self.broadcast({"type": "cleared"})
        self.client = ClaudeSDKClient(options=self._options(None))
        await self.client.connect()
        self._worker = asyncio.create_task(self._run())

    def snapshot(self) -> dict:
        return {"type": "hello", "user": self.user.title(), "history": self.history, "busy": self.busy,
                "pending": [ev for _, ev in self.pending.values()]}

    # ---- talking ----
    async def say(self, text: str, cid: str | None) -> None:
        await self.queue.put((text, cid))

    async def interrupt(self) -> None:
        if self.client and self.busy:
            await self.client.interrupt()

    def answer(self, approval_id: str, allow: bool) -> None:
        item = self.pending.get(approval_id)
        if item and not item[0].done():
            item[0].set_result(allow)

    async def _emit(self, ev: dict, keep: bool = True) -> None:
        if keep:
            self.history.append(ev)
            del self.history[:-300]
        await self.broadcast(ev)

    def _save(self) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"session_id": self.session_id, "history": self.history[-300:]}, ensure_ascii=False))
        tmp.replace(self.state_file)

    async def _run(self) -> None:
        while True:
            text, cid = await self.queue.get()
            self.busy = True
            await self._emit({"type": "user", "text": text})
            await self._emit({"type": "status", "state": "thinking"}, keep=False)
            final = ""
            try:
                await self.client.query(text)
                async for msg in self.client.receive_response():
                    final = await self._on_message(msg) or final
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # report, keep serving
                await self._emit({"type": "error", "message": f"Something broke on the computer: {exc}"})
            finally:
                self.busy = False
                await self._emit({"type": "turn_end", "text": final, "cid": cid}, keep=False)
                self._save()

    async def _on_message(self, msg: Any) -> str | None:
        if isinstance(msg, StreamEvent):
            if msg.parent_tool_use_id:
                return None
            ev = msg.event
            if ev.get("type") == "content_block_delta" and ev.get("delta", {}).get("type") == "text_delta":
                await self.broadcast({"type": "delta", "text": ev["delta"]["text"]})
            return None
        if isinstance(msg, AssistantMessage):
            if msg.parent_tool_use_id:
                return None
            last = None
            for block in msg.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    await self._emit({"type": "text", "text": block.text})
                    last = block.text
                elif isinstance(block, ToolUseBlock):
                    verb, summary = describe_tool(block.name, block.input)
                    await self._emit({"type": "tool", "id": block.id, "verb": verb, "summary": summary})
            return last
        if isinstance(msg, UserMessage) and isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, ToolResultBlock):
                    out = block.content
                    if isinstance(out, list):
                        out = "\n".join(c.get("text", "") for c in out if isinstance(c, dict))
                    await self._emit({"type": "tool_result", "id": block.tool_use_id, "ok": not block.is_error,
                                      "output": (out or "")[-4000:]})
            return None
        if isinstance(msg, ResultMessage):
            self.session_id = msg.session_id
            if msg.is_error and msg.result:
                await self._emit({"type": "error", "message": msg.result})
        return None

    # ---- the gate ----
    async def _can_use_tool(self, name: str, data: dict[str, Any], _ctx: Any):
        if name in READ_ONLY_TOOLS or (name == "Bash" and is_read_only_command(data.get("command", ""))):
            return PermissionResultAllow()
        title, detail = approval_text(name, data)
        approval_id = uuid.uuid4().hex[:12]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        ev = {"type": "approval", "id": approval_id, "title": title, "detail": detail}
        self.pending[approval_id] = (fut, ev)
        await self.broadcast(ev)
        try:
            allowed = await asyncio.wait_for(fut, timeout=900)
        except asyncio.TimeoutError:
            allowed = False
        finally:
            self.pending.pop(approval_id, None)
        await self.broadcast({"type": "approval_closed", "id": approval_id, "allowed": allowed, "summary": title})
        if allowed:
            return PermissionResultAllow()
        return PermissionResultDeny(message=f"{self.user.title()} said no to this. Don't retry it; ask what they'd like instead.")
