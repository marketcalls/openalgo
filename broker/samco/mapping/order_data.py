import json

from database.token_db import get_oa_symbol, get_symbol
from utils.logging import get_logger

logger = get_logger(__name__)

# Samco uses these placeholders for "no value" in string fields.
_PLACEHOLDERS = {"", "NA", "N/A", "--", "-", "None", "null"}


def _clean_text(value):
    """Return a display string, collapsing Samco's NA / -- placeholders to ''."""
    text = str(value or "").strip()
    return "" if text in _PLACEHOLDERS else text


def _to_int(value, default=0):
    """Parse a Samco quantity, which arrives as a string and may carry commas."""
    if value is None or value == "":
        return default
    try:
        if isinstance(value, str):
            value = value.replace(",", "")
        return int(float(value))
    except (ValueError, TypeError):
        return default


def _to_float(value, default=0.0):
    """Parse a Samco price, which arrives as a string and may carry commas."""
    if value is None or value == "":
        return default
    try:
        if isinstance(value, str):
            value = value.replace(",", "")
        return float(value)
    except (ValueError, TypeError):
        return default


def map_order_status(status):
    """
    Maps Samco order status to OpenAlgo standardized status.
    OpenAlgo expects: 'open', 'complete', 'cancelled', 'rejected'
    """
    status_lower = status.lower() if status else ""
    status_mapping = {
        "open": "open",
        "pending": "open",
        "ordered": "open",
        "trigger pending": "open",
        "after market order req received": "open",
        "complete": "complete",
        "completed": "complete",
        "executed": "complete",
        "filled": "complete",
        "cancelled": "cancelled",
        "canceled": "cancelled",
        "rejected": "rejected",
    }
    mapped = status_mapping.get(status_lower, status_lower)
    if mapped == status_lower and status_lower not in status_mapping:
        logger.warning(f"Unknown Samco order status: '{status}' — defaulting to '{status_lower}'")
    return mapped


def map_order_data(order_data):
    """
    Processes and modifies a list of order dictionaries based on specific conditions.

    Parameters:
    - order_data: A dictionary containing Samco order book response.

    Returns:
    - The modified order_data with updated 'tradingSymbol' and 'productCode' fields.
    """
    # Check if order_data is empty or doesn't have 'orderBookDetails' key
    if (
        not order_data
        or "orderBookDetails" not in order_data
        or order_data["orderBookDetails"] is None
    ):
        logger.debug("No data available.")
        return []

    order_data = order_data["orderBookDetails"]
    # debug, not info: the order-update poller calls this every
    # ORDER_POLL_INTERVAL seconds, so dumping the whole book floods the log.
    logger.debug(f"{order_data}")

    if order_data:
        for order in order_data:
            # Extract the symbol and exchange for the current order
            symbol = order.get("symbol", "")
            trading_symbol = order.get("tradingSymbol", "")
            exchange = order.get("exchange", "")

            # Use the get_oa_symbol function to fetch the OpenAlgo symbol from the database
            symbol_from_db = get_oa_symbol(trading_symbol, exchange)

            # Check if a symbol was found; if so, update the trading_symbol in the current order
            if symbol_from_db:
                order["tradingSymbol"] = symbol_from_db
                # Map product codes to OpenAlgo format
                product_code = order.get("productCode", "")
                if (
                    order["exchange"] == "NSE" or order["exchange"] == "BSE"
                ) and product_code == "CNC":
                    order["productCode"] = "CNC"
                elif product_code == "MIS":
                    order["productCode"] = "MIS"
                elif order["exchange"] in ["NFO", "MCX", "BFO", "CDS"] and product_code == "NRML":
                    order["productCode"] = "NRML"
            else:
                logger.info(
                    f"Symbol not found for {trading_symbol} and exchange {exchange}. Keeping original trading symbol."
                )

    return order_data


