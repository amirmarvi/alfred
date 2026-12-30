"""A small Jira Server, enough of REST v2 for board.py: `start()` gives (address, state, stop)."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

TOKEN = "good-token"
ST = {"To Do": "new", "In Progress": "indeterminate", "In Review": "indeterminate", "Done": "done", "Won't do": "done", "Released": "done"}
NEXT = {"To Do": ["In Progress"], "In Progress": ["To Do", "In Review", "Done"], "In Review": ["In Progress", "Released", "Won't do"], "Done": ["To Do"], "Won't do": ["To Do"], "Released": ["To Do"]}


def issue(key, title, status="To Do", **f):
    return {"key": key, "fields": {"summary": title, "status": status, "priority": {"name": f.pop("priority", "Medium")}, "issuetype": {"name": f.pop("type", "Task")},
                                   "project": {"key": key.split("-")[0], "name": "Shop"}, "duedate": None, "labels": [], "assignee": {"name": "sam", "displayName": "Sam Reed"},
                                   "reporter": {"name": "lena", "displayName": "Lena Ortiz"}, "updated": "2026-12-29T10:00:00.000+0000", "comment": {"comments": []}, "description": "", **f}}


EMAIL = "sam@example.com"
CLOUD_AUTH = "Basic " + __import__("base64").b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()


def start(port=0, cloud=False):
    """`cloud`: answers like Jira Cloud, as Atlassian's API description (swagger, 2026-12) has it."""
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
            if self.command != "GET" and not path.startswith("/search"):
                s["calls"].append((self.command, path, body))
            if s["down"]:
                return self.say(503, {})
            if path.startswith("/moved"):
                return self.say(302, None, Location="http://127.0.0.1:1/")
            if self.headers.get("Authorization") != (CLOUD_AUTH if cloud else "Bearer " + TOKEN):
                return self.say(401, {})
            if cloud:
                q = dict(parse_qsl(urlsplit(self.path).query))
                if path == "/myself":
                    return self.say(200, {"accountId": "5b10:sam", "displayName": "Sam Reed"})
                if path in ("/search", "/project"):
                    return self.say(410, {"errorMessages": ["The requested API has been removed."]})
                if path == "/project/search":
                    rows, at = [{"key": "SHOP", "name": "Shop"}, {"key": "OPS", "name": "Operations"}], int(q["startAt"])
                    return self.say(200, {"values": rows[at:at + 1], "isLast": at >= 1})
                if path == "/search/jql":
                    at, rows = int(body.get("nextPageToken") or 0), list(s["issues"].values())
                    end = at + min(body["maxResults"], s.get("page", 100))
                    return self.say(200, {"issues": [out(i) for i in rows[at:end]], "isLast": end >= len(rows), **({"nextPageToken": str(end)} if end < len(rows) else {})})
                if path == "/user/search":
                    return self.say(200, [p for p in ({"accountId": "1:lena", "displayName": "Lena Ortiz", "active": True}, {"accountId": "2:leo", "displayName": "Leo Ortiz", "active": True})
                                          if q["query"].lower() in p["displayName"].lower()])
                if path == "/issue" and body["fields"].get("assignee") != {"id": "5b10:sam"}:
                    return self.say(400, {"errors": {"assignee": "Account ID expected."}})
            if path == "/myself":
                return self.say(200, {"name": "sam", "displayName": "Sam Reed"})
            if path == "/project":
                return self.say(200, [{"key": "SHOP", "name": "Shop"}, {"key": "OPS", "name": "Operations"}])
            if path == "/search":
                if "nonsense" in body["jql"]:
                    return self.say(400, {"errorMessages": ["Field 'nonsense' does not exist."]})
                s["jql"] = body["jql"]
                m = re.match(r'text ~ "(.*?)"', body["jql"])
                rows, at = [out(i) for i in s["issues"].values() if not m or m[1].lower() in i["fields"]["summary"].lower()], body.get("startAt", 0)
                return self.say(200, {"issues": rows[at:at + min(body["maxResults"], s.get("page", 100))], "total": len(rows), "startAt": at})
            if re.fullmatch(r"/issue/createmeta/\w+/issuetypes", path):
                return self.say(200, {"issueTypes" if cloud else "values": [{"id": "1", "name": "Bug"}, {"id": "3", "name": "Task"}, {"id": "5", "name": "Sub-task", "subtask": True}]})
            if path.startswith("/issue/createmeta/"):
                v = [{"fieldId": k, "name": k.title(), "required": k == "summary"} for k in ("summary", "description", "duedate", "labels", "assignee")]
                v.append({"fieldId": "priority", "name": "Priority", "allowedValues": [{"id": str(n), "name": x} for n, x in enumerate(("Highest", "High", "Medium", "Low"))]})
                if "/OPS/" in path:
                    v.append({"fieldId": "customfield_7", "name": "Team", "required": True, "allowedValues": [{"id": "71", "value": "Core"}, {"id": "72", "value": "Web"}]})
                return self.say(200, {"fields" if cloud else "values": v})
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
