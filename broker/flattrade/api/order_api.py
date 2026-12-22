import json
import os
import threading
import time

import httpx

from broker.flattrade.api.rate_limit import (
    DATA_LIMITER,
    ORDER_LIMITER,
    clamp_from_response,
    rate_limit_retry_delay,
    wait_before_retry,
)
from broker.flattrade.mapping.order_data import normalize_order_status
from broker.flattrade.mapping.transform_data import (
    PositionPrice,
    SLMOrderRefused,
    map_product_type,
    reverse_map_product_type,
    transform_data,
    transform_modify_order_data,
)
from database.auth_db import get_auth_token
from database.token_db import get_br_symbol, get_symbol, get_token
from utils.broker_backpressure import BrokerBusyError, BusyResponse, busy_response
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger
from utils.order_priority_limiter import order_read
from utils.position_read import read_position_book, refuse_smart_order_on_read_failure
from utils.smart_order_guard import PositionBookCache, SymbolLocks

logger = get_logger(__name__)


def get_api_response(endpoint, auth, method="GET", payload="", retry_count=0):
    # OrderBook/TradeBook/PositionBook/Holdings are non-order endpoints, but
    # they are polled continuously by the UI and by the order-update poller, so
    # they have to be counted against the same window data.py uses. Leaving them
    # unpaced is what let ordinary dashboard polling trip the account's ceiling
    # (issue #1806).
    DATA_LIMITER.acquire()

    AUTH_TOKEN = auth

    full_api_key = os.getenv("BROKER_API_KEY")
    api_key = full_api_key.split(":::")[0]

    data = f'{{"uid": "{api_key}", "actid": "{api_key}"}}'

    if endpoint == "/PiConnectAPI/Holdings":
        data = f'{{"uid": "{api_key}", "actid": "{api_key}", "prd": "C"}}'

    payload = "jData=" + data + "&jKey=" + AUTH_TOKEN

    # Get the shared httpx client
    client = get_httpx_client()

    if endpoint == "/PiConnectAPI/Holdings":
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
    else:
        headers = {"Content-Type": "application/json"}

    url = f"https://piconnect.flattrade.in{endpoint}"
    response = client.request(method, url, content=payload, headers=headers)
    try:
        parsed = json.loads(response.text)
    except ValueError:
        # After the daily rollover Flattrade answers a dead session with a body
        # that is not JSON (issue #2386). Hand back the broker's own failure
        # shape so the mapping layer logs one line instead of a traceback.
        logger.debug(
            f"Flattrade {endpoint} answered HTTP {response.status_code} with a body "
            f"that is not JSON: {response.text[:200]!r}"
        )
        return {
            "stat": "Not_Ok",
            "emsg": "Flattrade did not return data. If this continues, log in to the broker again.",
        }

    # Pacing alone is not enough: an account provisioned below the configured
    # cap only reveals its real ceiling in the rejection text, so learn from it
    # and retry. Without this the limiter keeps re-offering the rejected rate
    # and every later poll fails the same way (issue #1806).
    delay = rate_limit_retry_delay(parsed, DATA_LIMITER, retry_count, endpoint)
    if delay is not None:
        wait_before_retry(delay)
        return get_api_response(endpoint, auth, method, payload, retry_count + 1)

    return parsed


def get_order_book(auth):
    response = get_api_response("/PiConnectAPI/OrderBook", auth, method="POST")
    logger.debug(f"Flattrade OrderBook Response: {response}")
    return response


def get_trade_book(auth):
    response = get_api_response("/PiConnectAPI/TradeBook", auth, method="POST")
    logger.debug(f"Flattrade TradeBook Response: {response}")
    return response


def get_positions(auth):
    response = get_api_response("/PiConnectAPI/PositionBook", auth, method="POST")
    logger.debug(f"Flattrade PositionBook Response: {response}")
    return response


def get_holdings(auth):
    response = get_api_response("/PiConnectAPI/Holdings", auth, method="POST")
    logger.debug(f"Flattrade Holdings Response: {response}")
    return response