def calculate_order_statistics(order_data):
    """
    Calculates statistics from order data, including totals for buy orders, sell orders,
    completed orders, open orders, and rejected orders.

    Parameters:
    - order_data: A list of dictionaries, where each dictionary represents an order.

    Returns:
    - A dictionary containing counts of different types of orders.
    """
    total_buy_orders = total_sell_orders = 0
    total_completed_orders = total_open_orders = total_rejected_orders = 0

    if order_data:
        for order in order_data:
            # Count buy and sell orders
            if order.get("transactionType") == "BUY":
                total_buy_orders += 1
            elif order.get("transactionType") == "SELL":
                total_sell_orders += 1

            # Count orders based on their status (Samco uses different status values)
            status = order.get("orderStatus", "").lower()
            if status in ["complete", "executed"]:
                total_completed_orders += 1
            elif status in ["open", "pending", "trigger pending"]:
                total_open_orders += 1
            elif status == "rejected":
                total_rejected_orders += 1

    return {
        "total_buy_orders": total_buy_orders,
        "total_sell_orders": total_sell_orders,
        "total_completed_orders": total_completed_orders,
        "total_open_orders": total_open_orders,
        "total_rejected_orders": total_rejected_orders,
    }


def transform_order_data(orders):
    """
    Transforms Samco order data to OpenAlgo standardized format.
    """
    if isinstance(orders, dict):
        orders = [orders]

    transformed_orders = []

    for order in orders:
        if not isinstance(order, dict):
            logger.warning(
                f"Warning: Expected a dict, but found a {type(order)}. Skipping this item."
            )
            continue

        # Map Samco order type to OpenAlgo format
        # Samco converts MKT orders to L with marketProtection, so check for that
        ordertype = order.get("orderType", "")
        market_protection = order.get("marketProtection")

        if ordertype == "L" and market_protection:
            # Market order converted to Limit with market protection
            ordertype = "MARKET"
        elif ordertype == "L":
            ordertype = "LIMIT"
        elif ordertype == "MKT":
            ordertype = "MARKET"
        elif ordertype == "SL":
            ordertype = "SL"
        elif ordertype == "SL-M":
            ordertype = "SL-M"

        # Fill state. The order-update poller diffs on (order_status,
        # filled_quantity), so omitting these would hide partial fills entirely.
        # Samco reports pending qty as unfilledQuantity in the order book and
        # pendingQuantity in the order-status response; accept either.
        filled_qty = _to_int(order.get("filledQuantity"))
        pending_qty = _to_int(
            order.get("unfilledQuantity")
            if order.get("unfilledQuantity") is not None
            else order.get("pendingQuantity")
        )

        transformed_order = {
            "symbol": order.get("tradingSymbol", ""),
            "exchange": order.get("exchange", ""),
            "action": order.get("transactionType", ""),
            "quantity": order.get("totalQuanity", 0),
            "price": order.get("orderPrice", 0.0),
            "trigger_price": order.get("triggerPrice", 0.0),
            "pricetype": ordertype,
            "product": order.get("productCode", ""),
            "orderid": order.get("orderNumber", ""),
            "order_status": map_order_status(order.get("orderStatus", "")),
            "timestamp": order.get("orderTime", ""),
            "filled_quantity": filled_qty,
            "pending_quantity": pending_qty,
            # Parse each candidate before choosing: averagePrice is often the
            # placeholder "--"/"0.00" on a filled order, and a truthy placeholder
            # would shadow a usable fillPrice if the fallback ran on raw values.
            "average_price": _to_float(order.get("averagePrice"))
            or _to_float(order.get("fillPrice")),
            "rejection_reason": _clean_text(order.get("rejectionReason")),
        }

        transformed_orders.append(transformed_order)

    return transformed_orders


