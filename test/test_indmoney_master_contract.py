"""IndMoney master contract: unique NSE symbols and OpenAlgo instrument types."""

import pandas as pd

from broker.indmoney.database.master_contract_db import suffix_shared_nse_series


def _rows(*rows):
    return pd.DataFrame(
        [
            {"symbol": s, "token": t, "SERIES": ser, "exchange": ex, "instrumenttype": "EQ"}
            for s, t, ser, ex in rows
        ]
    )


def test_share_keeps_symbol_debt_rows_get_series_suffix():
    df = _rows(
        ("MOTHERSON", "4204", "EQ", "NSE"),
        ("MOTHERSON", "25510", "D1", "NSE"),
        ("ELECTCAST", "928", "EQ", "NSE"),
        ("ELECTCAST", "18116", "W1", "NSE"),
    )
    assert suffix_shared_nse_series(df) == 2
    assert dict(zip(df.token, df.symbol, strict=True)) == {
        "4204": "MOTHERSON",
        "25510": "MOTHERSON-D1",
        "928": "ELECTCAST",
        "18116": "ELECTCAST-W1",
    }


def test_rows_with_no_share_each_get_their_series():
    df = _rows(("IMC1", "14219", "N1", "NSE"), ("IMC1", "14224", "N2", "NSE"))
    suffix_shared_nse_series(df)
    assert sorted(df.symbol) == ["IMC1-N1", "IMC1-N2"]


def test_unshared_symbols_and_twice_listed_tokens_are_left_alone():
    df = _rows(
        ("79TS44", "1", "SG", "NSE"),  # debt row with a name of its own
        ("703RJ36", "2248", "SG", "NSE"),  # one instrument listed twice
        ("703RJ36", "2248", "SG", "NSE"),
        ("HFCL", "21951", "BE", "NSE"),
        ("MOTHERSON", "517334", "A", "BSE"),  # BSE groups are not NSE series
        ("MOTHERSON", "999", "B", "BSE"),
    )
    assert suffix_shared_nse_series(df) == 0
    assert list(df.symbol) == ["79TS44", "703RJ36", "703RJ36", "HFCL", "MOTHERSON", "MOTHERSON"]


def test_index_rows_are_eq_on_the_index_exchanges():
    from broker.indmoney.database.master_contract_db import assign_values

    nifty = {"EXCH": "NSE", "SEGMENT": "NIFTY 50", "INSTRUMENT_NAME": "INDEX"}
    sensex = {"EXCH": "BSE", "SEGMENT": "SENSEX", "INSTRUMENT_NAME": "INDEX"}
    assert assign_values(nifty, "index") == ("NSE_INDEX", "NSE", "EQ")
    assert assign_values(sensex, "index") == ("BSE_INDEX", "BSE", "EQ")


def test_index_display_names_become_openalgo_symbols():
    from broker.indmoney.database.master_contract_db import canonical_index_symbol as c

    assert c("NIFTY 50") == "NIFTY"
    assert c("Nifty Auto") == "NIFTYAUTO"  # folded
    assert c("Nifty Midcap 150") == "NIFTYMIDCAP150"
    assert c("Nifty Private Bank") == "NIFTYPVTBANK"  # renamed
    assert c("S&P BSE 500") == "BSE500"
    assert c("BSE Mid-Cap") == "BSEMIDCAP"
    assert c("S&P BSE OIL & GAS") == "BSEOIL&GAS"
    assert c("S&P BSE SENSEX 50") == "SENSEX50"
    assert c("SENSEX") == "SENSEX"
