"""A broker feed sends its token only to a server whose certificate checks out.

The live data clients of ten brokers accepted any certificate (GHSA-f33w-773j-pxxv).
Anyone on the network path between OpenAlgo and the broker, or able to change a DNS
answer, could take their place and receive the trader's access token.

Each test sends every address lookup to a server on 127.0.0.1 and runs the client's own
connection code. With a forged certificate the server must receive nothing. With a trusted
one it must receive the request, which proves that the forged case fails on the
certificate and not on something else.
"""

from __future__ import annotations

import base64
import json
import logging
import socket
import ssl
import subprocess
import threading
from pathlib import Path

import pytest
import websocket
from broker_feed_server import FeedServer, self_signed

from utils import tls

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "secret-access-token"
BROKER_NAMES = [
    "*.aliceblueonline.com",
    "*.angelone.in",
    "*.firstock.in",
    "*.5paisa.com",
    "*.fyers.in",
    "*.indstocks.com",
    "*.motilaloswal.com",
    "*.mstock.trade",
    "*.upstox.com",
    "*.kite.trade",
]


class FirstAttemptOver(BaseException):
    """Ends a client's reconnect loop, which only catches ``Exception``."""


def _aliceblue_api():
    from broker.aliceblue.api.alicebluewebsocket import AliceBlueWebSocket

    AliceBlueWebSocket("user", TOKEN)._connect_with_retry()


def _aliceblue_adapter():
    from broker.aliceblue.streaming.aliceblue_adapter import AliceblueWebSocketAdapter

    class NoWait(threading.Event):
        def wait(self, timeout=None):
            return False

    class Adapter(AliceblueWebSocketAdapter):
        """The connection code alone, without the adapter's bus and login."""

        def __init__(self):
            self.logger = logging.getLogger("aliceblue-test")
            self.ws_client = None
            self._auth_event = NoWait()

        def _handle_error(self, error):
            pass

        def _handle_disconnect(self):
            pass

        def _authenticate_websocket(self, ws):
            ws.send(TOKEN)

        def _start_heartbeat(self, ws):
            pass

    adapter = Adapter()
    adapter._start_websocket()
    adapter.ws_thread.join(10)


def _angel():
    from broker.angel.streaming.smartWebSocketV2 import SmartWebSocketV2

    SmartWebSocketV2(TOKEN, "key", "client", "feed", max_retry_attempt=0).connect()


def _firstock():
    from broker.firstock.streaming.firstock_websocket import FirstockWebSocket

    client = FirstockWebSocket("user", TOKEN)
    client.is_running = True
    client._run_websocket()


def _fivepaisa():
    from broker.fivepaisa.streaming.fivepaisa_websocket import FivePaisaWebSocket

    FivePaisaWebSocket(TOKEN, "client").connect()


def _fyers():
    from broker.fyers.streaming.fyers_hsm_websocket import FyersHSMWebSocket

    claims = {"hsm_key": TOKEN, "exp": 4102444800}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    client = FyersHSMWebSocket(f"header.{payload}.signature")
    client.running = True
    client._run_websocket()


def _indmoney():
    from broker.indmoney.streaming.indWebSocket import IndWebSocket

    IndWebSocket(TOKEN, max_retry_attempt=0).connect()


def _motilal():
    from broker.motilal.api.motilal_websocket import MotilalWebSocket

    client = MotilalWebSocket("client", TOKEN, "key")
    try:
        client._connect_with_retry()
    finally:
        client._stop_event.set()


def _mstock_stream():
    from broker.mstock.api.mstockwebsocket import MstockWebSocket

    client = MstockWebSocket(TOKEN)
    client.running = True
    client._run_websocket(client._generation, client._build_app(client._generation))


def _mstock_quote():
    from broker.mstock.api.mstockwebsocket import MstockWebSocket

    MstockWebSocket(TOKEN).fetch_quote("2885", 1)


def _upstox():
    from broker.upstox.streaming.upstox_client import UpstoxWebSocketClient

    class Client(UpstoxWebSocketClient):
        def _get_websocket_url(self):
            return f"wss://wsfeeder-api.upstox.com/feed?code={TOKEN}"

    client = Client(TOKEN)
    client.connect()
    assert client._ws_thread is not None
    client._ws_thread.join(10)


def _zerodha():
    from broker.zerodha.streaming.zerodha_websocket import ZerodhaWebSocket

    client = ZerodhaWebSocket("key", TOKEN)
    client.running = True
    client._run_websocket()


CLIENTS = [
    _aliceblue_api,
    _aliceblue_adapter,
    _angel,
    _firstock,
    _fivepaisa,
    _fyers,
    _indmoney,
    _motilal,
    _mstock_stream,
    _mstock_quote,
    _upstox,
    _zerodha,
]
every_client = pytest.mark.parametrize("connect", CLIENTS, ids=lambda f: f.__name__.strip("_"))


@pytest.fixture
def feed(tmp_path, monkeypatch):
    """Starts a server for ``names`` that every address lookup leads to."""
    servers = []
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(name, raising=False)

    def start(names: list[str], trusted: bool) -> FeedServer:
        cert_file, key_file = self_signed(tmp_path, names)
        server = FeedServer(cert_file, key_file)
        servers.append(server)
        address = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", server.port))
        monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [address])
        if trusted:
            context = tls.verified_tls_context()
            context.load_verify_locations(cafile=cert_file)
            monkeypatch.setattr(tls, "_feed_context", lambda: context)
        return server

    run_forever = websocket.WebSocketApp.run_forever

    def once(app, *args, **kwargs):
        run_forever(app, *args, **kwargs)
        raise FirstAttemptOver

    monkeypatch.setattr(websocket.WebSocketApp, "run_forever", once)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    yield start
    for server in servers:
        server.listener.close()


def _attempt(connect) -> None:
    try:
        connect()
    except (FirstAttemptOver, ssl.SSLError):
        pass


@every_client
def test_a_forged_certificate_gets_no_token(connect, feed):
    server = feed(BROKER_NAMES, trusted=False)

    _attempt(connect)

    assert server.connections >= 1, "the client never reached the server"
    assert server.requests == []


@every_client
def test_a_certificate_for_another_name_gets_no_token(connect, feed):
    server = feed(["feed.example.com"], trusted=True)

    _attempt(connect)

    assert server.connections >= 1, "the client never reached the server"
    assert server.requests == []


@every_client
def test_the_brokers_own_certificate_connects(connect, feed):
    server = feed(BROKER_NAMES, trusted=True)

    _attempt(connect)

    assert len(server.requests) == 1


def test_the_context_checks_the_certificate_and_the_name():
    context = tls.verified_sslopt()["context"]

    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert context.cert_store_stats()["x509_ca"] > 0


SWITCHED_OFF = (
    "CERT_NONE|CERT_OPTIONAL|_create_unverified_context|tls_insecure_set|disable_ssl|ssl_verify"
    "|(check_hostname|verify|verify_mode|cert_reqs)[\"']? *[=:] *(False|0|not )"
)


def test_no_code_switches_certificate_checks_off():
    search = ["git", "grep", "-nE", SWITCHED_OFF, "--", "*.py", ":!test", ":!evals"]
    found = subprocess.run(search, cwd=ROOT, capture_output=True, text=True, check=False)

    assert found.returncode == 1, (
        "pass sslopt=verified_sslopt() from utils/tls.py instead:\n" + found.stdout + found.stderr
    )
