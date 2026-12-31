"""
Firstock order-update adapter - the Order Update Feed on a dedicated V2 socket.

Docs: broker-api-docs/firstock-api-docs/43-websocket-getting-started-v2.md
(connection string and auth answer) and 45-websocket-order-update-feed-v2.md
(order frames). Endpoint: wss://socket.firstock.in/V2/ws

Protocol, as documented:
    1. connect with userId, jKey (the login susertoken) and source=developer-api
       as query parameters - there is no login frame and no subscribe frame
    2. the server answers {"status":"success","message":"Authentication successful"}
       or {"status":"failed","message":"unauthenticated"} and then disconnects
    3. order updates arrive on their own as flat JSON objects; the doc says to
       tell them apart by "norenordno" (order feed) versus "brkname" (position
       feed), and market ticks never carry either
    4. the server sends Ping frames and drops a socket that does not Pong within
       10s; websocket-client answers those automatically

The order frame is Noren-shaped, but the documented field list differs from
Shoonya/Flattrade's t="om" frame: there is no "t" key at all, the product is in
"pcode" (not "prd"), and the doc lists no fill quantity, average price or
trigger price. Those three are read under their Noren names when present and
left out of the event otherwise, so an update the broker sent without them is
not reported as "0 filled".

This opens its own socket instead of sharing the market-data one, which runs
in the websocket_proxy subprocess under gunicorn (an event published there
would land on the wrong process's event bus). The doc's own examples open a
separate connection per feed. Firstock keeps both: on 2026-12-31 a market-data
socket kept ticking while an order socket for the same userId opened, stayed
connected and closed.

Credentials: jKey = get_auth_token(user_id) (Firstock stores the susertoken as
the auth token); userId = BROKER_API_KEY minus its last four characters (the
"_API" suffix), the same as broker/firstock/api/order_api.py.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any
from urllib.parse import urlencode

from broker.firstock.api.order_api import get_order_book
from database.auth_db import get_auth_token
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from websocket_proxy.order_adapter import BaseOrderUpdateAdapter, to_openalgo_symbol

logger = get_logger(__name__)

FIRSTOCK_WS_URL = "wss://socket.firstock.in/V2/ws"
FIRSTOCK_WS_SOURCE = "developer-api"

# Firstock order status -> OpenAlgo's lowercase push vocabulary. The doc lists
# the transition states ORDER ACK, ORDER PENDING, OPEN, TRIGGER_PENDING,
# AMO OPEN, AMO MODIFIED, AMO CANCELED, PENDING and the end states COMPLETE,
# REJECTED, CANCELED. Every in-flight state collapses to "open".
#
# The push path uses "trigger pending" (docs/api/websocket-streaming/
# order-updates.md), while broker/firstock/mapping/order_data.py emits
# "trigger_pending" for the REST order book; the two consumers differ, as the
# Shoonya adapter explains, so they are deliberately not unified here.
_STATUS_MAP = {
    "order ack": "open",
    "order pending": "open",
    "open": "open",
    "pending": "open",
    "amo open": "open",
    "amo modified": "open",
    "trigger pending": "trigger pending",
    "complete": "complete",
    "rejected": "rejected",
    "canceled": "cancelled",
    "cancelled": "cancelled",
    "amo canceled": "cancelled",
    "amo cancelled": "cancelled",
}

# Same table as broker/firstock/mapping/order_data.py::calculate_order_statistics,
# keyed on the upper-cased code with "_" folded to "-".
_PRICETYPE_MAP = {
    "MKT": "MARKET",
    "MARKET": "MARKET",
    "LMT": "LIMIT",
    "LIMIT": "LIMIT",
    "SL-MKT": "SL-M",
    "SL-MARKET": "SL-M",
    "SL-M": "SL-M",
    "SL-LMT": "SL",
    "SL-LIMIT": "SL",
    "SL": "SL",
}

_ACTION_MAP = {"B": "BUY", "S": "SELL"}


def _status_text(value: object) -> str:
    """Lowercase a status, folding "_" to " " so TRIGGER_PENDING and
    "TRIGGER PENDING" compare equal."""
    return str(value or "").strip().lower().replace("_", " ")


def _product(pcode: str, exchange: str) -> str:
    """Mirror broker/firstock/mapping/order_data.py: C is CNC on the cash
    segments, I is MIS anywhere, M is NRML on the derivative segments. Anything
    else is passed through as the broker sent it."""
    if pcode == "C" and exchange in ("NSE", "BSE"):
        return "CNC"
    if pcode == "I":
        return "MIS"
    if pcode == "M" and exchange in ("NFO", "MCX", "BFO", "CDS"):
        return "NRML"
    return pcode


def _number(value: object) -> float | None:
    """A broker number, or None when the frame has none that can be read."""
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _amounts(data: dict[str, Any]) -> dict[str, int | float]:
    """The quantities and prices the frame carries; the rest are left out.

    Only qty and prc are documented. The others are read under their Noren
    names, so an update without them is not shown as "0 filled".
    """
    amounts: dict[str, int | float] = {}
    for field, key in (("price", "prc"), ("trigger_price", "trgprc"), ("average_price", "avgprc")):
        number = _number(data.get(key))
        if number is not None:
            amounts[field] = number
    quantity, filled = _number(data.get("qty")), _number(data.get("fillshares"))
    if quantity is not None:
        amounts["quantity"] = int(quantity)
    if filled is not None:
        amounts["filled_quantity"] = int(filled)
    if quantity is not None and filled is not None:
        amounts["pending_quantity"] = max(int(quantity) - int(filled), 0)
    return amounts


def _decode(raw_message: object) -> dict[str, Any] | None:
    """The frame as a JSON object, or None for anything else."""
    if not isinstance(raw_message, (str, bytes, bytearray)):
        return None
    try:
        data = json.loads(raw_message)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


class FirstockOrderUpdateAdapter(BaseOrderUpdateAdapter):
    """Order-update adapter for Firstock (V2 socket, dedicated connection)."""

    def __init__(self, user_id: str, firstock_uid: str, jkey: str):
        super().__init__(broker_name="firstock", user_id=user_id)
        self.firstock_uid = firstock_uid
        self.jkey = jkey

    def _current_jkey(self) -> str:
        """The stored susertoken, re-read on every (re)connect: the token is
        baked into the URL and rolls over daily at ~3 AM IST. Keeps the last
        known token when the read fails."""
        try:
            # Runs on the adapter's own thread, which no request teardown covers.
            with session_cleanup():
                fresh = get_auth_token(self.user_id, bypass_cache=True)
        except Exception:
            self.logger.debug("Re-reading the Firstock token failed", exc_info=True)
            fresh = None
        if fresh:
            self.jkey = fresh
        return self.jkey

    def get_ws_url(self) -> str:
        params = {
            "userId": self.firstock_uid,
            "jKey": self._current_jkey(),
            "source": FIRSTOCK_WS_SOURCE,
        }
        return f"{FIRSTOCK_WS_URL}?{urlencode(params)}"

    def get_headers(self) -> dict[str, str] | None:
        return None  # authenticated by the query parameters

    def _stand_down_after_auth_failure(self, data: dict[str, Any]) -> None:
        """The broker refused the jKey. Retrying cannot fix that before the
        next login, so flag the rejection and close: _run_forever then idles
        instead of reconnecting (the same path as a 401 handshake)."""
        self.logger.warning(
            f"Firstock order-update socket refused the session "
            f"({self.user_id}): {data.get('message', '')}. "
            "Not retrying until the next broker login."
        )
        self._auth_rejected = True
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                self.logger.debug("Closing the refused Firstock socket failed", exc_info=True)

    def _read_answer(self, data: dict[str, Any]) -> None:
        """Handle a frame that is no order: only the sign-in answer matters."""
        status = str(data.get("status") or "").strip().lower()
        message = str(data.get("message") or "").strip().lower()
        if status == "failed" or message == "unauthenticated":
            self._stand_down_after_auth_failure(data)
        elif status == "success":
            self.logger.info(f"Firstock order-update socket authenticated ({self.user_id})")

    def normalize(self, raw_message: object) -> dict[str, Any] | None:
        """Turn an order frame into OrderUpdateEvent fields; None for any other frame."""
        data = _decode(raw_message)
        if data is None:
            return None
        if "norenordno" not in data:
            self._read_answer(data)
            return None

        raw_status = _status_text(data.get("status"))
        order_status = _STATUS_MAP.get(raw_status, raw_status)
        exchange = str(data.get("exch") or "")
        price_type = str(data.get("prctyp") or "").upper().replace("_", "-").strip()
        side = str(data.get("trantype") or "")

        fields: dict[str, Any] = {
            "orderid": str(data.get("norenordno") or ""),
            "symbol": to_openalgo_symbol(
                str(data.get("tsym") or ""), exchange, token=data.get("token")
            ),
            "exchange": exchange,
            "action": _ACTION_MAP.get(side, side),
            "pricetype": _PRICETYPE_MAP.get(price_type, price_type),
            "product": _product(str(data.get("pcode") or data.get("prd") or ""), exchange),
            "order_status": order_status,
            **_amounts(data),
        }
        if order_status == "rejected":
            fields["rejection_reason"] = str(data.get("rejreason") or "").strip()
        if order_status == "complete" and not fields.get("average_price"):
            fields.update(self._fill_from_order_book(fields["orderid"]))
        return fields

    def _fill_from_order_book(self, orderid: str) -> dict[str, int | float]:
        """The fill price and quantity of a completed order whose update had no price.

        Without them the strategy book would book the fill at the order's own
        price, which is zero for a market order.
        """
        book = get_order_book(self.jkey)
        orders = book.get("data") if book.get("status") == "success" else None
        for order in orders or []:
            if str(order.get("orderNumber")) != orderid:
                continue
            fill = _amounts(
                {
                    "qty": order.get("quantity"),
                    "fillshares": order.get("fillShares"),
                    "avgprc": order.get("averagePrice"),
                }
            )
            if fill.get("average_price"):
                return fill
        self.logger.warning(f"Firstock gave no fill price for completed order {orderid}")
        return {}


def create_firstock_order_adapter(user_id: str) -> FirstockOrderUpdateAdapter | None:
    """Factory: build a FirstockOrderUpdateAdapter for user_id, or None when
    there is no session to connect with."""
    jkey = get_auth_token(user_id, bypass_cache=True)
    if not jkey:
        logger.warning(
            f"No Firstock session token for user {user_id}; order-update adapter not started"
        )
        return None

    # broker/firstock/api/order_api.py: userId = BROKER_API_KEY[:-4] (drops "_API").
    broker_api_key = os.getenv("BROKER_API_KEY", "")
    firstock_uid = broker_api_key[:-4] if broker_api_key else ""
    if not firstock_uid:
        logger.warning(
            f"BROKER_API_KEY is not set, so the Firstock user id is unknown; "
            f"order-update adapter not started for {user_id}"
        )
        return None

    return FirstockOrderUpdateAdapter(user_id=user_id, firstock_uid=firstock_uid, jkey=jkey)
