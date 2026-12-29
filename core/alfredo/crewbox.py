"""The sealed envelopes teammates' Alfreds send each other (crew.py), and who a person is.

A person is two keys: Ed25519 (signs) and X25519 (receives). Their id, `pid`, is a digest of the
signing key, so nobody can claim someone else's id. An envelope is readable only by the person it's
for and proves who wrote it; the hub and the network in between see neither. No teammate ever holds
a key that opens this computer: an envelope is all they can send.

Envelope: {"v": 1, "to": pid, "eph": b64 X25519 key, "ct": b64 ChaCha20-Poly1305}
Inside:   {"p": b64 payload JSON, "s": b64 signature over CONTEXT | to | eph | payload}
Payload:  {"from": pid, "id", "ack": random, "card": {...}, "ev": {...}}
`ack` comes back in the answer, which proves the computer that answered could read the envelope.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

CONTEXT = b"alfred-crew-envelope-1|"
PID_RE = re.compile(r"^u[a-z2-7]{26}$")


class BadEnvelope(ValueError):
    """Not for us, not from who it says, or not an envelope at all."""


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def unb64(s) -> bytes:
    s = str(s)
    return base64.b64decode(s + "=" * (-len(s) % 4), altchars=b"-_", validate=True)


def pid_of(sign_pub: str) -> str:
    raw = unb64(sign_pub)
    if len(raw) != 32:
        raise ValueError("not a key")
    return "u" + base64.b32encode(hashlib.sha256(b"alfred-crew-person|" + raw).digest()).decode().lower()[:26]


def _key(secret: bytes, info: bytes) -> ChaCha20Poly1305:
    return ChaCha20Poly1305(HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(secret))


class Identity:
    def __init__(self, sign: str = "", box: str = ""):
        self._sign = Ed25519PrivateKey.from_private_bytes(unb64(sign)) if sign else Ed25519PrivateKey.generate()
        self._box = X25519PrivateKey.from_private_bytes(unb64(box)) if box else X25519PrivateKey.generate()
        self.sign_pub = b64(self._sign.public_key().public_bytes_raw())
        self.box_pub = b64(self._box.public_key().public_bytes_raw())
        self.pid = pid_of(self.sign_pub)

    def secret(self) -> dict:
        return {"sign": b64(self._sign.private_bytes_raw()), "box": b64(self._box.private_bytes_raw())}

    def sign(self, data: bytes) -> str:
        return b64(self._sign.sign(data))

    def keys(self) -> dict:
        """Public keys, the receiving one vouched for by the signing one."""
        return {"sign": self.sign_pub, "box": self.box_pub, "sig": self.sign(b"alfred-crew-box|" + unb64(self.box_pub))}

    def seal(self, to: str, box_pub: str, payload: dict) -> dict:
        eph = X25519PrivateKey.generate()
        eph_pub = eph.public_key().public_bytes_raw()
        p = json.dumps(payload | {"from": self.pid}, ensure_ascii=False, separators=(",", ":")).encode()
        inner = json.dumps({"p": b64(p), "s": self.sign(CONTEXT + to.encode() + b"|" + eph_pub + p)}).encode()
        shared = eph.exchange(X25519PublicKey.from_public_bytes(unb64(box_pub)))
        # The key is used once (a fresh eph each time), so a fixed nonce is fine.
        ct = _key(shared, CONTEXT + eph_pub + unb64(box_pub)).encrypt(bytes(12), inner, to.encode())
        return {"v": 1, "to": to, "eph": b64(eph_pub), "ct": b64(ct)}

    def open(self, env: dict, sign_key_of) -> dict:
        """The payload, checked. sign_key_of(pid, payload) gives the sender's known signing key, or None."""
        try:
            if env.get("v") != 1 or env.get("to") != self.pid:
                raise BadEnvelope("not for this person")
            eph = unb64(env["eph"])
            shared = self._box.exchange(X25519PublicKey.from_public_bytes(eph))
            inner = json.loads(_key(shared, CONTEXT + eph + unb64(self.box_pub)).decrypt(bytes(12), unb64(env["ct"]), self.pid.encode()))
            p = unb64(inner["p"])
            payload = json.loads(p)
            sender = str(payload["from"])
            key = sign_key_of(sender, payload)
            if not key or pid_of(key) != sender:
                raise BadEnvelope("not from anyone we know")
            Ed25519PublicKey.from_public_bytes(unb64(key)).verify(unb64(inner["s"]), CONTEXT + self.pid.encode() + b"|" + eph + p)
            return payload
        except BadEnvelope:
            raise
        except (InvalidTag, InvalidSignature, ValueError, KeyError, TypeError, AttributeError) as e:
            raise BadEnvelope(f"unreadable ({e.__class__.__name__})") from None

    # ---- between one person's own computers, once they share this identity
    def _own(self) -> ChaCha20Poly1305:
        return _key(self._box.private_bytes_raw() + self._sign.private_bytes_raw(), b"alfred-crew-own-1")

    def seal_own(self, data: dict) -> str:
        import os
        n = os.urandom(12)
        return b64(n + self._own().encrypt(n, json.dumps(data, ensure_ascii=False).encode(), b"own"))

    def open_own(self, blob: str) -> dict:
        try:
            raw = unb64(blob)
            return json.loads(self._own().decrypt(raw[:12], raw[12:], b"own"))
        except (InvalidTag, ValueError) as e:
            raise BadEnvelope("unreadable") from e


