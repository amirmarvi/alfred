"""Calendar & Focus awareness for Alfred (stdlib only: ICS/iCal feeds + macOS Calendar.app).

Supports:
- Any private iCal (.ics) feed URL (Google Calendar, iCloud, Nextcloud, Outlook, Fastmail)
  stored in HOME/calendar.json (mode 0600; URLs masked in public responses since secret ICS
  links act like bearer tokens!).
- Optional native macOS Calendar.app read via osascript.
- Manual Focus / Do-Not-Disturb timer ("Focus for 90 minutes") + automatic in-meeting detection.
- Contributes today's agenda & next event directly into Alfred's morning briefing.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from .release import _tls

CACHE_TTL = 300  # refresh remote ICS feeds at most every 5 minutes
MAX_ICS_BYTES = 5 * 1024 * 1024
WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def _local_tz():
    return datetime.now().astimezone().tzinfo or timezone.utc


def _unfold_ics(text: str) -> list[str]:
    """RFC 5545 line unfolding (CRLF/LF followed by a single space or tab)."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _unescape_ics(s: str) -> str:
    return s.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\").strip()


def _parse_dt(val: str, params: dict[str, str], local_tz) -> tuple[datetime, bool]:
    """Parse an ICS DTSTART/DTEND value -> (aware datetime in local_tz, all_day)."""
    v = val.strip()
    if len(v) == 8 and v.isdigit():
        d = datetime.strptime(v, "%Y%m%d").date()
        return datetime.combine(d, dtime.min, tzinfo=local_tz), True
    if v.endswith("Z"):
        dt = datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        return dt.astimezone(local_tz), False
    dt = datetime.strptime(v[:15], "%Y%m%dT%H%M%S")
    tzid = params.get("TZID", "").strip('"')
    if tzid:
        try:
            return dt.replace(tzinfo=ZoneInfo(tzid)).astimezone(local_tz), False
        except Exception:
            pass
    return dt.replace(tzinfo=local_tz), False


