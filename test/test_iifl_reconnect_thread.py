"""Regression tests for IIFL reconnect thread tracking and lock-free resubscribe."""

from unittest.mock import MagicMock, patch

import websocket_proxy  # noqa: F401
from broker.iifl.streaming import iifl_adapter as mod


def _make_adapter() -> mod.IiflWebSocketAdapter:
    adapter = mod.IiflWebSocketAdapter()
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


def test_disconnect_joins_tracked_reconnect_thread() -> None:
    """disconnect() must join any tracked reconnect thread to avoid orphans."""
    adapter = _make_adapter()
    fake_thread = MagicMock()
    fake_thread.is_alive.return_value = True
    adapter._reconnect_thread = fake_thread
    with patch.object(adapter, "cleanup_zmq"):
        adapter.disconnect()

    fake_thread.join.assert_called_once_with(timeout=5)
    assert adapter._reconnect_thread is None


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
    adapter._resubscribe_all()

    assert lock_held_during_subscribe == [False]
