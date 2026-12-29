"""Part 3 UX polish: Visual Diff approvals (unified diffs for Write/Edit/MultiEdit) and Cave Chronicle (/api/chronicle)."""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core"))

from alfredo.brain import Butler, approval_diff  # noqa: E402
from alfredo.records import Records  # noqa: E402


def test_approval_diff_for_edit_multiedit_and_write(tmp_path):
    home = tmp_path / "alfred_home"
    home.mkdir()
    secret_file = home / "state.json"
    secret_file.write_text('{"secret":"never_read"}\n')

    # Edit diff
    d_edit = approval_diff("Edit", {
        "file_path": str(tmp_path / "app.py"),
        "old_string": "x = 1\ny = 2\n",
        "new_string": "x = 1\ny = 42\n",
    }, home=home)
    assert "-y = 2" in d_edit and "+y = 42" in d_edit and "--- a/app.py" in d_edit

    # MultiEdit diff
    d_multi = approval_diff("MultiEdit", {
        "file_path": str(tmp_path / "app.py"),
        "edits": [
            {"old_string": "a = 1\n", "new_string": "a = 2\n"},
            {"old_string": "b = 3\n", "new_string": "b = 4\n"},
        ],
    }, home=home)
    assert "-a = 1" in d_multi and "+a = 2" in d_multi and "-b = 3" in d_multi and "+b = 4" in d_multi

    # Write new file -> /dev/null -> +++ b/new.txt
    d_new = approval_diff("Write", {
        "file_path": str(tmp_path / "new.txt"),
        "content": "hello\nworld\n",
    }, home=home)
    assert "--- /dev/null" in d_new and "+hello" in d_new and "+world" in d_new

    # Write existing file -> real diff against on-disk content
    target = tmp_path / "existing.py"
    target.write_text("old_line = True\nkeep = 1\n")
    d_upd = approval_diff("Write", {
        "file_path": str(target),
        "content": "old_line = False\nkeep = 1\n",
    }, home=home)
    assert "-old_line = True" in d_upd and "+old_line = False" in d_upd

    # Write targeting Alfred's own config dir never reads existing secret file
    d_home = approval_diff("Write", {
        "file_path": str(secret_file),
        "content": '{"clean": true}\n',
    }, home=home)
    assert "never_read" not in d_home and "--- /dev/null" in d_home

    # Bash produces no file diff
    assert approval_diff("Bash", {"command": "ls -la"}, home=home) == ""


def test_ask_person_emits_diff_on_approval_event(tmp_path):
    events = []

    async def emit(ev):
        events.append(ev)

    home = tmp_path / "bt"
    home.mkdir()
    rec = Records(home)
    bt = Butler(home, tmp_path, "amir", emit, rec)

    async def go():
        task = asyncio.create_task(bt._ask_person(
            "Edit",
            {"file_path": str(tmp_path / "main.py"), "old_string": "v = 1\n", "new_string": "v = 2\n"},
            "main.py", "normal", None,
        ))
        for _ in range(50):
            await asyncio.sleep(0.01)
            if bt.pending:
                break
        aid = next(iter(bt.pending))
        bt.answer(aid, False, "test")
        await task

    asyncio.run(go())
    appr = next(e for e in events if e.get("type") == "approval")
    assert "-v = 1" in appr.get("diff", "") and "+v = 2" in appr.get("diff", "")


def test_cave_chronicle_api_merges_and_filters(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alfredo import server as srv
    from alfredo.undo import UndoStack

    home = tmp_path / "chr_home"
    home.mkdir()
    rec = Records(home)
    rec.audit("Bash", "git status", "normal", "auto", None, None)
    rec.audit("Bash", "kubectl apply -f deploy.yaml", "high", "allowed", "phone", "prod")

    undo = UndoStack(home)
    f = tmp_path / "demo.txt"
    f.write_text("before")
    snap = undo.snapshot_file(str(f), tool="Edit")
    assert snap is not None

    monkeypatch.setattr(srv, "records", rec)
    monkeypatch.setattr(srv.butler, "undo", undo)
    monkeypatch.setattr(srv, "_device", lambda request, peer=False: {"id": "dev1", "name": "test"})

    client = TestClient(srv.app)
    r_all = client.get("/api/chronicle")
    assert r_all.status_code == 200
    items = r_all.json()["items"]
    kinds = {x["kind"] for x in items}
    assert "action" in kinds and "undo" in kinds
    assert any(x.get("undo_id") == snap["id"] for x in items)

    # Filter by kind=undo
    r_undo = client.get("/api/chronicle?kind=undo")
    assert r_undo.status_code == 200
    assert all(x["kind"] == "undo" for x in r_undo.json()["items"])

    # Search filter q=deploy.yaml
    r_q = client.get("/api/chronicle?q=deploy.yaml")
    assert r_q.status_code == 200
    assert len(r_q.json()["items"]) >= 1
    assert all("deploy.yaml" in (x["title"] + " " + x["detail"]).lower() for x in r_q.json()["items"])
