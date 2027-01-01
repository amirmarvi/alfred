"""Smart Model Autopilot & Offline Local LLM Discovery (Ollama, LM Studio, MLX / llama.cpp).

1. Local Offline LLM Discovery:
   - Probes strictly localhost (127.0.0.1) OpenAI-compatible servers:
       * Ollama (`http://127.0.0.1:11434/v1`)
       * LM Studio (`http://127.0.0.1:1234/v1`)
       * MLX LM / llama.cpp / vLLM (`http://127.0.0.1:8080/v1`)
   - One-tap `attach_local(runtime, model)` registers the discovered model as an `api` account in
     `accounts.py` so Alfred can run 100% locally & offline with zero cloud calls!

2. Smart Model Autopilot (`HOME/autopilot.json`, 0600):
   - Zero-cost deterministic task classifier (`quick` | `code` | `deep`):
       * `quick`: reminders, short questions, summaries, translations, quick lookups -> `fast_account`
       * `code`: debugging, refactoring, writing scripts/tests/PRs -> `code_account`
       * `deep`: architecture, security audits, system design, hard multi-step plans -> `deep_account`
   - Optional `offline_account` fallback when cloud/VPN is unavailable.
   - Supports `mode="off" | "suggest" | "auto"` (auto switches account cleanly before a turn if enabled).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .atlas import line

LOCAL_RUNTIMES = (
    {"id": "ollama", "label": "Ollama", "url": "http://127.0.0.1:11434/v1", "models_url": "http://127.0.0.1:11434/v1/models"},
    {"id": "lmstudio", "label": "LM Studio", "url": "http://127.0.0.1:1234/v1", "models_url": "http://127.0.0.1:1234/v1/models"},
    {"id": "mlx", "label": "MLX / llama.cpp", "url": "http://127.0.0.1:8080/v1", "models_url": "http://127.0.0.1:8080/v1/models"},
)

DEEP_RE = re.compile(
    r"\b(architect|architecture|system design|security audit|threat model|migrate|migration|root cause|postmortem|"
    r"benchmark|distributed|concurrency|deadlock|refactor the whole|deep dive|compare .* vs|strategy|roadmap)\b",
    re.I,
)
CODE_RE = re.compile(
    r"\b(code|python|swift|typescript|javascript|rust|golang|react|docker|kubernetes|k8s|helm|sql|pytest|unittest|"
    r"bug|fix|error|traceback|stacktrace|commit|branch|pr|pull request|diff|script|ffmpeg|api|endpoint|regex|css|html)\b|```",
    re.I,
)
QUICK_RE = re.compile(
    r"\b(remind|reminder|timer|translate|summarize|summary|tldr|what time|weather|spell|rephrase|shorten|"
    r"clipboard|volume|brightness|lock my|open |hello|hi |thanks|thank you|سلام|ممنون|یادآوری|ترجمه|خلاصه)\b",
    re.I,
)


class AutopilotError(ValueError):
    """Safe user-facing message."""


def classify_prompt(prompt: str) -> tuple[str, str]:
    """Deterministically classify a prompt into (tier, reason): 'quick' | 'code' | 'deep'."""
    t = (prompt or "").strip()
    if not t:
        return "quick", "empty prompt"
    if DEEP_RE.search(t) or len(t) > 900:
        return "deep", "architecture, deep analysis, or long complex request"
    if CODE_RE.search(t):
        return "code", "coding, debugging, or technical engineering task"
    if QUICK_RE.search(t) or len(t) <= 95:
        return "quick", "short everyday lookup, reminder, or summary"
    return "code", "general multi-step task"


def _probe_runtime_sync(rt: dict[str, str], timeout: float = 0.8) -> dict[str, Any]:
    req = urllib.request.Request(rt["models_url"], headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read(256_000).decode("utf-8", "replace"))
            models = [str(m.get("id") or m.get("name") or "") for m in (data.get("data") or data.get("models") or []) if isinstance(m, dict)]
            models = [m for m in models if m][:40]
            return {"id": rt["id"], "label": rt["label"], "url": rt["url"], "online": True, "models": models}
    except Exception:
        return {"id": rt["id"], "label": rt["label"], "url": rt["url"], "online": False, "models": []}


def discover_local_sync() -> list[dict[str, Any]]:
    return [_probe_runtime_sync(rt) for rt in LOCAL_RUNTIMES]


class Autopilot:
    """Smart Model Autopilot + Local Ollama/MLX Offline Fallback."""

    def __init__(self, home: Path, accounts, broadcast, audit=None):
        self.file = home / "autopilot.json"
        self.accounts = accounts
        self.broadcast = broadcast
        self.audit = audit or (lambda *a, **k: None)
        self.d = self._load()

    def _load(self) -> dict[str, Any]:
        default: dict[str, Any] = {
            "mode": "off",  # off | suggest | auto
            "fast_account": "free",
            "code_account": "",
            "deep_account": "",
            "offline_account": "",
            "counts": {"quick": 0, "code": 0, "deep": 0, "offline": 0},
            "last": None,
        }
        try:
            raw = json.loads(self.file.read_text())
            if isinstance(raw, dict):
                default.update({k: raw[k] for k in default if k in raw})
        except (OSError, ValueError):
            pass
        return default

    def _save(self) -> None:
        self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(self.d, f, ensure_ascii=False)
        tmp.replace(self.file)

    async def update(self, body: dict[str, Any]) -> dict[str, Any]:
        if "mode" in body:
            m = str(body["mode"] or "off").lower()
            if m not in ("off", "suggest", "auto"):
                raise AutopilotError("Mode must be off, suggest, or auto.")
            self.d["mode"] = m
        valid = set(self.accounts.names()) if self.accounts else set()
        for k in ("fast_account", "code_account", "deep_account", "offline_account"):
            if k in body and body[k] is not None:
                v = str(body[k]).strip()
                if v and valid and v not in valid:
                    raise AutopilotError(f"Unknown account '{v}'.")
                self.d[k] = v
        self._save()
        await self.broadcast({"type": "autopilot"})
        return self.view()

    def recommend(self, prompt: str, offline: bool = False) -> dict[str, Any]:
        """Choose the ideal account for `prompt` without mutating active state."""
        valid = set(self.accounts.names()) if self.accounts else set()
        active = self.accounts.active() if self.accounts else ""
        if offline and self.d.get("offline_account") and self.d["offline_account"] in valid:
            return {"tier": "offline", "account": self.d["offline_account"], "reason": "Offline / VPN down — using local LLM", "switch": self.d["offline_account"] != active}
        tier, reason = classify_prompt(prompt)
        key = {"quick": "fast_account", "code": "code_account", "deep": "deep_account"}[tier]
        chosen = self.d.get(key) or active
        if valid and chosen not in valid:
            chosen = active
        return {"tier": tier, "account": chosen, "reason": reason, "switch": bool(chosen and chosen != active)}

    def record_route(self, rec: dict[str, Any]) -> None:
        t = rec.get("tier") or "quick"
        self.d["counts"][t] = int(self.d["counts"].get(t, 0)) + 1
        self.d["last"] = {**rec, "at": time.time()}
        self._save()

    async def discover_local(self) -> list[dict[str, Any]]:
        return await asyncio.to_thread(discover_local_sync)

    async def attach_local(self, runtime_id: str, model: str, name: str = "", make_offline_fallback: bool = True) -> dict[str, Any]:
        rt = next((r for r in LOCAL_RUNTIMES if r["id"] == runtime_id), None)
        if not rt:
            raise AutopilotError("Runtime must be ollama, lmstudio, or mlx.")
        m = line(model, 120)
        if not m:
            raise AutopilotError("Choose a local model name (e.g. llama3.2, qwen2.5-coder, gemma3).")
        acc_name = line(name or f"local-{rt['id']}-{m.split(':')[0]}", 38)
        acc_name = re.sub(r"[^A-Za-z0-9 ._@-]+", "-", acc_name).strip("-") or f"local-{rt['id']}"
        # Store as an OpenAI-compatible `api` account directly inside accounts.json (0600)
        d = self.accounts._load()
        d["accounts"][acc_name] = {
            "kind": "api", "provider": "custom", "url": rt["url"],
            "key": "local-no-key", "model": m, "context": 32768,
            "local": True, "added": int(time.time()),
        }
        self.accounts._save(d)
        if make_offline_fallback:
            self.d["offline_account"] = acc_name
            self._save()
        self.audit("autopilot_local_llm", f"attached {acc_name} ({m} @ {rt['url']})", "auto", "ok")
        await self.broadcast({"type": "autopilot"})
        return {"account": acc_name, "model": m, "url": rt["url"], "offline_fallback": make_offline_fallback}

    def view(self) -> dict[str, Any]:
        return {
            **self.d,
            "accounts": self.accounts.names() if self.accounts else [],
            "active": self.accounts.active() if self.accounts else "",
        }
