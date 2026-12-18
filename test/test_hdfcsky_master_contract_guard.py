"""A failed HDFC Sky refresh must leave the existing symbols alone and say so.

The symtoken delete was committed before the insert, and a failed insert was
rolled back and swallowed, so the table was left empty while the download
reported success. Any other failure was emitted and swallowed too, so the
shared caller recorded the run as a success.

The download and the parser are replaced; the symtoken table is the test
database from conftest, so the keep-or-replace outcome is checked on real rows.
"""

import pandas as pd
import pytest

import broker.hdfcsky.database.master_contract_db as mcd


def row(symbol, token, exchange="NSE"):
    return {
        "symbol": symbol,
        "brsymbol": f"{symbol}-EQ",
        "name": symbol,
        "exchange": exchange,
        "brexchange": exchange,
        "token": token,
        "expiry": "",
        "strike": -1.0,
        "lotsize": 1,
        "instrumenttype": "EQ",
        "tick_size": 0.05,
    }


class Socket:
    def __init__(self):
        self.emitted = []

    def emit(self, event, payload):
        self.emitted.append((event, payload))
        return payload


@pytest.fixture
def hdfcsky(monkeypatch):
    mcd.init_db()
    mcd.SymToken.query.delete()
    mcd.db_session.bulk_insert_mappings(
        mcd.SymToken, [row("OLD1", "900001"), row("OLD2", "900002")]
    )
    mcd.db_session.commit()

    socket = Socket()
    monkeypatch.setattr(mcd, "socketio", socket)
    monkeypatch.setattr(mcd, "download_security_master", lambda: pd.DataFrame())
    fresh = pd.DataFrame([row("NEW1", "100"), row("NEW2", "101", "BSE")])
    monkeypatch.setattr(mcd, "process_security_master", lambda raw: fresh.copy())

    yield socket

    mcd.SymToken.query.delete()
    mcd.db_session.commit()


def symbols():
    return sorted(r.symbol for r in mcd.SymToken.query.all())


def test_a_failed_insert_rolls_back_to_the_old_symbols(hdfcsky, monkeypatch):
    def fail_insert(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(mcd.db_session, "bulk_insert_mappings", fail_insert)

    with pytest.raises(RuntimeError, match="disk full"):
        mcd.master_contract_download()

    monkeypatch.undo()
    assert symbols() == ["OLD1", "OLD2"]
    assert hdfcsky.emitted[-1][1]["status"] == "error"


def test_a_failed_download_keeps_them_and_raises(hdfcsky, monkeypatch):
    def down():
        raise ConnectionError("network unreachable")

    monkeypatch.setattr(mcd, "download_security_master", down)

    with pytest.raises(ConnectionError):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]
    assert hdfcsky.emitted[-1][1]["status"] == "error"


def test_a_master_with_no_rows_keeps_them(hdfcsky, monkeypatch):
    monkeypatch.setattr(mcd, "process_security_master", lambda raw: pd.DataFrame())

    with pytest.raises(RuntimeError, match="existing symbols were kept"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_good_refresh_still_replaces_the_table(hdfcsky):
    mcd.master_contract_download()

    assert symbols() == ["NEW1", "NEW2"]
    assert hdfcsky.emitted[-1][1]["status"] == "success"
