"""A failed Shoonya refresh must leave the existing symbols alone.

download_and_unzip_shoonya_data() caught and logged every per-file failure
and returned normally, and master_contract_download() then emptied symtoken
and loaded what had arrived. A failed download left the instance without
that segment's symbols, or with none at all once processing failed on the
missing file, and the shared caller recorded the run as a success
(issue #2099).

The network and the Shoonya parsers are replaced; the symtoken table is the
test database from conftest, so the keep-or-replace outcome is checked on
real rows.
"""

import io
import zipfile

import pandas as pd
import pytest

import broker.shoonya.database.master_contract_db as mcd

PROCESSORS = (
    "process_shoonya_nse_data",
    "process_shoonya_bse_data",
    "process_shoonya_nfo_data",
    "process_shoonya_cds_data",
    "process_shoonya_mcx_data",
    "process_shoonya_bfo_data",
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
    """A requests.get that answers every Shoonya URL except those named."""
    urls = {url: key for key, url in mcd.shoonya_urls.items()}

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
def shoonya(monkeypatch, tmp_path):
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


def test_one_failed_file_keeps_every_existing_symbol(shoonya, monkeypatch):
    monkeypatch.setattr(mcd.requests, "get", serve(fail={"MCX"}))

    with pytest.raises(RuntimeError, match="MCX"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]
    assert shoonya.emitted[-1][1]["status"] == "error"
    assert "existing symbols were kept" in shoonya.emitted[-1][1]["message"]


def test_a_file_that_is_not_a_zip_keeps_them(shoonya, monkeypatch):
    monkeypatch.setattr(mcd.requests, "get", serve(corrupt={"NFO"}))

    with pytest.raises(RuntimeError, match="NFO"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_network_error_keeps_them(shoonya, monkeypatch):
    def down(url, timeout=None):
        raise ConnectionError("network unreachable")

    monkeypatch.setattr(mcd.requests, "get", down)

    with pytest.raises(RuntimeError):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_file_that_fails_to_parse_keeps_them(shoonya, monkeypatch):
    def broken(path):
        raise KeyError("TradingSymbol")

    monkeypatch.setattr(mcd, "process_shoonya_cds_data", broken)

    with pytest.raises(KeyError):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_file_with_no_rows_keeps_them(shoonya, monkeypatch):
    monkeypatch.setattr(mcd, "process_shoonya_bse_data", lambda path: pd.DataFrame())

    with pytest.raises(RuntimeError, match="BSE"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_failed_insert_rolls_back_to_the_old_symbols(shoonya, monkeypatch):
    def fail_insert(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(mcd.db_session, "bulk_insert_mappings", fail_insert)

    with pytest.raises(RuntimeError, match="disk full"):
        mcd.master_contract_download()

    monkeypatch.undo()
    assert symbols() == ["OLD1", "OLD2"]


def test_a_good_refresh_still_replaces_the_table(shoonya):
    """The guard must not stop the normal path from refreshing symbols."""
    mcd.master_contract_download()

    assert symbols() == [f"NEW{i}" for i in range(6)]
    assert shoonya.emitted[-1][1]["status"] == "success"


def test_the_same_token_on_two_exchanges_keeps_both_rows(shoonya, monkeypatch):
    """Dedup is per (token, exchange), as the old per-segment inserts were."""
    monkeypatch.setattr(
        mcd, "process_shoonya_bse_data", lambda path: pd.DataFrame([row("BSEROW", "100", "BSE")])
    )

    mcd.master_contract_download()

    assert "BSEROW" in symbols() and "NEW0" in symbols()


def test_files_stay_out_of_the_shared_tmp_folder(shoonya, tmp_path):
    """Zebu and TradeSmart write files with the same names into tmp/."""
    (tmp_path / "tmp").mkdir()
    other = tmp_path / "tmp" / "NSE_symbols.txt"
    other.write_text("another broker's file")

    mcd.master_contract_download()

    assert other.read_text() == "another broker's file"


BFO_HEADER = "Exchange,Token,LotSize,Symbol,TradingSymbol,Expiry,Instrument,OptionType,StrikePrice,TickSize,\n"


def test_bfo_names_keep_their_digits_and_punctuation(tmp_path):
    (tmp_path / "BFO_symbols.txt").write_text(
        BFO_HEADER + "BFO,1138868,75,SX50FUT,SENSEX5026DECFUT,31-DEC-2026,FUTIDX,XX,0,0.05,\n"
        "BFO,1145756,20,BSXFUT,SENSEX26DECFUT,31-DEC-2026,FUTIDX,XX,0,0.05,\n"
        "BFO,844501,75,SX50OPT,SENSEX5027JAN28400PE,28-JAN-2027,OPTIDX,PE,28400,0.05,\n"
        "BFO,1,20,BSXOPT,SENSEX2710781500CE,07-JAN-2027,OPTIDX,CE,81500,0.05,\n"
        "BFO,2,200,MNMLFUT,M&M26DECFUT,31-DEC-2026,FUTSTK,XX,0,0.05,\n"
        "BFO,3,500,ONWLOPT,360ONE26DEC1000CE,31-DEC-2026,OPTSTK,CE,1000,0.05,\n"
    )
    df = mcd.process_shoonya_bfo_data(str(tmp_path))
    assert list(zip(df["symbol"], df["name"], df["lotsize"], strict=True)) == [
        ("SENSEX5031DEC26FUT", "SENSEX50", 75),
        ("SENSEX31DEC26FUT", "SENSEX", 20),
        ("SENSEX5028JAN2728400PE", "SENSEX50", 75),
        ("SENSEX07JAN2781500CE", "SENSEX", 20),
        ("M&M31DEC26FUT", "M&M", 200),
        ("360ONE31DEC261000CE", "360ONE", 500),
    ]


def test_cash_tick_sizes_are_already_in_rupees(tmp_path):
    header = "Exchange,Token,LotSize,Symbol,TradingSymbol,Instrument,TickSize,\n"
    (tmp_path / "NSE_symbols.txt").write_text(header + "NSE,2885,1,RELIANCE,RELIANCE-EQ,EQ,0.1,\n")
    (tmp_path / "BSE_symbols.txt").write_text(header + "BSE,500325,1,RELIANCE,RELIANCE,A,0.05,\n")
    assert mcd.process_shoonya_nse_data(str(tmp_path))["tick_size"].iloc[0] == 0.1
    assert mcd.process_shoonya_bse_data(str(tmp_path))["tick_size"].iloc[0] == 0.05
