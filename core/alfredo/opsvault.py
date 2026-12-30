"""The company's OpsVault, read through Alfred's own vault.

The person signs in with their own account and authenticator code in their browser (OIDC with PKCE, public client
`opsvault-alfred`; the answer comes back to 127.0.0.1). OpsVault stays in charge: its permissions, recent-MFA rule,
reasons, rate limit and audit log apply to every value. Alfred can list, read and reveal, nothing else.

The refresh token lives sealed inside the vault's index, so a locked vault closes this too. Item names are kept in
memory only, values nowhere. A brain writes "OpsVault/Folder/Item/field" and never gets the value (vault.py).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Awaitable, Callable

from . import net
from .company import company
from .vault import VaultError

CLIENT = "opsvault-alfred"  # the company's settings may name another
PREFIX = "opsvault/"
FRESH, MOST, SIGN_IN = 60, 5000, 300.0


class Answer(Exception):
    def __init__(self, status: int, body: dict, location: str = ""):
        super().__init__(status)
        self.status, self.body, self.location = status, body, location


def _http(method: str, url: str, token: str = "", form: dict | None = None, body: dict | None = None) -> dict:
    data = urllib.parse.urlencode(form).encode() if form is not None else json.dumps(body).encode() if body is not None else None
    head = {"Accept": "application/json", "User-Agent": "Alfred", "Content-Type": "application/x-www-form-urlencoded" if form is not None else "application/json"}
    if token:
        head["Authorization"] = "Bearer " + token
    try:
        with net.open(urllib.request.Request(url, data=data, method=method, headers=head), timeout=20) as r:
            raw = r.read(8 * 2**20)
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read(20000))
        except ValueError:
            d = {}
        raise Answer(e.code, d if isinstance(d, dict) else {}, e.headers.get("Location") or "") from None
    except (urllib.error.URLError, OSError) as e:
        raise VaultError(f"Can't reach OpsVault ({net.why(e)}).") from None
    try:
        return json.loads(raw)
    except ValueError:
        raise VaultError("That address answers, but not like OpsVault.") from None


def _site(url: str) -> str:
    u = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
    if not u.hostname or u.username or u.password or (u.scheme != "https" and u.hostname != "127.0.0.1"):
        raise VaultError("Give OpsVault's https address, like https://opsvault.example.com")
    return f"{u.scheme}://{u.netloc}"


def _claims(token: str) -> dict:
    """Only for our own bookkeeping; OpsVault checks the signature."""
    try:
        p = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    except (IndexError, ValueError):
        return {}


def _client() -> str:
    return company.service("opsvault").get("client_id") or CLIENT


class OpsVault:
    def __init__(self, vault, open_url: Callable[[str], Awaitable[Any]], tell: Callable[[str], Awaitable[None]] | None = None):
        self.vault, self.open_url, self.tell = vault, open_url, tell
        self._access, self._until, self._mfa = "", 0.0, 0.0
        self._rows: list[dict] = []
        self._at = 0.0
        self._signing: asyncio.Task | None = None
        vault.on_forget = self._forget
        self.jumped = False  # a sign-in page came up since the last typing: the keyboard may be elsewhere

    # ---------------------------------------------------------------- the connection, sealed in the vault
    def _cfg(self) -> dict:
        self.vault._need()
        return self.vault._index.get("opsvault") or {}

    def _keep(self, cfg: dict | None) -> None:
        self.vault._need()
        if cfg:
            self.vault._index["opsvault"] = cfg
        else:
            self.vault._index.pop("opsvault", None)
        self.vault._write()

    @property
    def on(self) -> bool:
        c = (self.vault._index.get("opsvault") or {}) if self.vault.unlocked else {}
        return bool(c.get("refresh")) and not company.refuses("opsvault", c["url"])

    def public(self) -> dict:
        c = self._cfg()
        return {"on": bool(c.get("refresh")), "url": c.get("url", ""), "name": c.get("name", ""), "use": "ask" if c.get("use") == "free" and company.asks("opsvault") else c.get("use", "ask"),
                "preset": company.service("opsvault").get("url", ""), "off": company.why_off("opsvault")}

    def set_use(self, use: str) -> None:
        if use not in ("ask", "free", "never"):
            raise VaultError("Choose ask, free or never.")
        if use == "free" and company.asks("opsvault"):
            raise VaultError(f"{company.name or 'Your company'} wants to be asked each time.")
        self._keep(self._cfg() | {"use": use})

    async def connect(self, url: str) -> dict:
        """Find where OpsVault signs people in, then have the person sign in."""
        site = _site(str(url or "").strip())
        if no := company.refuses("opsvault", site):
            raise VaultError(no)
        try:
            await asyncio.to_thread(_http, "GET", site + "/api/auth/login")
            raise VaultError("That address answers, but not like OpsVault.")
        except Answer as e:
            m = re.match(r"(https://[^/?#]+/[^?#]*?/realms/[^/?#]+|http://127\.0\.0\.1:\d+/[^?#]*?/realms/[^/?#]+)/protocol/openid-connect/auth\?", e.location)
        if not m:
            raise VaultError("That address doesn't lead to a sign-in page Alfred knows.")
        before = self._cfg()
        await self.sign_in({"url": site, "issuer": m[1], "use": before.get("use", "ask")})
        self.jumped = False
        return self.public()

    async def disconnect(self) -> None:
        c = self._cfg()
        self._keep(None)
        self._forget()
        if c.get("refresh"):
            try:
                await asyncio.to_thread(_http, "POST", c["issuer"] + "/protocol/openid-connect/revoke", "", {"client_id": _client(), "token": c["refresh"]})
            except (Answer, VaultError):
                pass  # it's forgotten here either way

    def _forget(self) -> None:
        self._access, self._until, self._mfa, self._rows, self._at = "", 0.0, 0.0, [], 0.0

    # ---------------------------------------------------------------- signing in
    async def sign_in(self, cfg: dict | None = None, again: bool = False) -> None:
        """One sign-in page at a time; whoever else needs it waits for the same one."""
        if not self._signing or self._signing.done():
            self._signing = asyncio.create_task(self._sign_in(cfg or self._cfg(), again))
        await asyncio.shield(self._signing)

    async def _sign_in(self, cfg: dict, again: bool) -> None:
        state, verifier, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(48), secrets.token_urlsafe(16)
        loop, got = asyncio.get_running_loop(), asyncio.get_running_loop().create_future()

        class Back(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                mine = u.path == "/opsvault" and secrets.compare_digest(q.get("state", ""), state)
                words = "You can close this page. Alfred carries on." if mine and q.get("code") else "The sign-in didn't work. Go back to Alfred and try again."
                page = f"<!doctype html><meta charset=utf-8><title>Alfred</title><body style='font:17px system-ui;background:#111318;color:#f1f5f9;display:grid;place-items:center;height:90vh'><p>{html.escape(words)}</p>".encode()
                self.send_response(200 if mine else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                if mine:
                    loop.call_soon_threadsafe(lambda: got.done() or got.set_result(q))

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Back)
        srv.daemon_threads = True
        work = asyncio.create_task(asyncio.to_thread(srv.serve_forever, 0.2))
        back = f"http://127.0.0.1:{srv.server_address[1]}/opsvault"
        ask = {"client_id": _client(), "response_type": "code", "scope": "openid profile", "redirect_uri": back, "state": state, "nonce": nonce, "acr_values": "mfa",
               "code_challenge_method": "S256", "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
               **({"prompt": "login", "max_age": "0"} if again else {})}
        try:
            self.jumped = True
            if self.tell:
                await self.tell("Your turn: sign in to OpsVault in the browser. I'll carry on by myself afterwards.")
            await self.open_url(cfg["issuer"] + "/protocol/openid-connect/auth?" + urllib.parse.urlencode(ask))
            try:
                q = await asyncio.wait_for(got, SIGN_IN)
            except asyncio.TimeoutError:
                raise VaultError("Nobody signed in to OpsVault. Try again when you're there.") from None
            if not q.get("code"):
                raise VaultError(f"OpsVault's sign-in said no: {str(q.get('error_description') or q.get('error') or 'no reason')[:200]}")
            try:
                d = await asyncio.to_thread(_http, "POST", cfg["issuer"] + "/protocol/openid-connect/token", "",
                                            {"grant_type": "authorization_code", "client_id": _client(), "code": q["code"], "code_verifier": verifier, "redirect_uri": back})
            except Answer as e:
                raise VaultError(f"The sign-in couldn't be finished ({e.body.get('error_description') or e.status}).") from None
            if _claims(d.get("id_token") or "").get("nonce") != nonce:
                raise VaultError("The sign-in answer wasn't for this request. Try again.")
            self._take(cfg, d)
        finally:
            await asyncio.to_thread(srv.shutdown)
            srv.server_close()
            work.cancel()

    def _take(self, cfg: dict, d: dict) -> None:
        c = _claims(d["access_token"])
        self._access, self._until, self._mfa = d["access_token"], time.time() + int(d.get("expires_in") or 60) - 20, float(c.get("auth_time") or 0)
        self._keep(cfg | {"refresh": d.get("refresh_token") or cfg.get("refresh", ""), "name": str(c.get("name") or c.get("preferred_username") or "")[:80]})

    async def _token(self) -> str:
        c = self._cfg()
        if not c.get("refresh"):
            raise VaultError("OpsVault isn't connected. Connect it on the Vault page.")
        if no := company.refuses("opsvault", c["url"]):
            raise VaultError(no)
        if not self._access or time.time() > self._until:
            try:
                self._take(c, await asyncio.to_thread(_http, "POST", c["issuer"] + "/protocol/openid-connect/token", "",
                                                      {"grant_type": "refresh_token", "client_id": _client(), "refresh_token": c["refresh"]}))
            except Answer as e:
                if e.status not in (400, 401):
                    raise VaultError(f"OpsVault's sign-in answered with an error ({e.status}).") from None
                await self.sign_in()  # the session there is over
        return self._access

    async def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        for turn in (0, 1):
            token = await self._token()
            try:
                return await asyncio.to_thread(_http, method, self._cfg()["url"] + "/api/v1/vault/" + path, token, None, body)
            except Answer as e:
                what = e.body.get("error")
                if e.status == 401 and not turn:
                    if what == "step_up_required":
                        await self.sign_in(again=True)
                    else:
                        self._access = ""
                    continue
                if what == "reason_required":
                    raise VaultError("That one is critical in OpsVault: it needs a reason, in a few words.") from None
                raise VaultError({401: "OpsVault doesn't accept the sign-in.", 403: "You may see that in OpsVault, but not open it.", 404: "OpsVault doesn't have that, or you may not see it.",
                                  429: "OpsVault says: too many at once. Wait a minute."}.get(e.status, f"OpsVault answered with an error ({e.status}).")) from None
        raise VaultError("OpsVault doesn't accept the sign-in.")

    # ---------------------------------------------------------------- items
    async def rows(self, force: bool = False) -> list[dict]:
        if force or not self._rows or time.time() - self._at > FRESH:
            folders = {f["id"]: f for f in await self._call("GET", "folders/")}
            name = lambda f: "/".join(str(folders[x]["name"]) for x in folders[f]["path"] if x in folders) if f in folders else ""  # noqa: E731
            out, page = [], 1
            while len(out) < MOST:
                d = await self._call("GET", f"items/?page={page}&page_size=100")
                out += [{"id": i["id"], "name": str(i["name"]), "folder": name(i["folder_id"]), "kind": i["kind"], "critical": bool(i.get("critical")),
                         "username": i.get("username") or "", "url": i.get("url") or "", "tags": i.get("tags") or []} for i in d["results"]]
                if not d.get("next"):
                    break
                page += 1
            self._rows, self._at = sorted(out, key=lambda i: i["name"].lower()), time.time()
        if not self.vault.unlocked:
            self._forget()
            raise VaultError("The vault is locked.")
        return self._rows

    async def item(self, iid: str) -> dict:
        if not re.fullmatch(r"[0-9a-f-]{36}", str(iid)):
            raise VaultError("That isn't an item.")
        return await self._call("GET", f"items/{iid}/")

    async def find(self, query: str = "") -> list[dict]:
        """For the brains, like Vault.find."""
        if not self.on or self.public()["use"] == "never":
            return []
        words = [w for w in query.lower().split() if w != "opsvault"]
        use = self.public()["use"]
        return [{"item": "OpsVault/" + (i["folder"] + "/" if i["folder"] else "") + i["name"], "kind": i["kind"], "use": "ask" if i["critical"] else use,
                 "fields": {k: i[k] for k in ("username", "url") if i[k]}} for i in await self.rows()
                if all(w in f"{i['name']} {i['folder']} {i['username']} {i['url']} {' '.join(i['tags'])}".lower() for w in words)]

    async def named(self, ref: str) -> tuple[dict, str]:
        """"OpsVault/Folder/Item[/field]": (the row, the field or "")."""
        if self.public()["use"] == "never":
            raise VaultError("Alfred may not use OpsVault's items. The person can change that on the Vault page.")
        want = str(ref)[len(PREFIX):].strip("/").lower()
        for full in (True, False):
            hits = []
            for i in await self.rows():
                p = (f"{i['folder']}/{i['name']}" if i["folder"] and full else i["name"]).lower()
                if want == p or (want.startswith(p + "/") and re.fullmatch(r"[a-z0-9_]{1,64}", want[len(p) + 1:])):
                    hits.append((i, want[len(p) + 1:], len(p)))
            hits = [h for h in hits if h[2] == max(x[2] for x in hits)]
            if len(hits) == 1:
                return hits[0][0], hits[0][1]
            if hits:
                raise VaultError(f"More than one item is called \"{ref}\". Write it with its folder.")
        raise VaultError(f"There's no item \"{ref}\" in OpsVault that this person can see. vault_find lists them.")

    async def value(self, iid: str, field: str, why: str, by: str = "you", reason: str = "") -> str:
        it = await self.item(iid)
        f = next((x for x in it["fields"] if (x["name"] == field if field else x["is_secret"])), None)
        if not f:
            raise VaultError(f"{it['name']} has no field called {field}." if field else f"{it['name']} has nothing secret in it.")
        if not f["is_secret"]:
            return str(f.get("value") or "")
        if it.get("critical") and by == "you" and not reason:
            raise VaultError("That one is critical in OpsVault: say why you need it first.")
        d = await self._call("POST", f"items/{iid}/reveal/", {"field_id": f["id"], "reason": (reason or why)[:500], "auto": False})
        self.vault._need()
        self.vault._log(why[:120], {"name": "OpsVault/" + str(it["name"])}, f["name"], by)
        self.vault._write()
        return str(d["value"])

    async def use(self, ref: str, why: str) -> str:
        row, field = await self.named(ref)
        return await self.value(row["id"], field, f"Alfred: {why}", by="Alfred")


def is_ref(ref: str) -> bool:
    return str(ref or "").strip().lower().startswith(PREFIX)
