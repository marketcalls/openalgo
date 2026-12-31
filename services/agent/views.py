"""What an interactive view may read: the registry of view reads.

A view is an OpenUI Lang program ``render_ui`` drew. Its ``Query`` statements
name a view tool here, and its market components (``Candlestick``,
``LiveQuote`` and the rest) read a card tool here; the browser fetches both
from ``POST /agent/api/view-data``, which reads through
:mod:`services.agent.view_reads`. This module is the one registry of those
names: the route serves only what is listed, the model's guide lists the same
entries (``docs/prompt/view-tools.json``, written from :func:`export`), and
``render_ui`` refuses a ``Query`` on anything else.

Security invariants
-------------------

* **A registry, not a proxy.** Every entry names one read tool of one toolkit.
  No order, money or settings tool is listed, and nothing reaches a tool by a
  name the request supplied.
* **Arguments are checked twice.** Here against the entry's own parameters
  (names, types, sizes), then by the agent tool's own argument guard, exactly
  as a model's call is.
* **A read that reaches the account says so.** An entry whose arguments can
  reach the position book names the account toolkit in ``needs``, and the
  read is refused when the bot's account tools are off.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from services.agent.view_shapes import card, history_reference, oi_rows, premium_rows

__all__ = [
    "CONNECTOR_PREFIX",
    "MIN_REFRESH_SECONDS",
    "VIEWS",
    "Param",
    "View",
    "ViewRefused",
    "checked_args",
    "connector_tool",
    "export",
    "live_names",
    "query_names",
    "subject_of",
]

CONNECTOR_PREFIX = "mcp:"
#: The shortest rerun a Query on a server view may ask for. Live fields rerun
#: every second from the browser's own socket cache and are not bound by it.
MIN_REFRESH_SECONDS = 5
MAX_STRING_CHARS = 120
MAX_LIST_ITEMS = 40
ACCOUNT_TOOLKIT = "account"

SERVED_SERVER = "server"
SERVED_BROWSER = "browser"
SERVED_COMPONENT = "component"

_CONNECTOR = re.compile(r"^mcp:([a-z0-9][a-z0-9_-]{0,63})/([A-Za-z0-9_.-]{1,128})$")


class ViewRefused(Exception):
    """A view read that is not served, with the status and the trader's words for it."""

    def __init__(self, status: int, message: str, state: str = "refused") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.state = state


@dataclass(frozen=True)
class Param:
    """One argument a view tool takes, by the agent tool's own name for it."""

    name: str
    type: str
    description: str
    required: bool = False
    enum: tuple[str, ...] = ()

    def schema(self) -> dict[str, Any]:
        out: dict[str, Any] = {"type": self.type, "description": self.description}
        if self.enum:
            out["enum"] = list(self.enum)
        return out


@dataclass(frozen=True)
class View:
    """One entry of the registry.

    Attributes:
        name: What a ``Query`` or a market component names.
        label: The trader's word for it on the Sources line.
        description: What the model reads in its guide.
        toolkit: The toolkit key whose switch governs it; None for a view the
            browser serves.
        tool: The agent tool it runs.
        params: Its arguments.
        output: An outline JSON schema of what it answers, for the guide.
        subject: The arguments the Sources line names, such as the symbol.
        served: ``server`` for a Query the route answers, ``browser`` for a
            live field the browser serves from its socket, ``component`` for a
            card a market component draws.
        ttl_s: How long the route reuses an answer for the same arguments.
        shape: Turns the tool's answer into the view's JSON.
        finish: Adds what the view needs beside the tool's answer, given the
            toolkit that answered, for a read the tool itself does not make.
        needs: The toolkits a read with these arguments reaches beyond its
            own, each of which the bot must be allowed.
    """

    name: str
    label: str
    description: str
    toolkit: str | None
    tool: str | None
    params: tuple[Param, ...] = ()
    output: Mapping[str, Any] = field(default_factory=dict)
    subject: tuple[str, ...] = ()
    served: str = SERVED_SERVER
    ttl_s: float = 5.0
    shape: Callable[[Any, Sequence[Any]], Any] | None = None
    finish: Callable[[Any, Any], Any] | None = None
    needs: Callable[[Mapping[str, Any]], frozenset[str]] | None = None

    def input_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {param.name: param.schema() for param in self.params},
            "required": [param.name for param in self.params if param.required],
            "additionalProperties": False,
        }


