"""The accounts Alfred can run on (Claude or Codex), and which one it uses now.

Claude kinds:
  default  this computer's own Claude Code login (~/.claude)
  login    a full sign-in Alfred made with `claude auth login` into its own folder,
           ~/.config/alfredo/accounts/<id>/ (CLAUDE_CONFIG_DIR). Its `projects` folder is a link to
           ~/.claude/projects, so every account sees the same conversations and switching carries on.
  token    an older long-lived `claude setup-token` token. It runs Claude but can't read usage.
Codex kinds (codex.py runs them):
  codex-default  "codex": this computer's own Codex login (~/.codex), listed once Codex is signed in here
  codex    a ChatGPT sign-in Alfred made into its own folder ~/.config/alfredo/accounts/<id>/ (CODEX_HOME)

Add accounts from the app (menu: Account, Add an account; see login.py) or from a terminal:
    core/.venv/bin/python -m alfredo.accounts list | use <name> | remove <name>

~/.config/alfredo/accounts.json (0600). Tokens never leave it: the API gets names, emails and usage only.
  {"active": "work",
   "accounts": {"work": {"kind": "login", "dir": ".../accounts/work-1a2b", "keychain": "Claude Code-credentials-0f3e9a1c",
                         "email": "me@example.com", "plan": "max", "added": 1797790000},
                "old": {"kind": "token", "token": "sk-ant-oat01-...", "added": 1797700000}},
   "limits": {"work": {...last rate-limit event...}}}
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import sys
import time
from pathlib import Path

DEFAULT = "default"
CODEX_DEFAULT = "codex"  # this computer's own Codex login
RESERVED = {DEFAULT, CODEX_DEFAULT}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._@-]{0,39}$")
LIMIT_LABEL = {"five_hour": "5-hour", "seven_day": "weekly", "seven_day_opus": "weekly Opus",
               "seven_day_sonnet": "weekly Sonnet", "overage": "extra usage"}
SHARED_PROJECTS = Path.home() / ".claude" / "projects"


class Accounts:
    def __init__(self, home: Path):
        self.home = home
        self.file = home / "accounts.json"
        self.dirs = home / "accounts"

    # ---- storage ----
    def _load(self) -> dict:
        try:
            d = json.loads(self.file.read_text())
        except (OSError, ValueError):
            d = {}
        d.setdefault("active", DEFAULT)
        d.setdefault("accounts", {})
        d.setdefault("limits", {})
        for a in d["accounts"].values():
            a.setdefault("kind", "token" if "token" in a else "login")
        if d["active"] not in RESERVED and d["active"] not in d["accounts"]:
            d["active"] = DEFAULT
        return d

    def _save(self, d: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f, indent=1)
        os.chmod(tmp, 0o600)
        tmp.replace(self.file)

    # ---- reading ----
    def names(self) -> list[str]:
        own = [CODEX_DEFAULT] if codex_here() else []
        return [DEFAULT, *own, *sorted(self._load()["accounts"])]

    def active(self) -> str:
        return self._load()["active"]

    def get(self, name: str) -> dict:
        """The stored entry (with secrets); {"kind": "default"} for this computer's login."""
        if name == DEFAULT:
            return {"kind": "default"}
        if name == CODEX_DEFAULT:
            return {"kind": "codex-default"}
        return dict(self._load()["accounts"][name])

    def engine(self, name: str | None = None) -> str:
        """Which engine runs this account, "claude" or "codex" (the active one by default)."""
        return engine_of(self.get(name or self.active())["kind"])

    def env(self, name: str | None = None) -> dict[str, str]:
        """What the engine needs to run on an account (the active one by default)."""
        name = name or self.active()
        a = self.get(name)
        if a["kind"] == "login":
            return {"CLAUDE_CONFIG_DIR": a["dir"]}
        if a["kind"] == "token":
            return {"CLAUDE_CODE_OAUTH_TOKEN": a["token"]}
        if a["kind"] == "codex":
            return {"CODEX_HOME": a["dir"]}
        return {}

    def public(self) -> dict:
        """For the screens: names, emails and limits, never tokens."""
        d = self._load()
        out = []
        for n in self.names():
            a = self.get(n) if n in RESERVED else d["accounts"][n]
            out.append({"name": n, "label": label(n), "kind": a["kind"], "engine": engine_of(a["kind"]), "email": a.get("email", ""),
                        "plan": a.get("plan", ""), "active": n == d["active"], "limit": d["limits"].get(n)})
        from .codex import find_codex
        return {"active": d["active"], "engine": self.engine(d["active"]), "codex_installed": find_codex() is not None,
                "accounts": out}

    # ---- changing ----
    def check_name(self, name: str) -> str:
        name = name.strip()
        if name.lower() in RESERVED or not NAME_RE.match(name):
            raise ValueError("Use a short name: letters, digits, space, . _ @ -")
        return name

    def new_dir(self, name: str) -> Path:
        """A fresh config folder for a sign-in, sharing the conversations of every other account."""
        slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "account"
        p = self.dirs / f"{slug}-{secrets.token_hex(3)}"
        p.mkdir(parents=True, mode=0o700)
        SHARED_PROJECTS.mkdir(parents=True, exist_ok=True)
        (p / "projects").symlink_to(SHARED_PROJECTS)
        return p

    def new_codex_dir(self, name: str) -> Path:
        """A fresh, private CODEX_HOME for a Codex sign-in."""
        slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "account"
        p = self.dirs / f"codex-{slug}-{secrets.token_hex(3)}"
        p.mkdir(parents=True, mode=0o700)
        return p

    def drop_dir(self, path: str | Path) -> None:
        p = Path(path)
        if p.parent == self.dirs:  # only ever our own folders
            if (p / "projects").is_symlink():
                (p / "projects").unlink()
            shutil.rmtree(p, ignore_errors=True)

    def add_login(self, name: str, folder: Path, keychain: str | None, email: str = "", plan: str = "") -> None:
        name = self.check_name(name)
        d = self._load()
        old = d["accounts"].get(name)
        d["accounts"][name] = {"kind": "login", "dir": str(folder), "keychain": keychain, "email": email,
                               "plan": plan, "added": int(time.time())}
        d["limits"].pop(name, None)
        self._save(d)
        if old and old.get("kind") == "login" and old.get("dir") != str(folder):
            self.drop_dir(old["dir"])

    def add_codex(self, name: str, folder: Path, email: str = "", plan: str = "") -> None:
        name = self.check_name(name)
        d = self._load()
        old = d["accounts"].get(name)
        d["accounts"][name] = {"kind": "codex", "dir": str(folder), "email": email, "plan": plan, "added": int(time.time())}
        d["limits"].pop(name, None)
        self._save(d)
        if old and old.get("dir") and old.get("dir") != str(folder):
            self.drop_dir(old["dir"])

    def add(self, name: str, token: str) -> None:
        """An older setup-token account (kept for the terminal tool and existing setups)."""
        name, token = self.check_name(name), token.strip()
        if not token.startswith("sk-ant-") or len(token) < 40 or any(c.isspace() for c in token):
            raise ValueError("That doesn't look like a token from `claude setup-token` (it starts with sk-ant-).")
        d = self._load()
        d["accounts"][name] = {"kind": "token", "token": token, "added": int(time.time())}
        d["limits"].pop(name, None)
        self._save(d)

    def remove(self, name: str) -> dict:
        d = self._load()
        if name not in d["accounts"]:
            raise KeyError(name)
        gone = d["accounts"].pop(name)
        d["limits"].pop(name, None)
        if d["active"] == name:
            d["active"] = DEFAULT
        self._save(d)
        if gone.get("kind") in ("login", "codex"):
            self.drop_dir(gone["dir"])
        return gone

    def set_active(self, name: str) -> None:
        d = self._load()
        if name not in self.names():
            raise KeyError(name)
        d["active"] = name
        self._save(d)

    def note_limit(self, info) -> tuple[dict, dict | None]:
        """Record a rate-limit event for the active account. Returns (new, previous)."""
        d = self._load()
        name = d["active"]
        prev = d["limits"].get(name)
        new = {"status": info.status, "type": info.rate_limit_type, "utilization": info.utilization,
               "resets_at": info.resets_at, "at": int(time.time())}
        d["limits"][name] = new
        self._save(d)
        return new, prev

    def best_other(self, usage: dict | None = None) -> str | None:
        """Another account with the most room left. `usage` is usage.py's report, when there is one."""
        d = self._load()
        now = time.time()

        def used(n):
            u = (usage or {}).get(n)
            if u and u.get("ok"):
                return max((m["pct"] for m in u["meters"] if m["key"] in ("five_hour", "seven_day")), default=0) / 100
            lim = d["limits"].get(n)
            if not lim or (lim.get("resets_at") and lim["resets_at"] < now):
                return 0.0
            if lim.get("status") == "rejected":
                return None
            return lim.get("utilization") or 0.0

        options = [(u, n) for n in self.names() if n != d["active"] and (u := used(n)) is not None and u < 1]
        return min(options)[1] if options else None


