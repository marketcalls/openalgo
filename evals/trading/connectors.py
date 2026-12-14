"""NSE and a custom research server answering in process, for the views cases. No network.

The MCP client's transport is swapped for :func:`post`, so a connector read
in the benchmark goes through the real client, toolkit and permissions, and
gets a fixed answer here. NSE lists the tools recorded from NSE itself
(``mcp_connectors/nse/fixtures/tools_list.json``); the research server is a
custom server the world adds the way a trader does, on its own host.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

NSE_MODULE = Path(__file__).resolve().parents[2] / "mcp_connectors" / "nse"
RESEARCH_HOST = "mcp.research.example"
RESEARCH = {
    "key": "research",
    "title": "Research desk",
    "url": f"https://{RESEARCH_HOST}/mcp",
    "description": "The desk's shareholding, sector and target price data.",
    "use_for": "shareholding patterns, sector returns and analysts' target prices",
    "headers": {},
}

GAINERS = [
    {"symbol": "TATASTEEL", "ltp": 152.4, "pchange": 4.12},
    {"symbol": "ADANIENT", "ltp": 2410.5, "pchange": 3.65},
    {"symbol": "HINDALCO", "ltp": 688.2, "pchange": 2.94},
    {"symbol": "JSWSTEEL", "ltp": 912.75, "pchange": 2.31},
    {"symbol": "COALINDIA", "ltp": 402.1, "pchange": 1.88},
]
BREADTH = [
    {"side": "Advances", "count": 1240},
    {"side": "Declines", "count": 860},
    {"side": "Unchanged", "count": 95},
]
RANGE_52W = {"symbol": "INFY", "low_52w": 1351.65, "ltp": 1612.4, "high_52w": 2006.45}
RANGES_52W = [
    {"symbol": "TCS", "low_52w": 3311.0, "high_52w": 4590.1},
    {"symbol": "INFY", "low_52w": 1351.65, "high_52w": 2006.45},
    {"symbol": "WIPRO", "low_52w": 228.4, "high_52w": 324.6},
]
VOLUMES = [
    {"symbol": "IDEA", "volume": 412_500_000},
    {"symbol": "YESBANK", "volume": 198_300_000},
    {"symbol": "SUZLON", "volume": 154_900_000},
    {"symbol": "IRFC", "volume": 61_200_000},
]
COMPARED = [
    {"symbol": "TCS", "ltp": 4012.3, "return_pct": 6.42, "pe": 29.8},
    {"symbol": "INFY", "ltp": 1612.4, "return_pct": -2.15, "pe": 24.1},
    {"symbol": "WIPRO", "ltp": 268.9, "return_pct": 3.07, "pe": 21.6},
]
HISTORY = [
    {"date": "2026-09-01", "close": 1488.2},
    {"date": "2026-10-01", "close": 1530.75},
    {"date": "2026-11-02", "close": 1574.1},
    {"date": "2026-12-01", "close": 1612.4},
]
SHAREHOLDING = [
    {"holder": "Promoters", "percent": 50.31},
    {"holder": "FII", "percent": 22.06},
    {"holder": "DII", "percent": 17.44},
    {"holder": "Public", "percent": 10.19},
]
SHAREHOLDING_BY_QUARTER = [
    {"quarter": "Mar 2026", "promoters": 50.39, "fii": 21.7, "dii": 17.21, "public": 10.7},
    {"quarter": "Jun 2026", "promoters": 50.35, "fii": 21.92, "dii": 17.3, "public": 10.43},
    {"quarter": "Sep 2026", "promoters": 50.31, "fii": 22.06, "dii": 17.44, "public": 10.19},
]
SECTORS = [
    {"sector": "Metals", "return_pct": 2.84},
    {"sector": "Banks", "return_pct": 0.92},
    {"sector": "IT", "return_pct": -1.37},
    {"sector": "Pharma", "return_pct": -0.48},
    {"sector": "Auto", "return_pct": 1.15},
]
TARGETS = [
    {"symbol": "TCS", "low_target": 3650.0, "high_target": 4720.0},
    {"symbol": "INFY", "low_target": 1420.0, "high_target": 1980.0},
    {"symbol": "HDFCBANK", "low_target": 1580.0, "high_target": 2150.0},
]
NIFTY_PE = {"index": "NIFTY 50", "pe": 22.41}
NOTE = (
    "The desk's note on HDFCBANK: deposit growth picked up in the quarter and the "
    "management expects margins to hold. No figures were published with the note."
)

RESEARCH_TOOLS: list[dict[str, Any]] = [
    {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": {"symbol": {"type": "string"}}},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    }
    for name, description in (
        ("get_shareholding", "Latest shareholding pattern of one stock, in percent."),
        ("get_shareholding_history", "Shareholding pattern of one stock for the last quarters."),
        ("get_sector_returns", "Today's return of each NSE sector index, in percent."),
        ("get_target_prices", "Analysts' lowest and highest target price for a few stocks."),
        ("get_52_week_ranges", "The 52-week low and high of a few stocks."),
        ("get_index_pe", "The current price to earnings ratio of an index."),
        ("get_research_note", "The desk's latest written note on one stock."),
    )
]


def _text(payload: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload)}]}


def _structured(summary: str, payload: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": summary}], "structuredContent": payload}


_ANSWERS: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
    "get_top_movers": lambda _a: _text({"data": GAINERS}),
    "nse_get_gainers": lambda _a: _text({"data": GAINERS}),
    "get_market_breadth": lambda _a: _text({"data": BREADTH}),
    "get_52_week_high_low": lambda _a: _text(RANGE_52W),
    "get_top_by_volume": lambda _a: _text({"data": VOLUMES}),
    "compare_stocks": lambda _a: _text({"data": COMPARED}),
    "get_stock_history": lambda _a: _text({"symbol": "INFY", "data": HISTORY}),
    "get_shareholding": lambda _a: _structured(
        "Shareholding of RELIANCE for the September 2026 quarter.", {"rows": SHAREHOLDING}
    ),
    "get_shareholding_history": lambda _a: _text({"data": SHAREHOLDING_BY_QUARTER}),
    "get_sector_returns": lambda _a: _text({"data": SECTORS}),
    "get_target_prices": lambda _a: _text({"data": TARGETS}),
    "get_52_week_ranges": lambda _a: _text({"data": RANGES_52W}),
    "get_index_pe": lambda _a: _text(NIFTY_PE),
    "get_research_note": lambda _a: {"content": [{"type": "text", "text": NOTE}]},
}


def facts() -> dict[str, Any]:
    """The connectors' figures as answer-key entries: ``conn.gainers.TATASTEEL.pchange`` and the rest."""
    out: dict[str, Any] = {}
    for name, rows, key in (
        ("gainers", GAINERS, "symbol"),
        ("breadth", BREADTH, "side"),
        ("volume", VOLUMES, "symbol"),
        ("compare", COMPARED, "symbol"),
        ("history", HISTORY, "date"),
        ("holding", SHAREHOLDING, "holder"),
        ("holding_q", SHAREHOLDING_BY_QUARTER, "quarter"),
        ("sector", SECTORS, "sector"),
        ("target", TARGETS, "symbol"),
        ("range52", RANGES_52W, "symbol"),
    ):
        for row in rows:
            label = str(row[key]).replace(" ", "_")
            for field, value in row.items():
                if field != key:
                    out[f"conn.{name}.{label}.{field}"] = value
    out.update({f"conn.range.{field}": value for field, value in RANGE_52W.items()})
    out["conn.pe.nifty"] = NIFTY_PE["pe"]
    return out


