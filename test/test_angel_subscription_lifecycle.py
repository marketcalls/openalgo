"""Angel feed subscription lifecycle: SDK resubscribe state, batching, reconnect.

These tests pin the corrections for three defects found while checking whether a
second proxy client can share one Angel broker session without stopping the
first client's feed:

- The SDK's unsubscribe wrote its request envelope into the dictionary the
  SDK resubscribes from, so the next reconnect raised and restored nothing, and
  removed tokens were never taken out of that dictionary.
- A subscribe batch that came due while the adapter was disconnected was
  dropped, a batch could send a token that had already been unsubscribed, and a
  failed send was never retried.
- Recoverability: the proxy needs to know whether an
  adapter whose connected flag is false is still re-establishing its own
  connection, so that it does not destroy a shared feed in the middle of a
  reconnect.

Everything here runs without a network: the websocket is an in-memory fake that
records every frame, timers are fakes fired by the test, and the ZeroMQ
publisher is never created.
"""

from __future__ import annotations

import json
import logging
import struct
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
import websocket

# The package must load first: its __init__ imports the Angel adapter, which
# imports the package back, so importing the adapter first is circular.
import websocket_proxy  # noqa: F401

# isort: split
from broker.angel.streaming import angel_adapter as angel_module
from broker.angel.streaming.angel_adapter import AngelWebSocketAdapter
from broker.angel.streaming.smartWebSocketV2 import SmartWebSocketV2
from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter

# Instrument -> (token, broker exchange). Exchange types: NSE 1, NFO 2, BFO 4.
INSTRUMENTS = {
    ("RELIANCE", "NSE"): ("2885", "NSE"),
    ("INFY", "NSE"): ("1594", "NSE"),
    ("NIFTY25NOV2524000CE", "NFO"): ("40001", "NFO"),
    ("SENSEX25NOV2580000PE", "BFO"): ("80001", "BFO"),
}


class _FakeWire:
    """The websocket-client WebSocket beneath a WebSocketApp (``app.sock``):
    ``connected`` is true from the handshake until the transport is lost."""

    def __init__(self) -> None:
        self.connected = True


class FakeSocket:
    """In-memory stand-in for the SDK's websocket app: records what is sent."""

    def __init__(self, fail_sends: int = 0) -> None:
        self.frames: list[dict] = []
        self.fail_sends = fail_sends
        self.closed = False
        self.sock = _FakeWire()
        self.send_error: BaseException | None = None

    def lose_transport(self) -> None:
        """The broker side is gone and websocket-client has seen it: what the
        SDK's own reconnect finds while it waits to reopen (path B). The app
        keeps its WebSocket, which is no longer connected, and every send
        raises the error websocket-client raises for a closed socket."""
        self.sock.connected = False
        self.send_error = websocket.WebSocketConnectionClosedException("socket is already closed.")

    def send(self, payload: str) -> None:
        if self.send_error is not None:
            raise self.send_error
        if self.fail_sends:
            self.fail_sends -= 1
            raise ConnectionError("socket is closed")
        self.frames.append(json.loads(payload))

    def close(self) -> None:
        self.closed = True


class FakeTimer:
    """A timer that never runs on its own; the test fires it."""

    def __init__(self, registry: list[FakeTimer], delay: float, fn) -> None:
        self.delay = delay
        self.fn = fn
        self.cancelled = False
        self.started = False
        self.daemon = False
        self.fired = False
        registry.append(self)

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        assert self.started and not self.cancelled, "fired a timer that is not live"
        self.fn()


def _live_timers(timers: list[FakeTimer]) -> list[FakeTimer]:
    return [t for t in timers if t.started and not t.cancelled and not t.fired]


def _fire(timer: FakeTimer) -> None:
    timer.fired = True
    timer.fire()


def _base_init_stub(self, *args, **kwargs) -> None:
    # The real base constructor connects a ZeroMQ publisher; none is needed here.
    self.logger = logging.getLogger("test.angel.base")
    self.subscriptions = {}
    self.connected = False


def _token_info(symbol: str, exchange: str):
    found = INSTRUMENTS.get((symbol, exchange))
    if found is None:
        return None
    return {"token": found[0], "brexchange": found[1]}


@pytest.fixture
def angel(monkeypatch):
    """Build a real Angel adapter around the real SDK, with no network."""
    monkeypatch.setattr(BaseBrokerWebSocketAdapter, "__init__", _base_init_stub)
    monkeypatch.setattr(SmartWebSocketV2, "_logging_initialized", True)
    monkeypatch.setattr(SmartWebSocketV2, "_start_health_check", lambda self: None)
    monkeypatch.setattr(SmartWebSocketV2, "_stop_health_check", lambda self: None)
    monkeypatch.setattr(
        angel_module.SymbolMapper, "get_token_from_symbol", staticmethod(_token_info)
    )
    timers: list[FakeTimer] = []
    built: list[AngelWebSocketAdapter] = []

    def build() -> AngelWebSocketAdapter:
        adapter: Any = AngelWebSocketAdapter()
        built.append(adapter)
        adapter._timer_factory = lambda delay, fn: FakeTimer(timers, delay, fn)
        adapter.cleanup_zmq = lambda: None
        adapter.initialize(
            "angel",
            "CLIENT1",
            auth_data={"auth_token": "auth", "feed_token": "feed", "api_key": "key"},
        )
        return adapter

    yield build, timers
    for adapter in built:
        adapter.disconnect()


def _open(adapter: AngelWebSocketAdapter, socket: FakeSocket) -> None:
    """Simulate the SDK's websocket opening on ``socket``."""
    assert adapter.ws_client is not None
    adapter.ws_client.wsapp = socket
    adapter.ws_client._on_open(socket)


