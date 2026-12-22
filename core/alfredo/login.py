"""Adding a Claude account from inside Alfred.

Runs `claude auth login` in a pseudo-terminal on this computer with a fresh config folder
(CLAUDE_CONFIG_DIR, see accounts.new_dir), hands the screens only its sign-in link, and types the code
the person pastes back. Claude Code stores the sign-in itself (macOS keychain or .credentials.json);
Alfred notes which keychain item appeared so usage.py can read it. Nothing secret goes to a screen.

One sign-in at a time; it gives up after TIMEOUT seconds.
"""
from __future__ import annotations

import asyncio
try:  # the Claude sign-in drives `claude` in a terminal; Windows has no pty (there: API key or Alfred's brain)
    import fcntl
    import pty
    import termios
except ImportError:  # pragma: no cover - Windows
    fcntl = pty = termios = None
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time

from pathlib import Path

from .accounts import Accounts
from .usage import keychain_services

TIMEOUT = 600
URL_RE = re.compile(r"https://(?:[a-z0-9-]+\.)*claude\.(?:ai|com)/[^\s\x1b\x07?]*oauth/authorize\?[^\s\x1b\x07]+(?=\s)")  # only once it's printed in full
TOKEN_RE = re.compile(r"sk-ant-oat[0-9]{2}-[A-Za-z0-9_\-]{20,}(?=\s)")
ERROR_RE = re.compile(r"(?:OAuth error|Couldn't log in):?\s*([^\r\n]*)", re.I)
CODE_RE = re.compile(r"^[A-Za-z0-9_\-#.~]{10,600}$")
ANSI = re.compile(r"\x1b\[(\d*)C|\x1b\[[0-9;?<>=]*[A-Za-z~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-B]|\x1b[=>78]")


def newest_claude() -> str:
    """The newest `claude` on PATH. An old copy can linger (e.g. ~/.local/bin) whose sign-in Claude no longer accepts."""
    seen, best = set(), (None, ())
    for d in os.environ.get("PATH", "").split(os.pathsep) + ["/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/.local/bin")]:
        p = os.path.realpath(os.path.join(d, "claude"))
        if p in seen or not os.access(p, os.X_OK):
            continue
        seen.add(p)
        try:
            out = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if m := re.search(r"(\d+)\.(\d+)\.(\d+)", out):
            v = tuple(map(int, m.groups()))
            if v > best[1]:
                best = (p, v)
    return best[0] or shutil.which("claude") or "claude"


def redact(text: str) -> str:
    text = TOKEN_RE.sub("sk-ant-oat…", text)
    text = re.sub(r"(authorize\?)\S+", r"\1…", text)
    return re.sub(r"[A-Za-z0-9_\-]{24,}(#[A-Za-z0-9_\-]+)?", "…", text)


def clean(raw: str) -> str:
    """Terminal output as plain text: cursor-forward moves become spaces, other codes go."""
    return ANSI.sub(lambda m: " " * int(m.group(1) or 1) if m.group(1) is not None else "", raw)


