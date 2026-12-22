import json
import stat
import time
from types import SimpleNamespace

import pytest

from alfredo.accounts import DEFAULT, FREE, Accounts, describe_limit

TOKEN = "sk-ant-oat01-" + "x" * 60


def info(status, util=None, kind="five_hour", resets=None):
    return SimpleNamespace(status=status, utilization=util, rate_limit_type=kind, resets_at=resets)


def test_default_is_this_computers_login(tmp_path):
    acc = Accounts(tmp_path)
    assert acc.names() == [FREE, DEFAULT]
    assert acc.active() == DEFAULT
    assert acc.env() == {}


def test_add_switch_and_env(tmp_path):
    acc = Accounts(tmp_path)
    acc.add("work", TOKEN)
    acc.set_active("work")
    assert acc.env() == {"CLAUDE_CODE_OAUTH_TOKEN": TOKEN}
    assert stat.S_IMODE((tmp_path / "accounts.json").stat().st_mode) == 0o600


def test_public_never_shows_tokens(tmp_path):
    acc = Accounts(tmp_path)
    acc.add("work", TOKEN)
    assert TOKEN not in json.dumps(acc.public())


def test_rejects_bad_input(tmp_path):
    acc = Accounts(tmp_path)
    for name, token in [("work", "not-a-token"), ("work", TOKEN + " x"), (DEFAULT, TOKEN), ("../x", TOKEN), ("", TOKEN)]:
        with pytest.raises(ValueError):
            acc.add(name, token)
    with pytest.raises(KeyError):
        acc.set_active("nobody")


def test_removing_the_active_one_falls_back(tmp_path):
    acc = Accounts(tmp_path)
    acc.add("work", TOKEN)
    acc.set_active("work")
    acc.remove("work")
    assert acc.active() == DEFAULT and acc.env() == {}


def test_limits_and_best_other(tmp_path):
    acc = Accounts(tmp_path)
    acc.add("a", TOKEN)
    acc.add("b", TOKEN)
    acc.set_active("a")
    acc.note_limit(info("rejected", 1.0, resets=time.time() + 3600))
    acc.set_active("b")
    new, prev = acc.note_limit(info("allowed_warning", 0.9))
    assert prev is None and new["utilization"] == 0.9
    assert acc.best_other() == DEFAULT  # "a" is out; default has no known usage
    acc.set_active("a")
    assert acc.best_other() in (DEFAULT,)  # b is at 90%, default at 0


def test_an_expired_rejection_counts_as_free(tmp_path):
    acc = Accounts(tmp_path)
    acc.add("a", TOKEN)
    acc.set_active("a")
    acc.note_limit(info("rejected", 1.0, resets=time.time() - 10))
    acc.set_active(DEFAULT)
    acc.note_limit(info("allowed_warning", 0.95))
    assert acc.best_other() == "a"


def test_describe_limit():
    assert "86% of its 5-hour limit" in describe_limit("work", {"status": "allowed_warning", "type": "five_hour", "utilization": 0.86})
    assert "hit its weekly limit" in describe_limit("work", {"status": "rejected", "type": "seven_day"})