def _property(kind: str) -> dict[str, Any]:
    """One property of an outline: ``type`` or ``type:description``, where ``a|b`` is either type."""
    names, colon, description = kind.partition(":")
    types = names.split("|")
    outline: dict[str, Any] = {"type": types[0] if len(types) == 1 else types}
    if colon:
        outline["description"] = description
    return outline


def _object(**properties: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {name: _property(kind) for name, kind in properties.items()},
    }


_SYMBOL = Param("symbol", "string", "Trading symbol, e.g. NIFTY or RELIANCE", required=True)
_EXCHANGE = Param(
    "exchange", "string", "Exchange, e.g. NSE, NFO, NSE_INDEX, BSE, MCX", required=True
)
_UNDERLYING = Param("underlying", "string", "Underlying, e.g. NIFTY", required=True)
_INDEX_EXCHANGE = Param(
    "exchange", "string", "Exchange of the underlying, e.g. NSE_INDEX or NSE", required=True
)
_EXPIRY = Param("expiry_date", "string", "Expiry as DD-MMM-YY, e.g. 30-DEC-26", required=True)
_INTERVAL = Param("interval", "string", "Candle size, e.g. 1m, 5m, 15m, 1h, D")
_INSTRUMENTS = Param(
    "symbols",
    "array",
    'Instruments as [{symbol, exchange}], e.g. [{symbol: "INFY", exchange: "NSE"}]',
    required=True,
)
_SESSIONS = Param(
    "sessions",
    "integer",
    "Keep only the last N trading sessions of the range, 1 to 60; with the last week of "
    "dates and 1, the latest session that traded",
)
_LEGS = Param(
    "legs",
    "array",
    'Option legs, e.g. [{symbol: "NIFTY30DEC2624000CE", exchange: "NFO", action: "SELL", '
    "quantity: 75}]",
)


def _positions_read(args: Mapping[str, Any]) -> frozenset[str]:
    """The payoff card reads the position book with no legs, or when asked to add it."""
    if not args.get("legs") or args.get("include_open_positions") is True:
        return frozenset({ACCOUNT_TOOLKIT})
    return frozenset()