def check_keys(keys: dict) -> str:
    """Someone's public keys, checked against each other; returns their pid."""
    try:
        pid = pid_of(keys["sign"])
        box = unb64(keys["box"])
        if len(box) != 32:
            raise ValueError
        Ed25519PublicKey.from_public_bytes(unb64(keys["sign"])).verify(unb64(keys["sig"]), b"alfred-crew-box|" + box)
        return pid
    except (InvalidSignature, ValueError, KeyError, TypeError):
        raise BadEnvelope("those keys don't belong together") from None


def handover(eph_pub: str, data: dict) -> dict:
    """Seal something to a one-time key: a person's identity going to another of their own computers."""
    mine = X25519PrivateKey.generate()
    pub = mine.public_key().public_bytes_raw()
    shared = mine.exchange(X25519PublicKey.from_public_bytes(unb64(eph_pub)))
    return {"eph": b64(pub), "ct": b64(_key(shared, b"alfred-crew-handover-1").encrypt(bytes(12), json.dumps(data).encode(), None))}


def take_over(eph: X25519PrivateKey, sealed: dict) -> dict:
    try:
        shared = eph.exchange(X25519PublicKey.from_public_bytes(unb64(sealed["eph"])))
        return json.loads(_key(shared, b"alfred-crew-handover-1").decrypt(bytes(12), unb64(sealed["ct"]), None))
    except (InvalidTag, ValueError, KeyError, TypeError) as e:
        raise BadEnvelope("unreadable") from e


def seal_file(data: bytes) -> tuple[bytes, str]:
    key = ChaCha20Poly1305.generate_key()
    return ChaCha20Poly1305(key).encrypt(bytes(12), data, b"file"), b64(key)


def open_file(data: bytes, key: str) -> bytes:
    try:
        return ChaCha20Poly1305(unb64(key)).decrypt(bytes(12), data, b"file")
    except (InvalidTag, ValueError) as e:
        raise BadEnvelope("the file didn't arrive whole") from e


def safety_code(a: str, b: str) -> str:
    """The same twelve digits on both people's screens when nobody sits in between."""
    n = int.from_bytes(hashlib.sha256(b"alfred-crew-safety|" + "|".join(sorted((a, b))).encode()).digest()[:8], "big") % 10**12
    s = f"{n:012d}"
    return " ".join(s[i:i + 4] for i in (0, 4, 8))
