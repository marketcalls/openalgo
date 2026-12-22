"""Every tool the agent can run, said the way a trader would say it.

The live line under a running answer reads "Checking the NIFTY price", never
``get_quotes`` and never its arguments as JSON. Each tool has an entry here,
built from its arguments, and a kind of step that names no symbol, query or
file, so the sidebar can show it for any chat.

A symbol, an underlying or an indicator is shown only when it looks like one;
a query or a page is quoted, cut short and masked like any text a trader sees.
An unknown tool reads as plain work.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from database.agent_vault import mask
from services.agent.safety.audit import redact_secrets
from utils.logging import get_logger

logger = get_logger(__name__)

Args = Mapping[str, Any]

#: Longest quoted query in a phrase.
QUERY_MAX = 32

_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9&_.\-]{0,29}$")
_INDICATOR = re.compile(r"^[A-Za-z][A-Za-z0-9_ ]{0,23}$")
#: The ``symbol`` a backtest strategy's class sets, alone or first in a tuple.
_STRATEGY_SYMBOL = re.compile(r"""^[ \t]*symbol\b[^=\n]*=[ \t]*["']([^"'\n]{1,30})["']""", re.M)


@dataclass(frozen=True, slots=True)
class ToolWords:
    """What a tool is doing: the kind of step, and the words for this call."""

    step: str
    say: Callable[[Args], str]


def symbol(value: Any) -> str | None:
    """``value`` as a symbol to show, or None when it does not look like one."""
    if not isinstance(value, str):
        return None
    text = value.strip().upper()
    return text if _SYMBOL.match(text) else None


def symbols(values: Any) -> tuple[list[str], int]:
    """The showable symbols of a list of symbols or ``{symbol, exchange}`` items, and the count."""
    if not isinstance(values, (list, tuple)):
        return [], 0
    names = [symbol(item.get("symbol") if isinstance(item, Mapping) else item) for item in values]
    return [name for name in names if name], len(values)


def quoted(value: Any, limit: int = QUERY_MAX) -> str | None:
    """``value`` as a short quoted query, masked; None when there is nothing to quote."""
    if not isinstance(value, str):
        return None
    text = " ".join(redact_secrets(mask(value)).split())
    if not text:
        return None
    if len(text) > limit:
        text = text[: limit - 1].rsplit(" ", 1)[0].rstrip() + "…"
    return f"“{text}”"


def site(value: Any) -> str | None:
    """The host of a URL, without ``www.``; None when it has none."""
    if not isinstance(value, str):
        return None
    try:
        host = urlsplit(value.strip()).hostname or ""
    except ValueError:
        return None
    host = host.removeprefix("www.")
    return host[:40] or None


def indicator(value: Any) -> str | None:
    if not isinstance(value, str) or not _INDICATOR.match(value.strip()):
        return None
    text = value.strip().replace("_", " ")
    return text.upper() if len(text) <= 5 else text


def _of(args: Args, *keys: str) -> str | None:
    for key in keys:
        shown = symbol(args.get(key))
        if shown:
            return shown
    return None


def _with(template: str, value: str | None, otherwise: str) -> str:
    return template.format(value) if value else otherwise


def _connector_title(args: Args) -> str | None:
    key = args.get("server")
    if not isinstance(key, str) or not key.strip():
        return None
    from services.agent.mcp import registry

    try:
        connector = registry.connector_by_key(key)
    except Exception:
        logger.exception("Could not read the connector a tool call names")
        connector = None
    title = connector.title if connector is not None else ""
    return title.strip()[:40] or None


def _quotes(args: Args) -> str:
    shown, count = symbols(args.get("symbols"))
    if count > 2:
        return f"Checking {count} prices"
    if count == 2:
        return (
            f"Checking {shown[0]} and {shown[1]} prices"
            if len(shown) == 2
            else "Checking two prices"
        )
    return _with("Checking the {} price", shown[0] if shown else None, "Checking a price")


def _scan(args: Args) -> str:
    _shown, count = symbols(args.get("symbols"))
    return f"Scanning {count} symbols" if count > 1 else "Scanning symbols"


def _stream_quotes(args: Args) -> str:
    shown, count = symbols(args.get("symbols"))
    if count > 1:
        return f"Opening live prices for {count} symbols"
    return _with("Opening live {} prices", shown[0] if shown else None, "Opening live prices")


def _compute(args: Args) -> str:
    name = indicator(args.get("indicator"))
    sym = _of(args, "symbol")
    if name and sym:
        return f"Working out {name} on {sym}"
    if name:
        return f"Working out {name}"
    return _with("Working out an indicator on {}", sym, "Working out an indicator")


def _backtest(args: Args) -> str:
    code = args.get("strategy_code")
    found = _STRATEGY_SYMBOL.search(code) if isinstance(code, str) else None
    sym = symbol(found.group(1)) if found else None
    return _with("Backtesting a strategy on {}", sym, "Backtesting a strategy")


def _tool(step: str, words: str) -> ToolWords:
    return ToolWords(step, lambda _args: words)


def _sym(step: str, template: str, otherwise: str, *keys: str) -> ToolWords:
    names = keys or ("symbol",)
    return ToolWords(step, lambda args: _with(template, _of(args, *names), otherwise))


def _connector(template: str, otherwise: str) -> ToolWords:
    return ToolWords("connector", lambda args: _with(template, _connector_title(args), otherwise))


PRICES, OPTIONS, ACCOUNT, ORDERS = "prices", "options", "account", "orders"
CHARTS, ANALYSIS, SYMBOLS, WEB = "charts", "analysis", "symbols", "web"
MEMORY, BUILDING, PLANNING, READING = "memory", "building", "planning", "reading"

#: Every tool the agent runs, by the name its frames carry.
PHRASES: Mapping[str, ToolWords] = {
    # Account
    "get_funds": _tool(ACCOUNT, "Checking your funds"),
    "get_positions": _tool(ACCOUNT, "Looking at your positions"),
    "get_holdings": _tool(ACCOUNT, "Looking at your holdings"),
    "get_orderbook": _tool(ACCOUNT, "Reading your order book"),
    "get_tradebook": _tool(ACCOUNT, "Reading your trade book"),
    "get_open_position": _sym(ACCOUNT, "Checking your {} position", "Checking an open position"),
    "get_order_status": _tool(ACCOUNT, "Checking an order's status"),
    # Questions
    "ask_trader": _tool("asking", "Writing you a question"),
    # Chart panel
    "read_chart": _tool(CHARTS, "Reading the chart"),
    "analyse_chart": _tool(CHARTS, "Studying the chart"),
    "find_patterns": _tool(CHARTS, "Looking for chart patterns"),
    "draw_levels": _tool(CHARTS, "Drawing levels on the chart"),
    "draw_trendline": _tool(CHARTS, "Drawing a trendline"),
    "draw_zone": _tool(CHARTS, "Marking a zone on the chart"),
    "clear_drawings": _tool(CHARTS, "Clearing the chart drawings"),
    "list_chart_indicators": _tool(CHARTS, "Looking through chart indicators"),
    "add_chart_indicator": _tool(CHARTS, "Adding an indicator to the chart"),
    "remove_chart_indicator": _tool(CHARTS, "Removing a chart indicator"),
    # Planning
    "check_back": _tool(PLANNING, "Setting a time to look again"),
    "watch_price": _sym(PLANNING, "Setting a watch on {}", "Setting a price watch"),
    "watch_order": _tool(PLANNING, "Setting a watch on an order"),
    "usage_report": _tool(READING, "Reading the agent's usage"),
    # Building
    "validate_flow": _tool(BUILDING, "Checking a flow"),
    "save_flow": _tool(BUILDING, "Saving a flow"),
    "list_openscripts": _tool(BUILDING, "Looking through your OpenScripts"),
    "save_openscript": _tool(BUILDING, "Saving an OpenScript"),
    "list_python_strategies": _tool(BUILDING, "Looking through your strategies"),
    "save_python_strategy": _tool(BUILDING, "Saving a strategy"),
    "routine_manage": _tool(BUILDING, "Working on a routine"),
    "routine_code": _tool(BUILDING, "Writing a routine's code"),
    "routine_resume": _tool(BUILDING, "Resuming a routine"),
    "routine_delete": _tool(BUILDING, "Deleting a routine"),
    # Indicators
    "list_indicators": _tool(ANALYSIS, "Looking through indicators"),
    "describe_indicator": _tool(ANALYSIS, "Reading about an indicator"),
    "compute_indicator": ToolWords(ANALYSIS, _compute),
    "compute_indicators_batch": _sym(
        ANALYSIS, "Working out indicators on {}", "Working out indicators"
    ),
    "scan_symbols": ToolWords(ANALYSIS, _scan),
    # Backtesting
    "run_backtest": ToolWords(ANALYSIS, _backtest),
    "indicator_help": _tool(READING, "Reading about indicators"),
    # Market
    "show_instrument": _sym(PRICES, "Pulling up {}", "Pulling up an instrument"),
    "stream_quotes": ToolWords(PRICES, _stream_quotes),
    "stream_combo": _sym(PRICES, "Opening a live {} combo", "Opening a live combo", "underlying"),
    "get_quote": _sym(PRICES, "Checking the {} price", "Checking a price"),
    "get_quotes": ToolWords(PRICES, _quotes),
    "get_depth": _sym(PRICES, "Reading the {} market depth", "Reading the market depth"),
    "get_history": _sym(PRICES, "Reading {} price history", "Reading price history"),
    "get_intervals": _tool(PRICES, "Checking the chart intervals"),
    # Memory and skills
    "memory_update": _tool(MEMORY, "Noting that down"),
    "memory_search": _tool(MEMORY, "Looking through its notes"),
    "skill_manage": _tool(MEMORY, "Updating a skill"),
    "profile_update": _tool(MEMORY, "Updating its profile"),
    "get_skill_instructions": _tool(READING, "Reading a skill"),
    "get_skill_reference": _tool(READING, "Reading a skill's notes"),
    "read_sdk_guide": _tool(READING, "Reading the OpenAlgo guide"),
    "read_ui_guide": _tool(READING, "Reading how to draw a view"),
    "describe_tools": _tool(READING, "Looking through its tools"),
    "call_tool": _tool("working", "Working on it"),
    "run_command": _tool("working", "Running a command on this computer"),
    "show_setting": _tool(READING, "Finding the setting for that"),
    # Views and charts
    "render_ui": _tool(CHARTS, "Drawing a view"),
    "show_data": _tool(CHARTS, "Drawing the figures"),
    "plot_combined_premium": _sym(
        CHARTS, "Charting the {} premium", "Charting a combined premium", "underlying"
    ),
    "plot_payoff": _sym(CHARTS, "Drawing the {} payoff", "Drawing the payoff", "underlying"),
    "plot_price_chart": _sym(CHARTS, "Charting {}", "Drawing a price chart"),
    "plot_open_interest": _sym(
        CHARTS, "Charting {} open interest", "Charting open interest", "underlying"
    ),
    "plot_gamma_exposure": _sym(
        CHARTS, "Charting {} gamma exposure", "Charting gamma exposure", "underlying"
    ),
    "plot_volatility_surface": _sym(
        CHARTS, "Charting the {} volatility surface", "Charting a volatility surface", "underlying"
    ),
    # Options
    "get_option_chain": _sym(
        OPTIONS, "Reading the {} option chain", "Reading an option chain", "underlying"
    ),
    "get_option_symbol": _sym(OPTIONS, "Finding the {} option", "Finding an option", "underlying"),
    "get_option_greeks": _sym(OPTIONS, "Working out the {} greeks", "Working out the greeks"),
    "get_synthetic_future": _sym(
        OPTIONS,
        "Working out the {} synthetic future",
        "Working out a synthetic future",
        "underlying",
    ),
    # Orders
    "place_order": _tool(ORDERS, "Preparing your order"),
    "place_smart_order": _tool(ORDERS, "Preparing your order"),
    "modify_order": _tool(ORDERS, "Preparing the order change"),
    "cancel_order": _tool(ORDERS, "Cancelling an order"),
    "cancel_all_orders": _tool(ORDERS, "Cancelling your orders"),
    "close_position": _sym(ORDERS, "Closing your {} position", "Closing a position"),
    "close_all_positions": _tool(ORDERS, "Closing your positions"),
    # Symbols
    "search_symbols": ToolWords(
        SYMBOLS,
        lambda args: _with("Looking up {}", quoted(args.get("query")), "Looking up symbols"),
    ),
    "get_symbol": _sym(SYMBOLS, "Looking up {}", "Looking up a symbol"),
    "get_expiry_dates": _sym(SYMBOLS, "Checking {} expiries", "Checking expiries"),
    # The web
    "web_search": ToolWords(
        WEB,
        lambda args: _with(
            "Searching the web for {}", quoted(args.get("query")), "Searching the web"
        ),
    ),
    "web_research": ToolWords(
        WEB, lambda args: _with("Researching {}", quoted(args.get("question")), "Researching")
    ),
    "web_fetch": ToolWords(
        WEB, lambda args: _with("Reading {}", site(args.get("url")), "Reading a page")
    ),
    # Connectors
    "list_mcp_tools": _connector("Looking at what {} can do", "Looking at a connector"),
    "call_mcp_tool": _connector("Working in {}", "Working in a connector"),
    "request_mcp_action": _connector("Asking to act in {}", "Asking to act in a connector"),
    "show_media": _tool("connector", "Showing a picture"),
}

#: The words for a tool this table does not know: plain work, never its name.
UNKNOWN = ToolWords("working", lambda _args: "Working on it")


def tool_phrase(name: str, args: Any) -> tuple[str, str]:
    """``(phrase, step)`` for a call of ``name`` with ``args``; never the tool's name."""
    words = PHRASES.get(str(name or ""), UNKNOWN)
    safe: Args = args if isinstance(args, Mapping) else {}
    return words.say(safe), words.step
