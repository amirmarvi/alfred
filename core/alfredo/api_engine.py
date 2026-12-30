"""Alfred on an OpenAI-style chat API: the free brain on alfred.vayudev.ir (the office cluster's model behind
the hub), and any other service that speaks the same API (OpenRouter, Groq, DeepSeek, a local Ollama).

Unlike Claude Code and Codex, a plain chat API has no tools of its own, so Alfred runs the loop here: the model
asks for a step (run a command, read, write or edit a file, or one of Alfred's own tools), the step goes through
Butler._can_use_tool under the same names Claude's tools have (Bash, Read, Write, Edit), so the gate, the
approvals and the margin notes are the same, and the result goes back to the model until it answers in words.

The conversation is kept here, one file per account (HOME/api-threads/<name>.json), and trimmed to fit the
model's context window (the free brain's is 16K tokens): the oldest whole exchanges drop out first, and long
tool output is cut before it's kept.
"""
from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from claude_agent_sdk import PermissionResultAllow

from .release import _tls

TOOL_PREFIX = "mcp__alfred__"
MAX_STEPS = 30            # model calls in one turn before Alfred stops and says so
KEEP_OUTPUT = 3000        # characters of a step's output the model gets (the screens get up to 4000)
REPLY_TOKENS = 2048       # room kept for the answer
IMAGE_TOKENS = 1600       # room kept per attached image (services count roughly 1-2K tokens each)
CHARS_PER_TOKEN = 3.0     # a cautious estimate: no tokenizer here, and Persian runs denser than English

API_NOTE = """
Answer in the language of the person's latest message: English in, English out; Persian in, Persian out.
Here you run on {model}, with these tools: run_command (a shell command on this computer), read_file, write_file,
edit_file, and Alfred's own tools (send_to_phone, reminders, other Alfreds, use_skill, make_document,
cluster_health, find_logs, screen_capture, desktop_context, clipboard, app_control, system_control, browser_inspect,
triggers_list, trigger_add, trigger_change, calendar_today, focus_mode, undo_list, undo_last). For a PDF, Word or Excel file always use make_document. Where these notes say the Read,
Edit or Write tool, use read_file, edit_file or write_file. Read before you change; keep commands short and
non-interactive (no editors, no pagers; add -y where a tool asks). Your context is small: look at the parts of
files and outputs you need (head, tail, grep, sed -n), not whole large files.
"""

OWN_TOOLS = [
    {"name": "run_command", "description": "Run a shell command (bash) on this computer, in the projects folder. Returns its output.",
     "parameters": {"type": "object", "properties": {
         "command": {"type": "string", "description": "The command line"},
         "description": {"type": "string", "description": "What it does, in a few plain words (shown when it needs approval)"},
         "timeout": {"type": "integer", "description": "Seconds before it's stopped, default 120, at most 600"}},
         "required": ["command"]}},
    {"name": "read_file", "description": "Read a text file. Returns numbered lines.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Absolute path, or relative to the projects folder"},
         "offset": {"type": "integer", "description": "First line, from 1"},
         "limit": {"type": "integer", "description": "How many lines, default 200"}},
         "required": ["path"]}},
    {"name": "write_file", "description": "Create or replace a file with this content.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                    "required": ["path", "content"]}},
    {"name": "edit_file", "description": "Replace one exact piece of text in a file with new text. old_text must occur exactly once.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "old_text": {"type": "string"},
                                                    "new_text": {"type": "string"}},
                    "required": ["path", "old_text", "new_text"]}},
]
CLAUDE_NAME = {"run_command": "Bash", "read_file": "Read", "write_file": "Write", "edit_file": "Edit"}


