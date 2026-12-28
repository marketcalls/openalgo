"""A hosted Python strategy's page shows its own profit, legs and orders, and no other's."""

from types import SimpleNamespace
from typing import Any

import pytest
from flask import Flask

import blueprints.python_strategy as host
import database.strategy_book_db as book
from services import python_strategy_books as books

USER = "trader"
CE = "NIFTY25DEC6025400CE"
PE = "NIFTY25DEC6025400PE"


def _order(orderid, action="BUY", symbol=CE, status="open", pricetype="SL-M", **overrides):
    order = {
        "orderid": orderid,
        "symbol": symbol,
        "exchange": "NFO",
        "product": "NRML",
        "action": action,
        "quantity": 75,
        "filled_quantity": 0,
        "price": 0.0,
        "trigger_price": 132.0,
        "pricetype": pricetype,
        "order_status": status,
    }
    return {**order, **overrides}


def _position(symbol, quantity, ltp):
    return {
        "symbol": symbol,
        "exchange": "NFO",
        "product": "NRML",
        "quantity": quantity,
        "ltp": ltp,
    }


def _fill(orderid, strategy, action, quantity, price, symbol=CE, mode=book.LIVE):
    assert book.record_order_tag(orderid, USER, strategy, symbol, "NFO", "NRML", mode=mode)
    if quantity:
        assert book.apply_fill(orderid, quantity, price, action, mode=mode)


@pytest.fixture
def account(monkeypatch):
    """An empty strategy book and the account books the broker would send."""
    book.init_strategy_book_db()
    for model in (
        book.StrategyCarriedLeg,
        book.StrategyOrderTag,
        book.StrategyPosition,
        book.StrategyPendingFill,
    ):
        book.db_session.query(model).delete()
    book.db_session.commit()

    sent: dict[str, Any] = {"positions": [], "orders": [], "trades": []}

    def answer(what, wrap=lambda rows: rows):
        def get(api_key):
            if sent[what] is None:
                return False, {"status": "error", "message": "timed out"}, 500
            mode = {"mode": "analyze"} if what in sent["sandbox"] else {}
            return True, {"status": "success", "data": wrap(sent[what]), **mode}, 200

        return get

    monkeypatch.setattr("services.positionbook_service.get_positionbook", answer("positions"))
    monkeypatch.setattr(
        "services.orderbook_service.get_orderbook",
        answer("orders", lambda rows: {"orders": rows, "statistics": {}}),
    )
    monkeypatch.setattr("services.tradebook_service.get_tradebook", answer("trades"))
    sent["sandbox"] = set()
    sent["listed"] = {CE, PE}
    sent["multiplier"] = None
    monkeypatch.setattr(
        "services.python_strategy_books.get_symbol_info",
        lambda symbol, exchange: (
            SimpleNamespace(contract_value=sent["multiplier"]) if symbol in sent["listed"] else None
        ),
    )
    yield sent
    book.db_session.remove()


def test_two_strategies_in_one_contract_are_kept_apart(account):
    _fill("1", "A", "SELL", 75, 100.0)
    _fill("2", "B", "SELL", 150, 110.0)
    account["positions"] = [_position(CE, -225, 90.0)]
    account["orders"] = [_order("1", "SELL", status="complete"), _order("2", "SELL")]
    account["trades"] = [{"orderid": "1", "symbol": CE}, {"orderid": "2", "symbol": CE}]

    found = books.detail("A", "key", USER)

    assert found["unrealized"] == 750.0
    assert [leg["quantity"] for leg in found["legs"]] == [-75]
    assert [row["orderid"] for row in found["orders"]] == ["1"]
    assert [row["orderid"] for row in found["trades"]] == ["1"]


def test_an_order_placed_by_hand_belongs_to_no_strategy(account):
    account["orders"] = [_order("99")]
    assert books.detail("A", "key", USER)["orders"] == []


