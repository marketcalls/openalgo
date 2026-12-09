"""Which order service results say the order may have been placed.

``order_may_have_been_placed`` is how a caller tells a lost broker reply from a
refusal. Every service that watches for unanswered writes is driven here with a
write whose reply is lost, and the predicate must find the message where that
service puts it: at the top for one order, on the leg for a basket, a split and
an options order, and on the split inside an options leg, while those still
answer success overall. A refusal, an order that never left, an answered order
and a 502 for any other reason must not count.

Only the network under the shared transport, the broker module lookup, the
analyzer toggle, the event bus, the pacing delay between split orders, the
underlying quote and the option symbol lookup are replaced: the services, the
transport and the watch are real, and nothing reaches a broker.
"""

from types import SimpleNamespace

import httpx
import pytest

# Imported first: place_order_service imports restx_api, whose __init__ imports
# options_multiorder_service, which imports place_order_service back.
import restx_api  # noqa: F401, I001
from services import (
    basket_order_service,
    options_multiorder_service,
    place_options_order_service,
    place_order_service,
    place_smart_order_service,
    split_order_service,
)
from utils.event_bus import bus
from utils.httpx_client import (
    UNANSWERED_ORDER_MESSAGE,
    _BrokerTransport,
    order_may_have_been_placed,
)

#: A symbol whose order reaches the broker and whose reply is lost.
LOST = "LOSTREPLY"
#: A symbol whose order is refused before it leaves this computer.
NEVER_SENT = "NEVERSENT"
#: A symbol the broker refuses with an answer.
REFUSED = "REFUSED"

ORDER = {
    "apikey": "k",
    "strategy": "s",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": "1",
    "pricetype": "MARKET",
    "product": "MIS",
}


class Network(httpx.HTTPTransport):
    """The connection under the broker transport: answers by the symbol sent."""

    def __init__(self):
        super().__init__()
        self.sent = []

    def handle_request(self, request):
        body = request.content.decode()
        if NEVER_SENT in body:
            raise httpx.ConnectError("refused", request=request)
        self.sent.append(body)
        if LOST in body:
            raise httpx.ReadError("[WinError 10035]", request=request)
        if REFUSED in body:
            return httpx.Response(400, json={"status": "error", "message": "Invalid symbol"})
        return httpx.Response(200, json={"status": "success", "orderid": str(len(self.sent))})


class BrokerOverNetwork(_BrokerTransport, Network):
    """The real broker transport, whose ``super().handle_request`` reaches Network, not a socket.

    Only requests sent on this transport reach Network. Every other HTTP client
    in the test process keeps the real connection, such as the telemetry POST
    agno 3.0.5 sends from its own thread some time after another test's run.
    """


def broker(client, *, catches):
    """A broker plugin; Fyers-like ones catch the transport error, Zerodha-like ones raise."""

    def place_order_api(data, auth):
        try:
            response = client.post("https://broker.example/orders", data={"s": data["symbol"]})
        except httpx.HTTPError as error:
            if not catches:
                raise
            return SimpleNamespace(status=500), {"status": "error", "message": str(error)}, None
        response.status = response.status_code
        body = response.json()
        return response, body, body.get("orderid")

    return SimpleNamespace(place_order_api=place_order_api, place_smartorder_api=place_order_api)


@pytest.fixture(params=["raises", "catches"])
def live(request, monkeypatch):
    """Every order service in live mode on one fake broker."""
    network = BrokerOverNetwork()
    client = httpx.Client(transport=network)
    request.addfinalizer(client.close)
    plugin = broker(client, catches=request.param == "catches")
    monkeypatch.setattr(bus, "publish", lambda event: None)
    for module in (
        place_order_service,
        place_smart_order_service,
        basket_order_service,
        split_order_service,
        place_options_order_service,
        options_multiorder_service,
    ):
        monkeypatch.setattr(module, "get_analyze_mode", lambda: False)
        if hasattr(module, "import_broker_module"):
            monkeypatch.setattr(module, "import_broker_module", lambda name: plugin)
        if hasattr(module, "get_order_rate_limit"):
            monkeypatch.setattr(module, "get_order_rate_limit", lambda: 0)
    return network


def place(symbol):
    order = {**ORDER, "symbol": symbol}
    return place_order_service.place_order_with_auth(dict(order), "token", "fake", order)


def smart_order(symbol):
    order = {**ORDER, "symbol": symbol, "position_size": "0"}
    return place_smart_order_service.place_smart_order_with_auth(
        dict(order), "token", "fake", order
    )


def basket(*symbols):
    data = {
        "apikey": "k",
        "strategy": "s",
        "orders": [{**ORDER, "symbol": symbol} for symbol in symbols],
    }
    return basket_order_service.process_basket_order_with_auth(data, "token", "fake", data)


def split(symbol, quantity, size):
    data = {**ORDER, "symbol": symbol, "quantity": str(quantity), "splitsize": str(size)}
    return split_order_service.split_order_with_auth(dict(data), "token", "fake", data)


def option_symbol(symbol):
    return lambda **kwargs: (
        True,
        {"status": "success", "symbol": symbol, "exchange": "NFO", "underlying_ltp": 100.0},
        200,
    )


