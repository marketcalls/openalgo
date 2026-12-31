"""The Flattrade market-data client against a local fake feed.

No broker call: the client connects to ``test.fake_broker_ws.FakeBrokerWS``.
"""

from __future__ import annotations

import importlib
import threading
from types import SimpleNamespace

import pytest

importlib.import_module("websocket_proxy")  # must load before any broker streaming module
from broker.flattrade.streaming.flattrade_websocket import FlattradeWebSocket  # noqa: E402
from test.fake_broker_ws import FakeBrokerWS  # noqa: E402


def piconnect(auth_ok=True):
    """Answer the connect frame with an ``ak`` ack, as PiConnect does."""

    def on_frame(conn, frame, reply):
        if isinstance(frame, dict) and frame.get("t") == FlattradeWebSocket.MSG_TYPE_CONNECT:
            if auth_ok:
                reply({"t": "ak", "s": "OK"})
            else:
                reply({"t": "ak", "s": "NOT_OK", "emsg": "Invalid session"})

    return on_frame


@pytest.fixture
def server():
    feed = FakeBrokerWS(on_frame=piconnect()).start()
    yield feed
    feed.stop()


@pytest.fixture
def client(server, monkeypatch):
    monkeypatch.setattr(FlattradeWebSocket, "WS_URL", server.url)
    opened, closed = threading.Event(), threading.Event()
    ws = FlattradeWebSocket(
        "UID", "ACT", "TOKEN", on_open=lambda w: opened.set(), on_close=lambda *a: closed.set()
    )
    yield SimpleNamespace(ws=ws, opened=opened, closed=closed)
    ws.stop()


def test_connect_sends_the_login_frame(server, client):
    assert client.ws.connect()
    assert server.wait_for(lambda: bool(server.frames()))
    assert server.frames()[0] == {
        "t": FlattradeWebSocket.MSG_TYPE_CONNECT,
        "uid": "UID",
        "actid": "ACT",
        "source": "API",
        "accesstoken": "TOKEN",
    }
    assert client.opened.wait(2)


def test_a_dropped_feed_reaches_the_owner(server, client):
    assert client.ws.connect()
    server.wait_for(lambda: bool(server.frames()))
    server.drop_all()
    assert client.closed.wait(5)
    assert not client.ws.connected


def test_a_rejected_session_is_flagged_and_the_socket_closed(monkeypatch):
    feed = FakeBrokerWS(on_frame=piconnect(auth_ok=False)).start()
    try:
        monkeypatch.setattr(FlattradeWebSocket, "WS_URL", feed.url)
        ws = FlattradeWebSocket("UID", "ACT", "BAD")
        ws.connect()
        assert feed.wait_for(lambda: ws.auth_failed)
        assert "Invalid session" in ws.auth_failure_message
        assert len(feed.conns) == 1
        assert feed.wait_for(lambda: feed.conns[0].closed)
        ws.stop()
    finally:
        feed.stop()


def test_stop_after_a_drop_leaves_no_threads(server, client):
    assert client.ws.connect()
    # The client's own threads, named here so that threads another module
    # starts in the shared interpreter cannot fail or pass this test.
    owned = [client.ws.ws_thread, client.ws._heartbeat_thread]
    assert all(t is not None and t.is_alive() for t in owned)
    server.drop_all()
    assert client.closed.wait(5)
    client.ws.stop()
    assert [t.name for t in owned if t.is_alive()] == []


def test_a_refused_handshake_fails_connect(server, client, monkeypatch):
    # The 15s default would make every run of this test wait it out.
    monkeypatch.setattr(FlattradeWebSocket, "CONNECTION_TIMEOUT", 2)
    server.refuse_next()
    assert client.ws.connect() is False
    assert not client.ws.running
