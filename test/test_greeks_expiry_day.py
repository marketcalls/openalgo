"""On an expiry day the Greeks price with the time really left, to the settlement cut-off.

Four things are held here.

The time left is the real time. A floor of 0.0001 years (52.56 minutes) once
stood in for it, so a 15 percent option ten minutes from the cut-off read 6.54.

The cut-off of an NFO or BFO series is 15:30 for an index and for a stock. SEBI
circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026 of 15 October 2026 lets a
stock contract trade to 15:45 on its expiry day (para 4.2.5) but settles it, as
it settles an index contract, on the VWAP of the last 30 minutes of continuous
cash trading, which ends at 15:30 (para 4.9.1). A 15:45 cut-off would read
every stock IV low on expiry day, by 37 percent at 15:20. A crypto option on
Delta Exchange India settles at 17:30 IST, and an XAUT one at 21:30.

The cut-off of an MCX or NCO option is the close of that day's session in the
market calendar. It is settled on the daily settlement price of its underlying
future on the option's expiry day (MCX contract specifications, "Due Date Rate
(Final Settlement Price)"), and the session ends at 23:30 or 23:55 with US
daylight saving time, so a fixed 23:30 called a winter contract expired with
25 minutes of trading left.

From the cut-off to the close of that session a leg has no time value and no
implied volatility. A stock option is settled by delivery, so in the money it
is a position in the share with a delta of 1 or -1, which is what a trader
holds between 15:30 and 15:45. An index, currency or crypto option is a fixed
amount of cash by then and its delta is 0. After the close the contract has
expired, and is answered as expired.

Reference prices come from the Black-76 formula written out below with
math.erfc, never from opengreeks, which is the code under test. The calendar is
a real one, on its own tables, seeded by its own functions.
"""

import math
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

os.environ.setdefault("API_KEY_PEPPER", "test-pepper-value-at-least-32-chars")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy.orm import scoped_session, sessionmaker  # noqa: E402

import database.market_calendar_db as mc  # noqa: E402
import services.option_greeks_service as greeks_service  # noqa: E402
from database.engine_factory import create_db_engine  # noqa: E402
from services import gamma_density_service, option_chain_service  # noqa: E402
from services.iv_chart_service import calculate_time_to_expiry_at  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
MINUTES_PER_YEAR = 365 * 24 * 60
TEN_MINUTES_IN_DAYS = 0.0069
NO_SENSITIVITY = {"gamma": 0, "theta": 0, "vega": 0, "rho": 0}


@pytest.fixture(autouse=True)
def calendar(tmp_path, monkeypatch):
    """The market calendar on its own tables, seeded by its own functions."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'calendar.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "db_session", session)
    # update_market_timing also writes the module's defaults for the session.
    monkeypatch.setattr(mc, "DEFAULT_MARKET_TIMINGS", dict(mc.DEFAULT_MARKET_TIMINGS))
    # Swapped by hand: monkeypatch reads the old value with getattr, and a
    # query property read on the declarative base itself raises.
    previous_query = mc.Base.__dict__["query"]
    mc.Base.query = session.query_property()
    try:
        mc.Base.metadata.create_all(engine)
        mc.clear_market_calendar_cache()
        mc.seed_holidays_2026()
        mc.seed_market_timings()
        yield mc
    finally:
        mc.clear_market_calendar_cache()
        mc.Base.query = previous_query
        session.remove()
        engine.dispose()


def _normal_cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def _black76_call(forward, strike, minutes, sigma):
    """Black-76 call at a zero rate: F N(d1) - K N(d2)."""
    spread = sigma * math.sqrt(minutes / MINUTES_PER_YEAR)
    d1 = math.log(forward / strike) / spread + spread / 2
    return forward * _normal_cdf(d1) - strike * _normal_cdf(d1 - spread)


def _black76_gamma(forward, strike, minutes, sigma):
    """Black-76 gamma at a zero rate: n(d1) / (F sigma sqrt(T))."""
    spread = sigma * math.sqrt(minutes / MINUTES_PER_YEAR)
    d1 = math.log(forward / strike) / spread + spread / 2
    return math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi) / (forward * spread)


def _at(monkeypatch, moment):
    """Freeze the Greeks service's clock at an IST moment."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)

    monkeypatch.setattr(greeks_service, "datetime", Clock)


def _ist(day, hour, minute, month=12, year=2026):
    return datetime(year, month, day, hour, minute, tzinfo=IST)


def _settled(monkeypatch, symbol, exchange, spot, moment):
    """The single-leg answer for a leg quoted at 10.4, the clock at ``moment``."""
    _at(monkeypatch, moment)
    ok, response, status = greeks_service.calculate_greeks(
        option_symbol=symbol,
        exchange=exchange,
        spot_price=spot,
        option_price=10.4,
        interest_rate=0.0,
    )
    assert ok and status == 200
    assert response["status"] == "success"
    return response


