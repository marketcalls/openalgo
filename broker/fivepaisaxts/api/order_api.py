import json
import os
from tokenize import Token
import threading
import time

import httpx

from broker.fivepaisaxts.baseurl import INTERACTIVE_URL
from broker.fivepaisaxts.mapping.transform_data import (
    map_product_type,
    reverse_map_product_type,
    transform_data,
    transform_modify_order_data,
)
from database.auth_db import get_auth_token
from database.token_db import get_br_symbol, get_symbol, get_token
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger
from utils.position_read import (
    close_all_outcome,
    read_close_all_book,
    read_position_book,
    refuse_smart_order_on_read_failure,
    square_off_failure,
)
from utils.smart_order_guard import PositionBookCache, SymbolLocks
from utils.xts_order_data import exact_order_id

logger = get_logger(__name__)


def get_api_response(endpoint, auth, method="GET", payload=""):
    AUTH_TOKEN = auth
    api_key = os.getenv("BROKER_API_KEY")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {
        "authorization": AUTH_TOKEN,
        "Content-Type": "application/json",
    }

    url = f"{INTERACTIVE_URL}{endpoint}"

    # logger.debug(f"Request URL: {url}")
    # logger.debug(f"Headers: {headers}")
    # logger.debug(f'Payload: {json.dumps(payload, indent=2) if payload else "None"}')

    if method == "GET":
        response = client.get(url, headers=headers)
    elif method == "POST":
        response = client.post(url, headers=headers, json=payload)
    else:
        response = client.request(method, url, headers=headers, json=payload)

    # Add status attribute for compatibility with the existing codebase
    response.status = response.status_code
    # logger.debug(f"Response Status Code: {response.status_code}")
    # logger.debug(f"Response Content: {response.text}")
    return response.json()


def get_order_book(auth):
    return get_api_response("/orders", auth)


def get_trade_book(auth):
    return get_api_response("/orders/trades", auth)


def get_positions(auth):
    return get_api_response("/portfolio/positions?dayOrNet=NetWise", auth)


def get_holdings(auth):
    return get_api_response("/portfolio/holdings", auth)


# --- Per-Symbol Smart Order Lock ---
# Ensures only one smart order per symbol executes at a time.
# Others queue and execute sequentially, each getting a fresh position book.
# The registry only holds the symbols in use right now, and under the gthread
# worker a smart order gives up after SMART_ORDER_LOCK_WAIT_SECONDS rather
# than hold a request thread behind a slow broker. Under eventlet and the dev
# server it waits as long as it takes, as before.
_symbol_locks = SymbolLocks(name="fivepaisaxts smart orders")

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
    """XTS marks a position read that worked with type "success"; a failure says "error"."""
    return isinstance(positions_data, dict) and positions_data.get("type") == "success"


def _get_cached_positions(auth):
    """Get positions from cache if fresh, otherwise fetch from broker API."""
    return _position_cache.get(
        auth,
        lambda: read_position_book(
            "fivepaisaxts",
            lambda: get_positions(auth),
            _position_book_ok,
        ),
    )


def _invalidate_position_cache(auth):
    """Invalidate the position cache so the next queued order fetches fresh data."""
    _position_cache.invalidate(auth)



# OpenAlgo exchange -> XTS ExchangeSegment, as the position book reports it.
_XTS_SEGMENT = {
    "NSE": "NSECM",
    "BSE": "BSECM",
    "NFO": "NSEFO",
    "BFO": "BSEFO",
    "MCX": "MCXFO",
    "CDS": "NSECD",
}

# XTS treats New, Replaced and PartiallyFilled as open; the Pending states are
# still working at the exchange (Order Status enum in the XTS v2 docs).
# PendingCancel is left out: a cancel is already on its way.
_CANCELLABLE_STATUSES = {
    "New",
    "Open",
    "Replaced",
    "PartiallyFilled",
    "PendingNew",
    "PendingReplace",
}

# The XTS Unified Order limit is 10 requests a second, shared by place, modify
# and cancel. Cancel all and close all send one request per order.
_ORDER_REQUEST_GAP_SECONDS = 0.11


def _xts_message(data, fallback):
    """The reason XTS gave for an answer, or ``fallback`` when it gave none."""
    if isinstance(data, dict):
        reason = str(data.get("description") or data.get("message") or "").strip()
        if reason:
            return reason
    return fallback


