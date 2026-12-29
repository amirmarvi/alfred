"""Safety Undo / Snapshot stack for Alfred's file changes.

Before Alfred edits or writes a file (across Claude, Codex, Antigravity, or API brains),
UndoStack records a compact snapshot of the previous state under HOME/undo/ (mode 0600).
One tap in the app (Activity and cost) or a voice request ("undo that last change") restores
the previous bytes—or removes the file if Alfred created it from scratch.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import time
from pathlib import Path
from typing import Any

MAX_ENTRIES = 50
MAX_FILE_BYTES = 5 * 1024 * 1024  # don't clone giant binaries


class UndoStack:
    def __init__(self, home: Path):
        self.home = home.resolve()
        self.dir = self.home / "undo"
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.index_file = self.dir / "index.json"
        self.entries: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if not self.index_file.exists():
            return
        try:
            raw = json.loads(self.index_file.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                self.entries = raw[-MAX_ENTRIES:]
        except (OSError, ValueError):
            self.entries = []

    def _save(self) -> None:
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.index_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(self.entries[-MAX_ENTRIES:], indent=2, ensure_ascii=False))
        tmp.replace(self.index_file)

    def _prune(self) -> None:
        if len(self.entries) <= MAX_ENTRIES:
            return
        drop = self.entries[:-MAX_ENTRIES]
        self.entries = self.entries[-MAX_ENTRIES:]
        for e in drop:
            blob = self.dir / f"{e['id']}.bak"
            blob.unlink(missing_ok=True)

    def snapshot_file(self, path: str | Path, tool: str = "Edit", summary: str = "") -> dict[str, Any] | None:
        """Record the pre-change state of `path`. Skips Alfred's own config dir and oversized files."""
        if not path:
            return None
        p = Path(os.path.expanduser(str(path))).resolve()
        if p.is_relative_to(self.home):
            return None
        existed = p.is_file()
        size = 0
        eid = "u_" + secrets.token_hex(5)
        blob = self.dir / f"{eid}.bak"
        if existed:
            try:
                size = p.stat().st_size
                if size > MAX_FILE_BYTES:
                    return None
                shutil.copyfile(p, blob)
                os.chmod(blob, 0o600)
            except OSError:
                blob.unlink(missing_ok=True)
                return None

        entry = {
            "id": eid,
            "at": int(time.time()),
            "path": str(p),
            "name": p.name,
            "tool": tool,
            "summary": (summary or p.name)[:240],
            "existed": existed,
            "size": size,
            "undone": False,
        }
        self.entries.append(entry)
        self._prune()
        self._save()
        return entry

    def listing(self, limit: int = 25) -> list[dict[str, Any]]:
        return list(reversed(self.entries[-limit:]))

    def latest_active(self) -> dict[str, Any] | None:
        for e in reversed(self.entries):
            if not e.get("undone"):
                return e
        return None

    def undo(self, entry_id: str | None = None) -> dict[str, Any]:
        """Revert one snapshot (or the newest un-reverted one when entry_id is omitted)."""
        target = self.latest_active() if not entry_id else next((e for e in self.entries if e["id"] == entry_id), None)
        if not target:
            raise KeyError(entry_id or "latest")
        if target.get("undone"):
            raise ValueError("That change was already undone.")

        p = Path(target["path"])
        blob = self.dir / f"{target['id']}.bak"
        if target["existed"]:
            if not blob.is_file():
                raise ValueError("The backup copy for that change is no longer on disk.")
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(blob, p)
            action = f"Restored {p.name} to its previous contents."
        else:
            if p.exists():
                p.unlink()
                action = f"Removed newly created file {p.name}."
            else:
                action = f"{p.name} was already gone."

        target["undone"] = True
        target["undone_at"] = int(time.time())
        self._save()
        return {"entry": target, "message": action}
