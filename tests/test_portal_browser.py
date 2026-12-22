import os
import threading
import time
import socket

import pytest

if not os.getenv("TEST_PG_DSN"):
    pytest.skip("Requires isolated PostgreSQL", allow_module_level=True)

pytest.importorskip("playwright")
import uvicorn
from test_portal_api import app, config, env
from qa.browser import exercise
from qa.load import measure
from test_portal_api import admin_tok


def test_browser(env):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            exercise(f"http://127.0.0.1:{port}", config.DEFAULT_ADMIN_EMAIL, config.DEFAULT_ADMIN_PASSWORD)
            if os.getenv("RUN_LOAD") == "1":
                measure(f"http://127.0.0.1:{port}", admin_tok(env[0]))
        finally:
            server.should_exit = True
            thread.join(5)
