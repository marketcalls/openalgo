from typing import Dict, List

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for

from database.symbol import enhanced_search_symbols
from database.token_db_enhanced import extract_underlying_from_symbol, fno_search_symbols
from database.token_db_enhanced import get_distinct_expiries_cached as get_distinct_expiries
from database.token_db_enhanced import get_distinct_underlyings_cached as get_distinct_underlyings
from utils.constants import FNO_EXCHANGES
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

search_bp = Blueprint("search_bp", __name__, url_prefix="/search")

#: Underlyings quoted from an index rather than from the F&O venue.
NSE_INDEX_SYMBOLS = {
    "NIFTY",
    "BANKNIFTY",
    "FINNIFTY",
    "MIDCPNIFTY",
    "NIFTYNXT50",
    "NIFTYIT",
    "NIFTYPHARMA",
    "NIFTYBANK",
}
BSE_INDEX_SYMBOLS = {"SENSEX", "BANKEX", "SENSEX50"}

#: "N strikes from ATM" takes at most this many strikes each way, so one query
#: cannot be turned into a full chain with the filter left in place.
MAX_STRIKES_FROM_ATM = 100


@search_bp.route("/token")
@check_session_validity
def token():
    """Route for the search form page"""
    return render_template("token.html")


@search_bp.route("/")
@check_session_validity
def search():
    """Main search route for full results page with FNO filters"""
    query = request.args.get("symbol", "").strip() or None
    exchange = request.args.get("exchange")

    # FNO filter parameters
    expiry = request.args.get("expiry", "").strip() or None
    instrumenttype = request.args.get("instrumenttype", "").strip() or None
    underlying = request.args.get("underlying", "").strip() or None
    strike_min_str = request.args.get("strike_min", "").strip()
    strike_max_str = request.args.get("strike_max", "").strip()

    # Parse strike range
    strike_min = float(strike_min_str) if strike_min_str else None
    strike_max = float(strike_max_str) if strike_max_str else None

    # Check if any FNO filters are applied
    has_fno_filters = any([expiry, instrumenttype, underlying, strike_min, strike_max])

    # Search is allowed when:
    #   1) a query is provided, OR
    #   2) an exchange is selected (exchange-only browse for ANY exchange — NSE, BSE,
    #      NFO, BFO, MCX, CDS, BCD, NCDEX, NCO, NSE_INDEX, BSE_INDEX, GLOBAL_INDEX,
    #      and crypto exchanges).
    # Without either, refuse — full-table scans aren't useful and are slow.
    if not query and not exchange:
        logger.info("Empty search query received without exchange filter")
        flash("Please enter a search term or select an exchange.", "error")
        return render_template("token.html")

    # Use FNO search if any FNO filters are applied or it's an FNO exchange
    if has_fno_filters or exchange in FNO_EXCHANGES:
        logger.info(
            f"FNO search: query={query}, exchange={exchange}, expiry={expiry}, "
            f"type={instrumenttype}, underlying={underlying}, strike={strike_min}-{strike_max}"
        )
        # fno_search_symbols returns list of dicts directly (cache-based)
        results_dicts = fno_search_symbols(
            query=query,
            exchange=exchange,
            expiry=expiry,
            instrumenttype=instrumenttype,
            strike_min=strike_min,
            strike_max=strike_max,
            underlying=underlying,
        )
    else:
        logger.info(f"Standard search: query={query}, exchange={exchange}")
        results = enhanced_search_symbols(query, exchange)
        # Import freeze qty function for non-FNO exchanges
        from database.qty_freeze_db import get_freeze_qty_for_option

        # Convert SymToken objects to dicts
        results_dicts = [
            {
                "symbol": result.symbol,
                "brsymbol": result.brsymbol,
                "name": result.name,
                "exchange": result.exchange,
                "brexchange": result.brexchange,
                "token": result.token,
                "expiry": result.expiry,
                "strike": result.strike,
                "lotsize": result.lotsize,
                "contract_value": result.contract_value,
                "instrumenttype": result.instrumenttype,
                "tick_size": result.tick_size,
                "freeze_qty": get_freeze_qty_for_option(result.symbol, result.exchange),
            }
            for result in results
        ]

    if not results_dicts:
        logger.info(f"No results found for query: {query}")
        flash("No matching symbols found.", "error")
        return render_template("token.html")

    logger.info(f"Found {len(results_dicts)} results for query: {query}")
    return render_template("search.html", results=results_dicts)


