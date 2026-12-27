"""
Per-strategy realized / unrealized / total P&L.

The broker - and OpenAlgo's own position book - nets positions per
`(symbol, exchange, product)` and carries no strategy label, so a position
alone cannot answer "how is *this* strategy doing?". Two strategies trading
the same contract are indistinguishable downstream.

`database/strategy_book_db.py` keeps a parallel book keyed by strategy, fed
from the event bus. This module reads it:

* **realized** - taken from the book, which accumulates across sessions and
  survives restarts
* **unrealized** - computed here by marking open quantity to the position
  book's last traded price, because a stored value would be stale the instant
  it was written
* **total** - realized + unrealized (plus `today_realized` / `today_total`
  for intraday exits)

Every figure is of one mode, Live or Sandbox. A leg from before the book kept
the two apart, whose mode is not known, is in neither; while it could still be
part of the position being valued, the figure is refused (`strategy_figures`).

Accounting convention: weighted-average cost, where a position flipping
through zero realizes the closed leg and reopens the remainder at the fill
price.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from utils.logging import get_logger

if TYPE_CHECKING:
    from database.strategy_book_db import BookMode, StrategyLeg

logger = get_logger(__name__)


def _f(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def pnl_from_book(
    legs: list[StrategyLeg] | list[dict[str, Any]],
    positions: list[dict[str, Any]] | None = None,
    strategy: str | None = None,
) -> dict[str, Any]:
    """Aggregate the persisted per-strategy legs into realized / unrealized /
    total, marking open quantity to the position book's last traded price.

    Realized comes from the book (it accumulates across sessions and survives
    restarts). Unrealized is computed here rather than stored, because it is a
    function of a price that changes continuously.
    """
    positions = positions or []
    # `ltp` is the standardized OpenAlgo position field (see
    # docs/api/account-services/positionbook.md); every broker mapper converts
    # its own raw field into it. `last_price` is accepted only as a fallback
    # for a mapper that passes the broker's name through unchanged.
    ltp_by_key = {
        (p.get("symbol"), p.get("exchange"), p.get("product")): _f(
            p.get("ltp") if p.get("ltp") is not None else p.get("last_price")
        )
        for p in positions
    }

    grouped: dict[str, dict[str, Any]] = {}
    for leg in legs:
        name = leg.get("strategy") or "untagged"
        if strategy and name != strategy:
            continue
        entry = grouped.setdefault(
            name,
            {
                "strategy": name,
                "realized": 0.0,
                "today_realized": 0.0,
                "unrealized": 0.0,
                "total": 0.0,
                "open_quantity": 0.0,
                "unpriced_legs": 0,
                "legs": [],
            },
        )

        qty = _f(leg.get("quantity"))
        avg = _f(leg.get("average_price"))
        realized = _f(leg.get("realized_pnl"))
        today_realized = _f(leg.get("today_realized_pnl"))

        key = (leg.get("symbol"), leg.get("exchange"), leg.get("product"))
        ltp = ltp_by_key.get(key)
        unrealized = 0.0
        if abs(qty) > 1e-9:
            if ltp is None:
                # Open per the book but absent from the position book, so it
                # cannot be marked to market. Surfaced rather than silently
                # counted as zero.
                entry["unpriced_legs"] += 1
            else:
                unrealized = qty * (ltp - avg)
            entry["open_quantity"] += qty

        entry["realized"] += realized
        entry["today_realized"] += today_realized
        entry["unrealized"] += unrealized
        entry["legs"].append(
            {
                "symbol": leg.get("symbol"),
                "exchange": leg.get("exchange"),
                "product": leg.get("product"),
                "quantity": round(qty, 4),
                "average_price": round(avg, 4),
                "ltp": ltp,
                "realized": round(realized, 4),
                "today_realized": round(today_realized, 4),
                "unrealized": round(unrealized, 4),
            }
        )

    for entry in grouped.values():
        # Open legs first, insertion order preserved within each group. Flow
        # workflows address a leg positionally (`{{pnl.legs[0].average_price}}`)
        # because the node vocabulary has no way to filter a list, and the
        # strategy book never prunes a leg that has gone flat. Without this,
        # `legs[0]` is the *oldest* row - a closed leg whose average price the
        # book has reset to 0 - so a percentage exit divides by zero and stops
        # firing from the strategy's second trading day onward.
        entry["legs"].sort(key=lambda leg: abs(leg["quantity"]) <= 1e-9)
        entry["realized"] = round(entry["realized"], 4)
        entry["today_realized"] = round(entry["today_realized"], 4)
        entry["unrealized"] = round(entry["unrealized"], 4)
        entry["total"] = round(entry["realized"] + entry["unrealized"], 4)
        entry["today_total"] = round(entry["today_realized"] + entry["unrealized"], 4)
        entry["open_quantity"] = round(entry["open_quantity"], 4)

    if strategy:
        return grouped.get(
            strategy,
            {
                "strategy": strategy,
                "realized": 0.0,
                "today_realized": 0.0,
                "unrealized": 0.0,
                "total": 0.0,
                "today_total": 0.0,
                "open_quantity": 0.0,
                "unpriced_legs": 0,
                "legs": [],
            },
        )
    return grouped


def _contract(row: Any) -> tuple[Any, Any, Any]:
    return (row.get("symbol"), row.get("exchange"), row.get("product"))


def _in_doubt(
    undecided: list[StrategyLeg], legs: list[StrategyLeg], positions: list[dict[str, Any]]
) -> StrategyLeg | None:
    """An undecided leg that could be part of the figure asked for, if there is one.

    A flat one is history, unless it realized something today. An open one
    counts while the account holds the contract in this mode, or the strategy
    has traded it since. An intraday leg from an earlier session is not open:
    the broker and the sandbox both square MIS off the same day. A crypto venue
    does not, so there it is treated like any other product.
    """
    held = {_contract(row) for row in positions if abs(_f(row.get("quantity"))) > 1e-9}
    held |= {_contract(leg) for leg in legs if abs(leg["quantity"]) > 1e-9}
    for leg in undecided:
        if leg["today_realized_pnl"]:
            return leg
        expired = (
            leg["product"] == "MIS" and leg["exchange"] != "CRYPTO" and not leg["traded_today"]
        )
        if leg["quantity"] and not expired and _contract(leg) in held:
            return leg
    return None


def strategy_figures(
    mode: BookMode,
    positions: list[dict[str, Any]],
    strategy: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """`pnl_from_book` over one mode's legs, priced from that mode's positions.

    ``undecided_legs`` in the answer to one strategy counts the legs left out
    because it is not known whether they were Live or Sandbox.

    Raises:
        StrategyBookUnavailable: the book cannot be read, or an undecided leg
            could be part of the figure, which is then not known.
    """
    from database.strategy_book_db import (
        StrategyBookUnavailable,
        get_strategy_legs,
        get_undecided_legs,
    )

    legs = get_strategy_legs(mode, user_id=user_id, strategy=strategy)
    undecided = get_undecided_legs(user_id=user_id, strategy=strategy)
    doubtful = _in_doubt(undecided, legs, positions)
    if doubtful is not None:
        name = doubtful["strategy"]
        raise StrategyBookUnavailable(
            f"{name} traded {doubtful['symbol']} before OpenAlgo kept Live and Sandbox trades "
            "apart, and it cannot tell which of them the position came from. Say which it is, "
            "with OpenAlgo stopped, by running this in the upgrade folder: "
            f'uv run migrate_strategy_book_modes.py --strategy "{name}" --mode live '
            "(or --mode sandbox)"
        )
    figures = pnl_from_book(legs, positions, strategy=strategy)
    if strategy:
        figures["undecided_legs"] = len(undecided)
    return figures


def get_strategy_pnl(
    client, strategy: str | None = None, user_id: str | None = None
) -> dict[str, Any]:
    """Realized / unrealized / total P&L for one strategy, or all of them.

    Reads the persisted strategy book (authoritative for realized P&L and
    cost basis, and durable across restarts) and marks open quantity against
    a single position-book call for last traded prices.

    The mode is the one the position book answered from: the sandbox marks its
    answers "analyze" and a broker's carries no mode. Reading the platform's
    setting again here could price one mode's legs from the other's book when
    it is switched between the two reads.
    """
    from database.strategy_book_db import LIVE, SANDBOX, StrategyBookUnavailable

    positions_resp = client.positionbook() or {}
    # Propagate rather than pricing against an empty book. A transient broker
    # failure would otherwise mark every open leg unpriced, report unrealized
    # as zero, and still return success - letting a workflow act on a total
    # that is materially wrong.
    if positions_resp.get("status") == "error":
        message = positions_resp.get("error") or positions_resp.get("message") or "unavailable"
        return {
            "status": "error",
            "message": f"Position book unavailable, cannot value open legs: {message}",
        }
    positions = positions_resp.get("data") or []
    if not isinstance(positions, list):
        positions = []

    mode: BookMode = SANDBOX if positions_resp.get("mode") == "analyze" else LIVE
    try:
        result = strategy_figures(mode, positions, strategy=strategy, user_id=user_id)
    except StrategyBookUnavailable as exc:
        # An unreadable book is unknown, not empty. Reporting zero here would
        # look identical to a flat, healthy strategy to an exit trigger.
        logger.error(f"Strategy P&L unavailable: {exc}")
        return {"status": "error", "message": f"Strategy P&L unavailable: {exc}"}
    if strategy:
        return {"status": "success", "mode": mode, **result}
    return {"status": "success", "mode": mode, "strategies": result, "count": len(result)}
