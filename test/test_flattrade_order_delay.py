"""Flattrade orders do not wait behind polling, and go out exactly as before.

A market order reads a quote to price its protection, and closing a position
reads the position book first. Flattrade bills both to the allowance that
quotes, option chains and books use, so an exit could wait most of a minute
behind an option chain page (issue #2871).

Everything from the order call down to the HTTP client is the shipped code.
The clock and the broker are fakes; the broker answers in 40 ms.
"""

from __future__ import annotations

import contextlib
import json
import random
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from broker_queue_clock import BrokerQueueClock, most_in_any

import restx_api  # noqa: F401  loads the services in the order the app does

# isort: split

from broker.flattrade.api import data as flattrade_data
from broker.flattrade.api import order_api, rate_limit
from broker.flattrade.mapping import transform_data
from services import pending_order_execution_service as action_center
from services import place_order_service
from utils import httpx_client, runtime
from utils.broker_backpressure import BrokerBusyError

ANSWER_SECONDS = 0.04
QUOTE = {"stat": "Ok", "lp": "100", "bp1": "99.9", "sp1": "100.1", "ti": "0.05"}
OVER_LIMIT = {
    "stat": "Not_Ok",
    "emsg": "Invalid Input : Order Recieved 121 in a current minute exceeds Limit 120 for user",
}
ORDER = {
    "symbol": "NIFTY30DEC2626000CE",
    "exchange": "NFO",
    "product": "NRML",
    "pricetype": "MARKET",
    "action": "BUY",
    "quantity": "75",
    "price": "0",
    "trigger_price": "0",
    "disclosed_quantity": "0",
}


class FakeFlattrade:
    """Answers the endpoints an order touches and records every request."""

    def __init__(self, clock: BrokerQueueClock) -> None:
        self.clock = clock
        self.requests: list[tuple[str, float]] = []
        self.orders: list[dict] = []
        self.quote: dict | Exception = dict(QUOTE)
        self.quote_rejections = 0
        self.order_answer = {"stat": "Ok", "norenordno": "1"}
        self.order_status = 200
        row = {"stat": "Ok", "tsym": ORDER["symbol"], "exch": "NFO", "prd": "M", "netqty": "75"}
        self.positions = [row]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        self.requests.append((endpoint, self.clock.now))
        time.sleep(ANSWER_SECONDS)
        if endpoint == "GetQuotes":
            if self.quote_rejections:
                self.quote_rejections -= 1
                return httpx.Response(200, json=OVER_LIMIT)
            if isinstance(self.quote, Exception):
                raise self.quote
            return httpx.Response(200, json=self.quote)
        if endpoint == "PositionBook":
            return httpx.Response(200, json=self.positions)
        assert endpoint == "PlaceOrder"
        self.orders.append(json.loads(parse_qs(request.content.decode())["jData"][0]))
        return httpx.Response(self.order_status, json=self.order_answer)

    def data_request_times(self) -> list[float]:
        return [when for endpoint, when in self.requests if endpoint != "PlaceOrder"]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> BrokerQueueClock:
    return BrokerQueueClock(monkeypatch)


@pytest.fixture
def broker(monkeypatch: pytest.MonkeyPatch, clock: BrokerQueueClock) -> Iterator[FakeFlattrade]:
    fake = FakeFlattrade(clock)
    client = httpx_client._BrokerClient(transport=httpx.MockTransport(fake))
    limiter = type(rate_limit.DATA_LIMITER)("data", 9, 110)
    orders = rate_limit.SlidingWindowLimiter("order", 9, 38, kind="order")
    monkeypatch.setenv("BROKER_API_KEY", "client:::key")
    for module in (flattrade_data, order_api):
        monkeypatch.setattr(module, "DATA_LIMITER", limiter)
        monkeypatch.setattr(module, "get_httpx_client", lambda: client)
        monkeypatch.setattr(module, "get_token", lambda symbol, exchange: "1")
        monkeypatch.setattr(module, "get_br_symbol", lambda symbol, exchange: symbol)
    monkeypatch.setattr(flattrade_data, "_apply_rate_limit", limiter.acquire)
    monkeypatch.setattr(order_api, "ORDER_LIMITER", orders)
    monkeypatch.setattr(order_api, "_position_cache", order_api.PositionBookCache())
    monkeypatch.setattr(order_api, "_symbol_locks", order_api.SymbolLocks(name="test"))
    monkeypatch.setattr(transform_data, "get_br_symbol", lambda symbol, exchange: symbol)
    monkeypatch.setattr(
        transform_data, "get_symbol_info", lambda symbol, exchange: SimpleNamespace(tick_size=0.1)
    )
    monkeypatch.setattr(runtime, "gthread_active", lambda: False)
    yield fake
    client.close()


