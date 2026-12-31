"""Offline tests for the CoinDCX plugin: signing, master contract, order mapping,
order API behaviour against a stubbed broker. No network, no credentials."""

import hashlib
import hmac
import json
import re
from types import SimpleNamespace as NS

import pytest

from broker.coindcx.api import order_api
from broker.coindcx.api.baseurl import build_signed_request
from broker.coindcx.database import master_contract_db as mc
from broker.coindcx.mapping import order_data, transform_data
from broker.coindcx.mapping.numbers import to_number, to_plain_string

SPOT = NS(instrumenttype="SPOT", brsymbol="BTCINR", token="S:I-BTC_INR", symbol="BTCINR")
FUT = NS(instrumenttype="PERPFUT", brsymbol="B-BTC_USDT", token="B-BTC_USDT", symbol="BTCUSDFUT")
INFOS = {"BTCINR": SPOT, "BTCUSDFUT": FUT}


@pytest.fixture(autouse=True)
def stub_symbols(monkeypatch):
    monkeypatch.setattr(transform_data, "get_symbol_info", lambda s, e: INFOS.get(s))
    monkeypatch.setattr(order_api, "get_symbol_info", lambda s, e: INFOS.get(s))
    monkeypatch.setattr(
        order_data, "get_symbol", lambda token, e: {"B-BTC_USDT": "BTCUSDFUT"}.get(token)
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
    assert list(df.symbol) == ["BTCUSDFUT"]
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
        "symbol": "BTCUSDFUT",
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


ORDER_WRITE = re.compile(r"/(create|edit|cancel|cancel_all|cancel_all_open_orders|exit)$")


class Broker:
    """Records private calls and answers from a script of (endpoint -> reply)."""

    def __init__(self, replies):
        self.replies, self.calls = replies, []

    def __call__(
        self,
        method,
        endpoint,
        auth,
        body=None,
        clock="private",
        timeout=30.0,
        is_order_write=False,
    ):
        assert is_order_write == bool(ORDER_WRITE.search(endpoint)), endpoint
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
    assert out[0]["symbol"] == "BTCUSDFUT" and out[0]["pricetype"] == "SL-M"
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


# -- options ------------------------------------------------------------------


def _option(**kw):
    base = {
        "symbol": "BTC-17DEC26-44250-C-USDT",
        "isActive": True,
        "baseCoin": "BTC",
        "optionsType": "Call",
        "expiryTime": "1797494400000",
        "strikePrice": "44250",
        "priceFilter": {"tickSize": "5"},
        "lotSizeFilter": {"qtyStep": "0.01"},
    }
    base.update(kw)
    return base


def test_option_rows():
    df = mc.process_option_instruments(
        [
            _option(),
            _option(symbol="BTC-17DEC26-44250-P-USDT", optionsType="Put"),
            _option(symbol="X-OLD", isActive=False),
            _option(symbol="X-NOSTRIKE", strikePrice=""),
        ]
    )
    call, put = df.iloc[0], df.iloc[1]
    assert (call.symbol, call.instrumenttype, call.expiry) == (
        "BTC17DEC2644250CE",
        "CE",
        "17-DEC-26",
    )
    assert put.symbol == "BTC17DEC2644250PE" and put.instrumenttype == "PE"
    assert (call.brsymbol, call.token, call["name"], call.strike) == (
        "BTC-17DEC26-44250-C-USDT",
        "BTC-17DEC26-44250-C-USDT",
        "BTC",
        44250.0,
    )
    assert (call.lotsize, call.tick_size, call.exchange, call.brexchange) == (
        0.01,
        5.0,
        "CRYPTO",
        "COINDCX",
    )
    assert len(df) == 2


def test_option_symbol_pads_the_day_the_broker_leaves_bare():
    # CoinDCX writes 1JAN27; OpenAlgo's option tools build 01JAN27.
    df = mc.process_option_instruments(
        [_option(symbol="BTC-1JAN27-44250-C-USDT", expiryTime="1798790400000")]
    )
    assert df.iloc[0].symbol == "BTC01JAN2744250CE" and df.iloc[0].expiry == "01-JAN-27"


def test_option_tokens_do_not_collide_with_spot_or_futures():
    opt = mc.process_option_instruments([_option()])
    spot = mc.process_spot_markets(
        [{"coindcx_name": "BTCUSDT", "pair": "B-BTC_USDT", "status": "active"}]
    )
    fut = mc.process_futures_instruments([{"pair": "B-BTC_USDT", "status": "active"}])
    assert set(opt.token).isdisjoint(spot.token) and set(opt.token).isdisjoint(fut.token)


def test_perpetual_is_named_the_way_the_option_tools_look_it_up():
    assert mc.futures_symbol("B-BTC_USDT") == "BTCUSDFUT"
    assert mc.futures_symbol("B-1000SHIB_USDT") == "1000SHIBUSDFUT"


def test_option_order_is_refused_with_a_way_forward(monkeypatch):
    ce = NS(
        instrumenttype="CE",
        brsymbol="BTC-17DEC26-44250-C-USDT",
        token="t",
        symbol="BTC17DEC2644250CE",
    )
    monkeypatch.setattr(transform_data, "get_symbol_info", lambda s, e: ce)
    with pytest.raises(transform_data.OrderRefused, match="CoinDCX app"):
        transform_data.resolve_instrument("BTC17DEC2644250CE", "CRYPTO")


@pytest.fixture
def option_data(monkeypatch):
    from broker.coindcx.api import data

    ce = NS(
        instrumenttype="CE",
        brsymbol="BTC-17DEC26-44250-C-USDT",
        token="t",
        symbol="BTC17DEC2644250CE",
    )
    monkeypatch.setattr(data, "get_symbol_info", lambda s, e: ce if s == ce.symbol else None)
    data._option_tickers.clear()
    calls = []

    def serve(replies):
        def fake(url, params=None, host="api", timeout=20.0):
            calls.append((url, params))
            return replies[url]

        monkeypatch.setattr(data, "public_get", fake)
        return calls

    return data, serve


TICKER = {
    "symbol": "BTC-17DEC26-44250-C-USDT",
    "lastPrice": "720",
    "highPrice24h": "920",
    "lowPrice24h": "695",
    "bidPrice": "725",
    "askPrice": "730",
    "volume24h": "5.27",
    "openInterest": "2.63",
    "change24h": "0.0714285",
}


def _ticker_reply(row=TICKER):
    return (200, {"status": "success", "data": [row]}, "")


def test_option_quote_comes_from_the_ticker(option_data):
    data, serve = option_data
    calls = serve({"/api/v1/options/ticker": _ticker_reply()})
    q = data.BrokerData().get_quotes("BTC17DEC2644250CE", "CRYPTO")
    assert (q["ltp"], q["high"], q["low"], q["bid"], q["ask"], q["volume"], q["oi"]) == (
        720.0,
        920.0,
        695.0,
        725.0,
        730.0,
        5.27,
        2.63,
    )
    assert q["prev_close"] == pytest.approx(720 / 1.0714285)
    assert calls == [("/api/v1/options/ticker", {"symbol": "BTC-17DEC26-44250-C-USDT"})]


def test_option_multiquotes_keep_one_failure_from_sinking_the_rest(option_data):
    data, serve = option_data
    serve({"/api/v1/options/ticker": _ticker_reply()})
    out = data.BrokerData().get_multiquotes(
        [
            {"symbol": "BTC17DEC2644250CE", "exchange": "CRYPTO"},
            {"symbol": "NOPE", "exchange": "CRYPTO"},
        ]
    )
    assert out[0]["data"]["ltp"] == 720.0 and "volume" not in out[0]["data"]
    assert "not found" in out[1]["error"]


def test_option_quote_failure_raises_not_zeros(option_data):
    data, serve = option_data
    serve(
        {
            "/api/v1/options/ticker": (
                400,
                {"status": "error", "error": {"details": "instrument not found"}},
                "",
            )
        }
    )
    with pytest.raises(data.CoinDCXError, match="instrument not found"):
        data.BrokerData().get_quotes("BTC17DEC2644250CE", "CRYPTO")


def test_option_depth_reads_the_book(option_data):
    data, serve = option_data
    serve(
        {
            "/api/v1/options/ticker": _ticker_reply(),
            "/api/v1/options/orderbook/BTC-17DEC26-44250-C-USDT": (
                200,
                {
                    "status": "success",
                    "data": {"bids": {"725": "1.08", "720": "2"}, "asks": {"730": "0.33"}},
                },
                "",
            ),
        }
    )
    d = data.BrokerData().get_depth("BTC17DEC2644250CE", "CRYPTO")
    assert d["bids"][0] == {"price": 725.0, "quantity": 1.08} and d["asks"][0]["price"] == 730.0
    assert len(d["bids"]) == 5 and d["totalbuyqty"] == pytest.approx(3.08)



def test_option_stream_fields_and_channels():
    from broker.coindcx.streaming.coindcx_adapter import _ticker_fields
    from broker.coindcx.streaming.coindcx_mapping import CoinDCXChannelMapper

    fields = _ticker_fields(TICKER)
    assert fields["ltp"] == 720.0 and fields["bid_price"] == 725.0 and fields["oi"] == 2.63
    assert fields["change_percent"] == pytest.approx(7.14285)
    assert "bid_qty" not in fields  # the broker did not send it
    sym = "BTC-17DEC26-44250-C-USDT"
    assert CoinDCXChannelMapper.option_channels(sym, 2) == (f"{sym}.ticker",)
    assert CoinDCXChannelMapper.option_channels(sym, 3) == (f"{sym}.ticker", f"{sym}.orderbook.25")


def test_futures_range_without_candles_is_empty_not_a_failure(monkeypatch):
    """The chart asks for years before a contract existed; the broker says no_data."""
    from broker.coindcx.api import data

    fut = NS(
        instrumenttype="PERPFUT", brsymbol="B-BTC_USDT", token="B-BTC_USDT", symbol="BTCUSDFUT"
    )
    monkeypatch.setattr(data, "get_symbol_info", lambda s, e: fut)
    monkeypatch.setattr(data, "public_get", lambda *a, **k: (200, {"s": "no_data", "data": []}, ""))
    df = data.BrokerData().get_history("BTCUSDFUT", "CRYPTO", "D", "1996-12-16", "2015-12-16")
    assert df.empty and list(df.columns)[:2] == ["timestamp", "open"]


def test_futures_candle_error_is_still_a_failure(monkeypatch):
    from broker.coindcx.api import data

    fut = NS(
        instrumenttype="PERPFUT", brsymbol="B-BTC_USDT", token="B-BTC_USDT", symbol="BTCUSDFUT"
    )
    monkeypatch.setattr(data, "get_symbol_info", lambda s, e: fut)
    monkeypatch.setattr(
        data, "public_get", lambda *a, **k: (200, {"s": "error", "errmsg": "x"}, "")
    )
    with pytest.raises(data.CoinDCXError):
        data.BrokerData().get_history("BTCUSDFUT", "CRYPTO", "D", "2026-12-01", "2026-12-16")


def test_futures_history_is_read_in_windows_below_the_broker_cap(monkeypatch):
    """One call returns the OLDEST 30,000 candles of a bigger range; the newest were lost."""
    from broker.coindcx.api import data

    fut = NS(
        instrumenttype="PERPFUT", brsymbol="B-BTC_USDT", token="B-BTC_USDT", symbol="BTCUSDFUT"
    )
    monkeypatch.setattr(data, "get_symbol_info", lambda s, e: fut)
    calls = []

    def broker(url, params=None, host="api", timeout=20.0):
        calls.append((params["from"], params["to"]))
        times = range(params["from"] - params["from"] % 60 + 60, params["to"] + 1, 60)
        rows = [
            {"time": t * 1000, "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1}
            for t in times
        ][:30_000]  # the broker's cap, keeping the oldest
        return 200, {"s": "ok", "data": rows}, ""

    monkeypatch.setattr(data, "public_get", broker)
    df = data.BrokerData().get_history("BTCUSDFUT", "CRYPTO", "1m", "2026-10-17", "2026-12-16")
    days = 61
    assert len(calls) >= 3  # 60 days of 1m is more than one window
    assert len(df) >= days * 1440 - 1500  # the whole range, not the oldest 30,000
    assert df.timestamp.is_unique and df.timestamp.is_monotonic_increasing
    assert df.timestamp.iloc[-1] > df.timestamp.iloc[0] + 59 * 86400  # reaches the newest end


def _spot_pages(monkeypatch):
    """A spot candle endpoint: 1000 per call, newest first, one candle a minute."""
    from broker.coindcx.api import data

    spot = NS(instrumenttype="SPOT", brsymbol="BTCINR", token="S:I-BTC_INR", symbol="BTCINR")
    monkeypatch.setattr(data, "get_symbol_info", lambda s, e: spot)
    calls = []

    def broker(url, params=None, host="api", timeout=20.0):
        calls.append(params)
        last = (params["endTime"] // 60000) * 60000
        first = max(params["startTime"], last - 999 * 60000)
        rows = [
            {"time": t, "open": 1, "high": 2, "low": 1, "close": 1.5, "volume": 1}
            for t in range(last, first - 1, -60000)
        ]
        return 200, rows, ""

    monkeypatch.setattr(data, "public_get", broker)
    return data, calls


@pytest.mark.parametrize("interval", ["1m", "10m", "20m"])
def test_spot_intraday_history_is_clamped_to_the_horizon(monkeypatch, interval):
    data, calls = _spot_pages(monkeypatch)
    df = data.BrokerData().get_history("BTCINR", "CRYPTO", interval, "2026-06-01", "2026-12-16")
    # not the 200 pages six months of 1m needs; one call more may finish the boundary
    assert len(calls) <= data._SPOT_MAX_1M_PAGES + 1
    assert not df.empty
    # the newest part is kept: the horizon cuts the old end, never the recent one
    assert df.timestamp.iloc[-1] - df.timestamp.iloc[0] < 42 * 86400


def test_spot_range_inside_the_horizon_is_not_clamped(monkeypatch):
    data, calls = _spot_pages(monkeypatch)
    df = data.BrokerData().get_history("BTCINR", "CRYPTO", "5m", "2026-11-16", "2026-12-16")
    assert df.timestamp.iloc[-1] - df.timestamp.iloc[0] > 29 * 86400  # all 30 days


# -- funds -------------------------------------------------------------------

RATE = 100.0  # INR per USDT, so every expected figure is easy to check by eye


def _funds(monkeypatch, wallets, spot, wallet_status=200, rate=RATE):
    from broker.coindcx.api import funds
    from broker.coindcx.api.client import CoinDCXError

    def price(market):
        if rate is None:
            raise CoinDCXError("No price for USDTINR, so the balance cannot be valued")
        assert market == "USDTINR"
        return rate

    monkeypatch.setattr(funds, "private_request", lambda *a, **k: (wallet_status, wallets, ""))
    monkeypatch.setattr(funds, "_spot_balances", lambda auth: spot)
    monkeypatch.setattr(funds, "_futures_positions", lambda auth: [])
    monkeypatch.setattr(funds, "spot_last_price", price)
    return funds


USDT_WALLET = {
    "currency_short_name": "USDT",
    "balance": "100",
    "locked_balance": "10",
    "cross_order_margin": "0",
    "cross_user_margin": "5",
}


def test_funds_are_zero_when_the_account_holds_nothing(monkeypatch):
    margin = _funds(monkeypatch, [], [], rate=None).get_margin_data("K")  # no rate is needed
    assert margin["availablecash"] == "0.00" and margin["utiliseddebits"] == "0.00"


def test_funds_value_spot_usdt_in_inr_when_there_is_no_futures_wallet(monkeypatch):
    spot = [{"currency": "USDT", "balance": "42.5", "locked_balance": "7"}]
    margin = _funds(monkeypatch, [], spot).get_margin_data("K")
    assert margin["availablecash"] == "4250.00"
    assert margin["utiliseddebits"] == "700.00"


def test_funds_add_spot_inr_and_usdt_and_the_futures_wallet(monkeypatch):
    spot = [
        {"currency": "USDT", "balance": "42.5", "locked_balance": "7"},
        {"currency": "INR", "balance": "396.8", "locked_balance": "20"},
    ]
    margin = _funds(monkeypatch, [USDT_WALLET], spot).get_margin_data("K")
    assert margin["availablecash"] == "14646.80"  # (100 + 42.5) * 100 + 396.8
    assert margin["utiliseddebits"] == "2220.00"  # (10 + 5 + 7) * 100 + 20


def test_funds_count_an_inr_futures_wallet_without_a_rate(monkeypatch):
    wallets = [{"currency_short_name": "INR", "balance": "1000", "locked_balance": "0"}]
    margin = _funds(monkeypatch, wallets, [], rate=None).get_margin_data("K")
    assert margin["availablecash"] == "1000.00"


def test_funds_ignore_spot_coins_other_than_inr_and_usdt(monkeypatch):
    spot = [{"currency": "BTC", "balance": "1"}, {"currency": "TRX", "balance": "3.5"}]
    assert _funds(monkeypatch, [], spot).get_margin_data("K")["availablecash"] == "0.00"


def test_funds_fail_when_usdt_cannot_be_valued(monkeypatch):
    from broker.coindcx.api.client import CoinDCXError

    spot = [{"currency": "USDT", "balance": "1"}]
    with pytest.raises(CoinDCXError, match="cannot be valued"):
        _funds(monkeypatch, [], spot, rate=None).get_margin_data("K")


@pytest.mark.parametrize("status,body", [(500, None), (200, {"message": "x"}), (401, [])])
def test_funds_fail_when_the_wallet_read_fails(monkeypatch, status, body):
    from broker.coindcx.api.client import CoinDCXError

    with pytest.raises(CoinDCXError):
        _funds(monkeypatch, body, [], wallet_status=status).get_margin_data("K")


def test_funds_fail_when_the_spot_balances_cannot_be_read(monkeypatch):
    from broker.coindcx.api.client import CoinDCXError

    funds = _funds(monkeypatch, [], [])

    def refuse(auth):
        raise CoinDCXError("spot read refused")

    monkeypatch.setattr(funds, "_spot_balances", refuse)
    with pytest.raises(CoinDCXError):
        funds.get_margin_data("K")


# -- rate limiter ------------------------------------------------------------


@pytest.fixture
def limiter(monkeypatch, module_sleep):
    """The limiter and the client on a fake clock: sleeping advances time, nothing really waits.

    Faked through each module's own `time` (`module_sleep`), never the shared
    `time` module, or a thread an earlier test left polling sleeps on the fake
    clock and lands in `slept`.
    """
    from broker.coindcx.api import client
    from broker.coindcx.api import rate_limiter as rl

    now = [1000.0]
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    module_sleep(rl, sleep)
    module_sleep(client, sleep)
    monkeypatch.setattr(rl.time, "monotonic", lambda: now[0])
    rl.reset_for_tests()
    rl.now, rl.slept = now, slept
    yield rl
    rl.reset_for_tests()


def test_the_fake_clock_is_the_limiters_alone(limiter):
    """A sleep elsewhere in the process, such as a thread an earlier test left
    polling, really waits on the real clock and is not counted as the limiter's."""
    import threading
    import time

    elsewhere = threading.Thread(target=time.sleep, args=(0.01,))
    elsewhere.start()
    elsewhere.join()
    assert limiter.slept == []
    assert time.monotonic() != limiter.now[0]


def test_public_calls_are_spaced_half_a_second(limiter):
    for _ in range(4):
        limiter.consume("public")
    assert limiter.slept == pytest.approx([0.5, 0.5, 0.5])


def test_public_calls_stop_at_the_per_minute_ceiling(limiter):
    for _ in range(101):
        limiter.consume("public")
    # the 101st call had to wait for the first one's slot to leave the minute
    assert limiter.now[0] - 1000.0 >= 60.0


def test_orders_and_reads_share_the_ten_a_second_host_limit(limiter):
    for clock in ("order", "private", "order", "private"):
        limiter.consume(clock)
    assert limiter.now[0] - 1000.0 >= 0.1 * 3  # never closer than 0.1s on the host


def test_cancel_all_is_held_to_thirty_a_minute(limiter):
    for _ in range(3):
        limiter.consume("cancel_all")
    assert limiter.slept == pytest.approx([2.0, 2.0])


def test_a_429_pauses_the_host_and_escalates(limiter):
    assert limiter.penalize("public") == 5.0
    assert limiter.penalize("public") == 20.0
    assert limiter.penalize("public") == 60.0
    assert limiter.penalize("public") == 60.0
    limiter.reset_strikes("public")
    limiter.now[0] += 70
    assert limiter.penalize("public") == 5.0


def test_calls_during_a_long_cooldown_are_refused_not_slept(limiter):
    from utils.broker_backpressure import BrokerBusyError

    limiter.penalize("public")
    limiter.penalize("public")  # 20 seconds: longer than a request may wait
    with pytest.raises(BrokerBusyError) as refused:
        limiter.consume("public")
    assert "limiting requests" in str(refused.value)
    assert not limiter.slept
    limiter.consume("private")  # the other host is unaffected


def test_a_short_cooldown_is_waited_out(limiter):
    limiter.penalize("private")  # 5 seconds
    limiter.consume("private")
    assert limiter.slept == [pytest.approx(5.0)]


class _Reply:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text


def _client_with(monkeypatch, replies):
    from broker.coindcx.api import client

    calls = []

    class Fake:
        def request(self, *a, **k):
            calls.append(a)
            return replies.pop(0)

    monkeypatch.setattr(client, "get_httpx_client", lambda: Fake())
    return client, calls


def test_one_429_is_retried_after_the_cooldown_and_then_succeeds(limiter, monkeypatch):
    client, calls = _client_with(monkeypatch, [_Reply(429), _Reply(200, "[]")])
    assert client._send("GET", "https://public.coindcx.com/x", "public", dict).status_code == 200
    assert len(calls) == 2


def test_repeated_429s_stop_instead_of_feeding_the_block(limiter, monkeypatch):
    client, calls = _client_with(monkeypatch, [_Reply(429)] * 5)
    reply = client._send("GET", "https://public.coindcx.com/x", "public", dict)
    assert reply.status_code == 429
    assert len(calls) == 2  # the second cooldown (20s) is too long to wait


def test_a_cloudflare_page_is_a_limit_and_reads_as_a_sentence(limiter, monkeypatch):
    from broker.coindcx.api.client import error_message

    page = "<!doctype html><html>Error 1015 You are being rate limited</html>"
    client, calls = _client_with(monkeypatch, [_Reply(403, page)] * 3)
    assert client._send("GET", "https://public.coindcx.com/x", "public", dict).status_code == 403
    assert len(calls) == 2
    message = error_message(None, 403, page)
    assert "limiting requests" in message and "<" not in message


# -- option candles ----------------------------------------------------------

OPTION = NS(
    instrumenttype="CE",
    brsymbol="BTC-18DEC26-44500-C-USDT",
    token="BTC-18DEC26-44500-C-USDT",
    symbol="BTC18DEC2644500CE",
)


# 06:00 UTC on 16 Dec 2026, inside the IST day the tests ask for
T0 = 1797400800000


def _candle(ms, o, h, lo, c):
    return {"time": ms, "open": o, "high": h, "low": lo, "close": c}


def _option_history(monkeypatch, replies, interval="1h"):
    from broker.coindcx.api import data

    calls = []

    def fake(url, params=None, host="api", timeout=20.0):
        calls.append((url, params))
        return replies.pop(0)

    monkeypatch.setattr(data, "public_get", fake)
    monkeypatch.setattr(data, "get_symbol_info", lambda s, e: OPTION)
    reader = data.BrokerData()
    # a fixed past day, so "now" never clamps the range
    return reader.get_history("BTC18DEC2644500CE", "CRYPTO", interval, "2026-12-16", "2026-12-16"), calls


def test_option_history_reads_the_mark_price_candles(monkeypatch):
    body = {
        "status": "success",
        "data": {
            "candles": [
                _candle(T0 + 3600000, 1720.2, 2049.92, 1586.31, 1961.02),
                _candle(T0, 2346.2, 2379.13, 1544.65, 1720.2),
            ]
        },
    }
    df, calls = _option_history(monkeypatch, [(200, body, "")])
    url, params = calls[0]
    assert url == "/api/v1/options/candlesticks/mark-price"
    assert params["symbol"] == "BTC-18DEC26-44500-C-USDT"
    assert params["resolution"] == "60m"
    assert params["from"] % 1000 == 0 and params["to"] > params["from"]  # milliseconds
    assert list(df["timestamp"]) == [T0 // 1000, T0 // 1000 + 3600]  # sorted, in seconds
    assert df.iloc[0]["open"] == 2346.2 and df.iloc[0]["volume"] == 0.0


def test_option_history_builds_other_intervals_from_five_minutes(monkeypatch):
    start = T0
    candles = [_candle(start + i * 300000, 10 + i, 20 + i, 5, 11 + i) for i in range(6)]
    body = {"status": "success", "data": {"candles": candles}}
    df, calls = _option_history(monkeypatch, [(200, body, "")], interval="15m")
    assert calls[0][1]["resolution"] == "5m"
    assert len(df) == 2 and df.iloc[0]["open"] == 10 and df.iloc[0]["close"] == 13


def test_option_history_with_no_candles_is_an_empty_series(monkeypatch):
    body = {"status": "success", "data": {"candles": None}}
    df, _ = _option_history(monkeypatch, [(200, body, "")])
    assert df.empty


def test_option_history_fails_when_the_broker_refuses(monkeypatch):
    from broker.coindcx.api.client import CoinDCXError

    refused = {"status": "error", "error": {"message": "invalid query parameters"}, "data": None}
    with pytest.raises(CoinDCXError, match="Option candles failed"):
        _option_history(monkeypatch, [(400, refused, "")])


def test_option_history_stops_reading_older_windows_once_past_the_listing(monkeypatch):
    from datetime import datetime

    import pytz

    from broker.coindcx.api import data

    calls = []
    live = {"status": "success", "data": {"candles": [_candle(T0, 1, 2, 1, 2)]}}
    nothing = {"status": "success", "data": {"candles": []}}
    replies = [(200, live, ""), (200, nothing, "")]

    def fake(url, params=None, host="api", timeout=20.0):
        calls.append(params)
        return replies.pop(0)

    monkeypatch.setattr(data, "public_get", fake)
    start = datetime.fromtimestamp(T0 // 1000 - 20 * 86400, pytz.UTC)
    end = datetime.fromtimestamp(T0 // 1000 + 3600, pytz.UTC)
    rows = data.BrokerData._fetch_option_candles(OPTION, "5m", start, end)
    assert len(rows) == 1
    assert len(calls) == 2  # newest window, then one empty window; the other ~10 are skipped
    assert calls[0]["to"] > calls[1]["to"]  # newest first


@pytest.mark.parametrize("smart", [False, True])
@pytest.mark.parametrize("qty", [0.01, "0.01", "7"])
@pytest.mark.parametrize("broken_bus", [False, True])
def test_fractional_accepted_order(monkeypatch, smart, qty, broken_bus):
    from unittest.mock import Mock

    import restx_api  # noqa: F401  (initialize routes before importing order services)
    from services import place_order_service, place_smart_order_service

    service = place_smart_order_service if smart else place_order_service
    place = service.place_smart_order_with_auth if smart else service.place_order_with_auth
    accepted = Mock(return_value=(NS(status=200), {}, "accepted-1"))
    module = NS(place_order_api=accepted, place_smartorder_api=accepted)
    monkeypatch.setattr(service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(service, "import_broker_module", lambda name: module)
    publish = Mock(side_effect=RuntimeError("offline") if broken_bus else None)
    monkeypatch.setattr(service.bus, "publish", publish)
    order = _order(apikey="fake", strategy="test", quantity=qty, position_size=qty)
    if qty == "7":
        order.update(exchange="NSE", symbol="SBIN", product="MIS")

    result = place(order, "fake", "coindcx" if qty != "7" else "mock", order)

    assert result == (True, {"status": "success", "orderid": "accepted-1"}, 200)
    accepted.assert_called_once()
    publish.assert_called_once()
    event = publish.call_args.args[0]
    assert event.orderid == "accepted-1"
    assert "apikey" not in event.request_data
    if qty == "7":
        assert type(event.quantity) is int and event.quantity == 7
    else:
        assert event.quantity == 0.01


def test_fractional_fill_changes_reach_poller(monkeypatch):
    from database import auth_db
    from services import orderbook_service
    from websocket_proxy import order_adapter

    def snapshot(remaining):
        row = {
            "_kind": "futures",
            "id": "p1",
            "pair": FUT.brsymbol,
            "side": "buy",
            "status": "partially_filled",
            "total_quantity": "0.03",
            "remaining_quantity": remaining,
        }
        return order_data.transform_order_data(order_data.map_order_data([row]))

    updates = []
    adapter = order_adapter.PollingOrderUpdateAdapter("coindcx", "demo")
    snapshots = [snapshot("0.02"), snapshot("0.01"), snapshot("0.01")]

    def read(**kwargs):
        return True, {"data": {"orders": snapshots.pop(0)}}, 200

    monkeypatch.setattr(auth_db, "get_auth_token", lambda user: "fake")
    monkeypatch.setattr(orderbook_service, "get_orderbook", read)
    monkeypatch.setattr(order_adapter.bus, "publish", updates.append)
    cycles = iter([True, True, True])
    monkeypatch.setattr(adapter, "_is_current", lambda generation: next(cycles, False))
    adapter.poll_interval = 0
    adapter._poll_loop()

    (event,) = updates
    assert (event.quantity, event.filled_quantity, event.pending_quantity) == (0.03, 0.02, 0.01)


@pytest.mark.parametrize(
    ("current", "target", "action"),
    [
        ("0.1", "0.3", "BUY"),
        ("0.3", "0.1", "SELL"),
        ("-0.2", "0", "BUY"),
        ("0.1", "-0.1", "SELL"),
    ],
)
def test_fractional_reconciliation(monkeypatch, broker, current, target, action):
    import restx_api  # noqa: F401  (initialize routes before importing order services)
    from services import place_smart_order_service as service

    fake = broker({"/exchange/v1/derivatives/futures/orders/create": (200, [{"id": "accepted"}])})
    monkeypatch.setattr(order_api, "_leverage_for", lambda data: "")
    monkeypatch.setattr(
        order_api,
        "_get_cached_positions",
        lambda auth: [{"_kind": "futures", "pair": FUT.brsymbol, "active_pos": current}],
    )
    monkeypatch.setattr(service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(service, "import_broker_module", lambda name: order_api)
    events = []
    monkeypatch.setattr(service.bus, "publish", events.append)
    order = _order(apikey="fake", strategy="test", position_size=target, quantity="0")
    result = service.place_smart_order_with_auth(order, "fake", "coindcx", order)

    assert result == (True, {"status": "success", "orderid": "accepted"}, 200)
    (call,) = fake.calls
    sent = call[1]["order"]
    assert (sent["side"], sent["total_quantity"]) == (action.lower(), "0.2")
    (event,) = events
    assert (event.action, event.quantity) == (action, 0.2)
    assert event.request_data["quantity"] == "0"
