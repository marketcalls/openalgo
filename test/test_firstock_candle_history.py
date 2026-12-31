"""Firstock minute, hour and daily candles: ranges, dates and what a chart can draw."""

from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest

import broker.firstock.api.candle_history as history
import broker.firstock.api.data as firstock_data

IST = history.IST
WEDNESDAY = date(2026, 12, 30)
MUHURAT = date(2026, 11, 8)
SESSIONS = {MUHURAT: ("14:20", "15:30"), date(2026, 12, 26): None, date(2026, 12, 27): None}
QUOTE = {"open": 20, "high": 25, "low": 19, "ltp": 24, "volume": 900, "oi": 3}


def _at(day, clock):
    return datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)


def _row(day, clock, prices=(10, 12, 9, 11), volume=5, oi=7):
    keys = ("open", "high", "low", "close")
    stamp = int(_at(day, clock).timestamp())
    return dict(zip(keys, prices, strict=True)) | {"epochTime": stamp, "volume": volume, "oi": oi}


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    def session(day, _exchange):
        hours = SESSIONS.get(day, ("09:15", "15:30"))
        return hours and (_at(day, hours[0]), _at(day, hours[1]))

    monkeypatch.setattr(history, "session_window", session)
    monkeypatch.setattr(history, "REQUEST_SPACING_SECONDS", 0)


def _contract(quote=dict, lot_size=1):
    return history.Contract(quote, lambda: lot_size)


def _clock(monkeypatch, now):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(history, "datetime", Clock)


def _fetch(rows, interval, start=WEDNESDAY, end=WEDNESDAY, quote=dict):
    reply = {"status": "success", "data": rows}
    return history.fetch_candles(lambda *_: reply, "NSE", interval, start, end, _contract(quote))


def _drawn(frame):
    times = [datetime.fromtimestamp(stamp, IST).strftime("%H:%M") for stamp in frame["timestamp"]]
    return list(zip(times, frame["close"], frame["volume"], strict=True))


def test_a_daily_candle_is_dated_the_day_it_traded():
    frame = _fetch([_row(WEDNESDAY, "00:00")], "D")
    assert pd.to_datetime(frame["timestamp"], unit="s").dt.date.tolist() == [WEDNESDAY]
    assert datetime.fromtimestamp(frame["timestamp"][0], IST).date() == WEDNESDAY


@pytest.mark.parametrize(
    ("interval", "days", "requests"),
    [("1m", 30, 1), ("1m", 31, 2), ("2m", 31, 2), ("15m", 199, 1), ("D", 1999, 1), ("D", 9000, 5)],
)
def test_a_range_is_split_only_past_what_firstock_allows(interval, days, requests):
    asked = []

    def send(_interval, start_time, end_time):
        asked.append([datetime.strptime(t[9:], "%d-%m-%Y").date() for t in (start_time, end_time)])
        return {"status": "success", "data": []}

    start = WEDNESDAY - timedelta(days=days - 1)
    history.fetch_candles(send, "NSE", interval, start, WEDNESDAY, _contract())
    assert len(asked) == requests
    # A daily request leaves out its own first date, so it starts a day earlier.
    early = timedelta(days=1 if interval == "D" else 0)
    assert (asked[0][0], asked[-1][1]) == (start - early, WEDNESDAY)
    for (_, stop), (following, _) in zip(asked, asked[1:], strict=False):
        assert following == stop + timedelta(days=1) - early


def test_a_refused_range_is_an_error_and_not_a_gap():
    answers: list[dict[str, Any]] = [
        {"status": "success", "data": [_row(WEDNESDAY, "09:15")]},
        {"status": "failed", "error": {"field": "jKey", "message": "session expired"}},
    ]
    replies = iter(answers)
    with pytest.raises(history.CandleHistoryError, match="session expired"):
        history.fetch_candles(
            lambda *_: next(replies), "NSE", "1m", date(2026, 11, 15), WEDNESDAY, _contract()
        )


