"""send_to_phone: what may leave the computer, and how it's stored and found again."""
import asyncio
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo.brain import Butler  # noqa: E402
from alfredo.records import Records  # noqa: E402


@pytest.fixture
def butler(tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(); work.mkdir()
    sent = []

    async def broadcast(ev):
        sent.append(ev)

    b = Butler(home, work, "tester", broadcast, Records(home))
    b.sent = sent
    return b


def run(coro):
    return asyncio.run(coro)


def test_sends_a_file_and_serves_it_back(butler, tmp_path):
    f = tmp_path / "work" / "report 1.pdf"
    f.write_bytes(b"%PDF-1.7 hello")
    ev = run(butler.share_file(str(f), "the cluster report"))
    assert ev["type"] == "file" and ev["name"] == "report 1.pdf" and ev["mime"] == "application/pdf"
    assert ev["size"] == 14 and ev["note"] == "the cluster report"
    assert butler.sent[-1] == ev and butler.history[-1] == ev
    served = butler.outbox_file(ev["id"])
    assert served.read_bytes() == b"%PDF-1.7 hello"
    assert oct(served.stat().st_mode)[-3:] == "600"


def test_relative_paths_resolve_in_the_workdir(butler, tmp_path):
    (tmp_path / "work" / "a.txt").write_text("x")
    assert run(butler.share_file("a.txt"))["name"] == "a.txt"


@pytest.mark.parametrize("bad", ["/nonexistent/file.pdf", "/tmp"])
def test_refuses_missing_files_and_folders(butler, bad):
    with pytest.raises(ValueError):
        run(butler.share_file(bad))


def test_refuses_empty_files(butler, tmp_path):
    (tmp_path / "work" / "empty").write_bytes(b"")
    with pytest.raises(ValueError):
        run(butler.share_file(str(tmp_path / "work" / "empty")))


def test_never_sends_alfreds_own_keys(butler, tmp_path):
    secret = tmp_path / "home" / "devices.json"
    secret.write_text("{}")
    with pytest.raises(ValueError, match="stay on this computer"):
        run(butler.share_file(str(secret)))
    link = tmp_path / "work" / "innocent.json"
    link.symlink_to(secret)
    with pytest.raises(ValueError):
        run(butler.share_file(str(link)))


@pytest.mark.parametrize("fid", ["", "../devices.json", "a/b", "x" * 40, "short"])
def test_file_ids_cannot_escape_the_outbox(butler, fid):
    assert butler.outbox_file(fid) is None
