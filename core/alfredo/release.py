"""Installed Alfred (the .deb) and its updates.

Two sides, both in this file:
- The publishing computer (the developer's, running from source) keeps signed releases in
  ``~/.config/alfredo/release/`` (made by ``packaging/release.sh``) and serves them, without a key,
  at ``/api/release/latest`` and ``/api/release/file/<name>``. A release is a manifest (JSON: version,
  file, sha256, size) plus an Ed25519 signature over the manifest's exact bytes.
- An installed Alfred (``/opt/alfred``) checks that address every few hours. It trusts only manifests
  signed by the key whose public half came inside its own package (``/opt/alfred/release.pub``), and
  only versions newer than its own. Installing needs root: it runs ``libexec/alfred-apply-update``
  through ``sudo -n`` (allowed by the package's sudoers entry), which checks everything again as root
  on its own copy of the file before ``dpkg -i``.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


VERSION_RE = re.compile(r"^\d+(\.\d+){1,4}$")
CHECK_EVERY = int(os.environ.get("ALFREDO_UPDATE_SECONDS", str(3600)))
CHECK_AGAIN = 120  # a check someone asks for (opening the menu) waits at least this long after the last one
FIRST_CHECK = 60
TIMEOUT = 20
PLATFORM = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")  # which build the hub hands out
# The package this platform installs: the hub's file names (hub/hub.py PLATFORMS) for each.
FILE_NAME = re.compile({"windows": r"^alfred_\d+(\.\d+){1,4}_setup\.exe$", "macos": r"^alfred_\d+(\.\d+){1,4}_mac\.zip$"}
                       .get(PLATFORM, r"^alfred_\d+(\.\d+){1,4}_amd64\.deb$"))


def _tls() -> ssl.SSLContext:
    """The installed Alfred has its own Python, whose default certificate list may be empty: use certifi's."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def vkey(version: str) -> tuple[int, ...]:
    """Versions are dotted numbers (2026.12.22.1045); anything else sorts lowest."""
    return tuple(int(x) for x in version.split(".")) if VERSION_RE.match(version or "") else ()


def verify(manifest: bytes, sig_b64: str, pub_b64: str) -> dict:
    """The manifest as a dict if the signature is good and its fields are sane; ValueError otherwise."""
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64.strip())).verify(base64.b64decode(sig_b64.strip()), manifest)
    except (InvalidSignature, ValueError, TypeError) as e:
        raise ValueError("bad signature") from e
    m = json.loads(manifest)
    if (not isinstance(m, dict) or m.get("package") != "alfred" or not vkey(m.get("version", ""))
            or not FILE_NAME.match(m.get("file", "")) or not re.fullmatch(r"[0-9a-f]{64}", m.get("sha256", ""))
            or not isinstance(m.get("size"), int) or m["size"] <= 0):
        raise ValueError("bad manifest")
    return m


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Releases:
    """The publishing side: what this computer hands out to installed Alfreds."""

    def __init__(self, home: Path):
        self.dir = home / "release"

    def latest(self) -> tuple[bytes, str] | None:
        try:
            return (self.dir / "latest.json").read_bytes(), (self.dir / "latest.sig").read_text().strip()
        except OSError:
            return None

    def file(self, name: str) -> Path | None:
        """The package file, only if it's the one the current manifest names."""
        got = self.latest()
        if not got or not FILE_NAME.match(name):
            return None
        try:
            if json.loads(got[0]).get("file") != name:
                return None
        except ValueError:
            return None
        path = self.dir / name
        return path if path.is_file() else None