def _drop(adapter: AngelWebSocketAdapter, socket: FakeSocket) -> None:
    """Simulate the broker closing the connection (adapter-level close)."""
    socket.closed = True
    assert adapter.ws_client is not None
    adapter.ws_client._on_close(socket)


def _subscribed(frames: list[dict]) -> list[tuple[int, int, str]]:
    """Flatten subscribe frames into sorted (mode, exchangeType, token) rows."""
    rows = []
    for frame in frames:
        if frame["action"] != SmartWebSocketV2.SUBSCRIBE_ACTION:
            continue
        mode = frame["params"]["mode"]
        for group in frame["params"]["tokenList"]:
            for token in group["tokens"]:
                rows.append((mode, group["exchangeType"], token))
    return sorted(rows)


def _fresh_sdk() -> SmartWebSocketV2:
    sdk = SmartWebSocketV2("auth", "key", "CLIENT1", "feed")
    sdk.wsapp = FakeSocket()
    return sdk


# ---------------------------------------------------------------------------
# The SDK's resubscribe state
# ---------------------------------------------------------------------------


def test_sdk_unsubscribe_removes_exactly_the_requested_token_and_mode(monkeypatch) -> None:
    monkeypatch.setattr(SmartWebSocketV2, "_logging_initialized", True)
    sdk = _fresh_sdk()
    sdk.subscribe(
        "a", 2, [{"exchangeType": 2, "tokens": ["A", "B"]}, {"exchangeType": 1, "tokens": ["C"]}]
    )
    sdk.subscribe("b", 1, [{"exchangeType": 2, "tokens": ["A"]}])

    sdk.unsubscribe("c", 2, [{"exchangeType": 2, "tokens": ["A"]}])

    # Only integer modes remain: the unsubscribe envelope is not stored.
    assert set(sdk.input_request_dict) == {1, 2}
    sdk.wsapp = FakeSocket()
    sdk.resubscribe()
    assert _subscribed(sdk.wsapp.frames) == [(1, 2, "A"), (2, 1, "C"), (2, 2, "B")]


def test_sdk_duplicate_subscribe_and_repeated_unsubscribe_are_idempotent(monkeypatch) -> None:
    monkeypatch.setattr(SmartWebSocketV2, "_logging_initialized", True)
    sdk = _fresh_sdk()
    sdk.subscribe("a", 2, [{"exchangeType": 1, "tokens": ["A"]}])
    sdk.subscribe("a", 2, [{"exchangeType": 1, "tokens": ["A", "A"]}])
    sdk.unsubscribe("b", 2, [{"exchangeType": 1, "tokens": ["Z"]}])
    sdk.unsubscribe("b", 3, [{"exchangeType": 1, "tokens": ["A"]}])

    sdk.wsapp = FakeSocket()
    sdk.resubscribe()
    assert _subscribed(sdk.wsapp.frames) == [(2, 1, "A")]

    sdk.unsubscribe("c", 2, [{"exchangeType": 1, "tokens": ["A"]}])
    sdk.unsubscribe("c", 2, [{"exchangeType": 1, "tokens": ["A"]}])
    sdk.wsapp = FakeSocket()
    sdk.resubscribe()
    # The emptied mode is gone entirely: no empty subscribe is sent.
    assert sdk.wsapp.frames == []
    assert sdk.input_request_dict == {}


def test_sdk_depth_quota_refusal_records_nothing(monkeypatch) -> None:
    monkeypatch.setattr(SmartWebSocketV2, "_logging_initialized", True)
    sdk = _fresh_sdk()
    tokens = [str(n) for n in range(51)]
    with pytest.raises(Exception, match="Quota exceeded"):
        sdk.subscribe("d", SmartWebSocketV2.DEPTH, [{"exchangeType": 1, "tokens": tokens}])
    assert sdk.input_request_dict == {}
    assert sdk.wsapp is not None
    assert sdk.wsapp.frames == []


def test_sdk_state_survives_concurrent_mutation_and_resubscribe(monkeypatch) -> None:
    monkeypatch.setattr(SmartWebSocketV2, "_logging_initialized", True)
    sdk = _fresh_sdk()
    sdk.wsapp = FakeSocket()
    start = threading.Barrier(5, timeout=30)

    def churn(worker: int) -> None:
        start.wait()
        for n in range(300):
            token = f"{worker}-{n}"
            sdk.subscribe("s", 2, [{"exchangeType": 1, "tokens": [token]}])
            if n % 2:
                sdk.unsubscribe("u", 2, [{"exchangeType": 1, "tokens": [token]}])

    def replay() -> None:
        start.wait()
        for _ in range(300):
            sdk.resubscribe()

    with ThreadPoolExecutor(max_workers=5) as pool:
        running = [pool.submit(churn, worker) for worker in range(4)]
        running.append(pool.submit(replay))
        for one in running:
            one.result(timeout=30)
    expected = sorted(f"{w}-{n}" for w in range(4) for n in range(0, 300, 2))
    assert sorted(sdk.input_request_dict[2][1]) == expected


def test_sdk_reconnect_hands_resubscription_to_the_owner_when_asked(monkeypatch) -> None:
    monkeypatch.setattr(SmartWebSocketV2, "_logging_initialized", True)
    monkeypatch.setattr(SmartWebSocketV2, "_start_health_check", lambda self: None)
    sdk = _fresh_sdk()
    sdk.subscribe("a", 2, [{"exchangeType": 1, "tokens": ["A"]}])
    opened: list[object] = []
    monkeypatch.setattr(sdk, "on_open", opened.append)

    sdk.resubscribe_via_on_open = True
    socket = FakeSocket()
    sdk.wsapp = socket
    sdk._on_open(socket)

    # The owner's on_open runs and the SDK sends nothing of its own.
    assert opened == [socket]
    assert socket.frames == []


# ---------------------------------------------------------------------------
# Batching, outages, failed sends
# ---------------------------------------------------------------------------


