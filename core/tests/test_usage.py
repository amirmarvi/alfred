import json

from alfredo import accounts as accounts_mod
from alfredo.accounts import DEFAULT, Accounts
from alfredo.usage import Store, fetch, shape

SAMPLE = {"five_hour": {"utilization": 14.0, "utilization_precise": 13.7, "resets_at": "2026-12-20T22:50:00+00:00"},
          "seven_day": {"utilization": 60.0, "resets_at": "2026-12-21T04:00:00+00:00"},
          "seven_day_opus": None, "seven_day_sonnet": None,
          "extra_usage": {"is_enabled": False, "monthly_limit": 4000, "used_credits": 0.0}}


def test_shape_keeps_only_real_meters():
    meters, extra = shape(SAMPLE)
    assert [(m["key"], m["pct"]) for m in meters] == [("five_hour", 13.7), ("seven_day", 60.0)]
    assert extra is None
    _, extra = shape({**SAMPLE, "extra_usage": {"is_enabled": True, "utilization": 12, "used_credits": 5, "monthly_limit": 40, "currency": "USD"}})
    assert extra == {"pct": 12.0, "used": 5, "limit": 40, "currency": "USD"}


def test_token_accounts_explain_why_there_is_no_usage():
    r = fetch("old", {"kind": "token", "token": "sk-ant-oat01-x"}, may_renew=False)
    assert not r["ok"] and "Sign in" in r["why"]


def test_login_account_runs_in_its_own_folder_sharing_conversations(tmp_path, monkeypatch):
    shared = tmp_path / "shared-projects"
    monkeypatch.setattr(accounts_mod, "SHARED_PROJECTS", shared)
    acc = Accounts(tmp_path)
    folder = acc.new_dir("Work Mac")
    assert folder.parent == tmp_path / "accounts" and (folder / "projects").resolve() == shared.resolve()
    acc.add_login("work", folder, "Claude Code-credentials-abc", "me@example.com", "max")
    acc.set_active("work")
    assert acc.env() == {"CLAUDE_CONFIG_DIR": str(folder)}
    pub = json.dumps(acc.public())
    assert "me@example.com" in pub and "credentials-abc" not in pub
    acc.remove("work")
    assert not folder.exists() and shared.exists() and acc.active() == DEFAULT


def test_drop_dir_never_leaves_alfreds_folder(tmp_path):
    acc = Accounts(tmp_path)
    outside = tmp_path / "keep"
    outside.mkdir()
    acc.drop_dir(outside)
    assert outside.exists()


def test_store_reads_credentials_file_off_mac(tmp_path, monkeypatch):
    import alfredo.usage as u
    monkeypatch.setattr(u, "MAC", False)
    (tmp_path / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "a"}}))
    st = Store({"kind": "login", "dir": str(tmp_path)})
    assert st.read()["claudeAiOauth"]["accessToken"] == "a"
    assert st.write({"claudeAiOauth": {"accessToken": "b"}}) and st.read()["claudeAiOauth"]["accessToken"] == "b"