def _quote_feeds(monkeypatch, spot, premium):
    """Every underlying quoted at ``spot`` and every option at ``premium``, with no forward."""
    monkeypatch.setattr(greeks_service, "_resolve_forward_price", lambda *a, **k: None)
    monkeypatch.setattr(
        "services.quotes_service.get_quotes",
        lambda symbol, exchange, api_key=None: (
            True,
            {"status": "success", "data": {"ltp": spot}},
            200,
        ),
    )
    monkeypatch.setattr(
        "services.quotes_service.get_multiquotes",
        lambda symbols, api_key=None: (
            True,
            {
                "status": "success",
                "results": [
                    {
                        "symbol": item["symbol"],
                        "exchange": item["exchange"],
                        "data": {"ltp": premium},
                    }
                    for item in symbols
                ],
            },
            200,
        ),
    )


def test_the_reference_formula_matches_hand_arithmetic():
    # At the money a Black-76 call is F (2 N(v/2) - 1) with v = sigma sqrt(T).
    # Ten minutes at 15 percent: v = 0.15 * sqrt(10 / 525600) = 0.00065428, and
    # 24000 * 0.00065428 * 0.398942 = 6.2645.
    assert _black76_call(24000.0, 24000.0, 10, 0.15) == pytest.approx(6.2645, abs=1e-4)
    # n(0) / (F v) = 0.398942 / (24000 * 0.00065428) = 0.025406.
    assert _black76_gamma(24000.0, 24000.0, 10, 0.15) == pytest.approx(0.025406, abs=1e-6)


def test_index_option_ten_minutes_out_is_priced_with_ten_minutes(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 20))

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol="NIFTY29DEC2624000CE",
        exchange="NFO",
        spot_price=24000.0,
        option_price=_black76_call(24000.0, 24000.0, 10, 0.15),
        interest_rate=0.0,
    )

    assert ok and status == 200
    assert response["days_to_expiry"] == TEN_MINUTES_IN_DAYS
    assert response["implied_volatility"] == pytest.approx(15.0, abs=0.01)
    assert response["greeks"]["gamma"] == pytest.approx(0.025406, abs=1e-6)


def test_stock_option_ten_minutes_before_1530_is_priced_with_ten_minutes(monkeypatch):
    """A 15:45 cut-off would give 25 minutes here and read this 25 percent option at 15.81."""
    _at(monkeypatch, _ist(29, 15, 20))

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol="RELIANCE29DEC261300CE",
        exchange="NFO",
        spot_price=1300.0,
        option_price=_black76_call(1300.0, 1300.0, 10, 0.25),
        interest_rate=0.0,
    )

    assert ok and status == 200
    assert response["days_to_expiry"] == TEN_MINUTES_IN_DAYS
    assert response["implied_volatility"] == pytest.approx(25.0, abs=0.01)


@pytest.mark.parametrize(
    ("symbol", "exchange", "expiry_code"),
    [
        ("NIFTY29DEC2624000CE", "NFO", "29DEC26"),
        ("RELIANCE29DEC261300CE", "NFO", "29DEC26"),
        ("SENSEX31DEC2680000PE", "BFO", "31DEC26"),
        ("RELIANCE31DEC261300PE", "BFO", "31DEC26"),
    ],
)
def test_time_value_cutoff_is_1530_for_index_and_stock_series(symbol, exchange, expiry_code):
    _, expiry, _, _ = greeks_service.parse_option_symbol(symbol, exchange)
    assert (expiry.hour, expiry.minute) == (15, 30)

    chain_expiry = greeks_service.get_expiry_datetime(expiry_code, exchange)
    assert (chain_expiry.hour, chain_expiry.minute) == (15, 30)


@pytest.mark.parametrize(
    ("symbol", "exchange", "underlying", "expiry_code", "cutoff"),
    [
        ("CRUDEOIL17DEC266000CE", "MCX", "CRUDEOIL", "17DEC26", (23, 55)),
        ("CRUDEOIL17DEC266000CE", "NCO", "CRUDEOIL", "17DEC26", (23, 55)),
        ("USDINR29DEC2690CE", "CDS", "USDINR", "29DEC26", (12, 30)),
        ("BTC25DEC26100000CE", "CRYPTO", "BTC", "25DEC26", (17, 30)),
        ("ETH25DEC264000PE", "CRYPTO", "ETH", "25DEC26", (17, 30)),
        ("XAUT18DEC263780CE", "CRYPTO", "XAUT", "18DEC26", (21, 30)),
    ],
)
def test_cutoff_of_the_other_exchanges(symbol, exchange, underlying, expiry_code, cutoff):
    """The single-leg route, the option chain and Gamma Density take one cut-off for a contract."""
    _, expiry, _, _ = greeks_service.parse_option_symbol(symbol, exchange)
    assert (expiry.day, expiry.hour, expiry.minute) == (int(expiry_code[:2]), *cutoff)

    chain_expiry = greeks_service.get_expiry_datetime(expiry_code, exchange, base_symbol=underlying)
    density_expiry = gamma_density_service._expiry_datetime(expiry_code, exchange, underlying)
    for other in (chain_expiry, density_expiry):
        assert (other.day, other.hour, other.minute) == (int(expiry_code[:2]), *cutoff)


