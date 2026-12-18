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
from datetime import UTC, date, datetime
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
    assert expiry == datetime(2026, 8, 11, 15, 30)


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
    assert calculate_time_to_expiry_at(pd.Timestamp("2026-08-11 15:30:00"), expiry) == (0.0, 0.0)
    assert calculate_time_to_expiry_at(pd.Timestamp("2026-08-12 09:20:00"), expiry) == (0.0, 0.0)


def test_get_expiry_datetime_stays_timezone_aware():
    """option_chain_service turns this into an epoch, which needs an offset."""
    aware = get_expiry_datetime("11AUG26", "NFO")
    assert aware.tzinfo is not None
    assert aware.utcoffset().total_seconds() == 5.5 * 3600
    assert int(aware.timestamp()) == 1786442400


def test_naive_and_aware_expiries_agree_on_tenor():
    """calculate_time_to_expiry localizes the naive form, so both paths match."""
    _, naive_expiry, _, _ = parse_option_symbol(SYMBOL, "NFO")
    aware_expiry = get_expiry_datetime("11AUG26", "NFO")

    naive_years, _ = calculate_time_to_expiry(naive_expiry)
    aware_years, _ = calculate_time_to_expiry(aware_expiry)
    assert abs(naive_years - aware_years) < 1e-9


def test_exchange_expiry_times_are_shared_by_both_helpers():
    """One source of truth, so the chain and the Greeks cannot disagree."""
    expiry_day = date(2026, 8, 11)
    assert get_exchange_expiry_time("NFO", expiry_date=expiry_day) == (15, 30)
    assert get_exchange_expiry_time("BFO", expiry_date=expiry_day) == (15, 30)
    assert get_exchange_expiry_time("CDS", expiry_date=expiry_day) == (12, 30)
    assert get_exchange_expiry_time("NFO", "19:00", expiry_date=expiry_day) == (19, 0)

    for exchange, (hour, minute) in (("NFO", (15, 30)), ("CDS", (12, 30))):
        _, parsed, _, _ = parse_option_symbol(SYMBOL, exchange)
        assert (parsed.hour, parsed.minute) == (hour, minute)
        built = get_expiry_datetime("11AUG26", exchange)
        assert (built.hour, built.minute) == (hour, minute)


@pytest.mark.parametrize("exchange", ["CDS", "BCD"])
def test_a_currency_option_on_either_exchange_stops_at_1230(exchange):
    assert get_exchange_expiry_time(exchange, expiry_date=date(2026, 12, 29)) == (12, 30)
    built = get_expiry_datetime("29DEC26", exchange)
    assert (built.hour, built.minute) == (12, 30)


class _ClockAt(datetime):
    """``now`` is 28 December 2026, 13:00 IST: 23 hours 30 minutes before a 12:30 cut-off."""

    @classmethod
    def now(cls, tz=None):
        moment = datetime(2026, 12, 28, 7, 30, tzinfo=UTC)
        return moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)


@pytest.mark.parametrize(
    ("exchange", "underlying", "days"),
    [("CDS", "USDINR", 0), ("BCD", "USDINR", 0), ("NFO", "NIFTY", 1)],
)
def test_the_straddle_chart_counts_days_to_the_contract_s_own_cut_off(
    monkeypatch, exchange, underlying, days
):
    from services import straddle_chart_service

    monkeypatch.setattr(straddle_chart_service, "datetime", _ClockAt)

    assert straddle_chart_service._calculate_days_to_expiry("29DEC26", exchange, underlying) == days
