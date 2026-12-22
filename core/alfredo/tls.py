"""HTTPS for the iPhone: Alfred's own small certificate authority, trusted once on the phone.

Safari gives a page the microphone, and iOS lets a Home Screen web app get push notifications, only on
a secure origin. Alfred lives on a private address (VPN or home network), where no public certificate
can be had, so it makes its own:

  ~/.config/alfredo/tls/ca.crt, ca.key   "Alfred on <host>" root, 10 years. Name-constrained: it can only
                                         vouch for private addresses (10/8, 172.16/12, 192.168/16,
                                         100.64/10, 127/8) and this computer's own names, so even a stolen
                                         key can't fake a real website to the phone.
  ~/.config/alfredo/tls/server.crt, .key this computer's addresses and names, 800 days (iOS takes at most
                                         825), renewed when an address changes or it nears its end.

The phone installs ca.crt as a profile (/alfred.mobileconfig) and turns on full trust for it once.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import os
import plistlib
import socket
import uuid
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PRIVATE_NETS = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8"]
SERVER_DAYS = 800
RENEW_DAYS = 30


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _write(path: Path, data: bytes, private: bool = False) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    tmp.replace(path)


def _key_pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


class TLS:
    def __init__(self, home: Path, host: str | None = None):
        self.dir = home / "tls"
        self.host = (host or socket.gethostname()).split(".")[0].lower()
        self.ca_crt, self.ca_key = self.dir / "ca.crt", self.dir / "ca.key"
        self.crt, self.key = self.dir / "server.crt", self.dir / "server.key"

    def names(self) -> list[str]:
        return sorted({"localhost", self.host, f"{self.host}.local"})

    # ---- the authority ----
    def _ca(self):
        if self.ca_crt.exists() and self.ca_key.exists():
            cert = x509.load_pem_x509_certificate(self.ca_crt.read_bytes())
            key = serialization.load_pem_private_key(self.ca_key.read_bytes(), None)
            return cert, key
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Alfred on {self.host}"),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Alfred")])
        permitted = [x509.IPAddress(ipaddress.ip_network(n)) for n in PRIVATE_NETS] + \
                    [x509.DNSName(n) for n in self.names()]
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(_now() - dt.timedelta(days=1)).not_valid_after(_now() + dt.timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                             key_encipherment=False, data_encipherment=False, key_agreement=False,
                                             encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .sign(key, hashes.SHA256()))
        _write(self.ca_key, _key_pem(key), private=True)
        _write(self.ca_crt, cert.public_bytes(serialization.Encoding.PEM))
        return cert, key

    # ---- this computer's certificate ----
    def ensure(self, addresses: list[str]) -> tuple[Path, Path]:
        """Make or renew the server certificate so it covers these addresses. Returns (cert, key) paths."""
        ips = sorted({a for a in [*addresses, "127.0.0.1"] if _private(a)})
        if self.crt.exists() and self.key.exists() and self._covers(ips):
            return self.crt, self.key
        ca, ca_key = self._ca()
        key = ec.generate_private_key(ec.SECP256R1())
        alt = [x509.DNSName(n) for n in self.names()] + [x509.IPAddress(ipaddress.ip_address(a)) for a in ips]
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, self.host)]))
                .issuer_name(ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(_now() - dt.timedelta(days=1)).not_valid_after(_now() + dt.timedelta(days=SERVER_DAYS))
                .add_extension(x509.SubjectAlternativeName(alt), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=False, content_commitment=False,
                                             data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                             crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                .sign(ca_key, hashes.SHA256()))
        _write(self.key, _key_pem(key), private=True)
        _write(self.crt, cert.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM))
        return self.crt, self.key

    def _covers(self, ips: list[str]) -> bool:
        try:
            cert = x509.load_pem_x509_certificate(self.crt.read_bytes())
            have = {str(a) for a in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                    .get_values_for_type(x509.IPAddress)}
        except (OSError, ValueError, x509.ExtensionNotFound):
            return False
        return set(ips) <= have and cert.not_valid_after_utc - _now() > dt.timedelta(days=RENEW_DAYS)

    # ---- what the phone installs ----
    def mobileconfig(self) -> bytes:
        """An iOS profile holding the root certificate (Settings installs it; then trust it in About)."""
        ca, _ = self._ca()
        der = ca.public_bytes(serialization.Encoding.DER)
        ident = f"app.alfredo.ca.{self.host}"
        payload = {"PayloadType": "com.apple.security.root", "PayloadVersion": 1, "PayloadContent": der,
                   "PayloadIdentifier": ident + ".cert", "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_DNS, ident + ".cert")).upper(),
                   "PayloadDisplayName": f"Alfred on {self.host}", "PayloadCertificateFileName": "alfred-ca.cer"}
        profile = {"PayloadType": "Configuration", "PayloadVersion": 1, "PayloadContent": [payload],
                   "PayloadIdentifier": ident, "PayloadUUID": str(uuid.uuid5(uuid.NAMESPACE_DNS, ident)).upper(),
                   "PayloadDisplayName": f"Alfred on {self.host}",
                   "PayloadDescription": "Lets this iPhone talk to Alfred on your computer securely, so the microphone and "
                                         "notifications work. It only covers private network addresses.",
                   "PayloadOrganization": "Alfred", "PayloadRemovalDisallowed": False}
        return plistlib.dumps(profile)


def _private(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and any(a in ipaddress.ip_network(n) for n in PRIVATE_NETS)
