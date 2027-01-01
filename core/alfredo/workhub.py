"""Work Channels: GitHub / GitLab PR & CI Triage + IMAP Email Triage & Drafts (HOME/workhub.json, 0600).

1. GitHub / GitLab (`GitHub` + `GitLab` REST APIs via `net.open`, no redirects, optional `gh`/`glab` CLI fallback):
   - Lists PRs / MRs waiting on your review, your own open PRs / MRs with CI status, and failing pipelines.
   - Tokens live in `HOME/workhub.json` (0600) and are NEVER echoed to screens or brains.
   - Contributes one crisp line to the morning briefing (`git_brief()`).

2. Email Triage & Drafts (`imaplib.IMAP4_SSL` with `net.context()`, stdlib only):
   - Read-only inbox triage (unread + recent messages, heuristic newsletter/automated vs direct/urgent tagging).
   - Replies are appended strictly to the IMAP Drafts folder (`save_draft`) — Alfred NEVER auto-sends an email.
   - Every email/PR body is external text (`from_others=True`), keeping Alfred's prompt-injection boundary intact.
"""
from __future__ import annotations

import asyncio
import email
import email.header
import email.message
import email.utils
import html
import imaplib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import net
from .atlas import line, text

GIT_PROVIDERS = ("github", "gitlab")
MAIL_PRESETS = {
    "gmail": ("imap.gmail.com", 993, "[Gmail]/Drafts"),
    "fastmail": ("imap.fastmail.com", 993, "Drafts"),
    "icloud": ("imap.mail.me.com", 993, "Drafts"),
    "outlook": ("outlook.office365.com", 993, "Drafts"),
    "custom": ("", 993, "Drafts"),
}
BULK_RE = re.compile(r"no-?reply|notifications@|newsletter|digest|marketing|automated|mailer-daemon|donotreply", re.I)


class WorkHubError(ValueError):
    """Safe user-facing message; never holds tokens or passwords."""


