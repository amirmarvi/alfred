"""Mattermost: the person's chats, read and answered as themselves, and news of what's for them.

REST v4 for reading and writing, its websocket for what happens. HOME/mattermost.json (0600) holds the address and a
token: a personal access token, or the session a sign-in gave (the password itself is never kept). Messages stay in
Mattermost; here they're only passed on. If the websocket can't stay open we look every half minute instead, and after
any gap `_catch_up` tells what came meanwhile, once.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import net
from .board import _line, _read, _text, _write
from .company import company

KINDS = {"D": "person", "G": "group", "O": "channel", "P": "private"}
NOTIFY = ("me", "all", "off")  # me: direct and group messages, and where they're mentioned
ID = re.compile(r"^[a-z0-9]{26}$")
LONGEST, FILE_MOST = 16000, 50 * 2**20
LOOK, SOON = 30, 10


class ChatError(ValueError):
    """Something to tell the person, in words."""


class SignedOut(ChatError):
    pass


def _id(v) -> str:
    if not ID.match(str(v or "")):
        raise ChatError("That isn't in Mattermost.")
    return str(v)


class Mattermost:
    def __init__(self, home: Path, broadcast=None, audit=None):
        self.path = home / "mattermost.json"
        self.cfg = _read(self.path)
        self._broadcast, self._audit = broadcast, audit
        self.live, self.error = False, ""
        self.chats: dict[str, dict] = {}
        self.people: dict[str, dict] = {}
        self.teams: dict[str, str] = {}
        self._seen: dict[str, int] = {}  # chat -> when the last post we know of was made
        self._at = 0.0
        self._told = ""
        self._wake = asyncio.Event()
        self._look: asyncio.Task | None = None

    @property
    def on(self) -> bool:
        return bool(self.cfg.get("url") and self.cfg.get("token")) and not company.refuses("mattermost", self.cfg["url"])

    # ---------------------------------------------------------------- talking to the server
    def _http(self, method: str, path: str, body=None, raw: bytes | None = None, cfg: dict | None = None, whole: bool = False):
        cfg = cfg or self.cfg
        if not cfg.get("url"):
            raise ChatError("Mattermost isn't connected yet. Connect it on the Mattermost page.")
        if no := company.refuses("mattermost", cfg["url"]):
            raise ChatError(no)
        head = {"Accept": "application/json", "User-Agent": "Alfred", "X-Requested-With": "XMLHttpRequest",
                "Content-Type": "application/octet-stream" if raw is not None else "application/json"}
        if cfg.get("token"):
            head["Authorization"] = "Bearer " + cfg["token"]
        req = urllib.request.Request(cfg["url"] + "/api/v4" + path, method=method, headers=head,
                                     data=raw if raw is not None else json.dumps(body).encode() if body is not None else None)
        try:
            with net.open(req, timeout=60 if raw is not None or whole else 20) as r:
                got, headers = r.read(FILE_MOST + 1), r.headers
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                raise ChatError("Mattermost sent us to another address. Check the address, or whether it wants a VPN or a sign-in page first.") from None
            try:
                d = json.loads(e.read(20000))
                said, what = _line(d.get("message"), 300), str(d.get("id") or "")
            except (ValueError, AttributeError):
                said, what = "", ""
            if "mfa" in what:
                raise ChatError("This account needs its authenticator code too." if not (body or {}).get("token") else "That authenticator code isn't right.") from None
            if e.code == 401:
                raise SignedOut(said if path == "/users/login" and said else "Mattermost doesn't accept the sign-in any more. Connect it again.") from None
            raise ChatError({403: f"Mattermost doesn't allow that. {said}", 404: f"Mattermost can't find that. {said}", 429: "Mattermost says: too many at once. Try again in a moment."}
                            .get(e.code, said or f"Mattermost answered with an error ({e.code}).").strip()) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ChatError(f"Can't reach Mattermost ({net.why(e)}).") from None
        if whole:
            if len(got) > FILE_MOST:
                raise ChatError("That file is too big to fetch here. Open it in Mattermost.")
            return got
        try:
            return (json.loads(got) if got else {}), headers
        except ValueError:
            raise ChatError("That address answers, but not like Mattermost.") from None

    async def call(self, method: str, path: str, body=None, **k):
        return (await asyncio.to_thread(self._http, method, path, body, **k))[0]

    async def connect(self, url: str, token: str = "", login: str = "", password: str = "", code: str = "") -> dict:
        url = str(url or "").strip().rstrip("/")
        u = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
        try:
            port = f":{u.port}" if u.port else ""
        except ValueError:
            raise ChatError("That isn't an address.") from None
        if not u.hostname or u.username or u.password or (u.scheme != "https" and u.hostname not in ("127.0.0.1", "localhost")):
            raise ChatError("Give Mattermost's https address, like https://chat.example.com")
        cfg = {"url": await self._root(f"{u.scheme}://{u.hostname}{port}", u.path), "notify": self.cfg.get("notify", "me")}
        token = str(token or "").strip()
        if token:
            if re.search(r"\s", token):
                raise ChatError("Paste the token alone, without spaces.")
            cfg |= {"token": token, "how": "token"}
        elif login and password:
            _, headers = await asyncio.to_thread(self._http, "POST", "/users/login", {"login_id": str(login).strip(), "password": str(password), **({"token": str(code).strip()} if code else {})}, cfg=cfg)
            if not headers.get("Token"):
                raise ChatError("That address answers, but not like Mattermost.")
            cfg |= {"token": headers["Token"], "how": "login"}
        else:
            raise ChatError("Give your username and password, or a personal access token.")
        me = await self.call("GET", "/users/me", cfg=cfg)
        if not ID.match(str(me.get("id") or "")):
            raise ChatError("That address answers, but not like Mattermost.")
        cfg |= {"me": me["id"], "username": me["username"], "name": self._name(me)}
        self._clear()
        self.cfg = cfg
        _write(self.path, cfg)
        await self.refresh()
        self._wake.set()
        return self.view()

    async def _root(self, base: str, path: str) -> str:
        """Where Mattermost starts: it may live under a path, and people paste the address of a channel. Asked without any sign-in."""
        parts, first = [p for p in path.split("/") if p], None
        for n in range(min(len(parts), 3) + 1):
            url = "/".join([base, *parts[:n]])
            if company.service("mattermost").get("only") and company.refuses("mattermost", url):
                continue
            try:
                if "status" in await self.call("GET", "/system/ping", cfg={"url": url}):
                    return url
            except ChatError as e:
                if "Can't reach" in str(e):
                    raise
                first = first or e
        if company.service("mattermost").get("only"):
            raise ChatError(company.refuses("mattermost", base + path) or str(first))
        raise ChatError("There's no Mattermost at that address. Copy it from the browser where you use it.")

    async def disconnect(self) -> dict:
        old, self.cfg = self.cfg, {}
        self.path.unlink(missing_ok=True)
        self._clear()
        self._wake.set()
        if old.get("how") == "login":
            try:
                await self.call("POST", "/users/logout", cfg=old)
            except ChatError:
                pass  # it's forgotten here either way
        await self._changed()
        return self.view()

    def _clear(self) -> None:
        self.chats, self.people, self.teams, self._seen = {}, {}, {}, {}
        self._at, self.error, self.live, self._told = 0.0, "", False, ""

    def set_notify(self, what) -> dict:
        if what not in NOTIFY:
            raise ChatError("Choose me, all or off.")
        self.cfg["notify"] = what
        _write(self.path, self.cfg)
        return self.view()

    # ---------------------------------------------------------------- who and where
    @staticmethod
    def _name(p: dict) -> str:
        return _line(p.get("nickname") or f"{p.get('first_name') or ''} {p.get('last_name') or ''}".strip() or p.get("username"), 80)

    def _know(self, rows) -> None:
        for p in rows or []:
            self.people[p["id"]] = {"id": p["id"], "username": str(p.get("username") or ""), "name": self._name(p)}

    async def _names(self, ids) -> None:
        new = [i for i in dict.fromkeys(ids) if ID.match(str(i)) and i not in self.people]
        for n in range(0, len(new), 100):
            self._know(await self.call("POST", "/users/ids", new[n:n + 100]))

    def who(self, uid: str) -> str:
        return "You" if uid == self.cfg.get("me") else (self.people.get(uid) or {}).get("name", "Someone")

    def _other(self, c: dict) -> str:
        a, _, b = str(c.get("name") or "").partition("__")
        return b if a == self.cfg.get("me") else a

    async def refresh(self) -> None:
        teams = await self.call("GET", "/users/me/teams")
        rows, mine = {}, {}
        for t in teams:
            chans, members = await asyncio.gather(self.call("GET", f"/users/me/teams/{t['id']}/channels"), self.call("GET", f"/users/me/teams/{t['id']}/channels/members"))
            rows |= {c["id"]: c for c in chans if not c.get("delete_at")}
            mine |= {m["channel_id"]: m for m in members}
        await self._names(self._other(c) for c in rows.values() if c["type"] == "D")
        self.teams = {t["id"]: _line(t.get("display_name") or t.get("name"), 80) for t in teams}
        self.chats = {i: self._chat(c, mine.get(i) or {}) for i, c in rows.items()}
        self._at, self.error = time.time(), ""

    def _chat(self, c: dict, m: dict) -> dict:
        kind = KINDS.get(c.get("type"), "channel")
        uid = self._other(c) if kind == "person" else ""
        name = (self.who(uid) if uid != self.cfg.get("me") else "Notes to yourself") if kind == "person" else c.get("display_name") or c.get("name")
        return {"id": c["id"], "kind": kind, "name": _line(name, 120), "handle": "" if kind in ("person", "group") else str(c.get("name") or ""),
                "user": (self.people.get(uid) or {}).get("username", ""), "team": self.teams.get(c.get("team_id") or "", ""),
                "unread": max(0, int(c.get("total_msg_count") or 0) - int(m.get("msg_count") or 0)) if m else 0, "mentions": int(m.get("mention_count") or 0),
                "muted": (m.get("notify_props") or {}).get("mark_unread") == "mention", "last": int(c.get("last_post_at") or 0)}

    def rows(self) -> list[dict]:
        return sorted((c for c in self.chats.values() if c["last"] or c["kind"] not in ("person", "group")), key=lambda c: -c["last"])

    def view(self) -> dict:
        if not self.on:
            return {"on": False, "chats": [], "preset": company.service("mattermost").get("url", ""), "off": company.why_off("mattermost")}
        return {"on": True, "url": self.cfg["url"], "name": self.cfg.get("name", ""), "username": self.cfg.get("username", ""), "notify": self.cfg.get("notify", "me"),
                "how": self.cfg.get("how"), "live": self.live, "error": self.error, "chats": self.rows()}

    async def _fresh(self) -> None:
        if not self.on:
            raise ChatError("Mattermost isn't connected yet. Connect it on the Mattermost page.")
        if not self.chats or (not self.live and time.time() - self._at > LOOK):
            await self.refresh()

    async def find_people(self, words: str) -> list[dict]:
        got = await self.call("POST", "/users/search", {"term": _line(words, 60).lstrip("@"), "limit": 20})
        got = [p for p in got if not p.get("delete_at") and p["id"] != self.cfg.get("me")]
        self._know(got)
        return [self.people[p["id"]] for p in got]

    async def direct(self, uid: str) -> dict:
        c = await self.call("POST", "/channels/direct", [self.cfg["me"], _id(uid)])
        await self._names([uid])
        if c["id"] not in self.chats:
            self.chats[c["id"]] = self._chat(c, {})
        return self.chats[c["id"]]

    async def find(self, to: str) -> dict:
        """The one chat somebody means: a person's name or @username, a #channel, or an id. Never a guess between two."""
        await self._fresh()
        want = _line(to, 120)
        if want in self.chats:
            return self.chats[want]
        bare, person, channel = want.lstrip("@#~").lower(), want.startswith("@"), want[:1] in ("#", "~")
        if not bare:
            raise ChatError("Say who or which channel.")
        named = lambda c: {x.lower() for x in (c["name"], c["handle"], c["user"]) if x}  # noqa: E731
        fit = [c for c in self.chats.values() if bare in named(c) and not (person and c["kind"] != "person") and not (channel and c["kind"] == "person")]
        others = []
        if not channel:
            others = await self.find_people(bare)
            exact = [p for p in others if bare in (p["username"].lower(), p["name"].lower())]
            if person:
                exact = [p for p in exact if p["username"].lower() == bare] or exact
            have = {c["user"] for c in fit if c["kind"] == "person"}
            fit += [p for p in exact if p["username"] not in have]
        if not fit:
            fit = [c for c in self.chats.values() if c["kind"] != "person" and not person and any(bare in n for n in named(c))] + ([] if channel else others)
        if len(fit) == 1:
            return fit[0] if "kind" in fit[0] else await self.direct(fit[0]["id"])
        if not fit:
            raise ChatError(f"There's nobody and no channel called \"{want}\" that {self.cfg.get('name') or 'the person'} can see in Mattermost.")
        raise ChatError(f"\"{want}\" could be: " + "; ".join(self.label(x) for x in fit[:12]) + ". Use the @username or #channel.")

    @staticmethod
    def label(x: dict) -> str:
        if x.get("kind", "person") == "person":
            return f"{x['name']} (@{x.get('username') or x.get('user')})"
        return x["name"] if x["kind"] == "group" else f"#{x['handle']}" + (f" \"{x['name']}\"" if x["name"].lower() != x["handle"] else "") + (f" in {x['team']}" if x["team"] else "")

    # ---------------------------------------------------------------- messages
    def _post(self, p: dict) -> dict:
        files = [{"id": f["id"], "name": _line(f.get("name"), 200), "size": int(f.get("size") or 0), "mime": str(f.get("mime_type") or "")} for f in (p.get("metadata") or {}).get("files") or []]
        extra = "\n".join(_text(a.get(k), 2000) for a in ((p.get("props") or {}).get("attachments") or []) if isinstance(a, dict) for k in ("pretext", "title", "text") if a.get(k))
        return {"id": p["id"], "chat": p["channel_id"], "by": p["user_id"], "mine": p["user_id"] == self.cfg.get("me"), "at": int(p["create_at"]) / 1000, "root": p.get("root_id") or "",
                "who": _line((p.get("props") or {}).get("override_username"), 80) or self.who(p["user_id"]), "text": _text("\n".join(x for x in (str(p.get("message") or ""), extra) if x), LONGEST),
                "edited": bool(p.get("edit_at")), "note": str(p.get("type") or "").startswith("system_"), "files": files,
                "marks": [_line(r.get("emoji_name"), 40) for r in (p.get("metadata") or {}).get("reactions") or []][:30]}

    async def _posts(self, d: dict) -> list[dict]:
        rows = [p for p in (d.get("posts") or {}).values() if not p.get("delete_at")]
        await self._names(p["user_id"] for p in rows)
        return sorted((self._post(p) for p in rows), key=lambda p: p["at"])

    async def posts(self, cid: str, before: str = "", most: int = 60) -> dict:
        q = {"per_page": max(1, min(int(most), 200)), **({"before": _id(before)} if before else {})}
        d = await self.call("GET", f"/channels/{_id(cid)}/posts?" + urllib.parse.urlencode(q))
        return {"posts": await self._posts({"posts": {i: d["posts"][i] for i in d.get("order") or [] if i in d["posts"]}}), "more": bool(d.get("prev_post_id"))}

    async def thread(self, pid: str) -> list[dict]:
        return await self._posts(await self.call("GET", f"/posts/{_id(pid)}/thread"))

    async def search(self, words: str) -> list[dict]:
        await self._fresh()
        words, out = _line(words, 300), {}
        if not words:
            raise ChatError("Say what to look for.")
        for t in self.teams:
            for p in await self._posts(await self.call("POST", f"/teams/{t}/posts/search", {"terms": words, "is_or_search": False, "per_page": 40})):
                out[p["id"]] = p | {"where": (self.chats.get(p["chat"]) or {}).get("name", "")}
        return sorted(out.values(), key=lambda p: -p["at"])[:60]

    async def upload(self, cid: str, name: str, data: bytes) -> str:
        if not data or len(data) > FILE_MOST:
            raise ChatError("Files up to 50 MB, and not empty.")
        q = urllib.parse.urlencode({"channel_id": _id(cid), "filename": _line(name, 200) or "file"})
        return (await self.call("POST", "/files?" + q, raw=data))["file_infos"][0]["id"]

    async def file(self, fid: str) -> tuple[bytes, str]:
        info = await self.call("GET", f"/files/{_id(fid)}/info")
        return await asyncio.to_thread(self._http, "GET", f"/files/{fid}", None, None, None, True), re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(info.get("name") or "file")).lstrip(".")[:150] or "file"

    async def send(self, cid: str, text: str, root: str = "", files=(), by_alfred: bool = False) -> dict:
        text = str(text or "").strip()
        if not text and not files:
            raise ChatError("There's nothing to send.")
        if len(text) > LONGEST:
            raise ChatError(f"That's longer than Mattermost takes ({LONGEST} letters).")
        p = await self.call("POST", "/posts", {"channel_id": _id(cid), "message": text, "root_id": _id(root) if root else "", "file_ids": [_id(f) for f in files]})
        if self._audit:
            where = (self.chats.get(cid) or {}).get("name", cid)
            self._audit("mattermost_send", f"To {where}, {len(text)} letters" + (f", {len(files)} files" if files else ""), "normal", "auto", "Alfred" if by_alfred else "the person")
        out = self._post(p)
        if c := self.chats.get(cid):
            c["last"], c["unread"], c["mentions"] = int(p["create_at"]), 0, 0
        self._seen[cid] = max(self._seen.get(cid, 0), int(p["create_at"]))
        return out

    async def read(self, cid: str) -> None:
        """The person has seen this chat: Mattermost knows it too."""
        await self.call("POST", "/channels/members/me/view", {"channel_id": _id(cid)})
        if c := self.chats.get(cid):
            c["unread"] = c["mentions"] = 0

    def brief(self) -> str:
        wait = [c for c in self.rows() if self.on and not c["muted"] and (c["mentions"] or (c["unread"] and c["kind"] in ("person", "group")))]
        return "Unread in Mattermost: " + ", ".join(f"{c['name']} ({c['mentions'] or c['unread']})" for c in wait[:6]) + "." if wait else ""

    # ---------------------------------------------------------------- what happens there
    async def _changed(self, **k) -> None:
        if self._broadcast:
            await self._broadcast({"type": "mattermost", **k})

    async def _tell(self, title: str, text: str, cid: str) -> None:
        if self._broadcast:  # a "crew" event: phones already know how to show one
            await self._broadcast({"type": "crew", "kind": "mattermost", "title": title, "text": text, "item": "mm-" + (cid or "news"), "chat": cid})

    def _for_them(self, chat: dict, post: dict, named: bool) -> bool:
        how = self.cfg.get("notify", "me")
        if post["mine"] or post["note"] or how == "off":
            return False
        return named or (not chat["muted"] and (how == "all" or chat["kind"] in ("person", "group")))

    def _named(self, text: str) -> bool:
        return bool(re.search(r"(?<![\w@.])@(%s|all|channel|here)(?![\w-])" % re.escape(self.cfg.get("username") or "\0"), text, re.I))

    @staticmethod
    def _words(chat: dict, post: dict) -> tuple[str, str]:
        text = post["text"] or (f"Sent {post['files'][0]['name']}" if post["files"] else "Sent something")
        return post["who"] if chat["kind"] == "person" else f"{post['who']} in {chat['name']}", text[:400]

    async def _event(self, ev: dict) -> None:
        what, d = ev.get("event"), ev.get("data") or {}
        if what == "posted":
            raw = json.loads(d["post"])
            cid = raw["channel_id"]
            if int(raw["create_at"]) <= self._seen.get(cid, 0) and raw["user_id"] == self.cfg.get("me"):
                return await self._changed(chat=cid)  # our own, already counted by send()
            if cid not in self.chats:
                await self.refresh()
                if cid not in self.chats:
                    return
                self.chats[cid]["unread"] = max(0, self.chats[cid]["unread"] - 1)  # the count from there has this one already
            await self._names([raw["user_id"]])
            c, post = self.chats[cid], self._post(raw)
            named = self.cfg["me"] in json.loads(d.get("mentions") or "[]") and c["kind"] not in ("person", "group")
            c["last"] = max(c["last"], int(raw["create_at"]))
            self._seen[cid] = max(self._seen.get(cid, 0), int(raw["create_at"]))
            if post["mine"]:
                c["unread"] = c["mentions"] = 0
            elif not post["note"]:
                c["unread"] += 1
                c["mentions"] += int(named or c["kind"] in ("person", "group"))
            await self._changed(chat=cid)
            if self._for_them(c, post, named):
                await self._tell(*self._words(c, post), cid)
        elif what in ("post_edited", "post_deleted", "reaction_added", "reaction_removed"):
            raw = json.loads(d.get("post") or d.get("reaction") or "{}")
            await self._changed(chat=raw.get("channel_id") or (ev.get("broadcast") or {}).get("channel_id") or "")
        elif what in ("channel_viewed", "multiple_channels_viewed"):  # read on another screen
            for cid in [d.get("channel_id"), *(d.get("channel_times") or {})]:
                if cid in self.chats:
                    self.chats[cid]["unread"] = self.chats[cid]["mentions"] = 0
            await self._changed()
        elif what in ("direct_added", "group_added", "channel_created", "channel_updated", "channel_deleted", "channel_member_updated", "added_to_team", "leave_team") \
                or (what in ("user_added", "user_removed") and self.cfg["me"] in (d.get("user_id"), (ev.get("broadcast") or {}).get("user_id"))):
            self._later()

    def _later(self) -> None:
        """Channels come and go all day in a large company: look once for all that happens within ten seconds."""
        async def look():
            await asyncio.sleep(SOON)
            try:
                await self.refresh()
                await self._changed()
            except ChatError:
                pass  # the next look finds it
        if not self._look or self._look.done():
            self._look = asyncio.create_task(look())

    async def _catch_up(self) -> None:
        """Look at everything again, and tell what came since we last knew."""
        await self.refresh()
        first, news = not self._seen, []
        for c in self.rows():
            since, self._seen[c["id"]] = self._seen.get(c["id"], 0 if not first else c["last"]), c["last"]
            if first or c["last"] <= since or not c["unread"] or len(news) > 60 or (c["muted"] and not c["mentions"]):
                continue
            if c["kind"] in ("person", "group") or c["mentions"] or self.cfg.get("notify") == "all":
                for p in (await self.posts(c["id"], most=min(max(c["unread"], 1), 30)))["posts"]:
                    if p["at"] * 1000 > since and self._for_them(c, p, c["kind"] not in ("person", "group") and self._named(p["text"])):
                        news.append((c, p))
        if len(news) > 3:
            where = list(dict.fromkeys(c["name"] for c, _ in news))
            await self._tell("Mattermost", f"{len(news)} new messages: {', '.join(where[:5])}" + (f" and {len(where) - 5} more" if len(where) > 5 else ""), "")
        else:
            for c, p in sorted(news, key=lambda x: x[1]["at"]):
                await self._tell(*self._words(c, p), c["id"])
        await self._changed()

    async def _listen(self) -> None:
        from websockets.asyncio.client import connect
        token = self.cfg["token"]
        async with connect(self.cfg["url"].replace("http", "ws", 1) + "/api/v4/websocket", additional_headers={"Authorization": "Bearer " + token},
                           ssl=net.context() if self.cfg["url"].startswith("https") else None, max_size=8 * 2**20, open_timeout=20, ping_interval=25, ping_timeout=25) as ws:
            await ws.send(json.dumps({"seq": 1, "action": "authentication_challenge", "data": {"token": token}}))
            async for raw in ws:
                ev = json.loads(raw)
                if self.cfg.get("token") != token:
                    return
                if ev.get("event") == "hello":
                    self.live = True
                    await self._catch_up()
                elif ev.get("event"):
                    try:
                        await self._event(ev)
                    except (KeyError, TypeError, ValueError) as e:  # one odd event, or one failed look: the rest goes on
                        print(f"[alfred mattermost] {ev.get('event')}: {type(e).__name__}", flush=True)

    async def loop(self) -> None:
        wait = 2.0
        while True:
            self._wake.clear()
            if self.on:
                began = time.time()
                job, change = asyncio.create_task(self._listen()), asyncio.create_task(self._wake.wait())
                await asyncio.wait({job, change}, return_when=asyncio.FIRST_COMPLETED)
                for t in (job, change):
                    t.cancel()
                await asyncio.gather(job, change, return_exceptions=True)
                self.live = False
                if self._wake.is_set():  # connected again, or disconnected
                    wait = 2.0
                    continue
                try:  # no live line: look for ourselves
                    await self._catch_up()
                except SignedOut as e:
                    self.error = str(e)
                    await self._changed()
                    if self._told != "out":
                        self._told = "out"
                        await self._tell("Mattermost", str(e), "")
                    wait = 900.0
                except Exception as e:  # noqa: BLE001  the loop outlives whatever the network does
                    self.error = str(e) if isinstance(e, ChatError) else "Mattermost couldn't be read."
                    await self._changed()
                wait = 2.0 if time.time() - began > 60 else min(max(wait, 2.0) * 2, 900.0 if self._told == "out" else LOOK)
            try:
                await asyncio.wait_for(self._wake.wait(), wait if self.on else 3600)
            except asyncio.TimeoutError:
                pass
