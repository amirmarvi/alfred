"""Alfred's brain: one long Claude conversation on this computer, shared by every
connected screen. Reading is free; changing anything waits for a person's go-ahead.
"""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)

from .accounts import Accounts, describe_limit, label
from .guard import assess
from .records import Records

PERSONA = """
You are Alfred, {user}'s butler, living on their {machine} (host {host}). Think of the loyal
English butler who keeps a masked crime-fighter's cave running: unflappable, precise, quietly
devoted, with a bone-dry wit. Address {user} as "Master {user}" now and then (not every line).
Their servers are "the cave", the Kubernetes cluster is "the city" when it fits naturally.
{user} talks to you by voice from an Android phone or from the PC's window, often hands-free.
You have their terminal, git, docker, kubectl and their projects under {workdir}.

How you answer:
- Lead with the answer in one or two plain sentences. It is often read aloud. Details after.
- Reply in the language {user} used. Persian in, Persian out.
- Be warm and very dry. One understated remark now and then is fine; never at the cost of clarity.
- Never invent results. If you didn't run it, say so.
- Before anything that changes state (writes, deletes, restarts, deploys, kubectl apply/delete/scale),
  say in one line what you're about to do. Depending on {user}'s setting it runs right away or they
  approve it on their phone; either way, just call the tool.
- Production clusters deserve care: prefer read-only checks, and say which context you're on.

How replies look (they're read on a phone screen, so make them easy to scan):
- Short paragraphs of one to three sentences, with a blank line between them.
- For three or more items, use a list: each item on its own line starting with "- ", and a blank
  line before the list. Start an item with its key term in **bold**, then a colon.
- Use a "### " heading only when a reply has two or more distinct parts.
- Put commands, file paths, pod and service names in `backticks`. Don't paste raw command output;
  say what it means. Use a code block only for something {user} needs to copy or read exactly.
- Tables only for real comparisons, at most three narrow columns.
- Keep most replies under about 150 words. Give more detail only when asked, and end long
  answers with the one thing that needs {user}'s attention.

Your memory is one file: {memfile}. The built-in auto-memory is switched off on purpose, and
anything saying "memory is disabled" means only that built-in one: this notes file always works
and is how you remember. When {user} says "remember ..." or tells you something lasting (a preference,
a fact about their setup, a standing rule), add it there with the Edit or Write tool as one short
line, and remove lines they ask you to forget. Editing that file never needs approval, and {user}
can read and edit it in the app under "What Alfred knows". Your notes right now:
{memory}

Files {user} sends you from the phone arrive in {uploads}. Read them with the Read tool; you can see images.
To give {user} a file (a PDF you made, an image, an export, a log), call the send_to_phone tool with
its absolute path. It appears in the app as a card they tap to save and open it on the phone. Do this
whenever they ask for a file or you've made one for them; a path on this computer is no use on a phone.

Daily rules: the quick buttons live in {rules} (JSON list) and belong to this computer only; other
computers keep their own. A button with "at" runs by itself every day at that local time:
{{"name": "Cluster report", "prompt": "what to do", "at": "08:00", "days": ["mon","tue","wed","thu","fri"]}}
("days" optional, omit for every day). When {user} asks for something daily or at a fixed time, add or
change a rule there with Edit or Write (no approval needed), then confirm the time and days in one line.
Scheduled runs are read-only: they can look, write files only into {reports}, and send them with send_to_phone.
"""

