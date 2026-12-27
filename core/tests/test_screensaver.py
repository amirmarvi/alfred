"""The Linux screensaver and lock screen settings: what Alfred writes for the GNOME extension to read."""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="module")
def client():
    os.environ.setdefault("ALFREDO_HOME", tempfile.mkdtemp(prefix="alfredo-test-"))
    from fastapi.testclient import TestClient
    from alfredo import server
    phone = server.auth.redeem(server.auth.new_code(), "test phone")
    return TestClient(server.app), server, server.auth.issue("desktop", "test desktop"), phone


def test_only_this_computer_changes_the_screensaver(client, monkeypatch):
    c, server, desk, phone = client
    monkeypatch.setattr(server.shutil, "which", lambda _name: None)  # no GNOME here: nothing is enabled for real
    assert c.get("/api/screensaver").status_code == 401
    assert c.get("/api/screensaver", headers={"Authorization": f"Bearer {phone}"}).status_code == 403
    h = {"Authorization": f"Bearer {desk}"}
    v = c.get("/api/screensaver", headers=h).json()
    assert v["enabled"] is True and v["after_min"] == 5 and v["available"] is False and v["gnome"] is False


def test_settings_are_saved_for_the_extension(client, monkeypatch):
    c, server, desk, _ = client
    monkeypatch.setattr(server.shutil, "which", lambda _name: None)
    h = {"Authorization": f"Bearer {desk}"}
    v = c.put("/api/screensaver", headers=h, json={"after_min": 10, "lock_after_min": 3, "lock_screen": False}).json()
    assert v["after_min"] == 10 and v["lock_after_min"] == 10  # it never locks before the screensaver starts
    assert v["lock_screen"] is False
    saved = json.loads(server.SAVER_FILE.read_text())
    assert saved == {"enabled": True, "after_min": 10, "lock_after_min": 10, "lock_screen": False, "port": server.PORT}
    assert oct(server.SAVER_FILE.stat().st_mode & 0o777) == "0o600"
    assert c.put("/api/screensaver", headers=h, json={"after_min": "soon"}).status_code == 400
    assert c.put("/api/screensaver", headers=h, json={"lock_after_min": 0}).json()["lock_after_min"] == 0  # never lock
