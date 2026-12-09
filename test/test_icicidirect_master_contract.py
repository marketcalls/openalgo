"""ICICI Direct master contract: how the Breeze scrip masters become symbols."""

from pathlib import Path

import pytest

from broker.icicidirect.database import master_contract_db as master

FIXTURES = Path(__file__).parent / "fixtures" / "icicidirect"


@pytest.fixture
def equity_rows():
    return master.parse_equity(FIXTURES / "NSEScripMaster.txt")


@pytest.fixture
def derivative_rows():
    return master.parse_derivatives(FIXTURES / "FONSEScripMaster.txt")


def test_equity_symbol_is_the_nse_code_and_brsymbol_is_the_breeze_code(equity_rows):
    row = equity_rows[equity_rows["symbol"] == "ALFALAVAL"].iloc[0]
    assert row["brsymbol"] == "ALFLAV"
    assert row["exchange"] == "NSE"
    assert row["instrumenttype"] == "EQ"
    assert row["tick_size"] == pytest.approx(0.05)


def test_equity_keeps_be_series_and_drops_government_and_codeless_rows(equity_rows):
    assert set(equity_rows["symbol"]) == {"ALFALAVAL", "ACROPETAL"}


def test_derivatives_are_named_in_openalgo_form(derivative_rows):
    assert set(derivative_rows["symbol"]) == {
        "SUZLON23FEB27FUT",
        "BANKNIFTY29DEC2669400CE",
        "BANKNIFTY29DEC2669400PE",
        "BANKNIFTY29DEC26FUT",
    }


def test_index_option_keeps_breeze_code_and_expiry_in_master_form(derivative_rows):
    row = derivative_rows[derivative_rows["symbol"] == "BANKNIFTY29DEC2669400CE"].iloc[0]
    assert row["brsymbol"] == "CNXBAN"
    assert row["expiry"] == "29-DEC-26"
    assert row["strike"] == pytest.approx(69400.0)
    assert row["instrumenttype"] == "CE"
    assert row["lotsize"] == 30


def test_index_outside_the_explicit_map_is_not_offered(derivative_rows):
    # NIFTY FPI 150 is not in INDEX_BASES, so it is not guessed at and not offered.
    assert not derivative_rows["brsymbol"].isin(["NFPI"]).any()


def test_option_with_unreadable_expiry_or_zero_strike_is_skipped(derivative_rows):
    assert not derivative_rows["brsymbol"].isin(["BADDATE", "NOSTRIKE"]).any()


def test_failed_download_does_not_replace_the_symbol_table(monkeypatch, tmp_path):
    monkeypatch.setattr(master, "TEMP_DIR", tmp_path / "icicidirect")
    monkeypatch.setattr(master.socketio, "emit", lambda *args, **kwargs: None)

    def unreachable(target: Path) -> None:
        raise RuntimeError(master._DOWNLOAD_FAILED)

    swapped = []
    monkeypatch.setattr(master, "_download_security_master", unreachable)
    monkeypatch.setattr(master, "replace_symtoken_table", lambda frames: swapped.append(frames))

    with pytest.raises(RuntimeError):
        master.master_contract_download()
    assert swapped == []


def test_unreadable_symbol_file_does_not_replace_the_symbol_table(monkeypatch, tmp_path):
    monkeypatch.setattr(master, "TEMP_DIR", tmp_path / "icicidirect")
    monkeypatch.setattr(master.socketio, "emit", lambda *args, **kwargs: None)

    def fetch_with_empty_equity(target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        (target / master.EQUITY_FILE).write_text('"Token"\n', encoding="utf-8")
        (target / master.DERIVATIVE_FILE).write_text('"Token"\n', encoding="utf-8")

    swapped = []
    monkeypatch.setattr(master, "_download_security_master", fetch_with_empty_equity)
    monkeypatch.setattr(master, "replace_symtoken_table", lambda frames: swapped.append(frames))

    with pytest.raises(RuntimeError) as refused:
        master.master_contract_download()
    assert swapped == []
    assert str(refused.value) == master._READ_FAILED


def test_failed_download_tells_the_trader_what_to_do(monkeypatch, tmp_path):
    sent: list[dict] = []
    monkeypatch.setattr(master, "TEMP_DIR", tmp_path / "icicidirect")
    monkeypatch.setattr(master.socketio, "emit", lambda event, payload: sent.append(payload))

    def unreachable(target: Path) -> None:
        raise RuntimeError(master._DOWNLOAD_FAILED)

    monkeypatch.setattr(master, "_download_security_master", unreachable)
    with pytest.raises(RuntimeError):
        master.master_contract_download()
    assert sent == [{"status": "error", "message": master._DOWNLOAD_FAILED}]
    assert "Your existing symbols were kept" in master._DOWNLOAD_FAILED
