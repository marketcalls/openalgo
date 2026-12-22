"""Tests for universal backend freeze-quantity auto-slicing."""

from __future__ import annotations

import math
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from flask import Flask

# Import restx_api first to match app boot order and avoid half-initialized import cycles.
import restx_api  # noqa: F401, I001
import services.order_slicing_service as slicing
from utils.broker_backpressure import BrokerBusyError
from utils.httpx_client import _BrokerTransport

ROOT = Path(__file__).resolve().parent.parent


def _nifty_order(quantity: int | str, **extra: Any) -> dict[str, Any]:
    return {
        "apikey": "test-key",
        "strategy": "Test",
        "exchange": "NFO",
        "symbol": "NIFTY25DEC2624000CE",
        "action": "BUY",
        "pricetype": "MARKET",
        "product": "MIS",
        "quantity": str(quantity),
        "price": "0",
        "trigger_price": "0",
        "disclosed_quantity": "0",
        **extra,
    }


def _ok_tuple(order_id: str) -> tuple[Any, dict[str, Any], str]:
    return SimpleNamespace(status=200), {"status": "success", "orderid": order_id}, order_id


def _reject_tuple(
    message: str = "Insufficient margin", status: int = 400
) -> tuple[Any, dict[str, Any], None]:
    return SimpleNamespace(status=status), {"status": "error", "message": message}, None


def _setup_limits(monkeypatch: pytest.MonkeyPatch, lot: int, freeze: int) -> None:
    monkeypatch.setattr(slicing, "lookup_lot_and_freeze", lambda _sym, _exch: (lot, freeze))


class TestPlanner:
    def test_single_order_above_freeze_slices_at_whole_lot_floor(self):
        # NIFTY freeze 1800, lot 65 -> floor(1800 / 65) * 65 = 1755 (27 lots)
        plan = slicing.plan_slices("NIFTY25DEC2624000CE", "NFO", 4030, lotsize=65, freeze=1800)

        assert plan.sliced is True
        assert plan.refusal is None
        assert plan.cap == 1755
        assert plan.freeze_qty == 1800
        assert plan.freeze_source == "table"
        assert plan.slices == (1755, 1755, 520)
        assert sum(plan.slices) == 4030

    def test_order_at_or_under_cap_is_untouched(self):
        plan = slicing.plan_slices("NIFTY25DEC2624000CE", "NFO", 1755, lotsize=65, freeze=1800)

        assert plan.sliced is False
        assert plan.refusal is None
        assert plan.slices == (1755,)

    def test_unknown_freeze_falls_back_to_twenty_lots(self):
        # freeze=0 with lot=100 -> 20 * 100 = 2000 per slice
        plan = slicing.plan_slices("CRUDEOIL25DEC266000CE", "MCX", 4500, lotsize=100, freeze=0)

        assert plan.sliced is True
        assert plan.refusal is None
        assert plan.cap == 2000
        assert plan.freeze_qty == 2000
        assert plan.freeze_source == "fallback"
        assert plan.slices == (2000, 2000, 500)

    def test_more_than_100_slices_refused_before_sending(self):
        # cap = 100, qty = 10100 -> 101 slices > MAX_SLICES (100)
        plan = slicing.plan_slices("SENSEX25DEC2680000CE", "BFO", 10100, lotsize=20, freeze=100)

        assert plan.sliced is False
        assert plan.slices == ()
        assert plan.refusal is not None
        assert "101 orders" in plan.refusal
        assert "nothing sent" in plan.refusal

    def test_freeze_below_one_lot_refused_naming_admin_page(self):
        plan = slicing.plan_slices("NIFTY25DEC2624000CE", "NFO", 65, lotsize=65, freeze=10)

        assert plan.slices == ()
        assert plan.refusal is not None
        assert slicing.FREEZE_ADMIN_PAGE in plan.refusal

    def test_non_whole_lot_above_cap_refused(self):
        plan = slicing.plan_slices("NIFTY25DEC2624000CE", "NFO", 1800, lotsize=65, freeze=1800)

        assert plan.slices == ()
        assert plan.refusal is not None
        assert "whole number of lots" in plan.refusal

    def test_cash_and_index_exchanges_are_never_sliced(self):
        for exch in ("NSE", "BSE", "NSE_INDEX", "CRYPTO"):
            plan = slicing.plan_slices("SBIN", exch, 50000, lotsize=1, freeze=100)
            assert plan.sliced is False
            assert plan.refusal is None
            assert plan.slices == (50000,)


