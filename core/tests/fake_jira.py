"""A small Jira Server, enough of REST v2 for board.py: `start()` gives (address, state, stop)."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

TOKEN = "good-token"
ST = {"To Do": "new", "In Progress": "indeterminate", "In Review": "indeterminate", "Done": "done", "Won't do": "done", "Released": "done"}
NEXT = {"To Do": ["In Progress"], "In Progress": ["To Do", "In Review", "Done"], "In Review": ["In Progress", "Released", "Won't do"], "Done": ["To Do"], "Won't do": ["To Do"], "Released": ["To Do"]}


def issue(key, title, status="To Do", **f):
    return {"key": key, "fields": {"summary": title, "status": status, "priority": {"name": f.pop("priority", "Medium")}, "issuetype": {"name": f.pop("type", "Task")},
                                   "project": {"key": key.split("-")[0], "name": "Shop"}, "duedate": None, "labels": [], "assignee": {"name": "sam", "displayName": "Sam Reed"},
                                   "reporter": {"name": "lena", "displayName": "Lena Ortiz"}, "updated": "2026-12-29T10:00:00.000+0000", "comment": {"comments": []}, "description": "", **f}}


def start(port=0):
    s = {"issues": {}, "calls": [], "n": 40, "down": False}
    for i in (issue("SHOP-31", "Checkout times out for large baskets", "In Progress", priority="High", type="Bug", duedate="2026-12-31", description="Seen since Monday.\n\nSteps:\n# add 60 items\n# pay",
                    comment={"comments": [{"author": {"displayName": "Lena Ortiz"}, "created": "2026-12-29T09:12:00.000+0000", "body": "Happens on staging too."}]}),
              issue("SHOP-35", "Move product images to the new storage", labels=["infra"], duedate="2027-01-08"),
              issue("SHOP-28", "Upgrade the payment library", "In Review"), issue("SHOP-22", "Remove the old coupon table", "Done")):
        s["issues"][i["key"]] = i

    def out(i):
        i = json.loads(json.dumps(i))
        n = i["fields"]["status"]
        i["fields"]["status"] = {"name": n, "statusCategory": {"key": ST[n]}}
        return i

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def say(self, code, d=None, **head):
            raw = b"" if d is None else json.dumps(d).encode()
            self.send_response(code)
            for k, v in head.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def go(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n)) if n else None
            path = urlsplit(self.path).path.removeprefix("/rest/api/2")
            if self.command != "GET" and path != "/search":
                s["calls"].append((self.command, path, body))
            if s["down"]:
                return self.say(503, {})
            if path.startswith("/moved"):
                return self.say(302, None, Location="http://127.0.0.1:1/")
            if self.headers.get("Authorization") != "Bearer " + TOKEN:
                return self.say(401, {})
            if path == "/myself":
                return self.say(200, {"name": "sam", "displayName": "Sam Reed"})
            if path == "/project":
                return self.say(200, [{"key": "SHOP", "name": "Shop"}, {"key": "OPS", "name": "Operations"}])
            if path == "/search":
                if "nonsense" in body["jql"]:
                    return self.say(400, {"errorMessages": ["Field 'nonsense' does not exist."]})
                s["jql"] = body["jql"]
                m = re.match(r'text ~ "(.*?)"', body["jql"])
                return self.say(200, {"issues": [out(i) for i in s["issues"].values() if not m or m[1].lower() in i["fields"]["summary"].lower()][:body["maxResults"]]})
            if re.fullmatch(r"/issue/createmeta/\w+/issuetypes", path):
                return self.say(200, {"values": [{"id": "1", "name": "Bug"}, {"id": "3", "name": "Task"}, {"id": "5", "name": "Sub-task", "subtask": True}]})
            if path.startswith("/issue/createmeta/"):
                v = [{"fieldId": k, "name": k.title(), "required": k == "summary"} for k in ("summary", "description", "duedate", "labels", "assignee")]
                v.append({"fieldId": "priority", "name": "Priority", "allowedValues": [{"id": str(n), "name": x} for n, x in enumerate(("Highest", "High", "Medium", "Low"))]})
                if "/OPS/" in path:
                    v.append({"fieldId": "customfield_7", "name": "Team", "required": True, "allowedValues": [{"id": "71", "value": "Core"}, {"id": "72", "value": "Web"}]})
                return self.say(200, {"values": v})
            if path == "/issue":
                s["n"] += 1
                f = body["fields"]
                i = issue(f"{f['project']['key']}-{s['n']}", f["summary"], duedate=f.get("duedate"), description=f.get("description", ""), labels=f.get("labels", []))
                s["issues"][i["key"]] = i
                return self.say(201, {"key": i["key"]})
            m = re.fullmatch(r"/issue/([A-Z]+-\d+)(/\w+)?", path)
            i = m and s["issues"].get(m[1])
            if not i:
                return self.say(404, {"errorMessages": ["Issue Does Not Exist"]})
            f, sub = i["fields"], m[2]
            if sub == "/transitions":
                ways = [{"id": str(10 + n), "name": {"Done": "Finish"}.get(x, x), "to": {"name": x, "statusCategory": {"key": ST[x]}},
                         "fields": {"resolution": {"name": "Resolution", "required": True, "allowedValues": [{"name": "Won't Fix"}, {"name": "Duplicate"}]}} if x == "Won't do" else {}}
                        for n, x in enumerate(NEXT[f["status"]])]
                if self.command == "GET":
                    return self.say(200, {"transitions": ways})
                f["status"] = next(w["to"]["name"] for w in ways if w["id"] == body["transition"]["id"])
                return self.say(204)
            if sub == "/comment":
                f["comment"]["comments"].append({"author": {"displayName": "Sam Reed"}, "created": "2026-12-30T09:00:00.000+0000", "body": body["body"]})
                return self.say(201, {})
            if sub in ("/worklog", "/assignee"):
                return self.say(201, {})
            if self.command == "PUT":
                f.update({k: v for k, v in body["fields"].items()})
                return self.say(204)
            return self.say(200, out(i))
        do_GET = do_POST = do_PUT = go

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}", s, srv.shutdown


if __name__ == "__main__":
    import sys
    import time
    print(start(int(sys.argv[1]))[0], flush=True)
    time.sleep(600)
