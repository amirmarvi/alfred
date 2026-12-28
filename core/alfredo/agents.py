"""Alfreds working together: one computer's Alfred hands a task to another's and follows it.

"Ask my Linux to build the app and send me the APK": Alfred on the Mac calls agent_task; the Mac's
core sends the task to the Linux core over the link (peers.py); the Linux core runs it as its own
conversation (a separate Butler with its own Claude session, beside the person's conversation
there), under the Linux computer's own access setting: anything that needs a go-ahead asks on the
phone and on the Linux window as usual. The Mac follows along by polling, shows every step live
on its screens (and the phone app), can send the task follow-up messages or stop it, and when it
finishes, Alfred on the Mac is told the result and tells the person.

Two sides, one shape. A task record:
  {"id", "title", "prompt", "from": {"id", "name"}, "to": {"id", "name"},
   "state": queued|working|waiting|done|failed|stopped, "progress": str, "result": str,
   "created", "updated", "log": [{"n", "at", "ev"}], "notify": bool}
  On the computer doing it ("incoming") it lives in tasks/<id>.json, the conversation in
  tasks/<id>.state.json. The computer that asked keeps a mirror ("outgoing").

Limits on purpose: a delegated task can't delegate further; a linked computer can relay a
go-ahead only for normal-risk steps (high-risk ones need a device paired with the computer
doing the work: the phone, with press-and-hold); at most MAX_RUNNING tasks run at once here.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path
from typing import Awaitable, Callable

from .peers import Peers, _post

MAX_RUNNING = int(os.environ.get("ALFREDO_MAX_TASKS", "2"))
IDLE_STOP = 600          # an idle task's Claude process is let go after this; a message brings it back
KEEP_TASKS = 60
LOGGED = {"user", "text", "tool", "tool_result", "approval", "approval_closed", "file", "error", "alert"}
_TID = re.compile(r"^t[A-Za-z0-9]{8,20}$")
ACTIVE = ("queued", "working", "waiting")


def _get(url: str, path: str, token: str, timeout: float = 10) -> dict:
    import urllib.request
    import urllib.error
    req = urllib.request.Request(url.rstrip("/") + path, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:
            detail = None
        raise RuntimeError(f"{e.code} {detail or e.reason}") from None
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise RuntimeError(f"can't reach it ({getattr(e, 'reason', e)})") from None


def _write(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def summary(t: dict, me_id: str) -> dict:
    """A task without its log, for lists."""
    return {k: t.get(k) for k in ("id", "title", "from", "to", "state", "progress", "result", "created", "updated", "notify")} | {
        "direction": "out" if t["from"]["id"] == me_id else "in", "steps": len(t.get("log", [])),
        "pending": [e["ev"] for e in t.get("log", []) if e["ev"].get("type") == "approval" and e["ev"]["id"] in t.get("open", [])]}


class Agents:
    def __init__(self, home: Path, peers: Peers, broadcast: Callable[[dict], Awaitable[None]],
                 make_butler: Callable[[dict, Path, Callable], object], main_butler, info: Callable[[], dict]):
        self.dir = home / "tasks"
        self.dir.mkdir(mode=0o700, exist_ok=True)
        self.peers, self.broadcast, self.make_butler, self.main, self.info = peers, broadcast, make_butler, main_butler, info
        self.me = peers.rem.me
        self.tasks: dict[str, dict] = {}       # every task this computer knows: incoming and outgoing mirrors
        self.workers: dict[str, object] = {}   # incoming task id -> its Butler, while it has a Claude process
        self._idle: dict[str, float] = {}
        self._polls: dict[str, asyncio.Task] = {}
        self._lock = asyncio.Lock()
        self._load()

    # ---------------------------------------------------------------- storage
    def _file(self, tid: str) -> Path:
        return self.dir / f"{tid}.json"

    def _load(self) -> None:
        for f in self.dir.glob("t*.json"):
            if f.name.endswith(".state.json"):
                continue
            try:
                t = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            if t.get("to", {}).get("id") == self.me["id"] and t.get("state") in ACTIVE:
                t["state"], t["progress"] = "stopped", "Alfred restarted here; send a message to carry on"
                t["open"] = []
            self.tasks[t["id"]] = t

    def _save(self, t: dict) -> None:
        _write(self._file(t["id"]), t)
        done = sorted((x for x in self.tasks.values() if x["state"] not in ACTIVE), key=lambda x: x["updated"])
        for old in done[:-KEEP_TASKS]:
            self.tasks.pop(old["id"], None)
            for p in (self._file(old["id"]), self.dir / f"{old['id']}.state.json"):
                p.unlink(missing_ok=True)
            shutil.rmtree(self.dir / f"{old['id']}.api-threads", ignore_errors=True)

    async def _changed(self, t: dict) -> None:
        t["updated"] = time.time()
        self._save(t)
        await self.broadcast({"type": "task", "task": summary(t, self.me["id"])})

    async def _log(self, t: dict, ev: dict) -> None:
        ev = dict(ev)
        if ev.get("type") == "user" and str(ev.get("text", "")).startswith("(A task from Alfred on "):
            ev["text"] = t["prompt"]  # show what was asked, not the instructions around it
        if ev.get("type") == "tool_result":
            ev["output"] = (ev.get("output") or "")[-1500:]
        entry = {"n": len(t["log"]) + 1, "at": time.time(), "ev": ev}
        t["log"].append(entry)
        del t["log"][:-400]
        await self.broadcast({"type": "task_event", "task": t["id"], "entry": entry})

    def list(self) -> list[dict]:
        return sorted((summary(t, self.me["id"]) for t in self.tasks.values()), key=lambda x: -x["updated"])

    def get(self, tid: str) -> dict:
        t = self.tasks.get(tid)
        if not t:
            raise KeyError(tid)
        return t

    def view(self, tid: str, since: int = 0) -> dict:
        t = self.get(tid)
        return summary(t, self.me["id"]) | {"prompt": t["prompt"], "log": [e for e in t["log"] if e["n"] > since]}

    # ---------------------------------------------------------------- asking another computer
    def _peer(self, who: str) -> dict:
        """A linked computer by id or by (part of) its name."""
        k = str(who or "").strip().lower().removeprefix("the ").strip()
        for p in self.peers.items.values():
            if k in (p["id"].lower(), (p.get("name") or "").lower()):
                return p
        hits = [p for p in self.peers.items.values() if k and (k in (p.get("name") or "").lower()
                or (k in ("mac", "macbook") and "mac" in (p.get("name") or "").lower())
                or (k == "linux" and "mac" not in (p.get("name") or "").lower() and len(self.peers.items) <= 2))]
        if len(hits) == 1:
            return hits[0]
        names = ", ".join(p.get("name") or p["id"] for p in self.peers.items.values()) or "none yet (link them under Reminders)"
        raise ValueError(f"no linked computer called {who!r}; linked: {names}")

    async def _call(self, p: dict, path: str, body: dict | None = None, timeout: float = 10) -> dict:
        last = "no address"
        for url in p.get("urls") or []:
            try:
                if body is None:
                    return await asyncio.to_thread(_get, url, path, p["token"], timeout)
                return await asyncio.to_thread(_post, url, path, body, p["token"])
            except RuntimeError as e:
                last = str(e)
                if last[:3].isdigit():  # it answered: no point trying another address
                    break
        raise RuntimeError(last)

    async def peers_info(self) -> list[dict]:
        """Every linked Alfred: reachable or not, busy or not, what it's doing, what it has."""
        async def one(p):
            try:
                return {"id": p["id"], "name": p.get("name"), "online": True} | await self._call(p, "/api/peer/info", timeout=5)
            except Exception as e:
                return {"id": p["id"], "name": p.get("name"), "online": False, "error": str(e)}
        return list(await asyncio.gather(*(one(p) for p in self.peers.items.values())))

    async def send(self, to: str, prompt: str, title: str = "", notify: bool = False) -> dict:
        prompt = str(prompt or "").strip()[:8000]
        if not prompt:
            raise ValueError("the task needs words")
        p = self._peer(to)
        tid = "t" + secrets.token_hex(6)
        title = (str(title or "").strip() or prompt.split("\n")[0])[:80]
        t = {"id": tid, "title": title, "prompt": prompt, "from": dict(self.me), "to": {"id": p["id"], "name": p.get("name")},
             "state": "queued", "progress": "Sending", "result": "", "created": time.time(), "updated": time.time(),
             "log": [], "notify": bool(notify), "open": []}
        self.tasks[tid] = t
        await self._changed(t)
        try:
            await self._call(p, "/api/peer/tasks", {"id": tid, "title": title, "prompt": prompt, "from": self.me})
        except Exception as e:
            t["state"], t["progress"] = "failed", f"Couldn't hand it to {p.get('name')}: {e}"
            await self._changed(t)
            raise RuntimeError(t["progress"]) from None
        t["progress"] = "Handed over"
        await self._changed(t)
        self._follow(tid)
        return t

    def _follow(self, tid: str) -> None:
        if tid not in self._polls or self._polls[tid].done():
            self._polls[tid] = asyncio.create_task(self._poll(tid))

    async def _poll(self, tid: str) -> None:
        """Mirror an outgoing task: new steps, state, result. Fast while it works, then stop."""
        t = self.tasks[tid]
        p = self.peers.items.get(t["to"]["id"])
        misses = 0
        while p and tid in self.tasks:
            try:
                v = await self._call(p, f"/api/peer/tasks/{tid}?since={len(t['log'])}", timeout=10)
                misses = 0
            except Exception as e:
                misses += 1
                if misses in (3, 30):
                    t["progress"] = f"Can't reach {t['to']['name']} right now ({e}); still trying"
                    await self._changed(t)
                await asyncio.sleep(min(5 * misses, 60))
                continue
            for entry in v.get("log", []):
                if entry["n"] > len(t["log"]):
                    entry["n"] = len(t["log"]) + 1
                    t["log"].append(entry)
                    await self.broadcast({"type": "task_event", "task": tid, "entry": entry})
            was = t["state"]
            for k in ("state", "progress", "result", "title"):
                t[k] = v.get(k, t[k])
            t["open"] = [a["id"] for a in v.get("pending", [])]
            await self._changed(t)
            if t["state"] not in ACTIVE:
                if was in ACTIVE and t.get("notify"):
                    await self._tell_main(t)
                return
            await asyncio.sleep(2)

    async def _tell_main(self, t: dict) -> None:
        """The task Alfred handed over has finished: Alfred here hears the result and tells the person."""
        what = {"done": "finished", "failed": "couldn't finish", "stopped": "stopped"}.get(t["state"], t["state"])
        note = (f"(The task you gave Alfred on {t['to']['name']}, \"{t['title']}\" (id {t['id']}), {what}. "
                f"Its report:\n{(t['result'] or t['progress'] or '(nothing)')[:3000]}\n\n"
                f"Tell the person in a few words. Any files it sent are already on their phone.)")
        await self.main.notice(note, {"name": f"Task on {t['to']['name']}", "at": time.strftime("%H:%M"), "kind": "task", "task": t["id"]})

    async def message(self, tid: str, text: str, by: str | None = None) -> dict:
        """A follow-up for a task, wherever it runs."""
        t = self.get(tid)
        text = str(text or "").strip()[:8000]
        if not text:
            raise ValueError("nothing to say")
        if t["to"]["id"] == self.me["id"]:
            await self._run_message(t, text, by)
            return t
        p = self.peers.items.get(t["to"]["id"])
        if not p:
            raise RuntimeError("that computer isn't linked any more")
        await self._call(p, f"/api/peer/tasks/{tid}/say", {"text": text, "by": by})
        t["state"] = "working"
        await self._changed(t)
        self._follow(tid)
        return t

    async def stop(self, tid: str) -> dict:
        t = self.get(tid)
        if t["to"]["id"] == self.me["id"]:
            return await self._stop_here(t)
        p = self.peers.items.get(t["to"]["id"])
        if p:
            await self._call(p, f"/api/peer/tasks/{tid}/stop", {})
        self._follow(tid)
        return t

    async def relay_approval(self, tid: str, approval_id: str, allow: bool, by: str) -> None:
        t = self.get(tid)
        if t["to"]["id"] == self.me["id"]:
            if not self.answer(approval_id, allow, by):
                raise KeyError(approval_id)
            return
        p = self.peers.items.get(t["to"]["id"])
        if not p:
            raise RuntimeError("that computer isn't linked any more")
        await self._call(p, f"/api/peer/tasks/{tid}/approve", {"id": approval_id, "allow": bool(allow), "by": by})
        self._follow(tid)

    async def fetch_file(self, tid: str, fid: str) -> tuple[bytes, str] | None:
        """A file an outgoing task sent, fetched from the computer that made it."""
        t = self.get(tid)
        p = self.peers.items.get(t["to"]["id"])
        if not p or not any(e["ev"].get("type") == "file" and e["ev"].get("id") == fid for e in t["log"]):
            return None
        import urllib.request
        for url in p.get("urls") or []:
            req = urllib.request.Request(f"{url.rstrip('/')}/api/peer/files/{tid}/{fid}", headers={"Authorization": f"Bearer {p['token']}"})
            try:
                def get():
                    with urllib.request.urlopen(req, timeout=60) as r:
                        return r.read(260 * 1024 * 1024), r.headers.get("Content-Type", "application/octet-stream")
                return await asyncio.to_thread(get)
            except Exception:
                continue
        return None

    # ---------------------------------------------------------------- doing a task here
    async def receive(self, body: dict, peer_id: str) -> dict:
        frm = body.get("from") or {}
        if frm.get("id") != peer_id:
            raise PermissionError("that key belongs to another computer")
        tid = str(body.get("id", ""))
        if not _TID.match(tid) or tid in self.tasks:
            raise ValueError("bad or repeated task id")
        prompt = str(body.get("prompt") or "").strip()[:8000]
        if not prompt:
            raise ValueError("the task needs words")
        name = (self.peers.items.get(peer_id) or {}).get("name") or str(frm.get("name", ""))[:60]
        t = {"id": tid, "title": str(body.get("title") or prompt)[:80], "prompt": prompt, "from": {"id": peer_id, "name": name},
             "to": dict(self.me), "state": "queued", "progress": "Waiting its turn", "result": "",
             "created": time.time(), "updated": time.time(), "log": [], "notify": False, "open": []}
        self.tasks[tid] = t
        await self._changed(t)
        asyncio.create_task(self._start(t, self._preamble(t) + prompt, t["from"]["name"]))
        return summary(t, self.me["id"])

    def _preamble(self, t: dict) -> str:
        return (f"(A task from Alfred on {t['from']['name']}, the person's other computer. Do it here, on this computer. "
                f"The person may follow along and approve steps from their phone. Work it through; when it's done, end with "
                f"a short report: what you did and the result. Files for the person go with send_to_phone. You can't hand "
                f"this task on to another computer.)\n\n")

    async def _start(self, t: dict, text: str, by: str | None) -> None:
        async with self._lock:
            while sum(1 for x in self.tasks.values() if x["to"]["id"] == self.me["id"] and x["state"] in ("working", "waiting")
                      and x["id"] != t["id"]) >= MAX_RUNNING:
                t["progress"] = f"Waiting: {MAX_RUNNING} tasks already running here"
                await self._changed(t)
                await asyncio.sleep(3)
            t["state"], t["progress"] = "working", "Starting"
            await self._changed(t)
        try:
            w = self.workers.get(t["id"])
            if not w:
                w = self.make_butler(t, self.dir / f"{t['id']}.state.json", lambda ev, tid=t["id"]: self._on_event(tid, ev))
                await w.start()
                self.workers[t["id"]] = w
            self._idle.pop(t["id"], None)
            await w.say(text, None)
        except Exception as e:
            t["state"], t["progress"] = "failed", f"Couldn't start: {e}"
            await self._changed(t)

    async def _run_message(self, t: dict, text: str, by: str | None) -> None:
        if t["state"] in ("working", "waiting") and t["id"] in self.workers:
            await self.workers[t["id"]].say(text, None)
            return
        await self._start(t, text, by)

    async def _stop_here(self, t: dict) -> dict:
        w = self.workers.get(t["id"])
        for aid in list(t.get("open", [])):
            self.answer(aid, False, "stopped")
        if w:
            try:
                await w.interrupt()
            except Exception:
                pass
        t["state"], t["progress"] = "stopped", "Stopped"
        await self._changed(t)
        return t

    async def _on_event(self, tid: str, ev: dict) -> None:
        """Everything a task's Butler says: into the task's log, onto the screens, to the phone when notable."""
        t = self.tasks.get(tid)
        if not t:
            return
        kind = ev.get("type")
        if kind in LOGGED:
            await self._log(t, ev)
        if kind == "progress":
            t["progress"] = ev.get("text", "")
            await self._changed(t)
        elif kind == "approval":
            t["open"] = list({*t.get("open", []), ev["id"]})
            t["state"], t["progress"] = "waiting", f"Needs your go-ahead: {ev.get('title', '')}"
            await self._changed(t)
            await self.broadcast(ev | {"task": {"id": tid, "title": t["title"], "from": t["from"]["name"]}})
        elif kind == "approval_closed":
            t["open"] = [a for a in t.get("open", []) if a != ev.get("id")]
            if t["state"] == "waiting" and not t["open"]:
                t["state"] = "working"
            await self._changed(t)
            await self.broadcast(ev | {"task": {"id": tid}})
        elif kind == "file":
            await self.broadcast(ev | {"task": {"id": tid, "title": t["title"]}})  # the phone saves it as usual
        elif kind == "turn_end":
            if t["state"] != "stopped":
                failed = any(e["ev"].get("type") == "error" for e in t["log"][-3:]) and not ev.get("text")
                t["state"] = "failed" if failed else "done"
                t["result"] = ev.get("text") or t["result"]
                t["progress"] = "Finished" if not failed else "Something went wrong"
            self._idle[tid] = time.monotonic()
            await self._changed(t)
            await self.broadcast({"type": "turn_end", "text": t["result"][:1500], "rule": f"Task from {t['from']['name']}: {t['title']}",
                                  "task": {"id": tid}})

    def answer(self, approval_id: str, allow: bool, by: str | None) -> bool:
        for w in self.workers.values():
            if w.answer(approval_id, allow, by):
                return True
        return False

    def pending(self) -> list[dict]:
        out = []
        for tid, w in self.workers.items():
            t = self.tasks.get(tid, {})
            out += [ev | {"task": {"id": tid, "title": t.get("title"), "from": t.get("from", {}).get("name")}} for _, ev in w.pending.values()]
        return out

    def approval_risk(self, tid: str, approval_id: str) -> str | None:
        w = self.workers.get(tid)
        item = w.pending.get(approval_id) if w else None
        return item[1].get("risk") if item else None

    async def tidy(self) -> None:
        """Let go of idle task processes; keep following outgoing tasks after a restart."""
        for t in self.tasks.values():
            if t["from"]["id"] == self.me["id"] and t["state"] in ACTIVE:
                self._follow(t["id"])
        while True:
            await asyncio.sleep(30)
            now = time.monotonic()
            for tid, since in list(self._idle.items()):
                t = self.tasks.get(tid)
                if now - since > IDLE_STOP and (not t or t["state"] not in ("working", "waiting")):
                    w = self.workers.pop(tid, None)
                    self._idle.pop(tid, None)
                    if w:
                        try:
                            await w.stop()
                        except Exception:
                            pass

    async def shutdown(self) -> None:
        for p in self._polls.values():
            p.cancel()
        for w in list(self.workers.values()):
            try:
                await w.stop()
            except Exception:
                pass
