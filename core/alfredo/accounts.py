"""The accounts Alfred can run on (Claude or Codex), and which one it uses now.

Claude kinds:
  default  this computer's own Claude Code login (~/.claude)
  login    a full sign-in Alfred made with `claude auth login` into its own folder,
           ~/.config/alfredo/accounts/<id>/ (CLAUDE_CONFIG_DIR). Its `projects` folder is a link to
           ~/.claude/projects, so every account sees the same conversations and switching carries on.
  token    an older long-lived `claude setup-token` token. It runs Claude but can't read usage.
The free brain (api_engine.py runs it):
  hub      "free": the model on alfred.vayudev.ir (the office cluster's, behind the hub), reached with the person's
           update key (~/.config/alfredo/update.json, the same key that fetches updates). Always listed; the
           default on a fresh install, so Alfred works before anyone signs in to anything.
Your own API keys (pay as you go, billed by the provider; the official way to use Alfred commercially):
  apikey   an Anthropic API key (sk-ant-api...): Claude, run by Claude Code as ANTHROPIC_API_KEY
  api      any OpenAI-style chat API (OpenAI, DeepSeek, OpenRouter, a company's own): url + key + model,
           run by api_engine.py like the free brain
Codex kinds (codex.py runs them):
  codex-default  "codex": this computer's own Codex login (~/.codex), listed once Codex is signed in here
  codex    a ChatGPT sign-in Alfred made into its own folder ~/.config/alfredo/accounts/<id>/ (CODEX_HOME)
GapCode (GapGPT's build of Codex; codex.py runs it too, engine "codex"):
  gapcode-default  "gapcode": this computer's own GapCode login (~/.gapcode), listed once it's signed in here
Antigravity (antigravity.py runs it):
  agy-default  "antigravity": this computer's own `agy` sign-in (Google), listed once agy is installed here

Every account may have its own model and effort (menu: Model and effort), kept under "brains":
  {"brains": {"work": {"model": "opus", "effort": "high"}}}   "" = the brain's own default.
For "api" accounts the model lives in the account itself (it's required there); only the effort is in "brains".
The free brain's model is set by the hub, so it has no choice here.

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
GAPCODE_DEFAULT = "gapcode"  # this computer's own GapCode login
AGY_DEFAULT = "antigravity"  # this computer's own Antigravity (agy) login
FREE = "free"            # Alfred's free brain on the hub
RESERVED = {DEFAULT, CODEX_DEFAULT, GAPCODE_DEFAULT, AGY_DEFAULT, FREE}
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent", "minimal", "none")
FREE_CONTEXT = 16384     # the cluster model's window (vLLM --max-model-len)
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._@-]{0,39}$")
LIMIT_LABEL = {"five_hour": "5-hour", "seven_day": "weekly", "seven_day_opus": "weekly Opus",
               "seven_day_sonnet": "weekly Sonnet", "overage": "extra usage"}
SHARED_PROJECTS = Path.home() / ".claude" / "projects"
# Services for "Use your own API key". url/context for the OpenAI-style ones; the model is picked from the
# service's own list when the key is checked (check_key), so no model name here goes stale.
PROVIDERS = {
    "anthropic": {"label": "Anthropic (Claude)", "kind": "apikey"},
    "openai": {"label": "OpenAI", "kind": "api", "url": "https://api.openai.com/v1", "context": 128000,
               "prefer": [r"^gpt-5(\.\d+)?-mini$", r"^gpt-5(\.\d+)?$", r"^gpt-4\.1$", r"^gpt-4o$"]},
    "deepseek": {"label": "DeepSeek", "kind": "api", "url": "https://api.deepseek.com/v1", "context": 64000,
                 "prefer": [r"^deepseek-chat$", r"^deepseek-flash$", r"^deepseek-v"]},
    "openrouter": {"label": "OpenRouter", "kind": "api", "url": "https://openrouter.ai/api/v1", "context": 64000, "prefer": []},
    "custom": {"label": "Other (OpenAI-compatible)", "kind": "api", "context": 32768, "prefer": []},
}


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
        # A fresh installed Alfred (the package) starts on the free brain; one run from source, on this computer's Claude.
        d.setdefault("active", FREE if os.environ.get("ALFREDO_INSTALL") else DEFAULT)
        d.setdefault("accounts", {})
        d.setdefault("limits", {})
        d.setdefault("brains", {})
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
        own += [GAPCODE_DEFAULT] if gapcode_here() else []
        own += [AGY_DEFAULT] if agy_here() else []
        return [FREE, DEFAULT, *own, *sorted(self._load()["accounts"])]

    def active(self) -> str:
        return self._load()["active"]

    def get(self, name: str) -> dict:
        """The stored entry (with secrets); {"kind": "default"} for this computer's login."""
        if name == DEFAULT:
            return {"kind": "default"}
        if name == CODEX_DEFAULT:
            return {"kind": "codex-default"}
        if name == GAPCODE_DEFAULT:
            return {"kind": "gapcode-default"}
        if name == AGY_DEFAULT:
            return {"kind": "agy-default"}
        if name == FREE:
            return {"kind": "hub"}
        return dict(self._load()["accounts"][name])

    def update_key(self) -> str:
        """The person's key from the hub (the one that fetches updates), which also opens the free brain."""
        env = os.environ.get("ALFREDO_UPDATE_KEY", "")
        if env:
            return env
        try:
            return str(json.loads((self.home / "update.json").read_text()).get("key", ""))
        except (OSError, ValueError):
            return ""

    def api_conf(self, name: str | None = None) -> dict:
        """Where and how an API-run account talks (api_engine.ApiEngine)."""
        name = name or self.active()
        a = self.get(name)
        if a["kind"] == "hub":
            from .api_engine import hub_url
            return {"url": hub_url() + "/api/llm/v1", "key": self.update_key(), "model": "alfred-free",
                    "label": "Alfred's free brain", "context": FREE_CONTEXT,
                    "missing_key": "The free brain needs your key. Copy it from your page on " + hub_url().split("//")[-1]
                                   + " and paste it under Menu: Accounts and usage, Alfred's free brain."}
        return {"url": a["url"], "key": a.get("key", ""), "model": a.get("model", ""), "label": a.get("label") or name,
                "context": a.get("context") or 32768, "effort": self.brain(name)["effort"]}

    def brain(self, name: str | None = None) -> dict:
        """The model and effort chosen for an account: {"model", "effort"}, "" meaning the brain's own default."""
        name = name or self.active()
        d = self._load()
        pick = d["brains"].get(name) or {}
        model = str(pick.get("model") or "")
        if name in d["accounts"] and d["accounts"][name].get("kind") == "api":
            model = d["accounts"][name].get("model", "")
        return {"model": model, "effort": str(pick.get("effort") or "")}

    def set_brain(self, name: str, model: str = "", effort: str = "") -> dict:
        """Choose the model and effort for an account (checked against the brain's list by the caller)."""
        model, effort = str(model or "").strip(), str(effort or "").strip().lower()
        if name not in self.names():
            raise KeyError(name)
        kind = self.get(name)["kind"]
        if kind == "hub":
            raise ValueError("The free brain's model is set by the hub; there's nothing to choose here.")
        if len(model) > 120 or not re.fullmatch(r"[A-Za-z0-9._:/@\[\]-]*", model):
            raise ValueError("That isn't a model name.")
        if effort and effort not in EFFORTS:
            raise ValueError(f"Effort is one of {', '.join(EFFORTS)}, or empty for the default.")
        if kind == "api" and not model:
            raise ValueError("An API account needs a model.")
        d = self._load()
        if kind == "api":
            d["accounts"][name]["model"] = model
            model = ""
        if model or effort:
            d["brains"][name] = {"model": model, "effort": effort}
        else:
            d["brains"].pop(name, None)
        self._save(d)
        return self.brain(name)

    def engine(self, name: str | None = None) -> str:
        """Which engine runs this account: "claude", "codex", "antigravity" or "api" (the active one by default)."""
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
        if a["kind"] == "apikey":
            return {"ANTHROPIC_API_KEY": a["key"]}
        return {}

    def public(self) -> dict:
        """For the screens: names, emails and limits, never tokens."""
        d = self._load()
        out = []
        for n in self.names():
            a = self.get(n) if n in RESERVED else d["accounts"][n]
            out.append({"name": n, "label": label(n), "kind": a["kind"], "engine": engine_of(a["kind"]), **self.brain(n),
                        "email": a.get("email", "") or (f"{PROVIDERS.get(a.get('provider', ''), {}).get('label', 'API')} key"
                                                         + (f", {a['model']}" if a.get("model") else "") if a["kind"] in ("api", "apikey") else ""),
                        "plan": a.get("plan", ""), "active": n == d["active"], "limit": d["limits"].get(n),
                        **({"has_key": bool(self.update_key())} if a["kind"] == "hub" else {})})
        from .codex import find_codex
        from .antigravity import find_agy
        return {"active": d["active"], "engine": self.engine(d["active"]), "codex_installed": find_codex() is not None,
                "agy_installed": find_agy() is not None, "accounts": out}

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

    def add_key(self, name: str, provider: str, key: str, model: str = "", url: str = "") -> None:
        """Your own API key (checked first with check_key). Stored in accounts.json (0600) like the tokens."""
        name, key = self.check_name(name), key.strip()
        p = PROVIDERS.get(provider)
        if not p:
            raise ValueError(f"Unknown service {provider}")
        entry = {"kind": p["kind"], "provider": provider, "key": key, "added": int(time.time())}
        if p["kind"] == "api":
            url = (url or p.get("url", "")).strip().rstrip("/")
            if not url.startswith(("https://", "http://")) or not model:
                raise ValueError("An address (https://...) and a model are needed.")
            entry.update(url=url, model=model.strip(), context=p["context"], label=name)
        d = self._load()
        d["accounts"][name] = entry
        d["limits"].pop(name, None)
        self._save(d)

    def remove(self, name: str) -> dict:
        d = self._load()
        if name not in d["accounts"]:
            raise KeyError(name)
        gone = d["accounts"].pop(name)
        d["limits"].pop(name, None)
        d["brains"].pop(name, None)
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
        name = self.active()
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

        options = [(u, n) for n in self.names() if n != self.active() and (u := used(n)) is not None and u < 1]
        return min(options)[1] if options else None


