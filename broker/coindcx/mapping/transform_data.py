# OpenAlgo order -> CoinDCX payloads.
#
# Two products share the CRYPTO exchange:
#   SPOT     POST /exchange/v1/orders/create             (market name, e.g. BTCINR)
#   PERPFUT  POST /exchange/v1/derivatives/futures/orders/create  (pair, e.g. B-BTC_USDT)

import uuid

from broker.coindcx.mapping.numbers import to_number, to_plain_string
from database.token_db import get_symbol_info
from utils.logging import get_logger

logger = get_logger(__name__)

EXCHANGE = "CRYPTO"
FUTURES_MARGIN_CURRENCY = "USDT"

SPOT = "SPOT"
PERPFUT = "PERPFUT"

# OpenAlgo pricetype -> CoinDCX order_type
SPOT_ORDER_TYPES = {"MARKET": "market_order", "LIMIT": "limit_order"}
FUTURES_ORDER_TYPES = {
    "MARKET": "market_order",
    "LIMIT": "limit_order",
    "SL": "stop_limit",
    "SL-M": "stop_market",
}


class OrderRefused(ValueError):
    """The order cannot be sent to CoinDCX as given. str() is the reason."""


def new_client_order_id() -> str:
    """CoinDCX caps client_order_id at 36 characters and wants it unique."""
    return uuid.uuid4().hex


def resolve_instrument(symbol: str, exchange: str):
    """Return the symtoken row for a tradable CoinDCX symbol, or refuse.

    There is no default exchange: only CRYPTO exists on this plugin.
    """
    if str(exchange).upper() != EXCHANGE:
        raise OrderRefused(f"CoinDCX trades only on the {EXCHANGE} exchange, not '{exchange}'")
    info = get_symbol_info(symbol, EXCHANGE)
    if not info:
        raise OrderRefused(
            f"Symbol '{symbol}' not found on {EXCHANGE}. Download the master contract and retry."
        )
    if info.instrumenttype in ("CE", "PE"):
        raise OrderRefused(
            f"{symbol} is a CoinDCX option. OpenAlgo shows its prices and option chain, "
            "but CoinDCX has no API for option orders, so place option orders in the "
            "CoinDCX app or website."
        )
    if info.instrumenttype not in (SPOT, PERPFUT):
        raise OrderRefused(f"Instrument type '{info.instrumenttype}' is not tradable on CoinDCX")
    return info


def _positive(value, name):
    number = to_number(value)
    if number is None or number <= 0:
        raise OrderRefused(f"{name} must be a positive number")
    return number


def _quantity(data):
    return to_plain_string(_positive(data.get("quantity"), "quantity"))


def build_spot_order(data, info, client_order_id=None) -> dict:
    pricetype = str(data.get("pricetype", "")).upper()
    order_type = SPOT_ORDER_TYPES.get(pricetype)
    if order_type is None:
        raise OrderRefused(
            f"CoinDCX spot supports MARKET and LIMIT orders; '{pricetype}' is not available"
        )
    payload = {
        "market": info.brsymbol,
        "side": str(data["action"]).lower(),
        "order_type": order_type,
        "total_quantity": _quantity(data),
        "client_order_id": client_order_id or new_client_order_id(),
    }
    if order_type == "limit_order":
        payload["price_per_unit"] = to_plain_string(_positive(data.get("price"), "price"))
    return payload


def build_futures_order(data, info, leverage=None, client_order_id=None) -> dict:
    """Payload for futures create. The caller wraps it as {"order": payload}."""
    pricetype = str(data.get("pricetype", "")).upper()
    order_type = FUTURES_ORDER_TYPES.get(pricetype)
    if order_type is None:
        raise OrderRefused(f"Unsupported pricetype '{pricetype}' for CoinDCX futures")
    order = {
        "side": str(data["action"]).lower(),
        "pair": info.brsymbol,
        "order_type": order_type,
        "total_quantity": _quantity(data),
        "notification": "no_notification",
        "margin_currency_short_name": FUTURES_MARGIN_CURRENCY,
    }
    if pricetype in ("LIMIT", "SL"):
        order["price"] = to_plain_string(_positive(data.get("price"), "price"))
    if pricetype in ("SL", "SL-M"):
        order["stop_price"] = to_plain_string(_positive(data.get("trigger_price"), "trigger_price"))
    # The docs: no time_in_force on market variants.
    if pricetype in ("LIMIT", "SL"):
        order["time_in_force"] = (
            "immediate_or_cancel" if data.get("validity") == "IOC" else "good_till_cancel"
        )
    if leverage:
        order["leverage"] = int(float(leverage))
    return order


def is_spot_order_id(orderid) -> bool:
    """Spot ids are numeric strings; futures ids are UUIDs."""
    return str(orderid).strip().isdigit()


def map_product_type(product):
    """CoinDCX has no equity-style product types; passed through."""
    return product


def reverse_map_product_type(instrument_type):
    return "CNC" if instrument_type == SPOT else "NRML"


def map_exchange(br_exchange):
    return EXCHANGE


def map_exchange_type(exchange):
    return EXCHANGE