def test_batch_due_while_disconnected_is_written_after_an_sdk_level_reconnect(angel) -> None:
    build, timers = angel
    adapter = build()
    first = FakeSocket()
    _open(adapter, first)
    adapter.subscribe("INFY", "NSE", 2)
    _fire(_live_timers(timers)[-1])
    assert _subscribed(first.frames) == [(2, 1, "1594")]

    adapter.subscribe("RELIANCE", "NSE", 2)
    batch = _live_timers(timers)[-1]
    adapter.connected = False  # the connection drops inside the batch window
    _fire(batch)
    assert _subscribed(first.frames) == [(2, 1, "1594")]

    # The SDK reconnects on its own (no new client object).
    second = FakeSocket()
    _open(adapter, second)
    assert adapter.connected is True
    assert _subscribed(second.frames) == [(2, 1, "1594"), (2, 1, "2885")]


@pytest.mark.parametrize("reconnect", ["sdk", "adapter"])
def test_a_token_removed_during_the_outage_is_not_restored(angel, reconnect) -> None:
    build, timers = angel
    adapter = build()
    first = FakeSocket()
    _open(adapter, first)
    adapter.subscribe("INFY", "NSE", 2)
    adapter.subscribe("RELIANCE", "NSE", 1)
    _fire(_live_timers(timers)[-1])

    _drop(adapter, first)
    assert adapter.connected is False
    assert adapter.unsubscribe("INFY", "NSE", 2)["status"] == "success"
    # No layer keeps the released token, including the SDK's own store.
    assert "1594" not in json.dumps(adapter.ws_client.input_request_dict)

    second = FakeSocket()
    if reconnect == "adapter":
        adapter._recreate_ws_client = lambda: _rebind_fresh_client(adapter)
        adapter._recreate_ws_client()
    _open(adapter, second)
    assert _subscribed(second.frames) == [(1, 1, "2885")]


def _rebind_fresh_client(adapter: AngelWebSocketAdapter) -> None:
    client = SmartWebSocketV2("auth", "key", "CLIENT1", "feed")
    adapter._bind_ws_client(client)
    adapter.ws_client = client


def test_a_subscription_cancelled_inside_the_batch_window_is_never_sent(angel) -> None:
    build, timers = angel
    adapter = build()
    socket = FakeSocket()
    _open(adapter, socket)

    adapter.subscribe("RELIANCE", "NSE", 2)
    adapter.subscribe("INFY", "NSE", 2)
    adapter.unsubscribe("INFY", "NSE", 2)
    _fire(_live_timers(timers)[-1])

    assert _subscribed(socket.frames) == [(2, 1, "2885")]


def test_repeated_reconnects_write_each_desired_subscription_once_per_connection(angel) -> None:
    build, timers = angel
    adapter = build()
    socket = FakeSocket()
    _open(adapter, socket)
    adapter.subscribe("RELIANCE", "NSE", 2)
    adapter.subscribe("NIFTY25NOV2524000CE", "NFO", 1)
    adapter.subscribe("RELIANCE", "NSE", 2)  # duplicate owner request
    _fire(_live_timers(timers)[-1])
    expected = [(1, 2, "40001"), (2, 1, "2885")]
    assert _subscribed(socket.frames) == expected

    for _cycle in range(3):
        adapter.connected = False
        socket = FakeSocket()
        _open(adapter, socket)
        for timer in _live_timers(timers):
            if timer.fn == adapter._process_batch_subscriptions:
                _fire(timer)
        assert _subscribed(socket.frames) == expected


def test_grouping_keeps_mode_exchange_and_token_semantics(angel) -> None:
    build, timers = angel
    adapter = build()
    socket = FakeSocket()
    _open(adapter, socket)
    adapter.subscribe("RELIANCE", "NSE", 2)
    adapter.subscribe("NIFTY25NOV2524000CE", "NFO", 2)
    adapter.subscribe("SENSEX25NOV2580000PE", "BFO", 1)
    adapter.subscribe("INFY", "NSE", 1)
    _fire(_live_timers(timers)[-1])

    by_mode = {f["params"]["mode"]: f["params"]["tokenList"] for f in socket.frames}
    assert sorted(by_mode) == [1, 2]
    assert sorted((g["exchangeType"], g["tokens"]) for g in by_mode[2]) == [
        (1, ["2885"]),
        (2, ["40001"]),
    ]
    assert sorted((g["exchangeType"], g["tokens"]) for g in by_mode[1]) == [
        (1, ["1594"]),
        (4, ["80001"]),
    ]


def test_a_failed_send_is_retried_with_backoff_and_not_reported_as_written(angel) -> None:
    build, timers = angel
    adapter = build()
    socket = FakeSocket()
    _open(adapter, socket)
    socket.fail_sends = 1

    adapter.subscribe("RELIANCE", "NSE", 2)
    batch = _live_timers(timers)[-1]
    _fire(batch)

    assert socket.frames == []
    assert adapter.pending_subscription_ids() == ["RELIANCE_NSE_2"]
    retry = _live_timers(timers)[-1]
    assert retry is not batch
    assert retry.delay > adapter.batch_delay

    _fire(retry)
    assert _subscribed(socket.frames) == [(2, 1, "2885")]
    assert adapter.pending_subscription_ids() == []


def test_retries_are_bounded_and_the_reconnect_still_replays(angel, caplog) -> None:
    build, timers = angel
    adapter = build()
    socket = FakeSocket(fail_sends=10_000)
    _open(adapter, socket)
    adapter.subscribe("RELIANCE", "NSE", 2)

    fired = 0
    while _live_timers(timers):
        _fire(_live_timers(timers)[-1])
        fired += 1
        assert fired <= adapter.MAX_SUBSCRIBE_RETRIES + 1
    assert fired == adapter.MAX_SUBSCRIBE_RETRIES + 1
    assert adapter.pending_subscription_ids() == ["RELIANCE_NSE_2"]
    assert any("replayed on reconnect" in r.getMessage() for r in caplog.records)

    adapter.connected = False
    healthy = FakeSocket()
    _open(adapter, healthy)
    assert _subscribed(healthy.frames) == [(2, 1, "2885")]
    assert adapter.pending_subscription_ids() == []


