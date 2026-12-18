"""
IndMoney (INDstocks) GTT orders, built on smart orders.

Docs: broker-api-docs/indstocks-api-docs/10-smart-orders.md
  POST /smart/order         place (order_type TRIGGER for a single GTT)
  POST /smart/order/modify  modify a GTT- order
  POST /smart/order/cancel  cancel a GTT- order
There is no GTT list endpoint; GTT- rows are read from GET /order-book.

See broker/indmoney/mapping/gtt_data.py for what maps and what does not (a
stand-alone OCO GTT does not exist at INDstocks).
"""

import json

from broker.indmoney.api.baseurl import get_url
from broker.indmoney.api.order_api import _find_order, _order_segment, get_order_book
from broker.indmoney.api.rate_limiter import rate_limited_request
from broker.indmoney.mapping.gtt_data import (
    OCO_NOT_SUPPORTED,
    is_gtt_row,
    is_oco_row,
    map_gtt_book,
    single_trigger_price,
    transform_modify_gtt,
    transform_place_gtt,
)
from broker.indmoney.mapping.transform_data import _protective_limit
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


class _LocalResponse:
    """Stand-in for a response when the request is refused before sending, so
    the service layer's ``res.status`` access keeps working."""

    def __init__(self, status_code):
        self.status_code = status_code
        self.status = status_code
        self.text = ""


def _post(endpoint, auth, body):
    """POST a JSON body to INDstocks. Returns (response, parsed JSON or {})."""
    headers = {
        "Authorization": auth,  # raw token, no "Bearer" prefix
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    res = rate_limited_request(
        get_httpx_client(), "POST", get_url(endpoint), headers=headers, content=json.dumps(body)
    )
    try:
        data = json.loads(res.text) if res.text else {}
    except json.JSONDecodeError:
        logger.error(f"IndMoney {endpoint} returned non-JSON: {res.text[:300]}")
        data = {}
    return res, data if isinstance(data, dict) else {}


def _error_message(data, default):
    """The broker's own sentence for a refusal, in either documented shape."""
    if not isinstance(data, dict):
        return default
    error = data.get("error")
    if isinstance(error, dict) and error.get("msg"):
        return str(error["msg"])
    return str(data.get("message") or default)


def _limit_for(data):
    """
    The limit a SINGLE GTT goes out at once triggered.

    LIMIT uses the caller's price. MARKET has no market-on-trigger at
    INDstocks, so it gets the same protective limit off the trigger as an
    SL-M order (see transform_data._protective_limit).
    """
    if str(data.get("pricetype") or "LIMIT").upper() == "MARKET":
        return _protective_limit(
            single_trigger_price(data),
            str(data["action"]).upper(),
            data["symbol"],
            data["exchange"],
        )
    return float(data.get("price") or 0)


def _created_id(data):
    """The GTT- id from a /smart/order placement response."""
    payload = data.get("data") or {}
    for entry in payload.get("order_data") or []:
        if isinstance(entry, dict) and entry.get("order_id"):
            return str(entry["order_id"])
    return str(payload.get("order_id") or "") or None


def place_gtt_order(data, auth):
    """
    Place a GTT. Returns (response, response_data, trigger_id) as the GTT
    service expects.
    """
    trigger_type = str(data.get("trigger_type") or "").upper()
    if trigger_type == "OCO":
        return _LocalResponse(400), {"status": "error", "message": OCO_NOT_SUPPORTED}, None

    try:
        body = transform_place_gtt(data, _limit_for(data))
    except ValueError as e:
        return _LocalResponse(400), {"status": "error", "message": str(e)}, None

    logger.info(f"Placing IndMoney GTT: {body}")
    res, response_data = _post("/smart/order", auth, body)

    trigger_id = None
    if res.status_code in (200, 201) and response_data.get("status") == "success":
        trigger_id = _created_id(response_data)
        entry = ((response_data.get("data") or {}).get("order_data") or [{}])[0]
        if str(entry.get("order_status", "")).upper() == "FAILED":
            reason = entry.get("reason") or "IndMoney did not accept the GTT."
            return res, {"status": "error", "message": reason}, None
        if trigger_id:
            return res, {"status": "success", "trigger_id": trigger_id}, trigger_id

    message = _error_message(response_data, "IndMoney did not accept the GTT.")
    logger.error(f"IndMoney GTT placement failed ({res.status_code}): {response_data}")
    return res, {"status": "error", "message": message}, None


def modify_gtt_order(data, auth):
    """Modify a GTT. Returns (response dict, status code)."""
    trigger_id = str(data.get("trigger_id") or "")
    if not trigger_id:
        return {"status": "error", "message": "trigger_id is required"}, 400

    order = _find_order(trigger_id, auth)
    if not order or not is_gtt_row(order):
        return {
            "status": "error",
            "message": f"GTT {trigger_id} was not found in today's IndMoney order book.",
        }, 404

    try:
        limit = None if is_oco_row(order) else _limit_for(data)
        body = transform_modify_gtt(data, order, limit)
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400

    logger.info(f"Modifying IndMoney GTT: {body}")
    res, response_data = _post("/smart/order/modify", auth, body)
    if res.status_code == 200 and response_data.get("status") == "success":
        return {"status": "success", "trigger_id": trigger_id}, 200

    message = _error_message(response_data, "IndMoney did not accept the change to the GTT.")
    logger.error(f"IndMoney GTT modify failed ({res.status_code}): {response_data}")
    return {"status": "error", "message": message}, res.status_code or 500


def cancel_gtt_order(trigger_id, auth):
    """Cancel a GTT. Returns (response dict, status code)."""
    trigger_id = str(trigger_id or "")
    if not trigger_id:
        return {"status": "error", "message": "trigger_id is required"}, 400

    body = {"order_id": trigger_id, "segment": _order_segment(trigger_id, auth)}
    res, response_data = _post("/smart/order/cancel", auth, body)
    if res.status_code == 200 and response_data.get("status") == "success":
        return {"status": "success", "trigger_id": trigger_id}, 200

    message = _error_message(response_data, "IndMoney did not cancel the GTT.")
    logger.error(f"IndMoney GTT cancel failed ({res.status_code}): {response_data}")
    return {"status": "error", "message": message}, res.status_code or 500


def get_gtt_book(auth, include_history=False):
    """GTT book from the order book's GTT- rows. Returns (response dict, status code)."""
    book = get_order_book(auth)
    if isinstance(book, dict) and book.get("status") in ("error", "failure"):
        return {
            "status": "error",
            "message": _error_message(book, "Could not read the IndMoney order book."),
        }, 500
    if not isinstance(book, list):
        book = []
    return {"status": "success", "data": map_gtt_book(book, include_history)}, 200
