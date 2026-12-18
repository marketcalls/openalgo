"""Nubra master contract: a failed refresh keeps yesterday's symbols, and the
parser follows the shared rules (EQ/FUT/CE/PE types, only -EQ stripped)."""

import pandas as pd
import pytest

import broker.nubra.database.master_contract_db as mcd


def instrument(ref_id, asset, stock_name, exchange="NSE", derivative="STOCK", expiry=None):
    return {
        "ref_id": ref_id,
        "lot_size": 1,
        "tick_size": 5,
        "asset": asset,
        "stock_name": stock_name,
        "exchange": exchange,
        "derivative_type": derivative,
        "option_type": None,
        "expiry": expiry,
        "strike_price": 0,
    }


def row(symbol, token, exchange="NSE"):
    return {
        "symbol": symbol,
        "brsymbol": symbol,
        "name": symbol,
        "exchange": exchange,
        "brexchange": "NSE",
        "token": token,
        "expiry": "",
        "strike": 0.0,
        "lotsize": 1,
        "instrumenttype": "EQ",
        "tick_size": 0.05,
    }


class Response:
    def __init__(self, status_code, refdata):
        self.status_code = status_code
        self.text = ""
        self._refdata = refdata

    def json(self):
        return {"refdata": self._refdata}


class Client:
    """Answers each exchange's refdata URL; ``fail`` and ``empty`` pick the bad ones."""

    def __init__(self, fail=(), empty=()):
        self.fail, self.empty = set(fail), set(empty)

    def get(self, url, headers=None, timeout=None):
        exch = url.rsplit("exchange=", 1)[-1]
        if exch in self.fail:
            return Response(503, [])
        if exch in self.empty:
            return Response(200, [])
        return Response(200, [instrument(1, "X", "X", exch)])


class Socket:
    def __init__(self):
        self.emitted = []

    def emit(self, event, payload):
        self.emitted.append((event, payload))


class FakeAuth:
    name = "user"

    class query:  # noqa: N801 (mimics the model's query attribute)
        @staticmethod
        def filter_by(**_kw):
            class Result:
                @staticmethod
                def first():
                    return FakeAuth()

            return Result


@pytest.fixture
def nubra(monkeypatch, tmp_path):
    mcd.init_db()
    mcd.SymToken.query.delete()
    mcd.db_session.bulk_insert_mappings(
        mcd.SymToken, [row("OLD1", "900001"), row("OLD2", "900002")]
    )
    mcd.db_session.commit()
    socket = Socket()
    monkeypatch.setattr(mcd, "socketio", socket)
    monkeypatch.setattr(mcd, "Auth", FakeAuth)
    monkeypatch.setattr(mcd, "get_auth_token", lambda name: "token")
    monkeypatch.setattr(mcd, "get_httpx_client", lambda: Client())
    monkeypatch.chdir(tmp_path)
    yield socket
    mcd.SymToken.query.delete()
    mcd.db_session.commit()


def symbols():
    return sorted(r.symbol for r in mcd.SymToken.query.all())


@pytest.mark.parametrize("kind", ["fail", "empty"])
def test_a_failed_or_empty_exchange_download_keeps_the_existing_symbols(nubra, monkeypatch, kind):
    monkeypatch.setattr(mcd, "get_httpx_client", lambda: Client(**{kind: {"MCX"}}))

    with pytest.raises(Exception, match="MCX"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]
    assert nubra.emitted[-1][1]["status"] == "error"


def test_a_segment_that_parses_to_no_rows_keeps_the_existing_symbols(nubra, monkeypatch):
    # Every file is non-empty but nothing parses into MCX or the index segments.
    monkeypatch.setattr(mcd, "download_nubra_indexes", lambda path: None)
    monkeypatch.setattr(
        mcd, "process_nubra_indexes", lambda path: pd.DataFrame([row("NIFTY", "n", "NSE_INDEX")])
    )

    with pytest.raises(Exception, match="no usable rows"):
        mcd.master_contract_download()

    assert symbols() == ["OLD1", "OLD2"]


