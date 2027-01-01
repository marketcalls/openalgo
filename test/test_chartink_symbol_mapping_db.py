"""Chartink symbol mappings: one row per symbol, however often the strategy is saved.

Saving a strategy again with the same symbols used to insert a second row per symbol,
so the Symbols mapping listed the same symbol several times (issue #568). The write
path now updates the stored row instead.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine


@pytest.fixture
def db(tmp_path, monkeypatch):
    from database import chartink_db

    engine = create_db_engine(f"sqlite:///{tmp_path / 'openalgo.db'}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(chartink_db, "engine", engine)
    monkeypatch.setattr(chartink_db, "db_session", session)
    chartink_db.init_db()
    yield chartink_db
    session.remove()
    engine.dispose()


def _strategy(db):
    strategy = db.create_strategy(name="scan", webhook_id="wh-1", user_id="trader")
    assert strategy is not None
    return strategy


def test_adding_the_same_symbol_twice_keeps_one_row(db):
    strategy = _strategy(db)

    db.add_symbol_mapping(strategy.id, "NSE:INFY", "NSE", 1, "MIS")
    db.add_symbol_mapping(strategy.id, "NSE:INFY", "NSE", 5, "CNC")

    mappings = db.get_symbol_mappings(strategy.id)
    assert len(mappings) == 1
    assert mappings[0].quantity == 5
    assert mappings[0].product_type == "CNC"


def test_bulk_add_skips_symbols_the_strategy_already_has(db):
    strategy = _strategy(db)
    db.add_symbol_mapping(strategy.id, "NSE:INFY", "NSE", 1, "MIS")

    db.bulk_add_symbol_mappings(
        strategy.id,
        [
            {"chartink_symbol": "NSE:INFY", "exchange": "NSE", "quantity": 3, "product_type": "MIS"},
            {"chartink_symbol": "NSE:TCS", "exchange": "NSE", "quantity": 2, "product_type": "MIS"},
        ],
    )

    mappings = {row.chartink_symbol: row for row in db.get_symbol_mappings(strategy.id)}
    assert set(mappings) == {"NSE:INFY", "NSE:TCS"}
    assert mappings["NSE:INFY"].quantity == 3


def test_bulk_add_writes_a_symbol_repeated_in_the_batch_once(db):
    strategy = _strategy(db)

    db.bulk_add_symbol_mappings(
        strategy.id,
        [
            {"chartink_symbol": "NSE:TCS", "exchange": "NSE", "quantity": 2, "product_type": "MIS"},
            {"chartink_symbol": "NSE:TCS", "exchange": "NSE", "quantity": 4, "product_type": "MIS"},
        ],
    )

    mappings = db.get_symbol_mappings(strategy.id)
    assert len(mappings) == 1
    assert mappings[0].quantity == 4


def test_another_strategy_keeps_its_own_row_for_the_same_symbol(db):
    first = _strategy(db)
    second = db.create_strategy(name="scan-2", webhook_id="wh-2", user_id="trader")

    db.add_symbol_mapping(first.id, "NSE:INFY", "NSE", 1, "MIS")
    db.add_symbol_mapping(second.id, "NSE:INFY", "NSE", 9, "MIS")

    assert len(db.get_symbol_mappings(first.id)) == 1
    assert db.get_symbol_mappings(first.id)[0].quantity == 1
    assert db.get_symbol_mappings(second.id)[0].quantity == 9
