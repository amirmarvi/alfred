"""Reminders: plain alarms with words, no Claude involved, kept in sync across every computer.

A reminder rings at its time on every screen of every linked computer and on the phone, with
Done and Snooze. It costs nothing to fire: the core shows the text itself. (A "daily rule" in
rituals.json is different: it runs Claude, read-only, and reports back. See schedule.py.)

Data, ~/.config/alfredo/reminders.json:
  {"items": {"<id>": Reminder}}
Reminder:
  id        short random id
  text      what to say
  at        epoch seconds of the first (or only) time
  tz        IANA zone of the computer that set it ("Asia/Tehran"): repeats keep that wall clock
  repeat    null, or {"every": "hour|day|week|month|year", "n": 1, "days": ["mon", ...]?, "until": epoch?}
            "days" works with every=day (only those weekdays) and every=week (those weekdays, every n weeks)
  where     null = rings everywhere; else where it makes a sound and shows: "phone" and/or computer ids
  snooze    epoch or null: an extra ring at that time (Snooze sets it)
  done      true once marked done (a repeating one stops; Done on one ring is "acked" instead)
  paused    true: kept, but doesn't ring
  deleted   tombstone, so a delete spreads to the other computers; purged after 30 days
  acked     epoch of the last ring someone marked done (repeating reminders)
  fired     epoch of the last ring any computer delivered (synced, merged by max, never by time)
  origin    {"id", "name"} of the computer that created it
  created, updated  epoch (float); by = computer id of the last edit

Sync (no Claude, no central server): every computer keeps the whole list. Linked computers
(peers.json) swap their lists every SYNC_SECONDS and right after a change. Merging is per
reminder: the newer `updated` wins (ties: the larger computer id), and `fired`/`acked` take the
max of both, so a ring delivered anywhere counts everywhere. Deletes are tombstones.

Ringing: each computer rings what is due and records it in `fired`. Two computers may both ring
the same occurrence a few seconds apart; the phone shows one notification per occurrence
(keyed by reminder id + occurrence time), so you see it once. A one-off reminder whose time
passed while everything was off rings late, marked as missed. A repeating one that is more than
REPEAT_GRACE late skips that ring (a night's worth of "drink water" is no use at breakfast).
After a start, late rings wait for the first sync round, so one computer doesn't re-ring what
another already delivered.
"""
from __future__ import annotations

import asyncio
import calendar
import json
import os
import re
import secrets
import socket
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable
from zoneinfo import ZoneInfo

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
EVERY = ("hour", "day", "week", "month", "year")
TICK = 10
SYNC_SECONDS = int(os.environ.get("ALFREDO_SYNC_SECONDS", "30"))
REPEAT_GRACE = int(os.environ.get("ALFREDO_REMINDER_GRACE_MINUTES", "120")) * 60
LATE = 120  # rings more than this late count as "missed" and wait for the first sync
PURGE_AFTER = 30 * 86400
MAX_ITEMS = 500
_ID = re.compile(r"^[A-Za-z0-9_-]{6,24}$")


def local_zone() -> str:
    """This computer's IANA time zone name (Asia/Tehran), or UTC if it can't be told."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if tz:
        try:
            ZoneInfo(tz)
            return tz
        except Exception:
            pass
    try:
        path = os.path.realpath("/etc/localtime")
        name = path.split("zoneinfo/", 1)[1]
        ZoneInfo(name)
        return name
    except Exception:
        return "UTC"


def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        return ZoneInfo("UTC")


# ---------------------------------------------------------------- when does it ring

def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _at_wall(d: date, start: datetime) -> float:
    """Epoch of the same wall-clock time as `start` on day `d`, in start's zone."""
    return datetime(d.year, d.month, d.day, start.hour, start.minute, start.second, tzinfo=start.tzinfo).timestamp()


def _nth(r: dict, start: datetime, k: int) -> float:
    rep = r["repeat"]
    n, every = rep.get("n", 1), rep["every"]
    if every == "hour":
        return start.timestamp() + k * n * 3600
    if every == "day":
        return _at_wall(start.date() + timedelta(days=k * n), start)
    if every == "week":
        return _at_wall(start.date() + timedelta(days=7 * k * n), start)
    if every == "month":
        return _at_wall(_add_months(start.date(), k * n), start)
    return _at_wall(_add_months(start.date(), 12 * k * n), start)  # year


