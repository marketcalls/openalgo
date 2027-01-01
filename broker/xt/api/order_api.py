import os
from typing import Any

from broker.xt.api.client import XTError, error_message, private_request
from broker.xt.mapping.transform_data import (
    FUTURES_TRIGGER_TYPES,
    PERPFUT,
    SPOT,
    OrderRefused,
    build_futures_order,
    build_futures_trigger_order,
    build_spot_order,
    resolve_instrument,
)
from utils.logging import get_logger

logger = get_logger(__name__)

OPEN_ORDERS_LIMIT = 100
HISTORY_ORDERS_LIMIT = 100
TRADES_LIMIT = 100


class _Resp:
    def __init__(self, code: int) -> None:
        self.status_code = code
        self.status = code


def _credentials(auth: str | None) -> tuple[str, str]:
    api_key = (auth or os.getenv("BROKER_API_KEY") or "").strip()
    api_secret = (os.getenv("BROKER_API_SECRET") or "").strip()
    if not api_key:
        raise XTError("XT.com API key is not set")
    if not api_secret:
        raise XTError("XT.com API secret is not set")
    return api_key, api_secret


def _is_ok(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    rc = data.get("rc")
    if rc is None:
        rc = data.get("returnCode")
    return rc in (0, "0", True)


def _failure(status: int | None, data: Any, text: str) -> XTError:
    return XTError(error_message(data, status, text), status)


def _result(data: Any) -> Any:
    if not isinstance(data, dict):
        return None
    return data.get("result")


def get_api_response(
    endpoint: str,
    auth: str | None,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> Any:
    """Generic signed request helper. Returns parsed JSON or error dict."""
    try:
        api_key, api_secret = _credentials(auth)
        status, data, text = private_request(
            method, endpoint, api_key, api_secret, params=params, body=payload
        )
        if status == 200 and isinstance(data, dict) and _is_ok(data):
            return data
        return {"rc": status, "mc": error_message(data, status, text), "result": None}
    except Exception as e:
        logger.exception("XT request error")
        return {"rc": -1, "mc": str(e), "result": None}


def _list_result(data: Any) -> list[dict[str, Any]]:
    result = _result(data)
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        items = result.get("items")
        if isinstance(items, list):
            return items
    return []


def _order_book_rows(auth: str | None) -> list[dict[str, Any]]:
    """Read open spot orders from XT."""
    api_key, api_secret = _credentials(auth)
    status, data, text = private_request(
        "GET",
        "/v4/open-order",
        api_key,
        api_secret,
        params={"bizType": "SPOT", "limit": OPEN_ORDERS_LIMIT},
    )
    if status != 200 or not _is_ok(data):
        raise _failure(status, data, text)
    rows = _list_result(data)
    out = []
    for row in rows:
        if isinstance(row, dict):
            row["_kind"] = "spot"
            out.append(row)
    return out


def _futures_open_rows(auth: str | None) -> list[dict[str, Any]]:
    """Read open USDT-M futures orders from XT."""
    api_key, api_secret = _credentials(auth)
    status, data, text = private_request(
        "POST",
        "/future/trade/v1/order/list-open-order",
        api_key,
        api_secret,
        body={},
    )
    if status != 200 or not _is_ok(data):
        raise _failure(status, data, text)
    rows = _list_result(data)
    out = []
    for row in rows:
        if isinstance(row, dict):
            row["_kind"] = "futures"
            out.append(row)
    return out


def _history_rows(auth: str | None) -> list[dict[str, Any]]:
    """Read recent spot order history from XT."""
    api_key, api_secret = _credentials(auth)
    status, data, text = private_request(
        "GET",
        "/v4/history-order",
        api_key,
        api_secret,
        params={"bizType": "SPOT", "limit": HISTORY_ORDERS_LIMIT},
    )
    if status != 200 or not _is_ok(data):
        raise _failure(status, data, text)
    rows = _list_result(data)
    out = []
    for row in rows:
        if isinstance(row, dict):
            row["_kind"] = "spot"
            out.append(row)
    return out


def _futures_history_rows(auth: str | None) -> list[dict[str, Any]]:
    """Read recent USDT-M futures order history from XT."""
    api_key, api_secret = _credentials(auth)
    attempts = [
        {"params": {"limit": HISTORY_ORDERS_LIMIT}},
        {"params": {"page": 1, "size": HISTORY_ORDERS_LIMIT}},
        {"params": {}},
    ]
    status = 0
    data: Any = None
    text = ""
    for attempt in attempts:
        status, data, text = private_request(
            "GET",
            "/future/trade/v1/order/list-history",
            api_key,
            api_secret,
            params=attempt["params"],
        )
        if status == 200 and _is_ok(data):
            break
    if status != 200 or not _is_ok(data):
        raise _failure(status, data, text)
    rows = _list_result(data)
    out = []
    for row in rows:
        if isinstance(row, dict):
            row["_kind"] = "futures"
            out.append(row)
    return out


def _futures_plan_rows(auth: str | None) -> list[dict[str, Any]]:
    """Read open XT futures trigger/plan orders (best-effort)."""
    api_key, api_secret = _credentials(auth)
    out: list[dict[str, Any]] = []
    for state in ("NOT_TRIGGERED", "TRIGGERING"):
        status, data, _text = private_request(
            "GET",
            "/future/trade/v1/entrust/plan-list",
            api_key,
            api_secret,
            params={"state": state, "page": 1, "size": OPEN_ORDERS_LIMIT},
        )
        if status != 200 or not _is_ok(data):
            continue
        for row in _list_result(data):
            if not isinstance(row, dict):
                continue
            row["_kind"] = "futures_plan"
            out.append(row)
    return out


def get_order_book(auth: str | None) -> list[dict[str, Any]]:
    """Return open and recent XT spot/futures orders. Raises when spot read fails."""
    rows = _order_book_rows(auth) + _history_rows(auth)
    try:
        rows.extend(_futures_open_rows(auth))
        rows.extend(_futures_history_rows(auth))
        rows.extend(_futures_plan_rows(auth))
    except Exception as e:
        logger.warning(f"XT futures orderbook fetch skipped: {e}")

    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for row in rows:
        orderid = str(row.get("orderId") or row.get("id") or "")
        key = f"{row.get('_kind','')}:{orderid}" if orderid else ""
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        deduped.append(row)
    return deduped


def get_trade_book(auth: str | None) -> list[dict[str, Any]]:
    """Return recent XT spot/futures trades. Raises when the spot read fails."""
    api_key, api_secret = _credentials(auth)
    status, data, text = private_request(
        "GET",
        "/v4/trade",
        api_key,
        api_secret,
        params={"bizType": "SPOT", "limit": TRADES_LIMIT},
    )
    if status != 200 or not _is_ok(data):
        raise _failure(status, data, text)
    rows = _list_result(data)
    out = []
    for row in rows:
        if isinstance(row, dict):
            row["_kind"] = "spot"
            out.append(row)

    try:
        f_status, f_data, f_text = private_request(
            "GET",
            "/future/trade/v1/order/trade-list",
            api_key,
            api_secret,
            params={"page": 1, "size": TRADES_LIMIT},
        )
        if f_status == 200 and _is_ok(f_data):
            for row in _list_result(f_data):
                row["_kind"] = "futures"
                out.append(row)
        else:
            logger.warning(f"XT futures tradebook fetch skipped: {error_message(f_data, f_status, f_text)}")
    except Exception as e:
        logger.warning(f"XT futures tradebook fetch skipped: {e}")

    return out


def get_positions(auth: str | None) -> list[dict[str, Any]]:
    """Return XT USDT-M futures positions. Raises when the read fails."""
    api_key, api_secret = _credentials(auth)
    status, data, text = private_request(
        "GET",
        "/future/user/v1/position",
        api_key,
        api_secret,
    )
    if status != 200 or not _is_ok(data):
        raise _failure(status, data, text)
    rows = _list_result(data)
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        # Keep only non-flat positions.
        qty = row.get("positionSize") or row.get("qty") or row.get("size") or 0
        try:
            if float(qty) == 0:
                continue
        except (TypeError, ValueError):
            pass
        row["_kind"] = "futures"
        out.append(row)
    return out


def get_holdings(auth: str | None) -> list[dict[str, Any]]:
    """Return XT spot balances. Raises when the read fails."""
    api_key, api_secret = _credentials(auth)
    status, data, text = private_request("GET", "/v4/balances", api_key, api_secret)
    if status != 200 or not _is_ok(data):
        raise _failure(status, data, text)
    result = _result(data)
    if isinstance(result, dict):
        assets = result.get("assets")
        if isinstance(assets, list):
            return [row for row in assets if isinstance(row, dict)]
    if isinstance(result, list):
        return [row for row in result if isinstance(row, dict)]
    return []


def get_open_position(tradingsymbol: str, exchange: str, producttype: str, auth: str | None) -> str:
    """Return net XT futures position size for a symbol (0 for spot/unknown)."""
    if str(exchange).upper() != "CRYPTO":
        return "0"
    try:
        info = resolve_instrument(tradingsymbol, exchange)
    except Exception:
        return "0"
    if getattr(info, "instrumenttype", "") != PERPFUT:
        return "0"
    try:
        for pos in get_positions(auth):
            if str(pos.get("symbol") or "") != str(info.brsymbol):
                continue
            qty = float(pos.get("positionSize") or 0)
            side = str(pos.get("positionSide") or "").upper()
            if side == "SHORT":
                qty = -abs(qty)
            return str(qty)
    except Exception as e:
        logger.warning(f"XT open position lookup failed for {tradingsymbol}: {e}")
    return "0"


def _set_futures_leverage(symbol: str, leverage: str, position_side: str, auth: str | None) -> None:
    """Set XT USDT-M leverage before placing a futures order."""
    api_key, api_secret = _credentials(auth)
    payload = {
        "symbol": symbol,
        "leverage": int(float(leverage)),
        "positionSide": position_side,
    }
    status, data, text = private_request(
        "POST",
        "/future/user/v1/position/adjust-leverage",
        api_key,
        api_secret,
        body=payload,
    )
    if status == 200 and _is_ok(data):
        return
    raise XTError(error_message(data, status, text), status)


def _find_futures_order_id_by_client(api_key: str, api_secret: str, symbol: str, client_order_id: str) -> str:
    if not client_order_id:
        return ""
    try:
        status, data, _text = private_request(
            "GET",
            "/future/trade/v1/order/list-open-order",
            api_key,
            api_secret,
            params={"symbol": symbol},
        )
        if status != 200 or not _is_ok(data):
            status, data, _text = private_request(
                "POST",
                "/future/trade/v1/order/list-open-order",
                api_key,
                api_secret,
                body={"symbol": symbol},
            )
        if status == 200 and _is_ok(data):
            for row in _list_result(data):
                if not isinstance(row, dict):
                    continue
                if str(row.get("clientOrderId") or "") == client_order_id:
                    return str(row.get("orderId") or row.get("id") or "")
    except Exception as e:
        logger.warning(f"XT futures order-id lookup by clientOrderId failed: {e}")
    return ""


def _find_futures_plan_id_by_client(api_key: str, api_secret: str, client_order_id: str) -> str:
    if not client_order_id:
        return ""
    for state in ("NOT_TRIGGERED", "TRIGGERING", "HISTORY"):
        try:
            status, data, _text = private_request(
                "GET",
                "/future/trade/v1/entrust/plan-list",
                api_key,
                api_secret,
                params={"state": state, "page": 1, "size": 20},
            )
            if status != 200 or not _is_ok(data):
                continue
            for row in _list_result(data):
                if not isinstance(row, dict):
                    continue
                if str(row.get("clientOrderId") or "") == client_order_id:
                    return str(row.get("entrustId") or row.get("orderId") or row.get("id") or "")
        except Exception:
            continue
    return ""


def place_order_api(
    data: dict[str, Any], auth: str | None
) -> tuple[_Resp, dict[str, Any], str | None]:
    """Place a spot or futures order on XT.com. Returns (response, response_data, orderid)."""
    try:
        info = resolve_instrument(data["symbol"], data["exchange"])
        api_key, api_secret = _credentials(auth)

        if getattr(info, "instrumenttype", "") == PERPFUT:
            leverage = str(data.get("leverage", "")).strip()
            if not leverage:
                try:
                    from database.leverage_db import get_leverage

                    db_leverage = get_leverage()
                    if db_leverage and int(db_leverage) > 0:
                        leverage = str(int(db_leverage))
                except Exception as e:
                    logger.warning(f"XT leverage config read failed: {e}")
            if not leverage:
                leverage = (os.getenv("XT_DEFAULT_LEVERAGE", "") or "").strip()
            if leverage and leverage != "0":
                try:
                    action = str(data.get("action", "")).upper()
                    position_side = str(data.get("position_side") or ("LONG" if action == "BUY" else "SHORT")).upper()
                    _set_futures_leverage(str(info.brsymbol), leverage, position_side, auth)
                except Exception as e:
                    logger.error(f"XT leverage set failed: {e}")
                    return _Resp(400), {"status": "error", "message": f"Could not set XT leverage: {e}"}, None

            pricetype = str(data.get("pricetype", "")).upper()
            if pricetype in FUTURES_TRIGGER_TYPES:
                payload = build_futures_trigger_order(data, info)
                status, resp, text = private_request(
                    "POST", "/future/trade/v1/entrust/create-plan", api_key, api_secret, body=payload
                )
                if status == 200 and _is_ok(resp):
                    result = _result(resp) or {}
                    raw_id = ""
                    if isinstance(result, dict):
                        raw_id = str(result.get("entrustId") or result.get("orderId") or result.get("id") or "")
                    elif isinstance(result, (str, int)):
                        raw_id = str(result)
                    if not raw_id:
                        raw_id = _find_futures_plan_id_by_client(api_key, api_secret, str(payload.get("clientOrderId") or ""))
                    if not raw_id:
                        return (
                            _Resp(502),
                            {"status": "error", "message": "XT.com accepted the trigger order but returned no order ID"},
                            None,
                        )
                    orderid = f"trigger::{info.brsymbol}::{raw_id}"
                    return _Resp(200), {"status": "success", "orderid": orderid}, orderid
                reason = error_message(resp, status, text)
                logger.error(f"XT futures trigger order refused: {reason}")
                error_status = status if status and status != 200 else 400
                return _Resp(error_status), {"status": "error", "message": reason}, None

            payload = build_futures_order(data, info)
            status, resp, text = private_request(
                "POST", "/future/trade/v1/order/create", api_key, api_secret, body=payload
            )
            if status == 200 and _is_ok(resp):
                result = _result(resp) or {}
                raw_id = ""
                if isinstance(result, dict):
                    raw_id = str(result.get("orderId") or result.get("id") or "")
                elif isinstance(result, (str, int)):
                    raw_id = str(result)
                if not raw_id:
                    raw_id = _find_futures_order_id_by_client(api_key, api_secret, str(info.brsymbol), str(payload.get("clientOrderId") or ""))
                if not raw_id:
                    return (
                        _Resp(502),
                        {"status": "error", "message": "XT.com accepted the order but returned no order ID"},
                        None,
                    )
                # Futures cancel needs symbol; encode it into the returned orderid.
                orderid = f"{info.brsymbol}::{raw_id}"
                return _Resp(200), {"status": "success", "orderid": orderid}, orderid
            reason = error_message(resp, status, text)
            logger.error(f"XT futures place order refused: {reason}")
            error_status = status if status and status != 200 else 400
            return _Resp(error_status), {"status": "error", "message": reason}, None

        payload = build_spot_order(data, info)
        status, resp, text = private_request("POST", "/v4/order", api_key, api_secret, body=payload)
        if status == 200 and _is_ok(resp):
            result = _result(resp) or {}
            orderid = str(result.get("orderId") or "")
            if not orderid and isinstance(result, (str, int)):
                orderid = str(result)
            if not orderid:
                # Fallback: locate by clientOrderId.
                client_id = str(payload.get("clientOrderId") or "")
                if client_id:
                    try:
                        s2, d2, _t2 = private_request("GET", "/v4/open-order", api_key, api_secret, params={"bizType": "SPOT", "limit": 20})
                        if s2 == 200 and _is_ok(d2):
                            for row in _list_result(d2):
                                if isinstance(row, dict) and str(row.get("clientOrderId") or "") == client_id:
                                    orderid = str(row.get("orderId") or "")
                                    break
                    except Exception as e:
                        logger.warning(f"XT spot order-id lookup by clientOrderId failed: {e}")
            if not orderid:
                return (
                    _Resp(502),
                    {"status": "error", "message": "XT.com accepted the order but returned no order ID"},
                    None,
                )
            response_data = {"status": "success", "orderid": orderid}
            return _Resp(200), response_data, orderid
        reason = error_message(resp, status, text)
        logger.error(f"XT place order refused: {reason}")
        error_status = status if status and status != 200 else 400
        return _Resp(error_status), {"status": "error", "message": reason}, None
    except OrderRefused as e:
        logger.error(f"XT order refused: {e}")
        return _Resp(400), {"status": "error", "message": str(e)}, None
    except XTError as e:
        logger.error(f"XT place order error: {e}")
        return _Resp(e.status_code or 500), {"status": "error", "message": str(e)}, None
    except Exception as e:
        logger.exception("XT place order error")
        return _Resp(500), {"status": "error", "message": str(e)}, None


def place_smartorder_api(
    data: dict[str, Any], auth: str | None
) -> tuple[_Resp, dict[str, Any], str | None]:
    """Refuse smart orders: XT position-aware smart orders are not supported."""
    message = "Smart orders are not supported for XT.com in this integration. Use a normal place order instead."
    logger.error(f"XT smart order refused: {message}")
    return _Resp(400), {"status": "error", "message": message}, None


def modify_order(data: dict[str, Any], auth: str | None) -> tuple[dict[str, Any], int]:
    """XT order modify is not supported in this integration."""
    return (
        {
            "status": "error",
            "message": "Order modification is not supported for XT.com in this integration.",
        },
        400,
    )


def cancel_order(orderid: str, auth: str | None) -> tuple[dict[str, Any], int]:
    """Cancel an XT spot or futures order."""
    try:
        api_key, api_secret = _credentials(auth)
        raw = str(orderid)
        if raw.startswith("trigger::"):
            # trigger::<symbol>::<entrustId>
            parts = raw.split("::", 2)
            real_id = parts[2] if len(parts) == 3 else parts[-1]
            try:
                order_id_val: Any = int(real_id)
            except (TypeError, ValueError):
                order_id_val = real_id
            status, resp, text = private_request(
                "POST",
                "/future/trade/v1/entrust/cancel-plan",
                api_key,
                api_secret,
                body={"entrustId": order_id_val},
            )
        elif "::" in raw:
            _symbol, real_id = raw.split("::", 1)
            try:
                order_id_val: Any = int(real_id)
            except (TypeError, ValueError):
                order_id_val = real_id
            status, resp, text = private_request(
                "POST",
                "/future/trade/v1/order/cancel",
                api_key,
                api_secret,
                body={"orderId": order_id_val},
            )
            if status == 200 and _is_ok(resp):
                return {"status": "success", "orderid": raw}, 200
            reason = error_message(resp, status, text)
            error_status = status if status and status != 200 else 400
            return {"status": "error", "message": reason, "orderid": raw}, error_status

        # Raw id: may be a futures order without composite symbol. Try to resolve.
        try:
            for row in _futures_open_rows(auth):
                fid = str(row.get("orderId") or row.get("id") or "")
                if fid == raw:
                    symbol = str(row.get("symbol") or "")
                    if symbol:
                        return cancel_order(f"{symbol}::{raw}", auth)
        except Exception as e:
            logger.warning(f"XT futures cancel lookup skipped: {e}")

        path = f"/v4/order/{raw}"
        status, resp, text = private_request("DELETE", path, api_key, api_secret)
        if status == 200 and _is_ok(resp):
            return {"status": "success", "orderid": raw}, 200
        # Fallback: some XT spot deployments expect orderId as query param.
        status2, resp2, text2 = private_request(
            "DELETE", "/v4/order", api_key, api_secret, params={"orderId": raw}
        )
        if status2 == 200 and _is_ok(resp2):
            return {"status": "success", "orderid": raw}, 200
        reason = error_message(resp, status, text)
        error_status = status if status and status != 200 else 400
        return {"status": "error", "message": reason, "orderid": raw}, error_status
    except XTError as e:
        return {"status": "error", "message": str(e), "orderid": str(orderid)}, e.status_code or 500
    except Exception as e:
        logger.exception("XT cancel order error")
        return {"status": "error", "message": str(e), "orderid": str(orderid)}, 500


def cancel_all_orders_api(
    data: dict[str, Any], auth: str | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Cancel all open spot/futures orders. Returns (canceled, failed)."""
    canceled: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    spot_orders: list[dict[str, Any]] = []
    futures_orders: list[dict[str, Any]] = []
    try:
        spot_orders = _order_book_rows(auth)
    except Exception as e:
        logger.exception("XT cancel-all: could not read open spot orders")
        return canceled, [{"orderid": "", "message": f"Could not read open orders: {e}"}]

    try:
        futures_orders = _futures_open_rows(auth)
    except Exception as e:
        logger.warning(f"XT cancel-all: futures open orders skipped: {e}")

    # Futures: prefer native cancel-all endpoint.
    if futures_orders:
        api_key, api_secret = _credentials(auth)
        status, resp, text = private_request(
            "POST",
            "/future/trade/v1/order/cancel-all",
            api_key,
            api_secret,
            body={"symbol": ""},
        )
        if status == 200 and _is_ok(resp):
            for order in futures_orders:
                raw_id = str(order.get("orderId") or order.get("id") or "")
                symbol = str(order.get("symbol") or "")
                orderid = f"{symbol}::{raw_id}" if symbol and raw_id else raw_id
                if orderid:
                    canceled.append({"orderid": orderid})
        else:
            logger.warning(f"XT futures cancel-all endpoint failed, falling back to per-order: {error_message(resp, status, text)}")
            for order in futures_orders:
                raw_id = str(order.get("orderId") or order.get("id") or "")
                if not raw_id:
                    continue
                symbol = str(order.get("symbol") or "")
                orderid = f"{symbol}::{raw_id}" if symbol else raw_id
                result, st = cancel_order(orderid, auth)
                if st == 200:
                    canceled.append({"orderid": orderid})
                else:
                    failed.append({"orderid": orderid, "message": result.get("message", "Cancel failed")})

    # Best-effort: cancel trigger/plan orders too.
    try:
        for order in _futures_plan_rows(auth):
            raw_id = str(order.get("entrustId") or order.get("orderId") or order.get("id") or "")
            if not raw_id:
                continue
            symbol = str(order.get("symbol") or "")
            orderid = f"trigger::{symbol}::{raw_id}" if symbol else f"trigger::::{raw_id}"
            result, st = cancel_order(orderid, auth)
            if st == 200:
                canceled.append({"orderid": orderid})
            else:
                failed.append({"orderid": orderid, "message": result.get("message", "Cancel failed")})
    except Exception as e:
        logger.warning(f"XT cancel-all: trigger plan orders skipped: {e}")

    for order in spot_orders:
        raw_id = str(order.get("orderId") or order.get("id") or "")
        if not raw_id:
            continue
        result, status = cancel_order(raw_id, auth)
        if status == 200:
            canceled.append({"orderid": raw_id})
        else:
            failed.append({"orderid": raw_id, "message": result.get("message", "Cancel failed")})
    return canceled, failed


def close_all_positions(api_key: str | None, auth: str | None) -> tuple[dict[str, Any], int]:
    """Close open XT USDT-M futures positions."""
    try:
        positions = get_positions(auth)
    except Exception as e:
        logger.exception("XT close-all: could not read positions")
        return {"status": "error", "message": f"Could not read positions: {e}"}, 500

    if not positions:
        return {"status": "success", "message": "No open XT.com futures positions to close."}, 200

    api_key_value, api_secret = _credentials(auth)

    # Prefer native close-all endpoint.
    status, resp, text = private_request(
        "POST",
        "/future/user/v1/position/close-all",
        api_key_value,
        api_secret,
        body={},
    )
    if status == 200 and _is_ok(resp):
        return {
            "status": "success",
            "message": f"Closed {len(positions)} XT.com futures position(s).",
            "closed": [{"symbol": str(p.get('symbol') or ''), "quantity": p.get('positionSize')} for p in positions],
        }, 200
    logger.warning(f"XT native close-all failed, falling back to per-position close: {error_message(resp, status, text)}")

    closed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for pos in positions:
        symbol = str(pos.get("symbol") or "")
        if not symbol:
            continue
        qty_raw = pos.get("positionSize") or pos.get("qty") or pos.get("size") or 0
        try:
            qty = float(qty_raw)
        except (TypeError, ValueError):
            qty = 0.0
        if qty == 0:
            continue

        position_side = str(pos.get("positionSide") or "").upper()
        if position_side == "LONG":
            side = "SELL"
        elif position_side == "SHORT":
            side = "BUY"
        else:
            side = "SELL" if qty > 0 else "BUY"
            position_side = "LONG" if qty > 0 else "SHORT"

        close_qty = abs(qty)
        payload = {
            "symbol": symbol,
            "orderSide": side,
            "orderType": "MARKET",
            "origQty": int(close_qty) if close_qty == int(close_qty) else close_qty,
            "positionSide": position_side,
            "timeInForce": "IOC",
        }
        status, resp, text = private_request(
            "POST", "/future/trade/v1/order/create", api_key_value, api_secret, body=payload
        )
        if status == 200 and _is_ok(resp):
            result = _result(resp) or {}
            oid = str(result.get("orderId") or result.get("id") or "")
            closed.append({"symbol": symbol, "orderid": oid, "quantity": abs(qty)})
        else:
            failed.append(
                {
                    "symbol": symbol,
                    "quantity": abs(qty),
                    "message": error_message(resp, status, text),
                }
            )

    if failed:
        return {
            "status": "error",
            "message": f"Closed {len(closed)} position(s), {len(failed)} failed.",
            "closed": closed,
            "failed": failed,
        }, 207 if closed else 500

    if not closed:
        return {
            "status": "error",
            "message": "No XT.com futures positions could be closed.",
            "failed": failed,
        }, 500

    return {"status": "success", "message": f"Closed {len(closed)} XT.com futures position(s).", "closed": closed}, 200
