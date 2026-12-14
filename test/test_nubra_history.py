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


def calendar(start_hour, start_minute):
    start = epoch(start_hour, start_minute) * 1000
    return lambda day: [
        {"exchange": "NSE", "start_time": start},
        {"exchange": "MCX", "start_time": epoch(9, 0) * 1000},
    ]


@pytest.fixture
def nse_calendar(monkeypatch):
    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", calendar(9, 15))


def clock(df):
    return [dt.datetime.fromtimestamp(ts, IST).strftime("%H:%M") for ts in df["timestamp"]]


def test_pre_open_candles_are_left_out_of_a_1m_history(nse_calendar):
    out = nubra_data.drop_pre_open_candles(
        frame([(8, 50), (9, 9), (9, 14), (9, 15), (9, 16)]), "NSE", "1m"
    )

    assert clock(out) == ["09:15", "09:16"]


def test_a_candle_that_runs_past_the_open_is_kept(nse_calendar):
    out = nubra_data.drop_pre_open_candles(frame([(9, 0), (9, 15)]), "NSE", "15m")
    assert clock(out) == ["09:15"]

    # A 30m candle at 09:00 runs to 09:30, so it holds session trades.
    out = nubra_data.drop_pre_open_candles(frame([(9, 0), (9, 30)]), "NSE", "30m")
    assert clock(out) == ["09:00", "09:30"]


def test_an_index_follows_its_exchange_session(nse_calendar):
    out = nubra_data.drop_pre_open_candles(frame([(8, 50), (9, 15)]), "NSE_INDEX", "1m")
    assert clock(out) == ["09:15"]


def test_the_exchange_opening_at_nine_keeps_its_first_candle(nse_calendar):
    out = nubra_data.drop_pre_open_candles(frame([(9, 0), (9, 1)]), "MCX", "1m")
    assert clock(out) == ["09:00", "09:01"]


def test_a_day_the_calendar_does_not_cover_keeps_every_candle(monkeypatch):
    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", lambda day: [])
    out = nubra_data.drop_pre_open_candles(frame([(8, 50), (9, 15)]), "NSE", "1m")
    assert clock(out) == ["08:50", "09:15"]


def test_a_calendar_that_cannot_be_read_keeps_every_candle(monkeypatch):
    def broken(day):
        raise RuntimeError("calendar unavailable")

    monkeypatch.setattr(nubra_data, "get_market_timings_for_date", broken)
    out = nubra_data.drop_pre_open_candles(frame([(8, 50), (9, 15)]), "NSE", "1m")
    assert clock(out) == ["08:50", "09:15"]


def test_daily_candles_are_not_touched(nse_calendar):
    df = frame([(0, 0)])
    assert nubra_data.drop_pre_open_candles(df, "NSE", "D").equals(df)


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
