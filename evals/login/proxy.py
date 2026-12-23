"""OpenAlgo's real WebSocket proxy in a child process on the suite's world, and a client for it."""

from __future__ import annotations

import json
import os
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENTRY = "evals.login.proxy:serve" if os.name == "nt" else "websocket_proxy.server:main"


def serve() -> None:
    """Match the Windows event loop used by websocket_proxy.app_integration."""
    import asyncio

    from websocket_proxy.server import main

    # The child starts server.main directly, bypassing the app's loop setup.
    # ZeroMQ needs add_reader for revocations. A Proactor loop relies on a
    # separate selector thread to forward these events to the proxy.
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)


@dataclass
class FeedProxy:
    """The proxy, started on first use and stopped with :meth:`close`."""

    root: Path
    stack: ExitStack = field(default_factory=ExitStack)
    started: bool = False

    @property
    def port(self) -> int:
        return int(os.environ["WEBSOCKET_PORT"])

    def start(self) -> FeedProxy:
        if not self.started:
            from evals.common.child import child_world

            self.stack.enter_context(
                child_world(ENTRY, self.root, name="feed-proxy", port=self.port, timeout_s=90.0)
            )
            self.started = True
        return self

    def close(self) -> None:
        self.stack.close()
        self.started = False

    def connect(self) -> Any:
        from websockets.sync.client import connect

        return connect(f"ws://127.0.0.1:{self.port}", open_timeout=10, close_timeout=2)

    def sign_in(
        self, message: dict[str, Any], timeout_s: float = 15.0
    ) -> tuple[Any, dict[str, Any]]:
        """An open socket and the proxy's first answer to ``message``."""
        socket = self.connect()
        socket.send(json.dumps({"action": "authenticate", **message}))
        return socket, json.loads(socket.recv(timeout=timeout_s))

    def answer(self, message: dict[str, Any]) -> dict[str, Any]:
        socket, reply = self.sign_in(message)
        socket.close()
        return reply


def refused(reply: dict[str, Any]) -> bool:
    """The proxy refused the credential itself, not the broker step after it."""
    return (
        reply.get("code") == "AUTHENTICATION_ERROR" or reply.get("error") == "AUTHENTICATION_ERROR"
    )


def describe(reply: dict[str, Any]) -> str:
    return f"{reply.get('code') or reply.get('status')}: {reply.get('message', '')}"[:120]
