"""What a company decides (company.py), and reaching its servers (net.py, Jira Cloud, Mattermost under a path)."""
import asyncio
import datetime
import http.server
import ipaddress
import json
import ssl
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_jira  # noqa: E402
import fake_mattermost  # noqa: E402
from alfredo import company as C  # noqa: E402
from alfredo import net  # noqa: E402
from alfredo.board import Board, BoardError, Choose  # noqa: E402
from alfredo.mattermost import ChatError, Mattermost  # noqa: E402


@pytest.fixture
def rule(tmp_path, monkeypatch):
    f = tmp_path / "company.json"
    monkeypatch.setattr(C.company, "path", f)

    def write(d):
        f.write_text(d if isinstance(d, str) else json.dumps(d))
    yield write
    f.unlink(missing_ok=True)
    C.company.public()


def test_the_file(rule, tmp_path):
    c = C.company
    assert c.public() == {"name": "", "problem": "", "off": []} and not c.asks("jira") and not c.refuses("jira", "https://any.example")
    rule({"name": "Acme", "off": ["vault"], "ask": ["jira"], "jira": {"url": "https://Jira.acme.example/", "only": True}, "vault_lock_minutes": 60})
    assert c.public()["off"] == ["vault", "opsvault"] and c.asks("jira") and not c.asks("mattermost") and c.lock == 60
    assert not c.refuses("jira", "https://jira.acme.example:443") and "only" in c.refuses("jira", "https://jira.acme.example.evil.example")
    assert not c.refuses("mattermost", "https://any.example")
    for bad in ("{", "[]", {"of": ["vault"]}, {"off": ["matermost"]}, {"off": "vault"}, {"jira": {"url": "http://jira.acme.example"}}, {"jira": {"only": True}},
                {"jira": {"url": "https://a.example", "only": "yes"}}, {"ca_file": "ca.pem"}, {"vault_lock_minutes": 5}):
        rule(bad)
        assert len(c.public()["off"]) == 6 and "administrator" in c.why_off("jira") and c.asks("jira"), bad   # a mistake never loosens anything
    (tmp_path / "company.json").unlink()
    assert not c.public()["off"]


def test_jira_cloud(tmp_path):
    url, s, stop = fake_jira.start(cloud=True)
    b = Board(tmp_path)

    async def go():
        with pytest.raises(BoardError, match="email"):
            await b.connect("https://acme.atlassian.net/jira/software/projects/SHOP", "x")
        with pytest.raises(BoardError, match="token"):
            await b.connect(url, fake_jira.TOKEN)                                             # no email: not how Cloud signs in
        s["page"] = 2
        await b.connect(url, fake_jira.TOKEN, fake_jira.EMAIL)
        assert b.jira.cloud and len(b.issues) == 4 and not b.more                             # two pages
        assert [p["key"] for p in await b.where()] == ["SHOP", "OPS"]
        with pytest.raises(Choose, match="Team"):
            await b.add("Rotate the keys", where="jira", project="OPS")
        got = await b.add("Rotate the keys", where="jira", project="OPS", fields={"Team": "Core"}, priority="urgent")
        assert got["id"] == "OPS-41"
        await b.change("SHOP-31", assign="Lena Ortiz")
        await b.change("SHOP-31", assign="me")
        assert [c[2] for c in s["calls"] if c[1].endswith("/assignee")] == [{"accountId": "1:lena"}, {"accountId": "5b10:sam"}]
        with pytest.raises(BoardError, match="Lena Ortiz, Leo Ortiz"):
            await b.change("SHOP-31", assign="ortiz")
        await b.change("SHOP-31", to="In Review", comment="Look")
        assert (await b.get("SHOP-31"))["status"] == "In Review" and Board(tmp_path).jira.cloud
    asyncio.run(go())
    stop()