VIEWS: dict[str, View] = {
    view.name: view
    for view in (
        View(
            "quotes",
            "Quote",
            "One instrument's quote: last price, day open, high, low, previous close, volume.",
            "market",
            "get_quote",
            (_SYMBOL, _EXCHANGE),
            _object(
                symbol="string",
                exchange="string",
                quote="object:ltp, open, high, low, prev_close, volume, bid, ask, oi",
            ),
            ("symbol",),
        ),
        View(
            "multi_quotes",
            "Quotes",
            "Quotes for several instruments in one read.",
            "market",
            "get_quotes",
            (_INSTRUMENTS,),
            _object(
                results="array:each {symbol, exchange, data: {ltp, open, high, low, "
                "prev_close, volume}}"
            ),
            ("symbols",),
        ),
        View(
            "depth",
            "Market depth",
            "Five levels of bids and asks with totals.",
            "market",
            "get_depth",
            (_SYMBOL, _EXCHANGE),
            _object(
                symbol="string",
                exchange="string",
                depth="object:bids and asks, each "
                "[{price, quantity}], ltp, totalbuyqty, totalsellqty",
            ),
            ("symbol",),
        ),
        View(
            "history",
            "Candles",
            "Historical candles, oldest first: up to 200 of the newest, fewer when they "
            "would not fit the answer's size budget.",
            "market",
            "get_history",
            (
                _SYMBOL,
                _EXCHANGE,
                _INTERVAL,
                Param("start_date", "string", "First day, YYYY-MM-DD"),
                Param("end_date", "string", "Last day, YYYY-MM-DD"),
                _SESSIONS,
            ),
            _object(
                candles="array:each {timestamp, open, high, low, close, volume}",
                summary="object",
                interval="string",
                reference_close="number:the price a line of these candles is coloured "
                "against; intraday the previous session's close, else the first close",
                reference_source="string:previous_close or first_bar",
            ),
            ("symbol", "interval"),
            ttl_s=30.0,
            finish=history_reference,
        ),
        View(
            "intervals",
            "Intervals",
            "The candle sizes the broker serves.",
            "market",
            "get_intervals",
            (),
            _object(intervals="object"),
            ttl_s=600.0,
        ),
        View(
            "expiries",
            "Expiries",
            "Listed expiry dates of an underlying's futures or options.",
            "symbols",
            "get_expiry_dates",
            (
                _SYMBOL,
                Param("exchange", "string", "Derivatives exchange, e.g. NFO", required=True),
                Param(
                    "instrument_type",
                    "string",
                    "options or futures",
                    required=True,
                    enum=("options", "futures"),
                ),
            ),
            _object(expiries="array:each {expiry, ...}"),
            ("symbol",),
            ttl_s=600.0,
        ),
        View(
            "symbol_search",
            "Symbol search",
            "Instruments matching a search.",
            "symbols",
            "search_symbols",
            (
                Param("query", "string", "Search text, e.g. RELIANCE", required=True),
                Param("exchange", "string", "Exchange to search, empty for all"),
            ),
            _object(
                matches="array:each {symbol, exchange, name, instrumenttype, expiry, strike, "
                "lotsize, tick_size}",
                total_matches="integer",
                returned="integer",
            ),
            ("query",),
            ttl_s=300.0,
        ),
        View(
            "option_chain",
            "Option chain",
            "Calls and puts by strike around the money, with LTP, OI and volume.",
            "options",
            "get_option_chain",
            (
                _UNDERLYING,
                _INDEX_EXCHANGE,
                _EXPIRY,
                Param("strike_count", "integer", "Strikes each side of ATM, default 5"),
                Param("with_greeks", "boolean", "Add delta, gamma, theta, vega and IV"),
            ),
            _object(
                atm_strike="number",
                underlying_ltp="number",
                chain="array:each {strike, ce: {symbol, ltp, oi, volume}, pe: {...}}",
            ),
            ("underlying", "expiry_date"),
            ttl_s=10.0,
        ),
        View(
            "option_greeks",
            "Greeks",
            "One option's delta, gamma, theta, vega and implied volatility. Implied "
            "volatility is null from the option's expiry cut-off, when no time value is left.",
            "options",
            "get_option_greeks",
            (_SYMBOL, _EXCHANGE),
            _object(greeks="object:delta, gamma, theta, vega", implied_volatility="number|null"),
            ("symbol",),
            ttl_s=10.0,
        ),
        View(
            "oi_by_strike",
            "Open interest",
            "Call and put open interest by strike.",
            "options",
            "get_option_chain",
            (
                _UNDERLYING,
                _INDEX_EXCHANGE,
                _EXPIRY,
                Param("strike_count", "integer", "Strikes each side of ATM, default 5"),
            ),
            _object(
                atm_strike="number", spot="number", rows="array:each {strike, call_oi, put_oi}"
            ),
            ("underlying", "expiry_date"),
            ttl_s=30.0,
            shape=oi_rows,
        ),
        View(
            "combined_premium",
            "Combined premium",
            "A straddle's or a set of legs' combined premium over time: rows of {time, "
            "value}, time in epoch seconds. With no legs it is the rolling ATM straddle.",
            "option_viz",
            "plot_combined_premium",
            (
                Param("underlying", "string", "Underlying, e.g. NIFTY"),
                Param("exchange", "string", "Exchange of the underlying, e.g. NSE_INDEX"),
                Param("expiry_date", "string", "Expiry as DD-MMM-YY"),
                _LEGS,
                _INTERVAL,
                Param("days", "integer", "Sessions to cover, default 1"),
            ),
            _object(
                title="string", interval="string", rows="array:each {time, value}", last="number"
            ),
            ("underlying",),
            ttl_s=30.0,
            shape=premium_rows,
        ),
        View(
            "positions",
            "Positions",
            "The account's open positions.",
            "account",
            "get_positions",
            (),
            _object(
                positions="array:each {symbol, exchange, product, quantity, "
                "average_price, ltp, pnl}"
            ),
        ),
        View(
            "holdings",
            "Holdings",
            "The account's holdings.",
            "account",
            "get_holdings",
            (),
            _object(
                holdings="array:each {symbol, exchange, quantity, average_price, ltp, "
                "pnl, pnlpercent}"
            ),
            ttl_s=30.0,
        ),
        View(
            "order_book",
            "Order book",
            "Today's orders and their status.",
            "account",
            "get_orderbook",
            (),
            _object(
                orders="array:each {orderid, symbol, exchange, action, quantity, "
                "price, order_status, timestamp}"
            ),
        ),
        View(
            "trade_book",
            "Trade book",
            "Today's executed trades.",
            "account",
            "get_tradebook",
            (),
            _object(
                trades="array:each {orderid, symbol, exchange, action, product, quantity, "
                "average_price, trade_value, timestamp}",
                count="integer",
                mode="string",
            ),
        ),
        View(
            "funds",
            "Funds",
            "Available cash, collateral, used margin and realised and unrealised P&L.",
            "account",
            "get_funds",
            (),
            _object(
                funds="object:availablecash, collateral, utiliseddebits, m2mrealized, "
                "m2munrealized, each a number or a numeric string",
                mode="string",
                currency="string",
            ),
            ttl_s=10.0,
        ),
        View(
            "live_quote",
            "Live quote",
            "A live quote from the market data socket.",
            None,
            None,
            (_SYMBOL, _EXCHANGE),
            _object(
                symbol="string",
                exchange="string",
                ltp="number",
                open="number",
                high="number",
                low="number",
                prev_close="number",
                volume="number",
                change="number",
                change_percent="number",
                bid="number",
                ask="number",
                as_of="number:epoch milliseconds of the last tick",
            ),
            ("symbol",),
            served=SERVED_BROWSER,
        ),
        View(
            "live_ltp",
            "Live LTP",
            "A live last price from the market data socket.",
            None,
            None,
            (_SYMBOL, _EXCHANGE),
            _object(
                symbol="string",
                exchange="string",
                ltp="number",
                change="number",
                change_percent="number",
                as_of="number:epoch milliseconds of the last tick",
            ),
            ("symbol",),
            served=SERVED_BROWSER,
        ),
        View(
            "live_depth",
            "Live depth",
            "Live five-level depth from the market data socket.",
            None,
            None,
            (_SYMBOL, _EXCHANGE),
            _object(
                symbol="string",
                exchange="string",
                ltp="number",
                bids="array:each {price, quantity}",
                asks="array:each {price, quantity}",
                totalbuyqty="number",
                totalsellqty="number",
                as_of="number:epoch milliseconds of the last tick",
            ),
            ("symbol",),
            served=SERVED_BROWSER,
        ),
        View(
            "candles",
            "Candles",
            "The candlestick card.",
            "viz",
            "plot_price_chart",
            (
                _SYMBOL,
                _EXCHANGE,
                _INTERVAL,
                Param("start_date", "string", "First day, YYYY-MM-DD"),
                Param("end_date", "string", "Last day, YYYY-MM-DD"),
                Param(
                    "chart_type",
                    "string",
                    "The shape to draw",
                    enum=("candlestick", "line", "area", "baseline"),
                ),
                _SESSIONS,
            ),
            subject=("symbol", "interval"),
            served=SERVED_COMPONENT,
            ttl_s=30.0,
            shape=card("candles"),
        ),
        View(
            "payoff",
            "Payoff",
            "The payoff card.",
            "option_viz",
            "plot_payoff",
            (
                _LEGS,
                Param("underlying", "string", "Underlying, e.g. NIFTY"),
                Param("expiry_date", "string", "Expiry as DD-MMM-YY"),
                Param("include_open_positions", "boolean", "Draw the account's open legs"),
            ),
            subject=("underlying",),
            served=SERVED_COMPONENT,
            ttl_s=10.0,
            shape=card("payoff"),
            needs=_positions_read,
        ),
        View(
            "live_quotes",
            "Live quotes",
            "The live quotes card.",
            "live",
            "stream_quotes",
            (
                _INSTRUMENTS,
                Param("mode", "string", "LTP, Quote or Depth", enum=("LTP", "Quote", "Depth")),
            ),
            subject=("symbols",),
            served=SERVED_COMPONENT,
            ttl_s=30.0,
            shape=card("live_quotes"),
        ),
        View(
            "live_combo",
            "Live combo",
            "The live combined premium card.",
            "live",
            "stream_combo",
            (
                Param("underlying", "string", "Underlying, e.g. NIFTY"),
                Param("exchange", "string", "Exchange of the underlying"),
                Param("structure", "string", "straddle, strangle, iron_fly, iron_condor"),
                Param("expiry", "string", "Expiry as DD-MMM-YY, or nearest"),
                Param("width", "integer", "Strikes between legs, for a strangle or wings"),
                _LEGS,
            ),
            subject=("underlying", "structure"),
            served=SERVED_COMPONENT,
            ttl_s=30.0,
            shape=card("live_combo"),
        ),
    )
}


