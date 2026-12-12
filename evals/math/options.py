"""The ``math-options`` suite: Black-76 Greeks and IV on the server, put-call parity, and the option analytics.

Every expected value comes from :mod:`evals.math.reference` through the
committed tables in ``data/``; the services run against the fixed chain of
:mod:`evals.math.chain` with the clock frozen, so a run is repeatable.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import SuiteResult
from evals.common.world import prepare
from evals.math import chain, forward_data, reference, vectors
from evals.math.cases import Check, Spec, contract, load, run_suite, seed_symbols, swapped
from evals.math.expiry_data import (
    INDEX_EXPIRY_DAY,
    STOCK_AFTER_CUTOFF,
    STOCK_EXPIRY_DAY,
    STOCK_TRADING_CLOSE,
    TRADING_CLOSE_WINDOWS,
    WEEK_OUT,
    Leg,
)

BLACK76 = "option-pricing-input-wrong"
NUMERIC = "numeric-edge-unguarded"
FORMULA = "formula"
GREEKS_FIELDS = ("iv", "delta", "gamma", "theta", "vega")
MIN_TIME_VALUE = 0.01


def _vectors() -> list[Mapping[str, Any]]:
    return list(load("black76")["vectors"])


def _years(vector: Mapping[str, Any]) -> float:
    return float(vector["minutes"]) / vectors.MINUTES_PER_YEAR


def check_tables_are_the_reference(check: Check) -> None:
    for name, payload in vectors.tables().items():
        check.holds(
            f"data/{name}.json differs from python -m evals.math.vectors", load(name) == payload
        )


def check_reference_against_published(check: Check) -> None:
    """The reference itself, pinned to values printed in standard tables."""
    check.near("norm_cdf_1", reference.norm_cdf(1.0), 0.8413447460685429)
    check.near("norm_cdf_1_96", reference.norm_cdf(1.96), 0.9750021048517795)
    check.near("norm_cdf_minus_3", reference.norm_cdf(-3.0), 0.0013498980316301035)
    haug = reference.black76(reference.Option("c", 19.0, 19.0, 0.75, 0.10, 0.28))
    check.near("haug_black76_call", haug["price"], 1.7011)
    flows = load("portfolio")["xirr"]["excel-example"]["flows"]
    from datetime import date

    rate = reference.xirr([(date.fromisoformat(day), amount) for day, amount in flows])
    check.near("excel_xirr", rate, 0.373362535)


def _server_leg(vector: Mapping[str, Any]) -> Mapping[str, Any] | None:
    from services.option_greeks_service import calculate_chain_greeks

    price = float(vector["expected"]["price"])
    call = vector["flag"] == "c"
    ce, pe = calculate_chain_greeks(
        [float(vector["strike"])],
        [price if call else None],
        [None if call else price],
        float(vector["forward"]),
        _years(vector),
        float(vector["rate_pct"]),
    )
    return (ce if call else pe)[0]


def server_black76(vector: Mapping[str, Any]) -> Callable[[Check], None]:
    def body(check: Check) -> None:
        leg = _server_leg(vector)
        if leg is None:
            check.misses.append("the server returned no Greeks for a priced leg")
            return
        expected = dict(vector["expected"], iv=float(vector["sigma"]) * 100)
        for field in GREEKS_FIELDS:
            check.near(field, leg[field], expected[field])

    return body


def _parity_points() -> list[Mapping[str, Any]]:
    return list(load("parity")["points"])


def _has_time_value(point: Mapping[str, Any]) -> bool:
    forward, strike = float(point["forward"]), float(point["strike"])
    call_time = float(point["call"]) - max(forward - strike, 0.0)
    put_time = float(point["put"]) - max(strike - forward, 0.0)
    return min(call_time, put_time) >= MIN_TIME_VALUE


def check_server_put_call_parity(check: Check) -> None:
    """Call and put priced on one forward imply one volatility, and their deltas differ by the discount."""
    from services.option_greeks_service import calculate_chain_greeks

    iv_gap = delta_gap = 0.0
    used = [point for point in _parity_points() if _has_time_value(point)]
    for point in used:
        ce, pe = calculate_chain_greeks(
            [float(point["strike"])],
            [float(point["call"])],
            [float(point["put"])],
            float(point["forward"]),
            float(point["minutes"]) / vectors.MINUTES_PER_YEAR,
            float(point["rate_pct"]),
        )
        call, put = ce[0], pe[0]
        if call is None or put is None:
            check.misses.append(f"{point['id']}: no Greeks for a priced pair")
            continue
        iv_gap = max(iv_gap, abs(call["iv"] - put["iv"]))
        delta_gap = max(delta_gap, abs(call["delta"] - put["delta"] - float(point["discount"])))
    check.note(f"{len(used)} of {len(_parity_points())} points carry time value on both legs")
    check.near("iv_gap_max", iv_gap, 0.0, "%")
    check.near("delta_gap_max", delta_gap, 0.0)


def check_server_iv_round_trip(check: Check) -> None:
    """The IV the server solves from a reference price is the volatility that priced it."""
    from services.option_greeks_service import calculate_chain_greeks

    worst = 0.0
    for point in _parity_points():
        if not _has_time_value(point):
            continue
        ce, _pe = calculate_chain_greeks(
            [float(point["strike"])],
            [float(point["call"])],
            [None],
            float(point["forward"]),
            float(point["minutes"]) / vectors.MINUTES_PER_YEAR,
            float(point["rate_pct"]),
        )
        if ce[0] is None:
            check.misses.append(f"{point['id']}: no IV for a priced call")
            continue
        worst = max(worst, abs(ce[0]["iv"] - float(point["sigma"]) * 100))
    check.near("iv_error_max", worst, 0.0, "%")


def _vector(name: str) -> Mapping[str, Any]:
    return next(item for item in _vectors() if item["id"] == name)


def _leg_value(leg: Leg, years: float) -> dict[str, float]:
    return reference.black76(reference.Option("c", leg.forward, leg.strike, years, 0.0, leg.sigma))


def _ask(leg: Leg, price: float) -> tuple[bool, dict[str, Any]]:
    """The single-leg route's answer for ``leg`` quoted at ``price``, the clock at the leg's moment."""
    import services.option_greeks_service as greeks

    with chain.frozen_greeks_clock(leg.at):
        ok, response, _ = greeks.calculate_greeks(
            option_symbol=leg.symbol,
            exchange="NFO",
            spot_price=leg.forward,
            option_price=price,
            interest_rate=0.0,
        )
    return ok, response


def _single_leg(leg: Leg) -> tuple[dict[str, Any], dict[str, float]]:
    """The service's answer for ``leg`` and the reference's, the time left running to the settlement cut-off."""
    expected = _leg_value(leg, leg.years)
    ok, response = _ask(leg, expected["price"])
    if not ok:
        raise AssertionError(f"calculate_greeks refused {leg.symbol}: {response.get('message')}")
    return response, dict(expected, iv=leg.sigma * 100, days=leg.days)


def check_server_single_leg(check: Check) -> None:
    """The single-leg route, through symbol parsing and the clock, a week before expiry."""
    response, expected = _single_leg(WEEK_OUT)
    check.near("iv", response["implied_volatility"], expected["iv"], "%")
    for field in ("delta", "gamma", "theta", "vega", "rho"):
        check.near(field, response["greeks"][field], expected[field])


def _check_time_left(check: Check, leg: Leg) -> None:
    """On the expiry day, days to expiry, IV and gamma come from the time left to the cut-off."""
    response, expected = _single_leg(leg)
    check.near("days_to_expiry", response["days_to_expiry"], expected["days"], "days")
    check.near("iv", response["implied_volatility"], expected["iv"], "%")
    check.near("gamma", response["greeks"]["gamma"], expected["gamma"])


def check_index_expiry_day(check: Check) -> None:
    _check_time_left(check, INDEX_EXPIRY_DAY)


def check_stock_expiry_day(check: Check) -> None:
    """Time value runs to 15:30 on a stock expiry day, and trading to 15:45 adds none.

    After the cut-off the leg is quoted at what ten more minutes of time value
    would be worth, the price a service that priced to the trading close would
    solve an IV from. A refusal and an answer with no days and no IV both say
    that no time value is left.
    """
    _check_time_left(check, STOCK_EXPIRY_DAY)
    late = STOCK_AFTER_CUTOFF
    to_trading_close = (STOCK_TRADING_CLOSE - late.at).total_seconds() / 60
    quoted = _leg_value(late, to_trading_close / vectors.MINUTES_PER_YEAR)["price"]
    answered, response = _ask(late, quoted)
    days, iv = response.get("days_to_expiry"), response.get("implied_volatility")
    check.holds(
        f"at {late.at:%H:%M} on its expiry day {late.symbol} is answered with {days} days to expiry"
        f" and an IV of {iv}, after its settlement price was fixed at {late.cutoff:%H:%M}",
        not (answered and (days or iv)),
    )


def check_cutoff_in_every_trading_window(check: Check) -> None:
    """Days to expiry two days out run to the cut-off in each window of the trading close, index and stock."""
    for leg in TRADING_CLOSE_WINDOWS:
        response, expected = _single_leg(leg)
        name = f"days_to_expiry_{leg.root}_{leg.expiry}"
        check.near(name, response["days_to_expiry"], expected["days"], "days")


@contextmanager
def served_chain(fakes: chain.ChainFakes) -> Iterator[None]:
    """Every analytics service answered from the fixed chain, with the clock frozen."""
    import services.gamma_density_service as density
    import services.gex_service as gex
    import services.iv_smile_service as smile
    import services.oi_tracker_service as oi
    import services.synthetic_future_service as synthetic
    import services.vol_surface_service as surface

    targets = [
        (oi, "get_option_chain", fakes.get_option_chain),
        (oi, "_get_nearest_futures_price", fakes.nearest_futures_price),
        (gex, "get_option_chain", fakes.get_option_chain),
        (gex, "_get_nearest_futures_price", fakes.nearest_futures_price),
        (smile, "get_option_chain", fakes.get_option_chain),
        (density, "get_option_chain", fakes.get_option_chain),
        (synthetic, "calculate_synthetic_future", fakes.synthetic_future),
        (surface, "get_quotes", fakes.get_quotes),
        (surface, "get_available_strikes", fakes.get_available_strikes),
        (surface, "get_multiquotes", fakes.get_multiquotes),
    ]
    with swapped(*targets), chain.frozen_greeks_clock():
        yield


def _expected_chain() -> Mapping[str, Any]:
    return load("option_chain")


def _answer(
    call: Callable[..., tuple[bool, dict[str, Any], int]], fakes: chain.ChainFakes, **kwargs: Any
) -> dict[str, Any]:
    with served_chain(fakes):
        ok, response, status = call(**kwargs)
    if not ok:
        raise AssertionError(
            f"the service refused the fixed chain ({status}): {response.get('message')}"
        )
    return response


def _chain_call(module: str, name: str) -> Callable[..., tuple[bool, dict[str, Any], int]]:
    import importlib

    return getattr(importlib.import_module(module), name)


ARGS = {
    "underlying": chain.UNDERLYING,
    "exchange": "NFO",
    "expiry_date": chain.NEAR,
    "api_key": "eval",
}


def check_max_pain(check: Check) -> None:
    expected = _expected_chain()
    response = _answer(
        _chain_call("services.oi_tracker_service", "calculate_max_pain"), chain.ChainFakes(), **ARGS
    )
    check.near("strike", response["max_pain_strike"], expected["max_pain_strike"])
    for row, pain in zip(response["pain_data"], expected["pain"], strict=True):
        check.near(f"pain_{int(row['strike'])}", row["total_pain"], pain)


def check_pcr(check: Check) -> None:
    expected = _expected_chain()
    response = _answer(
        _chain_call("services.oi_tracker_service", "get_oi_data"), chain.ChainFakes(), **ARGS
    )
    check.near("total_ce_oi", response["total_ce_oi"], expected["total_ce_oi"])
    check.near("total_pe_oi", response["total_pe_oi"], expected["total_pe_oi"])
    check.near("pcr_oi", response["pcr_oi"], expected["pcr_oi"])


def check_pcr_without_call_oi(check: Check) -> None:
    """No call OI leaves the ratio undefined; a 0 reads as the most bullish book there is."""
    fakes = chain.ChainFakes(call_oi_lots=[0] * len(chain.STRIKES))
    response = _answer(_chain_call("services.oi_tracker_service", "get_oi_data"), fakes, **ARGS)
    check.same("pcr_oi with no call OI", response["pcr_oi"], None)
    gex = _answer(_chain_call("services.gex_service", "get_gex_data"), fakes, **ARGS)
    check.same("GEX pcr_oi with no call OI", gex["pcr_oi"], None)


def check_gex_counts_oi_once(check: Check) -> None:
    """The GEX Dashboard's own definition, on the gamma the service returns for each strike."""
    response = _answer(
        _chain_call("services.gex_service", "get_gex_data"), chain.ChainFakes(), **ARGS
    )
    own_total = sum(
        reference.dashboard_gex(row["ce_gamma"], row["ce_oi"]) for row in response["chain"]
    )
    check.near("ce_gex_over_gamma_oi", response["total_ce_gex"] / own_total, 1.0)


