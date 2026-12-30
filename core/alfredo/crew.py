"""The crew: teammates' Alfreds talk to each other. Messages, files, tasks, shared lists, reminders.

A teammate is NOT a linked computer (peers.py). Linked computers are the person's own and share
everything; a teammate gets no key to this computer at all. All they can do is send a sealed
envelope (crewbox.py), and each kind of event inside is handled here, by rules, with no Claude turn.
Their words never start one.

Two ways out, tried in order for every envelope:
  1. straight to the teammate's computer (VPN or the same network): POST /api/crew/inbox
  2. the hub's mailbox (alfred.vayudev.ir): it holds sealed envelopes until they're picked up
Neither working: it stays in `out` and is tried again. The answer to (1) must echo a secret from
inside the envelope, so a stranger at an old address can't pretend to have taken it.

Meeting: A makes an invitation (keys, addresses, one-time secret). B pastes it and says yes; A sees
B's request and says yes. Both confirmed.

Items (tasks and reminders). One writer each: the `owner` (who made it, or whose list it's in).
Everyone else sends acts ("accept", "done", ...) to the owner, whose Alfred applies them and sends the
new copy (`rev` + 1) to all members. A member's own acts show at once, kept in `pending` until a
copy that lists them in `acts` comes back. An item offered to someone does nothing on their side
(no reminder, not in their list) until they accept.

Own computers: linked ones share one identity and copy each other's crew (POST /api/crew/own).

Files, all 0600 in crew/: state.json, m-<pid>.json (conversations), blobs/ (sealed), files/ (opened).
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from .crewbox import PID_RE, BadEnvelope, Identity, b64, check_keys, handover, open_file, safety_code, seal_file, take_over, unb64
from .reminders import parse_when

PING = 90                 # seconds between "I'm here"
ONLINE = 240              # heard from within this: online
INVITE_TTL = 48 * 3600
KEEP_MESSAGES = 1000      # per teammate
KEEP_SEEN = 6000
MAX_ITEMS = 2000
MAX_FILE = 15 * 2**20
MAX_ENVELOPE = 1_000_000
BLOB_DAYS = 14
GONE_DAYS = 30
RETRY = (3, 8, 20, 45, 90)
ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,40}$")
STATES = ("offered", "open", "doing", "done", "declined", "cancelled")
LINK = "/crew#"
KIT_KINDS = ("nudge", "status", "ask", "answer", "key", "keyed", "keydone", "duty", "dutyok", "alarm", "alarmed", "mission")  # crewkit.py


class Http(RuntimeError):
    def __init__(self, status: int, detail: str):
        super().__init__(f"{status} {detail}")
        self.status = status


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # an address a teammate gave us must not send us elsewhere
        return None


_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), _Stay)
_hub = urllib.request.build_opener(_Stay)


def http(method: str, url: str, body: bytes | dict | None = None, headers: dict | None = None, timeout: float = 10,
         direct: bool = False, limit: int = 40 * 2**20) -> bytes:
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Content-Type": "application/json" if isinstance(body, dict) else "application/octet-stream", **(headers or {})})
    try:
        with (_direct if direct else _hub).open(req, timeout=timeout) as r:
            got = r.read(limit + 1)
            if len(got) > limit:
                raise RuntimeError("too large")
            return got
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read(4000)).get("detail")
        except Exception:
            detail = e.reason
        raise Http(e.code, str(detail)[:200]) from None
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
        raise RuntimeError(f"can't reach it ({getattr(e, 'reason', e)})") from None


# ---------------------------------------------------------------- checking what comes in
def words(v, most: int, what: str = "") -> str:
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "", str(v if v is not None else "")).strip()[:most]
    if what and not s:
        raise ValueError(f"{what} needs some words")
    return s


def line(v, most: int, what: str = "") -> str:
    return words(" ".join(str(v if v is not None else "").split()), most, what)


def stamp(v) -> float | None:
    if v in (None, ""):
        return None
    f = float(v)
    if not 0 < f < 1e11:
        raise ValueError("not a time")
    return f


def clean_id(v) -> str:
    if not ID_RE.match(str(v or "")):
        raise ValueError("not an id")
    return str(v)


def clean_pid(v) -> str:
    if not PID_RE.match(str(v or "")):
        raise ValueError("not a person")
    return str(v)


def private_url(u: str) -> str | None:
    """An address on a private network, as a bare IP. Nothing else is ever called directly."""
    m = re.fullmatch(r"http://(\d{1,3}(?:\.\d{1,3}){3}):(\d{2,5})/?", str(u or ""))
    if not m:
        return None
    try:
        ip = ipaddress.ip_address(m[1])
    except ValueError:
        return None
    if ip.is_loopback:
        ok = os.environ.get("ALFREDO_CREW_LOOPBACK") == "1"  # tests: two Alfreds on one computer
    else:
        ok = any(ip in n for n in _PRIVATE)
    return f"http://{ip}:{int(m[2])}" if ok and 0 < int(m[2]) < 65536 else None


_PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]


def clean_checklist(v) -> list[dict]:
    out = []
    for c in (v or [])[:50]:
        c = c if isinstance(c, dict) else {"text": c}
        t = line(c.get("text"), 200)
        if t:
            cid = str(c.get("id") or "")
            out.append({"id": cid if ID_RE.match(cid) else "k" + secrets.token_hex(4), "text": t, "done": bool(c.get("done"))})
    return out


def clean_item(d: dict) -> dict:
    """An item from the wire, field by field."""
    members = list(dict.fromkeys(clean_pid(p) for p in (d.get("members") or [])[:40]))
    owner = clean_pid(d["owner"])
    who = clean_pid(d["who"]) if d.get("who") else None
    if owner not in members or (who and who not in members):
        raise ValueError("members don't add up")
    if d.get("state") not in STATES or d.get("kind") not in ("task", "reminder"):
        raise ValueError("not an item")
    return {"id": clean_id(d["id"]), "kind": d["kind"], "list": clean_id(d["list"]) if d.get("list") else None,
            "title": line(d.get("title"), 300, "a task"), "notes": words(d.get("notes"), 4000), "due": stamp(d.get("due")),
            "tz": str(d.get("tz") or "UTC")[:64], "checklist": clean_checklist(d.get("checklist")), "owner": owner, "who": who,
            "by": clean_pid(d.get("by") or owner), "members": members, "state": d["state"], "proposed": stamp(d.get("proposed")),
            # which of the asker's computers offers its Alfred to work on it with the doer's (crewjobs.py); "" = not offered
            "job": str(d["job"]) if d["kind"] == "task" and ID_RE.match(str(d.get("job") or "")) else "",
            "passto": clean_pid(d["passto"]) if d.get("passto") else None,  # the doer would hand it to this person, if the owner agrees
            "why": line(d.get("why"), 300), "comments": [{"id": clean_id(c["id"]), "by": clean_pid(c["by"]), "at": float(c["at"]),
            "text": words(c.get("text"), 1000)} for c in (d.get("comments") or [])[-60:]],
            "rev": int(d.get("rev") or 0), "gone": bool(d.get("gone")), "acts": [clean_id(a) for a in (d.get("acts") or [])[-100:]],
            "created": float(d.get("created") or 0), "updated": float(d.get("updated") or 0)}


def clean_list(d: dict) -> dict:
    members = list(dict.fromkeys(clean_pid(p) for p in (d.get("members") or [])[:40]))
    owner = clean_pid(d["owner"])
    if owner not in members:
        raise ValueError("members don't add up")
    return {"id": clean_id(d["id"]), "name": line(d.get("name"), 60, "a list"), "owner": owner, "members": members,
            "names": {p: line((d.get("names") or {}).get(p), 60) or "Someone" for p in members},
            "rev": int(d.get("rev") or 0), "gone": bool(d.get("gone")), "updated": float(d.get("updated") or 0)}


# ---------------------------------------------------------------- what an act does to an item
ACTS = ("accept", "decline", "propose", "agree", "take", "start", "done", "reopen", "comment", "check", "edit", "cancel", "delete", "pass")
OWNER_ONLY = ("agree", "edit", "cancel", "delete")
WORKER_ONLY = ("accept", "decline", "propose", "start", "pass")


def may(it: dict, act: dict, by: str) -> bool:
    k = act.get("act")
    if k not in ACTS or by not in it["members"] or it.get("gone"):
        return False
    if k in OWNER_ONLY:
        return by == it["owner"]
    if k in WORKER_ONLY:
        return by == it["who"]
    if k in ("done", "reopen"):
        return by == it["who"] or by == it["owner"]
    if k == "take":
        return not it["who"]
    return True


def apply(it: dict, act: dict, by: str) -> dict:
    """The item after `by` did `act`. Raises ValueError/PermissionError when it can't be."""
    if not may(it, act, by):
        raise PermissionError("That isn't yours to change")
    it = json.loads(json.dumps(it))
    k, now = act["act"], float(act.get("at") or time.time())
    if k == "accept":
        if it["state"] == "offered":
            it["state"], it["proposed"], it["why"] = "open", None, ""
    elif k == "decline":
        it["state"], it["why"] = "declined", line(act.get("why"), 300)
    elif k == "propose":
        it["proposed"] = stamp(act.get("due"))
        if not it["proposed"]:
            raise ValueError("suggest a time")
        it["why"] = line(act.get("why"), 300)
    elif k == "agree":  # the owner takes the suggested time: both have said yes to it
        if it.get("passto"):
            if it["list"] and it["passto"] not in it["members"]:
                raise ValueError("They aren't in this list")
            it["who"], it["passto"], it["why"] = it["passto"], None, ""
            it["state"] = "offered" if it["who"] != by else "open"
            if not it["list"]:
                it["members"] = list(dict.fromkeys([it["owner"], it["who"]]))
        elif it["proposed"]:
            it["due"], it["proposed"], it["why"] = it["proposed"], None, ""
            it["state"] = "open" if it["state"] == "offered" else it["state"]
    elif k == "pass":
        it["passto"], it["why"] = clean_pid(act.get("who")), line(act.get("why"), 300)
    elif k == "take":
        it["who"], it["state"] = by, "open"
    elif k == "start":
        it["state"] = "doing"
    elif k == "done":
        it["state"] = "done"
    elif k == "reopen":
        it["state"] = "open"
    elif k == "comment":
        it["comments"] = (it["comments"] + [{"id": act["id"], "by": by, "at": now, "text": words(act.get("text"), 1000, "a comment")}])[-60:]
    elif k == "check":
        for c in it["checklist"]:
            if c["id"] == act.get("item"):
                c["done"] = bool(act.get("done"))
    elif k == "edit":
        f = act.get("fields") or {}
        if "title" in f:
            it["title"] = line(f["title"], 300, "a task")
        if "notes" in f:
            it["notes"] = words(f["notes"], 4000)
        if "checklist" in f:
            it["checklist"] = clean_checklist(f["checklist"])
        if "due" in f and stamp(f["due"]) != it["due"]:
            it["due"], it["proposed"] = stamp(f["due"]), None
            if it["who"] and it["who"] != by and it["state"] in ("open", "doing"):
                it["state"] = "offered"  # a new deadline needs a new yes
        if "who" in f and (f["who"] or None) != it["who"]:
            who = clean_pid(f["who"]) if f["who"] else None
            if it["list"]:
                if who and who not in it["members"]:
                    raise ValueError("They aren't in this list")
            else:  # between two people: whoever had it before is out of it
                it["members"] = list(dict.fromkeys([it["owner"], *([who] if who else [])]))
            it["who"], it["proposed"], it["passto"], it["why"] = who, None, None, ""
            it["state"] = "offered" if who and who != by else "open"
        if it["kind"] == "reminder" and not it["due"]:
            raise ValueError("a reminder needs a time")
    elif k == "cancel":
        it["state"] = "cancelled"
    elif k == "delete":
        it["gone"] = True
    it["updated"] = max(now, it["updated"])
    return it


