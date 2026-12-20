import uvicorn

from .server import PORT, app

uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning", ws_ping_interval=20)