def _index_near(r: dict, start: datetime, t: float) -> int:
    """An occurrence index whose time is close to t (the callers correct by a step or two)."""
    rep = r["repeat"]
    n, every = rep.get("n", 1), rep["every"]
    if every == "hour":
        return int((t - start.timestamp()) // (n * 3600))
    td = datetime.fromtimestamp(t, start.tzinfo).date()
    if every in ("day", "week"):
        return (td - start.date()).days // (n * (7 if every == "week" else 1))
    months = (td.year - start.year) * 12 + td.month - start.month
    return months // (n * (12 if every == "year" else 1))


def _day_ok(r: dict, start: datetime, d: date) -> bool:
    rep = r["repeat"]
    if DAYS[d.weekday()] not in rep["days"] or d < start.date():
        return False
    n = rep.get("n", 1)
    if rep["every"] == "week":
        week0 = start.date() - timedelta(days=start.weekday())
        return ((d - week0).days // 7) % n == 0
    return (d - start.date()).days % n == 0


def _until_ok(r: dict, t: float) -> bool:
    u = (r.get("repeat") or {}).get("until")
    return not u or t <= u


def last_at_or_before(r: dict, t: float) -> float | None:
    """The latest regular occurrence at or before t (snoozes aside), or None."""
    if t < r["at"]:
        return None
    if not r.get("repeat"):
        return r["at"]
    start = datetime.fromtimestamp(r["at"], _zone(r.get("tz")))
    if r["repeat"].get("days"):
        d = datetime.fromtimestamp(t, start.tzinfo).date()
        for _ in range(7 * r["repeat"].get("n", 1) + 8):
            if d < start.date():
                return None
            when = _at_wall(d, start)
            if when <= t and _day_ok(r, start, d) and _until_ok(r, when):
                return when
            d -= timedelta(days=1)
        return None
    k = max(_index_near(r, start, t) + 1, 0)
    while k >= 0 and _nth(r, start, k) > t:
        k -= 1
    if k < 0:
        return None
    when = _nth(r, start, k)
    if not _until_ok(r, when):  # past its end: the last one inside it
        u = r["repeat"]["until"]
        return last_at_or_before({**r, "repeat": {**r["repeat"], "until": None}}, u) if u >= r["at"] else None
    return when


def next_after(r: dict, t: float) -> float | None:
    """The first regular occurrence strictly after t, or None (a one-off that's past, or past `until`)."""
    if not r.get("repeat"):
        return r["at"] if r["at"] > t else None
    if t < r["at"]:
        first = r["at"]
        if r["repeat"].get("days"):
            start = datetime.fromtimestamp(r["at"], _zone(r.get("tz")))
            if not _day_ok(r, start, start.date()):
                return next_after(r, r["at"])
        return first if _until_ok(r, first) else None
    start = datetime.fromtimestamp(r["at"], _zone(r.get("tz")))
    if r["repeat"].get("days"):
        d = datetime.fromtimestamp(t, start.tzinfo).date()
        for _ in range(7 * r["repeat"].get("n", 1) + 8):
            when = _at_wall(d, start)
            if when > t and _day_ok(r, start, d):
                return when if _until_ok(r, when) else None
            d += timedelta(days=1)
        return None
    k = max(_index_near(r, start, t) - 1, 0)
    while _nth(r, start, k) <= t:
        k += 1
    when = _nth(r, start, k)
    return when if _until_ok(r, when) else None


def ring_due(r: dict, now: float) -> float | None:
    """The occurrence that should be ringing now (regular or snoozed), if any."""
    if r.get("deleted") or r.get("done") or r.get("paused"):
        return None
    occ = last_at_or_before(r, now)
    sn = r.get("snooze")
    if sn and sn <= now and (occ is None or sn > occ):
        occ = sn
    return occ


def upcoming(r: dict, now: float) -> float | None:
    """When it rings next (a pending snooze counts), or None."""
    if r.get("deleted") or r.get("done"):
        return None
    nxt = next_after(r, now)
    sn = r.get("snooze")
    if sn and sn > now and (nxt is None or sn < nxt):
        nxt = sn
    return nxt


def describe_repeat(rep: dict | None) -> str:
    if not rep:
        return ""
    n, every = rep.get("n", 1), rep["every"]
    days = rep.get("days")
    if days and every == "day" and n == 1:
        if days == ["mon", "tue", "wed", "thu", "fri"]:
            base = "weekdays"
        elif days == ["sat", "sun"]:
            base = "weekends"
        else:
            base = ", ".join(d.title() for d in days)
    elif days:
        base = (f"every {n} weeks on " if n > 1 else "every ") + ", ".join(d.title() for d in days)
    else:
        base = f"every {every}" if n == 1 else f"every {n} {every}s"
    if rep.get("until"):
        base += " until " + datetime.fromtimestamp(rep["until"]).strftime("%Y-%m-%d")
    return base


# ---------------------------------------------------------------- cleaning what comes in

def clean_repeat(rep) -> dict | None:
    if not rep:
        return None
    if isinstance(rep, str):
        rep = {"every": rep}
    if not isinstance(rep, dict):
        raise ValueError("repeat must be an object like {\"every\": \"day\"}")
    every = str(rep.get("every", "")).strip().lower().rstrip("s")
    every = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year", "hourly": "hour",
             "weekday": "day"}.get(every, every)
    if every not in EVERY:
        raise ValueError(f"repeat.every must be one of {', '.join(EVERY)}")
    try:
        n = max(1, min(int(rep.get("n") or 1), 1000))
    except (TypeError, ValueError):
        raise ValueError("repeat.n must be a whole number")
    out: dict = {"every": every, "n": n}
    raw_days = rep.get("days") or (["mon", "tue", "wed", "thu", "fri"] if str(rep.get("every", "")).lower().startswith("weekday") else [])
    days = [d for d in DAYS if d in {str(x).strip().lower()[:3] for x in raw_days}]
    if days and every in ("day", "week") and not (every == "day" and n == 1 and len(days) == 7):
        out["days"] = days
    if rep.get("until"):
        out["until"] = float(rep["until"])
    return out


def clean_where(where) -> list[str] | None:
    """null/"all"/everything -> None (everywhere); else a short list of "phone" and computer ids."""
    if where in (None, "", "all", "everywhere") or where == ["all"]:
        return None
    if isinstance(where, str):
        where = [where]
    if not isinstance(where, list):
        raise ValueError('where is a list like ["phone", "pc_..."] or "all"')
    out = []
    for w in where:
        w = str(w).strip()
        if w == "all":
            return None
        if (w == "phone" or (w.startswith("pc_") and _ID.match(w))) and w not in out:
            out.append(w)
    if not out:
        raise ValueError("a reminder has to ring somewhere: the phone or a computer")
    return out[:12]


def clean_text(text) -> str:
    t = " ".join(str(text or "").split())[:300]
    if not t:
        raise ValueError("a reminder needs some words")
    return t


def parse_when(value, tz: str, now: float | None = None) -> float:
    """Epoch seconds from: an epoch number, an ISO date-time (local to tz unless it has an offset),
    "HH:MM" (today, or tomorrow if that's past), or {"in_minutes": N}."""
    now = time.time() if now is None else now
    if isinstance(value, dict) and value.get("in_minutes") is not None:
        return now + float(value["in_minutes"]) * 60
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    s = str(value or "").strip()
    if not s:
        raise ValueError("a reminder needs a time")
    if re.fullmatch(r"\d{9,11}(\.\d+)?", s):
        return float(s)
    zone = _zone(tz)
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m:
        today = datetime.fromtimestamp(now, zone)
        when = today.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
        if when.timestamp() <= now:
            when = (when + timedelta(days=1)).replace(hour=int(m[1]), minute=int(m[2]))
            when = datetime(when.year, when.month, when.day, int(m[1]), int(m[2]), tzinfo=zone)
        return when.timestamp()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        raise ValueError(f"can't read the time {s!r}: use ISO like 2026-12-21T21:00, or HH:MM")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zone)
    return dt.timestamp()


