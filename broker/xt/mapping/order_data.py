from typing import Any

from database.token_db import get_oa_symbol, get_symbol_info
from utils.logging import get_logger

logger = get_logger(__name__)


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _fmt_time(value: Any) -> str:
    if value is None or value == "":
        return ""
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return str(value)
    # XT timestamps are usually ms.
    if ts > 10_000_000_000:
        ts = ts / 1000.0
    try:
        return __import__("datetime").datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(value)


def _status(state: Any) -> str:
    s = str(state or "").upper()
    if s in {"NEW", "PARTIALLY_NEW", "NOT_TRIGGERED", "TRIGGERING", "UNFINISHED"}:
        return "open"
    if s == "PARTIALLY_FILLED":
        return "open"
    if s in {"FILLED", "TRIGGERED"}:
        return "complete"
    if s in {"CANCELED", "CANCELLED", "PARTIALLY_CANCELED", "USER_REVOCATION", "PLATFORM_REVOCATION"}:
        return "cancelled"
    if s == "REJECTED":
        return "rejected"
    if s == "EXPIRED":
        return "cancelled"
    return s.lower() or "unknown"


def _order_type(value: Any) -> str:
    v = str(value or "").upper()
    if v in {"LIMIT", "MARKET"}:
        return v
    return v or "LIMIT"


def _oa_symbol(br_symbol: str, kind: str) -> str:
    oa = get_oa_symbol(br_symbol, "CRYPTO")
    if oa:
        # brsymbol collides for spot/futures (same btc_usdt). Prefer by kind.
        if kind == "futures" and not str(oa).endswith("FUT"):
            return str(br_symbol).replace("-", "_").upper().replace("_USDT", "USDFUT").replace("USDT", "USDFUT")
        if kind == "spot" and str(oa).endswith("FUT"):
            return str(br_symbol).replace("-", "_").upper()
        return oa
    base = str(br_symbol).replace("-", "_").upper()
    if kind == "futures":
        if base.endswith("_USDT"):
            return base.replace("_USDT", "USDFUT")
        if base.endswith("USDT"):
            return base[:-4] + "USDFUT"
        return base + "FUT"
    return base.replace("_", "")


def map_order_data(order_data: Any) -> list[dict[str, Any]]:
    """Normalise XT order dicts to OpenAlgo internal format."""
    try:
        if order_data is None:
            return []
        if isinstance(order_data, str):
            logger.error(f"Received string instead of order list: {order_data[:200]}")
            return []
        if not isinstance(order_data, list):
            logger.warning(f"Expected list, got {type(order_data)}")
            return []

        for order in order_data:
            if not isinstance(order, dict):
                continue
            kind = str(order.get("_kind") or "spot")
            br_symbol = str(order.get("symbol", "") or "")
            symbol_kind = "futures" if kind in {"futures", "futures_plan"} else "spot"
            oa_symbol = _oa_symbol(br_symbol, symbol_kind)
            lot_size = 1.0
            if kind in {"futures", "futures_plan"}:
                sym_info = get_symbol_info(oa_symbol, "CRYPTO")
                if sym_info and getattr(sym_info, "contract_value", None) is not None:
                    try:
                        lot_size = float(sym_info.contract_value)
                    except (TypeError, ValueError):
                        lot_size = 1.0
            raw_id = str(order.get("orderId") or order.get("entrustId") or order.get("id") or "")
            if kind == "futures_plan" and raw_id and not raw_id.startswith("trigger::"):
                raw_id = f"trigger::{br_symbol}::{raw_id}"
            order["orderId"] = raw_id
            order["tradingSymbol"] = oa_symbol
            order["exchangeSegment"] = "CRYPTO"
            order["productType"] = "NRML" if kind in {"futures", "futures_plan"} else "CNC"
            side = order.get("orderSide") or order.get("side") or ""
            order["transactionType"] = str(side).upper()
            order["orderType"] = _order_type(order.get("orderType") or order.get("type") or order.get("entrustType"))
            order["orderStatus"] = _status(order.get("state") or order.get("status"))
            qty = order.get("origQty")
            if qty is None:
                qty = order.get("quantity")
            order["quantity"] = _num(qty, 0) * (lot_size if lot_size > 0 else 1.0)
            order["price"] = _num(order.get("price"), 0.0)
            order["triggerPrice"] = _num(order.get("triggerPrice") or order.get("stopPrice"), 0.0)
            order["updateTime"] = _fmt_time(
                order.get("updateTime") or order.get("createdTime") or order.get("time") or ""
            )
            avg = order.get("avgPrice")
            if avg is None:
                avg = order.get("avgDealPrice")
            order["averagePrice"] = _num(avg, 0.0)
            filled = order.get("dealQty")
            if filled is None:
                filled = order.get("executedQty")
            order["filledQty"] = _num(filled, 0.0) * (lot_size if lot_size > 0 else 1.0)
        return [o for o in order_data if isinstance(o, dict)]
    except Exception:
        logger.exception("Exception in map_order_data")
        return []


