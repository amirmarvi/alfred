"""The task board: the person's own tasks, the ones shared with the crew, and their Jira issues, on one page.

Three kinds of card, one shape:
  T-12       the person's own (HOME/board.json), private to this computer
  crew:<id>  a task from crew.py; moving it does start/done/reopen there
  SHOP-31    a Jira issue. Jira is the truth: we keep a copy for the page, refresh it every minute, and every change
             goes to Jira first. A task of one's own can be sent there; it then keeps its private notes and checklist.

HOME/jira.json (0600): the address, a personal access token, and which issues to show. REST v2: Jira Server and
Data Center with a personal access token, Jira Cloud with the account's email and an API token. Cloud differs in the search
call, in a few names (createmeta), and in knowing people by account id.
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import net
from .company import company

COLS = ("todo", "doing", "done")
JQL = "assignee = currentUser() AND (statusCategory != Done OR updated >= -14d) ORDER BY updated DESC"
FIELDS = "summary,status,priority,issuetype,project,duedate,labels,assignee,reporter,updated,comment,parent"
CAT = {"new": "todo", "undefined": "todo", "indeterminate": "doing", "done": "done"}
KEY = re.compile(r"^[A-Z][A-Z0-9_]{1,30}-\d{1,9}$")  # two letters at least, so never one of our own T-12
PRIORITY = ("low", "normal", "high", "urgent")
EVERY, MOST, PAGE, KEEP_DONE = 60, 300, 100, 14 * 86400


class BoardError(ValueError):
    """Something to tell the person, in words."""


class Choose(BoardError):
    """Jira can go more than one way, or wants a field: the choices come along."""

    def __init__(self, text: str, options=(), fields=()):
        super().__init__(text)
        self.options, self.fields = list(options), list(fields)


def _text(v, most: int) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(v if v is not None else "").replace("\r\n", "\n")).strip()[:most]


def _line(v, most: int = 200) -> str:
    return _text(" ".join(str(v if v is not None else "").split()), most)


def _day(v) -> str:
    """YYYY-MM-DD, "" for none."""
    if v in (None, "", "none"):
        return ""
    try:
        return datetime.date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError:
        raise BoardError("Give the date like 2027-01-15.") from None


def _labels(v) -> list[str]:
    rows = v if isinstance(v, list) else re.split(r"[,\s]+", str(v or ""))
    return list(dict.fromkeys(re.sub(r"\s+", "-", _text(x, 60)) for x in rows if _text(x, 60)))[:12]


def _checks(v) -> list[dict]:
    out = []
    for c in v if isinstance(v, list) else []:
        t, done = (c.get("text"), bool(c.get("done"))) if isinstance(c, dict) else (c, False)
        if _line(t):
            out.append({"text": _line(t), "done": done})
    return out[:50]


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _read(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


class Jira:
    def __init__(self, home: Path):
        self.path = home / "jira.json"
        self.cfg = _read(self.path)

    @property
    def on(self) -> bool:
        return bool(self.cfg.get("url") and self.cfg.get("token")) and not company.refuses("jira", self.cfg["url"])

    @property
    def cloud(self) -> bool:
        return bool(self.cfg.get("cloud"))

    def me(self) -> dict:
        return {"id": self.cfg["user"]} if self.cloud else {"name": self.cfg["user"]}

    def _call(self, method: str, path: str, body=None, cfg: dict | None = None, timeout: float = 20):
        cfg = cfg or self.cfg
        if not cfg.get("token"):
            raise BoardError("Jira isn't connected yet. Connect it on the Tasks page.")
        if no := company.refuses("jira", cfg["url"]):
            raise BoardError(no)
        auth = "Basic " + base64.b64encode(f"{cfg['email']}:{cfg['token']}".encode()).decode() if cfg.get("email") else "Bearer " + cfg["token"]
        req = urllib.request.Request(cfg["url"] + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={
            "Authorization": auth, "Accept": "application/json", "Content-Type": "application/json", "User-Agent": "Alfred",
            "X-Atlassian-Token": "no-check"})
        try:
            with net.open(req, timeout=timeout) as r:
                raw = r.read(20 * 2**20)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                raise BoardError("Jira sent us to another address. Check the address, or whether it wants a VPN or a sign-in page first.") from None
            said = ""
            try:
                d = json.loads(e.read(20000))
                said = " ".join([*(d.get("errorMessages") or []), *(f"{k}: {v}" for k, v in (d.get("errors") or {}).items())])[:400]
            except (ValueError, AttributeError, TypeError):
                pass
            raise BoardError({401: "Jira doesn't accept the token. Make a new one and connect again.",
                              403: f"Jira doesn't allow that. {said}", 404: f"Jira can't find that. {said}"}.get(e.code, said or f"Jira answered with an error ({e.code}).").strip()) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise BoardError(f"Can't reach Jira ({net.why(e)}).") from None
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            raise BoardError("That address answers, but not like Jira.") from None

    async def call(self, *a, **k):
        return await asyncio.to_thread(self._call, *a, **k)

    async def connect(self, url: str, token: str, email: str = "") -> dict:
        url = str(url or "").strip().rstrip("/")
        u = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
        try:
            port = f":{u.port}" if u.port else ""
        except ValueError:
            raise BoardError("That isn't an address.") from None
        if not u.hostname or u.username or u.password or (u.scheme != "https" and u.hostname not in ("127.0.0.1", "localhost")):
            raise BoardError("Give Jira's https address, like https://jira.example.com")
        atlassian, email = u.hostname.endswith((".atlassian.net", ".jira.com")), _line(email, 200)
        if atlassian and not email:
            raise BoardError("This is Jira Cloud: give your Atlassian email as well, and an API token.")
        path = "" if atlassian else re.sub(r"/(browse|secure|projects|issues|plugins)(/.*)?$", "", u.path.rstrip("/"))
        if re.search(r"[\r\n\s]", str(token or "").strip()) or not str(token or "").strip():
            raise BoardError("Paste the token from Jira.")
        cfg = {"url": f"{u.scheme}://{u.hostname}{port}{path}", "token": str(token).strip(), "jql": self.cfg.get("jql") or JQL, **({"email": email} if email else {})}
        me = await self.call("GET", "/rest/api/2/myself", cfg=cfg)
        user = me.get("name") or me.get("accountId")
        if not user:
            raise BoardError("Jira didn't say who you are. Check the address and the token.")
        cfg |= {"user": user, "name": _line(me.get("displayName") or user, 80), "cloud": not me.get("name")}
        self.cfg = cfg
        _write(self.path, cfg)
        return cfg

    def forget(self) -> None:
        self.cfg = {}
        self.path.unlink(missing_ok=True)

    async def search(self, jql: str, most: int = MOST) -> list[dict]:
        return (await self.pages(jql, most))[0]

    async def pages(self, jql: str, most: int = MOST) -> tuple[list[dict], bool]:
        """Up to `most` issues, and whether there are more."""
        rows, ask = {}, {"jql": jql, "fields": FIELDS.split(",")}
        while len(rows) < most:
            d = await self.call("POST", "/rest/api/2/search" + ("/jql" if self.cloud else ""), ask | {"maxResults": min(PAGE, most - len(rows))})
            got = d.get("issues") or []
            rows |= {i["key"]: self.card(i) for i in got}
            if self.cloud:
                ask["nextPageToken"] = d.get("nextPageToken")
                more = bool(ask["nextPageToken"]) and not d.get("isLast")
            else:
                ask["startAt"] = ask.get("startAt", 0) + len(got)
                more = ask["startAt"] < int(d.get("total") or 0)
            if not got or not more:
                return list(rows.values()), False
        return list(rows.values()), True

    async def person(self, who: str) -> str:
        """What this Jira calls somebody: a username, or on Cloud the account id for a name or email."""
        if who.lower() in ("me", self.cfg.get("name", "").lower()):
            return self.cfg["user"]
        if not self.cloud:
            return who
        rows = [p for p in await self.call("GET", "/rest/api/2/user/search?maxResults=20&query=" + urllib.parse.quote(who)) if p.get("active", True) and p.get("accountType", "atlassian") == "atlassian"]
        fit = [p for p in rows if who.lower() in (str(p.get("displayName")).lower(), str(p.get("emailAddress")).lower())] or rows
        if len(fit) != 1:
            raise BoardError((f"\"{who}\" could be: " + ", ".join(_line(p.get("displayName"), 80) for p in fit[:12]) + ".") if fit else f"Jira knows nobody called \"{who}\".")
        return fit[0]["accountId"]

    def card(self, i: dict) -> dict:
        f = i.get("fields") or {}
        name = lambda k: _line((f.get(k) or {}).get("displayName") or (f.get(k) or {}).get("name"), 80)  # noqa: E731
        pr = name("priority")
        return {"id": i["key"], "src": "jira", "title": _line(f.get("summary"), 300), "col": CAT.get(((f.get("status") or {}).get("statusCategory") or {}).get("key"), "todo"),
                "status": name("status"), "priority": pr, "hot": pr.lower() in ("highest", "high", "blocker", "critical", "urgent"), "type": name("issuetype"),
                "project": _line((f.get("project") or {}).get("name"), 80), "due": str(f.get("duedate") or ""), "labels": _labels(f.get("labels") or []),
                "who": name("assignee"), "by": name("reporter"), "updated": str(f.get("updated") or ""), "parent": str((f.get("parent") or {}).get("key") or ""),
                "said": len((f.get("comment") or {}).get("comments") or []), "url": f"{self.cfg.get('url', '')}/browse/{i['key']}"}

    async def moves(self, key: str) -> list[dict]:
        d = await self.call("GET", f"/rest/api/2/issue/{key}/transitions?expand=transitions.fields")
        out = []
        for t in d.get("transitions") or []:
            need = [{"id": k, "name": _line(f.get("name"), 80), "choices": [_line(v.get("name") or v.get("value"), 80) for v in f.get("allowedValues") or []][:60]}
                    for k, f in (t.get("fields") or {}).items() if f.get("required") and not f.get("hasDefaultValue")]
            to = t.get("to") or {}
            out.append({"id": str(t["id"]), "name": _line(t.get("name"), 80), "to": _line(to.get("name"), 80),
                        "col": CAT.get((to.get("statusCategory") or {}).get("key"), "todo"), "need": need})
        return out

    async def move(self, key: str, to: str, fields: dict | None = None) -> str:
        """`to`: a column, or the name of a step or status as Jira calls it."""
        ways, want = await self.moves(key), _line(to).lower()
        fit = [w for w in ways if want in (w["id"], w["name"].lower(), w["to"].lower())] or [w for w in ways if w["col"] == want]
        if not fit:
            raise Choose(f"Jira doesn't let {key} go there from here." + (" It can go to: " + ", ".join(sorted({w["to"] for w in ways})) + "." if ways else ""), ways)
        if len({w["to"] for w in fit}) > 1:
            raise Choose(f"Which one for {key}: " + ", ".join(w["name"] if w["name"] == w["to"] else f"{w['name']} (to {w['to']})" for w in fit) + "?", fit)
        w, given = fit[0], {str(k).lower(): v for k, v in (fields or {}).items()}
        body, missing = {}, []
        for f in w["need"]:
            v = given.get(f["id"].lower(), given.get(f["name"].lower()))
            if v in (None, "") or (f["choices"] and str(v) not in f["choices"]):
                missing.append(f)
            else:
                body[f["id"]] = {"name": v} if f["choices"] else v
        if missing:
            raise Choose(f"To move {key} to {w['to']}, Jira needs: " + "; ".join(f["name"] + (f" ({', '.join(f['choices'][:12])})" if f["choices"] else "") for f in missing) + ".", [w], missing)
        await self.call("POST", f"/rest/api/2/issue/{key}/transitions", {"transition": {"id": w["id"]}, **({"fields": body} if body else {})})
        return w["to"]


class Board:
    def __init__(self, home: Path, broadcast=None, audit=None, crew=None):
        self.path, self.jira, self.crew = home / "board.json", Jira(home), crew
        self._broadcast, self._audit = broadcast, audit
        d = _read(self.path)
        self.n, self.tasks = int(d.get("n") or 0), {t["id"]: t for t in d.get("tasks") or [] if isinstance(t, dict) and t.get("id")}
        self.issues: dict[str, dict] = {i["id"]: i for i in d.get("issues") or [] if isinstance(i, dict) and i.get("id")}
        self.at, self.error, self.more = float(d.get("at") or 0), "", False
        self.projects: list[dict] = []
        self._busy = asyncio.Lock()

    def _save(self) -> None:
        _write(self.path, {"n": self.n, "tasks": list(self.tasks.values()), "issues": list(self.issues.values()), "at": self.at})

    async def _changed(self) -> None:
        self._save()
        if self._broadcast:
            await self._broadcast({"type": "board"})

    def _log(self, what: str, detail: str) -> None:
        if self._audit:
            self._audit(what, detail[:300], "normal", "done")

    # ---------------------------------------------------------------- reading
    def _mine(self, t: dict) -> dict:
        return {k: t[k] for k in ("id", "title", "col", "due", "labels")} | {
            "src": "mine", "priority": t["priority"], "hot": t["priority"] in ("high", "urgent"), "status": "", "type": "", "project": "", "who": "", "said": len(t["comments"]),
            "updated": t["updated"], "checks": [sum(c["done"] for c in t["checklist"]), len(t["checklist"])]}

    def _crew(self) -> list[dict]:
        c = self.crew
        if not c or not c.id:
            return []
        out = []
        for it in c.items.values():
            if it["gone"] or it["kind"] != "task" or it["state"] == "declined":
                continue
            it = c.public_item(it)
            if not (it["mine"] or it["owned"]):
                continue
            due = datetime.datetime.fromtimestamp(it["due"]).date().isoformat() if it.get("due") else ""
            out.append({"id": "crew:" + it["id"], "src": "crew", "title": it["title"], "col": {"doing": "doing", "done": "done"}.get(it["state"], "todo"), "due": due, "labels": [],
                        "priority": "", "hot": False, "status": "Not accepted yet" if it["state"] == "offered" else "", "type": "", "project": "", "said": len(it.get("comments") or []),
                        "who": "" if it["mine"] else it["names"].get(it["who"], ""), "by": "" if it["owned"] else it["names"].get(it["owner"], ""), "updated": it["updated"],
                        "checks": [sum(x["done"] for x in it.get("checklist") or []), len(it.get("checklist") or [])]})
        return out

    def cards(self) -> list[dict]:
        cut, linked = time.time() - KEEP_DONE, {t["jira"]: t for t in self.tasks.values() if t.get("jira")}
        rows = [self._mine(t) for t in self.tasks.values() if not (t.get("jira") and t["jira"] in self.issues) and not (t["col"] == "done" and t["updated"] < cut)]
        rows += [c for c in self._crew() if not (c["col"] == "done" and c["updated"] < cut)]
        rows += [i | ({"notes": True} if i["id"] in linked else {}) for i in self.issues.values()]
        rank = {"urgent": 0, "high": 1}
        rows.sort(key=lambda c: (c["due"] or "9999", 0 if c["hot"] else 1, rank.get(c["priority"], 2), str(c["title"]).lower()))
        return rows

    def view(self) -> dict:
        j = self.jira.cfg
        return {"cards": self.cards(), "today": datetime.date.today().isoformat(),
                "jira": {"on": self.jira.on, "url": j.get("url", ""), "name": j.get("name", ""), "jql": j.get("jql", JQL), "standard": JQL, "at": self.at, "error": self.error,
                         "more": len(self.issues) if self.more else 0, "preset": company.service("jira").get("url", ""), "off": company.why_off("jira")}}

    def _linked(self, key: str) -> dict | None:
        return next((t for t in self.tasks.values() if t.get("jira") == key), None)

    async def get(self, cid: str) -> dict:
        cid = str(cid or "").strip()
        if cid.startswith("crew:"):
            it = self.crew.public_item(self.crew.item(cid[5:])) if self.crew else None
            card = next((c for c in self._crew() if c["id"] == cid), None)
            if not it or not card:
                raise BoardError("That task isn't there any more.")
            return card | {"notes": it.get("notes", ""), "checklist": it.get("checklist") or [],
                           "comments": [{"who": it["names"].get(c["by"], ""), "at": c["at"], "text": c["text"]} for c in it.get("comments") or []]}
        t = self.tasks.get(cid.upper())
        if t:
            return self._mine(t) | {"notes": t["notes"], "checklist": t["checklist"], "comments": t["comments"], "jira": t.get("jira", "")}
        key = cid.upper()
        if not KEY.match(key):
            raise BoardError(f"There's no task {cid}.")
        i = await self.jira.call("GET", f"/rest/api/2/issue/{key}?fields={FIELDS},description,subtasks,issuelinks,timetracking,attachment")
        f, own = i.get("fields") or {}, self._linked(key)
        links = []
        for x in f.get("issuelinks") or []:
            o, way = (x["outwardIssue"], "outward") if x.get("outwardIssue") else (x.get("inwardIssue"), "inward")
            if o:
                links.append({"id": o["key"], "how": _line((x.get("type") or {}).get(way), 60), "title": _line((o.get("fields") or {}).get("summary"), 200)})
        return self.jira.card(i) | {
            "notes": _text(f.get("description"), 30000), "ways": await self.jira.moves(key), "links": links,
            "subtasks": [{"id": s["key"], "title": _line(s["fields"].get("summary"), 200), "status": _line((s["fields"].get("status") or {}).get("name"), 60)} for s in f.get("subtasks") or []],
            "files": [_line(a.get("filename"), 120) for a in f.get("attachment") or []][:30], "spent": _line((f.get("timetracking") or {}).get("timeSpent"), 40),
            "comments": [{"who": _line((c.get("author") or {}).get("displayName"), 80), "at": str(c.get("created") or ""), "text": _text(c.get("body"), 8000)}
                         for c in ((f.get("comment") or {}).get("comments") or [])[-40:]],
            "private": own["notes"] if own else "", "checklist": own["checklist"] if own else [], "own": own["id"] if own else ""}

    async def find(self, query: str) -> list[dict]:
        """Any issue in Jira: words, a key, or JQL."""
        q = _text(query, 1000)
        if not q:
            raise BoardError("Say what to look for.")
        if KEY.match(q.upper()):
            jql = f'key = "{q.upper()}"'
        elif re.search(r"[=~<>]|\b(in|is)\b\s*(\(|not|empty)", q, re.I):
            jql = q
        else:
            jql = 'text ~ "' + re.sub(r'["\\]', " ", q) + '" ORDER BY updated DESC'
        return await self.jira.search(jql, 50)

    def brief(self) -> str:
        day = datetime.date.today().isoformat()
        rows = [c for c in self.cards() if c["col"] != "done" and c["due"] and c["due"] <= day and not c["who"].strip() or (c["src"] == "jira" and c["col"] != "done" and c["due"] and c["due"] <= day)]
        late = sum(c["due"] < day for c in rows)
        return f"{len(rows)} task{'s' if len(rows) != 1 else ''} due today{f', {late} of them late' if late else ''}: " + "; ".join(c["title"][:60] for c in rows[:3]) + "." if rows else ""

    # ---------------------------------------------------------------- changing
    async def add(self, title: str, notes: str = "", due=None, priority: str = "", labels=None, checklist=None, where: str = "mine", project: str = "", kind: str = "",
                  parent: str = "", col: str = "todo", fields: dict | None = None) -> dict:
        title = _line(title, 250)
        if not title:
            raise BoardError("A task needs a title.")
        if where == "jira":
            return await self._to_jira(title, _text(notes, 30000), _day(due), priority, _labels(labels), project, kind, parent, fields)
        pr = _line(priority).lower() or "normal"
        if pr not in PRIORITY:
            raise BoardError("The priority is low, normal, high or urgent.")
        self.n += 1
        t = {"id": f"T-{self.n}", "title": title, "notes": _text(notes, 30000), "col": col if col in COLS else "todo", "due": _day(due), "priority": pr, "labels": _labels(labels),
             "checklist": _checks(checklist), "comments": [], "jira": "", "created": time.time(), "updated": time.time()}
        self.tasks[t["id"]] = t
        await self._changed()
        return self._mine(t)

    async def _to_jira(self, title, notes, due, priority, labels, project, kind, parent, fields) -> dict:
        rows = await self.where()
        p = next((x for x in rows if project.strip().lower() in (x["key"].lower(), x["name"].lower())), None) if project else (rows[0] if len(rows) == 1 else None)
        if not p:
            raise BoardError(("There's no project " + _line(project, 60) + "." if project else "Which project?") + " You have: " + ", ".join(f"{x['key']} ({x['name']})" for x in rows[:40]))
        kinds = await self.kinds(p["key"])
        k = next((x for x in kinds if x["name"].lower() == kind.strip().lower()), None) if kind else \
            next((x for x in kinds if x["sub"] == bool(parent) and x["name"].lower() in ("task", "sub-task")), None) or next((x for x in kinds if x["sub"] == bool(parent)), None)
        if not k:
            raise BoardError(f"{p['key']} has these types: " + ", ".join(x["name"] for x in kinds))
        f = {"project": {"key": p["key"]}, "issuetype": {"id": k["id"]}, "summary": title}
        meta = await self.jira.call("GET", f"/rest/api/2/issue/createmeta/{p['key']}/issuetypes/{k['id']}?maxResults=200")
        have = {x["fieldId"]: x for x in meta.get("values") or meta.get("fields") or []}
        given = {str(a).lower(): b for a, b in (fields or {}).items()}
        for name, value in (("description", notes), ("duedate", due), ("labels", labels), ("assignee", self.jira.me())):
            if value and name in have:
                f[name] = value
        if priority and "priority" in have:
            names = [v["name"] for v in have["priority"].get("allowedValues") or []]
            alias = {"urgent": ("highest", "blocker", "critical", "urgent"), "high": ("high", "critical", "major"), "normal": ("medium", "normal", "major"), "low": ("low", "minor")}
            pick = next((n for w in (priority.lower(), *alias.get(priority.lower(), ())) for n in names if n.lower() == w), None)
            if pick:
                f["priority"] = {"name": pick}
        if parent:
            f["parent"] = {"key": parent.strip().upper()}
        missing = []
        for fid, x in have.items():
            v = given.get(fid.lower(), given.get(str(x.get("name")).lower()))
            opts = [_line(o.get("name") or o.get("value"), 80) for o in x.get("allowedValues") or []]
            if v not in (None, ""):
                if opts:
                    o = next((o for o in x["allowedValues"] if str(v).lower() in (str(o.get("name")).lower(), str(o.get("value")).lower())), None)
                    if not o:
                        raise Choose(f"{x['name']} can be: {', '.join(opts[:40])}.", [], [{"id": fid, "name": x["name"], "choices": opts[:60]}])
                    v = {"id": o["id"]}
                    v = [v] if (x.get("schema") or {}).get("type") == "array" else v
                elif (x.get("schema") or {}).get("type") == "number":
                    v = float(v)
                f[fid] = v
            elif x.get("required") and not x.get("hasDefaultValue") and fid not in f and fid != "reporter":
                missing.append({"id": fid, "name": _line(x.get("name"), 80), "choices": opts[:60]})
        if missing:
            raise Choose(f"{p['key']} also needs: " + "; ".join(m["name"] + (f" ({', '.join(m['choices'][:12])})" if m["choices"] else "") for m in missing) + ".", [], missing)
        d = await self.jira.call("POST", "/rest/api/2/issue", {"fields": f})
        self._log("jira", f"Made {d['key']}: {title}")
        return await self._fresh(d["key"])

    async def _fresh(self, key: str) -> dict:
        i = await self.jira.call("GET", f"/rest/api/2/issue/{key}?fields={FIELDS}")
        card = self.jira.card(i)
        self.issues[key] = card
        await self._changed()
        return card

    async def send(self, cid: str, project: str, kind: str = "", fields: dict | None = None) -> dict:
        """A task of one's own, or the crew's, becomes a Jira issue too."""
        t = await self.get(cid)
        if t["src"] == "jira" or t.get("jira"):
            raise BoardError("That one is in Jira already.")
        got = await self.add(t["title"], t["notes"], t["due"], "" if t["priority"] == "normal" else t["priority"], t["labels"], where="jira", project=project, kind=kind, fields=fields)
        if t["src"] == "mine":
            own = self.tasks[t["id"]]
            own["jira"], own["updated"] = got["id"], time.time()
            await self._changed()
        else:
            await self.crew.act(cid[5:], "comment", text=f"In Jira: {got['id']} {got['url']}")
        return got

    async def change(self, cid: str, **c) -> dict:
        """to, title, notes, due, priority, labels, checklist, comment, log (time spent), assign (Jira user), fields (what a step asks for)."""
        cid, c = str(cid or "").strip(), {k: v for k, v in c.items() if v is not None}
        if cid.startswith("crew:"):
            return await self._change_crew(cid, c)
        t = self.tasks.get(cid.upper())
        if t:
            return await self._change_mine(t, c)
        key = cid.upper()
        if not KEY.match(key):
            raise BoardError(f"There's no task {cid}.")
        f = {}
        if "title" in c and _line(c["title"]):
            f["summary"] = _line(c["title"], 250)
        if "notes" in c:
            f["description"] = _text(c["notes"], 30000)
        if "due" in c:
            f["duedate"] = _day(c["due"]) or None
        if "labels" in c:
            f["labels"] = _labels(c["labels"])
        if c.get("priority"):
            f["priority"] = {"name": _line(c["priority"], 60)}
        did = []
        if f:
            await self.jira.call("PUT", f"/rest/api/2/issue/{key}", {"fields": f})
            did.append("changed " + ", ".join(f))
        if c.get("assign"):
            who = _line(c["assign"], 80)
            await self.jira.call("PUT", f"/rest/api/2/issue/{key}/assignee", {"accountId" if self.jira.cloud else "name": await self.jira.person(who)})
            did.append("assigned to " + who)
        if c.get("comment"):
            await self.jira.call("POST", f"/rest/api/2/issue/{key}/comment", {"body": _text(c["comment"], 30000)})
            did.append("commented")
        if c.get("log"):
            spent = _line(c["log"], 30).lower()
            if not re.fullmatch(r"(\d+(\.\d+)?[wdhm]\s*)+", spent):
                raise BoardError("Give the time like 1h 30m.")
            await self.jira.call("POST", f"/rest/api/2/issue/{key}/worklog", {"timeSpent": re.sub(r"(?<=[wdhm])(?=\d)", " ", spent)})
            did.append("logged " + spent)
        own = self._linked(key)
        if "checklist" in c or "private" in c:
            if not own:
                got = await self.add((self.issues.get(key) or {}).get("title") or key)
                own = self.tasks[got["id"]]
                own["jira"] = key
            own |= ({"checklist": _checks(c["checklist"])} if "checklist" in c else {}) | ({"notes": _text(c["private"], 30000)} if "private" in c else {}) | {"updated": time.time()}
        if did:
            self._log("jira", f"{key}: {', '.join(did)}")
        if c.get("to"):
            now = self.issues.get(key) or {}
            if str(c["to"]).lower() not in (now.get("col"), str(now.get("status", "")).lower()):
                self._log("jira", f"{key}: moved to {await self.jira.move(key, c['to'], c.get('fields'))}")
        return await self._fresh(key)

    async def _change_mine(self, t: dict, c: dict) -> dict:
        new = dict(t)
        if "to" in c:
            col = {"to do": "todo", "in progress": "doing"}.get(str(c["to"]).lower(), str(c["to"]).lower())
            if col not in COLS:
                raise BoardError("It can go to todo, doing or done.")
            new["col"] = col
        if "title" in c:
            new["title"] = _line(c["title"], 250) or t["title"]
        if "notes" in c:
            new["notes"] = _text(c["notes"], 30000)
        if "due" in c:
            new["due"] = _day(c["due"])
        if c.get("priority"):
            if str(c["priority"]).lower() not in PRIORITY:
                raise BoardError("The priority is low, normal, high or urgent.")
            new["priority"] = str(c["priority"]).lower()
        if "labels" in c:
            new["labels"] = _labels(c["labels"])
        if "checklist" in c:
            new["checklist"] = _checks(c["checklist"])
        said = _text(c.get("comment"), 8000) or (f"Spent {_line(c['log'], 30)}" if c.get("log") else "")
        if said:
            new["comments"] = [*t["comments"], {"who": _line(c.get("who") or "You", 40), "at": time.time(), "text": said}][-200:]
        t |= new | {"updated": time.time()}
        await self._changed()
        return self._mine(t)

    async def _change_crew(self, cid: str, c: dict) -> dict:
        iid, now = cid[5:], next((x for x in self._crew() if x["id"] == cid), None)
        if not now:
            raise BoardError("That task isn't there any more.")
        try:
            if c.get("comment"):
                await self.crew.act(iid, "comment", text=_text(c["comment"], 1000))
            f = {k: v for k, v in (("title", c.get("title")), ("notes", c.get("notes")), ("due", c.get("due"))) if v not in (None, "")}
            if f:
                await self.crew.act(iid, "edit", fields=f | ({"due": f["due"] + "T18:00"} if len(str(f.get("due", ""))) == 10 else {}))
            to = str(c.get("to") or now["col"]).lower()
            if to not in COLS:
                raise BoardError("It can go to todo, doing or done.")
            if to != now["col"]:
                if self.crew.item(iid)["state"] == "offered":
                    await self.crew.act(iid, "accept")
                if to != "todo" or now["col"] != "todo":
                    await self.crew.act(iid, {"todo": "reopen", "doing": "start", "done": "done"}[to])
        except (KeyError, PermissionError) as e:
            raise BoardError(str(e).strip("'") or "That isn't yours to change.") from None
        return next((x for x in self._crew() if x["id"] == cid), now)

    async def delete(self, cid: str) -> None:
        """Only one's own: Jira's and the crew's stay where they are."""
        t = self.tasks.get(str(cid or "").upper())
        if not t:
            raise BoardError("Only your own tasks can be deleted here.")
        del self.tasks[t["id"]]
        await self._changed()

    # ---------------------------------------------------------------- Jira
    async def where(self) -> list[dict]:
        if not self.projects:
            if self.jira.cloud:
                rows, last = [], False
                while not last and len(rows) < 2000:
                    d = await self.jira.call("GET", f"/rest/api/2/project/search?maxResults=100&orderBy=key&startAt={len(rows)}")
                    rows += d.get("values") or []
                    last = d.get("isLast", True) or not d.get("values")
            else:
                rows = await self.jira.call("GET", "/rest/api/2/project")
            self.projects = [{"key": p["key"], "name": _line(p.get("name"), 80)} for p in rows]
        return self.projects

    async def kinds(self, project: str) -> list[dict]:
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,30}", str(project)):
            raise BoardError("Which project?")
        d = await self.jira.call("GET", f"/rest/api/2/issue/createmeta/{project}/issuetypes?maxResults=100")
        return [{"id": str(k["id"]), "name": _line(k.get("name"), 60), "sub": bool(k.get("subtask"))} for k in d.get("values") or d.get("issueTypes") or []]

    async def connect(self, url: str, token: str, email: str = "") -> None:
        await self.jira.connect(url, token, email)
        self.projects, self.issues, self.at, self.error = [], {}, 0, ""
        self._log("jira", "Connected " + self.jira.cfg["url"])
        await self.refresh()

    async def disconnect(self) -> None:
        self.jira.forget()
        self.issues, self.projects, self.at, self.error = {}, [], 0, ""
        await self._changed()

    async def show(self, jql: str) -> None:
        jql = _text(jql, 2000) or JQL
        await self.jira.search(jql, 1)  # Jira says what's wrong with it before it's kept
        self.jira.cfg["jql"] = jql
        _write(self.jira.path, self.jira.cfg)
        self.at = 0
        await self.refresh()

    async def refresh(self) -> None:
        if not self.jira.on:
            return
        async with self._busy:
            first = not self.at
            try:
                rows, self.more = await self.jira.pages(self.jira.cfg.get("jql") or JQL)
                got = {i["id"]: i for i in rows}
            except BoardError as e:
                if self.error != str(e):
                    self.error = str(e)
                    await self._changed()
                return
            new = [] if first else [i for k, i in got.items() if k not in self.issues and i["who"] == self.jira.cfg.get("name") and i["by"] != i["who"] and i["col"] != "done"]
            same, self.issues, self.at, self.error = got == self.issues and not self.error, got, time.time(), ""
            if not same:
                await self._changed()
            if new and self._broadcast:
                await self._broadcast({"type": "board", "kind": "new", "title": f"New in Jira: {new[0]['id']}" if len(new) == 1 else f"{len(new)} new issues in Jira",
                                       "text": "; ".join(i["title"] for i in new[:3]), "id": new[0]["id"]})

    async def loop(self) -> None:
        while True:
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                print(f"[alfred board] {e!r}", flush=True)
            await asyncio.sleep(EVERY)