def test_shutdown_with_a_pending_batch_sends_nothing_and_claims_nothing(angel, caplog) -> None:
    build, timers = angel
    adapter = build()
    socket = FakeSocket()
    _open(adapter, socket)
    adapter.subscribe("RELIANCE", "NSE", 2)
    batch = _live_timers(timers)[-1]

    adapter.disconnect()

    assert batch.cancelled is True
    assert adapter.pending_subscription_ids() == []
    assert adapter.subscriptions == {}
    assert socket.frames == []
    # A callback already past its timer when shutdown began must not send.
    adapter._process_batch_subscriptions()
    assert socket.frames == []


# ---------------------------------------------------------------------------
# Recoverability - what the proxy reads before evicting a shared adapter
# ---------------------------------------------------------------------------


class _Thread:
    def __init__(self, alive: bool) -> None:
        self._alive = alive

    def is_alive(self) -> bool:
        return self._alive


def test_recovering_while_the_connection_thread_or_a_reconnect_timer_is_live(angel) -> None:
    build, timers = angel
    adapter = build()
    adapter.connected = False

    adapter._connect_thread = _Thread(alive=True)
    assert adapter.is_recovering() is True

    adapter._connect_thread = _Thread(alive=False)
    assert adapter.is_recovering() is False  # retries exhausted, nothing pending

    socket = FakeSocket()
    _open(adapter, socket)
    assert adapter.is_recovering() is False  # connected is not "recovering"
    _drop(adapter, socket)  # schedules a reconnect timer
    assert adapter.connected is False
    assert adapter.is_recovering() is True

    adapter.disconnect()
    assert adapter.is_recovering() is False


def test_recovering_holds_for_the_whole_reconnect_attempt(angel, monkeypatch) -> None:
    build, timers = angel
    adapter = build()
    adapter.connected = False
    seen: list[bool] = []

    def recreate() -> None:
        seen.append(adapter.is_recovering())
        _rebind_fresh_client(adapter)

    monkeypatch.setattr(adapter, "_recreate_ws_client", recreate)
    started: list[str] = []

    class _NoThread:
        def __init__(self, target, daemon, name) -> None:
            self.name = name

        def start(self) -> None:
            started.append(self.name)

        def is_alive(self) -> bool:
            return True

        def join(self, timeout=None) -> None:
            return None

    adapter._thread_factory = _NoThread
    adapter._attempt_reconnection()

    assert seen == [True]
    assert started == ["AngelWSReconnect"]
    assert adapter.is_recovering() is True


def test_recovering_is_false_once_the_adapter_gives_up(angel) -> None:
    build, timers = angel
    adapter = build()
    adapter.connected = False
    adapter.reconnect_attempts = adapter.max_reconnect_attempts
    adapter._schedule_reconnection()
    assert adapter.running is False
    assert adapter.is_recovering() is False


# ---------------------------------------------------------------------------
# Cross-layer: proxy ownership -> Angel adapter -> SDK -> socket
# ---------------------------------------------------------------------------


def _proxy_over(adapter_or_wrapper):
    import asyncio
    from collections import defaultdict

    from websocket_proxy.server import WebSocketProxy

    proxy: Any = WebSocketProxy.__new__(WebSocketProxy)
    proxy.clients = {1: object()}
    proxy.user_mapping = {1: "alice"}
    proxy.broker_adapters = {"alice": adapter_or_wrapper}
    proxy.user_broker_mapping = {"alice": "angel"}
    proxy.order_subscribers = defaultdict(set)
    proxy.subscriptions = {}
    proxy.subscription_index = defaultdict(set)
    proxy.auth_kind = {}
    proxy.device_sockets = {}
    proxy._device_auth_failures = {}
    errors: list[tuple] = []

    async def send_message(_client_id, _message) -> None:
        return None

    async def send_error(client_id, code, message, request_id=None) -> None:
        errors.append((client_id, code, message))

    proxy.send_message = send_message
    proxy.send_error = send_error

    def run(coro) -> None:
        asyncio.run(coro)

    return proxy, run, errors


def _pooled(adapter: AngelWebSocketAdapter):
    from websocket_proxy.broker_factory import _PooledAdapterWrapper
    from websocket_proxy.connection_manager import ConnectionPool

    pool = ConnectionPool.__new__(ConnectionPool)
    pool.lock = threading.RLock()
    pool.logger = logging.getLogger("test.angel.pool")
    pool.broker_name = "angel"
    pool.user_id = "alice"
    pool.adapters = [adapter]
    pool.adapter_symbol_counts = [0]
    pool.max_symbols = 1000
    pool.max_connections = 1
    pool.subscription_map = {}
    pool.subscription_depths = {}
    pool.peak_total_symbols = 0
    pool.peak_connections_used = 0
    pool.peak_symbol_counts = []
    pool.initialized = True
    pool.connected = True
    wrapper = _PooledAdapterWrapper.__new__(_PooledAdapterWrapper)
    wrapper._adapter_class = AngelWebSocketAdapter
    wrapper._broker_name = "angel"
    wrapper._pool = pool
    wrapper._user_id = "alice"
    wrapper.logger = logging.getLogger("test.angel.wrapper")
    return wrapper


def _flush(adapter: AngelWebSocketAdapter, timers: list[FakeTimer]) -> None:
    for timer in _live_timers(timers):
        if timer.fn == adapter._process_batch_subscriptions:
            _fire(timer)


