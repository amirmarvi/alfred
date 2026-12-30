"""How Alfred talks to a company's own servers (board.py, mattermost.py, opsvault.py).

A token goes to the address it's for and never follows a redirect. Certificates are trusted when this computer trusts them,
when they're public (an installed Alfred's own Python may come with an empty list, so certifi's is added), or when the
company's `ca_file` signed them; checking is never turned off. The usual proxy settings of the computer are followed.
"""
from __future__ import annotations

import os
import ssl
import urllib.request

from .company import company


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_kept: tuple = (None, None, None)


def context() -> ssl.SSLContext:
    return _ready()[0]


def _ready() -> tuple:
    global _kept
    ca = company.ca_file
    try:
        stamp = (ca, os.stat(ca).st_mtime_ns if ca else 0)
    except OSError:
        stamp = (ca, -1)
    if _kept[2] != stamp:
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx.load_verify_locations(cafile=certifi.where())
        except (ImportError, OSError):
            pass
        if ca:
            ctx.load_verify_locations(cafile=ca)  # OSError: said by why()
            ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT  # many companies' own authorities miss an extension; the signature still counts
        _kept = (ctx, urllib.request.build_opener(_Stay, urllib.request.HTTPSHandler(context=ctx)), stamp)
    return _kept


def open(req: urllib.request.Request, timeout: float = 20):  # noqa: A001  net.open reads as what it is
    return _ready()[1].open(req, timeout=timeout)


def why(e: BaseException) -> str:
    """The reason, in words a person can pass on."""
    r = getattr(e, "reason", e)
    if isinstance(r, ssl.SSLCertVerificationError):
        return f"this computer doesn't trust its certificate: {r.verify_message or 'unknown issuer'}. If your company has its own certificate authority, your administrator can add it to Alfred's company settings"
    if company.ca_file and isinstance(r, OSError) and (isinstance(r, ssl.SSLError) or r.errno == 2):
        return f"the company's certificate file {company.ca_file} can't be used"
    return str(r)
