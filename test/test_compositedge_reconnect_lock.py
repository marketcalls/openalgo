"""Regression tests for Compositedge reconnect guard and lock-free resubscribe."""

import threading
from unittest.mock import MagicMock, patch

import websocket_proxy  # noqa: F401
from broker.compositedge.streaming import compositedge_adapter as mod


def _make_adapter() -> mod.CompositedgeWebSocketAdapter:
    adapter = mod.CompositedgeWebSocketAdapter()
    adapter.running = True
    adapter.ws_client = MagicMock()
    return adapter


def test_on_close_skips_spawn_when_reconnect_thread_active() -> None:
    """_on_close must not spawn a second reconnect thread while one is active."""
    adapter = _make_adapter()
    adapter._reconnect_thread_active = True

    with patch.object(mod.threading, "Thread") as thread_ctor:
        adapter._on_close(None)

    thread_ctor.assert_not_called()


def test_on_close_spawns_reconnect_thread_when_idle() -> None:
    """_on_close spawns a reconnect thread when running and no reconnect is active."""
    adapter = _make_adapter()
    adapter._reconnect_thread_active = False
    fake_thread = MagicMock()

    with patch.object(mod.threading, "Thread", return_value=fake_thread) as thread_ctor:
        adapter._on_close(None)

    thread_ctor.assert_called_once_with(target=adapter._connect_with_retry, daemon=True)
    fake_thread.start.assert_called_once()


def test_resubscribe_all_releases_lock_before_subscribe() -> None:
    """_resubscribe_all must snapshot subscriptions so subscribe runs without holding lock."""
    adapter = _make_adapter()
    adapter.subscriptions = {
        "c1": {"symbol": "SBIN", "exchange": "NSE", "mode": 1, "instruments": [{"x": 1}]}
    }
    lock_held_during_subscribe: list[bool] = []

    def fake_subscribe(_cid: str, _mode: int, _instruments: list[dict[str, int]]) -> None:
        acquired = adapter.lock.acquire(blocking=False)
        if acquired:
            adapter.lock.release()
        lock_held_during_subscribe.append(not acquired)

    assert adapter.ws_client is not None
    adapter.ws_client.subscribe.side_effect = fake_subscribe
    assert isinstance(adapter.lock, type(threading.Lock()))
    adapter._resubscribe_all()

    assert lock_held_during_subscribe == [False]