def test_many_issues_come_in_pages(tmp_path):
    url, s, stop = fake_jira.start()
    for n in range(100, 450):
        s["issues"][f"SHOP-{n}"] = fake_jira.issue(f"SHOP-{n}", f"Issue {n}")
    b = Board(tmp_path)
    asyncio.run(b.connect(url, fake_jira.TOKEN))
    assert len(b.issues) == 300 and b.view()["jira"]["more"] == 300                            # and the page says so
    stop()


def test_only_the_companys_servers(rule, tmp_path):
    url, s, stop = fake_jira.start()
    murl, ms, mstop = fake_mattermost.start(under="/chat")
    b, m = Board(tmp_path), Mattermost(tmp_path)

    async def go():
        await b.connect(url, fake_jira.TOKEN)
        got = await m.connect(murl + "/chat/main/channels/town-square", token=fake_mattermost.TOKEN)   # the address of a channel, pasted
        assert got["url"] == murl + "/chat" and got["chats"]
        loop = asyncio.create_task(m.loop())
        for _ in range(200):
            if m.live:
                break
            await asyncio.sleep(.02)
        assert m.live                                                                         # the live line works under a path too
        loop.cancel()
        with pytest.raises(ChatError, match="no Mattermost"):
            await m.connect(murl, token=fake_mattermost.TOKEN)
        rule({"name": "Acme", "jira": {"url": "https://jira.acme.example", "only": True}, "mattermost": {"url": murl + "/chat", "only": True}})
        assert not b.jira.on and m.on
        assert b.view()["jira"]["preset"] == "https://jira.acme.example"
        n = len(s["calls"])
        for do in (b.connect(url, fake_jira.TOKEN), b.change("SHOP-31", comment="x"), b.find("shop")):
            with pytest.raises(BoardError, match="Acme allows only"):
                await do
        assert len(s["calls"]) == n                                                           # nothing went out
        assert (await m.connect(murl + "/chat/main/channels/x", token=fake_mattermost.TOKEN))["on"]
        rule({"name": "Acme", "off": ["mattermost"]})
        assert not m.on and "turned off by Acme" in m.view()["off"]
        with pytest.raises(ChatError, match="turned off"):
            await m.posts(fake_mattermost.OPS)
    asyncio.run(go())
    stop()
    mstop()


def test_the_vault_and_the_brain_follow(rule, tmp_path, monkeypatch):
    from claude_agent_sdk import PermissionResultAllow as Yes, PermissionResultDeny as No
    from alfredo import vault as V
    from alfredo.brain import Butler
    from alfredo.records import Records
    monkeypatch.setattr(V, "N", 2 ** 10)
    v = V.Vault(tmp_path)
    v.create("correct horse battery")
    v.set_lock(0)
    rule({"name": "Acme", "vault_lock_minutes": 60, "ask": ["mattermost", "jira"]})
    assert v.lock_minutes == 60
    with pytest.raises(V.VaultError, match="60 minutes"):
        v.set_lock(240)

    async def quiet(_):
        pass
    b, asked = Butler(tmp_path, tmp_path, "sam", quiet, Records(tmp_path)), []

    async def ask(name, *a):
        asked.append(name)
        return No(message="asked")
    b._ask_person = ask
    b.records.set_access("full")
    gate = lambda n, d: b._can_use_tool("mcp__alfred__" + n, d, None)  # noqa: E731

    async def go():
        await gate("mattermost_send", {"to": "x", "text": "y"})
        await gate("task_add", {"title": "x", "where": "jira"})
        await gate("task_change", {"id": "SHOP-31", "comment": "x"})
        assert len(asked) == 3
        for own in (("task_add", {"title": "x"}), ("task_change", {"id": "T-1", "to": "done"}), ("task_change", {"id": "crew:1", "to": "done"})):
            assert isinstance(await gate(*own), Yes)                                          # Jira's rule isn't about these
        rule({"name": "Acme", "off": ["vault", "mattermost", "jira", "skills"]})
        for n in ("mattermost_read", "vault_find", "jira_search", "save_skill"):
            assert "turned off by Acme" in (await gate(n, {})).message
    asyncio.run(go())


