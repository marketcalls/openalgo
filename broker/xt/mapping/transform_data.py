# OpenAlgo order -> XT.com Spot/Futures v4 payload.

import uuid
from typing import Any

from database.token_db import get_symbol_info
from utils.logging import get_logger

logger = get_logger(__name__)

EXCHANGE = "CRYPTO"
SPOT = "SPOT"
PERPFUT = "PERPFUT"

SPOT_ORDER_TYPES = {"MARKET": "MARKET", "LIMIT": "LIMIT"}
# XT futures create-order endpoint supports LIMIT/MARKET. SL/SL-M use trigger/entrust APIs.
FUTURES_ORDER_TYPES = {"MARKET": "MARKET", "LIMIT": "LIMIT"}
FUTURES_TRIGGER_TYPES = {"SL": "STOP", "SL-M": "STOP_MARKET"}


class OrderRefused(ValueError):
    """The order cannot be sent to XT.com as given. str() is the reason."""


def new_client_order_id() -> str:
    # XT clientOrderId is a string; keep it short and unique.
    return uuid.uuid4().hex[:32]


def resolve_instrument(symbol: str, exchange: str) -> Any:
    """Return the symtoken row for a tradable XT symbol, or refuse."""
    if str(exchange).upper() != EXCHANGE:
        raise OrderRefused(f"XT.com trades only on the {EXCHANGE} exchange, not '{exchange}'")
    info = get_symbol_info(symbol, EXCHANGE)
    if not info:
        raise OrderRefused(
            f"Symbol '{symbol}' not found on {EXCHANGE}. Download the master contract and retry."
        )
    if info.instrumenttype not in (SPOT, PERPFUT):
        raise OrderRefused(f"Instrument type '{info.instrumenttype}' is not tradable on XT.com")
    return info


