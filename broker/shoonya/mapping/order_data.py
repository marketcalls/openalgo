import json

from database.token_db import get_oa_symbol, get_symbol
from utils.logging import get_logger

logger = get_logger(__name__)


# Shoonya (Noren) order statuses arrive with underscores ("TRIGGER_PENDING") and
# inconsistent casing ("Open" / "OPEN", "REJECT" / "REJECTED"), so normalize the
# separator and case before matching.
_COMPLETE_STATUSES = {"COMPLETE"}
_REJECTED_STATUSES = {"REJECTED", "REJECT"}
_CANCELLED_STATUSES = {"CANCELED", "CANCELLED"}
# Still working at the exchange, i.e. modifiable/cancellable. A stop-loss order
# waiting for its trigger sits in TRIGGER_PENDING and must surface as "open" so
# the order book offers Modify/Cancel.
_OPEN_STATUSES = {
    "OPEN",
    "PENDING",
    "TRIGGER PENDING",
    "NEW",
    "REPLACED",
    "OPEN PENDING",
    "MODIFY PENDING",
    "CANCEL PENDING",
    "AFTER MARKET ORDER REQ RECEIVED",
}


def normalize_order_status(raw_status):
    """Map a Shoonya status to an OpenAlgo status (open/complete/cancelled/rejected)."""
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
    if order_data is None or (
        isinstance(order_data, dict) and (order_data.get("stat") == "Not_Ok")
    ):
        # Handle the case where there is no data
        # For example, you might want to display a message to the user
        # or pass an empty list or dictionary to the template.
        logger.info("No data available.")
        order_data = []  # Return empty list for consistency with expected format
    else:
        order_data = order_data

    if order_data:
        for order in order_data:
            # Extract the instrument_token and exchange for the current order
            symboltoken = order["token"]
            exchange = order["exch"]

            # Use the get_symbol function to fetch the symbol from the database
            symbol_from_db = get_symbol(symboltoken, exchange)

            # Check if a symbol was found; if so, update the trading_symbol in the current order
            if symbol_from_db:
                order["tsym"] = symbol_from_db
            else:
                logger.info(
                    f"Symbol not found for token {symboltoken} and exchange {exchange}. Keeping original trading symbol."
                )

            # Product and price type are independent of the symbol lookup, so map them
            # unconditionally - otherwise a lookup miss leaves raw Shoonya values
            # (e.g. "SL-LMT") that the order book's Modify dialog cannot match.
            if (order["exch"] == "NSE" or order["exch"] == "BSE") and order["prd"] == "C":
                order["prd"] = "CNC"

            elif order["prd"] == "I":
                order["prd"] = "MIS"

            elif order["exch"] in ["NFO", "MCX", "BFO", "CDS"] and order["prd"] == "M":
                order["prd"] = "NRML"

            price_type = str(order.get("prctyp") or "").upper()
            if price_type == "MKT":
                order["prctyp"] = "MARKET"
            elif price_type == "LMT":
                order["prctyp"] = "LIMIT"
            elif price_type in ("SL-MKT", "SLMKT"):
                order["prctyp"] = "SL-M"
            elif price_type in ("SL-LMT", "SLLMT"):
                order["prctyp"] = "SL"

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
            if order["trantype"] == "B":
                order["trantype"] = "BUY"
                total_buy_orders += 1
            elif order["trantype"] == "S":
                order["trantype"] = "SELL"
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
    transformed_orders = []

    for order in orders:
        # Make sure each item is indeed a dictionary
        if not isinstance(order, dict):
            logger.warning(
                f"Warning: Expected a dict, but found a {type(order)}. Skipping this item."
            )
            continue

        # Map Shoonya status to OpenAlgo status
        mapped_status = normalize_order_status(order.get("status"))

        transformed_order = {
            "symbol": order.get("tsym", ""),
            "exchange": order.get("exch", ""),
            "action": order.get("trantype", ""),
            "quantity": order.get("qty", 0),
            "price": order.get("prc", 0.0),
            "trigger_price": order.get("trgprc", 0.0),
            "pricetype": order.get("prctyp", ""),
            "product": order.get("prd", ""),
            "orderid": order.get("norenordno", ""),
            "order_status": mapped_status,
            "timestamp": order.get("norentm", ""),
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
    if trade_data is None or (
        isinstance(trade_data, dict) and (trade_data.get("stat") == "Not_Ok")
    ):
        # Handle the case where there is no data
        # For example, you might want to display a message to the user
        # or pass an empty list or dictionary to the template.
        logger.info("No data available.")
        trade_data = []  # Return empty list for consistency with expected format
    else:
        trade_data = trade_data

    if trade_data:
        for order in trade_data:
            # Extract the instrument_token and exchange for the current order
            symbol = order["tsym"]
            exchange = order["exch"]

            # Use the get_symbol function to fetch the symbol from the database
            symbol_from_db = get_oa_symbol(symbol, exchange)

            # Check if a symbol was found; if so, update the trading_symbol in the current order
            if symbol_from_db:
                order["tsym"] = symbol_from_db
                if (order["exch"] == "NSE" or order["exch"] == "BSE") and order["prd"] == "C":
                    order["prd"] = "CNC"

                elif order["prd"] == "I":
                    order["prd"] = "MIS"

                elif order["exch"] in ["NFO", "MCX", "BFO", "CDS"] and order["prd"] == "M":
                    order["prd"] = "NRML"

                if order["trantype"] == "B":
                    order["trantype"] = "BUY"
                elif order["trantype"] == "S":
                    order["trantype"] = "SELL"

            else:
                logger.info(
                    f"Unable to find the symbol {symbol} and exchange {exchange}. Keeping original trading symbol."
                )

    return trade_data


def transform_tradebook_data(tradebook_data):
    transformed_data = []
    for trade in tradebook_data:
        # Parse the timestamp from Shoonya format "HH:MM:SS DD-MM-YYYY" to just "HH:MM:SS"
        timestamp = trade.get("norentm", "")
        if timestamp and " " in timestamp:
            # Extract just the time part (HH:MM:SS) from "HH:MM:SS DD-MM-YYYY"
            timestamp = timestamp.split(" ")[0]

        transformed_trade = {
            "symbol": trade.get("tsym", ""),
            "exchange": trade.get("exch", ""),
            "product": trade.get("prd", ""),
            "action": trade.get("trantype", ""),
            "quantity": trade.get("qty", 0),
            "average_price": trade.get("avgprc", 0.0),
            "trade_value": float(trade.get("avgprc", 0)) * int(trade.get("qty", 0)),
            "orderid": trade.get("norenordno", ""),
            "timestamp": timestamp,  # Now just "HH:MM:SS"
        }
        transformed_data.append(transformed_trade)
    return transformed_data


def map_position_data(position_data):
    if position_data is None or (
        isinstance(position_data, dict) and (position_data.get("stat") == "Not_Ok")
    ):
        # Handle the case where there is no data
        # For example, you might want to display a message to the user
        # or pass an empty list or dictionary to the template.
        logger.info("No data available.")
        position_data = []  # Return empty list for consistency with expected format
    else:
        position_data = position_data

    if position_data:
        for order in position_data:
            # Extract the instrument_token and exchange for the current order
            symbol = order["tsym"]
            exchange = order["exch"]

            # Use the get_symbol function to fetch the symbol from the database
            symbol_from_db = get_oa_symbol(symbol, exchange)

            # Check if a symbol was found; if so, update the trading_symbol in the current order
            if symbol_from_db:
                order["tsym"] = symbol_from_db
                if (order["exch"] == "NSE" or order["exch"] == "BSE") and order["prd"] == "C":
                    order["prd"] = "CNC"

                elif order["prd"] == "I":
                    order["prd"] = "MIS"

                elif order["exch"] in ["NFO", "MCX", "BFO", "CDS"] and order["prd"] == "M":
                    order["prd"] = "NRML"

            else:
                logger.info(
                    f"Unable to find the symbol {symbol} and exchange {exchange}. Keeping original trading symbol."
                )

    return position_data


def transform_positions_data(positions_data):
    transformed_data = []
    for position in positions_data:
        # Get position values
        netqty = float(position.get("netqty", 0))
        netavgprc = float(position.get("netavgprc", 0.0))
        lp = float(position.get("lp", 0.0))  # Last Price from Shoonya
        rpnl = float(position.get("rpnl", 0.0))  # Realized P&L
        urmtom = float(position.get("urmtom", 0.0))  # Unrealized MTM

        # For closed positions, Shoonya zeroes out netavgprc
        # Use daybuyavgprc or totbuyavgprc as fallback for average price
        if netavgprc == 0 and netqty == 0:
            netavgprc = float(position.get("daybuyavgprc", 0.0)) or float(
                position.get("totbuyavgprc", 0.0)
            )

        # Calculate PnL
        if netqty != 0 and lp > 0:
            # Open position: use unrealized MTM if available, else calculate
            if urmtom != 0:
                pnl = urmtom + rpnl
            else:
                if netqty > 0:
                    pnl = (lp - netavgprc) * netqty + rpnl
                else:
                    pnl = (netavgprc - lp) * abs(netqty) + rpnl
        else:
            # Closed position: use realized P&L
            pnl = rpnl

        transformed_position = {
            "symbol": position.get("tsym", ""),
            "exchange": position.get("exch", ""),
            "product": position.get("prd", ""),
            "quantity": netqty,
            "average_price": netavgprc,
            "ltp": lp,
            "pnl": pnl,
        }
        transformed_data.append(transformed_position)
    return transformed_data


def map_portfolio_data(portfolio_data):
    """
    Processes and modifies a list of Portfolio dictionaries based on specific conditions and
    ensures both holdings and totalholding parts are transmitted in a single response.

    Parameters:
    - portfolio_data: A list of dictionaries, where each dictionary represents portfolio information.

    Returns:
    - The modified portfolio_data with 'product' fields changed for 'holdings' and 'totalholding' included.
    """
    # Check if 'portfolio_data' is a list
    if not portfolio_data or not isinstance(portfolio_data, list):
        logger.info("No data available or incorrect data format.")
        return []

    # Iterate over the portfolio_data list and process each entry
    for portfolio in portfolio_data:
        # Ensure 'stat' is 'Ok' before proceeding
        if portfolio.get("stat") != "Ok":
            logger.info(f"Error: {portfolio.get('emsg', 'Unknown error occurred.')}")
            continue

        # Process the 'exch_tsym' list inside each portfolio entry
        for exch_tsym in portfolio.get("exch_tsym", []):
            symbol = exch_tsym.get("tsym", "")
            exchange = exch_tsym.get("exch", "")

            # Replace 'get_oa_symbol' function with your actual symbol fetching logic
            symbol_from_db = get_oa_symbol(symbol, exchange)

            if symbol_from_db:
                exch_tsym["tsym"] = symbol_from_db
            else:
                logger.info(f"Shoonya Portfolio - Product Value for {symbol} Not Found or Changed.")

    return portfolio_data


def calculate_portfolio_statistics(holdings_data):
    """
    Calculates portfolio statistics according to Shoonya API specifications.
    """
    totalholdingvalue = 0
    totalinvvalue = 0
    totalprofitandloss = 0
    totalpnlpercentage = 0

    # Check if the data is valid or contains an error
    if not holdings_data or not isinstance(holdings_data, list):
        logger.error("Error: Invalid or missing holdings data.")
        return {
            "totalholdingvalue": totalholdingvalue,
            "totalinvvalue": totalinvvalue,
            "totalprofitandloss": totalprofitandloss,
            "totalpnlpercentage": totalpnlpercentage,
        }

    # Iterate over the list of holdings
    for holding in holdings_data:
        # Ensure 'stat' is 'Ok' before proceeding
        if holding.get("stat") != "Ok":
            logger.info(f"Error: {holding.get('emsg', 'Unknown error occurred.')}")
            continue

        # Get NSE entry
        nse_entry = next(
            (exch for exch in holding.get("exch_tsym", []) if exch.get("exch") == "NSE"), None
        )
        if not nse_entry:
            continue

        # Get quantities from API response
        holdqty = float(holding.get("holdqty", 0))
        btstqty = float(holding.get("btstqty", 0))
        brkcolqty = float(holding.get("brkcolqty", 0))
        unplgdqty = float(holding.get("unplgdqty", 0))
        benqty = float(holding.get("benqty", 0))
        npoadqty = float(holding.get("npoadqty", 0))
        dpqty = float(holding.get("dpqty", 0))
        usedqty = float(holding.get("usedqty", 0))

        # Calculate valuation using Shoonya's formula
        upldprc = float(holding.get("upldprc", 0))
        valuation = (
            (btstqty + holdqty + brkcolqty + unplgdqty + benqty + max(npoadqty, dpqty)) - usedqty
        ) * upldprc

        # Calculate investment value and P&L
        totalinvvalue += valuation
        totalholdingvalue += valuation

    # Calculate overall P&L percentage
    if totalinvvalue > 0:
        totalpnlpercentage = (totalprofitandloss / totalinvvalue) * 100

    return {
        "totalholdingvalue": round(totalholdingvalue, 2),
        "totalinvvalue": round(totalinvvalue, 2),
        "totalprofitandloss": round(totalprofitandloss, 2),
        "totalpnlpercentage": round(totalpnlpercentage, 2),
    }


def transform_holdings_data(holdings_data):
    """
    Transforms holdings data according to Shoonya API specifications.
    """
    transformed_data = []
    if isinstance(holdings_data, list):
        for holding in holdings_data:
            if holding.get("stat") != "Ok":
                continue

            # Get NSE entry
            nse_entries = [
                exch for exch in holding.get("exch_tsym", []) if exch.get("exch") == "NSE"
            ]
            for exch_tsym in nse_entries:
                # Calculate total quantity using Shoonya's formula
                holdqty = float(holding.get("holdqty", 0))
                btstqty = float(holding.get("btstqty", 0))
                brkcolqty = float(holding.get("brkcolqty", 0))
                unplgdqty = float(holding.get("unplgdqty", 0))
                benqty = float(holding.get("benqty", 0))
                npoadqty = float(holding.get("npoadqty", 0))
                dpqty = float(holding.get("dpqty", 0))
                usedqty = float(holding.get("usedqty", 0))

                total_qty = (
                    btstqty
                    + holdqty
                    + brkcolqty
                    + unplgdqty
                    + benqty
                    + max(npoadqty, dpqty)
                    - usedqty
                )

                transformed_position = {
                    "symbol": exch_tsym.get("tsym", ""),
                    "exchange": exch_tsym.get("exch", ""),
                    "quantity": int(total_qty),
                    "product": holding.get("s_prdt_ali", "CNC"),
                    "pnl": 0.0,  # Will be calculated when market price is available
                    "pnlpercent": 0.0,  # Will be calculated when market price is available
                }
                transformed_data.append(transformed_position)
    return transformed_data
