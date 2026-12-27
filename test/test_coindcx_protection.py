"""Offline tests against a simulated CoinDCX book and disposable request journal."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from broker.coindcx.api import data, order_api, protection
from broker.coindcx.mapping import transform_data
from database.order_mode import OrderMode
from restx_api import api_v1_bp
from services import order_router_service, place_order_service
from services import protected_order_service as service

PAIR = "B-XAU_USDT"
PATH = "/api/v1/placeorder/protected"


class Exchange:
    post: Callable
    events: list

    def __init__(self):
        self.payload = {
            "apikey": "offline",
            "request_id": "signal-42",
            "operation": "submit",
            "strategy": "test",
            "symbol": "XAUUSDFUT",
            "exchange": "CRYPTO",
            "product": "NRML",
            "pricetype": "MARKET",
            "action": "BUY",
            "quantity": 0.01,
            "stop_loss": 90,
            "take_profit": 110,
        }
        self.position: dict = {
            "pair": PAIR,
            "id": "position",
            "active_pos": 0,
            "inactive_pos_buy": 0,
            "inactive_pos_sell": 0,
            "avg_price": "100",
            "stop_loss_trigger": 0,
            "take_profit_trigger": 0,
        }
        self.book = {}
        self.writes = []
        self.partial = False
        self.failure = None

    def request(self, method, endpoint, auth, body, clock="private", *, is_order_write=False):
        assert method == "POST" and auth == "offline-token"
        call = endpoint.rsplit("/", 1)[1]
        assert is_order_write == (call in {"create", "create_tpsl", "cancel"})
        if call == "positions":
            return 200, [self.position.copy()], ""
        if call == "orders":
            return 200, [o.copy() for o in self.book.values() if o["side"] == body["side"]], ""
        self.writes.append((call, body))
        if call == "create":
            order = body["order"]
            self.book["entry"] = dict(
                order,
                id="entry",
                created_at=1000,
                avg_price="100",
                cancelled_quantity="0",
                remaining_quantity="0.006" if self.partial else "0",
                status="partially_filled" if self.partial else "filled",
            )
            self.position["active_pos"] = (1 if order["side"] == "buy" else -1) * (
                0.004 if self.partial else 0.01
            )
            if self.failure == "entry":
                raise TimeoutError
            if self.failure == "mismatch":
                self.position["active_pos"] = 0.02
            if self.failure == "wait":
                self.book["entry"].update(status="open", remaining_quantity="0.01", avg_price=0)
                self.position["active_pos"] = 0
            return 200, [self.book["entry"]], ""
        if call == "create_tpsl":
            return self.create_exits(body)
        if call == "cancel":
            key = body["id"]
            if key == "entry":
                self.book[key].update(
                    status="partially_cancelled", cancelled_quantity="0.006", remaining_quantity=0
                )
            else:
                self.book[key]["status"] = "cancelled"
                self.position[key + "_trigger"] = 0
            return 200, {"status": "success"}, ""
        raise AssertionError(call)

    def create_exits(self, body):
        reply = {}
        for key in ("stop_loss", "take_profit"):
            if self.failure == key:
                reply[key] = {"success": False, "error": "rejected"}
                continue
            side = "sell" if self.position["active_pos"] > 0 else "buy"
            self.position[key + "_trigger"] = body[key]["stop_price"]
            reply[key] = self.book[key] = dict(
                body[key], id=key, pair=PAIR, side=side, status="untriggered", stage="tpsl_exit"
            )
        if self.failure == "reply":
            raise TimeoutError
        return 200, reply, ""


@pytest.fixture
def market(monkeypatch, tmp_path):
    broker = Exchange()
    db = create_engine("sqlite:///" + str(tmp_path / "journal.db"), poolclass=NullPool)
    service.journal.create(db)
    monkeypatch.setattr(service, "engine", db)
    monkeypatch.setattr(service, "time", SimpleNamespace(sleep=lambda _: None))
    monkeypatch.setattr(order_router_service, "order_mode_for_api_key", lambda _: OrderMode.AUTO)
    monkeypatch.setattr(service, "verify_api_key", lambda _: "tester")
    monkeypatch.setattr(service, "get_auth_token_broker", lambda _: ("offline-token", "coindcx"))
    monkeypatch.setattr(service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: False)
    broker.events = []
    monkeypatch.setattr(place_order_service.bus, "publish", broker.events.append)
    monkeypatch.setattr(order_api, "_leverage_for", lambda _: None)
    info = SimpleNamespace(instrumenttype="PERPFUT", brsymbol=PAIR, tick_size=0.1)
    monkeypatch.setattr(transform_data, "get_symbol_info", lambda *_: info)
    monkeypatch.setattr(data, "_snapshot", lambda _: {PAIR: {"ls": 100}})
    monkeypatch.setattr(order_api, "private_request", broker.request)
    monkeypatch.setattr(protection, "private_request", broker.request)
    app = Flask(__name__)
    app.register_blueprint(api_v1_bp)
    route = next(rule for rule in app.url_map.iter_rules() if rule.rule == PATH)
    assert route.endpoint == "api_v1.place_order_protected_order"
    client = app.test_client()
    broker.post = lambda **changes: client.post(PATH, json={**broker.payload, **changes})
    yield broker
    db.dispose()


@pytest.mark.parametrize("action,stop,target", [("BUY", 90, 110), ("SELL", 110, 90)])
def test_native_pair_and_idempotent_reconciliation(market, action, stop, target):
    market.payload.update(action=action, stop_loss=stop, take_profit=target)
    for operation in ("submit", "submit", "reconcile"):
        result = market.post(operation=operation)
        assert result.status_code == 200, result.json
        assert result.json["state"] == "protected"
        assert result.json["filled_quantity"] == "0.01"
        assert result.json["average_price"] == "100"
    assert [w[0] for w in market.writes] == ["create", "create_tpsl"]
    assert market.writes[0][1]["order"]["total_quantity"] == "0.01"
    assert len(market.events) == 1
    assert market.events[0].quantity == 0.01
    assert "apikey" not in market.events[0].request_data
    assert market.writes[1][1] == {
        "id": "position",
        "stop_loss": {"order_type": "stop_market", "stop_price": str(stop)},
        "take_profit": {"order_type": "take_profit_market", "stop_price": str(target)},
    }


def test_partial_fill_protected_and_remainder_cancelled(market):
    market.partial = True
    result = market.post()
    assert result.status_code == 200, result.json
    assert result.json["filled_quantity"] == "0.004"
    assert market.writes[-1] == ("cancel", {"id": "entry"})


@pytest.mark.parametrize(
    "exit_key,other", [("stop_loss", "take_profit"), ("take_profit", "stop_loss")]
)
def test_flat_cancels_only_surviving_sibling_and_checks_again(market, exit_key, other):
    assert market.post().status_code == 200
    market.position["active_pos"] = 0
    market.book[exit_key]["status"] = "filled"
    market.position[exit_key + "_trigger"] = 0
    assert market.post(operation="reconcile").json["state"] == "flat"
    assert market.writes[-1] == ("cancel", {"id": other})
    assert market.post().json["state"] == "flat"
    assert len(market.writes) == 3


def test_lost_protection_response_recovers_without_another_write(market):
    market.failure = "reply"
    assert market.post().status_code == 503
    assert market.post(operation="reconcile").json["state"] == "protected"
    assert len(market.writes) == 2


def test_lost_entry_response_does_not_reenter(market):
    market.failure = "entry"
    assert market.post().status_code >= 400
    assert market.post().status_code == 409
    assert len(market.writes) == 1


@pytest.mark.parametrize("failure", ["take_profit", "stop_loss", "mismatch"])
def test_incomplete_pair_or_wrong_size_is_not_success(market, failure):
    market.failure = failure
    assert market.post().status_code == 409
    count = len(market.writes)
    assert market.post(operation="reconcile").status_code == 409
    assert len(market.writes) == count


def test_delayed_fill_reconnect_and_conflicting_signal(market):
    assert market.post(operation="reconcile").status_code == 404
    market.failure = "wait"
    assert market.post().status_code == 202
    assert market.post(quantity=0.02).status_code == 409
    assert market.post(request_id="another").status_code == 409
    market.book["entry"].update(status="filled", avg_price=100, remaining_quantity=0)
    market.position["active_pos"] = 0.01
    assert market.post(operation="reconcile").json["state"] == "protected"
    assert len(market.writes) == 2


@pytest.mark.parametrize(
    "change",
    [
        {"stop_loss": 101},
        {"take_profit": 88},
        {"stop_loss": 90.01},
        {"quantity": 0},
        {"quantity": True},
        {"exchange": "NSE"},
        {"product": "MIS"},
        {"pricetype": "LIMIT"},
        {"operation": "unknown"},
        {"request_id": ""},
        {"reduce_only": False},
    ],
)
def test_invalid_requests_never_write(market, change):
    assert market.post(**change).status_code in (400, 409)
    assert not market.writes


@pytest.mark.parametrize("mode", [OrderMode.SEMI_AUTO, OrderMode.UNKNOWN, None])
def test_no_approval_bypass(market, monkeypatch, mode):
    monkeypatch.setattr(order_router_service, "order_mode_for_api_key", lambda _: mode)
    assert market.post().status_code in (403, 503)
    assert not market.writes


def test_sandbox_or_other_broker_never_writes(market, monkeypatch):
    monkeypatch.setattr(service, "get_analyze_mode", lambda: True)
    assert market.post().status_code == 403
    monkeypatch.setattr(service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(service, "get_auth_token_broker", lambda _: ("token", "other"))
    assert market.post().status_code == 403
    assert not market.writes


def test_concurrent_submissions_only_send_one_entry(market, monkeypatch):
    barrier = Barrier(2)
    original = protection.preflight

    def simultaneous(*args):
        original(*args)
        barrier.wait(timeout=5)

    monkeypatch.setattr(protection, "preflight", simultaneous)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(service.protected_order, [market.payload.copy() for _ in range(2)]))
    assert sorted(code for _, code in results) == [200, 409]
    assert [w[0] for w in market.writes] == ["create", "create_tpsl"]


def test_conflicting_position_or_unrelated_order_is_not_modified(market):
    market.position["active_pos"] = -0.01
    assert market.post().status_code == 409
    market.position["active_pos"] = 0
    market.book["foreign"] = {"id": "other", "side": "sell", "pair": PAIR, "status": "open"}
    assert market.post().status_code == 409
    assert not market.writes


def test_no_cancel_on_reversal_or_stale_flat_read(market):
    assert market.post().status_code == 200
    market.position["active_pos"] = -0.01
    assert market.post(operation="reconcile").status_code == 409
    market.position["active_pos"] = 0
    assert market.post(operation="reconcile").status_code == 202
    assert len(market.writes) == 2


def test_position_read_failure_is_not_flat(market, monkeypatch):
    assert market.post().status_code == 200
    monkeypatch.setattr(order_api, "_futures_positions", lambda _: [])
    assert market.post(operation="reconcile").status_code == 202
    assert len(market.writes) == 2


def test_broker_cancelled_sibling_needs_no_second_cancel(market):
    assert market.post().status_code == 200
    market.book["take_profit"]["status"] = "filled"
    market.book["stop_loss"]["status"] = "cancelled"
    market.position.update(active_pos=0, stop_loss_trigger=0, take_profit_trigger=0)
    assert market.post(operation="reconcile").json["state"] == "flat"
    assert len(market.writes) == 2


def test_spot_rejected(market, monkeypatch):
    monkeypatch.setattr(
        transform_data, "get_symbol_info", lambda *_: SimpleNamespace(instrumenttype="SPOT")
    )
    assert market.post().status_code == 400
    assert not market.writes


def test_no_second_creation_after_changed_account(market, monkeypatch):
    assert market.post().status_code == 200
    monkeypatch.setattr(service, "get_auth_token_broker", lambda _: ("different-token", "coindcx"))
    assert market.post().status_code == 409
    assert len(market.writes) == 2


@pytest.mark.parametrize("failure", ["take_profit", "stop_loss", "reply"])
def test_failed_protection_cancels_partial_entry_remainder(market, failure):
    market.partial = True
    market.failure = failure
    assert market.post().status_code >= 400
    assert market.writes[-1] == ("cancel", {"id": "entry"})
    assert market.book["entry"]["remaining_quantity"] == 0


def test_reconnect_does_not_attach_to_a_reopened_position(market):
    market.failure = "wait"
    assert market.post().status_code == 202
    market.book["entry"].update(status="filled", avg_price=100, remaining_quantity=0)
    market.position["active_pos"] = 0.01
    market.book["new"] = {**market.book["entry"], "id": "new", "updated_at": 2000}
    assert market.post(operation="reconcile").status_code == 409
    assert len(market.writes) == 1
