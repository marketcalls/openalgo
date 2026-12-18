"""RMoney history: long windows go out in few requests, not 7-day slices."""

from unittest.mock import MagicMock, patch

from broker.rmoney.api import data as rdata


def _broker():
    with patch.object(rdata.BrokerData, "__init__", lambda self, *a, **k: None):
        b = rdata.BrokerData("a")
    b.auth_token = "a"
    b.feed_token = "f"
    return b


def _calls(timeframe, start, end):
    b = _broker()
    session = MagicMock()
    session.__enter__.return_value.query.return_value.filter.return_value.first.return_value = (
        MagicMock(token="2885")
    )
    row = "1700000000|10|11|9|10|100"
    resp = {"type": "success", "result": {"dataReponse": row}}
    with (
        patch.object(rdata, "get_br_symbol", return_value="RELIANCE"),
        patch.object(rdata, "db_session", return_value=session),
        patch.object(rdata, "get_api_response", return_value=resp) as api,
    ):
        b.get_history("RELIANCE", "NSE", timeframe, start, end)
    return api.call_count


def test_thirty_years_of_daily_is_one_request():
    assert _calls("D", "1996-12-16", "2026-12-16") == 1


def test_intraday_goes_in_ninety_day_slices():
    # 120 days: two slices, not eighteen
    assert _calls("15m", "2026-08-18", "2026-12-16") == 2


def test_a_single_day_of_daily_ends_after_it_starts():
    b = _broker()
    session = MagicMock()
    session.__enter__.return_value.query.return_value.filter.return_value.first.return_value = (
        MagicMock(token="2885")
    )
    resp = {"type": "success", "result": {"dataReponse": "1700000000|10|11|9|10|100"}}
    with (
        patch.object(rdata, "get_br_symbol", return_value="NIFTY"),
        patch.object(rdata, "db_session", return_value=session),
        patch.object(rdata, "get_api_response", return_value=resp) as api,
    ):
        b.get_history("NIFTY", "NSE_INDEX", "D", "2025-12-24", "2025-12-24")
    params = api.call_args.kwargs["params"]
    assert params["startTime"] == "Dec 24 2025 000000"
    assert params["endTime"] == "Dec 24 2025 235959"


def _history(rows):
    b = _broker()
    session = MagicMock()
    session.__enter__.return_value.query.return_value.filter.return_value.first.return_value = (
        MagicMock(token="26000")
    )
    resp = {"type": "success", "result": {"dataReponse": ",".join(rows)}}
    with (
        patch.object(rdata, "get_br_symbol", return_value="NIFTY 50"),
        patch.object(rdata, "db_session", return_value=session),
        patch.object(rdata, "get_api_response", return_value=resp),
    ):
        return b.get_history("NIFTY", "NSE_INDEX", "D", "2025-08-01", "2025-08-20")


def test_a_candle_whose_close_is_outside_its_range_is_dropped():
    df = _history(
        [
            "1755475200|24938.2|25022.0|24852.85|24884.05|0",  # fine
            "1755561600|24938.2|25022.0|24852.85|24631.30|0",  # close below the low
            "1755648000|0|0|0|155.2|0",  # zero prices
        ]
    )
    assert list(df["close"]) == [24884.05]


def test_an_empty_window_is_an_empty_series_not_an_error():
    b = _broker()
    session = MagicMock()
    session.__enter__.return_value.query.return_value.filter.return_value.first.return_value = (
        MagicMock(token="1")
    )
    with (
        patch.object(rdata, "get_br_symbol", return_value="X"),
        patch.object(rdata, "db_session", return_value=session),
        patch.object(
            rdata,
            "get_api_response",
            return_value={"type": "success", "result": {"dataReponse": ""}},
        ),
    ):
        df = b.get_history("X", "NFO", "1m", "2026-12-01", "2026-12-02")
    assert df.empty and list(df.columns) == ["timestamp", "open", "high", "low", "close", "volume"]


def test_bars_after_the_close_fold_into_the_last_session_bar():
    import pandas as pd

    day = pd.Timestamp("2026-12-07", tz="Asia/Kolkata")
    ts = lambda h, m: int((day + pd.Timedelta(hours=h, minutes=m)).timestamp())  # noqa: E731
    close = ts(15, 30)
    df = pd.DataFrame(
        {
            "timestamp": [ts(15, 28), ts(15, 29), ts(15, 38)],
            "open": [10.0, 10.0, 11.0],
            "high": [10.5, 10.6, 12.0],
            "low": [9.5, 9.9, 10.9],
            "close": [10.0, 10.2, 11.5],
            "volume": [5, 6, 7],
        }
    )
    with patch.object(rdata, "_session_window", return_value=(ts(9, 15), close)):
        out = rdata._fit_to_session(df, "NSE")
    assert list(out["timestamp"]) == [ts(15, 28), ts(15, 29)]
    last = out.iloc[-1]
    assert (last["high"], last["low"], last["close"], last["volume"]) == (12.0, 9.9, 11.5, 13)


def test_a_day_the_calendar_does_not_cover_keeps_every_bar():
    import pandas as pd

    df = pd.DataFrame(
        {
            "timestamp": [1700000000],
            "open": [1.0],
            "high": [1.0],
            "low": [1.0],
            "close": [1.0],
            "volume": [1],
        }
    )
    with patch.object(rdata, "_session_window", return_value=None):
        assert len(rdata._fit_to_session(df, "NSE")) == 1


def test_intraday_bars_sit_on_the_grid_the_session_opens_on_and_never_collide():
    """A finished 2m bar (stamped 11:14:59) and the forming one (11:15:35) used to share a label."""
    from unittest.mock import patch

    import pandas as pd

    from broker.rmoney.api import data

    # Epoch of 2026-12-17 09:15 IST, as the calendar gives the NSE open.
    open_epoch = int(pd.Timestamp("2026-12-17 09:15", tz="Asia/Kolkata").timestamp())

    def stamp(hhmmss):  # RMoney's stamp after the -5:30 shift the caller applies
        return (
            pd.Timestamp(f"2026-12-17 {hhmmss}", tz="Asia/Kolkata")
            .tz_convert("UTC")
            .tz_localize(None)
        )

    stamps = pd.Series([stamp("11:14:59"), stamp("11:15:35")])
    with patch.object(data, "_session_window", return_value=(open_epoch, open_epoch + 22500)):
        two = data._bar_starts(stamps, 120, "NSE")
        thirty = data._bar_starts(pd.Series([stamp("09:44:59"), stamp("09:45:20")]), 1800, "NSE")
    ist = pd.Timedelta(hours=5, minutes=30)
    assert [(t + ist).strftime("%H:%M") for t in two] == ["11:13", "11:15"]
    # 30m bars start 09:15 and 09:45, not on the clock's :00 and :30.
    assert [(t + ist).strftime("%H:%M") for t in thirty] == ["09:15", "09:45"]
