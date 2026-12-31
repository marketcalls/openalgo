"""Firstock seconds candles: request windows, the two-day limit and failures."""

from datetime import date, datetime, timedelta

import pandas as pd
import pytest

import broker.firstock.api.data as firstock_data
import broker.firstock.api.seconds_history as seconds

TUESDAY = date(2026, 12, 29)
TOO_OLD = {
    "status": "failed",
    "code": "400",
    "name": "BAD_REQUEST",
    "error": {
        "field": "startTime",
        "message": "Seconds-level intervals are only available for the last 2 market days "
        "(28-12-2026 to 29-12-2026)",
    },
}


def _parse(text):
    return datetime.strptime(text, seconds.TIME_FORMAT).replace(tzinfo=seconds.IST)


class Firstock:
    """Answers like Firstock: refuses old days and requests over the 1s cap."""

    def __init__(self, oldest=date(2026, 12, 28)):
        self.oldest = oldest
        self.requests = []

    def __call__(self, interval, start_time, end_time):
        self.requests.append((interval, start_time, end_time))
        start, end = _parse(start_time), _parse(end_time)
        if start.date() < self.oldest:
            return TOO_OLD
        step = int(interval[:-1])
        count = (int((end - start).total_seconds()) + step) // step
        if count > 1000:
            return {"status": "failed", "error": {"field": "timeRange", "message": "too many"}}
        opens = int(start.timestamp())
        rows = [
            {
                "time": "",
                "epochTime": opens + n * step,
                "open": 10,
                "high": 12,
                "low": 9,
                "close": 11,
                "volume": 5,
                "oi": 7,
            }
            for n in range(count)
        ]
        return {"status": "success", "data": rows}


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    def session(day, exchange):
        if day.weekday() >= 5:
            return None
        midnight = datetime(day.year, day.month, day.day, tzinfo=seconds.IST)
        return {
            "start_ms": (midnight + timedelta(hours=9, minutes=15)).timestamp() * 1000,
            "end_ms": (midnight + timedelta(hours=15, minutes=30)).timestamp() * 1000,
        }

    monkeypatch.setattr(seconds, "get_effective_session_window", session)
    monkeypatch.setattr(seconds, "REQUEST_SPACING_SECONDS", 0)
    _set_now(monkeypatch, datetime(2026, 12, 29, 18, 0, tzinfo=seconds.IST))


def _set_now(monkeypatch, moment):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment

    monkeypatch.setattr(seconds, "datetime", Clock)


def test_a_full_nse_day_of_1s_is_22500_candles_in_23_requests():
    broker = Firstock()
    frame = seconds.fetch_seconds_history(broker, "NSE", "1s", TUESDAY, TUESDAY)
    assert len(frame) == 22500
    assert len(broker.requests) == 23
    assert broker.requests[0] == ("1s", "09:15:00 29-12-2026", "09:31:39 29-12-2026")
    assert broker.requests[-1][2] == "15:29:59 29-12-2026"
    assert frame["timestamp"].iloc[0] == 1798515900
    assert set(frame["timestamp"].diff().dropna()) == {1}


@pytest.mark.parametrize(("interval", "candles", "calls"), [("5s", 4500, 5), ("30s", 750, 1)])
def test_longer_seconds_intervals_need_fewer_requests(interval, candles, calls):
    broker = Firstock()
    frame = seconds.fetch_seconds_history(broker, "NSE", interval, TUESDAY, TUESDAY)
    assert (len(frame), len(broker.requests)) == (candles, calls)


def test_the_walk_back_stops_at_the_day_firstock_calls_too_old():
    broker = Firstock()
    frame = seconds.fetch_seconds_history(broker, "NSE", "30s", date(2026, 1, 1), TUESDAY)
    assert len(frame) == 1500
    assert frame["timestamp"].is_monotonic_increasing
    # Tuesday, Monday, then Friday refused; the weekend is never asked for.
    assert [r[1][-10:] for r in broker.requests] == ["29-12-2026", "28-12-2026", "25-12-2026"]


