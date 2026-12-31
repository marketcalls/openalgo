"""Firstock master contract: instrument types, and which rows are kept."""

from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

from broker.firstock.database import master_contract_db as contract

HEADER = "Exchange,Token,LotSize,TradingSymbol,CompanyName,ISIN,TickSize,FreezeQty\n"


@pytest.fixture
def symbols(tmp_path, monkeypatch):
    """An empty symtoken table of its own, last filled by Firstock."""
    engine = create_engine(f"sqlite:///{tmp_path / 'symbols.db'}", poolclass=NullPool)
    session = scoped_session(sessionmaker(bind=engine))
    contract.SymToken.__table__.create(engine)
    monkeypatch.setattr(contract, "db_session", session)
    monkeypatch.setattr(contract.SymToken, "query", session.query_property())
    monkeypatch.setattr(contract, "get_last_downloaded_broker", lambda: "firstock")
    yield session
    session.remove()


def _index_row(symbol, exchange, stored_type):
    return {
        "symbol": symbol,
        "brsymbol": symbol,
        "name": symbol,
        "exchange": f"{exchange}_INDEX",
        "brexchange": exchange,
        "token": f"9{symbol}",
        "expiry": "",
        "strike": -1,
        "lotsize": 0,
        "instrumenttype": stored_type,
        "tick_size": 0.0,
    }


def _types(df):
    return dict(
        zip(df["symbol"], zip(df["exchange"], df["instrumenttype"], strict=True), strict=True)
    )


def test_nse_shares_of_every_series_and_indices_are_eq(tmp_path):
    (tmp_path / "NSE_symbols.csv").write_text(
        HEADER
        + "NSE,2885,1,RELIANCE-EQ,RELIANCE,INE002A01018,0.1,100\n"
        + "NSE,7759,1,ABAN-BE,ABAN OFFSHORE,INE421A01028,0.01,100\n"
        + "NSE,26009,0,BANKNIFTY,NIFTY BANK,,0,0\n"
    )
    df = contract.process_firstock_nse_data(str(tmp_path))
    assert _types(df) == {
        "RELIANCE": ("NSE", "EQ"),
        "ABAN": ("NSE", "EQ"),
        "BANKNIFTY": ("NSE_INDEX", "EQ"),
    }
    assert list(df["brsymbol"]) == ["RELIANCE-EQ", "ABAN-BE", "BANKNIFTY"]


def test_bse_shares_and_indices_are_eq(tmp_path):
    (tmp_path / "BSE_symbols.csv").write_text(
        HEADER
        + "BSE,500325,1,RELIANCE,RELIANCE,INE002A01018,0.05,100\n"
        + "BSE,1,0,SENSEX,SENSEX,,0,0\n"
    )
    df = contract.process_firstock_bse_data(str(tmp_path))
    assert _types(df) == {"RELIANCE": ("BSE", "EQ"), "SENSEX": ("BSE_INDEX", "EQ")}


def test_indices_from_the_index_list_are_eq(monkeypatch):
    import database.auth_db as auth_db

    reply = {
        "status": "success",
        "data": [
            {"exchange": "NSE", "token": "26000", "tradingSymbol": "Nifty 50", "idxname": "NIFTY"}
        ],
    }
    answer = SimpleNamespace(status_code=200, json=lambda: reply)
    query = SimpleNamespace(
        filter_by=lambda **_: SimpleNamespace(first=lambda: SimpleNamespace(auth="stored"))
    )
    monkeypatch.setattr(auth_db, "Auth", SimpleNamespace(query=query))
    monkeypatch.setattr(auth_db, "decrypt_token", lambda _value: "token")
    monkeypatch.setenv("BROKER_API_KEY", "AB1234_API")
    monkeypatch.setattr(
        contract, "get_httpx_client", lambda: SimpleNamespace(post=lambda *_a, **_k: answer)
    )
    assert _types(contract.fetch_firstock_indices()) == {"NIFTY": ("NSE_INDEX", "EQ")}


@pytest.mark.parametrize("stored_type", ["EQ", "INDEX"])
def test_stored_indices_survive_a_failed_index_list(symbols, stored_type):
    share = _index_row("ABAN", "NSE", "EQ") | {"exchange": "NSE"}
    rows = [_index_row("NIFTY", "NSE", stored_type), _index_row("SENSEX", "BSE", stored_type)]
    contract.replace_symtoken_table([("ALL", pd.DataFrame([share, *rows]))])
    assert _types(contract.get_existing_index_rows()) == {
        "NIFTY": ("NSE_INDEX", "EQ"),
        "SENSEX": ("BSE_INDEX", "EQ"),
    }


@pytest.mark.parametrize("last_broker", ["zerodha", None])
def test_another_brokers_indices_are_not_carried_over(symbols, monkeypatch, last_broker):
    contract.replace_symtoken_table([("ALL", pd.DataFrame([_index_row("NIFTY", "NSE", "EQ")]))])
    monkeypatch.setattr(contract, "get_last_downloaded_broker", lambda: last_broker)
    assert contract.get_existing_index_rows().empty


def test_a_token_used_on_two_exchanges_keeps_both_instruments(symbols):
    share = _index_row("RELIANCE", "NSE", "EQ") | {"exchange": "NSE", "token": 1008}
    index = _index_row("BSE200", "BSE", "EQ") | {"token": "1008"}
    contract.replace_symtoken_table(
        [("NSE", pd.DataFrame([share])), ("BSE", pd.DataFrame([index]))]
    )
    stored = {(row.symbol, row.exchange) for row in contract.SymToken.query.all()}
    assert stored == {("RELIANCE", "NSE"), ("BSE200", "BSE_INDEX")}


def test_an_index_from_both_the_file_and_the_index_list_is_stored_once(symbols):
    from_file = _index_row("NIFTY", "NSE", "EQ") | {"token": 26000}
    from_list = _index_row("NIFTY", "NSE", "EQ") | {"token": "26000"}
    contract.replace_symtoken_table(
        [("NSE", pd.DataFrame([from_file])), ("INDEX", pd.DataFrame([from_list]))]
    )
    assert contract.SymToken.query.count() == 1