@pytest.mark.parametrize("pooled", [False, True], ids=["unpooled", "pooled"])
def test_second_client_login_during_reconnect_keeps_the_first_clients_feed(
    angel, monkeypatch, pooled
) -> None:
    from websocket_proxy import broker_factory
    from websocket_proxy import server as proxy_server

    build, timers = angel
    adapter = build()
    shared = _pooled(adapter) if pooled else adapter
    proxy, run, errors = _proxy_over(shared)

    def no_new_adapter(_broker):
        raise AssertionError("a login replaced the shared adapter during a reconnect")

    monkeypatch.setattr(proxy_server, "verify_api_key", lambda key: "alice")
    monkeypatch.setattr(proxy_server, "get_broker_name", lambda key: "angel")
    monkeypatch.setattr(proxy_server, "create_broker_adapter", no_new_adapter)
    monkeypatch.setattr(broker_factory, "cleanup_pools_for_user", lambda *a, **k: 0)

    first = FakeSocket()
    _open(adapter, first)
    run(
        proxy.subscribe_client(
            1,
            {
                "symbols": [
                    {"symbol": "RELIANCE", "exchange": "NSE"},
                    {"symbol": "NIFTY25NOV2524000CE", "exchange": "NFO"},
                ],
                "mode": "Quote",
            },
        )
    )
    run(
        proxy.subscribe_client(
            1, {"symbols": [{"symbol": "INFY", "exchange": "NSE"}], "mode": "LTP"}
        )
    )
    _flush(adapter, timers)
    assert _subscribed(first.frames) == [(1, 1, "1594"), (2, 1, "2885"), (2, 2, "40001")]

    # The broker drops the connection; the adapter starts its own reconnect.
    _drop(adapter, first)
    assert adapter.connected is False and adapter.is_recovering() is True

    # A second client (a capture tool, say) connects and logs in meanwhile.
    proxy.clients[2] = object()
    run(proxy.authenticate_client(2, {"api_key": "placeholder"}))
    assert errors == []
    assert proxy.broker_adapters["alice"] is shared

    # During the outage: a duplicate owner, a new symbol, an exclusive release
    # and a shared release.
    run(
        proxy.subscribe_client(
            2, {"symbols": [{"symbol": "RELIANCE", "exchange": "NSE"}], "mode": "Quote"}
        )
    )
    run(
        proxy.subscribe_client(
            2, {"symbols": [{"symbol": "SENSEX25NOV2580000PE", "exchange": "BFO"}], "mode": "LTP"}
        )
    )
    run(
        proxy.unsubscribe_client(
            1, {"symbols": [{"symbol": "NIFTY25NOV2524000CE", "exchange": "NFO"}], "mode": "Quote"}
        )
    )
    run(
        proxy.unsubscribe_client(
            1, {"symbols": [{"symbol": "RELIANCE", "exchange": "NSE"}], "mode": "Quote"}
        )
    )
    _flush(adapter, timers)

    desired = [(1, 1, "1594"), (1, 4, "80001"), (2, 1, "2885")]

    # SDK-level reconnect: the same client object reopens.
    second = FakeSocket()
    _open(adapter, second)
    _flush(adapter, timers)
    assert _subscribed(second.frames) == desired

    # Adapter-level reconnect: a fresh SDK client is built and opened.
    _drop(adapter, second)
    sockets: list[FakeSocket] = []

    def fake_connect(sdk) -> None:
        sock = FakeSocket()
        sockets.append(sock)
        sdk.wsapp = sock
        sdk._on_open(sock)

    class _InlineThread:
        def __init__(self, target, daemon, name) -> None:
            self._target = target

        def start(self) -> None:
            self._target()

        def is_alive(self) -> bool:
            return False

    monkeypatch.setattr(SmartWebSocketV2, "connect", fake_connect)
    monkeypatch.setattr(angel_module, "get_auth_token", lambda *a, **k: "auth")
    monkeypatch.setattr(angel_module, "get_feed_token", lambda *a, **k: "feed")
    adapter._thread_factory = _InlineThread
    reconnect = [t for t in _live_timers(timers) if t.fn == adapter._attempt_reconnection]
    assert len(reconnect) == 1
    _fire(reconnect[0])
    _flush(adapter, timers)
    assert len(sockets) == 1
    assert _subscribed(sockets[0].frames) == desired

    # Client 1 leaves: only what it owned alone is released at the broker.
    run(proxy.cleanup_client(1))
    unsubscribed = [
        f for f in sockets[0].frames if f["action"] == SmartWebSocketV2.UNSUBSCRIBE_ACTION
    ]
    assert [(f["params"]["mode"], f["params"]["tokenList"]) for f in unsubscribed] == [
        (1, [{"exchangeType": 1, "tokens": ["1594"]}])
    ]
    assert set(proxy.subscription_index) == {
        ("RELIANCE", "NSE", 2),
        ("SENSEX25NOV2580000PE", "BFO", 1),
    }

    # Client 2 leaves: the last live client tears the shared adapter down.
    run(proxy.cleanup_client(2))
    assert "alice" not in proxy.broker_adapters
    assert adapter.running is False
    assert adapter.subscriptions == {}
    assert dict(proxy.subscription_index) == {}