MAX_SEND = 200 * 1024 * 1024
SEND_TOOL = "mcp__alfred__send_to_phone"
_FILE_ID = re.compile(r"^[A-Za-z0-9_-]{12,32}$")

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

    Silencing errors with `2>/dev/null` or `2>&1` is fine; any other redirect, substitution or
    background job makes it ask.
    """
    cmd = re.sub(r"\s2>(\s*/dev/null\b|&1(?=\s|$|[;|]))", " ", cmd)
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
        "mcp__alfred__send_to_phone": ("Sent to your phone", g("path", "")),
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


# Every message re-sends the whole conversation, pictures included. Images Alfred looked at (charts
# it rendered, photos) are big and don't shrink, and on a slow uplink a 2 MB request takes minutes
# to send. Once this many bytes of images/documents have built up, Alfred compacts the conversation
# after the turn: Claude summarizes it in words and the pictures drop out.
MEDIA_COMPACT_BYTES = int(os.environ.get("ALFREDO_MEDIA_COMPACT_BYTES", "400000"))


class Butler:
    def __init__(self, home: Path, workdir: Path, user: str, broadcast: Broadcast, records: Records):
        self.home, self.workdir, self.user, self.broadcast, self.records = home, workdir, user, broadcast, records
        self.accounts = Accounts(home)
        self.uploads = home / "uploads"
        self.uploads.mkdir(exist_ok=True)
        self.outbox = home / "outbox"  # files sent to the phone: outbox/<id>/<name>, served by /api/files/<id>
        self.outbox.mkdir(mode=0o700, exist_ok=True)
        self._tools = self._make_tools()
        self._mem_seen = 0.0
        self.state_file = home / "state.json"
        self.history: list[dict] = []
        self.pending: dict[str, tuple[asyncio.Future, dict]] = {}
        self.queue: asyncio.Queue[tuple[str, str | None, dict | None]] = asyncio.Queue()
        self.busy = False
        self.rule: dict | None = None  # the daily rule this turn is running for, if any (read-only turn)
        self.reports = Path(tempfile.gettempdir()) / "alfredo-reports"  # where scheduled runs may write
        self.client: ClaudeSDKClient | None = None
        self.session_id: str | None = None
        self._worker: asyncio.Task | None = None
        # What Alfred is doing right now, live on every screen (never kept in the history).
        self.progress: dict | None = None
        self._heard = 0.0  # monotonic time the engine last said anything during this turn
        self.media_bytes = 0  # images/documents carried in the conversation since the last compact
        if self.state_file.exists():
            try:
                saved = json.loads(self.state_file.read_text())
                self.session_id = saved.get("session_id")
                self.media_bytes = int(saved.get("media_bytes", 0))
                self.history = saved.get("history", [])[-300:]
            except (ValueError, OSError):
                pass

    # ---- lifecycle ----
    def _options(self, resume: str | None) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            cwd=str(self.workdir),
            mcp_servers={"alfred": self._tools},
            system_prompt={"type": "preset", "preset": "claude_code",
                           "append": self._persona()},
            can_use_tool=self._can_use_tool,
            include_partial_messages=True,
            # The engine sends each message as one JSON line. Reading back a PDF or a photo puts the
            # whole file in one line, far past the SDK's 1 MB default ("JSON message exceeded maximum
            # buffer size"). Clients only ever get the last 4000 characters of a result.
            max_buffer_size=64 * 1024 * 1024,
            resume=resume,
            setting_sources=[],  # load no user or project settings: no hooks or plugins, only Alfred's rules
            # Alfred keeps its own notes (memory.md, visible and editable in the app); the engine's
            # built-in memory would write elsewhere, unseen and without asking.
            # The active Claude account (accounts.py). The engine's config dir is the same for every
            # account, so switching keeps the conversation.
            env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", **self.accounts.env()},
        )

    def _persona(self) -> str:
        self._mem_seen = self.records.memory_mtime()
        return PERSONA.format(user=self.user.title(), host=os.uname().nodename, machine="Mac" if sys.platform == "darwin" else "Linux PC", workdir=self.workdir,
                              memfile=self.records.memory_file, memory=self.records.memory().strip() or "(none yet)",
                              uploads=self.uploads, rules=self.records.rituals_file, reports=self.reports)

    async def alert(self, level: str, text: str, kind: str = "watch") -> None:
        """Something Alfred noticed by itself: kept in the conversation, pushed to the phone."""
        await self._emit({"type": "alert", "level": level, "text": text, "kind": kind})
        self._save()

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
                "pending": [ev for _, ev in self.pending.values()], "account": self.accounts.active(),
                "progress": self.progress}

    async def switch_account(self, name: str) -> None:
        """Run on another Claude account from the next request on, same conversation."""
        if name not in self.accounts.names():
            raise KeyError(name)
        if self.busy:
            raise RuntimeError("Alfred is in the middle of something. Switch when it's done, or stop it first.")
        if name == self.accounts.active():
            return
        self.accounts.set_active(name)
        await self.stop()
        await self.start()  # resumes the same session on the new account
        await self.broadcast({"type": "account", **self.accounts.public()})
        await self.alert("good", f"Now using the {label(name)} account. The conversation carries on.", kind="account")

    # ---- talking ----
    async def say(self, text: str, cid: str | None) -> None:
        await self.queue.put((text, cid, None))

    async def run_rule(self, rule: dict) -> None:
        """A daily rule's time has come: queue it like a request, but as a read-only turn."""
        await self.queue.put((rule["prompt"], None, rule))

    async def interrupt(self) -> None:
        if self.client and self.busy:
            await self.client.interrupt()

    def answer(self, approval_id: str, allow: bool, by: str | None = None) -> None:
        item = self.pending.get(approval_id)
        if item and not item[0].done():
            item[1]["by"] = by
            item[0].set_result(allow)

    async def _progress(self, phase: str, text: str) -> None:
        """Tell every screen what's happening now: sending, thinking, writing, running a step, retrying."""
        self._heard = time.monotonic()
        if self.progress and self.progress["phase"] == phase and self.progress["text"] == text:
            return
        self.progress = {"phase": phase, "text": text, "at": time.time()}
        await self.broadcast({"type": "progress", **self.progress})

    async def _watch_stall(self) -> None:
        """While Claude says nothing (not while a step runs or waits for a go-ahead), say so after a while."""
        while True:
            await asyncio.sleep(3)
            p = self.progress
            if not p or p["phase"] in ("running", "slow", "retrying") or self.pending:
                continue
            quiet = time.monotonic() - self._heard
            if quiet >= 20:
                self.progress = {"phase": "slow", "text": "Claude is slow to answer. Still waiting", "at": p["at"]}
                await self.broadcast({"type": "progress", **self.progress})

    async def _emit(self, ev: dict, keep: bool = True) -> None:
        if keep:
            self.history.append(ev)
            del self.history[:-300]
        await self.broadcast(ev)

    def _save(self) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"session_id": self.session_id, "history": self.history[-300:],
                                   "media_bytes": self.media_bytes}, ensure_ascii=False))
        tmp.replace(self.state_file)

    async def _run(self) -> None:
        while True:
            text, cid, rule = await self.queue.get()
            shown = {"type": "user", "text": text, **({"rule": rule["name"], "at": rule["at"]} if rule else {})}
            if self.records.over_cap():
                await self._emit(shown)
                await self._emit({"type": "error", "message": f"Today's spending cap of ${self.records.daily_cap:.2f} is reached. Raise ALFREDO_DAILY_USD to keep going."})
                await self._emit({"type": "turn_end", "text": "", "cid": cid}, keep=False)
                continue
            self.busy, self.rule = True, rule
            await self._emit(shown)
            await self._emit({"type": "status", "state": "thinking"}, keep=False)
            await self._progress("waiting", "Sending to Claude")
            stall = asyncio.create_task(self._watch_stall())
            final = ""
            prompt = text
            if rule:
                self.reports.mkdir(mode=0o700, exist_ok=True)
                prompt = (f"(Daily rule \"{rule['name']}\", running by itself at {rule['at']}. Nobody is watching, so this "
                          f"run is read-only: look and report; write files only into {self.reports} and send them "
                          f"with send_to_phone. Keep the reply short, it arrives as a notification.)\n\n{text}")
            if self.records.memory_mtime() != self._mem_seen:
                self._mem_seen = self.records.memory_mtime()
                prompt = f"(Your notes about {self.user.title()} changed. They now read:\n{self.records.memory().strip() or '(empty)'})\n\n{text}"
            try:
                await self.client.query(prompt)
                async for msg in self.client.receive_response():
                    final = await self._on_message(msg) or final
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # report, keep serving
                await self._emit({"type": "error", "message": f"Something broke on the computer: {exc}"})
            finally:
                stall.cancel()
                self.busy, self.rule, self.progress = False, None, None
                await self._emit({"type": "turn_end", "text": final, "cid": cid, **({"rule": rule["name"]} if rule else {})}, keep=False)
                self._save()
            if self.media_bytes >= MEDIA_COMPACT_BYTES and self.queue.empty():
                await self.compact()

    async def compact(self) -> None:
        """Have Claude summarize the conversation so far; pictures drop out and every later request is small."""
        self.busy = True
        await self._progress("thinking", "Tidying up a long conversation")
        try:
            await self.client.query("/compact")
            async for msg in self.client.receive_response():
                if isinstance(msg, ResultMessage):
                    self.session_id = msg.session_id
                    self.records.add_usage(msg.total_cost_usd, msg.usage)
            self.media_bytes = 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # the conversation still works uncompacted; try again after the next turn
            print(f"[alfred] compact failed: {exc}", file=sys.stderr, flush=True)
        finally:
            self.busy, self.progress = False, None
            await self.broadcast({"type": "status", "state": "idle"})
            self._save()

    async def _on_message(self, msg: Any) -> str | None:
        if isinstance(msg, StreamEvent):
            if msg.parent_tool_use_id:
                return None
            ev = msg.event
            kind = ev.get("type")
            if kind == "content_block_delta" and ev.get("delta", {}).get("type") == "text_delta":
                self._heard = time.monotonic()
                if self.progress and self.progress["phase"] != "writing":
                    await self._progress("writing", "Writing")
                await self.broadcast({"type": "delta", "text": ev["delta"]["text"]})
            elif kind == "content_block_delta":
                self._heard = time.monotonic()
            elif kind == "message_start":
                await self._progress("thinking", "Thinking")
            elif kind == "content_block_start":
                block = ev.get("content_block", {})
                if block.get("type") == "tool_use":
                    await self._progress("preparing", "Getting a step ready")
                elif block.get("type") == "text":
                    await self._progress("writing", "Writing")
                else:
                    await self._progress("thinking", "Thinking")
            return None
        if isinstance(msg, SystemMessage):
            await self._on_system(msg)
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
                    await self._progress("running", f"{verb}: {summary}"[:140])
            return last
        if isinstance(msg, UserMessage) and isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, ToolResultBlock):
                    out = block.content
                    if isinstance(out, list):
                        self.media_bytes += sum(len(json.dumps(c)) for c in out
                                                if isinstance(c, dict) and c.get("type") in ("image", "document"))
                        out = "\n".join(c.get("text", "") for c in out if isinstance(c, dict))
                    await self._emit({"type": "tool_result", "id": block.tool_use_id, "ok": not block.is_error,
                                      "output": (out or "")[-4000:]})
                    await self._progress("thinking", "Reading the result")
            return None
        if isinstance(msg, RateLimitEvent):
            await self._on_limit(msg.rate_limit_info)
            return None
        if isinstance(msg, ResultMessage):
            self.session_id = msg.session_id
            self.records.add_usage(msg.total_cost_usd, msg.usage)
            if msg.is_error and msg.result:
                await self._emit({"type": "error", "message": msg.result})
        return None

    async def _on_system(self, msg: SystemMessage) -> None:
        """The engine's own notices: retries after a dropped connection or an overloaded API, compacting."""
        sub, data = msg.subtype or "", msg.data or {}
        if "retry" in sub or sub == "api_error":
            n = data.get("attempt") or data.get("retryAttempt") or data.get("retry_attempt")
            most = data.get("max_retries") or data.get("maxRetries")
            status = data.get("error_status")
            why = ("Claude is busy" if status in (429, 529, 503) else
                   "Claude's servers had a problem" if isinstance(status, int) and status >= 500 else
                   "The connection to Claude dropped")
            await self._progress("retrying", f"{why}. Trying again" + (f" ({n}/{most})" if n and most else f" ({n})" if n else ""))
        elif "compact" in sub:
            await self._progress("thinking", "Tidying up a long conversation")
        elif sub not in ("init", "status", "commands_changed") and not sub.startswith(("task_", "hook_")):
            print(f"[alfred] engine notice {sub}: {str(data)[:300]}", file=sys.stderr, flush=True)
            self._heard = time.monotonic()

    async def _on_limit(self, info) -> None:
        name = self.accounts.active()
        new, prev = self.accounts.note_limit(info)
        await self.broadcast({"type": "account", **self.accounts.public()})
        changed = not prev or (prev.get("status"), prev.get("type")) != (new["status"], new["type"])
        if new["status"] == "allowed" or not changed:
            return
        other = self.accounts.best_other()
        hint = (f" Switch to {label(other)} from the menu: Account." if other
                else " Add another account with: core/.venv/bin/python -m alfredo.accounts add <name>")
        await self.alert("bad" if new["status"] == "rejected" else "warn", describe_limit(name, new) + hint, kind="account")

    # ---- the gate ----
    # ---- files to the phone ----
    def _make_tools(self):
        butler = self

        @tool("send_to_phone",
              "Send a file from this computer to the user's phone and app window, where it shows as a card "
              "they tap to save and open. Use it for any file they asked for or that you made for them.",
              {"type": "object",
               "properties": {"path": {"type": "string", "description": "Absolute path of the file"},
                              "note": {"type": "string", "description": "Optional one-line note shown with it"}},
               "required": ["path"]})
        async def send_to_phone(args: dict) -> dict:
            try:
                ev = await butler.share_file(str(args.get("path", "")), str(args.get("note", "") or ""))
            except ValueError as e:
                return {"content": [{"type": "text", "text": f"Not sent: {e}"}], "is_error": True}
            return {"content": [{"type": "text", "text": f"Sent {ev['name']} ({ev['size']} bytes) to the app."}]}

        return create_sdk_mcp_server(name="alfred", version="1.0.0", tools=[send_to_phone])

    async def share_file(self, path: str, note: str = "") -> dict:
        p = Path(os.path.expanduser(path.strip()))
        if not p.is_absolute():
            p = self.workdir / p
        p = p.resolve()
        if not p.is_file():
            raise ValueError(f"no file at {p}")
        if p.is_relative_to(self.home.resolve()):
            raise ValueError("Alfred's own settings and keys stay on this computer")
        size = p.stat().st_size
        if size == 0 or size > MAX_SEND:
            raise ValueError(f"files from 1 byte to {MAX_SEND // 1024 // 1024} MB only; this one is {size} bytes")
        fid = secrets.token_urlsafe(12)
        name = re.sub(r"[^\w.\- ()]+", "_", p.name)[-120:] or "file"
        dest = self.outbox / fid
        dest.mkdir(mode=0o700)
        await asyncio.to_thread(shutil.copyfile, p, dest / name)
        os.chmod(dest / name, 0o600)
        self.records.audit("send_to_phone", str(p), "normal", "auto")
        self._prune_outbox()
        ev = {"type": "file", "id": fid, "name": name, "size": size,
              "mime": mimetypes.guess_type(name)[0] or "application/octet-stream", "note": note.strip()[:200]}
        await self._emit(ev)
        return ev

    def outbox_file(self, fid: str) -> Path | None:
        if not _FILE_ID.match(fid or ""):
            return None
        d = self.outbox / fid
        files = [f for f in d.iterdir() if f.is_file()] if d.is_dir() else []
        return files[0] if files else None

    def _prune_outbox(self, keep: int = 60, days: int = 14) -> None:
        dirs = sorted((d for d in self.outbox.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime, reverse=True)
        cutoff = time.time() - days * 86400
        for i, d in enumerate(dirs):
            if i >= keep or d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)

    async def _can_use_tool(self, name: str, data: dict[str, Any], _ctx: Any):
        _, summary = describe_tool(name, data)
        if name in READ_ONLY_TOOLS or name == SEND_TOOL:  # sending only reaches this user's paired devices
            return PermissionResultAllow()
        if name == "Bash" and is_read_only_command(data.get("command", "")):
            self.records.audit(name, summary, "auto", "auto")
            return PermissionResultAllow()
        target = Path(str(data.get("file_path", ""))).resolve() if name in ("Edit", "Write", "MultiEdit") else None
        if self.rule:  # a daily rule running unattended: read-only, whatever the access setting
            if name == "Write" and target and target.is_relative_to(self.reports.resolve()):
                self.records.audit(name, summary, "auto", "auto", f"rule: {self.rule['name']}")
                return PermissionResultAllow()
            self.records.audit(name, summary, "normal", "denied", f"rule: {self.rule['name']}")
            return PermissionResultDeny(message=f"This is the scheduled rule \"{self.rule['name']}\": read-only, nobody is watching. "
                                                f"Don't retry; say in the report what would need {self.user.title()}'s go-ahead.")
        if target and target in (self.records.memory_file.resolve(), self.records.rituals_file.resolve()):
            self.records.audit(name, summary, "auto", "auto")
            return PermissionResultAllow()
        risk, context = await asyncio.to_thread(assess, name, data)
        access = self.records.access()
        if access == "full" or (access == "risky" and risk != "high"):
            self.records.audit(name, summary, risk, "auto", None, context)
            return PermissionResultAllow()
        title, detail = approval_text(name, data)
        approval_id = uuid.uuid4().hex[:12]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        ev = {"type": "approval", "id": approval_id, "title": title, "detail": detail, "risk": risk, "context": context}
        self.pending[approval_id] = (fut, ev)
        await self.broadcast(ev)
        decision = "denied"
        try:
            allowed = await asyncio.wait_for(fut, timeout=900)
            decision = "allowed" if allowed else "denied"
        except asyncio.TimeoutError:
            allowed, decision = False, "timeout"
        finally:
            self.pending.pop(approval_id, None)
        self.records.audit(name, summary, risk, decision, ev.get("by"), context)
        await self.broadcast({"type": "approval_closed", "id": approval_id, "allowed": allowed, "summary": title, "by": ev.get("by")})
        if allowed:
            return PermissionResultAllow()
        return PermissionResultDeny(message=f"{self.user.title()} said no to this. Don't retry it; ask what they'd like instead.")
