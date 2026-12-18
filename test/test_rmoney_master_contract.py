"""RMoney master contract: spreads, series types, token collisions, safe refresh."""

import os

import pandas as pd
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

import broker.rmoney.database.master_contract_db as mc


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    mc.Base.metadata.create_all(bind=engine)
    sess = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(mc, "db_session", sess)
    monkeypatch.setattr(mc.SymToken, "query", sess.query_property().__get__(None, mc.SymToken))
    yield sess
    sess.remove()


def _row(symbol, exchange, token, **kw):
    base = {
        "symbol": symbol,
        "brsymbol": symbol,
        "name": symbol,
        "exchange": exchange,
        "brexchange": exchange,
        "token": str(token),
        "expiry": "",
        "strike": 1.0,
        "lotsize": 1,
        "instrumenttype": "EQ",
        "tick_size": 0.05,
    }
    base.update(kw)
    return base


def test_calendar_spreads_are_dropped():
    df = pd.DataFrame({"InstrumentType": [1, 4, 2], "Description": ["a", "b", "c"]})
    assert list(mc.drop_spreads(df)["Description"]) == ["a", "c"]


def test_newest_listing_wins_a_duplicate_symbol():
    df = pd.DataFrame([_row("X", "NFO", 9), _row("X", "NFO", 100), _row("Y", "NFO", 5)])
    out = mc.dedupe_symbols(df)
    assert sorted(out["token"]) == ["100", "5"]


def test_index_rows_are_eq():
    out = mc.process_index_data(
        [
            {
                "brsymbol": "NIFTY 50_26000",
                "symbol": "NIFTY 50",
                "exchange": "NSE_INDEX",
                "token": "26000",
            }
        ]
    )
    assert out.iloc[0]["symbol"] == "NIFTY" and out.iloc[0]["instrumenttype"] == "EQ"


def test_same_token_on_two_exchanges_is_kept(session):
    nse = pd.DataFrame([_row("BHARATBOND-APR30", "NSE_INDEX", 26135)])
    bse = pd.DataFrame([_row("CAPINS", "BSE_INDEX", 26135)])
    assert mc.replace_symtoken_table([("a", nse), ("b", bse)]) == 2


def test_a_failed_swap_keeps_the_previous_contract(session, monkeypatch):
    mc.replace_symtoken_table([("a", pd.DataFrame([_row("OLD", "NSE", 1)]))])
    monkeypatch.setattr(
        mc.db_session,
        "bulk_insert_mappings",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")),
    )
    with pytest.raises(RuntimeError):
        mc.replace_symtoken_table([("a", pd.DataFrame([_row("NEW", "NSE", 2)]))])
    assert [r.symbol for r in session.query(mc.SymToken).all()] == ["OLD"]


def test_a_failed_download_raises_and_leaves_the_table(session, monkeypatch):
    mc.replace_symtoken_table([("a", pd.DataFrame([_row("OLD", "NSE", 1)]))])
    monkeypatch.setattr(
        mc, "download_csv_compositedge_data", lambda p: (_ for _ in ()).throw(Exception("boom"))
    )
    monkeypatch.setattr(mc, "socketio", type("S", (), {"emit": lambda *a, **k: None})())
    with pytest.raises(Exception, match="boom"):
        mc.master_contract_download()
    assert [r.symbol for r in session.query(mc.SymToken).all()] == ["OLD"]
