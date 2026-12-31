"""One connection of the Firstock feed that always ends.

websocket-client puts no time limit on connecting, and its close() cannot stop
an attempt that is still under way. A server that accepts the connection and
then says nothing would hold the feed's thread and socket for good.
"""

from __future__ import annotations

from typing import Any

import websocket

# Seconds each step of connecting may wait: the TCP connection, the TLS
# handshake and the reply to the WebSocket request.
CONNECT_TIMEOUT_SECONDS = 10


class FeedConnection(websocket.WebSocketApp):
    """A WebSocketApp with a time limit on connecting and a close() that lasts."""

    _closed = False
    _socket: websocket.WebSocket | None = None

    @property
    def sock(self) -> websocket.WebSocket | None:
        """The socket run_forever creates for itself."""
        return self._socket

    @sock.setter
    def sock(self, sock: websocket.WebSocket | None) -> None:
        # run_forever offers no way to pass a time limit to the socket's connect().
        if sock is not None:
            connect = sock.connect

            def connect_in_time(url: str, **options: Any) -> None:
                self._refuse_if_closed()
                connect(url, timeout=CONNECT_TIMEOUT_SECONDS, **options)
                try:
                    self._refuse_if_closed()
                except websocket.WebSocketConnectionClosedException:
                    sock.shutdown()
                    raise
                # Once open, quiet spells are normal and the pings watch over it.
                sock.settimeout(None)

            sock.connect = connect_in_time  # type: ignore[method-assign]  # this socket only
        self._socket = sock

    def _refuse_if_closed(self) -> None:
        if self._closed:
            raise websocket.WebSocketConnectionClosedException("The feed was closed")

    def close(self, **options: Any) -> None:
        """Close for good, also when the connection is not open yet."""
        self._closed = True
        super().close(**options)
