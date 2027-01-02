"""Alfred uses this computer: sees the screen and works the mouse and keyboard, for as long as one turn needs it.

The work on the desktop is done by a helper of its own (`linux/alfred-hands` on Linux, compiled `macos/AlfredHands.swift`
on macOS), which goes through the desktop's permission system. This side keeps the rules:
- only the person's own conversation can start it, never a daily rule, an automation or a teammate's task;
- the person comes first: a real mouse move or key press pauses it. Once they've let go, or said
  something, it looks again and goes on, however often that happens; how soon depends on what they did (`_let_go`);
- what only they can do (a password, a code, a captcha) it waits for (`wait_for_person`), then goes on by itself;
- it ends with the turn, with Stop, or when the desktop's own sharing sign is clicked;
- while it's on, this computer's own screens can't loosen Alfred's access, and can't answer an approval while his
  hands are moving, so he can't press his own Allow button.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

HELPER = Path(__file__).resolve().parents[2] / "linux" / "alfred-hands"
MAC_SRC = Path(__file__).resolve().parents[2] / "macos" / "AlfredHands.swift"
MAC_HELPERS = (
    Path.home() / "Applications" / "Alfred.app" / "Contents" / "MacOS" / "alfred-hands",
    Path("/Applications/Alfred.app/Contents/MacOS/alfred-hands"),
    Path(__file__).resolve().parents[2] / "macos" / "alfred-hands",
)
WIN_HELPERS = (
    Path(__file__).resolve().parents[2] / "windows" / "alfred-hands.py",
    Path(sys.executable).resolve().parents[1] / "windows" / "alfred-hands.py",
    Path(sys.executable).resolve().parents[1] / "alfred-hands.py",
)
PATIENCE = 2.0        # the person let go of the mouse and keyboard this long ago: he goes on
BUMP = 0.7            # the same after a mere touch (all of it within a second)
PICKED = 1.1          # and after something that made the screen a different one (a profile chosen, a page opened)
HOLD = 3600.0         # the longest he waits for the person to let go
WAIT = 540.0          # the longest single wait for the person
DONE = 1.5            # they've done something and the screen is a different one: this quiet is enough
UNSURE = 8.0          # they've done something but the screen is much the same: they may still be reading
CHANGED = 0.12        # how much of the screen must differ to call it a different one (a notification is less)
TALKING = 60.0        # and while they're holding the talk button
TICK = 0.15           # between two looks at whether they are done
MAX_STEPS = 80        # looks and moves in one go
MAX_ACTIONS = 25      # in one step
ACTIONS = ("click", "double_click", "right_click", "middle_click", "move", "drag", "scroll", "type", "key", "wait")


class HandsError(Exception):
    pass


APP_ID = "alfredo"  # alfredo.desktop; the portal remembers "allow" per app ID (and Registry.Register says the same)


def as_app(cmd: list[str]) -> list[str]:
    """The Linux helper, run in a systemd scope named like the one GNOME makes for alfredo.desktop.

    Portals older than 1.19 (Ubuntu 24.04 has 1.18) have no Registry.Register: they know a program's app ID only
    from its systemd unit, app[-<launcher>]-<ID>-<random>.scope. The helper is a child of alfredo.service, which
    doesn't fit, so its ID was "" and a remembered "allow" never matched: the person was asked every time.
    Without a user systemd it runs as before."""
    run = shutil.which("systemd-run")
    bus = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "systemd" / "private"
    if not run or not bus.exists():
        return cmd
    unit = f"app-alfred-{APP_ID}-{os.urandom(6).hex()}.scope"
    return [run, "--user", "--scope", "--quiet", "--collect", f"--unit={unit}", "--", *cmd]


TOOLS = "/opt/alfred/libexec/alfred-tools" if str(HELPER).startswith("/opt/alfred") else str(HELPER.with_name("tools.sh"))
MISSING = "A part for seeing the screen isn't on this computer yet ({what}). Alfred fetches these himself after installing; to do it now, run: sudo " + TOOLS


TOOK = "The person took the computer back, so you've stopped using it. Don't start again by yourself: say in a sentence how far you got."
LET_GO = "They've let go again: look at what they changed, keep it, and go on from there."


def _let_go(seen: dict, gone: float) -> bool:
    """Has the person finished with the mouse and keyboard, `gone` seconds after taking them?"""
    idle = gone if seen.get("idle") is None else seen["idle"]
    if seen.get("changed", 0) >= CHANGED:
        return idle >= PICKED
    if seen.get("idle") is None:
        return idle >= PATIENCE
    return idle >= (BUMP if gone - idle < 1 else PATIENCE)


async def _silent(_ev: dict) -> None:
    pass


def describe(actions: Any) -> str:
    """The step in a few words, for the activity list and approvals."""
    out = []
    for a in actions if isinstance(actions, list) else []:
        if not isinstance(a, dict):
            continue
        do, t = str(a.get("do") or ""), " ".join(str(a.get("text") or "").split())
        out.append(f"type \"{t[:60]}{'…' if len(t) > 60 else ''}\"" if do == "type" else f"press {t[:30]}" if do == "key" else do.replace("_", " "))
    return ", ".join(out)[:400] or "look"


def _mac_helper_candidates(home: Path | None = None) -> list[Path]:
    out = list(MAC_HELPERS)
    if home is not None:
        out.append(home / "alfred-hands")
    return out


def default_helper(home: Path | None = None) -> tuple[Path, str]:
    if sys.platform == "darwin":
        for p in _mac_helper_candidates(home):
            if p.is_file() and os.access(p, os.X_OK):
                return p, ""
        return MAC_HELPERS[0], ""
    if sys.platform.startswith("win"):
        for p in WIN_HELPERS:
            if p.is_file():
                return p, sys.executable
        return WIN_HELPERS[0], sys.executable
    return HELPER, "/usr/bin/python3"


class Hands:
    def __init__(self, home: Path, broadcast: Callable[[dict], Awaitable[None]], helper: Path | None = None, python: str | None = None):
        self.file, self.broadcast = home / "hands.json", broadcast
        if helper is None:
            self.helper, default_py = default_helper(home)
            self._custom_helper = False
            self.python = default_py if python is None else python
        else:
            self.helper = helper
            self._custom_helper = True
            default_py = "/usr/bin/python3" if sys.platform.startswith("linux") else (sys.executable if sys.platform.startswith("win") else "")
            self.python = default_py if python is None else python
        self.proc: asyncio.subprocess.Process | None = None
        self.goal, self.steps, self.screens = "", 0, 1
        self.state = "off"      # off, starting, on, paused
        self.acting = False     # the mouse and keyboard are being moved right now
        self.ended = ""         # why it stopped by itself
        self.relock = False     # lock the computer automatically when this session ends
        self.on_relock: Callable[[], Awaitable[None]] | None = None
        self._frames: dict[int, dict] = {}  # screen -> {image, width, height, at} for live phone preview
        self.said: list[str] = []
        self._word = asyncio.Event()
        self._talk = 0.0        # the person has been holding the talk button since
        self._taken = False
        self.need = ""          # what he's waiting for the person to do
        self._waits: dict[int, asyncio.Future] = {}
        self._n = 0
        self._lock = asyncio.Lock()
        self._reader: asyncio.Task | None = None

    # ---- what the screens and the gate ask ----
    @property
    def live(self) -> bool:
        return self.state != "off"

    def _resolve_mac_helper(self) -> Path | None:
        if self._custom_helper:
            return self.helper if self.helper.is_file() else None
        for p in [self.helper, *_mac_helper_candidates(self.file.parent)]:
            if p.is_file() and os.access(p, os.X_OK):
                self.helper = p
                self.python = ""
                return p
        return None

    def _resolve_win_helper(self) -> Path | None:
        if self._custom_helper:
            return self.helper if self.helper.is_file() else None
        for p in [self.helper, *WIN_HELPERS]:
            if p.is_file():
                self.helper = p
                self.python = self.python or sys.executable
                return p
        return None

    def missing(self) -> str:
        """Why it can't be used on this computer; "" when it can."""
        if sys.platform == "darwin":
            if self._resolve_mac_helper():
                return ""
            if not self._custom_helper and MAC_SRC.is_file() and shutil.which("swiftc"):
                return ""
            return "The part that works the mouse and keyboard isn't built yet. Run: bash macos/install.sh"
        if sys.platform.startswith("win"):
            if self._resolve_win_helper():
                return ""
            return "The part that works the mouse and keyboard isn't installed."
        if sys.platform.startswith("linux"):
            if not self.helper.is_file():
                return "The part that works the mouse and keyboard isn't installed."
            if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
                return "Nobody is logged in to a desktop on this computer."
            return ""
        return "Using the mouse and keyboard works on Linux, macOS, and Windows."

    def public(self) -> dict:
        return {"type": "hands", "state": self.state, "goal": self.goal, "steps": self.steps, "need": self.need, "relock": self.relock, "screens": self.screens}

    def _remember_frame(self, got: dict, screen: int = 1) -> None:
        if isinstance(got, dict) and got.get("image"):
            self._frames[screen] = {
                "image": got["image"], "width": int(got.get("width") or 1280),
                "height": int(got.get("height") or 800), "screen": screen, "at": time.time(),
            }
            for idx, more in enumerate(got.get("more") or [], 2):
                if isinstance(more, dict) and more.get("image"):
                    self._frames[idx] = {
                        "image": more["image"], "width": int(more.get("width") or 1280),
                        "height": int(more.get("height") or 800), "screen": idx, "at": time.time(),
                    }

    async def latest_frame(self, screen: int = 1, max_age: float = 0.45) -> dict:
        """Fast live preview frame for phone/screen viewers: serves fresh cache while acting, else grabs a quick look."""
        scr = max(1, min(int(screen or 1), max(1, self.screens)))
        cached = self._frames.get(scr)
        if cached and (self.acting or time.time() - cached["at"] < max_age):
            return {**cached, "state": self.state, "screens": self.screens}
        if self.live and self.proc and not self._lock.locked():
            try:
                got = await self._ask("look", timeout=8, screen=scr)
                self._remember_frame(got, scr)
                return {**self._frames[scr], "state": self.state, "screens": self.screens}
            except HandsError:
                if cached:
                    return {**cached, "state": self.state, "screens": self.screens}
                raise
        if cached:
            return {**cached, "state": self.state, "screens": self.screens}
        # Not live: allow one-shot peek for live preview
        got = await self.peek()
        self._remember_frame(got, 1)
        return {**self._frames[1], "state": self.state, "screens": int(got.get("screens") or 1)}

    def point_steer(self, rx: float, ry: float, screen: int = 1, note: str = "") -> dict:
        """Convert a normalized (0..1) tap on the phone's live preview into exact screen coordinates and steer Alfred."""
        scr = max(1, min(int(screen or 1), max(1, self.screens)))
        f = self._frames.get(scr) or {"width": 1280, "height": 800}
        rx = max(0.0, min(1.0, float(rx)))
        ry = max(0.0, min(1.0, float(ry)))
        px = int(round(rx * (f["width"] - 1)))
        py = int(round(ry * (f["height"] - 1)))
        extra = " ".join(str(note or "").split())[:200]
        msg = f"Pointed at ({px}, {py}) on screen {scr}" + (f": {extra}" if extra else " — click or focus right there.")
        if self.live:
            self.steer(msg)
        return {"x": px, "y": py, "screen": scr, "width": f["width"], "height": f["height"], "message": msg}

    async def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            await self.broadcast(self.public())

    # ---- the person ----
    def steer(self, text: str) -> None:
        """Something the person said while he's at it: he hears it with the next picture."""
        self.said.append(text)
        self._talk = 0.0
        self._word.set()

    def talking(self, on: bool) -> None:
        self._talk = time.monotonic() if on else 0.0

    def _heard(self) -> str:
        said, self.said = self.said, []
        self._word.clear()
        return "\n".join(f"The person just said: {t}" for t in said)

    async def _until(self, limit: float, ready: Callable[[dict, float], bool], screen: int = 1) -> bool:
        """Wait, hands still, until the person has spoken or `ready(what the helper sees, seconds so far)`."""
        t0, mark = time.monotonic(), True
        while self.live and self.proc:
            now = time.monotonic()
            if self.said:
                return True
            talking = self._talk and now - self._talk < TALKING
            if now - t0 >= limit and not talking:
                return False
            try:
                seen = await self._ask("quiet", screen=screen, mark=mark)
            except HandsError:
                return False
            mark = False
            if not talking and ready(seen, time.monotonic() - t0):
                return True
            try:
                await asyncio.wait_for(self._word.wait(), TICK)
            except asyncio.TimeoutError:
                pass
        return False

    async def _pause(self) -> str | None:
        """The person took the mouse or keyboard. Their words ("" for none) once they've let go; None when it's over."""
        await self._set("paused")
        ok = await self._until(HOLD, _let_go)
        if not ok or not self.live or not self.proc:
            return None
        said = self._heard()
        await self.resume()
        return said

    async def wait_for_person(self, need: str, screen: int = 1) -> tuple[dict | None, str]:
        """Something only the person can do. Comes back by itself when it looks done: (the picture, what to tell the brain)."""
        async with self._lock:
            if not self.live:
                raise HandsError(self.ended or "You aren't using the computer now. Start with use_computer.")
            self.steps += 1
            if self.steps > MAX_STEPS:
                await self._end()
                return None, f"That's {MAX_STEPS} steps, the most in one go, so you've stopped. Say how far you got."
            self.need = need
            await self._set("waiting")
            still = 0.0

            def ready(s: dict, gone: float) -> bool:
                nonlocal still
                idle, new = s.get("idle"), s.get("changed", 0) >= CHANGED
                if idle is None:  # not GNOME: only the screen tells
                    still = still or (gone if new else 0.0)
                    return bool(still) and gone - still >= DONE
                touched = idle < gone - 0.5
                return (new and idle >= DONE and (touched or gone >= DONE)) or (touched and idle >= UNSURE)
            try:
                ok = await self._until(WAIT, ready, screen)
            finally:
                self.need = ""
            if not self.live or not self.proc:
                return None, self.ended or "The person ended it. Say in a sentence how far you got."
            said = self._heard()
            await self.resume()
            got = await self._ask("look", screen=screen)
            if ok:
                return got, (said + "\n" if said else "") + "The person did something. If what you were waiting for is done, go straight on; if not, wait again."
            return got, "Nothing has happened yet. Wait once more; if it's still the same after that, stop and say what's needed."

    async def resume(self) -> None:
        """After the person answered something with the mouse: that wasn't taking over."""
        if self.live and self.proc:
            await self._ask("resume")
            self._taken = False
            await self._set("on")

    # ---- the helper ----
    async def _read(self, proc: asyncio.subprocess.Process) -> None:
        while line := await proc.stdout.readline():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("event") == "taken":
                self._taken = True
                if self.state == "on":
                    await self._set("paused")
            elif d.get("event") == "token":
                if d.get("token"):  # each token may work only once; every answer brings the next one
                    self._keep(d["token"])
            elif d.get("event") == "missing":
                self.ended = MISSING.format(what=str(d.get("what"))[:200])
            elif d.get("event") == "closed":
                self.ended = self.ended or "The person stopped the screen sharing."
                break
            elif (f := self._waits.pop(d.get("id"), None)) and not f.done():
                f.set_result(d)
        for f in self._waits.values():
            if not f.done():
                f.set_exception(HandsError(self.ended or "The part that works the mouse and keyboard stopped."))
        self._waits.clear()
        if self.proc is proc:
            asyncio.create_task(self.stop())

    async def _ask(self, cmd: str, timeout: float = 45, **args) -> dict:
        proc = self.proc
        if not proc or proc.returncode is not None:
            raise HandsError(self.ended or "Alfred isn't using the computer any more.")
        self._n += 1
        n, fut = self._n, asyncio.get_running_loop().create_future()
        self._waits[n] = fut
        try:
            proc.stdin.write((json.dumps({"id": n, "cmd": cmd, **args}) + "\n").encode())
            await proc.stdin.drain()
            d = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise HandsError("The desktop didn't answer.")
        except (BrokenPipeError, ConnectionResetError):
            raise HandsError(self.ended or "The part that works the mouse and keyboard stopped.")
        finally:
            self._waits.pop(n, None)
        if not d.get("ok"):
            raise HandsError(str(d.get("error") or "That didn't work."))
        return d

    def _token(self) -> str:
        try:
            return str(json.loads(self.file.read_text()).get("token") or "")
        except (OSError, ValueError, AttributeError):
            return ""

    def _keep(self, token: str) -> None:
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"token": token}, f)
        tmp.replace(self.file)

    async def _ensure_mac_binary(self) -> None:
        if sys.platform != "darwin" or self._custom_helper:
            return
        if self._resolve_mac_helper():
            return
        if not MAC_SRC.is_file() or not shutil.which("swiftc"):
            raise HandsError("The part that works the mouse and keyboard isn't built yet. Run: bash macos/install.sh")
        out = self.file.parent / "alfred-hands"
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        p = await asyncio.create_subprocess_exec(
            "swiftc", "-O", "-o", str(tmp), str(MAC_SRC),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        _, err = await p.communicate()
        if p.returncode != 0 or not tmp.is_file():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            detail = (err or b"").decode("utf-8", "replace").strip()[:200]
            raise HandsError(f"Couldn't build the macOS mouse and keyboard helper ({detail or 'swiftc failed'}). Run: bash macos/install.sh")
        tmp.chmod(0o755)
        tmp.replace(out)
        self.helper = out
        self.python = ""

    async def start(self, goal: str, view: bool = False) -> dict:
        if why := self.missing():
            raise HandsError(why)
        async with self._lock:
            if self.live:
                self.goal = goal
                return await self._ask("look")
            await self._ensure_mac_binary()
            self.goal, self.steps, self.ended, self._taken = goal, 0, "", False
            self.need = ""
            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
            cmd = [self.python, str(self.helper)] if self.python else [str(self.helper)]
            if sys.platform.startswith("linux") and not self._custom_helper and env.get("ALFREDO_HANDS_BACKEND") != "mutter":
                cmd = as_app(cmd)
            self.proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env=env, limit=32 * 1024 * 1024)
            self._reader = asyncio.create_task(self._read(self.proc))
            await self._set("starting")
            try:
                got = await self._ask("start", timeout=200, token=self._token(), view=view)
            except HandsError:
                await self._end()
                raise
            self.screens, self._taken = int(got.get("screens") or 1), False
            self._remember_frame(got, 1)
            await self._set("on")
            return got

    async def peek(self) -> dict:
        """One picture of the screen, the mouse and keyboard untouched ("look at my screen")."""
        if why := self.missing():
            raise HandsError(why)
        if self.live:
            return await self._ask("look")
        one = Hands(self.file.parent, _silent, self.helper, self.python)
        try:
            return await one.start("", view=True)
        finally:
            await one.stop()

    async def act(self, actions: list, screen: int = 1) -> tuple[dict | None, str]:
        """One step: (the picture afterwards or None when it's over, what to tell the brain)."""
        async with self._lock:
            if not self.live:
                raise HandsError(self.ended or "You aren't using the computer now. Start with use_computer.")
            said = self._heard()
            if said:  # don't carry out what was planned before they spoke
                got = await self._ask("look", screen=screen)
                return got, f"Nothing was done yet. {said}\nTake it into account, then go on."
            if self._taken:
                said = await self._pause()
                if said is None:
                    await self._end()
                    return None, TOOK
                got = await self._ask("look", screen=screen)
                self._remember_frame(got, screen)
                return got, f"The person used the computer for a moment; nothing of this step was done. {said or LET_GO}"
            self.steps += 1
            if self.steps > MAX_STEPS:
                await self._end()
                return None, f"That's {MAX_STEPS} steps, the most in one go, so you've stopped. Say how far you got."
            self.acting = True
            try:
                got = await self._ask("act", timeout=120, actions=actions[:MAX_ACTIONS], screen=screen)
                self._remember_frame(got, screen)
            finally:
                self.acting = False
            await self.broadcast(self.public())
            n = len(actions)
            if got.get("error") == "taken":
                self._taken = True
                said = await self._pause()
                if said is None:
                    await self._end()
                    return None, f"After {got['done']} of {n} actions: {TOOK}"
                fresh = await self._ask("look", screen=screen)
                self._remember_frame(fresh, screen)
                return fresh, f"The person used the computer after {got['done']} of {n} actions. {said or LET_GO}"
            note = f"Did {got['done']} of {n}." + (f" Then: {got['error']}" if got.get("error") else "")
            return got, note + (f"\n{h}" if (h := self._heard()) else "")

    async def _end(self) -> None:
        proc, self.proc = self.proc, None
        self.acting = False
        if proc:
            try:
                proc.stdin.close()  # the helper closes the session and leaves
                await asyncio.wait_for(proc.wait(), 4)
            except (asyncio.TimeoutError, OSError):
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        await self._set("off")

    async def stop(self, why: str = "") -> None:
        self.ended = self.ended or why
        should_relock = self.relock
        self.relock = False
        if self.live or self.proc:
            self._word.set()
            await self._end()
        if should_relock and self.on_relock:
            try:
                await self.on_relock()
            except Exception:
                pass

    def leftover(self) -> list[str]:
        """Said too late for him to hear while at it: these become ordinary messages."""
        said, self.said = self.said, []
        return said
