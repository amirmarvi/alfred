"""Mattermost enough for mattermost.py, REST and websocket: `start()` gives (address, state, stop); `state.say(...)` is somebody writing."""
import asyncio
import json
import secrets
import socket
import threading
import time

import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

ident = lambda n: (n + "0" * 26)[:26]  # noqa: E731
ME, SARA, SARAH, BOB, TEAM = map(ident, ("me", "sara", "sarah", "bob", "team"))
OPS, RANDOM, DM = map(ident, ("ops", "random", "dmsara"))
TOKEN, PASSWORD = "t" * 26, "Chat-Pass-1!"


class State:
    def __init__(self):
        self.users = {i: {"id": i, "username": u, "first_name": f, "last_name": n, "nickname": ""} for i, u, f, n in
                      ((ME, "sam", "Sam", "Reed"), (SARA, "sara", "Sara", "Moradi"), (SARAH, "sarah.k", "Sarah", "Klein"), (BOB, "bob", "Bob", "Stone"))}
        t = self.t = int(time.time() * 1000) - 3600_000
        chan = lambda i, k, name, title: {"id": i, "type": k, "name": name, "display_name": title, "team_id": TEAM if k in "OP" else "", "total_msg_count": 0, "last_post_at": 0, "delete_at": 0}  # noqa: E731
        self.channels = {OPS: chan(OPS, "O", "ops", "Operations"), RANDOM: chan(RANDOM, "O", "random", "Random"), DM: chan(DM, "D", f"{ME}__{SARA}", "")}
        self.members = {i: {"channel_id": i, "msg_count": 0, "mention_count": 0, "notify_props": {"mark_unread": "all"}} for i in self.channels}
        self.posts, self.files, self.tokens, self.socks, self.mfa, self.calls, self.ws_ok = {}, {}, {TOKEN}, [], "", [], True
        self.loop = None
        for who, ch, text in ((SARA, OPS, "Deploy of the shop is at five"), (BOB, OPS, "I'll watch the logs, see https://grafana.example.com/d/1"), (SARA, DM, "سلام، گزارش را دیدی؟")):
            self.add(who, ch, text)

    def add(self, who, ch, text, root="", files=()):
        self.t = max(self.t + 60_000, 0) if self.t < time.time() * 1000 - 120_000 else max(self.t + 1, int(time.time() * 1000))
        p = {"id": secrets.token_hex(13), "channel_id": ch, "user_id": who, "message": text, "root_id": root, "create_at": self.t, "edit_at": 0, "delete_at": 0, "type": "", "props": {},
             "metadata": {"files": [self.files[f]["info"] for f in files]}}
        self.posts[p["id"]] = p
        c, m = self.channels[ch], self.members[ch]
        c["total_msg_count"] += 1
        c["last_post_at"] = p["create_at"]
        if who == ME:
            m["msg_count"], m["mention_count"] = c["total_msg_count"], 0
        elif "@sam" in text or c["type"] == "D":
            m["mention_count"] += 1
        return p

    def say(self, who, ch, text, **k):
        p = self.add(who, ch, text, **k)
        self.tell("posted", {"post": json.dumps(p), "channel_type": self.channels[ch]["type"], "mentions": json.dumps([ME] if "@sam" in text else [])})
        return p

    def tell(self, event, data):
        for w in list(self.socks):
            asyncio.run_coroutine_threadsafe(w.send_text(json.dumps({"event": event, "data": data, "broadcast": {}, "seq": 1})), self.loop).result(5)

    def drop(self):
        for w in list(self.socks):
            asyncio.run_coroutine_threadsafe(w.close(1012), self.loop).result(5)


class Below:
    def __init__(self, app, under):
        self.app, self.under = app, under

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            inside = scope["path"].startswith(self.under + "/")
            scope = dict(scope, path=scope["path"].removeprefix(self.under) if inside else "/nothing", raw_path=b"")
        await self.app(scope, receive, send)


