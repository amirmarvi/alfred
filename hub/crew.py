"""The crew's mailbox: sealed envelopes between teammates' Alfreds wait here until they're picked up.

The hub can't read them (core/alfredo/crewbox.py seals them on one computer and opens them on the
other). It sees who has a hub key, a mailbox id, sizes and times, nothing else.

Putting one in needs any valid hub key. Taking them out needs a hub key AND a signature by the
person's own key, whose digest is the mailbox id: nobody else can empty it, whatever key they have.

  POST /api/crew/send   {to, id, env, slot?}           slot: a newer one from the same sender replaces the old
  POST /api/crew/inbox  {key, ts, acks, sig, wait}     long-poll; acks remove envelopes already handled
  PUT  /api/crew/blob/{id}   GET /api/crew/blob/{id}   sealed files, 14 days
  GET  /crew                                           the page an invitation link opens (the code stays in the #)
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import time
from contextlib import closing
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import HTTPException, Request
from fastapi.responses import FileResponse

PID_RE = re.compile(r"^u[a-z2-7]{26}$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,40}$")
BLOB_RE = re.compile(r"^f[0-9a-f]{32}$")
MAX_ENV = 1_100_000
MAX_BLOB = 15 * 2**20 + 64
KEEP_ENV, KEEP_BLOB = 30 * 86400, 14 * 86400
WAITING_BYTES = 40 * 2**20     # one sender's envelopes waiting in one mailbox
WAITING_COUNT = 1000
SENDER_BLOBS = 300 * 2**20     # one sender's files kept at a time
PAGE = 50                      # envelopes per pick-up
PAGE_BYTES = 8 * 2**20
_bells: dict[str, asyncio.Event] = {}

SCHEMA = """
CREATE TABLE IF NOT EXISTS crew_mail(n INTEGER PRIMARY KEY AUTOINCREMENT, box TEXT NOT NULL, id TEXT NOT NULL, sender INTEGER NOT NULL,
    slot TEXT NOT NULL DEFAULT '', env TEXT NOT NULL, at INTEGER NOT NULL, UNIQUE(box, sender, id));