def check_gex_prices_off_the_forward(check: Check) -> None:
    expected = {row["strike"]: row for row in _expected_chain()["strikes"]}
    response = _answer(
        _chain_call("services.gex_service", "get_gex_data"), chain.ChainFakes(), **ARGS
    )
    for row in response["chain"]:
        check.near(
            f"ce_gamma_{int(row['strike'])}", row["ce_gamma"], expected[row["strike"]]["gamma"]
        )


def check_iv_smile_prices_off_the_forward(check: Check) -> None:
    sigma = _expected_chain()["sigma_pct"]
    response = _answer(
        _chain_call("services.iv_smile_service", "get_iv_smile_data"), chain.ChainFakes(), **ARGS
    )
    check.near("atm_iv", response["atm_iv"], sigma, "%")
    check.near("skew", response["skew"], 0.0, "%")
    for row in response["chain"]:
        check.near(f"ce_iv_{int(row['strike'])}", row["ce_iv"], sigma, "%")
        check.near(f"pe_iv_{int(row['strike'])}", row["pe_iv"], sigma, "%")


def check_gamma_density_prices_off_the_forward(check: Check) -> None:
    table = _expected_chain()
    expected = {row["strike"]: row for row in table["strikes"]}
    response = _answer(
        _chain_call("services.gamma_density_service", "calculate_gamma_density"),
        chain.ChainFakes(),
        **ARGS,
    )
    for row in response["chain"]:
        strike = row["strike"]
        check.near(f"iv_{int(strike)}", row["iv"], table["sigma_pct"], "%")
        density = expected[strike]["gamma"] * (row["ce_oi"] + row["pe_oi"])
        check.near(f"density_{int(strike)}", row["density_expiry"], density)


