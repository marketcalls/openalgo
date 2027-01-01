"""A second client's login must never stop the feed another client is using.

Every client of one user shares one broker adapter in the proxy
(``broker_adapters[user_id]``). Before this change a login that found that
adapter with ``connected`` false evicted and disconnected it, built a new one
and restored nothing, so a client that was already streaming silently lost its
broker subscriptions while still being registered as their owner.

These tests drive the production proxy methods with no port, socket, thread or
ZeroMQ context. The adapters are in-memory fakes that record what the broker
side would hold.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import defaultdict
from typing import Any

import pytest

from websocket_proxy import broker_factory
from websocket_proxy import server as proxy_server
from websocket_proxy.broker_factory import _PooledAdapterWrapper
from websocket_proxy.connection_manager import ConnectionPool
from websocket_proxy.server import WebSocketProxy

USER = "alice"


class _FeedAdapter:
    """Records the broker-side subscription set an adapter would hold."""

    def __init__(self, *, connected: bool = True, recovering: bool | None = None) -> None:
        self.connected = connected
        self._recovering = recovering
        self.live: dict[tuple[str, str, int], int] = {}
        self.subscribe_calls: list[tuple[str, str, int, int]] = []
        self.unsubscribe_calls: list[tuple[str, str, int]] = []
        self.disconnect_calls = 0
        self.subscribe_outcomes: dict[tuple[str, str, int], Any] = {}

    def is_recovering(self) -> bool | None:
        return self._recovering

    def initialize(self, broker_name: str, user_id: str, *args, **kwargs) -> None:
        return None

    def connect(self) -> None:
        self.connected = True

    def subscribe(self, symbol: str, exchange: str, mode: int, depth_level: int = 5) -> Any:
        key = (symbol, exchange, mode)
        self.subscribe_calls.append((symbol, exchange, mode, depth_level))
        outcome = self.subscribe_outcomes.get(key, {"status": "success"})
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome.get("status") == "success":
            self.live[key] = depth_level
        return outcome

    def unsubscribe(self, symbol: str, exchange: str, mode: int) -> dict[str, str]:
        self.unsubscribe_calls.append((symbol, exchange, mode))
        self.live.pop((symbol, exchange, mode), None)
        return {"status": "success"}

    def disconnect(self) -> None:
        self.disconnect_calls += 1
        self.connected = False
        self.live.clear()

    def is_auth_error(self, message: str) -> bool:
        return False

    def clear_auth_cache_for_user(self, user_id: str) -> None:
        return None


class _LegacyAdapter(_FeedAdapter):
    """An adapter that declares no recovery signal, as most brokers do."""

    is_recovering = None  # type: ignore[assignment]


def _row(symbol: str, exchange: str, mode: int, depth: int = 5) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "exchange": exchange,
        "mode": mode,
        "depth_level": depth,
        "broker": "angel",
    }


def _proxy(
    adapter: Any,
    owners: dict[int, list[dict[str, Any]]],
    *,
    live: set[int],
    broker: str = "angel",
) -> tuple[WebSocketProxy, list[dict[str, Any]], list[tuple]]:
    proxy: Any = WebSocketProxy.__new__(WebSocketProxy)
    proxy.clients = {client_id: object() for client_id in live}
    proxy.user_mapping = dict.fromkeys(owners, USER)
    proxy.broker_adapters = {USER: adapter} if adapter is not None else {}
    proxy.user_broker_mapping = {USER: broker}
    proxy.order_subscribers = defaultdict(set)
    proxy.subscriptions = {}
    proxy.subscription_index = defaultdict(set)
    proxy.auth_kind = {}
    proxy.device_sockets = {}
    proxy._device_auth_failures = {}
    for client_id, rows in owners.items():
        proxy.subscriptions[client_id] = {json.dumps(row) for row in rows}
        for row in rows:
            proxy.subscription_index[(row["symbol"], row["exchange"], row["mode"])].add(client_id)
    messages: list[dict[str, Any]] = []
    errors: list[tuple] = []

    async def send_message(_client_id: int, message: dict[str, Any]) -> None:
        messages.append(message)

    async def send_error(client_id: int, code: str, message: str, request_id=None) -> None:
        errors.append((client_id, code, message))

    proxy.send_message = send_message
    proxy.send_error = send_error
    return proxy, messages, errors


@pytest.fixture
def login(monkeypatch):
    """Route authenticate_client to queued replacement adapters."""
    created: list[Any] = []
    replacements: list[Any] = []
    pool_cleanups: list[tuple] = []

    def create(broker_name: str) -> Any:
        assert replacements, "the proxy built an adapter the test did not expect"
        adapter = replacements.pop(0)
        created.append(adapter)
        return adapter

    def count_cleanup(user_id: str, broker_name: str | None = None) -> int:
        pool_cleanups.append((user_id, broker_name))
        return 0

    monkeypatch.setattr(proxy_server, "verify_api_key", lambda key: USER)
    monkeypatch.setattr(proxy_server, "get_broker_name", lambda key: "angel")
    monkeypatch.setattr(proxy_server, "create_broker_adapter", create)
    monkeypatch.setattr(
        broker_factory,
        "cleanup_pools_for_user",
        count_cleanup,
    )
    return replacements, created, pool_cleanups


def _authenticate(proxy: WebSocketProxy, client_id: int) -> None:
    asyncio.run(proxy.authenticate_client(client_id, {"api_key": "placeholder"}))


# ---------------------------------------------------------------------------
# A reconnecting adapter is kept
# ---------------------------------------------------------------------------


def test_second_login_keeps_a_shared_adapter_that_is_reconnecting(login) -> None:
    replacements, created, pool_cleanups = login
    adapter = _FeedAdapter(connected=False, recovering=True)
    adapter.live = {("RELIANCE", "NSE", 2): 5, ("NIFTY25NOV2524000CE", "NFO", 1): 5}
    rows = [_row("RELIANCE", "NSE", 2), _row("NIFTY25NOV2524000CE", "NFO", 1)]
    proxy, messages, errors = _proxy(adapter, {1: rows}, live={1, 2})

    _authenticate(proxy, 2)

    assert errors == []
    assert messages[-1]["status"] == "success"
    assert created == []
    assert pool_cleanups == []
    assert adapter.disconnect_calls == 0
    assert proxy.broker_adapters[USER] is adapter
    assert set(adapter.live) == {("RELIANCE", "NSE", 2), ("NIFTY25NOV2524000CE", "NFO", 1)}
    assert proxy.subscription_index[("RELIANCE", "NSE", 2)] == {1}


@pytest.mark.parametrize("signal", [False, None, "yes", 1])
def test_only_an_explicit_true_recovery_signal_keeps_a_disconnected_adapter(login, signal) -> None:
    replacements, created, _ = login
    adapter = _FeedAdapter(connected=False, recovering=signal)
    replacement = _FeedAdapter()
    replacements.append(replacement)
    proxy, _, errors = _proxy(adapter, {1: [_row("RELIANCE", "NSE", 2)]}, live={1, 2})

    _authenticate(proxy, 2)

    assert errors == []
    assert adapter.disconnect_calls == 1
    assert proxy.broker_adapters[USER] is replacement


def test_a_recovery_probe_that_raises_is_treated_as_unrecoverable(login, caplog) -> None:
    replacements, created, _ = login

    class _Broken(_FeedAdapter):
        def is_recovering(self) -> bool:
            raise RuntimeError("probe failed")

    adapter = _Broken(connected=False)
    replacement = _FeedAdapter()
    replacements.append(replacement)
    proxy, _, errors = _proxy(adapter, {1: [_row("RELIANCE", "NSE", 2)]}, live={1, 2})

    with caplog.at_level(logging.ERROR):
        _authenticate(proxy, 2)

    assert errors == []
    assert proxy.broker_adapters[USER] is replacement
    assert set(replacement.live) == {("RELIANCE", "NSE", 2)}


def test_a_broker_change_replaces_even_a_reconnecting_adapter(login) -> None:
    replacements, created, pool_cleanups = login
    adapter = _FeedAdapter(connected=False, recovering=True)
    replacement = _FeedAdapter()
    replacements.append(replacement)
    proxy, _, errors = _proxy(
        adapter, {1: [_row("RELIANCE", "NSE", 2)]}, live={1, 2}, broker="zerodha"
    )

    _authenticate(proxy, 2)

    assert errors == []
    assert adapter.disconnect_calls == 1
    assert pool_cleanups == [(USER, "zerodha")]
    assert proxy.broker_adapters[USER] is replacement
    assert set(replacement.live) == {("RELIANCE", "NSE", 2)}


# ---------------------------------------------------------------------------
# A replaced adapter carries every live owner's subscriptions
# ---------------------------------------------------------------------------


def test_replacing_an_unrecoverable_adapter_restores_every_live_owners_subscriptions(login) -> None:
    replacements, created, pool_cleanups = login
    adapter = _FeedAdapter(connected=False, recovering=False)
    replacement = _FeedAdapter()
    replacements.append(replacement)
    owners = {
        1: [
            _row("RELIANCE", "NSE", 2),
            _row("RELIANCE", "NSE", 3, depth=5),
            _row("INFY", "NSE", 1),
        ],
        # Client 9 is leaving: still in the registry, no longer connected.
        9: [_row("INFY", "NSE", 1), _row("SENSEX25NOV2580000PE", "BFO", 1)],
    }
    proxy, _, errors = _proxy(adapter, owners, live={1, 2})

    _authenticate(proxy, 2)

    assert errors == []
    assert adapter.disconnect_calls == 1
    assert pool_cleanups == [(USER, "angel")]
    assert proxy.broker_adapters[USER] is replacement
    assert sorted(replacement.subscribe_calls) == [
        ("INFY", "NSE", 1, 5),
        ("RELIANCE", "NSE", 2, 5),
        ("RELIANCE", "NSE", 3, 5),
    ]
    # A subscription only a departed client owned is not resurrected.
    assert ("SENSEX25NOV2580000PE", "BFO", 1) not in replacement.live
    # Ownership itself is untouched by the restore.
    assert proxy.subscription_index[("INFY", "NSE", 1)] == {1, 9}


def test_restore_uses_the_highest_depth_any_live_owner_asked_for(login) -> None:
    replacements, _, _ = login
    replacement = _FeedAdapter()
    replacements.append(replacement)
    owners = {
        1: [_row("RELIANCE", "NSE", 3, depth=5)],
        3: [_row("RELIANCE", "NSE", 3, depth=20)],
    }
    proxy, _, _ = _proxy(_FeedAdapter(connected=False, recovering=False), owners, live={1, 2, 3})

    _authenticate(proxy, 2)

    assert replacement.subscribe_calls == [("RELIANCE", "NSE", 3, 20)]


def test_an_adapter_without_a_recovery_signal_is_evicted_as_before_and_its_owners_restored(
    login,
) -> None:
    replacements, _, _ = login
    adapter = _LegacyAdapter(connected=False)
    replacement = _LegacyAdapter()
    replacements.append(replacement)
    proxy, _, errors = _proxy(adapter, {1: [_row("RELIANCE", "NSE", 2)]}, live={1, 2})

    _authenticate(proxy, 2)

    assert errors == []
    assert adapter.disconnect_calls == 1
    assert set(replacement.live) == {("RELIANCE", "NSE", 2)}


def test_a_restore_failure_is_logged_and_never_fails_the_login(login, caplog) -> None:
    replacements, _, _ = login
    replacement = _FeedAdapter()
    replacement.subscribe_outcomes = {
        ("INFY", "NSE", 1): {"status": "error", "message": "symbol not found"},
        ("SBIN", "NSE", 2): RuntimeError("adapter exploded"),
    }
    replacements.append(replacement)
    rows = [_row("RELIANCE", "NSE", 2), _row("INFY", "NSE", 1), _row("SBIN", "NSE", 2)]
    proxy, messages, errors = _proxy(
        _FeedAdapter(connected=False, recovering=False), {1: rows}, live={1, 2}
    )

    with caplog.at_level(logging.ERROR):
        _authenticate(proxy, 2)

    assert errors == []
    assert messages[-1]["status"] == "success"
    assert set(replacement.live) == {("RELIANCE", "NSE", 2)}
    # The owners still want them: ownership is kept so a later retry can work.
    assert proxy.subscription_index[("INFY", "NSE", 1)] == {1}
    assert proxy.subscription_index[("SBIN", "NSE", 2)] == {1}
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "Restored 1 of 3" in text


def test_first_login_with_no_existing_owners_restores_nothing(login) -> None:
    replacements, _, _ = login
    replacement = _FeedAdapter()
    replacements.append(replacement)
    proxy, messages, errors = _proxy(None, {}, live={2})

    _authenticate(proxy, 2)

    assert errors == []
    assert replacement.subscribe_calls == []
    assert proxy.broker_adapters[USER] is replacement


# ---------------------------------------------------------------------------
# Pooled path
# ---------------------------------------------------------------------------


def _pool(adapter: Any, *, connected: bool) -> ConnectionPool:
    pool = ConnectionPool.__new__(ConnectionPool)
    pool.lock = threading.RLock()
    pool.logger = logging.getLogger("test.websocket.pool")
    pool.broker_name = "angel"
    pool.user_id = USER
    pool.adapters = [adapter]
    pool.adapter_symbol_counts = [len(getattr(adapter, "live", {}))]
    pool.max_symbols = 1000
    pool.max_connections = 3
    pool.subscription_map = dict.fromkeys(getattr(adapter, "live", {}), 0)
    pool.subscription_depths = dict(getattr(adapter, "live", {}))
    pool.peak_total_symbols = 0
    pool.peak_connections_used = 0
    pool.peak_symbol_counts = []
    pool.initialized = True
    pool.connected = connected
    return pool


def _wrapper(pool: ConnectionPool) -> _PooledAdapterWrapper:
    wrapper = _PooledAdapterWrapper.__new__(_PooledAdapterWrapper)
    wrapper._adapter_class = _FeedAdapter
    wrapper._broker_name = "angel"
    wrapper._pool = pool
    wrapper._user_id = USER
    wrapper.logger = logging.getLogger("test.websocket.wrapper")
    return wrapper


def test_pooled_second_login_keeps_a_pool_whose_adapter_is_reconnecting(login) -> None:
    replacements, created, pool_cleanups = login
    inner = _FeedAdapter(connected=False, recovering=True)
    inner.live = {("RELIANCE", "NSE", 2): 5}
    wrapper = _wrapper(_pool(inner, connected=True))
    proxy, _, errors = _proxy(wrapper, {1: [_row("RELIANCE", "NSE", 2)]}, live={1, 2})

    _authenticate(proxy, 2)

    assert errors == []
    assert created == [] and pool_cleanups == []
    assert inner.disconnect_calls == 0
    assert proxy.broker_adapters[USER] is wrapper
    assert wrapper._pool.subscription_map == {("RELIANCE", "NSE", 2): 0}


def test_pooled_replacement_restores_live_owners_through_the_new_pool(login) -> None:
    replacements, created, pool_cleanups = login
    dead_inner = _FeedAdapter(connected=False, recovering=False)
    dead = _wrapper(_pool(dead_inner, connected=False))
    fresh_inner = _FeedAdapter()
    fresh = _wrapper(_pool(fresh_inner, connected=True))
    replacements.append(fresh)
    rows = [_row("RELIANCE", "NSE", 2), _row("NIFTY25NOV2524000CE", "NFO", 1)]
    proxy, _, errors = _proxy(dead, {1: rows}, live={1, 2})

    _authenticate(proxy, 2)

    assert errors == []
    assert pool_cleanups == [(USER, "angel")]
    assert proxy.broker_adapters[USER] is fresh
    assert set(fresh_inner.live) == {("RELIANCE", "NSE", 2), ("NIFTY25NOV2524000CE", "NFO", 1)}
    assert set(fresh._pool.subscription_map) == set(fresh_inner.live)


# ---------------------------------------------------------------------------
# Races across the event loop's await points
# ---------------------------------------------------------------------------


def _many_rows(count: int) -> list[dict[str, Any]]:
    return [_row(f"SYM{n:04d}", "NSE", 2) for n in range(count)]


def test_unsubscribe_all_racing_a_replacement_leaves_no_orphan_on_the_new_adapter(login) -> None:
    replacements, _, _ = login
    old = _FeedAdapter(connected=False, recovering=False)
    rows = _many_rows(300)
    old.live = {(r["symbol"], r["exchange"], r["mode"]): 5 for r in rows}
    replacement = _FeedAdapter()
    replacements.append(replacement)
    proxy, _, errors = _proxy(old, {1: rows}, live={1, 2})

    async def race() -> None:
        # The unsubscribe yields to the loop every 128 rows; the login runs in
        # that gap, replaces the adapter and restores what client 1 still owns.
        await asyncio.gather(
            proxy.unsubscribe_client(1, {"action": "unsubscribe_all"}),
            proxy.authenticate_client(2, {"api_key": "placeholder"}),
        )

    asyncio.run(race())

    assert errors == []
    assert proxy.broker_adapters[USER] is replacement
    assert replacement.subscribe_calls, "the login did not land inside the unsubscribe"
    assert replacement.live == {}
    assert dict(proxy.subscription_index) == {}


def test_disconnect_racing_a_replacement_restores_only_keys_a_live_client_still_owns(login) -> None:
    replacements, _, _ = login
    old = _FeedAdapter(connected=False, recovering=False)
    rows = _many_rows(300)
    shared = rows[250:]
    replacement = _FeedAdapter()
    replacements.append(replacement)
    proxy, _, errors = _proxy(old, {1: rows, 3: shared}, live={1, 2, 3})

    async def race() -> None:
        await asyncio.gather(
            proxy.cleanup_client(1),
            proxy.authenticate_client(2, {"api_key": "placeholder"}),
        )

    asyncio.run(race())

    assert errors == []
    assert proxy.broker_adapters[USER] is replacement
    assert set(replacement.live) == {(r["symbol"], r["exchange"], r["mode"]) for r in shared}
    assert set(proxy.subscription_index) == set(replacement.live)
    assert all(owners == {3} for owners in proxy.subscription_index.values())


def test_last_owner_rule_holds_across_a_replacement(login) -> None:
    replacements, _, _ = login
    replacement = _FeedAdapter()
    replacements.append(replacement)
    owners = {1: [_row("RELIANCE", "NSE", 2)], 3: [_row("RELIANCE", "NSE", 2)]}
    proxy, _, _ = _proxy(_FeedAdapter(connected=False, recovering=False), owners, live={1, 2, 3})
    _authenticate(proxy, 2)

    asyncio.run(
        proxy.unsubscribe_client(
            1, {"symbols": [{"symbol": "RELIANCE", "exchange": "NSE"}], "mode": "Quote"}
        )
    )
    assert replacement.unsubscribe_calls == []
    assert ("RELIANCE", "NSE", 2) in replacement.live

    asyncio.run(
        proxy.unsubscribe_client(
            3, {"symbols": [{"symbol": "RELIANCE", "exchange": "NSE"}], "mode": "Quote"}
        )
    )
    assert replacement.unsubscribe_calls == [("RELIANCE", "NSE", 2)]
    assert replacement.live == {}


def test_the_last_live_client_tears_down_the_current_adapter(login) -> None:
    replacements, _, _ = login
    old = _FeedAdapter(connected=False, recovering=False)
    replacement = _FeedAdapter()
    replacements.append(replacement)
    proxy, _, _ = _proxy(old, {1: [_row("RELIANCE", "NSE", 2)]}, live={1, 2})
    _authenticate(proxy, 2)

    asyncio.run(proxy.cleanup_client(1))
    assert replacement.disconnect_calls == 0
    asyncio.run(proxy.cleanup_client(2))

    assert old.disconnect_calls == 1
    assert replacement.disconnect_calls == 1
    assert USER not in proxy.broker_adapters