def _positive(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = None
    if number is None or number <= 0:
        raise OrderRefused(f"{name} must be a positive number")
    return number


def _quantity_text(data: dict[str, Any]) -> str:
    qty = _positive(data.get("quantity"), "quantity")
    # XT accepts decimal strings; preserve the trader's quantity.
    if qty == int(qty):
        return str(int(qty))
    return f"{qty:g}"


def _quantity_number(data: dict[str, Any]) -> float | int:
    qty = _positive(data.get("quantity"), "quantity")
    return int(qty) if qty == int(qty) else qty


def _futures_contract_qty(data: dict[str, Any], info: Any) -> float | int:
    """Convert base-asset quantity to XT futures contracts (Cont)."""
    qty = _positive(data.get("quantity"), "quantity")
    contract_size = _num_or(getattr(info, "contract_value", None), 0.0)
    if not contract_size or contract_size <= 0:
        contract_size = _num_or(getattr(info, "lotsize", None), 1.0)
    if not contract_size or contract_size <= 0:
        contract_size = 1.0
    contracts = qty / contract_size
    # Avoid float noise; XT expects numeric quantity.
    rounded = round(contracts, 8)
    if abs(rounded - round(rounded)) < 1e-9:
        return int(round(rounded))
    return rounded


def _num_or(value: Any, default: float) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def build_spot_order(
    data: dict[str, Any], info: Any, client_order_id: str | None = None
) -> dict[str, Any]:
    pricetype = str(data.get("pricetype", "")).upper()
    order_type = SPOT_ORDER_TYPES.get(pricetype)
    if order_type is None:
        raise OrderRefused(
            f"XT.com spot supports MARKET and LIMIT orders; '{pricetype}' is not available"
        )

    payload: dict[str, Any] = {
        "symbol": info.brsymbol,
        "side": str(data["action"]).upper(),
        "type": order_type,
        "bizType": "SPOT",
        "timeInForce": "IOC" if data.get("validity") == "IOC" and order_type == "LIMIT" else "GTC",
        "clientOrderId": client_order_id or new_client_order_id(),
    }

    if order_type == "LIMIT":
        price = _positive(data.get("price"), "price")
        payload["price"] = f"{price:g}"
        payload["quantity"] = _quantity_text(data)
    else:
        # For market orders XT expects quantity (base) or quoteQty for BUY by amount.
        # OpenAlgo gives base quantity, so send quantity.
        payload["quantity"] = _quantity_text(data)
        payload["timeInForce"] = "IOC" if data.get("validity") == "IOC" else "GTC"

    return payload


def build_futures_order(
    data: dict[str, Any], info: Any, client_order_id: str | None = None
) -> dict[str, Any]:
    """Build XT USDT-M futures order payload (v4 create-order endpoint)."""
    pricetype = str(data.get("pricetype", "")).upper()
    order_type = FUTURES_ORDER_TYPES.get(pricetype)
    if order_type is None:
        raise OrderRefused(
            f"XT.com futures supports MARKET and LIMIT orders; '{pricetype}' is not available"
        )

    action = str(data.get("action", "")).upper()
    if action not in {"BUY", "SELL"}:
        raise OrderRefused("action must be BUY or SELL")

    # positionSide is required by XT futures create-order API.
    position_side = str(data.get("position_side") or ("LONG" if action == "BUY" else "SHORT")).upper()
    if position_side not in {"LONG", "SHORT"}:
        raise OrderRefused("position_side must be LONG or SHORT")

    payload: dict[str, Any] = {
        "symbol": info.brsymbol,
        "orderSide": action,
        "orderType": order_type,
        "origQty": _futures_contract_qty(data, info),
        "positionSide": position_side,
        "clientOrderId": client_order_id or new_client_order_id(),
    }

    if order_type == "LIMIT":
        price = _positive(data.get("price"), "price")
        payload["price"] = int(price) if price == int(price) else price
        payload["timeInForce"] = "IOC" if data.get("validity") == "IOC" else "GTC"
    else:
        payload["timeInForce"] = "IOC" if data.get("validity") == "IOC" else "GTC"

    return payload


def build_futures_trigger_order(
    data: dict[str, Any], info: Any, client_order_id: str | None = None
) -> dict[str, Any]:
    """Build XT USDT-M trigger/plan order payload (SL/SL-M)."""
    pricetype = str(data.get("pricetype", "")).upper()
    entrust_type = FUTURES_TRIGGER_TYPES.get(pricetype)
    if entrust_type is None:
        raise OrderRefused(f"XT.com futures trigger order does not support pricetype '{pricetype}'")

    action = str(data.get("action", "")).upper()
    if action not in {"BUY", "SELL"}:
        raise OrderRefused("action must be BUY or SELL")

    position_side = str(data.get("position_side") or ("LONG" if action == "BUY" else "SHORT")).upper()
    if position_side not in {"LONG", "SHORT"}:
        raise OrderRefused("position_side must be LONG or SHORT")

    stop_price = _positive(data.get("trigger_price") or data.get("stopPrice"), "trigger_price")

    payload: dict[str, Any] = {
        "symbol": info.brsymbol,
        "clientOrderId": client_order_id or new_client_order_id(),
        "orderSide": action,
        "entrustType": entrust_type,
        "origQty": _futures_contract_qty(data, info),
        "stopPrice": int(stop_price) if stop_price == int(stop_price) else stop_price,
        "timeInForce": "IOC" if entrust_type == "STOP_MARKET" else ("IOC" if data.get("validity") == "IOC" else "GTC"),
        "triggerPriceType": str(data.get("trigger_price_type") or "LATEST_PRICE").upper(),
        "positionSide": position_side,
    }
    if entrust_type == "STOP":
        price = _positive(data.get("price"), "price")
        payload["price"] = int(price) if price == int(price) else price
    return payload


def map_product_type(product: str) -> str:
    return product


def reverse_map_product_type(instrument_type: str) -> str:
    return "CNC" if instrument_type == SPOT else product_default(instrument_type)


def product_default(instrument_type: str) -> str:
    return "NRML"


def map_exchange(br_exchange: str) -> str:
    return EXCHANGE


def map_exchange_type(exchange: str) -> str:
    return EXCHANGE
