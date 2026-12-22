import asyncio
import contextlib
import os
import sys
from urllib.parse import urlparse

import uvicorn

from .server import HOME, PORT, _addresses, app
from .tls import TLS

HTTPS_PORT = int(os.environ.get("ALFREDO_HTTPS_PORT", "47943"))  # the iPhone's door (tls.py); 0 turns it off


class Quiet(uvicorn.Server):
    """The second server: the first one owns the signals and the app's startup and shutdown."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield

    def install_signal_handlers(self) -> None:  # older uvicorn
        pass


async def main() -> None:
    http = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="warning", ws_ping_interval=20))
    https = None
    if HTTPS_PORT:
        try:
            ips = [urlparse(a).hostname or "" for a in _addresses()]  # _addresses() gives http://ip:port
            cert, key = TLS(HOME).ensure(ips)
            https = Quiet(uvicorn.Config(app, host="0.0.0.0", port=HTTPS_PORT, log_level="warning", ws_ping_interval=20,
                                         ssl_certfile=str(cert), ssl_keyfile=str(key), lifespan="off"))
        except Exception as e:  # HTTPS is for the iPhone only; never stop Alfred over it
            print(f"[alfred] no HTTPS: {e!r}", file=sys.stderr, flush=True)
    side = asyncio.create_task(https.serve()) if https else None
    try:
        await http.serve()
    finally:
        if https:
            https.should_exit = True
            with contextlib.suppress(Exception):
                await asyncio.wait_for(side, 5)


asyncio.run(main())