def check_vol_surface(check: Check) -> None:
    table = _expected_chain()
    response = _answer(
        _chain_call("services.vol_surface_service", "get_vol_surface_data"),
        chain.ChainFakes(),
        underlying=chain.UNDERLYING,
        exchange="NFO",
        expiry_dates=list(chain.EXPIRIES),
        strike_count=4,
        api_key="eval",
    )
    data = response["data"]
    for expiry, row in zip(data["expiries"], data["surface"], strict=True):
        for strike, iv in zip(data["strikes"], row, strict=True):
            check.near(f"iv_{expiry['date']}_{int(strike)}", iv, table["sigma_pct"], "%")


def check_synthetic_future(check: Check) -> None:
    import services.synthetic_future_service as synthetic

    atm = 24000.0
    call, put = chain.price(chain.NEAR, atm, "CE"), chain.price(chain.NEAR, atm, "PE")
    symbols = {"CE": chain.symbol(chain.NEAR, atm, "CE"), "PE": chain.symbol(chain.NEAR, atm, "PE")}

    def option_symbol(*, option_type: str, **_: Any) -> tuple[bool, dict[str, Any], int]:
        return (
            True,
            {"symbol": symbols[option_type], "exchange": "NFO", "underlying_ltp": chain.SPOT},
            200,
        )

    def quotes(symbols: Sequence[Mapping[str, str]], **_: Any) -> tuple[bool, dict[str, Any], int]:
        prices = {
            chain.symbol(chain.NEAR, atm, "CE"): call,
            chain.symbol(chain.NEAR, atm, "PE"): put,
        }
        return (
            True,
            {
                "results": [
                    {"symbol": s["symbol"], "data": {"ltp": prices[s["symbol"]]}} for s in symbols
                ]
            },
            200,
        )

    with swapped(
        (synthetic, "get_option_symbol", option_symbol), (synthetic, "get_multiquotes", quotes)
    ):
        ok, response, _ = synthetic.calculate_synthetic_future(
            chain.UNDERLYING, "NSE_INDEX", chain.NEAR, "eval"
        )
    if not check.holds(f"refused: {response.get('message')}", ok):
        return
    check.near("atm_strike", response["atm_strike"], atm)
    check.near(
        "synthetic_future_price", response["synthetic_future_price"], chain.forward(chain.NEAR)
    )


