"""A fixed option chain on reference prices, and the fakes that serve it to the analytics services.

Every leg is priced by the Black-76 reference at one flat volatility off a
forward above spot, as an index chain in contango is. A service that prices
off the forward therefore reads the same volatility on every leg, a call and
a put at one strike agree, and the smile is flat; one that prices off spot
does not. The expected values live in ``data/option_chain.json``, written by
``python -m evals.math.vectors`` from the reference alone.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from evals.math import reference

IST = ZoneInfo("Asia/Kolkata")
UNDERLYING = "NIFTY"
SPOT = 24000.0
LOT = 75
SIGMA = 0.15
STRIKE_STEP = 50.0
NOW = datetime(2026, 12, 23, 15, 30, tzinfo=IST)
MINUTES_PER_YEAR = 365 * 24 * 60

#: Expiry code -> forward; the time left runs to the reference's settlement cut-off.
EXPIRIES: dict[str, float] = {"30DEC26": 24060.0, "27JAN27": 24300.0}
NEAR = "30DEC26"
STRIKES: tuple[float, ...] = tuple(23500.0 + STRIKE_STEP * i for i in range(21))
CALL_OI_LOTS: tuple[int, ...] = (
    20,
    25,
    30,
    40,
    50,
    60,
    80,
    100,
    120,
    150,
    200,
    300,
    450,
    600,
    500,
    400,
    300,
    200,
    150,
    100,
    80,
)
PUT_OI_LOTS: tuple[int, ...] = (
    90,
    120,
    160,
    220,
    300,
    420,
    560,
    480,
    380,
    300,
    260,
    180,
    120,
    90,
    70,
    50,
    40,
    30,
    25,
    20,
    15,
)


def days(expiry: str, now: datetime = NOW) -> float:
    return (reference.expiry_instant(expiry) - now).total_seconds() / 86400


def years(expiry: str) -> float:
    return days(expiry) * 1440 / MINUTES_PER_YEAR


def forward(expiry: str) -> float:
    return EXPIRIES[expiry]


def symbol(expiry: str, strike: float, kind: str) -> str:
    return f"{UNDERLYING}{expiry}{int(strike)}{kind}"


def price(expiry: str, strike: float, kind: str) -> float:
    flag = "c" if kind == "CE" else "p"
    option = reference.Option(flag, forward(expiry), strike, years(expiry), 0.0, SIGMA)
    return reference.black76(option)["price"]


def gamma(expiry: str, strike: float) -> float:
    option = reference.Option("c", forward(expiry), strike, years(expiry), 0.0, SIGMA)
    return reference.black76(option)["gamma"]


def chain_rows(
    expiry: str = NEAR, call_oi_lots: Sequence[int] = CALL_OI_LOTS
) -> list[dict[str, Any]]:
    """The chain as ``get_option_chain`` returns it: one row per strike, OI in units."""
    rows = []
    for index, strike in enumerate(STRIKES):
        legs = {}
        for kind, lots in (("CE", call_oi_lots[index]), ("PE", PUT_OI_LOTS[index])):
            legs[kind.lower()] = {
                "symbol": symbol(expiry, strike, kind),
                "ltp": price(expiry, strike, kind),
                "oi": lots * LOT,
                "volume": lots * LOT * 3,
                "lotsize": LOT,
            }
        rows.append({"strike": strike, **legs})
    return rows


def chain_response(
    expiry: str = NEAR, call_oi_lots: Sequence[int] = CALL_OI_LOTS
) -> dict[str, Any]:
    return {
        "status": "success",
        "underlying": UNDERLYING,
        "underlying_ltp": SPOT,
        "atm_strike": 24000.0,
        "expiry_date": expiry,
        "chain": chain_rows(expiry, call_oi_lots),
    }


def clock_at(moment: datetime) -> type[datetime]:
    """``datetime`` with ``now`` fixed at ``moment``, for a module that reads the clock by that name."""

    class FrozenClock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> FrozenClock:
            stamp = moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)
            return cls(
                stamp.year,
                stamp.month,
                stamp.day,
                stamp.hour,
                stamp.minute,
                stamp.second,
                stamp.microsecond,
                tzinfo=stamp.tzinfo,
            )

    return FrozenClock


class ChainFakes:
    """The broker-backed calls the analytics services make, answered from the fixed chain."""

    def __init__(self, call_oi_lots: Sequence[int] = CALL_OI_LOTS) -> None:
        self.call_oi_lots = tuple(call_oi_lots)

    def get_option_chain(
        self, underlying: str, exchange: str, expiry_date: str, **_: Any
    ) -> tuple[bool, dict[str, Any], int]:
        return True, chain_response(expiry_date.upper(), self.call_oi_lots), 200

    def nearest_futures_price(self, *_: Any, expiry_date: str = NEAR, **__: Any) -> float:
        return forward(expiry_date.upper())

    def synthetic_future(
        self, base: str, _exchange: str, expiry: str, _api_key: Any
    ) -> tuple[bool, dict[str, Any], int]:
        atm = 24000.0
        value = atm + price(expiry, atm, "CE") - price(expiry, atm, "PE")
        return True, {"status": "success", "synthetic_future_price": round(value, 2)}, 200

    def get_quotes(self, symbol: str, exchange: str, **_: Any) -> tuple[bool, dict[str, Any], int]:
        return True, {"status": "success", "data": {"ltp": SPOT}}, 200

    def get_available_strikes(
        self, _base: str, _expiry: str, _kind: str, _exchange: str
    ) -> list[float]:
        return list(STRIKES)

    def get_multiquotes(
        self, symbols: Sequence[Mapping[str, str]], **_: Any
    ) -> tuple[bool, dict[str, Any], int]:
        results = []
        for item in symbols:
            name = str(item["symbol"])
            expiry = next(code for code in EXPIRIES if code in name)
            kind = name[-2:]
            strike = float(name[len(UNDERLYING) + len(expiry) : -2])
            results.append({"symbol": name, "data": {"ltp": price(expiry, strike, kind)}})
        return True, {"status": "success", "results": results}, 200


@contextmanager
def frozen_greeks_clock(moment: datetime = NOW) -> Iterator[None]:
    """The greeks service reads ``moment`` for time to expiry."""
    import services.option_greeks_service as greeks
    from evals.math.cases import swapped

    with swapped((greeks, "datetime", clock_at(moment))):
        yield


def table() -> dict[str, Any]:
    """The chain's reference answers: prices, gamma, OI totals, PCR, max pain and GEX."""
    rows = chain_rows()
    calls = [row["ce"]["oi"] for row in rows]
    puts = [row["pe"]["oi"] for row in rows]
    pain = reference.max_pain(STRIKES, calls, puts)
    per_strike = []
    for row, call_units, put_units in zip(rows, calls, puts, strict=True):
        strike_gamma = gamma(NEAR, row["strike"])
        per_strike.append(
            {
                "strike": row["strike"],
                "ce_price": row["ce"]["ltp"],
                "pe_price": row["pe"]["ltp"],
                "gamma": strike_gamma,
                "ce_gex": reference.dashboard_gex(strike_gamma, call_units),
                "pe_gex": reference.dashboard_gex(strike_gamma, put_units),
                "net_gex": reference.dashboard_gex(strike_gamma, call_units - put_units),
            }
        )
    return {
        "about": "A NIFTY-like chain priced by the Black-76 reference at one flat volatility off a forward above spot, with its reference answers. GEX is the GEX Dashboard's own definition, gamma times the open interest in units. Written by python -m evals.math.vectors.",
        "spot": SPOT,
        "sigma_pct": SIGMA * 100,
        "now": NOW.isoformat(),
        "expiries": {code: {"days": days(code), "forward": fwd} for code, fwd in EXPIRIES.items()},
        "total_ce_oi": sum(calls),
        "total_pe_oi": sum(puts),
        "pcr_oi": reference.put_call_ratio(sum(puts), sum(calls)),
        "max_pain_strike": pain["strike"],
        "pain": pain["pains"],
        "strikes": per_strike,
    }
