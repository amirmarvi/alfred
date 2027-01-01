"""Tests for automatic background-task wakeups (Claude SDK idle pump + universal watch_until tool)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    UserMessage,
)

from alfredo.brain import Butler, SEEN, WATCH_TOOL
from alfredo.records import Records


class FakeStreamingClient:
    """Fake ClaudeSDKClient with a persistent `receive_messages()` stream (like the real SDK)."""

    def __init__(self, handler):
        self._handler = handler
        self._out: asyncio.Queue = asyncio.Queue()
        self.queries: list[str] = []

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        await self._out.put(None)

    async def query(self, prompt) -> None:
        text = prompt if isinstance(prompt, str) else str(prompt)
        self.queries.append(text)
        await self._handler(self, text)

    async def push(self, msg) -> None:
        await self._out.put(msg)

    async def receive_messages(self):
        while True:
            msg = await self._out.get()
            if msg is None:
                return
            yield msg


def _result(sid: str = "s1") -> ResultMessage:
    return ResultMessage(
        subtype="success",
        duration_ms=10,
        duration_api_ms=10,
        is_error=False,
        num_turns=1,
        session_id=sid,
        total_cost_usd=0.0,
        usage={},
        result="",
    )


def test_claude_background_task_completion_wakes_alfred_automatically(tmp_path):
    """Reproduces the exact Colab/Blender bug: Claude starts a background shell task, ends its turn,
    and later Claude Code emits task_notification. Alfred must wake up automatically and finish!"""
    out_file = tmp_path / "b4sykzo5o.output"
    out_file.write_text("-rw-r--r-- 1 user staff 4820192 alfred-logo-final.zip\n")
    events: list[dict] = []

    async def broadcast(ev: dict) -> None:
        events.append(ev)

    async def handle_query(cli: FakeStreamingClient, text: str) -> None:
        if len(cli.queries) == 1:
            # Turn 1: background shell starts, Claude promises to unpack when done, turn ends
            await cli.push(UserMessage(content=[
                ToolResultBlock(
                    tool_use_id="t1",
                    content=f"Command running in background with ID: b4sykzo5o. Output is being written to: {out_file}. You will be notified when it completes.",
                    is_error=False,
                )
            ]))
            await cli.push(AssistantMessage(content=[TextBlock(text="Running in background; I'll unpack it when ready.")], model="claude"))
            await cli.push(_result())
        else:
            # Turn 2: automatic wakeup!
            await cli.push(AssistantMessage(content=[TextBlock(text="Unpacked alfred-logo-final.zip and sent the renders!")], model="claude"))
            await cli.push(_result())

    async def go():
        b = Butler(tmp_path, tmp_path, "amir", broadcast, Records(tmp_path))
        cli = FakeStreamingClient(handle_query)
        b.client = cli
        b._worker = asyncio.create_task(b._run())
        try:
            await b.say("render the logo", "c1")
            for _ in range(100):
                if any(e["type"] == "turn_end" for e in events):
                    break
                await asyncio.sleep(0.02)
            assert "b4sykzo5o" in b._bg_tasks

            # Now Alfred is IDLE. Background task finishes and emits task_notification!
            await cli.push(SystemMessage(subtype="task_notification", data={
                "task_id": "b4sykzo5o",
                "status": "completed",
                "summary": "Download finished",
                "output_file": str(out_file),
            }))

            # Wait up to 4s for the 1.5s debounce + automatic Turn 2
            for _ in range(200):
                if len([e for e in events if e["type"] == "turn_end"]) >= 2:
                    break
                await asyncio.sleep(0.02)

            assert len(cli.queries) == 2
            assert "b4sykzo5o" in cli.queries[1]
            assert "alfred-logo-final.zip" in cli.queries[1]
            texts = [e["text"] for e in events if e["type"] == "text"]
            assert any("Unpacked alfred-logo-final.zip" in t for t in texts)
        finally:
            await b.stop()

    asyncio.run(go())


def test_claude_autonomous_continuation_streams_while_idle(tmp_path):
    """If Claude Code itself emits an autonomous follow-up AssistantMessage after a background task,
    Alfred streams it live instead of dropping it."""
    events: list[dict] = []

    async def broadcast(ev: dict) -> None:
        events.append(ev)

    async def handle_query(cli: FakeStreamingClient, _text: str) -> None:
        await cli.push(SystemMessage(subtype="task_started", data={"task_id": "bg99", "description": "Colab render"}))
        await cli.push(AssistantMessage(content=[TextBlock(text="Waiting for render.")], model="claude"))
        await cli.push(_result())

    async def go():
        b = Butler(tmp_path, tmp_path, "amir", broadcast, Records(tmp_path))
        cli = FakeStreamingClient(handle_query)
        b.client = cli
        b._worker = asyncio.create_task(b._run())
        try:
            await b.say("start render", "c1")
            for _ in range(100):
                if any(e["type"] == "turn_end" for e in events):
                    break
                await asyncio.sleep(0.02)
            assert "bg99" in b._bg_tasks

            # Autonomous continuation arrives directly from Claude Code while Alfred is idle
            await cli.push(AssistantMessage(content=[TextBlock(text="Render completed and sent!")], model="claude"))
            await cli.push(_result())

            for _ in range(100):
                if len([e for e in events if e["type"] == "turn_end"]) >= 2:
                    break
                await asyncio.sleep(0.02)
            assert len([e for e in events if e["type"] == "turn_end"]) == 2
            assert any(e.get("text") == "Render completed and sent!" for e in events if e["type"] == "text")
        finally:
            await b.stop()

    asyncio.run(go())


def test_universal_watch_until_tool_file_and_readonly_gate(tmp_path):
    """watch_until works across all engines, waits for a stable file, and rejects destructive commands."""
    async def broadcast(_ev: dict) -> None:
        pass

    async def go():
        b = Butler(tmp_path, tmp_path, "amir", broadcast, Records(tmp_path))
        tools = {t.name: t for t in b.tool_list}
        assert "watch_until" in tools and "watch_cancel" in tools

        # Permission gate: read-only command allowed, destructive command denied
        assert isinstance(await b._can_use_tool(WATCH_TOOL, {"goal": "check", "check_command": "uname -s"}, None), PermissionResultAllow)
        assert isinstance(await b._can_use_tool(WATCH_TOOL, {"goal": "bad", "check_command": "rm -rf /tmp/x"}, None), PermissionResultDeny)

        # File watcher triggers automatically once file appears & stabilizes
        target = tmp_path / "alfred-logo-final.zip"
        res = await tools["watch_until"].handler({
            "goal": "Unpack alfred-logo-final.zip and send renders",
            "file_path": str(target),
            "poll_seconds": 1,
            "timeout_seconds": 10,
        })
        assert not res.get("is_error")
        assert len(b._watchers) == 1

        # Simulate Chrome finishing the download
        await asyncio.sleep(0.1)
        target.write_bytes(b"PK\x03\x04fakezipdata")

        # Wait for the watcher to enqueue the SEEN wakeup item
        item = await asyncio.wait_for(b.queue.get(), timeout=5.0)
        prompt_text, cid, rule, files = item[0], item[1], item[2], item[3]
        assert "File ready:" in prompt_text and "Unpack alfred-logo-final.zip" in prompt_text
        assert cid == SEEN and rule is None and files == []
        assert len(b._watchers) == 0

        # Timer watcher + watch_cancel
        r2 = await tools["watch_until"].handler({"goal": "ping later", "after_seconds": 60})
        assert not r2.get("is_error") and len(b._watchers) == 1
        rc = await tools["watch_cancel"].handler({})
        assert not rc.get("is_error") and len(b._watchers) == 0

    asyncio.run(go())