def _write(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


class Crew:
    def __init__(self, home: Path, peers, reminders, broadcast: Callable[[dict], Awaitable[None]], user: str = "",
                 hub_key=lambda: "", hub_url=lambda: "", addresses=lambda: [], allowed=lambda: True):
        self.dir = home / "crew"
        for d in (self.dir, self.dir / "blobs", self.dir / "files"):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.peers, self.rem, self.broadcast = peers, reminders, broadcast
        self.hub_key, self.hub_url, self.addresses, self.allowed = hub_key, hub_url, addresses, allowed
        self.file = self.dir / "state.json"
        s = {}
        if self.file.exists():
            s = json.loads(self.file.read_text())  # unreadable: stop loudly rather than start a new identity over it
        self.id: Identity | None = Identity(**s["identity"]) if s.get("identity") else None
        self.name: str = s.get("name") or user.title() or "Me"
        self.presence: dict = s.get("presence") if isinstance(s.get("presence"), dict) else {"mode": "available", "note": "", "until": 0}
        self.status_fn = lambda: {"mode": "available", "note": "", "until": 0}  # wired by server.py from calendar_hub
        self.people: dict[str, dict] = s.get("people", {})
        self.lists: dict[str, dict] = s.get("lists", {})
        self.rooms: dict[str, dict] = s.get("rooms", {})
        self.shared_skills: dict[str, dict] = s.get("shared_skills", {})
        self.items: dict[str, dict] = s.get("items", {})     # as the owner last sent it
        self.pending: dict[str, list] = s.get("pending", {})  # item id -> our acts the owner hasn't confirmed
        self.invites: dict[str, Any] = s.get("invites", {})  # secret -> expiry float OR {"exp", "uses", "squad", "rooms", "lists"}
        self.out: list[dict] = s.get("out", [])
        self.acks: list[str] = s.get("acks", [])              # hub envelopes handled, to be removed there
        self.seen: dict[str, float] = s.get("seen", {})
        self.msgs: dict[str, list] = {}
        self.room_msgs: dict[str, list] = {}
        self.hub = {"state": "off", "error": ""}
        self.jobs = None       # crewjobs.Jobs, set by the server
        self.kit = None        # crewkit.Kit, likewise
        self.vault = None      # vault.Vault: a secret a teammate sends goes straight into it, sealed
        self._call = None      # reaches our own other computers, once own_loop runs
        self.split = ""        # another own computer that has a crew of its own
        self.version = secrets.token_hex(4) + ":0"  # moves with every change; own computers compare it
        self._own_seen: dict[str, str] = {}
        self._wake, self._own_wake = asyncio.Event(), asyncio.Event()
        self._flushing: set[str] = set()
        self._direct_bad: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._passing: set[asyncio.Task] = set()

    # ---------------------------------------------------------------- storage
    def _save(self) -> None:
        a, n = self.version.split(":")
        self.version = f"{a}:{int(n) + 1}"
        if len(self.seen) > KEEP_SEEN:
            self.seen = dict(sorted(self.seen.items(), key=lambda x: x[1])[-KEEP_SEEN:])
        _write(self.file, {"identity": self.id.secret() if self.id else None, "name": self.name, "presence": self.presence,
                           "people": self.people, "lists": self.lists, "rooms": self.rooms, "shared_skills": self.shared_skills,
                           "items": self.items, "pending": self.pending, "invites": self.invites,
                           "out": self.out, "acks": self.acks, "seen": self.seen})

    def room_thread(self, rid: str) -> list[dict]:
        if rid not in self.room_msgs:
            clean_id(rid)
            try:
                self.room_msgs[rid] = json.loads((self.dir / f"r-{rid}.json").read_text())
            except FileNotFoundError:
                self.room_msgs[rid] = []
        return self.room_msgs[rid]

    def _save_room_thread(self, rid: str) -> None:
        self.room_msgs[rid] = sorted(self.room_thread(rid), key=lambda m: m["at"])[-KEEP_MESSAGES:]
        _write(self.dir / f"r-{rid}.json", self.room_msgs[rid])

    def thread(self, pid: str) -> list[dict]:
        if pid not in self.msgs:
            clean_pid(pid)
            try:
                self.msgs[pid] = json.loads((self.dir / f"m-{pid}.json").read_text())
            except FileNotFoundError:
                self.msgs[pid] = []
        return self.msgs[pid]

    def _save_thread(self, pid: str) -> None:
        self.msgs[pid] = sorted(self.thread(pid), key=lambda m: m["at"])[-KEEP_MESSAGES:]
        _write(self.dir / f"m-{pid}.json", self.msgs[pid])

    def _me(self) -> Identity:
        if not self.id:
            self.id = Identity()
            self._save()
        return self.id

    async def _changed(self) -> None:
        self._save()
        self._wake.set()
        self._own_wake.set()
        if self.jobs:
            self.jobs.check()
        await self.broadcast({"type": "crew_changed"})

    async def _tell(self, title: str, text: str, kind: str, **more) -> None:
        """A line on every screen, and a notification on the phone."""
        await self.broadcast({"type": "crew", "kind": kind, "title": title, "text": text[:400], **more})

    # ---------------------------------------------------------------- what the screens see
    def person(self, pid: str) -> str:
        if self.id and pid == self.id.pid:
            return self.name
        if pid in self.people:
            return self.people[pid]["name"]
        return next((x["names"][pid] for x in (*self.lists.values(), *self.rooms.values()) if pid in x.get("names", {})), "Someone")

    def item(self, iid: str) -> dict:
        """An item as it looks here: the owner's copy with our own unconfirmed acts on top."""
        it = self.items.get(iid)
        if not it or it["gone"]:
            raise KeyError(iid)
        return self._mine(it)

    def _mine(self, it: dict) -> dict:
        for act in self.pending.get(it["id"], []):
            try:
                it = apply(it, act, self.id.pid)
            except (ValueError, PermissionError):
                pass
        return it

    def public_item(self, it: dict) -> dict:
        me = self.id.pid
        it = self._mine(it)
        return {k: v for k, v in it.items() if k not in ("acts", "gone", "rev")} | {
            "names": {p: self.person(p) for p in [*it["members"], *([it["passto"]] if it.get("passto") else [])]}, "mine": it["who"] == me, "owned": it["owner"] == me,
            "waiting": bool(self.pending.get(it["id"])), "job": bool(it.get("job")), "work": self.jobs.summary(it["id"]) if self.jobs else None,
            "can": [k for k in ACTS if may(it, {"act": k}, me)]}

    def view(self) -> dict:
        now, me = time.time(), self.id.pid if self.id else ""
        people = []
        for p in self.people.values():
            t = self.thread(p["pid"])
            last = t[-1] if t else None
            people.append({"pid": p["pid"], "name": p["name"], "state": p["state"], "auto": p.get("auto", False),
                           "jobs": p.get("jobs", False), "can": p.get("can", []), "vault": bool(p.get("vault")),
                           "online": p["state"] == "friend" and now - p.get("heard", 0) < ONLINE, "heard": p.get("heard"),
                           "presence": self._active_presence(p.get("presence"), now),
                           "route": p.get("route", ""), "code": safety_code(me, p["pid"]),
                           "unread": sum(1 for m in t if m["by"] != me and m["at"] > p.get("read", 0)),
                           "last": {"text": last["text"] or (last.get("file") or {}).get("name", ""), "at": last["at"], "mine": last["by"] == me} if last else None})
        rooms = []
        for rm in self.rooms.values():
            if rm.get("gone"):
                continue
            rt = self.room_thread(rm["id"])
            last = rt[-1] if rt else None
            rooms.append({
                "id": rm["id"], "name": rm["name"], "topic": rm.get("topic", ""), "kind": rm.get("kind", "channel"),
                "alarm": rm.get("alarm", ""), "owner": rm["owner"], "owned": rm["owner"] == me,
                "members": rm["members"], "names": rm.get("names", {}),
                "unread": sum(1 for m in rt if m["by"] != me and m["at"] > rm.get("read", 0)),
                "last": {"text": last["text"], "by": last.get("name") or self.person(last["by"]), "at": last["at"]} if last else None,
            })
        skills_out = sorted(
            ({k: s[k] for k in ("id", "name", "description", "guide", "owner", "members", "rev", "updated", "accepted")}
             | {"owned": s["owner"] == me, "by_name": self.person(s["owner"])}
             for s in self.shared_skills.values() if not s.get("gone")),
            key=lambda s: (s.get("accepted", False), s["name"].lower()),
        )
        return {"kit": self.kit.view() if self.kit else None, "me": {"pid": me, "name": self.name, "presence": self.my_presence(now)}, "hub": self.hub, "split": self.split, "now": now,
                "people": sorted(people, key=lambda p: (p["state"] != "asking", p["name"].lower())),
                "rooms": sorted(rooms, key=lambda r: (r["kind"] != "warroom", -(r["last"]["at"] if r["last"] else 0), r["name"].lower())),
                "skills": skills_out,
                "lists": [{k: x[k] for k in ("id", "name", "owner", "members", "names")} | {"owned": x["owner"] == me}
                          for x in self.lists.values() if not x["gone"]],
                "items": sorted((self.public_item(i) for i in self.items.values() if not i["gone"]),
                                key=lambda i: (i["due"] or 9e10, i["created"]))}

    def messages(self, pid: str) -> list[dict]:
        if pid not in self.people:
            raise KeyError(pid)
        return self.thread(pid)

    async def read(self, pid: str) -> None:
        p = self.people[pid]
        t = self.thread(pid)
        newest = max((m["at"] for m in t), default=0)
        if newest > p.get("read", 0):
            p["read"] = newest
            await self._changed()

    # ---------------------------------------------------------------- rich presence
    @staticmethod
    def _clean_presence(raw: Any) -> dict:
        if not isinstance(raw, dict):
            return {"mode": "available", "note": "", "until": 0, "on_duty": False}
        mode = str(raw.get("mode") or "available").lower()
        if mode not in ("available", "focus", "meeting", "away", "dnd"):
            mode = "available"
        try:
            until = float(raw.get("until") or 0)
        except (TypeError, ValueError):
            until = 0.0
        return {"mode": mode, "note": line(raw.get("note"), 80), "until": until, "on_duty": bool(raw.get("on_duty"))}

    @classmethod
    def _active_presence(cls, raw: Any, now: float | None = None) -> dict:
        pr = cls._clean_presence(raw)
        t = now if now is not None else time.time()
        if pr["mode"] != "available" and pr["until"] and pr["until"] <= t:
            return {"mode": "available", "note": "", "until": 0, "on_duty": pr["on_duty"]}
        return pr

    def my_presence(self, now: float | None = None, include_duty: bool = True) -> dict:
        t = now if now is not None else time.time()
        ov = self._active_presence(self.presence, t)
        if ov["mode"] == "available" and not ov["note"]:
            try:
                ov = self._active_presence(self.status_fn(), t)
            except Exception:  # noqa: BLE001
                ov = {"mode": "available", "note": "", "until": 0, "on_duty": False}
        me = self.id.pid if self.id else ""
        ov["on_duty"] = bool(include_duty and me and self.kit and self.kit.on_duty() == me)
        return ov

    def person_busy(self, pid: str, now: float | None = None) -> bool:
        """True if this person (me or a teammate) is currently in focus, meeting, or dnd."""
        me = self.id.pid if self.id else ""
        pr = self.my_presence(now, include_duty=False) if pid == me else self._active_presence((self.people.get(pid) or {}).get("presence"), now)
        return pr["mode"] in ("focus", "meeting", "dnd")

    async def set_presence(self, mode: str = "available", note: str = "", minutes: int = 0) -> dict:
        m = str(mode or "available").lower()
        if m not in ("available", "focus", "meeting", "away", "dnd"):
            raise ValueError("Mode must be available, focus, meeting, away, or dnd")
        mins = max(0, min(1440, int(minutes or 0)))
        until = (time.time() + mins * 60) if (mins and m != "available") else 0
        self.presence = {"mode": m, "note": line(note, 80), "until": until}
        if self.id:
            self.ping(False)
        await self._changed()
        return self.my_presence()

    # ---------------------------------------------------------------- meeting someone
    def _card(self) -> dict:
        urls = [u for u in self.addresses() if private_url(u)]
        return {"name": self.name, "pc": self.rem.me["id"], "urls": urls[:6], "can": ["job", "kit", "rooms"], "vault": self.vault.public_key if self.vault else "",
                "presence": self.my_presence()}

    async def rename(self, name: str) -> None:
        self.name = line(name, 60, "your name")
        self._me()
        self.ping(True)
        await self._changed()

    @staticmethod
    def _invite_exp(entry: Any) -> float:
        return float(entry["exp"]) if isinstance(entry, dict) else float(entry or 0)

    async def invite(self, squad: str = "", rooms: list[str] | None = None, lists: list[str] | None = None, uses: int = 1) -> dict:
        me, now = self._me(), time.time()
        self.invites = {s: e for s, e in self.invites.items() if self._invite_exp(e) > now}
        if len(self.invites) >= 20:
            self.invites.pop(min(self.invites, key=lambda k: self._invite_exp(self.invites[k])))
        secret = b64(secrets.token_bytes(16))
        exp = now + INVITE_TTL
        squad_name = line(squad, 60) if squad else ""
        uses = max(1, min(int(uses or 1), 50))
        if squad_name or rooms or lists or uses > 1:
            rids = [r for r in (rooms or []) if r in self.rooms and self.rooms[r]["owner"] == me.pid and not self.rooms[r].get("gone")]
            lids = [l for l in (lists or []) if l in self.lists and self.lists[l]["owner"] == me.pid and not self.lists[l].get("gone")]
            self.invites[secret] = {"exp": exp, "uses": uses, "squad": squad_name or "Squad", "rooms": rids, "lists": lids}
        else:
            self.invites[secret] = exp
        self._save()
        self._own_wake.set()
        payload = {"k": me.keys(), "c": self._card(), "s": secret, "e": int(exp)}
        if squad_name:
            payload["sq"] = squad_name
        code = b64(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
        return {"link": self.hub_url().rstrip("/") + LINK + code, "expires": exp, "squad": squad_name, "uses": uses}

    def look(self, link: str) -> dict:
        """Who an invitation is from, before saying yes."""
        code = str(link or "").strip().split("#")[-1].strip()
        try:
            d = json.loads(unb64(code))
            pid, name, secret = check_keys(d["k"]), line(d["c"]["name"], 60, "a name"), str(d["s"])
        except (ValueError, KeyError, TypeError):
            raise ValueError("That isn't a whole invitation. Copy the full link and paste it again.") from None
        if float(d.get("e") or 0) < time.time():
            raise ValueError("That invitation has expired. Ask for a new one.")
        if pid == self._me().pid:
            raise ValueError("That's your own invitation. Send it to a teammate.")
        return {"pid": pid, "name": name, "code": safety_code(self.id.pid, pid),
                "squad": line(d.get("sq"), 60) if d.get("sq") else "",
                "known": self.people.get(pid, {}).get("state") == "friend",
                "_keys": d["k"], "_card": d["c"], "_secret": secret}

    async def join(self, link: str) -> dict:
        d = self.look(link)
        if not d["known"]:
            self._add_person(d["pid"], d["_keys"], d["_card"], "asked")
            self._post(d["pid"], {"t": "hello", "keys": self.id.keys(), "secret": d["_secret"]})
            await self._changed()
        return {k: v for k, v in d.items() if not k.startswith("_")}

    def _add_person(self, pid: str, keys: dict, card: dict, state: str) -> dict:
        p = self.people.get(pid) or {"pid": pid, "auto": False, "read": 0, "urls": {}}
        p |= {"keys": {k: str(keys[k]) for k in ("sign", "box", "sig")}, "state": state, "since": time.time(), "updated": time.time()}
        self.people[pid] = p
        self._take_card(p, card)
        return p

    def _take_card(self, p: dict, card: dict) -> bool:
        if not isinstance(card, dict):
            return False
        before = (p.get("name"), json.dumps(p.get("urls")), p.get("can"), json.dumps(p.get("presence")), p.get("vault", ""))
        try:
            p["vault"] = card["vault"] if len(unb64(card.get("vault") or "")) == 32 else ""
        except (ValueError, TypeError):
            p["vault"] = ""
        p["can"] = [c for c in ("job", "kit", "rooms") if isinstance(card.get("can"), list) and c in card["can"]]
        p["name"] = line(card.get("name"), 60) or p.get("name") or "Teammate"
        if "presence" in card:
            p["presence"] = self._clean_presence(card.get("presence"))
        pc = str(card.get("pc") or "")
        if ID_RE.match(pc):
            urls = [u for u in (private_url(x) for x in (card.get("urls") or [])[:6]) if u]
            p.setdefault("urls", {}).pop(pc, None)
            p["urls"][pc] = urls  # newest last
            for old in list(p["urls"])[:-6]:
                del p["urls"][old]
        return before != (p["name"], json.dumps(p.get("urls")), p["can"], json.dumps(p.get("presence")), p["vault"])

    async def accept(self, pid: str) -> None:
        p = self.people[pid]
        if p["state"] != "asking":
            raise ValueError("They haven't asked to join")
        p["state"], p["updated"], p["heard"] = "friend", time.time(), p.get("heard", 0)
        self._post(pid, {"t": "welcome"})
        self.ping(True, only=pid)  # their answer shows them online at once, not at the next round
        sq = p.pop("squad_enroll", None)
        if isinstance(sq, dict):
            for rid in sq.get("rooms") or []:
                rm = self.rooms.get(rid)
                if rm and rm["owner"] == self.id.pid and not rm.get("gone") and pid not in rm["members"]:
                    rm["members"].append(pid)
                    rm["names"][pid] = p["name"]
                    rm["rev"] += 1
                    rm["updated"] = time.time()
                    self._send_room(rm)
            for lid in sq.get("lists") or []:
                ls = self.lists.get(lid)
                if ls and ls["owner"] == self.id.pid and not ls.get("gone") and pid not in ls["members"]:
                    await self.change_list(lid, members=[*ls["members"], pid])
        await self._changed()

    async def trust(self, pid: str, auto: bool | None = None, jobs: bool | None = None) -> None:
        """auto: their tasks go straight onto the list. jobs: ones offered to both Alfreds are started by ours by itself."""
        p = self.people[pid]
        p["auto"] = p.get("auto", False) if auto is None else bool(auto)
        p["jobs"] = p.get("jobs", False) if jobs is None else bool(jobs)
        p["updated"] = time.time()
        await self._changed()

    async def remove(self, pid: str) -> None:
        """Out of the crew: their envelopes are refused from now on. What was shared one to one ends."""
        p = self.people[pid]
        self.out = [o for o in self.out if o["to"] != pid]
        self._post(pid, {"t": "bye"})
        await self._part(p)

    async def _part(self, p: dict) -> None:
        pid, now = p["pid"], time.time()
        p["state"], p["updated"] = "gone", now
        for x in list(self.lists.values()):
            if pid not in x["members"] or x["gone"]:
                continue
            if x["owner"] == pid:
                x["gone"] = True
            elif x["owner"] == self.id.pid:
                await self._drop_member(x, pid)
        for rm in list(self.rooms.values()):
            if pid not in rm["members"] or rm.get("gone"):
                continue
            if rm["owner"] == pid:
                rm["gone"] = True
            elif rm["owner"] == self.id.pid:
                rm["members"] = [m for m in rm["members"] if m != pid]
                rm["rev"] += 1
                rm["updated"] = now
                self._send_room(rm)
        for it in list(self.items.values()):
            if it["gone"] or pid not in it["members"]:
                continue
            if it["owner"] == pid:
                it["gone"] = True
                self.pending.pop(it["id"], None)
            elif it["owner"] == self.id.pid and it["who"] == pid:
                it |= {"who": None, "state": "open", "members": [m for m in it["members"] if m != pid], "rev": it["rev"] + 1, "updated": now}
                self._send_item(it)
            await self._bell(it["id"])
        await self._changed()

    # ---------------------------------------------------------------- talking
    async def say(self, pid: str, text: str, file: dict | None = None, by_alfred: bool = False) -> dict:
        self._friend(pid)
        text = words(text, 8000)
        if not text and not file:
            raise ValueError("Nothing to send")
        m = {"id": "m" + secrets.token_hex(8), "by": self.id.pid, "at": time.time(), "text": text, "state": "sending"}
        if file:
            m["file"] = file
        if by_alfred:
            m["alfred"] = True
        self.thread(pid).append(m)
        self._save_thread(pid)
        self._post(pid, {"t": "msg", "m": {k: m[k] for k in ("id", "at", "text", "file", "alfred") if k in m}}, mid=m["id"])
        await self._changed()
        return m

    async def send_file(self, pid: str, data: bytes, name: str, mime: str, text: str = "", by_alfred: bool = False) -> dict:
        self._friend(pid)
        if not data or len(data) > MAX_FILE:
            raise ValueError(f"Files up to {MAX_FILE // 2**20} MB")
        fid = "f" + secrets.token_hex(16)
        sealed, key = await asyncio.to_thread(seal_file, data)
        name = re.sub(r"[^\w.\- ()]+", "_", Path(name).name)[-120:] or "file"
        for path, content in ((self.dir / "blobs" / fid, sealed), (self.dir / "files" / fid, data)):
            path.write_bytes(content)
            os.chmod(path, 0o600)
        return await self.say(pid, text, {"id": fid, "key": key, "name": name, "size": len(data), "mime": line(mime, 100)}, by_alfred)

    def blob(self, fid: str) -> Path | None:
        """A sealed file for whoever knows its unguessable id; only the message's receiver has the key."""
        p = self.dir / "blobs" / fid
        return p if re.fullmatch(r"f[0-9a-f]{32}", fid or "") and p.is_file() else None

    def file_from(self, mid: str) -> str | None:
        """Whose conversation holds the message with this file."""
        return next((p for p in self.people for m in self.thread(p) if m["id"] == mid and m.get("file")), None)

    async def fetch(self, pid: str, mid: str) -> tuple[Path, dict]:
        """A message's file, opened; brought from the teammate's computer or the hub the first time."""
        m = next((m for m in self.messages(pid) if m["id"] == mid and m.get("file")), None)
        if not m:
            raise KeyError(mid)
        f = m["file"]
        path = self.dir / "files" / f["id"]
        if path.is_file():
            return path, f
        tries = [(u + "/api/crew/blob/" + f["id"], {}, True) for u in self._urls(self.people[pid])]
        if self.hub_key():
            tries.append((self.hub_url().rstrip("/") + "/api/crew/blob/" + f["id"], {"Authorization": f"Bearer {self.hub_key()}"}, False))
        for url, head, direct in tries:
            try:
                got = await asyncio.to_thread(http, "GET", url, None, head, 8 if direct else 60, direct, MAX_FILE + 64)
                data = await asyncio.to_thread(open_file, got, f["key"])
            except (RuntimeError, BadEnvelope):
                continue
            path.write_bytes(data)
            os.chmod(path, 0o600)
            return path, f
        raise RuntimeError(f"Can't get the file yet. {self.person(pid)}'s computer isn't reachable.")

    def _friend(self, pid: str) -> dict:
        p = self.people.get(pid)
        if not p or p["state"] != "friend":
            raise ValueError("You two aren't connected yet")
        return p

    def find(self, who: str) -> str:
        """A teammate by id or by (part of) their name."""
        k = str(who or "").strip().lower()
        friends = [p for p in self.people.values() if p["state"] == "friend"]
        for test in (lambda n: n == k, lambda n: k in n.split(), lambda n: k in n):
            hits = [p for p in friends if p["pid"] == who or (k and test(p["name"].lower()))]
            if len(hits) == 1:
                return hits[0]["pid"]
            if len(hits) > 1:
                break
        raise ValueError(f"no single teammate called {who!r}; the crew: {', '.join(p['name'] for p in friends) or 'nobody yet'}")

    # ---------------------------------------------------------------- lists and items
    async def make_list(self, name: str, members: list[str]) -> dict:
        me = self._me().pid
        pids = [me] + [p for p in dict.fromkeys(members or []) if p != me]
        for p in pids[1:]:
            self._friend(p)
        x = clean_list({"id": "l" + secrets.token_hex(8), "name": name, "owner": me, "members": pids,
                        "names": {p: self.person(p) for p in pids}, "rev": 1, "updated": time.time()})
        self.lists[x["id"]] = x
        self._send_list(x)
        await self._changed()
        return x

    async def change_list(self, lid: str, name: str | None = None, members: list[str] | None = None, delete: bool = False) -> None:
        x = self.lists[lid]
        me = self.id.pid
        if x["owner"] != me:
            raise PermissionError("Only the person who made the list can change it")
        if delete:
            x |= {"gone": True, "rev": x["rev"] + 1, "updated": time.time()}
            for it in [i for i in self.items.values() if i["list"] == lid and not i["gone"]]:
                it |= {"gone": True, "rev": it["rev"] + 1, "updated": time.time()}
                await self._bell(it["id"])
            self._send_list(x)  # a list that's gone takes its items with it on the other side
            return await self._changed()
        if name is not None:
            x["name"] = line(name, 60, "a list")
        if members is not None:
            new = [me] + [p for p in dict.fromkeys(members) if p != me]
            for p in new[1:]:
                if p not in x["members"]:
                    self._friend(p)
            for p in [p for p in x["members"] if p not in new]:
                await self._drop_member(x, p, tell=True)
            added = [p for p in new if p not in x["members"]]
            x["members"] = new
            x["names"] = {p: self.person(p) for p in new}
        else:
            added = []
        x |= {"rev": x["rev"] + 1, "updated": time.time()}
        self._send_list(x)
        if added:
            for it in self.items.values():
                if it["list"] == lid and not it["gone"]:
                    it |= {"members": list(x["members"]), "rev": it["rev"] + 1, "updated": time.time()}
                    self._send_item(it)
        await self._changed()

    async def _drop_member(self, x: dict, pid: str, tell: bool = False) -> None:
        if tell:
            self._post(pid, {"t": "list", "list": x | {"gone": True, "rev": x["rev"] + 1}})
        x["members"] = [p for p in x["members"] if p != pid]
        x["names"].pop(pid, None)
        x |= {"rev": x["rev"] + 1, "updated": time.time()}
        for it in self.items.values():
            if it["list"] == x["id"] and not it["gone"] and pid in it["members"]:
                it["members"] = [p for p in it["members"] if p != pid]
                if it["who"] == pid:
                    it["who"], it["state"] = None, "open"
                if it["by"] == pid:
                    it["by"] = it["owner"]
                it |= {"rev": it["rev"] + 1, "updated": time.time()}
                self._send_item(it)
        self._send_list(x)

    async def add(self, title: str, kind: str = "task", who: str | None = None, due=None, notes: str = "", checklist=None,
                  list_id: str | None = None, tz: str | None = None, job: bool = False) -> dict:
        me = self._me().pid
        if sum(1 for i in self.items.values() if not i["gone"]) >= MAX_ITEMS:
            raise ValueError("Too many tasks; delete some first")
        tz = str(tz or self.rem.tz)
        x = self.lists.get(list_id or "")
        if list_id and (not x or x["gone"]):
            raise KeyError(list_id)
        who = who or (None if x else me)
        if x:
            if who and who not in x["members"]:
                raise ValueError("They aren't in this list")
            owner, members = x["owner"], list(x["members"])
        else:
            if who != me:
                self._friend(who)
            owner, members = me, list(dict.fromkeys([me, who]))
        due = parse_when(due, tz) if due not in (None, "") else None
        if kind == "reminder" and (not due or due < time.time() - 60):
            raise ValueError("A reminder needs a time that hasn't passed")
        now = time.time()
        it = clean_item({"id": "i" + secrets.token_hex(8), "kind": kind, "list": x["id"] if x else None, "title": title, "notes": notes,
                         "due": due, "tz": tz, "checklist": checklist, "owner": owner, "who": who, "by": me,
                         "job": self.rem.me["id"] if job and who != me else "", "members": members,
                         "state": "offered" if who and who != me else "open", "rev": 1 if owner == me else 0, "created": now, "updated": now})
        self.items[it["id"]] = it
        if owner == me:
            self._send_item(it)
        else:
            self._post(owner, {"t": "add", "item": it})
        await self._bell(it["id"])
        await self._changed()
        return self.public_item(it)

    async def act(self, iid: str, act: str, **more) -> dict:
        it = self.item(iid)
        me = self.id.pid
        if act == "edit" and isinstance(more.get("fields"), dict) and more["fields"].get("due"):
            more["fields"] = more["fields"] | {"due": parse_when(more["fields"]["due"], it["tz"])}
        if act == "propose" and more.get("due"):
            more["due"] = parse_when(more["due"], it["tz"])
        if act == "edit" and (more.get("fields") or {}).get("who") not in (None, "", me) and not it["list"]:
            self._friend(more["fields"]["who"])
        if act == "agree" and it.get("passto") and not it["list"] and it["passto"] != me:
            self._friend(it["passto"])
        a = {k: v for k, v in more.items() if v is not None} | {"id": "a" + secrets.token_hex(8), "act": act, "at": time.time()}
        new = apply(it, a, me)  # raises when it isn't allowed
        if it["owner"] == me:
            before = list(self.items[iid]["members"])
            self.items[iid] = new | {"rev": it["rev"] + 1, "acts": (it["acts"] + [a["id"]])[-100:]}
            self._send_item(self.items[iid], also=before)
        else:
            self.pending.setdefault(iid, []).append(a)
            self._post(it["owner"], {"t": "act", "item": iid, "act": a})
        await self._bell(iid)
        await self._changed()
        return self.public_item(self.items[iid]) if not self.items[iid]["gone"] else {"id": iid, "gone": True}

    def _send_item(self, it: dict, also=()) -> None:
        for p in dict.fromkeys([*it["members"], *also]):
            if p != self.id.pid:
                self._post(p, {"t": "item", "item": it}, slot=f"item-{it['id']}")

    def _send_list(self, x: dict) -> None:
        for p in x["members"]:
            if p != self.id.pid:
                self._post(p, {"t": "list", "list": x}, slot=f"list-{x['id']}")

    # ---------------------------------------------------------------- group channels & war rooms
    def find_room(self, query: str) -> str | None:
        q = str(query or "").strip().lstrip("#").lower()
        if not q:
            return None
        for rm in self.rooms.values():
            if rm.get("gone"):
                continue
            if rm["id"] == query or rm["name"].lstrip("#").lower() == q:
                return rm["id"]
        return None

    def _send_room(self, rm: dict, also=()) -> None:
        wire = {k: rm[k] for k in ("id", "name", "topic", "kind", "alarm", "owner", "members", "names", "rev", "gone", "created", "updated")}
        for pid in set(rm["members"]) | set(also):
            if pid != self.id.pid and (self.people.get(pid) or {}).get("state") == "friend":
                self._post(pid, {"t": "room", "room": wire}, slot=f"room-{rm['id']}")

    async def make_room(self, name: str, members: list[str], topic: str = "", kind: str = "channel", alarm: str = "") -> dict:
        me = self._me().pid
        kind = "warroom" if kind == "warroom" else "channel"
        clean_name = line(name, 60, "room name")
        if kind == "channel" and not clean_name.startswith("#"):
            clean_name = "#" + clean_name
        who = [me] + [p for p in dict.fromkeys(members) if p != me and (self.people.get(p) or {}).get("state") == "friend"]
        if len(who) < 2 and kind != "warroom":
            raise ValueError("Choose at least one teammate for the channel")
        now = time.time()
        rm = {"id": "rm_" + secrets.token_hex(6), "name": clean_name, "topic": line(topic, 200), "kind": kind,
              "alarm": line(alarm, 40), "owner": me, "members": who, "names": {p: self.person(p) for p in who},
              "rev": 1, "read": now, "gone": False, "created": now, "updated": now}
        self.rooms[rm["id"]] = rm
        self._send_room(rm)
        await self._changed()
        return rm

    async def change_room(self, rid: str, name: str | None = None, members: list[str] | None = None,
                          topic: str | None = None, delete: bool = False) -> dict:
        rm = self.rooms[clean_id(rid)]
        me = self._me().pid
        if rm["owner"] != me or rm.get("gone"):
            raise PermissionError("Only the person who created this room can change it")
        old_members = list(rm["members"])
        if delete:
            rm["gone"], rm["rev"], rm["updated"] = True, rm["rev"] + 1, time.time()
            self._send_room(rm, also=old_members)
            await self._changed()
            return rm
        if name is not None:
            n = line(name, 60, "room name")
            rm["name"] = n if (rm["kind"] == "warroom" or n.startswith("#")) else "#" + n
        if topic is not None:
            rm["topic"] = line(topic, 200)
        if members is not None:
            rm["members"] = [me] + [p for p in dict.fromkeys(members) if p != me and (self.people.get(p) or {}).get("state") == "friend"]
        rm["names"] = {p: self.person(p) for p in rm["members"]}
        rm["rev"], rm["updated"] = rm["rev"] + 1, time.time()
        self._send_room(rm, also=old_members)
        await self._changed()
        return rm

    def room_messages(self, rid: str) -> list[dict]:
        rm = self.rooms.get(clean_id(rid))
        if not rm or rm.get("gone"):
            raise KeyError(rid)
        return self.room_thread(rid)

    async def read_room(self, rid: str) -> None:
        rm = self.rooms.get(clean_id(rid))
        if not rm:
            return
        newest = max((m["at"] for m in self.room_thread(rid)), default=0)
        if newest > rm.get("read", 0):
            rm["read"] = newest
            await self._changed()

    async def room_say(self, rid: str, text: str, by_alfred: bool = False, system: bool = False) -> dict:
        rm = self.rooms[clean_id(rid)]
        me = self._me().pid
        if rm.get("gone") or me not in rm["members"]:
            raise PermissionError("Not in that room")
        body = words(text, 8000, "a message")
        m = {"id": "g" + secrets.token_hex(8), "by": me, "name": self.name, "at": time.time(), "text": body}
        if by_alfred:
            m["alfred"] = True
        if system:
            m["system"] = True
        t = self.room_thread(rid)
        t.append(m)
        self._save_room_thread(rid)
        rm["read"] = m["at"]
        targets = [p for p in rm["members"] if p != me and (self.people.get(p) or {}).get("state") == "friend"]
        if rm["owner"] != me and rm["owner"] not in targets and (self.people.get(rm["owner"]) or {}).get("state") == "friend":
            targets.append(rm["owner"])
        for pid in targets:
            self._post(pid, {"t": "rmsg", "room": rid, "m": m})
        await self._changed()
        return m

    # ---------------------------------------------------------------- shared crew skills / runbooks
    async def share_skill(self, name: str, description: str, guide: str, members: list[str]) -> dict:
        me = self._me().pid
        slug = re.sub(r"[^\w-]+", "-", line(name, 60, "skill name").lower()).strip("-")
        if not slug:
            raise ValueError("Give the runbook a name")
        desc = line(description, 200) or slug
        body = words(guide, 16000, "the runbook steps")
        who = [me] + [p for p in dict.fromkeys(members) if p != me and (self.people.get(p) or {}).get("state") == "friend"]
        if len(who) < 2:
            raise ValueError("Choose at least one teammate to share it with")
        sid = f"sk_{slug}_{me[:8]}"
        prev = self.shared_skills.get(sid)
        rev = (prev["rev"] + 1) if prev else 1
        sk = {"id": sid, "name": slug, "description": desc, "guide": body, "owner": me, "members": who,
              "rev": rev, "updated": time.time(), "accepted": True, "gone": False}
        self.shared_skills[sid] = sk
        wire = {k: sk[k] for k in ("id", "name", "description", "guide", "owner", "members", "rev", "updated", "gone")}
        for pid in who:
            if pid != me:
                self._post(pid, {"t": "skill", "skill": wire}, slot=f"skill-{sid}")
        await self._changed()
        return sk

    async def accept_skill(self, sid: str) -> dict:
        sk = self.shared_skills[clean_id(sid)]
        if sk.get("gone"):
            raise KeyError(sid)
        skills_dir = self.dir.parent / "skills"
        skills_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        slug = re.sub(r"[^\w-]+", "-", sk["name"].lower()).strip("-") or "runbook"
        content = f"---\nname: {slug}\ndescription: {sk['description']}\n---\n{sk['guide']}\n"
        (skills_dir / f"{slug}.md").write_text(content, encoding="utf-8")
        sk["accepted"] = True
        await self._changed()
        return sk

    async def remove_skill(self, sid: str) -> None:
        sk = self.shared_skills[clean_id(sid)]
        me = self._me().pid
        if sk["owner"] == me:
            sk["gone"], sk["rev"], sk["updated"] = True, sk["rev"] + 1, time.time()
            wire = {k: sk[k] for k in ("id", "name", "description", "guide", "owner", "members", "rev", "updated", "gone")}
            for pid in sk["members"]:
                if pid != me and (self.people.get(pid) or {}).get("state") == "friend":
                    self._post(pid, {"t": "skill", "skill": wire}, slot=f"skill-{sid}")
        else:
            self.shared_skills.pop(sid, None)
        await self._changed()

    # ---- the bell: what's accepted and has a time rings on this person's devices only
    @staticmethod
    def bell_id(iid: str) -> str:
        return "c" + hashlib.sha256(iid.encode()).hexdigest()[:20]  # the same on all of one's computers

    async def _bell(self, iid: str) -> None:
        it, rid = self.items.get(iid), self.bell_id(iid)
        it = self._mine(it) if it else None
        have = self.rem.items.get(rid)
        want = None
        if it and not it["gone"] and it["who"] == self.id.pid and it["due"] and it["state"] in ("open", "doing"):
            at = it["due"]
            if it["kind"] == "task" and at - 1800 > time.time():
                at -= 1800  # a task rings half an hour before it's due
            who = "" if it["by"] == self.id.pid else f" (from {self.person(it['by'])})"
            soon = "Due in half an hour: " if at != it["due"] else "Due now: " if it["kind"] == "task" else ""
            want = {"text": f"{soon}{it['title']}{who}"[:300], "at": at}
        if want:
            times = (want["at"], it["due"], it["due"] - 1800) if have and have.get("fired") else (want["at"],)
            if have and not have["deleted"] and any(abs(have["at"] - t) < 1 for t in times):  # set, or already rung for this
                if have["text"] != want["text"] and not have.get("fired"):
                    await self.rem.update(rid, {"text": want["text"]})
                return
            if want["at"] < time.time() - 60:  # already past: nothing to ring, and no old time left behind
                if have and not have["deleted"]:
                    await self.rem.delete(rid)
                return
            try:
                ZoneInfo(it["tz"])
                tz = it["tz"]
            except Exception:
                tz = self.rem.tz
            await self.rem.put(rid, want["text"], want["at"], tz)
        elif have and not have["deleted"]:
            await self.rem.delete(rid)

    async def rang_done(self, rid: str) -> None:
        """Done pressed on a ring: a reminder is finished; a task isn't, just because its bell was heard."""
        for it in list(self.items.values()):
            if self.id and self.bell_id(it["id"]) == rid and it["kind"] == "reminder" and not it["gone"]:
                if self.item(it["id"])["state"] in ("open", "doing"):
                    await self.act(it["id"], "done")
                return

    # ---------------------------------------------------------------- envelopes in
    def _known_key(self, pid: str, payload: dict) -> str | None:
        p = self.people.get(pid)
        ev = payload.get("ev") or {}
        if ev.get("t") == "hello":  # someone new: their own keys, and only with an invitation of ours
            if check_keys(ev.get("keys") or {}) != pid or self._invite_exp(self.invites.get(str(ev.get("secret")))) < time.time():
                if not (p and p["state"] in ("friend", "asking")):
                    return None
                return p["keys"]["sign"]
            return ev["keys"]["sign"]
        if p and (p["state"] in ("friend", "asked") or (p["state"] == "asking" and ev.get("t") == "bye")):
            return p["keys"]["sign"]
        return None

    async def receive(self, env: dict, route: str) -> str:
        """One envelope from the wire. Returns its ack secret; raises BadEnvelope."""
        if not self.id or not isinstance(env, dict):
            raise BadEnvelope("nobody here")
        async with self._lock:
            pay = self.id.open(env, self._known_key)
            try:
                pid, eid, ev, ack = pay["from"], clean_id(pay["id"]), pay["ev"], str(pay["ack"])[:64]
                kind = ev["t"]
            except (KeyError, TypeError, ValueError):
                raise BadEnvelope("nothing in it") from None
            if eid in self.seen:
                return ack
            try:
                if kind == "hello":
                    await self._on_hello(pid, ev, pay.get("card"))
                else:
                    p = self.people[pid]
                    if p["state"] == "asked" and kind != "bye":  # only someone who said yes to us writes back
                        p["state"], p["updated"] = "friend", time.time()
                        await self._tell("Crew", f"{p['name']} is in your crew now.", "joined", pid=pid)
                    was_on = time.time() - p.get("heard", 0) < ONLINE
                    p["heard"], p["route"] = time.time(), route
                    moved = self._take_card(p, pay.get("card"))
                    handler = {"welcome": None, "ping": None, "bye": self._on_bye, "msg": self._on_msg, "got": self._on_got,
                               "item": self._on_item, "act": self._on_act, "add": self._on_add, "list": self._on_list, "job": self._on_job,
                               "room": self._on_room, "rmsg": self._on_rmsg, "skill": self._on_skill, "secret": self._on_secret,
                               **({k: self._on_job for k in KIT_KINDS} if self.kit else {})}.get(kind)
                    if handler:
                        await handler(p, ev)
                    if kind == "ping":
                        if ev.get("ask"):
                            self.ping(only=pid)
                        if was_on and not moved:
                            return ack  # nothing new to store or show
            except (KeyError, ValueError, TypeError, PermissionError, AttributeError) as e:
                # Well sealed but senseless (or not theirs to do): refused for good, not tried again.
                print(f"[alfred crew] ignored {kind!r} from {pid}: {e!r}", flush=True)
            self.seen[eid] = time.time()
            await self._changed()
            return ack

    async def _on_hello(self, pid: str, ev: dict, card) -> None:
        old = self.people.get(pid)
        sec = str(ev.get("secret"))
        entry = self.invites.get(sec)
        if not entry or self._invite_exp(entry) < time.time():
            self.invites.pop(sec, None)
            return
        squad_enroll = None
        if isinstance(entry, dict):
            entry["uses"] = int(entry.get("uses", 1)) - 1
            squad_enroll = {"squad": entry.get("squad", ""), "rooms": list(entry.get("rooms") or []), "lists": list(entry.get("lists") or [])}
            if entry["uses"] <= 0:
                self.invites.pop(sec, None)
        else:
            self.invites.pop(sec, None)
        if old and old["state"] == "friend":
            self._post(pid, {"t": "welcome"})
            return
        p = self._add_person(pid, ev["keys"], card, "asking")
        if squad_enroll:
            p["squad_enroll"] = squad_enroll
        who_tag = f" ({squad_enroll['squad']})" if squad_enroll and squad_enroll.get("squad") else ""
        await self._tell("Crew", f"{p['name']}{who_tag} wants to join your crew.", "asking", pid=pid)

    async def _on_bye(self, p: dict, ev: dict) -> None:
        await self._part(p)
        await self._tell("Crew", f"{p['name']} left your crew.", "left", pid=p["pid"])

    async def _on_msg(self, p: dict, ev: dict) -> None:
        d = ev["m"]
        m = {"id": clean_id(d["id"]), "by": p["pid"], "at": min(float(d["at"]), time.time()), "text": words(d.get("text"), 8000)}
        if d.get("alfred"):
            m["alfred"] = True
        if d.get("file"):
            f = d["file"]
            if not re.fullmatch(r"f[0-9a-f]{32}", str(f["id"])) or len(unb64(f["key"])) != 32:
                raise ValueError("not a file")
            m["file"] = {"id": f["id"], "key": str(f["key"]), "name": re.sub(r"[^\w.\- ()]+", "_", str(f.get("name")))[-120:].lstrip(".") or "file",
                         "size": max(0, int(f.get("size") or 0)), "mime": line(f.get("mime"), 100)}
        t = self.thread(p["pid"])
        if any(x["id"] == m["id"] for x in t):
            return
        if t and m["at"] <= t[-1]["at"]:
            m["at"] = min(time.time(), t[-1]["at"] + 0.001)  # arrival order, whatever their clock says
        t.append(m)
        self._save_thread(p["pid"])
        self._post(p["pid"], {"t": "got", "m": m["id"]})
        await self._tell(p["name"], m["text"] or f"Sent you {m['file']['name']}" if m.get("file") else m["text"], "message", pid=p["pid"])

    async def _on_job(self, p: dict, ev: dict) -> None:
        """Their Alfred about a task (crewjobs.py). It may be another of our computers that's working on it."""
        to = str(ev.get("to") or "")
        if to and to != self.rem.me["id"] and to in self.peers.items and self._call:
            t = asyncio.create_task(self._pass_on(to, p["pid"], ev))
            self._passing.add(t)
            t.add_done_callback(self._passing.discard)
        else:
            await self._hear(p["pid"], ev)

    async def _hear(self, pid: str, ev: dict) -> None:
        if ev["t"] == "job" and self.jobs:
            await self.jobs.receive(pid, ev)
        elif ev["t"] in KIT_KINDS and self.kit:
            await self.kit.receive(pid, ev)

    async def _pass_on(self, to: str, pid: str, ev: dict) -> None:
        for wait in (2, 10, 60, 300, 0):
            try:
                ans = await self._call(self.peers.items[to], "/api/crew/own", {"pid": self.id.pid, "seen": self.version, "job": {"from": pid, "ev": ev}})
                if ans.get("took"):
                    return
            except (RuntimeError, KeyError):
                pass
            await asyncio.sleep(wait)
        await self._tell(self.people[pid]["name"], f"Their Alfred answered your other computer, and it can't be reached: {words(ev.get('text'), 300)}", "item",
                         item=str(ev.get("item") or ""))

    async def own_job(self, d: dict) -> bool:
        """The same, brought by another of our own computers."""
        if (self.people.get(d["from"]) or {}).get("state") == "friend":
            await self._hear(d["from"], d["ev"])
        return True

    async def _on_got(self, p: dict, ev: dict) -> None:
        self._mark(p["pid"], str(ev.get("m")), "delivered")

    def _mark(self, pid: str, mid: str, state: str) -> None:
        order = ("sending", "hub", "delivered")
        for m in reversed(self.thread(pid)):
            if m["id"] == mid and "state" in m and order.index(state) > order.index(m["state"]):
                m["state"] = state
                self._save_thread(pid)
                return

    async def _on_list(self, p: dict, ev: dict) -> None:
        x = clean_list(ev["list"])
        cur = self.lists.get(x["id"])
        if x["owner"] != p["pid"] or (cur and cur["owner"] != p["pid"]):
            raise PermissionError("not their list")
        if cur and x["rev"] <= cur["rev"]:
            return
        if self.id.pid not in x["members"]:
            raise ValueError("not in it")
        if not cur and not x["gone"]:
            await self._tell("Crew", f"{p['name']} shared the list \"{x['name']}\" with you.", "list", list=x["id"])
        self.lists[x["id"]] = x
        if x["gone"]:
            for it in self.items.values():
                if it["list"] == x["id"] and it["owner"] == p["pid"] and not it["gone"]:
                    it["gone"], it["updated"] = True, time.time()
                    self.pending.pop(it["id"], None)
                    await self._bell(it["id"])

    async def _on_room(self, p: dict, ev: dict) -> None:
        d = ev["room"]
        rid = clean_id(d["id"])
        owner = clean_pid(d["owner"])
        cur = self.rooms.get(rid)
        if owner != p["pid"] or (cur and cur["owner"] != p["pid"]):
            raise PermissionError("not their room")
        rev = int(d.get("rev") or 1)
        if cur and rev <= cur.get("rev", 0):
            return
        members = [clean_pid(x) for x in d.get("members") or []][:40]
        gone = bool(d.get("gone")) or (self.id.pid not in members)
        rm = {
            "id": rid, "name": line(d.get("name"), 60, "room"), "topic": line(d.get("topic"), 200),
            "kind": "warroom" if d.get("kind") == "warroom" else "channel", "alarm": line(d.get("alarm"), 40),
            "owner": owner, "members": members, "names": {clean_pid(k): line(v, 60) for k, v in (d.get("names") or {}).items()},
            "rev": rev, "read": (cur or {}).get("read", 0), "gone": gone,
            "created": min(float(d.get("created") or time.time()), time.time()),
            "updated": min(float(d.get("updated") or time.time()), time.time()),
        }
        self.rooms[rid] = rm
        if not cur and not gone:
            what = "opened a War Room" if rm["kind"] == "warroom" else "added you to channel"
            await self._tell(rm["name"], f"{p['name']} {what} {rm['name']}.", "room", room=rid, ring=(rm["kind"] == "warroom"))

    async def _on_rmsg(self, p: dict, ev: dict) -> None:
        rid = clean_id(ev["room"])
        rm = self.rooms.get(rid)
        if not rm or rm.get("gone") or p["pid"] not in rm["members"]:
            raise PermissionError("not in room")
        d = ev["m"]
        mid = clean_id(d["id"])
        sender = clean_pid(d.get("by") or p["pid"])
        if sender != p["pid"] and p["pid"] != rm["owner"]:
            raise PermissionError("cannot relay for someone else")
        if sender not in rm["members"]:
            raise PermissionError("sender not in room")
        m = {"id": mid, "by": sender, "name": line(d.get("name"), 60) or self.person(sender),
             "at": min(float(d.get("at") or time.time()), time.time()), "text": words(d.get("text"), 8000, "msg")}
        if d.get("alfred"):
            m["alfred"] = True
        if d.get("system"):
            m["system"] = True
        t = self.room_thread(rid)
        if any(x["id"] == mid for x in t):
            return
        if t and m["at"] <= t[-1]["at"]:
            m["at"] = min(time.time(), t[-1]["at"] + 0.001)
        t.append(m)
        self._save_room_thread(rid)
        if rm["owner"] == self.id.pid:
            for other in rm["members"]:
                if other not in (self.id.pid, p["pid"], sender) and (self.people.get(other) or {}).get("state") == "friend":
                    self._post(other, {"t": "rmsg", "room": rid, "m": m})
        if sender != self.id.pid:
            await self._tell(f"{rm['name']} · {m['name']}", m["text"], "room", room=rid)

    async def send_secret(self, iid: str, pid: str) -> None:
        """An item of the vault for a teammate, sealed for their vault before it even waits in our queue."""
        p = self.people.get(clean_pid(pid)) or {}
        if p.get("state") != "friend":
            raise ValueError("They aren't in your crew.")
        if not p.get("vault"):
            raise ValueError(f"{p['name']} has no vault yet, or an older Alfred. Once they have made one, try again.")
        self._post(p["pid"], {"t": "secret", "blob": self.vault.pack(iid, p["vault"], self._me().pid, p["pid"])})
        await self._changed()

    async def _on_secret(self, p: dict, ev: dict) -> None:
        if not self.vault or p["state"] != "friend":
            raise ValueError("no vault here")
        self.vault.receive(str(ev["blob"]), p["pid"], p["name"], self.id.pid)
        await self._tell("Vault", f"{p['name']} sent you a secret. Open the vault to keep it.", "secret", pid=p["pid"])

    async def _on_skill(self, p: dict, ev: dict) -> None:
        d = ev["skill"]
        sid = clean_id(d["id"])
        owner = clean_pid(d["owner"])
        cur = self.shared_skills.get(sid)
        if owner != p["pid"] or (cur and cur["owner"] != p["pid"]):
            raise PermissionError("not their skill")
        rev = int(d.get("rev") or 1)
        if cur and rev <= cur.get("rev", 0):
            return
        gone = bool(d.get("gone"))
        sk = {"id": sid, "name": re.sub(r"[^\w-]+", "-", line(d.get("name"), 60, "skill").lower()).strip("-") or "runbook",
              "description": line(d.get("description"), 200), "guide": words(d.get("guide"), 16000),
              "owner": owner, "members": [clean_pid(x) for x in d.get("members") or []][:40],
              "rev": rev, "updated": min(float(d.get("updated") or time.time()), time.time()),
              "accepted": False, "gone": gone}
        self.shared_skills[sid] = sk
        if not gone:
            await self._tell("Crew runbook", f"{p['name']} shared the runbook \"{sk['name']}\". Open Crew → Runbooks to accept it.", "skill", skill=sid)

    async def _on_item(self, p: dict, ev: dict) -> None:
        it = clean_item(ev["item"])
        me, cur = self.id.pid, self.items.get(it["id"])
        if it["owner"] != p["pid"] or (cur and cur["owner"] != p["pid"]):
            raise PermissionError("not theirs")
        if cur and it["rev"] <= cur["rev"]:
            return
        if not cur and len(self.items) >= MAX_ITEMS * 2:
            raise ValueError("full")
        if me not in it["members"]:
            if cur:  # taken off it
                cur["gone"], cur["updated"] = True, time.time()
                self.pending.pop(it["id"], None)
                await self._bell(it["id"])
            return
        # A copy may say "accepted" only if we did: otherwise it could ring here without our yes.
        acts = self.pending.get(it["id"], [])
        ours = cur and cur["by"] == me  # never take their word for it that we made it
        if it["who"] == me and not ours and it["state"] in ("open", "doing"):
            yes = bool(cur and cur["who"] == me and cur["state"] in ("open", "doing", "done") and cur["due"] == it["due"])
            agreed = cur and cur["who"] == me and self._mine(cur)["proposed"] and self._mine(cur)["proposed"] == it["due"]
            if not yes and not agreed and not any(a["act"] in ("accept", "take", "reopen") for a in acts):
                it["state"] = "offered"
        before = self._mine(cur) if cur else None
        self.items[it["id"]] = it
        left = [a for a in acts if a["id"] not in it["acts"]]
        if left:
            self.pending[it["id"]] = left
        else:
            self.pending.pop(it["id"], None)
        for a in left:  # confirmed nowhere though sent a while ago: the owner's other computer may have missed it
            if time.time() - a["at"] > 120 and not any(o["ev"].get("act", {}).get("id") == a["id"] for o in self.out):
                self._post(it["owner"], {"t": "act", "item": it["id"], "act": a})
        now = self._mine(it)
        if not it["gone"]:
            if now["who"] == me and now["state"] == "offered" and not (before and before["who"] == me and before["state"] == "offered" and before["due"] == now["due"]):
                if self._starts(p, now):
                    await self.jobs.start(it["id"])
                    await self._tell(p["name"], f"Alfred started on: {it['title']}", "item", item=it["id"])
                elif p.get("auto"):
                    await self.act(it["id"], "accept")
                    await self._tell(p["name"], f"Added to your list: {it['title']}", "item", item=it["id"])
                else:
                    what = "wants to remind you" if it["kind"] == "reminder" else "asks you to do this"
                    await self._tell(f"{p['name']} {what}", it["title"] + self._when(it), "offer", item=it["id"], id=it["id"])
            elif before:
                await self._news(before, now, p["name"], p["pid"])
        elif before and not before["gone"]:
            await self._news(before, now, p["name"], p["pid"])
        await self._bell(it["id"])

    def _starts(self, p: dict, it: dict) -> bool:
        """The person lets their Alfred start by itself on what this teammate offers both Alfreds."""
        return bool(p.get("jobs") and it.get("job") and self.jobs and it["by"] == p["pid"] and it["kind"] == "task"
                    and (self.jobs.jobs.get(it["id"]) or {}).get("state") not in ("working", "waiting", "asking"))

    async def _on_act(self, p: dict, ev: dict) -> None:
        it, a = self.items[clean_id(ev["item"])], ev["act"]
        if it["owner"] != self.id.pid or it["gone"]:
            raise PermissionError("not ours")
        aid = clean_id(a["id"])
        if aid in it["acts"] or p["pid"] not in it["members"]:
            return
        a = {k: a.get(k) for k in ("act", "why", "due", "text", "item", "done", "who")} | {"id": aid, "at": min(float(a.get("at") or 0), time.time())}
        try:
            new = apply(it, a, p["pid"])
        except (ValueError, PermissionError):
            new = it  # refused: said by listing it as handled, so their screen drops it
        self.items[it["id"]] = new = new | {"rev": it["rev"] + 1, "acts": (it["acts"] + [aid])[-100:], "updated": time.time()}
        self._send_item(new)
        await self._news(it, new, p["name"], p["pid"])
        await self._bell(it["id"])

    async def _on_add(self, p: dict, ev: dict) -> None:
        d = clean_item(ev["item"])
        x = self.lists[d["list"]]
        if x["owner"] != self.id.pid or x["gone"] or p["pid"] not in x["members"] or d["id"] in self.items:
            raise PermissionError("not addable")
        if len(self.items) >= MAX_ITEMS * 2:
            raise ValueError("full")
        who = d["who"] if d["who"] in x["members"] else None
        it = d | {"owner": self.id.pid, "by": p["pid"], "members": list(x["members"]), "who": who, "comments": [], "acts": [], "gone": False,
                  "state": "offered" if who and who != p["pid"] else "open", "proposed": None, "why": "", "rev": 1, "updated": time.time()}
        self.items[it["id"]] = it
        self._send_item(it)
        if who == self.id.pid and self._starts(p, it):
            await self.jobs.start(it["id"])
        elif who == self.id.pid and p.get("auto"):
            await self.act(it["id"], "accept")
        elif who == self.id.pid:
            await self._tell(f"{p['name']} asks you to do this", it["title"] + self._when(it), "offer", item=it["id"], id=it["id"])
        else:
            await self._tell(x["name"], f"{p['name']} added: {it['title']}", "item", item=it["id"])

    def _when(self, it: dict) -> str:
        if not it["due"]:
            return ""
        return time.strftime(" · %a %d %b %H:%M", time.localtime(it["due"]))

    async def _news(self, old: dict, new: dict, by: str, pid: str) -> None:
        """What changed, in a few words, for the people it concerns."""
        me, t = self.id.pid, new["title"]
        if new["gone"] and not old["gone"]:
            return await self._tell(by, f"Deleted: {t}", "item") if me in (old["who"], old["by"]) else None
        if len(new["comments"]) > len(old["comments"]) and new["comments"][-1]["by"] != me:
            c = new["comments"][-1]
            return await self._tell(f"{self.person(c['by'])} on \"{t}\"", c["text"], "item", item=new["id"])
        if me not in (new["by"], new["owner"], new["who"]):
            return
        who = self.person(new["who"]) if new["who"] else by
        if new.get("passto") and new["passto"] != old.get("passto") and new["who"] != me:
            return await self._tell(f"{who} would like to hand this over", f"{t}, to {self.person(new['passto'])}. Do you agree?", "item", item=new["id"])
        if new["proposed"] and new["proposed"] != old["proposed"] and new["who"] != me:
            return await self._tell(f"{who} suggests another time", t + self._when({"due": new["proposed"]}), "item", item=new["id"])
        if new["state"] != old["state"] or new["who"] != old["who"]:
            if new["state"] == "cancelled":
                return await self._tell(by, f"Cancelled: {t}", "item", item=new["id"])
            if new["who"] == me:
                return
            if new["state"] == "done" and self.jobs and (self.jobs.jobs.get(new["id"]) or {}).get("state") == "done":
                return  # their Alfred's report said so already
            said = {"open": "accepted", "doing": "started", "done": "finished", "declined": "can't do"}.get(new["state"])
            if said and new["who"]:
                why = f" ({new['why']})" if new["state"] == "declined" and new["why"] else ""
                await self._tell(f"{who} {said}", t + why, "item", item=new["id"])

    # ---------------------------------------------------------------- envelopes out
    def _post(self, pid: str, ev: dict, slot: str = "", mid: str = "") -> None:
        """Queue an event. A newer one with the same slot replaces one still waiting (the latest copy is enough)."""
        if pid not in self.people:
            return  # someone in a list we aren't connected with: the list's owner tells them
        ev = json.loads(json.dumps(ev))
        if slot:
            self.out = [o for o in self.out if not (o["to"] == pid and o.get("slot") == slot)]
        self.out.append({"id": "e" + secrets.token_hex(10), "to": pid, "ev": ev, "slot": slot, "mid": mid, "tries": 0, "next": 0, "at": time.time()})
        self._wake.set()

    def ping(self, ask: bool = False, only: str = "") -> None:
        for p in self.people.values():
            if p["state"] == "friend" and only in ("", p["pid"]):
                self._post(p["pid"], {"t": "ping", "ask": ask}, slot="ping")

    @staticmethod
    def _urls(p: dict) -> list[str]:
        out = []
        for urls in reversed(list(p.get("urls", {}).values())):
            out += [u for u in urls if u not in out and private_url(u)]
        good = p.get("good")
        return ([good] if good in out else []) + [u for u in out if u != good]

    async def _deliver(self, o: dict) -> str:
        """'direct', 'hub' or raises RuntimeError."""
        p, ack = self.people[o["to"]], b64(secrets.token_bytes(12))
        env = self.id.seal(p["pid"], p["keys"]["box"], {"id": o["id"], "ack": ack, "card": self._card(), "ev": o["ev"]})
        why = "no way to reach them yet"
        if self._direct_bad.get(p["pid"], 0) < time.time():
            urls = self._urls(p)
            for u in urls:
                try:
                    ans = json.loads(await asyncio.to_thread(http, "POST", u + "/api/crew/inbox", env, None, 4, True, 10_000))
                    if ans.get("ack") == ack:
                        p["good"] = u
                        return "direct"
                    why = "someone else answers at their address"
                except (RuntimeError, ValueError, AttributeError) as e:
                    why = str(e)
            if urls:
                self._direct_bad[p["pid"]] = time.time() + 60
        if not self.hub_key():
            raise RuntimeError(why)
        base, head = self.hub_url().rstrip("/"), {"Authorization": f"Bearer {self.hub_key()}"}
        f = (o["ev"].get("m") or {}).get("file") if o["ev"]["t"] == "msg" else None
        if f and (path := self.blob(f["id"])):
            await asyncio.to_thread(http, "PUT", f"{base}/api/crew/blob/{f['id']}", path.read_bytes(), head, 120)
        await asyncio.to_thread(http, "POST", f"{base}/api/crew/send",
                                {"to": p["pid"], "id": o["id"], "env": json.dumps(env), "slot": o["slot"] if o["slot"] == "ping" else ""}, head, 20)
        return "hub"

    async def _flush_one(self, pid: str) -> None:
        """Everything due for one teammate, in order. Stops at the first that can't go."""
        if pid in self._flushing:
            return
        self._flushing.add(pid)
        try:
            while True:
                o = next((o for o in self.out if o["to"] == pid), None)
                if not o or o["next"] > time.time():
                    return
                try:
                    how = await self._deliver(o)
                except Exception as e:  # noqa: BLE001  network, hub or disk: this one waits its turn again
                    if o["ev"]["t"] == "ping":
                        self.out = [x for x in self.out if x is not o]  # presence is only worth sending now
                        continue
                    o["tries"] += 1
                    o["next"] = time.time() + RETRY[min(o["tries"], len(RETRY)) - 1]
                    self.people[pid]["why"] = str(e)[:200]
                    self._save()
                    return
                self.out = [x for x in self.out if x is not o]
                if o["mid"]:
                    self._mark(pid, o["mid"], "delivered" if how == "direct" else "hub")
                if self.people[pid]["state"] == "gone" and not any(x["to"] == pid for x in self.out):
                    self.people[pid]["urls"] = {}
                self._save()
                if o["ev"]["t"] != "ping":
                    await self.broadcast({"type": "crew_changed"})
        finally:
            self._flushing.discard(pid)

    async def flush(self) -> None:
        if self.id and self.allowed():
            await asyncio.gather(*(self._flush_one(p) for p in {o["to"] for o in self.out}))

    async def send_loop(self) -> None:
        last_ping, last_tidy = 0.0, 0.0
        running: set[asyncio.Task] = set()
        while True:
            self._wake.clear()
            try:
                now = time.time()
                if self.id and self.allowed() and now - last_ping > PING:
                    self.ping(ask=not last_ping)
                    last_ping = now
                if now - last_tidy > 3600:
                    self._tidy()
                    last_tidy = now
                if self.id and self.allowed():
                    for pid in {o["to"] for o in self.out if o["next"] <= now} - self._flushing:  # a slow teammate holds up nobody else
                        task = asyncio.create_task(self._flush_one(pid))
                        running.add(task)
                        task.add_done_callback(running.discard)
            except Exception as e:  # noqa: BLE001
                print(f"[alfred crew] {e!r}", flush=True)
            try:
                await asyncio.wait_for(self._wake.wait(), 2)
                await asyncio.sleep(0.05)
            except asyncio.TimeoutError:
                pass

    async def hub_loop(self) -> None:
        """Pick up envelopes the hub holds for us: a long-poll, signed with the person's own key."""
        wait = 3.0
        while True:
            if not (self.id and self.hub_key() and self.allowed() and self.people):
                self.hub = {"state": "off" if self.hub_key() else "needs_key", "error": ""}
                await asyncio.sleep(3)
                continue
            try:
                await self.hub_once(25)
                wait = 3.0
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.hub = {"state": "error", "error": str(e)[:200]}
                await asyncio.sleep(wait)
                wait = min(wait * 2, 120)

    async def hub_once(self, wait: int = 0) -> int:
        ts, acks = int(time.time()), self.acks[:200]
        signed = f"alfred-crew-mailbox|{self.id.pid}|{ts}|{','.join(acks)}".encode()
        got = json.loads(await asyncio.to_thread(
            http, "POST", self.hub_url().rstrip("/") + "/api/crew/inbox",
            {"key": self.id.sign_pub, "ts": ts, "acks": acks, "sig": self.id.sign(signed), "wait": wait},
            {"Authorization": f"Bearer {self.hub_key()}"}, wait + 20))
        self.hub = {"state": "on", "error": ""}
        self.acks = [a for a in self.acks if a not in acks]
        for x in got.get("items", []):
            try:
                await self.receive(json.loads(x["env"]), "hub")
            except (BadEnvelope, ValueError, KeyError):
                pass
            self.acks.append(str(x["id"]))
        if acks or got.get("items"):
            self._save()
        return len(got.get("items", []))

    def _tidy(self) -> None:
        now = time.time()
        for d, days in (("blobs", BLOB_DAYS), ("files", 180)):
            for f in (self.dir / d).iterdir():
                if f.is_file() and f.stat().st_mtime < now - days * 86400:
                    f.unlink(missing_ok=True)
        old = now - GONE_DAYS * 86400
        self.items = {k: v for k, v in self.items.items() if not (v["gone"] and v["updated"] < old)}
        self.lists = {k: v for k, v in self.lists.items() if not (v["gone"] and v["updated"] < old)}
        self.out = [o for o in self.out if o["at"] > old]

    # ---------------------------------------------------------------- one person, several computers
    def own_answer(self, body: dict) -> dict:
        """Another of this person's computers asks for our crew."""
        if not self.id:
            return {"pid": ""}
        out = {"pid": self.id.pid, "weight": self._weight()}
        if body.get("pid") != self.id.pid:
            if body.get("eph"):
                out["identity"] = handover(str(body["eph"]), self.id.secret() | {"name": self.name})
        elif body.get("seen") != self.version:
            out |= {"version": self.version, "crew": self.id.seal_own(self._own_state())}
        return out

    def _weight(self) -> int:
        """How much crew there is here to lose."""
        return sum(1 for p in self.people.values() if p["state"] != "gone")

    def _own_state(self) -> dict:
        return {"name": self.name, "people": self.people, "lists": self.lists, "rooms": self.rooms,
                "shared_skills": self.shared_skills, "items": self.items, "pending": self.pending,
                "invites": self.invites, "msgs": {p: self.thread(p) for p in self.people},
                "room_msgs": {r: self.room_thread(r) for r in self.rooms}}

    async def own_sync(self, call) -> None:
        """Bring in what our other computers know. call(peer, path, body) reaches one."""
        for peer in list(self.peers.items.values()):
            eph = X25519PrivateKey.generate()
            try:
                ans = await call(peer, "/api/crew/own", {"pid": self.id.pid if self.id else "", "seen": self._own_seen.get(peer["id"], ""),
                                                         "eph": b64(eph.public_key().public_bytes_raw())})
                if not ans.get("pid"):
                    continue
                if not self.id or ans["pid"] != self.id.pid:
                    mine = self._weight()
                    if mine and ans.get("weight"):
                        self.split = peer.get("name", "")  # both have teammates: joining them isn't ours to decide
                        continue
                    if self.id and (mine or (not ans.get("weight") and self.id.pid < ans["pid"])):
                        continue  # ours stays; the other computer takes it
                    await self._become(take_over(eph, ans["identity"]))
                    self._own_wake.set()
                    continue
                self.split = ""
                if ans.get("crew"):
                    if await self._merge(self.id.open_own(ans["crew"])):
                        await self._changed()
                    self._own_seen[peer["id"]] = ans["version"]
            except (RuntimeError, BadEnvelope, KeyError, ValueError, TypeError):
                continue  # off, or an Alfred from before the crew

    async def _become(self, d: dict) -> None:
        old = self.id.pid if self.id else None
        self.id = Identity(d["sign"], d["box"])
        self.name = line(d.get("name"), 60) or self.name
        self.invites = {}
        if old:  # our own private tasks come along under the shared name
            self.items = json.loads(json.dumps(self.items).replace(old, self.id.pid))
            self.lists = json.loads(json.dumps(self.lists).replace(old, self.id.pid))
        await self._changed()

    async def _merge(self, d: dict) -> bool:
        changed = False
        if d.get("name") and self._weight() == 0 and d["name"] != self.name:
            self.name, changed = d["name"], True
        for pid, p in d["people"].items():
            cur = self.people.get(pid)
            if not cur or p.get("updated", 0) > cur.get("updated", 0):
                self.people[pid], changed = json.loads(json.dumps(p)) | {"read": max(p.get("read", 0), (cur or {}).get("read", 0))}, True
            elif p.get("read", 0) > cur.get("read", 0):
                cur["read"], changed = p["read"], True
            if cur and p.get("heard", 0) > cur.get("heard", 0) and p["state"] == cur["state"]:
                self.people[pid]["heard"], self.people[pid]["urls"] = p["heard"], p["urls"]
        for lid, x in d["lists"].items():
            cur = self.lists.get(lid)
            if not cur or (x["rev"], x["updated"]) > (cur["rev"], cur["updated"]):
                self.lists[lid], changed = x, True
        for rid, rm in (d.get("rooms") or {}).items():
            cur = self.rooms.get(rid)
            if not cur or (rm["rev"], rm["updated"]) > (cur["rev"], cur["updated"]):
                self.rooms[rid], changed = rm | {"read": max(rm.get("read", 0), (cur or {}).get("read", 0))}, True
        for sid, sk in (d.get("shared_skills") or {}).items():
            cur = self.shared_skills.get(sid)
            if not cur or (sk["rev"], sk["updated"]) > (cur["rev"], cur["updated"]):
                self.shared_skills[sid], changed = sk, True
        for iid, acts in d["pending"].items():
            it = d["items"].get(iid) or self.items.get(iid)
            have = {a["id"] for a in self.pending.get(iid, [])}
            for a in acts:
                if a["id"] not in have and a["id"] not in (self.items.get(iid) or it or {"acts": []})["acts"]:
                    self.pending.setdefault(iid, []).append(a)
                    changed = True
        for iid, it in d["items"].items():
            cur = self.items.get(iid)
            if not cur or (it["rev"], it["updated"]) > (cur["rev"], cur["updated"]):
                self.items[iid], changed = it, True
            left = [a for a in self.pending.get(iid, []) if a["id"] not in self.items[iid]["acts"]]
            if left:
                self.pending[iid] = left
            else:
                self.pending.pop(iid, None)
        for s, e in d["invites"].items():
            if s not in self.invites and self._invite_exp(e) > time.time():
                self.invites[s] = e
        for rid, theirs in (d.get("room_msgs") or {}).items():
            mine = {m["id"] for m in self.room_thread(rid)}
            added = False
            for m in theirs:
                if m["id"] not in mine:
                    self.room_thread(rid).append(m)
                    added = True
            if added:
                self._save_room_thread(rid)
                changed = True
        for pid, theirs in d["msgs"].items():
            mine = {m["id"]: m for m in self.thread(pid)}
            order = ("sending", "hub", "delivered")
            new = False
            for m in theirs:
                cur = mine.get(m["id"])
                if not cur:
                    self.thread(pid).append(m)
                    new = True
                elif "state" in m and "state" in cur and order.index(m["state"]) > order.index(cur["state"]):
                    cur["state"], new = m["state"], True
            if new:
                self._save_thread(pid)
                changed = True
        return changed

    async def own_loop(self, call) -> None:
        self._call = call
        await asyncio.sleep(3)
        while True:
            self._own_wake.clear()
            try:
                if self.allowed():
                    await self.own_sync(call)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                print(f"[alfred crew] own computers: {e!r}", flush=True)
            try:
                await asyncio.wait_for(self._own_wake.wait(), 15)
                await asyncio.sleep(1)
            except asyncio.TimeoutError:
                pass
