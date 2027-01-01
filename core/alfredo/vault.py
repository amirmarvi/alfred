"""The vault: passwords, tokens and keys, encrypted on this computer (after OpsVault's design).

`HOME/vault/vault.json` (0600) holds nothing readable, names included:
- a random vault key, wrapped by a key made from the master password (scrypt) and once more from a recovery code;
- the index (folders, items, plain fields), sealed with the vault key;
- every secret value sealed with a key of its own (AES-256-GCM), wrapped by the vault key and bound to its item, field
  and version, so nothing can be swapped around. Listing items never opens a value.

Who may see a value: only the person, in a window that was given the master password (`session`, kept in that page's
memory). Alfred's brains never get one: they name an item and Alfred puts the value where it's needed (`use`), and
takes it out of whatever comes back (`hide`). What they may use is set per item (`alfred`: ask, free, never).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import string
import time
import urllib.parse
from pathlib import Path
from typing import Any, Awaitable, Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .company import company

KINDS: dict[str, tuple[str, list[tuple[str, str, bool]]]] = {  # label, fields: name, label, secret
    "login": ("Login", [("username", "Username", False), ("password", "Password", True), ("url", "Address", False)]),
    "api_token": ("API key or token", [("token", "Token", True), ("url", "Address", False)]),
    "ssh_key": ("SSH key", [("username", "Username", False), ("private_key", "Private key", True), ("public_key", "Public key", False),
                            ("passphrase", "Passphrase", True)]),
    "database": ("Database", [("host", "Host", False), ("port", "Port", False), ("database", "Database", False),
                              ("username", "Username", False), ("password", "Password", True)]),
    "certificate": ("Certificate", [("certificate", "Certificate", False), ("private_key", "Private key", True)]),
    "secure_note": ("Secure note", [("note", "Note", True)]),
    "generic": ("Other", [("value", "Value", True)]),
}
USES = ("ask", "free", "never")
N = 2 ** 17                    # scrypt: about 128 MB and a third of a second for every guess
MIN_MASTER = 10
MAX_VALUE = 64 * 1024
MAX_ITEMS = 5000
KEEP_VERSIONS = 20
LOCKS = (15, 60, 240, 720, 0)  # minutes without use; 0 = until Alfred restarts
UNLOCK_WAIT = 540.0
_COMMON = {"password", "123456", "12345678", "1234567890", "qwerty", "admin", "letmein", "welcome", "changeme"}


class VaultError(ValueError):
    """Said to the person or the brain as it is; never holds a value."""


class Locked(VaultError):
    def __init__(self):
        super().__init__("The vault is locked.")


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def unb64(s: str) -> bytes:
    return base64.b64decode(s, validate=True)


def _seal(key: bytes, data: bytes, aad: str) -> str:
    nonce = os.urandom(12)
    return b64(nonce + AESGCM(key).encrypt(nonce, data, aad.encode()))


def _open(key: bytes, blob: str, aad: str) -> bytes:
    raw = unb64(blob)
    return AESGCM(key).decrypt(raw[:12], raw[12:], aad.encode())


def _derive(password: str, salt: bytes, n: int = 0) -> bytes:
    return Scrypt(salt=salt, length=32, n=n or N, r=8, p=1).derive(password.encode())


def strength(v: str) -> int:
    """0 (useless) to 4 (strong), from length, kinds of characters and obvious patterns."""
    if not v or v.lower() in _COMMON or len(set(v)) <= 2:
        return 0
    pool = (26 * any(c in string.ascii_lowercase for c in v) + 26 * any(c in string.ascii_uppercase for c in v)
            + 10 * any(c in string.digits for c in v) + 33 * any(not c.isalnum() for c in v))
    bits = len(v) * math.log2(max(pool, 2)) - 2 * sum(a == b for a, b in zip(v, v[1:]))
    return sum(bits >= x for x in (28, 40, 60, 80))


def generate(length: int = 24, symbols: bool = True) -> str:
    length = max(8, min(128, int(length or 24)))
    sets = [string.ascii_lowercase, string.ascii_uppercase, string.digits] + (["!@#$%^&*()-_=+[]{}:,.?"] if symbols else [])
    while True:
        v = "".join(secrets.choice("".join(sets)) for _ in range(length))
        if all(any(c in s for c in v) for s in sets):
            return v


def _name(v: Any, most: int = 200, what: str = "a name") -> str:
    v = " ".join(str(v or "").split())
    if not v or len(v) > most:
        raise VaultError(f"Give it {what} (up to {most} letters).")
    return v


class Vault:
    def __init__(self, home: Path, broadcast: Callable[[dict], Awaitable[None]] | None = None,
                 audit: Callable[..., None] | None = None):
        self.on_forget: Callable[[], None] = lambda: None  # opsvault.py forgets with us
        self.file = home / "vault" / "vault.json"
        self.broadcast, self.audit = broadcast, audit or (lambda *a, **k: None)
        self._key: bytes | None = None
        self._index: dict[str, Any] = {}
        self._used = 0.0
        self._sessions: dict[str, float] = {}   # digest of a window's key -> last used
        self._wrong, self._not_before = 0, 0.0
        self._open_ev = asyncio.Event()
        self.waiting = ""                       # what Alfred needs it open for
        self._tpriv = ec.generate_private_key(ec.SECP256R1())  # ephemeral P-256 key for end-to-end sealed phone biometric unlock
        self._bio_challenges: dict[str, tuple[str, float]] = {}  # challenge_b64 -> (dev_id, expires_mono)
        try:
            self._disk: dict[str, Any] = json.loads(self.file.read_text())
        except FileNotFoundError:
            self._disk = {}

    # ---- the file ----
    def _write(self) -> None:
        self.file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._key:
            self._disk["index"] = _seal(self._key, json.dumps(self._index, ensure_ascii=False).encode(), "alfred-vault|index")
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self._disk, f)
            f.flush()
            os.fsync(f.fileno())
        if self.file.exists():  # the last good one, should a disk fill up or a power cut come
            try:
                os.replace(self.file, self.file.with_suffix(".bak"))
            except OSError:
                pass
        tmp.replace(self.file)

    @property
    def exists(self) -> bool:
        return bool(self._disk.get("wraps"))

    @property
    def unlocked(self) -> bool:
        if self._key and (m := self.lock_minutes) and time.monotonic() - self._used > m * 60:
            self._forget()
        return self._key is not None

    @property
    def lock_minutes(self) -> int:
        mine, most = int(self._disk.get("lock", 60)), company.lock
        return most if most and (not mine or mine > most) else mine

    @property
    def public_key(self) -> str:
        """Where a teammate's Alfred seals a secret for this vault; readable while it's locked."""
        return str(self._disk.get("public") or "")

    def _forget(self) -> None:
        self._key, self._index = None, {}
        self.on_forget()
        self._sessions.clear()
        self._open_ev.clear()

    def _need(self) -> bytes:
        if not self.unlocked:
            raise Locked()
        self._used = time.monotonic()
        return self._key  # type: ignore[return-value]

    # ---- opening ----
    def create(self, master: str) -> dict:
        """A new vault: the window's session and the recovery code, shown once."""
        if self.exists:
            raise VaultError("There is a vault already.")
        self._check_master(master)
        self._key = AESGCM.generate_key(bit_length=256)
        box = X25519PrivateKey.generate()
        self._index = {"folders": {}, "items": {}, "inbox": [], "log": [],
                       "box": b64(box.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())),
                       "mark": b64(os.urandom(32))}
        code = "-".join("".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(5)) for _ in range(6))
        self._disk = {"v": 1, "lock": 60, "wraps": {}, "values": {}, "inbox": [],
                      "public": b64(box.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))}
        self._wrap("master", master)
        self._wrap("recovery", code)
        self._used = time.monotonic()
        self._write()
        self._open_ev.set()
        return {"session": self._session(), "recovery": code}

    @staticmethod
    def _check_master(master: str) -> None:
        if len(master or "") < MIN_MASTER or strength(master) < 2:
            raise VaultError(f"Choose a longer master password: at least {MIN_MASTER} characters, and not an easy one.")

    def _wrap(self, who: str, password: str) -> None:
        salt = os.urandom(16)
        self._disk["wraps"][who] = {"salt": b64(salt), "n": N, "key": _seal(_derive(password, salt), self._key, f"alfred-vault|{who}")}

    def _unwrap(self, who: str, password: str) -> bytes:
        w = self._disk["wraps"][who]
        return _open(_derive(password, unb64(w["salt"]), int(w["n"])), w["key"], f"alfred-vault|{who}")

    def unlock(self, password: str, recovery: bool = False) -> str:
        """The window's session. Slows down after wrong ones."""
        if not self.exists:
            raise VaultError("There is no vault yet.")
        if (left := self._not_before - time.monotonic()) > 0:
            raise VaultError(f"Too many wrong tries. Wait {math.ceil(left)} seconds.")
        if recovery:
            password = re.sub(r"[^A-Z0-9]", "", password.upper())
            password = "-".join(password[i:i + 5] for i in range(0, len(password), 5))
        try:
            key = self._unwrap("recovery" if recovery else "master", password)
            index = json.loads(_open(key, self._disk["index"], "alfred-vault|index"))
        except InvalidTag:
            self._wrong += 1
            if self._wrong >= 5:
                self._not_before = time.monotonic() + min(300, 5 * 2 ** (self._wrong - 5))
            self.audit("vault", "Wrong password for the vault", "high", "denied")
            raise VaultError("That's not the right recovery code." if recovery else "That's not the master password.") from None
        self._wrong, self._key, self._index, self._used = 0, key, index, time.monotonic()
        self._take_inbox()
        self._open_ev.set()
        return self._session()

    def new_master(self, password: str, master: str, recovery: bool = False) -> str:
        session = self.unlock(password, recovery)
        self._check_master(master)
        self._wrap("master", master)
        self._write()
        return session

    # ---- phone biometric unlock (Android BiometricPrompt + iOS Face ID / Touch ID) ----
    def transport_pub(self) -> str:
        """Uncompressed 65-byte P-256 public key for sealing biometric payloads end-to-end."""
        return b64(self._tpriv.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        ))

    def _issue_bio_challenge(self, dev_id: str) -> str:
        now = time.monotonic()
        for k in [c for c, (_, exp) in self._bio_challenges.items() if exp <= now]:
            self._bio_challenges.pop(k, None)
        if len(self._bio_challenges) > 64:
            self._bio_challenges.clear()
        ch = b64(os.urandom(32))
        self._bio_challenges[ch] = (dev_id, now + 120.0)
        return ch

    def open_bio_envelope(self, dev_id: str, env: dict[str, Any]) -> dict[str, Any]:
        """Unseal an ECDH P-256 + HKDF-SHA256 + AES-256-GCM envelope bound to a one-time challenge."""
        ch = str(env.get("challenge") or "").strip()
        pub = str(env.get("pub") or "").strip()
        iv = str(env.get("iv") or "").strip()
        ct = str(env.get("ct") or "").strip()
        if not (ch and pub and iv and ct):
            raise VaultError("Missing encrypted biometric payload.")
        entry = self._bio_challenges.pop(ch, None)
        if not entry or entry[0] != dev_id or time.monotonic() > entry[1]:
            raise VaultError("Biometric unlock challenge expired. Try again.")
        try:
            ch_bytes = unb64(ch)
            c_pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(pub))
            shared = self._tpriv.exchange(ec.ECDH(), c_pub)
            aes_key = HKDF(algorithm=hashes.SHA256(), length=32, salt=ch_bytes, info=b"alfred-vault-bio-v1").derive(shared)
            plain = AESGCM(aes_key).decrypt(unb64(iv), unb64(ct), ch_bytes)
            data = json.loads(plain.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not a dict")
            return data
        except (ValueError, InvalidTag, KeyError) as exc:
            raise VaultError("Could not decrypt biometric payload. Try again.") from exc

    @staticmethod
    def _bio_kdf(bio_key_raw: bytes, salt: bytes, dev_id: str) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=f"alfred-vault|bio|{dev_id}".encode()).derive(bio_key_raw)

    def bio_devices(self) -> list[dict[str, Any]]:
        wraps = self._disk.get("bio_wraps") or {}
        return [{"id": did, "name": str(w.get("name") or did), "created": float(w.get("created") or 0)}
                for did, w in wraps.items() if isinstance(w, dict)]

    def bio_status(self, dev_id: str) -> dict[str, Any]:
        wraps = self._disk.get("bio_wraps") or {}
        return {
            "exists": self.exists,
            "unlocked": self.unlocked,
            "need": self.waiting,
            "enrolled": bool(dev_id and dev_id in wraps),
            "devices": self.bio_devices(),
            "transport_pub": self.transport_pub(),
            "challenge": self._issue_bio_challenge(dev_id),
        }

    def bio_enroll(self, dev_id: str, dev_name: str, bio_key_b64: str, password: str = "", session: str = "") -> str:
        """Bind a hardware-protected 32-byte device biometric secret to this vault."""
        if not self.exists:
            raise VaultError("Create the vault first before enabling biometric unlock.")
        if not dev_id:
            raise VaultError("Unknown device.")
        try:
            raw = unb64(bio_key_b64.strip())
        except Exception:
            raise VaultError("Invalid biometric key.") from None
        if len(raw) < 32:
            raise VaultError("Biometric key must be at least 256 bits.")
        # Require proof of ownership: either an active vault session OR the master password.
        if session:
            self.check(session)
            sess = session
        elif password:
            sess = self.unlock(password)
        else:
            raise VaultError("Enter your master password once to enable biometric unlock on this device.")
        salt = os.urandom(16)
        wrap_key = self._bio_kdf(raw, salt, dev_id)
        wraps = self._disk.setdefault("bio_wraps", {})
        wraps[dev_id] = {
            "name": str(dev_name or dev_id)[:80],
            "created": time.time(),
            "salt": b64(salt),
            "key": _seal(wrap_key, self._key, f"alfred-vault|bio|{dev_id}"),
        }
        self._write()
        self.audit("vault_bio_enroll", f"Enabled biometric unlock for {dev_name or dev_id}", "high", "ok", dev_name or dev_id)
        return sess

    def bio_unlock(self, dev_id: str, bio_key_b64: str) -> str:
        """Unlock the vault using a device's enrolled hardware biometric secret."""
        if not self.exists:
            raise VaultError("There is no vault yet.")
        if (left := self._not_before - time.monotonic()) > 0:
            raise VaultError(f"Too many wrong tries. Wait {math.ceil(left)} seconds.")
        wraps = self._disk.get("bio_wraps") or {}
        w = wraps.get(dev_id)
        if not isinstance(w, dict):
            raise VaultError("Biometric unlock isn't enabled on this phone yet. Enable it in Vault settings.")
        try:
            raw = unb64(bio_key_b64.strip())
            wrap_key = self._bio_kdf(raw, unb64(w["salt"]), dev_id)
            key = _open(wrap_key, w["key"], f"alfred-vault|bio|{dev_id}")
            index = json.loads(_open(key, self._disk["index"], "alfred-vault|index"))
        except (InvalidTag, ValueError, KeyError):
            self._wrong += 1
            if self._wrong >= 5:
                self._not_before = time.monotonic() + min(300, 5 * 2 ** (self._wrong - 5))
            self.audit("vault_bio_unlock", f"Invalid biometric key from {dev_id}", "high", "denied")
            raise VaultError("Biometric key didn't match this vault. Re-enable biometric unlock with your master password.") from None
        self._wrong, self._key, self._index, self._used = 0, key, index, time.monotonic()
        self._take_inbox()
        self._open_ev.set()
        self.audit("vault_bio_unlock", f"Unlocked vault via biometrics ({w.get('name') or dev_id})", "high", "ok", str(w.get("name") or dev_id))
        return self._session()

    def bio_revoke(self, dev_id: str) -> bool:
        wraps = self._disk.get("bio_wraps")
        if not isinstance(wraps, dict) or dev_id not in wraps:
            return False
        name = str(wraps[dev_id].get("name") or dev_id)
        wraps.pop(dev_id, None)
        self._write()
        self.audit("vault_bio_revoke", f"Removed biometric unlock for {name}", "high", "ok")
        return True

    def lock(self) -> None:
        self._forget()

    def set_lock(self, minutes: int) -> None:
        if minutes not in LOCKS:
            raise VaultError("Choose one of the times.")
        if company.lock and (not minutes or minutes > company.lock):
            raise VaultError(f"{company.name} allows {company.lock} minutes at most.")
        self._need()
        self._disk["lock"] = minutes
        self._write()

    def _session(self) -> str:
        s = secrets.token_urlsafe(32)
        self._sessions[hashlib.sha256(s.encode()).hexdigest()] = time.monotonic()
        return s

    def check(self, session: str | None) -> None:
        """This window was given the master password. Alfred's own shell never was, so it can't read values over the API."""
        if not self.unlocked or hashlib.sha256((session or "").encode()).hexdigest() not in self._sessions:
            raise Locked()
        self._used = time.monotonic()

    async def wait_open(self, need: str) -> bool:
        """Ask the person to unlock it and wait. True once it's open."""
        if self.unlocked:
            return True
        if not self.exists:
            raise VaultError("There is no vault yet. The person makes one in Alfred's menu, under Vault.")
        self.waiting = need
        await self._tell()
        try:
            await asyncio.wait_for(self._open_ev.wait(), UNLOCK_WAIT)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            self.waiting = ""
            await self._tell()

    async def _tell(self) -> None:
        if self.broadcast:
            await self.broadcast({"type": "vault", "unlocked": self.unlocked, "need": self.waiting})

    # ---- values ----
    @staticmethod
    def _aad(item: str, field: str, version: int) -> str:
        return f"alfred-vault|item:{item}|field:{field}|v:{version}"

    def _put(self, item: str, field: str, version: int, value: str) -> None:
        dek = AESGCM.generate_key(bit_length=256)
        aad = self._aad(item, field, version)
        self._disk["values"][f"{item}/{field}/{version}"] = {"c": _seal(dek, value.encode(), aad), "k": _seal(self._key, dek, aad + "|dek")}

    def _get(self, item: str, field: str, version: int) -> str:
        try:
            v = self._disk["values"][f"{item}/{field}/{version}"]
            aad = self._aad(item, field, version)
            return _open(_open(self._key, v["k"], aad + "|dek"), v["c"], aad).decode()
        except (KeyError, InvalidTag, ValueError):
            raise VaultError("This value can't be read: the vault file was changed or damaged.") from None

    def _print(self, value: str) -> str:
        """Tells equal values apart without keeping them: for "used twice"."""
        return hmac.new(unb64(self._index["mark"]), value.encode(), hashlib.sha256).hexdigest()[:32]

    # ---- items ----
    def _item(self, iid: str) -> dict:
        self._need()
        it = self._index["items"].get(str(iid))
        if not it:
            raise VaultError("That item isn't in the vault.")
        return it

    def _due(self, it: dict) -> bool:
        return bool(it.get("rotate")) and time.time() > it["rotated"] + it["rotate"] * 86400

    def _public(self, it: dict) -> dict:
        return {**{k: it[k] for k in ("id", "name", "kind", "folder", "tags", "alfred", "critical", "rotate", "created", "updated", "rotated")},
                "from": it.get("from", ""), "deleted": it.get("deleted", 0), "due": self._due(it),
                "fields": [{"name": f["name"], "label": f["label"], "secret": f["secret"], "value": "" if f["secret"] else f["value"],
                            "set": bool(f.get("version")) if f["secret"] else bool(f["value"]), "strength": f.get("strength"),
                            "versions": [{"v": v["v"], "at": v["at"]} for v in reversed(f.get("versions", []))]} for f in it["fields"]]}

    def public(self) -> dict:
        d: dict[str, Any] = {"exists": self.exists, "unlocked": self.unlocked, "lock": self.lock_minutes, "need": self.waiting,
                             "bio_devices": self.bio_devices(),
                             "kinds": {k: {"label": v[0], "fields": [{"name": n, "label": lb, "secret": s} for n, lb, s in v[1]]} for k, v in KINDS.items()}}
        if self.unlocked:
            items = sorted(self._index["items"].values(), key=lambda i: i["name"].lower())
            d |= {"items": [self._public(i) for i in items if not i.get("deleted")], "trash": [self._public(i) for i in items if i.get("deleted")],
                  "folders": sorted({i["folder"] for i in items if i["folder"] and not i.get("deleted")} | set(self._index["folders"])),
                  "inbox": [{k: m[k] for k in ("id", "who", "at", "name", "kind")} for m in self._index["inbox"]],
                  "log": self._index["log"][-100:][::-1], "health": self.health()}
        return d

    def _log(self, what: str, it: dict | None = None, field: str = "", by: str = "you") -> None:
        self._index["log"] = [*self._index["log"], {"at": time.time(), "what": what, "item": it["name"] if it else "", "field": field, "by": by}][-1000:]

    def save(self, d: dict, by: str = "you") -> dict:
        """Make or change an item. A secret field without a value keeps the one it has."""
        self._need()
        now, old = time.time(), self._index["items"].get(str(d.get("id") or ""))
        if d.get("id") and not old:
            raise VaultError("That item isn't in the vault.")
        kind = d.get("kind") or (old or {}).get("kind") or "login"
        if kind not in KINDS:
            raise VaultError("I don't know that kind of item.")
        if not old and len(self._index["items"]) >= MAX_ITEMS:
            raise VaultError("The vault is full.")
        use = d.get("alfred", (old or {}).get("alfred", "ask"))
        if use not in USES:
            raise VaultError("Alfred may ask, use it freely, or never use it.")
        rotate = max(0, min(3650, int(d.get("rotate", (old or {}).get("rotate", 0)) or 0)))
        name = _name(d.get("name", (old or {}).get("name")))
        folder = "/".join(x for x in (" ".join(p.split()) for p in str(d.get("folder", (old or {}).get("folder", ""))).split("/")) if x)[:200]
        same = [i for i in self._index["items"].values() if i is not old and not i.get("deleted") and (i["name"].lower(), i["folder"].lower()) == (name.lower(), folder.lower())]
        if same:
            raise VaultError(f"There's already an item called \"{name}\" there.")
        before = {f["name"]: f for f in (old or {}).get("fields", [])}
        rows, seen = [], set()
        for f in (d.get("fields") if d.get("fields") is not None else [{"name": n} for n in before] or [])[:40]:
            fname = re.sub(r"[^a-z0-9_]+", "_", str(f.get("name") or f.get("label") or "").lower()).strip("_")[:64]
            if not fname or fname in seen:
                raise VaultError("Every field needs a name of its own.")
            seen.add(fname)
            was = before.get(fname, {})
            known = {n: (lb, s) for n, lb, s in KINDS[kind][1]}.get(fname, (fname.replace("_", " ").capitalize(), True))
            secret = bool(f.get("secret", was.get("secret", known[1])))
            value = f.get("value")
            if value is not None and len(str(value).encode()) > MAX_VALUE:
                raise VaultError("That value is too long.")
            row = {"name": fname, "label": " ".join(str(f.get("label") or was.get("label") or known[0]).split())[:80], "secret": secret}
            rows.append((row, was, secret, value))
        iid = old["id"] if old else "i" + secrets.token_hex(8)
        fields, changed = [], False
        for row, was, secret, value in rows:  # everything was checked: from here on it's written
            if secret:
                row |= {k: was[k] for k in ("version", "versions", "print", "strength") if k in was} if was.get("secret") else {}
                if value is None and was and not was.get("secret"):
                    value = was["value"]  # a plain field that becomes a secret one
                if value and not (row.get("version") and row.get("print") == self._print(str(value))):
                    v = int(row.get("version") or 0) + 1
                    self._put(iid, row["name"], v, str(value))
                    keep = [*row.get("versions", []), {"v": v, "at": now}]
                    for gone in keep[:-KEEP_VERSIONS]:
                        self._disk["values"].pop(f"{iid}/{row['name']}/{gone['v']}", None)
                    row |= {"version": v, "versions": keep[-KEEP_VERSIONS:], "print": self._print(str(value)), "strength": strength(str(value))}
                    changed = True
            else:
                row["value"] = str(value if value is not None else was.get("value", "") if not was.get("secret") else "")
            fields.append(row)
        for gone in set(before) - {f["name"] for f in fields}:
            self._drop_values(iid, gone)
        it = {"id": iid, "name": name, "kind": kind, "folder": folder, "alfred": use, "critical": bool(d.get("critical", (old or {}).get("critical", False))),
              "tags": [" ".join(str(t).split())[:40] for t in (d.get("tags", (old or {}).get("tags", [])) or []) if str(t).strip()][:20],
              "rotate": rotate, "created": (old or {}).get("created", now), "updated": now, "from": (old or {}).get("from", d.get("from", "")),
              "rotated": now if changed or not old else old["rotated"], "fields": fields}
        self._index["items"][iid] = it
        self._log("Changed" if old else "Added", it, by=by)
        self._write()
        return self._public(it)

    def _drop_values(self, iid: str, field: str = "") -> None:
        for k in [k for k in self._disk["values"] if k.startswith(f"{iid}/{field}/" if field else f"{iid}/")]:
            del self._disk["values"][k]

    def delete(self, iid: str, forever: bool = False) -> None:
        it = self._item(iid)
        if forever and it.get("deleted"):
            self._drop_values(iid)
            del self._index["items"][iid]
        else:
            it["deleted"] = time.time()
        self._log("Deleted for good" if forever else "Moved to the trash", it)
        self._write()

    def undelete(self, iid: str) -> None:
        it = self._item(iid)
        it["deleted"] = 0
        self._log("Taken out of the trash", it)
        self._write()

    def reveal(self, iid: str, field: str, version: int = 0, by: str = "you", why: str = "Shown") -> str:
        it = self._item(iid)
        f = next((f for f in it["fields"] if f["name"] == field), None)
        if not f:
            raise VaultError(f"\"{it['name']}\" has no field called {field}.")
        if not f["secret"]:
            return f["value"]
        if not f.get("version"):
            raise VaultError(f"{f['label']} of \"{it['name']}\" is empty.")
        v = int(version or f["version"])
        if v not in [x["v"] for x in f["versions"]]:
            raise VaultError("That version is gone.")
        value = self._get(it["id"], field, v)
        self._log(why, it, field, by)
        self._write()
        return value

    def restore(self, iid: str, field: str, version: int) -> dict:
        value = self.reveal(iid, field, version, why="Went back to an older value")
        it = self._item(iid)
        return self.save({"id": iid, "fields": [{"name": f["name"], "label": f["label"], "secret": f["secret"],
                                                  **({"value": value} if f["name"] == field else {})} for f in it["fields"]]})

    def health(self) -> dict:
        """What deserves attention: weak, used twice, or due for a change. Item ids only."""
        by: dict[str, list[str]] = {}
        weak, due = [], []
        for it in self._index["items"].values():
            if it.get("deleted"):
                continue
            if self._due(it):
                due.append(it["id"])
            for f in it["fields"]:
                if f["secret"] and f.get("version") and re.search(r"pass|pin|secret", f["name"]):
                    by.setdefault(f["print"], []).append(it["id"])
                    if f["strength"] < 2:
                        weak.append(it["id"])
        return {"weak": sorted(set(weak)), "reused": sorted({i for ids in by.values() if len(set(ids)) > 1 for i in ids}), "due": due}

    # ---- Alfred ----
    def find(self, query: str = "") -> list[dict]:
        """For the brains: names and plain fields, never a value."""
        self._need()
        words = query.lower().split()
        out = []
        for it in sorted(self._index["items"].values(), key=lambda i: i["name"].lower()):
            text = " ".join([it["name"], it["folder"], KINDS[it["kind"]][0], *it["tags"], *(f["value"] for f in it["fields"] if not f["secret"])]).lower()
            if not it.get("deleted") and it["alfred"] != "never" and all(w in text for w in words):
                out.append({"item": f"{it['folder']}/{it['name']}" if it["folder"] else it["name"], "kind": it["kind"], "use": it["alfred"],
                            "fields": {f["name"]: "(secret)" if f["secret"] else f["value"][:200] for f in it["fields"] if f["secret"] or f["value"]}})
        return out

    def named(self, ref: str) -> tuple[dict, str]:
        """"Folder/Item" or "Folder/Item/field" as a brain writes it: (item, field)."""
        self._need()
        ref = str(ref or "").strip().strip("/").lower()
        live = [i for i in self._index["items"].values() if not i.get("deleted") and i["alfred"] != "never"]
        for full in (True, False):
            hits = []
            for it in live:
                path = (f"{it['folder']}/{it['name']}" if it["folder"] and full else it["name"]).lower()
                if ref == path:
                    hits.append((it, next((f["name"] for f in it["fields"] if f["secret"]), it["fields"][0]["name"] if it["fields"] else "")))
                elif ref.startswith(path + "/") and ref[len(path) + 1:] in [f["name"] for f in it["fields"]]:
                    hits.append((it, ref[len(path) + 1:]))
            if len(hits) == 1:
                return hits[0]
            if hits:
                raise VaultError(f"More than one item is called \"{ref}\". Write it with its folder.")
        raise VaultError(f"There's no item \"{ref}\" that Alfred may use. vault_find lists them.")

    def use(self, ref: str, why: str) -> str:
        it, field = self.named(ref)
        return self.reveal(it["id"], field, by="Alfred", why=why)

    # ---- the crew ----
    def pack(self, iid: str, box: str, me: str, them: str) -> str:
        """An item sealed for a teammate's vault: only that vault can open it, not even our own queue or theirs."""
        it = self._item(iid)
        d = {"name": it["name"], "kind": it["kind"], "fields": [
            {"name": f["name"], "label": f["label"], "secret": f["secret"],
             "value": (self._get(iid, f["name"], f["version"]) if f.get("version") else "") if f["secret"] else f["value"]} for f in it["fields"]]}
        eph = X25519PrivateKey.generate()
        pub = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        key = self._shared(eph, unb64(box), pub, unb64(box))
        self._log("Shared", it, by="you")
        self._write()
        return b64(pub) + "." + _seal(key, json.dumps(d).encode(), f"alfred-vault|share|{me}|{them}")

    @staticmethod
    def _shared(priv: X25519PrivateKey, other: bytes, a: bytes, b: bytes) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=a + b, info=b"alfred-vault-share").derive(priv.exchange(X25519PublicKey.from_public_bytes(other)))

    def receive(self, blob: str, pid: str, who: str, me: str) -> None:
        """Works while locked: it stays sealed until the next unlock."""
        if not self.exists:
            raise VaultError("No vault")
        if len(blob) > 400_000 or len(self._disk["inbox"]) >= 50:
            raise VaultError("Too much")
        self._disk["inbox"].append({"blob": blob, "pid": pid, "who": who, "me": me, "at": time.time()})
        self._write()
        if self.unlocked:
            self._take_inbox()

    def _take_inbox(self) -> None:
        waiting, self._disk["inbox"] = self._disk.get("inbox", []), []
        if not waiting:
            return
        box = X25519PrivateKey.from_private_bytes(unb64(self._index["box"]))
        mine = unb64(self._disk["public"])
        for m in waiting:
            try:
                pub, body = m["blob"].split(".", 1)
                d = json.loads(_open(self._shared(box, unb64(pub), unb64(pub), mine), body, f"alfred-vault|share|{m['pid']}|{m['me']}"))
                iid = "m" + secrets.token_hex(8)
                item = {"name": _name(d["name"]), "kind": d["kind"] if d["kind"] in KINDS else "generic",
                        "fields": [{"name": str(f["name"])[:64], "label": str(f["label"])[:80], "secret": bool(f["secret"]), "value": str(f["value"])} for f in d["fields"][:40]]}
                self._put(iid, "all", 1, json.dumps(item))
                self._index["inbox"].append({"id": iid, "who": m["who"], "at": m["at"], "name": item["name"], "kind": item["kind"]})
            except (InvalidTag, ValueError, KeyError, TypeError) as e:
                print(f"[alfred vault] couldn't open what {m.get('who')} sent: {type(e).__name__}", flush=True)
        self._write()

    def answer(self, mid: str, keep: bool, folder: str = "") -> dict | None:
        self._need()
        m = next((m for m in self._index["inbox"] if m["id"] == mid), None)
        if not m:
            raise VaultError("That's gone.")
        got = None
        if keep:
            d = json.loads(self._get(mid, "all", 1))
            taken = {(i["name"].lower(), i["folder"].lower()) for i in self._index["items"].values() if not i.get("deleted")}
            name, n = d["name"], 2
            while (name.lower(), folder.lower()) in taken:
                name, n = f"{d['name']} ({n})", n + 1
            got = self.save({**d, "name": name, "folder": folder, "from": m["who"]})
        self._index["inbox"].remove(m)
        self._drop_values(mid)
        self._write()
        return got


def hide(text: str, values: list[str]) -> str:
    """Take secret values, and their usual disguises, out of something a brain will read."""
    for v in sorted({x for x in values if x}, key=len, reverse=True):
        raw = v.encode()
        forms = {v, v.strip(), json.dumps(v)[1:-1], urllib.parse.quote(v, safe=""), urllib.parse.quote_plus(v), raw.hex(), v[::-1]}
        for lead in range(3):  # base64 looks different by where the value starts
            e = base64.b64encode(b"\0" * lead + raw).decode().rstrip("=")
            e = e[[0, 2, 3][lead]:len(e) - (1 if len(raw + b"\0" * lead) % 3 else 0)]
            forms |= {e, e.replace("+", "-").replace("/", "_")} if len(e) >= 6 else set()
        forms |= {ln for ln in v.splitlines() if len(ln) >= 12} if "\n" in v else set()
        for f in sorted((f for f in forms if len(f) >= 3), key=len, reverse=True):
            text = text.replace(f, "[hidden]")
    return text
