"""A broker market-data WebSocket on 127.0.0.1 for streaming tests.

A streaming client under test connects to a real socket here instead of a
mocked ``WebSocketApp``: point its URL (for most brokers the ``WS_URL`` class
attribute) at :attr:`FakeBrokerWS.url`. The test decides how the feed answers
each frame and can drop or refuse connections to see how the client copes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

logger = logging.getLogger(__name__)

Reply = Callable[[Any], None]


class Conn:
    """One client connection: the frames it sent and whether it has closed."""

    def __init__(self) -> None:
        self.received: list[Any] = []
        self.closed = False


OnFrame = Callable[[Conn, Any, Reply], None]


class FakeBrokerWS:
    """A local WebSocket server that plays a broker feed.

    Args:
        on_frame: Called with the connection, the decoded frame and a ``reply``
            function for every frame a client sends. None answers nothing.
    """

    def __init__(self, on_frame: OnFrame | None = None) -> None:
        self.on_frame = on_frame
        self.conns: list[Conn] = []
        self.port = 0
        self._live: list[ServerConnection] = []
        self._refuse = 0
        self._loop = asyncio.new_event_loop()
        self._server: Server | None = None
        self._thread = threading.Thread(target=self._run, name="fake-broker-ws", daemon=True)
        self._started = threading.Event()

    @property
    def url(self) -> str:
        """The ws:// address a client under test connects to."""
        return f"ws://127.0.0.1:{self.port}/"

    def start(self) -> FakeBrokerWS:
        """Start serving on a free port and return self."""
        self._thread.start()
        if not self._started.wait(5):
            raise RuntimeError("the fake broker WebSocket did not start")
        return self

    def stop(self) -> None:
        """Drop every connection and stop the server thread."""
        asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop).result(5)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)

    def refuse_next(self, count: int = 1) -> None:
        """Answer the next ``count`` handshakes with HTTP 503."""
        self._refuse += count

    def drop_all(self) -> None:
        """Abort every connection without a close frame.

        A clean close and a lost network look different to a client: only the
        close frame tells it the server meant to hang up. Aborting the transport
        reproduces the outage case, which is the one reconnect logic exists for.
        """
        done = threading.Event()

        def abort() -> None:
            for ws in list(self._live):
                ws.transport.abort()
            done.set()

        self._loop.call_soon_threadsafe(abort)
        done.wait(5)

    def frames(self) -> list[Any]:
        """Every frame received so far, across all connections, in order."""
        return [frame for conn in self.conns for frame in conn.received]

    def wait_for(self, check: Callable[[], bool], timeout: float = 5) -> bool:
        """Poll ``check`` until it is true or ``timeout`` seconds pass."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.02)
        return check()

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._listen())
        self._started.set()
        self._loop.run_forever()
        self._loop.close()

    async def _listen(self) -> None:
        self._server = await serve(self._handle, "127.0.0.1", 0, process_request=self._refusal)
        self.port = next(iter(self._server.sockets)).getsockname()[1]

    def _refusal(self, connection: ServerConnection, request: Request) -> Response | None:
        if self._refuse > 0:
            self._refuse -= 1
            return Response(503, "Service Unavailable", Headers(), b"")
        return None

    async def _handle(self, ws: ServerConnection) -> None:
        conn = Conn()
        self.conns.append(conn)
        self._live.append(ws)

        def reply(message: Any) -> None:
            asyncio.ensure_future(ws.send(json.dumps(message)))

        try:
            async for raw in ws:
                try:
                    frame: Any = json.loads(raw)
                except ValueError:
                    frame = raw
                conn.received.append(frame)
                if self.on_frame:
                    self.on_frame(conn, frame, reply)
        except ConnectionClosed:
            # An aborted or client-closed connection is what the tests provoke.
            logger.debug("fake broker connection closed")
        finally:
            conn.closed = True
            self._live.remove(ws)

    async def _shutdown(self) -> None:
        for ws in list(self._live):
            ws.transport.abort()
        if self._server is None:
            return
        self._server.close()
        try:
            await asyncio.wait_for(self._server.wait_closed(), 3)
        except TimeoutError:
            # A client that never finishes its close must not hang the test run.
            logger.debug("fake broker server did not close within 3s")