def test_only_resting_orders_that_close_the_leg_are_its_exits(account):
    _fill("1", "A", "SELL", 75, 100.0)
    for orderid in ("stop", "target", "adds", "gone", "other-contract"):
        _fill(orderid, "A", "BUY", 0, 0)
    _fill("other-strategy", "B", "BUY", 0, 0)
    account["positions"] = [_position(CE, -75, 90.0)]
    account["orders"] = [
        _order("stop", quantity=75, filled_quantity=25),
        _order("target", pricetype="LIMIT", price=50.0, trigger_price=0.0),
        _order("adds", action="SELL"),
        _order("gone", status="cancelled"),
        _order("other-contract", symbol=PE),
        _order("other-strategy"),
    ]

    (leg,) = books.detail("A", "key", USER)["legs"]

    assert [(e["orderid"], e["kind"], e["quantity"]) for e in leg["working_exits"]] == [
        ("stop", "stop", 50),
        ("target", "limit", 75),
    ]


def test_a_leg_closed_outside_the_strategy_is_named_and_not_valued(account):
    _fill("1", "A", "SELL", 75, 100.0)
    account["positions"] = [_position(CE, 0, 40.0)]

    found = books.detail("A", "key", USER)

    assert found["unrealized"] == 0.0
    assert found["open_legs"] == 0
    assert found["unmatched_legs"] == 1
    assert found["legs"][0]["closed_at_broker"] is True


@pytest.mark.parametrize("ltp", [None, 0, ""])
def test_a_leg_without_a_price_is_counted_as_unpriced_and_not_as_a_loss(account, ltp):
    _fill("1", "A", "BUY", 75, 100.0)
    account["positions"] = [_position(CE, 75, ltp)]
    found = books.summary({"A"}, "key", USER)["A"]
    assert (found["today_total"], found["unpriced_legs"]) == (0, 1)


def test_offsetting_strategies_the_broker_shows_as_flat_are_unpriced(account):
    _fill("1", "A", "BUY", 75, 100.0)
    _fill("2", "B", "SELL", 75, 100.0)
    found = books.summary({"A", "B"}, "key", USER)
    assert [found[name]["unpriced_legs"] for name in "AB"] == [1, 1]
    assert [found[name]["unmatched_legs"] for name in "AB"] == [0, 0]


def test_a_contract_multiplier_scales_both_profits(account):
    account["multiplier"] = 0.01
    _fill("1", "A", "BUY", 100, 100.0)
    _fill("2", "A", "SELL", 50, 110.0)
    account["positions"] = [_position(CE, 50, 120.0)]
    found = books.summary({"A"}, "key", USER)["A"]
    assert (found["today_realized"], found["unrealized"]) == (5.0, 10.0)


def test_a_working_market_order_is_not_a_resting_exit(account):
    _fill("1", "A", "SELL", 75, 100.0)
    _fill("2", "A", "BUY", 0, 0)
    account["positions"] = [_position(CE, -75, 90.0)]
    account["orders"] = [_order("2", pricetype="MARKET")]
    assert books.detail("A", "key", USER)["legs"][0]["working_exits"] == []


@pytest.mark.parametrize("sandbox", [{"positions"}, {"orders"}, {"orders", "trades"}])
def test_books_from_both_live_and_sandbox_are_refused(account, sandbox):
    account["sandbox"] = sandbox
    with pytest.raises(books.BooksUnavailable, match="switched"):
        books.detail("A", "key", USER)


def test_books_all_from_the_sandbox_are_shown(account):
    account["sandbox"] = {"positions", "orders", "trades"}
    assert books.detail("A", "key", USER)["legs"] == []


def test_live_and_sandbox_trades_of_one_strategy_are_not_mixed(account):
    """Both brokers may use one order id, so the id alone does not name an order."""
    _fill("1", "A", "SELL", 75, 100.0)
    _fill("1", "A", "SELL", 150, 200.0, mode=book.SANDBOX)
    account["positions"] = [_position(CE, -75, 90.0)]
    account["orders"] = [_order("1", "SELL", status="complete")]

    live = books.detail("A", "key", USER)

    account["sandbox"] = {"positions", "orders", "trades"}
    account["positions"] = [_position(CE, -150, 190.0)]
    sandbox = books.detail("A", "key", USER)

    assert [(found["mode"], found["unrealized"]) for found in (live, sandbox)] == [
        ("live", 750.0),
        ("sandbox", 1500.0),
    ]
    assert [leg["quantity"] for leg in live["legs"]] == [-75]
    assert books.summary({"A"}, "key", USER)["A"]["unrealized"] == 1500.0


