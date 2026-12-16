"""Offline tests for the CoinDCX plugin: signing, master contract, order mapping,
order API behaviour against a stubbed broker. No network, no credentials."""

import hashlib
import hmac
import json
from types import SimpleNamespace as NS

import pytest

from broker.coindcx.api import order_api
from broker.coindcx.api.baseurl import build_signed_request
from broker.coindcx.database import master_contract_db as mc
from broker.coindcx.mapping import order_data, transform_data
from broker.coindcx.mapping.numbers import to_number, to_plain_string

SPOT = NS(instrumenttype="SPOT", brsymbol="BTCINR", token="S:I-BTC_INR", symbol="BTCINR")
FUT = NS(instrumenttype="PERPFUT", brsymbol="B-BTC_USDT", token="B-BTC_USDT", symbol="BTCUSDTFUT")
INFOS = {"BTCINR": SPOT, "BTCUSDTFUT": FUT}


@pytest.fixture(autouse=True)
def stub_symbols(monkeypatch):
    monkeypatch.setattr(transform_data, "get_symbol_info", lambda s, e: INFOS.get(s))
    monkeypatch.setattr(order_api, "get_symbol_info", lambda s, e: INFOS.get(s))
    monkeypatch.setattr(
        order_data, "get_symbol", lambda token, e: {"B-BTC_USDT": "BTCUSDTFUT"}.get(token)
    )
    monkeypatch.setattr(order_data, "get_oa_symbol", lambda name, e: {"BTCINR": "BTCINR"}.get(name))


# -- signing -----------------------------------------------------------------


def test_signature_is_hmac_of_the_exact_body():
    body, headers = build_signed_request({"side": "buy"}, "KEY", "SECRET")
    assert headers["X-AUTH-APIKEY"] == "KEY"
    expected = hmac.new(b"SECRET", body.encode(), hashlib.sha256).hexdigest()
    assert headers["X-AUTH-SIGNATURE"] == expected
    parsed = json.loads(body)
    assert parsed["side"] == "buy" and isinstance(parsed["timestamp"], int)
    assert " " not in body  # compact separators, as the docs sign


# -- numbers -----------------------------------------------------------------


@pytest.mark.parametrize("raw", [None, "", " ", "-", "nan", float("inf"), True])
def test_to_number_rejects_blank_and_non_finite(raw):
    assert to_number(raw) is None


def test_to_number_and_plain_string():
    assert to_number("1.5") == 1.5
    assert to_plain_string(0.0001) == "0.0001"
    assert to_plain_string(1e-05) == "0.00001"
    assert to_plain_string("5.000") == "5"


# -- master contract ---------------------------------------------------------


def test_spot_rows():
    markets = [
        {
            "coindcx_name": "BTCINR",
            "pair": "I-BTC_INR",
            "status": "active",
            "target_currency_short_name": "BTC",
            "step": 1e-05,
            "min_quantity": 1e-05,
            "base_currency_precision": 1,
        },
        {"coindcx_name": "DEADINR", "pair": "I-DEAD_INR", "status": "inactive"},
    ]
    df = mc.process_spot_markets(markets)
    assert len(df) == 1
    row = df.iloc[0]
    assert (row.symbol, row.brsymbol, row.token, row["name"]) == (
        "BTCINR",
        "BTCINR",
        "S:I-BTC_INR",
        "BTC",
    )
    assert (row.exchange, row.brexchange, row.instrumenttype) == ("CRYPTO", "COINDCX", "SPOT")
    assert row.tick_size == pytest.approx(0.1)


def test_futures_rows_skip_exit_only_and_inactive():
    instruments = [
        {
            "pair": "B-BTC_USDT",
            "status": "active",
            "price_increment": 0.1,
            "quantity_increment": 0.001,
            "min_quantity": 0.001,
            "unit_contract_value": 1.0,
        },
        {"pair": "B-OLD_USDT", "status": "active", "exit_only": True},
        {"pair": "B-GONE_USDT", "status": "inactive"},
    ]
    df = mc.process_futures_instruments(instruments)
    assert list(df.symbol) == ["BTCUSDTFUT"]
    row = df.iloc[0]
    assert (row.token, row.brsymbol, row["name"], row.instrumenttype) == (
        "B-BTC_USDT",
        "B-BTC_USDT",
        "BTC",
        "PERPFUT",
    )
    assert row.expiry == ""


def test_spot_and_futures_tokens_never_collide():
    spot = mc.process_spot_markets(
        [{"coindcx_name": "BTCUSDT", "pair": "B-BTC_USDT", "status": "active"}]
    )
    fut = mc.process_futures_instruments([{"pair": "B-BTC_USDT", "status": "active"}])
    assert set(spot.token).isdisjoint(set(fut.token))


# -- order payloads ----------------------------------------------------------


