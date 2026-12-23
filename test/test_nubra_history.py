"""Nubra history: no pre-open candles, and open interest on derivatives."""

import datetime as dt
from typing import Any

import pandas as pd
import pytest

import broker.nubra.api.data as nubra_data
from broker.nubra.api import history_v2
from broker.nubra.api import market_data_v2 as v2

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DAY = dt.date(2026, 12, 11)


def epoch(hour, minute, day=DAY):
    return int(dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST).timestamp())


def frame(times):
    return pd.DataFrame({"timestamp": [epoch(h, m) for h, m in times], "close": 1.0})


def calendar(start_hour, start_minute, end_hour=15, end_minute=30):
    start = epoch(start_hour, start_minute) * 1000
    end = epoch(end_hour, end_minute) * 1000
    return lambda day: [
        {"exchange": "NSE", "start_time": start, "end_time": end},
        {"exchange": "MCX", "start_time": epoch(9, 0) * 1000, "end_time": epoch(23, 55) * 1000},
    ]


@pytest.fixture
def nse_calendar(monkeypatch):
    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", calendar(9, 15))


def clock(df):
    return [dt.datetime.fromtimestamp(ts, IST).strftime("%H:%M") for ts in df["timestamp"]]


def test_pre_open_candles_are_left_out_of_a_1m_history(nse_calendar):
    out = nubra_data.keep_session_candles(
        frame([(8, 50), (9, 9), (9, 14), (9, 15), (9, 16)]), "NSE", "1m"
    )

    assert clock(out) == ["09:15", "09:16"]


def test_a_candle_that_runs_past_the_open_is_kept(nse_calendar):
    out = nubra_data.keep_session_candles(frame([(9, 0), (9, 15)]), "NSE", "15m")
    assert clock(out) == ["09:15"]

    # A 30m candle at 09:00 runs to 09:30, so it holds session trades: it is
    # moved to the open, because the chart refuses a source candle that starts
    # before it.
    out = nubra_data.keep_session_candles(frame([(9, 0), (9, 30)]), "NSE", "30m")
    assert clock(out) == ["09:15", "09:30"]


def test_candles_at_or_after_the_close_are_left_out(nse_calendar):
    # Nubra's closing session: 1m to 15:39, a 5m candle at 15:35, a 15m at 15:30.
    out = nubra_data.keep_session_candles(
        frame([(15, 25), (15, 29), (15, 30), (15, 39)]), "NSE", "1m"
    )
    assert clock(out) == ["15:25", "15:29"]

    out = nubra_data.keep_session_candles(frame([(15, 25), (15, 35)]), "NSE", "5m")
    assert clock(out) == ["15:25"]


def test_a_candle_that_spans_a_special_session_open_is_moved_to_it(monkeypatch):
    # Muhurat 2026: the session opens at 14:20, the 1h candle starts at 14:00.
    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", calendar(14, 20, 15, 30))

    out = nubra_data.keep_session_candles(frame([(14, 0), (15, 0)]), "NSE", "1h")

    assert clock(out) == ["14:20", "15:00"]


def test_a_candle_moved_to_the_open_merges_with_one_already_there(monkeypatch):
    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", calendar(9, 15))
    df = pd.DataFrame(
        {
            "timestamp": [epoch(9, 0), epoch(9, 15)],
            "open": [10.0, 11.0],
            "high": [12.0, 13.0],
            "low": [9.0, 10.0],
            "close": [11.0, 12.0],
            "volume": [5, 7],
            "oi": [1, 2],
        }
    )

    out = nubra_data.keep_session_candles(df, "NSE", "30m")

    assert clock(out) == ["09:15"]
    row = out.iloc[0]
    assert (row["open"], row["high"], row["low"], row["close"], row["volume"]) == (
        10.0,
        13.0,
        9.0,
        12.0,
        12,
    )


def test_an_index_follows_its_exchange_session(nse_calendar):
    out = nubra_data.keep_session_candles(frame([(8, 50), (9, 15)]), "NSE_INDEX", "1m")
    assert clock(out) == ["09:15"]


def test_the_exchange_opening_at_nine_keeps_its_first_candle(nse_calendar):
    out = nubra_data.keep_session_candles(frame([(9, 0), (9, 1)]), "MCX", "1m")
    assert clock(out) == ["09:00", "09:01"]


def test_a_day_the_calendar_does_not_cover_keeps_every_candle(monkeypatch):
    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", lambda day: [])
    out = nubra_data.keep_session_candles(frame([(8, 50), (9, 15)]), "NSE", "1m")
    assert clock(out) == ["08:50", "09:15"]


def test_a_calendar_that_cannot_be_read_keeps_every_candle(monkeypatch):
    def broken(day):
        raise RuntimeError("calendar unavailable")

    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", broken)
    out = nubra_data.keep_session_candles(frame([(8, 50), (9, 15)]), "NSE", "1m")
    assert clock(out) == ["08:50", "09:15"]


