import json

from database.token_db import get_symbol
from utils.logging import get_logger

logger = get_logger(__name__)


# Upstox reports 17 order statuses (appendix/order-status), but OpenAlgo's order
# book only understands open/complete/cancelled/rejected. Anything unmapped used
# to reach the UI raw, where it fell through to the "open" label while failing
# the `order_status === 'open'` check, so a stop-loss sitting in "trigger pending"
# rendered as open yet offered no Modify/Cancel and never counted as an open order.
_COMPLETE_STATUSES = {"COMPLETE"}
_REJECTED_STATUSES = {"REJECTED"}
_CANCELLED_STATUSES = {"CANCELLED", "CANCELED", "CANCELLED AFTER MARKET ORDER"}
# Still live at the exchange, i.e. modifiable/cancellable. "trigger pending" is
# where an SL/SL-M order waits for its trigger; the "not cancelled"/"not modified"
# pair mean the request failed and the original order is still working.
_OPEN_STATUSES = {
    "OPEN",
    "OPEN PENDING",
    "TRIGGER PENDING",
    "VALIDATION PENDING",
    "MODIFY PENDING",
    "MODIFY VALIDATION PENDING",
    "CANCEL PENDING",
    "MODIFIED",
    "NOT MODIFIED",
    "NOT CANCELLED",
    "PUT ORDER REQ RECEIVED",
    "AFTER MARKET ORDER REQ RECEIVED",
    "MODIFY AFTER MARKET ORDER REQ RECEIVED",
}


def normalize_order_status(raw_status):
    """Map an Upstox status to an OpenAlgo status (open/complete/cancelled/rejected)."""
    status = str(raw_status or "").strip().upper().replace("_", " ")
    if status in _COMPLETE_STATUSES:
        return "complete"
    if status in _OPEN_STATUSES:
        return "open"
    if status in _REJECTED_STATUSES:
        return "rejected"
    if status in _CANCELLED_STATUSES:
        return "cancelled"
    return status.lower()


