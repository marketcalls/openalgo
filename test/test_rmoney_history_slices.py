"""RMoney history: long windows go out in few requests, not 7-day slices."""

from unittest.mock import MagicMock, patch

from broker.rmoney.api import data as rdata


def _broker():
    with patch.object(rdata.BrokerData, "__init__", lambda self, *a, **k: None):
        b = rdata.BrokerData()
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
    with patch.object(rdata, "get_br_symbol", return_value="RELIANCE"), patch.object(
        rdata, "db_session", return_value=session
    ), patch.object(rdata, "get_api_response", return_value=resp) as api:
        b.get_history("RELIANCE", "NSE", timeframe, start, end)
    return api.call_count


def test_thirty_years_of_daily_is_one_request():
    assert _calls("D", "1996-12-16", "2026-12-16") == 1


def test_intraday_goes_in_ninety_day_slices():
    # 120 days: two slices, not eighteen
    assert _calls("15m", "2026-08-18", "2026-12-16") == 2