def _order(**kw):
    base = {
        "symbol": "BTCUSDTFUT",
        "exchange": "CRYPTO",
        "action": "BUY",
        "quantity": "0.5",
        "pricetype": "MARKET",
        "product": "NRML",
    }
    base.update(kw)
    return base


def test_futures_market_has_no_price_and_no_time_in_force():
    o = transform_data.build_futures_order(_order(), FUT)
    assert o["order_type"] == "market_order" and o["side"] == "buy"
    assert "price" not in o and "time_in_force" not in o
    assert o["total_quantity"] == "0.5" and o["pair"] == "B-BTC_USDT"


def test_futures_stop_orders():
    sl = transform_data.build_futures_order(
        _order(pricetype="SL", price="100", trigger_price="99"), FUT
    )
    assert (sl["order_type"], sl["price"], sl["stop_price"]) == ("stop_limit", "100", "99")
    slm = transform_data.build_futures_order(_order(pricetype="SL-M", trigger_price="99"), FUT)
    assert slm["order_type"] == "stop_market" and "price" not in slm


def test_limit_without_price_is_refused():
    with pytest.raises(transform_data.OrderRefused):
        transform_data.build_futures_order(_order(pricetype="LIMIT", price="0"), FUT)


def test_spot_refuses_stop_orders():
    with pytest.raises(transform_data.OrderRefused, match="MARKET and LIMIT"):
        transform_data.build_spot_order(_order(symbol="BTCINR", pricetype="SL-M"), SPOT)


def test_spot_limit_payload():
    o = transform_data.build_spot_order(
        _order(symbol="BTCINR", pricetype="LIMIT", price="4500000", quantity="0.0001"), SPOT
    )
    assert o["market"] == "BTCINR" and o["price_per_unit"] == "4500000"
    assert o["total_quantity"] == "0.0001" and len(o["client_order_id"]) <= 36


def test_unknown_exchange_and_symbol_refused():
    with pytest.raises(transform_data.OrderRefused, match="CRYPTO"):
        transform_data.resolve_instrument("BTCINR", "NSE")
    with pytest.raises(transform_data.OrderRefused, match="not found"):
        transform_data.resolve_instrument("NOPE", "CRYPTO")


# -- order API against a stubbed broker --------------------------------------


class Broker:
    """Records private calls and answers from a script of (endpoint -> reply)."""

    def __init__(self, replies):
        self.replies, self.calls = replies, []

    def __call__(self, method, endpoint, auth, body=None, clock="private", timeout=30.0):
        self.calls.append((endpoint, body))
        reply = self.replies[endpoint]
        reply = reply(body) if callable(reply) else reply
        status, data = reply
        return status, data, json.dumps(data)


@pytest.fixture
def broker(monkeypatch):
    def install(replies):
        b = Broker(replies)
        monkeypatch.setattr(order_api, "private_request", b)
        return b

    return install


def test_place_spot_returns_numeric_id(broker):
    b = broker({"/exchange/v1/orders/create": (200, {"orders": [{"id": "815052513"}]})})
    _, resp, orderid = order_api.place_order_api(
        _order(symbol="BTCINR", pricetype="LIMIT", price="1"), "k"
    )
    assert orderid == "815052513" and resp["status"] == "success"
    assert b.calls[0][1]["market"] == "BTCINR"


def test_place_refusal_over_http_200_is_an_error(broker):
    broker(
        {"/exchange/v1/orders/create": (200, {"message": "Insufficient funds", "status": "error"})}
    )
    r, resp, orderid = order_api.place_order_api(
        _order(symbol="BTCINR", pricetype="LIMIT", price="1"), "k"
    )
    assert orderid is None and resp["status"] == "error" and "Insufficient" in resp["message"]
    assert r.status == 400


def test_place_futures_wraps_order(broker, monkeypatch):
    monkeypatch.setattr(order_api, "_leverage_for", lambda d: "")
    b = broker({"/exchange/v1/derivatives/futures/orders/create": (200, [{"id": "u-1"}])})
    _, resp, orderid = order_api.place_order_api(_order(), "k")
    assert orderid == "u-1"
    assert b.calls[0][1]["order"]["pair"] == "B-BTC_USDT"


def test_cancel_routes_by_id_shape(broker):
    ok = {"message": "success", "status": "success", "code": 200}
    b = broker(
        {
            "/exchange/v1/orders/cancel": (200, ok),
            "/exchange/v1/derivatives/futures/orders/cancel": (200, ok),
        }
    )
    assert order_api.cancel_order("815052513", "k")[1] == 200
    assert order_api.cancel_order("714d2080-1fe3-4c6e-ba81-9d2ac9a46003", "k")[1] == 200
    assert [c[0] for c in b.calls] == [
        "/exchange/v1/orders/cancel",
        "/exchange/v1/derivatives/futures/orders/cancel",
    ]
    assert b.calls[0][1] == {"id": 815052513}


