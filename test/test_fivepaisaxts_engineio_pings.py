"""5paisa XTS: the feed pings the Engine.IO 3 server.

The XTS server speaks Engine.IO 3, where the client pings the server every
pingInterval and the server closes a client that stays silent for pingTimeout.
python-engineio 4 waits for the server to ping instead, so the server closed
the feed 60 s after every connect (a 60 s pingTimeout).
"""

import threading
import time
from itertools import pairwise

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
        self.ping_times = []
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
            if pkt.packet_type == eio_packet.PING:
                self.ping_times.append(time.monotonic())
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
    # timeout, and not faster: each one at least an interval after the one
    # before. Waiting on an event keeps the test steady on a slow machine.
    assert eio.third_ping.wait(timeout=5)
    times = [started, *eio.ping_times[:3]]
    assert all(later - earlier >= 0.05 * 0.9 for earlier, later in pairwise(times))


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


def test_a_late_disconnect_from_a_replaced_client_leaves_the_new_connection_up(client):
    """A client still closing is replaced; its disconnect event can come later."""
    closed = []
    client.on_close = lambda _client: closed.append(True)
    client.sio = None
    client._setup_socketio()
    old = client.sio
    client._setup_socketio()
    client.connected = True

    old.handlers["/"]["disconnect"]()

    assert client.connected is True
    assert closed == []


def test_an_explicit_disconnect_still_reports_the_close(client):
    closed = []
    client.on_close = lambda _client: closed.append(True)
    client.sio = None
    client._setup_socketio()
    sio = client.sio
    client.sio = None  # disconnect() releases the client before closing it

    sio.handlers["/"]["disconnect"]()

    assert closed == [True]
