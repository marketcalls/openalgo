"""
The forward an expiry's own calls and puts imply, checked before anything is priced off it.

Put-call parity at rate 0 gives one forward per strike: strike + call - put.
Every Greek of an expiry is priced off the ATM strike's forward, so one stale
or wrong price in that pair moves all of them. The ATM pair is replaced only
on evidence that it is wrong, never because there is too little to judge it
by: `frontend/src/lib/optionGreeks.ts` applies the same rule in the browser,
and `test/fixtures/parity_forward` holds the cases both must answer alike.
"""

from collections.abc import Mapping, Sequence
from statistics import median
from typing import Any, NamedTuple

from utils.logging import get_logger

logger = get_logger(__name__)

# Past two strikes from the money one leg of a pair is deep in the money, and
# its last traded price is often hours old.
STRIKES_EACH_SIDE = 2
# Honest forwards of one expiry differ only by how old each last price is, and
# the underlying sits a dividend away at most: NSE adjusts the strikes for a
# dividend of 2% or more. Inside 2% a wrong pair cannot be told from an honest one.
AGREEMENT = 0.02
# On top of that the forward carries interest for the time left. 10% a year is
# an upper bound on rupee carry, not an estimate of it, so a far expiry's
# honest premium over the underlying is not read as an error. Interest only
# lifts a forward, so no carry is allowed below the underlying.
CARRY_PER_YEAR = 0.10

ATM_PAIR = "atm_pair"
ATM_PAIR_UNCONFIRMED = "atm_pair_unconfirmed"
STRIKES_AROUND_ATM = "strikes_around_atm"
UNDERLYING = "underlying"


class CheckedForward(NamedTuple):
    """A forward and its source: ATM_PAIR, ATM_PAIR_UNCONFIRMED or STRIKES_AROUND_ATM."""

    price: float
    source: str


def parity_forward(pair: Mapping[str, Any]) -> float | None:
    """The forward one strike's call and put imply, or None when either is unpriced."""
    ce_ltp = (pair.get("ce") or {}).get("ltp") or 0
    pe_ltp = (pair.get("pe") or {}).get("ltp") or 0
    if ce_ltp > 0 and pe_ltp > 0:
        return float(pair["strike"] + ce_ltp - pe_ltp)
    return None


def _agrees(forward: float, reference: float) -> bool:
    return abs(forward - reference) <= AGREEMENT * reference


def _underlying_vouches(forward: float, underlying_ltp: float, years_to_expiry: float) -> bool:
    """Within AGREEMENT below the underlying, or AGREEMENT plus the time's carry above it."""
    carry = CARRY_PER_YEAR * max(years_to_expiry, 0.0)
    premium = forward - underlying_ltp
    return -AGREEMENT * underlying_ltp <= premium <= (AGREEMENT + carry) * underlying_ltp


def _forwards_around(pairs: Sequence[Mapping[str, Any]], atm_strike: float) -> list[float]:
    """Parity forwards of the priced pairs among the two strikes either side of the ATM strike."""
    by_strike = sorted(pairs, key=lambda pair: pair["strike"])
    below = [pair for pair in by_strike if pair["strike"] < atm_strike][-STRIKES_EACH_SIDE:]
    above = [pair for pair in by_strike if pair["strike"] > atm_strike][:STRIKES_EACH_SIDE]
    return [forward for pair in (*below, *above) if (forward := parity_forward(pair)) is not None]


def _largest_agreeing_group(forwards: Sequence[float]) -> list[float]:
    """The most forwards that sit within AGREEMENT of the lowest of them."""
    ordered = sorted(forwards)
    groups = [
        [forward for forward in ordered[start:] if _agrees(forward, lowest)]
        for start, lowest in enumerate(ordered)
    ]
    return max(groups, key=len, default=[])


def checked_forward(
    pairs: Sequence[Mapping[str, Any]],
    atm_strike: float,
    underlying_ltp: float,
    years_to_expiry: float = 0.0,
) -> CheckedForward | None:
    """
    The forward to price an expiry off, and where it came from.

    The ATM pair's parity forward is used as it is when it sits no more than
    AGREEMENT below the underlying LTP, or AGREEMENT plus the carry of the
    time left above it. One further away is put to the priced pairs of the
    two strikes either side:

    - most of the priced pairs, the ATM pair counted, agree with one another
      and not with it: their median is the forward (STRIKES_AROUND_ATM);
    - most of them agree with the ATM pair: it is the forward (ATM_PAIR);
    - anything else, a lone pair or a tie included: the ATM pair is still the
      forward, since nothing says it is wrong, marked ATM_PAIR_UNCONFIRMED.

    An ATM pair with no price has no forward to check. Two or more of the
    pairs around it that agree with one another, and are most of those
    priced, give their median instead (STRIKES_AROUND_ATM), but only when the
    underlying vouches for it in the same way: an untraded ATM leg marks a
    thin chain, where the strikes around it may all hold an old price.

    Args:
        pairs: Rows of {"strike", "ce": {"ltp"}, "pe": {"ltp"}}, in any order
        atm_strike: Strike whose pair every Greek is priced off
        underlying_ltp: Last price of the underlying
        years_to_expiry: Time left, for the carry the forward may honestly hold;
            0 allows none

    Returns:
        None when the ATM strike is not among the pairs, or its call or put has
        no price and the pairs around it give no forward the underlying
        vouches for.
    """
    atm_pair = next((pair for pair in pairs if pair["strike"] == atm_strike), None)
    if atm_pair is None:
        return None
    around = _forwards_around(pairs, atm_strike)
    atm_forward = parity_forward(atm_pair)
    if atm_forward is None:
        agreeing = _largest_agreeing_group(around)
        if len(agreeing) < 2 or 2 * len(agreeing) <= len(around):
            return None
        agreed = float(median(agreeing))
        if not _underlying_vouches(agreed, underlying_ltp, years_to_expiry):
            return None
        logger.info(
            f"ATM pair at {atm_strike} has no price; {len(agreeing)} of the {len(around)} "
            f"priced pairs around it agree on {agreed:.2f}, which is used as the forward"
        )
        return CheckedForward(agreed, STRIKES_AROUND_ATM)
    if _underlying_vouches(atm_forward, underlying_ltp, years_to_expiry):
        return CheckedForward(atm_forward, ATM_PAIR)

    priced = len(around) + 1
    with_atm = [forward for forward in around if _agrees(forward, atm_forward)]
    against = _largest_agreeing_group(
        [forward for forward in around if not _agrees(forward, atm_forward)]
    )
    if 2 * len(against) > priced:
        agreed = float(median(against))
        logger.warning(
            f"ATM pair at {atm_strike} implies a forward of {atm_forward:.2f}, away from the "
            f"underlying LTP {underlying_ltp}; {len(against)} of the {priced} priced pairs "
            f"around it agree on {agreed:.2f}, which is used instead"
        )
        return CheckedForward(agreed, STRIKES_AROUND_ATM)
    if with_atm and 2 * (len(with_atm) + 1) > priced:
        return CheckedForward(atm_forward, ATM_PAIR)
    return CheckedForward(atm_forward, ATM_PAIR_UNCONFIRMED)
