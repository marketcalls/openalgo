"""Every broker read an order waits for goes ahead of polling, and nothing else does.

Each entry point runs down to the HTTP client. The fake broker notes, for every
request, whether it was made as an order read, so a guard that is removed from
any of these paths fails here.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from types import SimpleNamespace

import httpx
import pytest
from test_flattrade_order_delay import (  # noqa: F401
    ORDER,
    broker,
    clock,
    run_one,
)

import services.scalping_risk_monitor_service as monitor_module
from blueprints import scalping
from broker.flattrade.api import data as flattrade_data
from broker.flattrade.api import funds, order_api
from broker.flattrade.mapping import order_data as mapping
from services import (
    basket_order_service,
    cancel_all_order_service,
    close_position_service,
    funds_service,
    openposition_service,
    option_symbol_service,
    options_multiorder_service,
    orderbook_service,
    place_options_order_service,
    place_order_service,
    place_smart_order_service,
    positionbook_service,
    quotes_service,
    split_order_service,
)
from services.agent.tools import orders as agent_orders
from services.strategy_module import engine as strategy_engine
from utils.order_priority_limiter import in_order_read

SYMBOL = ORDER["symbol"]
LEG = {"symbol": SYMBOL, "exchange": "NFO", "product": "NRML"}
AUTH = {"api_key": "key", "auth_token": "token", "broker": "flattrade"}
OPTION = {
    "underlying": "NIFTY",
    "exchange": "NSE_INDEX",
    "expiry_date": "30DEC26",
    "strategy": "test",
}


class Account:
    """A Flattrade account that notes which requests an order was waiting for."""

    def __init__(self) -> None:
        self.reads: list[tuple[str, bool]] = []
        self.orders = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        time.sleep(0.01)
        row = {"stat": "Ok", "tsym": SYMBOL, "exch": "NFO", "prd": "M", "token": "1"}
        if endpoint in ("PlaceOrder", "CancelOrder"):
            self.orders += 1
            return httpx.Response(200, json={"stat": "Ok", "norenordno": str(self.orders)})
        self.reads.append((endpoint, in_order_read()))
        if endpoint == "PositionBook":
            return httpx.Response(200, json=[{**row, "netqty": "75"}])
        if endpoint == "OrderBook":
            order = {"norenordno": "9", "status": "OPEN", "trantype": "B", "qty": "75"}
            return httpx.Response(200, json=[{**row, **order}])
        if endpoint == "Limits":
            return httpx.Response(200, json={"stat": "Ok", "cash": "1000"})
        return httpx.Response(200, json={"stat": "Ok", "lp": "100", "ti": "0.05"})


@pytest.fixture
def account(monkeypatch: pytest.MonkeyPatch, broker: object) -> Account:  # noqa: F811
    account = Account()
    client = httpx.Client(transport=httpx.MockTransport(account))
    for module in (flattrade_data, order_api, funds):
        monkeypatch.setattr(module, "get_httpx_client", lambda: client)
    monkeypatch.setattr(funds, "DATA_LIMITER", order_api.DATA_LIMITER)
    monkeypatch.setattr(order_api, "get_symbol", lambda *_a: SYMBOL)
    for name in ("get_symbol", "get_oa_symbol"):
        monkeypatch.setattr(mapping, name, lambda *_a: SYMBOL)
    for service in (
        basket_order_service,
        cancel_all_order_service,
        close_position_service,
        funds_service,
        openposition_service,
        options_multiorder_service,
        orderbook_service,
        place_options_order_service,
        place_order_service,
        place_smart_order_service,
        positionbook_service,
        quotes_service,
        split_order_service,
    ):
        for name, value in (
            ("get_analyze_mode", lambda: False),
            ("bus", SimpleNamespace(publish=lambda _event: None)),
            ("get_auth_token_broker", lambda *_a, **_k: ("token", "flattrade")),
        ):
            if hasattr(service, name):
                monkeypatch.setattr(service, name, value)
    monkeypatch.setattr(
        quotes_service, "get_auth_token_broker", lambda *_a, **_k: ("token", None, "flattrade")
    )
    monkeypatch.setattr(quotes_service, "validate_symbol_exchange", lambda *_a: (True, None))
    monkeypatch.setattr("database.settings_db.get_analyze_mode", lambda: False)
    monkeypatch.setattr("services.order_router_service.hold_for_approval", lambda *_a, **_k: None)
    option = {"symbol": SYMBOL, "exchange": "NFO", "lotsize": 75, "tick_size": 0.05}
    monkeypatch.setattr(
        option_symbol_service, "get_available_strikes", lambda *_a: [50.0, 100.0, 150.0]
    )
    monkeypatch.setattr(option_symbol_service, "find_option_in_database", lambda *_a: option)
    monkeypatch.setattr("database.qty_freeze_db.get_freeze_qty_for_option", lambda *_a: 1800)
    return account


def place_options() -> tuple:
    order = {**OPTION, "offset": "ATM", "option_type": "CE", "action": "BUY", "quantity": 75}
    return place_options_order_service.place_options_order(
        {**order, "pricetype": "MARKET", "product": "NRML"}, **AUTH
    )


def place_option_legs() -> tuple:
    leg = {"offset": "ATM", "option_type": "CE", "quantity": 75, "product": "NRML"}
    legs = [{**leg, "pricetype": "MARKET", "action": side} for side in ("BUY", "SELL")]
    return options_multiorder_service.place_options_multiorder({**OPTION, "legs": legs}, **AUTH)


def place_single(**changes: str) -> tuple:
    order = {**ORDER, "strategy": "test", **changes}
    return place_order_service.place_order(
        order, AUTH["api_key"], AUTH["auth_token"], AUTH["broker"]
    )


def place_split() -> tuple:
    return split_order_service.split_order(
        {**ORDER, "strategy": "test", "quantity": "150", "splitsize": "75"}, **AUTH
    )


def place_smart() -> tuple:
    return place_smart_order_service.place_smart_order(
        {**ORDER, "strategy": "test", "quantity": "0", "position_size": "0"}, **AUTH
    )


def place_basket() -> tuple:
    return basket_order_service.place_basket_order(
        {"strategy": "test", "orders": [dict(ORDER), dict(ORDER)]}, **AUTH
    )


def close_everything() -> tuple:
    return close_position_service.close_position({"strategy": "test"}, **AUTH)


def cancel_everything() -> tuple:
    return cancel_all_order_service.cancel_all_orders({"strategy": "test"}, **AUTH)


def read_a_stop_position() -> int | None:
    return monitor_module.ScalpingRiskMonitor()._live_net_qty(
        SYMBOL, "NFO", "NRML", "key", "token", "flattrade"
    )


def read_a_stop_order_book() -> list | None:
    return monitor_module.ScalpingRiskMonitor()._order_book(("key", "token", "flattrade"))


def assistant(monkeypatch: pytest.MonkeyPatch) -> agent_orders.OrdersToolkit:
    toolkit = object.__new__(agent_orders.OrdersToolkit)
    toolkit.api_key, toolkit.strategy = "key", "test"
    return toolkit


SENT = [
    pytest.param(place_single, ["GetQuotes"], id="place"),
    pytest.param(
        lambda: place_single(pricetype="SL-M", trigger_price="90"), ["GetQuotes"], id="stop market"
    ),
    pytest.param(place_smart, ["PositionBook", "GetQuotes"], id="smart"),
    pytest.param(place_split, ["GetQuotes"] * 2, id="split"),
    pytest.param(place_options, ["GetQuotes"] * 2, id="options"),
    pytest.param(place_option_legs, ["GetQuotes"] * 3, id="options multi"),
    pytest.param(close_everything, ["PositionBook", "GetQuotes"], id="close all"),
    pytest.param(cancel_everything, ["OrderBook"], id="cancel all"),
    pytest.param(read_a_stop_position, ["PositionBook"], id="scalping stop, position"),
    pytest.param(read_a_stop_order_book, ["OrderBook"], id="scalping stop, order book"),
]


@pytest.mark.parametrize(("send", "endpoints"), SENT)
def test_what_an_order_waits_for_goes_ahead_of_polling(
    clock,  # noqa: F811
    account,
    send: Callable,
    endpoints: list[str],
) -> None:
    run_one(clock, send)
    assert account.reads == [(endpoint, True) for endpoint in endpoints]


def test_option_legs_that_each_read_their_own_reference_go_ahead_of_polling(
    clock,  # noqa: F811
    account,
    monkeypatch,
) -> None:
    """Commodity legs are priced from the future of their own expiry."""
    monkeypatch.setattr(options_multiorder_service, "legs_share_one_reference", lambda *_a: False)
    run_one(clock, place_option_legs)
    assert account.orders == 2
    assert account.reads == [("GetQuotes", True)] * 4


def test_a_basket_marks_its_reads_on_every_pool_thread(account) -> None:
    success, answer, _code = place_basket()
    assert success and account.orders == 2, answer
    assert account.reads == [("GetQuotes", True)] * 2


def test_scalping_close_all_reads_the_positions_ahead_of_polling(
    clock,  # noqa: F811
    account,
    monkeypatch,
) -> None:
    import inspect

    from flask import Flask

    from database import scalping_db

    monkeypatch.setattr(
        scalping, "_resolve_session_auth", lambda: ("token", "flattrade", "key", None, None)
    )
    monkeypatch.setattr(scalping, "_current_mode", lambda: "live")
    monkeypatch.setattr(scalping, "_is_derivative", lambda _exchange: False)
    monkeypatch.setattr(scalping_db, "get_tracked_symbols", lambda mode=None: [LEG])

    def click() -> None:
        with Flask(__name__).test_request_context():
            inspect.unwrap(scalping.close_all)()

    run_one(clock, click)
    assert account.reads == [("PositionBook", True), ("GetQuotes", True)]


def test_the_assistant_reads_for_an_order_ahead_of_polling(
    clock,  # noqa: F811
    account,
    monkeypatch,
) -> None:
    toolkit = assistant(monkeypatch)
    monkeypatch.setattr(
        openposition_service, "log_executor", SimpleNamespace(submit=lambda *_a: None)
    )

    def guard() -> None:
        assert agent_orders.last_traded_price(SYMBOL, "NFO", "key") == 100
        assert agent_orders.available_funds("key") == 1000
        assert toolkit._open_position_quantity(SYMBOL, "NFO", "NRML") == 75

    run_one(clock, guard)
    assert {endpoint for endpoint, _ in account.reads} == {"GetQuotes", "Limits", "PositionBook"}
    assert all(for_order for _endpoint, for_order in account.reads)


def test_a_hosted_strategy_prices_its_legs_ahead_of_polling(account, monkeypatch) -> None:
    seen = []

    def resolve(*_args: object, **_kwargs: object) -> SimpleNamespace:
        seen.append(in_order_read())
        return SimpleNamespace(ok=False, error="", code="")

    monkeypatch.setattr(strategy_engine, "resolve_leg", resolve)
    strategy_engine._resolve_all_legs(
        {"legs": [{"position": "B"}], "underlying": "NIFTY", "underlying_exchange": "NSE_INDEX"},
        "key",
    )
    assert seen == [True]


def look_up_an_option() -> tuple:
    return option_symbol_service.get_option_symbol(
        underlying="NIFTY",
        exchange="NSE_INDEX",
        expiry_date="30DEC26",
        strike_int=None,
        offset="ATM",
        option_type="CE",
        api_key="key",
    )


@pytest.mark.parametrize(
    ("look_up", "endpoint"),
    [
        (look_up_an_option, "GetQuotes"),
        (lambda: quotes_service.get_quotes(SYMBOL, "NFO", api_key="key"), "GetQuotes"),
        (lambda: positionbook_service.get_positionbook(api_key="key"), "PositionBook"),
        (lambda: orderbook_service.get_orderbook(api_key="key"), "OrderBook"),
        (lambda: funds_service.get_funds(api_key="key"), "Limits"),
    ],
    ids=["option symbol", "quote", "positions", "orders", "funds"],
)
def test_a_look_up_stays_polling(clock, account, look_up, endpoint) -> None:  # noqa: F811
    run_one(clock, look_up)
    assert account.reads[0] == (endpoint, False)
    assert not any(for_order for _endpoint, for_order in account.reads)
