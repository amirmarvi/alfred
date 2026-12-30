import asyncio
import contextlib
import os
import sys
import threading
from urllib.parse import urlparse

import uvicorn

from .server import HOME, PORT, _addresses, app, butler
from .tls import TLS

HTTPS_PORT = int(os.environ.get("ALFREDO_HTTPS_PORT", "47943"))  # the iPhone's door (tls.py); 0 turns it off


class Quiet(uvicorn.Server):
    """The second server: the first one owns the signals and the app's startup and shutdown."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield

    def install_signal_handlers(self) -> None:  # older uvicorn
        pass


DRAIN = 1  # seconds requests may take to finish once Alfred is told to stop (a phone's long poll would hold him for 25)
STOP_MAX = 5  # and after this he's gone, whatever still hangs: all that matters is on disk by then


class Core(uvicorn.Server):
    """Told to stop: first write down what he's doing, so the next start carries on with it."""

    def handle_exit(self, sig, frame) -> None:
        if not butler.closing:
            timer = threading.Timer(STOP_MAX, os._exit, [0])
            timer.daemon = True
            timer.start()
            try:
                butler.close_soon()
            except Exception as e:  # stopping comes first
                print(f"[alfred] couldn't save on the way out: {e!r}", file=sys.stderr, flush=True)
        super().handle_exit(sig, frame)


async def main() -> None:
    http = Core(uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="warning", ws_ping_interval=20, timeout_graceful_shutdown=DRAIN))
    https = None
    if HTTPS_PORT:
        try:
            ips = [urlparse(a).hostname or "" for a in _addresses()]  # _addresses() gives http://ip:port
            cert, key = TLS(HOME).ensure(ips)
            https = Quiet(uvicorn.Config(app, host="0.0.0.0", port=HTTPS_PORT, log_level="warning", ws_ping_interval=20, timeout_graceful_shutdown=DRAIN,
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
                await asyncio.wait_for(side, 3)


asyncio.run(main())
