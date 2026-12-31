"""The one scope catalogue for device sign-in.

It drives the token endpoint, the /api/v1 gate, the WebSocket proxy, the
approval page and the Connected devices page. The pages render their checkboxes
from this list, never from one of their own, so a scope is turned on by
flipping ``grantable`` here.

``read:market``, ``read:account`` and ``write:orders`` have Remote MCP's names
and meanings (``utils.mcp_tool_registry``). ``read:charts`` (Charts) is device
sign-in's own: chart sync's device reads under ``/chart-sync/api/`` and the
web's watchlists at ``/watchlist/api/device/lists`` (docs/prd/chart-sync.md);
Remote MCP has no such scope. ``write:charts`` stays reserved: no device writes
the chart setup or a watchlist.
"""

from __future__ import annotations

from dataclasses import dataclass

from utils.device_auth import device_write_enabled

READ_MARKET = "read:market"
READ_ACCOUNT = "read:account"
WRITE_ORDERS = "write:orders"
READ_CHARTS = "read:charts"
WRITE_CHARTS = "write:charts"


class InvalidScope(ValueError):
    """A requested scope is unknown, reserved or not grantable on this server."""


@dataclass(frozen=True)
class Scope:
    """One entry of the catalogue.

    Attributes:
        name: The OAuth scope string.
        label: What the approval page calls it.
        description: One sentence for the trader under the label.
        grantable: False for a scope reserved for a later feature.
        default_ticked: Whether the approval page ticks it on load.
    """

    name: str
    label: str
    description: str
    grantable: bool
    default_ticked: bool


SCOPES: tuple[Scope, ...] = (
    Scope(
        READ_MARKET,
        "Market data",
        "Quotes, depth, history, option chains and Greeks, symbol search, "
        "expiries, holidays and timings, research tools, and the live market feed.",
        True,
        True,
    ),
    Scope(
        READ_ACCOUNT,
        "Account",
        "Orders, trades, positions, holdings, funds, margin, analyzer status, "
        "strategy runs, and live order updates.",
        True,
        True,
    ),
    Scope(
        WRITE_ORDERS,
        "Trading",
        "Place, modify and cancel orders, close positions, GTT orders, and "
        "start, stop and close strategies.",
        True,
        # Never ticked for the trader: Trading needs an explicit tick.
        False,
    ),
    Scope(
        READ_CHARTS,
        "Charts",
        "Reading your chart layouts, indicators and their settings, drawings, "
        "OpenScript studies and watchlists. Custom JavaScript indicators stay on the web.",
        # Chart sync: devices read the setup the web saves (one way), and the
        # web's watchlists (/watchlist/api/device/lists).
        True,
        True,
    ),
    Scope(
        WRITE_CHARTS,
        "Change charts",
        "Saving chart layouts, indicator settings and drawings.",
        False,
        False,
    ),
)

_BY_NAME = {s.name: s for s in SCOPES}
_ORDER = {s.name: i for i, s in enumerate(SCOPES)}


def get_scope(name: str) -> Scope | None:
    """The catalogue entry for ``name``, or None."""
    return _BY_NAME.get(name)


def is_grantable(name: str) -> bool:
    """True when ``name`` may be placed in a token on this server now."""
    scope = _BY_NAME.get(name)
    if scope is None or not scope.grantable:
        return False
    if name == WRITE_ORDERS and not device_write_enabled():
        return False
    return True


def grantable_names() -> list[str]:
    """Scopes a device may be granted now, in catalogue order."""
    return [s.name for s in SCOPES if is_grantable(s.name)]


def reserved_names() -> list[str]:
    """Scopes known to the catalogue but not grantable yet."""
    return [s.name for s in SCOPES if not s.grantable]


def sort_scopes(names) -> list[str]:
    """Known names, deduplicated, in catalogue order."""
    return sorted({n for n in names if n in _ORDER}, key=_ORDER.__getitem__)


def parse_requested(raw: str | None, default: list[str]) -> list[str]:
    """Parse a space-delimited ``scope`` parameter.

    Args:
        raw: The parameter as sent, or None.
        default: The client's defaults, used when ``raw`` names nothing. A
            default that is not grantable now (Trading with writes off) is
            dropped rather than refused.

    Returns:
        The scopes, deduplicated, in catalogue order.

    Raises:
        InvalidScope: A named scope is unknown, reserved, or not grantable now.
    """
    names = (raw or "").split(" ")
    names = [n for n in names if n]
    if not names:
        return sort_scopes(n for n in default if is_grantable(n))
    for name in names:
        if not is_grantable(name):
            raise InvalidScope(name)
    return sort_scopes(names)


__all__ = [
    "READ_ACCOUNT",
    "READ_CHARTS",
    "READ_MARKET",
    "SCOPES",
    "WRITE_CHARTS",
    "WRITE_ORDERS",
    "InvalidScope",
    "Scope",
    "get_scope",
    "grantable_names",
    "is_grantable",
    "parse_requested",
    "reserved_names",
    "sort_scopes",
]
