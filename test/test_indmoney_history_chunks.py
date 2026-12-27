"""IndMoney history: the date range is split into chunks inclusive of the end date."""

from broker.indmoney.api.data import BrokerData


def split(start, end, max_days):
    return BrokerData._split_date_range(None, start, end, max_days)


def test_single_day_request_yields_one_chunk():
    assert split("2026-11-30", "2026-11-30", 7) == [("2026-11-30", "2026-11-30")]


def test_trailing_single_day_is_kept():
    assert split("2026-11-01", "2026-11-15", 7) == [
        ("2026-11-01", "2026-11-07"),
        ("2026-11-08", "2026-11-14"),
        ("2026-11-15", "2026-11-15"),
    ]


def test_range_that_fills_chunks_exactly_is_unchanged():
    assert split("2026-11-01", "2026-11-14", 7) == [
        ("2026-11-01", "2026-11-07"),
        ("2026-11-08", "2026-11-14"),
    ]
