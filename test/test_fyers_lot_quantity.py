"""Fyers counts MCX and CDS quantities in lots, OpenAlgo counts units on every exchange."""

import json
from types import SimpleNamespace

import pytest

from broker.fyers.api import margin_api, order_api
from broker.fyers.mapping import gtt_data, margin_data, order_data, transform_data
from broker.fyers.streaming import fyers_order_adapter

CRUDE = "CRUDEOILM19JAN27FUT"
LOT_SIZES = {CRUDE: 10, "CRUDEOIL19JAN27FUT": 100, "USDINR27JAN27FUT": 1000, "NIFTY25JAN27FUT": 65}

# One lot, as OpenAlgo and as Fyers count it.
ONE_LOT = pytest.mark.parametrize(
    ("symbol", "exchange", "units", "fyers"),
    [
        (CRUDE, "MCX", 10, 1),
        ("CRUDEOIL19JAN27FUT", "MCX", 100, 1),
        ("USDINR27JAN27FUT", "CDS", 1000, 1),
        ("NIFTY25JAN27FUT", "NFO", 65, 65),
    ],
)


@pytest.fixture(autouse=True)
def contracts(monkeypatch):
    monkeypatch.setattr(
        transform_data,
        "get_symbol_info",
        lambda symbol, exchange: (
            SimpleNamespace(lotsize=LOT_SIZES[symbol]) if symbol in LOT_SIZES else None
        ),
    )
    for module in (transform_data, margin_data, gtt_data, order_api):
        monkeypatch.setattr(module, "get_br_symbol", lambda symbol, exchange: symbol)
    monkeypatch.setattr(gtt_data, "get_oa_symbol", lambda brsymbol, exchange: brsymbol)
    monkeypatch.setattr(fyers_order_adapter, "to_openalgo_symbol", lambda symbol, exchange: symbol)


def _order(symbol, exchange, quantity):
    order = {"symbol": symbol, "exchange": exchange, "quantity": str(quantity), "price": "1"}
    return {**order, "action": "BUY", "pricetype": "LIMIT", "product": "NRML", "orderid": "1"}


@ONE_LOT
def test_orders_go_out_in_fyers_quantity(symbol, exchange, units, fyers):
    order = _order(symbol, exchange, units)
    gtt = {**order, "trigger_type": "SINGLE", "triggerprice_sl": 1}

    placed = transform_data.transform_data({**order, "disclosed_quantity": units})
    assert (placed["qty"], placed["disclosedQty"]) == (fyers, fyers)
    assert transform_data.transform_modify_order_data(order)["qty"] == fyers
    assert margin_data.transform_margin_positions([order])[0]["qty"] == fyers
    assert gtt_data.build_order_info(gtt)["leg1"]["qty"] == fyers


@ONE_LOT
def test_books_come_back_in_units(symbol, exchange, units, fyers, monkeypatch):
    row = {"symbol": symbol, "exchange": exchange, "productType": "MARGIN", "side": 1}
    position = {**row, "netQty": -fyers}
    monkeypatch.setattr(
        order_api, "_get_cached_positions", lambda auth: {"s": "ok", "netPositions": [position]}
    )

    assert order_data.transform_order_data([{**row, "qty": fyers}])[0]["quantity"] == units
    assert (
        order_data.transform_tradebook_data([{**row, "tradedQty": fyers}])[0]["quantity"] == units
    )
    assert order_data.transform_positions_data([position])[0]["quantity"] == -units
    assert order_api.get_open_position(symbol, exchange, "MARGIN", "token") == -units


def test_live_updates_and_gtts_come_back_in_units():
    row = {"id": "1", "symbol": CRUDE, "exchange": 11, "segment": 20, "tran_side": 1, "qty": 3}
    order = {**row, "org_ord_status": 6, "ord_type": 1, "qty_filled": 1}
    adapter = fyers_order_adapter.FyersOrderUpdateAdapter("user", "app", "token")

    update = adapter.normalize(json.dumps({"s": "ok", "orders": order}))
    assert update
    got = [update[key] for key in ("quantity", "filled_quantity", "pending_quantity")]
    assert got == [30, 10, 20]

    status = next(iter(gtt_data.ACTIVE_GTT_STATUSES))
    gtt = {**row, "ord_status": status, "gtt_oco_ind": 2, "qty2": 4}
    (book,) = gtt_data.map_gtt_book({"orderBook": [gtt]})
    assert [leg["quantity"] for leg in book["legs"]] == [30, 40]


@pytest.mark.parametrize(("symbol", "quantity"), [(CRUDE, 15), ("CRUDEOILM", 10)])
def test_a_part_lot_or_unknown_contract_is_never_sent(symbol, quantity, monkeypatch):
    def send(*args, **kwargs):
        raise AssertionError("sent to Fyers")

    client = SimpleNamespace(post=send, patch=send)
    monkeypatch.setattr(order_api, "get_httpx_client", lambda: client)
    order = _order(symbol, "MCX", quantity)

    _, body, orderid = order_api.place_order_api(order, "token")
    assert orderid is None
    assert "whole number of lots" in body["message"]
    assert "whole number of lots" in order_api.modify_order(order, "token")[0]["message"]


def test_a_part_lot_refuses_the_whole_margin_check(monkeypatch):
    def send(*args, **kwargs):
        raise AssertionError("priced without the part lot")

    monkeypatch.setattr(margin_api, "get_httpx_client", lambda: SimpleNamespace(post=send))
    legs = [_order(CRUDE, "MCX", 10), _order(CRUDE, "MCX", 15)]

    response, body = margin_api.calculate_margin_api(legs, "token")
    assert response.status_code == 400
    assert "whole number of lots" in body["message"]
