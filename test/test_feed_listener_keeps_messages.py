"""The live feed's bus listener loses no message, also when one lands as its wait ends.

Prices, order updates, device sign-outs and cache invalidations share this bus,
and nothing sends a lost one again.
"""

import asyncio
import json
import time

import pytest
import zmq
import zmq.asyncio

from websocket_proxy import server

MESSAGES = 5


@pytest.fixture
def bus(monkeypatch):
    """A proxy with only its bus: a real SUB that binds, and a real PUB that connects."""
    proxy = object.__new__(server.WebSocketProxy)
    proxy.running = True
    monkeypatch.setattr(proxy, "_cleanup_stale_throttle_entries", lambda: None)
    monkeypatch.setattr(proxy, "_log_stale_adapters", lambda: None)
    proxy.context = zmq.asyncio.Context()
    proxy.socket = proxy.context.socket(zmq.SUB)
    port = proxy.socket.bind_to_random_port("tcp://127.0.0.1")
    proxy.socket.setsockopt(zmq.SUBSCRIBE, b"")
    context = zmq.Context()
    publisher = context.socket(zmq.PUB)
    publisher.connect(f"tcp://127.0.0.1:{port}")
    yield proxy, publisher
    publisher.close(0)
    context.term()
    if proxy.socket is not None:
        proxy.socket.close(0)
        proxy.context.term()


def _sign_out(publisher, grant_id):
    message = {"action": "device_revoked", "grant_id": grant_id}
    publisher.send_multipart([server.DEVICE_REVOKE_TOPIC.encode(), json.dumps(message).encode()])


async def _joined(proxy, publisher):
    """Until the subscription has reached the publisher; a PUB drops what it sends before."""
    until = time.monotonic() + 10
    while not await proxy.socket.poll(50):
        assert time.monotonic() < until, "the publisher never joined the bus"
        publisher.send_multipart([b"JOIN", b"{}"])
    await asyncio.sleep(0.1)
    while await proxy.socket.poll(20):
        await proxy.socket.recv_multipart()


def test_a_message_that_lands_as_the_wait_ends_is_delivered(bus, monkeypatch):
    proxy, publisher = bus
    heard = []

    async def scenario():
        loop = asyncio.get_running_loop()

        def land(number):
            """Send, then keep the loop busy past the end of the wait: both are due at once."""
            _sign_out(publisher, f"grant-{number}")
            time.sleep(server.BUS_WAIT_SECONDS / 2)

        def arm(number):
            loop.call_later(server.BUS_WAIT_SECONDS * 0.75, land, number)

        def handle(data):
            heard.append(json.loads(data)["grant_id"])
            if len(heard) < MESSAGES:
                arm(len(heard))
            else:
                proxy.running = False

        monkeypatch.setattr(proxy, "_handle_device_revoke", handle)
        await _joined(proxy, publisher)
        arm(0)
        listener = asyncio.create_task(proxy.zmq_listener())
        await asyncio.wait({listener}, timeout=10)
        proxy.running = False
        await listener

    asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)

    assert heard == [f"grant-{number}" for number in range(MESSAGES)]


def test_a_quiet_bus_keeps_one_receive_open_and_closes_it_at_the_end(bus, monkeypatch):
    proxy, publisher = bus
    monkeypatch.setattr(server, "BUS_WAIT_SECONDS", 0.02)
    opened = []
    receive = proxy.socket.recv_multipart

    def recv_multipart():
        opened.append(receive())
        return opened[-1]

    async def scenario():
        await _joined(proxy, publisher)
        object.__setattr__(proxy.socket, "recv_multipart", recv_multipart)
        listener = asyncio.create_task(proxy.zmq_listener())
        await asyncio.sleep(0.3)
        assert len(opened) == 1 and not opened[0].done()
        proxy.running = False
        await asyncio.wait_for(listener, 5)

    asyncio.run(scenario(), loop_factory=asyncio.SelectorEventLoop)

    assert len(opened) == 1 and opened[0].cancelled()
