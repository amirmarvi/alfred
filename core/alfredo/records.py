"""What Alfred keeps on disk, besides the conversation: the audit log, daily usage,
the notes it remembers about its person, and the one-tap rituals.

Files in ~/.config/alfredo/:
  audit.jsonl   one JSON object per line:
                {"ts": "2026-12-20T13:10:04Z", "tool": "Bash", "summary": "kubectl get po",
                 "risk": "auto|normal|high", "context": "admin@prod" | null,
                 "decision": "auto|allowed|denied|timeout", "by": "SAMSUNG SM-S731B" | null}
  usage.json    {"2026-12-20": {"turns": 4, "cost_usd": 0.31, "input": 51200, "output": 3100}}
  memory.md     plain lines, one fact each
  rituals.json  [{"name": "Cluster health", "prompt": "Give me a one-paragraph cluster health check.",
                  "at": "08:00", "days": ["mon", "tue"]}]   "at"/"days" optional: a daily rule (schedule.py)
"""
from __future__ import annotations

import json
import os
import re
from collections import deque
from datetime import date, datetime, timezone
from pathlib import Path

DEFAULT_RITUALS = [
    {"name": "Cluster health", "prompt": "Give me a short health check of the Kubernetes cluster: nodes, pods that aren't healthy, and anything restarting a lot."},
    {"name": "What changed in my projects?", "prompt": "Go through the git repositories in my projects folder and tell me which have uncommitted or unpushed work, one line each."},
    {"name": "This PC", "prompt": "How is this PC doing? Disk, memory, load, and anything unusual in the last hour of the system journal."},
]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


class Records:
    def __init__(self, home: Path):
        self.audit_file = home / "audit.jsonl"
        self.usage_file = home / "usage.json"
        self.memory_file = home / "memory.md"
        self.rituals_file = home / "rituals.json"
        self.settings_file = home / "settings.json"
        if not self.memory_file.exists():
            self.memory_file.write_text("")
        self.daily_cap = float(os.environ.get("ALFREDO_DAILY_USD", "0") or 0)

    # ---- audit ----
    def audit(self, tool: str, summary: str, risk: str, decision: str, by: str | None = None, context: str | None = None) -> None:
        entry = {"ts": _now(), "tool": tool, "summary": summary[:500], "risk": risk, "context": context, "decision": decision, "by": by}
        with open(self.audit_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def recent_audit(self, limit: int = 100) -> list[dict]:
        if not self.audit_file.exists():
            return []
        with open(self.audit_file, encoding="utf-8") as f:
            lines = deque(f, maxlen=limit)
        return [json.loads(line) for line in reversed(lines) if line.strip()]

    # ---- usage ----
    def _usage(self) -> dict:
        try:
            return json.loads(self.usage_file.read_text())
        except (OSError, ValueError):
            return {}

    def add_usage(self, cost: float | None, usage: dict | None) -> None:
        data = self._usage()
        day = data.setdefault(date.today().isoformat(), {"turns": 0, "cost_usd": 0.0, "input": 0, "output": 0})
        day["turns"] += 1
        day["cost_usd"] = round(day["cost_usd"] + (cost or 0.0), 4)
        usage = usage or {}
        day["input"] += int(usage.get("input_tokens", 0)) + int(usage.get("cache_read_input_tokens", 0)) + int(usage.get("cache_creation_input_tokens", 0))
        day["output"] += int(usage.get("output_tokens", 0))
        for old in sorted(data)[:-60]:
            data.pop(old)
        _write_json(self.usage_file, data)

    def today(self) -> dict:
        return self._usage().get(date.today().isoformat(), {"turns": 0, "cost_usd": 0.0, "input": 0, "output": 0}) | {"cap_usd": self.daily_cap}

    def over_cap(self) -> bool:
        return self.daily_cap > 0 and self.today()["cost_usd"] >= self.daily_cap

    # ---- memory ----
    def memory(self) -> str:
        return self.memory_file.read_text(encoding="utf-8")

    def set_memory(self, text: str) -> None:
        self.memory_file.write_text(text.strip() + "\n" if text.strip() else "", encoding="utf-8")

    def memory_mtime(self) -> float:
        return self.memory_file.stat().st_mtime

    # ---- rituals ----
    # How much Alfred may do without asking: "full" (never asks), "risky" (asks only for
    # high-risk actions), "ask" (asks for every change).
    ACCESS = ("full", "risky", "ask")

    def access(self) -> str:
        try:
            a = json.loads(self.settings_file.read_text()).get("access")
        except (OSError, ValueError):
            a = None
        return a if a in self.ACCESS else "risky"

    def set_access(self, access: str) -> None:
        if access not in self.ACCESS:
            raise ValueError(access)
        _write_json(self.settings_file, {"access": access})

    def rituals(self) -> list[dict]:
        try:
            raw = json.loads(self.rituals_file.read_text())
        except (OSError, ValueError):
            return list(DEFAULT_RITUALS)
        return clean_rituals(raw) if isinstance(raw, list) else list(DEFAULT_RITUALS)

    def set_rituals(self, items: list[dict]) -> None:
        _write_json(self.rituals_file, clean_rituals(items))

    def rituals_mtime(self) -> float:
        try:
            return self.rituals_file.stat().st_mtime
        except OSError:
            return 0.0


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def clean_rituals(items: list) -> list[dict]:
    """Quick buttons, each optionally a daily rule: {"name", "prompt", "at": "HH:MM", "days": ["mon", ...]}.
    No "days" (or all seven) means every day. Anything malformed is dropped, not guessed at."""
    out = []
    for i in items:
        if not isinstance(i, dict) or not str(i.get("name", "")).strip() or not str(i.get("prompt", "")).strip():
            continue
        r = {"name": str(i["name"]).strip()[:40], "prompt": str(i["prompt"]).strip()[:2000]}
        at = str(i.get("at") or "").strip()
        if len(at) == 4 and at[1] == ":":
            at = "0" + at
        if _HHMM.match(at):
            r["at"] = at
            days = [d for d in DAYS if d in {str(x).strip().lower()[:3] for x in (i.get("days") or [])}]
            if days and len(days) < 7:
                r["days"] = days
        out.append(r)
    return out[:24]

