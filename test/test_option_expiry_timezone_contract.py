"""
Guards the timezone contract of the option-expiry helpers.

`parse_option_symbol` returns a naive datetime that every caller reads as IST,
and several of them compare it against naive timestamps of their own. Making it
timezone-aware breaks those comparisons: `iv_chart_service` raises
"can't compare offset-naive and offset-aware datetimes" outright, while
`vol_surface_service` swallows the same TypeError in a broad except and silently
reports a days-to-expiry of 0.

`get_expiry_datetime` is the opposite: it must stay aware, because
`option_chain_service` converts it to an epoch for the browser.
"""

import os
import sys
from datetime import datetime
from pathlib import Path

os.environ.setdefault("API_KEY_PEPPER", "test-pepper-value-at-least-32-chars")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

from services.iv_chart_service import calculate_time_to_expiry_at  # noqa: E402
from services.option_greeks_service import (  # noqa: E402
    calculate_time_to_expiry,
    get_exchange_expiry_time,
    get_expiry_datetime,
    parse_option_symbol,
)

SYMBOL = "NIFTY11AUG2624600CE"


def test_parse_option_symbol_returns_naive_expiry():
    _, expiry, _, _ = parse_option_symbol(SYMBOL, "NFO")
    assert expiry.tzinfo is None, "callers compare this against naive datetimes"
    # 11AUG26 falls in the 2026-08-03..2026-12-06 CAS window (15:40 close).
    assert expiry == datetime(2026, 8, 11, 15, 40)


def test_parse_option_symbols_with_punctuation_and_digits_in_underlying():
    cases = [
        ("M&M27OCT262800CE", "M&M", datetime(2026, 10, 27), 2800.0, "CE"),
        ("GVT&D27OCT264200PE", "GVT&D", datetime(2026, 10, 27), 4200.0, "PE"),
        ("NAM-INDIA27OCT261040CE", "NAM-INDIA", datetime(2026, 10, 27), 1040.0, "CE"),
        ("BAJAJ-AUTO27OCT2610000CE", "BAJAJ-AUTO", datetime(2026, 10, 27), 10000.0, "CE"),
        ("360ONE27OCT261040CE", "360ONE", datetime(2026, 10, 27), 1040.0, "CE"),
        ("NIFTY28NOV2424000CE", "NIFTY", datetime(2024, 11, 28), 24000.0, "CE"),
        ("SENSEX28NOV24100000PE", "SENSEX", datetime(2024, 11, 28), 100000.0, "PE"),
        ("USDINR28NOV2483.50CE", "USDINR", datetime(2024, 11, 28), 83.5, "CE"),
    ]

    for symbol, expected_underlying, expected_expiry, expected_strike, expected_type in cases:
        underlying, expiry, strike, option_type = parse_option_symbol(symbol, "NFO")
        assert underlying == expected_underlying
        assert expiry.date() == expected_expiry.date()
        assert strike == expected_strike
        assert option_type == expected_type


def test_parse_option_symbol_rejects_trailing_newline():
    with pytest.raises(ValueError, match="Invalid option symbol format"):
        parse_option_symbol(f"{SYMBOL}\n", "NFO")


def test_expiry_compares_against_a_naive_datetime():
    """The vol_surface_service pattern, which fails silently when this breaks."""
    _, expiry, _, _ = parse_option_symbol(SYMBOL, "NFO")
    delta = expiry - datetime(2026, 8, 10, 9, 20)
    assert delta.total_seconds() > 0


def test_expiry_compares_against_a_pandas_candle_timestamp():
    """The iv_chart_service path that raised on the /ivchart page."""
    _, expiry, _, _ = parse_option_symbol(SYMBOL, "NFO")
    years, days = calculate_time_to_expiry_at(pd.Timestamp("2026-08-10 09:20:00"), expiry)
    assert years > 0
    assert 1.0 < days < 2.0


def test_expiry_at_or_after_the_candle_is_worthless_not_an_error():
    _, expiry, _, _ = parse_option_symbol(SYMBOL, "NFO")
    assert calculate_time_to_expiry_at(pd.Timestamp("2026-08-11 15:40:00"), expiry) == (0.0, 0.0)
    assert calculate_time_to_expiry_at(pd.Timestamp("2026-08-12 09:20:00"), expiry) == (0.0, 0.0)


