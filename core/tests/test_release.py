"""Installed Alfred's updates: signed manifests, the publishing routes, the checker, the root-side script."""
import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from alfredo import release
from alfredo.release import Releases, Updater, verify, vkey

ROOT = Path(__file__).resolve().parents[2]


def keypair():
    k = Ed25519PrivateKey.generate()
    return k, base64.b64encode(k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode()


def make_release(tmp: Path, key, version="2026.12.23.0900", content=b"deb-bytes"):
    name = f"alfred_{version}_amd64.deb"
    (tmp / name).write_bytes(content)
    manifest = json.dumps({"package": "alfred", "version": version, "file": name,
                           "sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}).encode()
    (tmp / "latest.json").write_bytes(manifest)
    sig = base64.b64encode(key.sign(manifest)).decode()
    (tmp / "latest.sig").write_text(sig)
    return name, manifest, sig


def installed(tmp: Path, pub: str, version="2026.12.22.1000") -> Path:
    d = tmp / "opt"
    d.mkdir()
    (d / "VERSION").write_text(version + "\n")
    (d / "release.pub").write_text(pub)
    return d


def test_versions_compare_as_numbers():
    assert vkey("2026.12.22.1000") < vkey("2026.12.22.1001") < vkey("2027.1.1.0")
    assert vkey("dev") == () and vkey("1.2; rm -rf /") == ()


def test_signature_and_fields_are_checked(tmp_path):
    key, pub = keypair()
    _, manifest, sig = make_release(tmp_path, key)
    assert verify(manifest, sig, pub)["version"] == "2026.12.23.0900"
    with pytest.raises(ValueError):
        verify(manifest.replace(b"0900", b"0901"), sig, pub)  # tampered
    _, other_pub = keypair()
    with pytest.raises(ValueError):
        verify(manifest, sig, other_pub)  # signed by someone else
    bad = json.dumps({"package": "alfred", "version": "1.0", "file": "../../etc/passwd", "sha256": "0" * 64, "size": 1}).encode()
    with pytest.raises(ValueError):
        verify(bad, base64.b64encode(key.sign(bad)).decode(), pub)  # good signature, unsafe file name


def test_publisher_serves_only_the_named_file(tmp_path):
    key, _ = keypair()
    rel = Releases(tmp_path)
    assert rel.latest() is None
    (tmp_path / "release").mkdir()
    name, _, _ = make_release(tmp_path / "release", key)
    assert rel.latest() is not None
    assert rel.file(name) == tmp_path / "release" / name
    assert rel.file("alfred_2026.1.1_amd64.deb") is None
    assert rel.file("latest.json") is None


def fake_source(monkeypatch, files: dict, seen: list | None = None):
    seen = [] if seen is None else seen
    class R:
        def __init__(self, data): self.data = data
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n=-1):
            out, self.data = (self.data, b"") if n < 0 else (self.data[:n], self.data[n:])
            return out

    def urlopen(req, timeout=None, context=None):
        url = req if isinstance(req, str) else req.full_url
        seen.append(req)
        for path, data in files.items():
            if url.endswith(path) or url.split("?")[0].endswith(path):
                return R(data)
        raise OSError("404")
    monkeypatch.setattr(release.urllib.request, "urlopen", urlopen)


def test_updater_finds_newer_signed_versions_only(tmp_path, monkeypatch):
    key, pub = keypair()
    pubdir = tmp_path / "pub"
    pubdir.mkdir()
    name, manifest, sig = make_release(pubdir, key, content=b"x" * 1000)
    inst = installed(tmp_path, pub)
    fake_source(monkeypatch, {"/api/release/latest": json.dumps({"manifest": manifest.decode(), "sig": sig}).encode(),
                              f"/api/release/file/{name}": (pubdir / name).read_bytes()})
    up = Updater(None, install=str(inst), source="http://pc:47900", cache=tmp_path / "cache")
    assert up.enabled and up.current == "2026.12.22.1000"
    assert up.check()["version"] == "2026.12.23.0900"
    path = up.download()
    assert path.read_bytes() == b"x" * 1000 and (tmp_path / "cache" / "manifest.sig").read_text() == sig

    (inst / "VERSION").write_text("2026.12.23.0900")  # already on it
    assert up.check() is None

    (inst / "VERSION").write_text("2026.12.22.1000")
    _, evil_pub = keypair()
    (inst / "release.pub").write_text(evil_pub)  # published by a key this install doesn't trust
    assert up.check() is None and "Couldn't check" in up.error


def test_download_must_match_the_signed_hash(tmp_path, monkeypatch):
    key, pub = keypair()
    pubdir = tmp_path / "pub"
    pubdir.mkdir()
    name, manifest, sig = make_release(pubdir, key)
    fake_source(monkeypatch, {"/api/release/latest": json.dumps({"manifest": manifest.decode(), "sig": sig}).encode(),
                              f"/api/release/file/{name}": b"something else"})
    up = Updater(None, install=str(installed(tmp_path, pub)), source="http://pc:47900", cache=tmp_path / "cache")
    up.check()
    with pytest.raises(ValueError):
        up.download()
    assert not any((tmp_path / "cache").glob("*.deb"))


def test_updater_is_off_when_running_from_source(tmp_path):
    assert not Updater(None, install=str(tmp_path / "none"), source="http://pc:47900").enabled
    _, pub = keypair()
    assert not Updater(None, install=str(installed(tmp_path, pub)), source="").enabled


def test_root_script_rechecks_everything(tmp_path):
    """The sudo-run script, in its check-only mode, as a normal user against a test install."""
    key, pub = keypair()
    inst = installed(tmp_path, pub)
    (inst / "lib").symlink_to(ROOT / "core")  # so it can import alfredo.release
    work = tmp_path / "work"
    work.mkdir()
    pkg = work / "p"
    (pkg / "DEBIAN").mkdir(parents=True)
    version = "2026.12.23.0900"
    (pkg / "DEBIAN" / "control").write_text(f"Package: alfred\nVersion: {version}\nArchitecture: amd64\nMaintainer: t <t@example.com>\nDescription: t\n")
    deb = work / f"alfred_{version}_amd64.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(pkg), str(deb)], check=True, capture_output=True)
    manifest = json.dumps({"package": "alfred", "version": version, "file": deb.name,
                           "sha256": hashlib.sha256(deb.read_bytes()).hexdigest(), "size": deb.stat().st_size}).encode()
    (work / "m.json").write_bytes(manifest)
    (work / "m.sig").write_text(base64.b64encode(key.sign(manifest)).decode())
    script = ROOT / "packaging" / "alfred-apply-update"
    env = {**os.environ, "ALFRED_TEST_INSTALL": str(inst)}

    def run(*extra):
        return subprocess.run([sys.executable, str(script), str(deb), str(work / "m.json"), str(work / "m.sig"), *extra],
                              env=env, capture_output=True, text=True)
    ok = run("--check")
    assert ok.returncode == 0 and f"ok: {version}" in ok.stdout, ok.stderr
    assert "must run as root" in run().stderr
    (inst / "VERSION").write_text(version)
    assert "isn't newer" in run("--check").stderr
    (inst / "VERSION").write_text("2026.12.22.1000")
    deb.write_bytes(deb.read_bytes() + b"!")
    assert "doesn't match" in run("--check").stderr


def test_routes(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from alfredo import server
    key, _ = keypair()
    monkeypatch.setattr(server, "releases", Releases(tmp_path))
    c = TestClient(server.app)
    assert c.get("/api/release/latest").status_code == 404
    (tmp_path / "release").mkdir()
    name, manifest, sig = make_release(tmp_path / "release", key)
    got = c.get("/api/release/latest").json()
    assert got["manifest"].encode() == manifest and got["sig"] == sig
    assert c.get(f"/api/release/file/{name}").content == b"deb-bytes"
    assert c.get("/api/release/file/latest.json").status_code == 404
    assert c.get("/api/update").status_code == 401  # status needs a paired device


def test_hub_needs_the_persons_key(tmp_path, monkeypatch):
    key, pub = keypair()
    pubdir = tmp_path / "pub"
    pubdir.mkdir()
    name, manifest, sig = make_release(pubdir, key)
    seen = []
    fake_source(monkeypatch, {"/api/release/latest?platform=linux": json.dumps({"manifest": manifest.decode(), "sig": sig}).encode()}, seen)
    up = Updater(None, install=str(installed(tmp_path, pub)), source="https://alfred.example", key_file=tmp_path / "update.json")
    assert up.status()["needs_key"] and not up.status()["has_key"]
    assert up.check() is None and "update key" in up.error and not seen  # doesn't even ask without a key
    with pytest.raises(ValueError):
        up.set_key("not a key")
    up.set_key("ak_" + "x" * 32)
    assert oct((tmp_path / "update.json").stat().st_mode & 0o777) == "0o600"
    assert up.check()["version"] == "2026.12.23.0900"
    assert seen[-1].get_header("Authorization") == "Bearer ak_" + "x" * 32


def test_asking_to_check_again_waits_a_couple_of_minutes(tmp_path, monkeypatch):
    key, pub = keypair()
    pubdir = tmp_path / "pub"
    pubdir.mkdir()
    _, manifest, sig = make_release(pubdir, key)
    calls = []
    up = Updater(None, install=str(installed(tmp_path, pub)), source="http://pc:47900", cache=tmp_path / "cache")
    monkeypatch.setattr(up, "check", lambda: calls.append(1) or up.found)
    up.check_soon()
    assert calls == [1]
    up.checked = int(release.time.time())  # it just checked: opening the menu again asks nothing
    up.check_soon()
    assert calls == [1]
    up.checked -= release.CHECK_AGAIN + 1
    up.check_soon()
    assert calls == [1, 1]