@pytest.mark.parametrize(
    ("symbol", "spot", "moment", "intrinsic", "delta"),
    [
        pytest.param("RELIANCE29DEC261300CE", 1310.0, _ist(29, 15, 35), 10.0, 1.0, id="call-in"),
        pytest.param("RELIANCE29DEC261300PE", 1290.0, _ist(29, 15, 35), 10.0, -1.0, id="put-in"),
        pytest.param("RELIANCE29DEC261300CE", 1290.0, _ist(29, 15, 35), 0, 0.0, id="call-out"),
        pytest.param("RELIANCE29DEC261300PE", 1310.0, _ist(29, 15, 35), 0, 0.0, id="put-out"),
        pytest.param("RELIANCE29DEC261300CE", 1300.0, _ist(29, 15, 35), 0, 0.0, id="call-at"),
        pytest.param("RELIANCE29DEC261300CE", 1310.0, _ist(29, 15, 30), 10.0, 1.0, id="at-1530"),
    ],
)
def test_a_stock_leg_after_the_cutoff_is_its_delivery(
    monkeypatch, symbol, spot, moment, intrinsic, delta
):
    """Between 15:30 and 15:45 an in-the-money stock leg is the share it will be exercised into."""
    response = _settled(monkeypatch, symbol, "NFO", spot, moment)

    assert response["days_to_expiry"] == 0
    assert response["option_price"] == 10.4
    assert response["intrinsic_value"] == intrinsic
    assert response["time_value"] == 0
    assert response["implied_volatility"] is None
    assert response["greeks"] == {"delta": delta, **NO_SENSITIVITY}
    assert response["note"].startswith("Settlement price fixed at 15:30 IST on 29-Dec-2026")
    assert "no time value is left" in response["note"]
    assert "exercised into its underlying" in response["note"]
    assert "judged against spot_price" in response["note"]
    assert "expired" not in response["note"].lower()


@pytest.mark.parametrize(
    ("symbol", "exchange", "spot", "moment"),
    [
        pytest.param("NIFTY29DEC2624000CE", "NFO", 24010.0, _ist(29, 15, 35), id="index-call"),
        pytest.param("NIFTY29DEC2624000PE", "NFO", 23990.0, _ist(29, 15, 35), id="index-put"),
        pytest.param("SENSEX31DEC2680000CE", "BFO", 80010.0, _ist(31, 15, 35), id="bse-index"),
        pytest.param("USDINR29DEC2690CE", "CDS", 100.0, _ist(29, 12, 35), id="currency"),
        pytest.param("BTC25DEC26100000CE", "CRYPTO", 100010.0, _ist(25, 17, 35), id="crypto"),
    ],
)
def test_a_cash_settled_leg_in_the_money_has_no_delta_after_the_cutoff(
    monkeypatch, symbol, exchange, spot, moment
):
    """Its payoff is a fixed amount of cash, so a hedge against it would be a new position."""
    response = _settled(monkeypatch, symbol, exchange, spot, moment)

    assert response["intrinsic_value"] == 10.0
    assert response["implied_volatility"] is None
    assert response["greeks"] == {"delta": 0.0, **NO_SENSITIVITY}
    assert "settles in cash" in response["note"]


def test_a_bfo_stock_leg_is_delivered_like_an_nfo_one(monkeypatch):
    response = _settled(monkeypatch, "RELIANCE31DEC261300PE", "BFO", 1290.0, _ist(31, 15, 35))

    assert response["greeks"] == {"delta": -1.0, **NO_SENSITIVITY}


@pytest.mark.parametrize(
    ("symbol", "spot", "delta", "words"),
    [
        pytest.param(
            "CRUDEOIL17DEC266000CE", 6010.0, 1.0, "exercised into its underlying", id="future"
        ),
        pytest.param("MCXBULLDEX17DEC2620000CE", 20010.0, 0.0, "settles in cash", id="index"),
    ],
)
def test_an_mcx_leg_past_the_cutoff_its_caller_gave(monkeypatch, symbol, spot, delta, words):
    """A caller who knows a contract is settled before the close says when; the session runs on.

    Then an option on a future is the future it becomes, and an option on a
    commodity index is cash.
    """
    _at(monkeypatch, _ist(17, 17, 5))

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol=symbol,
        exchange="MCX",
        spot_price=spot,
        option_price=10.4,
        interest_rate=0.0,
        expiry_time="17:00",
    )

    assert ok and status == 200
    assert response["implied_volatility"] is None
    assert response["greeks"] == {"delta": delta, **NO_SENSITIVITY}
    assert response["note"].startswith("Settlement price fixed at 17:00 IST on 17-Dec-2026")
    assert words in response["note"]


@pytest.mark.parametrize(
    ("underlying", "exchange", "delivers"),
    [
        ("RELIANCE", "NFO", True),
        ("RELIANCE", "BFO", True),
        ("CRUDEOIL", "MCX", True),
        ("NIFTY", "NFO", False),
        ("NIFTYFPI", "NFO", False),
        ("SENSEX", "BFO", False),
        ("MCXBULLDEX", "MCX", False),
        ("USDINR", "CDS", False),
        ("USDINR", "BCD", False),
        ("BTC", "CRYPTO", False),
        ("RELIANCE", "NCO", False),
    ],
)
def test_only_stock_and_commodity_options_are_settled_by_delivery(underlying, exchange, delivers):
    assert greeks_service.exercise_delivers_underlying(underlying, exchange) is delivers