def _expand_rrule(start: datetime, end: datetime, rrule: str, win_start: datetime, win_end: datetime) -> list[tuple[datetime, datetime]]:
    """Expand common DAILY and WEEKLY RRULEs into occurrences intersecting [win_start, win_end]."""
    parts = dict(p.split("=", 1) for p in rrule.split(";") if "=" in p)
    freq = parts.get("FREQ", "").upper()
    if freq not in ("DAILY", "WEEKLY"):
        return [(start, end)] if end >= win_start and start <= win_end else []
    interval = max(1, int(parts.get("INTERVAL", "1") or "1"))
    dur = end - start
    until: datetime | None = None
    if "UNTIL" in parts:
        try:
            until, _ = _parse_dt(parts["UNTIL"], {}, start.tzinfo)
        except ValueError:
            until = None
    count = int(parts["COUNT"]) if parts.get("COUNT", "").isdigit() else None
    byday = [WEEKDAYS[d[-2:]] for d in parts.get("BYDAY", "").split(",") if d[-2:] in WEEKDAYS]

    cap_end = min(win_end, until) if until else win_end
    if start > cap_end:
        return []

    out: list[tuple[datetime, datetime]] = []
    seen = 0
    if freq == "DAILY":
        cur = start
        if cur < win_start - dur and count is None:
            skip = max(0, ((win_start - dur - cur).days // interval) - 1)
            cur = cur + timedelta(days=skip * interval)
        while cur <= cap_end and len(out) < 200:
            seen += 1
            if count is not None and seen > count:
                break
            if cur + dur >= win_start:
                out.append((cur, cur + dur))
            cur += timedelta(days=interval)
    else:
        days = sorted(set(byday)) if byday else [start.weekday()]
        week0 = start - timedelta(days=start.weekday())
        w_idx = 0
        if week0 < win_start - timedelta(days=7) and count is None:
            w_idx = max(0, ((win_start - week0).days // (7 * interval)) - 1)
        while len(out) < 200:
            w_base = week0 + timedelta(weeks=w_idx * interval)
            if w_base > cap_end + timedelta(days=7):
                break
            for wd in days:
                occ = w_base + timedelta(days=wd)
                occ = occ.replace(hour=start.hour, minute=start.minute, second=start.second)
                if occ < start:
                    continue
                seen += 1
                if count is not None and seen > count:
                    return out
                if occ > cap_end:
                    return out
                if occ + dur >= win_start:
                    out.append((occ, occ + dur))
            w_idx += 1
    return out


def parse_ics(text: str, win_start: datetime, win_end: datetime, source: str = "") -> list[dict[str, Any]]:
    """Extract non-cancelled VEVENTs intersecting [win_start, win_end] from an ICS string."""
    tz = win_start.tzinfo or _local_tz()
    events: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    for line in _unfold_ics(text):
        if line == "BEGIN:VEVENT":
            cur = {"params": {}}
            continue
        if line == "END:VEVENT" and cur is not None:
            if cur.get("STATUS", "").upper() != "CANCELLED" and "DTSTART" in cur:
                try:
                    start, all_day = _parse_dt(cur["DTSTART"], cur["params"].get("DTSTART", {}), tz)
                    if "DTEND" in cur:
                        end, _ = _parse_dt(cur["DTEND"], cur["params"].get("DTEND", {}), tz)
                    else:
                        end = start + (timedelta(days=1) if all_day else timedelta(hours=1))
                    if end <= start:
                        end = start + timedelta(minutes=30)
                    rrule = cur.get("RRULE", "")
                    occs = _expand_rrule(start, end, rrule, win_start, win_end) if rrule else (
                        [(start, end)] if end >= win_start and start <= win_end else []
                    )
                    busy = not all_day and cur.get("TRANSP", "").upper() != "TRANSPARENT"
                    for s, e in occs:
                        events.append({
                            "title": _unescape_ics(cur.get("SUMMARY", "(No title)"))[:200],
                            "start": s.timestamp(),
                            "end": e.timestamp(),
                            "all_day": all_day,
                            "busy": busy,
                            "location": _unescape_ics(cur.get("LOCATION", ""))[:200],
                            "source": source,
                        })
                except ValueError:
                    pass
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        left, _, val = line.partition(":")
        parts = left.split(";")
        key = parts[0].upper()
        if key in ("DTSTART", "DTEND", "SUMMARY", "LOCATION", "STATUS", "TRANSP", "RRULE"):
            cur[key] = val
            if len(parts) > 1:
                cur["params"][key] = dict(p.split("=", 1) for p in parts[1:] if "=" in p)

    return events


def _mask_url(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}/…" if p.netloc else "…"


async def _fetch_macos_events(win_start: datetime, win_end: datetime) -> list[dict[str, Any]]:
    """Read upcoming events from macOS Calendar.app (optional, only when enabled on darwin)."""
    if sys.platform != "darwin":
        return []
    days = max(1, min(7, int((win_end - win_start).total_seconds() // 86400) + 1))
    script = (
        'on run argv\n'
        '  set dCount to (item 1 of argv as integer)\n'
        '  set sDate to (current date) - (time of (current date))\n'
        '  set eDate to sDate + (dCount * days)\n'
        '  set outLines to {}\n'
        '  tell application "Calendar"\n'
        '    repeat with c in calendars\n'
        '      try\n'
        '        set evs to (every event of c whose start date >= sDate and start date <= eDate)\n'
        '        repeat with e in evs\n'
        '          set end of outLines to (summary of e) & tab & ((start date of e) as «class isot» as string) & tab & ((end date of e) as «class isot» as string) & tab & (allday event of e as string) & tab & (name of c)\n'
        '        end repeat\n'
        '      end try\n'
        '    end repeat\n'
        '  end tell\n'
        '  set AppleScript\'s text item delimiters to linefeed\n'
        '  return outLines as string\n'
        'end run'
    )
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript", "-e", script, "--", str(days),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out_b, _ = await asyncio.wait_for(proc.communicate(), 12.0)
    except (OSError, asyncio.TimeoutError):
        return []
    if proc.returncode != 0 or not out_b:
        return []
    tz = _local_tz()
    out: list[dict[str, Any]] = []
    for ln in out_b.decode("utf-8", "replace").splitlines():
        cols = ln.split("\t")
        if len(cols) < 5:
            continue
        title, s_iso, e_iso, allday_s, cname = cols[:5]
        try:
            sdt = datetime.fromisoformat(s_iso).replace(tzinfo=tz)
            edt = datetime.fromisoformat(e_iso).replace(tzinfo=tz)
        except ValueError:
            continue
        all_day = allday_s.strip().lower() == "true"
        out.append({
            "title": title.strip()[:200],
            "start": sdt.timestamp(),
            "end": edt.timestamp(),
            "all_day": all_day,
            "busy": not all_day,
            "location": "",
            "source": cname.strip() or "Calendar",
        })
    return out


class CalendarHub:
    """Manages ICS feeds, optional macOS Calendar sync, and Focus / DND state."""

    def __init__(self, home: Path):
        self.home = home
        self.file = home / "calendar.json"
        self.feeds: list[dict[str, Any]] = []
        self.use_macos: bool = False
        self.focus_until: float = 0.0
        self.focus_reason: str = ""
        self._cache: list[dict[str, Any]] = []
        self._cache_at: float = 0.0
        self._errors: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.file.exists():
            return
        try:
            raw = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(raw, dict):
            self.feeds = [f for f in raw.get("feeds") or [] if isinstance(f, dict) and f.get("url")]
            self.use_macos = bool(raw.get("use_macos", False))
            self.focus_until = float(raw.get("focus_until") or 0.0)
            self.focus_reason = str(raw.get("focus_reason") or "")[:160]

    def _save(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "feeds": self.feeds,
                "use_macos": self.use_macos,
                "focus_until": self.focus_until,
                "focus_reason": self.focus_reason,
            }, indent=2, ensure_ascii=False))
        tmp.replace(self.file)

    # ---- feed & focus management ----
    def add_feed(self, name: str, url: str) -> dict[str, Any]:
        u = str(url or "").strip()
        p = urlparse(u)
        if p.scheme not in ("http", "https") or not p.netloc:
            raise ValueError("Calendar feed must be an http:// or https:// .ics URL.")
        label = str(name or p.netloc).strip()[:60] or "Calendar"
        item = {"id": "cal_" + secrets.token_hex(4), "name": label, "url": u, "enabled": True}
        self.feeds.append(item)
        self._cache_at = 0.0
        self._save()
        return {"id": item["id"], "name": item["name"], "url_masked": _mask_url(u), "enabled": True}

    def remove_feed(self, fid: str) -> None:
        before = len(self.feeds)
        self.feeds = [f for f in self.feeds if f["id"] != fid]
        if len(self.feeds) == before:
            raise KeyError(fid)
        self._errors.pop(fid, None)
        self._cache_at = 0.0
        self._save()

    def set_macos(self, enabled: bool) -> None:
        self.use_macos = bool(enabled)
        self._cache_at = 0.0
        self._save()

    def set_focus(self, minutes: int = 0, reason: str = "", clear: bool = False) -> dict[str, Any]:
        if clear or minutes <= 0:
            self.focus_until, self.focus_reason = 0.0, ""
        else:
            mins = max(1, min(int(minutes), 24 * 60))
            self.focus_until = time.time() + mins * 60
            self.focus_reason = str(reason or "Focus mode").strip()[:160]
        self._save()
        return self.focus_state()

    def focus_state(self) -> dict[str, Any]:
        now = time.time()
        manual = self.focus_until > now
        current = next((e for e in self._cache if e.get("busy") and e["start"] <= now < e["end"]), None)
        return {
            "active": manual or bool(current),
            "manual": manual,
            "until": int(self.focus_until) if manual else (int(current["end"]) if current else None),
            "reason": self.focus_reason if manual else (f"In meeting: {current['title']}" if current else ""),
            "in_meeting": bool(current),
            "current_event": current,
        }

    # ---- reading events ----
    def _fetch_ics_sync(self, url: str) -> str:
        req = urllib.request.Request(url, headers={"User-Agent": "Alfred-Calendar/1.0"})
        with urllib.request.urlopen(req, timeout=15, context=_tls()) as r:  # noqa: S310
            return r.read(MAX_ICS_BYTES).decode("utf-8", "replace")

    async def refresh(self, days: int = 7, force: bool = False) -> list[dict[str, Any]]:
        now = time.time()
        if not force and self._cache_at and (now - self._cache_at) < CACHE_TTL:
            return self._cache
        tz = _local_tz()
        today = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        win_start = today - timedelta(hours=1)
        win_end = today + timedelta(days=max(1, min(days, 14)))
        events: list[dict[str, Any]] = []

        for f in list(self.feeds):
            if not f.get("enabled", True):
                continue
            try:
                raw = await asyncio.to_thread(self._fetch_ics_sync, f["url"])
                events.extend(parse_ics(raw, win_start, win_end, source=f["name"]))
                self._errors.pop(f["id"], None)
            except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
                self._errors[f["id"]] = str(getattr(exc, "reason", exc))[:200]

        if self.use_macos and sys.platform == "darwin":
            events.extend(await _fetch_macos_events(win_start, win_end))

        events.sort(key=lambda e: (e["start"], e["title"].lower()))
        self._cache = events
        self._cache_at = now
        return events

    async def upcoming(self, days: int = 1, force: bool = False) -> list[dict[str, Any]]:
        days = max(1, min(int(days or 1), 14))
        all_ev = await self.refresh(days=max(days, 7), force=force)
        tz = _local_tz()
        now = time.time()
        end_ts = (datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=days)).timestamp()
        return [e for e in all_ev if e["end"] >= now - 60 and e["start"] < end_ts]

    def brief(self) -> str:
        """One short sentence for the morning briefing from the cached events."""
        tz = _local_tz()
        now = time.time()
        end_today = (datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
        today = [e for e in self._cache if e["end"] > now and e["start"] < end_today]
        if not today:
            return ""
        nxt = today[0]
        when = "all day" if nxt["all_day"] else time.strftime("%H:%M", time.localtime(nxt["start"]))
        if len(today) == 1:
            return f"Calendar: 1 event left today — {nxt['title']} ({when})."
        return f"Calendar: {len(today)} events left today; next is {nxt['title']} at {when}."

    async def public(self, force: bool = False) -> dict[str, Any]:
        events = await self.upcoming(days=3, force=force)
        return {
            "feeds": [
                {"id": f["id"], "name": f["name"], "url_masked": _mask_url(f["url"]),
                 "enabled": bool(f.get("enabled", True)), "error": self._errors.get(f["id"], "")}
                for f in self.feeds
            ],
            "macos_available": sys.platform == "darwin",
            "use_macos": self.use_macos,
            "focus": self.focus_state(),
            "events": events[:30],
        }