def map_order_data(order_data):
    """
    Processes and modifies a list of order dictionaries based on specific conditions.

    Parameters:
    - order_data: A list of dictionaries, where each dictionary represents an order.

    Returns:
    - The modified order_data with updated 'tradingsymbol' and 'product' fields.
    """
    # Check if 'data' is None
    if order_data["data"] is None:
        # Handle the case where there is no data
        # For example, you might want to display a message to the user
        # or pass an empty list or dictionary to the template.
        logger.debug("No order data available to map.")
        order_data = {}  # or set it to an empty list if it's supposed to be a list
    else:
        order_data = order_data["data"]

    if order_data:
        for order in order_data:
            # Extract the instrument_token and exchange for the current order
            instrument_token = order["instrument_token"]
            exchange = order["exchange"]

            # Use the get_symbol function to fetch the symbol from the database
            symbol_from_db = get_symbol(instrument_token, exchange)

            # Check if a symbol was found; if so, update the trading_symbol in the current order
            if symbol_from_db:
                order["tradingsymbol"] = symbol_from_db
                if (order["exchange"] == "NSE" or order["exchange"] == "BSE") and order[
                    "product"
                ] == "D":
                    order["product"] = "CNC"

                elif order["product"] == "I":
                    order["product"] = "MIS"

                elif order["exchange"] in ["NFO", "MCX", "BFO", "CDS"] and order["product"] == "D":
                    order["product"] = "NRML"
            else:
                logger.warning(
                    f"Symbol not found for token {instrument_token} and exchange {exchange}. Keeping original trading symbol."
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
    # Initialize counters
    total_buy_orders = total_sell_orders = 0
    total_completed_orders = total_open_orders = total_rejected_orders = 0

    if order_data:
        for order in order_data:
            # Count buy and sell orders
            if order["transaction_type"] == "BUY":
                total_buy_orders += 1
            elif order["transaction_type"] == "SELL":
                total_sell_orders += 1

            # Count orders based on their status
            status = normalize_order_status(order.get("status"))
            if status == "complete":
                total_completed_orders += 1
            elif status == "open":
                total_open_orders += 1
            elif status == "rejected":
                total_rejected_orders += 1

    # Compile and return the statistics
    return {
        "total_buy_orders": total_buy_orders,
        "total_sell_orders": total_sell_orders,
        "total_completed_orders": total_completed_orders,
        "total_open_orders": total_open_orders,
        "total_rejected_orders": total_rejected_orders,
    }


def transform_order_data(orders):
    # Directly handling a dictionary assuming it's the structure we expect
    if isinstance(orders, dict):
        # Convert the single dictionary into a list of one dictionary
        orders = [orders]

    transformed_orders = []

    for order in orders:
        # Make sure each item is indeed a dictionary
        if not isinstance(order, dict):
            logger.warning(f"Expected a dict, but found {type(order)}. Skipping this item.")
            continue

        transformed_order = {
            "symbol": order.get("tradingsymbol", ""),
            "exchange": order.get("exchange", ""),
            "action": order.get("transaction_type", ""),
            "quantity": order.get("quantity", 0),
            "price": order.get("price", 0.0),
            "trigger_price": order.get("trigger_price", 0.0),
            "pricetype": order.get("order_type", ""),
            "product": order.get("product", ""),
            "orderid": order.get("order_id", ""),
            "order_status": normalize_order_status(order.get("status")),
            "timestamp": order.get("order_timestamp", ""),
        }

        # Omit unknown totals: some consumers interpret a present null as zero.
        for field in ("filled_quantity", "pending_quantity"):
            if order.get(field) is not None:
                transformed_order[field] = order[field]

        transformed_orders.append(transformed_order)

    return transformed_orders


def map_trade_data(trade_data):
    return map_order_data(trade_data)


def transform_tradebook_data(tradebook_data):
    transformed_data = []
    for trade in tradebook_data:
        transformed_trade = {
            "symbol": trade.get("tradingsymbol", ""),
            "exchange": trade.get("exchange", ""),
            "product": trade.get("product", ""),
            "action": trade.get("transaction_type", ""),
            "quantity": trade.get("quantity", 0),
            "average_price": trade.get("average_price", 0.0),
            "trade_value": trade.get("quantity", 0) * trade.get("average_price", 0.0),
            "orderid": trade.get("order_id", ""),
            "timestamp": trade.get("order_timestamp", ""),
        }
        transformed_data.append(transformed_trade)
    return transformed_data


def map_position_data(position_data):
    return map_order_data(position_data)


def transform_positions_data(positions_data):
    transformed_data = []
    for position in positions_data:
        # Handle null average_price from Upstox API
        # According to Upstox API docs:
        # - average_price: Average price at which the net position quantity was acquired
        # - buy_price: Average price at which quantities were bought
        # - sell_price: Average price at which quantities were sold
        # - day_buy_price: Average price at which the day qty was bought
        # - day_sell_price: Average price at which the day quantity was sold

        avg_price = position.get("average_price")
        quantity = position.get("quantity", 0)

        # If average_price is null or 0, calculate it from available data
        if avg_price is None or avg_price == 0:
            if quantity > 0:
                # Net LONG position
                # Priority: buy_price (overall average) > day_buy_price (intraday only)
                avg_price = position.get("buy_price", 0.0)
                if avg_price == 0 or avg_price is None:
                    avg_price = position.get("day_buy_price", 0.0)

            elif quantity < 0:
                # Net SHORT position
                # Priority: sell_price (overall average) > day_sell_price (intraday only)
                avg_price = position.get("sell_price", 0.0)
                if avg_price == 0 or avg_price is None:
                    avg_price = position.get("day_sell_price", 0.0)
            else:
                # quantity == 0: Position is closed
                avg_price = 0.0

        # Final conversion to float, handling None
        average_price = float(avg_price) if avg_price is not None else 0.0

        transformed_position = {
            "symbol": position.get("tradingsymbol", ""),
            "exchange": position.get("exchange", ""),
            "product": position.get("product", ""),
            "quantity": position.get("quantity", 0),
            "average_price": average_price,
            "pnl": position.get("pnl", 0.0),
            "ltp": position.get("last_price", 0.0),
        }
        transformed_data.append(transformed_position)
    return transformed_data


def transform_holdings_data(holdings_data):
    transformed_data = []
    for holdings in holdings_data:
        # Upstox documents `average_price` on holdings as the acquisition
        # price, but it can come back null or 0 -- for shares received rather
        # than bought (IPO allotments, bonuses, transfers) the broker has no
        # acquisition price to report.
        average_price = float(holdings.get("average_price") or 0.0)
        last_price = float(holdings.get("last_price") or 0.0)

        if average_price == 0:
            logger.debug(
                f"Zero average price for holding: {holdings.get('tradingsymbol', 'Unknown')}"
            )
            pnlpercent = 0.0
        else:
            # Guarded: dividing by the average unconditionally raised
            # ZeroDivisionError on exactly those holdings and took the whole
            # holdings response down with it.
            pnlpercent = round((last_price - average_price) / average_price * 100, 2)

        transformed_position = {
            "symbol": holdings.get("tradingsymbol", ""),
            "exchange": holdings.get("exchange", ""),
            "quantity": holdings.get("quantity", 0),
            "product": holdings.get("product", ""),
            # Both were being dropped, which is why the holdings page showed a
            # dash for every average and an investment value of zero: the data
            # was in the Upstox response and never reached the payload.
            "average_price": average_price,
            "ltp": last_price,
            "pnl": round(float(holdings.get("pnl") or 0.0), 2),
            "pnlpercent": pnlpercent,
        }
        transformed_data.append(transformed_position)
    return transformed_data


def map_portfolio_data(portfolio_data):
    """
    Processes and modifies a list of Portfolio dictionaries based on specific conditions.

    Parameters:
    - portfolio_data: A list of dictionaries, where each dictionary represents an portfolio information.

    Returns:
    - The modified portfolio_data with  'product' fields.
    """
    # Check if 'data' is None
    if portfolio_data["data"] is None:
        # Handle the case where there is no data
        # For example, you might want to display a message to the user
        # or pass an empty list or dictionary to the template.
        logger.debug("No portfolio data available to map.")
        portfolio_data = {}  # or set it to an empty list if it's supposed to be a list
    else:
        portfolio_data = portfolio_data["data"]

    if portfolio_data:
        for portfolio in portfolio_data:
            if portfolio["product"] == "D":
                portfolio["product"] = "CNC"

            else:
                logger.warning(
                    "Upstox Portfolio - Product value for Delivery not found or changed."
                )

    return portfolio_data


def calculate_portfolio_statistics(holdings_data):
    # Upstox sends a null average_price for shares it has no acquisition
    # price for (IPO allotments, bonuses, transfers). Such a row has a value
    # but no cost, so it is left out of the cost and of the P&L measured on it.
    priced = [item for item in holdings_data if item.get("last_price") is not None]
    costed = [item for item in holdings_data if item.get("average_price") is not None]
    totalholdingvalue = sum(float(item["last_price"]) * item["quantity"] for item in priced)
    totalinvvalue = sum(float(item["average_price"]) * item["quantity"] for item in costed)
    totalprofitandloss = sum(float(item["pnl"]) for item in costed if item.get("pnl") is not None)

    # To avoid division by zero in the case when total_investment_value is 0
    totalpnlpercentage = (totalprofitandloss / totalinvvalue * 100) if totalinvvalue else 0

    return {
        "totalholdingvalue": totalholdingvalue,
        "totalinvvalue": totalinvvalue,
        "totalprofitandloss": totalprofitandloss,
        "totalpnlpercentage": totalpnlpercentage,
    }