def place(**changes: str) -> tuple:
    return order_api.place_order_api({**ORDER, **changes}, "token")


def close(**changes: str) -> tuple:
    return order_api.place_smartorder_api(
        {**ORDER, "quantity": "0", "position_size": "0", **changes}, "token"
    )


def poll_quote() -> None:
    flattrade_data.BrokerData("token").get_quotes(ORDER["symbol"], ORDER["exchange"])


def run_one(clock: BrokerQueueClock, send, seconds: float = 120) -> SimpleNamespace:
    """Send one order as a caller of its own and return its result and time."""
    outcome = SimpleNamespace(result=None, seconds=None)

    def caller() -> None:
        asked = clock.now
        outcome.result = send()
        outcome.seconds = clock.now - asked

    clock.at(0, caller)
    clock.run(seconds)
    assert outcome.seconds is not None, "the order never finished"
    return outcome


def poll_in_bursts(clock: BrokerQueueClock, a_minute: int, minutes: int) -> None:
    """What the pages do: everything they show, every 30 seconds."""

    def poll() -> None:
        with contextlib.suppress(BrokerBusyError):
            poll_quote()

    for start in range(0, minutes * 60, 30):
        for _ in range(a_minute // 2):
            clock.at(start, poll)


@pytest.mark.parametrize("gthread", [False, True], ids=["eventlet", "gthread"])
@pytest.mark.parametrize("a_minute", [0, 60, 110, 150])
@pytest.mark.parametrize(("send", "limit"), [(place, 0.09), (close, 0.13)], ids=["place", "close"])
def test_polling_adds_no_wait_to_an_order(
    clock, broker, monkeypatch, gthread, a_minute, send, limit
) -> None:
    monkeypatch.setattr(runtime, "gthread_active", lambda: gthread)
    chance = random.Random(a_minute)
    poll_in_bursts(clock, a_minute, 10)
    slowest = 0.0
    clock.run(90)
    for _ in range(12):
        slowest = max(slowest, run_one(clock, send, chance.uniform(10, 40)).seconds)

    assert slowest <= limit
    assert [order["prctyp"] for order in broker.orders] == ["LMT"] * 12
    assert most_in_any(broker.data_request_times(), 1.0) <= 9
    assert most_in_any(broker.data_request_times(), 60.0) <= 110


@pytest.mark.parametrize(
    ("changes", "price", "kind"),
    [
        ({"action": "BUY"}, "102.0", "LMT"),
        ({"action": "SELL"}, "98.0", "LMT"),
        ({"pricetype": "LIMIT", "price": "101.5"}, "101.5", "LMT"),
        ({"pricetype": "SL-M", "action": "SELL", "trigger_price": "90"}, "87.3", "SL-LMT"),
        ({"pricetype": "SL", "price": "89", "trigger_price": "90"}, "89", "SL-LMT"),
    ],
    ids=["market buy", "market sell", "limit", "stop market", "stop limit"],
)
def test_the_order_sent_for_a_price_is_unchanged(clock, broker, changes, price, kind) -> None:
    run_one(clock, lambda: place(**changes))

    order = {**ORDER, **changes}
    assert broker.orders == [
        {
            "uid": "client",
            "actid": "client",
            "exch": "NFO",
            "tsym": ORDER["symbol"],
            "qty": "75",
            "prc": price,
            "trgprc": order["trigger_price"],
            "dscqty": "0",
            "prd": "M",
            "trantype": "B" if order["action"] == "BUY" else "S",
            "prctyp": kind,
            "mkt_protection": "0",
            "ret": "DAY",
            "ordersource": "API",
        }
    ]


def test_a_price_the_caller_sends_never_prices_a_market_order(clock, broker) -> None:
    run_one(clock, lambda: place(price="55", ltp="55", prefetched_quote="55"))
    assert [(o["prctyp"], o["prc"]) for o in broker.orders] == [("LMT", "102.0")]


@pytest.mark.parametrize(
    "quote",
    [
        httpx.ReadTimeout("no answer"),
        {"stat": "Not_Ok", "emsg": "Session Expired"},
        {**QUOTE, "lp": "0"},
    ],
    ids=["quote failed", "quote refused", "zero price"],
)
def test_without_a_usable_quote_a_market_order_still_goes_out_unprotected(
    clock, broker, quote
) -> None:
    """Known open risk, kept as it was: Flattrade blocks MKT for API orders."""
    broker.quote = quote
    run_one(clock, place)
    assert [(o["prctyp"], o["prc"]) for o in broker.orders] == [("MKT", "0")]


def test_without_a_token_a_market_order_still_goes_out_unprotected(broker) -> None:
    """Known open risk, kept as it was: Flattrade blocks MKT for API orders."""
    sent = transform_data.transform_data({**ORDER, "apikey": "client"}, "1", None)
    assert (sent["prctyp"], sent["prc"]) == ("MKT", "0")


@pytest.mark.parametrize("send", [place, close], ids=["place", "close"])
def test_an_order_whose_reads_get_no_turn_is_refused_and_nothing_is_sent(
    clock, broker, monkeypatch, send
) -> None:
    monkeypatch.setattr(runtime, "gthread_active", lambda: True)
    full = [clock.now] * 110
    monkeypatch.setattr(order_api.DATA_LIMITER, "_sent", _all_order_reads(full))

    outcome = run_one(clock, send)

    response, answer, order_id = outcome.result
    assert broker.orders == []
    assert (response.status, answer["status"], order_id) == (429, "error", None)
    assert outcome.seconds == 0


def _all_order_reads(times: list[float]):
    from utils.order_priority_limiter import _Sent

    return _Sent(every=list(times), orders=list(times))


@pytest.mark.parametrize(("rejections", "seconds"), [(1, 1.12), (2, 2.16)])
def test_an_order_does_not_sit_out_the_polling_backoff(clock, broker, rejections, seconds) -> None:
    broker.quote_rejections = rejections
    outcome = run_one(clock, place)
    assert outcome.seconds == pytest.approx(seconds, abs=0.01)
    assert [o["prctyp"] for o in broker.orders] == ["LMT"]


def test_an_order_flattrade_keeps_refusing_to_price_is_not_sent(clock, broker) -> None:
    broker.quote_rejections = 50
    outcome = run_one(clock, place)
    response, answer, order_id = outcome.result
    assert broker.orders == []
    assert (response.status, order_id) == (429, None)
    assert answer["message"].startswith("No order was sent.")
    assert outcome.seconds < 3


def test_a_stop_market_order_still_goes_out_when_its_quote_gets_no_turn(clock, broker) -> None:
    """Its limit comes from the trigger; the quote gives only the tick size."""
    broker.quote_rejections = 50
    run_one(clock, lambda: place(pricetype="SL-M", action="SELL", trigger_price="90"))
    assert [(o["prctyp"], o["prc"]) for o in broker.orders] == [("SL-LMT", "87.3")]


def approve(monkeypatch: pytest.MonkeyPatch, order: dict) -> Callable[[], list]:
    """Send ``order`` as the Action Center does. Returns what became of it."""
    outcome: list[str] = []

    def offer_back(*_args: object) -> bool:
        outcome.append("offered back")
        return True

    pending = SimpleNamespace(
        status="approved", api_type="placeorder", user_id="user", order_data=json.dumps(order)
    )
    for name, value in (
        ("get_pending_order_by_id", lambda _id: pending),
        ("claim_pending_order_for_execution", lambda _id: True),
        ("return_approved_order_to_pending", offer_back),
        ("update_broker_status", lambda _id, _order, status: outcome.append(status)),
        ("get_api_key_for_tradingview", lambda _user: "key"),
        ("get_auth_token", lambda _user: "token"),
    ):
        monkeypatch.setattr(action_center, name, value)
    account = SimpleNamespace(first=lambda: SimpleNamespace(broker="flattrade"))
    monkeypatch.setattr(
        "database.auth_db.Auth",
        SimpleNamespace(query=SimpleNamespace(filter_by=lambda **_k: account)),
    )
    monkeypatch.setattr(place_order_service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(place_order_service, "bus", SimpleNamespace(publish=lambda _event: None))

    def send() -> list:
        action_center.execute_approved_order(1)
        return outcome

    return send


def test_an_approved_order_that_was_posted_is_not_offered_back(clock, broker, monkeypatch) -> None:
    """The stop market order loses its tick quote, goes out, and is throttled."""
    broker.quote_rejections = 50
    broker.order_answer, broker.order_status = OVER_LIMIT, 429
    order = {**ORDER, "pricetype": "SL-M", "action": "SELL", "trigger_price": "90"}
    send = approve(monkeypatch, {**order, "strategy": "test"})
    assert run_one(clock, send).result == ["rejected"]
    assert len(broker.orders) == 1


def test_an_approved_order_that_was_never_posted_is_offered_back(
    clock, broker, monkeypatch
) -> None:
    broker.quote_rejections = 50
    send = approve(monkeypatch, {**ORDER, "strategy": "test"})
    assert run_one(clock, send).result == ["offered back"]
    assert broker.orders == []


def hold(broker: FakeFlattrade, monkeypatch: pytest.MonkeyPatch, count: int, **row: str) -> None:
    """Open ``count`` positions that show a last price of 50 unless told otherwise."""
    monkeypatch.setattr(order_api, "get_symbol", lambda token, _exchange: f"NIFTY30DEC26{token}CE")
    broker.positions = [
        {
            "stat": "Ok",
            "exch": "NFO",
            "prd": "M",
            "netqty": "75",
            "lp": "50",
            "token": str(i),
            **row,
        }
        for i in range(count)
    ]


def fill_the_polling_share(clock: BrokerQueueClock) -> None:
    for i in range(94):
        clock.at(i * 0.15, order_api.DATA_LIMITER.acquire)
    clock.run(16)


@pytest.mark.parametrize("gthread", [False, True], ids=["eventlet", "gthread"])
def test_a_square_off_sends_every_exit_and_prices_each(clock, broker, monkeypatch, gthread) -> None:
    """Twenty exits need more quotes than polling left room for."""
    monkeypatch.setattr(runtime, "gthread_active", lambda: gthread)
    hold(broker, monkeypatch, 20)
    fill_the_polling_share(clock)
    outcome = run_one(clock, lambda: order_api.close_all_positions("key", "token"))

    assert outcome.result[1] == 200
    assert len({order["tsym"] for order in broker.orders}) == 20
    assert {order["prctyp"] for order in broker.orders} == {"LMT"}
    prices = {order["prc"] for order in broker.orders}
    assert prices == ({"98.0", "48.5"} if gthread else {"98.0"})
    assert most_in_any(broker.data_request_times(), 60.0) <= 110


def test_a_square_off_that_cannot_read_a_price_says_so(clock, broker, monkeypatch) -> None:
    monkeypatch.setattr(runtime, "gthread_active", lambda: True)
    hold(broker, monkeypatch, 20, lp="0")
    fill_the_polling_share(clock)
    answer, status = run_one(clock, lambda: order_api.close_all_positions("key", "token")).result
    assert status == 429
    assert answer["message"].startswith(
        f"{20 - len(broker.orders)} of 20 open positions were not squared off, because "
        "Flattrade's request limit is used up"
    )
    assert "orders per minute" not in answer["message"]


def test_a_square_off_over_the_order_limit_names_that_limit(clock, broker, monkeypatch) -> None:
    monkeypatch.setattr(runtime, "gthread_active", lambda: True)
    monkeypatch.setattr(order_api.ORDER_LIMITER, "max_per_minute", 5)
    hold(broker, monkeypatch, 8)
    answer, status = run_one(clock, lambda: order_api.close_all_positions("key", "token")).result
    assert (status, len(broker.orders)) == (429, 5)
    assert "3 of 8 open positions were not squared off" in answer["message"]
    assert "orders per minute" in answer["message"]
    assert "request limit is used up" not in answer["message"]


def test_a_price_from_the_position_book_is_not_used_once_it_is_old(clock) -> None:
    price = transform_data.PositionPrice.of({"lp": "50"}, clock.now)
    clock.run(10)
    assert price.usable()
    clock.run(1)
    assert not price.usable()
    assert not transform_data.PositionPrice.of({"lp": "NA"}, clock.now).usable()


def test_polling_keeps_its_own_backoff(clock, broker) -> None:
    broker.quote_rejections = 1
    assert run_one(clock, poll_quote).seconds == pytest.approx(2.08, abs=0.01)


def test_an_order_refused_for_its_rate_is_never_posted_again(clock, broker) -> None:
    broker.order_answer = OVER_LIMIT
    assert run_one(clock, place).result[2] is None
    assert len(broker.orders) == 1