def test_multi_leg_answer_after_the_cutoff_matches_the_single_leg_one(monkeypatch):
    """Position delta at 15:35 on a stock expiry day counts the two legs that will be delivered."""
    _at(monkeypatch, _ist(29, 15, 35))
    _quote_feeds(monkeypatch, spot=1310.0, premium=10.4)

    ok, response, status = greeks_service.get_multi_option_greeks(
        [
            {"symbol": "RELIANCE29DEC261300CE", "exchange": "NFO"},
            {"symbol": "RELIANCE29DEC261320PE", "exchange": "NFO"},
            {"symbol": "RELIANCE29DEC261320CE", "exchange": "NFO"},
        ]
    )

    legs = response["data"]
    assert ok and status == 200
    assert response["summary"] == {"total": 3, "success": 3, "failed": 0}
    assert [leg["intrinsic_value"] for leg in legs] == [10.0, 10.0, 0]
    assert [leg["time_value"] for leg in legs] == [0, 0, 0]
    assert [leg["implied_volatility"] for leg in legs] == [None, None, None]
    assert [leg["greeks"] for leg in legs] == [
        {"delta": 1.0, **NO_SENSITIVITY},
        {"delta": -1.0, **NO_SENSITIVITY},
        {"delta": 0.0, **NO_SENSITIVITY},
    ]


def test_multi_leg_answer_after_the_expiry_session_is_the_expired_one(monkeypatch):
    """An expired leg does not fail the basket, and carries no Greeks."""
    _at(monkeypatch, _ist(29, 15, 50))
    _quote_feeds(monkeypatch, spot=1310.0, premium=10.4)

    ok, response, status = greeks_service.get_multi_option_greeks(
        [{"symbol": "RELIANCE29DEC261300CE", "exchange": "NFO"}]
    )

    (leg,) = response["data"]
    assert ok and status == 200
    assert response["summary"] == {"total": 1, "success": 1, "failed": 0}
    assert leg["implied_volatility"] is None
    assert (leg["intrinsic_value"], leg["time_value"]) == (10.0, 0)
    assert leg["greeks"] == {"delta": 0, **NO_SENSITIVITY}
    assert leg["note"] == "Option has expired - Greeks are no longer applicable"


@pytest.mark.parametrize(
    ("moment", "delta_of_the_leg"),
    [
        pytest.param(_ist(29, 15, 35), 0.0, id="settled-window"),
        pytest.param(_ist(29, 15, 50), 0, id="after-the-session"),
    ],
)
def test_a_stale_price_on_an_out_of_the_money_leg_has_no_time_value_once_settled(
    monkeypatch, moment, delta_of_the_leg
):
    """A last trade of 12.5 on the 1320 call with the stock at 1310 is not 12.5 of time value."""
    _at(monkeypatch, moment)
    _quote_feeds(monkeypatch, spot=1310.0, premium=12.5)

    ok, response, status = greeks_service.get_multi_option_greeks(
        [{"symbol": "RELIANCE29DEC261320CE", "exchange": "NFO"}]
    )

    (leg,) = response["data"]
    assert ok and status == 200
    assert (leg["status"], leg["option_price"]) == ("success", 12.5)
    assert (leg["intrinsic_value"], leg["time_value"]) == (0, 0)
    assert leg["implied_volatility"] is None
    assert leg["greeks"] == {"delta": delta_of_the_leg, **NO_SENSITIVITY}


def test_one_minute_before_the_cutoff_the_leg_still_has_greeks(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 29))

    ok, response, _ = greeks_service.calculate_greeks(
        option_symbol="RELIANCE29DEC261300CE",
        exchange="NFO",
        spot_price=1300.0,
        option_price=_black76_call(1300.0, 1300.0, 1, 0.25),
        interest_rate=0.0,
    )

    assert ok
    assert response["implied_volatility"] == pytest.approx(25.0, abs=0.01)
    assert response["greeks"]["delta"] == pytest.approx(0.5, abs=0.001)


def test_a_bad_price_is_refused_before_the_cutoff_answer(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 35))

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol="RELIANCE29DEC261300CE",
        exchange="NFO",
        spot_price=1310.0,
        option_price=0.0,
    )

    assert not ok and status == 400
    assert response["message"] == "Spot price and option price must be positive"


@pytest.mark.parametrize(
    ("symbol", "exchange", "forward", "sigma"),
    [
        ("CRUDEOIL17DEC266000CE", "MCX", 6000.0, 0.40),
        ("USDINR29DEC2690CE", "CDS", 90.0, 0.05),
        ("BTC25DEC26100000CE", "CRYPTO", 100000.0, 0.60),
    ],
)
def test_other_exchanges_price_with_the_time_left_to_their_own_cutoff(
    monkeypatch, symbol, exchange, forward, sigma
):
    _, expiry, strike, _ = greeks_service.parse_option_symbol(symbol, exchange)
    cutoff = expiry.replace(tzinfo=IST)

    for minutes, days in ((10, TEN_MINUTES_IN_DAYS), (120, 0.0833)):
        _at(monkeypatch, cutoff - timedelta(minutes=minutes))
        ok, response, _ = greeks_service.calculate_greeks(
            option_symbol=symbol,
            exchange=exchange,
            spot_price=forward,
            option_price=_black76_call(forward, strike, minutes, sigma),
            interest_rate=0.0,
        )
        assert ok
        assert response["days_to_expiry"] == days
        assert response["implied_volatility"] == pytest.approx(sigma * 100, abs=0.01)

    _at(monkeypatch, cutoff)
    ok, response, _ = greeks_service.calculate_greeks(
        option_symbol=symbol, exchange=exchange, spot_price=forward, option_price=1.0
    )
    assert ok
    assert response["implied_volatility"] is None


