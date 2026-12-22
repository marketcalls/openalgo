"""Fyers get_history asks for each chunk once (issue #2422).

A chunk Fyers answers with s="no_data" (a weekend, a holiday, dates before
listing) used to be retried three times with 2 + 4 + 6 s of sleep plus 1 s
more, and any other failure was skipped after the same wait, so a rejected
token or a bad symbol came back as an empty success.
"""

import pytest

import broker.fyers.api.data as fyers_data

NO_DATA = {"s": "no_data", "code": 200, "message": "", "candles": []}
BAD_SYMBOL = {"s": "error", "code": -300, "message": "Invalid symbol"}
BLANK_ERROR = {"s": "error", "message": ""}


def _ok(ts):
    return {"s": "ok", "code": 200, "message": "", "candles": [[ts, 1, 2, 0.5, 1.5, 100]]}


@pytest.fixture
def fyers(monkeypatch):
    """Return (run, calls, sleeps): run(replies, start, end) fetches 5m history."""
    calls, sleeps = [], []
    monkeypatch.setattr(fyers_data, "get_br_symbol", lambda symbol, exchange: "NSE:SBIN-EQ")
    monkeypatch.setattr(fyers_data.time, "sleep", sleeps.append)

    def run(replies, start="2026-11-07", end="2026-11-08"):
        queue = list(replies)

        def fake_response(endpoint, auth, *args, **kwargs):
            calls.append(endpoint)
            return queue.pop(0)

        monkeypatch.setattr(fyers_data, "get_api_response", fake_response)
        return fyers_data.BrokerData("token").get_history("SBIN", "NSE", "5m", start, end)

    return run, calls, sleeps


def test_no_data_chunk_is_empty_without_retry(fyers):
    run, calls, sleeps = fyers
    df = run([NO_DATA])
    assert df.empty
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize(
    "reply, reason",
    [(BAD_SYMBOL, "Invalid symbol"), (BLANK_ERROR, "Fyers gave no reason")],
)
def test_failed_chunk_raises_once_with_reason(fyers, reply, reason):
    run, calls, sleeps = fyers
    with pytest.raises(Exception, match=reason):
        run([reply])
    assert len(calls) == 1
    assert sleeps == []


def test_empty_chunk_then_data_returns_the_data(fyers):
    run, calls, sleeps = fyers
    df = run([NO_DATA, _ok(1767000000)], start="2026-08-01", end="2026-11-08")
    assert len(calls) == 2
    assert df["timestamp"].tolist() == [1767000000]
    assert sleeps == []


def test_failure_after_data_is_not_returned_as_partial_success(fyers):
    run, calls, _ = fyers
    with pytest.raises(Exception, match="Invalid symbol"):
        run([_ok(1762400000), BAD_SYMBOL], start="2026-08-01", end="2026-11-08")
    assert len(calls) == 2


# A ten-year daily request for a future failed whole with "6 columns passed,
# passed data had 7 columns": some candles carry open interest and some do not.
@pytest.mark.parametrize(
    "candles, oi",
    [
        ([[1, 1, 2, 0.5, 1.5, 100], [2, 1, 2, 0.5, 1.5, 100, 900]], [0, 900]),
        ([[1, 1, 2, 0.5, 1.5, 100, 900], [2, 1, 2, 0.5, 1.5, 100]], [900, 0]),
        ([[1, 1, 2, 0.5, 1.5, 100, None], [2, 1, 2, 0.5, 1.5, 100, 900]], [0, 900]),
    ],
)
def test_candles_with_and_without_open_interest_share_a_chunk(monkeypatch, candles, oi):
    monkeypatch.setattr(fyers_data, "get_br_symbol", lambda s, e: "NSE:NIFTY26DECFUT")
    monkeypatch.setattr(
        fyers_data, "get_api_response", lambda *a, **k: {"s": "ok", "candles": candles}
    )
    df = fyers_data.BrokerData("token").get_history(
        "NIFTY29DEC26FUT", "NFO", "D", "2026-01-01", "2026-02-01"
    )
    assert df["oi"].tolist() == oi
    assert df["volume"].tolist() == [100, 100]


def test_ten_years_of_daily_data_takes_ten_requests(monkeypatch):
    calls = []
    monkeypatch.setattr(fyers_data, "get_br_symbol", lambda s, e: "NSE:SBIN-EQ")
    monkeypatch.setattr(
        fyers_data, "get_api_response", lambda endpoint, auth: calls.append(endpoint) or NO_DATA
    )
    # 3650 days back, the first load the AmiBroker plugin asks for.
    fyers_data.BrokerData("token").get_history("SBIN", "NSE", "D", "2016-12-24", "2026-12-22")
    assert len(calls) == 10
    assert "range_from=2016-12-24&range_to=2017-12-24&" in calls[0]
    assert "range_from=2017-12-25&" in calls[1]
