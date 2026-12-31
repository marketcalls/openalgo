"""Regression tests for restarting the Chartink order processor thread."""

from unittest.mock import MagicMock, patch

from blueprints import chartink


def test_ensure_order_processor_restarts_dead_thread_when_flag_is_true() -> None:
    """A dead thread with order_processor_running=True must still be restarted."""
    dead_thread = MagicMock()
    dead_thread.is_alive.return_value = False
    fresh_thread = MagicMock()
    fresh_thread.is_alive.return_value = True

    orig_running = chartink.order_processor_running
    orig_thread = chartink._order_processor_thread
    try:
        chartink.order_processor_running = True
        chartink._order_processor_thread = dead_thread

        with patch.object(chartink.threading, "Thread", return_value=fresh_thread) as ctor:
            chartink.ensure_order_processor()

        ctor.assert_called_once_with(target=chartink.process_orders, daemon=True)
        fresh_thread.start.assert_called_once()
        assert chartink._order_processor_thread is fresh_thread
    finally:
        chartink.order_processor_running = orig_running
        chartink._order_processor_thread = orig_thread


def test_ensure_order_processor_keeps_live_thread() -> None:
    """When the processor thread is already alive, no second thread is started."""
    live_thread = MagicMock()
    live_thread.is_alive.return_value = True

    orig_running = chartink.order_processor_running
    orig_thread = chartink._order_processor_thread
    try:
        chartink.order_processor_running = True
        chartink._order_processor_thread = live_thread

        with patch.object(chartink.threading, "Thread") as ctor:
            chartink.ensure_order_processor()

        ctor.assert_not_called()
    finally:
        chartink.order_processor_running = orig_running
        chartink._order_processor_thread = orig_thread