def calculate_order_statistics(order_data: Any) -> dict[str, int]:
    try:
        total_buy_orders = total_sell_orders = 0
        total_completed_orders = total_open_orders = total_rejected_orders = 0
        if not order_data or not isinstance(order_data, list):
            return {
                "total_buy_orders": 0,
                "total_sell_orders": 0,
                "total_completed_orders": 0,
                "total_open_orders": 0,
                "total_rejected_orders": 0,
            }
        for order in order_data:
            if not isinstance(order, dict):
                continue
            if order.get("transactionType") == "BUY":
                total_buy_orders += 1
            elif order.get("transactionType") == "SELL":
                total_sell_orders += 1
            status = str(order.get("orderStatus", "")).lower()
            if status in ("complete", "completed", "filled"):
                total_completed_orders += 1
                order["orderStatus"] = "complete"
            elif status in ("open", "pending", "trigger pending"):
                total_open_orders += 1
                order["orderStatus"] = "open"
            elif status == "rejected":
                total_rejected_orders += 1
                order["orderStatus"] = "rejected"
            elif status == "cancelled":
                order["orderStatus"] = "cancelled"
        return {
            "total_buy_orders": total_buy_orders,
            "total_sell_orders": total_sell_orders,
            "total_completed_orders": total_completed_orders,
            "total_open_orders": total_open_orders,
            "total_rejected_orders": total_rejected_orders,
        }
    except Exception:
        logger.exception("Exception in calculate_order_statistics")
        return {
            "total_buy_orders": 0,
            "total_sell_orders": 0,
            "total_completed_orders": 0,
            "total_open_orders": 0,
            "total_rejected_orders": 0,
        }


def transform_order_data(orders: Any) -> list[dict[str, Any]]:
    try:
        if orders is None:
            return []
        if isinstance(orders, dict):
            orders = [orders]
        if not isinstance(orders, list):
            return []
        transformed: list[dict[str, Any]] = []
        for order in orders:
            if not isinstance(order, dict):
                continue
            transformed.append(
                {
                    "symbol": order.get("tradingSymbol", ""),
                    "exchange": order.get("exchangeSegment", ""),
                    "action": order.get("transactionType", ""),
                    "quantity": order.get("quantity", 0),
                    "price": order.get("price", 0.0),
                    "trigger_price": order.get("triggerPrice", 0.0),
                    "pricetype": order.get("orderType", ""),
                    "product": order.get("productType", ""),
                    "orderid": order.get("orderId", ""),
                    "order_status": order.get("orderStatus", ""),
                    "timestamp": order.get("updateTime", ""),
                }
            )
        return transformed
    except Exception:
        logger.exception("Exception in transform_order_data")
        return []


