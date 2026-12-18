import http.client
import json
import os
import secrets
import threading
import time
import urllib.parse

import httpx

from broker.zerodha.mapping.mcx_contract_size import (
    McxQuantityError,
    _resolve_size,
    from_kite_quantity,
)
from broker.zerodha.mapping.transform_data import (
    map_product_type,
    reverse_map_product_type,
    transform_data,
    transform_modify_order_data,
)
from database.auth_db import get_auth_token
from database.token_db import get_br_symbol, get_oa_symbol
from utils.httpx_client import get_httpx_client, request_may_have_been_sent
from utils.logging import get_logger
from broker.zerodha.api.read_request import get_read
from utils.position_read import (
    PositionReadError,
    read_position_book,
    refuse_smart_order_on_read_failure,
)
from utils.smart_order_guard import PositionBookCache, SymbolLocks

logger = get_logger(__name__)


def get_api_response(endpoint, auth, method="GET", payload=None):
    """
    Make an API request to Zerodha's API using shared httpx client with connection pooling.

    Args:
        endpoint (str): API endpoint (e.g., '/orders')
        auth (str): Authentication token
        method (str): HTTP method (GET, POST, etc.)
        payload (dict/str, optional): Request payload

    Returns:
        dict: API response data
    """
    AUTH_TOKEN = auth
    base_url = "https://api.kite.trade"

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {"X-Kite-Version": "3", "Authorization": f"token {AUTH_TOKEN}"}

    url = f"{base_url}{endpoint}"

    try:
        # Handle different HTTP methods
        if method.upper() == "GET":
            path = endpoint.split("?", 1)[0]
            fixed_routes = {
                "/orders": "orders",
                "/trades": "trades",
                "/portfolio/positions": "positions",
                "/portfolio/holdings": "holdings",
            }
            label = fixed_routes.get(path)
            if label is None:
                parts = path.split("/")
                if len(parts) == 3 and parts[1] == "orders" and parts[2]:
                    label = "orders"
                elif (
                    len(parts) == 4
                    and parts[1] == "orders"
                    and parts[2]
                    and parts[3] == "trades"
                ):
                    label = "trades"
            if label is None:
                response = client.get(url, headers=headers)
            else:
                response = get_read(url, headers, label)
        elif method.upper() == "POST":
            if isinstance(payload, str):
                # For form-urlencoded data
                headers["Content-Type"] = "application/x-www-form-urlencoded"
                response = client.post(url, headers=headers, content=payload)
            else:
                # For JSON data
                headers["Content-Type"] = "application/json"
                response = client.post(url, headers=headers, json=payload)
        else:
            raise ValueError(f"Unsupported HTTP method: {method}")

        # Parse and return JSON response
        response.raise_for_status()
        return response.json()

    except Exception as e:
        error_msg = str(e)
        # Try to extract more error details if available
        try:
            if hasattr(e, "response") and e.response is not None:
                error_detail = e.response.json()
                error_msg = error_detail.get("message", error_msg)
        except Exception:
            pass

        logger.exception(f"API request failed: {error_msg}")
        raise


def get_order_book(auth):
    return get_api_response("/orders", auth)


def get_trade_book(auth):
    return get_api_response("/trades", auth)


def get_positions(auth):
    return get_api_response("/portfolio/positions", auth)


def get_holdings(auth):
    return get_api_response("/portfolio/holdings", auth)


# --- Per-Symbol Smart Order Lock ---
# Ensures only one smart order per symbol executes at a time.
# Others queue and execute sequentially, each getting a fresh position book.
# The registry forgets a symbol once nobody holds or waits on it, and under the
# gthread worker a wait is bounded (utils/smart_order_guard.py).
_SMART_ORDER_LOCKS = SymbolLocks()

# --- Position Book Cache ---
# Caches get_positions() for 1 second. Invalidated after each smart order placement.
# A fetch still in flight when an order invalidates the cache is returned to its
# own caller but never cached, so the next order cannot read the book from
# before the previous fill (utils/smart_order_guard.py).
_POSITION_BOOK = PositionBookCache()