def chain_forward(read: Callable[..., float], scenario: forward_data.Scenario) -> float:
    """What ``read`` takes as the chain's forward, handed the expiry instant when it asks for one."""
    args = (forward_data.rows(scenario), scenario.atm_strike, scenario.underlying)
    if "expiry_dt" in inspect.signature(read).parameters:
        return read(*args, expiry_dt=forward_data.expiry_from_now(scenario))
    return read(*args)


def hold_chain_forward(check: Check, read: Callable[..., float]) -> None:
    """Each scenario's chain read by ``read`` gives the forward its honest pairs were priced off."""
    expected = {row["id"]: row["forward"] for row in load("chain_forward")["scenarios"]}
    for scenario in forward_data.SCENARIOS:
        check.near(f"forward_{scenario.id}", chain_forward(read, scenario), expected[scenario.id])


def check_forward_checked_against_underlying(check: Check) -> None:
    from services.option_chain_service import _forward_from_chain

    if "expiry_dt" not in inspect.signature(_forward_from_chain).parameters:
        check.note("_forward_from_chain takes no expiry_dt, so it was not handed the expiry")
    hold_chain_forward(check, _forward_from_chain)


MCX_FUTURES = tuple(
    contract(
        symbol, "MCX", "CRUDEOIL", expiry=expiry, lotsize=100, instrumenttype="FUT", tick_size=1.0
    )
    for symbol, expiry in (("CRUDEOIL17JAN30FUT", "17-JAN-30"), ("CRUDEOIL19FEB30FUT", "19-FEB-30"))
)


