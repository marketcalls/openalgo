"""The scope each /api/v1 endpoint needs from a device, and the ones devices never use.

Every registered method and path is in exactly one of :data:`API_SCOPES` and
:data:`NOT_FOR_DEVICES`; anything in neither is refused (deny by default).
``test/test_device_auth_api_scope_map.py`` walks the registered blueprint and
fails when a pair is in neither list, so a new endpoint is refused for devices
until someone decides its scope here.

Keys are ``(rule, method)``: the Flask rule string without a trailing slash
(``/api/v1/placeorder``, ``/api/v1/ticker/<string:symbol>``) and the HTTP
method. ``HEAD`` is never mapped. flask-restx registers two routes of its own
under the blueprint even with ``doc=False`` (:data:`RESTX_OWN_ROUTES`); they are
not for devices.

Pure data and one lookup, with no imports beyond the scope names, so the
WebSocket proxy process can read it too.

Design: docs/prd/device-auth.md, "Scope map".
"""

from __future__ import annotations

from utils.device_auth.scopes import READ_ACCOUNT, READ_MARKET, WRITE_ORDERS

#: Any one granted scope will do (``/api/v1/ping``).
ANY_SCOPE = "any"

_P = "/api/v1"

_WRITE_ORDERS = (
    "placeorder",
    "placesmartorder",
    "modifyorder",
    "cancelorder",
    "closeposition",
    "cancelallorder",
    "basketorder",
    "splitorder",
    "optionsorder",
    "optionsmultiorder",
    "placegttorder",
    "modifygttorder",
    "cancelgttorder",
    "strategy/start",
    "strategy/stop",
    "strategy/close_all",
    "strategy/close_leg",
)

_READ_ACCOUNT = (
    "funds",
    "orderbook",
    "tradebook",
    "positionbook",
    "holdings",
    "orderstatus",
    "openposition",
    # MCP files calculate_margin under account.
    "margin",
    # Analyzer status; the toggle is not for devices (M-3).
    "analyzer",
    "gttorderbook",
    "pnl/symbols",
    "portfolio/holdings",
    "strategy/list",
    "strategy/status",
    "strategy/runs",
    "strategy/orders",
    "strategy/events",
)

_READ_MARKET_POST = (
    "quotes",
    "multiquotes",
    "depth",
    "history",
    "intervals",
    "symbol",
    "search",
    "expiry",
    "optionsymbol",
    "optionchain",
    "optiongreeks",
    "multioptiongreeks",
    "syntheticfuture",
    "market/holidays",
    "market/timings",
    # Prices one order from the published rates and the trader's plan.
    "charges",
    "portfolio/backtest",
    "portfolio/tearsheet",
    "sip/backtest",
    "sectorrotation",
)

_READ_MARKET_GET = (
    "ticker/<string:symbol>",
    "instruments",
    "portfolio/benchmarks",
    "sip/frequencies",
    "sectorrotation/options",
)

#: (rule without trailing slash, method) -> scope, or ANY_SCOPE.
API_SCOPES: dict[tuple[str, str], str] = {
    **{(f"{_P}/{path}", "POST"): WRITE_ORDERS for path in _WRITE_ORDERS},
    **{(f"{_P}/{path}", "POST"): READ_ACCOUNT for path in _READ_ACCOUNT},
    **{(f"{_P}/{path}", "POST"): READ_MARKET for path in _READ_MARKET_POST},
    **{(f"{_P}/{path}", "GET"): READ_MARKET for path in _READ_MARKET_GET},
    # Says which broker is connected, which every scope reveals anyway.
    (f"{_P}/ping", "POST"): ANY_SCOPE,
}

#: flask-restx's own routes under the blueprint (endpoints ``specs`` and ``root``).
RESTX_OWN_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {(f"{_P}/swagger.json", "GET"), (_P, "GET")}
)

#: Refused whatever the token holds: the 24 endpoints and restx's own routes.
NOT_FOR_DEVICES: frozenset[tuple[str, str]] = frozenset(
    {
        # Switches every surface between Sandbox and Live at once (M-3).
        (f"{_P}/analyzer/toggle", "POST"),
        # Historify shares one watchlist and scheduler across the installation.
        (f"{_P}/historify/watchlist/add", "POST"),
        (f"{_P}/historify/watchlist/bulk", "POST"),
        (f"{_P}/historify/watchlist/list", "POST"),
        (f"{_P}/historify/watchlist/remove", "POST"),
        (f"{_P}/historify/download", "POST"),
        (f"{_P}/historify/jobs/status", "POST"),
        (f"{_P}/historify/schedules/create", "POST"),
        # Bot administration.
        (f"{_P}/telegram/config", "GET"),
        (f"{_P}/telegram/config", "POST"),
        (f"{_P}/telegram/start", "POST"),
        (f"{_P}/telegram/stop", "POST"),
        # Telegram's own callback, authenticated by its secret header.
        (f"{_P}/telegram/webhook", "POST"),
        (f"{_P}/telegram/users", "GET"),
        (f"{_P}/telegram/broadcast", "POST"),
        (f"{_P}/telegram/stats", "GET"),
        (f"{_P}/telegram/preferences", "GET"),
        (f"{_P}/telegram/preferences", "POST"),
        # Sending alerts: a phone and a TV have notifications of their own.
        (f"{_P}/telegram/notify", "POST"),
        (f"{_P}/whatsapp/notify", "POST"),
        (f"{_P}/slack/notify", "POST"),
        (f"{_P}/discord/notify", "POST"),
        # Saved chart preferences, reserved for read:charts and write:charts.
        (f"{_P}/chart", "GET"),
        (f"{_P}/chart", "POST"),
    }
    | RESTX_OWN_ROUTES
)


def normalize_rule(rule: str) -> str:
    """The rule as the map keys it: no trailing slash (``/api/v1/`` is ``/api/v1``)."""
    if not rule:
        return rule
    trimmed = rule.rstrip("/")
    return trimmed or "/"


def required_scope(rule: str | None, method: str) -> str | None:
    """The scope a device needs for this endpoint, :data:`ANY_SCOPE`, or None to refuse.

    None for ``HEAD``, for anything in :data:`NOT_FOR_DEVICES`, and for any
    pair that is not mapped.
    """
    if not rule or not method:
        return None
    method = method.upper()
    if method == "HEAD":
        return None
    key = (normalize_rule(rule), method)
    if key in NOT_FOR_DEVICES:
        return None
    return API_SCOPES.get(key)


__all__ = [
    "ANY_SCOPE",
    "API_SCOPES",
    "NOT_FOR_DEVICES",
    "RESTX_OWN_ROUTES",
    "normalize_rule",
    "required_scope",
]
