"""CrewJobs 2.0 (scoped capability leases, multi-folder, model pinning, review stage) & Hybrid Missions (Crew <-> Team Tasks)."""
import asyncio
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_crew import World, meet, titles  # noqa: E402
from test_crewjobs import Brain, quiet as jobs_quiet, with_brain  # noqa: E402
from test_crewkit import pair, silent, with_kit  # noqa: E402
from alfredo.brain import Butler  # noqa: E402
from alfredo.crewjobs import Jobs, is_safe_test_command, may_write  # noqa: E402
from alfredo.records import Records  # noqa: E402
from alfredo.team import Teams  # noqa: E402


def with_jobs(c, script=silent, projects=None):
    return with_brain(c, script, projects=projects)


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def test_scoped_capability_leases_and_security_boundaries(w, tmp_path):
    app_dir = tmp_path / "app"
    shared_dir = tmp_path / "shared"
    private_dir = tmp_path / "private"
    for d in (app_dir, shared_dir, private_dir):
        d.mkdir()
    (app_dir / "main.py").write_text("print('hi')\n")
    (app_dir / ".env").write_text("SECRET=1\n")
    (shared_dir / "lib.py").write_text("X = 1\n")
    (private_dir / "notes.txt").write_text("private\n")

    # Unit checks on helpers
    assert may_write([app_dir, shared_dir], "Edit", {"file_path": str(app_dir / "main.py")}) is True
    assert may_write([app_dir, shared_dir], "Write", {"file_path": str(shared_dir / "new.py")}) is True
    assert may_write([app_dir, shared_dir], "Edit", {"file_path": str(app_dir / ".env")}) is False
    assert may_write([app_dir, shared_dir], "Edit", {"file_path": str(private_dir / "notes.txt")}) is False
    assert may_write([app_dir, shared_dir], "Edit", {"file_path": str(app_dir)}) is False

    assert is_safe_test_command("pytest") is True
    assert is_safe_test_command("python3 -m pytest tests/test_crew.py -q") is True
    assert is_safe_test_command("npm test") is True
    assert is_safe_test_command("npm run lint") is True
    assert is_safe_test_command("cargo test") is True
    assert is_safe_test_command("go test ./...") is True
    assert is_safe_test_command("ruff check .") is True
    assert is_safe_test_command("tsc --noEmit") is True

    # Chaining, eval flags, mutations, and redirects are strictly rejected
    assert is_safe_test_command("pytest && rm -rf /") is False
    assert is_safe_test_command("pytest; id") is False
    assert is_safe_test_command("pytest | cat") is False
    assert is_safe_test_command("pytest > /tmp/out") is False
    assert is_safe_test_command("python -c 'import os'") is False
    assert is_safe_test_command("ruff check --fix .") is False
    assert is_safe_test_command("rm -rf /tmp/x") is False

    # Gate integration test
    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        jb = with_jobs(b, projects={"app": app_dir, "shared": shared_dir, "private": private_dir})
        with_jobs(a)
        await meet(w, a, b)
        it = await a.add("Check app", who=b.id.pid, job=True)
        await w.settle()

        # Default (no leases): reads allowed in chosen folder, edits and bash commands ask
        j_strict = jb._new(b.item(it["id"]), "do", a.id.pid, "", "app")
        assert jb.gate(j_strict, "Read", {"file_path": str(app_dir / "main.py")}) == ""
        assert jb.gate(j_strict, "Read", {"file_path": str(shared_dir / "lib.py")}) == "ask"
        assert jb.gate(j_strict, "Edit", {"file_path": str(app_dir / "main.py")}) == "ask"
        assert jb.gate(j_strict, "Bash", {"command": "git status"}) == "ask"
        assert jb.gate(j_strict, "Bash", {"command": "pytest"}) == "ask"

        # With multi-folder + all 3 leases
        j_leased = jb._new(
            b.item(it["id"]), "do", a.id.pid, "",
            folders=["app", "shared"],
            caps=["edit", "readonly_cmd", "tests"],
        )
        assert jb.gate(j_leased, "Read", {"file_path": str(app_dir / "main.py")}) == ""
        assert jb.gate(j_leased, "Read", {"file_path": str(shared_dir / "lib.py")}) == ""
        assert jb.gate(j_leased, "Read", {"file_path": str(private_dir / "notes.txt")}) == "ask"
        assert jb.gate(j_leased, "Read", {"file_path": str(app_dir / ".env")}) == "ask"
        assert jb.gate(j_leased, "Edit", {"file_path": str(app_dir / "main.py")}) == ""
        assert jb.gate(j_leased, "Edit", {"file_path": str(shared_dir / "lib.py")}) == ""
        assert jb.gate(j_leased, "Edit", {"file_path": str(app_dir / ".env")}) == "ask"
        assert jb.gate(j_leased, "Edit", {"file_path": str(private_dir / "notes.txt")}) == "ask"
        assert jb.gate(j_leased, "Bash", {"command": "git status"}) == ""
        assert jb.gate(j_leased, "Bash", {"command": "pytest tests/"}) == ""
        assert jb.gate(j_leased, "Bash", {"command": "rm -rf /tmp/foo"}) == "ask"
        assert jb.gate(j_leased, "Bash", {"command": "pytest && touch /tmp/pwn"}) == "ask"
        # Sending files out ALWAYS asks
        assert jb.gate(j_leased, "mcp__alfred__job_send_file", {"path": str(app_dir / "main.py")}) == "ask"

    asyncio.run(go())


