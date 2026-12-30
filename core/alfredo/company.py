"""What a company decides for its people's Alfreds: one JSON file an administrator puts on each computer.

  Linux    /etc/alfred/company.json
  macOS    /Library/Application Support/Alfred/company.json
  Windows  %ProgramData%\\Alfred\\company.json

Only an administrator can write there, so a person can't loosen it from Alfred. It's read again when it changes. A file
that can't be understood closes the features it could be about, rather than quietly allowing them. No file: no limits.
`docs/COMPANY.md` explains every key; `python -m alfredo.company` checks a file and the addresses in it.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

FEATURES = {"vault": "The vault", "opsvault": "OpsVault", "jira": "Jira", "mattermost": "Mattermost", "skills": "Making skills", "scout": "Looking for ideas on the internet"}
SERVICES = ("opsvault", "jira", "mattermost")
ASKS = ("vault", "opsvault", "jira", "mattermost")
KEYS = {"name", "off", "ask", "ca_file", "vault_lock_minutes", *SERVICES}
LOCKS = (15, 60, 240, 720)


def place() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "Alfred" / "company.json"
    if sys.platform == "darwin":
        return Path("/Library/Application Support/Alfred/company.json")
    return Path("/etc/alfred/company.json")


def site(url) -> str:
    """An address as we compare it: https, host, port, path."""
    try:
        u = urllib.parse.urlsplit(str(url or "").strip().rstrip("/"))
        port = f":{u.port}" if u.port and u.port != 443 else ""
    except ValueError:
        return ""
    local = u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost")
    return f"{u.scheme}://{u.hostname}{port}{u.path}" if u.hostname and (u.scheme == "https" or local) and not (u.username or u.password or u.query or u.fragment) else ""


def read(raw: bytes) -> dict:
    """The file's meaning; ValueError says what's wrong. A misspelt word must not pass for a rule."""
    d = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(d, dict):
        raise ValueError("it has to be one { ... } object")
    if odd := set(d) - KEYS:
        raise ValueError(f"unknown: {', '.join(sorted(odd))}")
    out = {"name": " ".join(str(d.get("name") or "Your company").split())[:80]}
    for key, known in (("off", tuple(FEATURES)), ("ask", ASKS)):
        v = d.get(key, [])
        if not isinstance(v, list) or any(x not in known for x in v):
            raise ValueError(f"\"{key}\" is a list of: {', '.join(known)}")
        out[key] = v
    for s in SERVICES:
        v = d.get(s, {})
        extra = {"client_id"} if s == "opsvault" else set()
        if not isinstance(v, dict) or set(v) - {"url", "only"} - extra or not isinstance(v.get("only", False), bool):
            raise ValueError(f"\"{s}\" takes \"url\" and \"only\" (true or false)" + (" and \"client_id\"" if extra else ""))
        if v and not site(v.get("url")):
            raise ValueError(f"\"{s}\" needs an https address in \"url\"")
        if "client_id" in v and not re.fullmatch(r"[\w.-]{1,100}", str(v["client_id"])):
            raise ValueError("\"client_id\" isn't one")
        out[s] = v | {"url": site(v["url"])} if v else {}
    lock = d.get("vault_lock_minutes", 0)
    if lock and lock not in LOCKS:
        raise ValueError(f"\"vault_lock_minutes\" is one of {', '.join(map(str, LOCKS))}")
    out["lock"] = lock or 0
    ca = str(d.get("ca_file") or "")
    if ca and not Path(ca).is_absolute():
        raise ValueError("\"ca_file\" has to be a full path")
    out["ca_file"] = ca
    return out


class Company:
    def __init__(self, path: Path | None = None):
        self.path = path
        self._stamp: object = None
        self._d: dict = {}
        self.problem = ""

    def _now(self) -> dict:
        path = self.path or place()
        try:
            st = path.stat()
            stamp: object = (str(path), st.st_mtime_ns, st.st_size, st.st_ino)
        except (FileNotFoundError, NotADirectoryError):
            stamp = None
        except OSError as e:
            stamp = ("closed", str(e))
        if stamp != self._stamp or (stamp is None and self._d):
            self._stamp, self._d, self.problem = stamp, {}, ""
            if stamp is not None:
                try:
                    self._d = read(path.read_bytes())
                except (OSError, ValueError) as e:
                    self.problem = f"Alfred can't read your company's settings, so this stays closed. Ask your administrator to check {path} ({str(e)[:160]})."
                    print(f"[alfred company] {self.problem}", flush=True)
        return self._d

    @property
    def name(self) -> str:
        return self._now().get("name", "")

    @property
    def ca_file(self) -> str:
        return self._now().get("ca_file", "")

    @property
    def lock(self) -> int:
        """The longest the vault may stay open unused; 0 for no limit."""
        return self._now().get("lock", 0)

    def why_off(self, feature: str) -> str:
        """"" when it may be used, else the words for the person."""
        d = self._now()
        if self.problem:
            return self.problem
        if feature in d.get("off", []) or (feature == "opsvault" and "vault" in d.get("off", [])):
            return f"{FEATURES[feature]} is turned off by {d['name']}."
        return ""

    def asks(self, feature: str) -> bool:
        """Must the person see it first, whatever their own access setting says?"""
        return feature in self._now().get("ask", []) or bool(self.problem)

    def service(self, feature: str) -> dict:
        return self._now().get(feature) or {}

    def refuses(self, feature: str, url: str) -> str:
        if why := self.why_off(feature):
            return why
        s = self.service(feature)
        if s.get("only") and site(url) != s["url"]:
            return f"{self.name} allows only {s['url']} here."
        return ""

    def public(self) -> dict:
        d = self._now()
        return {"name": d.get("name", ""), "problem": self.problem, "off": [f for f in FEATURES if self.why_off(f)]}


company = Company()


def main() -> int:
    """For an administrator: is the file right, and do its addresses answer with a certificate we trust?"""
    import urllib.error
    import urllib.request

    from . import net
    path = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else place()
    if not path.exists():
        print(f"There is no {path}. Alfred has no limits here.")
        return 0
    company.path = path
    company.public()
    if company.problem:
        print(company.problem)
        return 1
    print(f"{path} is right: {company.name}. Off: {', '.join(company._d['off']) or 'nothing'}. Always asks: {', '.join(company._d['ask']) or 'nothing'}.")
    bad = 0
    for s in SERVICES:
        url = company.service(s).get("url")
        if not url:
            continue
        try:
            net.open(urllib.request.Request(url, headers={"User-Agent": "Alfred"}), timeout=15).close()
            print(f"{url} answers.")
        except urllib.error.HTTPError as e:
            print(f"{url} answers ({e.code}).")
        except Exception as e:  # noqa: BLE001  whatever it is, the administrator wants to read it
            bad += 1
            print(f"{url} does not answer: {net.why(e)}")
    return 1 if bad else 0


if __name__ == "__main__":
    from alfredo import company as _one  # the module net.py knows, not this second copy
    sys.exit(_one.main())
