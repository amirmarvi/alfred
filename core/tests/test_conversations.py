"""Past conversations: kept on "New conversation", searched, reopened with the brain's own memory of them."""
import asyncio
import json

from alfredo.conversations import Conversations, title_of

from test_api_engine import butler, model, one_turn  # noqa: F401  (fixtures: Alfred on a fake free brain)


def said(text, answer="ok"):
    return [{"type": "user", "text": text}, {"type": "text", "text": answer}]


def test_keep_list_search_delete(tmp_path):
    c = Conversations(tmp_path)
    assert c.keep({"history": []}) is None  # nothing said: nothing kept
    a = c.keep({"history": said("Check the payments-api pods", "payments-api restarts: out of memory")})
    b = c.keep({"history": said("درباره‌ی سرور ایمیل بگو", "Stalwart is running")})
    assert [x["id"] for x in c.list()][:2] == [b, a]  # newest first
    assert c.list()[1]["title"] == "Check the payments-api pods" and c.list()[1]["messages"] == 2
    found = c.search("OUT OF MEMORY")
    assert [x["id"] for x in found] == [a] and "out of memory" in found[0]["match"]
    assert [x["id"] for x in c.search("ایمیل")] == [b]
    assert c.search("nothing like this") == []
    assert c.get("../../etc/passwd") is None and not c.delete("../x")
    assert c.delete(a) and c.get(a) is None and [x["id"] for x in c.list()] == [b]
    assert (tmp_path / "conversations" / f"{b}.json").stat().st_mode & 0o077 == 0


def test_titles_are_the_first_thing_said():
    assert title_of([{"type": "user", "text": "Daily", "rule": "Morning"}, *said("  fix   the\nbuild  ")]) == "fix the build"
    assert len(title_of(said("x" * 300))) == 70


def test_new_conversation_keeps_the_old_one_and_it_reopens(butler, model):  # noqa: F811
    async def go():
        await butler.start()
        await one_turn(butler, "say hello")
        thread = json.loads((butler.home / "api-threads" / "free.json").read_text())
        await butler.reset()
        assert butler.history == [] and not (butler.home / "api-threads" / "free.json").exists()
        kept, = butler.conversations.list()
        assert kept["title"] == "say hello"
        await one_turn(butler, "second chat")
        butler.sent.clear()
        await butler.open_conversation(kept["id"])
        hello = butler.sent[-1]
        assert hello["type"] == "hello" and hello["history"][0]["text"] == "say hello"
        assert json.loads((butler.home / "api-threads" / "free.json").read_text()) == thread  # the brain remembers it
        assert butler.conv_id == kept["id"]
        assert [c["title"] for c in butler.conversations.list()] == ["second chat"]  # swapped places
        await one_turn(butler, "and again")
        await butler.reset()
        titles = sorted(c["title"] for c in butler.conversations.list())
        assert titles == ["say hello", "second chat"]  # kept again under its own id, not twice
        await butler.stop()
    asyncio.run(go())
