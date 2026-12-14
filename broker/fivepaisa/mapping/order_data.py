import json
import re
from datetime import datetime, timedelta

from broker.fivepaisa.mapping.transform_data import reverse_map_exchange
from database.token_db import get_oa_symbol, get_symbol
from utils.logging import get_logger

logger = get_logger(__name__)


def convert_date_string(date_str):
    # Extract the timestamp and timezone offset using regular expressions
    match = re.search(r"/Date\((\d+)([+-]\d{4})\)/", date_str)
    if match:
        timestamp = int(match.group(1)) / 1000  # Convert from milliseconds to seconds
        offset = match.group(2)

        # Convert the timestamp to a datetime object
        dt = datetime.utcfromtimestamp(timestamp)

        # Apply the timezone offset
        offset_hours = int(offset[:3])
        offset_minutes = int(offset[0] + offset[3:])  # Handle the sign correctly
        dt += timedelta(hours=offset_hours, minutes=offset_minutes)

        # Return the result as a formatted string
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    else:
        return "Invalid date format"


# 5Paisa order statuses -> OpenAlgo's lowercase orderbook vocabulary.
# Keys are the full "Order Status" table from
# broker-api-docs/fivepaisa-api-docs/08-order-tracking.md, lowercased.
#
# The after-hours ("AH ...") and "Xmitted" states used to fall through this
# mapping and reach the UI as raw broker text. That is not cosmetic: the React
# order book gates its Modify and Cancel buttons on order_status === "open", so
# an unmapped status still renders an open-looking row but silently loses both
# buttons — and "AH Cancelled" never matched the old `== "Cancelled"` test, so
# it was neither counted nor normalized.
_ORDER_STATUS_MAP = {
    "fully executed": "complete",
    "pending": "open",
    "open": "open",
    "modified": "open",
    "placed": "open",
    "ah placed": "open",
    "ah modified": "open",
    # "Order has been prepared by 5paisa system, but exchange rejected it or
    # hasn't reached exchange" — ambiguous by the broker's own wording, so it
    # collapses to open like every other in-flight state.
    "xmitted": "open",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "ah cancelled": "cancelled",
    "rejected by 5p": "rejected",
    "rejected by exch": "rejected",
}


def normalize_order_status(status):
    """Map a 5Paisa OrderStatus to OpenAlgo's lowercase vocabulary.

    Unknown statuses fall back to any status containing "Rejected"/"Cancelled"
    before being passed through lowercased, so a new broker state degrades to
    readable text instead of disappearing.
    """
    raw = (status or "").strip()
    mapped = _ORDER_STATUS_MAP.get(raw.lower())
    if mapped:
        return mapped
    if "rejected" in raw.lower():
        return "rejected"
    if "cancel" in raw.lower():
        return "cancelled"
    return raw.lower()


