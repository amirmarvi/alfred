"""Past conversations: kept when the person starts a new one, listed, searched and reopened.

Alfred has one current conversation (state.json). "New conversation" used to throw it away; now it
lands here first, one file per conversation in HOME/conversations/<id>.json, with everything needed to
carry on: what the screens show (history) and each brain's own memory of it (the Claude session id,
Codex thread ids, the chat-API brains' threads). Reopening one swaps it back in as the current
conversation, and the one that was current is kept here in its place. index.json lists them (id,
title, dates, size) so the list opens without reading every file; search reads the files.
Nothing leaves the computer and no brain is asked anything: titles are the first thing the person said.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

KEEP = int(os.environ.get("ALFREDO_KEEP_CONVERSATIONS", "500"))  # oldest past this are forgotten
TITLE = 70


def said(history: list[dict]) -> list[str]:
    """What the person asked in their own words (not daily rules or task notes)."""
    return [str(e.get("text", "")) for e in history if e.get("type") == "user" and not e.get("rule") and e.get("text")]


def title_of(history: list[dict]) -> str:
    words = said(history)
    text = re.sub(r"\s+", " ", words[0]).strip() if words else "Daily rules and notes"
    return text if len(text) <= TITLE else text[:TITLE - 1].rstrip() + "…"


def _texts(history: list[dict]):
    for e in history:
        if e.get("type") in ("user", "text") and e.get("text"):
            yield str(e["text"])


def snippet(text: str, at: int, size: int) -> str:
    start = max(0, at - 50)
    end = min(len(text), at + size + 70)
    part = re.sub(r"\s+", " ", text[start:end]).strip()
    return ("…" if start else "") + part + ("…" if end < len(text) else "")


class Conversations:
    def __init__(self, home: Path):
        self.dir = home / "conversations"

    def _file(self, cid: str) -> Path | None:
        return self.dir / f"{cid}.json" if re.fullmatch(r"[a-z0-9]{6,32}", cid or "") else None

    def _index(self) -> list[dict]:
        try:
            return json.loads((self.dir / "index.json").read_text())
        except (OSError, ValueError):
            return []

    def _write(self, path: Path, data) -> None:
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False)
        tmp.replace(path)

    def list(self) -> list[dict]:
        """Newest first."""
        return sorted(self._index(), key=lambda c: c.get("updated", 0), reverse=True)

    def keep(self, state: dict) -> str | None:
        """Keep a conversation that's being put away. Empty ones (nothing said) aren't kept."""
        history = state.get("history") or []
        if not any(e.get("type") in ("user", "text") for e in history):
            return None
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        cid = state.get("id") if self._file(state.get("id", "")) else secrets.token_hex(6)
        now = time.time()
        conv = {**state, "id": cid, "title": state.get("title") or title_of(history),
                "started": state.get("started") or now, "updated": now}
        self._write(self._file(cid), conv)
        meta = {k: conv[k] for k in ("id", "title", "started", "updated")}
        meta["messages"] = sum(1 for e in history if e.get("type") in ("user", "text"))
        index = [c for c in self._index() if c.get("id") != cid] + [meta]
        index.sort(key=lambda c: c.get("updated", 0), reverse=True)
        for old in index[KEEP:]:
            self._file(old["id"]).unlink(missing_ok=True)
        self._write(self.dir / "index.json", index[:KEEP])
        return cid

    def get(self, cid: str) -> dict | None:
        path = self._file(cid)
        try:
            return json.loads(path.read_text()) if path else None
        except (OSError, ValueError):
            return None

    def delete(self, cid: str) -> bool:
        path = self._file(cid)
        if not path or not path.exists():
            return False
        path.unlink()
        self._write(self.dir / "index.json", [c for c in self._index() if c.get("id") != cid])
        return True

    def search(self, query: str, limit: int = 50) -> list[dict]:
        """Conversations whose words contain the query (any case), newest first, each with where it matched."""
        q = query.strip().lower()
        if not q:
            return self.list()[:limit]
        found = []
        for meta in self.list():
            hit = ""
            if q in meta.get("title", "").lower():
                hit = meta["title"]
            else:
                for text in _texts((self.get(meta["id"]) or {}).get("history") or []):
                    at = text.lower().find(q)
                    if at >= 0:
                        hit = snippet(text, at, len(q))
                        break
            if hit:
                found.append({**meta, "match": hit})
                if len(found) >= limit:
                    break
        return found
