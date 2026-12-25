"""Chains for the one forward a whole option chain is priced off (#2230, #677).

``_forward_from_chain`` reads the forward of every Greek in a chain from the
chain's own prices, strike plus call less put. Each scenario is a chain whose
honest pairs are priced by the Black-76 reference off one forward at a rate of
zero, so each of them implies that forward exactly, and a right answer is that
forward:

- a stale ATM pair among honest neighbours is outvoted by them (#2230);
- an honest forward far from the underlying is kept, whether that is a year of
  carry on an index or an MCX chain quoted beside a future of another month;
- with too few priced pairs to vote, the ATM pair's own forward is kept. The
  underlying never replaces it: on a far expiry that is a chain priced off
  spot (#677).

A lone pair a few days from expiry that sits an implausible distance from the
underlying has no answer the chain alone can give, so no scenario holds one.
Written to ``data/chain_forward.json`` by ``python -m evals.math.vectors``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from evals.math import reference


@dataclass(frozen=True)
class Scenario:
    """A chain around ``atm_strike`` whose honest pairs are priced off ``forward``."""

    id: str
    underlying: float
    atm_strike: float
    step: float
    strikes_each_side: int
    forward: float
    days: int
    sigma: float
    #: Steps from the ATM strike of the pairs that are priced; ``None`` prices every pair.
    priced: tuple[int, ...] | None = None
    #: The forward the ATM pair was last priced off, when its quotes are stale.
    stale_atm_forward: float | None = None

    @property
    def years(self) -> float:
        return self.days / 365


#: CRUDEOIL 17NOV26 as #2230 reports it on 16 Oct 2026: the ATM pair implied 8861.5 while
#: the strikes around it agreed on 9125 and the future passed as the underlying read 9237.
STALE_ATM_PAIR = Scenario(
    "stale_atm_pair",
    underlying=9237.0,
    atm_strike=9250.0,
    step=50.0,
    strikes_each_side=7,
    forward=9125.0,
    days=32,
    sigma=0.40,
    stale_atm_forward=8861.5,
)
#: NIFTY a year out: 5.5 percent of carry over spot, the ATM strike picked from spot.
FAR_FORWARD = Scenario(
    "far_full_chain",
    underlying=24000.0,
    atm_strike=24000.0,
    step=100.0,
    strikes_each_side=5,
    forward=25320.0,
    days=365,
    sigma=0.15,
)
#: CRUDEOIL 17NOV26 as #2255 reports it on 19 Oct 2026: every pair agreed on 9299 while the
#: future passed as the underlying, the October contract, read 9522.
MCX_OFF_THE_UNDERLYING = Scenario(
    "mcx_off_the_underlying",
    underlying=9522.0,
    atm_strike=9500.0,
    step=50.0,
    strikes_each_side=15,
    forward=9299.0,
    days=29,
    sigma=0.40,
)
SCENARIOS: tuple[Scenario, ...] = (
    STALE_ATM_PAIR,
    FAR_FORWARD,
    replace(FAR_FORWARD, id="far_two_pairs", priced=(0, 1)),
    replace(FAR_FORWARD, id="far_lone_atm_pair", priced=(0,)),
    MCX_OFF_THE_UNDERLYING,
)


def _price(flag: str, forward: float, strike: float, scenario: Scenario) -> float:
    option = reference.Option(flag, forward, strike, scenario.years, 0.0, scenario.sigma)
    return reference.black76(option)["price"]


def rows(scenario: Scenario) -> list[dict[str, Any]]:
    """The rows as ``get_option_chain`` assembles them; an unpriced leg carries an LTP of 0."""
    found = []
    for offset in range(-scenario.strikes_each_side, scenario.strikes_each_side + 1):
        strike = scenario.atm_strike + offset * scenario.step
        forward = scenario.forward
        if offset == 0 and scenario.stale_atm_forward is not None:
            forward = scenario.stale_atm_forward
        call = put = 0.0
        if scenario.priced is None or offset in scenario.priced:
            call = _price("c", forward, strike, scenario)
            put = _price("p", forward, strike, scenario)
        found.append({"strike": strike, "ce": {"ltp": call}, "pe": {"ltp": put}})
    return found


def expiry_from_now(scenario: Scenario) -> datetime:
    """The expiry instant the chain service would hand over, ``scenario.days`` from this moment."""
    return datetime.now(reference.IST) + timedelta(days=scenario.days)


def table() -> dict[str, Any]:
    return {
        "about": "Chains whose honest call and put pairs are priced by the Black-76 reference off one forward at a rate of zero, and the forward a right reading of each chain returns: a stale ATM pair is outvoted by its neighbours (#2230), and an honest forward far from the underlying is kept down to a lone ATM pair, never replaced by the underlying (#677). Written by python -m evals.math.vectors.",
        "scenarios": [
            {
                "id": scenario.id,
                "underlying": scenario.underlying,
                "atm_strike": scenario.atm_strike,
                "days": scenario.days,
                "sigma": scenario.sigma,
                "stale_atm_forward": scenario.stale_atm_forward,
                "forward": scenario.forward,
                "rows": rows(scenario),
            }
            for scenario in SCENARIOS
        ],
    }
