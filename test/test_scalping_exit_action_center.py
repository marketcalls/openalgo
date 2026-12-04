"""
Scalping exits must never be queued in Action Center (issue #2521).

With Semi-Auto Mode on the API key, place_order / split_order route an
api_key-only call into the approval queue and answer success. The scalping
risk monitor's SL / TP / trailing-SL exits and the terminal's Close / Close All
all go through blueprints.scalping._reducing_exit, which used to pass the
api_key alone, so the exit sat unapproved while the monitor cleared the stop.

These tests pin both halves of the fix: the exit takes the queue-free path
(the same one services/strategy_module/order_dispatch.py uses), and the monitor
does not treat a queued answer as a completed exit. No broker, network or
database is touched: the order sinks are monkeypatched.

Run: uv run pytest test/test_scalping_exit_action_center.py -v
"""

import importlib
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# restx_api first: importing services.place_order_service on its own enters a
# circular import through restx_api.options_multiorder.
importlib.import_module("restx_api")
scalping = importlib.import_module("blueprints.scalping")
monitor_mod = importlib.import_module("services.scalping_risk_monitor_service")
place_order_service = importlib.import_module("services.place_order_service")
split_order_service = importlib.import_module("services.split_order_service")
order_router_service = importlib.import_module("services.order_router_service")
order_dispatch = importlib.import_module("services.strategy_module.order_dispatch")

API_KEY = "test-api-key"


@pytest.fixture
def semi_auto(monkeypatch):
    """Action Center in semi-auto mode: every queueable call would be queued."""
    queued = []

    def fake_queue_order(api_key, data, api_type):
        queued.append((api_type, dict(data)))
        return True, {"status": "success", "mode": "semi_auto", "message": "queued"}, 200

    monkeypatch.setattr(order_router_service, "should_route_to_pending", lambda *a, **k: True)
    monkeypatch.setattr(order_router_service, "queue_order", fake_queue_order)
    return queued


@pytest.fixture
def session_auth(monkeypatch):
    """A logged-in broker session for the api_key."""
    monkeypatch.setattr(
        order_dispatch, "resolve_live_auth", lambda api_key: ("broker-token", "zerodha", None)
    )
    # The old api_key-only path resolved the session itself; give it the same answer.
    monkeypatch.setattr(
        place_order_service, "get_auth_token_broker", lambda api_key: ("broker-token", "zerodha")
    )
    monkeypatch.setattr(
        split_order_service, "get_auth_token_broker", lambda api_key: ("broker-token", "zerodha")
    )


