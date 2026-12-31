"""A view of the account shows the order the trader just sent.

Each path is the real order service with only the broker module replaced, so
it publishes what it publishes in the app. The agent's order tools, the trading
pages and the REST API all end in these services. Nothing here reaches a broker.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import wait_until

# The app loads restx_api before the order services, and importing an order
# service first meets their import cycle half initialised.
import restx_api  # noqa: F401, I001
import services.basket_order_service as basket_order_service
import services.cancel_all_order_service as cancel_all_order_service
import services.cancel_order_service as cancel_order_service
import services.close_position_service as close_position_service
import services.modify_order_service as modify_order_service
import services.place_order_service as place_order_service
import services.place_smart_order_service as place_smart_order_service
from services.agent import bots, view_reads
from services.agent.tools import SURFACE_CHAT, ToolContext, agno_available

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

BUILTIN = bots.Bot(id=None, name=bots.BUILTIN_NAME)
KEY = "views-after-orders-key"
TOKEN = "broker-token"
BROKER = "fakebroker"
ORDER = {
    "apikey": KEY,
    "strategy": "views",
    "exchange": "NSE",
    "symbol": "SBIN",
    "action": "BUY",
    "quantity": "10",
    "pricetype": "MARKET",
    "product": "MIS",
    "price": "0",
    "trigger_price": "0",
    "disclosed_quantity": "0",
}
PLACED = (SimpleNamespace(status=200), {"status": "success"}, "1001")

FAKE_BROKER = SimpleNamespace(
    place_order_api=lambda _order, _auth: PLACED,
    place_smartorder_api=lambda _order, _auth: PLACED,
    modify_order=lambda _order, _auth: ({"status": "success", "orderid": "1001"}, 200),
    cancel_order=lambda _orderid, _auth: ({"status": "success", "orderid": "1001"}, 200),
    cancel_all_orders_api=lambda _order, _auth: (["1001"], []),
    close_all_positions=lambda _key, _auth: ({"status": "success"}, 200),
)

SERVICES = (
    place_order_service,
    place_smart_order_service,
    basket_order_service,
    modify_order_service,
    cancel_order_service,
    cancel_all_order_service,
    close_position_service,
)


@dataclass(frozen=True)
class OrderPath:
    name: str
    send: Callable[[], tuple[bool, dict[str, Any], int]]
    analyze: bool = False


def _sandbox_placed(*_args: Any, **_kwargs: Any) -> tuple[bool, dict[str, Any], int]:
    return True, {"status": "success", "orderid": "S1001", "mode": "analyze"}, 200


PATHS = [
    OrderPath(
        "place order",
        lambda: place_order_service.place_order_with_auth(dict(ORDER), TOKEN, BROKER, dict(ORDER)),
    ),
    OrderPath(
        "place order in the analyzer",
        lambda: place_order_service.place_order_with_auth(dict(ORDER), TOKEN, BROKER, dict(ORDER)),
        analyze=True,
    ),
    OrderPath(
        "smart order",
        lambda: place_smart_order_service.place_smart_order_with_auth(
            dict(ORDER, position_size="10"), TOKEN, BROKER, dict(ORDER, position_size="10")
        ),
    ),
    OrderPath(
        "basket order",
        lambda: basket_order_service.process_basket_order_with_auth(
            {"apikey": KEY, "strategy": "views", "orders": [dict(ORDER)]},
            TOKEN,
            BROKER,
            {"apikey": KEY, "strategy": "views", "orders": [dict(ORDER)]},
        ),
    ),
    OrderPath(
        "modify order",
        lambda: modify_order_service.modify_order_with_auth(
            dict(ORDER, orderid="1001", price="801"), TOKEN, BROKER, dict(ORDER, orderid="1001")
        ),
    ),
    OrderPath(
        "cancel order",
        lambda: cancel_order_service.cancel_order_with_auth(
            "1001", TOKEN, BROKER, {"apikey": KEY, "orderid": "1001"}
        ),
    ),
    OrderPath(
        "cancel all orders",
        lambda: cancel_all_order_service.cancel_all_orders_with_auth(
            {"apikey": KEY, "strategy": "views"},
            TOKEN,
            BROKER,
            {"apikey": KEY, "strategy": "views"},
        ),
    ),
    OrderPath(
        "close all positions",
        lambda: close_position_service.close_position_with_auth(
            {"apikey": KEY, "strategy": "views"},
            TOKEN,
            BROKER,
            {"apikey": KEY, "strategy": "views"},
        ),
    ),
]


def _book(quantity: str) -> dict[str, Any]:
    return {
        "status": "success",
        "data": [
            {
                "symbol": "SBIN",
                "exchange": "NSE",
                "product": "MIS",
                "quantity": quantity,
                "average_price": "800.00",
                "ltp": "805.00",
                "pnl": "50.00",
            }
        ],
    }


@pytest.fixture
def account(monkeypatch):
    """A position book the test changes, kept answers that never age, and a fake broker."""
    from database import settings_db
    from services import sandbox_service
    from services.agent.tools.base import OpenAlgoToolkit

    state = SimpleNamespace(book=_book("10"), analyze=False)

    def service_call(_kit, function, *_args, **_kwargs):
        assert getattr(function, "__name__", "") == "get_positionbook"
        return state.book

    def analyze_mode() -> bool:
        return state.analyze

    monkeypatch.setattr(OpenAlgoToolkit, "service_call", service_call)
    monkeypatch.setattr(settings_db, "get_analyze_mode", analyze_mode)
    for module in SERVICES:
        monkeypatch.setattr(module, "get_analyze_mode", analyze_mode, raising=False)
        monkeypatch.setattr(module, "import_broker_module", lambda _broker: FAKE_BROKER)
    monkeypatch.setattr(sandbox_service, "sandbox_place_order", _sandbox_placed)
    monkeypatch.setattr(
        view_reads, "time", SimpleNamespace(time=lambda: 1e6, monotonic=lambda: 1e6)
    )
    view_reads.clear_cache()
    yield state
    view_reads.clear_cache()


def _quantity() -> str:
    context = ToolContext(api_key=KEY, surface=SURFACE_CHAT, user_id="alice", trading_enabled=False)
    answer = view_reads.read(context, BUILTIN, "positions", {})
    return answer.data["positions"][0]["quantity"]


@pytest.mark.parametrize("path", PATHS, ids=lambda path: path.name)
def test_the_positions_read_after_an_order_shows_it(account, path):
    account.analyze = path.analyze
    assert _quantity() == "10"
    account.book = _book("20")
    assert _quantity() == "10"

    sent, response, _status = path.send()

    assert sent, response
    assert wait_until(lambda: _quantity() == "20", 5)
