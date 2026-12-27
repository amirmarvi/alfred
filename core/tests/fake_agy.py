"""A stand-in for Antigravity's `agy` CLI, for the tests: `acp` (scripted ACP lines), `models`, `usage`.

What it does in a turn depends on words in the prompt:
  "ls"     asks to run `ls -la` (read-only: Alfred should let it go)
  "rm"     asks to run `rm -rf /tmp/x` (risky: Alfred should ask the person)
  "read"   reads a file (kind read: Alfred lets it go without the gate)
  "tool"   asks for, then calls Alfred's send_to_phone over the MCP bridge with the path after "tool "
  "slow"   waits for session/cancel and ends with stopReason "cancelled"
It always ends with the reply "Hello". Everything it receives is appended to $FAKE_LOG.
"""
import json
import os
import sys
import threading
import time
import urllib.request

LOG = os.environ.get("FAKE_LOG")
out_lock = threading.Lock()
replies: dict = {}
got = threading.Condition()
next_id = [0]
cancelled = threading.Event()
state = {"model": "gemini-4-neon", "thought_level": "high", "mcp": None}
MODELS = [("gemini-4-neon-high", "Gemini Neon (High)"), ("gemini-4-neon-xhigh", "Gemini Neon (XHigh)"),
          ("gemini-4-neon-low", "Gemini Neon (Low)"), ("gemini-4-carbon-low", "Gemini Carbon (Low)"),
          ("gemini-4-carbon-high", "Gemini Carbon (High)"), ("gemini-pro-orchestrator", "Orchestrator (Carbon)"),
          ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)")]


def log(obj):
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps(obj) + "\n")


def send(obj):
    with out_lock:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", **obj}) + "\n")
        sys.stdout.flush()


def ask(method, params):
    next_id[0] += 1
    rid = str(next_id[0])
    send({"id": rid, "method": method, "params": params})
    with got:
        while rid not in replies:
            got.wait()
        return replies.pop(rid)


def options():
    levels = ["low", "high"] if state["model"] == "gemini-4-carbon" else ["low", "medium", "high", "xhigh"]
    return [{"id": "model", "type": "select", "currentValue": state["model"],
             "options": [{"value": v} for v in ("gemini-4-neon", "gemini-4-carbon", "gemini-pro-orchestrator", "claude-opus-5-5")]},
            {"id": "thought_level", "type": "select", "currentValue": state["thought_level"],
             "options": [{"value": v} for v in levels]}]


def update(sid, up):
    send({"method": "session/update", "params": {"sessionId": sid, "update": up}})


def mcp(body):
    url, headers = state["mcp"]["url"], {h["name"]: h["value"] for h in state["mcp"]["headers"]}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def tool_call(sid, tid, name, kind, raw, title, out=""):
    up = {"toolCallId": tid, "name": name, "kind": kind, "title": title, "rawInput": raw}
    update(sid, {"sessionUpdate": "tool_call", "status": "pending", **up})
    if kind in ("read", "search"):
        allowed = True
    else:
        r = ask("session/request_permission", {"sessionId": sid, "toolCall": up,
                                               "options": [{"optionId": "allow", "kind": "allow_once"},
                                                           {"optionId": "deny", "kind": "reject_once"}]})
        log({"permission": name, "answer": r})
        allowed = (r.get("result") or {}).get("outcome", {}).get("optionId") == "allow"
    if not allowed:
        update(sid, {"sessionUpdate": "tool_call_update", "status": "failed", **up,
                     "content": [{"type": "content", "content": {"type": "text", "text": "denied"}}]})
        return None
    return up


