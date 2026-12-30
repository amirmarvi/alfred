"""Alfred on a chat API (the free brain): a whole turn with a step, the gate, trimming, keys and limits.
A fake OpenAI-style server streams answers the way vLLM/LiteLLM do."""
import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import api_engine  # noqa: E402
from alfredo.accounts import FREE  # noqa: E402
from alfredo.brain import Butler  # noqa: E402
from alfredo.records import Records  # noqa: E402


class Model:
    """Plays a model: first asks for a command, then answers with what it saw. `status` forces an error."""
    def __init__(self):
        self.seen, self.status, self.command = [], 200, "echo hello-from-alfred"
        self.no_effort = False  # answer 400 to reasoning_effort, like a model that doesn't reason


@pytest.fixture
def model(monkeypatch):
    m = Model()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            m.seen.append({"auth": self.headers.get("Authorization"), "body": body})
            if m.no_effort and "reasoning_effort" in body:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": {"message": "Unrecognized request argument supplied: reasoning_effort"}}).encode())
                return
            if getattr(m, "no_vision", False) and any(isinstance(x.get("content"), list) for x in body["messages"]):
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": {"message": "This model does not support image input"}}).encode())
                return
            if m.status != 200:
                self.send_response(m.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("x-alfred-daily-limit", "300")
                self.send_header("x-alfred-daily-remaining", "0")
                self.end_headers()
                self.wfile.write(json.dumps({"detail": "Today's 300 free-brain requests are used up."}).encode())
                return
            last = body["messages"][-1]
            if last["role"] == "tool":
                chunks = [{"choices": [{"delta": {"content": "It said: "}}]},
                          {"choices": [{"delta": {"content": last["content"].strip()[:40]}}]},
                          {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 8}}]
            else:
                args = json.dumps({"command": m.command})
                chunks = [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "run_command", "arguments": args[:10]}}]}}]},
                          {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": args[10:]}}]}}]},
                          {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 5}}]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("x-alfred-daily-limit", "300")
            self.send_header("x-alfred-daily-remaining", "299")
            self.end_headers()
            for c in chunks:
                self.wfile.write(b"data: " + json.dumps(c).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("ALFREDO_HUB_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    yield m
    srv.shutdown()


@pytest.fixture
def butler(tmp_path, model):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir(); work.mkdir()
    (home / "update.json").write_text(json.dumps({"key": "ak_" + "k" * 30}))
    sent = []

    async def broadcast(ev):
        sent.append(ev)
        if ev["type"] == "approval" and b.say_yes is not None:
            asyncio.get_running_loop().call_soon(b.answer, ev["id"], b.say_yes, "phone")

    b = Butler(home, work, "tester", broadcast, Records(home))
    b.sent, b.say_yes = sent, None
    b.accounts.set_active(FREE)
    return b


async def one_turn(b, text):
    n = len([e for e in b.sent if e["type"] == "turn_end"])
    await b.say(text, "c1")
    for _ in range(500):
        if len([e for e in b.sent if e["type"] == "turn_end"]) > n:
            return [e for e in b.sent if e["type"] == "turn_end"][-1]
        await asyncio.sleep(0.02)
    raise AssertionError("the turn never ended")


def run(b, *texts):
    async def go():
        await b.start()
        ends = [await one_turn(b, t) for t in texts]
        await b.stop()
        return ends
    return asyncio.run(go())


def test_a_turn_on_the_free_brain(butler, model, tmp_path):
    end, = run(butler, "say hello")
    assert end["text"] == "It said: hello-from-alfred"
    kinds = [e["type"] for e in butler.sent]
    assert "tool" in kinds and "tool_result" in kinds and "delta" in kinds
    step = next(e for e in butler.sent if e["type"] == "tool")
    assert step["verb"] == "Ran" and step["summary"] == "echo hello-from-alfred"  # same margin note as Claude's Bash
    assert model.seen[0]["auth"] == "Bearer ak_" + "k" * 30
    first = model.seen[0]["body"]
    assert first["messages"][0]["role"] == "system" and "run_command" in first["messages"][0]["content"]
    assert {t["function"]["name"] for t in first["tools"]} >= {"run_command", "read_file", "edit_file", "send_to_phone"}
    kept = json.loads((tmp_path / "home" / "api-threads" / "free.json").read_text())
    assert [m["role"] for m in kept] == ["user", "assistant", "tool", "assistant"]
    assert butler.engine_label == "Alfred's free brain"


def test_risky_commands_wait_for_the_person(butler, model):
    model.command = "rm -rf /tmp/alfred-test-nothing"
    butler.say_yes = False
    end, = run(butler, "clean up")
    asked = [e for e in butler.sent if e["type"] == "approval"]
    assert len(asked) == 1 and "rm -rf" in asked[0]["detail"]
    told = model.seen[1]["body"]["messages"][-1]
    assert told["role"] == "tool" and told["content"].startswith("Not allowed")
    assert end["text"].startswith("It said: Not allowed")


def test_no_key_and_used_up_allowance_reach_the_screens(butler, model, tmp_path):
    (tmp_path / "home" / "update.json").unlink()
    run(butler, "hello")
    err = [e for e in butler.sent if e["type"] == "error"][-1]["message"]
    assert "needs your key" in err and not model.seen
    (tmp_path / "home" / "update.json").write_text(json.dumps({"key": "ak_" + "k" * 30}))
    model.status = 429
    run(butler, "hello again")
    err = [e for e in butler.sent if e["type"] == "error"][-1]["message"]
    assert "used up" in err and "switch accounts" in err


def test_long_conversations_are_trimmed_to_fit():
    system = {"role": "system", "content": "s" * 300}
    history = []
    for i in range(40):
        history += [{"role": "user", "content": f"question {i} " + "x" * 600},
                    {"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function",
                                                                          "function": {"name": "run_command", "arguments": "{}"}}]},
                    {"role": "tool", "tool_call_id": f"c{i}", "content": "y" * 900},
                    {"role": "assistant", "content": f"answer {i}"}]
    msgs = api_engine.fit(system, history, 3000)
    assert msgs[0] is system and api_engine.tokens(msgs[1:]) <= 3000 - api_engine.tokens(system)
    assert msgs[1]["role"] == "user" and "question 39" in msgs[-4]["content"]  # newest kept, starts on a question
    # one exchange too big on its own: its question stays, the oldest steps go, never a tool result without its call
    big = [{"role": "user", "content": "do it"}]
    for i in range(30):
        big += [{"role": "assistant", "content": "", "tool_calls": [{"id": f"b{i}", "type": "function",
                                                                     "function": {"name": "run_command", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": f"b{i}", "content": "z" * 800}]
    msgs = api_engine.fit(system, big, 2500)
    assert msgs[1]["content"] == "do it" and msgs[2]["role"] == "assistant" and msgs[-1]["tool_call_id"] == "b29"
    assert api_engine.tokens(msgs[1:]) <= 2500 - api_engine.tokens(system)


def test_effort_is_sent_and_dropped_when_refused(butler, model, monkeypatch):
    import os
    url = os.environ["ALFREDO_HUB_URL"] + "/v1"
    butler.accounts.add_key("mine", "custom", "sk-" + "x" * 30, "m1", url)
    butler.accounts.set_brain("mine", "m2", "high")
    butler.accounts.set_active("mine")
    butler.records.set_access("full")
    end, = run(butler, "say hello")
    assert end["text"] == "It said: hello-from-alfred"
    assert model.seen[0]["body"]["model"] == "m2" and model.seen[0]["body"]["reasoning_effort"] == "high"
    model.seen.clear()
    model.no_effort = True
    end, = run(butler, "say hello")
    assert end["text"] == "It said: hello-from-alfred"
    assert "reasoning_effort" in model.seen[0]["body"] and "reasoning_effort" not in model.seen[1]["body"]
    assert "reasoning_effort" not in model.seen[-1]["body"]  # left out for the rest of the conversation
    assert any(e["type"] == "alert" and "effort" in e["text"] for e in butler.sent)