def _matches_selection(row: dict, underlyings: list[str], expiries: list[str]) -> bool:
    """Whether ``row`` is one of the underlyings and expiries asked for."""
    if underlyings:
        underlying = row.get("underlying") or extract_underlying_from_symbol(
            row.get("symbol") or "", row.get("exchange") or ""
        )
        if (underlying or "").upper() not in underlyings:
            return False
    if expiries:
        wanted_expiries = {expiry.upper() for expiry in expiries}
        if str(row.get("expiry") or "").upper() not in wanted_expiries:
            return False
    return True


def _fno_to_api_dict(r: dict) -> dict:
    """Reduce an FNO cache result to the public API shape."""
    return {
        "symbol": r["symbol"],
        "brsymbol": r["brsymbol"],
        "name": r["name"],
        "exchange": r["exchange"],
        "brexchange": r.get("brexchange", ""),
        "token": r["token"],
        "expiry": r["expiry"],
        "strike": r["strike"],
        "lotsize": r.get("lotsize"),
        "contract_value": r.get("contract_value"),
        "instrumenttype": r["instrumenttype"],
        "freeze_qty": r.get("freeze_qty", 1),
    }


def _parse_multi(value: str | None) -> list[str]:
    """Split a comma-separated query parameter into a clean uppercase list."""
    if not value:
        return []
    return [v.strip().upper() for v in value.split(",") if v.strip()]


def _parse_strikes_from_atm(value: str | None) -> int | None:
    """How many strikes each way the results may keep, None when not asked for."""
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        count = int(raw)
    except ValueError:
        return None
    if count <= 0:
        return None
    return min(count, MAX_STRIKES_FROM_ATM)


def _group_key(row: dict) -> tuple[str, str] | None:
    """The (exchange, underlying) an option row's ATM is measured against.

    None for a row with no strike: a future or a cash instrument is not part of
    an option chain, so an ATM window says nothing about it.
    """
    try:
        strike = float(row.get("strike") or 0)
    except (TypeError, ValueError):
        return None
    if strike <= 0:
        return None
    underlying = row.get("underlying") or extract_underlying_from_symbol(
        row.get("symbol") or "", row.get("exchange") or ""
    )
    if not underlying:
        return None
    return (str(row.get("exchange") or "").upper(), underlying.upper())