def map_trade_data(trade_data: Any) -> list[dict[str, Any]]:
    """Normalise XT trade rows to OpenAlgo internal format."""
    try:
        if trade_data is None:
            return []
        if isinstance(trade_data, str):
            return []
        if not isinstance(trade_data, list):
            return []
        for trade in trade_data:
            if not isinstance(trade, dict):
                continue
            kind = str(trade.get("_kind") or "spot")
            br_symbol = str(trade.get("symbol", "") or "")
            oa_symbol = _oa_symbol(br_symbol, kind)
            lot_size = 1.0
            if kind in {"futures", "futures_plan"}:
                sym_info = get_symbol_info(oa_symbol, "CRYPTO")
                if sym_info and getattr(sym_info, "contract_value", None) is not None:
                    try:
                        lot_size = float(sym_info.contract_value)
                    except (TypeError, ValueError):
                        lot_size = 1.0
            trade["tradingSymbol"] = oa_symbol
            trade["exchangeSegment"] = "CRYPTO"
            trade["productType"] = "NRML" if kind == "futures" else "CNC"
            trade["transactionType"] = str(
                trade.get("orderSide") or trade.get("side") or ""
            ).upper()
            trade["orderId"] = str(trade.get("orderId") or "")
            trade["fillId"] = str(trade.get("tradeId") or trade.get("id") or "")
            trade["fillTime"] = _fmt_time(trade.get("time") or trade.get("timestamp") or "")
            trade["fillPrice"] = _num(trade.get("price") or trade.get("dealPrice"), 0.0)
            qty = _num(trade.get("quantity") or trade.get("qty") or trade.get("dealQty"), 0.0)
            trade["fillQuantity"] = qty * lot_size if lot_size and lot_size > 0 else qty
            trade["lot_size"] = lot_size
        return [t for t in trade_data if isinstance(t, dict)]
    except Exception:
        logger.exception("Exception in map_trade_data")
        return []


def transform_tradebook_data(tradebook_data: Any) -> list[dict[str, Any]]:
    try:
        if not tradebook_data or not isinstance(tradebook_data, list):
            return []
        transformed: list[dict[str, Any]] = []
        for trade in tradebook_data:
            if not isinstance(trade, dict):
                continue
            qty = trade.get("fillQuantity", 0)
            price = trade.get("fillPrice", 0.0)
            transformed.append(
                {
                    "symbol": trade.get("tradingSymbol", ""),
                    "exchange": trade.get("exchangeSegment", ""),
                    "product": trade.get("productType", ""),
                    "action": trade.get("transactionType", ""),
                    "quantity": qty,
                    "average_price": price,
                    "trade_value": _num(qty) * _num(price),
                    "orderid": trade.get("orderId", ""),
                    "timestamp": trade.get("fillTime", ""),
                }
            )
        return transformed
    except Exception:
        logger.exception("Exception in transform_tradebook_data")
        return []


def map_position_data(position_data: Any) -> list[dict[str, Any]]:
    """Normalise XT futures positions to OpenAlgo internal format."""
    if not position_data:
        return []
    if not isinstance(position_data, list):
        return []
    out = []
    for p in position_data:
        if not isinstance(p, dict):
            continue
        br_symbol = str(p.get("symbol") or "")
        kind = str(p.get("_kind") or "futures")
        oa_symbol = _oa_symbol(br_symbol, kind)
        qty = _num(p.get("positionSize") or p.get("qty") or p.get("size"), 0.0)
        side = str(p.get("positionSide") or "").upper()
        if side == "SHORT" and qty > 0:
            qty = -qty
        lot_size = 1.0
        sym_info = get_symbol_info(oa_symbol, "CRYPTO")
        if sym_info and getattr(sym_info, "contract_value", None) is not None:
            try:
                lot_size = float(sym_info.contract_value)
            except (TypeError, ValueError):
                lot_size = 1.0
        # XT futures quantities are in contracts; convert to base-asset quantity for PnL/display.
        base_qty = qty * lot_size if lot_size and lot_size > 0 else qty
        p["tradingSymbol"] = oa_symbol
        p["exchangeSegment"] = "CRYPTO"
        p["productType"] = "NRML"
        p["netQty"] = base_qty
        p["avgPrice"] = _num(p.get("entryPrice") or p.get("openPrice") or p.get("avgPrice"), 0.0)
        p["ltp"] = _num(p.get("markPrice") or p.get("lastPrice") or p.get("ltp"), 0.0)
        p["pnl"] = _num(p.get("unrealizedProfit") or p.get("floatingPL") or p.get("pnl"), 0.0)
        p["lot_size"] = lot_size
        p["multiplier"] = 1
        out.append(p)
    return out


