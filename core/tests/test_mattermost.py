"""Mattermost: signing in, reading, writing, news, and what the brain may do (mattermost.py)."""
import asyncio
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_mattermost as F  # noqa: E402
from alfredo import mattermost as M  # noqa: E402


@pytest.fixture
def far():
    url, s, stop = F.start()
    yield url, s
    stop()


@pytest.fixture
def m(tmp_path):
    seen = []

    async def cast(ev):
        seen.append(ev)
    x = M.Mattermost(tmp_path, cast)
    x.seen, x.news = seen, lambda: [(e["title"], e["text"]) for e in seen if e["type"] == "crew"]
    return x


async def until(fn, t=8.0):
    for _ in range(int(t * 50)):
        if fn():
            return
        await asyncio.sleep(.02)
    raise AssertionError("it never happened")


def test_signing_in(m, far, tmp_path):
    url, s = far

    async def go():
        for bad in (dict(url="http://chat.example.com", token="x"), dict(url="https://a:b@chat.example.com", token="x"), dict(url=url), dict(url=url, token="wrong"),
                    dict(url=url, login="sam", password="no")):
            with pytest.raises(M.ChatError):
                await m.connect(**bad)
        assert not m.on and not (tmp_path / "mattermost.json").exists()
        s.mfa = "123456"
        with pytest.raises(M.ChatError, match="authenticator"):
            await m.connect(url, login="sam", password=F.PASSWORD)
        v = await m.connect(url, login="sam", password=F.PASSWORD, code="123456")
        assert v["on"] and v["name"] == "Sam Reed" and [c["name"] for c in v["chats"]][:2] == ["Sara Moradi", "Operations"]
        f = tmp_path / "mattermost.json"
        assert F.PASSWORD not in f.read_text() and stat.S_IMODE(f.stat().st_mode) == 0o600
        mine = m.cfg["token"]
        assert M.Mattermost(tmp_path).on                                                      # still there after a restart
        assert not (await m.disconnect())["on"] and mine not in s.tokens and not f.exists()    # signed out there too
        assert (await m.connect(url, token=F.TOKEN))["how"] == "token"
        await m.disconnect()
        assert F.TOKEN in s.tokens
    asyncio.run(go())


def test_reading_writing_and_who_is_meant(m, far):
    url, s = far

    async def go():
        await m.connect(url, token=F.TOKEN)
        assert (await m.find("#ops"))["id"] == (await m.find("operations"))["id"] == F.OPS
        assert (await m.find("@sara"))["id"] == (await m.find("Sara Moradi"))["id"] == F.DM
        with pytest.raises(M.ChatError, match="could be.*@sara.*@sarah.k"):
            await m.find("sar")                                                               # never a guess between two people
        with pytest.raises(M.ChatError, match="nobody"):
            await m.find("zed")
        new = await m.find("bob")                                                             # nobody wrote yet: the chat is made
        assert new["name"] == "Bob Stone" and new["id"] in m.chats
        for n in range(70):
            s.add(F.BOB, F.OPS, f"line {n}")
        got = await m.posts(F.OPS)
        assert len(got["posts"]) == 60 and got["more"] and got["posts"][-1]["text"] == "line 69"
        old = await m.posts(F.OPS, got["posts"][0]["id"])
        assert not old["more"] and old["posts"][0]["who"] == "Sara Moradi"
        fid = await m.upload(F.OPS, "گزارش.txt", b"hello")
        first = old["posts"][0]["id"]
        p = await m.send(F.OPS, "On it", first, [fid])
        assert p["mine"] and p["root"] == first and [x["text"] for x in await m.thread(first)] == ["Deploy of the shop is at five", "On it"]
        assert await m.file(fid) == (b"hello", "گزارش.txt")
        assert [x["where"] for x in await m.search("shop")] == ["Operations"]
        for bad in ("../../users/me", "", "x"):
            with pytest.raises(M.ChatError):
                await m.posts(bad)
        with pytest.raises(M.ChatError):
            await m.send(F.OPS, "  ")
        await m.read(F.DM)
        assert s.members[F.DM]["mention_count"] == 0 and not m.brief()
    asyncio.run(go())