def start(port=0, under=""):
    """`under`: Mattermost lives below this path."""
    s, app = State(), FastAPI()

    def err(code, what, text):
        return JSONResponse({"id": what, "message": text, "status_code": code}, code)

    @app.middleware("http")
    async def door(r: Request, go):
        s.calls.append((r.method, r.url.path.removeprefix("/api/v4")))
        if r.url.path not in ("/api/v4/users/login", "/api/v4/system/ping") and r.headers.get("authorization", "")[7:] not in s.tokens:
            return err(401, "api.context.session_expired.app_error", "Invalid or expired session, please login again.")
        return await go(r)

    @app.post("/api/v4/users/login")
    async def login(r: Request):
        d = await r.json()
        if (d["login_id"], d["password"]) != ("sam", PASSWORD):
            return err(401, "api.user.login.invalid_credentials_email_username", "Enter a valid email or username and/or password.")
        if s.mfa and d.get("token") != s.mfa:
            return err(401, "mfa.validate_token.authenticate.app_error", "Invalid MFA token.")
        t = secrets.token_hex(13)
        s.tokens.add(t)
        return JSONResponse(s.users[ME], headers={"Token": t})

    @app.post("/api/v4/users/logout")
    async def logout(r: Request):
        s.tokens.discard(r.headers["authorization"][7:])
        return {"status": "OK"}

    app.get("/api/v4/system/ping")(lambda: {"status": "OK"})
    app.get("/api/v4/users/me")(lambda: s.users[ME])
    app.get("/api/v4/users/me/teams")(lambda: [{"id": TEAM, "name": "main", "display_name": "Main team"}])
    app.get("/api/v4/users/me/teams/{t}/channels")(lambda t: list(s.channels.values()))
    app.get("/api/v4/users/me/teams/{t}/channels/members")(lambda t: list(s.members.values()))

    @app.post("/api/v4/users/ids")
    async def ids(r: Request):
        return [s.users[i] for i in await r.json() if i in s.users]

    @app.post("/api/v4/users/search")
    async def people(r: Request):
        w = (await r.json())["term"].lower()
        return [u for u in s.users.values() if any(x.lower().startswith(w) for x in (u["username"], u["first_name"], u["last_name"], f"{u['first_name']} {u['last_name']}"))]

    @app.post("/api/v4/channels/direct")
    async def direct(r: Request):
        a, b = await r.json()
        c = next((c for c in s.channels.values() if set(c["name"].split("__")) == {a, b}), None)
        if not c:
            i = secrets.token_hex(13)
            c = s.channels[i] = {**s.channels[DM], "id": i, "name": f"{b}__{a}", "total_msg_count": 0, "last_post_at": 0}
            s.members[i] = {"channel_id": i, "msg_count": 0, "mention_count": 0, "notify_props": {}}
        return JSONResponse(c, 201)

    @app.get("/api/v4/channels/{c}/posts")
    async def posts(c: str, per_page: int = 60, before: str = ""):
        rows = sorted((p for p in s.posts.values() if p["channel_id"] == c and (not before or p["create_at"] < s.posts[before]["create_at"])), key=lambda p: -p["create_at"])
        page = rows[:per_page]
        extra = {p["root_id"]: s.posts[p["root_id"]] for p in page if p["root_id"]}
        return {"order": [p["id"] for p in page], "posts": extra | {p["id"]: p for p in page}, "prev_post_id": rows[per_page]["id"] if len(rows) > per_page else ""}

    @app.get("/api/v4/posts/{p}/thread")
    async def thread(p: str):
        root = s.posts[p]["root_id"] or p
        return {"order": [], "posts": {i: x for i, x in s.posts.items() if root in (i, x["root_id"])}}

    @app.post("/api/v4/posts")
    async def write(r: Request):
        d = await r.json()
        return JSONResponse(s.say(ME, d["channel_id"], d["message"], root=d["root_id"], files=d["file_ids"]) if not s.socks else await asyncio.to_thread(lambda: s.say(ME, d["channel_id"], d["message"], root=d["root_id"], files=d["file_ids"])), 201)

    @app.post("/api/v4/teams/{t}/posts/search")
    async def search(t: str, r: Request):
        w = (await r.json())["terms"].lower()
        return {"order": [], "posts": {i: p for i, p in s.posts.items() if w in p["message"].lower()}}

    @app.post("/api/v4/channels/members/me/view")
    async def seen(r: Request):
        c = (await r.json())["channel_id"]
        s.members[c]["msg_count"], s.members[c]["mention_count"] = s.channels[c]["total_msg_count"], 0
        return {"status": "OK"}

    @app.post("/api/v4/files")
    async def put(channel_id: str, filename: str, r: Request):
        i, data = secrets.token_hex(13), await r.body()
        s.files[i] = {"data": data, "info": {"id": i, "name": filename, "size": len(data), "mime_type": "text/plain"}}
        return JSONResponse({"file_infos": [s.files[i]["info"]]}, 201)

    app.get("/api/v4/files/{i}/info")(lambda i: s.files[i]["info"])
    app.get("/api/v4/files/{i}")(lambda i: Response(s.files[i]["data"]))

    @app.websocket("/api/v4/websocket")
    async def ws(w: WebSocket):
        if not s.ws_ok or w.headers.get("authorization", "")[7:] not in s.tokens:
            return await w.close()
        await w.accept()
        s.loop = asyncio.get_running_loop()
        await w.receive_text()
        await w.send_text(json.dumps({"event": "hello", "data": {}, "seq": 0}))
        s.socks.append(w)
        try:
            while True:
                await w.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            s.socks.remove(w)

    sock = socket.socket()
    sock.bind(("127.0.0.1", port))
    srv = uvicorn.Server(uvicorn.Config(Below(app, under) if under else app, log_level="error", ws="websockets", timeout_graceful_shutdown=1))
    th = threading.Thread(target=lambda: asyncio.run(srv.serve([sock])), daemon=True)
    th.start()
    while not srv.started:
        time.sleep(.02)

    def stop():
        srv.should_exit = True
        th.join(5)
    return f"http://127.0.0.1:{sock.getsockname()[1]}", s, stop
