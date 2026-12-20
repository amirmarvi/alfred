"""Daily rules: a quick button with a time ("at": "08:00", optional "days") runs by itself.

Each computer keeps its own rules in its own rituals.json, so every PC can have different ones.
A scheduled run is read-only (see Butler._can_use_tool): nobody is watching when it fires.

Rules of firing, kept simple and predictable:
- once per rule per day, at or after its time;
- a rule first seen after its time today waits for tomorrow (saving a rule never fires it at once);
- if the computer was asleep or Alfred was down, a run up to GRACE late still happens, later ones are skipped.

State: ~/.config/alfredo/schedule.json  {"<name>|<HH:MM>": "2026-12-21" (last run) or "" (seen, not run)}
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable

from .records import DAYS, Records

TICK = 20
GRACE = timedelta(hours=int(os.environ.get("ALFREDO_RULE_GRACE_HOURS", "3")))


def key(rule: dict) -> str:
    return f"{rule['name']}|{rule['at']}"


def due(rules: list[dict], state: dict, now: datetime) -> tuple[list[dict], dict]:
    """(rules to run now, new state). Pure, so it can be tested without a clock."""
    today = now.date().isoformat()
    new, fire = {}, []
    for r in rules:
        if not r.get("at"):
            continue
        k = key(r)
        h, m = map(int, r["at"].split(":"))
        when = now.replace(hour=h, minute=m, second=0, microsecond=0)
        last = state.get(k)
        if last is None:  # a new rule: only from its next time on
            new[k] = today if now >= when else ""
            continue
        new[k] = last
        if last == today or now < when or (r.get("days") and DAYS[now.weekday()] not in r["days"]):
            continue
        new[k] = today
        if now - when <= GRACE:
            fire.append(r)
    return fire, new


class Scheduler:
    def __init__(self, home: Path, records: Records, run: Callable[[dict], Awaitable[None]],
                 changed: Callable[[list[dict]], Awaitable[None]]):
        self.file = home / "schedule.json"
        self.records, self.run, self.changed = records, run, changed
        self._mtime = records.rituals_mtime()

    def _state(self) -> dict:
        try:
            s = json.loads(self.file.read_text())
            return s if isinstance(s, dict) else {}
        except (OSError, ValueError):
            return {}

    async def tick(self, now: datetime | None = None) -> list[dict]:
        rules = self.records.rituals()
        m = self.records.rituals_mtime()
        if m != self._mtime:  # edited in the app or by Alfred: every screen shows the new buttons
            self._mtime = m
            await self.changed(rules)
        state = self._state()
        fire, new = due(rules, state, now or datetime.now())
        if new != state:
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(new, ensure_ascii=False, indent=1))
            tmp.replace(self.file)
        for r in fire:
            await self.run(r)
        return fire

    async def loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # a bad rule must never stop the scheduler
                pass
            await asyncio.sleep(TICK)
