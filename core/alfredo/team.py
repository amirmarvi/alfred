"""Team tasks: one goal, planned by a model the person picks, done by several models at once.

"I want X" -> the planner (any account, model and effort) studies it in a read-only turn and answers with steps:
each has a hardness (easy, medium, hard, expert), what it needs first, and who should do it (account, model,
effort). The person looks the plan over, changes anything, and starts it. Each step then runs as its own
conversation: a Butler pinned to that step's account, model and effort (accounts.Pinned), under this computer's
usual access setting, in the chosen project folder. Steps whose needs are met run side by side (at most
MAX_PARALLEL here, over all team tasks). When all are done the planner checks the result and writes the report.

HOME/teams/<id>/team.json     the task: goal, project, plan (the planner), steps, state, result
HOME/teams/<id>/<step>.log    what it did, one JSON line per entry {"n", "at", "ev"}; "plan" is the planner's
HOME/teams/<id>/<step>.state.json (+ .api-threads/)   the step's conversation, so it can be talked to later

Task states:  planning -> ready (look it over) -> working -> wrapping -> done
              stuck (a step failed or was stopped, and nothing else can go on), stopped, failed (no plan)
Step states:  queued, working, waiting (a go-ahead), done, failed, stopped, skipped (counts as done)

All steps share one folder. The planner is told to put steps that touch the same files one after another.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from .antigravity import closest

MAX_PARALLEL = max(1, int(os.environ.get("ALFREDO_TEAM_PARALLEL", "3")))
MAX_STEPS = 12
MAX_PROMPT = 8000
KEEP_LOG = 400           # entries a screen gets at most
HARDNESS = ("easy", "medium", "hard", "expert")
EFFORT_FOR = {"easy": "low", "medium": "medium", "hard": "high", "expert": "max"}
LOGGED = {"text", "tool", "tool_result", "approval", "approval_closed", "file", "error", "alert"}
RUNNING = ("working", "waiting")
OVER = ("done", "skipped")
LIVE = ("planning", "working", "wrapping")  # task states in which something runs
PLAN = "plan"
_TID = re.compile(r"^m[a-f0-9]{12}$")
_BLOCKED = re.compile(r"^\W*BLOCKED\W*[:：]\s*(.+)", re.I)


class PlanError(ValueError):
    """The plan can't be used; the words say why (for the planner and the person)."""


# ---------------------------------------------------------------- plans
def read_plan(text: str) -> tuple[dict, str]:
    """The JSON plan in the planner's answer (the last object with a "steps" list, fenced or not, whatever its
    prompts contain) and the words before it."""
    text, at, found = text or "", 0, None
    read = json.JSONDecoder(strict=False).raw_decode  # not strict: small models put real line breaks in strings
    while (at := text.find("{", at)) >= 0:
        try:
            got, end = read(text, at)
        except ValueError:
            at += 1
            continue
        if isinstance(got.get("steps"), list):
            found = got, re.sub(r"```\w*\s*$", "", text[:at]).strip()
        at = end
    if not found:
        raise PlanError("there is no readable JSON plan with a \"steps\" list")
    return found


def pick(raw: Any, catalog: list[dict], strict: bool = False) -> dict | None:
    """{account, model, effort} checked against what the accounts really offer. None (or PlanError when strict)
    if it isn't there; an effort the model lacks becomes the closest one it has."""
    raw = raw if isinstance(raw, dict) else {}
    account, model, effort = (str(raw.get(k) or "").strip() for k in ("account", "model", "effort"))
    acc = next((a for a in catalog if a["account"] == account and a["models"]), None)
    if not acc:
        if strict:
            raise PlanError(f"the account {account or '(none)'} isn't available")
        return None
    m = next((x for x in acc["models"] if x["id"] == model), None) \
        or next((x for x in acc["models"] if model and x["label"].lower() == model.lower()), None)
    if not m:
        if strict:
            raise PlanError(f"{acc['label']} has no model called {model or '(default)'}")
        return None
    effort = effort.lower()
    if effort and effort not in m["efforts"]:
        effort = closest(effort, m["efforts"]) or ""
    return {"account": account, "model": m["id"], "effort": effort}