def option_groups(rows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    """The option rows, grouped by the underlying they are written on."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        key = _group_key(row)
        if key is None:
            continue
        groups.setdefault(key, []).append(row)
    return groups


def _quote_exchange(underlying: str, exchange: str) -> str:
    """Where an underlying's own price is quoted, given the venue of its options."""
    if underlying in NSE_INDEX_SYMBOLS:
        return "NSE_INDEX"
    if underlying in BSE_INDEX_SYMBOLS:
        return "BSE_INDEX"
    if exchange == "NFO":
        return "NSE"
    if exchange == "BFO":
        return "BSE"
    return exchange


def quote_targets(rows: list[dict]) -> dict[tuple[str, str], tuple[str, str]]:
    """The (symbol, exchange) whose price is each underlying's ATM reference.

    The future the options are written on when the results hold one — that is
    the price an option is priced against on MCX and for crypto — and the
    underlying's own index or stock otherwise.
    """
    from services.option_symbol_service import resolve_underlying_quote

    futures: dict[tuple[str, str], tuple[str, str]] = {}
    for row in rows:
        symbol = str(row.get("symbol") or "")
        if not symbol.upper().endswith("FUT"):
            continue
        exchange = str(row.get("exchange") or "")
        underlying = row.get("underlying") or extract_underlying_from_symbol(symbol, exchange)
        if underlying:
            futures.setdefault(
                (exchange.upper(), underlying.upper()), (symbol, row.get("exchange"))
            )

    targets: dict[tuple[str, str], tuple[str, str]] = {}
    for exchange, underlying in option_groups(rows):
        future = futures.get((exchange, underlying))
        if future is not None:
            targets[(exchange, underlying)] = future
            continue
        resolved = resolve_underlying_quote(underlying, _quote_exchange(underlying, exchange))
        if resolved is not None:
            targets[(exchange, underlying)] = resolved
    return targets


def nearest_strikes(strikes, price: float, count: int) -> list[float]:
    """The ``count`` listed strikes closest to ``price``, lower strike first on a tie."""
    ordered = sorted({float(strike) for strike in strikes}, key=lambda s: (abs(s - price), s))
    return sorted(ordered[:count])


def keep_nearest_strikes(
    rows: list[dict], prices: dict[tuple[str, str], float], count: int
) -> list[dict]:
    """``rows`` narrowed to the ``count`` listed strikes nearest each underlying's ATM.

    Args:
        rows: The results of a search.
        prices: The last price of each quote target, keyed by (symbol, exchange),
            as :func:`quote_targets` names it.
        count: How many strikes each way to keep.

    An underlying with no price is left as it was: a quote that could not be
    read must not empty the page.
    """
    if count <= 0:
        return rows
    targets = quote_targets(rows)
    windows: dict[tuple[str, str], set[float]] = {}
    for key, group in option_groups(rows).items():
        target = targets.get(key)
        price = prices.get((target[0].upper(), target[1].upper())) if target else None
        if not price:
            logger.info(f"No price for {key[1]} on {key[0]}: its strikes are left unfiltered")
            continue
        windows[key] = set(nearest_strikes([row["strike"] for row in group], price, count))

    kept = []
    for row in rows:
        key = _group_key(row)
        window = windows.get(key) if key is not None else None
        if window is None or float(row["strike"]) in window:
            kept.append(row)
    return kept


def _session_api_key() -> str | None:
    """The logged-in trader's API key, needed to read the underlying quotes."""
    from database.auth_db import get_api_key_for_tradingview

    user = session.get("user")
    return get_api_key_for_tradingview(user) if user else None


def underlying_prices(rows: list[dict]) -> dict[tuple[str, str], float]:
    """The last price of every underlying the ATMs are taken from, in one call."""
    from services.quotes_service import get_multiquotes, quote_rows

    targets = quote_targets(rows)
    api_key = _session_api_key()
    if not targets or not api_key:
        return {}
    wanted = list(dict.fromkeys(targets.values()))
    try:
        success, response, _status = get_multiquotes(
            symbols=[{"symbol": symbol, "exchange": exchange} for symbol, exchange in wanted],
            api_key=api_key,
        )
    except Exception as e:
        logger.exception(f"Underlying quotes for the ATM filter failed: {e}")
        return {}
    if not success:
        logger.info(f"Underlying quotes for the ATM filter were refused: {response.get('message')}")
        return {}
    prices = {}
    for key, data in quote_rows(response).items():
        ltp = data.get("ltp")
        if ltp:
            prices[key] = float(ltp)
    return prices


@search_bp.route("/api/search")
@check_session_validity
def api_search():
    """API endpoint for AJAX search suggestions with FNO filters.

    Accepts comma-separated values for ``exchange``, ``underlying``, ``expiry``
    and ``instrumenttype`` so callers can request several of each in a single
    request (e.g. ``NSE,BSE`` or ``NIFTY,BANKNIFTY``). Single-value callers
    continue to work — a bare value is treated as a one-element list.

    ``strikes_atm=N`` keeps only the N listed strikes nearest each underlying's
    current price, read from one batched quote of every underlying involved.
    """
    query = request.args.get("q", "").strip() or None

    exchanges = _parse_multi(request.args.get("exchange"))
    inst_types = _parse_multi(request.args.get("instrumenttype"))
    underlyings = _parse_multi(request.args.get("underlying"))
    # Expiries are stored as they were downloaded ("27-NOV-26"), so they are
    # passed through as typed and only compared case-insensitively.
    expiries = [v.strip() for v in (request.args.get("expiry") or "").split(",") if v.strip()]
    strikes_atm = _parse_strikes_from_atm(request.args.get("strikes_atm"))

    strike_min_str = request.args.get("strike_min", "").strip()
    strike_max_str = request.args.get("strike_max", "").strip()

    strike_min = float(strike_min_str) if strike_min_str else None
    strike_max = float(strike_max_str) if strike_max_str else None

    has_fno_filters = any(
        [expiries, inst_types, underlyings, strike_min, strike_max, strikes_atm]
    )

    # Refuse to scan everything: require either a query or at least one exchange.
    if not query and not exchanges:
        logger.debug("Empty API search query received without exchange filter")
        return jsonify({"results": [], "total": 0})

    from database.qty_freeze_db import get_freeze_qty_for_option

    # The union of the choices is what a trader wants: "NIFTY,BANKNIFTY" x
    # "CE,PE" asks for all four. One value is pushed down to the cache scan;
    # several are matched here, so a wide selection costs one scan per exchange
    # and instrument type rather than one per combination. Rows are deduped by
    # (symbol, exchange) so overlapping filters cannot repeat a result.
    single_underlying = underlyings[0] if len(underlyings) == 1 else None
    single_expiry = expiries[0] if len(expiries) == 1 else None

    seen: set[tuple] = set()
    aggregated: list[dict] = []

    for exch in exchanges or [None]:
        # Decide which engine handles this exchange. The FNO engine fires when
        # any FNO-specific filter is set, OR the exchange itself is FNO.
        is_fno_path = has_fno_filters or (exch is not None and exch in FNO_EXCHANGES)

        for inst in inst_types or [None]:
            if is_fno_path:
                rows = fno_search_symbols(
                    query=query,
                    exchange=exch,
                    expiry=single_expiry,
                    instrumenttype=inst,
                    strike_min=strike_min,
                    strike_max=strike_max,
                    underlying=single_underlying,
                )
            else:
                rows = [
                    {
                        "symbol": result.symbol,
                        "brsymbol": result.brsymbol,
                        "name": result.name,
                        "exchange": result.exchange,
                        "brexchange": result.brexchange,
                        "token": result.token,
                        "expiry": result.expiry,
                        "strike": result.strike,
                        "lotsize": result.lotsize,
                        "contract_value": result.contract_value,
                        "instrumenttype": result.instrumenttype,
                        "tick_size": result.tick_size,
                        "freeze_qty": get_freeze_qty_for_option(result.symbol, result.exchange),
                    }
                    for result in enhanced_search_symbols(query, exch)
                ]
            for r in rows:
                if not _matches_selection(r, underlyings, expiries):
                    continue
                key = (r.get("symbol"), r.get("exchange"))
                if key in seen:
                    continue
                seen.add(key)
                aggregated.append(_fno_to_api_dict(r))

    if strikes_atm:
        aggregated = keep_nearest_strikes(aggregated, underlying_prices(aggregated), strikes_atm)

    logger.debug(f"API search found {len(aggregated)} results for {len(exchanges or [None])} exchange(s)")
    return jsonify({"results": aggregated, "total": len(aggregated)})


@search_bp.route("/api/expiries")
@check_session_validity
def api_expiries():
    """API endpoint to get available expiry dates for FNO symbols"""
    exchange = request.args.get("exchange", "").strip() or None
    underlying = request.args.get("underlying", "").strip() or None
    # Option-chain tools pass instrumenttype=options. Without it the list mixes
    # futures and options expiries, which coincide on NFO but not on MCX.
    instrumenttype = request.args.get("instrumenttype", "").strip() or None

    logger.debug(
        f"Fetching expiries: exchange={exchange}, underlying={underlying}, "
        f"instrumenttype={instrumenttype}"
    )
    expiries = get_distinct_expiries(
        exchange=exchange, underlying=underlying, instrumenttype=instrumenttype
    )

    return jsonify({"status": "success", "expiries": expiries})


@search_bp.route("/api/underlyings")
@check_session_validity
def api_underlyings():
    """API endpoint to get available underlying symbols for FNO.

    By default returns options-bearing underlyings only — the right shape for
    option-chain / IV-chart / GEX dropdowns. Pass ``include_futures=true`` to
    also include underlyings whose only live derivatives are futures (e.g. MCX
    commodities like NATURALGASMINI, COPPER, LEADMINI). Used by /search/token.
    """
    exchange = request.args.get("exchange", "").strip() or None
    include_futures = request.args.get("include_futures", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )

    logger.debug(
        f"Fetching underlyings: exchange={exchange}, include_futures={include_futures}"
    )
    underlyings = get_distinct_underlyings(exchange=exchange, include_futures=include_futures)

    # Filter out exchange test symbols (e.g. 011NSETEST, 021BSETEST)
    underlyings = [u for u in underlyings if "NSETEST" not in u and "BSETEST" not in u]

    return jsonify({"status": "success", "underlyings": underlyings})