class TestExecutorAndLiveSeam:
    def test_paces_slices_by_order_rate_limit_and_clamps_disclosed_qty(self, monkeypatch):
        monkeypatch.setenv("ORDER_RATE_LIMIT", "5 per second")
        _setup_limits(monkeypatch, lot=50, freeze=1000)
        sleeps: list[float] = []
        sent_payloads: list[dict[str, Any]] = []

        def original(data: dict[str, Any], _auth: str):
            sent_payloads.append(dict(data))
            return _ok_tuple(f"OID-{len(sent_payloads)}")

        wrapped = slicing.wrap_place_order_api(original, "zerodha")
        monkeypatch.setattr(slicing, "sleep", sleeps.append)

        order = _nifty_order(2500, disclosed_quantity="1500")
        with slicing.capture_runs() as runs:
            res, _data, first_id = wrapped(order, "tok")

        assert res.status == 200
        assert first_id == "OID-1"
        assert [p["quantity"] for p in sent_payloads] == ["1000", "1000", "500"]
        assert [p["disclosed_quantity"] for p in sent_payloads] == ["1000", "1000", "500"]
        assert sleeps == [pytest.approx(0.2), pytest.approx(0.2)]

        ok, body, code = runs[0].reply()
        assert (ok, code) == (True, 200)
        assert body["status"] == "success"
        assert body["orderid"] == "OID-1"
        assert body["orderids"] == ["OID-1", "OID-2", "OID-3"]
        assert body["sliced"] is True
        assert body["total_quantity"] == 2500
        assert body["split_size"] == 1000

    def test_partial_reject_returns_207_with_orderids_and_unsent_quantity(self, monkeypatch):
        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(slicing, "sleep", lambda _s: None)
        sent: list[str] = []

        def original(data: dict[str, Any], _auth: str):
            sent.append(data["quantity"])
            if len(sent) == 1:
                return _ok_tuple("OID-1")
            return _reject_tuple("Margin shortfall", 400)

        wrapped = slicing.wrap_place_order_api(original, "zerodha")
        with slicing.capture_runs() as runs:
            wrapped(_nifty_order(2500), "tok")

        assert sent == ["1000", "1000"]
        ok, body, code = runs[0].reply()
        assert (ok, code) == (False, 207)
        assert body["status"] == "partial"
        assert body["orderid"] == "OID-1"
        assert body["orderids"] == ["OID-1"]
        assert body["unsent_quantity"] == 1500
        assert len(body["results"]) == 3
        assert body["results"][0]["status"] == "success"
        assert body["results"][1]["status"] == "error"
        assert "Not sent" in body["results"][2]["message"]

    def test_uncertain_slice_halts_without_resend_and_reports_uncertain_quantity(self, monkeypatch):
        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(slicing, "sleep", lambda _s: None)
        sent: list[str] = []

        def fake_handle(_self: Any, request: httpx.Request) -> httpx.Response:
            raise httpx.ReadError("socket dropped after send", request=request)

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_handle)
        client = httpx.Client(transport=_BrokerTransport())
        try:

            def original(data: dict[str, Any], _auth: str):
                sent.append(data["quantity"])
                if len(sent) == 1:
                    return _ok_tuple("OID-1")
                client.post("https://broker.example/orders")
                return _ok_tuple("NEVER")

            wrapped = slicing.wrap_place_order_api(original, "zerodha")
            with slicing.capture_runs() as runs:
                wrapped(_nifty_order(3000), "tok")
        finally:
            client.close()

        # Slice 2 raised ReadError after send -> slice 3 MUST NOT be sent.
        assert sent == ["1000", "1000"]
        ok, body, code = runs[0].reply()
        assert (ok, code) == (False, 207)
        assert body["status"] == "partial"
        assert body["orderids"] == ["OID-1"]
        assert body["uncertain_quantity"] == 1000
        assert body["unsent_quantity"] == 1000
        assert "order book" in body["message"].lower()

    def test_first_slice_uncertain_returns_502_and_holds_rest(self, monkeypatch):
        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(slicing, "sleep", lambda _s: None)
        sent: list[str] = []

        def original(data: dict[str, Any], _auth: str):
            sent.append(data["quantity"])
            return (
                SimpleNamespace(status=503),
                {"status": "error", "message": "gateway timeout"},
                None,
            )

        wrapped = slicing.wrap_place_order_api(original, "zerodha")
        with slicing.capture_runs() as runs:
            res, body_raw, oid = wrapped(_nifty_order(2000), "tok")

        assert sent == ["1000"]
        assert res.status == 502
        assert oid is None
        assert "order book" in body_raw["message"].lower()
        ok, body, code = runs[0].reply()
        assert (ok, code) == (False, 502)
        assert body["uncertain_quantity"] == 1000
        assert body["unsent_quantity"] == 1000

    def test_over_100_slices_sends_zero_orders(self, monkeypatch):
        _setup_limits(monkeypatch, lot=10, freeze=100)
        sent: list[str] = []

        def original(data: dict[str, Any], _auth: str):
            sent.append(data["quantity"])
            return _ok_tuple("OID-1")

        wrapped = slicing.wrap_place_order_api(original, "zerodha")
        res, body, oid = wrapped(_nifty_order(10100), "tok")

        assert sent == []
        assert res.status == 400
        assert oid is None
        assert body["status"] == "error"
        assert "100" in body["message"]

    def test_unreadable_limits_fail_closed_with_zero_orders_sent(self, monkeypatch):
        def broken(_sym: str, _exch: str) -> tuple[int, int]:
            raise RuntimeError("symbol db unreachable")

        monkeypatch.setattr(slicing, "lookup_lot_and_freeze", broken)
        sent: list[str] = []

        def original(data: dict[str, Any], _auth: str):
            sent.append(data["quantity"])
            return _ok_tuple("OID-1")

        wrapped = slicing.wrap_place_order_api(original, "zerodha")
        res, body, oid = wrapped(_nifty_order(2500), "tok")

        assert sent == []
        assert res.status == 400
        assert oid is None
        assert body["message"] == slicing.LIMITS_UNREADABLE_HOLD

    @pytest.mark.parametrize("bad_qty", [True, math.nan, math.inf])
    def test_invalid_quantity_types_fail_closed(self, monkeypatch, bad_qty):
        _setup_limits(monkeypatch, lot=50, freeze=1000)
        sent: list[Any] = []

        def fake_place(data: dict[str, Any], _auth: str) -> tuple[Any, dict[str, Any], str]:
            sent.append(data)
            return _ok_tuple("OID-1")

        wrapped = slicing.wrap_place_order_api(fake_place, "zerodha")
        order = _nifty_order(100)
        order["quantity"] = bad_qty
        res, body, oid = wrapped(order, "tok")

        assert sent == []
        assert res.status == 400
        assert oid is None
        assert body["message"] == slicing.UNSUPPORTED_QUANTITY_TYPE

    def test_broker_busy_on_second_slice_is_refusal_not_uncertain(self, monkeypatch):
        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(slicing, "sleep", lambda _s: None)
        calls = 0

        def original(data: dict[str, Any], _auth: str):
            nonlocal calls
            calls += 1
            if calls == 1:
                return _ok_tuple("OID-1")
            raise BrokerBusyError(retry_after=5.0)

        wrapped = slicing.wrap_place_order_api(original, "zerodha")
        with slicing.capture_runs() as runs:
            wrapped(_nifty_order(3000), "tok")

        assert calls == 2
        ok, body, code = runs[0].reply()
        assert (ok, code) == (False, 207)
        assert body["unsent_quantity"] == 2000
        assert "uncertain_quantity" not in body


