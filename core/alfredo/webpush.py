"""Push notifications for the iPhone (and any browser): Web Push, sent by Alfred itself.

An iPhone Home Screen web app (iOS 16.4+) can get notifications while it's closed: the page subscribes
with Alfred's public key, Apple's push service hands out an endpoint, and Alfred POSTs encrypted messages
there. No Apple developer account, no server in between. Same events as the Android app notifies:
a go-ahead needed, a reply or daily report, a file, an alert, a reminder ringing (when it rings on the phone).

Encryption is RFC 8291 (aes128gcm), the sender's identity RFC 8292 (VAPID). Only the big browser push
services are allowed as endpoints, so a paired device can't make Alfred send requests anywhere else.

~/.config/alfredo/push.json (0600):
  {"vapid": "<PEM private key>", "subs": {"<device id>": [{"endpoint": "https://web.push.apple.com/...",
                                                           "keys": {"p256dh": "...", "auth": "..."}, "added": 1797900000}]}}
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PUSH_HOSTS = ("web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com", "notify.windows.com")
SUBJECT = "mailto:alfred@example.com"  # VAPID wants a contact; a neutral one, never the person's own
PER_DEVICE = 5


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def _point(pub: ec.EllipticCurvePublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def encrypt(p256dh: str, auth: str, plaintext: bytes, salt: bytes | None = None,
            sender: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """RFC 8291: one aes128gcm record for this subscription."""
    ua_public = unb64u(p256dh)
    secret = unb64u(auth)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    as_public = _point(sender.public_key())
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hmac(_hmac(secret, shared), b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    salt = salt or os.urandom(16)
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    body = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    return salt + struct.pack(">I", 4096) + bytes([len(as_public)]) + as_public + body


def allowed(endpoint: str) -> bool:
    u = urllib.parse.urlparse(endpoint)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


def payload_for(ev: dict) -> dict | None:
    """What the notification says, like the Android app's; None when this event shouldn't notify."""
    kind = ev.get("type")
    if kind == "approval":
        body = ev.get("detail") or ""
        if ev.get("context"):
            body = f"Changes {ev['context']}\n{body}"
        if ev.get("risk") == "high":
            body = "Open Alfred and hold to run.\n" + body
        return {"title": ev.get("title") or "Alfred needs your go-ahead", "body": body[:400], "tag": f"approval-{ev.get('id')}"}
    if kind == "turn_end":
        text = (ev.get("text") or "").strip()
        if not text:
            return None
        return {"title": ev.get("rule") or "Alfred", "body": text[:400], "tag": f"rule-{ev.get('rule')}" if ev.get("rule") else "reply"}
    if kind == "file":
        return {"title": "Alfred sent you a file", "body": f"{ev.get('name', '')} · tap to open Alfred and save it", "tag": f"file-{ev.get('id')}"}
    if kind == "alert":
        level, briefing = ev.get("level"), ev.get("kind") == "briefing"
        title = "Your briefing" if briefing else "Sorted" if level == "ok" else "Something's wrong" if level == "bad" else "Worth a look"
        return {"title": title, "body": (ev.get("text") or "")[:400], "tag": f"alert-{ev.get('seq', time.time())}"}
    if kind == "reminder":
        if not ev.get("phone", True):
            return None
        return {"title": "Reminder", "body": (ev.get("text") or "")[:400], "tag": f"reminder-{ev.get('id')}"}
    if kind == "crew":
        tag_id = ev.get("item") or ev.get("room") or ev.get("skill") or ev.get("alarm") or ev.get("key") or ev.get("ask") or ev.get("pid") or "news"
        return {"title": ev.get("title") or "Crew", "body": (ev.get("text") or "")[:400], "tag": f"crew-{tag_id}"}
    return None


class Push:
    def __init__(self, home: Path):
        self.file = home / "push.json"

    def _load(self) -> dict:
        try:
            d = json.loads(self.file.read_text())
        except (OSError, ValueError):
            d = {}
        d.setdefault("subs", {})
        if not d.get("vapid"):
            key = ec.generate_private_key(ec.SECP256R1())
            d["vapid"] = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()).decode()
            self._save(d)
        return d

    def _save(self, d: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f, indent=1)
        tmp.replace(self.file)

    def _key(self, d: dict) -> ec.EllipticCurvePrivateKey:
        return serialization.load_pem_private_key(d["vapid"].encode(), None)

    def public_key(self) -> str:
        return b64u(_point(self._key(self._load()).public_key()))

    def subscribe(self, device: str, sub: dict) -> None:
        endpoint = str(sub.get("endpoint", ""))
        keys = sub.get("keys") or {}
        if not allowed(endpoint):
            raise ValueError("That isn't a known push service.")
        try:
            if len(unb64u(keys["p256dh"])) != 65 or len(unb64u(keys["auth"])) != 16:
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise ValueError("The subscription's keys aren't right.")
        d = self._load()
        mine = [s for s in d["subs"].get(device, []) if s["endpoint"] != endpoint]
        mine.append({"endpoint": endpoint, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}, "added": int(time.time())})
        d["subs"][device] = mine[-PER_DEVICE:]
        self._save(d)

    def unsubscribe(self, device: str, endpoint: str | None = None) -> None:
        d = self._load()
        d["subs"][device] = [s for s in d["subs"].get(device, []) if endpoint and s["endpoint"] != endpoint]
        if not d["subs"][device]:
            d["subs"].pop(device)
        self._save(d)

    def devices(self) -> set[str]:
        return set(self._load()["subs"])

    def _vapid(self, key: ec.EllipticCurvePrivateKey, endpoint: str) -> str:
        u = urllib.parse.urlparse(endpoint)
        head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        claims = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": SUBJECT},
                                 separators=(",", ":")).encode())
        r, s = decode_dss_signature(key.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
        sig = b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return f"vapid t={head}.{claims}.{sig}, k={b64u(_point(key.public_key()))}"

    def send(self, message: dict, skip: set[str] = frozenset(), only: str | None = None) -> int:
        """Send to every subscribed device not in `skip` (or just `only`). Blocking; returns how many got it."""
        d = self._load()
        key = self._key(d)
        data = json.dumps(message, ensure_ascii=False).encode()
        sent, gone = 0, []
        for device, subs in d["subs"].items():
            if device in skip or (only and device != only):
                continue
            for s in subs:
                body = encrypt(s["keys"]["p256dh"], s["keys"]["auth"], data)
                req = urllib.request.Request(s["endpoint"], data=body, method="POST", headers={
                    "Authorization": self._vapid(key, s["endpoint"]), "Content-Encoding": "aes128gcm",
                    "Content-Type": "application/octet-stream", "TTL": "86400",
                    "Urgency": "high" if message.get("urgent") else "normal", "Topic": _topic(message.get("tag", ""))})
                try:
                    with urllib.request.urlopen(req, timeout=20) as r:
                        sent += r.status < 300
                except urllib.error.HTTPError as e:
                    if e.code in (404, 410):  # the phone unsubscribed or the app was removed
                        gone.append((device, s["endpoint"]))
                    else:
                        print(f"[alfred push] {e.code} from {urllib.parse.urlparse(s['endpoint']).hostname}: "
                              f"{e.read()[:200]!r}", flush=True)
                except (urllib.error.URLError, OSError) as e:
                    print(f"[alfred push] {e!r}", flush=True)
        for device, endpoint in gone:
            self.unsubscribe(device, endpoint)
        return sent

    def notify(self, ev: dict, skip: set[str] = frozenset()) -> int:
        p = payload_for(ev)
        if not p:
            return 0
        p["urgent"] = ev.get("type") in ("approval", "reminder") or (ev.get("type") == "crew" and bool(ev.get("ring") or ev.get("kind") == "key"))
        return self.send(p, skip)


def _topic(tag: str) -> str:
    """A push Topic (replaces an older undelivered one with the same tag): at most 32 URL-safe characters."""
    return b64u(hashlib.sha256(tag.encode()).digest())[:32] if tag else "alfred"