# --- Per-Symbol Smart Order Lock ---
# Ensures only one smart order per symbol executes at a time.
# Others queue and execute sequentially, each getting a fresh position book.
# The registry only holds the symbols in use right now, and under the gthread
# worker a smart order gives up after SMART_ORDER_LOCK_WAIT_SECONDS rather
# than hold a request thread behind a slow broker. Under eventlet and the dev
# server it waits as long as it takes, as before.
_symbol_locks = SymbolLocks(name="flattrade smart orders")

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
    """The PositionBook is a list whenever it holds a row.

    An empty book comes back as {"stat": "Not_Ok", "emsg": "no data"}, which
    read_position_book recognises as empty. Any other Not_Ok is a failed read.
    """
    return isinstance(positions_data, list)


def _get_cached_positions(auth):
    """Get positions from cache if fresh, otherwise fetch from broker API."""
    return _position_cache.get(
        auth,
        lambda: read_position_book("flattrade", lambda: get_positions(auth), _position_book_ok),
    )


def _invalidate_position_cache(auth):
    """Invalidate the position cache so the next queued order fetches fresh data."""
    _position_cache.invalidate(auth)


def get_open_position(tradingsymbol, exchange, producttype, auth):
    # Convert Trading Symbol from OpenAlgo Format to Broker Format Before Search in OpenPosition
    tradingsymbol = get_br_symbol(tradingsymbol, exchange)
    positions_data = _get_cached_positions(auth)

    logger.debug(f"{positions_data}")

    net_qty = "0"

    if positions_data is None or (
        isinstance(positions_data, dict) and (positions_data["stat"] == "Not_Ok")
    ):
        # Handle the case where there is no data
        logger.debug("No data available.")
        net_qty = "0"

    if positions_data and isinstance(positions_data, list):
        for position in positions_data:
            if (
                position.get("tsym") == tradingsymbol
                and position.get("exch") == exchange
                and position.get("prd") == producttype
            ):
                net_qty = position.get("netqty", "0")
                break  # Assuming you need the first match

    return net_qty


ORDER_NOT_PRICED_MESSAGE = (
    "No order was sent. OpenAlgo reads the live price to protect a market order, "
    "and Flattrade's request limit is used up for the moment. Try again in a few "
    "seconds."
)


class _RejectedResponse:
    """Stands in for a broker response to an order refused before sending.

    The service layer reads ``.status`` and the message from the response
    data, so the trader sees a 400 naming the problem instead of the
    "internal error" an escaped exception would produce.
    """

    status = 400
    status_code = 400


def place_order_api(data, auth, position_price=None):
    AUTH_TOKEN = auth

    full_api_key = os.getenv("BROKER_API_KEY")
    BROKER_API_KEY = full_api_key.split(":::")[0]
    data["apikey"] = BROKER_API_KEY
    token = get_token(data["symbol"], data["exchange"])
    try:
        newdata = transform_data(data, token, AUTH_TOKEN, position_price)
    except SLMOrderRefused as refused:
        # Refused before anything reached the broker; the message names the fix.
        logger.warning(f"PlaceOrder refused: {refused}")
        return _RejectedResponse(), {"status": "error", "message": str(refused)}, None
    except BrokerBusyError as busy:
        # The price that protects the order could not be read in time. Without
        # it the order would go out as an unprotected market order.
        logger.warning(f"PlaceOrder not sent, no turn for its price: {busy}")
        return busy_response(ORDER_NOT_PRICED_MESSAGE)
    headers = {"Content-Type": "application/x-www-form-urlencoded"}

    payload = "jData=" + json.dumps(newdata) + "&jKey=" + AUTH_TOKEN

    logger.debug(f"{newdata}")
    # Get the shared httpx client
    client = get_httpx_client()

    # Order endpoints have their own, four-times-tighter ceiling
    # (10/sec, 40/min) — paced separately from the data window.
    # Under the gthread worker an order whose turn is too far away is refused,
    # not sent late; nothing reached the broker, so saying so is exact.
    try:
        ORDER_LIMITER.acquire()
    except BrokerBusyError as busy:
        return busy_response(str(busy))
    url = "https://piconnect.flattrade.in/PiConnectAPI/PlaceOrder"
    res = client.post(url, content=payload, headers=headers)
    response_data = res.json()
    # Clamp on a rate-limit rejection, but never auto-retry an order: this
    # cannot tell "rejected for rate" from "accepted, response lost", and a
    # duplicate order is far worse than a failed one. Surface it instead.
    clamp_from_response(response_data, ORDER_LIMITER)

    # Add status attribute for backward compatibility
    res.status = res.status_code

    if response_data["stat"] == "Ok":
        orderid = response_data["norenordno"]
    else:
        orderid = None
    return res, response_data, orderid


