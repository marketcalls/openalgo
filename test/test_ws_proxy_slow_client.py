"""Regression tests verifying a slow WebSocket client cannot stall other clients."""

import asyncio
import json
from unittest.mock import patch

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
    def __init__(self, expected: int | None = None) -> None:
        self.received: list[dict[str, object]] = []
        self.expected = expected
        self.done = asyncio.Event()

    async def send(self, payload: str) -> None:
        self.received.append(json.loads(payload))
        if self.expected is not None and len(self.received) >= self.expected:
            self.done.set()


def test_slow_client_does_not_block_fast_client_delivery() -> None:
    """A stalled client send must not prevent a healthy client from receiving ticks."""

    async def run() -> None:
        proxy = _make_proxy()
        slow_ws = _SlowWebSocket()
        fast_ws = _FastWebSocket(expected=3)
        proxy.clients = {1: slow_ws, 2: fast_ws}
        proxy._register_client_sender(1, slow_ws)
        proxy._register_client_sender(2, fast_ws)

        try:
            for seq in range(3):
                msg = {"type": "market_data", "seq": seq}
                assert proxy._enqueue_client_message(1, msg) is True
                assert proxy._enqueue_client_message(2, msg) is True

            await asyncio.wait_for(slow_ws.started.wait(), timeout=5.0)
            await asyncio.wait_for(fast_ws.done.wait(), timeout=5.0)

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
    """Overflowing market frames must never evict a queued order update and sender sends order first."""

    async def run() -> None:
        proxy = _make_proxy()
        proxy.CLIENT_SEND_QUEUE_SIZE = 2
        proxy.CLIENT_ORDER_QUEUE_SIZE = 2
        market_q: asyncio.Queue[str] = asyncio.Queue(maxsize=2)
        order_q: asyncio.Queue[str] = asyncio.Queue(maxsize=2)
        event = asyncio.Event()
        fast_ws = _FastWebSocket(expected=3)
        proxy.clients[1] = fast_ws
        proxy._client_send_queues[1] = market_q
        proxy._client_order_queues[1] = order_q
        proxy._client_send_events[1] = event

        for seq in range(5):
            assert proxy._enqueue_client_message(1, {"type": "market_data", "seq": seq})
        assert proxy._enqueue_client_message(1, {"type": "order_update", "id": 99}, priority=True)

        sender = asyncio.create_task(
            proxy._client_sender_loop(1, fast_ws, market_q, order_q, event)
        )
        try:
            await asyncio.wait_for(fast_ws.done.wait(), timeout=5.0)
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

        assert fast_ws.received == [
            {"type": "order_update", "id": 99},
            {"type": "market_data", "seq": 3},
            {"type": "market_data", "seq": 4},
        ]

    asyncio.run(run())


def test_order_queue_overflow_closes_slow_client() -> None:
    """A client whose dedicated order queue overflows is closed once instead of losing updates."""

    class _ClosingWebSocket:
        def __init__(self) -> None:
            self.closed_with: tuple[int, str] | None = None
            self.close_calls = 0

        async def close(self, code: int, reason: str) -> None:
            self.close_calls += 1
            self.closed_with = (code, reason)

    async def run() -> None:
        proxy = _make_proxy()
        ws = _ClosingWebSocket()
        proxy.clients[1] = ws
        proxy.CLIENT_ORDER_QUEUE_SIZE = 1
        proxy._client_order_queues[1] = asyncio.Queue(maxsize=1)

        assert proxy._enqueue_client_message(1, {"id": 1}, priority=True) is True
        assert proxy._enqueue_client_message(1, {"id": 2}, priority=True) is False
        assert proxy._enqueue_client_message(1, {"id": 3}, priority=True) is False
        await asyncio.sleep(0)

        assert ws.closed_with == (1013, "Slow consumer: order update queue full")
        assert ws.close_calls == 1

    asyncio.run(run())


def test_cleanup_client_tolerates_missing_queue_registries() -> None:
    """Existing __new__-based proxy fixtures without queue dicts must still clean up safely."""

    async def run() -> None:
        proxy = WebSocketProxy.__new__(WebSocketProxy)
        proxy.clients = {1: object()}
        proxy.user_mapping = {}
        proxy.broker_adapters = {}
        proxy.subscriptions = {}
        proxy.order_subscribers = {}
        proxy.subscription_index = {}
        proxy.client_subscriptions = {}  # type: ignore[attr-defined]
        proxy.authenticated_clients = set()  # type: ignore[attr-defined]
        with (
            patch.object(proxy, "_purge_client_subscription_ownership", return_value=None),
            patch.object(proxy, "_indexed_client_subscriptions", return_value=([], {})),
        ):
            await proxy.cleanup_client(1)
        assert 1 not in proxy.clients

    asyncio.run(run())


