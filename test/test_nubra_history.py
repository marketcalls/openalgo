"""Nubra history: no pre-open candles, and open interest on derivatives."""

import datetime as dt

import pandas as pd
import pytest

import broker.nubra.api.data as nubra_data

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


def point(ts, value):
    return {"ts": ts * 1_000_000_000, "v": value}


def history_response(symbol, ts, with_oi):
    fields = {
        "open": [point(ts, 2_600_000)],
        "high": [point(ts, 2_610_000)],
        "low": [point(ts, 2_590_000)],
        "close": [point(ts, 2_605_000)],
        "tick_volume": [point(ts, 150)],
    }
    if with_oi:
        fields["cumulative_oi"] = [point(ts, 11_561_160)]
    return {"message": "charts", "result": [{"values": [{symbol: fields}]}]}


@pytest.fixture
def history(monkeypatch, nse_calendar):
    sent = []

    def fake_response(endpoint, auth, method="GET", payload=""):
        sent.append(payload)
        query = payload["query"][0]
        return history_response(
            query["values"][0], epoch(9, 15), "cumulative_oi" in query["fields"]
        )

    monkeypatch.setattr(nubra_data, "get_api_response", fake_response)
    monkeypatch.setattr(nubra_data, "get_br_symbol", lambda symbol, exchange: "NIFTY26DECFUT")
    monkeypatch.setattr(nubra_data.time, "sleep", lambda s: None)
    return nubra_data.BrokerData("token"), sent


def test_a_future_history_carries_its_open_interest(history):
    data, sent = history

    df = data.get_history("NIFTY29DEC26FUT", "NFO", "1m", "2026-12-11", "2026-12-11")

    assert "cumulative_oi" in sent[0]["query"][0]["fields"]
    assert df["oi"].tolist() == [11_561_160]


def test_cash_and_index_history_do_not_ask_for_open_interest(history):
    data, sent = history

    df = data.get_history("RELIANCE", "NSE", "1m", "2026-12-11", "2026-12-11")

    assert "cumulative_oi" not in sent[0]["query"][0]["fields"]
    assert df["oi"].tolist() == [0]


NO_CANDLES = {"error": "Field tick_volume not found in data", "nubra_error_code": ""}


def test_a_window_before_the_contract_listed_is_an_empty_history_not_an_error(history, monkeypatch):
    # Nubra answers a window with no candles as a rejected field, not an empty series.
    data, _sent = history
    monkeypatch.setattr(nubra_data, "get_api_response", lambda *a, **k: NO_CANDLES)

    df = data.get_history("NIFTY29DEC26FUT", "NFO", "1h", "2026-06-17", "2026-06-20")

    assert df.empty
    assert list(df.columns) == ["close", "high", "low", "open", "timestamp", "volume", "oi"]


def test_an_empty_early_window_does_not_hide_the_candles_of_a_later_one(history, monkeypatch):
    data, _sent = history

    def listed_from_december(endpoint, auth, method="GET", payload=""):
        query = payload["query"][0]
        if query["startDate"] < "2026-11-30":
            return NO_CANDLES
        return history_response(query["values"][0], epoch(9, 15), True)

    monkeypatch.setattr(nubra_data, "get_api_response", listed_from_december)

    df = data.get_history("NIFTY29DEC26FUT", "NFO", "1m", "2026-10-01", "2026-12-11")

    assert df["oi"].tolist() == [11_561_160]


def test_any_other_rejection_is_still_reported(history, monkeypatch):
    data, _sent = history
    monkeypatch.setattr(
        nubra_data, "get_api_response", lambda *a, **k: {"error": "invalid field cumulative_oi"}
    )

    with pytest.raises(Exception, match="rejected"):
        data.get_history("NIFTY29DEC26FUT", "NFO", "1h", "2026-12-10", "2026-12-11")


def test_a_negative_tick_volume_is_drawn_as_zero_with_its_prices(history, monkeypatch):
    data, _sent = history
    ts = epoch(21, 45)
    response = history_response("NIFTY26DECFUT", ts, False)
    response["result"][0]["values"][0]["NIFTY26DECFUT"]["tick_volume"] = [point(ts, -1_387_600)]
    monkeypatch.setattr(nubra_data, "get_api_response", lambda *a, **k: response)

    df = data.get_history("ALUMINI31DEC26FUT", "MCX", "5m", "2026-12-11", "2026-12-11")

    assert df["volume"].tolist() == [0]
    assert df["close"].tolist() == [26050.0]