@pytest.mark.parametrize(
    ("symbol", "forward", "day", "alive_at", "minutes_left", "days", "settled_at", "cutoff"),
    [
        pytest.param(
            "BTC25DEC26100000CE", 100000.0, 25, (16, 0), 90, 0.0625, (17, 35), "17:30", id="btc"
        ),
        pytest.param(
            "XAUT18DEC263780CE", 3780.0, 18, (18, 0), 210, 0.1458, (21, 35), "21:30", id="xaut"
        ),
    ],
)
def test_a_crypto_option_keeps_its_time_value_to_its_own_settlement(
    monkeypatch, symbol, forward, day, alive_at, minutes_left, days, settled_at, cutoff
):
    """At 16:00 IST a BTC option has 90 minutes left, where a 15:30 cut-off called it expired."""
    _at(monkeypatch, _ist(day, *alive_at))
    ok, response, _ = greeks_service.calculate_greeks(
        option_symbol=symbol,
        exchange="CRYPTO",
        spot_price=forward,
        option_price=_black76_call(forward, forward, minutes_left, 0.60),
        interest_rate=0.0,
    )
    assert ok
    assert response["days_to_expiry"] == days
    assert response["implied_volatility"] == pytest.approx(60.0, abs=0.01)
    assert response["greeks"]["delta"] == pytest.approx(0.5, abs=0.005)

    response = _settled(monkeypatch, symbol, "CRYPTO", forward + 10.0, _ist(day, *settled_at))
    assert response["intrinsic_value"] == 10.0
    assert response["implied_volatility"] is None
    assert response["greeks"] == {"delta": 0.0, **NO_SENSITIVITY}
    assert response["note"].startswith(f"Settlement price fixed at {cutoff} IST on {day}-Dec-2026")


def test_option_chain_greeks_use_the_same_ten_minutes(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 20))
    call = {"ltp": _black76_call(24000.0, 24000.0, 10, 0.15)}

    option_chain_service._attach_chain_greeks(
        [{"strike": 24000.0, "ce": call, "pe": None}],
        greeks_service.get_expiry_datetime("29DEC26", "NFO"),
        24000.0,
        0.0,
        "NFO",
        delivers_underlying=False,
    )

    assert call["implied_volatility"] == pytest.approx(15.0, abs=0.01)
    assert call["gamma"] == pytest.approx(0.025406, abs=1e-6)


@pytest.mark.parametrize(
    ("delivers_underlying", "deltas"),
    [
        pytest.param(True, [1.0, 0.0, 0.0, -1.0], id="stock"),
        pytest.param(False, [0.0, 0.0, 0.0, 0.0], id="index"),
    ],
)
def test_option_chain_carries_the_settled_greeks_after_the_cutoff(
    monkeypatch, delivers_underlying, deltas
):
    """The browser shows the chain's Greeks after the cut-off, so the chain gives the same answer."""
    _at(monkeypatch, _ist(29, 15, 35))
    chain: list[dict[str, Any]] = [
        {"strike": 1300.0, "ce": {"ltp": 10.4}, "pe": {"ltp": 0.05}},
        {"strike": 1320.0, "ce": {"ltp": 0.05}, "pe": None},
        {"strike": 1320.0, "ce": None, "pe": {"ltp": 10.4}},
    ]

    option_chain_service._attach_chain_greeks(
        chain,
        greeks_service.get_expiry_datetime("29DEC26", "NFO"),
        1310.0,
        0.0,
        "NFO",
        delivers_underlying=delivers_underlying,
    )

    legs = [chain[0]["ce"], chain[0]["pe"], chain[1]["ce"], chain[2]["pe"]]
    assert [leg["delta"] for leg in legs] == deltas
    for leg in legs:
        assert (leg["gamma"], leg["theta"], leg["vega"]) == (0, 0, 0)
        assert "implied_volatility" not in leg


def test_option_chain_carries_no_greeks_once_the_expiry_session_has_closed(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 50))
    chain: list[dict[str, Any]] = [{"strike": 1300.0, "ce": {"ltp": 10.4}, "pe": {"ltp": 0.05}}]

    option_chain_service._attach_chain_greeks(
        chain,
        greeks_service.get_expiry_datetime("29DEC26", "NFO"),
        1310.0,
        0.0,
        "NFO",
        delivers_underlying=True,
    )

    assert chain == [{"strike": 1300.0, "ce": {"ltp": 10.4}, "pe": {"ltp": 0.05}}]


def _chain_symbols(base, expiry, strikes_with_labels, exchange):
    leg = {"exists": True, "label": "ATM", "lotsize": 1, "tick_size": 0.05}
    return [
        {
            "strike": item["strike"],
            "ce": {**leg, "symbol": f"{base}{expiry}{int(item['strike'])}CE"},
            "pe": {**leg, "symbol": f"{base}{expiry}{int(item['strike'])}PE"},
        }
        for item in strikes_with_labels
    ]


