"""Regression tests for Fyers TBT WebSocket reconnect backoff and shutdown."""

import threading
import time
from typing import Any
from unittest.mock import MagicMock, patch

from broker.fyers.streaming import fyers_tbt_websocket as tbt_mod


def _make_client(max_attempts: int = 3) -> tbt_mod.FyersTbtWebSocket:
    with patch.object(
        tbt_mod.FyersTbtWebSocket,
        "_get_tbt_url",
        return_value=tbt_mod.FyersTbtWebSocket.DEFAULT_TBT_URL,
    ):
        client = tbt_mod.FyersTbtWebSocket("APP:TOKEN")
    client.running = True
    client.reconnect_enabled = True
    client.max_reconnect_attempts = max_attempts
    return client


def _record_waits(waits: list[float]) -> Any:
    def wait(timeout: float | None = None) -> bool:
        if timeout is not None:
            waits.append(timeout)
        return False

    return wait


def test_clean_run_forever_return_uses_backoff_and_stops_at_limit() -> None:
    """run_forever() returning normally must back off and stop after max attempts."""
    client = _make_client(max_attempts=3)
    waits: list[float] = []
    attempts = 0

    def fake_ws_app(*args: Any, **kwargs: Any) -> MagicMock:
        nonlocal attempts
        attempts += 1
        app = MagicMock()
        app.run_forever.return_value = None
        return app

    with (
        patch.object(client._stop_event, "wait", side_effect=_record_waits(waits)),
        patch.object(tbt_mod.websocket, "WebSocketApp", side_effect=fake_ws_app),
    ):
        client._run_websocket()

    assert attempts == 4
    assert waits == [5, 10, 20]
    assert client.running is False
    assert client.connected is False


def test_accept_then_drop_does_not_reset_reconnect_attempts() -> None:
    """_on_open() must not reset retry count before data arrives."""
    client = _make_client(max_attempts=2)
    waits: list[float] = []

    def fake_ws_app(*args: Any, **kwargs: Any) -> MagicMock:
        app = MagicMock()

        def run_forever(**_kwargs: Any) -> None:
            on_open = kwargs["on_open"]
            on_close = kwargs["on_close"]
            on_open(app)
            on_close(app, 1006, "dropped")

        app.run_forever.side_effect = run_forever
        return app

    with (
        patch.object(client._stop_event, "wait", side_effect=_record_waits(waits)),
        patch.object(tbt_mod.websocket, "WebSocketApp", side_effect=fake_ws_app),
        patch.object(client, "_start_health_check"),
        patch.object(client, "_ping_loop"),
    ):
        client._run_websocket()

    assert waits == [5, 10]
    assert client.running is False


def test_inbound_message_resets_reconnect_attempts() -> None:
    """Receiving a frame proves the feed is alive and resets the retry counter."""
    client = _make_client(max_attempts=5)
    client.reconnect_attempts = 4

    client._on_message(MagicMock(), "pong")

    assert client.reconnect_attempts == 0


def test_disconnect_interrupts_reconnect_backoff_promptly() -> None:
    """disconnect() must wake the backoff wait instead of sleeping the full delay."""
    client = _make_client(max_attempts=5)
    client.RECONNECT_BASE_DELAY = 30
    entered_backoff = threading.Event()
    original_wait = client._stop_event.wait

    def track_wait(timeout: float | None = None) -> bool:
        entered_backoff.set()
        return original_wait(timeout)

    fake_app = MagicMock()
    fake_app.run_forever.return_value = None

    with (
        patch.object(client._stop_event, "wait", side_effect=track_wait),
        patch.object(tbt_mod.websocket, "WebSocketApp", return_value=fake_app),
    ):
        thread = threading.Thread(target=client._run_websocket, daemon=True)
        client.ws_thread = thread  # type: ignore[assignment]  # ws_thread is untyped in __init__
        thread.start()
        assert entered_backoff.wait(timeout=2.0)

        start = time.monotonic()
        client.disconnect()
        elapsed = time.monotonic() - start

    assert elapsed < 2.0
    assert client.running is False
    assert client.reconnect_enabled is False