class TestServiceWiring:
    def test_place_order_service_slices_and_returns_207_on_partial(self, monkeypatch):
        import services.place_order_service as pos

        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(slicing, "sleep", lambda _s: None)
        monkeypatch.setattr(pos, "get_analyze_mode", lambda: False)
        monkeypatch.setattr(pos.bus, "publish", lambda _e: None)

        sent: list[str] = []

        def raw_place(data: dict[str, Any], _auth: str):
            sent.append(data["quantity"])
            if len(sent) == 1:
                return _ok_tuple("LIVE-1")
            return _reject_tuple("RMS reject", 400)

        broker_mod = SimpleNamespace(
            place_order_api=slicing.wrap_place_order_api(raw_place, "dhan")
        )
        monkeypatch.setattr(pos, "import_broker_module", lambda _b: broker_mod)

        order = _nifty_order(2500)
        ok, body, code = pos.place_order_with_auth(order, "tok", "dhan", dict(order))

        assert sent == ["1000", "1000"]
        assert (ok, code) == (False, 207)
        assert body["status"] == "partial"
        assert body["orderids"] == ["LIVE-1"]
        assert body["unsent_quantity"] == 1500

    def test_smart_order_service_slices_via_module_global_place_order_api(self, monkeypatch):
        import services.place_smart_order_service as psos

        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(slicing, "sleep", lambda _s: None)
        monkeypatch.setattr(psos, "get_analyze_mode", lambda: False)
        monkeypatch.setattr(psos.bus, "publish", lambda _e: None)

        sent: list[str] = []
        fake_mod = types.ModuleType("broker.fake_smart_test.api.order_api")

        def place_order_api(data: dict[str, Any], _auth: str):
            sent.append(data["quantity"])
            return _ok_tuple(f"SM-{len(sent)}")

        def place_smartorder_api(data: dict[str, Any], auth: str):
            child = dict(data, quantity="2500")
            return fake_mod.place_order_api(child, auth)

        fake_mod.place_order_api = place_order_api  # type: ignore[attr-defined]
        fake_mod.place_smartorder_api = place_smartorder_api  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "broker.fake_smart_test.api.order_api", fake_mod)

        order = _nifty_order(0, position_size="2500")
        ok, body, code = psos.place_smart_order_with_auth(
            order, "tok", "fake_smart_test", dict(order)
        )

        assert (ok, code) == (True, 200)
        assert sent == ["1000", "1000", "500"]
        assert body["orderids"] == ["SM-1", "SM-2", "SM-3"]
        assert body["sliced"] is True

    def test_basket_order_service_returns_207_when_one_leg_partially_slices(self, monkeypatch):
        import services.basket_order_service as bos

        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(slicing, "sleep", lambda _s: None)
        monkeypatch.setattr(bos, "get_analyze_mode", lambda: False)
        monkeypatch.setattr(bos.bus, "publish", lambda _e: None)

        calls = 0

        def raw_place(data: dict[str, Any], _auth: str):
            nonlocal calls
            calls += 1
            if calls <= 2:
                return _ok_tuple(f"B-{calls}")
            return _reject_tuple("Margin shortfall", 400)

        broker_mod = SimpleNamespace(
            place_order_api=slicing.wrap_place_order_api(raw_place, "dhan")
        )
        monkeypatch.setattr(bos, "import_broker_module", lambda _b: broker_mod)

        basket = {
            "apikey": "test-key",
            "strategy": "Test",
            "orders": [_nifty_order(500), _nifty_order(2000)],
        }
        ok, body, code = bos.process_basket_order_with_auth(basket, "tok", "dhan", dict(basket))

        assert (ok, code) == (False, 207)
        assert body["status"] == "partial"
        assert len(body["orderids"]) == 2
        assert body["unsent_quantity"] == 1000

    def test_split_order_service_caps_splitsize_at_freeze_limit(self, monkeypatch):
        import services.split_order_service as sos

        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(sos.time, "sleep", lambda _s: None)
        monkeypatch.setattr(sos, "get_analyze_mode", lambda: False)
        monkeypatch.setattr(sos.bus, "publish", lambda _e: None)

        sent: list[str] = []

        def raw_place(data: dict[str, Any], _auth: str):
            sent.append(data["quantity"])
            return _ok_tuple(f"SP-{len(sent)}")

        broker_mod = SimpleNamespace(
            place_order_api=slicing.wrap_place_order_api(raw_place, "dhan")
        )
        monkeypatch.setattr(sos, "import_broker_module", lambda _b: broker_mod)

        payload = _nifty_order(2500, splitsize="1500")
        ok, body, code = sos.split_order_with_auth(payload, "tok", "dhan", dict(payload))

        assert (ok, code) == (True, 200)
        assert body["split_size"] == 1000
        assert body["split_size_requested"] == 1500
        assert sent == ["1000", "1000", "500"]

    def test_close_position_facade_broker_slices_each_open_position(self, monkeypatch):
        import services.close_position_service as cps

        _setup_limits(monkeypatch, lot=50, freeze=1000)
        monkeypatch.setattr(slicing, "sleep", lambda _s: None)
        monkeypatch.setattr(cps, "get_analyze_mode", lambda: False)
        monkeypatch.setattr(cps.bus, "publish", lambda _e: None)
        monkeypatch.setattr(
            cps,
            "get_positionbook",
            lambda auth_token, broker: (
                True,
                {
                    "status": "success",
                    "data": [
                        {
                            "symbol": "NIFTY25DEC2624000CE",
                            "exchange": "NFO",
                            "product": "MIS",
                            "quantity": "2500",
                        }
                    ],
                },
                200,
            ),
        )

        sent: list[tuple[str, str]] = []

        def raw_place(data: dict[str, Any], _auth: str):
            sent.append((data["action"], data["quantity"]))
            return _ok_tuple(f"CL-{len(sent)}")

        broker_mod = SimpleNamespace(
            place_order_api=slicing.wrap_place_order_api(raw_place, "fyers")
        )
        monkeypatch.setattr(cps, "import_broker_module", lambda _b: broker_mod)

        ok, body, code = cps.close_position_with_auth(
            {"apikey": "k"}, "tok", "fyers", {"apikey": "k"}
        )

        assert (ok, code) == (True, 200)
        assert body["status"] == "success"
        assert sent == [("SELL", "1000"), ("SELL", "1000"), ("SELL", "500")]

    def test_facade_close_brokers_contains_only_upstream_plugins(self):
        upstream_brokers = {p.parent.parent.name for p in ROOT.glob("broker/*/api/order_api.py")}
        assert slicing.FACADE_CLOSE_BROKERS.issubset(upstream_brokers)
        assert slicing.FACADE_CLOSE_BROKERS == {
            "coindcx",
            "compositedge",
            "fivepaisaxts",
            "fyers",
            "ibulls",
            "iifl",
            "iiflcapital",
            "jainamxts",
            "paytm",
            "rmoney",
            "wisdom",
        }