def test_a_range_of_closed_days_is_empty_and_not_an_error():
    closed: dict[str, Any] = {
        "status": "failed",
        "error": {
            "field": "internal",
            "message": "(Location40169) the $facet specification must be a non-empty object",
        },
    }
    saturday = date(2026, 12, 26)
    sunday = saturday + timedelta(days=1)
    frame = history.fetch_candles(lambda *_: closed, "NSE", "15m", saturday, sunday, _contract())
    assert frame.empty


def test_an_unreadable_reply_is_an_error():
    with pytest.raises(history.CandleHistoryError, match="could not read"):
        _fetch([{**_row(WEDNESDAY, "09:15"), "epochTime": None}], "1m")


def test_a_day_without_trades_is_left_out():
    rows = [_row(date(2026, 12, 29), "00:00", (0, 0, 0, 45.4), 0), _row(WEDNESDAY, "00:00")]
    assert _fetch(rows, "D", date(2026, 12, 29))["close"].tolist() == [11]


def test_a_negative_volume_becomes_zero_and_keeps_its_prices():
    frame = _fetch([_row(WEDNESDAY, "15:25", volume=-67188)], "1m")
    assert _drawn(frame) == [("15:25", 11, 0)]


def test_open_interest_is_passed_on():
    assert _fetch([_row(WEDNESDAY, "09:15", oi=450)], "5m")["oi"].tolist() == [450]


def test_a_candle_at_the_close_joins_the_last_one_of_the_day():
    rows = [
        _row(WEDNESDAY, "15:15", (10, 12, 9, 11), 100),
        _row(WEDNESDAY, "15:30", (11, 13, 8, 12), 51),
    ]
    frame = _fetch(rows, "15m")
    assert _drawn(frame) == [("15:15", 12, 151)]
    assert (frame["high"][0], frame["low"][0]) == (13, 8)


def test_a_candle_at_the_close_never_joins_another_day():
    tuesday = date(2026, 12, 29)
    rows = [_row(tuesday, "15:15"), _row(WEDNESDAY, "15:30", volume=51)]
    assert _drawn(_fetch(rows, "15m", tuesday)) == [("15:15", 11, 5)]


def test_a_candle_before_the_open_is_left_out():
    rows = [_row(WEDNESDAY, "09:14"), _row(WEDNESDAY, "09:15")]
    assert [row[0] for row in _drawn(_fetch(rows, "1m"))] == ["09:15"]


def test_muhurat_candles_start_at_the_open_and_come_once():
    first, second, last = (10, 12, 9, 11), (11, 14, 10, 13), (13, 13, 13, 13)
    rows = [
        _row(MUHURAT, "14:15", first, 600),
        _row(MUHURAT, "14:20", first, 0),
        _row(MUHURAT, "14:30", second, 400),
        _row(MUHURAT, "14:35", second, 0),
        _row(MUHURAT, "15:15", last, 300),
        _row(MUHURAT, "15:20", last, 0),
        _row(MUHURAT, "15:30", last, 0),
    ]
    frame = _fetch(rows, "15m", MUHURAT, MUHURAT)
    assert _drawn(frame) == [("14:20", 11, 600), ("14:30", 13, 400), ("15:15", 13, 300)]


def test_equal_candles_that_do_not_overlap_are_all_kept():
    rows = [_row(WEDNESDAY, "15:14"), _row(WEDNESDAY, "15:15")]
    assert len(_fetch(rows, "1m")) == 2


@pytest.mark.parametrize(
    ("now", "closes"),
    [(_at(WEDNESDAY, "11:00"), [11, 24]), (_at(WEDNESDAY, "09:00"), [11])],
)
def test_todays_daily_candle_comes_from_the_quote_once_the_market_opens(monkeypatch, now, closes):
    _clock(monkeypatch, now)
    tuesday = date(2026, 12, 29)
    frame = _fetch([_row(tuesday, "00:00")], "D", tuesday, WEDNESDAY, lambda: QUOTE)
    assert frame["close"].tolist() == closes


def test_no_daily_candle_is_made_up_on_a_closed_day(monkeypatch):
    sunday = date(2026, 12, 27)
    _clock(monkeypatch, _at(sunday, "11:00"))
    assert _fetch([], "D", sunday, sunday, lambda: QUOTE).empty


