"""Teammates' Alfreds: meeting, talking, tasks, both routes, and what a teammate must never manage to do."""
import asyncio
import base64
import importlib
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core"))
from alfredo import crew as crew_mod  # noqa: E402
from alfredo.auth import Auth  # noqa: E402
from alfredo.crew import Crew, Http  # noqa: E402
from alfredo.crewbox import BadEnvelope, Identity  # noqa: E402
from alfredo.peers import Peers  # noqa: E402
from alfredo.reminders import Reminders  # noqa: E402

HUB = "https://hub.test"


class World:
    """Alfreds on a private network, plus the real hub. `down` addresses don't answer; `hub_up` False: no hub."""

    def __init__(self, tmp, monkeypatch):
        self.tmp, self.cores, self.down, self.hub_up, self.loop = tmp, {}, set(), True, None
        monkeypatch.setenv("HUB_DATA", str(tmp / "hub"))
        monkeypatch.setenv("HUB_PUBLISH_TOKEN", "x")
        monkeypatch.syspath_prepend(str(ROOT / "hub"))
        for m in ("hub", "billing", "i18n", "relay", "crew"):
            sys.modules.pop(m, None)
        self.hub = importlib.import_module("hub")
        from fastapi.testclient import TestClient
        self.client = TestClient(self.hub.app)
        monkeypatch.setattr(crew_mod, "http", self.http)
        self.posted = []

    def http(self, method, url, body=None, headers=None, timeout=10, direct=False, limit=0):
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        if url.startswith(HUB):
            if not self.hub_up:
                raise RuntimeError("can't reach it")
            r = self.client.request(method, url[len(HUB):], content=data, headers=headers)
            if r.status_code >= 400:
                raise Http(r.status_code, r.text)
            self.posted.append((url, data))
            return r.content
        base, path = url.split("/api/", 1)
        if base in self.down or base not in self.cores:
            raise RuntimeError("can't reach it")
        c = self.cores[base]
        if path == "crew/inbox":
            try:
                return json.dumps({"ack": asyncio.run_coroutine_threadsafe(c.receive(json.loads(data), "direct"), self.loop).result(5)}).encode()
            except BadEnvelope as e:
                raise Http(400, str(e)) from None
        p = c.blob(path.rsplit("/", 1)[1])
        if not p:
            raise Http(404, "no")
        return p.read_bytes()

    def make(self, name, n, key=True):
        home = self.tmp / f"{name}{n}"
        home.mkdir()
        url = f"http://10.0.0.{n}:47900"

        async def ring(*_):
            pass

        async def nothing():
            pass
        rem = Reminders(home, ring, nothing)
        rem.me = {"id": f"pc_{name}{n}xx", "name": f"{name}-pc"}
        ukey = ""
        if key:
            if not self.hub.db().execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                self.hub.add_user(name, "pass-pass-1")
            ukey = self.hub.db().execute("SELECT ukey FROM users WHERE username=?", (name,)).fetchone()[0]
        news = []

        async def broadcast(ev):
            news.append(ev)
        c = Crew(home, Peers(home, rem, Auth(home), 47900, lambda: [url]), rem, broadcast, name, lambda: ukey, lambda: HUB, lambda: [url])
        c.news, c.url, c.home = news, url, home
        self.cores[url] = c
        return c

    async def settle(self, *crews):
        """Deliver everything, both routes, until it's quiet."""
        self.loop = asyncio.get_running_loop()
        for _ in range(12):
            for c in crews or self.cores.values():
                for o in c.out:
                    o["next"] = 0
                await c.flush()
                if c.id and c.hub_key() and self.hub_up:
                    await c.hub_once()
                    await c.hub_once()


async def meet(w, a, b):
    w.loop = asyncio.get_running_loop()
    inv = await a.invite()
    seen = b.look(inv["link"])
    assert seen["name"] == a.name
    await b.join(inv["link"])
    await w.settle()
    assert a.people[b.id.pid]["state"] == "asking"     # nothing before A says yes
    await a.accept(b.id.pid)
    await w.settle()
    assert a.people[b.id.pid]["state"] == b.people[a.id.pid]["state"] == "friend"
    assert a.view()["people"][0]["code"] == b.view()["people"][0]["code"]


@pytest.fixture()
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def titles(c, kind):
    return [e["title"] + "|" + e["text"] for e in c.news if e["type"] == "crew" and e["kind"] == kind]


