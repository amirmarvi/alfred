"""The coach (menu: My day, ui/atlas.js): one main thing a day and two small ones, focus sessions, a short look back.

Plain rules, no AI and no cost: what's late, due, begun, important, and the next step of the projects on the map (atlas.py),
each with its reason in words. The person decides; Alfred only proposes. It never watches the screen or the programs, keeps no
score and no streaks, and doesn't blame. A task put off three times gets one question: smaller, another time, or let it go?

HOME/coach.json (0600): {on, evening, weekday, days: {date: {items: [{id, title, big, state, why}], reviewed}}, slips, session, sessions}
"""
from __future__ import annotations

import asyncio
import datetime
import json
import os
import re
import time
from pathlib import Path

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PUT_OFF = 3     # times a task may move to another day before the question
QUIET = 14      # days without a change after which a project counts as quiet
KEEP = 60       # days of plans that are remembered


class CoachError(ValueError):
    """Something to tell the person, in words."""


def today() -> str:
    return datetime.date.today().isoformat()


def ago(days: int) -> str:
    return "yesterday" if days == 1 else f"{days} days ago"


class Coach:
    """board: board.Board, atlas: atlas.Atlas, focus(minutes, reason, clear): the calendar's focus mode, alert: Butler.alert."""

    def __init__(self, home: Path, board, atlas, focus, alert, broadcast, calendar=None, reminders=None, radar=None):
        self.file, self.board, self.atlas, self.focus, self.alert, self.broadcast = home / "coach.json", board, atlas, focus, alert, broadcast
        self.calendar, self.reminders, self.radar = calendar, reminders, radar
        self.held = 0  # notifications focus kept back since the session began (server._push_quietly counts)
        try:
            d = json.loads(self.file.read_text())
            d = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            d = {}
        self.d = {"on": True, "evening": "18:00", "weekday": "thu", "days": {}, "slips": {}, "session": None, "sessions": [], "told": ""} | d

    def _save(self) -> None:
        self.d["days"] = dict(sorted(self.d["days"].items())[-KEEP:])
        self.d["sessions"] = self.d["sessions"][-300:]
        tmp = self.file.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
            json.dump(self.d, out, ensure_ascii=False)
        tmp.replace(self.file)

    async def _changed(self) -> dict:
        self._save()
        await self.broadcast({"type": "coach"})
        return self.view()

    # ---------------------------------------------------------------- what to do today
    def _cards(self) -> dict[str, dict]:
        """Open and lately finished tasks that are the person's to do."""
        return {c["id"]: c for c in self.board.cards() if not (c["src"] == "crew" and (c.get("who") or "").strip())}

    def suggest(self, most: int = 6) -> list[dict]:
        """The best things to do now, each with the reason a person would give."""
        now, out = datetime.date.today(), []
        before = {i["id"] for i in self._yesterday() if i["state"] in ("open", "moved")}
        for c in self._cards().values():
            if c["col"] == "done":
                continue
            score, why = 0, []
            if c.get("due"):
                left = (datetime.date.fromisoformat(c["due"]) - now).days
                if left < 0:
                    score, why = 60 + min(-left, 10), [f"it was due {ago(-left)}"]
                elif left == 0:
                    score, why = 55, ["it's due today"]
                elif left <= 3:
                    score, why = 32 - left * 4, ["it's due tomorrow" if left == 1 else f"it's due in {left} days"]
            if c.get("priority") in ("urgent", "high", "highest"):
                score += 14 if c["priority"] == "high" else 26
                why.append("you marked it urgent" if c["priority"] != "high" else "it's important")
            if c["col"] == "doing":
                score += 18
                why.append("you've begun it")
            if c["id"] in before:
                score += 12
                why.append("it was on yesterday's list")
            out.append({"id": c["id"], "title": c["title"], "score": score + 1, "why": " and ".join(why[:2]) or "it's on your board", "project": c.get("project") or "", "src": c["src"]})
        for p in self.atlas.maps.values():
            step = p.get("next") or {}
            if p.get("state") == "paused" or not step.get("text") or (p.get("next_task") or {}).get("text") == step["text"]:
                continue
            quiet = self._quiet(p)
            out.append({"id": f"next:{p['id']}", "title": step["text"], "score": 22 if quiet < QUIET else 16,
                        "why": f"it's the next step of {p['name']}" + (f", quiet for {quiet} days" if quiet >= QUIET else ""), "project": p["name"], "src": "map"})
        out.sort(key=lambda x: -x["score"])
        rows, seen = [], {}
        for x in out:  # not three things of one project while others wait
            if x["project"] and seen.get(x["project"], 0) >= 2:
                continue
            seen[x["project"]] = seen.get(x["project"], 0) + 1
            rows.append(x)
        return rows[:most]

    def _quiet(self, p: dict) -> int:
        last = max((p.get("facts") or {}).get("last", 0), 0 if p.get("folder") else p.get("read", 0), 0 if p.get("folder") else p.get("made", 0))
        return int((time.time() - last) // 86400) if last else 0

    def _yesterday(self) -> list[dict]:
        before = [d for d in sorted(self.d["days"]) if d < today()]
        return self.d["days"][before[-1]]["items"] if before else []

    def _day(self) -> dict | None:
        """Today's plan, with what the board says about it by now."""
        day = self.d["days"].get(today())
        if day:
            cards = self._cards()
            for i in day["items"]:
                c = cards.get(i["id"])
                i["external"] = not bool(re.fullmatch(r"T-\d+", str(i["id"])))
                if c and i["state"] in ("open", "done"):
                    i["state"], i["title"] = "done" if c["col"] == "done" or i["state"] == "done" and c["src"] != "mine" else "open", c["title"]
        return day

    async def _resolve_entry(self, x, cards: dict[str, dict]) -> tuple[dict, str]:
        key = str(x.get("id") or "") if isinstance(x, dict) else ""
        title = " ".join(str(x.get("title") if isinstance(x, dict) else x or "").split())[:200]
        why = str(x.get("why") or "")[:200] if isinstance(x, dict) else ""
        key = key or next((f"next:{p['id']}" for p in self.atlas.maps.values() if title and (p.get("next") or {}).get("text") == title and (p.get("next_task") or {}).get("text") != title), "")
        if key.startswith("next:"):
            p = self.atlas.one(key[5:])
            why = why or f"the next step of {p['name']}"
            c = await self.atlas.to_task(p["id"], what=(p.get("next") or {}).get("text") or title)
        elif key:
            c = cards.get(key)
            if not c:
                raise CoachError("That task isn't on the board any more.")
        elif title:
            c = await self.board.add(title)
        else:
            raise CoachError("Choose at least one thing.")
        return c, why

    async def plan(self, items: list) -> dict:
        """The day as the person wants it: up to three open items (first is main), preserving anything already finished today."""
        cards, rows = self._cards(), []
        prev_done = [dict(i, big=False) for i in (self._day() or {}).get("items", []) if i.get("state") == "done"]
        for x in (items or [])[:3]:
            if isinstance(x, dict) and not x.get("id") and not str(x.get("title") or "").strip():
                continue
            if not isinstance(x, dict) and not str(x or "").strip():
                continue
            c, why = await self._resolve_entry(x, cards)
            if all(r["id"] != c["id"] for r in rows):
                rows.append({"id": c["id"], "title": c["title"], "big": not rows, "state": "done" if c["col"] == "done" else "open", "why": why,
                             "external": not bool(re.fullmatch(r"T-\d+", str(c["id"])))})
        if not rows:
            raise CoachError("Choose at least one thing.")
        # Keep items already finished earlier today so editing today's list never erases completed work.
        for done_item in prev_done:
            if all(r["id"] != done_item["id"] for r in rows):
                rows.append(done_item)
        self.d["days"][today()] = {"items": rows, "reviewed": False}
        return await self._changed()

    async def add_item(self, iid: str = "", title: str = "", why: str = "") -> dict:
        """Add one item to today's list without wiping existing/done items (up to 3 open items)."""
        day = self.d["days"].setdefault(today(), {"items": [], "reviewed": False})
        open_count = sum(1 for i in day["items"] if i["state"] == "open")
        if open_count >= 3:
            raise CoachError("Three open items is enough for one day. Finish or swap one first.")
        c, auto_why = await self._resolve_entry({"id": iid, "title": title, "why": why}, self._cards())
        if any(i["id"] == c["id"] for i in day["items"]):
            return self.view()
        has_big = any(i.get("big") and i["state"] == "open" for i in day["items"])
        day["items"].append({"id": c["id"], "title": c["title"], "big": not has_big, "state": "done" if c["col"] == "done" else "open",
                             "why": auto_why, "external": not bool(re.fullmatch(r"T-\d+", str(c["id"])))})
        day["reviewed"] = False
        return await self._changed()

    async def remove_item(self, iid: str) -> dict:
        """Remove an open item from today's list (stays on the board)."""
        day = self._day()
        if not day:
            raise CoachError("There's no list for today yet.")
        before = len(day["items"])
        day["items"] = [i for i in day["items"] if i["id"] != iid]
        if len(day["items"]) == before:
            raise CoachError("That isn't on today's list.")
        if day["items"] and not any(i.get("big") and i["state"] == "open" for i in day["items"]):
            for i in day["items"]:
                if i["state"] == "open":
                    i["big"] = True
                    break
        if not day["items"]:
            self.d["days"].pop(today(), None)
        return await self._changed()

    async def promote(self, iid: str) -> dict:
        """Make one of today's items the #1 main priority."""
        day = self._day()
        if not day:
            raise CoachError("There's no list for today yet.")
        target = next((i for i in day["items"] if i["id"] == iid), None)
        if not target:
            raise CoachError("That isn't on today's list.")
        for i in day["items"]:
            i["big"] = (i["id"] == iid)
        day["items"] = [target, *[i for i in day["items"] if i["id"] != iid]]
        return await self._changed()

    def _item(self, iid: str) -> dict:
        i = next((x for x in (self._day() or {}).get("items", []) if x["id"] == iid), None)
        if not i:
            raise CoachError("That isn't on today's list.")
        return i

    async def done(self, iid: str, on: bool = True) -> dict:
        i = self._item(iid)
        if re.fullmatch(r"T-\d+", iid):  # their own board; Jira and the crew's are moved there, by the person
            await self.board.change(iid, to="done" if on else "todo")
        i["state"] = "done" if on else "open"
        if on:
            self.d["slips"].pop(iid, None)
        return await self._changed()

    # ---------------------------------------------------------------- focus
    async def start(self, iid: str = "", minutes: int = 45) -> dict:
        minutes = max(5, min(int(minutes or 45), 180))
        title = ""
        if iid.startswith("next:"):  # straight from a project's map: it becomes a task, and part of today
            p = self.atlas.one(iid[5:])
            step, made = (p.get("next") or {}).get("text", ""), p.get("next_task") or {}
            if made.get("text") != step or made.get("id") not in self._cards():
                made = await self.atlas.to_task(p["id"], what=step)
            iid = made["id"]
            day = self.d["days"].setdefault(today(), {"items": [], "reviewed": False})["items"]
            if len(day) < 3 and all(i["id"] != iid for i in day):
                day.append({"id": iid, "title": step, "big": not day, "state": "open", "why": f"the next step of {p['name']}"})
        if iid:
            c = self._cards().get(iid)
            title = c["title"] if c else self._item(iid)["title"]
            if c and c["src"] == "mine" and c["col"] == "todo":
                await self.board.change(iid, to="doing")
        if self.d["session"]:
            await self.stop(quiet=True)
        self.held = 0
        self.d["session"] = {"id": iid, "title": title, "at": time.time(), "until": time.time() + minutes * 60, "paused_left": 0.0}
        await self.focus(minutes, f"Focus: {title}"[:160] if title else "Focus", False)
        return await self._changed()

    async def extend(self, minutes: int = 15) -> dict:
        s = self.d["session"]
        if not s:
            raise CoachError("There's no active focus session.")
        add = max(5, min(int(minutes or 15), 90))
        if s.get("paused_left"):
            s["paused_left"] = float(s["paused_left"]) + add * 60
        else:
            s["until"] = max(time.time(), float(s["until"])) + add * 60
            left_min = max(1, round((s["until"] - time.time()) / 60))
            await self.focus(left_min, f"Focus: {s['title']}"[:160] if s.get("title") else "Focus", False)
        return await self._changed()

    async def pause(self) -> dict:
        s = self.d["session"]
        if not s:
            raise CoachError("There's no active focus session.")
        if s.get("paused_left"):
            # Resume
            left = max(60.0, float(s["paused_left"]))
            s["until"] = time.time() + left
            s["paused_left"] = 0.0
            await self.focus(max(1, round(left / 60)), f"Focus: {s['title']}"[:160] if s.get("title") else "Focus", False)
        else:
            s["paused_left"] = max(1.0, float(s["until"]) - time.time())
            await self.focus(0, "", True)
        return await self._changed()

    async def finish_focus(self, mark_done: bool = True) -> dict:
        s = self.d["session"]
        if not s:
            raise CoachError("There's no active focus session.")
        iid = s.get("id") or ""
        if mark_done and iid and any(i["id"] == iid for i in (self._day() or {}).get("items", [])):
            await self.done(iid, True)
        return await self.stop()

    async def stop(self, quiet: bool = False) -> dict:
        s, self.d["session"] = self.d["session"], None
        if s:
            elapsed = (min(time.time(), s["until"]) - s["at"]) if not s.get("paused_left") else max(0.0, (s["until"] - s["at"]) - float(s["paused_left"]))
            self.d["sessions"].append({"id": s["id"], "title": s["title"], "at": s["at"], "min": max(0, round(elapsed / 60))})
            if not quiet:
                await self.focus(0, "", True)
        return await self._changed()

    # ---------------------------------------------------------------- the look back
    async def review(self, choices: dict) -> dict:
        """{id: done | tomorrow | drop}: how the day ended. "drop" takes it off the list, never off the board."""
        day = self._day()
        if not day:
            raise CoachError("There was no list for today.")
        for i in day["items"]:
            say = choices.get(i["id"])
            if say == "done" and i["state"] != "done":
                await self.done(i["id"])
            elif say == "tomorrow" and i["state"] != "done":
                i["state"] = "moved"
                self.d["slips"][i["id"]] = self.d["slips"].get(i["id"], 0) + 1
            elif say == "drop":
                i["state"] = "dropped"
                self.d["slips"].pop(i["id"], None)
        day["reviewed"] = True
        return await self._changed()

    def week(self) -> dict:
        """Which projects moved, which wait, and what got done: facts only."""
        since, day0 = time.time() - 7 * 86400, (datetime.date.today() - datetime.timedelta(days=6)).isoformat()
        moved, quiet, stuck = [], [], []
        for p in self.atlas.maps.values():
            if p.get("state") == "paused":
                continue
            f, q = p.get("facts") or {}, self._quiet(p)
            row = {"id": p["id"], "name": p["name"], "days": q}
            if f.get("last", 0) > since:
                moved.append(row | {"n": (f.get("weeks") or [0])[-1], "git": bool(f.get("git"))})
            elif q >= QUIET:
                quiet.append(row)
            if s := [n["title"] for n in p.get("nodes", []) if n["status"] == "stuck"]:
                stuck.append(row | {"parts": s[:3]})
        items = [i for d, v in self.d["days"].items() if d >= day0 for i in v["items"]]
        focus = [s for s in self.d["sessions"] if s["at"] > since]
        return {"moved": moved, "quiet": sorted(quiet, key=lambda x: -x["days"]), "stuck": stuck, "done": len({i["id"] for i in items if i["state"] == "done"}),
                "planned": len({i["id"] for i in items}), "minutes": sum(s["min"] for s in focus), "sessions": len(focus)}

    def _agenda(self) -> tuple[list[dict], dict | None]:
        """Today's calendar events and the free focus window before the next meeting."""
        if not self.calendar:
            return [], None
        now = time.time()
        end_today = datetime.datetime.combine(datetime.date.today() + datetime.timedelta(days=1), datetime.time.min).timestamp()
        events = []
        for e in getattr(self.calendar, "_cache", []) or []:
            if e.get("end", 0) > now and e.get("start", 0) < end_today:
                events.append({
                    "title": str(e.get("title") or "Event")[:120],
                    "start": float(e["start"]),
                    "end": float(e["end"]),
                    "all_day": bool(e.get("all_day")),
                    "now": (not e.get("all_day")) and float(e["start"]) <= now < float(e["end"]),
                })
        timed = [e for e in events if not e["all_day"] and e["end"] > now]
        in_meeting = next((e for e in timed if e["now"]), None)
        nxt = next((e for e in timed if e["start"] > now), None)
        pref = int(((self.radar.d["profile"]["style"].get("focus_min") if self.radar else 45) or 45))
        if in_meeting:
            free_min = 0
            rec = 25
            win = {"in_meeting": True, "meeting_title": in_meeting["title"], "until": in_meeting["end"], "minutes": 0, "recommended_min": rec}
        elif nxt:
            free_min = max(0, int((nxt["start"] - now) // 60))
            rec = 15 if free_min < 25 else (25 if free_min < 45 else (45 if free_min < 90 else min(90, pref)))
            win = {"in_meeting": False, "next_title": nxt["title"], "next_at": nxt["start"], "minutes": free_min, "recommended_min": rec}
        else:
            win = {"in_meeting": False, "next_title": "", "next_at": 0, "minutes": 180, "recommended_min": min(90, max(25, pref))}
        return events[:8], win

    def _ready_drafts(self) -> list[dict]:
        out = []
        for p in self.atlas.maps.values():
            for d in p.get("drafts") or []:
                if d.get("state") == "ready":
                    out.append({"project_id": p["id"], "project": p["name"], "id": d["id"], "ask": str(d.get("ask") or "")[:120], "at": d.get("at", 0)})
        out.sort(key=lambda x: -x["at"])
        return out[:4]

    def _today_reminders(self) -> list[dict]:
        if not self.reminders:
            return []
        now = time.time()
        end_today = datetime.datetime.combine(datetime.date.today() + datetime.timedelta(days=1), datetime.time.min).timestamp()
        out = []
        for r in self.reminders.listing():
            if not r.get("done") and r.get("at") and now - 3600 <= r["at"] < end_today:
                out.append({"id": r["id"], "text": str(r.get("text") or "")[:120], "at": r["at"]})
        out.sort(key=lambda x: x["at"])
        return out[:5]

    def _top_sparks(self) -> list[dict]:
        if not self.radar:
            return []
        rows = [s for s in reversed(self.radar.d["sparks"]) if s["state"] in ("new", "kept", "researching")]
        return [{"id": s["id"], "title": s["title"], "origin": s["origin"], "state": s["state"], "fit_why": s.get("fit_why", ""),
                 "effort": s.get("effort", "medium"), "url": s.get("url", ""), "has_brief": bool(s.get("brief"))} for s in rows[:4]]

    def view(self) -> dict:
        day, picks = self._day(), self.suggest()
        have = {i["id"] for i in (day or {}).get("items", [])}
        cards = self._cards()
        put_off = [{"id": k, "title": cards[k]["title"], "times": n} for k, n in self.d["slips"].items() if n >= PUT_OFF and k in cards and cards[k]["col"] != "done"]
        s = self.d["session"]
        agenda, free_win = self._agenda()
        return {"on": self.d["on"], "evening": self.d["evening"], "weekday": self.d["weekday"], "today": today(), "day": day, "suggest": [x for x in picks if x["id"] not in have],
                "put_off": put_off, "session": s and s | {"now": time.time()}, "held": self.held if s else 0, "week": self.week(),
                "agenda": agenda, "free_window": free_win, "ready_drafts": self._ready_drafts(),
                "reminders": self._today_reminders(), "sparks": self._top_sparks()}

    async def settle(self, iid: str, say: str) -> dict:
        """The answer to "you've put this off three times": keep it, or let it go (to the bottom of the board, without a date)."""
        self.d["slips"].pop(iid, None)
        if say == "drop" and re.fullmatch(r"T-\d+", iid):
            await self.board.change(iid, due="none", priority="low")
        return await self._changed()

    async def settings(self, **c) -> dict:
        if isinstance(c.get("on"), bool):
            self.d["on"] = c["on"]
        if c.get("evening") is not None:
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(c["evening"])):
                raise CoachError("Give the time like 18:00.")
            self.d["evening"] = c["evening"]
        if c.get("weekday") in DAYS:
            self.d["weekday"] = c["weekday"]
        return await self._changed()

    # ---------------------------------------------------------------- by itself
    def brief(self) -> str:
        """For the morning briefing: one thing, two small ones, and why."""
        if not self.d["on"] or self._day():
            return ""
        s = self.suggest(3)
        if not s:
            return ""
        small = "; ".join(x["title"][:70] for x in s[1:])
        return f"For today I'd start with \"{s[0]['title'][:90]}\", because {s[0]['why']}." + (f" If there's time: {small}." if small else "") + " Agree or change it in My day."

    async def tick(self, now: datetime.datetime | None = None) -> None:
        now = now or datetime.datetime.now()
        s = self.d["session"]
        if s and not s.get("paused_left") and now.timestamp() >= s["until"]:
            held = self.held
            await self.stop()
            if now.timestamp() - s["until"] < 1800:
                await self.alert("ok", "Time's up" + (f" for \"{s['title']}\"" if s["title"] else "") + ". Stand up for a minute; then finish it, go on, or stop here."
                                 + (f" {held} notification{'s' if held != 1 else ''} waited meanwhile." if held else ""), "coach")
        day = self._day()
        if self.d["on"] and self.d["told"] != today() and now.strftime("%H:%M") >= self.d["evening"] and not self.d["session"]:
            words = ""
            if day and not day["reviewed"]:
                n, k = len(day["items"]), sum(i["state"] == "done" for i in day["items"])
                left = [i["title"][:70] for i in day["items"] if i["state"] == "open"]
                words = (f"All {n} done today. Good work; the evening is yours." if not left else f"{k} of {n} done today. Still open: {'; '.join(left)}. "
                         "Tomorrow, or let it go? One minute in My day.")
            if DAYS[now.weekday()] == self.d["weekday"] and self.atlas.maps:
                w = self.week()
                words += (" " if words else "") + f"This week {len(w['moved'])} project{'s' if len(w['moved']) != 1 else ''} moved" + (f" and {len(w['quiet'])} stayed quiet" if w["quiet"] else "") + ". The week is in My day."
            self.d["told"] = today()
            self._save()
            if words:
                await self.alert("ok", words, "coach")

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(20)
            try:
                await self.tick()
            except Exception as e:  # noqa: BLE001
                print(f"[alfred coach] {e!r}", flush=True)

    # ---------------------------------------------------------------- in words, for Alfred
    def tell(self) -> str:
        v = self.view()
        out = [f"Today is {datetime.date.today().strftime('%A %Y-%m-%d')}."]
        out += ["Today's list:"] + [f"- [{i['id']}] {i['title']}: {i['state']}{' (the main one)' if i['big'] else ''}" for i in v["day"]["items"]] if v["day"] else ["There's no list for today yet."]
        out += ["Good candidates:"] + [f"- [{x['id']}] {x['title']}, because {x['why']}" for x in v["suggest"]]
        if v["session"]:
            out.append(f"In a focus session: {v['session']['title'] or 'nothing named'}, {max(0, round((v['session']['until'] - time.time()) / 60))} minutes left.")
        out += [f"Put off {x['times']} times: [{x['id']}] {x['title']}" for x in v["put_off"]]
        w = v["week"]
        out.append(f"This week: {w['done']} of {w['planned']} planned things done, {w['minutes']} minutes of focus. Moved: {', '.join(x['name'] for x in w['moved']) or 'none'}. "
                   f"Quiet: {', '.join(x['name'] + ' (' + str(x['days']) + ' days)' for x in w['quiet']) or 'none'}.")
        return "\n".join(out)
