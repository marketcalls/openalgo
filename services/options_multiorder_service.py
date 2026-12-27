"""
Options Multi-Order Service

Places multiple option legs with common underlying, resolving symbols based on offset.
BUY legs are executed first, then SELL legs for margin efficiency.
Supports split orders per leg if splitsize is specified.

When a request has both BUY and SELL legs, a failed BUY hedge stops the SELL
legs from being sent, so the structure is not left as a naked short. The
overall response is success only when every leg completed.
"""

import copy
import math
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from database.auth_db import get_auth_token_broker
from database.settings_db import get_analyze_mode
from events import AnalyzerErrorEvent, MultiOrderCompletedEvent
from services.option_symbol_service import (
    NO_SPOT_EXCHANGES,
    construct_option_symbol,
    find_option_in_database,
    get_option_exchange,
    get_option_symbol,
    parse_underlying_symbol,
)
from services.place_order_service import place_order
from services.quotes_service import get_quotes
from utils.broker_backpressure import BrokerBusyError
from utils.event_bus import bus
from utils.logging import get_logger

logger = get_logger(__name__)

# Maximum number of split orders per leg
MAX_SPLIT_ORDERS_PER_LEG = 100


# Get rate limit from environment (default: 10 per second)
def get_order_rate_limit():
    """Parse ORDER_RATE_LIMIT and return delay in seconds between orders"""
    rate_limit_str = os.getenv("ORDER_RATE_LIMIT", "10 per second")
    try:
        rate = int(rate_limit_str.split()[0])
        return 1.0 / rate if rate > 0 else 0.1
    except (ValueError, IndexError):
        return 0.1  # Default 100ms delay


def get_underlying_ltp(
    underlying: str, exchange: str, api_key: str
) -> tuple[bool, float | None, str]:
    """
    Fetch the LTP of the underlying symbol once.

    Args:
        underlying: Underlying symbol (e.g., "NIFTY", "NIFTY28OCT25FUT")
        exchange: Exchange (e.g., "NSE_INDEX", "NSE", "NFO")
        api_key: OpenAlgo API key

    Returns:
        Tuple of (success, ltp, error_message)
    """
    try:
        # Parse underlying to get base symbol
        base_symbol, embedded_expiry = parse_underlying_symbol(underlying)

        # Determine the quote exchange (where to fetch LTP from)
        quote_exchange = exchange
        if exchange.upper() in ["NFO", "BFO"]:
            # User passed options exchange, need to map back to index/equity
            if base_symbol in [
                "NIFTY",
                "BANKNIFTY",
                "FINNIFTY",
                "MIDCPNIFTY",
                "NIFTYNXT50",
                "INDIAVIX",
            ]:
                quote_exchange = "NSE_INDEX"
            elif base_symbol in ["SENSEX", "BANKEX", "SENSEX50"]:
                quote_exchange = "BSE_INDEX"
            else:
                # Assume it's an equity symbol
                quote_exchange = "NSE" if exchange.upper() == "NFO" else "BSE"

        # For MCX/CDS: no spot symbol exists, so use the full futures symbol for LTP
        # For NSE/BSE: use base symbol (spot/index symbol exists)
        if embedded_expiry:
            if exchange.upper() in ["MCX", "CDS"]:
                quote_symbol = underlying.upper()
            else:
                quote_symbol = base_symbol
        else:
            quote_symbol = underlying

        logger.info(f"Fetching LTP once for: {quote_symbol} on {quote_exchange}")

        success, quote_response, status_code = get_quotes(
            symbol=quote_symbol, exchange=quote_exchange, api_key=api_key
        )

        if not success:
            error_msg = quote_response.get("message", "Unknown error")
            logger.error(f"Failed to fetch LTP for {quote_symbol}: {error_msg}")
            return False, None, f"Failed to fetch LTP for {quote_symbol}. {error_msg}"

        # Extract LTP from quote response
        ltp = quote_response.get("data", {}).get("ltp")
        if ltp is None:
            logger.error(f"LTP not found in quote response for {quote_symbol}")
            return False, None, f"Could not determine LTP for {quote_symbol}"

        logger.info(f"Got LTP: {ltp} for {quote_symbol} (single fetch)")
        return True, ltp, ""

    except Exception as e:
        logger.exception(f"Error fetching underlying LTP: {e}")
        return False, None, str(e)