def test_a_leg_opened_while_the_account_is_read_is_not_reported_as_closed(account, monkeypatch):
    def filled_after_answering(api_key):
        _fill("1", "A", "SELL", 75, 100.0)
        return True, {"status": "success", "data": []}, 200

    monkeypatch.setattr("services.positionbook_service.get_positionbook", filled_after_answering)
    assert books.summary({"A"}, "key", USER)["A"]["unmatched_legs"] == 0


def test_an_order_takes_the_strategy_of_its_own_mode(account):
    _fill("1", "A", "SELL", 0, 0)
    _fill("1", "B", "SELL", 0, 0, mode=book.SANDBOX)
    assert book.get_order_strategies(["1"], USER, book.LIVE) == {"1": "A"}
    assert book.get_order_strategies(["1"], USER, book.SANDBOX) == {"1": "B"}


def test_a_leg_from_before_the_modes_were_kept_apart_counts_and_is_named(account):
    _fill("1", "A", "SELL", 75, 100.0)
    for model in (book.StrategyPosition, book.StrategyOrderTag):
        book.db_session.query(model).update({"mode": book.UNDECIDED})
    book.db_session.commit()
    account["positions"] = [_position(CE, -75, 90.0)]
    account["orders"] = [_order("1", "SELL", status="complete")]

    found = books.detail("A", "key", USER)

    assert (found["unrealized"], found["undecided_legs"]) == (750.0, 1)
    assert [row["orderid"] for row in found["orders"]] == ["1"]


def test_a_live_contract_missing_from_the_symbol_list_is_still_reported(account):
    _fill("1", "A", "SELL", 75, 100.0)
    account["listed"].clear()
    assert books.detail("A", "key", USER)["unmatched_legs"] == 1


def test_a_crypto_leg_of_unknown_contract_size_is_not_valued(account, monkeypatch):
    leg = {"symbol": "ETHUSD", "exchange": "CRYPTO", "product": "NRML", "quantity": 10}
    leg |= {"strategy": "A", "average_price": 100.0, "today_realized_pnl": 50.0}
    monkeypatch.setattr(books, "get_counted_legs", lambda mode, **narrow: ([leg], 0))
    account["positions"] = [{**leg, "ltp": 110.0}]
    found = books.summary({"A"}, "key", USER)["A"]
    assert (found["today_total"], found["unpriced_legs"]) == (0, 1)


def test_the_last_price_field_is_used_when_ltp_is_empty(account):
    _fill("1", "A", "BUY", 75, 100.0)
    account["positions"] = [{**_position(CE, 75, 0), "last_price": 110.0}]
    assert books.detail("A", "key", USER)["unrealized"] == 750.0


def test_an_expired_contract_left_open_in_the_book_is_not_shown(account):
    _fill("1", "A", "SELL", 75, 100.0, symbol="NIFTY25JAN2425400CE")
    account["listed"].clear()
    found = books.detail("A", "key", USER)
    assert found["legs"] == []
    assert found["unmatched_legs"] == 0


@pytest.mark.parametrize(
    ("held", "reported"),
    [(-75, None), (-150, None), (-50, -50), (75, 75)],
    ids=["same", "more by hand", "part closed", "other side"],
)
def test_a_book_claiming_more_than_the_broker_holds_is_reported(account, held, reported):
    _fill("1", "A", "SELL", 75, 100.0)
    account["positions"] = [_position(CE, held, 90.0)]
    (leg,) = books.detail("A", "key", USER)["legs"]
    assert leg["broker_quantity"] == reported
    assert leg["closed_at_broker"] is False


def test_two_strategies_that_offset_each_other_are_both_still_open(account):
    """The broker is flat because the two cancel out, not because either closed."""
    _fill("1", "A", "SELL", 75, 100.0)
    _fill("2", "B", "BUY", 75, 95.0)
    account["positions"] = [_position(CE, 0, 90.0)]

    found = books.summary({"A", "B"}, "key", USER)

    assert [found["A"]["unrealized"], found["B"]["unrealized"]] == [750.0, -375.0]
    assert found["A"]["unmatched_legs"] == 0


def test_a_leg_closed_today_stays_on_the_page(account):
    _fill("1", "A", "SELL", 75, 100.0)
    _fill("2", "A", "BUY", 75, 100.0)
    account["trades"] = [{"orderid": "2", "symbol": CE, "exchange": "NFO", "product": "NRML"}]
    assert [leg["quantity"] for leg in books.detail("A", "key", USER)["legs"]] == [0]