def map_trade_data(trade_data):
    """
    Processes and modifies a list of trade dictionaries based on specific conditions.

    Parameters:
    - trade_data: A dictionary containing Samco trade book response.

    Returns:
    - The modified trade_data with updated 'tradingSymbol' and 'productCode' fields.
    """
    # Check if 'tradeBookDetails' is None or missing
    if (
        not trade_data
        or "tradeBookDetails" not in trade_data
        or trade_data["tradeBookDetails"] is None
    ):
        logger.debug("No trade data available.")
        return []

    trade_data = trade_data["tradeBookDetails"]

    if trade_data:
        for trade in trade_data:
            symbol = trade.get("tradingSymbol", "")
            exchange = trade.get("exchange", "")

            symbol_from_db = get_oa_symbol(symbol, exchange)

            if symbol_from_db:
                trade["tradingSymbol"] = symbol_from_db
                product_code = trade.get("productCode", "")
                if (
                    trade["exchange"] == "NSE" or trade["exchange"] == "BSE"
                ) and product_code == "CNC":
                    trade["productCode"] = "CNC"
                elif product_code == "MIS":
                    trade["productCode"] = "MIS"
                elif trade["exchange"] in ["NFO", "MCX", "BFO", "CDS"] and product_code == "NRML":
                    trade["productCode"] = "NRML"
            else:
                logger.info(
                    f"Unable to find the symbol {symbol} and exchange {exchange}. Keeping original trading symbol."
                )

    return trade_data


def transform_tradebook_data(tradebook_data):
    """
    Transforms Samco tradebook data to OpenAlgo standardized format.
    """
    transformed_data = []
    for trade in tradebook_data:
        transformed_trade = {
            "symbol": trade.get("tradingSymbol", ""),
            "exchange": trade.get("exchange", ""),
            "product": trade.get("productCode", ""),
            "action": trade.get("transactionType", ""),
            "quantity": trade.get("filledQuantity", 0),
            "average_price": trade.get("tradePrice", 0.0),
            "trade_value": trade.get("orderValue", 0),
            "orderid": trade.get("orderNumber", ""),
            "timestamp": trade.get("tradeTime", ""),
        }
        transformed_data.append(transformed_trade)
    return transformed_data


def map_position_data(position_data):
    """
    Processes and modifies position data from Samco.
    """
    if (
        not position_data
        or "positionDetails" not in position_data
        or position_data["positionDetails"] is None
    ):
        logger.debug("No position data available.")
        return []

    positions = position_data["positionDetails"]

    if positions:
        for position in positions:
            symbol = position.get("tradingSymbol", "")
            exchange = position.get("exchange", "")

            symbol_from_db = get_oa_symbol(symbol, exchange)

            if symbol_from_db:
                position["tradingSymbol"] = symbol_from_db
                product_code = position.get("productCode", "")
                if (
                    position["exchange"] == "NSE" or position["exchange"] == "BSE"
                ) and product_code == "CNC":
                    position["productCode"] = "CNC"
                elif product_code == "MIS":
                    position["productCode"] = "MIS"
                elif (
                    position["exchange"] in ["NFO", "MCX", "BFO", "CDS"] and product_code == "NRML"
                ):
                    position["productCode"] = "NRML"
            else:
                logger.info(
                    f"Symbol not found for {symbol} and exchange {exchange}. Keeping original trading symbol."
                )

    return positions