def _get_symbol_lock(symbol, exchange, product):
    """Hold the smart order lock for one symbol, as a context manager.

    Yields True while holding it. Yields False when the wait ran out, which
    happens only under the gthread worker; the caller must then return
    ``SymbolLocks.busy(symbol)`` without placing an order.
    """
    return _SMART_ORDER_LOCKS.hold(symbol, exchange, product)


def _position_book_ok(positions_data):
    """Kite wraps a position book it read as {"status": "success", ...}."""
    return isinstance(positions_data, dict) and positions_data.get("status") == "success"


def _get_cached_positions(auth):
    """Get positions from cache if fresh, otherwise fetch from broker API."""
    return _POSITION_BOOK.get(
        auth,
        lambda: read_position_book("zerodha", lambda: get_positions(auth), _position_book_ok),
    )


def _invalidate_position_cache(auth):
    """Invalidate the position cache so the next queued order fetches fresh data.

    Also stops a fetch that started before this order from caching the book
    it read.
    """
    _POSITION_BOOK.invalidate(auth)


def get_open_position(tradingsymbol, exchange, product, auth):
    # Convert Trading Symbol from OpenAlgo Format to Broker Format Before Search in OpenPosition
    tradingsymbol = get_br_symbol(tradingsymbol, exchange)

    positions_data = _get_cached_positions(auth)
    net_qty = "0"

    if positions_data and positions_data.get("status") and positions_data.get("data"):
        for position in positions_data["data"]["net"]:
            if (
                position.get("tradingsymbol") == tradingsymbol
                and position.get("exchange") == exchange
                and position.get("product") == product
            ):
                # Raw Kite response, so MCX quantity is a contract count.
                # place_smartorder_api compares this against a position size
                # given in OpenAlgo units and hands the difference to
                # place_order_api, which converts back -- so it has to be in
                # units here or the order is divided by the lot size twice.
                #
                # An unresolved size must NOT fall back to a factor of 1 here.
                # That is safe when reading an orderbook for display, but this
                # value decides whether to trade: 30 held contracts read as 30
                # units against a 30 unit target matches exactly, and the smart
                # order reports "position already matched" while 450 units sit
                # open and unhedged.
                if _resolve_size(tradingsymbol, exchange) is None:
                    raise McxQuantityError(
                        f"Cannot read the open position in {tradingsymbol}: MCX has "
                        f"revised its contract size and the master contract has no row "
                        f"for this expiry. Re-download the master contract, then retry."
                    )
                net_qty = from_kite_quantity(
                    position.get("quantity", "0"), tradingsymbol, exchange
                )
                logger.debug(f"Net Quantity {net_qty}")
                break  # Assuming you need the first match

    return net_qty


class _RejectedResponse:
    """Stands in for an httpx response the request never earned.

    place_order_api's callers read ``.status`` and the message out of the
    response data, so a rejection shaped this way reaches the user as a 400
    naming the real problem. Letting the exception escape instead lands in the
    service layer's blanket handler, which reports "internal error" with a 500
    and publishes an order-failed event -- true, but useless to whoever has to
    fix the quantity.
    """

    def __init__(self, status=400):
        self.status = status
        self.status_code = status


class _RecoveredOrderResponse:
    """Response-shaped success for an order found after its POST reply was lost."""

    status = 200
    status_code = 200


def _recover_order_by_tag(auth, tag, timeout_seconds=2.0):
    """Look for a just-accepted order in Kite's order book, without resending it."""
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            order_book = get_order_book(auth)
            if order_book.get("status") == "success":
                for order in order_book.get("data", []):
                    if order.get("tag") == tag and order.get("order_id"):
                        order_id = order["order_id"]
                        logger.warning(
                            "Recovered Kite order %s from the order book after its POST response was lost",
                            order_id,
                        )
                        return order_id
        except Exception:
            # The original POST outcome remains ambiguous; keep checking briefly,
            # then let the service return its explicit may-have-been-placed result.
            logger.warning("Could not read Kite's order book while recovering tag %s", tag)

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(0.25, remaining))


