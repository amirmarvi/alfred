"""How much of each account's plan is used: the same numbers as Claude Code's /usage (Codex: its own limits).

For every account with a full sign-in (this computer's login and "login" accounts) Alfred reads the
sign-in from where Claude Code keeps it (macOS keychain, or .credentials.json in the config folder)
and asks https://api.anthropic.com/api/oauth/usage. Sign-ins expire after a few hours; Alfred renews
only its own accounts' sign-ins, and never the one the engine is running on right now (the engine
renews that itself, and two renewals at once would cancel each other out). Setup-token accounts
can't read usage at all.

report(name) -> {"name", "ok": bool, "why": str, "meters": [{"key", "label", "pct", "resets_at"}],
                 "extra": {...} | None, "at": unix}
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .accounts import DEFAULT, Accounts

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
TOKEN_URL = "https://platform.claude.com/v1/oauth/token"
CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"  # Claude Code's own OAuth client
BETA = "oauth-2025-04-20"
FRESH_FOR = 120  # seconds a report is reused
METERS = [("five_hour", "5-hour session"), ("seven_day", "Weekly, all models"),
          ("seven_day_sonnet", "Weekly, Sonnet"), ("seven_day_opus", "Weekly, Opus")]
MAC = sys.platform == "darwin"
DEFAULT_SERVICE = "Claude Code-credentials"


# ---- where Claude Code keeps a sign-in ----
def keychain_services() -> set[str]:
    """Names of the generic-password items in the login keychain (names only, no secrets)."""
    if not MAC:
        return set()
    try:
        out = subprocess.run(["security", "dump-keychain"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line.split('="', 1)[1].rstrip('"') for line in out.splitlines() if '"svce"<blob>="' in line}


def _keychain_read(service: str) -> tuple[str, dict] | None:
    try:
        attrs = subprocess.run(["security", "find-generic-password", "-s", service], capture_output=True, text=True, timeout=15).stdout
        secret = subprocess.run(["security", "find-generic-password", "-s", service, "-w"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if secret.returncode != 0:
        return None
    acct = next((l.split('="', 1)[1].rstrip('"') for l in attrs.splitlines() if '"acct"<blob>="' in l), "")
    try:
        return acct, json.loads(secret.stdout.strip())
    except ValueError:
        return None


def _keychain_write(service: str, acct: str, data: dict) -> bool:
    # Through `security -i` on stdin, hex-encoded, so the secret is never on a command line.
    blob = json.dumps(data, separators=(",", ":")).encode().hex()
    line = f'add-generic-password -U -a "{acct}" -s "{service}" -X {blob}\n'
    try:
        r = subprocess.run(["security", "-i"], input=line, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and "error" not in (r.stderr + r.stdout).lower()


class Store:
    """One account's stored sign-in: read it, and write back a renewed one."""

    def __init__(self, entry: dict):
        self.entry = entry
        kind = entry["kind"]
        folder = Path(entry["dir"]) if kind == "login" else Path.home() / ".claude"
        self.file = folder / ".credentials.json"
        self.service = (entry.get("keychain") if kind == "login" else DEFAULT_SERVICE) if MAC else None
        self._acct = ""

    def read(self) -> dict | None:
        if self.service:
            got = _keychain_read(self.service)
            if got:
                self._acct, data = got
                return data
        try:
            return json.loads(self.file.read_text())
        except (OSError, ValueError):
            return None

    def write(self, data: dict) -> bool:
        if self.service and self._acct:
            return _keychain_write(self.service, self._acct, data)
        try:
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            tmp.chmod(0o600)
            tmp.replace(self.file)
            return True
        except OSError:
            return False