@pytest.mark.parametrize("unread", ["positions", "orders", "trades"])
def test_a_book_the_broker_did_not_send_is_refused_not_shown_as_empty(account, unread):
    account[unread] = None
    with pytest.raises(books.BooksUnavailable, match=unread):
        books.detail("A", "key", USER)


def test_unreadable_tags_are_refused(account, monkeypatch):
    monkeypatch.setattr(book, "_initialized", False)
    with pytest.raises(book.StrategyBookUnavailable):
        book.get_order_strategies(["1"], USER, book.LIVE)
    with pytest.raises(books.BooksUnavailable):
        books.detail("A", "key", USER)


def test_a_long_order_book_is_looked_up_whole(account):
    _fill("7", "A", "SELL", 75, 100.0)
    orderids = [str(n) for n in range(book._TAG_LOOKUP_CHUNK * 2 + 5)]
    assert book.get_order_strategies(orderids, USER, book.LIVE) == {"7": "A"}


@pytest.fixture
def client(account, monkeypatch):
    monkeypatch.setattr("utils.session.is_session_valid", lambda: True)
    monkeypatch.setattr("database.auth_db.get_api_key_for_tradingview", lambda user: "key")
    monkeypatch.setattr(
        "database.strategy_module_db.list_strategies", lambda user: [{"name": "Module"}]
    )
    monkeypatch.setattr(
        host,
        "STRATEGY_CONFIGS",
        {
            "a": {"name": "A", "user_id": USER},
            "a2": {"name": "A", "user_id": USER},
            "b": {"name": "B", "user_id": USER},
            "m": {"name": "Module", "user_id": USER},
            "theirs": {"name": "C", "user_id": "somebody-else"},
        },
    )
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(host.python_strategy_bp)
    client = app.test_client()
    with client.session_transaction() as session:
        session["user"] = USER
    return client


def test_the_list_answers_for_the_traders_own_strategies(client, account):
    _fill("1", "A", "SELL", 75, 100.0)
    account["positions"] = [_position(CE, -75, 90.0)]

    answer = client.get("/python/api/books").get_json()

    assert set(answer["strategies"]) == {"a", "a2", "b", "m"}
    assert answer["strategies"]["a"]["today_total"] == 750.0
    assert answer["strategies"]["b"]["today_total"] == 0.0


def test_a_shared_name_is_reported(client):
    assert client.get("/python/api/books/a").get_json()["shares_name"] is True
    assert client.get("/python/api/books/b").get_json()["shares_name"] is False


def test_a_name_shared_with_the_strategies_page_is_reported(client):
    assert client.get("/python/api/books/m").get_json()["shares_name"] is True
    listed = client.get("/python/api/books").get_json()["strategies"]
    assert [listed[key]["shares_name"] for key in ("m", "b")] == [True, False]


def test_another_users_strategy_is_refused(client):
    assert client.get("/python/api/books/theirs").status_code == 403


def test_a_page_is_not_read_again_while_the_broker_is_still_answering(client, monkeypatch):
    inner = []

    def slow(names, api_key, user_id):
        inner.append(client.application.test_client())
        with inner[0].session_transaction() as session:
            session["user"] = USER
        inner.append(inner[0].get("/python/api/books").status_code)
        inner.append(inner[0].get("/python/api/books/b").status_code)
        raise books.BooksUnavailable("timed out")

    with monkeypatch.context() as patch:
        patch.setattr(books, "summary", slow)
        assert client.get("/python/api/books").status_code == 502
    assert inner[1:] == [503, 200]
    assert client.get("/python/api/books").status_code == 200


def test_a_stuck_broker_holds_a_few_reads_per_trader_and_no_more(client, monkeypatch):
    monkeypatch.setattr(host, "_BOOK_READS", {(USER, "a"), (USER, "b"), ("other", "x")})
    assert client.get("/python/api/books/m").status_code == 200
    monkeypatch.setattr(host, "_BOOK_READS", {(USER, "a"), (USER, "b"), (USER, "")})
    assert client.get("/python/api/books/m").status_code == 503


def test_a_failed_read_says_what_to_do(client, account):
    account["positions"] = None
    response = client.get("/python/api/books/b")
    assert response.status_code == 502
    assert "logged in to your broker" in response.get_json()["message"]
