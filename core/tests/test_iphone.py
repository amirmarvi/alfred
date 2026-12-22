"""The iPhone web app: Alfred's own HTTPS certificate (tls.py) and Web Push (webpush.py)."""
import ipaddress
import json
import os
import plistlib
import sys
import tempfile
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alfredo import webpush  # noqa: E402
from alfredo.tls import TLS  # noqa: E402
from alfredo.webpush import Push, b64u, encrypt, unb64u  # noqa: E402


# ---- the certificate ----
def test_certificate_covers_this_computer_and_only_private_names(tmp_path):
    t = TLS(tmp_path, host="cave")
    crt, key = t.ensure(["192.168.100.5", "8.8.8.8", "fe80::1", "10.0.0.2"])
    certs = x509.load_pem_x509_certificates(crt.read_bytes())
    server, ca = certs[0], certs[1]
    server.verify_directly_issued_by(ca)
    alt = server.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert sorted(map(str, alt.get_values_for_type(x509.IPAddress))) == ["10.0.0.2", "127.0.0.1", "192.168.100.5"]  # no public IP
    assert set(alt.get_values_for_type(x509.DNSName)) == {"cave", "cave.local", "localhost"}
    assert (server.not_valid_after_utc - server.not_valid_before_utc).days <= 825  # iOS's limit
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert nc.critical and ipaddress.ip_network("192.168.0.0/16") in [s.value for s in nc.value.permitted_subtrees
                                                                      if isinstance(s, x509.IPAddress)]
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    assert oct(os.stat(key).st_mode)[-3:] == "600" and oct(os.stat(t.ca_key).st_mode)[-3:] == "600"


def test_certificate_is_kept_until_an_address_changes(tmp_path):
    t = TLS(tmp_path, host="cave")
    t.ensure(["192.168.100.5"])
    first = t.crt.read_bytes()
    t.ensure(["192.168.100.5"])
    assert t.crt.read_bytes() == first
    ca_before = t.ca_crt.read_bytes()
    t.ensure(["192.168.100.5", "10.8.0.3"])  # a new VPN address: new server cert, same authority
    assert t.crt.read_bytes() != first and t.ca_crt.read_bytes() == ca_before


def test_profile_holds_the_root_certificate(tmp_path):
    t = TLS(tmp_path, host="cave")
    p = plistlib.loads(t.mobileconfig())
    inner = p["PayloadContent"][0]
    assert p["PayloadType"] == "Configuration" and inner["PayloadType"] == "com.apple.security.root"
    assert x509.load_der_x509_certificate(inner["PayloadContent"]).subject == \
        x509.load_pem_x509_certificate(t.ca_crt.read_bytes()).subject
    assert b"BEGIN" not in t.mobileconfig() and b"PRIVATE" not in t.mobileconfig()  # only the public certificate