# ---- talking to Anthropic ----
def _http(url: str, token: str | None = None, body: dict | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json", "anthropic-beta": BETA, "User-Agent": "claude-code-alfred"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body else None, headers=headers,
                                 method="POST" if body else "GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return 0, {"error": {"message": str(e)}}


def _renew(store: Store, creds: dict) -> dict | None:
    oauth = creds["claudeAiOauth"]
    code, body = _http(TOKEN_URL, body={"grant_type": "refresh_token", "refresh_token": oauth["refreshToken"], "client_id": CLIENT_ID})
    if code != 200 or "access_token" not in body:
        return None
    oauth = {**oauth, "accessToken": body["access_token"],
             "refreshToken": body.get("refresh_token", oauth["refreshToken"]),
             "expiresAt": int((time.time() + int(body.get("expires_in", 3600))) * 1000)}
    new = {**creds, "claudeAiOauth": oauth}
    return new if store.write(new) else None


def shape(raw: dict) -> tuple[list[dict], dict | None]:
    meters = []
    for key, name in METERS:
        m = raw.get(key)
        if isinstance(m, dict) and m.get("utilization") is not None:
            meters.append({"key": key, "label": name, "pct": float(m.get("utilization_precise", m["utilization"])),
                           "resets_at": m.get("resets_at")})
    x = raw.get("extra_usage")
    extra = None
    if isinstance(x, dict) and x.get("is_enabled"):
        extra = {"pct": float(x.get("utilization") or 0), "used": x.get("used_credits"), "limit": x.get("monthly_limit"),
                 "currency": x.get("currency", "USD")}
    return meters, extra


def fetch(name: str, entry: dict, may_renew: bool) -> dict:
    out = {"name": name, "ok": False, "why": "", "meters": [], "extra": None, "at": int(time.time())}
    if entry["kind"] == "token":
        out["why"] = "This account was added with an older kind of sign-in that can't read usage. Sign in to it again to see its usage."
        return out
    store = Store(entry)
    creds = store.read()
    oauth = (creds or {}).get("claudeAiOauth") or {}
    if not oauth.get("accessToken"):
        out["why"] = "Couldn't read this account's sign-in on this computer."
        return out
    if oauth.get("expiresAt", 0) / 1000 < time.time() + 60:
        renewed = _renew(store, creds) if may_renew and oauth.get("refreshToken") else None
        if not renewed:
            out["why"] = ("Its sign-in needs renewing. It renews the next time Alfred uses this account."
                          if not may_renew else "Its sign-in expired. Remove it and add it again.")
            return out
        oauth = renewed["claudeAiOauth"]
    code, body = _http(USAGE_URL, token=oauth["accessToken"])
    if code != 200:
        msg = (body.get("error") or {}).get("message") if isinstance(body, dict) else ""
        out["why"] = f"Claude didn't share the usage ({code or 'no connection'}{': ' + msg if msg else ''})."
        return out
    out["meters"], out["extra"] = shape(body)
    out["ok"] = True
    return out


async def codex_report(name: str, env: dict, kind: str = "codex") -> dict:
    """A Codex account's 5-hour and weekly limits, asked of Codex itself (it renews its own sign-in)."""
    from .codex import probe, server_of
    server = server_of(kind)
    out = {"name": name, "ok": False, "why": "", "meters": [], "extra": None, "at": int(time.time())}
    try:
        got = await asyncio.wait_for(probe(env, server), 60)
    except Exception as e:
        out["why"] = f"{server.NAME} didn't share the usage ({str(e)[:120] or 'no answer'})."
        return out
    if not got["signed_in"]:
        out["why"] = ("GapCode isn't signed in on this computer any more. Sign in with `gapcode login`." if kind == "gapcode-default"
                      else "This Codex account isn't signed in any more. Remove it and add it again.")
        return out
    out.update(ok=True, meters=got["meters"], email=got["email"], plan=got["plan"])
    return out


def hub_report(name: str, key: str) -> dict:
    """The free brain's daily allowance, asked of the hub (blocking)."""
    from datetime import datetime, timezone
    from .api_engine import quota
    out = {"name": name, "ok": False, "why": "", "meters": [], "extra": None, "at": int(time.time())}
    if not key:
        out["why"] = "Paste your key to use the free brain."
        return out
    try:
        q = quota(key)
    except Exception as e:
        code = getattr(e, "code", None)
        out["why"] = ("The hub didn't accept your key. Copy it again from your page there." if code == 401
                      else f"The hub didn't answer ({code or str(e)[:80]}).")
        return out
    pct = 100.0 if q["limit"] <= 0 else min(100.0, 100.0 * q["used"] / q["limit"])
    resets = datetime.fromtimestamp(q["resets_at"], timezone.utc).isoformat() if q.get("resets_at") else None
    plan = f"{q['plan_label']} plan. " if q.get("plan_label") else ""
    out.update(ok=True, plan=q.get("plan_label", ""),
               meters=[{"key": "daily", "label": f"{plan}Today ({q['used']} of {q['limit']} requests)", "pct": pct, "resets_at": resets}])
    return out


class Usage:
    def __init__(self, accounts: Accounts):
        self.accounts = accounts
        self.cache: dict[str, dict] = {}
        self._busy: dict[str, asyncio.Lock] = {}
        self.in_use = lambda: set()  # accounts running somewhere besides the active one (team tasks), set by the server

    async def report(self, name: str, force: bool = False) -> dict:
        lock = self._busy.setdefault(name, asyncio.Lock())
        async with lock:
            hit = self.cache.get(name)
            if hit and not force and time.time() - hit["at"] < FRESH_FOR:
                return hit
            entry = self.accounts.get(name)
            if entry["kind"] == "hub":
                r = await asyncio.to_thread(hub_report, name, self.accounts.update_key())
            elif entry["kind"] in ("api", "apikey"):
                from .accounts import PROVIDERS
                who = PROVIDERS.get(entry.get("provider", ""), {}).get("label", "the service")
                r = {"ok": False, "at": time.time(), "why": f"Pay as you go with your own key: {who} bills you directly. "
                     "Alfred's own costs are under Activity and cost."}
            elif entry["kind"] in ("codex", "codex-default", "gapcode-default"):
                r = await codex_report(name, self.accounts.env(name), entry["kind"])
            elif entry["kind"] == "agy-default":
                from .antigravity import usage_report
                r = await usage_report(name)
            else:
                # Renew only Alfred's own sign-ins, and never the one the engine is using right now.
                may_renew = entry["kind"] == "login" and name != self.accounts.active() and name not in self.in_use()
                r = await asyncio.to_thread(fetch, name, entry, may_renew)
            if not r["ok"] and hit and hit.get("ok"):  # keep showing the last good numbers, marked old
                r = {**hit, "stale": True, "why": r["why"]}
            self.cache[name] = r
            return r

    async def all(self, force: bool = False) -> dict[str, dict]:
        names = self.accounts.names()
        got = await asyncio.gather(*(self.report(n, force) for n in names))
        return dict(zip(names, got))

    def forget(self, name: str) -> None:
        self.cache.pop(name, None)