def transform_positions_data(positions_data: Any) -> list[dict[str, Any]]:
    if not positions_data or not isinstance(positions_data, list):
        return []
    transformed: list[dict[str, Any]] = []
    for p in positions_data:
        if not isinstance(p, dict):
            continue
        transformed.append(
            {
                "symbol": p.get("tradingSymbol", ""),
                "exchange": p.get("exchangeSegment", "CRYPTO"),
                "product": p.get("productType", "CNC"),
                "quantity": p.get("netQty", 0),
                "average_price": p.get("avgPrice", 0.0),
                "ltp": p.get("ltp", 0.0),
                "pnl": p.get("pnl", 0.0),
            }
        )
    return transformed


def map_portfolio_data(portfolio_data: Any) -> list[dict[str, Any]]:
    """Map XT balance rows to OpenAlgo holdings-like rows."""
    if not portfolio_data or not isinstance(portfolio_data, list):
        return []
    mapped: list[dict[str, Any]] = []
    for row in portfolio_data:
        if not isinstance(row, dict):
            continue
        currency = str(row.get("currency") or row.get("coin") or "").upper()
        if not currency:
            continue
        total = _num(row.get("totalAmount") or row.get("total"), 0.0)
        available = _num(row.get("availableAmount") or row.get("available"), 0.0)
        if total <= 0 and available <= 0:
            continue
        symbol = f"{currency}USDT"
        mapped.append(
            {
                "tradingsymbol": symbol,
                "exchange": "CRYPTO",
                "quantity": total,
                "product": "CNC",
                "pnl": 0.0,
                "pnlpercent": 0.0,
                "currency": currency,
                "available": available,
            }
        )
    return mapped


def calculate_portfolio_statistics(holdings_data: Any) -> dict[str, float]:
    totalholdingvalue = 0.0
    totalinvvalue = 0.0
    totalprofitandloss = 0.0
    totalpnlpercentage = 0.0
    if not holdings_data:
        return {
            "totalholdingvalue": totalholdingvalue,
            "totalinvvalue": totalinvvalue,
            "totalprofitandloss": totalprofitandloss,
            "totalpnlpercentage": totalpnlpercentage,
        }
    for h in holdings_data:
        if not isinstance(h, dict):
            continue
        totalholdingvalue += _num(h.get("totalholdingvalue"), 0.0)
        totalinvvalue += _num(h.get("totalinvvalue"), 0.0)
        totalprofitandloss += _num(h.get("pnl"), 0.0)
    if totalinvvalue:
        totalpnlpercentage = (totalprofitandloss / totalinvvalue) * 100
    return {
        "totalholdingvalue": totalholdingvalue,
        "totalinvvalue": totalinvvalue,
        "totalprofitandloss": totalprofitandloss,
        "totalpnlpercentage": totalpnlpercentage,
    }


def transform_holdings_data(holdings_data: Any) -> list[dict[str, Any]]:
    if not holdings_data or not isinstance(holdings_data, list):
        return []
    transformed: list[dict[str, Any]] = []
    for h in holdings_data:
        if not isinstance(h, dict):
            continue
        transformed.append(
            {
                "symbol": h.get("tradingsymbol", ""),
                "exchange": h.get("exchange", "CRYPTO"),
                "quantity": h.get("quantity", 0),
                "product": h.get("product", "CNC"),
                "pnl": h.get("pnl", 0.0),
                "pnlpercent": h.get("pnlpercent", 0.0),
            }
        )
    return transformed
