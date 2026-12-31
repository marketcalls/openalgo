"""The certificate check of the broker feeds also holds under the eventlet web server.

``eventlet.monkey_patch()`` replaces ``ssl``, and with it the context that
``utils/tls.py`` builds once and every feed shares. It cannot be undone, so each case
runs in a subprocess. Run with ``uv run --with eventlet==0.41.2 pytest <this file>``.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from broker_feed_server import FeedServer, self_signed

pytest.importorskip(
    "eventlet",
    reason="eventlet is installed by the production installer, not by pyproject",
)

REPO = Path(__file__).resolve().parent.parent

CONNECT_TWICE = """
import eventlet
eventlet.monkey_patch()

import os
import socket
import ssl
import sys

sys.path.insert(0, os.environ["OA_TEST_REPO"])

import websocket
from utils import tls

port, trusted = int(os.environ["OA_TEST_PORT"]), os.environ["OA_TEST_TRUSTED"]
address = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
socket.getaddrinfo = lambda *args, **kwargs: [address]
if trusted:
    tls.verified_sslopt()["context"].load_verify_locations(cafile=trusted)

for _ in range(2):
    try:
        websocket.create_connection(
            "wss://ws.kite.trade?access_token=secret", sslopt=tls.verified_sslopt(), timeout=5
        ).close()
        print("connected")
    except ssl.SSLCertVerificationError:
        print("refused")
"""


@pytest.mark.parametrize("trusted, outcome", [(False, "refused"), (True, "connected")])
def test_a_feed_under_eventlet_connects_only_to_a_trusted_certificate(tmp_path, trusted, outcome):
    cert_file, key_file = self_signed(tmp_path, ["ws.kite.trade"])
    server = FeedServer(cert_file, key_file)
    (tmp_path / "log").mkdir()
    hidden = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")
    env = {name: value for name, value in os.environ.items() if name not in hidden}
    env |= {
        "OA_TEST_REPO": str(REPO),
        "OA_TEST_PORT": str(server.port),
        "OA_TEST_TRUSTED": str(cert_file) if trusted else "",
    }

    run = subprocess.run(
        [sys.executable, "-c", CONNECT_TWICE],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    server.listener.close()

    assert run.stdout.split()[-2:] == [outcome, outcome], run.stderr
    assert len(server.requests) == (2 if trusted else 0)