def place_order_api(data, auth):
    AUTH_TOKEN = auth

    BROKER_API_KEY = os.getenv("BROKER_API_KEY")
    data["apikey"] = BROKER_API_KEY
    # token = get_token(data['symbol'], data['exchange'])
    try:
        tag = f"openalgo{secrets.token_hex(6)}"
        newdata = transform_data(data, tag=tag)
    except McxQuantityError as exc:
        logger.info(f"Rejected order before sending to Kite: {exc}")
        return _RejectedResponse(), {"status": "error", "message": str(exc)}, None

    # Prepare the payload
    payload = {
        "tradingsymbol": newdata["tradingsymbol"],
        "exchange": newdata["exchange"],
        "transaction_type": newdata["transaction_type"],
        "order_type": newdata["order_type"],
        "quantity": newdata["quantity"],
        "product": newdata["product"],
        "price": newdata["price"],
        "trigger_price": newdata["trigger_price"],
        "disclosed_quantity": newdata["disclosed_quantity"],
        "validity": newdata["validity"],
        "market_protection": newdata["market_protection"],
        "tag": newdata["tag"],
    }

    logger.debug(f"Payload for place_order_api: {payload}")

    # URL-encode the payload
    payload_encoded = urllib.parse.urlencode(payload)
    logger.debug(f"Encoded payload to Zerodha: {payload_encoded}")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {
        "X-Kite-Version": "3",
        "Authorization": f"token {AUTH_TOKEN}",
        "Content-Type": "application/x-www-form-urlencoded",
    }

    # Make the request using the shared client
    try:
        response = client.post(
            "https://api.kite.trade/orders/regular", headers=headers, content=payload_encoded
        )
    except httpx.TransportError as exc:
        if request_may_have_been_sent(exc):
            recovered_order_id = _recover_order_by_tag(AUTH_TOKEN, tag)
            if recovered_order_id:
                response_data = {
                    "status": "success",
                    "data": {"order_id": recovered_order_id},
                }
                return _RecoveredOrderResponse(), response_data, recovered_order_id
        raise

    # Log raw response
    logger.debug(f"Zerodha raw response: status={response.status_code}, body={response.text}")

    # Parse the response
    response_data = response.json()
    logger.debug(f"Response from place_order_api: {response_data}")

    # Handle the response
    if response_data["status"] == "success":
        orderid = response_data["data"]["order_id"]
    else:
        orderid = None

    # Add status attribute to maintain backward compatibility with the caller
    response.status = response.status_code

    # Return the response object, response data, and order ID
    return response, response_data, orderid