class TestSandboxSlicing:
    def test_sandbox_order_manager_slices_and_strips_gtt_leg_id_on_subsequent_slices(
        self, monkeypatch
    ):
        from sandbox.order_manager import OrderManager

        _setup_limits(monkeypatch, lot=50, freeze=1000)
        sent: list[dict[str, Any]] = []

        # Verify OrderManager.place_order carries the sandbox_sliced seam and slices identically.
        assert hasattr(OrderManager.place_order, "__wrapped__")

        def fake_place_one(child: dict[str, Any]) -> tuple[bool, dict[str, Any], int]:
            sent.append(dict(child))
            return True, {"status": "success", "orderid": f"SB-{len(sent)}", "mode": "analyze"}, 200

        order = _nifty_order(2500, gtt_leg_id="GTT-LEG-1")
        ok, body, code = slicing.sandbox_place(order, fake_place_one)

        assert (ok, code) == (True, 200)
        assert body["mode"] == "analyze"
        assert body["sliced"] is True
        assert body["orderids"] == ["SB-1", "SB-2", "SB-3"]
        assert [c["quantity"] for c in sent] == ["1000", "1000", "500"]
        assert sent[0].get("gtt_leg_id") == "GTT-LEG-1"
        assert "gtt_leg_id" not in sent[1]
        assert "gtt_leg_id" not in sent[2]

    def test_sandbox_partial_failure_returns_207_with_analyze_mode(self, monkeypatch):
        _setup_limits(monkeypatch, lot=50, freeze=1000)
        calls = 0

        def fake_place_one(child: dict[str, Any]) -> tuple[bool, dict[str, Any], int]:
            nonlocal calls
            calls += 1
            if calls == 1:
                return True, {"status": "success", "orderid": "SB-1", "mode": "analyze"}, 200
            return False, {"status": "error", "message": "Insufficient funds"}, 400

        ok, body, code = slicing.sandbox_place(_nifty_order(2500), fake_place_one)

        assert calls == 2
        assert (ok, code) == (False, 207)
        assert body["mode"] == "analyze"
        assert body["status"] == "partial"
        assert body["orderids"] == ["SB-1"]
        assert body["unsent_quantity"] == 1500