@pytest.mark.parametrize(
    ("underlying", "exchange", "spot", "strikes", "deltas"),
    [
        pytest.param(
            "RELIANCE",
            "NSE",
            1305.0,
            [1280.0, 1300.0, 1320.0],
            [(1.0, 0.0), (0.0, -1.0)],
            id="stock",
        ),
        pytest.param(
            "NIFTY",
            "NSE_INDEX",
            24010.0,
            [23950.0, 24000.0, 24050.0],
            [(0.0, 0.0), (0.0, 0.0)],
            id="index",
        ),
    ],
)
def test_option_chain_api_after_the_cutoff_tells_a_stock_series_from_an_index_one(
    monkeypatch, underlying, exchange, spot, strikes, deltas
):
    """With no option quotes the chain's forward is the underlying price, which decides moneyness."""
    _at(monkeypatch, _ist(29, 15, 35))
    oc = option_chain_service
    monkeypatch.setattr(oc, "get_quotes", lambda **k: (True, {"data": {"ltp": spot}}, 200))
    monkeypatch.setattr(oc, "get_available_strikes", lambda *a: strikes)
    monkeypatch.setattr(oc, "get_option_symbols_for_chain", _chain_symbols)
    monkeypatch.setattr(oc, "get_auth_token_broker", lambda *a, **k: (None, None, None))
    monkeypatch.setattr(oc, "get_multiquotes", lambda **k: (True, {"results": []}, 200))

    ok, body, status = oc.get_option_chain(
        underlying, exchange, "29DEC26", 1, "key", with_greeks=True
    )

    assert ok and status == 200
    assert body["expiry_ts"] == int(_ist(29, 15, 30).timestamp())
    below, above = (row for row in body["chain"] if row["strike"] != strikes[1])
    assert [(row["ce"]["delta"], row["pe"]["delta"]) for row in (below, above)] == deltas
    assert "implied_volatility" not in below["ce"]


def test_option_chain_after_the_cutoff_judges_moneyness_against_the_checked_forward(monkeypatch):
    """A stale ATM pair is outvoted by the strikes around it, after the cut-off as before it.

    At 15:35 the legs trade at their intrinsic value against a settlement of
    about 1312. The ATM pair still holds a call of 50, which implies 1349.95,
    and the underlying quote reads 1300. The four strikes around the ATM one
    imply 1311.95 or 1312.05, so the forward is their median, 1312: the 1300
    call is in the money and the 1320 call is not. Judged against the
    underlying the 1300 call would be at the money (delta 0), and judged
    against the ATM pair the 1320 call would be in it (delta 1).
    """
    _at(monkeypatch, _ist(29, 15, 35))
    premiums = {
        1260.0: (52.0, 0.05),
        1280.0: (32.0, 0.05),
        1300.0: (50.0, 0.05),
        1320.0: (0.05, 8.0),
        1340.0: (0.05, 28.0),
    }
    quotes = {
        f"RELIANCE29DEC26{int(strike)}{kind}": ltp
        for strike, (call, put) in premiums.items()
        for kind, ltp in (("CE", call), ("PE", put))
    }
    oc = option_chain_service
    monkeypatch.setattr(oc, "get_quotes", lambda **k: (True, {"data": {"ltp": 1300.0}}, 200))
    monkeypatch.setattr(oc, "get_available_strikes", lambda *a: list(premiums))
    monkeypatch.setattr(oc, "get_option_symbols_for_chain", _chain_symbols)
    monkeypatch.setattr(oc, "get_auth_token_broker", lambda *a, **k: (None, None, None))
    monkeypatch.setattr(
        oc,
        "get_multiquotes",
        lambda symbols, api_key=None: (
            True,
            {
                "results": [
                    {"symbol": item["symbol"], "data": {"ltp": quotes[item["symbol"]]}}
                    for item in symbols
                ]
            },
            200,
        ),
    )

    ok, body, status = oc.get_option_chain("RELIANCE", "NSE", "29DEC26", 2, "key", with_greeks=True)

    assert ok and status == 200
    assert (body["forward_price"], body["forward_source"]) == (1312.0, "strikes_around_atm")
    deltas = {row["strike"]: (row["ce"]["delta"], row["pe"]["delta"]) for row in body["chain"]}
    assert deltas == {
        1260.0: (1.0, 0.0),
        1280.0: (1.0, 0.0),
        1300.0: (1.0, 0.0),
        1320.0: (0.0, -1.0),
        1340.0: (0.0, -1.0),
    }


