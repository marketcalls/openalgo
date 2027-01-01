"""Regression tests for Alice Blue BFO master-contract symbol formatting."""

from pathlib import Path

from broker.aliceblue.database.master_contract_db import process_aliceblue_bfo_csv

BFO_HEADER = (
    "Exch,Exchange Segment,Symbol,Token,Instrument Type,Option Type,"
    "Strike Price,Instrument Name,Formatted Ins Name,Trading Symbol,"
    "Expiry Date,Lot Size,Tick Size\n"
)


def test_bfo_futures_and_options_use_openalgo_symbol_format(tmp_path: Path) -> None:
    """BFO symbols must follow [Base][DDMMMYY]FUT and [Base][DDMMMYY][Strike][CE/PE]."""
    csv_text = (
        BFO_HEADER
        + "BFO,bse_fo,SENSEX,11001,IF,,0.0,BSX,SENSEX 31st DEC FUT,SENSEX26DECFUT,2026-12-31,20,0.05\n"
        + "BFO,bse_fo,BANKEX,11002,SF,,0.0,BKX,BANKEX 31st DEC FUT,BANKEX26DECFUT,2026-12-31,30,0.05\n"
        + "BFO,bse_fo,SENSEX,11003,IO,CE,78200.0,BSX,SENSEX 7th JAN 27 78200 CE,SENSEX2710778200CE,2027-01-07,20,0.05\n"
        + "BFO,bse_fo,SENSEX,11004,IO,PE,78200.5,BSX,SENSEX 7th JAN 27 78200.5 PE,SENSEX2710778200.5PE,2027-01-07,20,0.05\n"
    )
    (tmp_path / "BFO.csv").write_text(csv_text, encoding="utf-8")

    result = process_aliceblue_bfo_csv(str(tmp_path))

    assert list(result["symbol"]) == [
        "SENSEX31DEC26FUT",
        "BANKEX31DEC26FUT",
        "SENSEX07JAN2778200CE",
        "SENSEX07JAN2778200.5PE",
    ]
    assert list(result["brsymbol"]) == [
        "SENSEX26DECFUT",
        "BANKEX26DECFUT",
        "SENSEX2710778200CE",
        "SENSEX2710778200.5PE",
    ]
    assert list(result["expiry"]) == [
        "31-DEC-26",
        "31-DEC-26",
        "07-JAN-27",
        "07-JAN-27",
    ]
    assert list(result["instrumenttype"]) == ["FUT", "FUT", "CE", "PE"]
    assert list(result["token"]) == ["11001", "11002", "11003", "11004"]


def test_bfo_missing_expiry_uses_noexp_placeholder(tmp_path: Path) -> None:
    """Invalid or missing expiry dates produce NOEXP without crashing."""
    csv_text = (
        BFO_HEADER
        + "BFO,bse_fo,SENSEX,11005,IO,CE,78000.0,BSX,SENSEX BAD CE,SENSEXBADCE,,20,0.05\n"
    )
    (tmp_path / "BFO.csv").write_text(csv_text, encoding="utf-8")

    result = process_aliceblue_bfo_csv(str(tmp_path))

    assert list(result["symbol"]) == ["SENSEXNOEXP78000CE"]
    assert result["expiry"].isna().all()
