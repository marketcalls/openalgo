"""5paisa XTS: the feed pings the Engine.IO 3 server.

The XTS server speaks Engine.IO 3, where the client pings the server every
pingInterval and the server closes a client that stays silent for pingTimeout.
python-engineio 4 waits for the server to ping instead, so the server closed
the feed 60 s after every connect (a 60 s pingTimeout).
"""

import threading
import time

import pytest
from engineio import packet as eio_packet


@pytest.fixture
def client():
    import websocket_proxy  # noqa: F401  (resolves the adapter import cycle)
    from broker.fivepaisaxts.streaming.fivepaisaxts_websocket import FivepaisaXTSWebSocketClient

    c = FivepaisaXTSWebSocketClient(api_key="k", api_secret="s", user_id="admin")
    yield c
    c._stop_health_check()
    c._stop_engineio_pings()


class _FakeEio:
    def __init__(self, interval, timeout):
        self.ping_interval = interval
        self.ping_timeout = timeout
        self.state = "connected"
        self.sent = []
        self.received = []
        self.handlers = {"connect": lambda: None}
        self.lock = threading.Lock()
        self.first_ping = threading.Event()
        self.third_ping = threading.Event()

    def on(self, event, handler):
        self.handlers[event] = handler

    def _send_packet(self, pkt):
        with self.lock:
            self.sent.append(pkt.packet_type)
            if self.sent.count(eio_packet.PING) == 1:
                self.first_ping.set()
            if self.sent.count(eio_packet.PING) == 3:
                self.third_ping.set()

    def _receive_packet(self, pkt):
        self.received.append(pkt.packet_type)


class _SioWithEio:
    def __init__(self, eio):
        self.eio = eio


def test_the_client_pings_the_server_every_ping_interval(client):
    eio = _FakeEio(interval=0.05, timeout=0.06)
    client._hook_engineio_timeout_floor(_SioWithEio(eio))

    started = time.monotonic()
    eio.handlers["connect"]()

    # Pings come at the server's 0.05 s interval, not at the raised idle
    # timeout, and not faster: three take at least three intervals. Waiting
    # on an event keeps the test steady on a slow machine.
    assert eio.third_ping.wait(timeout=5)
    assert time.monotonic() - started >= 3 * 0.05 * 0.9


def test_pings_stop_when_the_connection_closes(client):
    eio = _FakeEio(interval=0.05, timeout=0.06)
    client._hook_engineio_timeout_floor(_SioWithEio(eio))
    eio.handlers["connect"]()
    assert eio.first_ping.wait(timeout=5)  # pinging works before the close

    eio.state = "disconnected"
    time.sleep(0.15)
    count = len(eio.sent)
    time.sleep(0.15)

    assert len(eio.sent) == count


def test_the_servers_pong_is_taken_quietly(client):
    """python-engineio 4 expects no PONG and logs one as an error."""
    eio = _FakeEio(interval=0.05, timeout=0.06)
    client._hook_engineio_timeout_floor(_SioWithEio(eio))
    eio.handlers["connect"]()
    client._stop_engineio_pings()

    eio._receive_packet(eio_packet.Packet(eio_packet.PONG))
    eio._receive_packet(eio_packet.Packet(eio_packet.MESSAGE, "x"))

    assert eio.received == [eio_packet.MESSAGE]


def test_a_late_disconnect_from_the_old_connection_keeps_the_new_one_pinging(client):
    """The old transport's disconnect event can arrive after the new one connected."""
    old = _FakeEio(interval=0.05, timeout=0.06)
    client._hook_engineio_timeout_floor(_SioWithEio(old))
    old.handlers["connect"]()
    old.state = "disconnected"
    new = _FakeEio(interval=0.05, timeout=0.06)
    client._hook_engineio_timeout_floor(_SioWithEio(new))
    new.handlers["connect"]()

    client._on_disconnect()  # the old connection's event, late

    assert new.third_ping.wait(timeout=5)
