"""Stands in for linux/alfred-hands in the tests: same JSON lines, no desktop. `person` in a typed text plays the person taking over."""
import json
import sys
import time


def put(d):
    print(json.dumps(d), flush=True)


took = 0.0
PIC = {"width": 1280, "height": 800, "image": "aGk="}
for line in sys.stdin:
    r = json.loads(line)
    n, cmd = r["id"], r["cmd"]
    if cmd == "start":
        put({"event": "token", "token": f"after-{r['token'] or 'none'}"})
        put({"id": n, "ok": True, "screens": 2, "view": r.get("view"), **PIC, "more": [PIC]})
    elif cmd == "act":
        acts = r["actions"]
        i = next((i for i, a in enumerate(acts) if a.get("text") == "person"), None)
        if any(a.get("text") == "sign" for a in acts):
            put({"event": "closed"})
            continue
        if i is not None:
            put({"event": "taken"})
            took = time.monotonic()
        put({"id": n, "ok": True, "done": len(acts) if i is None else i, "error": "" if i is None else "taken", **PIC})
    elif cmd == "resume":
        took = 0.0
        put({"id": n, "ok": True})
    elif cmd == "quiet":  # after `mark`: nothing, then the person types, then the page is another one
        looks = 0 if r.get("mark") else looks + 1
        put({"id": n, "ok": True, "idle": time.monotonic() - took if took else [99, 0.0, 0.0, 99][min(looks, 3)], "still": 9, "changed": 0.5 if looks >= 3 else 0.0})
    else:
        put({"id": n, "ok": True, **PIC})