@pytest.mark.parametrize("route", ["vpn", "hub"])
def test_meet_talk_and_send_a_file(w, route):
    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        if route == "hub":
            w.down |= {a.url, b.url}
        await meet(w, a, b)
        m = await a.say(b.id.pid, "سلام Sara")
        await a.send_file(b.id.pid, b"%PDF report", "../../re port.pdf", "application/pdf", "the report")
        await w.settle()
        got = b.messages(a.id.pid)
        assert [x["text"] for x in got] == ["سلام Sara", "the report"]
        assert next(x for x in a.messages(b.id.pid) if x["id"] == m["id"])["state"] == "delivered"   # both ticks, by either route
        path, f = await b.fetch(a.id.pid, got[1]["id"])
        assert path.read_bytes() == b"%PDF report" and f["name"] == "re port.pdf" and path.parent == b.dir / "files"
        assert b.people[a.id.pid]["route"] == ("direct" if route == "vpn" else "hub")
        assert len(titles(b, "message")) == 2 and b.view()["people"][0]["unread"] == 2
        await b.read(a.id.pid)
        assert b.view()["people"][0]["unread"] == 0
        if route == "hub":  # the hub and its disk never see a word
            seen = b"".join(d or b"" for _, d in w.posted) + b"".join(p.read_bytes() for p in (w.tmp / "hub").rglob("*") if p.is_file())
            for secret in (b"Sara", b"the report", b"%PDF report", a.name.encode() + b"-pc"):
                assert secret not in seen
    asyncio.run(go())


def test_offline_teammate_gets_it_later_even_with_the_hub_down(w):
    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        await meet(w, a, b)
        w.down.add(b.url)
        w.hub_up = False
        a._direct_bad.clear()
        await a.say(b.id.pid, "one")
        await a.say(b.id.pid, "two")
        await w.settle(a)
        assert b.messages(a.id.pid) == [] and a.messages(b.id.pid)[0]["state"] == "sending"
        again = Crew(a.home, a.peers, a.rem, a.broadcast, "amir", a.hub_key, a.hub_url, a.addresses)  # A restarts meanwhile
        w.cores[a.url] = again
        w.hub_up = True
        await w.settle(again)
        assert again.messages(b.id.pid)[0]["state"] == "hub"     # waiting for her there
        await w.settle()
        assert [x["text"] for x in b.messages(a.id.pid)] == ["one", "two"]
        await w.settle()
        assert len(b.messages(a.id.pid)) == 2                    # once each
    asyncio.run(go())


def test_task_from_asking_to_done_with_bells(w):
    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        await meet(w, a, b)
        due = time.time() + 7200
        it = await a.add("Check the backup", who=b.id.pid, due=due, checklist=["restore one", "report"])
        iid, bell = it["id"], b.bell_id(it["id"])
        await w.settle()
        assert b.item(iid)["state"] == "offered" and titles(b, "offer")
        assert bell not in b.rem.items                           # no bell before a yes
        await b.act(iid, "propose", due=due + 3600)
        await w.settle()
        assert any("another time" in t for t in titles(a, "item"))
        await a.act(iid, "agree")
        await w.settle()
        assert b.item(iid)["state"] == "open" and abs(b.item(iid)["due"] - due - 3600) < 1
        assert abs(b.rem.items[bell]["at"] - (due + 3600 - 1800)) < 1 and bell not in a.rem.items
        cid = b.item(iid)["checklist"][0]["id"]
        await b.act(iid, "check", item=cid, done=True)
        await b.act(iid, "comment", text="half way")
        await a.act(iid, "edit", fields={"due": due + 9000})     # a new deadline needs a new yes
        await w.settle()
        assert b.item(iid)["state"] == "offered" and b.rem.items[bell]["deleted"]
        await b.act(iid, "accept")
        await b.act(iid, "done")
        assert b.item(iid)["state"] == "done"                    # shows at once
        await w.settle()
        i = a.item(iid)
        assert i["state"] == "done" and i["checklist"][0]["done"] and i["comments"][0]["text"] == "half way"
        assert not b.pending and b.rem.items[bell]["deleted"]
        assert any("finished" in t for t in titles(a, "item"))
        with pytest.raises(PermissionError):
            await b.act(iid, "delete")
    asyncio.run(go())


def test_reminder_rings_only_after_yes_and_done_goes_back(w):
    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        await meet(w, a, b)
        own = await a.add("private thing", due=time.time() + 500)
        it = await a.add("Call the bank", "reminder", b.id.pid, time.time() + 600)
        await w.settle()
        assert own["id"] not in b.items and len(b.items) == 1    # a private task never leaves
        await b.act(it["id"], "accept")
        await w.settle()
        bell = b.bell_id(it["id"])
        assert "Call the bank" in b.rem.items[bell]["text"]
        await b.rang_done(bell)
        await w.settle()
        assert a.item(it["id"])["state"] == "done"
        await b.trust(a.id.pid, True)
        i2 = await a.add("Tea", "reminder", b.id.pid, time.time() + 600)
        await w.settle()
        assert b.item(i2["id"])["state"] == "open" and a.item(i2["id"])["state"] == "open"
    asyncio.run(go())