def get_open_position(tradingsymbol, exchange, producttype, auth):
    """Net quantity of one position, as text ("0" when none is held).

    XTS answers {"type": "success", "result": {"positionList": [...]}} with
    rows keyed TradingSymbol, ExchangeSegment, ExchangeInstrumentId and
    ProductType. XTS names an F&O position its own way ("NIFTY 27OCT2026 CE
    22400"), not as the contract list does, so a row is matched by instrument
    and falls back to the name only when it carries no instrument id.
    """
    token = get_token(tradingsymbol, exchange)
    br_symbol = get_br_symbol(tradingsymbol, exchange)
    xts_exchange = _XTS_SEGMENT.get(exchange, exchange)
    positions_data = _get_cached_positions(auth)

    net_qty = "0"
    if not _position_book_ok(positions_data):
        return net_qty

    result = positions_data.get("result")
    if isinstance(result, dict):
        position_list = result.get("positionList") or []
    elif isinstance(result, list):
        position_list = result
    else:
        position_list = []

    for position in position_list:
        if not isinstance(position, dict):
            continue
        pos_token = position.get("ExchangeInstrumentID", position.get("ExchangeInstrumentId"))
        if pos_token not in (None, "") and token:
            same_instrument = str(pos_token) == str(token)
        else:
            same_instrument = position.get("TradingSymbol") == br_symbol
        if (
            same_instrument
            and position.get("ExchangeSegment") == xts_exchange
            and position.get("ProductType") == producttype
        ):
            net_qty = str(position.get("Quantity", 0))
            break

    return net_qty


def place_order_api(data, auth):
    AUTH_TOKEN = auth
    logger.debug(f"Data: {data}")

    # Check if this is a direct instrument ID payload or needs transformation
    if all(
        key in data
        for key in ["exchangeSegment", "exchangeInstrumentID", "productType", "orderType"]
    ):
        newdata = data
    else:
        # Traditional symbol-based payload that needs transformation
        token = get_token(data["symbol"], data["exchange"])
        logger.debug("Order API token available")
        newdata = transform_data(data, token)

    headers = {
        "authorization": AUTH_TOKEN,
        "Content-Type": "application/json",
    }

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    # Make the request using the shared client
    response = client.post(f"{INTERACTIVE_URL}/orders", headers=headers, json=newdata)

    # Add status attribute for compatibility
    response.status = response.status_code

    # Parse the JSON response
    try:
        response_data = response.json()
    except json.JSONDecodeError:
        response_data = {
            "error": "Invalid JSON response from server",
            "raw_response": response.text,
        }

    orderid = (
        response_data.get("result", {}).get("AppOrderID")
        if response_data.get("type") == "success"
        else None
    )

    return response, response_data, orderid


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

        # Get current open position for the symbol
        current_position = int(
            get_open_position(symbol, exchange, map_product_type(product), AUTH_TOKEN)
        )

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
    AUTH_TOKEN = auth
    positions_response, unread = read_close_all_book(
        "fivepaisaxts", lambda: get_positions(AUTH_TOKEN), _position_book_ok
    )
    if unread:
        return unread
    logger.debug(f"Open_positions : {positions_response}")

    positions_list = (positions_response.get("result") or {}).get("positionList") or []
    if not positions_list:
        return {"message": "No Open Positions Found"}, 200

    failures: list[str] = []
    sent_any = False
    for position in positions_list:
        if int(position["Quantity"]) == 0:
            continue

        action = "SELL" if int(position["Quantity"]) > 0 else "BUY"
        quantity = abs(int(position["Quantity"]))
        exchange_segment = position["ExchangeSegment"]
        # The docs spell it ExchangeInstrumentID; live servers send ...Id.
        instrument_id = position.get("ExchangeInstrumentID", position.get("ExchangeInstrumentId"))
        label = f"{exchange_segment}:{instrument_id}"

        if sent_any:
            time.sleep(_ORDER_REQUEST_GAP_SECONDS)
        sent_any = True

        logger.debug(f"Exchange Segment: {exchange_segment}")
        logger.debug(f"Exchange Instrument ID: {instrument_id}")

        place_order_payload = {
            "exchangeSegment": exchange_segment,
            "exchangeInstrumentID": instrument_id,
            "productType": position["ProductType"],
            "orderType": "MARKET",
            "orderSide": action,
            "timeInForce": "DAY",
            "disclosedQuantity": "0",
            "orderQuantity": str(quantity),
            "limitPrice": "0",
            "stopPrice": "0",
            "orderUniqueIdentifier": "openalgo",
        }

        res, response, orderid = place_order_api(place_order_payload, auth)
        reason = square_off_failure(res, response, orderid)
        if reason:
            failures.append(f"{label}: {reason}")
            logger.error(f"Square-off failed for {label}: {reason}")

    return close_all_outcome(failures)


