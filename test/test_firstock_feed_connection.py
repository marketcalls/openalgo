"""The Firstock feed's connection ends when it is told to, whatever the server does."""

import socket
import ssl
import threading
import time
from unittest.mock import patch

import pytest

import websocket_proxy  # noqa: F401  # breaks the adapter's circular import
from broker.firstock.streaming import feed_connection, firstock_adapter
from broker.firstock.streaming.firstock_websocket import FirstockWebSocket


def _until(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    return condition()


class SilentServer:
    """Accepts connections and never answers; counts those opened and still open."""

    def __init__(self):
        self.accepted = 0
        self.ended = 0
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"ws://127.0.0.1:{self._listener.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                return
            self.accepted += 1
            threading.Thread(target=self._hold, args=(connection,), daemon=True).start()

    def _hold(self, connection):
        with connection:
            try:
                while connection.recv(4096):
                    pass
            except OSError:
                pass  # a reset ends the connection just as a close does
        self.ended += 1

    def close(self):
        self._listener.close()


@pytest.fixture
def server():
    silent = SilentServer()
    yield silent
    silent.close()


@pytest.fixture
def client(server, monkeypatch):
    monkeypatch.setattr(FirstockWebSocket, "ROOT_URI", server.url)
    monkeypatch.setattr(feed_connection, "CONNECT_TIMEOUT_SECONDS", 0.2)
    feed = FirstockWebSocket("user", "token", retry_delay=0.01)
    yield feed
    feed.close_connection()


def test_a_server_that_never_answers_is_given_up_and_tried_again(client, server):
    client.connect()
    assert _until(lambda: server.accepted >= 3)
    assert _until(lambda: server.ended >= 2)


def test_closing_while_connecting_ends_the_thread_and_the_socket(client, server):
    client.connect()
    assert _until(lambda: server.accepted == 1)
    supervisor = client.ws_thread
    client.close_connection()
    assert not supervisor.is_alive()
    assert _until(lambda: server.ended == server.accepted)


def test_a_close_while_the_connection_is_built_opens_nothing(client, server):
    building, proceed = threading.Event(), threading.Event()
    build = client._build_wsapp

    def held_build():
        building.set()
        proceed.wait(5)
        return build()

    client._build_wsapp = held_build
    client.connect()
    assert building.wait(5)
    supervisor = client.ws_thread
    closer = threading.Thread(target=client.close_connection)
    closer.start()
    assert _until(client._shutdown_event.is_set)
    proceed.set()
    closer.join(5)
    supervisor.join(5)
    assert not supervisor.is_alive()
    assert server.accepted == 0


def test_a_connection_closed_before_it_runs_never_connects(server):
    app = feed_connection.FeedConnection(server.url)
    app.close()
    app.run_forever()
    assert server.accepted == 0


def test_the_certificate_check_is_not_switched_off(client):
    options = {}

    def run_forever(_app, **given):
        options.update(given)
        client.is_running = False

    client.is_running = True
    with patch.object(feed_connection.FeedConnection, "run_forever", run_forever):
        client._run_websocket()
    assert options["ping_interval"] == client.HEART_BEAT_INTERVAL
    context = options["sslopt"]["context"]
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname


def test_the_database_is_released_after_the_token_is_read_again():
    adapter = firstock_adapter.FirstockWebSocketAdapter()
    adapter.user_id = "trader"
    with (
        patch.object(firstock_adapter, "get_auth_token", return_value="fresh"),
        patch("utils.db_sessions.remove_all_scoped_sessions") as release,
    ):
        assert adapter._fetch_fresh_auth_token() == "fresh"
    release.assert_called_once()


def test_failed_message_after_auth_keeps_feed_open_and_notifies_error(client):
    import json

    errors = []
    client.authenticated = True
    client.is_running = True
    client.on_error = lambda _ws, err: errors.append(err)
    with patch.object(client, "_safe_close_wsapp") as close:
        client._on_message(
            None, json.dumps({"status": "failed", "message": "Maximum symbols limit (200) reached"})
        )

    assert client.authenticated is True
    assert client.is_running is True
    assert not client._shutdown_event.is_set()
    close.assert_not_called()
    assert errors == ["Maximum symbols limit (200) reached"]


def test_unauthenticated_message_after_auth_stops_feed(client):
    import json

    client.authenticated = True
    client.is_running = True
    with patch.object(client, "_safe_close_wsapp") as close:
        client._on_message(None, json.dumps({"status": "failed", "message": "unauthenticated"}))

    assert client.authenticated is False
    assert client.is_running is False
    assert client._shutdown_event.is_set()
    close.assert_called_once_with(reason="auth failure")


def test_session_limit_before_auth_logs_session_limit_instead_of_jkey(client):
    import json

    client.authenticated = False
    client.is_running = True
    logged = []
    with (
        patch.object(client.logger, "error", side_effect=logged.append),
        patch.object(client, "_safe_close_wsapp") as close,
    ):
        client._on_message(
            None, json.dumps({"status": "failed", "message": "Maximum sessions limit (3) reached"})
        )

    assert client.is_running is False
    close.assert_called_once_with(reason="auth failure")
    assert any("session limit" in msg.lower() for msg in logged)
    assert not any("jKey" in msg for msg in logged)