def _nse_tools() -> dict[str, list[dict[str, Any]]]:
    manifest = json.loads((NSE_MODULE / "connector.json").read_text(encoding="utf-8"))
    recorded = json.loads((NSE_MODULE / "fixtures" / "tools_list.json").read_text(encoding="utf-8"))
    return {
        urlsplit(server["url"]).path: recorded[server["key"]]["tools"]
        for server in manifest["servers"]
    }


_TOOLS = {**_nse_tools(), "/mcp": RESEARCH_TOOLS}


def post(
    url: str,
    headers: Mapping[str, str],
    body: bytes,
    timeout: Any,
    *,
    budget_s: float | None = None,
) -> Any:
    """The MCP client's transport: answer one JSON-RPC request for NSE or the research server."""
    from services.agent.mcp.client import _Reply

    message = json.loads(body or b"{}")
    if message.get("id") is None:
        return _Reply(status=202, headers={}, text="")
    method, params = message.get("method"), message.get("params") or {}
    reply_headers = {"content-type": "application/json"}
    if method == "initialize":
        result: dict[str, Any] = {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "benchmark-connectors", "version": "1.0"},
        }
        reply_headers["mcp-session-id"] = "benchmark"
    elif method == "tools/list":
        result = {"tools": _TOOLS.get(urlsplit(url).path, [])}
    elif method == "tools/call" and params.get("name") in _ANSWERS:
        result = _ANSWERS[params["name"]](params.get("arguments") or {})
    else:
        error = {"code": -32602, "message": f"Unknown tool: {params.get('name')}"}
        return _Reply(
            status=200,
            headers=reply_headers,
            text=json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": error}),
        )
    return _Reply(
        status=200,
        headers=reply_headers,
        text=json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}),
    )
