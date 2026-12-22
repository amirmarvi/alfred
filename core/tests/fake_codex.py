"""A stand-in for `codex app-server`, for the tests: the same JSON-RPC lines, scripted answers.

What it does in a turn depends on words in the prompt:
  "tool"   calls Alfred's send_to_phone with the path after "tool "
  "ls"     asks to run `ls -la` (read-only: Alfred should let it go)
  "rm"     asks to run `rm -rf /tmp/x` (risky: Alfred should ask the person)
  "edit"   asks to change a file (the path after "edit ")
  "limit"  reports the 5-hour window at 95%
  "fail"   ends the turn with an error
It always ends with the reply "Hello". Everything it receives is appended to $FAKE_LOG.
"""
import json
import os
import sys
import threading
import time

LOG = os.environ.get("FAKE_LOG")
out_lock = threading.Lock()
replies: dict[int, dict] = {}
got_reply = threading.Condition()
next_id = [1000]


def log(obj):
    if LOG:
        with open(LOG, "a") as f:
            f.write(json.dumps(obj) + "\n")


def send(obj):
    with out_lock:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def ask(method, params):
    next_id[0] += 1
    rid = next_id[0]
    send({"id": rid, "method": method, "params": params})
    with got_reply:
        while rid not in replies:
            got_reply.wait()
        return replies.pop(rid)


def note(method, params):
    send({"method": method, "params": params})


def turn(tid, turn_id, text):
    def item(kind, **kw):
        return {"type": kind, "id": f"{kind}-{time.monotonic_ns()}", **kw}

    note("turn/started", {"threadId": tid, "turn": {"id": turn_id, "status": "inProgress", "items": []}})
    if "tool " in text:
        path = text.split("tool ", 1)[1].split()[0]
        it = item("dynamicToolCall", tool="send_to_phone", arguments={"path": path}, status="inProgress")
        note("item/started", {"threadId": tid, "item": it})
        r = ask("item/tool/call", {"threadId": tid, "turnId": turn_id, "callId": it["id"], "tool": "send_to_phone",
                                   "arguments": {"path": path}})
        log({"tool_reply": r})
        note("item/completed", {"threadId": tid, "item": {**it, "status": "completed", "success": r["result"]["success"],
                                                          "contentItems": r["result"]["contentItems"]}})
    for word, cmd in (("ls", "ls -la"), ("rm", "rm -rf /tmp/x")):
        if f" {word}" in f" {text}":
            it = item("commandExecution", command=f"/bin/bash -lc '{cmd}'", status="inProgress")
            note("item/started", {"threadId": tid, "item": it})
            r = ask("item/commandExecution/requestApproval", {"threadId": tid, "turnId": turn_id, "itemId": it["id"],
                                                              "command": it["command"]})
            log({"approval": cmd, "reply": r})
            ok = r["result"]["decision"] == "accept"
            note("item/completed", {"threadId": tid, "item": {**it, "status": "completed" if ok else "declined",
                                                              "exitCode": 0 if ok else None, "aggregatedOutput": "total 0\n" if ok else None}})
    if "edit " in text:
        path = text.split("edit ", 1)[1].split()[0]
        it = item("fileChange", changes=[{"path": path, "kind": {"type": "update"}, "diff": "-a\n+b\n"}], status="inProgress")
        note("item/started", {"threadId": tid, "item": it})
        r = ask("item/fileChange/requestApproval", {"threadId": tid, "turnId": turn_id, "itemId": it["id"]})
        log({"approval": "edit", "reply": r})
        note("item/completed", {"threadId": tid, "item": {**it, "status": "completed"}})
    if "limit" in text:
        note("account/rateLimits/updated", {"rateLimits": {"primary": {"usedPercent": 95, "windowDurationMins": 300, "resetsAt": 1900000000},
                                                           "secondary": {"usedPercent": 10, "windowDurationMins": 10080, "resetsAt": 1900500000}}})
    if "fail" in text:
        note("error", {"threadId": tid, "turnId": turn_id, "willRetry": False, "error": {"message": "Quota exceeded"}})
        note("turn/completed", {"threadId": tid, "turn": {"id": turn_id, "status": "failed", "error": {"message": "Quota exceeded"}}})
        return
    msg = item("agentMessage", text="")
    note("item/started", {"threadId": tid, "item": msg})
    for d in ("Hel", "lo"):
        note("item/agentMessage/delta", {"threadId": tid, "itemId": msg["id"], "delta": d})
    note("item/completed", {"threadId": tid, "item": {**msg, "text": "Hello"}})
    note("thread/tokenUsage/updated", {"threadId": tid, "turnId": turn_id, "tokenUsage": {"last": {"inputTokens": 100, "outputTokens": 7}}})
    note("turn/completed", {"threadId": tid, "turn": {"id": turn_id, "status": "completed"}})


def main():
    threads = {"t1"}
    for line in sys.stdin:
        m = json.loads(line)
        if "method" not in m:  # a reply to one of our asks
            with got_reply:
                replies[m["id"]] = m
                got_reply.notify_all()
            continue
        log({"got": m["method"], "params": m.get("params")})
        rid, method, p = m.get("id"), m["method"], m.get("params") or {}
        if rid is None:
            continue
        if method == "initialize":
            send({"id": rid, "result": {"userAgent": "fake", "codexHome": os.environ.get("CODEX_HOME", "")}})
        elif method == "thread/start":
            send({"id": rid, "result": {"thread": {"id": "t1"}}})
        elif method == "thread/resume":
            if p["threadId"] in threads:
                send({"id": rid, "result": {"thread": {"id": p["threadId"]}}})
            else:
                send({"id": rid, "error": {"code": -32600, "message": "no such thread"}})
        elif method == "turn/start":
            text = p["input"][0]["text"]
            send({"id": rid, "result": {"turn": {"id": "turn-1", "status": "inProgress"}}})
            threading.Thread(target=turn, args=(p["threadId"], "turn-1", text), daemon=True).start()
        elif method == "turn/interrupt":
            send({"id": rid, "result": {}})
        elif method == "account/read":
            send({"id": rid, "result": {"account": {"type": "chatgpt", "email": "someone@example.com", "planType": "plus"},
                                        "requiresOpenaiAuth": True}})
        elif method == "account/rateLimits/read":
            send({"id": rid, "result": {"rateLimits": {"primary": {"usedPercent": 12, "windowDurationMins": 300, "resetsAt": 1900000000},
                                                       "secondary": {"usedPercent": 40, "windowDurationMins": 10080, "resetsAt": 1900500000}}}})
        elif method == "account/login/start":
            send({"id": rid, "result": {"type": "chatgptDeviceCode", "loginId": "L1", "userCode": "ABCD-1234",
                                        "verificationUrl": "https://auth.openai.com/codex/device"}})

            def finish():
                time.sleep(0.2)
                note("account/login/completed", {"loginId": "L1", "success": True, "error": None})
            threading.Thread(target=finish, daemon=True).start()
        else:
            send({"id": rid, "result": {}})


if __name__ == "__main__":
    main()