def test_two_hundred_churn_cycles_leave_every_registry_bounded(angel) -> None:
    # The resource-audit measurement: drive subscribe, release, failed writes
    # and reconnects repeatedly and check that nothing accumulates.
    build, timers = angel
    adapter = build()
    socket = FakeSocket()
    _open(adapter, socket)
    adapter.subscribe("RELIANCE", "NSE", 2)  # one subscription that persists
    _flush(adapter, timers)

    for cycle in range(200):
        adapter.subscribe("INFY", "NSE", 1)
        adapter.subscribe("NIFTY25NOV2524000CE", "NFO", 2)
        if cycle % 3 == 0:
            socket.fail_sends = 1
        _flush(adapter, timers)
        _flush(adapter, timers)  # a retry, when the first write failed
        adapter.unsubscribe("INFY", "NSE", 1)
        adapter.unsubscribe("NIFTY25NOV2524000CE", "NFO", 2)
        if cycle % 10 == 0:
            adapter.connected = False
            socket = FakeSocket()
            _open(adapter, socket)

        assert set(adapter.subscriptions) == {"RELIANCE_NSE_2"}
        assert adapter.pending_subscription_ids() == []
        assert set(adapter._written) <= {"RELIANCE_NSE_2"}
        assert len(adapter._token_index) == 1
        assert adapter.ws_client.input_request_dict == {2: {1: ["2885"]}}
        assert len(_live_timers(timers)) <= 1


# ---------------------------------------------------------------------------
# Path B release: an unsubscribe while the SDK reconnects by itself
# ---------------------------------------------------------------------------
#
# Found by the controlled fault-injection harness (cases CANCEL-BOOKKEEPING-B
# and R14b, 17 November 2026). The first loss of a connection goes to the SDK's
# own _on_error, which waits and reopens without ever calling the adapter's
# _on_close, so the adapter keeps reading connected while the socket is closed.
# An unsubscribe then took the token out of the adapter's desired state, the
# send raised, and the adapter answered error. The pool restored its mapping and
# the proxy kept the owner of a token the adapter no longer held, so the
# reconnect did not restore it and the next subscribe to it was answered
# "Already subscribed" by the pool and never written: acknowledged, no ticks.


def _quote_packet(token: str, exchange_type: int, ltp: int = 250000) -> bytes:
    """A Quote-mode packet in the layout the SDK's binary parser reads."""
    head = struct.pack(
        "<BB25sqqq", 2, exchange_type, token.encode().ljust(25, b"\x00"), 1, 1_700_000_000_000, ltp
    )
    return head + struct.pack(
        "<qqqddqqqq", 1, ltp, 1000, 500.0, 400.0, ltp - 100, ltp + 100, ltp - 200, ltp - 50
    )


class _Session:
    """A real proxy over a real pool over a real Angel adapter and SDK, with
    the proxy's replies and the adapter's published ticks captured."""

    def __init__(self, angel, monkeypatch, clients=(1,)) -> None:
        build, self.timers = angel
        self.monkeypatch = monkeypatch
        self.adapter = build()
        wrapper = _pooled(self.adapter)
        self.pool = wrapper._pool
        self.proxy, self._run, self.errors = _proxy_over(wrapper)
        self.replies: list[tuple[int, dict]] = []

        async def send_message(client_id, message) -> None:
            self.replies.append((client_id, message))

        self.proxy.send_message = send_message
        for client in clients:
            self.proxy.clients[client] = object()
            self.proxy.user_mapping[client] = "alice"
        self.published: list[dict] = []
        self.adapter.publish_market_data = lambda topic, data: self.published.append(data)

    def _request(self, kind: str, client: int, symbol: str, exchange: str) -> dict:
        handler = (
            self.proxy.subscribe_client if kind == "subscribe" else self.proxy.unsubscribe_client
        )
        before = len(self.replies)
        self._run(
            handler(
                client, {"symbols": [{"symbol": symbol, "exchange": exchange}], "mode": "Quote"}
            )
        )
        assert self.errors == []
        replies = [m for c, m in self.replies[before:] if c == client and m.get("type") == kind]
        assert len(replies) == 1
        return replies[0]

    def subscribe(self, client: int, symbol: str, exchange: str) -> dict:
        return self._request("subscribe", client, symbol, exchange)

    def unsubscribe(self, client: int, symbol: str, exchange: str) -> dict:
        return self._request("unsubscribe", client, symbol, exchange)

    def flush(self) -> None:
        _flush(self.adapter, self.timers)

    def tick(self, socket: FakeSocket, token: str, exchange_type: int) -> list[str]:
        """Deliver one synthetic tick through the SDK and return what was published."""
        before = len(self.published)
        self.adapter.ws_client._on_data(socket, _quote_packet(token, exchange_type), 2, False)
        return [d["symbol"] for d in self.published[before:]]

    def owners(self, symbol: str, exchange: str) -> set:
        return set(self.proxy.subscription_index.get((symbol, exchange, 2), set()))

    def sdk_reconnect(self, before_open=None) -> FakeSocket:
        """Drive the SDK's own reconnect (its real _on_error) onto a new socket.

        The adapter's _on_close never runs, which is path B. ``before_open``
        runs after the SDK has discarded the old websocket app and before the
        new one opens, the stretch in which the SDK has no socket at all.
        """
        sdk = self.adapter.ws_client
        sdk.retry_delay = 0
        new = FakeSocket()

        def fake_connect(client) -> None:
            assert client.wsapp is None
            if before_open is not None:
                before_open()
            client.wsapp = new
            client._on_open(new)

        self.monkeypatch.setattr(SmartWebSocketV2, "connect", fake_connect)
        sdk._on_error(
            sdk.wsapp,
            websocket.WebSocketConnectionClosedException("Connection to remote host was lost."),
        )
        return new


def _unsubscribed(frames: list[dict]) -> list[tuple[int, int, str]]:
    rows = []
    for frame in frames:
        if frame["action"] != SmartWebSocketV2.UNSUBSCRIBE_ACTION:
            continue
        for group in frame["params"]["tokenList"]:
            for token in group["tokens"]:
                rows.append((frame["params"]["mode"], group["exchangeType"], token))
    return sorted(rows)


def _start(session: _Session, *clients_symbols) -> FakeSocket:
    first = FakeSocket()
    _open(session.adapter, first)
    for client, symbol, exchange in clients_symbols:
        assert session.subscribe(client, symbol, exchange)["status"] == "success"
    session.flush()
    return first