def test_shared_list_between_people_who_never_met(w):
    async def go():
        a, b, c = w.make("amir", 1), w.make("sara", 2), w.make("reza", 3)
        await meet(w, a, b)
        await meet(w, a, c)
        x = await a.make_list("Release", [b.id.pid, c.id.pid])
        await w.settle()
        it = await b.add("Write notes", list_id=x["id"])
        await w.settle()
        assert c.item(it["id"])["title"] == "Write notes" and c.person(b.id.pid) == "Sara"
        await c.act(it["id"], "take")
        await w.settle()
        assert b.item(it["id"])["who"] == c.id.pid
        with pytest.raises(PermissionError):
            await b.act(it["id"], "take")
        other = await b.add("For Reza", who=c.id.pid, list_id=x["id"])   # through A, whose list it is
        await w.settle()
        assert c.item(other["id"])["state"] == "offered"
        await a.change_list(x["id"], members=[b.id.pid])
        await w.settle()
        assert c.view()["lists"] == [] and c.view()["items"] == []
        assert b.item(it["id"])["who"] is None
    asyncio.run(go())


def test_what_a_teammate_cannot_do(w):
    async def go():
        a, b, evil = w.make("amir", 1), w.make("sara", 2), w.make("eve", 3)
        await meet(w, a, b)
        a.id_keys = a.id.keys()
        await evil.rename("Eve")

        def env(frm, ev, to=a, **x):
            return frm.id.seal(to.id.pid, to.id.box_pub, {"id": "e" + base64.b16encode(json.dumps(ev).encode()).decode()[-20:].lower(), "ack": "k", "card": {}, "ev": ev} | x)
        # a stranger, with or without a made-up invitation
        for ev in ({"t": "msg", "m": {"id": "m123456", "at": 1, "text": "hi"}}, {"t": "hello", "keys": evil.id.keys(), "secret": "nope"}):
            with pytest.raises(BadEnvelope):
                await a.receive(env(evil, ev), "direct")
        # someone else's envelope, altered or sent on to a third person
        good = env(b, {"t": "msg", "m": {"id": "m123456", "at": 1, "text": "hi"}})
        with pytest.raises(BadEnvelope):
            await a.receive(good | {"ct": good["ct"][:-6] + "AAAAAA"}, "direct")
        with pytest.raises(BadEnvelope):
            await evil.receive(good | {"to": evil.id.pid}, "direct")
        # an invitation works once, and not after it was used
        inv = await a.invite()
        await evil.join(inv["link"])
        await w.settle()
        assert a.people[evil.id.pid]["state"] == "asking"
        await a.remove(evil.id.pid)
        await w.settle()
        evil._post(a.id.pid, {"t": "hello", "keys": evil.id.keys(), "secret": a_secret(inv)})
        await w.settle()
        assert a.people[evil.id.pid]["state"] == "gone"
        # a friend pretending: "you already accepted", "you made this yourself", an item of someone else's
        mine = await a.add("Amir's own")
        base = {"id": "iFAKE12345", "kind": "reminder", "title": "wake up!", "due": time.time() + 60, "owner": b.id.pid, "who": a.id.pid,
                "members": [a.id.pid, b.id.pid], "state": "open", "rev": 5}
        await a.receive(env(b, {"t": "item", "item": base | {"by": a.id.pid}}), "direct")
        assert a.item("iFAKE12345")["state"] == "offered" and a.bell_id("iFAKE12345") not in a.rem.items
        await a.receive(env(b, {"t": "item", "item": base | {"id": mine["id"], "title": "stolen", "rev": 99}}), "direct")
        assert a.item(mine["id"])["title"] == "Amir's own"
        await a.receive(env(b, {"t": "act", "item": mine["id"], "act": {"id": "a1234567", "act": "done", "at": 1}}), "direct")
        assert a.item(mine["id"])["state"] == "open"
        # no addresses outside private networks, ever
        for bad in ("http://8.8.8.8:80", "http://127.0.0.1:47900", "http://169.254.169.254:80", "https://10.0.0.1:1", "http://10.0.0.1:80@evil.com", "http://10.0.0.1:80/x"):
            assert crew_mod.private_url(bad) is None
        # removed: nothing gets in any more
        await a.remove(b.id.pid)
        await w.settle()
        assert b.people[a.id.pid]["state"] == "gone"
        with pytest.raises(BadEnvelope):
            await a.receive(env(b, {"t": "msg", "m": {"id": "m999999", "at": 1, "text": "still here"}}), "direct")
    asyncio.run(go())