def map_order_data(order_data):
    """
    Processes and modifies a list of order dictionaries based on specific conditions.

    Parameters:
    - order_data: A list of dictionaries, where each dictionary represents an order.

    Returns:
    - The modified order_data with updated 'tradingsymbol' and 'product' fields.
    """
    # Check if 'data' is None
    if order_data["body"]["OrderBookDetail"] is None:
        # Handle the case where there is no data
        logger.info("No data available.")
        order_data = {}  # or set it to an empty list if it's supposed to be a list
    else:
        order_data = order_data["body"]["OrderBookDetail"]

    if order_data:
        for order in order_data:
            # CRITICAL FIX: Ensure BrokerOrderId is always stored as a string to maintain consistent comparison
            if "BrokerOrderId" in order:
                order["BrokerOrderId"] = str(order["BrokerOrderId"])

            # Extract the instrument_token and exchange for the current order
            symboltoken = order["ScripCode"]
            Exch = order["Exch"]
            ExchType = order["ExchType"]

            exchange = reverse_map_exchange(Exch, ExchType)

            # Use the get_symbol function to fetch the symbol from the database
            symbol_from_db = get_symbol(symboltoken, exchange)

            # Check if a symbol was found; if so, update the trading_symbol in the current order
            if symbol_from_db:
                order["ScripName"] = symbol_from_db
                order["Exch"] = exchange
                if (order["Exch"] == "NSE" or order["Exch"] == "BSE") and order["DelvIntra"] == "D":
                    order["DelvIntra"] = "CNC"

                elif order["DelvIntra"] == "I":
                    order["DelvIntra"] = "MIS"

                elif order["Exch"] in ["NFO", "MCX", "BFO", "CDS"] and order["DelvIntra"] == "D":
                    order["DelvIntra"] = "NRML"
            else:
                logger.info(
                    f"Symbol not found for token {{symboltoken}} and exchange {exchange}. Keeping original trading symbol."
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
    total_completed_orders = total_open_orders = total_rejected_orders = total_cancelled_orders = 0

    if order_data:
        for order in order_data:
            # Count buy and sell orders
            if order["BuySell"] == "B":
                total_buy_orders += 1
                order["BuySell"] = "BUY"
            elif order["BuySell"] == "S":
                total_sell_orders += 1
                order["BuySell"] = "SELL"

            # Count orders based on their status
            status = order["OrderStatus"].strip() if order["OrderStatus"] else ""
            normalized = normalize_order_status(status)

            if normalized == "complete":
                total_completed_orders += 1
            elif normalized == "open":
                total_open_orders += 1
            elif normalized == "rejected":
                total_rejected_orders += 1
            elif normalized == "cancelled":
                total_cancelled_orders += 1

            order["OrderStatus"] = normalized

    # Compile and return the statistics
    return {
        "total_buy_orders": total_buy_orders,
        "total_sell_orders": total_sell_orders,
        "total_completed_orders": total_completed_orders,
        "total_open_orders": total_open_orders,
        "total_rejected_orders": total_rejected_orders,
        "total_cancelled_orders": total_cancelled_orders,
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
            logger.warning(
                f"Warning: Expected a dict, but found a {type(order)}. Skipping this item."
            )
            continue

        pricetype = ""

        # Handle potential null/None SLTriggerRate safely
        sl_trigger_rate = order.get("SLTriggerRate", 0)
        stoplevel = float(sl_trigger_rate) if sl_trigger_rate is not None else 0

        if order.get("AtMarket") == "Y" and stoplevel == 0:
            pricetype = "MARKET"
        elif order.get("AtMarket") == "N" and stoplevel == 0:
            pricetype = "LIMIT"
        elif order.get("AtMarket") == "Y" and stoplevel > 0:
            pricetype = "SL-M"
        elif order.get("AtMarket") == "N" and stoplevel > 0:
            pricetype = "SL"
        else:
            # Default to LIMIT for any other scenario
            pricetype = "LIMIT"

        # "quantity" is the ORDER quantity everywhere else in OpenAlgo, and
        # 5Paisa's "Qty" is exactly that (docs 08-order-tracking.md: Qty = total
        # quantity of the order, TradedQty = executed, PendingQty = pending).
        # Reading TradedQty here under-reported every partially filled order —
        # 40 of 100 filled showed as a quantity-40 order.
        quantity = order.get("Qty") or 0

        # CRITICAL FIX: Ensure BrokerOrderId is properly converted to string consistently
        # This ensures the same format is used when comparing in the orderstatus endpoint
        orderid = str(order.get("BrokerOrderId", ""))

        transformed_order = {
            "symbol": order.get("ScripName", ""),
            "exchange": order.get("Exch", ""),
            "action": order.get("BuySell", ""),
            "quantity": quantity,
            "price": order.get("Rate", 0.0),
            "trigger_price": stoplevel,
            "pricetype": pricetype,
            "product": order.get("DelvIntra", ""),
            "orderid": orderid,  # String formatted order ID
            "order_status": order.get("OrderStatus", ""),
            "timestamp": convert_date_string(order.get("BrokerOrderTime", "")),
            "reason": order.get("Reason", ""),  # Add rejection reason if present
        }

        transformed_orders.append(transformed_order)

    return transformed_orders


def map_trade_data(trade_data):
    """
    Processes and modifies a list of order dictionaries based on specific conditions.

    Parameters:
    - order_data: A list of dictionaries, where each dictionary represents an order.

    Returns:
    - The modified order_data with updated 'tradingsymbol' and 'product' fields.
    """
    # Check if 'data' is None
    if trade_data["body"]["TradeBookDetail"] is None:
        # Handle the case where there is no data
        # For example, you might want to display a message to the user
        # or pass an empty list or dictionary to the template.
        logger.info("No data available.")
        trade_data = {}  # or set it to an empty list if it's supposed to be a list
    else:
        trade_data = trade_data["body"]["TradeBookDetail"]

    if trade_data:
        for order in trade_data:
            # Extract the instrument_token and exchange for the current order
            symboltoken = order["ScripCode"]
            Exch = order["Exch"]
            ExchType = order["ExchType"]

            exchange = reverse_map_exchange(Exch, ExchType)

            # Use the get_symbol function to fetch the symbol from the database
            symbol_from_db = get_symbol(symboltoken, exchange)

            # Check if a symbol was found; if so, update the trading_symbol in the current order
            if symbol_from_db:
                order["ScripName"] = symbol_from_db
                order["Exch"] = exchange
                if (order["Exch"] == "NSE" or order["Exch"] == "BSE") and order["DelvIntra"] == "D":
                    order["DelvIntra"] = "CNC"

                elif order["DelvIntra"] == "I":
                    order["DelvIntra"] = "MIS"

                elif order["Exch"] in ["NFO", "MCX", "BFO", "CDS"] and order["DelvIntra"] == "D":
                    order["DelvIntra"] = "NRML"

                if order["BuySell"] == "B":
                    order["BuySell"] = "BUY"
                elif order["BuySell"] == "S":
                    order["BuySell"] = "SELL"

            else:
                logger.info(
                    f"Symbol not found for token {{symboltoken}} and exchange {exchange}. Keeping original trading symbol."
                )

    return trade_data


def transform_tradebook_data(tradebook_data):
    transformed_data = []
    for trade in tradebook_data:
        quantity = float(trade.get("Qty", 0))
        average_price = float(trade.get("Rate", 0.0))
        trade_value = quantity * average_price

        transformed_trade = {
            "symbol": trade.get("ScripName", ""),
            "exchange": trade.get("Exch", ""),
            "product": trade.get("DelvIntra", ""),
            "action": trade.get("BuySell", ""),
            "quantity": trade.get("Qty", 0),
            "average_price": trade.get("Rate", 0.0),
            "trade_value": round(trade_value, 2),
            "orderid": trade.get("ExchOrderID", ""),
            "timestamp": convert_date_string(trade.get("ExchangeTradeTime", "")),
        }
        transformed_data.append(transformed_trade)
    return transformed_data


def map_position_data(position_data):
    """
    Processes and modifies a list of OpenPosition dictionaries based on specific conditions.

    Parameters:
    - position_data: A list of dictionaries, where each dictionary represents an Open Position.

    Returns:
    - The modified order_data with updated 'tradingsymbol'
    """
    # Check if 'data' is None
    if position_data["body"]["NetPositionDetail"] is None:
        # Handle the case where there is no data
        # For example, you might want to display a message to the user
        # or pass an empty list or dictionary to the template.
        logger.info("No data available.")
        position_data = {}  # or set it to an empty list if it's supposed to be a list
    else:
        position_data = position_data["body"]["NetPositionDetail"]

    logger.info(f"{position_data}")

    if position_data:
        for position in position_data:
            # Extract the instrument_token and exchange for the current order
            symboltoken = position["ScripCode"]
            Exch = position["Exch"]
            ExchType = position["ExchType"]

            exchange = reverse_map_exchange(Exch, ExchType)

            # Use the get_symbol function to fetch the symbol from the database
            symbol_from_db = get_symbol(symboltoken, exchange)

            # Check if a symbol was found; if so, update the trading_symbol in the current order
            if symbol_from_db:
                position["ScripName"] = symbol_from_db
                position["Exch"] = exchange
                position["Exch"] = exchange
                if (position["Exch"] == "NSE" or position["Exch"] == "BSE") and position[
                    "OrderFor"
                ] == "D":
                    position["OrderFor"] = "CNC"

                elif position["OrderFor"] == "I":
                    position["OrderFor"] = "MIS"

                elif (
                    position["Exch"] in ["NFO", "MCX", "BFO", "CDS"] and position["OrderFor"] == "D"
                ):
                    position["OrderFor"] = "NRML"

            else:
                logger.info(
                    f"Symbol not found for token {{symboltoken}} and exchange {exchange}. Keeping original trading symbol."
                )

    return position_data


def transform_positions_data(positions_data):
    transformed_data = []
    for position in positions_data:
        average_price = 0.0
        net_qty = float(position.get("NetQty", 0))

        if net_qty > 0:
            average_price = position.get("BuyAvgRate", 0)
        else:  # net_qty < 0
            average_price = position.get("SellAvgRate", 0)

        transformed_position = {
            "symbol": position.get("ScripName", ""),
            "exchange": position.get("Exch", ""),
            "product": position.get("OrderFor", ""),
            "quantity": position.get("NetQty", 0),
            "average_price": average_price,
        }
        transformed_data.append(transformed_position)
    return transformed_data


def map_portfolio_data(portfolio_data):
    """
    Processes and modifies a list of Portfolio dictionaries based on specific conditions and
    ensures both holdings and totalholding parts are transmitted in a single response.

    Parameters:
    - portfolio_data: A dictionary, where keys are 'holdings' and 'totalholding',
                      and values are lists/dictionaries representing the portfolio information.

    Returns:
    - The modified portfolio_data with 'product' fields changed for 'holdings' and 'totalholding' included.
    """
    # Check if 'data' is None or doesn't contain 'holdings'
    if portfolio_data["body"]["Data"] is None:
        logger.info("No data available.")
        # Return an empty structure or handle this scenario as needed
        return {}

    # Directly work with 'data' for clarity and simplicity
    data = portfolio_data["body"]

    # Modify 'product' field for each holding if applicable
    if data.get("Data"):
        for portfolio in data["Data"]:
            if portfolio["Exch"] == "N":
                portfolio["Exch"] = "NSE"
            if portfolio["Exch"] == "B":
                portfolio["Exch"] = "BSE"

    # The function already works with 'data', which includes 'holdings' and 'totalholding',
    # so we can return 'data' directly without additional modifications.
    return data


def calculate_portfolio_statistics(holdings_data):
    total_holding_value = 0
    total_inv_value = 0

    for holdings in holdings_data["Data"]:
        avg_rate = float(holdings.get("AvgRate", 0.0))
        current_price = float(holdings.get("CurrentPrice", 0.0))
        quantity = float(holdings.get("Quantity", 0.0))

        inv_value = avg_rate * quantity
        holding_value = current_price * quantity

        total_inv_value += inv_value
        total_holding_value += holding_value

    total_profit_and_loss = total_holding_value - total_inv_value

    # To avoid division by zero in the case when total_inv_value is 0
    total_pnl_percentage = (
        (total_profit_and_loss / total_inv_value * 100) if total_inv_value != 0 else 0
    )

    return {
        "totalholdingvalue": total_holding_value,
        "totalinvvalue": total_inv_value,
        "totalprofitandloss": total_profit_and_loss,
        "totalpnlpercentage": total_pnl_percentage,
    }


def transform_holdings_data(holdings_data):
    transformed_data = []
    for holdings in holdings_data["Data"]:
        buyvalue = float(holdings.get("AvgRate", 0.0)) * float(holdings.get("Quantity", 0.0))
        ltpvalue = float(holdings.get("CurrentPrice", 0.0)) * float(holdings.get("Quantity", 0.0))

        pnl = ltpvalue - buyvalue
        pnlpercent = (ltpvalue - buyvalue) / buyvalue * 100

        transformed_position = {
            "symbol": holdings.get("Symbol", ""),
            "exchange": holdings.get("Exch", ""),
            "quantity": holdings.get("Quantity", 0),
            "product": "CNC",
            "pnl": round(pnl, 2),
            "pnlpercent": round(pnlpercent, 2),
        }
        transformed_data.append(transformed_position)
    return transformed_data