# ---- push ----
def test_encryption_matches_rfc8291():
    """The worked example in RFC 8291, appendix A, byte for byte."""
    sender = ec.derive_private_key(int.from_bytes(unb64u("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
    body = encrypt("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                   "BTBZMqHH6r4Tts7J_aSIgg", b"When I grow up, I want to be a watermelon",
                   salt=unb64u("DGv6ra1nlYgDCS1FRnbzlw"), sender=sender)
    assert b64u(body) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6Tlz"
                          "AC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def _subscription():
    ua = ec.generate_private_key(ec.SECP256R1())
    p256 = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": "https://web.push.apple.com/QGxyz", "keys": {"p256dh": b64u(p256), "auth": b64u(os.urandom(16))}}


def test_only_real_push_services(tmp_path):
    p = Push(tmp_path)
    for bad in ("http://web.push.apple.com/x", "https://127.0.0.1/x", "https://evil.example/web.push.apple.com",
                "https://web.push.apple.com.evil.example/x"):
        with pytest.raises(ValueError):
            p.subscribe("dev1", {**_subscription(), "endpoint": bad})
    with pytest.raises(ValueError):
        p.subscribe("dev1", {**_subscription(), "keys": {"p256dh": "short", "auth": "x"}})
    p.subscribe("dev1", _subscription())
    assert p.devices() == {"dev1"}
    assert oct(os.stat(p.file).st_mode)[-3:] == "600"


def test_sending_signs_encrypts_and_forgets_dead_subscriptions(tmp_path, monkeypatch):
    p = Push(tmp_path)
    p.subscribe("phone", _subscription())
    p.subscribe("ipad", {**_subscription(), "endpoint": "https://web.push.apple.com/gone"})
    p.subscribe("looking", {**_subscription(), "endpoint": "https://web.push.apple.com/looking"})
    sent = []

    class Resp:
        status = 201
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def urlopen(req, timeout):
        sent.append(req)
        if req.full_url.endswith("/gone"):
            raise webpush.urllib.error.HTTPError(req.full_url, 410, "Gone", {}, None)
        return Resp()
    monkeypatch.setattr(webpush.urllib.request, "urlopen", urlopen)
    n = p.notify({"type": "approval", "id": "a1", "title": "Restart nginx", "detail": "systemctl restart nginx", "risk": "normal"},
                 skip={"looking"})
    assert n == 1 and len(sent) == 2  # the device looking at Alfred gets nothing
    assert p.devices() == {"phone", "looking"}  # the 410 one is forgotten
    req = sent[0]
    assert req.get_header("Content-encoding") == "aes128gcm" and req.get_header("Urgency") == "high"
    t, k = req.get_header("Authorization").removeprefix("vapid t=").split(", k=")
    head, claims, sig = t.split(".")
    assert json.loads(unb64u(claims))["aud"] == "https://web.push.apple.com"
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64u(k))
    raw = unb64u(sig)
    pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if the signature is wrong
    assert k == p.public_key()


def test_what_notifies():
    pf = webpush.payload_for
    assert pf({"type": "turn_end", "text": "  "}) is None
    assert pf({"type": "turn_end", "text": "All pods up."})["body"] == "All pods up."
    assert pf({"type": "reminder", "id": "r", "text": "Call mum", "phone": False}) is None  # rings only on a computer
    assert pf({"type": "reminder", "id": "r", "text": "Call mum", "phone": True})["title"] == "Reminder"
    assert pf({"type": "approval", "id": "a", "title": "Delete pod", "detail": "kubectl delete", "risk": "high"})["body"].startswith("Open Alfred and hold")
    assert pf({"type": "approval_closed", "id": "a"}) is None
    assert pf({"type": "alert", "level": "bad", "text": "Disk full"})["title"] == "Something's wrong"


# ---- served to the phone ----
@pytest.fixture(scope="module")
def client():
    os.environ.setdefault("ALFREDO_HOME", tempfile.mkdtemp(prefix="alfredo-test-"))
    from fastapi.testclient import TestClient
    from alfredo import server
    c = TestClient(server.app)
    token = server.auth.redeem(server.auth.new_code(), "test iphone")
    return c, token


def test_iphone_files_are_served(client):
    c, token = client
    r = c.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
    assert r.json()["display"] == "standalone"
    assert c.get("/sw.js").status_code == 200
    assert c.get("/icons/apple-touch-icon.png").headers["content-type"] == "image/png"
    assert "Add to Home Screen" in c.get("/iphone.html").text
    prof = c.get("/alfred.mobileconfig")
    assert prof.headers["content-type"] == "application/x-apple-aspen-config"
    assert plistlib.loads(prof.content)["PayloadType"] == "Configuration"


def test_push_endpoints_need_a_paired_device(client):
    c, token = client
    assert c.get("/api/push/key").status_code == 401
    h = {"Authorization": f"Bearer {token}"}
    key = c.get("/api/push/key", headers=h).json()["key"]
    assert len(unb64u(key)) == 65
    assert c.post("/api/push/subscribe", headers=h, json={"subscription": {"endpoint": "https://10.0.0.1/x"}}).status_code == 400
    assert c.post("/api/push/subscribe", headers=h, json={"subscription": _subscription()}).json() == {"ok": True}
    assert c.post("/api/push/unsubscribe", headers=h, json={}).json() == {"ok": True}