def test_unsubscribe_orders_clears_queued_order_updates() -> None:
    """Unsubscribing from order updates must purge already-queued order frames."""

    async def run() -> None:
        proxy = _make_proxy()
        ws = _FastWebSocket()
        proxy.clients[1] = ws
        proxy.user_mapping = {1: "u1"}
        proxy.order_subscribers = {"u1": {1}}
        order_q: asyncio.Queue[str] = asyncio.Queue(maxsize=4)
        proxy._client_order_queues[1] = order_q
        order_q.put_nowait(json.dumps({"type": "order_update", "id": 1}))

        await proxy.unsubscribe_orders_client(1, {"request_id": "r1"})

        assert order_q.empty()
        assert "u1" not in proxy.order_subscribers

    asyncio.run(run())


def test_drop_unallowed_subscriptions_clears_queued_frames() -> None:
    """Narrowing device scopes must purge queued market and order frames."""

    async def run() -> None:
        proxy = _make_proxy()
        proxy.user_mapping = {1: "u1"}
        proxy.broker_adapters = {}
        proxy.subscriptions = {1: {("SBIN", "NSE", 1)}}
        proxy.order_subscribers = {"u1": {1}}
        market_q: asyncio.Queue[str] = asyncio.Queue(maxsize=4)
        order_q: asyncio.Queue[str] = asyncio.Queue(maxsize=4)
        proxy._client_send_queues[1] = market_q
        proxy._client_order_queues[1] = order_q
        market_q.put_nowait(json.dumps({"type": "market_data", "seq": 1}))
        order_q.put_nowait(json.dumps({"type": "order_update", "id": 1}))

        with patch.object(proxy, "_purge_client_subscription_ownership", return_value=None):
            dropped = await proxy._drop_unallowed_subscriptions(1, frozenset())

        assert dropped == ["read:market", "read:account"]
        assert market_q.empty()
        assert order_q.empty()

    asyncio.run(run())


def test_drop_unallowed_subscriptions_purges_before_unsubscribe_await() -> None:
    """Market queue must be purged before awaiting unsubscribe_client and when unsubscribed."""

    async def run() -> None:
        proxy = _make_proxy()
        proxy.user_mapping = {1: "u1"}
        proxy.broker_adapters = {"u1": object()}
        proxy.subscriptions = {1: {("SBIN", "NSE", 1)}}
        proxy.order_subscribers = {}
        market_q: asyncio.Queue[str] = asyncio.Queue(maxsize=4)
        order_q: asyncio.Queue[str] = asyncio.Queue(maxsize=4)
        proxy._client_send_queues[1] = market_q
        proxy._client_order_queues[1] = order_q
        market_q.put_nowait(json.dumps({"type": "market_data", "seq": 1}))
        order_q.put_nowait(json.dumps({"type": "order_update", "id": 1}))
        queue_empty_during_unsubscribe: list[bool] = []

        async def fake_unsubscribe(_cid: int, _data: dict[str, object]) -> None:
            queue_empty_during_unsubscribe.append(market_q.empty())
            # Simulate a late frame enqueued while awaiting unsubscribe_client.
            market_q.put_nowait(json.dumps({"type": "market_data", "seq": 2}))
            proxy.subscriptions[1] = set()

        with patch.object(proxy, "unsubscribe_client", side_effect=fake_unsubscribe):
            await proxy._drop_unallowed_subscriptions(1, frozenset())

        assert queue_empty_during_unsubscribe == [True]
        assert market_q.empty()
        assert order_q.empty()

        # Even with no active subscriptions, stale buffered frames must be cleared.
        market_q.put_nowait(json.dumps({"type": "market_data", "seq": 3}))
        order_q.put_nowait(json.dumps({"type": "order_update", "id": 2}))
        await proxy._drop_unallowed_subscriptions(1, frozenset())
        assert market_q.empty()
        assert order_q.empty()

    asyncio.run(run())