def test_dates_older_than_firstock_keeps_give_an_empty_frame():
    frame = seconds.fetch_seconds_history(
        Firstock(), "NSE", "1s", date(2026, 12, 1), date(2026, 12, 2)
    )
    assert frame.empty
    assert list(frame.columns) == seconds.COLUMNS


def test_nothing_is_asked_for_after_the_current_second(monkeypatch):
    _set_now(monkeypatch, datetime(2026, 12, 29, 9, 20, tzinfo=seconds.IST))
    broker = Firstock()
    seconds.fetch_seconds_history(broker, "NSE", "1s", TUESDAY, date(2027, 1, 5))
    assert broker.requests == [("1s", "09:15:00 29-12-2026", "09:19:59 29-12-2026")]


def test_nothing_is_asked_for_before_the_open(monkeypatch):
    _set_now(monkeypatch, datetime(2026, 12, 29, 8, 0, tzinfo=seconds.IST))
    broker = Firstock()
    assert seconds.fetch_seconds_history(broker, "NSE", "1s", TUESDAY, TUESDAY).empty
    assert broker.requests == []


def test_a_failed_window_is_an_error_and_not_a_day_with_a_hole():
    broker = Firstock()

    def fails_second(*request):
        if len(broker.requests) == 1:
            return {"status": "failed", "error": {"field": "x", "message": "Session expired"}}
        return broker(*request)

    with pytest.raises(seconds.SecondsHistoryError, match="Session expired"):
        seconds.fetch_seconds_history(fails_second, "NSE", "1s", TUESDAY, TUESDAY)


def test_an_unreadable_candle_is_an_error():
    def broken(*_request):
        return {"status": "success", "data": [{"epochTime": 1798515900, "open": None}]}

    with pytest.raises(seconds.SecondsHistoryError, match="could not read"):
        seconds.fetch_seconds_history(broken, "NSE", "30s", TUESDAY, TUESDAY)


def _broker_data(monkeypatch, reply):
    sent = []

    def respond(endpoint, auth, method="POST", payload=None, custom_timeout=None):
        sent.append(payload)
        return reply

    monkeypatch.setenv("BROKER_API_KEY", "AB1234_API")
    monkeypatch.setattr(firstock_data, "get_api_response", respond)
    monkeypatch.setattr(firstock_data, "get_br_symbol", lambda symbol, exchange: symbol)
    return firstock_data.BrokerData("jkey"), sent


def test_get_history_reports_a_seconds_failure(monkeypatch):
    failed = {"status": "failed", "error": {"field": "userId or jKey", "message": "expired"}}
    broker, _ = _broker_data(monkeypatch, failed)
    with pytest.raises(seconds.SecondsHistoryError, match="expired"):
        broker.get_history("SBIN", "NSE", "1s", "2026-12-29", "2026-12-29")


def test_an_index_is_asked_for_on_its_cash_exchange(monkeypatch):
    broker, sent = _broker_data(monkeypatch, {"status": "success", "data": None})
    frame = broker.get_history("NIFTY", "NSE_INDEX", "30s", "2026-12-29", "2026-12-29")
    assert isinstance(frame, pd.DataFrame) and frame.empty
    assert (sent[0]["exchange"], sent[0]["interval"]) == ("NSE", "30s")


@pytest.mark.parametrize(
    ("interval", "sent_as"), [("2m", "2mi"), ("1h", "1hr"), ("2h", "2hr"), ("3h", "3hr")]
)
def test_intervals_use_the_names_firstock_publishes(monkeypatch, interval, sent_as):
    broker, sent = _broker_data(monkeypatch, {"status": "success", "data": []})
    broker.get_history("SBIN", "NSE", interval, "2026-12-29", "2026-12-29")
    assert sent[0]["interval"] == sent_as


def test_the_new_intervals_are_offered():
    offered = firstock_data.BrokerData("jkey").timeframe_map
    assert {"1s", "5s", "15s", "30s", "2m", "3h"} <= set(offered)
