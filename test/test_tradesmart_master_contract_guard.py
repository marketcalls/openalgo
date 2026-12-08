"""A failed TradeSmart refresh must leave the existing symbols alone and say so.

The symtoken delete was committed before any exchange file was processed,
download errors were only logged, and a failed insert was rolled back and
swallowed. One missing or unreadable file left symtoken empty or partly
refilled, and the error was emitted and swallowed, so the shared caller
recorded the run as a success.

The network and the TradeSmart parsers are replaced; the symtoken table is the
test database from conftest, so the keep-or-replace outcome is checked on real
rows.
"""

import io
import zipfile

import pandas as pd
import pytest

import broker.tradesmart.database.master_contract_db as mcd

PROCESSORS = (
    "process_tradesmart_nse_data",
    "process_tradesmart_bse_data",
    "process_tradesmart_nfo_data",
    "process_tradesmart_cds_data",
    "process_tradesmart_mcx_data",
    "process_tradesmart_bfo_data",
)


def row(symbol, token, exchange="NSE"):
    return {
        "symbol": symbol,
        "brsymbol": symbol,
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


def zipped(name):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(name, "Exchange,Token\nNSE,1\n")
    return buffer.getvalue()


class Response:
    def __init__(self, status_code, content=b""):
        self.status_code = status_code
        self.content = content


def serve(fail=(), corrupt=()):
    """A requests.get that answers every TradeSmart URL except those named."""
    urls = {url: key for key, url in mcd.tradesmart_urls.items()}

    def get(url, timeout=None):
        key = urls[url]
        if key in fail:
            return Response(503)
        if key in corrupt:
            return Response(200, b"<html>not a zip</html>")
        return Response(200, zipped(f"{key}_symbols.txt"))

    return get


class Socket:
    def __init__(self):
        self.emitted = []

    def emit(self, event, payload):
        self.emitted.append((event, payload))
        return payload


@pytest.fixture
def tradesmart(monkeypatch, tmp_path):
    mcd.init_db()
    mcd.SymToken.query.delete()
    mcd.db_session.bulk_insert_mappings(
        mcd.SymToken, [row("OLD1", "900001"), row("OLD2", "900002")]
    )
    mcd.db_session.commit()

    socket = Socket()
    monkeypatch.setattr(mcd, "socketio", socket)
    monkeypatch.setattr(mcd.requests, "get", serve())
    for i, name in enumerate(PROCESSORS):
        frame = pd.DataFrame([row(f"NEW{i}", str(100 + i))])
        monkeypatch.setattr(mcd, name, lambda path, frame=frame: frame.copy())
    monkeypatch.chdir(tmp_path)

    yield socket

    mcd.SymToken.query.delete()
    mcd.db_session.commit()


def symbols():
    return sorted(r.symbol for r in mcd.SymToken.query.all())


def test_one_failed_file_keeps_every_existing_symbol(tradesmart, monkeypatch):
    monkeypatch.setattr(mcd.requests, "get", serve(fail={"MCX"}))

    with pytest.raises(RuntimeError, match="MCX"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]
    assert tradesmart.emitted[-1][1]["status"] == "error"
    assert "existing symbols were kept" in tradesmart.emitted[-1][1]["message"]


def test_a_file_that_is_not_a_zip_keeps_them(tradesmart, monkeypatch):
    monkeypatch.setattr(mcd.requests, "get", serve(corrupt={"NFO"}))

    with pytest.raises(RuntimeError, match="NFO"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_file_that_fails_to_parse_keeps_them(tradesmart, monkeypatch):
    def broken(path):
        raise KeyError("TradingSymbol")

    monkeypatch.setattr(mcd, "process_tradesmart_cds_data", broken)

    with pytest.raises(KeyError):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_file_with_no_rows_keeps_them(tradesmart, monkeypatch):
    monkeypatch.setattr(mcd, "process_tradesmart_bse_data", lambda path: pd.DataFrame())

    with pytest.raises(RuntimeError, match="BSE"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_failed_insert_rolls_back_to_the_old_symbols(tradesmart, monkeypatch):
    def fail_insert(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(mcd.db_session, "bulk_insert_mappings", fail_insert)

    with pytest.raises(RuntimeError, match="disk full"):
        mcd.master_contract_download()

    monkeypatch.undo()
    assert symbols() == ["OLD1", "OLD2"]


def test_a_good_refresh_still_replaces_the_table(tradesmart):
    mcd.master_contract_download()

    assert symbols() == [f"NEW{i}" for i in range(6)]
    assert tradesmart.emitted[-1][1]["status"] == "success"


def test_the_same_token_on_two_exchanges_keeps_both_rows(tradesmart, monkeypatch):
    monkeypatch.setattr(
        mcd,
        "process_tradesmart_bse_data",
        lambda path: pd.DataFrame([row("BSEROW", "100", "BSE")]),
    )

    mcd.master_contract_download()

    assert "BSEROW" in symbols() and "NEW0" in symbols()
