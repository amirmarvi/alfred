"""OpsVault and its Keycloak, enough for opsvault.py: `start()` gives (address, state, stop); `browser(state)` signs in like a person."""
import base64
import hashlib
import json
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

A, B, C = ("11111111-1111-4111-8111-11111111111" + x for x in "123")
SECRET = "Ops-Secret-90210!"


def start(port=0):
    s = {"codes": {}, "refresh": "", "access": "", "auth_time": time.time(), "log": [], "revoked": [], "opened": 0, "max_age": 900, "asks": []}
    items = [{"id": A, "folder_id": "f2", "kind": "database", "name": "pg-main admin", "username": "postgres", "url": "", "tags": ["prod"], "critical": False},
             {"id": B, "folder_id": "f2", "kind": "api_token", "name": "Registry push", "username": "", "url": "https://registry.example.com", "tags": [], "critical": True},
             {"id": C, "folder_id": "f1", "kind": "login", "name": "Grafana", "username": "viewer", "url": "https://grafana.example.com", "tags": [], "critical": False}]

    def jwt(**c):
        return "x." + base64.urlsafe_b64encode(json.dumps(c).encode()).rstrip(b"=").decode() + ".y"

    def tokens(nonce=""):
        s["access"], s["refresh"] = jwt(auth_time=s["auth_time"], name="Sam Reed", j=secrets.token_hex(4)), secrets.token_hex(8)
        return {"access_token": s["access"], "refresh_token": s["refresh"], "expires_in": 300, "id_token": jwt(nonce=nonce)}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def say(self, code, d=None, **head):
            raw = json.dumps(d if d is not None else {}).encode()
            self.send_response(code)
            for k, v in head.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            if u.path == "/api/auth/login":
                return self.say(302, Location=f"{s['url']}/kc/realms/Data%20AD/protocol/openid-connect/auth?client_id=opsvault")
            if u.path.endswith("/openid-connect/auth"):
                s["asks"].append(q)
                code = secrets.token_hex(6)
                s["codes"][code] = q
                s["auth_time"] = time.time()
                return self.say(302, Location=q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": code, "state": q["state"]}))
            if self.headers.get("Authorization") != "Bearer " + s["access"] or not s["access"]:
                return self.say(401, {"detail": "Invalid or expired token"})
            p = u.path.removeprefix("/api/v1/vault/")
            if p == "folders/":
                return self.say(200, [{"id": "f1", "name": "Tools", "path": ["f1"]}, {"id": "f2", "name": "Production", "path": ["f1", "f2"]}])
            if p == "items/":
                n = int(q["page"])
                return self.say(200, {"next": "more" if n == 1 else None, "results": items[:2] if n == 1 else items[2:]})
            i = next((i for i in items if p == f"items/{i['id']}/"), None)
            if not i:
                return self.say(404, {"detail": "Not found"})
            return self.say(200, i | {"fields": [{"id": "u" + i["id"][1:], "name": "username", "label": "Username", "is_secret": False, "value": i["username"]},
                                                 {"id": i["id"], "name": "password", "label": "Password", "is_secret": True, "display": "masked"}]})

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if self.path.endswith("/revoke"):
                s["revoked"].append(raw)
                return self.say(200)
            if self.path.endswith("/token"):
                f = dict(urllib.parse.parse_qsl(raw))
                if f["grant_type"] == "refresh_token":
                    return self.say(200, tokens()) if f["refresh_token"] == s["refresh"] else self.say(400, {"error": "invalid_grant"})
                q = s["codes"].pop(f["code"], None)
                good = q and q["redirect_uri"] == f["redirect_uri"] and q["code_challenge"] == base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
                return self.say(200, tokens(q["nonce"])) if good else self.say(400, {"error": "invalid_grant"})
            if self.headers.get("Authorization") != "Bearer " + s["access"]:
                return self.say(401, {"detail": "Invalid or expired token"})
            m, d = re.fullmatch(r"/api/v1/vault/items/([0-9a-f-]{36})/reveal/", self.path), json.loads(raw)
            if time.time() - s["auth_time"] > s["max_age"]:
                return self.say(401, {"error": "step_up_required", "max_age": 900, "acr": "mfa"})
            i = next(i for i in items if i["id"] == m[1])
            if i["critical"] and len(d["reason"]) < 5:
                return self.say(400, {"error": "reason_required"})
            s["log"].append((i["name"], d["reason"]))
            return self.say(200, {"field_id": d["field_id"], "version": 1, "value": SECRET})

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    s["url"] = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return s["url"], s, srv.shutdown


def browser(s, tamper=None):
    async def open_url(url):
        s["opened"] += 1

        def go():
            class Stay(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *a, **k):
                    return None
            try:
                urllib.request.build_opener(Stay).open(url)
            except urllib.error.HTTPError as e:
                back = e.headers["Location"]
                urllib.request.urlopen(tamper(back) if tamper else back, timeout=5).read()
        threading.Thread(target=go, daemon=True).start()
    return open_url