def test_xaut_option_chain_at_1800_still_has_implied_volatility(monkeypatch):
    """XAUT settles at 21:30 IST, four hours after BTC and ETH, so its chain is alive at 18:00."""
    _at(monkeypatch, _ist(18, 18, 0))
    premium = _black76_call(3780.0, 3780.0, 210, 0.60)

    class BrokerData:
        def __init__(self, auth):
            pass

        def get_quotes(self, symbol, exchange):
            return {"ltp": 3780.0 if symbol == "XAUTUSDFUT" else premium}

    oc = option_chain_service
    monkeypatch.setattr(oc, "fno_search_symbols", lambda **k: [{"symbol": "XAUTUSDFUT"}])
    monkeypatch.setattr(oc, "get_auth_token_broker", lambda *a, **k: ("token", None, "delta"))
    monkeypatch.setattr(
        oc, "import_broker_module", lambda broker: type("Module", (), {"BrokerData": BrokerData})
    )
    monkeypatch.setattr(oc, "get_available_strikes", lambda *a: [3760.0, 3780.0, 3800.0])
    monkeypatch.setattr(oc, "get_option_symbols_for_chain", _chain_symbols)

    ok, body, status = oc.get_option_chain("XAUT", "CRYPTO", "18DEC26", 0, "key", with_greeks=True)

    assert ok and status == 200
    assert body["expiry_ts"] == int(_ist(18, 21, 30).timestamp())
    (at_the_money,) = (row for row in body["chain"] if row["strike"] == 3780.0)
    assert at_the_money["ce"]["implied_volatility"] == pytest.approx(60.0, abs=0.01)


def test_iv_chart_candle_ten_minutes_out_has_ten_minutes():
    _, expiry, _, _ = greeks_service.parse_option_symbol("NIFTY29DEC2624000CE", "NFO")

    years, days = calculate_time_to_expiry_at(pd.Timestamp("2026-12-29 15:20:00"), expiry)

    assert years == pytest.approx(10 / MINUTES_PER_YEAR, rel=1e-12)
    assert days == pytest.approx(10 / 1440, rel=1e-12)


WINTER_CALL = "CRUDEOIL17DEC266000CE"  # Thursday 17 December 2026: MCX closes at 23:55
SUMMER_CALL = "CRUDEOIL16JUL266000CE"  # Thursday 16 July 2026: MCX closes at 23:30


def _crude_call(monkeypatch, symbol, moment, minutes_left):
    """The answer for a 40 percent at-the-money CRUDEOIL call priced for the minutes left."""
    _at(monkeypatch, moment)
    return greeks_service.calculate_greeks(
        option_symbol=symbol,
        exchange="MCX",
        spot_price=6000.0,
        option_price=_black76_call(6000.0, 6000.0, minutes_left, 0.40),
        interest_rate=0.0,
    )


@pytest.fixture
def summer_close(calendar):
    """MCX at its summer close, set the way an admin sets it on the market timings page."""
    assert calendar.update_market_timing("MCX", "09:00", "23:30")


@pytest.mark.parametrize(
    ("clock", "minutes_left", "days"),
    [
        pytest.param((23, 20), 35, 0.0243, id="2320"),
        pytest.param((23, 29), 26, 0.0181, id="2329"),
        pytest.param((23, 35), 20, 0.0139, id="2335"),
        pytest.param((23, 50), 5, 0.0035, id="2350"),
    ],
)
def test_mcx_winter_expiry_day_is_priced_to_the_2355_close(monkeypatch, clock, minutes_left, days):
    """A fixed 23:30 read this 40 percent option at 74.8 at 23:20 and called it settled at 23:35."""
    ok, response, status = _crude_call(monkeypatch, WINTER_CALL, _ist(17, *clock), minutes_left)

    assert ok and status == 200
    assert response["days_to_expiry"] == days
    assert response["implied_volatility"] == pytest.approx(40.0, abs=0.01)
    assert response["greeks"]["delta"] == pytest.approx(0.5, abs=0.001)


def test_mcx_winter_contract_has_expired_after_the_2355_close(monkeypatch):
    ok, response, status = _crude_call(monkeypatch, WINTER_CALL, _ist(17, 23, 58), 5)

    assert not ok and status == 400
    assert response == {"status": "error", "message": "Option has expired on 17-Dec-2026"}


def test_mcx_summer_expiry_day_follows_the_calendars_2330_close(monkeypatch, summer_close):
    ok, response, status = _crude_call(monkeypatch, SUMMER_CALL, _ist(16, 23, 20, month=7), 10)

    assert ok and status == 200
    assert response["days_to_expiry"] == TEN_MINUTES_IN_DAYS
    assert response["implied_volatility"] == pytest.approx(40.0, abs=0.01)

    ok, response, status = _crude_call(monkeypatch, SUMMER_CALL, _ist(16, 23, 35, month=7), 5)

    assert not ok and status == 400
    assert response == {"status": "error", "message": "Option has expired on 16-Jul-2026"}


def test_mcx_chain_and_gamma_density_follow_the_same_calendar_close(summer_close):
    chain_expiry = greeks_service.get_expiry_datetime("16JUL26", "MCX", base_symbol="CRUDEOIL")
    density_expiry = gamma_density_service._expiry_datetime("16JUL26", "MCX", "CRUDEOIL")

    assert chain_expiry == _ist(16, 23, 30, month=7)
    assert density_expiry == datetime(2026, 7, 16, 23, 30)