def test_multi_folder_and_worker_pinning(w, tmp_path):
    api_dir, web_dir = tmp_path / "api", tmp_path / "web"
    api_dir.mkdir()
    web_dir.mkdir()
    seen_task = {}

    async def script(b, _text):
        seen_task["folders"] = b.task.get("folders")
        seen_task["worker"] = b.task.get("worker")
        await b.tools["job_finish"]({"text": "All done across api and web."})

    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        with_jobs(a)
        jb = with_jobs(b, script=script, projects={"api": api_dir, "web": web_dir})
        await meet(w, a, b)
        it = await a.add("Update schema & UI", who=b.id.pid, job=True)
        await w.settle()

        worker = {"account": "codex", "model": "gpt-5.4", "effort": "high"}
        await jb.start(it["id"], folders=["api", "web"], caps=["edit", "tests"], worker=worker)
        await jobs_quiet(w, a, b)

        assert seen_task["folders"] == [api_dir.resolve(), web_dir.resolve()]
        assert seen_task["worker"] == worker
        s = jb.summary(it["id"])
        assert s["folders"] == ["api", "web"] and s["caps"] == ["edit", "tests"] and s["worker"] == worker
        assert a.item(it["id"])["state"] == "done"

    asyncio.run(go())


def test_deliverable_review_stage_revise_and_approve(w):
    turns = []

    async def script(b, text):
        turns.append(text)
        if len(turns) == 1:
            await b.tools["job_finish"]({"text": "First draft report."})
        else:
            await b.tools["job_finish"]({"text": "Revised draft with 98% coverage."})

    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        with_jobs(a)
        jb = with_jobs(b, script=script)
        await meet(w, a, b)
        it = await a.add("Audit auth module", who=b.id.pid, job=True)
        await w.settle()

        await jb.start(it["id"], review=True)
        await jobs_quiet(w, a, b)

        # Paused in review: NOT sent to Amir yet!
        assert jb.jobs[it["id"]]["state"] == "review"
        assert jb.jobs[it["id"]]["draft"] == "First draft report."
        assert a.item(it["id"])["state"] != "done"
        assert titles(b, "review")

        # Sara requests revisions -> Alfred wakes up and produces a 2nd draft
        await jb.say(it["id"], "Please add test coverage numbers")
        await jobs_quiet(w, a, b)
        assert len(turns) == 2
        assert jb.jobs[it["id"]]["state"] == "review"
        assert "98% coverage" in jb.jobs[it["id"]]["draft"]
        assert a.item(it["id"])["state"] != "done"

        # Sara edits and approves -> deliverable sent to Amir and task marked done
        await jb.approve(it["id"], "Verified audit: 98% coverage, no critical issues.")
        await w.settle()
        assert jb.jobs[it["id"]]["state"] == "done"
        assert a.item(it["id"])["state"] == "done"
        assert any("98% coverage, no critical issues" in x["text"] for x in a.jobs.jobs[it["id"]]["log"])

    asyncio.run(go())