CREATE INDEX IF NOT EXISTS crew_mail_box ON crew_mail(box, n);
CREATE TABLE IF NOT EXISTS crew_blobs(id TEXT PRIMARY KEY, sender INTEGER NOT NULL, size INTEGER NOT NULL, at INTEGER NOT NULL);
"""


def _unb64(s: str) -> bytes:
    return base64.b64decode(s + "=" * (-len(s) % 4), altchars=b"-_", validate=True)


def box_of(key: bytes) -> str:
    return "u" + base64.b32encode(hashlib.sha256(b"alfred-crew-person|" + key).digest()).decode().lower()[:26]


async def _body(request: Request, most: int) -> bytes:
    got = bytearray()
    async for part in request.stream():
        got += part
        if len(got) > most:
            raise HTTPException(413, "Too large")
    return bytes(got)


async def _json(request: Request, most: int) -> dict:
    try:
        d = json.loads(await _body(request, most))
        if not isinstance(d, dict):
            raise ValueError
        return d
    except ValueError:
        raise HTTPException(400, "Not a request")


def setup(app, db, key_user, data: Path, landing) -> None:
    files = data / "crew"
    files.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(db()) as c, c:
        c.executescript(SCHEMA)
    last_tidy = [0.0]

    def tidy() -> None:
        now = time.time()
        if now - last_tidy[0] < 3600:
            return
        last_tidy[0] = now
        with closing(db()) as c, c:
            c.execute("DELETE FROM crew_mail WHERE at<?", (int(now - KEEP_ENV),))
            for r in c.execute("SELECT id FROM crew_blobs WHERE at<?", (int(now - KEEP_BLOB),)).fetchall():
                (files / r["id"]).unlink(missing_ok=True)
                c.execute("DELETE FROM crew_blobs WHERE id=?", (r["id"],))

    @app.post("/api/crew/send")
    async def crew_send(request: Request):
        u = key_user(request)
        d = await _json(request, MAX_ENV * 2)
        to, eid, env, slot = str(d.get("to")), str(d.get("id")), d.get("env"), str(d.get("slot") or "")[:40]
        if not PID_RE.match(to) or not ID_RE.match(eid) or not isinstance(env, str) or not 0 < len(env) <= MAX_ENV:
            raise HTTPException(400, "Not an envelope")
        tidy()
        with closing(db()) as c, c:
            if slot:
                c.execute("DELETE FROM crew_mail WHERE box=? AND sender=? AND slot=?", (to, u["id"], slot))
            n, size = c.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(env)), 0) FROM crew_mail WHERE box=? AND sender=?", (to, u["id"])).fetchone()
            if n >= WAITING_COUNT or size + len(env) > WAITING_BYTES:
                raise HTTPException(429, "Too much is waiting for them already")
            c.execute("INSERT OR IGNORE INTO crew_mail(box, id, sender, slot, env, at) VALUES(?,?,?,?,?,?)",
                      (to, eid, u["id"], slot, env, int(time.time())))
        if to in _bells:
            _bells[to].set()
        return {"ok": True}

    @app.post("/api/crew/inbox")
    async def crew_inbox(request: Request):
        key_user(request)
        d = await _json(request, 40_000)
        try:
            key, ts, acks = _unb64(str(d["key"])), int(d["ts"]), [str(a) for a in d.get("acks") or []][:200]
            box = box_of(key)
            Ed25519PublicKey.from_public_bytes(key).verify(_unb64(str(d["sig"])), f"alfred-crew-mailbox|{box}|{ts}|{','.join(acks)}".encode())
            wait = min(max(int(d.get("wait") or 0), 0), 30)
        except (InvalidSignature, ValueError, KeyError, TypeError):
            raise HTTPException(403, "That isn't your mailbox")
        if abs(time.time() - ts) > 600:
            raise HTTPException(403, "This computer's clock is wrong")
        if acks:
            with closing(db()) as c, c:
                c.executemany("DELETE FROM crew_mail WHERE box=? AND n=?", [(box, int(a)) for a in acks if a.isdigit()])
        deadline = time.monotonic() + wait
        while True:
            bell = _bells.setdefault(box, asyncio.Event())
            bell.clear()
            out, size = [], 0
            with closing(db()) as c:
                for r in c.execute("SELECT n, env FROM crew_mail WHERE box=? ORDER BY n LIMIT ?", (box, PAGE)):
                    size += len(r["env"])
                    if out and size > PAGE_BYTES:
                        break
                    out.append({"id": str(r["n"]), "env": r["env"]})
            left = deadline - time.monotonic()
            if out or left <= 0 or await request.is_disconnected():
                if not out:
                    _bells.pop(box, None)
                return {"items": out}
            try:
                await asyncio.wait_for(bell.wait(), min(left, 10))
            except asyncio.TimeoutError:
                pass

    @app.put("/api/crew/blob/{fid}")
    async def crew_put(fid: str, request: Request):
        u = key_user(request)
        if not BLOB_RE.match(fid):
            raise HTTPException(400, "Not a file id")
        tidy()
        with closing(db()) as c:
            old = c.execute("SELECT sender FROM crew_blobs WHERE id=?", (fid,)).fetchone()
            used = c.execute("SELECT COALESCE(SUM(size), 0) FROM crew_blobs WHERE sender=?", (u["id"],)).fetchone()[0]
        if old:
            if old["sender"] != u["id"]:
                raise HTTPException(409, "That id is taken")
            return {"ok": True}  # sent before
        data_ = await _body(request, MAX_BLOB)
        if used + len(data_) > SENDER_BLOBS:
            raise HTTPException(429, "Too many files are waiting already")
        with closing(db()) as c, c:
            c.execute("INSERT INTO crew_blobs(id, sender, size, at) VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING", (fid, u["id"], len(data_), int(time.time())))
            (files / fid).write_bytes(data_)
        return {"ok": True}

    @app.get("/api/crew/blob/{fid}")
    async def crew_get(fid: str, request: Request):
        key_user(request)
        if not BLOB_RE.match(fid) or not (files / fid).is_file():
            raise HTTPException(404, "No such file")
        return FileResponse(files / fid, media_type="application/octet-stream")

    @app.get("/crew")
    async def crew_page(request: Request):
        return landing(request)