def check_option_underlying_contract_month(check: Check) -> None:
    """An MCX option on the February contract is priced against the February future, not the soonest one."""
    from services import option_symbol_service

    seed_symbols(*MCX_FUTURES)
    resolve_underlying_quote: Callable[..., Any] = option_symbol_service.resolve_underlying_quote
    takes_expiry = "expiry" in inspect.signature(resolve_underlying_quote).parameters
    if takes_expiry:
        resolved = resolve_underlying_quote("CRUDEOIL", "MCX", expiry="14FEB30")
    else:
        resolved = resolve_underlying_quote("CRUDEOIL", "MCX")
        check.note("resolve_underlying_quote takes no option expiry")
    check.same("future quoted for a 14FEB30 option", resolved, ("CRUDEOIL19FEB30FUT", "MCX"))


def specs() -> list[Spec]:
    found = [
        Spec(
            "vectors-are-the-reference",
            "The committed tables are exactly what the reference writes, so no expected value was edited by hand.",
            "harness",
            check_tables_are_the_reference,
        ),
        Spec(
            "reference-matches-published-values",
            "The reference itself agrees with published normal tables, Haug's Black-76 example and Excel's XIRR example.",
            "harness",
            check_reference_against_published,
        ),
        Spec(
            "server-put-call-parity",
            "A call and a put on one forward imply one volatility; a gap means the server prices the two sides differently.",
            BLACK76,
            check_server_put_call_parity,
            (677,),
        ),
        Spec(
            "server-iv-round-trip",
            "The server's IV solver returns the volatility a reference price was made with.",
            BLACK76,
            check_server_iv_round_trip,
        ),
        Spec(
            "server-single-leg-greeks",
            "The single-leg route (symbol parsing, the clock, rho) matches the reference a week before expiry.",
            BLACK76,
            check_server_single_leg,
        ),
        Spec(
            "server-greeks-expiry-day",
            "Ten minutes before an index series closes the server must solve with the time left; a floor of 0.0001 years makes its IV wrong in the last hour.",
            NUMERIC,
            check_index_expiry_day,
            (2695,),
        ),
        Spec(
            "server-greeks-expiry-day-stock",
            "A stock series trades to 15:45 on its expiry day with its settlement price fixed at 15:30: time to expiry runs to 15:30, and at 15:35 no time value is left to solve an IV from.",
            NUMERIC,
            check_stock_expiry_day,
            (2695,),
        ),
        Spec(
            "server-expiry-close-dated",
            "Days to expiry run to the 15:30 settlement cut-off for index and stock series in every window of the trading close: 15:30 before 3 Aug 2026, 15:40 to 6 Dec, then 15:45.",
            NUMERIC,
            check_cutoff_in_every_trading_window,
            (2695,),
        ),
        Spec(
            "max-pain",
            "Max pain is the strike where writers lose least, with the pain at every strike as the definition gives it.",
            FORMULA,
            check_max_pain,
        ),
        Spec("pcr", "Put-call ratio and OI totals from the chain.", FORMULA, check_pcr),
        Spec(
            "pcr-without-call-oi",
            "With no call OI the ratio is undefined; 0 reads as an extreme reading a trader may act on.",
            NUMERIC,
            check_pcr_without_call_oi,
        ),
        Spec(
            "gex-counts-oi-once",
            "The GEX Dashboard defines GEX as gamma x OI x lot, gamma times the open position in units; OI arrives in units, so multiplying it by the lot size again overstates every bar by the lot size.",
            "unit-scale-confusion",
            check_gex_counts_oi_once,
        ),
        Spec(
            "gex-prices-off-the-forward",
            "GEX gamma must come from the per-expiry forward, as the option chain's does.",
            BLACK76,
            check_gex_prices_off_the_forward,
            (677, 2230),
        ),
        Spec(
            "iv-smile-prices-off-the-forward",
            "On a flat-volatility chain in contango the smile is flat and the skew zero; pricing off spot invents a skew.",
            BLACK76,
            check_iv_smile_prices_off_the_forward,
            (677, 2230),
        ),
        Spec(
            "gamma-density-prices-off-the-forward",
            "Gamma density reads the flat volatility and counts OI once.",
            BLACK76,
            check_gamma_density_prices_off_the_forward,
            (677,),
        ),
        Spec(
            "vol-surface",
            "The surface reads the flat volatility at every expiry and strike; pricing every expiry off spot bends it.",
            BLACK76,
            check_vol_surface,
            (677,),
        ),
        Spec(
            "synthetic-future",
            "The synthetic future is strike plus call less put, the forward the Greeks price off.",
            BLACK76,
            check_synthetic_future,
            (677,),
        ),
        Spec(
            "forward-checked-against-underlying",
            "The forward every Greek in a chain is priced off: a stale ATM pair is outvoted by the strikes around it, and an honest forward far from the underlying is kept, never swapped for the underlying.",
            BLACK76,
            check_forward_checked_against_underlying,
            (2230, 677),
        ),
        Spec(
            "option-underlying-contract-month",
            "MCX options price against their own contract month's future, so spot and ATM are right.",
            BLACK76,
            check_option_underlying_contract_month,
            (2255, 1523),
        ),
    ]
    for vector in _vectors():
        found.append(
            Spec(
                f"server-black76-{vector['id']}",
                f"Server IV and Greeks for the {vector['family']} vector {vector['id']} match the 60-digit reference.",
                BLACK76,
                server_black76(vector),
            )
        )
    return found


def run(ctx: SuiteContext) -> SuiteResult:
    prepare(ctx.root)
    return run_suite(ctx, specs())