def _better(a: dict, b: dict) -> dict:
    """The newer of two copies of one reminder; fired/acked take the max of both."""
    ka = (a.get("updated", 0), a.get("by", ""))
    kb = (b.get("updated", 0), b.get("by", ""))
    win = dict(a if ka >= kb else b)
    for f in ("fired", "acked"):
        v = max(a.get(f) or 0, b.get(f) or 0)
        win[f] = v or None
    return win


def merge(mine: dict[str, dict], theirs: dict[str, dict]) -> tuple[dict[str, dict], bool]:
    """(merged list, whether mine changed)."""
    out, changed = dict(mine), False
    for rid, r in theirs.items():
        if not isinstance(r, dict) or not _ID.match(str(rid)) or r.get("id") != rid:
            continue
        try:
            r = _sane(r)
        except (ValueError, TypeError, KeyError):
            continue
        cur = out.get(rid)
        new = _better(cur, r) if cur else r
        if new != cur:
            out[rid], changed = new, True
    return out, changed


def _sane(r: dict) -> dict:
    """A reminder from another computer, checked field by field (never trust the wire)."""
    out = {"id": str(r["id"]), "text": clean_text(r.get("text") or "(deleted)"), "at": float(r["at"]),
           "tz": str(r.get("tz") or "UTC")[:64], "repeat": clean_repeat(r.get("repeat")),
           "where": clean_where(r.get("where")),
           "snooze": float(r["snooze"]) if r.get("snooze") else None,
           "done": bool(r.get("done")), "paused": bool(r.get("paused")), "deleted": bool(r.get("deleted")),
           "acked": float(r["acked"]) if r.get("acked") else None, "fired": float(r["fired"]) if r.get("fired") else None,
           "origin": {"id": str((r.get("origin") or {}).get("id", ""))[:40], "name": str((r.get("origin") or {}).get("name", ""))[:60]},
           "created": float(r.get("created") or 0), "updated": float(r.get("updated") or 0), "by": str(r.get("by", ""))[:40]}
    _zone(out["tz"])
    return out