def test_the_api_follows(rule):
    from alfredo.server import _company_says
    rule({"name": "Acme", "off": ["opsvault", "skills", "mattermost"]})
    closed = lambda m, p: bool(_company_says(m, p))  # noqa: E731
    assert closed("POST", "/api/vault/ops-list") and closed("POST", "/api/mattermost/send") and closed("POST", "/api/skills/write")
    assert not closed("GET", "/api/skills") and not closed("GET", "/api/vault") and not closed("POST", "/api/mattermost/disconnect")
    rule({"off": ["vault"]})
    assert closed("GET", "/api/vault") and closed("POST", "/api/vault/unlock") and closed("POST", "/api/vault/ops-list")


def _authority(folder: Path):
    """A company's own certificate authority of the plain old kind, and a server it signed."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    name = lambda n: x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, n)])  # noqa: E731
    now, ca, key = datetime.datetime.now(datetime.timezone.utc), ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    made = lambda who, pub: x509.CertificateBuilder().subject_name(name(who)).issuer_name(name("Acme CA")).public_key(pub).serial_number(x509.random_serial_number()) \
        .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=9))  # noqa: E731
    root = made("Acme CA", ca.public_key()).add_extension(x509.BasicConstraints(True, None), False).sign(ca, hashes.SHA256())
    leaf = made("server", key.public_key()).add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False).sign(ca, hashes.SHA256())
    pem = serialization.Encoding.PEM
    (folder / "ca.pem").write_bytes(root.public_bytes(pem))
    (folder / "server.pem").write_bytes(leaf.public_bytes(pem) + key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def test_certificates(rule, tmp_path):
    _authority(tmp_path)

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "server.pem")
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"https://127.0.0.1:{srv.server_address[1]}"
    get = lambda u: net.open(urllib.request.Request(u), 5).read()  # noqa: E731
    with pytest.raises(OSError) as e:
        get(url)
    assert "doesn't trust its certificate" in net.why(e.value) and "administrator" in net.why(e.value)
    rule({"ca_file": str(tmp_path / "ca.pem")})
    assert get(url) == b"ok"
    with pytest.raises(OSError):
        get(url.replace("127.0.0.1", "localhost"))                                            # signed, but for another name
    rule({"ca_file": str(tmp_path / "gone.pem")})
    with pytest.raises(OSError) as e:
        get(url)
    assert "gone.pem" in net.why(e.value)
    rule({"name": "Acme", "ca_file": str(tmp_path / "ca.pem"), "jira": {"url": url}, "mattermost": {"url": "https://127.0.0.1:1"}})
    r = subprocess.run([sys.executable, "-m", "alfredo.company", str(tmp_path / "company.json")], capture_output=True, text=True, timeout=30, cwd=Path(C.__file__).parents[1])
    assert r.returncode == 1 and "is right: Acme" in r.stdout and f"{url} answers." in r.stdout and "https://127.0.0.1:1 does not answer" in r.stdout
    srv.shutdown()


def test_bash_on_windows(monkeypatch, tmp_path):
    from alfredo import brain
    assert brain.shell_for("x") == ["bash", "-c", "x"]
    monkeypatch.setattr(brain.sys, "platform", "win32")
    for k in ("CLAUDE_CODE_GIT_BASH_PATH", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(brain.shutil, "which", lambda _: None)
    with pytest.raises(OSError, match="Git for Windows"):
        brain.shell_for("x")
    (tmp_path / "Git" / "bin").mkdir(parents=True)
    (tmp_path / "Git" / "bin" / "bash.exe").write_text("")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    assert brain.shell_for("x")[0].endswith("bash.exe")


def test_public_certificates_come_along():
    """net.py and release.py count on certifi: a package that left it out once shipped without a certificate list."""
    import tomllib
    assert "certifi" in tomllib.loads((Path(C.__file__).parents[1] / "pyproject.toml").read_text())["project"]["dependencies"]
    assert len(net.context().get_ca_certs()) > 100