@refuse_smart_order_on_read_failure
def place_smartorder_api(data, auth):
    AUTH_TOKEN = auth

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

        # Get current open position for the symbol. A position read the rate
        # limiter refused fails the smart order: sizing it
        # against a book that was never fetched could repeat or reverse a fill.
        try:
            with order_read():
                current_position = int(
                    get_open_position(symbol, exchange, map_product_type(product), AUTH_TOKEN)
                )
        except BrokerBusyError as busy:
            return busy_response(str(busy))

        logger.debug(f"position_size : {position_size}")
        logger.debug(f"Open Position : {current_position}")

        # Determine action based on position_size and current_position
        action = None
        quantity = 0

        # If both position_size and current_position are 0, do nothing
        if position_size == 0 and current_position == 0 and int(data["quantity"]) != 0:
            action = data["action"]
            quantity = data["quantity"]
            # logger.debug(f"action : {action}")
            # logger.debug(f"Quantity : {quantity}")
            res, response, orderid = place_order_api(data, AUTH_TOKEN)
            _invalidate_position_cache(AUTH_TOKEN)
            # logger.debug(f"{res}")
            # logger.debug(f"{response}")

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
            return res, response, orderid  # res remains None as no API call was made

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
                # logger.debug(f"smart buy quantity : {quantity}")
            elif position_size < current_position:
                action = "SELL"
                quantity = current_position - position_size
                # logger.debug(f"smart sell quantity : {quantity}")

        if action:
            # Prepare data for placing the order
            order_data = data.copy()
            order_data["action"] = action
            order_data["quantity"] = str(quantity)

            # logger.debug(f"{order_data}")
            # Place the order
            res, response, orderid = place_order_api(order_data, auth)
            _invalidate_position_cache(AUTH_TOKEN)
            # logger.debug(f"{res}")
            logger.debug(f"{response}")
            logger.debug(f"{orderid}")

            return res, response, orderid


def close_all_positions(current_api_key, auth):
    # Fetch the current open positions
    AUTH_TOKEN = auth

    with order_read():
        positions_response = get_positions(AUTH_TOKEN)
    read_at = time.monotonic()

    # Check if the positions data is null or empty
    if positions_response is None or positions_response[0]["stat"] == "Not_Ok":
        return {"message": "No Open Positions Found"}, 200

    refusals = []
    attempted = 0
    if positions_response:
        # Loop through each position to close
        for position in positions_response:
            # Skip if net quantity is zero
            if int(position["netqty"]) == 0:
                continue

            # Determine action based on net quantity
            action = "SELL" if int(position["netqty"]) > 0 else "BUY"
            quantity = abs(int(position["netqty"]))

            # get openalgo symbol to send to placeorder function
            symbol = get_symbol(position["token"], position["exch"])
            logger.debug(f"The Symbol is {symbol}")

            # Prepare the order payload
            place_order_payload = {
                "apikey": current_api_key,
                "strategy": "Squareoff",
                "symbol": symbol,
                "action": action,
                "exchange": position["exch"],
                "pricetype": "MARKET",
                "product": reverse_map_product_type(position["prd"]),
                "quantity": str(quantity),
            }

            logger.debug(f"{place_order_payload}")

            # Place the order to close the position
            res, response, orderid = place_order_api(
                place_order_payload,
                auth,
                PositionPrice.of(position, read_at),
            )
            attempted += 1
            if isinstance(res, BusyResponse):
                refusals.append(response["message"])

            # logger.debug(f"{res}")
            # logger.debug(f"{response}")
            # logger.debug(f"{orderid}")

            # Note: Ensure place_order_api handles any errors and logs accordingly

    if refusals:
        # Reporting success here would leave those positions unwatched.
        reasons = []
        if ORDER_NOT_PRICED_MESSAGE in refusals:
            reasons.append(
                "Flattrade's request limit is used up for the moment and OpenAlgo could "
                "not read the price that protects a market order"
            )
        if any(message != ORDER_NOT_PRICED_MESSAGE for message in refusals):
            reasons.append(
                "Flattrade allows only a limited number of orders per minute and "
                "their turn was too far away"
            )
        return {
            "status": "error",
            "message": (
                f"{len(refusals)} of {attempted} open positions were not squared off, because "
                f"{', and '.join(reasons)}. Check your positions and square off "
                "the rest again."
            ),
        }, 429

    return {"status": "success", "message": "All Open Positions SquaredOff"}, 200


