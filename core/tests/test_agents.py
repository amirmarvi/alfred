"""Alfreds handing tasks to each other: hand over, follow along, approve, finish, report back."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import agents as agents_mod  # noqa: E402
from alfredo import peers as peers_mod  # noqa: E402
from alfredo.agents import Agents  # noqa: E402
from alfredo.auth import Auth  # noqa: E402
from alfredo.peers import Peers  # noqa: E402
from alfredo.reminders import Reminders  # noqa: E402


class FakeButler:
    """Stands in for a task's Claude conversation: says what a real one would, on cue."""

    def __init__(self, task, emit):
        self.task, self.emit, self.pending, self.said = task, emit, {}, []

    async def start(self):
        pass

    async def stop(self):
        pass

    async def interrupt(self):
        pass

    async def say(self, text, cid):
        self.said.append(text)
        await self.emit({"type": "user", "text": text})
        await self.emit({"type": "progress", "phase": "running", "text": "Ran: ./gradlew assembleDebug"})
        await self.emit({"type": "tool", "id": "x1", "verb": "Ran", "summary": "./gradlew assembleDebug"})

    async def ask(self, aid, risk):
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        ev = {"type": "approval", "id": aid, "title": "Install", "detail": "adb install", "risk": risk}
        self.pending[aid] = (fut, ev)
        await self.emit(ev)
        return fut

    def answer(self, aid, allow, by=None):
        item = self.pending.get(aid)
        if item and not item[0].done():
            item[1]["by"] = by
            item[0].set_result(allow)
            return True
        return False

    async def finish(self, text):
        await self.emit({"type": "file", "id": "f" * 16, "name": "app-debug.apk", "size": 10})
        await self.emit({"type": "turn_end", "text": text})


class MainButler:
    def __init__(self):
        self.notes = []

    async def notice(self, text, rule):
        self.notes.append((text, rule))


class World:
    """Two cores; HTTP between them goes straight to the other one's handlers."""

    def __init__(self, tmp_path):
        self.cores, self.loop = {}, None
        self.mac = self.make(tmp_path, "mac", "http://mac:47900")
        self.linux = self.make(tmp_path, "linux", "http://linux:47900")

    def make(self, tmp_path, name, url):
        home = tmp_path / name
        home.mkdir()
        auth = Auth(home)

        async def ring(*_):
            pass
        rem = Reminders(home, ring)
        rem.me["name"] = name
        peers = Peers(home, rem, auth, 47900, lambda: [url])
        shown, workers = [], {}

        async def bc(ev):
            shown.append(ev)

        def make_butler(task, state_file, emit):
            workers[task["id"]] = FakeButler(task, emit)
            return workers[task["id"]]
        main = MainButler()
        ag = Agents(home, peers, bc, make_butler, main, lambda: {"name": name, "machine": "Linux PC", "busy": False, "projects": ["alfred"]})
        core = {"auth": auth, "rem": rem, "peers": peers, "agents": ag, "shown": shown, "workers": workers, "main": main}
        self.cores[url] = core
        return core

    def route(self, url, path, body=None, token=None, timeout=10):
        """Runs on a worker thread (asyncio.to_thread): hop back onto the test's loop."""
        core = self.cores[url.rstrip("/")]
        if path == "/api/peers/accept":
            return core["peers"].accept(body, "10.0.0.9")
        dev = core["auth"].check(token)
        assert dev and dev["kind"] == "computer"
        ag = core["agents"]

        async def go():
            if path == "/api/peer/info":
                return {"name": "x", "machine": "Linux PC", "busy": False, "projects": ["alfred"]}
            if path == "/api/peer/tasks":
                return await ag.receive(body, dev["peer"])
            if path.startswith("/api/peer/tasks/"):
                rest = path.split("/api/peer/tasks/")[1]
                tid, _, tail = rest.partition("/")
                tid = tid.split("?")[0]
                if not tail:
                    since = int(path.split("since=")[1]) if "since=" in path else 0
                    return ag.view(tid, since)
                if tail == "say":
                    await ag.message(tid, body["text"], "x")
                    return {"ok": True}
                if tail == "approve":
                    if ag.approval_risk(tid, body["id"]) == "high" and body["allow"]:
                        raise RuntimeError("403 High-risk steps need your phone")
                    ag.answer(body["id"], body["allow"], "via mac")
                    return {"ok": True}
            raise AssertionError(path)
        return asyncio.run_coroutine_threadsafe(go(), self.loop).result(5)

    def post(self, url, path, body, token=None):
        return self.route(url, path, body, token)

    def get(self, url, path, token, timeout=10):
        return self.route(url, path, None, token)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path)
    monkeypatch.setattr(peers_mod, "_post", w.post)
    monkeypatch.setattr(agents_mod, "_post", w.post)
    monkeypatch.setattr(agents_mod, "_get", w.get)
    return w


async def settle(n=30):
    for _ in range(n):
        await asyncio.sleep(0.02)


def test_hand_over_follow_approve_finish(world):
    mac, linux = world.mac, world.linux

    async def go():
        world.loop = asyncio.get_running_loop()
        code = linux["auth"].new_code("computer")
        await mac["peers"].link("linux", code)

        info = await mac["agents"].peers_info()
        assert info[0]["online"] and info[0]["projects"] == ["alfred"]

        t = await mac["agents"].send("linux", "Build the Android app and send me the APK", notify=True)
        await settle()
        tid = t["id"]
        lt = linux["agents"].get(tid)
        assert lt["state"] == "working" and lt["from"]["name"] == "mac"
        w = linux["workers"][tid]
        assert w.said[0].startswith("(A task from Alfred on mac")
        assert lt["log"][0]["ev"]["text"] == "Build the Android app and send me the APK"  # not the preamble

        # a normal step: approved from the Mac's screen, relayed
        fut = await w.ask("a1", "normal")
        mac["agents"]._follow(tid)
        await asyncio.sleep(2.3)
        assert mac["agents"].get(tid)["state"] == "waiting"
        await mac["agents"].relay_approval(tid, "a1", True, "Mac window")
        assert await fut is True

        # a high-risk one can't be approved through the other computer
        fut2 = await w.ask("a2", "high")
        with pytest.raises(RuntimeError):
            await mac["agents"].relay_approval(tid, "a2", True, "Mac window")
        assert not fut2.done()
        assert linux["agents"].answer("a2", False, "phone")

        await w.finish("Built app-debug.apk and sent it to your phone.")
        mac["agents"]._follow(tid)
        for _ in range(60):
            await asyncio.sleep(0.1)
            if mac["agents"].get(tid)["state"] == "done":
                break
        mt = mac["agents"].get(tid)
        assert mt["state"] == "done" and "app-debug.apk" in mt["result"]
        assert any(e["ev"]["type"] == "file" for e in mt["log"])
        assert mac["main"].notes and "app-debug.apk" in mac["main"].notes[0][0]
        assert mac["main"].notes[0][1]["kind"] == "task"

        # a follow-up brings it back to work
        await mac["agents"].message(tid, "Also bump the version name", "Mac window")
        await settle()
        assert w.said[-1] == "Also bump the version name"

    asyncio.run(go())


def test_unknown_computer_and_bad_tasks(world):
    async def go():
        world.loop = asyncio.get_running_loop()
        with pytest.raises(ValueError):
            await world.mac["agents"].send("toaster", "do it")
        with pytest.raises(PermissionError):
            await world.linux["agents"].receive({"id": "tabcdef0123", "prompt": "x", "from": {"id": "pc_liar"}}, "pc_other")
    asyncio.run(go())