def _released_everywhere(session: _Session, symbol: str, exchange: str, token: str) -> None:
    cid = f"{symbol}_{exchange}_2"
    assert cid not in session.adapter.subscriptions
    assert cid not in session.adapter.pending_subscription_ids()
    assert cid not in session.adapter._written
    assert (symbol, exchange, 2) not in session.pool.subscription_map
    assert session.owners(symbol, exchange) == set()
    assert token not in json.dumps(session.adapter.ws_client.input_request_dict)


@pytest.mark.parametrize("when", ["closed_socket", "no_socket"])
def test_path_b_release_completes_and_a_fresh_subscribe_streams_again(
    angel, monkeypatch, when
) -> None:
    # Tests A and B of the correction: the release during the SDK's own
    # reconnect is a completed release in every registry, the reconnect does
    # not restore it, and the same client subscribing again afterwards gets a
    # genuinely new broker subscription and ticks.
    s = _Session(angel, monkeypatch)
    first = _start(s, (1, "RELIANCE", "NSE"), (1, "INFY", "NSE"))
    assert _subscribed(first.frames) == [(2, 1, "1594"), (2, 1, "2885")]
    first.lose_transport()

    def release() -> None:
        assert s.adapter.connected is True  # path B: the adapter is never told
        reply = s.unsubscribe(1, "RELIANCE", "NSE")
        assert reply["status"] == "success", reply
        assert [x["symbol"] for x in reply["successful"]] == ["RELIANCE"]
        _released_everywhere(s, "RELIANCE", "NSE", "2885")
        assert s.pool.adapter_symbol_counts == [1]

    if when == "closed_socket":
        # During the SDK's wait: the old app is still there, its socket closed.
        release()
        second = s.sdk_reconnect()
    else:
        # After the SDK has dropped the old app and before it opens the next.
        second = s.sdk_reconnect(before_open=release)

    assert _subscribed(second.frames) == [(2, 1, "1594")]
    assert s.tick(second, "2885", 1) == []

    reply = s.subscribe(1, "RELIANCE", "NSE")
    assert reply["status"] == "success"
    assert ("RELIANCE", "NSE", 2) in s.pool.subscription_map
    assert s.adapter.pending_subscription_ids() == ["RELIANCE_NSE_2"]
    s.flush()
    assert [row for row in _subscribed(second.frames) if row[2] == "2885"] == [(2, 1, "2885")]
    assert s.adapter._written["RELIANCE_NSE_2"] == s.adapter._connection_generation
    assert s.owners("RELIANCE", "NSE") == {1}
    assert s.tick(second, "2885", 1) == ["RELIANCE"]


def test_path_b_release_by_one_of_two_owners_keeps_the_others_feed(angel, monkeypatch) -> None:
    # Test C: a shared release is a local commit in the proxy; the pool, the
    # adapter and the broker subscription stay for the remaining owner.
    s = _Session(angel, monkeypatch, clients=(1, 2))
    first = _start(s, (1, "RELIANCE", "NSE"), (2, "RELIANCE", "NSE"))
    first.lose_transport()
    calls: list[tuple] = []
    real_unsubscribe = s.adapter.unsubscribe

    def counted_unsubscribe(*args, **kwargs):
        calls.append(args)
        return real_unsubscribe(*args, **kwargs)

    s.adapter.unsubscribe = counted_unsubscribe

    assert s.unsubscribe(1, "RELIANCE", "NSE")["status"] == "success"
    assert calls == []
    assert s.owners("RELIANCE", "NSE") == {2}
    assert ("RELIANCE", "NSE", 2) in s.pool.subscription_map
    assert "RELIANCE_NSE_2" in s.adapter.subscriptions

    second = s.sdk_reconnect()
    assert _subscribed(second.frames) == [(2, 1, "2885")]
    assert s.tick(second, "2885", 1) == ["RELIANCE"]


def test_path_a_release_is_unchanged(angel, monkeypatch) -> None:
    # Test D: when the adapter itself sees the close it reads disconnected, sends
    # nothing, drops the token from the SDK store and answers success.
    s = _Session(angel, monkeypatch)
    first = _start(s, (1, "RELIANCE", "NSE"), (1, "INFY", "NSE"))
    _drop(s.adapter, first)
    assert s.adapter.connected is False

    assert s.unsubscribe(1, "RELIANCE", "NSE")["status"] == "success"
    assert _unsubscribed(first.frames) == []
    _released_everywhere(s, "RELIANCE", "NSE", "2885")

    second = FakeSocket()
    _rebind_fresh_client(s.adapter)
    _open(s.adapter, second)
    assert _subscribed(second.frames) == [(2, 1, "1594")]


def test_connected_release_sends_the_unsubscribe_and_clears_every_registry(
    angel, monkeypatch
) -> None:
    # Test E: the ordinary path.
    s = _Session(angel, monkeypatch)
    first = _start(s, (1, "RELIANCE", "NSE"), (1, "INFY", "NSE"))

    assert s.unsubscribe(1, "RELIANCE", "NSE")["status"] == "success"
    assert _unsubscribed(first.frames) == [(2, 1, "2885")]
    _released_everywhere(s, "RELIANCE", "NSE", "2885")
    assert s.pool.adapter_symbol_counts == [1]