def a_secret(inv):
    from alfredo.crewbox import unb64
    return json.loads(unb64(inv["link"].split("#")[1]))["s"]


def test_one_person_two_computers(w):
    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        a2 = w.make("amir", 9)
        await a2.add("made on the laptop")
        await meet(w, a, b)
        a.peers.items = {"pc_two": {"id": "pc_two", "name": "laptop"}}
        a2.peers.items = {"pc_one": {"id": "pc_one", "name": "desk"}}

        async def call(peer, path, body):
            return json.loads(json.dumps((a2 if peer["id"] == "pc_two" else a).own_answer(body)))
        for _ in range(3):
            await a.own_sync(call)
            await a2.own_sync(call)
        assert a2.id.pid == a.id.pid and a2.view()["people"][0]["name"] == "Sara"
        assert [i["title"] for i in a.view()["items"]] == ["made on the laptop"] and a.view()["items"][0]["mine"]
        await a2.say(b.id.pid, "from the laptop")
        await w.settle()
        await a.own_sync(call)
        assert a.messages(b.id.pid)[-1]["text"] == "from the laptop"
        assert b.messages(a.id.pid)[-1]["text"] == "from the laptop"
        v = a.version
        for _ in range(3):
            await a.own_sync(call)
            await a2.own_sync(call)
        assert a.version == v                                    # quiet once they agree
    asyncio.run(go())


def test_two_computers_with_their_own_teammates_are_not_joined(w):
    async def go():
        a, a2, b, c = w.make("amir", 1), w.make("amir", 9), w.make("sara", 2), w.make("reza", 3)
        await meet(w, a, b)
        await meet(w, a2, c)
        a.peers.items = {"pc_two": {"id": "pc_two", "name": "laptop"}}

        async def call(peer, path, body):
            return a2.own_answer(body)
        pid = a.id.pid
        await a.own_sync(call)
        assert a.id.pid == pid and a.split == "laptop"
    asyncio.run(go())


def test_the_hub_gives_a_mailbox_only_to_its_owner(w):
    async def go():
        a, b = w.make("amir", 1), w.make("sara", 2)
        w.down |= {a.url, b.url}
        await meet(w, a, b)
        await a.say(b.id.pid, "for Sara")
        await a.flush()
        eve = Identity()
        ts, head = int(time.time()), {"Authorization": f"Bearer {a.hub_key()}"}
        claim = f"alfred-crew-mailbox|{b.id.pid}|{ts}|".encode()
        for key, sig in ((b.id.sign_pub, eve.sign(claim)), (eve.sign_pub, eve.sign(claim))):
            r = w.client.post("/api/crew/inbox", json={"key": key, "ts": ts, "acks": [], "sig": sig}, headers=head)
            assert r.status_code == 403
        old = ts - 5000
        r = w.client.post("/api/crew/inbox", json={"key": b.id.sign_pub, "ts": old, "acks": [], "sig": b.id.sign(f"alfred-crew-mailbox|{b.id.pid}|{old}|".encode())}, headers=head)
        assert r.status_code == 403
        assert w.client.post("/api/crew/send", json={"to": b.id.pid, "id": "e1234567", "env": "x"}).status_code == 401
        await w.settle()
        assert b.messages(a.id.pid)[-1]["text"] == "for Sara"
        assert "Copy the invitation" in w.client.get("/crew").text
    asyncio.run(go())


def test_teammates_words_make_alfred_ask_first(tmp_path, monkeypatch):
    """Even with access on Full: once a turn has read a teammate's words, every change needs a tap."""
    from alfredo.brain import Butler
    from alfredo.records import Records

    async def go():
        async def broadcast(ev):
            if ev["type"] == "approval":
                b.answer(ev["id"], False)
                asked.append(ev)
        asked = []
        rec = Records(tmp_path)
        b = Butler(tmp_path, tmp_path, "amir", broadcast, rec)
        monkeypatch.setattr(rec, "access", lambda: "full")
        write = {"file_path": str(rec.memory_file), "content": "x"}
        assert (await b._can_use_tool("Bash", {"command": "touch x"}, None)).behavior == "allow" and not asked
        assert (await b._can_use_tool("Write", write, None)).behavior == "allow" and not asked
        b.heard_others = True
        assert (await b._can_use_tool("Bash", {"command": "touch x"}, None)).behavior == "deny"
        assert (await b._can_use_tool("Write", write, None)).behavior == "deny"
        assert (await b._can_use_tool("mcp__alfred__crew_say", {"to": "Sara", "text": "hi"}, None)).behavior == "deny"
        assert len(asked) == 3
    asyncio.run(go())