def query_names() -> frozenset[str]:
    """The names a ``Query`` may read: server views and live fields."""
    return frozenset(
        name for name, view in VIEWS.items() if view.served in (SERVED_SERVER, SERVED_BROWSER)
    )


def live_names() -> frozenset[str]:
    """The live fields the browser serves from its socket."""
    return frozenset(name for name, view in VIEWS.items() if view.served == SERVED_BROWSER)


def connector_tool(name: str) -> tuple[str, str] | None:
    """``(connector, tool)`` of a ``mcp:<connector>/<tool>`` name, or None."""
    match = _CONNECTOR.match(name or "")
    return (match.group(1), match.group(2)) if match else None


def export() -> dict[str, Any]:
    """The registry as the guide generator and the browser read it."""
    return {
        "views": [
            {
                "name": view.name,
                "label": view.label,
                "description": view.description,
                "served": view.served,
                "subject": list(view.subject),
                "inputSchema": view.input_schema(),
                **({"outputSchema": dict(view.output)} if view.output else {}),
            }
            for view in VIEWS.values()
        ],
        "minRefreshSeconds": MIN_REFRESH_SECONDS,
        "connectorPrefix": CONNECTOR_PREFIX,
    }


# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------

_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


def _bounded(value: Any, depth: int = 0) -> bool:
    if depth > 3:
        return False
    if isinstance(value, str):
        return len(value) <= MAX_STRING_CHARS
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return True
    if isinstance(value, list):
        return len(value) <= MAX_LIST_ITEMS and all(_bounded(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return len(value) <= MAX_LIST_ITEMS and all(
            isinstance(key, str) and len(key) <= 40 and _bounded(item, depth + 1)
            for key, item in value.items()
        )
    return False


def checked_args(view: View, args: Any) -> dict[str, Any]:
    """The arguments, when they are the view's own, of its types and small.

    Raises:
        ViewRefused: They are not.
    """
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ViewRefused(422, "This view's arguments are not a set of named values.")
    known = {param.name: param for param in view.params}
    extra = sorted(set(args) - set(known))
    if extra:
        raise ViewRefused(422, f"{view.label} does not take {', '.join(extra)[:120]}.")
    out: dict[str, Any] = {}
    for name, param in known.items():
        value = args.get(name)
        if value is None or value == "":
            if param.required:
                raise ViewRefused(422, f"{view.label} needs {name}.")
            continue
        kinds = _JSON_TYPES[param.type]
        if isinstance(value, bool) and param.type != "boolean":
            raise ViewRefused(422, f"{view.label}: {name} has the wrong type.")
        if not isinstance(value, kinds) or not _bounded(value):
            raise ViewRefused(422, f"{view.label}: {name} has the wrong type or is too long.")
        if param.enum and value not in param.enum:
            raise ViewRefused(422, f"{view.label}: {name} must be one of {', '.join(param.enum)}.")
        out[name] = value
    return out


def subject_of(view: View, args: Mapping[str, Any]) -> str:
    """The trader's words for what one read is about, e.g. ``Quote NIFTY``."""
    parts = [view.label]
    for name in view.subject:
        value = args.get(name)
        if isinstance(value, list):
            symbols = [str(item.get("symbol")) for item in value if isinstance(item, Mapping)] or [
                str(item) for item in value if isinstance(item, str)
            ]
            if symbols:
                parts.append(", ".join(symbols[:3]) + (" and more" if len(symbols) > 3 else ""))
        elif value not in (None, ""):
            parts.append(str(value))
    return " ".join(parts)[:120]


#: Where :func:`export` is written for the browser and the guide generator.
EXPORT_PATH = "frontend/src/lib/agent/viewTools.generated.json"


def render_export() -> str:
    """The exported registry as the committed file holds it."""
    return json.dumps(export(), indent=2, sort_keys=False) + "\n"


if __name__ == "__main__":
    from pathlib import Path

    Path(__file__).resolve().parents[2].joinpath(EXPORT_PATH).write_text(
        render_export(), encoding="utf-8", newline="\n"
    )