def transform_positions_data(positions_data):
    """
    Transforms Samco positions data to OpenAlgo standardized format.
    Samco returns netQuantity as positive and uses transactionType to indicate direction.
    """
    transformed_data = []
    for position in positions_data:
        # Handle lastTradedPrice which may have comma formatting like "1,550.00"
        ltp = position.get("lastTradedPrice", "0")
        if isinstance(ltp, str):
            ltp = ltp.replace(",", "")

        # Use averageBuyPrice or averageSellPrice based on transaction type
        transaction_type = position.get("transactionType", "")
        if transaction_type == "SELL":
            avg_price = position.get("averageSellPrice", "0")
        else:
            avg_price = position.get("averageBuyPrice", "0")
        if isinstance(avg_price, str):
            avg_price = avg_price.replace(",", "")

        # Format average_price to 2 decimal places like Zerodha
        average_price_formatted = f"{float(avg_price) if avg_price else 0.0:.2f}"

        # Calculate total P&L (realized + unrealized) and round to 2 decimals
        realized_pnl = float(position.get("realizedGainAndLoss", 0) or 0)
        unrealized_pnl = float(position.get("unrealizedGainAndLoss", 0) or 0)
        total_pnl = round(realized_pnl + unrealized_pnl, 2)

        # Make quantity negative for SELL (short) positions
        qty = int(position.get("netQuantity", 0))
        if transaction_type == "SELL" and qty > 0:
            qty = -qty

        transformed_position = {
            "symbol": position.get("tradingSymbol", ""),
            "exchange": position.get("exchange", ""),
            "product": position.get("productCode", ""),
            "quantity": str(qty),
            "average_price": average_price_formatted,
            "ltp": round(float(ltp) if ltp else 0.0, 2),
            "pnl": total_pnl,
        }
        transformed_data.append(transformed_position)
    return transformed_data


def map_portfolio_data(portfolio_data):
    """
    Processes and modifies portfolio/holdings data from Samco.
    """
    if not portfolio_data or portfolio_data.get("status") != "Success":
        logger.debug("No portfolio data available.")
        return {}

    holdings = portfolio_data.get("holdingDetails", [])

    if holdings:
        for holding in holdings:
            symbol = holding.get("tradingSymbol", "")
            exchange = holding.get("exchange", "NSE")

            symbol_from_db = get_oa_symbol(symbol, exchange)

            if symbol_from_db:
                holding["tradingSymbol"] = symbol_from_db

            # Samco holdings are typically CNC
            holding["product"] = "CNC"

    return {"holdings": holdings, "totalholding": portfolio_data.get("holdingSummary", None)}


def transform_holdings_data(holdings_data):
    """
    Transforms Samco holdings data to OpenAlgo standardized format.
    """
    transformed_data = []
    holdings = holdings_data.get("holdings", [])

    for holding in holdings:
        # Get quantity and pnl
        quantity = int(holding.get("holdingsQuantity", 0) or 0)
        pnl = float(holding.get("totalGainAndLoss", 0) or 0)

        # Calculate pnl percentage from holdingsValue and pnl
        holdings_value = float(holding.get("holdingsValue", 0) or 0)
        if holdings_value > 0:
            pnl_percent = (
                round((pnl / (holdings_value - pnl)) * 100, 2)
                if (holdings_value - pnl) != 0
                else 0.0
            )
        else:
            pnl_percent = 0.0

        transformed_holding = {
            "symbol": holding.get("tradingSymbol", ""),
            "exchange": holding.get("exchange", "NSE"),
            "quantity": quantity,
            "product": holding.get("product", "CNC"),
            "pnl": round(pnl, 2),
            "pnlpercent": pnl_percent,
        }
        transformed_data.append(transformed_holding)
    return transformed_data


def calculate_portfolio_statistics(holdings_data):
    """
    Calculates portfolio statistics from Samco holdings data.
    """
    totalholding = holdings_data.get("totalholding")

    if totalholding is None:
        return {
            "totalholdingvalue": 0,
            "totalinvvalue": 0,
            "totalprofitandloss": 0,
            "totalpnlpercentage": 0,
        }

    # Samco holdingSummary fields
    portfolio_value = float(totalholding.get("portfolioValue", 0) or 0)
    total_pnl = float(totalholding.get("totalGainAndLossAmount", 0) or 0)

    # Calculate investment value (portfolio value - pnl)
    total_inv_value = portfolio_value - total_pnl

    # Calculate pnl percentage
    pnl_percentage = round((total_pnl / total_inv_value) * 100, 2) if total_inv_value != 0 else 0

    return {
        "totalholdingvalue": round(portfolio_value, 2),
        "totalinvvalue": round(total_inv_value, 2),
        "totalprofitandloss": round(total_pnl, 2),
        "totalpnlpercentage": pnl_percentage,
    }