def test_the_calendar_is_asked_about_the_expiry_day_itself():
    """Sunday 8 November 2026 held a Muhurat session to 15:30; any other MCX day runs to 23:55."""
    parsed_expiry = greeks_service.parse_option_symbol("CRUDEOIL08NOV266000CE", "MCX")[1]
    chain_expiry = greeks_service.get_expiry_datetime("08NOV26", "MCX", base_symbol="CRUDEOIL")
    density_expiry = gamma_density_service._expiry_datetime("08NOV26", "MCX", "CRUDEOIL")

    assert parsed_expiry.replace(tzinfo=None) == datetime(2026, 11, 8, 15, 30)
    assert chain_expiry == _ist(8, 15, 30, month=11)
    assert density_expiry == datetime(2026, 11, 8, 15, 30)


def test_a_session_that_runs_past_midnight_still_expires_on_its_own_day(calendar):
    """The 2026 calendar once carried a Muhurat guess that ran MCX to 00:15 the next morning."""
    evening = _ist(15, 18, 0, month=1, year=2027)
    after_midnight = _ist(16, 0, 15, month=1, year=2027)
    calendar._seed_holidays(
        [
            {
                "date": "2027-01-15",
                "description": "A session that runs past midnight",
                "holiday_type": "SPECIAL_SESSION",
                "closed": [],
                "open": [
                    {
                        "exchange": "MCX",
                        "start_time": int(evening.timestamp() * 1000),
                        "end_time": int(after_midnight.timestamp() * 1000),
                    }
                ],
            }
        ],
        2027,
    )
    calendar.clear_market_calendar_cache()

    assert greeks_service.session_close("MCX", date(2027, 1, 15)) == after_midnight
    assert greeks_service.get_expiry_datetime("15JAN27", "MCX") == _ist(
        15, 23, 59, month=1, year=2027
    )


def test_session_close_is_the_calendars_for_the_date():
    assert greeks_service.session_close("MCX", date(2026, 12, 17)) == _ist(17, 23, 55)
    assert greeks_service.session_close("NFO", date(2026, 12, 29)) == _ist(29, 15, 45)
    assert greeks_service.session_close("CDS", date(2026, 12, 29)) == _ist(29, 17, 0)


def test_session_close_on_a_special_session_day_is_that_sessions():
    """Muhurat trading on Sunday 8 November 2026 ran 14:20 to 15:30 on MCX."""
    assert greeks_service.session_close("MCX", date(2026, 11, 8)) == _ist(8, 15, 30, month=11)


def test_session_close_on_a_date_with_no_session_is_the_regular_close():
    sunday = date(2026, 12, 20)

    assert greeks_service.session_close("MCX", sunday) == _ist(20, 23, 55)
    assert greeks_service.session_close("NCDEX", sunday) is None


def test_session_close_on_a_date_with_no_session_is_the_close_an_admin_set(summer_close):
    sunday = date(2026, 7, 19)

    assert greeks_service.session_close("MCX", sunday) == _ist(19, 23, 30, month=7)


@pytest.mark.parametrize(
    ("symbol", "exchange", "moment"),
    [
        pytest.param("RELIANCE29DEC261300CE", "NFO", _ist(29, 15, 45), id="stock"),
        pytest.param("NIFTY29DEC2624000CE", "NFO", _ist(29, 15, 45), id="index"),
        pytest.param("USDINR29DEC2690CE", "CDS", _ist(29, 17, 0), id="currency"),
        pytest.param("BTC25DEC26100000CE", "CRYPTO", _ist(25, 23, 59), id="crypto"),
    ],
)
def test_the_settled_answer_lasts_to_the_close_of_the_expiry_session(
    monkeypatch, symbol, exchange, moment
):
    response = _settled(monkeypatch, symbol, exchange, 100000.0, moment)

    assert response["implied_volatility"] is None
    assert response["note"].startswith("Settlement price fixed at")


@pytest.mark.parametrize(
    ("symbol", "exchange", "moment", "expired_on"),
    [
        pytest.param(
            "RELIANCE29DEC261300CE", "NFO", _ist(29, 15, 46), "29-Dec-2026", id="stock-after-close"
        ),
        pytest.param(
            "RELIANCE29DEC261300CE",
            "NFO",
            _ist(12, 10, 0, month=1, year=2027),
            "29-Dec-2026",
            id="stock-two-weeks-on",
        ),
        pytest.param(
            "NIFTY29DEC2624000CE", "NFO", _ist(29, 15, 46), "29-Dec-2026", id="index-after-close"
        ),
        pytest.param(
            "USDINR29DEC2690CE", "CDS", _ist(29, 17, 1), "29-Dec-2026", id="currency-after-close"
        ),
        pytest.param(
            "BTC25DEC26100000CE", "CRYPTO", _ist(26, 0, 0), "25-Dec-2026", id="crypto-next-day"
        ),
        pytest.param(
            "GUARSEED18DEC265000CE", "NCDEX", _ist(18, 15, 31), "18-Dec-2026", id="no-calendar"
        ),
    ],
)
def test_after_the_expiry_session_a_leg_is_answered_as_expired(
    monkeypatch, symbol, exchange, moment, expired_on
):
    """Two weeks on, a delta of 1 against that day's price would describe nothing a trader holds."""
    _at(monkeypatch, moment)

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol=symbol, exchange=exchange, spot_price=100000.0, option_price=10.4
    )

    assert not ok and status == 400
    assert response == {"status": "error", "message": f"Option has expired on {expired_on}"}