@pytest.mark.parametrize(
    "error",
    [RuntimeError("request refused"), websocket.WebSocketTimeoutException("timed out")],
    ids=["refused", "timeout"],
)
def test_a_send_failure_on_a_live_connection_keeps_its_error_and_rollback(
    angel, monkeypatch, caplog, error
) -> None:
    # Test F: the correction is confined to a closed connection. A send that
    # fails while the connection is still up is answered as before: the proxy
    # reports the error, the pool restores its mapping and the owner is kept.
    # (Before and after this change the adapter has already dropped the token
    # from its own desired state by then; that is reported separately and not
    # changed here.)
    s = _Session(angel, monkeypatch)
    first = _start(s, (1, "RELIANCE", "NSE"))
    first.send_error = error
    assert first.sock.connected is True

    with caplog.at_level(logging.ERROR, logger="angel_websocket"):
        reply = s.unsubscribe(1, "RELIANCE", "NSE")
    assert reply["status"] == "error"
    assert [x["symbol"] for x in reply["failed"]] == ["RELIANCE"]
    assert ("RELIANCE", "NSE", 2) in s.pool.subscription_map
    assert s.owners("RELIANCE", "NSE") == {1}
    assert any("Error unsubscribing from RELIANCE.NSE" in r.getMessage() for r in caplog.records)


def test_closed_transport_classification(monkeypatch) -> None:
    monkeypatch.setattr(SmartWebSocketV2, "_logging_initialized", True)
    sdk = _fresh_sdk()
    live = sdk.wsapp
    assert live is not None
    closed_errors = [
        websocket.WebSocketConnectionClosedException("socket is already closed."),
        ConnectionResetError(10054, "reset by peer"),
        BrokenPipeError(32, "broken pipe"),
        ConnectionAbortedError(10053, "aborted"),
    ]
    other_errors = [
        RuntimeError("request refused"),
        websocket.WebSocketTimeoutException("timed out"),
        ConnectionError("socket is closed"),
        ValueError("bad request"),
    ]
    for err in closed_errors:
        assert sdk.send_failed_on_closed_transport(err) is True, err
    for err in other_errors:
        assert sdk.send_failed_on_closed_transport(err) is False, err

    # Any failure while there is no open connection is a closed-transport failure.
    live.sock.connected = False
    assert sdk.send_failed_on_closed_transport(RuntimeError("x")) is True
    live.sock = None
    assert sdk.send_failed_on_closed_transport(RuntimeError("x")) is True
    sdk.wsapp = None
    assert sdk.send_failed_on_closed_transport(AttributeError("'NoneType' has no send")) is True


def test_path_b_release_inside_the_batch_window_or_retry_is_never_sent(angel, monkeypatch) -> None:
    # Test G: the 500 ms window and the write retry keep their guarantees when
    # the release happens during the SDK's own reconnect.
    s = _Session(angel, monkeypatch)
    first = _start(s, (1, "INFY", "NSE"))
    first.lose_transport()

    # Released inside the batch window: never written, never retried.
    assert s.subscribe(1, "NIFTY25NOV2524000CE", "NFO")["status"] == "success"
    assert s.unsubscribe(1, "NIFTY25NOV2524000CE", "NFO")["status"] == "success"
    s.flush()
    assert s.adapter.pending_subscription_ids() == []

    # Released while its failed write waits for a retry.
    assert s.subscribe(1, "SENSEX25NOV2580000PE", "BFO")["status"] == "success"
    s.flush()  # the write raises on the closed socket and a retry is armed
    assert s.adapter.pending_subscription_ids() == ["SENSEX25NOV2580000PE_BFO_2"]
    assert s.unsubscribe(1, "SENSEX25NOV2580000PE", "BFO")["status"] == "success"
    assert s.adapter.pending_subscription_ids() == []
    s.flush()

    _released_everywhere(s, "NIFTY25NOV2524000CE", "NFO", "40001")
    _released_everywhere(s, "SENSEX25NOV2580000PE", "BFO", "80001")
    second = s.sdk_reconnect()
    assert _subscribed(second.frames) == [(2, 1, "1594")]


def test_a_release_racing_the_reconnect_replay_is_not_resurrected(angel, monkeypatch) -> None:
    # Test H: the replay groups its snapshot under the lock and writes it
    # outside, so a release can land between the two. The released token must
    # not come back into any registry, must not reach a client and must not be
    # restored by the next reconnect.
    s = _Session(angel, monkeypatch)
    first = _start(s, (1, "RELIANCE", "NSE"), (1, "INFY", "NSE"))
    first.lose_transport()

    real_write = s.adapter._write_groups
    raced: list[dict] = []

    def racing_write(client, groups, generation, origin):
        if origin == "resub" and not raced:
            raced.append(s.unsubscribe(1, "RELIANCE", "NSE"))
        return real_write(client, groups, generation, origin)

    monkeypatch.setattr(s.adapter, "_write_groups", racing_write)
    second = s.sdk_reconnect()

    assert raced and raced[0]["status"] == "success"
    assert "RELIANCE_NSE_2" not in s.adapter.subscriptions
    assert "RELIANCE_NSE_2" not in s.adapter.pending_subscription_ids()
    assert "RELIANCE_NSE_2" not in s.adapter._written
    assert ("RELIANCE", "NSE", 2) not in s.pool.subscription_map
    assert s.owners("RELIANCE", "NSE") == set()
    assert s.tick(second, "2885", 1) == []
    # Known residual, older than this correction and not changed by it: the
    # snapshot was taken before the release, so this one connection carries an
    # unsubscribe for the token followed by the stale replay's subscribe, and
    # that subscribe records the token in the SDK's own store again. Nothing
    # decides from either: the store is not used to resubscribe while the
    # adapter replays its own desired state, the ticks are dropped above, and
    # the next open writes only what is desired. Closing it needs its own
    # change (an unsubscribe for ids released while a write was in flight).
    assert [f["action"] for f in second.frames] == [
        SmartWebSocketV2.UNSUBSCRIBE_ACTION,
        SmartWebSocketV2.SUBSCRIBE_ACTION,
    ]
    assert "2885" in json.dumps(s.adapter.ws_client.input_request_dict)

    monkeypatch.setattr(s.adapter, "_write_groups", real_write)
    second.lose_transport()
    third = s.sdk_reconnect()
    assert _subscribed(third.frames) == [(2, 1, "1594")]