def test_daily_candles_are_not_touched(nse_calendar):
    df = frame([(0, 0)])
    assert nubra_data.keep_session_candles(df, "NSE", "D").equals(df)


class Timeseries:
    """Answers V2 timeseries requests from one candle a session and records them."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.candle: list[Any] = [2_600_000, 2_610_000, 2_590_000, 2_605_000, 150]
        self.at = epoch(9, 15)
        self.unknown: set[str] = set()
        self.fail_on: int | None = None

    def respond(self, endpoint: str, auth: str, method: str, body: dict[str, Any]) -> Any:
        assert (endpoint, method) == ("/marketdata/v2/charts/timeseries", "POST")
        self.sent.append(body)
        if self.fail_on == len(self.sent):
            return {"error": "service unavailable"}
        start, end = (
            dt.datetime.fromisoformat(body[k]).timestamp() for k in ("startTime", "endTime")
        )
        rows = []
        if start <= self.at <= end:  # Nubra includes the end time.
            stamp = self.at * 10**9
            if body["fields"] == ["openInterest"]:
                # Open interest also comes for a minute without a trade.
                rows = [[stamp - 60 * 10**9, 11_561_000], [stamp, 11_561_160]]
            else:
                rows = [[stamp, *self.candle[: len(body["fields"])]]]
        names = [str(r) for r in body.get("refIds", [])] or body["tickers"]
        return {
            "series": [
                {"ticker": n, "values": None, "error": f'unknown index "{n}"'}
                if n in self.unknown
                else {"ticker": n, "values": rows}
                for n in names
            ]
        }


TOKENS = {
    ("NIFTY29DEC26FUT", "NFO"): "1746685",
    ("RELIANCE", "NSE"): "71878",
    ("NIFTYMIDCAP100", "NSE_INDEX"): "NIFTYMIDCAP",
}


@pytest.fixture
def nubra(monkeypatch, module_sleep, nse_calendar):
    fake = Timeseries()
    monkeypatch.setattr(nubra_data, "get_api_response", fake.respond)
    monkeypatch.setattr(v2, "get_token", lambda symbol, exchange: TOKENS.get((symbol, exchange)))
    module_sleep(history_v2, lambda s: None)
    return fake


@pytest.fixture
def data(nubra):
    return nubra_data.BrokerData("token")


def test_a_future_history_carries_its_open_interest(data, nubra):
    df = data.get_history("NIFTY29DEC26FUT", "NFO", "1m", "2026-12-11", "2026-12-11")

    assert df.to_dict("records") == [
        {
            "close": 26050.0,
            "high": 26100.0,
            "low": 25900.0,
            "open": 26000.0,
            "timestamp": epoch(9, 15),
            "volume": 150,
            "oi": 11_561_160,
        }
    ]
    # Prices and open interest asked for together come back with changed prices.
    assert [("openInterest" in r["fields"], len(r["fields"])) for r in nubra.sent] == [
        (False, 5),
        (True, 1),
    ]


def test_a_cash_history_is_one_request_without_open_interest(data, nubra):
    df = data.get_history("RELIANCE", "NSE", "1m", "2026-12-11", "2026-12-11")

    assert df["oi"].tolist() == [0]
    assert len(nubra.sent) == 1
    assert nubra.sent[0]["refIds"] == [71878]


def test_an_index_is_asked_for_by_name_and_without_volume(data, nubra):
    # Nubra refuses a volume field for an index, and knows this one by the
    # token's name only.
    nubra.unknown = {"NIFTYMIDCAP100"}

    df = data.get_history("NIFTYMIDCAP100", "NSE_INDEX", "1m", "2026-12-11", "2026-12-11")

    request = nubra.sent[0]
    assert (request["type"], request["exchange"]) == ("INDEX", "NSE")
    assert request["tickers"] == ["NIFTYMIDCAP", "NIFTYMIDCAP100"]
    assert "bucketVolumeQuantity" not in request["fields"]
    assert (df["close"].tolist(), df["volume"].tolist()) == ([26050.0], [0])


def test_an_index_nubra_does_not_know_is_an_error(data, nubra):
    nubra.unknown = {"NIFTYMIDCAP", "NIFTYMIDCAP100"}

    with pytest.raises(v2.NubraMarketDataError, match="no history for NIFTYMIDCAP100"):
        data.get_history("NIFTYMIDCAP100", "NSE_INDEX", "1m", "2026-12-11", "2026-12-11")


def test_a_range_without_candles_is_an_empty_history(data):
    df = data.get_history("NIFTY29DEC26FUT", "NFO", "1h", "2026-06-17", "2026-06-20")

    assert df.empty
    assert list(df.columns) == ["close", "high", "low", "open", "timestamp", "volume", "oi"]


def test_a_window_that_fails_fails_the_history(data, nubra):
    nubra.fail_on = 2

    with pytest.raises(v2.NubraMarketDataError, match="service unavailable"):
        data.get_history("RELIANCE", "NSE", "1m", "2026-08-01", "2026-12-11")


def test_a_negative_volume_is_zero_and_a_candle_without_a_price_is_left_out(data, nubra):
    nubra.candle[4] = -1_387_600
    df = data.get_history("RELIANCE", "NSE", "5m", "2026-12-11", "2026-12-11")
    assert (df["volume"].tolist(), df["close"].tolist()) == ([0], [26050.0])

    nubra.candle[0] = 0
    assert data.get_history("RELIANCE", "NSE", "5m", "2026-12-11", "2026-12-11").empty


def test_a_symbol_or_interval_that_does_not_exist_is_an_error(data):
    with pytest.raises(v2.NubraMarketDataError, match="not in the symbol list"):
        data.get_history("GONE", "NSE", "1m", "2026-12-11", "2026-12-11")
    with pytest.raises(v2.NubraMarketDataError, match="no 7m candles"):
        data.get_history("RELIANCE", "NSE", "7m", "2026-12-11", "2026-12-11")


def test_windows_join_without_a_gap_and_cover_the_last_day():
    windows = history_v2.split_range(
        "1m", dt.date(2026, 6, 1), dt.date(2026, 9, 30), lambda day: None
    )

    assert windows[0][0] == dt.datetime(2026, 6, 1, tzinfo=dt.UTC)
    assert windows[-1][1] == dt.datetime(2026, 10, 1, tzinfo=dt.UTC)
    assert [w[1] for w in windows[:-1]] == [w[0] for w in windows[1:]]
    assert len(windows) == 3


def test_a_future_range_asks_for_nothing():
    ahead = dt.date.today() + dt.timedelta(days=5)
    session = (int(dt.datetime(2099, 1, 1).timestamp()), int(dt.datetime(2099, 1, 2).timestamp()))

    assert history_v2.split_range("1m", ahead, ahead, lambda day: session) == []
    assert history_v2.split_range("1s", ahead, ahead, lambda day: session) == []


def test_second_candles_are_read_an_hour_at_a_time_within_the_session(data, nubra):
    data.get_history("NIFTY29DEC26FUT", "NFO", "1s", "2026-12-11", "2026-12-11")
    # The calendar here has no NFO row, so there is no session to read.
    assert nubra.sent == []

    data.get_history("RELIANCE", "NSE", "1s", "2026-12-11", "2026-12-11")
    spans = [
        [
            dt.datetime.fromisoformat(r[k]).astimezone(IST).strftime("%H:%M")
            for k in ("startTime", "endTime")
        ]
        for r in reversed(nubra.sent)
    ]
    assert spans == [
        ["09:15", "10:14"],
        ["10:15", "11:14"],
        ["11:15", "12:14"],
        ["12:15", "13:14"],
        ["13:15", "14:14"],
        ["14:15", "15:14"],
        ["15:15", "15:29"],
    ]


def test_a_daily_history_leaves_out_the_day_after_its_last_one(data, nubra):
    # A daily candle is stamped at midnight UTC, exactly where the range ends.
    nubra.at = int(dt.datetime(2026, 12, 12, tzinfo=dt.UTC).timestamp())

    assert data.get_history("RELIANCE", "NSE", "D", "2026-12-01", "2026-12-11").empty
    assert len(data.get_history("RELIANCE", "NSE", "D", "2026-12-01", "2026-12-12")) == 1


def test_a_long_second_history_stops_where_nubras_data_ends(data, nubra, monkeypatch):
    def every_day(day):
        hours = {"start_time": epoch(9, 15, day) * 1000, "end_time": epoch(15, 30, day) * 1000}
        return [{"exchange": "NSE", **hours}]

    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", every_day)

    df = data.get_history("RELIANCE", "NSE", "1s", "2026-01-01", "2026-12-14")

    # The candle on the 11th is found past three empty days, then the days
    # before it are given up after the sixth empty one, 7 requests a session.
    assert len(df) == 1
    days = {dt.datetime.fromisoformat(r["startTime"]).date() for r in nubra.sent}
    assert (max(days), min(days)) == (dt.date(2026, 12, 14), dt.date(2026, 12, 5))


@pytest.mark.parametrize(("count", "pauses"), [(25, 0), (26, 25)])
def test_a_long_run_is_paced_and_a_short_one_is_not(nubra, module_sleep, count, pauses):
    slept: list[float] = []
    module_sleep(history_v2, slept.append)
    day = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    windows = [(day, day + dt.timedelta(hours=1))] * count

    history_v2.read_candles(
        lambda e, b: nubra.respond(e, "", "POST", b),
        v2.Instrument("RELIANCE", "NSE", 71878),
        "1m",
        "1m",
        windows,
    )

    assert len(slept) == pauses
