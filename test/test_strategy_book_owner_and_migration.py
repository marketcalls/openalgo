"""The strategy book records who placed an order, and refuses to start half migrated.

Readers such as an OpenScript deployment's P&L ask the book for one user's
legs, by the username the API key belongs to. order.placed carries the request
body without a user, so a tag stored from it alone has an empty owner and no
reader that names a user ever finds its legs.

A book whose applied_notional column could not be added cannot answer a single
tag query, so it must stay uninitialized and let startup retry rather than
report itself ready.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import database.auth_db as auth_db
import database.strategy_book_db as book
import subscribers.strategy_book_subscriber as book_subscriber

OWNER = "book-owner"
KEY = "book-owner-api-key"

OLD_TAGS_TABLE = """
CREATE TABLE strategy_order_tags (
    id INTEGER PRIMARY KEY,
    orderid VARCHAR(64) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    strategy VARCHAR(120) NOT NULL,
    symbol VARCHAR(64) NOT NULL,
    exchange VARCHAR(20) NOT NULL,
    product VARCHAR(20) NOT NULL,
    applied_quantity FLOAT NOT NULL DEFAULT 0.0,
    created_at DATETIME NOT NULL
)
"""
OLD_TAGS_INDEX = (
    "CREATE UNIQUE INDEX ix_strategy_order_tags_orderid ON strategy_order_tags (orderid)"
)


@pytest.fixture
def own_book(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'book.db').as_posix()}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(book, "engine", engine)
    monkeypatch.setattr(book, "db_session", session)
    monkeypatch.setattr(book, "_initialized", False)
    yield engine
    session.remove()
    engine.dispose()


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(auth_db, "verify_api_key", lambda key: OWNER if key == KEY else None)


def _tag_owner(orderid):
    tag = book.get_order_tag(orderid, "live")
    return tag.user_id if tag else None


def test_an_order_placed_without_a_user_in_its_request_is_tagged_with_the_key_owner(own_book, keys):
    book.init_strategy_book_db()
    placed = SimpleNamespace(
        mode="live",
        strategy="deployment-7",
        orderid="ORD-1",
        symbol="SBIN",
        exchange="NSE",
        product="MIS",
        request_data={"symbol": "SBIN", "strategy": "deployment-7"},
        api_key=KEY,
    )

    book_subscriber.on_order_placed(placed)
    book_subscriber.on_order_update(
        SimpleNamespace(
            mode="live",
            orderid="ORD-1",
            order_status="complete",
            filled_quantity=5,
            average_price=500.0,
            action="BUY",
        )
    )

    assert _tag_owner("ORD-1") == OWNER
    legs = book.get_strategy_legs("live", user_id=OWNER, strategy="deployment-7")
    assert [(leg["symbol"], leg["quantity"]) for leg in legs] == [("SBIN", 5.0)]


def test_a_batch_without_a_user_in_its_request_tags_every_leg_with_the_key_owner(own_book, keys):
    book.init_strategy_book_db()
    completed = SimpleNamespace(
        mode="live",
        strategy="deployment-8",
        results=[
            {"orderid": "LEG-1", "symbol": "NIFTY1", "exchange": "NFO", "product": "NRML"},
            {"orderid": "LEG-2", "symbol": "NIFTY2", "exchange": "NFO", "product": "NRML"},
        ],
        request_data={"strategy": "deployment-8"},
        api_key=KEY,
    )

    book_subscriber.on_batch_completed(completed)

    assert _tag_owner("LEG-1") == OWNER
    assert _tag_owner("LEG-2") == OWNER


def test_a_user_named_in_the_request_is_kept(own_book, keys):
    book.init_strategy_book_db()
    placed = SimpleNamespace(
        mode="live",
        strategy="deployment-9",
        orderid="ORD-9",
        symbol="SBIN",
        exchange="NSE",
        product="MIS",
        request_data={"user_id": "named-user"},
        api_key=KEY,
    )

    book_subscriber.on_order_placed(placed)

    assert _tag_owner("ORD-9") == "named-user"


def test_a_column_migration_that_fails_leaves_the_book_uninitialized(own_book):
    with own_book.begin() as conn:
        conn.exec_driver_sql(OLD_TAGS_TABLE)
        conn.exec_driver_sql(OLD_TAGS_INDEX)

    @event.listens_for(own_book, "before_cursor_execute")
    def locked(_conn, _cursor, statement, *_args):
        if statement.lstrip().upper().startswith("ALTER TABLE"):
            raise OperationalError(statement, None, Exception("database is locked"))

    with pytest.raises(OperationalError):
        book.init_strategy_book_db()

    assert book.is_initialized() is False
    with pytest.raises(book.StrategyBookUnavailable):
        book.get_strategy_legs("live", strategy="any")


def test_an_old_tags_table_gains_its_column_and_the_book_starts(own_book):
    with own_book.begin() as conn:
        conn.exec_driver_sql(OLD_TAGS_TABLE)
        conn.exec_driver_sql(OLD_TAGS_INDEX)

    book.init_strategy_book_db()

    assert book.is_initialized() is True
    with own_book.connect() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(strategy_order_tags)")}
    assert {"applied_notional", "mode"} <= columns
