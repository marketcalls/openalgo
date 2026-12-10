"""The agent's order guard on the order calls a routine's code makes.

SECURITY: a routine's code is one of the agent's ways to place orders, so each
order call it makes meets the agent's own guard (:mod:`services.agent.safety.risk`),
read fresh, before ``/api/v1`` does everything it does for any API order
(Semi-Auto, the Analyzer, the API's checks): the kill switch, the agent's
trading switch, the analyzer-only rule, the allowed symbols, exchanges and
products, the quantity, notional and price limits, funds, the duplicate window
every chat shares, and the switch that allows calls sweeping the whole
account. Each run has a guard of its own, so the session order cap counts a
run's orders. A call the guard cannot judge from what the script sent (a
smart, split, options order or a new or changed GTT) is refused, never sent
unchecked.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from services.agent.safety import risk

DESTRUCTIVE = {
    "cancelorder": "cancel_order",
    "cancelgttorder": "cancel_gtt_order",
    "cancelallorder": "cancel_all_orders",
    "closeposition": "close_all_positions",
}
GUARDED_CALLS = frozenset({"placeorder", "basketorder", "modifyorder", *DESTRUCTIVE})
NOT_GUARDED = (
    "A routine's code may call placeorder, basketorder, modifyorder, cancelorder, "
    "cancelgttorder, cancelallorder and closeposition. The agent's order limits cannot "
    "check {call} from what the script sent, so it is refused."
)
NO_LEGS = "A basket order needs its legs in orders."
MARKET = "MARKET"
PRODUCT = "MIS"


@dataclass(frozen=True)
class Reads:
    """What the guard compares an order against, read with the account's key; None when unread."""

    price: Callable[[str, str], Decimal | None]
    funds: Callable[[], Decimal | None]


def account_reads(api_key: str | None) -> Reads:
    """The reads the agent's own order tools make, for the account ``api_key`` is."""
    from services.agent.tools.orders import available_funds, last_traded_price

    return Reads(
        price=lambda symbol, exchange: last_traded_price(symbol, exchange, api_key),
        funds=lambda: available_funds(api_key),
    )


def _session(run: str) -> str:
    return f"routine-run-{run}"


def guard_of(run: str) -> risk.RiskGuard:
    """The guard of one run."""
    return risk.get_guard(_session(run))


def forget(run: str) -> None:
    """Drop a finished run's guard; the account's duplicate window keeps its orders."""
    risk.reset_guard(_session(run))


def _order(sent: Mapping[str, Any]) -> dict[str, Any]:
    """An order as the guard reads it, with the API's own defaults."""
    return {
        "symbol": sent.get("symbol"),
        "exchange": sent.get("exchange"),
        "action": sent.get("action"),
        "quantity": sent.get("quantity"),
        "product": sent.get("product") or PRODUCT,
        "price_type": sent.get("pricetype") or MARKET,
        "price": sent.get("price"),
        "trigger_price": sent.get("trigger_price"),
    }


def _priced(order: dict[str, Any], reads: Reads) -> dict[str, Any]:
    symbol, exchange = order["symbol"], order["exchange"]
    known = isinstance(symbol, str) and isinstance(exchange, str)
    return {**order, "ltp": reads.price(symbol, exchange) if known else None}


def checked(
    call: str, sent: Mapping[str, Any], guard: risk.RiskGuard, reads: Reads
) -> risk.Verdict:
    """The guard's verdict on one order call; an allowed new order holds a claim to settle."""
    if call not in GUARDED_CALLS:
        return risk.Verdict(False, NOT_GUARDED.format(call=call), risk.RiskCode.UNKNOWN_OPERATION)
    if call in DESTRUCTIVE:
        named = {name: sent[name] for name in ("orderid", "trigger_id") if name in sent}
        return guard.check_destructive(DESTRUCTIVE[call], **named)
    if call == "modifyorder":
        return guard.check_modify(orderid=sent.get("orderid"), **_priced(_order(sent), reads))
    if call == "basketorder":
        legs = sent.get("orders")
        if not isinstance(legs, list) or not legs:
            return risk.Verdict(False, NO_LEGS, risk.RiskCode.EMPTY_BASKET)
        orders = [_priced(_order(leg if isinstance(leg, Mapping) else {}), reads) for leg in legs]
        return guard.check_basket(orders, available_funds=reads.funds())
    return guard.check_order(**_priced(_order(sent), reads), available_funds=reads.funds())


def settle(guard: risk.RiskGuard, verdict: risk.Verdict, *, taken: bool) -> None:
    """Keep an allowed order's claim when the endpoint took the order; give it back when not."""
    if not verdict.allowed:
        return
    if taken:
        guard.commit(verdict)
    else:
        guard.release(verdict)