class ApiError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def language(text: str) -> str:
    """English or Persian, by the letters of the person's message (small models drift to the language before)."""
    fa = len(re.findall(r"[\u0600-\u06FF]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return "Persian" if fa > latin else "English"


def tokens(obj: Any) -> int:
    return int(len(json.dumps(obj, ensure_ascii=False)) / CHARS_PER_TOKEN) + 4


def fit(system: dict, history: list[dict], budget: int) -> list[dict]:
    """The newest part of the conversation that fits: whole exchanges (a user message and everything after it
    up to the next one), newest first. The current exchange is always kept, its oldest steps cut if need be."""
    starts = [i for i, m in enumerate(history) if m.get("role") == "user"] or [0]
    room = budget - tokens(system)
    keep_from = starts[-1]
    for s in reversed(starts[:-1]):
        if tokens(history[s:]) > room:
            break
        keep_from = s
    msgs = history[keep_from:]
    # Still too big (one long exchange): drop its oldest steps, keeping the question and the latest steps.
    while tokens(msgs) > room and len(msgs) > 2:
        cut = 1
        if msgs[cut].get("role") == "assistant":
            cut += 1
        while cut < len(msgs) and msgs[cut].get("role") == "tool":
            cut += 1
        if cut >= len(msgs):
            break
        msgs = [msgs[0], *msgs[cut:]]
    return [system, *msgs]


class ApiEngine:
    """Alfred's conversation on a chat API. Butler calls connect, turn, interrupt, compact and close."""

    def __init__(self, butler, name: str, conf: dict, instructions: str):
        self.butler = butler
        self.name = name
        self.no_vision = False  # set when the service refuses images; attachments then go by path only
        self.url = conf["url"].rstrip("/")
        self.key = conf.get("key", "")
        self.model = conf.get("model") or "default"
        self.effort = conf.get("effort") or ""  # Model and effort: sent as reasoning_effort, dropped if the service refuses it
        self.label = conf.get("label") or self.model
        self.context = int(conf.get("context") or 16384)
        self.cap_reply = self.context <= 32768  # small windows keep room for the answer; big ones let the service decide
        self.missing_key = conf.get("missing_key", "")
        self.instructions = instructions + API_NOTE.format(model=self.label)
        self.thread_id = name
        self.file = (getattr(butler, "api_dir", None) or butler.home / "api-threads") / (re.sub(r"[^A-Za-z0-9._-]+", "_", name) + ".json")
        self.history: list[dict] = []
        self.tools = {t.name: t for t in getattr(butler, "tool_list", [])}
        self.quota: dict | None = None  # the free brain's daily allowance, from its answers' headers
        self._stop = threading.Event()
        self._resp = None
        self.lang = "English"

    # ---- lifecycle ----
    async def connect(self) -> None:
        try:
            self.history = json.loads(self.file.read_text())[-400:]
        except (OSError, ValueError):
            self.history = []

    async def ensure(self) -> None:
        pass

    async def close(self) -> None:
        await self.interrupt()

    async def interrupt(self) -> None:
        self._stop.set()
        r = self._resp
        if r is not None:
            try:
                r.close()
            except Exception:
                pass

    async def compact(self) -> None:  # the history is trimmed to fit on every call
        pass

    def _save(self) -> None:
        self.file.parent.mkdir(mode=0o700, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.history[-400:], ensure_ascii=False))
        tmp.replace(self.file)

    def tool_schemas(self) -> list[dict]:
        own = [{"type": "function", "function": t} for t in OWN_TOOLS]
        alfred = [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.input_schema}}
                  for t in self.tools.values()]
        return own + alfred

    def _pending_images(self) -> int:
        last = next((m for m in reversed(self.history) if m.get("role") == "user"), {})
        return 0 if self.no_vision else len(last.get("images") or [])

    def _wire(self, msgs: list[dict]) -> list[dict]:
        """Messages as the service takes them: no private keys; the newest user message's images as image_url parts."""
        last = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=-1)
        out = []
        for i, m in enumerate(msgs):
            m = {k: v for k, v in m.items() if k != "images"}
            if isinstance(m.get("content"), list):  # already wired (asked again without images)
                m["content"] = next((p["text"] for p in m["content"] if p.get("type") == "text"), "")
            imgs = msgs[i].get("images") if i == last and not self.no_vision else None
            if imgs:
                parts = [{"type": "text", "text": m["content"]}]
                for p in imgs:
                    try:
                        data = base64.b64encode(Path(p).read_bytes()).decode()
                    except OSError:
                        continue
                    mime = mimetypes.guess_type(p)[0] or "image/png"
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
                m["content"] = parts
            out.append(m)
        return out

    # ---- one turn ----
    async def turn(self, prompt: str, files: list | None = None) -> str:
        b = self.butler
        if not self.key:
            raise ApiError(self.missing_key or "This account has no key yet.")
        self._stop.clear()
        self.lang = language(prompt.rsplit(")\n\n", 1)[-1])  # the person's own words, after any note Alfred put first
        images = [str(a.path) for a in files or [] if a.image]
        # the images ride along by path; _wire() turns the latest message's into image_url parts for the call
        self.history.append({"role": "user", "content": prompt, **({"images": images} if images else {})})
        final = ""
        usage = {"input_tokens": 0, "output_tokens": 0}
        try:
            for _ in range(MAX_STEPS):
                msg, used = await self._ask()
                usage["input_tokens"] += used.get("prompt_tokens", 0)
                usage["output_tokens"] += used.get("completion_tokens", 0)
                calls = msg.get("tool_calls") or []
                text = (msg.get("content") or "").strip()
                kept = {"role": "assistant", "content": msg.get("content") or ""}
                if calls:
                    kept["tool_calls"] = calls
                self.history.append(kept)
                if text:
                    await b._emit({"type": "text", "text": text})
                    final = text
                if not calls or self._stop.is_set():
                    break
                for call in calls:
                    out = "Not run: stopped." if self._stop.is_set() else await self._step(call)
                    self.history.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": out[-KEEP_OUTPUT:]})
                if self._stop.is_set():
                    break
                await b._progress("thinking", "Reading the result")
            else:
                await b._emit({"type": "error", "message": f"Stopped after {MAX_STEPS} steps without an answer. Ask again, more narrowly."})
        finally:
            b.records.add_usage(0.0, usage)
            self._save()
        return final

    async def _ask(self) -> tuple[dict, dict]:
        """One streamed call: text goes to the screens as it arrives; returns the whole message and its usage."""
        b = self.butler
        system = {"role": "system", "content": self.instructions + f"\nThe person's latest message is in {self.lang}: write your reply in {self.lang}."}
        tools = self.tool_schemas()
        msgs = self._wire(fit(system, self.history, self.context - REPLY_TOKENS - tokens(tools) - IMAGE_TOKENS * self._pending_images()))
        body = {"model": self.model, "messages": msgs, "tools": tools, "stream": True,
                "stream_options": {"include_usage": True}}
        if self.cap_reply:  # the free brain's small window; other services pick their own (OpenAI's newer models refuse max_tokens)
            body["max_tokens"] = REPLY_TOKENS
        if self.effort:
            body["reasoning_effort"] = self.effort
        loop = asyncio.get_running_loop()
        events: asyncio.Queue = asyncio.Queue()
        threading.Thread(target=self._stream, args=(body, loop, events), daemon=True).start()
        content, calls, used, started = [], {}, {}, False
        while True:
            kind, data = await events.get()
            if (kind == "error" and getattr(data, "status", 0) in (400, 422) and "reasoning_effort" in body
                    and re.search(r"reason|effort|unsupported|unknown|unrecognized|extra", str(data), re.I)):
                body.pop("reasoning_effort")
                # this model doesn't take an effort: ask again without it, and leave it out for the rest of the conversation
                self.effort = ""
                await b._emit({"type": "alert", "level": "warn", "kind": "account",
                               "text": f"{self.label} doesn't take an effort setting for {self.model}; carrying on without it."})
                threading.Thread(target=self._stream, args=(body, loop, events), daemon=True).start()
                continue
            if (kind == "error" and getattr(data, "status", 0) in (400, 415, 422) and not self.no_vision
                    and any(isinstance(m.get("content"), list) for m in body["messages"])
                    and re.search(r"image|vision|multimodal|content|unsupported", str(data), re.I)):
                # this model can't take images: ask again with the attachments named by path only
                self.no_vision = True
                body["messages"] = self._wire(body["messages"])
                await b._emit({"type": "alert", "level": "warn", "kind": "account",
                               "text": f"{self.model} can't look at images; it got the file paths instead."})
                threading.Thread(target=self._stream, args=(body, loop, events), daemon=True).start()
                continue
            if kind == "error":
                raise data
            if kind == "done":
                break
            b._heard = time.monotonic()
            if data.get("usage"):
                used = data["usage"]
            for ch in data.get("choices") or []:
                d = ch.get("delta") or {}
                if (d.get("reasoning_content") or d.get("reasoning")) and not started:
                    await b._progress("thinking", "Thinking")
                if d.get("content"):
                    if not started:
                        started = True
                        await b._progress("writing", "Writing")
                    content.append(d["content"])
                    await b.broadcast({"type": "delta", "text": d["content"]})
                for tc in d.get("tool_calls") or []:
                    slot = calls.setdefault(tc.get("index", len(calls)), {"id": "", "type": "function",
                                                                          "function": {"name": "", "arguments": ""}})
                    slot["id"] = tc.get("id") or slot["id"]
                    f = tc.get("function") or {}
                    slot["function"]["name"] += f.get("name") or ""
                    slot["function"]["arguments"] += f.get("arguments") or ""
                    if not started:
                        await b._progress("preparing", "Getting a step ready")
        tool_calls = [calls[i] for i in sorted(calls)]
        for i, c in enumerate(tool_calls):
            c["id"] = c["id"] or f"call_{int(time.time())}_{i}"
        return {"content": "".join(content), "tool_calls": tool_calls}, used

    def _stream(self, body: dict, loop, events: asyncio.Queue) -> None:
        """Blocking HTTP in a thread: each SSE chunk is handed to the event loop."""
        def put(kind, data=None):
            loop.call_soon_threadsafe(events.put_nowait, (kind, data))
        req = urllib.request.Request(self.url + "/chat/completions", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}",
                                              "Accept": "text/event-stream", "User-Agent": "Alfred"})
        try:
            resp = urllib.request.urlopen(req, timeout=300, context=_tls())  # noqa: S310
        except urllib.error.HTTPError as e:
            self._note_quota(e.headers)
            return put("error", ApiError(self._explain(e.code, e.read()[:2000]), e.code))
        except (urllib.error.URLError, OSError) as e:
            return put("error", ApiError(f"Couldn't reach {self.label} ({getattr(e, 'reason', e)}). Check the internet connection."))
        self._resp = resp
        self._note_quota(resp.headers)
        try:
            for raw in resp:
                if self._stop.is_set():
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    put("chunk", json.loads(payload))
                except ValueError:
                    continue
            put("done")
        except Exception as e:
            put("done" if self._stop.is_set() else "error", ApiError(f"{self.label} stopped in the middle of the answer ({e})."))
        finally:
            self._resp = None
            try:
                resp.close()
            except Exception:
                pass

    def _note_quota(self, headers) -> None:
        try:
            if headers and headers.get("x-alfred-daily-limit"):
                self.quota = {"limit": int(headers["x-alfred-daily-limit"]), "remaining": int(headers["x-alfred-daily-remaining"]),
                              "resets_at": int(headers.get("x-alfred-daily-reset") or 0)}
        except (TypeError, ValueError):
            pass

    def _explain(self, code: int, raw: bytes) -> str:
        try:
            j = json.loads(raw)
            detail = j.get("detail") or (j.get("error") or {}).get("message") or ""
        except (ValueError, AttributeError):
            detail = raw.decode("utf-8", "replace")[:200]
        if code == 401:
            return self.missing_key or f"{self.label} didn't accept the key."
        if code == 429:
            return (detail or f"{self.label} is busy or this key's limit is reached.") + " You can switch accounts from the menu: Account."
        return detail or f"{self.label} answered {code}."

    # ---- a step the model asked for ----
    async def _step(self, call: dict) -> str:
        b = self.butler
        from .brain import describe_tool
        name = (call.get("function") or {}).get("name", "")
        try:
            args = json.loads((call.get("function") or {}).get("arguments") or "{}")
            assert isinstance(args, dict)
        except (ValueError, AssertionError):
            return f"Error: the arguments for {name} weren't valid JSON. Try again."
        cid = call.get("id") or name
        if name in CLAUDE_NAME:
            gate_name, data = self._as_claude(name, args)
        elif name in self.tools:
            gate_name, data = TOOL_PREFIX + name, args
        else:
            return f"Error: there's no tool called {name}."
        verb, summary = describe_tool(gate_name, data, b.mcp)
        await b._emit({"type": "tool", "id": cid, "verb": verb, "summary": summary})
        await b._progress("running", f"{verb}: {summary}"[:140])
        res = await b._can_use_tool(gate_name, data, None)
        if not isinstance(res, PermissionResultAllow):
            out, ok = "Not allowed: " + (getattr(res, "message", "") or "the person said no."), False
        else:
            try:
                ok, out = await self._run(name, args)
            except Exception as e:  # report it to the model, keep the turn going
                ok, out = False, f"Error: {e}"
        await b._emit({"type": "tool_result", "id": cid, "ok": ok, "output": out[-4000:]})
        return out

    def _path(self, p: str) -> Path:
        path = Path(os.path.expanduser(str(p or "").strip()))
        return path if path.is_absolute() else self.butler.workdir / path

    def _as_claude(self, name: str, a: dict) -> tuple[str, dict]:
        if name == "run_command":
            return "Bash", {"command": str(a.get("command", "")), **({"description": a["description"]} if a.get("description") else {})}
        if name == "read_file":
            return "Read", {"file_path": str(self._path(a.get("path", "")))}
        if name == "write_file":
            return "Write", {"file_path": str(self._path(a.get("path", ""))), "content": str(a.get("content", ""))}
        return "Edit", {"file_path": str(self._path(a.get("path", ""))), "old_string": str(a.get("old_text", "")),
                        "new_string": str(a.get("new_text", ""))}

    async def _run(self, name: str, a: dict) -> tuple[bool, str]:
        if name == "run_command":
            return await self._shell(str(a.get("command", "")), int(a.get("timeout") or 120))
        if name in CLAUDE_NAME:
            return await asyncio.to_thread(self._file_op, name, a)
        out = await self.tools[name].handler(a)
        text = "\n".join(c.get("text", "") for c in (out or {}).get("content") or [] if c.get("type") == "text") or "Done."
        return not (out or {}).get("is_error"), text

    async def _shell(self, command: str, timeout: int) -> tuple[bool, str]:
        timeout = max(1, min(timeout, 600))
        windows = sys.platform == "win32"
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", command] if windows else ["bash", "-lc", command]
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=str(self.butler.workdir), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=not windows)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            try:
                if windows:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10)
                else:
                    os.killpg(proc.pid, 9)
            except (ProcessLookupError, OSError, subprocess.SubprocessError):
                pass
            return False, f"Stopped after {timeout} seconds."
        text = out.decode("utf-8", "replace")
        if len(text) > 12000:
            text = text[:2000] + f"\n... ({len(text) - 8000} characters left out) ...\n" + text[-6000:]
        return proc.returncode == 0, (text or "(no output)") + ("" if proc.returncode == 0 else f"\n[exit code {proc.returncode}]")

    def _file_op(self, name: str, a: dict) -> tuple[bool, str]:
        path = self._path(a.get("path", ""))
        if name == "read_file":
            if not path.is_file():
                return False, f"No file at {path}."
            data = path.read_bytes()
            if b"\0" in data[:4096]:
                return False, f"{path} isn't a text file ({len(data)} bytes)."
            lines = data.decode("utf-8", "replace").splitlines()
            start = max(1, int(a.get("offset") or 1))
            count = max(1, min(int(a.get("limit") or 200), 2000))
            part = lines[start - 1:start - 1 + count]
            body = "\n".join(f"{start + i:6}\t{ln[:500]}" for i, ln in enumerate(part))
            more = f"\n({len(lines)} lines in all; ask with offset for more)" if start - 1 + count < len(lines) else ""
            return True, (body or "(empty file)") + more
        if name == "write_file":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(a.get("content", "")))
            return True, f"Wrote {path}."
        old, new = str(a.get("old_text", "")), str(a.get("new_text", ""))
        if not path.is_file():
            return False, f"No file at {path}."
        text = path.read_text()
        n = text.count(old) if old else 0
        if n != 1:
            return False, f"old_text occurs {n} times in {path}; it must occur exactly once. Read the file and quote it exactly."
        path.write_text(text.replace(old, new, 1))
        return True, f"Edited {path}."


def hub_url() -> str:
    """Where the free brain lives: the hub this Alfred updates from, or alfred.vayudev.ir."""
    env = os.environ.get("ALFREDO_HUB_URL") or ""
    if not env:
        up = os.environ.get("ALFREDO_UPDATE_URL", "")
        env = up if up.startswith("https://") else "https://alfred.vayudev.ir"
    return env.rstrip("/")


def quota(key: str) -> dict:
    """The free brain's daily allowance for this key (blocking)."""
    req = urllib.request.Request(hub_url() + "/api/llm/v1/quota", headers={"Authorization": f"Bearer {key}", "User-Agent": "Alfred"})
    with urllib.request.urlopen(req, timeout=20, context=_tls()) as r:  # noqa: S310
        return json.loads(r.read())