def _decode_hdr(val: str | None) -> str:
    if not val:
        return ""
    parts = []
    for chunk, enc in email.header.decode_header(val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", "replace"))
        else:
            parts.append(str(chunk))
    return line("".join(parts), 300)


def _extract_email_body(msg: email.message.Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            ctype = (part.get_content_type() or "").lower()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, "replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, "replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)
    if plain_parts:
        return text("\n".join(plain_parts), 16000)
    if html_parts:
        raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", "\n".join(html_parts))
        raw = re.sub(r"(?i)<(br|p|div|li|tr)\b[^>]*>", "\n", raw)
        raw = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        return text("\n".join(ln.strip() for ln in raw.splitlines() if ln.strip()), 16000)
    return ""


def _http_json(url: str, headers: dict[str, str], timeout: float = 12.0) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Alfred-WorkHub/1.0", **headers})
    try:
        with net.open(req, timeout=timeout) as r:
            return json.loads(r.read(2 * 1024 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise WorkHubError("Authentication failed — check your token and scopes.") from None
        raise WorkHubError(f"Server returned HTTP {e.code}.") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise WorkHubError(f"Couldn't reach server: {line(str(e), 140)}") from None


def _gh_cli_token() -> str:
    if not shutil.which("gh"):
        return ""
    try:
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=4)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


class WorkHub:
    """GitHub/GitLab PR & CI Triage + IMAP Email Triage & Drafts."""

    def __init__(self, home: Path, broadcast, audit=None):
        self.file = home / "workhub.json"
        self.broadcast = broadcast
        self.audit = audit or (lambda *a, **k: None)
        self.d = self._load()
        self.git_cache: dict[str, Any] = {"at": 0.0, "user": "", "review_prs": [], "my_prs": [], "failing_ci": [], "error": ""}
        self.mail_cache: dict[str, Any] = {"at": 0.0, "unread": 0, "messages": [], "drafts_folder": "Drafts", "error": ""}

    def _load(self) -> dict[str, Any]:
        default: dict[str, Any] = {
            "git": {"enabled": False, "provider": "github", "url": "https://api.github.com", "token": "", "username": "", "repos": []},
            "mail": {"enabled": False, "preset": "gmail", "host": "imap.gmail.com", "port": 993, "username": "", "password": "", "folder": "INBOX", "drafts_folder": "[Gmail]/Drafts"},
        }
        try:
            raw = json.loads(self.file.read_text())
            if isinstance(raw, dict):
                for k in ("git", "mail"):
                    if isinstance(raw.get(k), dict):
                        default[k] = {**default[k], **raw[k]}
        except (OSError, ValueError):
            pass
        return default

    def _save(self) -> None:
        self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(self.d, f, ensure_ascii=False)
        tmp.replace(self.file)

    async def _changed(self) -> None:
        await self.broadcast({"type": "workhub"})

    # ---- Configuration ----

    def configure_git(self, body: dict[str, Any]) -> dict[str, Any]:
        g = self.d["git"]
        if "enabled" in body:
            g["enabled"] = bool(body["enabled"])
        if "provider" in body:
            prov = str(body["provider"] or "github").strip().lower()
            if prov not in GIT_PROVIDERS:
                raise WorkHubError("Provider must be github or gitlab.")
            g["provider"] = prov
        if "url" in body and body["url"] is not None:
            u = str(body["url"]).strip().rstrip("/")
            if u and not u.startswith(("https://", "http://")):
                raise WorkHubError("Give an https:// API URL.")
            g["url"] = u or ("https://api.github.com" if g["provider"] == "github" else "https://gitlab.com/api/v4")
        if "username" in body and body["username"] is not None:
            g["username"] = line(body["username"], 80)
        if "repos" in body and body["repos"] is not None:
            raw = body["repos"].splitlines() if isinstance(body["repos"], str) else body["repos"]
            g["repos"] = [line(r, 120) for r in raw if line(r, 120)][:30]
        if "token" in body and body["token"] is not None:
            tok = str(body["token"]).strip()
            if tok or body.get("clear_token"):
                g["token"] = tok
        self._save()
        self.audit("workhub_git_config", f"provider={g['provider']} enabled={g['enabled']}", "normal", "ok")
        return self.public_config()

    def configure_mail(self, body: dict[str, Any]) -> dict[str, Any]:
        m = self.d["mail"]
        if "enabled" in body:
            m["enabled"] = bool(body["enabled"])
        if "preset" in body and str(body["preset"]) in MAIL_PRESETS:
            m["preset"] = str(body["preset"])
            if m["preset"] != "custom":
                h, p, df = MAIL_PRESETS[m["preset"]]
                m["host"], m["port"], m["drafts_folder"] = h, p, df
        if "host" in body and body["host"] is not None:
            m["host"] = line(body["host"], 160)
        if "port" in body and body["port"] is not None:
            try:
                p = int(body["port"])
            except (TypeError, ValueError):
                raise WorkHubError("IMAP port must be a number.") from None
            if not 1 <= p <= 65535:
                raise WorkHubError("IMAP port must be between 1 and 65535.")
            m["port"] = p
        if "username" in body and body["username"] is not None:
            m["username"] = line(body["username"], 160)
        if "folder" in body and body["folder"] is not None:
            m["folder"] = line(body["folder"], 80) or "INBOX"
        if "drafts_folder" in body and body["drafts_folder"] is not None:
            m["drafts_folder"] = line(body["drafts_folder"], 80) or "Drafts"
        if "password" in body and body["password"] is not None:
            pw = str(body["password"]).strip()
            if pw or body.get("clear_password"):
                m["password"] = pw
        self._save()
        self.audit("workhub_mail_config", f"host={m['host']} enabled={m['enabled']}", "normal", "ok")
        return self.public_config()

    def public_config(self) -> dict[str, Any]:
        g, m = self.d["git"], self.d["mail"]
        return {
            "git": {
                "enabled": bool(g["enabled"]), "provider": g["provider"], "url": g["url"],
                "username": g["username"], "repos": g["repos"],
                "has_token": bool(g["token"]), "gh_cli": bool(shutil.which("gh")),
            },
            "mail": {
                "enabled": bool(m["enabled"]), "preset": m["preset"], "host": m["host"], "port": m["port"],
                "username": m["username"], "folder": m["folder"], "drafts_folder": m["drafts_folder"],
                "has_password": bool(m["password"]),
            },
        }

    # ---- GitHub / GitLab Sync ----

    def _sync_github(self, base: str, token: str, username: str, repos: list[str]) -> dict[str, Any]:
        hdrs = {"Authorization": f"Bearer {token}", "X-GitHub-Api-Version": "2022-11-28"}
        me = username
        if not me:
            u = _http_json(f"{base}/user", hdrs)
            me = str(u.get("login") or "")
        if not me:
            raise WorkHubError("Couldn't determine GitHub username.")

        def parse_pr(it: dict) -> dict:
            repo_url = str(it.get("repository_url") or "")
            repo = "/".join(repo_url.rstrip("/").split("/")[-2:]) if "/" in repo_url else ""
            return {
                "id": f"{repo}#{it.get('number')}", "number": it.get("number"), "repo": repo,
                "title": line(it.get("title"), 200), "author": line((it.get("user") or {}).get("login"), 60),
                "url": str(it.get("html_url") or ""), "draft": bool(it.get("draft")),
                "updated": str(it.get("updated_at") or ""), "ci": "", "provider": "github",
            }

        q_rev = urllib.parse.quote(f"is:pr is:open review-requested:{me}")
        q_my = urllib.parse.quote(f"is:pr is:open author:{me}")
        rev_data = _http_json(f"{base}/search/issues?q={q_rev}&sort=updated&per_page=15", hdrs)
        my_data = _http_json(f"{base}/search/issues?q={q_my}&sort=updated&per_page=15", hdrs)
        review_prs = [parse_pr(i) for i in (rev_data.get("items") or [])]
        my_prs = [parse_pr(i) for i in (my_data.get("items") or [])]

        failing_ci: list[dict] = []
        watch_repos = list(dict.fromkeys([*repos, *(p["repo"] for p in my_prs if p["repo"])]))[:8]
        for repo in watch_repos:
            try:
                runs = _http_json(f"{base}/repos/{repo}/actions/runs?status=failure&per_page=3", hdrs)
                for r in (runs.get("workflow_runs") or [])[:3]:
                    failing_ci.append({
                        "id": str(r.get("id") or ""), "repo": repo,
                        "name": line(r.get("name") or r.get("display_title"), 160),
                        "branch": line(r.get("head_branch"), 80),
                        "url": str(r.get("html_url") or ""), "at": str(r.get("updated_at") or ""),
                        "provider": "github",
                    })
            except WorkHubError:
                continue
        return {"at": time.time(), "user": me, "review_prs": review_prs, "my_prs": my_prs, "failing_ci": failing_ci[:15], "error": ""}

    def _sync_gitlab(self, base: str, token: str, username: str, repos: list[str]) -> dict[str, Any]:
        hdrs = {"PRIVATE-TOKEN": token}
        me = username
        if not me:
            u = _http_json(f"{base}/user", hdrs)
            me = str(u.get("username") or "")
        if not me:
            raise WorkHubError("Couldn't determine GitLab username.")

        def parse_mr(it: dict) -> dict:
            ref = str((it.get("references") or {}).get("full") or f"!{it.get('iid')}")
            return {
                "id": ref, "number": it.get("iid"), "repo": ref.split("!")[0] if "!" in ref else "",
                "title": line(it.get("title"), 200), "author": line((it.get("author") or {}).get("username"), 60),
                "url": str(it.get("web_url") or ""), "draft": bool(it.get("draft") or it.get("work_in_progress")),
                "updated": str(it.get("updated_at") or ""), "ci": str((it.get("head_pipeline") or {}).get("status") or ""),
                "provider": "gitlab",
            }

        rev = _http_json(f"{base}/merge_requests?state=opened&scope=all&reviewer_username={urllib.parse.quote(me)}&per_page=15", hdrs)
        my = _http_json(f"{base}/merge_requests?state=opened&scope=created_by_me&per_page=15", hdrs)
        review_prs = [parse_mr(i) for i in (rev if isinstance(rev, list) else [])]
        my_prs = [parse_mr(i) for i in (my if isinstance(my, list) else [])]

        failing_ci: list[dict] = []
        for proj in repos[:8]:
            try:
                enc = urllib.parse.quote(proj, safe="")
                pipes = _http_json(f"{base}/projects/{enc}/pipelines?status=failed&per_page=3", hdrs)
                for p in (pipes if isinstance(pipes, list) else [])[:3]:
                    failing_ci.append({
                        "id": str(p.get("id") or ""), "repo": proj,
                        "name": f"Pipeline #{p.get('id')}", "branch": line(p.get("ref"), 80),
                        "url": str(p.get("web_url") or ""), "at": str(p.get("updated_at") or ""),
                        "provider": "gitlab",
                    })
            except WorkHubError:
                continue
        return {"at": time.time(), "user": me, "review_prs": review_prs, "my_prs": my_prs, "failing_ci": failing_ci[:15], "error": ""}

    async def refresh_git(self, force: bool = False) -> dict[str, Any]:
        g = self.d["git"]
        if not g["enabled"]:
            return self.git_cache
        if not force and time.time() - self.git_cache.get("at", 0) < 120:
            return self.git_cache
        tok = g["token"] or (_gh_cli_token() if g["provider"] == "github" else "")
        if not tok:
            self.git_cache["error"] = "Add a personal access token (or sign in with `gh auth login`)."
            return self.git_cache
        try:
            if g["provider"] == "gitlab":
                base = g["url"] or "https://gitlab.com/api/v4"
                self.git_cache = await asyncio.to_thread(self._sync_gitlab, base, tok, g["username"], g["repos"])
            else:
                base = g["url"] or "https://api.github.com"
                self.git_cache = await asyncio.to_thread(self._sync_github, base, tok, g["username"], g["repos"])
        except WorkHubError as e:
            self.git_cache["error"] = str(e)
        await self._changed()
        return self.git_cache

    # ---- IMAP Mail Triage & Drafts Only ----

    def _imap_connect(self) -> imaplib.IMAP4_SSL:
        m = self.d["mail"]
        if not m["host"] or not m["username"] or not m["password"]:
            raise WorkHubError("Configure your IMAP host, email address, and app password first.")
        try:
            box = imaplib.IMAP4_SSL(m["host"], int(m["port"] or 993), ssl_context=net.context(), timeout=12)
            box.login(m["username"], m["password"])
            return box
        except imaplib.IMAP4.error:
            raise WorkHubError("IMAP sign-in failed — check your email address and App Password.") from None
        except OSError as e:
            raise WorkHubError(f"Couldn't connect to IMAP server: {line(str(e), 140)}") from None

    def _sync_mail_sync(self, limit: int = 20) -> dict[str, Any]:
        m = self.d["mail"]
        box = self._imap_connect()
        try:
            folder = m.get("folder") or "INBOX"
            typ, _ = box.select(f'"{folder}"', readonly=True)
            if typ != "OK":
                raise WorkHubError(f"Couldn't open IMAP folder {folder}.")
            _, unseen_data = box.uid("search", None, "UNSEEN")
            unseen_uids = set((unseen_data[0] or b"").decode("ascii", "ignore").split())
            _, all_data = box.uid("search", None, "ALL")
            all_uids = (all_data[0] or b"").decode("ascii", "ignore").split()
            recent_uids = list(reversed(all_uids[-limit:]))

            messages = []
            for uid in recent_uids:
                typ, fetched = box.uid("fetch", uid, "(BODY.PEEK[])")
                if typ != "OK" or not fetched or not isinstance(fetched[0], tuple):
                    continue
                msg = email.message_from_bytes(fetched[0][1])
                frm = _decode_hdr(msg.get("From"))
                subj = _decode_hdr(msg.get("Subject")) or "(no subject)"
                mid = line(msg.get("Message-ID") or uid, 200)
                date_str = msg.get("Date") or ""
                try:
                    ts = email.utils.parsedate_to_datetime(date_str).timestamp()
                except Exception:
                    ts = time.time()
                body = _extract_email_body(msg)
                is_bulk = bool(msg.get("List-Unsubscribe") or BULK_RE.search(frm))
                unread = uid in unseen_uids
                messages.append({
                    "uid": uid, "message_id": mid, "from": frm, "subject": subj,
                    "snippet": line(body, 220), "body": body[:12000],
                    "at": ts, "unread": unread, "bulk": is_bulk,
                    "needs_reply": unread and not is_bulk,
                })
            return {"at": time.time(), "unread": len(unseen_uids), "messages": messages, "drafts_folder": m.get("drafts_folder") or "Drafts", "error": ""}
        finally:
            try:
                box.logout()
            except Exception:
                pass

    async def refresh_mail(self, force: bool = False, limit: int = 20) -> dict[str, Any]:
        if not self.d["mail"]["enabled"]:
            return self.mail_cache
        if not force and time.time() - self.mail_cache.get("at", 0) < 120:
            return self.mail_cache
        try:
            self.mail_cache = await asyncio.to_thread(self._sync_mail_sync, limit)
        except WorkHubError as e:
            self.mail_cache["error"] = str(e)
        await self._changed()
        return self.mail_cache

    def _save_draft_sync(self, to: str, subject: str, body: str, reply_to_id: str = "") -> str:
        m = self.d["mail"]
        if not to or "@" not in to:
            raise WorkHubError("Give a valid recipient email address.")
        if not subject.strip() and not body.strip():
            raise WorkHubError("Give a subject or message body for the draft.")
        msg = email.message.EmailMessage()
        msg["From"] = m["username"]
        msg["To"] = line(to, 200)
        msg["Subject"] = line(subject, 240)
        msg["Date"] = email.utils.formatdate(localtime=True)
        if reply_to_id:
            msg["In-Reply-To"] = line(reply_to_id, 200)
            msg["References"] = line(reply_to_id, 200)
        msg.set_content(text(body, 20000))

        box = self._imap_connect()
        try:
            candidates = list(dict.fromkeys([m.get("drafts_folder") or "Drafts", "[Gmail]/Drafts", "Drafts", "INBOX.Drafts"]))
            for folder in candidates:
                typ, _ = box.append(f'"{folder}"', r"(\Draft \Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
                if typ == "OK":
                    return folder
            raise WorkHubError(f"Couldn't append draft to IMAP Drafts folder ({candidates[0]}). Set your Drafts folder name in settings.")
        finally:
            try:
                box.logout()
            except Exception:
                pass

    async def save_draft(self, to: str, subject: str, body: str, reply_to_id: str = "") -> dict[str, Any]:
        """Strictly saves to IMAP Drafts folder — NEVER sends email directly."""
        if not self.d["mail"]["enabled"]:
            raise WorkHubError("Email integration isn't enabled yet.")
        folder = await asyncio.to_thread(self._save_draft_sync, to, subject, body, reply_to_id)
        self.audit("mail_draft", f"to={line(to, 80)} subject={line(subject, 80)} folder={folder}", "normal", "ok")
        return {"ok": True, "folder": folder, "note": f"Saved draft in {folder} (not sent — review and send in your mail app)."}

    # ---- Background loop, briefings & views ----

    async def loop(self) -> None:
        await asyncio.sleep(25)
        while True:
            try:
                if self.d["git"]["enabled"]:
                    await self.refresh_git(force=False)
                if self.d["mail"]["enabled"]:
                    await self.refresh_mail(force=False)
            except Exception as e:  # noqa: BLE001
                print(f"[alfred workhub] {e!r}", flush=True)
            await asyncio.sleep(300)

    def brief(self) -> str:
        parts = []
        if self.d["git"]["enabled"] and self.git_cache.get("at"):
            rev = len(self.git_cache.get("review_prs") or [])
            fail = len(self.git_cache.get("failing_ci") or [])
            bits = [x for x in (f"{rev} PR{'s' if rev != 1 else ''} waiting on your review" if rev else "",
                                f"{fail} failing CI run{'s' if fail != 1 else ''}" if fail else "") if x]
            if bits:
                parts.append("Git: " + ", ".join(bits) + ".")
        if self.d["mail"]["enabled"] and self.mail_cache.get("at"):
            unread = int(self.mail_cache.get("unread") or 0)
            direct = sum(1 for x in (self.mail_cache.get("messages") or []) if x.get("needs_reply"))
            if unread:
                parts.append(f"Mail: {unread} unread" + (f" ({direct} direct)" if direct else "") + ".")
        return " ".join(parts)

    def view(self) -> dict[str, Any]:
        return {
            "config": self.public_config(),
            "git": self.git_cache,
            "mail": {
                **self.mail_cache,
                "messages": [{k: v for k, v in m.items() if k != "body"} for m in (self.mail_cache.get("messages") or [])],
            },
        }