def test_hybrid_mission_crew_item_to_local_team_task_and_auto_sync(w, tmp_path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()

    async def go():
        a, b, ka, kb = await pair(w, projects={"app": app_dir})

        # Fake Teams instance wired to Kit
        async def fake_catalog(_force=False):
            return [{"account": "default", "label": "Claude", "engine": "claude",
                     "models": [{"id": "claude-opus-4", "label": "Opus 4", "efforts": ["high"]}]}]

        class FakeTeams:
            def __init__(self):
                self.items = {}
                self.on_done = None
                self.catalog = fake_catalog

            async def create(self, goal, project, planner):
                tid = "m1234567890ab"
                t = {"id": tid, "title": goal.splitlines()[0][:80], "goal": goal, "project": project,
                     "planner": planner, "state": "planning", "result": ""}
                self.items[tid] = t
                return dict(t)

        teams = FakeTeams()
        ka.teams = teams
        teams.on_done = ka.sync_team_done

        # Create a 2-step Crew Mission: s1 (Amir) -> s2 (Sara)
        mid = "n" + "a" * 16
        ka.missions[mid] = {
            "id": mid, "mine": True, "by": a.id.pid, "goal": "Ship v2", "notes": "", "title": "Ship v2",
            "people": [a.id.pid, b.id.pid], "at": time.time(), "state": "ready", "error": "", "how": "",
            "list": "", "report": "",
            "steps": [
                {"id": "s1", "title": "Build API", "prompt": "Implement v2 endpoints", "who": a.id.pid,
                 "needs": [], "alfred": False, "due": "", "item": "", "state": "later", "report": ""},
                {"id": "s2", "title": "Run QA", "prompt": "Verify v2 endpoints", "who": b.id.pid,
                 "needs": ["s1"], "alfred": True, "due": "", "item": "", "state": "later", "report": ""},
            ],
        }
        await ka.launch(mid)
        await w.settle()
        s1_item = ka.missions[mid]["steps"][0]["item"]
        assert s1_item and ka.missions[mid]["steps"][1]["item"] == ""

        # Delegate Amir's Mission step to a local multi-model Team Task
        got = await ka.delegate_to_team(s1_item, project="app", auto_done=True)
        tid = got["tid"]
        assert tid in teams.items
        assert "Build API" in teams.items[tid]["goal"]
        assert ka.view()["team_links"][s1_item]["tid"] == tid
        assert a.item(s1_item)["state"] == "doing"

        # Local Team Task finishes -> auto-comments, marks s1 done, and advances Mission to offer s2 to Sara!
        teams.items[tid]["state"] = "done"
        teams.items[tid]["result"] = "Implemented all v2 endpoints and passed 42 tests."
        await teams.on_done(teams.items[tid])
        await w.settle()

        assert a.item(s1_item)["state"] == "done"
        assert any("42 tests" in c["text"] for c in a.item(s1_item)["comments"])
        assert ka.view()["team_links"][s1_item]["synced"] is True

        # Mission advanced: s2 is now created and offered to Sara with s1's Team Task report included!
        s2_item = ka.missions[mid]["steps"][1]["item"]
        assert s2_item and b.item(s2_item)["state"] == "offered"
        assert "42 tests" in b.item(s2_item)["notes"]

    asyncio.run(go())


def test_crewjobs_v2_voice_tools_and_http_api(w, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alfredo import server as srv

    app_dir = tmp_path / "app"
    app_dir.mkdir()

    async def script(b, _text):
        await b.tools["job_finish"]({"text": "API draft ready."})

    async def setup():
        a, b = w.make("amir", 1), w.make("sara", 2)
        with_kit(a)
        kb = with_kit(b, script=script, projects={"app": app_dir})
        jb = b.jobs
        await meet(w, a, b)
        it = await a.add("Draft changelog", who=b.id.pid, job=True)
        await w.settle()
        return a, b, jb, kb, it["id"]

    a, b, jb, kb, iid = asyncio.run(setup())

    # Test voice tool crew_job start (with review=True, caps, folders) + approve
    async def voice_flow():
        async def emit(_ev):
            pass
        home = tmp_path / "bt_home"
        home.mkdir()
        bt = Butler(home, tmp_path, "sara", emit, Records(home))
        bt.crew = b
        tools = {t.name: t.handler for t in bt.tool_list}

        r1 = await tools["crew_job"]({"id": iid, "do": "start", "folders": ["app"], "caps": ["readonly_cmd"], "review": True})
        assert "He's on it" in r1["content"][0]["text"]
        await jobs_quiet(w, a, b)
        assert jb.jobs[iid]["state"] == "review"

        r2 = await tools["crew_job"]({"id": iid, "do": "approve", "text": "Approved changelog draft."})
        assert "Approved" in r2["content"][0]["text"]
        assert jb.jobs[iid]["state"] == "done"

    asyncio.run(voice_flow())

    # Test FastAPI endpoints for CrewJobs 2.0 (choices, start with leases/review, approve)
    async def setup2():
        it2 = await a.add("Check release", who=b.id.pid, job=True)
        await w.settle()
        return it2["id"]

    iid2 = asyncio.run(setup2())

    async def fake_catalog(_force=False):
        return [{"account": "default", "label": "Claude", "engine": "claude",
                 "models": [{"id": "claude-sonnet-4", "label": "Sonnet 4", "efforts": ["medium"]}]}]

    monkeypatch.setattr(srv, "crew", b)
    monkeypatch.setattr(srv, "crew_jobs", jb)
    monkeypatch.setattr(srv, "kit", kb)
    monkeypatch.setattr(srv, "_project_names", lambda: ["app"])
    monkeypatch.setattr(srv, "_team_catalog", fake_catalog)
    monkeypatch.setattr(srv, "_device", lambda request, peer=False: {"id": "dev1", "name": "test"})

    client = TestClient(srv.app)
    choices = client.get("/api/crew/jobs")
    assert choices.status_code == 200
    assert choices.json()["projects"] == ["app"]
    assert choices.json()["models"][0]["model"] == "claude-sonnet-4"

    started = client.post(
        f"/api/crew/jobs/{iid2}/start",
        json={"folders": ["app"], "caps": ["edit", "tests"], "review": True,
              "worker": {"account": "default", "model": "claude-sonnet-4", "effort": "medium"}},
    )
    assert started.status_code == 200
    body = started.json()
    assert body["folders"] == ["app"] and body["caps"] == ["edit", "tests"] and body["review"] is True
    assert body["worker"]["model"] == "claude-sonnet-4"
