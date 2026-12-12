"""ICICI Direct pacing, quotes and candles: refusals that send nothing, and figures that are never zero-filled."""

from collections import deque
from datetime import UTC, datetime, timedelta, timezone

import pytest

from broker.icicidirect.api import data as data_api
from broker.icicidirect.api import pacer
from broker.icicidirect.api.data import BrokerData, candles_frame, quote_from_row
from broker.icicidirect.api.errors import DAILY_LIMIT, NO_DEPTH, BreezeError
from broker.icicidirect.mapping.instrument import Instrument
from utils.broker_backpressure import BrokerBusyError

IST = timezone(timedelta(hours=5, minutes=30))
EQUITY = Instrument("ALFALAVAL", "NSE", "ALFLAV", "EQ", "", None, 0.05, 1)


@pytest.fixture
def fresh_pacer(monkeypatch):
    now = pacer.time.monotonic()
    monkeypatch.setattr(pacer, "_minute", deque())
    monkeypatch.setattr(pacer, "_day", deque())
    monkeypatch.setattr(pacer, "_orders", deque())
    return now


def test_an_order_past_the_gthread_ceiling_is_refused_and_books_nothing(fresh_pacer, monkeypatch):
    # Ten orders already in the last second: the eleventh would wait about a second.
    pacer._orders.extend([fresh_pacer] * pacer.ORDER_LIMIT)
    monkeypatch.setattr("utils.broker_backpressure.max_queue_wait", lambda kind="data": 0.5)

    with pytest.raises(BrokerBusyError):
        pacer.acquire_slot("order")
    assert len(pacer._minute) == 0
    assert len(pacer._day) == 0
    assert len(pacer._orders) == pacer.ORDER_LIMIT


def test_a_call_with_room_in_the_window_is_booked_at_once(fresh_pacer):
    pacer.acquire_slot("order")
    assert len(pacer._minute) == 1
    assert len(pacer._day) == 1
    assert len(pacer._orders) == 1


def test_the_daily_budget_refuses_with_the_sentence_for_the_day(fresh_pacer):
    pacer._day.extend([fresh_pacer] * pacer.DAY_LIMIT)
    with pytest.raises(BreezeError) as refused:
        pacer.acquire_slot("data")
    assert str(refused.value) == DAILY_LIMIT


def test_an_unknown_pacing_kind_is_a_programming_error(fresh_pacer):
    with pytest.raises(ValueError):
        pacer.acquire_slot("bulk")


def test_quote_keeps_the_prices_breeze_sent_and_drops_the_rest():
    quote = quote_from_row(
        {
            "ltp": "23832.85",
            "best_bid_price": "23832.0",
            "best_offer_price": "23833.8",
            "previous_close": "23785.4",
            "total_quantity_traded": "623325",
        },
        "NIFTY",
    )
    assert quote == {
        "ltp": 23832.85,
        "bid": 23832.0,
        "ask": 23833.8,
        "prev_close": 23785.4,
        "volume": 623325,
    }
    assert "open" not in quote
    assert "oi" not in quote


def test_quote_with_no_last_price_is_refused_not_reported_as_zero():
    with pytest.raises(BreezeError):
        quote_from_row({"ltp": "0.0", "best_bid_price": 0.0}, "ALFALAVAL")
    with pytest.raises(BreezeError):
        quote_from_row({"best_bid_price": "10"}, "ALFALAVAL")


def test_candles_are_stamped_in_ist_and_incomplete_ones_are_left_out():
    frame = candles_frame(
        [
            {
                "datetime": "2025-02-03 09:21:00",
                "open": "1249.85",
                "high": "1250.75",
                "low": "1249.0",
                "close": "1249.95",
                "volume": "1951",
                "open_interest": None,
            },
            {
                "datetime": "2025-02-03 09:22:00",
                "open": "1249.75",
                "high": "1250.5",
                "low": "1249.0",
            },
        ]
    )
    assert len(frame) == 1
    row = frame.iloc[0]
    # 09:21 in IST is 03:51 UTC on the same day.
    assert row["timestamp"] == int(datetime(2025, 2, 3, 3, 51, tzinfo=UTC).timestamp())
    assert row["close"] == pytest.approx(1249.95)
    assert row["volume"] == pytest.approx(1951.0)
    assert row["oi"] == 0.0


def test_a_candle_with_no_volume_keeps_the_row_with_volume_unknown():
    frame = candles_frame(
        [
            {
                "datetime": "2025-02-03 09:21:00",
                "open": "1",
                "high": "2",
                "low": "0.5",
                "close": "1.5",
                "volume": None,
            }
        ]
    )
    assert len(frame) == 1
    assert frame.iloc[0]["volume"] != frame.iloc[0]["volume"]  # NaN: unknown, not zero


def test_history_refuses_an_interval_breeze_does_not_give_before_any_call(monkeypatch):
    monkeypatch.setattr(
        data_api, "unsigned_request", lambda *args, **kwargs: pytest.fail("no call expected")
    )
    with pytest.raises(BreezeError):
        BrokerData("token").get_history("ALFALAVAL", "NSE", "1h", "2025-02-03", "2025-02-03")


def test_history_refuses_a_date_that_is_not_a_day_before_any_call(monkeypatch):
    monkeypatch.setattr(
        data_api, "unsigned_request", lambda *args, **kwargs: pytest.fail("no call expected")
    )
    with pytest.raises(BreezeError):
        BrokerData("token").get_history("ALFALAVAL", "NSE", "1m", "2025-02-30", "2025-03-01")
    with pytest.raises(BreezeError):
        BrokerData("token").get_history("ALFALAVAL", "NSE", "1m", "2025-02-05", "2025-02-01")


def test_history_request_carries_the_breeze_codes(monkeypatch):
    monkeypatch.setenv("BROKER_API_KEY", "app-key-123")
    monkeypatch.setenv("BROKER_API_SECRET", "secret-xyz")
    monkeypatch.setattr(data_api, "resolve_instrument", lambda symbol, exchange: EQUITY)
    seen: list[dict] = []

    def fake_unsigned(method, url, headers, body=None, params=None):
        seen.append({"method": method, "url": url, "headers": headers, "params": params})
        return {"Status": 200, "Error": None, "Success": []}

    monkeypatch.setattr(data_api, "unsigned_request", fake_unsigned)
    frame = BrokerData("session-token").get_history(
        "ALFALAVAL", "NSE", "1m", "2025-02-03", "2025-02-03"
    )

    assert frame.empty
    (call,) = seen
    assert call["url"].endswith("/historicalcharts")
    assert call["headers"]["X-SessionToken"] == "session-token"
    assert call["headers"]["apikey"] == "app-key-123"
    assert call["params"]["interval"] == "1minute"
    assert call["params"]["stock_code"] == "ALFLAV"
    assert call["params"]["exch_code"] == "NSE"
    assert call["params"]["from_date"] == "2025-02-03T00:00:00.000Z"


def test_depth_is_refused_with_the_reason_not_a_padded_ladder():
    # Without this method the shared depth path reports the missing attribute's
    # text to the trader; the refusal carries the sentence that says why.
    with pytest.raises(BreezeError) as refused:
        BrokerData("token").get_depth("SBIN", "NSE")
    assert str(refused.value) == NO_DEPTH
    assert "best bid and offer" in str(refused.value)


def test_quotes_for_an_unsupported_exchange_are_refused_without_a_lookup():
    with pytest.raises(BreezeError):
        BrokerData("token").get_quotes("NIFTY", "NSE_INDEX")