def test_cancel_failure_reports_broker_message(broker):
    broker({"/exchange/v1/orders/cancel": (400, {"message": "This order cannot be cancelled"})})
    body, status = order_api.cancel_order("1", "k")
    assert status == 400 and "cannot be cancelled" in body["message"]


def test_modify_spot_refuses_quantity_change(broker):
    broker({"/exchange/v1/orders/status": (200, {"id": "1", "total_quantity": 2})})
    body, status = order_api.modify_order(
        {"orderid": "1", "pricetype": "LIMIT", "price": "10", "quantity": "3"}, "k"
    )
    assert status == 400 and "price only" in body["message"]


def test_modify_refuses_non_limit(broker):
    broker({})
    body, status = order_api.modify_order(
        {"orderid": "1", "pricetype": "SL", "price": "10", "quantity": "3"}, "k"
    )
    assert status == 400


def test_close_all_reports_read_failure(broker):
    broker({"/exchange/v1/derivatives/futures/positions": (500, {"message": "boom"})})
    body, status = order_api.close_all_positions("apikey", "k")
    assert status == 500 and body["status"] == "error"


def test_close_all_exits_each_position_and_lists_failures(broker):
    exits = iter([(200, {"message": "success", "code": 200}), (400, {"message": "nope"})])
    b = broker(
        {
            "/exchange/v1/derivatives/futures/positions": (
                200,
                [
                    {"id": "p1", "pair": "B-BTC_USDT", "active_pos": 1.0},
                    {"id": "p2", "pair": "B-ETH_USDT", "active_pos": -2.0},
                    {"id": "p3", "pair": "B-SOL_USDT", "active_pos": 0.0},
                ],
            ),
            "/exchange/v1/derivatives/futures/positions/exit": lambda body: next(exits),
        }
    )
    body, status = order_api.close_all_positions("apikey", "k")
    assert status == 500 and "B-ETH_USDT" in body["message"]
    exited = [c[1]["id"] for c in b.calls if c[0].endswith("/exit")]
    assert exited == ["p1", "p2"]  # the flat position is skipped


def test_cancel_all_fails_when_open_orders_cannot_be_read(broker):
    broker({"/exchange/v1/derivatives/futures/orders": (500, {"message": "down"})})
    canceled, failed = order_api.cancel_all_orders_api({}, "k")
    assert canceled == [] and failed


def test_positions_read_failure_is_an_error_not_flat(broker):
    broker({"/exchange/v1/derivatives/futures/positions": (500, {"message": "down"})})
    result = order_api.get_positions("k")
    assert isinstance(result, dict) and result["status"] == "error"
    with pytest.raises(order_api.PositionReadError):
        order_api.get_positions("k", strict=True)


# -- order book mapping ------------------------------------------------------


def test_order_mapping_statuses_and_symbols():
    rows = [
        {
            "_kind": "futures",
            "id": "u1",
            "pair": "B-BTC_USDT",
            "side": "sell",
            "status": "untriggered",
            "order_type": "stop_market",
            "total_quantity": 1.0,
            "remaining_quantity": 1.0,
            "stop_price": 99.0,
            "price": 0.0,
            "created_at": 1797400000000,
        },
        {
            "_kind": "spot",
            "id": "8",
            "market": "BTCINR",
            "side": "buy",
            "status": "partially_filled",
            "order_type": "limit_order",
            "total_quantity": 2,
            "remaining_quantity": 1,
            "price_per_unit": 10,
            "created_at": "2026-12-16T05:00:00.000Z",
        },
    ]
    mapped = order_data.map_order_data(rows)
    out = order_data.transform_order_data(mapped)
    assert out[0]["symbol"] == "BTCUSDTFUT" and out[0]["pricetype"] == "SL-M"
    assert out[0]["order_status"] == "open" and out[0]["product"] == "NRML"
    assert out[1]["symbol"] == "BTCINR" and out[1]["product"] == "CNC"
    assert out[1]["filled_quantity"] == 1
    stats = order_data.calculate_order_statistics(mapped)
    assert stats["total_open_orders"] == 2 and stats["total_buy_orders"] == 1


def test_error_dict_passes_through_mapping():
    err = {"status": "error", "message": "x"}
    assert order_data.map_order_data(err) is err


# -- login reply -------------------------------------------------------------


@pytest.mark.parametrize(
    "reply, ok",
    [
        ([{"coindcx_id": "x"}], True),  # as documented
        ({"coindcx_id": "x"}, True),  # as the live API answers
        ({"data": {"coindcx_id": "x"}}, True),
        ({"status": "error", "message": "nope"}, False),
        ([], False),
        ({}, False),
    ],
)
def test_login_reply_shapes(reply, ok):
    from broker.coindcx.api.auth_api import _has_account_id

    assert _has_account_id(reply) is ok