@refuse_smart_order_on_read_failure
def place_smartorder_api(data, auth):
    AUTH_TOKEN = auth

    # Initialize default return values
    res = None
    response_data = {"status": "error", "message": "No action required or invalid parameters"}
    orderid = None

    try:
        # Extract necessary info from data
        symbol = data.get("symbol")
        exchange = data.get("exchange")
        product = data.get("product")

        if not all([symbol, exchange, product]):
            logger.debug("Missing required parameters in place_smartorder_api")
            return res, response_data, orderid

        # Per-symbol lock: only one smart order per symbol executes at a time.
        # Queued orders wait, then get fresh position data after cache invalidation.
        with _get_symbol_lock(symbol, exchange, product) as symbol_lock:
            if not symbol_lock:
                return SymbolLocks.busy(symbol)
            position_size = int(data.get("position_size", "0"))

            # Get current open position for the symbol
            current_position = int(
                get_open_position(symbol, exchange, map_product_type(product), AUTH_TOKEN)
            )

            logger.debug(f"position_size: {position_size}")
            logger.debug(f"Open Position: {current_position}")

            # Determine action based on position_size and current_position
            action = None
            quantity = 0

            if position_size == 0 and current_position == 0:
                # No position exists, no target position — use action and qty from request
                action = data.get("action", "BUY").upper()
                quantity = int(data.get("quantity", "0"))
            elif position_size == 0 and current_position > 0:
                action = "SELL"
                quantity = abs(current_position)
            elif position_size == 0 and current_position < 0:
                action = "BUY"
                quantity = abs(current_position)
            elif current_position == 0:
                action = "BUY" if position_size > 0 else "SELL"
                quantity = abs(position_size)
            else:
                if position_size > current_position:
                    action = "BUY"
                    quantity = position_size - current_position
                elif position_size < current_position:
                    action = "SELL"
                    quantity = current_position - position_size

            if action and quantity > 0:
                # Prepare data for placing the order
                order_data = data.copy()
                order_data["action"] = action
                order_data["quantity"] = str(quantity)

                # Place the order
                res, response, orderid = place_order_api(order_data, AUTH_TOKEN)

                # Invalidate cache so next queued order gets fresh position data
                _invalidate_position_cache(AUTH_TOKEN)

                return res, response, orderid
            else:
                logger.debug("No action required or invalid quantity")
                response_data = {"status": "success", "message": "No action needed. Position already matched."}
                return res, response_data, orderid

    except McxQuantityError as exc:
        # Ahead of the generic handler, which leaves res as None for the
        # service to read .status from.
        logger.info(f"Rejected smart order before sending to Kite: {exc}")
        return _RejectedResponse(), {"status": "error", "message": str(exc)}, None
    except PositionReadError:
        raise
    except Exception as e:
        error_msg = f"Error in place_smartorder_api: {e}"
        logger.exception(error_msg)
        response_data = {"status": "error", "message": error_msg}
        return res, response_data, orderid

    # Final fallback return (should not be reached due to the returns above)
    return res, response_data, orderid


def close_all_positions(current_api_key, auth):
    AUTH_TOKEN = auth
    # Fetch the current open positions
    positions_response = get_positions(AUTH_TOKEN)

    # Check if the positions data is null or empty
    if positions_response["data"] is None or not positions_response["data"]:
        return {"message": "No Open Positions Found"}, 200

    failures: list[str] = []

    if positions_response["status"]:
        # Loop through each position to close
        for position in positions_response["data"]["net"]:
            # Skip if net quantity is zero
            if int(position["quantity"]) == 0:
                continue

            # Determine action based on net quantity
            action = "SELL" if int(position["quantity"]) > 0 else "BUY"
            # Same raw-response caveat as get_open_position: convert to OpenAlgo
            # units here, because place_order_api converts back to contracts.
            quantity = abs(
                int(
                    from_kite_quantity(
                        position["quantity"], position["tradingsymbol"], position["exchange"]
                    )
                )
            )

            # Get OA Symbol before sending to Place Order
            symbol = get_oa_symbol(position["tradingsymbol"], position["exchange"])
            # Prepare the order payload
            place_order_payload = {
                "apikey": current_api_key,
                "strategy": "Squareoff",
                "symbol": symbol,
                "action": action,
                "exchange": position["exchange"],
                "pricetype": "MARKET",
                "product": reverse_map_product_type(position["exchange"], position["product"]),
                "quantity": str(quantity),
            }

            logger.debug(f"Close position payload: {place_order_payload}")

            # Place the order to close the position
            res, api_response, order_id = place_order_api(place_order_payload, AUTH_TOKEN)

            logger.debug(f"Close position response: {api_response}")

            # A refused exit leaves the position open. Reporting "squared off"
            # anyway is the worst possible answer: the caller stops watching a
            # position the broker still holds. Collect the failures and say so.
            if getattr(res, "status", None) != 200 or not order_id:
                reason = (
                    api_response.get("message", "order was refused")
                    if isinstance(api_response, dict)
                    else "order was refused"
                )
                failures.append(f"{symbol} ({position['exchange']}): {reason}")
                logger.error(f"Square-off failed for {symbol}: {reason}")

    if failures:
        return {
            "status": "error",
            "message": (
                f"{len(failures)} position(s) could not be squared off and are still "
                f"open: {'; '.join(failures)}"
            ),
        }, 500

    return {"status": "success", "message": "All Open Positions SquaredOff"}, 200