def clean_steps(raw: list, catalog: list[dict], fallback: dict, strict: bool = False) -> list[dict]:
    """Steps from the planner or the person: ids s1.., needs that exist and never go round in a circle,
    a known hardness, a worker who's really there (else the fallback's model, at an effort to suit)."""
    if not isinstance(raw, list) or not raw:
        raise PlanError("the plan has no steps")
    if len(raw) > MAX_STEPS:
        raise PlanError(f"the plan has {len(raw)} steps; {MAX_STEPS} is the most")
    if not all(isinstance(r, dict) for r in raw):
        raise PlanError("every step must be an object")
    ids: dict[str, str] = {}
    for i, r in enumerate(raw, 1):
        rid = str(r.get("id") or f"s{i}")
        if rid in ids:
            raise PlanError(f"two steps are called {rid}")
        ids[rid] = f"s{i}"
    steps = []
    for i, r in enumerate(raw, 1):
        prompt = str(r.get("prompt") or "").strip()[:MAX_PROMPT]
        title = " ".join(str(r.get("title") or prompt).split())[:90]
        if not prompt:
            raise PlanError(f"step {i} doesn't say what to do (\"prompt\")")
        needs = r.get("needs") or []
        if not isinstance(needs, list):
            raise PlanError(f"\"needs\" of step {i} must be a list of step ids")
        unknown = [str(n) for n in needs if str(n) not in ids]
        if unknown:
            raise PlanError(f"step {i} needs {', '.join(unknown)}, which isn't a step")
        hard = str(r.get("hardness") or "").strip().lower()
        hard = hard if hard in HARDNESS else "medium"
        who = pick(r.get("worker"), catalog, strict) \
            or pick({**fallback, "effort": EFFORT_FOR[hard]}, catalog) or dict(fallback)
        steps.append({"id": f"s{i}", "title": title, "prompt": prompt, "hardness": hard,
                      "needs": sorted({ids[str(n)] for n in needs}, key=lambda s: int(s[1:])),
                      "worker": who, "why": " ".join(str(r.get("why") or "").split())[:200]})
    done: set[str] = set()
    while len(done) < len(steps):
        free = [s["id"] for s in steps if s["id"] not in done and set(s["needs"]) <= done]
        if not free:
            raise PlanError("some steps wait for each other in a circle")
        done |= set(free)
    return steps


def fresh(s: dict) -> dict:
    """A step, not run yet."""
    return {**s, "state": "queued", "progress": "", "result": "", "tries": 0, "started": None, "ended": None,
            "tokens": 0, "cost": 0.0, "logged": 0, "open": []}


def catalog_text(catalog: list[dict]) -> str:
    """The workers there are, for the planner's prompt."""
    out = []
    for a in catalog:
        if not a["models"]:
            continue
        out.append(f"- account {json.dumps(a['account'])} ({a['label']}, {a['engine']})" + (f", {a['usage']}" if a.get("usage") else ""))
        for m in [m for m in a["models"] if not m.get("more")][:15]:
            out.append(f"  - model {json.dumps(m['id'])}: {m['label']}" + (f", {m['note'][:100]}" if m.get("note") else "")
                       + f"; efforts: {', '.join(m['efforts']) or 'none (leave it empty)'}")
    return "\n".join(out)


PLANNER = """(You're planning a team task: you split it into steps, and other AI workers do them. This turn is read-only: look
at whatever you need in {folder} (files, git state), but change nothing and don't do the task yourself.)

The goal, in the person's words:
{goal}

The workers you can give steps to:
{catalog}

How to plan:
- As few steps as the goal really needs, {most} at most. A small goal is one or two steps.
- Give each step a hardness: "easy" (mechanical, clear), "medium", "hard" (needs real thinking), "expert" (subtle, risky, or
  everything depends on it).
- Match the worker to the hardness: light models at low effort for easy steps, the strongest at high effort for hard
  ones. Spread the work over accounts when it makes sense, and avoid an account that's nearly out of its allowance.
- "needs" lists the steps that must finish first. Steps that don't need each other run at the same time in the same folder,
  so two steps that change the same files must never be free to run together: make one need the other.
- A worker sees only its own prompt, the goal, and the reports of the steps it needs. Write each prompt so it stands alone:
  what to do, which files, what not to touch, how to check it's right.
- When code changes, finish with a step that runs the tests or checks the whole.
- Write titles and prompts in the language of the goal.

Say in two or three sentences how you'd go about it. Then end with exactly one JSON block:
```json
{{"title": "a few words", "steps": [
  {{"id": "a", "title": "a few words", "prompt": "what to do", "hardness": "medium", "needs": [],
   "worker": {{"account": "...", "model": "...", "effort": "..."}}, "why": "why this worker, in a few words"}}
]}}
```"""