def cancel_order(orderid, auth):
    # Assuming you have a function to get the authentication token
    AUTH_TOKEN = auth

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()
    # logger.debug(f"{orderid}")
    # Set up the request headers
    headers = {
        "authorization": AUTH_TOKEN,
        "Content-Type": "application/json",
    }

    # Make the request using the shared client
    response = client.delete(
        f"{INTERACTIVE_URL}/orders",
        headers=headers,
        params={"appOrderID": orderid},
    )
    # Add status attribute for compatibility with the existing codebase
    response.status = response.status_code

    try:
        data = response.json()
    except ValueError:
        data = {}

    # XTS answers {"type": "success", ...} or {"type": "error", "description": ...}
    if response.status_code == 200 and data.get("type") == "success":
        return {"status": "success", "orderid": orderid}, 200
    return {
        "status": "error",
        "message": _xts_message(data, "Failed to cancel order"),
    }, (response.status if response.status != 200 else 400)


def modify_order(data, auth):
    # Assuming you have a function to get the authentication token
    AUTH_TOKEN = auth

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    data_orderid = data.get("orderid")
    token = get_token(data["symbol"], data["exchange"])
    data["symbol"] = get_br_symbol(data["symbol"], data["exchange"])

    transformed_data = transform_modify_order_data(
        data, token
    )  # You need to implement this function
    # Set up the request headers
    headers = {
        "authorization": AUTH_TOKEN,
        "Content-Type": "application/json",
    }
    payload = json.dumps(transformed_data)

    # Make the request using the shared client
    response = client.put(f"{INTERACTIVE_URL}/orders", headers=headers, content=payload)

    # Add status attribute for compatibility with the existing codebase
    response.status = response.status_code
    logger.debug(f"Response of modify order :{response.status}")
    try:
        data = response.json()
    except ValueError:
        data = {}

    # XTS answers {"type": "success", "result": {"AppOrderID": ...}}
    if response.status_code == 200 and data.get("type") == "success":
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        orderid = result.get("AppOrderID") or data_orderid
        return {"status": "success", "orderid": exact_order_id(orderid)}, 200
    return {
        "status": "error",
        "message": _xts_message(data, "Failed to modify order"),
    }, (response.status if response.status != 200 else 400)


def cancel_all_orders_api(data, auth):
    # Get the order book

    AUTH_TOKEN = auth

    order_book_response = get_order_book(AUTH_TOKEN)
    logger.debug(f"Order book response: {order_book_response}")
    if order_book_response.get("type") != "success":
        return [], []  # Return empty lists indicating failure to retrieve the order book

    orders = order_book_response.get("result", [])

    # Every order still working at the exchange, including modified (Replaced)
    # and part-filled ones.
    orders_to_cancel = [
        order for order in orders if order.get("OrderStatus") in _CANCELLABLE_STATUSES
    ]
    logger.debug(f"Orders to cancel: {orders_to_cancel}")
    canceled_orders = []
    failed_cancellations = []

    # Cancel the filtered orders
    for index, order in enumerate(orders_to_cancel):
        if index:
            time.sleep(_ORDER_REQUEST_GAP_SECONDS)
        orderid = exact_order_id(order["AppOrderID"])
        cancel_response, status_code = cancel_order(orderid, auth)
        if status_code == 200:
            logger.debug(f"Canceled order {orderid}")
            canceled_orders.append(orderid)
        else:
            logger.error(f"Failed to cancel order {orderid}")
            failed_cancellations.append(orderid)

    return canceled_orders, failed_cancellations
