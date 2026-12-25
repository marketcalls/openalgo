"""Fyers' native option chain answers the expiry that was asked for.

Fyers answers the nearest expiry unless the request carries that expiry's
`timestamp`, and its rows were matched by strike and type alone, so a later
expiry's chain showed the nearest expiry's LTP, OI and volume under its own
symbols.
"""

import pytest

import broker.fyers.api.data as fyers_data

UNDERLYING = "NSE:NIFTY50-INDEX"
EXPIRIES = [
    {"date": "22-12-2026", "expiry": "1798020000"},
    {"date": "12-01-2027", "expiry": "1799834400"},
]
# Fyers symbol -> OpenAlgo symbol, as the master contract holds them.
MASTER = {
    "NSE:NIFTY26D2225050CE": "NIFTY22DEC2625050CE",
    "NSE:NIFTY26D2225050PE": "NIFTY22DEC2625050PE",
    "NSE:NIFTY2711225050CE": "NIFTY12JAN2725050CE",
    "NSE:NIFTY2711225050PE": "NIFTY12JAN2725050PE",
}


def _answer(prefix, ce_ltp, pe_ltp):
    return {
        "s": "ok",
        "code": 200,
        "data": {
            "expiryData": EXPIRIES,
            "optionsChain": [
                {"symbol": UNDERLYING, "option_type": "", "strike_price": -1, "ltp": 25559.3},
                {
                    "symbol": f"{prefix}25050CE",
                    "option_type": "CE",
                    "strike_price": 25050,
                    "ltp": ce_ltp,
                    "ltpch": 1.5,
                    "bid": ce_ltp - 0.5,
                    "ask": ce_ltp + 0.5,
                    "volume": 10,
                    "oi": 100,
                },
                {
                    "symbol": f"{prefix}25050PE",
                    "option_type": "PE",
                    "strike_price": 25050,
                    "ltp": pe_ltp,
                    "ltpch": -0.5,
                    "bid": pe_ltp - 0.05,
                    "ask": pe_ltp + 0.05,
                    "volume": 20,
                    "oi": 200,
                },
            ],
        },
    }


NEAREST = _answer("NSE:NIFTY26D22", 523.95, 2.35)
LATER = _answer("NSE:NIFTY27112", 745.0, 105.2)


@pytest.fixture
def fyers(monkeypatch):
    """Return (chain, calls): chain(replies, expiry) asks for one expiry's chain."""
    calls = []
    fyers_data._expiry_timestamps.clear()
    monkeypatch.setattr(
        fyers_data, "get_oa_symbol", lambda brsymbol, exchange: MASTER.get(brsymbol)
    )

    def chain(replies, expiry):
        queue = list(replies)

        def fake_response(endpoint, auth, *args, **kwargs):
            calls.append(endpoint)
            return queue.pop(0)

        monkeypatch.setattr(fyers_data, "get_api_response", fake_response)
        return fyers_data.BrokerData("token").get_option_chain(
            UNDERLYING, strikecount=12, expiry=expiry, exchange="NFO"
        )

    yield chain, calls
    fyers_data._expiry_timestamps.clear()


def test_later_expiry_gets_its_own_prices(fyers):
    chain, calls = fyers
    rows = chain([NEAREST, LATER], "12JAN27")
    assert rows[(25050.0, "CE")]["ltp"] == 745.0
    assert rows[(25050.0, "PE")]["ltp"] == 105.2
    assert rows[(25050.0, "PE")]["oi"] == 200
    assert len(calls) == 2
    assert "timestamp" not in calls[0]
    assert calls[1].endswith("&timestamp=1799834400")


def test_later_expiry_is_one_call_once_its_timestamp_is_known(fyers):
    chain, calls = fyers
    chain([NEAREST, LATER], "12JAN27")
    del calls[:]
    rows = chain([LATER], "12JAN27")
    assert rows[(25050.0, "CE")]["ltp"] == 745.0
    assert calls == [
        "/data/options-chain-v3?symbol=NSE%3ANIFTY50-INDEX&strikecount=12&timestamp=1799834400"
    ]


def test_nearest_expiry_is_one_call_without_a_timestamp(fyers):
    chain, calls = fyers
    rows = chain([NEAREST], "22DEC26")
    assert rows[(25050.0, "CE")]["ltp"] == 523.95
    assert len(calls) == 1
    assert "timestamp" not in calls[0]


def test_another_expirys_answer_is_not_used(fyers):
    chain, calls = fyers
    assert chain([NEAREST, NEAREST], "12JAN27") == {}
    assert len(calls) == 2


def test_expiry_fyers_does_not_list_is_not_used(fyers):
    chain, calls = fyers
    assert chain([NEAREST], "19JAN27") == {}
    assert len(calls) == 1


def test_stale_timestamp_is_forgotten_and_the_listed_one_used(fyers):
    chain, calls = fyers
    fyers_data._expiry_timestamps[(UNDERLYING, fyers_data.date(2027, 1, 12))] = "1"
    rows = chain([NEAREST, LATER], "12JAN27")
    assert rows[(25050.0, "CE")]["ltp"] == 745.0
    assert calls[0].endswith("&timestamp=1")
    assert calls[1].endswith("&timestamp=1799834400")


def test_answer_the_master_does_not_know_is_not_used(fyers, monkeypatch):
    chain, calls = fyers
    monkeypatch.setattr(fyers_data, "get_oa_symbol", lambda brsymbol, exchange: None)
    assert chain([NEAREST], "22DEC26") == {}


def test_failed_fetch_is_empty(fyers):
    chain, calls = fyers
    assert chain([{"s": "error", "code": -300, "message": "Invalid symbol"}], "12JAN27") == {}
    assert len(calls) == 1