class Pinned(Accounts):
    """The same accounts, seen by a conversation that keeps to one of them with its own model and effort,
    whatever the person's Alfred runs on (a team task's step, team.py). Changes nothing in accounts.json."""

    def __init__(self, home: Path, account: str, model: str = "", effort: str = ""):
        super().__init__(home)
        self.pin = {"model": model, "effort": effort}
        self.account = account

    def active(self) -> str:
        return self.account

    def set_active(self, name: str) -> None:
        raise ValueError("This conversation keeps to its own account.")

    def brain(self, name: str | None = None) -> dict:
        return dict(self.pin) if (name or self.account) == self.account else super().brain(name)

    def api_conf(self, name: str | None = None) -> dict:
        conf = super().api_conf(name)
        if (name or self.account) == self.account and self.pin["model"]:
            conf["model"] = self.pin["model"]
        return conf


def check_key(provider: str, key: str, url: str = "") -> dict:
    """Ask the service whether the key works, before it's saved: {"ok", "models", "suggested"} or ValueError."""
    import urllib.error
    import urllib.request
    from .release import _tls
    p = PROVIDERS.get(provider)
    key = key.strip()
    if not p:
        raise ValueError(f"Unknown service {provider}")
    if not key or any(c.isspace() for c in key) or len(key) < 16:
        raise ValueError("That doesn't look like an API key.")
    if p["kind"] == "apikey":
        if not key.startswith("sk-ant-api"):
            raise ValueError("An Anthropic API key starts with sk-ant-api (from console.anthropic.com, API keys).")
        req = urllib.request.Request("https://api.anthropic.com/v1/models?limit=5",
                                     headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    else:
        base = (url or p.get("url", "")).strip().rstrip("/")
        if not base.startswith(("https://", "http://")):
            raise ValueError("Give the service's address, like https://api.example.com/v1")
        req = urllib.request.Request(base + "/models", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=20, context=_tls()) as r:
            data = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise ValueError("The service turned the key down (it's wrong, revoked or has no credit)." if e.code in (401, 403)
                         else f"The service answered {e.code}.") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise ValueError(f"Couldn't reach the service: {getattr(e, 'reason', e)}") from None
    models = sorted({str(m.get("id")) for m in data.get("data", []) if isinstance(m, dict) and m.get("id")})
    suggested = ""
    for rx in p.get("prefer", []):
        hit = [m for m in models if re.search(rx, m)]
        if hit:
            suggested = hit[0]
            break
    return {"ok": True, "models": models[:300], "suggested": suggested}


def engine_of(kind: str) -> str:
    if kind in ("hub", "api"):
        return "api"
    if kind == "agy-default":
        return "antigravity"
    return "codex" if kind in ("codex", "codex-default", "gapcode-default") else "claude"


def codex_here() -> bool:
    """This computer has Codex, signed in on its own (~/.codex)."""
    from .codex import default_home, find_codex
    home = default_home()
    return (home / "auth.json").is_file() and find_codex() is not None


def gapcode_here() -> bool:
    """This computer has GapCode, signed in on its own (~/.gapcode)."""
    from .codex import find_gapcode, gapcode_home
    return (gapcode_home() / "auth.json").is_file() and find_gapcode() is not None


def agy_here() -> bool:
    """This computer has Antigravity's CLI (its sign-in is checked by the usage report)."""
    from .antigravity import find_agy
    return find_agy() is not None


def label(name: str) -> str:
    return {DEFAULT: "This computer's Claude login", CODEX_DEFAULT: "This computer's Codex login",
            GAPCODE_DEFAULT: "This computer's GapCode login", AGY_DEFAULT: "This computer's Antigravity login", FREE: "Alfred's free brain"}.get(name, name)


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
