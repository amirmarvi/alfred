"""Daily rules: when they fire, what they may do, and how they're cleaned."""
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo.brain import Butler  # noqa: E402
from alfredo.records import Records, clean_rituals  # noqa: E402
from alfredo.schedule import Scheduler, due  # noqa: E402

RULE = {"name": "Report", "prompt": "send me the report", "at": "08:00"}
MON_7 = datetime(2026, 12, 21, 7, 0)  # a Monday
MON_8 = datetime(2026, 12, 21, 8, 0, 30)


def test_clean_keeps_good_rules_and_drops_bad_times():
    out = clean_rituals([
        {"name": "A", "prompt": "a", "at": "8:05", "days": ["Monday", "fri", "xyz"]},
        {"name": "B", "prompt": "b", "at": "25:00"},
        {"name": "C", "prompt": "c", "at": "07:30", "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]},
        {"name": "", "prompt": "nothing"},
        "junk",
    ])
    assert out == [
        {"name": "A", "prompt": "a", "at": "08:05", "days": ["mon", "fri"]},
        {"name": "B", "prompt": "b"},
        {"name": "C", "prompt": "c", "at": "07:30"},
    ]


def test_fires_once_at_its_time():
    fire, state = due([RULE], {}, MON_7)
    assert fire == [] and state == {"Report|08:00": ""}
    fire, state = due([RULE], state, MON_8)
    assert fire == [RULE] and state["Report|08:00"] == "2026-12-21"
    fire, _ = due([RULE], state, MON_8.replace(minute=30))
    assert fire == []


def test_new_rule_after_its_time_waits_for_tomorrow():
    fire, state = due([RULE], {}, datetime(2026, 12, 21, 9, 0))
    assert fire == []
    fire, _ = due([RULE], state, datetime(2026, 12, 22, 8, 1))
    assert fire == [RULE]


def test_only_on_its_days_and_not_too_late():
    weekend = {**RULE, "days": ["sat", "sun"]}
    _, state = due([weekend], {}, MON_7)
    assert due([weekend], state, MON_8)[0] == []
    _, state = due([RULE], {}, MON_7)
    fire, state = due([RULE], state, datetime(2026, 12, 21, 12, 0))  # asleep past the grace
    assert fire == [] and state["Report|08:00"] == "2026-12-21"


def test_scheduler_runs_rules_and_announces_edits(tmp_path):
    rec = Records(tmp_path)
    ran, shown = [], []

    async def run(r):
        ran.append(r["name"])

    async def changed(items):
        shown.append(items)

    s = Scheduler(tmp_path, rec, run, changed)
    rec.set_rituals([RULE])
    asyncio.run(s.tick(MON_7))
    asyncio.run(s.tick(MON_8))
    assert ran == ["Report"] and len(shown) == 1
    assert json.loads((tmp_path / "schedule.json").read_text()) == {"Report|08:00": "2026-12-21"}


@pytest.fixture
def butler(tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(); work.mkdir()

    async def broadcast(ev):
        pass

    rec = Records(home)
    rec.set_access("full")
    return Butler(home, work, "tester", broadcast, rec)


def gate(b, name, data):
    return asyncio.run(b._can_use_tool(name, data, None))


def test_scheduled_run_is_read_only_even_with_full_access(butler):
    butler.rule = RULE
    assert isinstance(gate(butler, "Bash", {"command": "kubectl get pods -A"}), PermissionResultAllow)
    assert isinstance(gate(butler, "Read", {"file_path": "/etc/hosts"}), PermissionResultAllow)
    assert isinstance(gate(butler, "mcp__alfred__send_to_phone", {"path": "/tmp/x"}), PermissionResultAllow)
    assert isinstance(gate(butler, "Write", {"file_path": str(butler.reports / "r.md"), "content": "x"}), PermissionResultAllow)
    assert isinstance(gate(butler, "Write", {"file_path": str(butler.reports / ".." / "evil.sh")}), PermissionResultDeny)
    assert isinstance(gate(butler, "Bash", {"command": "kubectl delete pod x"}), PermissionResultDeny)
    assert isinstance(gate(butler, "Edit", {"file_path": str(butler.records.rituals_file)}), PermissionResultDeny)
    butler.rule = None
    assert isinstance(gate(butler, "Bash", {"command": "kubectl delete pod x"}), PermissionResultAllow)


def test_alfred_may_edit_rules_without_asking(butler):
    butler.records.set_access("ask")
    assert isinstance(gate(butler, "Write", {"file_path": str(butler.records.rituals_file), "content": "[]"}), PermissionResultAllow)