class TestSemiAutoPreserved:
    def test_semi_auto_holds_order_before_slicing_or_broker_call(self, monkeypatch):
        import services.order_router_service as router
        import services.place_order_service as pos

        held_reply = (
            True,
            {
                "status": "success",
                "mode": "semi_auto",
                "message": "Order queued for approval in Action Center",
            },
            200,
        )
        monkeypatch.setattr(router, "hold_for_approval", lambda _k, _d, _t: held_reply)
        broker_called = False

        def unexpected_import(_broker: str) -> Any:
            nonlocal broker_called
            broker_called = True
            return None

        monkeypatch.setattr(pos, "import_broker_module", unexpected_import)

        ok, body, code = pos.place_order(_nifty_order(5000), api_key="test-key")

        assert (ok, code) == (True, 200)
        assert body["mode"] == "semi_auto"
        assert broker_called is False

    def test_execute_approved_order_records_partial_status_on_207(self, monkeypatch):
        import database.auth_db as auth_db
        import services.pending_order_execution_service as pe
        import services.place_order_service as pos

        pending = SimpleNamespace(
            id=42,
            status="approved",
            api_type="placeorder",
            user_id="trader1",
            order_data='{"symbol":"NIFTY25DEC2624000CE","exchange":"NFO","action":"BUY","quantity":"2500"}',
        )
        recorded: list[tuple[int, str | None, str]] = []

        monkeypatch.setattr(pe, "get_pending_order_by_id", lambda _oid: pending)
        monkeypatch.setattr(pe, "claim_pending_order_for_execution", lambda _oid: True)
        monkeypatch.setattr(pe, "get_api_key_for_tradingview", lambda _u: "api-key")
        monkeypatch.setattr(pe, "get_auth_token", lambda _u: "tok")
        monkeypatch.setattr(
            auth_db,
            "Auth",
            SimpleNamespace(
                query=SimpleNamespace(
                    filter_by=lambda **_kw: SimpleNamespace(
                        first=lambda: SimpleNamespace(broker="dhan")
                    )
                )
            ),
        )
        monkeypatch.setattr(
            pe,
            "update_broker_status",
            lambda oid, bid, st: recorded.append((oid, bid, st)),
        )
        monkeypatch.setattr(
            pos,
            "place_order",
            lambda **_kw: (
                False,
                {
                    "status": "partial",
                    "orderid": "OID-1",
                    "orderids": ["OID-1", "OID-2"],
                    "sliced": True,
                    "unsent_quantity": 500,
                    "message": "2 of 3 slices placed",
                },
                207,
            ),
        )

        ok, body, code = pe.execute_approved_order(42)

        assert (ok, code) == (False, 207)
        assert body["broker_order_id"] == "OID-1,OID-2"
        assert body["broker_order_ids"] == ["OID-1", "OID-2"]
        assert recorded == [(42, "OID-1,OID-2", "partial")]


