"""After an update, an open conversation is told once that what failed before may work now."""
import asyncio

from alfredo import brain
from alfredo.brain import Butler
from alfredo.records import Records


def _one(home, text, monkeypatch, build):
    monkeypatch.setattr(brain, "_build", lambda: build)
    asked = []

    async def quiet(ev):
        assert ev.get("type") != "error", ev

    async def go():
        b = Butler(home, home, "sam", quiet, Records(home))

        class Api:
            label = "x"

            async def turn(self, prompt, files):
                asked.append(prompt)
                await b._emit({"type": "text", "text": "ok"})
                return "ok"
        monkeypatch.setattr(type(b), "engine", property(lambda self: "api"))
        monkeypatch.setattr(type(b), "engine_label", property(lambda self: "x"))
        b.api = Api()
        t = asyncio.create_task(b._run())
        for x in text:
            await b.say(x, None)
            for _ in range(100):
                await asyncio.sleep(0.02)
                if not b.busy and b.queue.empty() and len(asked) >= text.index(x) + 1:
                    break
        t.cancel()
    asyncio.run(go())
    return ["You were updated" in a for a in asked]


def test_said_once_after_an_update_and_never_otherwise(tmp_path, monkeypatch):
    assert _one(tmp_path, ["one"], monkeypatch, "1") == [False]          # a new conversation
    assert _one(tmp_path, ["two"], monkeypatch, "1") == [False]          # restarted, same Alfred
    assert _one(tmp_path, ["three", "four"], monkeypatch, "2") == [True, False]
    assert _one(tmp_path, ["five"], monkeypatch, "2") == [False]