def options_order(monkeypatch, symbol, **extra):
    monkeypatch.setattr(place_options_order_service, "get_option_symbol", option_symbol(symbol))
    data = {
        "strategy": "s",
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "offset": "ATM",
        "option_type": "CE",
        "action": "BUY",
        "quantity": 2,
        "pricetype": "MARKET",
        "product": "MIS",
        **extra,
    }
    return place_options_order_service.place_options_order(
        data, api_key="k", auth_token="token", broker="fake"
    )


def multiorder(monkeypatch, legs):
    """An options multi-order whose CE legs resolve to the lost symbol."""

    def resolve(leg, common, api_key, ltp=None):
        symbol = LOST if leg["option_type"] == "CE" else "SAFEPE"
        return option_symbol(symbol)()

    monkeypatch.setattr(options_multiorder_service, "resolve_leg_symbol", resolve)
    monkeypatch.setattr(
        options_multiorder_service, "get_underlying_ltp", lambda *args: (True, 100.0, "")
    )
    data = {"strategy": "s", "underlying": "NIFTY", "exchange": "NSE_INDEX", "legs": legs}
    return options_multiorder_service.process_multiorder_with_auth(data, "token", "fake", "k", data)


class TestALostReplyIsRecognised:
    def test_on_a_single_order(self, live):
        result = place(LOST)

        assert result == (False, {"status": "error", "message": UNANSWERED_ORDER_MESSAGE}, 502)
        assert order_may_have_been_placed(result)
        assert len(live.sent) == 1

    def test_on_a_smart_order(self, live):
        result = smart_order(LOST)

        assert result[0] is False and result[2] == 502
        assert order_may_have_been_placed(result)

    def test_on_one_leg_of_a_basket_that_answers_success(self, live):
        ok, response, status = basket(LOST, "SBIN")

        assert (ok, status) == (True, 200)
        legs = {leg["symbol"]: leg["status"] for leg in response["results"]}
        assert legs == {LOST: "error", "SBIN": "success"}
        assert order_may_have_been_placed((ok, response, status))

    def test_on_a_split_that_answers_success(self, live):
        ok, response, status = split(LOST, quantity=1, size=1)

        assert (ok, status) == (True, 200)
        assert order_may_have_been_placed((ok, response, status))

    def test_on_a_single_options_order(self, live, monkeypatch):
        result = options_order(monkeypatch, LOST)

        assert result[0] is False and result[2] == 502
        assert order_may_have_been_placed(result)

    def test_on_a_split_options_order(self, live, monkeypatch):
        ok, response, status = options_order(monkeypatch, LOST, splitsize=1)

        assert (ok, status, len(response["results"])) == (True, 200, 2)
        assert order_may_have_been_placed((ok, response, status))

    def test_on_a_leg_of_an_options_multi_order(self, live, monkeypatch):
        legs = [
            {"offset": "ATM", "option_type": "CE", "action": "BUY", "quantity": 1},
            {"offset": "OTM1", "option_type": "PE", "action": "SELL", "quantity": 1},
        ]

        ok, response, status = multiorder(monkeypatch, legs)

        assert (ok, status) == (True, 200)
        assert [leg["status"] for leg in response["results"]] == ["error", "success"]
        assert order_may_have_been_placed((ok, response, status))

    def test_on_a_split_inside_an_options_leg(self, live, monkeypatch):
        legs = [
            {"offset": "ATM", "option_type": "CE", "action": "BUY", "quantity": 2, "splitsize": 1},
            {"offset": "OTM1", "option_type": "PE", "action": "SELL", "quantity": 1},
        ]

        ok, response, status = multiorder(monkeypatch, legs)

        assert (ok, status) == (True, 200)
        split_leg = response["results"][0]
        assert "message" not in split_leg
        assert len(split_leg["split_results"]) == 2
        assert order_may_have_been_placed((ok, response, status))

    def test_inside_a_longer_message(self):
        message = f"1 of 2 positions were not closed. SBIN: {UNANSWERED_ORDER_MESSAGE}"

        assert order_may_have_been_placed((False, {"status": "error", "message": message}, 500))


class TestNothingElseIsRecognised:
    def test_an_answered_order(self, live):
        result = place("SBIN")

        assert result[0] is True
        assert not order_may_have_been_placed(result)

    def test_an_order_the_broker_refused(self, live):
        result = place(REFUSED)

        assert result[0] is False
        assert not order_may_have_been_placed(result)

    def test_an_order_that_never_left(self, live):
        result = place(NEVER_SENT)

        assert (result[0], result[2]) == (False, 500)
        assert live.sent == []
        assert not order_may_have_been_placed(result)

    def test_a_basket_whose_legs_were_all_answered(self, live):
        result = basket("SBIN", REFUSED)

        assert result[0] is True
        assert not order_may_have_been_placed(result)

    @pytest.mark.parametrize(
        "response",
        [
            {"status": "error", "message": "No child orders were submitted successfully"},
            {"status": "error", "message": "GTT placement succeeded without a trigger ID"},
            {"status": "error", "results": [{"status": "error", "message": "Invalid symbol"}]},
        ],
    )
    def test_a_502_for_another_reason(self, response):
        assert not order_may_have_been_placed((False, response, 502))

    @pytest.mark.parametrize("result", [None, "text", (), (False,), {"results": "x"}, 502])
    def test_a_result_of_another_shape(self, result):
        assert not order_may_have_been_placed(result)