def legs_share_one_reference(underlying: str | None, exchange: str | None) -> bool:
    """Whether one underlying price serves every leg of the order.

    On an exchange with no spot, each expiry's options are written on their
    own future, so a bare product has no single price: each leg is resolved
    against the future of its own expiry. A futures contract named in
    ``underlying`` is the reference the caller chose, for every leg.
    """
    _, embedded_expiry = parse_underlying_symbol(underlying or "")
    return bool(embedded_expiry) or (exchange or "").upper() not in NO_SPOT_EXCHANGES


def emit_analyzer_error(request_data: dict[str, Any], error_message: str) -> dict[str, Any]:
    """Helper function to emit analyzer error events via the event bus."""
    error_response = {"mode": "analyze", "status": "error", "message": error_message}

    analyzer_request = request_data.copy()
    if "apikey" in analyzer_request:
        del analyzer_request["apikey"]
    analyzer_request["api_type"] = "optionsmultiorder"

    bus.publish(AnalyzerErrorEvent(
        mode="analyze",
        api_type="optionsmultiorder",
        request_data=analyzer_request,
        response_data=error_response,
        error_message=error_message,
        api_key=request_data.get("apikey", ""),
    ))

    return error_response


def place_single_split_order_for_leg(
    order_data: dict[str, Any],
    api_key: str,
    order_num: int,
    total_orders: int,
    auth_token: str | None = None,
    broker: str | None = None,
    prefetched_quote: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Place a single split order for a leg and return result.

    Args:
        order_data: Order data with symbol, exchange, action, quantity, etc.
        api_key: OpenAlgo API key
        order_num: Order number in the split sequence
        total_orders: Total number of split orders
        auth_token: Direct broker auth token (optional)
        broker: Broker name (optional)
        prefetched_quote: Pre-fetched quote for sandbox batch optimization (optional)

    Returns:
        Result dictionary with order status
    """
    try:
        # Pass emit_event=False to suppress per-order socket events
        # A summary event is emitted at the end of all legs
        success, order_response, status_code = place_order(
            order_data=order_data,
            api_key=api_key,
            auth_token=auth_token,
            broker=broker,
            emit_event=False,
            prefetched_quote=prefetched_quote,
        )

        if success:
            return {
                "order_num": order_num,
                "quantity": int(order_data["quantity"]),
                "status": "success",
                "orderid": order_response.get("orderid"),
            }
        else:
            return {
                "order_num": order_num,
                "quantity": int(order_data["quantity"]),
                "status": "error",
                "message": order_response.get("message", "Failed to place order"),
            }
    except Exception as e:
        logger.exception(f"Error placing split order {order_num} for leg: {e}")
        return {
            "order_num": order_num,
            "quantity": int(order_data["quantity"]),
            "status": "error",
            "message": "Failed to place order due to internal error",
        }


def resolve_leg_symbol_by_strike(
    underlying: str,
    exchange: str,
    expiry_date: str,
    strike: Any,
    option_type: Any,
    underlying_ltp: float | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """Resolve a leg that names its own strike instead of an offset.

    The offset path prices the strike off the underlying LTP at run time, which
    is what a repeating workflow wants. A leg that names an absolute strike is
    asking for one specific contract instead, so the strike is taken as given
    and only has to exist in the master contract.

    Returns the same ``(success, response, status_code)`` shape as
    ``get_option_symbol()`` and carries the same three keys the caller reads:
    ``symbol``, ``exchange`` and ``underlying_ltp``.
    """
    # bool is an int subclass, so True would otherwise pass as a strike of 1.
    if (
        isinstance(strike, bool)
        or not isinstance(strike, (int, float))
        or not math.isfinite(strike)
        or strike <= 0
    ):
        return (
            False,
            {
                "status": "error",
                "message": f"Invalid strike: {strike!r}. Strike must be a positive number.",
            },
            400,
        )

    normalized_type = option_type.strip().upper() if isinstance(option_type, str) else option_type
    if normalized_type not in ("CE", "PE"):
        return (
            False,
            {
                "status": "error",
                "message": (
                    f"Invalid option_type: {option_type!r}. Supported option types are CE and PE."
                ),
            },
            400,
        )

    base_symbol, embedded_expiry = parse_underlying_symbol(underlying)
    resolved_expiry = embedded_expiry or expiry_date
    if not resolved_expiry:
        return (
            False,
            {"status": "error", "message": "No expiry date available to resolve the leg symbol."},
            400,
        )

    options_exchange = get_option_exchange(exchange or "")
    option_symbol = construct_option_symbol(
        base_symbol, resolved_expiry, strike, normalized_type
    )

    # A named strike is only usable if the exchange actually lists it. Saying
    # which strike failed beats a broker-side "invalid symbol" further down.
    option_info = find_option_in_database(option_symbol, options_exchange)
    if not option_info:
        return (
            False,
            {
                "status": "error",
                "message": (
                    f"Option symbol {option_symbol} not found in {options_exchange}. "
                    f"Check that strike {strike} is listed for {base_symbol} "
                    f"{resolved_expiry}, or re-download the master contract."
                ),
            },
            404,
        )

    return (
        True,
        {
            "status": "success",
            "symbol": option_info.get("symbol", option_symbol),
            "exchange": option_info.get("exchange", options_exchange),
            "strike": strike,
            "expiry_date": resolved_expiry,
            "option_type": normalized_type,
            "underlying_ltp": underlying_ltp,
        },
        200,
    )


def resolve_leg_symbol(
    leg_data: dict[str, Any],
    common_data: dict[str, Any],
    api_key: str,
    underlying_ltp: float | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """Resolve one leg to a tradable option symbol.

    A leg either names an absolute strike or an offset resolved against the
    live underlying. The strike wins when both are present, since it is the
    more specific of the two. Both branches return the same shape, so callers
    read ``symbol``/``exchange``/``underlying_ltp`` either way.
    """
    leg_expiry = leg_data.get("expiry_date") or common_data.get("expiry_date")
    leg_strike = leg_data.get("strike")

    if leg_strike is not None:
        return resolve_leg_symbol_by_strike(
            underlying=common_data.get("underlying"),
            exchange=common_data.get("exchange"),
            expiry_date=leg_expiry,
            strike=leg_strike,
            option_type=leg_data.get("option_type"),
            underlying_ltp=underlying_ltp,
        )

    return get_option_symbol(
        underlying=common_data.get("underlying"),
        exchange=common_data.get("exchange"),
        expiry_date=leg_expiry,
        strike_int=common_data.get("strike_int"),
        offset=leg_data.get("offset"),
        option_type=leg_data.get("option_type"),
        api_key=api_key,
        underlying_ltp=underlying_ltp,
    )


def resolve_and_place_leg(
    leg_data: dict[str, Any],
    common_data: dict[str, Any],
    api_key: str,
    leg_index: int,
    total_legs: int,
    auth_token: str | None = None,
    broker: str | None = None,
    underlying_ltp: float | None = None,
    leg_quote_cache: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Resolve option symbol and place order for a single leg.
    Supports split orders if splitsize is specified in leg_data.

    Args:
        leg_data: Leg-specific data (offset, option_type, action, quantity, splitsize, etc.)
        common_data: Common data (underlying, exchange, expiry_date, strike_int, strategy)
        api_key: OpenAlgo API key
        leg_index: Index of this leg
        total_legs: Total number of legs
        auth_token: Direct broker auth token (optional)
        broker: Broker name (optional)
        underlying_ltp: Pre-fetched underlying LTP to avoid redundant quote requests
        leg_quote_cache: Pre-fetched quotes keyed by (symbol, exchange) for sandbox batch optimization

    Returns:
        Result dictionary with leg details and order status
    """
    try:
        # Step 1: Resolve option symbol
        # Use leg-specific expiry_date if provided, otherwise fall back to common expiry_date
        success, symbol_response, status_code = resolve_leg_symbol(
            leg_data, common_data, api_key, underlying_ltp
        )

        if not success:
            return {
                "leg": leg_index + 1,
                "offset": leg_data.get("offset"),
                "strike": leg_data.get("strike"),
                "option_type": leg_data.get("option_type", "").upper(),
                "action": leg_data.get("action", "").upper(),
                "status": "error",
                "message": symbol_response.get("message", "Failed to resolve option symbol"),
            }

        resolved_symbol = symbol_response.get("symbol")
        resolved_exchange = symbol_response.get("exchange")
        underlying_ltp = symbol_response.get("underlying_ltp")

        # Check if split order is requested for this leg
        splitsize = leg_data.get("splitsize", 0) or 0
        total_quantity = int(leg_data.get("quantity", 0))

        # Step 2: Handle split orders if splitsize > 0
        if splitsize > 0:
            # Validate split parameters
            num_full_orders = total_quantity // splitsize
            remaining_qty = total_quantity % splitsize
            total_split_orders = num_full_orders + (1 if remaining_qty > 0 else 0)

            if total_split_orders > MAX_SPLIT_ORDERS_PER_LEG:
                return {
                    "leg": leg_index + 1,
                    "symbol": resolved_symbol,
                    "exchange": resolved_exchange,
                    "offset": leg_data.get("offset"),
                    "strike": leg_data.get("strike"),
                    "option_type": leg_data.get("option_type", "").upper(),
                    "action": leg_data.get("action", "").upper(),
                    "status": "error",
                    "message": f"Split orders would exceed maximum limit of {MAX_SPLIT_ORDERS_PER_LEG} per leg",
                }

            logger.info(
                f"Split order for leg {leg_index + 1}: total_qty={total_quantity}, "
                f"splitsize={splitsize}, orders={total_split_orders}"
            )

            # Base order data template - include underlying_ltp for execution reference
            base_order_data = {
                "apikey": api_key,
                "strategy": common_data.get("strategy"),
                "exchange": resolved_exchange,
                "symbol": resolved_symbol,
                "action": leg_data.get("action"),
                "pricetype": leg_data.get("pricetype", "MARKET"),
                "product": leg_data.get("product", "NRML"),
                "price": leg_data.get("price", 0.0),
                "trigger_price": leg_data.get("trigger_price", 0.0),
                "disclosed_quantity": leg_data.get("disclosed_quantity", 0),
                "underlying_ltp": underlying_ltp,  # Pass LTP for execution reference
            }

            # Process split orders sequentially with rate limiting
            split_results = []
            order_delay = get_order_rate_limit()

            # Look up pre-fetched quote for this resolved option symbol
            prefetched = (leg_quote_cache or {}).get((resolved_symbol, resolved_exchange))

            # Place full-size orders
            for i in range(num_full_orders):
                if i > 0:
                    time.sleep(order_delay)  # Rate limit delay between orders
                order_data = copy.deepcopy(base_order_data)
                order_data["quantity"] = splitsize
                result = place_single_split_order_for_leg(
                    order_data, api_key, i + 1, total_split_orders, auth_token, broker,
                    prefetched_quote=prefetched,
                )
                split_results.append(result)

            # Place remaining quantity order if any
            if remaining_qty > 0:
                if num_full_orders > 0:
                    time.sleep(order_delay)  # Rate limit delay
                order_data = copy.deepcopy(base_order_data)
                order_data["quantity"] = remaining_qty
                result = place_single_split_order_for_leg(
                    order_data, api_key, total_split_orders, total_split_orders, auth_token, broker,
                    prefetched_quote=prefetched,
                )
                split_results.append(result)

            # A split hedge is complete only when every child order was placed.
            # Counting a partial split as success would let the matching SELL
            # legs go out against an undersized BUY.
            successful_orders = sum(1 for r in split_results if r.get("status") == "success")
            overall_status = (
                "success" if split_results and successful_orders == len(split_results) else "error"
            )

            result = {
                "leg": leg_index + 1,
                "symbol": resolved_symbol,
                "exchange": resolved_exchange,
                # The split path reports one aggregated leg. Without product,
                # subscribers keying on (symbol, exchange, product) cannot match
                # it, unlike the non-split path below.
                "product": leg_data.get("product", "NRML"),
                "offset": leg_data.get("offset"),
                "strike": leg_data.get("strike"),
                "option_type": leg_data.get("option_type", "").upper(),
                "action": leg_data.get("action", "").upper(),
                "status": overall_status,
                "total_quantity": total_quantity,
                "split_size": splitsize,
                "split_results": split_results,
                "mode": "analyze" if get_analyze_mode() else "live",
            }
            if overall_status != "success":
                result["message"] = (
                    f"Only {successful_orders} of {len(split_results)} split orders "
                    "were placed for this leg."
                )
            return result

        # Step 2 (non-split): Construct regular order data - include underlying_ltp for execution reference
        order_data = {
            "apikey": api_key,
            "strategy": common_data.get("strategy"),
            "exchange": resolved_exchange,
            "symbol": resolved_symbol,
            "action": leg_data.get("action"),
            "quantity": leg_data.get("quantity"),
            "pricetype": leg_data.get("pricetype", "MARKET"),
            "product": leg_data.get("product", "NRML"),
            "price": leg_data.get("price", 0.0),
            "trigger_price": leg_data.get("trigger_price", 0.0),
            "disclosed_quantity": leg_data.get("disclosed_quantity", 0),
            "underlying_ltp": underlying_ltp,  # Pass LTP for execution reference
        }

        # Step 3: Place the order
        # Pass emit_event=False to suppress per-leg socket events
        # A summary event is emitted at the end of all legs
        # Look up pre-fetched quote for this resolved option symbol
        prefetched = (leg_quote_cache or {}).get((resolved_symbol, resolved_exchange))
        success, order_response, status_code = place_order(
            order_data=order_data,
            api_key=api_key,
            auth_token=auth_token,
            broker=broker,
            emit_event=False,
            prefetched_quote=prefetched,
        )

        if success:
            result = {
                "leg": leg_index + 1,
                "symbol": resolved_symbol,
                "exchange": resolved_exchange,
                # Each leg can carry its own product, so the summary event's
                # value is not authoritative for subscribers keying on the leg.
                "product": order_data.get("product", ""),
                "offset": leg_data.get("offset"),
                "strike": leg_data.get("strike"),
                "option_type": leg_data.get("option_type", "").upper(),
                "action": leg_data.get("action", "").upper(),
                "status": "success",
                "orderid": order_response.get("orderid"),
                "mode": order_response.get("mode", "live"),
            }

            # Note: Toast notification is emitted once at the end of multiorder processing
            # to avoid multiple toast messages for each leg

            return result
        else:
            return {
                "leg": leg_index + 1,
                "symbol": resolved_symbol,
                "exchange": resolved_exchange,
                "offset": leg_data.get("offset"),
                "strike": leg_data.get("strike"),
                "option_type": leg_data.get("option_type", "").upper(),
                "action": leg_data.get("action", "").upper(),
                "status": "error",
                "message": order_response.get("message", "Order placement failed"),
            }

    except BrokerBusyError as e:
        # Refused before it was sent: the broker's request queue was longer
        # than a caller may wait under the gthread worker. Never raised under
        # eventlet or the development server.
        logger.warning(f"Options leg {leg_index + 1} not sent, broker busy: {e}")
        return {
            "leg": leg_index + 1,
            "offset": leg_data.get("offset", "Unknown"),
            "option_type": leg_data.get("option_type", "").upper(),
            "action": leg_data.get("action", "").upper(),
            "status": "error",
            "message": str(e),
        }
    except Exception as e:
        logger.exception(f"Error processing leg {leg_index + 1}: {e}")
        return {
            "leg": leg_index + 1,
            "offset": leg_data.get("offset", "Unknown"),
            "option_type": leg_data.get("option_type", "").upper(),
            "action": leg_data.get("action", "").upper(),
            "status": "error",
            "message": f"Internal error: {str(e)}",
        }


HEDGE_SKIP_MESSAGE = (
    "Skipped because a protective BUY hedge leg failed. "
    "SELL legs were not sent, so this structure is not left unhedged. "
    "Check the failed BUY legs, then place the structure again."
)


def leg_fully_succeeded(result: dict[str, Any]) -> bool:
    """Whether a leg placed every order it asked for.

    A split leg is complete only when every child order succeeded. A parent
    marked success after a partial split would otherwise hide an undersized
    hedge.
    """
    if result.get("status") != "success":
        return False
    split_results = result.get("split_results")
    if isinstance(split_results, list):
        return bool(split_results) and all(
            child.get("status") == "success" for child in split_results
        )
    return True


def skipped_sell_leg(leg_index: int, leg_data: dict[str, Any], reason: str) -> dict[str, Any]:
    """Record a SELL leg that was not sent because a BUY hedge failed."""
    return {
        "leg": leg_index + 1,
        "offset": leg_data.get("offset"),
        "strike": leg_data.get("strike"),
        "option_type": str(leg_data.get("option_type", "")).upper(),
        "action": "SELL",
        "status": "error",
        "message": reason,
    }


def multiorder_outcome(successful_legs: int, failed_legs: int) -> tuple[bool, str, int, str | None]:
    """Map leg counts to the service success flag, body status, HTTP code and message."""
    if failed_legs == 0:
        return True, "success", 200, None
    if successful_legs == 0:
        return (
            False,
            "error",
            502,
            "No legs were placed. Check each leg's message, fix the cause, then try again.",
        )
    return (
        False,
        "partial",
        207,
        "One or more legs did not complete. Check results before treating this structure as complete.",
    )


def process_multiorder_with_auth(
    multiorder_data: dict[str, Any],
    auth_token: str,
    broker: str,
    api_key: str,
    original_data: dict[str, Any],
) -> tuple[bool, dict[str, Any], int]:
    """
    Process options multi-order with provided authentication.
    BUY legs execute first, then SELL legs.

    When both sides are present and any BUY hedge fails, SELL legs are skipped
    rather than sent as naked shorts. The call succeeds only when every leg
    completed.
    """
    # Prepare common data
    common_data = {
        "underlying": multiorder_data.get("underlying"),
        "exchange": multiorder_data.get("exchange"),
        "expiry_date": multiorder_data.get("expiry_date"),
        "strike_int": multiorder_data.get("strike_int"),
        "strategy": multiorder_data.get("strategy"),
    }

    legs = multiorder_data.get("legs", [])
    total_legs = len(legs)

    # Separate BUY and SELL legs
    buy_legs = [(i, leg) for i, leg in enumerate(legs) if leg.get("action", "").upper() == "BUY"]
    sell_legs = [(i, leg) for i, leg in enumerate(legs) if leg.get("action", "").upper() == "SELL"]

    results = []
    underlying_ltp = None

    # Fetch underlying LTP once (single quote fetch for all legs)
    underlying = common_data.get("underlying")
    exchange = common_data.get("exchange")
    if legs and legs_share_one_reference(underlying, exchange):
        success, ltp, error_msg = get_underlying_ltp(underlying, exchange, api_key)
        if success:
            underlying_ltp = ltp
            logger.info(f"Using single LTP fetch for all legs: {underlying_ltp}")
        else:
            logger.warning(f"Failed to fetch underlying LTP: {error_msg}. Will retry per leg.")

    # Check if any leg has splitsize > 0 (requires delay between orders)
    has_split_orders = any(leg.get("splitsize", 0) > 0 for _, leg in buy_legs + sell_legs)
    order_delay = get_order_rate_limit() if has_split_orders else 0

    # Pre-fetch quotes for all legs in sandbox mode via single multiquotes call.
    # Each leg has a different option symbol — without this, each leg would make
    # its own REST API quote call (~300-500ms each).
    leg_quote_cache = {}
    if get_analyze_mode():
        try:
            # Resolve all option symbols first (DB lookups, fast)
            resolved_symbols = []
            for _, leg in buy_legs + sell_legs:
                success_sym, sym_response, _ = resolve_leg_symbol(
                    leg, common_data, api_key, underlying_ltp
                )
                if success_sym:
                    sym = sym_response.get("symbol")
                    exch = sym_response.get("exchange")
                    if sym and exch:
                        resolved_symbols.append({"symbol": sym, "exchange": exch})

            # Batch-fetch all option quotes in one multiquotes call
            if resolved_symbols:
                from services.quotes_service import get_multiquotes
                success_mq, mq_response, _ = get_multiquotes(
                    symbols=resolved_symbols, api_key=api_key
                )
                if success_mq and "results" in mq_response:
                    for result in mq_response["results"]:
                        sym = result.get("symbol")
                        exch = result.get("exchange")
                        data = result.get("data")
                        if sym and exch and data:
                            leg_quote_cache[(sym, exch)] = data
                    logger.info(
                        f"Pre-fetched {len(leg_quote_cache)} option quotes for multiorder"
                    )
        except Exception as e:
            logger.debug(f"Multiquotes pre-fetch failed for multiorder, falling back to per-leg fetch: {e}")

    # Process all legs sequentially (avoids ThreadPoolExecutor + eventlet hang)
    # Process BUY legs first
    for i, (orig_idx, leg) in enumerate(buy_legs):
        if order_delay and i > 0:
            time.sleep(order_delay)
        result = resolve_and_place_leg(
            leg, common_data, api_key, orig_idx, total_legs, auth_token, broker, underlying_ltp,
            leg_quote_cache=leg_quote_cache,
        )
        if result:
            results.append(result)

    buy_hedge_failed = bool(buy_legs) and bool(sell_legs) and (
        len(results) < len(buy_legs) or any(not leg_fully_succeeded(result) for result in results)
    )

    # Then process SELL legs, unless a protective BUY hedge already failed.
    if buy_hedge_failed:
        logger.warning(
            "Skipping SELL legs because a protective BUY hedge leg failed; "
            "the structure would otherwise be left unhedged"
        )
        for orig_idx, leg in sell_legs:
            results.append(skipped_sell_leg(orig_idx, leg, HEDGE_SKIP_MESSAGE))
    else:
        for i, (orig_idx, leg) in enumerate(sell_legs):
            if order_delay and (i > 0 or buy_legs):
                time.sleep(order_delay)
            result = resolve_and_place_leg(
                leg, common_data, api_key, orig_idx, total_legs, auth_token, broker, underlying_ltp,
                leg_quote_cache=leg_quote_cache,
            )
            if result:
                results.append(result)

    # Sort results by leg number
    results.sort(key=lambda x: x.get("leg", 0))

    # Count successful and failed legs
    successful_legs = sum(1 for r in results if leg_fully_succeeded(r))
    failed_legs = len(results) - successful_legs
    ok, status, status_code, message = multiorder_outcome(successful_legs, failed_legs)

    # Build response
    mode = "analyze" if get_analyze_mode() else "live"
    response_data = {
        "status": status,
        "underlying": common_data.get("underlying"),
        "underlying_ltp": underlying_ltp,
        "results": results,
    }
    if message:
        response_data["message"] = message

    # Add mode if in analyze mode
    if get_analyze_mode():
        response_data["mode"] = "analyze"

    # Prepare request data for logging (without apikey)
    request_log = original_data.copy()
    if "apikey" in request_log:
        del request_log["apikey"]
    request_log["api_type"] = "optionsmultiorder"

    bus.publish(MultiOrderCompletedEvent(
        mode=mode,
        api_type="optionsmultiorder",
        strategy=common_data.get("strategy", ""),
        underlying=common_data.get("underlying", ""),
        exchange=common_data.get("exchange", ""),
        results=results,
        successful_legs=successful_legs,
        failed_legs=failed_legs,
        total=len(results),
        request_data=request_log,
        response_data=response_data,
        api_key=api_key or "",
    ))

    return ok, response_data, status_code


def place_options_multiorder(
    multiorder_data: dict[str, Any],
    api_key: str | None = None,
    auth_token: str | None = None,
    broker: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Place multiple option legs with common underlying.
    BUY legs are executed first for margin efficiency.
    A failed BUY hedge skips SELL legs when both sides are present.

    Args:
        multiorder_data: Multi-order data containing underlying, exchange, legs, etc.
        api_key: OpenAlgo API key (for API-based calls)
        auth_token: Direct broker auth token (for internal calls)
        broker: Broker name (for internal calls)

    Returns:
        Tuple containing:
        - Success status (bool)
        - Response data (dict)
        - HTTP status code (int)
    """
    original_data = copy.deepcopy(multiorder_data)
    if api_key:
        original_data["apikey"] = api_key
        multiorder_data["apikey"] = api_key

    # Validate legs exist
    legs = multiorder_data.get("legs", [])
    if not legs:
        error_msg = "No legs provided in the request"
        if get_analyze_mode():
            return False, emit_analyzer_error(original_data, error_msg), 400
        return False, {"status": "error", "message": error_msg}, 400

    # Case 1: API-based authentication
    if api_key and not (auth_token and broker):
        # Check if order should be routed to Action Center
        from services.order_router_service import hold_for_approval

        held = hold_for_approval(api_key, original_data, "optionsmultiorder")
        if held is not None:
            return held

        AUTH_TOKEN, broker_name = get_auth_token_broker(api_key)
        if AUTH_TOKEN is None:
            error_response = {"status": "error", "message": "Invalid openalgo apikey"}
            return False, error_response, 403

        return process_multiorder_with_auth(
            multiorder_data, AUTH_TOKEN, broker_name, api_key, original_data
        )

    # Case 2: Direct internal call
    elif auth_token and broker:
        return process_multiorder_with_auth(
            multiorder_data, auth_token, broker, api_key or "", original_data
        )

    # Case 3: Invalid parameters
    else:
        error_response = {
            "status": "error",
            "message": "Either api_key or both auth_token and broker must be provided",
        }
        return False, error_response, 400
