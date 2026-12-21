"""Live progress: every screen sees what Alfred is doing now, and is told when Claude retries or stalls."""
import asyncio
import sys
from pathlib import Path

import pytest
from claude_agent_sdk import StreamEvent, SystemMessage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo.brain import Butler  # noqa: E402
from alfredo.records import Records  # noqa: E402


@pytest.fixture
def butler(tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(); work.mkdir()
    sent = []

    async def broadcast(ev):
        sent.append(ev)

    b = Butler(home, work, "tester", broadcast, Records(home))
    b.sent = sent
    return b


def progress(b):
    return [(e["phase"], e["text"]) for e in b.sent if e["type"] == "progress"]


def stream(event):
    return StreamEvent(uuid="u", session_id="s", event=event, parent_tool_use_id=None)


def test_phases_follow_the_stream_without_repeats(butler):
    async def go():
        await butler._on_message(stream({"type": "message_start"}))
        await butler._on_message(stream({"type": "content_block_start", "content_block": {"type": "thinking"}}))
        await butler._on_message(stream({"type": "content_block_start", "content_block": {"type": "text"}}))
        await butler._on_message(stream({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}}))
        await butler._on_message(stream({"type": "content_block_start", "content_block": {"type": "tool_use"}}))
    asyncio.run(go())
    assert progress(butler) == [("thinking", "Thinking"), ("writing", "Writing"), ("preparing", "Getting a step ready")]
    assert butler.snapshot()["progress"]["phase"] == "preparing"


def test_retry_notice_reaches_the_screens(butler):
    msg = SystemMessage(subtype="api_retry", data={"attempt": 2, "max_retries": 10, "error_status": None})
    asyncio.run(butler._on_message(msg))
    assert progress(butler) == [("retrying", "The connection to Claude dropped. Trying again (2/10)")]
    busy = SystemMessage(subtype="api_retry", data={"attempt": 1, "max_retries": 10, "error_status": 529})
    asyncio.run(butler._on_message(busy))
    assert progress(butler)[-1] == ("retrying", "Claude is busy. Trying again (1/10)")


def _run_watch(butler, monkeypatch):
    async def go():
        real_sleep = asyncio.sleep
        monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0))
        task = asyncio.create_task(butler._watch_stall())
        for _ in range(5):
            await real_sleep(0)
        task.cancel()
    return go()


def test_silence_becomes_a_slow_notice(butler, monkeypatch):
    async def go():
        await butler._progress("thinking", "Thinking")
        butler._heard -= 30  # Claude has said nothing for 30 s
        await _run_watch(butler, monkeypatch)
    asyncio.run(go())
    assert progress(butler)[-1][0] == "slow"


def test_no_slow_notice_while_a_step_runs(butler, monkeypatch):
    async def go():
        await butler._progress("running", "Run: kubectl get pods")
        butler._heard -= 300
        await _run_watch(butler, monkeypatch)
    asyncio.run(go())
    assert progress(butler) == [("running", "Run: kubectl get pods")]


def test_pictures_in_tool_results_are_counted_and_kept(butler):
    from claude_agent_sdk import ToolResultBlock, UserMessage
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "A" * 50000}}
    msg = UserMessage(content=[ToolResultBlock(tool_use_id="t1", content=[img, {"type": "text", "text": "ok"}])])
    asyncio.run(butler._on_message(msg))
    assert butler.media_bytes > 50000
    butler._save()
    again = Butler(butler.home, butler.workdir, "tester", butler.broadcast, butler.records)
    assert again.media_bytes == butler.media_bytes


def test_compact_clears_the_pictures_and_tells_the_screens(butler):
    from claude_agent_sdk import ResultMessage

    class FakeClient:
        def __init__(self): self.sent = []
        async def query(self, text): self.sent.append(text)
        async def receive_response(self):
            yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                num_turns=1, session_id="new-session", total_cost_usd=0.01, usage={})

    butler.client, butler.media_bytes = FakeClient(), 900000
    asyncio.run(butler.compact())
    assert butler.client.sent == ["/compact"]
    assert butler.media_bytes == 0 and butler.session_id == "new-session" and not butler.busy
    assert ("thinking", "Tidying up a long conversation") in progress(butler)
    assert butler.sent[-1] == {"type": "status", "state": "idle"}
