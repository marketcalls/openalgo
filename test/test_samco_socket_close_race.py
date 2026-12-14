"""Samco market-data socket: closing a dead socket never releases its replacement.

The heartbeat closes a socket that has gone quiet. Closing a dead socket can
take seconds, and in that time the adapter reconnects and puts a new socket in
self.ws, whose open handler waits on the heartbeat lock. Releasing self.ws
after the close left the new connection reporting connected while every
subscribe was refused for want of a socket. No socket is opened here.
"""

import time

import websocket_proxy  # noqa: F401  (resolves the adapter import cycle)
from broker.samco.streaming.samcoWebSocket import SamcoWebSocket


class _SlowClosingSocket:
    """A dead socket whose close() returns only after a reconnect replaced it."""

    def __init__(self, client, replacement):
        self.client = client
        self.replacement = replacement
        self.heartbeat_lock_free_during_close = None

    def close(self):
        lock = self.client._heartbeat_lock
        self.heartbeat_lock_free_during_close = lock.acquire(blocking=False)
        if self.heartbeat_lock_free_during_close:
            lock.release()
        self.client.ws = self.replacement


def _client():
    return SamcoWebSocket(session_token="token", user_id="user")


def test_closing_a_dead_socket_keeps_the_socket_a_reconnect_installed():
    client = _client()
    replacement = object()
    client.ws = _SlowClosingSocket(client, replacement)

    client._close_websocket()

    assert client.ws is replacement


class _Socket:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_closing_the_current_socket_releases_it():
    client = _client()
    socket = _Socket()
    client.ws = socket

    client._close_websocket()

    assert socket.closed
    assert client.ws is None


def test_the_heartbeat_closes_a_quiet_socket_outside_its_lock():
    client = _client()
    replacement = object()
    dead = _SlowClosingSocket(client, replacement)
    client.ws = dead
    client._last_message_time = time.time() - client.HEARTBEAT_TIMEOUT - 1

    assert client._check_connection_health() is False
    assert dead.heartbeat_lock_free_during_close, (
        "the close ran under the heartbeat lock, so a reconnect's open handler waited on it"
    )
    assert client.ws is replacement