def test_get_expiry_datetime_stays_timezone_aware():
    """option_chain_service turns this into an epoch, which needs an offset."""
    aware = get_expiry_datetime("11AUG26", "NFO")
    assert aware.tzinfo is not None
    assert aware.utcoffset().total_seconds() == 5.5 * 3600
    assert int(aware.timestamp()) == 1786443000


def test_naive_and_aware_expiries_agree_on_tenor():
    """calculate_time_to_expiry localizes the naive form, so both paths match."""
    _, naive_expiry, _, _ = parse_option_symbol(SYMBOL, "NFO")
    aware_expiry = get_expiry_datetime("11AUG26", "NFO")

    naive_years, _ = calculate_time_to_expiry(naive_expiry)
    aware_years, _ = calculate_time_to_expiry(aware_expiry)
    assert abs(naive_years - aware_years) < 1e-9


def test_exchange_expiry_times_are_shared_by_both_helpers():
    """One source of truth, so the chain and the Greeks cannot disagree."""
    assert get_exchange_expiry_time("NFO") == (15, 45)
    assert get_exchange_expiry_time("BFO") == (15, 45)
    assert get_exchange_expiry_time("CDS") == (12, 30)
    assert get_exchange_expiry_time("MCX") == (23, 30)
    assert get_exchange_expiry_time("NFO", "19:00") == (19, 0)

    for exchange, (hour, minute) in (("NFO", (15, 40)), ("CDS", (12, 30)), ("MCX", (23, 30))):
        _, parsed, _, _ = parse_option_symbol(SYMBOL, exchange)
        assert (parsed.hour, parsed.minute) == (hour, minute)
        built = get_expiry_datetime("11AUG26", exchange, underlying="NIFTY")
        assert (built.hour, built.minute) == (hour, minute)


def test_sebi_fo_expiry_time_regimes_for_index_and_stock():
    """Verify NFO/BFO expiry cut-offs across all three SEBI timing regimes."""
    from services.gamma_density_service import _expiry_datetime

    # Pre-CAS (< 2026-08-03): 15:30 for both index and stock
    assert get_exchange_expiry_time("NFO", expiry_date="28JUL26", underlying="NIFTY") == (15, 30)
    assert get_exchange_expiry_time("NFO", expiry_date="28JUL26", underlying="RELIANCE") == (15, 30)

    # CAS window (2026-08-03 to 2026-12-06): 15:40 for both index and stock
    assert get_exchange_expiry_time("NFO", expiry_date="01DEC26", underlying="NIFTY") == (15, 40)
    assert get_exchange_expiry_time("BFO", expiry_date="04DEC26", underlying="SENSEX") == (15, 40)
    assert get_exchange_expiry_time("NFO", expiry_date="26NOV26", underlying="RELIANCE") == (15, 40)

    # Post-7-Dec-2026 (>= 2026-12-07): 15:30 for index series, 15:45 for stock series
    for ex, idx_sym, stk_sym in (
        ("NFO", "NIFTY08DEC2624500CE", "RELIANCE31DEC261300CE"),
        ("BFO", "SENSEX11DEC2680000PE", "INFY31DEC261900CE"),
    ):
        idx_under = "NIFTY" if ex == "NFO" else "SENSEX"
        stk_under = "RELIANCE" if ex == "NFO" else "INFY"
        idx_code = "08DEC26" if ex == "NFO" else "11DEC26"

        _, parsed_idx, _, _ = parse_option_symbol(idx_sym, ex)
        assert (parsed_idx.hour, parsed_idx.minute) == (15, 30)
        aware_idx = get_expiry_datetime(idx_code, ex, underlying=idx_under)
        assert (aware_idx.hour, aware_idx.minute) == (15, 30)
        gd_idx = _expiry_datetime(idx_code, ex, underlying=idx_under)
        assert (gd_idx.hour, gd_idx.minute) == (15, 30)

        _, parsed_stk, _, _ = parse_option_symbol(stk_sym, ex)
        assert (parsed_stk.hour, parsed_stk.minute) == (15, 45)
        aware_stk = get_expiry_datetime("31DEC26", ex, underlying=stk_under)
        assert (aware_stk.hour, aware_stk.minute) == (15, 45)
        gd_stk = _expiry_datetime("31DEC26", ex, underlying=stk_under)
        assert (gd_stk.hour, gd_stk.minute) == (15, 45)