def cancel_order(orderid, auth):
    """
    Cancel an existing order using the shared httpx client with connection pooling.

    Args:
        orderid (str): The ID of the order to cancel
        auth (str): Authentication token

    Returns:
        tuple: (response data, status code)
    """
    AUTH_TOKEN = auth

    try:
        # Get the shared httpx client with connection pooling
        client = get_httpx_client()

        # Set up the request headers
        headers = {"X-Kite-Version": "3", "Authorization": f"token {AUTH_TOKEN}"}

        # Make the DELETE request using the shared client
        response = client.delete(
            f"https://api.kite.trade/orders/regular/{orderid}", headers=headers
        )

        response.raise_for_status()
        data = response.json()
        logger.debug(f"Cancel order response: {data}")

        # Check if the request was successful
        if data.get("status"):
            return {"status": "success", "orderid": data["data"]["order_id"]}, 200
        else:
            return {
                "status": "error",
                "message": data.get("message", "Failed to cancel order"),
            }, response.status_code

    except Exception as e:
        error_msg = str(e)
        logger.exception(f"Error canceling order {orderid}: {error_msg}")
        return {"status": "error", "message": f"Failed to cancel order: {error_msg}"}, 500


def modify_order(data, auth):
    AUTH_TOKEN = auth

    try:
        newdata = transform_modify_order_data(data)
    except McxQuantityError as exc:
        logger.info(f"Rejected modify before sending to Kite: {exc}")
        return {"status": "error", "message": str(exc)}, 400

    # Prepare the payload with proper handling of numeric fields
    payload = {
        "order_type": newdata["order_type"],
        "quantity": str(newdata["quantity"]),
        "price": str(newdata["price"]) if newdata["price"] else "0",
        "disclosed_quantity": str(newdata["disclosed_quantity"])
        if newdata["disclosed_quantity"]
        else "0",
        "validity": newdata["validity"],
    }

    # Only include trigger_price if it has a value
    if newdata.get("trigger_price"):
        payload["trigger_price"] = str(newdata["trigger_price"])

    if "market_protection" in newdata:
        payload["market_protection"] = newdata["market_protection"]

    logger.debug(f"Modify order payload: {payload}")

    # URL-encode the payload
    payload_encoded = urllib.parse.urlencode(payload)

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {
        "X-Kite-Version": "3",
        "Authorization": f"token {AUTH_TOKEN}",
        "Content-Type": "application/x-www-form-urlencoded",
    }

    # Make the request using the shared client
    response = client.put(
        f"https://api.kite.trade/orders/regular/{data['orderid']}",
        headers=headers,
        content=payload_encoded,
    )

    # Parse the response
    response_data = response.json()
    logger.debug(f"Modify order response: {response_data}")

    # Add status attribute to maintain backward compatibility
    response.status = response.status_code

    if response_data.get("status") == "success" or response_data.get("message") == "SUCCESS":
        return {"status": "success", "orderid": response_data["data"]["order_id"]}, 200
    else:
        return {
            "status": "error",
            "message": response_data.get("message", "Failed to modify order"),
        }, response.status_code


def cancel_all_orders_api(data, auth):
    AUTH_TOKEN = auth
    # Get the order book
    order_book_response = get_order_book(AUTH_TOKEN)
    if order_book_response["status"] != "success":
        return [], []  # Return empty lists indicating failure to retrieve the order book

    # Filter orders that are in 'open' or 'trigger_pending' state
    orders_to_cancel = [
        order
        for order in order_book_response.get("data", [])
        if order["status"] in ["OPEN", "TRIGGER PENDING"]
    ]
    logger.debug(f"{orders_to_cancel}")
    canceled_orders = []
    failed_cancellations = []

    # Cancel the filtered orders
    for order in orders_to_cancel:
        orderid = order["order_id"]
        cancel_response, status_code = cancel_order(orderid, AUTH_TOKEN)
        if status_code == 200:
            canceled_orders.append(orderid)
        else:
            failed_cancellations.append(orderid)

    return canceled_orders, failed_cancellations