# ---------------------------------------------------------------- the store and the bell

Ring = Callable[[dict, float, float], Awaitable[None]]  # (reminder, occurrence, seconds late)


class Reminders:
    def __init__(self, home: Path, ring: Ring, changed: Callable[[], Awaitable[None]] | None = None):
        self.file = home / "reminders.json"
        self.ident_file = home / "computer.json"
        self.ring, self.changed = ring, changed
        self.known: Callable[[], list[dict]] = lambda: []  # the linked computers, set by the server
        self._lock = threading.Lock()
        self.me = self._identity()
        self.tz = local_zone()
        self.items: dict[str, dict] = self._load()
        self.synced = asyncio.Event()  # set after the first sync round (or at once with no peers)
        self.dirty = asyncio.Event()   # a local change: sync now rather than at the next round

    # ---- identity: which computer is this ----
    def _identity(self) -> dict:
        try:
            me = json.loads(self.ident_file.read_text())
            if _ID.match(me.get("id", "")):
                return me
        except (OSError, ValueError):
            pass
        me = {"id": "pc_" + secrets.token_hex(6), "name": socket.gethostname().split(".")[0]}
        _write(self.ident_file, me)
        return me

    # ---- storage ----
    def _load(self) -> dict[str, dict]:
        try:
            raw = json.loads(self.file.read_text()).get("items", {})
        except (OSError, ValueError, AttributeError):
            return {}
        out = {}
        for rid, r in raw.items():
            try:
                out[rid] = _sane(r)
            except (ValueError, TypeError, KeyError):
                pass
        return out

    def save(self) -> None:
        now = time.time()
        with self._lock:
            for rid, r in list(self.items.items()):  # forget tombstones and long-finished ones
                if r["deleted"] and now - r["updated"] > PURGE_AFTER:
                    del self.items[rid]
            _write(self.file, {"items": self.items})

    async def _touched(self) -> None:
        self.save()
        self.dirty.set()
        if self.changed:
            await self.changed()

    # ---- what the screens and Claude see ----
    def public(self, r: dict, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        nxt = upcoming(r, now)
        last = r.get("fired")
        rang = bool(last and (not r.get("acked") or r["acked"] < last))
        state = ("done" if r["done"] else "paused" if r["paused"] else
                 "ringing" if rang else "waiting" if nxt else "over")
        return {"id": r["id"], "text": r["text"], "at": r["at"], "tz": r["tz"], "repeat": r["repeat"], "where": r.get("where"),
                "where_label": self.where_label(r.get("where")),
                "repeat_label": describe_repeat(r["repeat"]), "next": nxt, "snooze": r["snooze"],
                "last_rang": last, "state": state, "done": r["done"], "paused": r["paused"],
                "from": r["origin"].get("name") or "", "created": r["created"], "updated": r["updated"]}

    def computers(self) -> list[dict]:
        """Every computer a reminder can ring on: this one, then the linked ones."""
        return [self.me] + [c for c in self.known() if c.get("id") != self.me["id"]]

    def where_label(self, where: list[str] | None) -> str:
        if not where:
            return "everywhere"
        names = {c["id"]: c.get("name") or c["id"] for c in self.computers()}
        return ", ".join("phone" if w == "phone" else names.get(w, "another computer") for w in where)

    def resolve_where(self, where) -> list[str] | None:
        """Names as people say them ("phone", "the Mac", "linux", "all") -> clean ids."""
        if isinstance(where, str):
            where = [x for x in re.split(r"\s*(?:,|\band\b|\+)\s*", where) if x]
        if not isinstance(where, list):
            return clean_where(where)
        out = []
        for w in where:
            k = str(w).strip().lower().removeprefix("the ").strip()
            if k in ("all", "everywhere", "every computer and the phone"):
                return None
            if k in ("phone", "my phone", "mobile", "android", "گوشی", "موبایل"):
                out.append("phone"); continue
            if k in ("here", "this computer", "this one"):
                out.append(self.me["id"]); continue
            hit = [c["id"] for c in self.computers() if k == c["id"].lower() or k in (c.get("name") or "").lower()
                   or (k in ("mac", "macbook") and "mac" in (c.get("name") or "").lower())]
            if not hit:
                raise ValueError(f"no computer called {w!r}; linked: " + ", ".join(c.get("name") or c["id"] for c in self.computers()))
            out += hit[:1]
        return clean_where(out)

    def listing(self, include_done: bool = True) -> list[dict]:
        now = time.time()
        rows = [self.public(r, now) for r in self.items.values() if not r["deleted"]]
        if not include_done:
            rows = [x for x in rows if x["state"] != "done"]
        order = {"ringing": 0, "waiting": 1, "paused": 2, "over": 3, "done": 4}
        return sorted(rows, key=lambda x: (order[x["state"]], x["next"] or x["last_rang"] or x["at"]))

    def get(self, rid: str) -> dict:
        r = self.items.get(rid)
        if not r or r["deleted"]:
            raise KeyError(rid)
        return r

    # ---- changes (from the app, the phone's notification, or Claude's tools) ----
    def _stamp(self, r: dict) -> None:
        r["updated"] = max(time.time(), r.get("updated", 0) + 0.001)
        r["by"] = self.me["id"]

    async def add(self, text, when, repeat=None, tz: str | None = None, where=None) -> dict:
        now = time.time()
        active = sum(1 for r in self.items.values() if not r["deleted"])
        if active >= MAX_ITEMS:
            raise ValueError(f"already {MAX_ITEMS} reminders; delete some first")
        tz = tz or self.tz
        at = parse_when(when, tz, now)
        r = {"id": "r" + secrets.token_urlsafe(8).replace("-", "x").replace("_", "y"), "text": clean_text(text),
             "at": at, "tz": tz, "repeat": clean_repeat(repeat), "where": clean_where(where), "snooze": None, "done": False, "paused": False,
             "deleted": False, "acked": None, "fired": None, "origin": {"id": self.me["id"], "name": self.me["name"]},
             "created": now}
        if r["repeat"] and at < now - 60:  # a repeating one set "from earlier": start from the next time
            r["fired"] = last_at_or_before(r, now)
        self._stamp(r)
        self.items[r["id"]] = r
        await self._touched()
        return r

    async def put(self, rid: str, text: str, at: float, tz: str) -> dict:
        """A reminder with an id of the caller's choosing (crew.py: one bell per task, the same id on every computer)."""
        if not _ID.match(rid):
            raise ValueError("not a reminder id")
        now = time.time()
        r = {"id": rid, "text": clean_text(text), "at": float(at), "tz": tz, "repeat": None, "where": None, "snooze": None,
             "done": False, "paused": False, "deleted": False, "acked": None, "fired": None,
             "origin": {"id": self.me["id"], "name": self.me["name"]}, "created": now}
        self._stamp(r)
        self.items[rid] = r
        await self._touched()
        return r

    async def update(self, rid: str, fields: dict) -> dict:
        r = dict(self.get(rid))
        if "text" in fields:
            r["text"] = clean_text(fields["text"])
        if "tz" in fields and fields["tz"]:
            _zone(str(fields["tz"]))
            r["tz"] = str(fields["tz"])
        if "repeat" in fields:
            r["repeat"] = clean_repeat(fields["repeat"])
        if fields.get("at") is not None:
            r["at"] = parse_when(fields["at"], r["tz"])
            r["done"], r["snooze"] = False, None
            now = time.time()
            # a new time: forget earlier rings so it rings at the new time, but not for times already past
            r["fired"] = r["acked"] = None
            if r["repeat"] and r["at"] < now - 60:
                r["fired"] = r["acked"] = last_at_or_before(r, now)
        if "where" in fields:
            r["where"] = clean_where(fields["where"])
        if "paused" in fields:
            r["paused"] = bool(fields["paused"])
        if "done" in fields:
            r["done"] = bool(fields["done"])
        self._stamp(r)
        self.items[rid] = r
        await self._touched()
        return r

    async def done(self, rid: str, occurrence: float | None = None) -> dict:
        """Done: a one-off is finished; a repeating one just quiets the ring that's showing."""
        r = dict(self.get(rid))
        if r["repeat"]:
            r["acked"] = max(r.get("acked") or 0, occurrence or r.get("fired") or time.time())
            r["snooze"] = None
        else:
            r["done"], r["snooze"] = True, None
            r["acked"] = max(r.get("acked") or 0, r.get("fired") or r["at"])
        self._stamp(r)
        self.items[rid] = r
        await self._touched()
        return r

    async def snooze(self, rid: str, minutes: float) -> dict:
        minutes = max(1.0, min(float(minutes), 7 * 24 * 60))
        r = dict(self.get(rid))
        r["snooze"] = time.time() + minutes * 60
        r["done"] = False
        r["acked"] = max(r.get("acked") or 0, r.get("fired") or 0) or None  # the ring showing now is handled
        self._stamp(r)
        self.items[rid] = r
        await self._touched()
        return r

    async def delete(self, rid: str) -> None:
        r = dict(self.get(rid))
        r.update(deleted=True, snooze=None)
        self._stamp(r)
        self.items[rid] = r
        await self._touched()

    # ---- syncing with the other computers ----
    def wire(self) -> dict:
        return {"from": self.me, "items": self.items}

    async def take(self, theirs: dict) -> bool:
        """Merge another computer's list into this one. True if anything changed here."""
        items = theirs.get("items") if isinstance(theirs, dict) else None
        if not isinstance(items, dict):
            return False
        merged, changed = merge(self.items, items)
        if changed:
            self.items = merged
            self.save()
            if self.changed:
                await self.changed()
        return changed

    # ---- the bell ----
    async def tick(self, now: float | None = None) -> list[tuple[str, float]]:
        now = time.time() if now is None else now
        rang, moved = [], False
        for r in list(self.items.values()):
            occ = ring_due(r, now)
            if occ is None or occ <= (r.get("fired") or 0):
                continue
            w = r.get("where")
            if w and "phone" not in w and self.me["id"] not in w:
                continue  # it's for another computer only: leave it (and its "fired") to that one
            late = now - occ
            if late > LATE and not self.synced.is_set():
                continue  # maybe another computer already rang it: ask them first
            r["fired"], moved = occ, True
            if r["repeat"] and late > REPEAT_GRACE and occ != r.get("snooze"):
                continue  # far too late for a repeating one: skip this ring quietly
            rang.append((r["id"], occ))
            try:
                await self.ring(self.public(r, now), occ, late)
            except Exception as e:  # one bad ring must never stop the bell
                print(f"[alfred reminders] ring failed: {e!r}", flush=True)
        if moved:
            self.save()
            self.dirty.set()  # tell the others it rang, so they don't ring it late
        if rang and self.changed:
            await self.changed()
        return rang

    async def loop(self) -> None:
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[alfred reminders] {e!r}", flush=True)
            await asyncio.sleep(TICK)


def _write(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(path)