def turn(rid, sid, text):
    if "ls" in text.split():
        up = tool_call(sid, "t1", "run_command", "execute", {"CommandLine": "ls -la"}, "ls -la")
        if up:
            update(sid, {"sessionUpdate": "tool_call_update", "status": "completed", **up,
                         "rawOutput": {"output": "total 0", "exit_code": 0}})
    if "rm" in text.split():
        up = tool_call(sid, "t2", "run_command", "execute", {"CommandLine": "rm -rf /tmp/x"}, "rm -rf /tmp/x")
        if up:
            update(sid, {"sessionUpdate": "tool_call_update", "status": "completed", **up, "rawOutput": {"exit_code": 0}})
    if "read" in text.split():
        up = tool_call(sid, "t3", "view_file", "read", {"AbsolutePath": "/etc/hosts"}, "File /etc/hosts")
        update(sid, {"sessionUpdate": "tool_call_update", "status": "completed", **up,
                     "content": [{"type": "content", "content": {"type": "text", "text": "127.0.0.1 localhost"}}]})
    if "tool" in text.split():
        path = text.split("tool ", 1)[1].split()[0]
        raw = {"ServerName": "alfred", "ToolName": "send_to_phone", "Arguments": {"path": path}}
        up = tool_call(sid, "t4", "call_mcp_tool", "execute", raw, "MCP Tool send_to_phone")
        if up:
            disc = mcp({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}})
            init = mcp({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
            mcp({"jsonrpc": "2.0", "method": "notifications/initialized"})
            listed = mcp({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
            res = mcp({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "send_to_phone", "arguments": {"path": path}}})
            log({"mcp": {"discover": disc, "init": init, "tools": [t["name"] for t in listed["result"]["tools"]], "call": res}})
            update(sid, {"sessionUpdate": "tool_call_update", "status": "completed", **up,
                         "content": [{"type": "content", "content": res["result"]["content"][0]}]})
    if "slow" in text.split():
        update(sid, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "hmm"}})
        cancelled.wait(10)
        send({"id": rid, "result": {"stopReason": "cancelled"}})
        return
    for piece in ("Hel", "lo"):
        update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": piece}})
    send({"id": rid, "result": {"stopReason": "end_turn", "usage": {"inputTokens": 10, "outputTokens": 2}}})


def acp():
    for line in sys.stdin:
        msg = json.loads(line)
        log(msg)
        method, rid, p = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method is None:  # an answer to one of ours
            with got:
                replies[str(rid)] = msg
                got.notify_all()
            continue
        if method == "initialize":
            send({"id": rid, "result": {"protocolVersion": 1, "agentCapabilities": {"loadSession": True}}})
        elif method in ("session/new", "session/resume"):
            if method == "session/resume" and p.get("sessionId") == "gone":
                send({"id": rid, "error": {"code": -32002, "message": "no such session"}})
                continue
            state["mcp"] = (p.get("mcpServers") or [None])[0]
            sid = p.get("sessionId") or "s-" + str(int(time.time() * 1000))
            res = {"configOptions": options()}
            if method == "session/new":
                res["sessionId"] = sid
            send({"id": rid, "result": res})
        elif method == "session/set_config_option":
            state[p["configId"]] = p["value"]
            send({"id": rid, "result": {"configOptions": options()}})
        elif method == "session/prompt":
            cancelled.clear()
            text = " ".join(c.get("text", "") for c in p.get("prompt") or [])
            threading.Thread(target=turn, args=(rid, p["sessionId"], text), daemon=True).start()
        elif method == "session/cancel":
            cancelled.set()
        elif rid is not None:
            send({"id": rid, "error": {"code": -32601, "message": "not here"}})


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "acp":
        acp()
    elif cmd == "models":
        print("Fetching available models...")
        for mid, name in MODELS:
            print(f"{mid}\t{name}")
    elif cmd == "usage":
        if os.environ.get("FAKE_SIGNED_OUT"):
            print("Error: not signed in. Run agy login.")
            sys.exit(1)
        print("Gemini Models\tWeekly Limit Remaining\t88%\t2027-01-02T19:36:07Z")
        print("Gemini Models\tFive Hour Limit Remaining\t96%\t2026-12-28T00:25:24Z")
        print("Claude and GPT models\tWeekly Limit Remaining\t12%\t2027-01-02T19:19:12Z")
    else:
        sys.exit(2)
