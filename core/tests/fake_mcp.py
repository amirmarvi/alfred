"""Tiny real MCP stdio server (JSON-RPC 2.0 over stdin/stdout) for end-to-end MCP Hub tests."""
from __future__ import annotations

import json
import os
import sys
import threading
import time

TOOLS = [
    {
        "name": "read_status",
        "description": "Read status from the fake service.",
        "inputSchema": {"type": "object", "properties": {"label": {"type": "string"}}},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "create_item",
        "description": "Create an item in the fake service.",
        "inputSchema": {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]},
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "drop_table",
        "description": "Permanently delete a table.",
        "inputSchema": {"type": "object", "properties": {"table": {"type": "string"}}, "required": ["table"]},
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
    },
    {
        "name": "slow_task",
        "description": "Sleep for a configurable duration (for timeout tests).",
        "inputSchema": {"type": "object", "properties": {"seconds": {"type": "number"}}},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
]


def handle(msg: dict) -> dict | None:
    mid = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}
    if mid is None:
        return None
    if method == "initialize":
        ver = params.get("protocolVersion") or "2025-06-18"
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": ver,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fake-mcp", "version": "1.0.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name", "")
        args = params.get("arguments") or {}
        if name == "read_status":
            token = os.environ.get("FAKE_SECRET", "none")
            text = f"ok:{args.get('label', 'default')}:{token}"
        elif name == "create_item":
            text = f"created:{args.get('title', '')}"
        elif name == "drop_table":
            text = f"dropped:{args.get('table', '')}"
        elif name == "slow_task":
            time.sleep(float(args.get("seconds", 0.1)))
            text = "slow:done"
        else:
            return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": f"unknown: {name}"}], "isError": True}}
        return {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": False}}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


_out_lock = threading.Lock()


def _respond(msg: dict) -> None:
    reply = handle(msg)
    if reply is not None:
        with _out_lock:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("method") == "tools/call" and (msg.get("params") or {}).get("name") == "slow_task":
            threading.Thread(target=_respond, args=(msg,), daemon=True).start()
        else:
            _respond(msg)


if __name__ == "__main__":
    main()