def cancel_order(orderid, auth):
    # Assuming you have a function to get the authentication token
    AUTH_TOKEN = auth
    full_api_key = os.getenv("BROKER_API_KEY")
    api_key = full_api_key.split(":::")[0]
    data = {"uid": api_key, "norenordno": orderid}

    payload = "jData=" + json.dumps(data) + "&jKey=" + AUTH_TOKEN
    # Set up the request headers
    headers = {"Content-Type": "application/x-www-form-urlencoded"}

    # Get the shared httpx client and send the request
    client = get_httpx_client()

    # Order endpoints have their own, four-times-tighter ceiling
    # (10/sec, 40/min) — paced separately from the data window.
    try:
        ORDER_LIMITER.acquire()
    except BrokerBusyError as busy:
        return {"status": "error", "message": str(busy)}, 429
    url = "https://piconnect.flattrade.in/PiConnectAPI/CancelOrder"
    res = client.post(url, content=payload, headers=headers)
    data = res.json()
    clamp_from_response(data, ORDER_LIMITER)  # clamp only, never retry an order
    logger.debug(f"{data}")

    # Check if the request was successful
    if data.get("stat") == "Ok":
        # Return a success response
        return {"status": "success", "orderid": orderid}, 200
    else:
        # Return an error response
        return {
            "status": "error",
            "message": data.get("message", "Failed to cancel order"),
        }, res.status_code


def modify_order(data, auth):
    # Assuming you have a function to get the authentication token
    AUTH_TOKEN = auth
    full_api_key = os.getenv("BROKER_API_KEY")
    api_key = full_api_key.split(":::")[0]

    token = get_token(data["symbol"], data["exchange"])
    data["symbol"] = get_br_symbol(data["symbol"], data["exchange"])
    data["apikey"] = api_key

    transformed_data = transform_modify_order_data(data, token)
    # Set up the request headers
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    payload = "jData=" + json.dumps(transformed_data) + "&jKey=" + AUTH_TOKEN

    logger.debug(f"Modify Order Data: {transformed_data}")

    # Get the shared httpx client
    client = get_httpx_client()

    # Order endpoints have their own, four-times-tighter ceiling
    # (10/sec, 40/min) — paced separately from the data window.
    try:
        ORDER_LIMITER.acquire()
    except BrokerBusyError as busy:
        return {"status": "error", "message": str(busy)}, 429
    url = "https://piconnect.flattrade.in/PiConnectAPI/ModifyOrder"
    res = client.post(url, content=payload, headers=headers)
    response = res.json()
    clamp_from_response(response, ORDER_LIMITER)  # clamp only, never retry an order

    logger.debug(f"Modify Order Response: {response}")
    logger.debug(f"Modify Order Status Code: {res.status_code}")

    if response.get("stat") == "Ok":
        return {"status": "success", "orderid": data["orderid"]}, 200
    else:
        return {
            "status": "error",
            "message": response.get("emsg", "Failed to modify order"),
        }, res.status_code


def cancel_all_orders_api(data, auth):
    # Get the order book

    AUTH_TOKEN = auth

    with order_read():
        order_book_response = get_order_book(AUTH_TOKEN)
    # logger.debug(f"{order_book_response}")
    if order_book_response is None:
        return [], []  # Return empty lists indicating failure to retrieve the order book

    # Filter orders still working at the exchange (OPEN / PENDING / TRIGGER_PENDING)
    orders_to_cancel = [
        order
        for order in order_book_response
        if normalize_order_status(order.get("status")) == "open"
    ]
    # logger.debug(f"{orders_to_cancel}")
    canceled_orders = []
    failed_cancellations = []

    # Cancel the filtered orders
    for order in orders_to_cancel:
        orderid = order["norenordno"]
        cancel_response, status_code = cancel_order(orderid, auth)
        if status_code == 200:
            canceled_orders.append(orderid)
        else:
            failed_cancellations.append(orderid)

    return canceled_orders, failed_cancellations