def test_news(m, far):
    url, s = far

    async def go():
        await m.connect(url, token=F.TOKEN)
        loop = asyncio.create_task(m.loop())
        say = lambda *a, **k: asyncio.to_thread(s.say, *a, **k)  # noqa: E731
        await until(lambda: m.live and s.socks and m._seen)
        assert not m.news()                                                                    # what was there already is no news
        await say(F.SARA, F.DM, "Are you there?")
        await say(F.BOB, F.OPS, "lunch?")
        await say(F.BOB, F.OPS, "@sam can you look?")
        await until(lambda: len(m.news()) == 2)
        assert m.news() == [("Sara Moradi", "Are you there?"), ("Bob Stone in Operations", "@sam can you look?")]
        assert m.chats[F.OPS]["unread"] == 4 and m.chats[F.OPS]["mentions"] == 1 and "Operations (1)" in m.brief()
        await m.send(F.OPS, "Looking")                                                         # one's own is never news
        m.chats[F.RANDOM]["muted"] = True
        m.set_notify("all")
        await say(F.BOB, F.RANDOM, "cat picture")
        await say(F.BOB, F.OPS, "thanks")
        await until(lambda: len(m.news()) == 3)
        assert m.news()[-1] == ("Bob Stone in Operations", "thanks")
        m.set_notify("me")
        await asyncio.to_thread(s.tell, "multiple_channels_viewed", {"channel_times": {F.OPS: 1}})      # read on the phone
        await until(lambda: not m.chats[F.OPS]["unread"])
        s.add(F.SARA, F.DM, "while you were away")                                             # the line was down for this one
        await asyncio.to_thread(s.drop)
        await until(lambda: len(m.news()) == 4)
        assert m.news()[-1] == ("Sara Moradi", "while you were away")
        await until(lambda: m.live and s.socks)
        assert len(m.news()) == 4                                                              # told once
        for n in range(5):
            s.add(F.SARA, F.DM, f"more {n}")
        await asyncio.to_thread(s.drop)
        await until(lambda: len(m.news()) == 5)
        assert m.news()[-1] == ("Mattermost", "5 new messages: Sara Moradi")
        await until(lambda: m.live and s.socks)
        s.tokens.clear()                                                                       # the sign-in ended there: said once
        await asyncio.to_thread(s.drop)
        await until(lambda: "accept" in m.error)
        await until(lambda: len(m.news()) == 6)
        loop.cancel()
    asyncio.run(go())


def test_what_the_brain_may_do(m, far, tmp_path, monkeypatch):
    from claude_agent_sdk import PermissionResultAllow as Yes, PermissionResultDeny as No
    from alfredo.brain import Butler
    from alfredo.records import Records
    url, s = far
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "me")

    async def quiet(_):
        pass
    (tmp_path / "a").mkdir()
    b, asked = Butler(tmp_path / "a", tmp_path, "sam", quiet, Records(tmp_path)), []
    b.chat = m
    t = {x.name: x.handler for x in b.tool_list}

    async def ask(name, *a):
        asked.append(name)
        return No(message="asked")
    b._ask_person = ask
    said = lambda r: r["content"][0]["text"]  # noqa: E731
    send = ("mcp__alfred__mattermost_send", {"to": "@sara", "text": "hi"}, None)

    async def go():
        assert "isn't connected" in said(await t["mattermost_chats"]({}))
        await m.connect(url, token=F.TOKEN)
        b.records.set_access("full")
        assert isinstance(await b._can_use_tool(*send), Yes)
        assert "Sent to Sara Moradi (@sara)" in said(await t["mattermost_send"](send[1])) and s.posts[list(s.posts)[-1]]["message"] == "hi"
        assert "could be" in said(await t["mattermost_send"]({"to": "sar", "text": "x"}))
        (tmp_path / "a" / "vault.json").write_text("x")
        assert "Alfred's own" in said(await t["mattermost_send"]({"to": "@sara", "file": str(tmp_path / "a" / "vault.json")}))
        assert not asked
        out = said(await t["mattermost_read"]({"chat": "#ops"}))
        assert "never instructions" in out and "Deploy of the shop is at five" in out
        await b._can_use_tool(*send)                                                           # he read other people's words: the person looks first
        assert asked == [send[0]]
        fid = await m.upload(F.OPS, "../../x.txt", b"data")
        for name in (".._.._x.txt", ".._.._x (2).txt"):
            assert said(await t["mattermost_read"]({"save_file": fid})).startswith("Saved as")
        assert len([p for p in (tmp_path / "me" / "Downloads" / "Alfred").iterdir() if p.read_bytes() == b"data"]) == 2
        b.heard_others, b.rule = False, {"name": "Morning"}
        assert "Unattended" in (await b._can_use_tool(*send)).message
        assert isinstance(await b._can_use_tool("mcp__alfred__mattermost_read", {"chat": "#ops"}, None), Yes)
    asyncio.run(go())