WORKER = """(You're one worker in a team task. The whole goal, for context only:
{goal}

Your step is "{title}". Do this step and nothing beyond it, in {folder}.{others}
{reports}{earlier}When you're done, end with a short report for the workers after you: what you did, which files changed, what they
need to know. If you couldn't do the step, say why and make the last line "BLOCKED: <the reason>".)

{prompt}"""

WRAP = """(Every step of the team task you planned has finished. Their reports:

{reports}

Check the result against the goal, read-only: look at what changed where it matters. Then write the final report for the person: what
was done, anything missing or wrong, and what's left for them to do. Short. No JSON this time.)"""


class Teams:
    """make_butler(ctx, state_file, emit, meter) gives the Butler for a step; ctx = {task, step, title, folder, worker}.
    catalog(force) lists the accounts with their models: [{account, label, engine, models, why, usage}]."""

    def __init__(self, home: Path, workdir: Path, broadcast: Callable[[dict], Awaitable[None]],
                 make_butler: Callable[..., Any], catalog: Callable[[bool], Awaitable[list[dict]]]):
        self.dir = home / "teams"
        self.dir.mkdir(mode=0o700, exist_ok=True)
        self.workdir, self.broadcast, self.make_butler, self.catalog = workdir, broadcast, make_butler, catalog
        self.items: dict[str, dict] = {}
        self.workers: dict[tuple[str, str], Any] = {}   # (task, step) -> its Butler, while it has a process
        self._turns: dict[tuple[str, str], int] = {}    # messages given to it that haven't been answered yet
        self._last: dict[tuple[str, str], dict] = {}    # the last words or error of its turn
        self._jobs: set[asyncio.Task] = set()
        self.on_done = None                             # optional async callback(task_dict) when a team task finishes
        self._load()

    # ---------------------------------------------------------------- storage
    def _load(self) -> None:
        for f in self.dir.glob("m*/team.json"):
            try:
                t = json.loads(f.read_text())
                t["id"], t["steps"], t["plan"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
            for s in [t["plan"], *t["steps"]]:
                if s["state"] in RUNNING:
                    s["state"], s["progress"], s["open"] = "stopped", "Alfred restarted while this was running", []
            self._rest(t)
            self.items[t["id"]] = t

    @staticmethod
    def _rest(t: dict) -> None:
        """Where a task that was running stands once nothing of it runs any more."""
        if t["state"] == "planning":
            t["state"], t["error"] = "ready" if t["steps"] else "failed", "Planning was interrupted."
        elif t["state"] in LIVE:
            t["state"] = "stopped"

    def _save(self, t: dict) -> None:
        f = self.dir / t["id"] / "team.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(t, ensure_ascii=False))
        os.chmod(tmp, 0o600)
        tmp.replace(f)

    async def _changed(self, t: dict) -> None:
        if t["id"] not in self.items:  # deleted meanwhile
            return
        t["updated"] = time.time()
        self._save(t)
        await self.broadcast({"type": "team", "team": self.view(t["id"])})

    async def _log(self, t: dict, s: dict, ev: dict) -> None:
        if t["id"] not in self.items:
            return
        ev = {k: v for k, v in ev.items() if k != "cid"}
        if ev.get("type") == "tool_result":
            ev["output"] = (ev.get("output") or "")[-2500:]
        s["logged"] += 1
        entry = {"n": s["logged"], "at": time.time(), "ev": ev}
        with open(self.dir / t["id"] / f"{s['id']}.log", "a", encoding="utf-8",
                  opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        await self.broadcast({"type": "team_event", "team": t["id"], "step": s["id"], "entry": entry})

    # ---------------------------------------------------------------- reading
    def get(self, tid: str) -> dict:
        t = self.items.get(tid)
        if not t:
            raise KeyError(tid)
        return t

    def step(self, t: dict, sid: str) -> dict:
        s = t["plan"] if sid == PLAN else next((x for x in t["steps"] if x["id"] == sid), None)
        if not s:
            raise KeyError(sid)
        return s

    def view(self, tid: str) -> dict:
        t = self.get(tid)
        return dict(t)

    def list(self) -> list[dict]:
        return sorted(({"id": t["id"], "title": t["title"], "state": t["state"], "project": t["project"], "created": t["created"],
                        "updated": t["updated"], "steps": len(t["steps"]), "done": sum(s["state"] in OVER for s in t["steps"]),
                        "waiting": any(s["open"] for s in [t["plan"], *t["steps"]])} for t in self.items.values()),
                      key=lambda x: -x["updated"])

    def log(self, tid: str, sid: str, since: int = 0) -> list[dict]:
        self.step(self.get(tid), sid)
        try:
            lines = (self.dir / tid / f"{sid}.log").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines[-KEEP_LOG:]:
            try:
                e = json.loads(line)
            except ValueError:  # cut off by a crash
                continue
            if e["n"] > since:
                out.append(e)
        return out

    # ---------------------------------------------------------------- planning
    def _folder(self, t: dict) -> Path:
        return self.workdir / t["project"] if t["project"] else self.workdir

    async def create(self, goal: str, project: str, planner: dict) -> dict:
        goal, project = str(goal or "").strip()[:MAX_PROMPT], str(project or "").strip()
        if not goal:
            raise ValueError("Say what you want done.")
        if project and (project.startswith(".") or Path(project).name != project or not (self.workdir / project).is_dir()):
            raise ValueError("There's no such project folder.")
        who = pick(planner, await self.catalog(False), strict=True)
        tid = "m" + secrets.token_hex(6)
        (self.dir / tid).mkdir(mode=0o700)
        plan = fresh({"id": PLAN, "title": "Plan", "prompt": goal, "hardness": "", "needs": [], "worker": who, "why": ""})
        t = {"id": tid, "title": goal.split("\n")[0][:80], "goal": goal, "project": project, "state": "planning", "error": "",
             "approach": "", "result": "", "created": time.time(), "updated": time.time(), "plan": plan, "steps": [], "fixes": 0}
        self.items[tid] = t
        await self._log(t, plan, {"type": "user", "text": goal})
        await self._plan(t, None)
        return self.view(tid)

    async def _plan(self, t: dict, note: str | None) -> None:
        """Have the planner plan; with a note, change the plan it made."""
        t["state"], t["error"] = "planning", ""
        if note is None:
            text = PLANNER.format(folder=self._folder(t), goal=t["goal"], most=MAX_STEPS, catalog=catalog_text(await self.catalog(False)))
        else:
            text = note
        await self._changed(t)
        await self._say(t, t["plan"], text, reading=True)

    async def replan(self, tid: str, text: str) -> dict:
        t, text = self.get(tid), str(text or "").strip()[:MAX_PROMPT]
        if t["state"] not in ("ready", "failed") or any(s["tries"] for s in t["steps"]):
            raise RuntimeError("The plan can only be redone before it starts.")
        await self._log(t, t["plan"], {"type": "user", "text": text or "Plan it again."})
        t["fixes"] = 0
        if not t["steps"]:  # it never got to a plan: ask from the start
            self._forget(t, t["plan"])
            if text:
                t["goal"] = f"{t['goal']}\n\n{text}"[:MAX_PROMPT]
            await self._plan(t, None)
        else:
            now = json.dumps({"title": t["title"], "steps": [{k: s[k] for k in ("id", "title", "prompt", "hardness", "needs", "worker")}
                                                             for s in t["steps"]]}, ensure_ascii=False)
            await self._plan(t, f"(The person looked at the plan, may have edited it, and wants a change. The plan now:\n{now}\n\n"
                                f"Still read-only. Answer with the whole new plan as one JSON block in the same shape.)\n\n{text}")
        return self.view(tid)

    async def _planned(self, t: dict, text: str) -> None:
        """The planner's turn is over: read its plan, or have it fixed once."""
        try:
            got, words = read_plan(text)
            steps = clean_steps(got["steps"], await self.catalog(False), t["plan"]["worker"])
        except PlanError as e:
            if t["fixes"] < 1:
                t["fixes"] += 1
                return await self._plan(t, f"(That plan can't be used: {e}. Send the whole plan again as one JSON block, in the shape you were given.)")
            t["state"], t["error"] = "ready" if t["steps"] else "failed", f"The planner's answer couldn't be used: {e}."
            await self._changed(t)
            return await self._tell(t, "Couldn't make a plan")
        t["title"] = (" ".join(str(got.get("title") or "").split()) or t["title"])[:80]
        t["approach"] = words[:3000]
        t["steps"], t["state"], t["fixes"] = [fresh(s) for s in steps], "ready", 0
        t["plan"]["result"] = t["approach"]
        await self._changed(t)
        await self._tell(t, "The plan is ready", f"{len(steps)} step{'s' if len(steps) != 1 else ''}. Look it over and start it.")

    async def edit(self, tid: str, steps: list) -> dict:
        """The person's own changes to the plan, before it starts."""
        t = self.get(tid)
        if t["state"] != "ready":
            raise RuntimeError("The plan can only be changed before it starts.")
        t["steps"] = [fresh(s) for s in clean_steps(steps, await self.catalog(False), t["plan"]["worker"], strict=True)]
        await self._changed(t)
        return self.view(tid)

    # ---------------------------------------------------------------- running
    async def start(self, tid: str) -> dict:
        """Start the plan, or carry on a stopped one."""
        t = self.get(tid)
        if t["state"] not in ("ready", "stopped", "stuck") or not t["steps"]:
            raise RuntimeError("This can't be started now.")
        for s in t["steps"]:
            if s["state"] in ("stopped", "failed"):
                self._again(t, s)
        t["state"], t["error"] = "working", ""
        await self._pump(t)
        return self.view(tid)

    def _again(self, t: dict, s: dict) -> None:
        s["earlier"] = f"{s['worker']['model'] or 'the default model'}: {s['progress'] or s['state']}"
        s["state"], s["progress"], s["result"], s["ended"] = "queued", "", "", None
        self._forget(t, s)

    def _forget(self, t: dict, s: dict) -> None:
        """A new try starts a new conversation (the next worker may be another engine)."""
        base = self.dir / t["id"]
        (base / f"{s['id']}.state.json").unlink(missing_ok=True)
        shutil.rmtree(base / f"{s['id']}.api-threads", ignore_errors=True)

    def _running(self) -> int:
        return sum(s["state"] in RUNNING for t in self.items.values() for s in t["steps"])

    async def _pump(self, t: dict) -> None:
        """Start every step that can go; when none is left or none can go, move the whole task on."""
        if t["state"] != "working":
            return
        over = {s["id"] for s in t["steps"] if s["state"] in OVER}
        titles = {s["id"]: s["title"] for s in t["steps"]}
        go = []
        for s in t["steps"]:
            if s["state"] != "queued":
                continue
            left = [n for n in s["needs"] if n not in over]
            if left:
                s["progress"] = "After " + ", ".join(titles[n] for n in left)
            elif self._running() >= MAX_PARALLEL:
                s["progress"] = "Waiting for a free place"
            else:
                s["state"], s["progress"], s["started"] = "working", "Starting", time.time()
                s["tries"] += 1
                go.append(s)
        busy = any(s["state"] in RUNNING for s in t["steps"])
        can = any(s["state"] == "queued" and set(s["needs"]) <= over for s in t["steps"])
        if len(over) == len(t["steps"]):
            return await self._wrap(t)
        if not busy and not can:
            t["state"] = "stuck"
            await self._changed(t)
            bad = [s for s in t["steps"] if s["state"] in ("failed", "stopped")]
            return await self._tell(t, "Needs you", "; ".join(f"{s['title']}: {s['progress']}" for s in bad)[:600])
        await self._changed(t)
        for s in go:
            text = self._brief(t, s)
            await self._log(t, s, {"type": "user", "text": s["prompt"] + (f"\n\n{s['note']}" if s.get("note") else "")})
            self._spawn(self._launch(t, s, text, s["tries"]))

    async def _launch(self, t: dict, s: dict, text: str, n: int) -> None:
        if t["state"] == "working" and s["state"] == "working" and s["tries"] == n:  # not stopped (or begun again) in between
            await self._say(t, s, text)

    async def _pump_all(self) -> None:
        for t in sorted(self.items.values(), key=lambda x: x["created"]):
            await self._pump(t)

    def _reports(self, steps: list[dict], room: int = 4000) -> str:
        return "\n\n".join(f"### {s['title']} ({s['state']})\n{s['result'][-room:] or s['progress'] or '(no report)'}" for s in steps)

    def _brief(self, t: dict, s: dict) -> str:
        by = {x["id"]: x for x in t["steps"]}
        side = [x["title"] for x in t["steps"] if x["id"] != s["id"] and x["state"] in RUNNING]
        others = (f" Other workers are busy in the same folder right now ({'; '.join(side)}): leave their files alone, and don't commit, "
                  "stash, reset or switch branches.") if side else ""
        reports = f"\nThe steps before yours reported:\n\n{self._reports([by[n] for n in s['needs']])}\n\n" if s["needs"] else "\n"
        earlier = (f"This step was tried before and didn't finish ({s['earlier']}). Some of it may already be in place: check first.\n"
                   if s.get("earlier") else "")
        if s.get("note"):
            earlier += f"The person adds: {s['note']}\n"
        return WORKER.format(goal=t["goal"], title=s["title"], folder=self._folder(t), others=others, reports=reports,
                             earlier=earlier, prompt=s["prompt"])

    async def _wrap(self, t: dict) -> None:
        t["state"] = "wrapping"
        await self._changed(t)
        await self._log(t, t["plan"], {"type": "alert", "level": "good", "text": "Every step is done. Checking the result."})
        await self._say(t, t["plan"], WRAP.format(reports=self._reports(t["steps"], 2500)), reading=True)

    def _spawn(self, coro) -> None:
        job = asyncio.create_task(coro)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    async def _say(self, t: dict, s: dict, text: str, reading: bool = False) -> None:
        """Give a step (or the planner, reading only) something to do, in its own conversation."""
        key = (t["id"], s["id"])
        if not s["open"]:  # a step that waits for a go-ahead goes on waiting
            s["state"], s["progress"] = "working", "Starting"
        s["ended"] = None
        s["started"] = s["started"] or time.time()
        self._turns[key] = self._turns.get(key, 0) + 1
        await self._changed(t)
        w = self.workers.get(key)
        try:
            if not w:
                w = self.make_butler({"task": t["id"], "step": s["id"], "title": f"{t['title']}: {s['title']}",
                                      "folder": self._folder(t), "worker": s["worker"]},
                                     self.dir / t["id"] / f"{s['id']}.state.json",
                                     lambda ev: self._on_event(t, s, w, ev), lambda cost, usage: self._meter(s, cost, usage))
                self.workers[key] = w
                await w.start()
            if self.workers.get(key) is not w:  # stopped while it was starting
                return await self._let_go(w)
            if reading:
                await w.notice(text, {"name": f"Team task: {t['title']}", "at": time.strftime("%H:%M"), "kind": "task"})
            else:
                await w.say(text, None)
        except Exception as e:
            if self.workers.get(key) is not w:
                return
            await self._log(t, s, {"type": "error", "message": f"Couldn't start: {e}"})
            await self._drop(key)
            await self._over(t, s, "failed", f"Couldn't start: {e}"[:300])

    @staticmethod
    def _meter(s: dict, cost: float | None, usage: dict | None) -> None:
        s["cost"] = round(s["cost"] + (cost or 0.0), 4)
        s["tokens"] += sum(int((usage or {}).get(k) or 0) for k in
                           ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))

    async def _on_event(self, t: dict, s: dict, w: Any, ev: dict) -> None:
        """Everything a step's Butler says: into its log, onto the screens, to the phone when it needs the person."""
        key, kind = (t["id"], s["id"]), ev.get("type")
        if self.workers.get(key) is not w:  # an old process on its way out
            return
        who = {"id": t["id"], "step": s["id"], "title": t["title"], "from": s["title"], "team": True}
        if kind in LOGGED:
            await self._log(t, s, ev)
        if kind in ("text", "error"):
            self._last[key] = ev
        if kind == "progress":
            s["progress"] = str(ev.get("text", ""))[:200]  # often: only this step's line goes out, nothing is saved
            await self.broadcast({"type": "team_step", "team": t["id"],
                                  "step": {k: s[k] for k in ("id", "state", "progress", "tokens", "cost")}})
        elif kind == "approval":
            s["open"] = [*s["open"], ev["id"]]
            s["state"], s["progress"] = "waiting", f"Needs your go-ahead: {ev.get('title', '')}"[:200]
            await self._changed(t)
            await self.broadcast(ev | {"task": who})
        elif kind == "approval_closed":
            s["open"] = [a for a in s["open"] if a != ev.get("id")]
            if s["state"] == "waiting" and not s["open"]:
                s["state"], s["progress"] = "working", "Carrying on"
            await self._changed(t)
            await self.broadcast(ev | {"task": who})
        elif kind == "file":
            await self.broadcast(ev | {"task": who})
        elif kind == "turn_end":
            self._turns[key] = max(0, self._turns.get(key, 1) - 1)
            if self._turns[key]:  # another message is waiting its turn
                return
            last, text = self._last.pop(key, {}), str(ev.get("text") or "").strip()
            blocked = _BLOCKED.match(text.splitlines()[-1]) if text else None
            if last.get("type") == "error" or not text:
                state, why = "failed", str(last.get("message") or "It ended without a word")[:300]
            elif blocked and s["id"] != PLAN:
                state, why = "failed", blocked.group(1).strip(" *_`")[:300]
            else:
                state, why = "done", "Finished"
            s["result"] = text[-12000:] or s["result"]
            # Its own task: this runs inside the Butler's turn, which must end before its process is let go.
            self._spawn(self._finish(t, s, w, state, why))

    async def _finish(self, t: dict, s: dict, w: Any, state: str, why: str) -> None:
        key = (t["id"], s["id"])
        for _ in range(100):  # its last lines (saving the conversation) come right after turn_end
            await asyncio.sleep(0.05)
            if not getattr(w, "busy", False):
                break
        if self.workers.get(key) is not w or self._turns.get(key):  # stopped, or given more to do meanwhile
            return
        await self._drop(key)
        await self._over(t, s, state, why)

    async def _drop(self, key: tuple[str, str]) -> None:
        w = self.workers.pop(key, None)
        self._turns.pop(key, None)
        self._last.pop(key, None)
        if w:
            await self._let_go(w)

    @staticmethod
    async def _let_go(w: Any) -> None:
        try:
            await w.stop()
        except Exception:
            pass

    async def _over(self, t: dict, s: dict, state: str, why: str) -> None:
        """A step's turn is over; the task moves on."""
        s["state"], s["progress"], s["ended"], s["open"] = state, why, time.time(), []
        if s["id"] != PLAN:
            s.pop("earlier", None)
            s.pop("note", None)
            await self._changed(t)
            return await self._pump_all()
        if t["state"] == "planning":
            if state == "done":
                return await self._planned(t, s["result"])
            t["state"], t["error"] = "ready" if t["steps"] else "failed", why
            await self._changed(t)
            await self._tell(t, "Couldn't make a plan", why)
        elif t["state"] == "wrapping":
            t["state"], t["error"] = "done", "" if state == "done" else f"The steps are done, but the closing check didn't run: {why}"
            t["result"] = s["result"] if state == "done" else self._reports(t["steps"], 1500)
            await self._changed(t)
            await self._tell(t, "Finished", t["result"])
            if self.on_done:
                await self.on_done(t)

    async def _tell(self, t: dict, what: str, text: str = "") -> None:
        """A notification on phones that aren't looking (screens show the task itself)."""
        await self.broadcast({"type": "turn_end", "text": (text or t["error"])[:1500], "rule": f"{what}: {t['title']}",
                              "task": {"id": t["id"], "team": True}})

    # ---------------------------------------------------------------- the person steps in
    async def _halt(self, t: dict, s: dict, why: str) -> None:
        key = (t["id"], s["id"])
        w = self.workers.pop(key, None)
        self._turns.pop(key, None)
        self._last.pop(key, None)
        asks, s["open"] = s["open"], []
        s["state"], s["progress"], s["ended"] = "stopped", why, time.time()
        for aid in asks:  # its question leaves every screen
            if w:
                w.answer(aid, False, "stopped")
            await self.broadcast({"type": "approval_closed", "id": aid, "allowed": False, "summary": s["title"], "by": "stopped",
                                  "task": {"id": t["id"], "step": s["id"], "team": True}})
        if w:
            await self._let_go(w)

    async def stop(self, tid: str, why: str = "Stopped") -> dict:
        t = self.get(tid)
        finished = False
        if t["state"] == "wrapping":  # the work itself is done
            t["state"], t["result"] = "done", self._reports(t["steps"], 1500)
            finished = True
        elif t["state"] == "stuck":
            t["state"] = "stopped"
        self._rest(t)  # before its steps end, so none of them starts another
        await asyncio.gather(*(self._halt(t, s, why) for s in [t["plan"], *t["steps"]] if s["state"] in RUNNING))
        await self._changed(t)
        await self._pump_all()  # its places are free for other tasks
        if finished and self.on_done:
            await self.on_done(t)
        return self.view(tid)

    async def stop_all(self, why: str) -> None:
        for t in list(self.items.values()):
            self._rest(t)  # all of them first, so none takes a place another one leaves
        for t in list(self.items.values()):
            live = [s for s in [t["plan"], *t["steps"]] if s["state"] in RUNNING]
            for s in live:
                await self._halt(t, s, why)
            if live:
                await self._changed(t)

    async def stop_step(self, tid: str, sid: str) -> dict:
        t = self.get(tid)
        s = self.step(t, sid)
        if sid == PLAN:
            return await self.stop(tid)
        if s["state"] not in RUNNING:
            raise RuntimeError("That step isn't running.")
        await self._halt(t, s, "Stopped")
        await self._changed(t)
        await self._pump_all()
        return self.view(tid)

    async def assign(self, tid: str, sid: str, worker: dict) -> dict:
        """Give a step that isn't running (or done) to another model."""
        t = self.get(tid)
        s = self.step(t, sid)
        who = pick(worker, await self.catalog(False), strict=True)
        if sid == PLAN or s["state"] not in ("queued", "failed", "stopped"):
            raise RuntimeError("That step is already running or done.")
        s["worker"] = who
        await self._changed(t)
        return self.view(tid)

    async def retry(self, tid: str, sid: str, worker: dict | None = None) -> dict:
        t = self.get(tid)
        s = self.step(t, sid)
        if sid == PLAN:
            return await self.replan(tid, "")
        who = pick(worker, await self.catalog(False), strict=True) if worker else None
        if s["state"] not in ("failed", "stopped"):
            raise RuntimeError("Only a step that failed or was stopped can be tried again.")
        self._again(t, s)  # notes who tried it before the worker changes
        s["worker"] = who or s["worker"]
        t["state"] = "working"
        await self._pump(t)
        return self.view(tid)

    async def skip(self, tid: str, sid: str) -> dict:
        t = self.get(tid)
        s = self.step(t, sid)
        if sid == PLAN or s["state"] not in ("queued", "failed", "stopped"):
            raise RuntimeError("That step can't be skipped now.")
        if t["state"] == "ready":
            raise RuntimeError("Take the step out of the plan instead.")
        s["state"], s["progress"], s["ended"] = "skipped", "Skipped by you", time.time()
        if t["state"] == "stuck":
            t["state"] = "working"
        await self._changed(t)
        await self._pump(t)
        return self.view(tid)

    async def message(self, tid: str, sid: str, text: str) -> dict:
        """Talk to a step: while it works (it hears it next) or after it ended (it picks up where it left off)."""
        t = self.get(tid)
        s = self.step(t, sid)
        text = str(text or "").strip()[:MAX_PROMPT]
        if not text:
            raise ValueError("Nothing to say.")
        if sid == PLAN:
            return await self.replan(tid, text)
        if not s["tries"] or s["state"] in ("queued", "skipped"):
            raise RuntimeError("That step hasn't started yet. Change what it says instead.")
        if t["state"] == "wrapping":
            raise RuntimeError("The result is being checked right now. Try again in a moment.")
        if s["state"] in ("stopped", "failed"):  # its conversation broke off: a new try, with these words
            self._again(t, s)
            s["note"] = text
            t["state"], t["error"] = "working", ""
            await self._pump(t)
            return self.view(tid)
        await self._log(t, s, {"type": "user", "text": text})
        t["state"], t["error"] = "working", ""
        await self._say(t, s, text)
        return self.view(tid)

    async def delete(self, tid: str) -> None:
        t = self.get(tid)
        if t["state"] in LIVE:
            raise RuntimeError("Stop it first.")
        self.items.pop(tid)
        if _TID.match(tid):
            await asyncio.to_thread(shutil.rmtree, self.dir / tid, True)
        await self.broadcast({"type": "team_gone", "team": tid})

    # ---------------------------------------------------------------- go-aheads
    def answer(self, approval_id: str, allow: bool, by: str | None) -> bool:
        return any(w.answer(approval_id, allow, by) for w in list(self.workers.values()))

    def pending(self) -> list[dict]:
        out = []
        for (tid, sid), w in self.workers.items():
            t = self.items.get(tid)
            if t:
                s = self.step(t, sid)
                out += [ev | {"task": {"id": tid, "step": sid, "title": t["title"], "from": s["title"], "team": True}}
                        for _, ev in w.pending.values()]
        return out

    def accounts_in_use(self) -> set[str]:
        return {s["worker"]["account"] for t in self.items.values() for s in [t["plan"], *t["steps"]] if s["state"] in RUNNING}

    async def shutdown(self) -> None:
        for job in list(self._jobs):
            job.cancel()
        for key in list(self.workers):
            await self._drop(key)