def test_todays_own_candle_is_not_replaced_by_the_quote(monkeypatch):
    _clock(monkeypatch, _at(WEDNESDAY, "15:45"))
    assert _fetch([_row(WEDNESDAY, "00:00")], "D", quote=lambda: QUOTE)["close"].tolist() == [11]


@pytest.mark.parametrize("quote", [{"status": "error"}, QUOTE | {"open": 0}])
def test_an_unusable_quote_leaves_today_out(monkeypatch, quote):
    _clock(monkeypatch, _at(WEDNESDAY, "11:00"))
    assert _fetch([], "D", quote=lambda: quote).empty


def test_an_interval_firstock_does_not_have_is_refused():
    broker = firstock_data.BrokerData("jkey")
    assert "4h" not in broker.timeframe_map
    with pytest.raises(ValueError, match="Firstock has no 4h candles"):
        broker.get_history("SBIN", "NSE", "4h", "2026-12-29", "2026-12-30")


@pytest.mark.parametrize(("exchange", "volume"), [("NFO", 325), ("BFO", 5), ("NSE", 5)])
def test_daily_volume_is_in_units_on_every_exchange(exchange, volume):
    reply = {"status": "success", "data": [_row(WEDNESDAY, "00:00")]}
    frame = history.fetch_candles(
        lambda *_: reply, exchange, "D", WEDNESDAY, WEDNESDAY, _contract(lot_size=65)
    )
    assert frame["volume"].tolist() == [volume]


def test_todays_volume_from_the_quote_is_not_multiplied_by_the_lot(monkeypatch):
    _clock(monkeypatch, _at(WEDNESDAY, "11:00"))
    reply = {"status": "success", "data": []}
    frame = history.fetch_candles(
        lambda *_: reply, "NFO", "D", WEDNESDAY, WEDNESDAY, _contract(lambda: QUOTE, 65)
    )
    assert frame["volume"].tolist() == [900]


def test_daily_candles_are_refused_when_the_lot_size_is_unknown():
    with pytest.raises(history.CandleHistoryError, match="lot size"):
        history.fetch_candles(
            lambda *_: {}, "NFO", "D", WEDNESDAY, WEDNESDAY, _contract(lot_size=None)
        )


def _asked_for(rows, exchange, interval, day=WEDNESDAY):
    asked = []

    def send(broker_interval, *_):
        asked.append(broker_interval)
        return {"status": "success", "data": rows}

    frame = history.fetch_candles(send, exchange, interval, day, day, _contract())
    return frame, asked


@pytest.mark.parametrize("exchange", ["NFO", "BFO"])
def test_contract_candles_are_built_from_minutes_with_the_last_open_interest(exchange):
    minutes = [
        _row(WEDNESDAY, f"09:{15 + n}", (10 + n, 20 + n, 5 - n / 2, 11 + n), 2, 100 + n)
        for n in range(7)
    ]
    frame, asked = _asked_for(minutes, exchange, "5m")
    assert asked == ["1mi"]
    assert _drawn(frame) == [("09:15", 15, 10), ("09:20", 17, 4)]
    assert frame["open"].tolist() == [10, 15]
    assert frame["high"].tolist() == [24, 26]
    assert frame["low"].tolist() == [3, 2]
    assert frame["oi"].tolist() == [104, 106]


def test_a_new_day_starts_a_new_contract_candle():
    tuesday = date(2026, 12, 29)
    rows = [_row(tuesday, "15:29"), _row(WEDNESDAY, "09:15")]
    reply = {"status": "success", "data": rows}
    frame = history.fetch_candles(lambda *_: reply, "NFO", "3h", tuesday, WEDNESDAY, _contract())
    assert [row[0] for row in _drawn(frame)] == ["15:15", "09:15"]


def test_contract_candles_count_from_the_muhurat_open():
    rows = [_row(MUHURAT, clock) for clock in ("14:20", "14:34", "14:35")]
    frame, _ = _asked_for(rows, "NFO", "15m", MUHURAT)
    assert [row[0] for row in _drawn(frame)] == ["14:20", "14:35"]


def test_shares_use_the_interval_firstock_has():
    assert _asked_for([_row(WEDNESDAY, "09:15")], "NSE", "5m")[1] == ["5mi"]