def engine_of(kind: str) -> str:
    return "codex" if kind in ("codex", "codex-default") else "claude"


def codex_here() -> bool:
    """This computer has Codex, signed in on its own (~/.codex)."""
    from .codex import default_home, find_codex
    home = default_home()
    return (home / "auth.json").is_file() and find_codex() is not None


def label(name: str) -> str:
    return {DEFAULT: "This computer's Claude login", CODEX_DEFAULT: "This computer's Codex login"}.get(name, name)


def describe_limit(name: str, lim: dict) -> str:
    kind = LIMIT_LABEL.get(lim.get("type") or "", "usage")
    pct = f"{round(lim['utilization'] * 100)}% of its {kind} limit" if lim.get("utilization") is not None else f"near its {kind} limit"
    when = ""
    if lim.get("resets_at"):
        when = time.strftime(" (resets %a %H:%M)", time.localtime(lim["resets_at"]))
    if lim.get("status") == "rejected":
        return f"The {label(name)} account has hit its {kind} limit{when}."
    return f"The {label(name)} account is at {pct}{when}."


# ---- the terminal tool ----
def _home() -> Path:
    return Path(os.environ.get("ALFREDO_HOME", Path.home() / ".config" / "alfredo"))


def main(argv: list[str]) -> int:
    acc = Accounts(_home())
    cmd = argv[0] if argv else "list"
    try:
        if cmd == "list":
            for a in acc.public()["accounts"]:
                extra = f"  <{a['email']}>" if a["email"] else ""
                print(f"{'*' if a['active'] else ' '} {a['name']}  [{a['kind']}]{extra}")
        elif cmd == "use" and len(argv) == 2:
            acc.set_active(argv[1])
            print(f"Alfred will use '{argv[1]}' from its next start. Switching from the app takes effect at once.")
        elif cmd == "remove" and len(argv) == 2:
            acc.remove(argv[1])
            print(f"Removed '{argv[1]}'.")
        else:
            print("usage: python -m alfredo.accounts [list | use <name> | remove <name>]\n"
                  "Add accounts from Alfred's menu: Account, Add an account.")
            return 2
    except KeyError as e:
        print(f"No account called {e}. Accounts: {', '.join(acc.names())}")
        return 1
    except ValueError as e:
        print(e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