class TestScalpingAndFreezeExposure:
    def test_scalping_allows_over_20_lots_and_routes_to_place_order(self, monkeypatch):
        import blueprints.scalping as scalping
        import database.latency_db as latency_db
        import database.scalping_db as scalping_db
        import database.symbol as symbol_db
        import services.place_order_service as pos
        import utils.session as session_utils

        app = Flask(__name__)
        app.config.update(TESTING=True, SECRET_KEY="test")
        app.register_blueprint(scalping.scalping_bp)

        monkeypatch.setattr(latency_db.OrderLatency, "log_latency", lambda *_a, **_k: True)
        monkeypatch.setattr(session_utils, "is_session_valid", lambda: True)
        monkeypatch.setattr(
            scalping, "_resolve_session_auth", lambda: ("tok", "dhan", "api-key", None, None)
        )
        monkeypatch.setattr(scalping, "_current_mode", lambda: "live")
        monkeypatch.setattr(
            symbol_db,
            "db_session",
            SimpleNamespace(
                query=lambda _m: SimpleNamespace(
                    filter=lambda *_a, **_k: SimpleNamespace(
                        first=lambda: SimpleNamespace(lotsize=65)
                    )
                )
            ),
        )
        tracked: list[tuple[str, str, str]] = []
        monkeypatch.setattr(
            scalping_db,
            "track_symbol",
            lambda sym, exch, prod, mode=None: tracked.append((sym, exch, prod)),
        )
        placed_orders: list[dict[str, Any]] = []

        def fake_place_order(
            order_data: dict[str, Any], **_kw: Any
        ) -> tuple[bool, dict[str, Any], int]:
            placed_orders.append(dict(order_data))
            return (
                False,
                {
                    "status": "partial",
                    "orderid": "S1",
                    "orderids": ["S1"],
                    "unsent_quantity": 195,
                    "message": "1 of 2 slices placed",
                },
                207,
            )

        monkeypatch.setattr(pos, "place_order", fake_place_order)

        client = app.test_client()
        # 30 lots (1950 qty) exceeds the old 20-lot cap and NIFTY's 1800 freeze limit.
        resp = client.post(
            "/scalping/api/order",
            json={
                "symbol": "NIFTY25DEC2624000CE",
                "exchange": "NFO",
                "action": "BUY",
                "product": "MIS",
                "lots": 30,
                "quantity": 1950,
            },
        )

        assert resp.status_code == 207
        assert placed_orders[0]["quantity"] == 1950
        assert tracked == [("NIFTY25DEC2624000CE", "NFO", "MIS")]

    def test_search_fallback_freeze_qty_is_zero(self):
        from blueprints.search import _fno_to_api_dict

        out = _fno_to_api_dict(
            {
                "symbol": "SENSEX25DEC2680000CE",
                "brsymbol": "SENSEX25DEC2680000CE",
                "name": "SENSEX",
                "exchange": "BFO",
                "token": "123",
                "expiry": "25-DEC-26",
                "strike": 80000,
                "lotsize": 20,
                "instrumenttype": "CE",
            }
        )
        assert out["freeze_qty"] == 0

    def test_arbitrage_leg_exposes_cached_freeze_qty(self, monkeypatch):
        import database.qty_freeze_db as qf
        from services.arbitrage_service import _leg

        monkeypatch.setattr(qf, "get_freeze_qty_for_option", lambda sym, exch: 1800)

        leg = _leg(
            {
                "symbol": "NIFTY25DEC26FUT",
                "exchange": "NFO",
                "expiry": "25-DEC-26",
                "lotsize": 65,
                "tick_size": 0.05,
            }
        )
        assert leg["freeze_qty"] == 1800

    def test_options_order_carries_slicing_keys(self, monkeypatch):
        import services.order_router_service as router
        import services.place_options_order_service as poos
        from database.order_mode import OrderMode

        monkeypatch.setattr(router, "order_mode_for_api_key", lambda _k: OrderMode.AUTO)
        monkeypatch.setattr(
            poos,
            "get_option_symbol",
            lambda **_kw: (
                True,
                {"symbol": "NIFTY25DEC2624000CE", "exchange": "NFO", "underlying_ltp": 24000.0},
                200,
            ),
        )
        monkeypatch.setattr(
            poos,
            "place_order",
            lambda **_kw: (
                True,
                {
                    "status": "success",
                    "orderid": "OPT-1",
                    "orderids": ["OPT-1", "OPT-2"],
                    "sliced": True,
                    "total_quantity": 2500,
                    "split_size": 1000,
                    "freeze_qty": 1000,
                    "freeze_source": "table",
                    "results": [],
                },
                200,
            ),
        )

        ok, body, code = poos.place_options_order(
            {
                "strategy": "Test",
                "underlying": "NIFTY",
                "exchange": "NSE_INDEX",
                "expiry_date": "25DEC26",
                "offset": "ATM",
                "option_type": "CE",
                "action": "BUY",
                "quantity": 2500,
                "pricetype": "MARKET",
                "product": "MIS",
            },
            api_key="test-key",
        )

        assert (ok, code) == (True, 200)
        assert body["sliced"] is True
        assert body["orderids"] == ["OPT-1", "OPT-2"]
        assert body["total_quantity"] == 2500

    def test_combined_close_reply_handles_fractional_refused_quantity(self):
        from decimal import Decimal

        run = slicing.SlicedRun(
            symbol="NIFTY25DEC2624000CE",
            quantity=Decimal("1500.5"),
            sliced=False,
            refusal=slicing.NON_WHOLE_QUANTITY_ABOVE_CAP,
        )
        reply = slicing.combined_close_reply([run])
        assert reply is not None
        ok, body, code = reply
        assert (ok, code) == (False, 400)
        assert body["unsent_quantity"] == "1500.5"
