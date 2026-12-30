"""Which strategy sent each order, as the Order Book and the Trade Book ask for it."""

from __future__ import annotations

from typing import Any

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import blueprints.orders as orders_views
import database.sandbox_db as sandbox_db
import database.strategy_book_db as book
import services.order_strategies_service as service
import services.strategy_names as strategy_names
import utils.session as sessions
from events import OrderPlacedEvent
from limiter import limiter
from subscribers.strategy_book_subscriber import on_order_placed

USER = "books-user"
LIVE_BROKER = "any"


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
    mode: str = book.LIVE,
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
    fields = {"symbol": "SBIN", "exchange": "NSE", "product": "CNC"}
    close = {**fields, "quantity": "0", "position_size": "0", "user_id": USER}
    on_order_placed(
        OrderPlacedEvent(
            mode="live",
            strategy="UI Exit Position",
            orderid="1",
            request_data=close,
            **fields,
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
