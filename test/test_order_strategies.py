"""Which strategy sent each order, as the Order Book and the Trade Book ask for it."""

from __future__ import annotations

import ast
import importlib
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import blueprints.orders as orders_views
import database.sandbox_db as sandbox_db
import database.settings_db as settings_db
import database.strategy_book_db as book
import services.close_position_service as close_service
import services.order_strategies_service as service
import services.strategy_names as strategy_names
import utils.session as sessions
from events import OrderPlacedEvent
from limiter import limiter
from services.closing_orders import Contract, contract_closed_by
from subscribers.strategy_book_subscriber import (
    on_closing_order_placed,
    on_order_placed,
    on_position_closed,
)

USER = "books-user"
LIVE_BROKER = "any"
PLUGINS = sorted(Path(__file__).resolve().parents[1].glob("broker/*/api/order_api.py"))


@pytest.fixture
def own_book(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'book.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    book_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(book, "engine", engine)
    monkeypatch.setattr(book, "db_session", book_session)
    monkeypatch.setattr(book, "_initialized", False)
    book.init_strategy_book_db()
    monkeypatch.setattr(sandbox_db, "db_session", book_session)
    sandbox_db.SandboxOrders.__table__.create(engine)
    yield engine
    book_session.remove()
    engine.dispose()


@pytest.fixture
def client(own_book, monkeypatch):
    monkeypatch.setattr(sessions, "is_session_valid", lambda: True)
    app = Flask(__name__)
    app.secret_key = "test-only"
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(orders_views.orders_bp)
    with app.test_client() as browser:
        with browser.session_transaction() as signed_in:
            signed_in["user"], signed_in["broker"] = USER, LIVE_BROKER
        yield browser


def tag(
    orderid: str,
    strategy: str,
    mode: Any = book.LIVE,
    user_id: str = USER,
    symbol: str = "SBIN",
    exchange: str = "NSE",
    product: str = "CNC",
) -> None:
    assert book.record_order_tag(orderid, user_id, strategy, symbol, exchange, product, mode=mode)


def sandbox_order(
    orderid: str, strategy: str | None, user_id: str = USER, status: str = "complete"
) -> None:
    sandbox_db.db_session.add(
        sandbox_db.SandboxOrders(
            orderid=orderid,
            user_id=user_id,
            strategy=strategy,
            symbol="SBIN",
            exchange="NSE",
            action="BUY",
            quantity=1,
            price_type="MARKET",
            product="CNC",
            order_status=status,
            pending_quantity=0,
        )
    )
    sandbox_db.db_session.commit()


def ask(client, *orderids: str, mode: str = "live", **more: Any):
    return client.post(
        "/orders/strategies", json={"mode": mode, "orderids": list(orderids), **more}
    )


def names(client, *orderids: str, mode: str = "live") -> dict[str, str]:
    answer = ask(client, *orderids, mode=mode).get_json()
    assert (answer["status"], answer["mode"], answer["matched"]) == ("success", mode, True)
    return {order["orderid"]: order["name"] for order in answer["orders"]}


def test_each_order_is_named_and_one_from_elsewhere_is_left_out(client):
    tag("1", "EMA Cross")
    tag("2", "chart-trading")
    tag("3", book.NO_STRATEGY)

    answer = ask(client, "1", "2", "3", "from-the-brokers-app").get_json()

    assert answer == {
        "status": "success",
        "mode": "live",
        "matched": True,
        "orders": [
            {"orderid": "1", "strategy": "EMA Cross", "name": "EMA Cross", "manual": False},
            {"orderid": "2", "strategy": "chart-trading", "name": "Charts", "manual": True},
            {"orderid": "3", "strategy": book.NO_STRATEGY, "name": "OpenAlgo", "manual": True},
        ],
    }


def test_one_order_number_in_live_and_in_sandbox_is_two_orders(client):
    tag("26123000000001", "Live one")
    sandbox_order("26123000000001", "Sandbox one")
    tag("2", "Only live")

    assert names(client, "26123000000001", "2") == {"26123000000001": "Live one", "2": "Only live"}
    assert names(client, "26123000000001", "2", mode="sandbox") == {"26123000000001": "Sandbox one"}


def test_an_order_from_before_the_modes_were_kept_apart_is_named(client):
    tag("1", "Old", mode=book.UNDECIDED)
    tag("2", "Old", mode=book.UNDECIDED)
    tag("2", "Newer")

    assert names(client, "1", "2") == {"1": "Old", "2": "Newer"}


def test_another_users_order_is_not_named(client):
    tag("1", "Mine")
    tag("2", "Theirs", user_id="somebody-else")
    tag("3", "No owner recorded", user_id="")

    sandbox_order("4", "Mine")
    sandbox_order("5", "Theirs", user_id="somebody-else")

    assert names(client, "1", "2", "3") == {"1": "Mine", "3": "No owner recorded"}
    assert names(client, "4", "5", mode="sandbox") == {"4": "Mine"}


def test_a_day_of_many_orders_is_read_whole(client):
    many = [str(number) for number in range(service._IDS_PER_QUERY * 2 + 1)]
    with book.engine.begin() as connection:
        connection.execute(
            book.StrategyOrderTag.__table__.insert(),
            [
                {
                    "orderid": orderid,
                    "mode": book.LIVE,
                    "user_id": USER,
                    "strategy": "Scalper",
                    "symbol": "SBIN",
                    "exchange": "NSE",
                    "product": "MIS",
                }
                for orderid in many
            ],
        )

    assert names(client, *many) == dict.fromkeys(many, "Scalper")


def test_two_strategies_of_one_name_in_a_contract_are_told_apart(client, monkeypatch):
    listed = [{"id": number, "name": "Breakout"} for number in (7, 8, 9)]
    monkeypatch.setattr(strategy_names, "list_user_routines", lambda _user: listed)
    tag("1", "OpenAlgo Routine 7")
    tag("2", "OpenAlgo Routine 8")
    tag("3", "OpenAlgo Routine 9", symbol="TCS")

    assert names(client, "1", "2", "3") == {
        "1": "Breakout (OpenAlgo Routine 7)",
        "2": "Breakout (OpenAlgo Routine 8)",
        "3": "Breakout",
    }


@pytest.mark.parametrize(
    ("sent_as", "shown"),
    [("AUTO_SQUARE_OFF", "Square-off"), ("Square-off", '"Square-off" (strategy)')],
)
def test_the_sandboxs_own_square_off_is_no_strategy(client, sent_as, shown):
    sandbox_order("1", sent_as)

    (order,) = ask(client, "1", mode="sandbox").get_json()["orders"]
    assert (order["name"], order["manual"]) == (shown, sent_as == "AUTO_SQUARE_OFF")


def test_the_order_of_the_close_button_is_named_after_its_page(client):
    on_order_placed(
        OrderPlacedEvent(
            mode="live",
            strategy="UI Exit Position",
            orderid="1",
            symbol="SBIN",
            exchange="NSE",
            product="CNC",
            request_data={"quantity": "0", "position_size": "0", "user_id": USER},
        )
    )

    assert names(client, "1") == {"1": "Positions"}


def test_no_order_of_the_sandbox_is_left_without_a_name(client):
    """All of them are placed in OpenAlgo, with a tag in the strategy book or without."""
    sandbox_order("1", "EMA Cross", status="rejected")
    sandbox_order("2", "UI Exit Position", status="open")
    sandbox_order("3", None)
    sandbox_order("4", " ")

    assert names(client, "1", "2", "3", "4", mode="sandbox") == {
        "1": "EMA Cross",
        "2": "Positions",
        "3": "OpenAlgo",
        "4": "OpenAlgo",
    }


@pytest.mark.parametrize(
    ("asked", "matched"),
    [
        ({"mode": "live", "trades": True}, False),
        ({"mode": "live"}, True),
        ({"mode": "sandbox", "trades": True}, True),
    ],
)
def test_trades_that_carry_another_number_than_their_order_are_not_matched(client, asked, matched):
    with client.session_transaction() as signed_in:
        signed_in["broker"] = "fivepaisa"
    tag("1", "EMA Cross")
    sandbox_order("1", "EMA Cross")

    answer = client.post("/orders/strategies", json={"orderids": ["1"], **asked}).get_json()

    assert (answer["matched"], len(answer["orders"])) == (matched, int(matched))


@pytest.mark.parametrize(
    "asked",
    [
        None,
        [],
        {"orderids": ["1"]},
        {"mode": "analyze", "orderids": ["1"]},
        {"mode": "live"},
        {"mode": "live", "orderids": "1"},
        {"mode": "live", "orderids": [1]},
        {"mode": "live", "orderids": [["1"]]},
        {"mode": "live", "orderids": ["1"] * 20_001},
    ],
)
def test_a_question_that_makes_no_sense_is_refused(client, asked):
    answer = client.post("/orders/strategies", json=asked)
    assert (answer.status_code, answer.get_json()["status"]) == (400, "error")


def test_no_orders_is_an_answer(client):
    assert names(client) == {}


@pytest.mark.parametrize(
    ("mode", "table"), [("live", book.StrategyOrderTag), ("sandbox", sandbox_db.SandboxOrders)]
)
def test_a_record_that_cannot_be_read_is_not_an_empty_one(client, own_book, mode, table):
    table.__table__.drop(own_book)

    answer = ask(client, "1", mode=mode)

    assert answer.status_code == 503
    assert "orders" not in answer.get_json()


def test_it_is_only_for_somebody_who_is_signed_in(client, monkeypatch):
    monkeypatch.setattr(sessions, "is_session_valid", lambda: False)
    tag("1", "EMA Cross")
    assert b"EMA Cross" not in ask(client, "1").data


# Close All in Live: the broker plugins answer no order ids for it.

PLUGIN = """
def place_order_api(order, auth):
    order["product"] = "changed by the plugin"
    sent.append(order["symbol"])
    meanwhile(order["symbol"])
    if order["symbol"] == refused:
        return None, {"status": "error"}, None
    if order["symbol"] == breaks:
        raise RuntimeError("connection lost")
    return None, {"status": "success"}, len(sent) + 100

def close_all_positions(api_key, auth):
    for symbol, product in held:
        place_order_api(
            {"symbol": symbol, "exchange": "NSE", "product": product, "strategy": "Squareoff"}, auth
        )
    return {"message": "done"}, status
"""
HANDLERS: dict[str, Callable[[Any], None]] = {
    "closing_order.placed": on_closing_order_placed,
    "position.closed": on_position_closed,
}


@pytest.fixture
def closes_all(client, monkeypatch):
    """Close All of the Positions page, with a broker that takes the orders it is told to."""

    def close(
        status: int = 200,
        refused: str = "",
        breaks: str = "",
        meanwhile: Callable[[str], None] = lambda _symbol: None,
    ) -> list[str]:
        plugin = ModuleType("a_broker")
        vars(plugin).update(
            sent=[],
            status=status,
            refused=refused,
            breaks=breaks,
            meanwhile=meanwhile,
            held=[("SBIN", "CNC"), ("TCS", "MIS"), ("INFY", "CNC")],
        )
        exec(PLUGIN, vars(plugin))
        before = dict(vars(plugin))
        monkeypatch.setattr(close_service, "import_broker_module", lambda _name: plugin)
        client.post("/close_all_positions", json={"mode": "live"})
        assert vars(plugin) == before
        return plugin.sent

    monkeypatch.setattr(orders_views, "get_auth_token", lambda _user: "token")
    for module in (orders_views, close_service, settings_db):
        monkeypatch.setattr(module, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(close_service.bus, "publish", lambda event: HANDLERS[event.topic](event))
    return close


def buys(orderid: str, strategy: str, quantity: int) -> None:
    tag(orderid, strategy)
    book.apply_fill(orderid, quantity, 500.0, "BUY", mode=book.LIVE, completes_order=True)


def held() -> dict[str, tuple[float, float]]:
    """The quantity and the booked profit of each strategy."""
    legs = book.get_open_book(USER, book.LIVE)["legs"]
    return {leg["strategy"]: (leg["quantity"], leg["realized_pnl"]) for leg in legs}


def test_the_orders_of_close_all_in_live_are_named_as_in_the_sandbox(client, closes_all):
    assert closes_all() == ["SBIN", "TCS", "INFY"]
    assert names(client, "101", "102", "103") == dict.fromkeys(["101", "102", "103"], "Square-off")


@pytest.mark.parametrize(
    ("trouble", "placed"),
    [
        ({"refused": "TCS"}, ["101", "103"]),
        ({"breaks": "INFY"}, ["101", "102"]),
        ({"status": 500}, ["101", "102", "103"]),
    ],
)
def test_what_close_all_did_place_is_named_when_a_part_of_it_fails(
    client, closes_all, trouble, placed
):
    assert closes_all(**trouble) == ["SBIN", "TCS", "INFY"]
    assert list(names(client, "101", "102", "103")) == placed


def test_close_all_goes_on_when_an_order_cannot_be_noted(client, closes_all, monkeypatch):
    def full(_event):
        raise MemoryError

    monkeypatch.setitem(HANDLERS, "closing_order.placed", full)

    assert closes_all() == ["SBIN", "TCS", "INFY"]
    assert names(client, "101", "102", "103") == {}


def test_close_all_in_live_ends_what_the_strategies_held(client, closes_all):
    buys("1", "EMA Cross", 10)
    buys("2", "RSI Swing", 5)

    closes_all()
    book.apply_fill("101", 15, 510.0, "SELL", mode=book.LIVE, completes_order=True)

    assert held() == {"EMA Cross": (0, 100.0), "RSI Swing": (0, 50.0)}


@pytest.mark.parametrize("filled", ["before the new position", "at the end"])
def test_a_position_opened_while_close_all_goes_on_stays_with_its_strategy(
    client, closes_all, filled
):
    buys("1", "EMA Cross", 10)

    def close_fills() -> None:
        book.apply_fill("101", 10, 510.0, "SELL", mode=book.LIVE, completes_order=True)

    def meanwhile(symbol: str) -> None:
        if symbol == "TCS":
            if filled == "before the new position":
                close_fills()
            buys("3", "RSI Swing", 7)

    closes_all(meanwhile=meanwhile)
    if filled == "at the end":
        close_fills()

    assert held() == {"EMA Cross": (0, 100.0), "RSI Swing": (7, 0.0)}


XTS = ("compositedge", "fivepaisaxts", "ibulls", "iifl", "jainamxts", "rmoney", "wisdom")
XTS_ORDER = {"exchangeSegment": "NSEFO", "exchangeInstrumentID": 3045, "productType": "NRML"}
IIFL_ORDER = {"instrumentId": "3045", "exchange": "NSEFO", "product": "NORMAL", "quantity": "75"}
IN_BROKER_TERMS: list[tuple[str, dict[str, Any]]] = [
    *((broker, XTS_ORDER) for broker in XTS),
    ("iiflcapital", IIFL_ORDER),
]


@pytest.mark.parametrize(("broker", "order"), IN_BROKER_TERMS)
def test_an_order_in_the_brokers_terms_is_in_the_contract_its_position_book_names(
    monkeypatch, broker, order
):
    known = {("3045", "NFO"): "NIFTY27JAN27FUT"}
    reader = importlib.import_module(f"broker.{broker}.mapping.order_data")
    monkeypatch.setattr(reader, "get_symbol", lambda token, exchange: known.get((token, exchange)))

    assert contract_closed_by(order, broker) == Contract("NIFTY27JAN27FUT", "NFO", "NRML")
    known.clear()
    assert contract_closed_by(order, broker) is None


def test_close_all_of_every_broker_plugin_can_be_noted_or_is_known_not_to_be():
    """A plugin that sends its orders in another way leaves them to be called Manual."""
    in_openalgos_terms = {"symbol", "exchange", "product"}
    in_broker_terms = {broker: set(order) for broker, order in IN_BROKER_TERMS}
    unknown = set()
    for path in PLUGINS:
        broker = path.parts[-3]
        functions = {
            node.name: node
            for node in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef)
        }
        inside = list(ast.walk(functions["close_all_positions"]))
        calls = [
            node
            for node in inside
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "place_order_api"
        ]
        assert not functions["close_all_positions"].decorator_list, path
        assert all(len(call.args) == 2 and not call.keywords for call in calls), path
        if not calls:
            unknown.add(broker)
            continue
        written = [
            {key.value for key in node.keys if isinstance(key, ast.Constant)}
            for node in inside
            if isinstance(node, ast.Dict)
        ]
        needed = in_broker_terms.get(broker, in_openalgos_terms)
        assert any(needed <= keys for keys in written), (broker, needed)

    assert len(PLUGINS) > len(unknown)
    assert unknown == {"coindcx", "fyers", "paytm", "pocketful"}
