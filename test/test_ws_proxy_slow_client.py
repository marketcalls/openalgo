"""Regression tests verifying a slow WebSocket client cannot stall other clients."""

import asyncio
import json

from websocket_proxy.server import WebSocketProxy


def _make_proxy() -> WebSocketProxy:
    proxy = WebSocketProxy.__new__(WebSocketProxy)
    proxy.clients = {}
    proxy._client_send_queues = {}
    proxy._client_order_queues = {}
    proxy._client_send_events = {}
    proxy._client_send_tasks = {}
    return proxy


class _SlowWebSocket:
    def __init__(self) -> None:
        self.blocked = asyncio.Event()
        self.started = asyncio.Event()

    async def send(self, _payload: str) -> None:
        self.started.set()
        await self.blocked.wait()


class _FastWebSocket:
    def __init__(self) -> None:
        self.received: list[dict[str, object]] = []

    async def send(self, payload: str) -> None:
        self.received.append(json.loads(payload))


def test_slow_client_does_not_block_fast_client_delivery() -> None:
    """A stalled client send must not prevent a healthy client from receiving ticks."""

    async def run() -> None:
        proxy = _make_proxy()
        slow_ws = _SlowWebSocket()
        fast_ws = _FastWebSocket()
        proxy.clients = {1: slow_ws, 2: fast_ws}
        proxy._register_client_sender(1, slow_ws)
        proxy._register_client_sender(2, fast_ws)

        try:
            for seq in range(3):
                msg = {"type": "market_data", "seq": seq}
                assert proxy._enqueue_client_message(1, msg) is True
                assert proxy._enqueue_client_message(2, msg) is True

            await asyncio.wait_for(slow_ws.started.wait(), timeout=1.0)
            await asyncio.sleep(0.05)

            assert [m["seq"] for m in fast_ws.received] == [0, 1, 2]
        finally:
            for task in proxy._client_send_tasks.values():
                task.cancel()
            await asyncio.gather(*proxy._client_send_tasks.values(), return_exceptions=True)

    asyncio.run(run())


def test_full_client_queue_drops_oldest_tick_and_keeps_newest() -> None:
    """When a slow client's queue fills, oldest frames are dropped to keep latest data."""

    async def run() -> None:
        proxy = _make_proxy()
        proxy.CLIENT_SEND_QUEUE_SIZE = 2
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=2)
        proxy._client_send_queues[1] = queue

        assert proxy._enqueue_client_message(1, {"seq": 1}) is True
        assert proxy._enqueue_client_message(1, {"seq": 2}) is True
        assert proxy._enqueue_client_message(1, {"seq": 3}) is True

        first = json.loads(queue.get_nowait())
        second = json.loads(queue.get_nowait())
        assert [first["seq"], second["seq"]] == [2, 3]
        assert queue.empty()

    asyncio.run(run())


def test_market_burst_does_not_evict_order_update() -> None:
    """Overflowing market frames must never evict a queued order update."""

    async def run() -> None:
        proxy = _make_proxy()
        proxy.CLIENT_SEND_QUEUE_SIZE = 2
        proxy.CLIENT_ORDER_QUEUE_SIZE = 2
        market_q: asyncio.Queue[str] = asyncio.Queue(maxsize=2)
        order_q: asyncio.Queue[str] = asyncio.Queue(maxsize=2)
        proxy._client_send_queues[1] = market_q
        proxy._client_order_queues[1] = order_q

        assert proxy._enqueue_client_message(1, {"type": "order_update", "id": 99}, priority=True)
        for seq in range(5):
            assert proxy._enqueue_client_message(1, {"type": "market_data", "seq": seq})

        assert json.loads(order_q.get_nowait()) == {"type": "order_update", "id": 99}
        assert order_q.empty()
        assert [json.loads(market_q.get_nowait())["seq"] for _ in range(2)] == [3, 4]

    asyncio.run(run())


def test_order_queue_overflow_closes_slow_client() -> None:
    """A client whose dedicated order queue overflows is closed instead of losing updates."""

    class _ClosingWebSocket:
        def __init__(self) -> None:
            self.closed_with: tuple[int, str] | None = None

        async def close(self, code: int, reason: str) -> None:
            self.closed_with = (code, reason)

    async def run() -> None:
        proxy = _make_proxy()
        ws = _ClosingWebSocket()
        proxy.clients[1] = ws
        proxy.CLIENT_ORDER_QUEUE_SIZE = 1
        proxy._client_order_queues[1] = asyncio.Queue(maxsize=1)

        assert proxy._enqueue_client_message(1, {"id": 1}, priority=True) is True
        assert proxy._enqueue_client_message(1, {"id": 2}, priority=True) is False
        await asyncio.sleep(0)

        assert ws.closed_with == (1013, "Slow consumer: order update queue full")

    asyncio.run(run())