class TestReducingExitBypassesActionCenter:
    def test_single_order_exit_is_sent_not_queued(self, monkeypatch, semi_auto, session_auth):
        sent = []

        def fake_place_order_with_auth(order_data, auth_token, broker, original_data, *a, **k):
            sent.append((auth_token, broker, dict(original_data)))
            return True, {"status": "success", "orderid": "1"}, 200

        monkeypatch.setattr(
            place_order_service, "place_order_with_auth", fake_place_order_with_auth
        )

        # NSE is not a derivative, so no lot-size lookup is needed.
        ok, resp, _code = scalping._reducing_exit(
            "SBIN", "NSE", "MIS", "SELL", 10, None, None, API_KEY
        )

        assert semi_auto == [], "the exit was queued in Action Center"
        assert ok and resp.get("orderid") == "1"
        assert len(sent) == 1
        auth_token, broker, original = sent[0]
        assert (auth_token, broker) == ("broker-token", "zerodha")
        # The api_key still rides along: validation and the sandbox need it.
        assert original.get("apikey") == API_KEY

    def test_split_exit_is_sent_not_queued(self, monkeypatch, semi_auto, session_auth):
        import database.qty_freeze_db as qty_freeze_db
        import database.symbol as symbol_db

        rec = SimpleNamespace(lotsize=75)
        query = SimpleNamespace(filter=lambda *a, **k: SimpleNamespace(first=lambda: rec))
        monkeypatch.setattr(symbol_db, "db_session", SimpleNamespace(query=lambda *a, **k: query))
        monkeypatch.setattr(qty_freeze_db, "get_freeze_qty_for_option", lambda *a: 1800)

        sent = []

        def fake_split_order_with_auth(split_data, auth_token, broker, original_data):
            sent.append((auth_token, broker, dict(split_data), dict(original_data)))
            return True, {"status": "success", "results": []}, 200

        monkeypatch.setattr(
            split_order_service, "split_order_with_auth", fake_split_order_with_auth
        )

        ok, _resp, _code = scalping._reducing_exit(
            "NIFTY25JUN2623600CE", "NFO", "NRML", "SELL", 3600, None, None, API_KEY
        )

        assert semi_auto == [], "the split exit was queued in Action Center"
        assert ok
        assert len(sent) == 1
        auth_token, broker, split_data, original = sent[0]
        assert (auth_token, broker) == ("broker-token", "zerodha")
        assert split_data["splitsize"] == 1800
        assert original.get("apikey") == API_KEY

    def test_analyze_mode_exit_still_goes_to_sandbox(self, monkeypatch, semi_auto, session_auth):
        import services.sandbox_service as sandbox_service

        sandboxed = []

        def fake_sandbox_place_order(order_data, api_key, original_data, **k):
            sandboxed.append(api_key)
            return True, {"status": "success", "orderid": "S1", "mode": "analyze"}, 200

        monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: True)
        monkeypatch.setattr(sandbox_service, "sandbox_place_order", fake_sandbox_place_order)
        monkeypatch.setattr(place_order_service.bus, "publish", lambda *a, **k: None)

        ok, resp, _code = scalping._reducing_exit(
            "SBIN", "NSE", "MIS", "SELL", 10, None, None, API_KEY
        )

        assert semi_auto == [], "the sandbox exit was queued in Action Center"
        assert ok and resp.get("orderid") == "S1"
        assert sandboxed == [API_KEY]

    def test_no_broker_session_refuses_without_queueing(self, monkeypatch, semi_auto):
        monkeypatch.setattr(
            order_dispatch,
            "resolve_live_auth",
            lambda api_key: (None, None, "Broker session is not available or has expired"),
        )
        monkeypatch.setattr(
            place_order_service,
            "place_order_with_auth",
            lambda *a, **k: pytest.fail("no order may be sent without a session"),
        )

        ok, resp, _code = scalping._reducing_exit(
            "SBIN", "NSE", "MIS", "SELL", 10, None, None, API_KEY
        )

        assert not ok
        assert "Broker session" in resp["message"]
        assert semi_auto == []


class TestMonitorDoesNotClearOnQueuedExit:
    def _monitor(self, monkeypatch, exit_response):
        mon = monitor_mod.ScalpingRiskMonitor()
        mon._states = {}
        mon._exit_inflight = set()
        mon._last_exit_attempt = {}
        cleared = []
        monkeypatch.setattr(mon, "_mode", lambda: "live")
        monkeypatch.setattr(mon, "_resolve_auth", lambda: (API_KEY, None, None))
        monkeypatch.setattr(mon, "_live_net_qty", lambda *a: 75)
        monkeypatch.setattr(mon, "_clear_state", lambda *a, **k: cleared.append(a))
        monkeypatch.setattr(mon, "_remove_sessions", lambda: None)
        monkeypatch.setattr(scalping, "_reducing_exit", lambda *a: exit_response)
        return mon, cleared

    def _run(self, mon):
        key = monitor_mod._slkey("NIFTY25JUN2623600CE", "NFO", "NRML")
        state = {
            "symbol": "NIFTY25JUN2623600CE",
            "exchange": "NFO",
            "product": "NRML",
            "mode": "live",
        }
        mon._exit_inflight.add(key)
        mon._exit_worker(key, state, "sl", 94.0)
        return key

    def test_queued_exit_keeps_the_stop(self, monkeypatch):
        queued = (True, {"status": "success", "mode": "semi_auto", "message": "queued"}, 200)
        mon, cleared = self._monitor(monkeypatch, queued)
        key = self._run(mon)
        assert cleared == [], "a queued exit cleared the stop while the position is open"
        assert key not in mon._exit_inflight  # free to retry on a later tick

    def test_sent_exit_clears_the_stop(self, monkeypatch):
        sent = (True, {"status": "success", "orderid": "1"}, 200)
        mon, cleared = self._monitor(monkeypatch, sent)
        self._run(mon)
        assert len(cleared) == 1