class Login:
    def __init__(self, accounts: Accounts, claude: str | None = None):
        self.accounts = accounts
        self._claude = claude
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self.pid: int | None = None
        self.fd: int | None = None
        self.name = ""
        self.url = ""
        self.state = "idle"  # idle | waiting (for code) | checking | done | failed
        self.error = ""
        self.started = 0.0
        self._out = ""
        self.folder: Path | None = None
        self._before: set[str] = set()

    @property
    def claude(self) -> str:
        if not self._claude:
            self._claude = newest_claude()
        return self._claude

    # ---- the pseudo-terminal ----
    def _spawn(self) -> None:
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        env["BROWSER"] = "/usr/bin/true"  # never pop a browser on the computer; the link goes to the screens
        env["TERM"] = "xterm-256color"
        env["CLAUDE_CONFIG_DIR"] = str(self.folder)
        _ = self.claude  # find it before forking
        pid, fd = pty.fork()
        claude = self.claude
        if pid == 0:  # child
            try:
                # Wide enough that the link and the token are never wrapped, set before claude starts.
                fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 1000, 0, 0))
                os.execvpe(claude, [claude, "auth", "login", "--claudeai"], env)
            finally:
                os._exit(127)
        # Wide enough that the link and the token are never wrapped.
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 1000, 0, 0))
        self.pid, self.fd = pid, fd
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        fd = self.fd
        while True:
            try:
                data = os.read(fd, 65536)
            except OSError:
                break
            if not data:
                break
            with self._lock:
                self._out = (self._out + clean(data.decode(errors="replace")))[-200_000:]
                self._scan()
        # claude has exited: a sign-in that went through exits 0.
        status = None
        try:
            status = os.waitpid(self.pid, 0)[1] if self.pid else None
        except ChildProcessError:
            pass
        with self._lock:
            if self.fd == fd:
                try:
                    os.close(fd)
                except OSError:
                    pass
                self.fd = None
            if self.state == "checking" and status is not None and os.waitstatus_to_exitcode(status) == 0:
                self.pid = None
                self._finish()
            elif self.state in ("waiting", "checking"):
                self._log("ended")
                self.state, self.error = "failed", self._why_failed()
                self._discard()

    def _finish(self) -> None:
        """Signed in: find where Claude Code put it, who it is, and save the account."""
        new = sorted(s for s in keychain_services() - self._before if s.startswith("Claude Code") and "credentials" in s)
        keychain = new[0] if len(new) == 1 else None
        if not keychain and not (self.folder / ".credentials.json").exists() and sys.platform == "darwin" and new:
            keychain = new[0]
        email = plan = ""
        try:
            env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY")}
            env["CLAUDE_CONFIG_DIR"] = str(self.folder)
            st = json.loads(subprocess.run([self.claude, "auth", "status", "--json"], capture_output=True, text=True,
                                           timeout=30, env=env).stdout or "{}")
            if not st.get("loggedIn", True):
                raise ValueError("not signed in")
            email, plan = st.get("email", ""), st.get("subscriptionType") or st.get("planTier") or ""
        except ValueError:
            self.state, self.error = "failed", "Claude finished, but the account isn't signed in. Start again."
            self._discard()
            return
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            self.accounts.add_login(self.name, self.folder, keychain, email, plan)
            self.state, self.folder = "done", None
        except ValueError as e:
            self.state, self.error = "failed", str(e)
            self._discard()

    def _discard(self) -> None:
        if self.folder:
            self.accounts.drop_dir(self.folder)
            self.folder = None

    def _scan(self) -> None:
        if not self.url and (m := URL_RE.search(self._out)):
            self.url = m.group(0)
        if self.state == "checking" and (m := ERROR_RE.search(self._out)):
            why = m.group(1).strip().rstrip(".")
            self._log("rejected")
            self.state = "failed"
            self.error = f"Claude didn't accept that code ({why}). Start again with a fresh sign-in link." if why else \
                "Claude didn't accept that code. Start again with a fresh sign-in link."
            self._kill()
            self._discard()
            return

    def _log(self, what: str) -> None:
        """What claude showed, for the core's log; codes, links and tokens hidden."""
        print(f"[alfred login] {what} via {self.claude}: {redact(self._out[-1500:])!r}", file=sys.stderr, flush=True)

    def _why_failed(self) -> str:
        if m := ERROR_RE.search(self._out):
            return f"Claude didn't accept that code ({m.group(1).strip().rstrip('.')}). Start again with a fresh sign-in link."
        tail = self._out[-600:].lower()
        if "invalid" in tail or "expired" in tail or "error" in tail:
            return "Claude didn't accept that code. Start again and paste the newest code."
        return "The sign-in stopped before it finished. Start again."

    def _kill(self) -> None:
        if self.pid:
            pid = self.pid
            for sig in (signal.SIGTERM, signal.SIGKILL):  # the whole group: claude may start helpers
                try:
                    os.killpg(pid, sig)
                except OSError:
                    pass
                for _ in range(10):
                    try:
                        if os.waitpid(pid, os.WNOHANG)[0]:
                            break
                    except ChildProcessError:
                        break
                    time.sleep(0.05)
                else:
                    continue
                break
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.pid, self.fd = None, None

    # ---- what the API calls ----
    def status(self) -> dict:
        with self._lock:
            if self.state in ("waiting", "checking") and time.time() - self.started > TIMEOUT:
                self._kill()
                self._discard()
                self.state, self.error = "failed", "The sign-in took too long. Start again."
            return {"state": self.state, "name": self.name, "url": self.url if self.state == "waiting" else "",
                    "error": self.error}

    async def start(self, name: str) -> dict:
        name = self.accounts.check_name(name)
        if pty is None:
            return {"state": "failed", "name": name, "url": "",
                    "error": "Signing in with a Claude account isn't on Windows yet. Use an Anthropic API key (Your own API key) or Alfred's brain."}
        self.cancel()
        before = await asyncio.to_thread(keychain_services)
        with self._lock:
            self._reset()
            self.name, self.state, self.started = name, "waiting", time.time()
            self._before = before
            self.folder = self.accounts.new_dir(name)
        try:
            await asyncio.to_thread(self._spawn)
        except OSError as e:
            with self._lock:
                self.state, self.error = "failed", f"Couldn't run claude: {e}"
            return self.status()
        for _ in range(60):  # the link shows within a few seconds
            if self.url or self.state != "waiting":
                break
            await asyncio.sleep(0.5)
        if not self.url and self.state == "waiting":
            self.cancel()
            with self._lock:
                self.state, self.error = "failed", "Claude didn't show a sign-in link. Is Claude Code installed on this computer?"
        return self.status()

    async def submit(self, code: str) -> dict:
        code = code.strip()
        if not CODE_RE.match(code):
            raise ValueError("That doesn't look like the code from the sign-in page.")
        with self._lock:
            if self.state != "waiting" or self.fd is None:
                raise RuntimeError("There's no sign-in waiting for a code. Start again.")
            self.state = "checking"
            self._out = ""  # from here on, only what claude says about the code
            os.write(self.fd, code.encode())
        # A long code arrives as a paste, and an Enter in the same burst is swallowed with it.
        # Press Enter on its own after a pause, and again if claude hasn't started finishing.
        for i in range(120):
            if i in (2, 8, 16):
                with self._lock:
                    if self.state == "checking" and self.fd is not None and "Finishing" not in self._out:
                        try:
                            os.write(self.fd, b"\r")
                        except OSError:  # claude already finished and closed the terminal
                            pass
            if self.status()["state"] != "checking":
                break
            await asyncio.sleep(0.5)
        if self.status()["state"] == "checking":
            with self._lock:
                self._log("no answer")
            self.cancel()
            with self._lock:
                self.state, self.error = "failed", "Claude didn't finish the sign-in in time. Start again."
        return self.status()

    def cancel(self) -> None:
        with self._lock:
            self._kill()
            if self.state in ("waiting", "checking"):
                self.state, self.error = "idle", ""
                self._discard()