class Updater:
    """The installed side. Off unless this Alfred runs from the package and knows where to look."""

    def __init__(self, emit, install: str | None = None, source: str | None = None, cache: Path | None = None,
                 key_file: Path | None = None):
        self.emit = emit
        self.key_file = key_file  # {"key": "..."}: the person's update key from the hub (alfred.vayudev.ir)
        self.install = Path(install or os.environ.get("ALFREDO_INSTALL", "") or "/nonexistent")
        self.source = (source if source is not None else os.environ.get("ALFREDO_UPDATE_URL", "")).rstrip("/")
        self.cache = cache or Path.home() / ".cache" / "alfred" / "updates"
        self.found: dict | None = None  # the verified manifest of a newer version
        self.raw: tuple[bytes, str] | None = None
        self.state = "idle"  # idle | checking | downloading | installing | error
        self.error = ""
        self.checked = 0
        self.told: set[str] = set()

    @property
    def current(self) -> str:
        try:
            return (self.install / "VERSION").read_text().strip()
        except OSError:
            return "dev"

    @property
    def key(self) -> str:
        env = os.environ.get("ALFREDO_UPDATE_KEY", "")
        if env or not self.key_file:
            return env
        try:
            return str(json.loads(self.key_file.read_text()).get("key", ""))
        except (OSError, ValueError):
            return ""

    def set_key(self, key: str) -> None:
        key = key.strip()
        if not re.fullmatch(r"ak_[A-Za-z0-9_-]{20,64}", key):
            raise ValueError("That doesn't look like an update key. Copy it from the Alfred download page.")
        self.key_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"key": key}, f)

    @property
    def needs_key(self) -> bool:
        """Hubs (https) want the person's key; a computer on the office network doesn't."""
        return self.source.startswith("https://")

    @property
    def enabled(self) -> bool:
        return bool(self.source) and (self.install / "release.pub").is_file() and bool(vkey(self.current))

    def status(self) -> dict:
        return {"enabled": self.enabled, "current": self.current, "available": self.found and self.found["version"],
                "needs_key": self.needs_key, "has_key": bool(self.key),
                "state": self.state, "error": self.error, "checked": self.checked, "source": self.source}

    def _open(self, path: str):
        """GET from the update source, with the person's key when there is one. Content is signed either way."""
        req = urllib.request.Request(self.source + path, headers={"User-Agent": "Alfred-updater"})
        if self.key:
            req.add_header("Authorization", f"Bearer {self.key}")
        return urllib.request.urlopen(req, timeout=TIMEOUT, context=_tls())  # noqa: S310

    def _get(self, path: str) -> bytes:
        with self._open(path) as r:
            return r.read()

    def check_soon(self) -> dict | None:
        """A check someone asked for: skipped if the last one was moments ago. Blocking."""
        if time.time() - self.checked < CHECK_AGAIN:
            return self.found
        return self.check()

    def check(self) -> dict | None:
        """Ask the publishing computer; remember a newer, correctly signed version. Blocking."""
        if self.state in ("downloading", "installing"):
            return self.found
        self.state, self.error = "checking", ""
        try:
            if self.needs_key and not self.key:
                raise ValueError("no update key yet (menu: Set up updates)")
            data = json.loads(self._get(f"/api/release/latest?platform={PLATFORM}"))
            manifest = data["manifest"].encode()
            m = verify(manifest, data["sig"], (self.install / "release.pub").read_text())
            if vkey(m["version"]) > vkey(self.current):
                self.found, self.raw = m, (manifest, data["sig"])
            else:
                self.found = self.raw = None
            self.state = "idle"
        except Exception as e:  # offline, another network, nothing published, tampered: all just "no update"
            self.state, self.error = "idle", f"Couldn't check for updates: {e}"[:200]
        self.checked = int(time.time())
        return self.found

    def download(self) -> Path:
        """Fetch the package next to its manifest and signature, checked against both. Blocking."""
        m, (manifest, sig) = self.found, self.raw
        self.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        for old in self.cache.iterdir():
            old.unlink(missing_ok=True)
        path = self.cache / m["file"]
        tmp = path.with_suffix(".part")
        with self._open(f"/api/release/file/{m['file']}") as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        if tmp.stat().st_size != m["size"] or sha256_of(tmp) != m["sha256"]:
            tmp.unlink(missing_ok=True)
            raise ValueError("the downloaded file doesn't match the signed release")
        tmp.rename(path)
        (self.cache / "manifest.json").write_bytes(manifest)
        (self.cache / "manifest.sig").write_text(sig)
        return path

    def apply(self, path: Path) -> None:
        """Hand over to root, outside this service's own process group, so restarting Alfred can't cut it short."""
        if PLATFORM == "windows":  # the signed, checked installer, silently; it closes this Alfred and starts the new one
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen([str(path), "/S"], creationflags=flags, close_fds=True)  # noqa: S603
            return
        if PLATFORM == "macos":  # macos/apply-update: unpacks over this install and reruns install.sh, which restarts Alfred.
            # Its own session, so launchd stopping this Alfred's job doesn't stop the update with it.
            log = open(Path.home() / "Library" / "Logs" / "alfredo-update.log", "ab")
            subprocess.Popen(["/bin/bash", str(self.install / "macos" / "apply-update"), str(path), str(self.cache / "manifest.json")],  # noqa: S603
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, close_fds=True)
            return
        cmd = ["systemd-run", "--user", "--collect", "--quiet", f"--unit=alfred-update-{int(time.time())}",
               "sudo", "-n", str(self.install / "libexec" / "alfred-apply-update"),
               str(path), str(self.cache / "manifest.json"), str(self.cache / "manifest.sig")]
        subprocess.run(cmd, check=True, capture_output=True, timeout=30)

    async def install_now(self) -> None:
        if not self.found:
            raise ValueError("No update to install.")
        if self.state in ("downloading", "installing"):
            return
        try:
            self.state, self.error = "downloading", ""
            path = await asyncio.to_thread(self.download)
            self.state = "installing"
            await asyncio.to_thread(self.apply, path)
        except Exception as e:
            self.state, self.error = "error", f"Update failed: {e}"[:300]
            raise

    async def loop(self) -> None:
        if not self.enabled:
            return
        await asyncio.sleep(FIRST_CHECK)
        while True:
            m = await asyncio.to_thread(self.check)
            if m and m["version"] not in self.told:
                self.told.add(m["version"])
                await self.emit({"type": "alert", "level": "info", "kind": "update",
                                 "text": f"A new version of Alfred ({m['version']}) is ready. Open the menu and tap Update Alfred."})
            await asyncio.sleep(CHECK_EVERY)
