"""Dhan sandbox feed: a failed reconnect reports itself so the adapter retries."""

import asyncio
import types

# The proxy package registers every adapter on import, so it is loaded first,
# as the app does; importing an adapter package first is a circular import.
import websocket_proxy  # noqa: F401
from broker.dhan_sandbox.streaming import dhan_websocket as mod
from broker.dhan_sandbox.streaming.dhan_websocket import DhanWebSocket


def test_failed_reconnect_calls_on_error(monkeypatch):
    errors = []
    client = DhanWebSocket("client", "token", on_error=errors.append)
    client.running = True

    async def refuse():
        raise ConnectionError("refused")

    async def nothing():
        return None

    clock = iter(range(0, 10_000, 5))
    monkeypatch.setattr(mod, "time", types.SimpleNamespace(time=lambda: next(clock)))
    monkeypatch.setattr(client, "_connect", refuse)
    monkeypatch.setattr(client, "_close_connection", nothing)

    asyncio.run(client._reconnect())

    assert [str(e) for e in errors] == ["Failed to reconnect after 1 attempts"]
