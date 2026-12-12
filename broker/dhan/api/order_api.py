import json
import os

import httpx
import threading
import time

from broker.dhan.api.baseurl import get_url
from broker.dhan.mapping.transform_data import (
    map_exchange,
    map_exchange_type,
    map_product_type,
    reverse_map_product_type,
    transform_data,
    transform_modify_order_data,
)
from database.auth_db import get_auth_token, get_user_id, verify_api_key
from database.token_db import get_br_symbol, get_oa_symbol, get_symbol, get_token
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger
from utils.position_read import read_position_book, refuse_smart_order_on_read_failure
from utils.smart_order_guard import PositionBookCache, SymbolLocks

logger = get_logger(__name__)


def get_api_response(endpoint, auth, method="GET", payload=""):
    AUTH_TOKEN = auth
    api_key = os.getenv("BROKER_API_KEY")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {
        "access-token": AUTH_TOKEN,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    url = get_url(endpoint)

    logger.debug(f"{method} {endpoint} request payload: {payload if payload else '<none>'}")

    try:
        if method == "GET":
            response = client.get(url, headers=headers)
        elif method == "POST":
            response = client.post(url, headers=headers, content=payload)
        else:
            response = client.request(method, url, headers=headers, content=payload)

        # Add status attribute for compatibility with existing codebase
        response.status = response.status_code

        # Parse the response JSON
        response_data = json.loads(response.text)

        # Covers the orderbook, tradebook, positions and holdings readers,
        # which all funnel through here and previously logged nothing at all
        # on the success path.
        logger.debug(f"{method} {endpoint} response ({response.status_code}): {response_data}")

        # Check for API errors in the response
        if isinstance(response_data, dict):
            # Some Dhan API errors come in this format
            if response_data.get("status") == "failed" or response_data.get("status") == "error":
                error_data = response_data.get("data", {})
                if error_data:
                    error_code = list(error_data.keys())[0] if error_data else "unknown"
                    error_message = error_data.get(error_code, "Unknown error")
                    logger.error(f"API Error: {error_code} - {error_message}")
                    # Return the error response for further handling
                    return response_data

            # Other Dhan API errors might come in this format
            if response_data.get("errorType"):
                logger.error(
                    f"API Error: {response_data.get('errorCode')} - {response_data.get('errorMessage')}"
                )
                # Return the error response for further handling
                return response_data

        return response_data

    except Exception as e:
        # Handle connection or parsing errors
        logger.exception(f"Error in API request to {url}: {e}")
        return {"errorType": "ConnectionError", "errorMessage": str(e)}


def get_order_book(auth):
    return get_api_response("/v2/orders", auth)


def get_trade_book(auth):
    return get_api_response("/v2/trades", auth)


def get_positions(auth):
    return get_api_response("/v2/positions", auth)


def get_holdings(auth):
    return get_api_response("/v2/holdings", auth)


# --- Per-Symbol Smart Order Lock ---
# Ensures only one smart order per symbol executes at a time.
# Others queue and execute sequentially, each getting a fresh position book.
# The registry only holds the symbols in use right now, and under the gthread
# worker a smart order gives up after SMART_ORDER_LOCK_WAIT_SECONDS rather
# than hold a request thread behind a slow broker. Under eventlet and the dev
# server it waits as long as it takes, as before.
_symbol_locks = SymbolLocks(name="dhan smart orders")

# --- Position Book Cache ---
# Caches get_positions() for 1 second. Invalidated after each smart order placement.
# A fetch still in flight when an order invalidates the book is returned to
# its own caller but never cached, so the next order cannot size itself
# against the position from before that fill.
_position_cache = PositionBookCache()


def _get_symbol_lock(symbol, exchange, product):
    """Hold the per-symbol smart-order lock for the body of a ``with`` block.

    Yields True while held, or False when the bounded wait under the gthread
    worker ran out; the caller then returns ``SymbolLocks.busy(symbol)`` and
    places nothing.
    """
    return _symbol_locks.hold(symbol, exchange, product)


def _position_book_ok(positions_data):
    """Dhan returns the position book as a bare list, [] when it is empty.

    Every failure is a dict: errorType from Dhan or from get_api_response's own
    exception handler, or status "failed"/"error".
    """
    return isinstance(positions_data, list)


def _get_cached_positions(auth):
    """Get positions from cache if fresh, otherwise fetch from broker API."""
    return _position_cache.get(
        auth,
        lambda: read_position_book("dhan", lambda: get_positions(auth), _position_book_ok),
    )


def _invalidate_position_cache(auth):
    """Invalidate the position cache so the next queued order fetches fresh data."""
    _position_cache.invalidate(auth)



def get_open_position(tradingsymbol, exchange, product, auth):
    # Convert Trading Symbol from OpenAlgo Format to Broker Format Before Search in OpenPosition
    # securityId is the authoritative match: tradingSymbol is identical across
    # NSE series, so matching on it alone could read a warrant's position for
    # an equity order (#1930). Keep the symbol as a fallback for when the
    # master contract has no token for the symbol.
    security_id = get_token(tradingsymbol, exchange)
    tradingsymbol = get_br_symbol(tradingsymbol, exchange)
    positions_data = _get_cached_positions(auth)
    net_qty = "0"

    # Check if positions_data is an error response
    if isinstance(positions_data, dict) and (
        positions_data.get("errorType")
        or positions_data.get("status") == "failed"
        or positions_data.get("status") == "error"
    ):
        logger.error(
            f"Error getting positions for {tradingsymbol}: {positions_data.get('errorMessage', 'API Error')}"
        )
        return net_qty

    # Only process if positions_data is valid and not an error
    if positions_data and isinstance(positions_data, list):
        for position in positions_data:
            if (
                position.get("exchangeSegment") != map_exchange_type(exchange)
                or position.get("productType") != product
            ):
                continue
            if security_id is not None:
                matched = str(position.get("securityId", "")) == str(security_id)
            else:
                matched = position.get("tradingSymbol") == tradingsymbol
            if matched:
                net_qty = position.get("netQty", "0")
                break  # Assuming you need the first match

    return net_qty


_CANCELLABLE_ORDER_STATUSES = frozenset({"PENDING", "TRANSIT", "PART_TRADED", "TRIGGER_PENDING"})


def _resolve_dhan_client_id(data):
    """Extract Dhan client_id and api_key from BROKER_API_KEY or DB fallback."""
    broker_api_key = os.getenv("BROKER_API_KEY") or ""
    client_id = None
    if ":::" in broker_api_key:
        raw_client_id, raw_api_key = broker_api_key.split(":::", 1)
        client_id = raw_client_id.strip() or None
        broker_api_key = raw_api_key.strip()
    if not client_id:
        api_key = data.get("apikey") if isinstance(data, dict) else None
        if api_key:
            user_id = verify_api_key(api_key)
            client_id = get_user_id(user_id)
    return client_id, broker_api_key


def _is_dhan_error_payload(payload):
    """Return True when a parsed Dhan JSON payload signals an API error."""
    if not isinstance(payload, dict):
        return False
    return bool(
        payload.get("errorType")
        or payload.get("errorCode")
        or payload.get("internalErrorCode")
        or str(payload.get("status", "")).lower() in ("failed", "error")
    )


def _extract_dhan_error_message(payload, default):
    """Extract a readable error message from Dhan's v2 error payloads."""
    if not isinstance(payload, dict):
        return default
    for key in ("errorMessage", "internalErrorMessage", "message"):
        value = payload.get(key)
        if value:
            return str(value)
    error_data = payload.get("data")
    if isinstance(error_data, dict) and error_data:
        first_value = next(iter(error_data.values()))
        if first_value:
            return str(first_value)
    return default


def place_order_api(data, auth):
    AUTH_TOKEN = auth
    client_id, BROKER_API_KEY = _resolve_dhan_client_id(data)

    # Add client_id to the data
    if client_id:
        data["dhan_client_id"] = client_id

    data["apikey"] = BROKER_API_KEY
    token = get_token(data["symbol"], data["exchange"])
    newdata = transform_data(data, token)
    headers = {
        "access-token": AUTH_TOKEN,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    # Add client-id header if available
    if client_id:
        headers["client-id"] = client_id
    payload = json.dumps(newdata)

    logger.debug(f"Placing order with client_id: {client_id}")
    # Never log the raw headers - they carry the broker access-token, and
    # LOG_LEVEL=DEBUG would write it to log/*.log in plain text.
    logger.debug(
        "Placing order with headers: "
        f"{ {k: ('[REDACTED]' if k == 'access-token' else v) for k, v in headers.items()} }"
    )
    logger.debug(f"Placing order with payload: {payload}")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    url = get_url("/v2/orders")
    res = client.post(url, headers=headers, content=payload)
    # Add status attribute for compatibility with existing codebase
    res.status = res.status_code

    try:
        response_data = json.loads(res.text)
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse JSON response: {e}")
        return res, {"error": "Invalid JSON response"}, None

    logger.debug(f"Place order response: {response_data}")

    # Check if the API call was successful before accessing orderId
    orderid = None
    if res.status_code == 200 or res.status_code == 201:
        if response_data and "orderId" in response_data:
            orderid = response_data["orderId"]
        else:
            logger.error(f"orderId not found in response: {response_data}")
    else:
        logger.error(f"API call failed with status {res.status_code}: {response_data}")

    return res, response_data, orderid


@refuse_smart_order_on_read_failure
def place_smartorder_api(data, auth):
    AUTH_TOKEN = auth
    BROKER_API_KEY = os.getenv("BROKER_API_KEY")
    # If no API call is made in this function then res will return None
    res = None

    # Extract necessary info from data
    symbol = data.get("symbol")
    exchange = data.get("exchange")
    product = data.get("product")
    # Per-symbol lock: serialize smart orders per symbol
    symbol_lock = _get_symbol_lock(symbol, exchange, product)

    with symbol_lock as acquired:
        if not acquired:
            return SymbolLocks.busy(symbol)
        position_size = int(data.get("position_size", "0"))

        # Get current open position for the symbol
        current_position = int(
            get_open_position(symbol, exchange, map_product_type(product), AUTH_TOKEN)
        )

        logger.debug(f"position_size : {position_size}")
        logger.debug(f"Open Position : {current_position}")

        # Determine action based on position_size and current_position
        action = None
        quantity = 0

        # If both position_size and current_position are 0, do nothing
        if position_size == 0 and current_position == 0 and int(data["quantity"]) != 0:
            action = data["action"]
            quantity = data["quantity"]
            res, response, orderid = place_order_api(data, AUTH_TOKEN)
            _invalidate_position_cache(AUTH_TOKEN)

            return res, response, orderid

        elif position_size == current_position:
            if int(data["quantity"]) == 0:
                response = {
                    "status": "success",
                    "message": "No OpenPosition Found. Not placing Exit order.",
                }
            else:
                response = {
                    "status": "success",
                    "message": "No action needed. Position size matches current position",
                }
            orderid = None
            return res, response, orderid  # res remains None as no API call was mad

        if position_size == 0 and current_position > 0:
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

        if action:
            # Prepare data for placing the order
            order_data = data.copy()
            order_data["action"] = action
            order_data["quantity"] = str(quantity)

            # Place the order
            res, response, orderid = place_order_api(order_data, AUTH_TOKEN)
            _invalidate_position_cache(AUTH_TOKEN)

            return res, response, orderid


def close_all_positions(current_api_key, auth):
    AUTH_TOKEN = auth
    # Fetch the current open positions
    positions_response = get_positions(AUTH_TOKEN)
    logger.debug(f"Positions response for closing all: {positions_response}")

    # Check if the positions data is null or empty
    if positions_response is None or not positions_response:
        return {"message": "No Open Positions Found"}, 200

    if positions_response:
        # Loop through each position to close
        for position in positions_response:
            # Skip if net quantity is zero
            if int(position["netQty"]) == 0:
                continue

            # Determine action based on net quantity
            action = "SELL" if int(position["netQty"]) > 0 else "BUY"
            quantity = abs(int(position["netQty"]))

            # print(f"Trading Symbol : {position['tradingsymbol']}")
            # print(f"Exchange : {position['exchange']}")

            # get openalgo symbol to send to placeorder function
            symbol = get_symbol(position["securityId"], map_exchange(position["exchangeSegment"]))
            logger.debug(f"The Symbol is {symbol}")

            # Prepare the order payload
            place_order_payload = {
                "apikey": current_api_key,
                "strategy": "Squareoff",
                "symbol": symbol,
                "action": action,
                "exchange": map_exchange(position["exchangeSegment"]),
                "pricetype": "MARKET",
                "product": reverse_map_product_type(position["productType"]),
                "quantity": str(quantity),
            }

            logger.debug(f"Close position payload: {place_order_payload}")

            # Place the order to close the position
            _, api_response, _ = place_order_api(place_order_payload, AUTH_TOKEN)

            logger.debug(f"Close position response: {api_response}")

            # Note: Ensure place_order_api handles any errors and logs accordingly

    return {"status": "success", "message": "All Open Positions SquaredOff"}, 200


def cancel_order(orderid, auth):
    # Assuming you have a function to get the authentication token
    AUTH_TOKEN = auth

    # Set up the request headers
    headers = {
        "access-token": AUTH_TOKEN,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    # Construct the URL for deleting the order
    url = get_url(f"/v2/orders/{orderid}")

    # Make the DELETE request using httpx
    res = client.delete(url, headers=headers)

    # Add status attribute for compatibility with existing codebase
    res.status = res.status_code

    # Parse the response
    try:
        data = json.loads(res.text) if res.text else {}
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse cancel order JSON response: {e}")
        status = res.status_code if res.status_code >= 400 else 502
        return {"status": "error", "message": "Invalid JSON response from broker"}, status

    logger.debug(f"Cancel order response ({res.status_code}): {data}")

    # Check if the request was successful (Dhan returns 200 or 202 on cancel)
    if (
        200 <= res.status_code < 300
        and isinstance(data, dict)
        and data
        and not _is_dhan_error_payload(data)
        and str(data.get("orderStatus", "")).upper() != "REJECTED"
    ):
        return {"status": "success", "orderid": data.get("orderId") or orderid}, 200

    error_status = res.status_code if res.status_code >= 400 else 400
    return {
        "status": "error",
        "message": _extract_dhan_error_message(data, "Failed to cancel order"),
    }, error_status


def modify_order(data, auth):
    # Assuming you have a function to get the authentication token
    AUTH_TOKEN = auth
    client_id, broker_api_key = _resolve_dhan_client_id(data)
    modify_data = data.copy()
    if client_id:
        modify_data["dhan_client_id"] = client_id
    modify_data["apikey"] = broker_api_key

    orderid = modify_data["orderid"]
    transformed_order_data = transform_modify_order_data(modify_data)

    # Set up the request headers
    headers = {
        "access-token": AUTH_TOKEN,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if client_id:
        headers["client-id"] = client_id
    payload = json.dumps(transformed_order_data)

    logger.debug(
        "Modifying order with headers: "
        f"{ {k: ('[REDACTED]' if k == 'access-token' else v) for k, v in headers.items()} }"
    )
    logger.debug(f"Modify order payload: {payload}")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    # Construct the URL for modifying the order
    url = get_url(f"/v2/orders/{orderid}")

    # Make the PUT request using httpx
    res = client.put(url, headers=headers, content=payload)

    # Add status attribute for compatibility with existing codebase
    res.status = res.status_code

    # Parse the response
    try:
        response_data = json.loads(res.text) if res.text else {}
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse modify order JSON response: {e}")
        status = res.status_code if res.status_code >= 400 else 502
        return {"status": "error", "message": "Invalid JSON response from broker"}, status

    logger.debug(f"Modify order response ({res.status_code}): {response_data}")

    if (
        200 <= res.status_code < 300
        and isinstance(response_data, dict)
        and not _is_dhan_error_payload(response_data)
        and response_data.get("orderId")
    ):
        return {"status": "success", "orderid": response_data["orderId"]}, 200

    error_status = res.status_code if res.status_code >= 400 else 400
    return {
        "status": "error",
        "message": _extract_dhan_error_message(response_data, "Failed to modify order"),
    }, error_status


def cancel_all_orders_api(data, auth):
    # Get the order book
    AUTH_TOKEN = auth
    order_book_response = get_order_book(AUTH_TOKEN)
    logger.debug(f"Order book for cancel all: {order_book_response}")
    if not isinstance(order_book_response, list):
        message = _extract_dhan_error_message(
            order_book_response, "Failed to retrieve Dhan order book"
        )
        raise RuntimeError(f"Failed to retrieve Dhan order book: {message}")

    # Filter orders that are in open / transit / trigger-pending / part-traded states
    orders_to_cancel = [
        order
        for order in order_book_response
        if isinstance(order, dict) and order.get("orderStatus") in _CANCELLABLE_ORDER_STATUSES
    ]
    logger.debug(f"Orders to cancel: {orders_to_cancel}")
    canceled_orders = []
    failed_cancellations = []

    # Cancel the filtered orders
    for order in orders_to_cancel:
        orderid = order.get("orderId")
        if not orderid:
            continue
        cancel_response, status_code = cancel_order(orderid, AUTH_TOKEN)
        if status_code == 200:
            canceled_orders.append(orderid)
        else:
            failed_cancellations.append(orderid)

    return canceled_orders, failed_cancellations