def test_a_failed_insert_rolls_back_to_the_previous_contract(nubra):
    # symbol is NOT NULL, so the second row fails after the delete has run.
    bad = pd.DataFrame([row("NEW", "1"), {**row("x", "2"), "symbol": None}])

    with pytest.raises(Exception):  # noqa: B017, PT011 (any database error)
        mcd.replace_symtoken_table(bad)

    assert symbols() == ["OLD1", "OLD2"]


def test_the_newest_listing_wins_a_duplicate_symbol(nubra):
    mcd.replace_symtoken_table(pd.DataFrame([row("DUP", "9"), row("DUP", "10")]))

    rows = mcd.SymToken.query.all()
    assert [(r.symbol, r.token) for r in rows] == [("DUP", "9")]


def test_only_the_eq_suffix_is_stripped_and_never_into_a_duplicate(tmp_path):
    frame = pd.DataFrame(
        [
            instrument(1, "RELIANCE", "RELIANCE-EQ"),
            instrument(2, "ABC", "ABC-EQ"),
            instrument(3, "ABC", "ABC"),
            instrument(4, "HFCL", "HFCL-BE"),
        ]
    )
    path = tmp_path / "i.json"
    frame.to_json(path, orient="records")

    out = mcd.process_nubra_json(str(path)).set_index("token")

    assert out.loc["1", "symbol"] == "RELIANCE" and out.loc["1", "brsymbol"] == "RELIANCE-EQ"
    assert out.loc["2", "symbol"] == "ABC-EQ"
    assert out.loc["4", "symbol"] == "HFCL-BE"
    assert set(out["instrumenttype"]) == {"EQ"}


def test_indices_are_typed_eq(tmp_path):
    path = tmp_path / "idx.csv"
    pd.DataFrame(
        {
            "EXCHANGE": ["NSE"],
            "INDEX_SYMBOL": ["NIFTY"],
            "ZANSKAR_INDEX_SYMBOL": ["NIFTY"],
            "INDEX_NAME": ["Nifty 50"],
        }
    ).to_csv(path, index=False)

    out = mcd.process_nubra_indexes(str(path))

    assert out["instrumenttype"].tolist() == ["EQ"]
    assert out["exchange"].tolist() == ["NSE_INDEX"]


def test_the_file_order_is_kept_because_the_symbol_search_reads_the_table_in_order(nubra):
    mcd.replace_symtoken_table(
        pd.DataFrame([row("ZED", "5"), row("NIFTY", "NIFTY", "NSE_INDEX"), row("ABC", "7")])
    )

    assert [r.symbol for r in mcd.SymToken.query.order_by(mcd.SymToken.id).all()] == [
        "ZED",
        "NIFTY",
        "ABC",
    ]


def test_a_refresh_lists_the_indices_first_with_the_shortest_symbol_first(nubra, monkeypatch):
    index = lambda s: {**row(s, s, "NSE_INDEX"), "name": s}  # noqa: E731
    monkeypatch.setattr(mcd, "download_nubra_instruments", lambda path: None)
    monkeypatch.setattr(mcd, "download_nubra_indexes", lambda path: None)
    monkeypatch.setattr(mcd, "delete_nubra_temp_data", lambda path: None)
    monkeypatch.setattr(
        mcd,
        "process_nubra_json",
        lambda path: pd.DataFrame(
            [
                row("NIFTYCASE", "11"),
                row("TCS", "12", "BSE"),
                row("NIFTYFUT", "13", "NFO"),
                row("CRUDE", "14", "MCX"),
            ]
        ),
    )
    monkeypatch.setattr(
        mcd,
        "process_nubra_indexes",
        lambda path: pd.DataFrame(
            [index("NIFTYMFG"), index("NIFTY"), {**index("SENSEX"), "exchange": "BSE_INDEX"}]
        ),
    )

    mcd.master_contract_download()

    names = [r.symbol for r in mcd.SymToken.query.order_by(mcd.SymToken.id).all()]
    assert names[:3] == ["NIFTY", "SENSEX", "NIFTYMFG"]
    assert names[3:] == ["NIFTYCASE", "TCS", "NIFTYFUT", "CRUDE"]
