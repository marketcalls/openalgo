# sandbox/order_manager.py
"""
Order Manager - Handles sandbox order placement and validation

Features:
- Order validation (symbol, quantity, price, etc.)
- Margin checking before order placement
- Order placement with unique order IDs
- Order modification and cancellation
- Support for all order types: MARKET, LIMIT, SL, SL-M
"""

import os
import sys
import threading
import time
import uuid
from datetime import datetime
from decimal import Decimal

import pytz
from sqlalchemy import bindparam, null, select, type_coerce, update

# Add parent directory to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.sandbox_db import SandboxOrders, SandboxPositions, SandboxTrades, db_session
from database.symbol import SymToken
from database.token_db import get_symbol_info
from sandbox.fund_manager import (
    LEDGER_NUMERIC,
    FundManager,
    ensure_decimal_precision_supported,
    quantize_ledger_amount,
    quantize_margin_reservation,
)
from sandbox.position_locks import holds_position_lock
from utils.constants import VALID_EXCHANGES
from utils.logging import get_logger
from utils.symbol_utils import is_future, is_option

logger = get_logger(__name__)


def _persist_order_decimal_fields(order, values):
    """Persist the order's margin reservation at ledger precision.

    The ORM mapping for ``margin_blocked`` is two decimal places. Write the
    normalized Sandbox reservation with a typed bind parameter; cancellation
    reads it with the same high-precision SQL type. The database precision
    guard prevents silent truncation on fixed-scale databases.
    """
    values = {
        name: quantize_ledger_amount(value)
        for name, value in values.items()
        if value is not None
    }
    if not values:
        return {}

    ensure_decimal_precision_supported(SandboxOrders, values)
    assignments = {
        getattr(SandboxOrders, name): bindparam(f"order_{name}", type_=LEDGER_NUMERIC)
        for name in values
    }
    parameters = {f"order_{name}": value for name, value in values.items()}
    db_session.execute(
        update(SandboxOrders).where(SandboxOrders.id == order.id).values(assignments),
        parameters,
        execution_options={"synchronize_session": False},
    )
    return values


#: Statuses an order can still be modified or cancelled from. Both are
#: conditional UPDATEs on this set, as the engine's fill claim is, so a fill,
#: a cancel and a modify can never all act on the same resting order.
_PENDING_STATUSES = ("open", "trigger pending")


def api_order_status(status):
    """The order_status the order book and order status endpoints report.

    An SL or SL-M order waiting for its trigger is held as "trigger pending":
    the execution engine needs the distinction, and the order-update stream
    reports it (docs/prompt/websockets-format.md). The REST endpoints report
    it as "open", as they did before 2.0.1.6 and as Zerodha's order book
    does, because strategies built on the API treat "open" as the working
    state and test in analyzer mode before going live.
    """
    return "open" if status == "trigger pending" else status


# The last order id this process issued, as its IST day and eight-digit
# sequence. Process-wide, not per OrderManager: every request builds its own
# manager, and the id has to be unique across all of them. The lock covers
# only this bookkeeping; like the other sandbox locks it is green under
# eventlet, where real threads reach sandbox code through run_on_hub.
_order_id_lock = threading.Lock()
_last_order_day = None
_last_order_seq = -1


def _order_position(manager, order_data, *args, **kwargs):
    """The position an order acts on, or None when the order does not name one."""
    try:
        symbol = order_data["symbol"]
        exchange = order_data["exchange"]
        product = order_data["product"]
    except (KeyError, TypeError):
        return None
    if not symbol or not isinstance(exchange, str) or not isinstance(product, str):
        return None
    return (manager.user_id, exchange, symbol, product)


class OrderManager:
    """Manages sandbox orders for sandbox mode"""

    def __init__(self, user_id):
        self.user_id = user_id
        self.fund_manager = FundManager(user_id)

    # Held from the first read of the position (the CNC sell check, the margin
    # netting) through the order's commit and any immediate fill, so a second
    # order on the same position decides on what this one left behind.
    @holds_position_lock(_order_position)
    def place_order(self, order_data, prefetched_quote=None):
        """
        Place a new order in sandbox mode

        Args:
            order_data: dict containing order parameters
                - symbol: str
                - exchange: str
                - action: str (BUY/SELL)
                - quantity: int
                - price: float (optional for MARKET orders)
                - trigger_price: float (optional for SL orders)
                - price_type: str (MARKET/LIMIT/SL/SL-M)
                - product: str (CNC/NRML/MIS)
                - strategy: str (optional)
            prefetched_quote: dict (optional) pre-fetched quote from multiquotes
                batch call, avoids per-order REST API calls in basket orders

        Returns:
            tuple: (success: bool, response: dict, status_code: int)
        """
        try:
            # Validate order data
            is_valid, validation_msg = self._validate_order(order_data)
            if not is_valid:
                return False, {"status": "error", "message": validation_msg, "mode": "analyze"}, 400

            # Extract order parameters
            symbol = order_data["symbol"]
            exchange = order_data["exchange"].upper()
            action = order_data["action"].upper()
            quantity = int(order_data["quantity"])
            price = Decimal(str(order_data.get("price", 0))) if order_data.get("price") else None
            trigger_price = (
                Decimal(str(order_data.get("trigger_price", 0)))
                if order_data.get("trigger_price")
                else None
            )
            price_type = order_data["price_type"].upper()
            product = order_data["product"].upper()
            strategy = order_data.get("strategy", "")

            # Drop fields that don't apply to this price_type so stale values from
            # the form (e.g. a leftover trigger_price after switching SL-M -> LIMIT)
            # cannot be stored or shown back in the orderbook.
            #   MARKET -> no price, no trigger
            #   LIMIT  -> price only
            #   SL     -> price + trigger
            #   SL-M   -> trigger only
            if price_type in ("MARKET", "SL-M"):
                price = None
            if price_type in ("MARKET", "LIMIT"):
                trigger_price = None

            # Get symbol info for lot size validation (from cache)
            symbol_obj = get_symbol_info(symbol, exchange)
            if not symbol_obj:
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Symbol {symbol} not found on {exchange}",
                        "mode": "analyze",
                    },
                    400,
                )

            # Validate lot size for F&O
            if exchange in ["NFO", "BFO", "CDS", "BCD", "MCX", "NCDEX", "CRYPTO"]:
                lot_size = symbol_obj.lotsize or 1
                if quantity % lot_size != 0:
                    return (
                        False,
                        {
                            "status": "error",
                            "message": f"Quantity must be in multiples of lot size {lot_size}",
                            "mode": "analyze",
                        },
                        400,
                    )

            # Validate MIS orders - reject if after square-off time but before market open
            # Exception: Allow orders that reduce/close existing positions
            if product == "MIS":
                from datetime import time as dt_time

                from sandbox.squareoff_manager import SquareOffManager

                som = SquareOffManager()
                square_off_time = som.square_off_times.get(exchange)

                if square_off_time:
                    ist = pytz.timezone("Asia/Kolkata")
                    now = datetime.now(ist)
                    current_time = now.time()

                    # Market opens at 9:00 AM IST
                    market_open_time = dt_time(9, 0)

                    # Check if we're in the blocked period
                    # Two scenarios:
                    # 1. After square-off time same day: e.g., 15:20 (after 15:15 square-off)
                    # 2. Before market open next day: e.g., 02:00 (before 09:00 market open)
                    is_blocked = False
                    if current_time >= square_off_time:
                        # After square-off time - block until next day
                        is_blocked = True
                    elif current_time < market_open_time:
                        # Before market open - still blocked from yesterday
                        is_blocked = True

                    if is_blocked:
                        # Check if this order will reduce/close an existing OPEN position
                        existing_position = (
                            SandboxPositions.query.filter_by(
                                user_id=self.user_id,
                                symbol=symbol,
                                exchange=exchange,
                                product=product,
                            )
                            .filter(SandboxPositions.quantity != 0)
                            .first()
                        )

                        # Allow if reducing existing position
                        # BUY reduces short position (negative qty), SELL reduces long position (positive qty)
                        is_reducing = False
                        if existing_position:
                            if action == "BUY" and existing_position.quantity < 0:
                                is_reducing = True  # Covering short
                            elif action == "SELL" and existing_position.quantity > 0:
                                is_reducing = True  # Closing long

                        # Block only if opening/increasing position, allow if closing/reducing
                        if not is_reducing:
                            return (
                                False,
                                {
                                    "status": "error",
                                    "message": f"MIS orders cannot be placed after square-off time ({square_off_time.strftime('%H:%M')} IST). Trading resumes at 09:00 AM IST.",
                                    "mode": "analyze",
                                },
                                400,
                            )

            # Track validation for CNC SELL orders
            cnc_sell_rejection_reason = None

            # Validate SELL orders based on product type
            # CNC (delivery) requires existing positions/holdings, MIS (intraday) allows short selling
            if action == "SELL":
                if product == "CNC":
                    # CNC SELL orders require existing long positions or holdings
                    # Check existing position
                    existing_position = SandboxPositions.query.filter_by(
                        user_id=self.user_id, symbol=symbol, exchange=exchange, product=product
                    ).first()

                    # Check holdings (T+1 settled positions)
                    from database.sandbox_db import SandboxHoldings

                    existing_holdings = SandboxHoldings.query.filter_by(
                        user_id=self.user_id, symbol=symbol, exchange=exchange
                    ).first()

                    # Calculate total available quantity
                    # SIGNED on purpose. A CNC sell now leaves a negative day
                    # position until T+1 reduces the holding, so the holding
                    # still reads at full quantity for the rest of the session.
                    # Counting only positive positions would let the same shares
                    # be sold repeatedly: hold 70, sell 10 (position -10, holding
                    # still 70), and a naive check would offer 70 more.
                    position_qty = existing_position.quantity if existing_position else 0
                    holdings_qty = (
                        existing_holdings.quantity
                        if existing_holdings and existing_holdings.quantity > 0
                        else 0
                    )
                    total_available = position_qty + holdings_qty

                    if total_available <= 0:
                        cnc_sell_rejection_reason = f"Cannot sell {symbol} in CNC. No positions or holdings available. CNC (delivery) requires existing shares. Use MIS for intraday short selling."
                    elif quantity > total_available:
                        cnc_sell_rejection_reason = f"Cannot sell {quantity} shares of {symbol} in CNC. Only {total_available} shares available (Position: {position_qty}, Holdings: {holdings_qty})"
                    else:
                        logger.info(
                            f"CNC SELL validation passed: {symbol} - Available: {total_available} (Pos: {position_qty}, Hold: {holdings_qty}), Requested: {quantity}"
                        )

                elif product == "MIS":
                    # MIS allows short selling (negative positions) since it's intraday
                    logger.info(f"MIS SELL order: {symbol} - Short selling allowed for intraday")

            # Determine price for margin calculation based on order type
            margin_calculation_price = None
            cached_quote = None  # Cache quote for reuse in immediate execution
            trigger_price_met = False  # Set below for SL/SL-M; decides initial order_status

            # Check for existing position early (needed for fallback pricing)
            temp_existing_position = SandboxPositions.query.filter_by(
                user_id=self.user_id, symbol=symbol, exchange=exchange, product=product
            ).first()

            if price_type == "MARKET":
                # For MARKET orders, fetch current LTP for margin calculation
                # We need a valid price - reject order if unavailable (no hardcoded fallback)
                quote_fetch_success = False

                # Attempt 0: Use pre-fetched quote from batch call (basket orders)
                if prefetched_quote and prefetched_quote.get("ltp"):
                    try:
                        ltp_val = Decimal(str(prefetched_quote["ltp"]))
                        if ltp_val > 0:
                            margin_calculation_price = ltp_val
                            cached_quote = prefetched_quote
                            logger.debug(
                                f"Using pre-fetched LTP {margin_calculation_price} for MARKET order margin calculation"
                            )
                            quote_fetch_success = True
                    except Exception as e:
                        logger.debug(f"Pre-fetched quote unusable: {e}")

                # Attempt 1: Fetch live quote with retry
                if not quote_fetch_success:
                    for attempt in range(3):
                        try:
                            from sandbox.execution_engine import ExecutionEngine

                            engine = ExecutionEngine()
                            quote = engine._fetch_quote(symbol, exchange)
                            if quote and quote.get("ltp") and Decimal(str(quote["ltp"])) > 0:
                                margin_calculation_price = Decimal(str(quote["ltp"]))
                                cached_quote = quote  # Cache for immediate execution
                                logger.debug(
                                    f"Using LTP {margin_calculation_price} for MARKET order margin calculation"
                                )
                                quote_fetch_success = True
                                break
                        except Exception as e:
                            logger.debug(f"Quote fetch attempt {attempt + 1} failed: {e}")

                        # Wait before retry (0.3s, 0.6s, 0.9s)
                        if attempt < 2:
                            time.sleep(0.3 * (attempt + 1))

                # Attempt 2: Use position's last known LTP as fallback
                if not quote_fetch_success:
                    if (
                        temp_existing_position
                        and temp_existing_position.ltp
                        and temp_existing_position.ltp > 0
                    ):
                        margin_calculation_price = temp_existing_position.ltp
                        logger.warning(
                            f"Quote fetch failed, using last known price {margin_calculation_price} for {symbol}"
                        )
                        quote_fetch_success = True

                # Attempt 3: Reject order if no valid price available
                if not quote_fetch_success:
                    logger.error(
                        f"Cannot place MARKET order for {symbol} - unable to fetch current price"
                    )
                    return (
                        False,
                        {
                            "status": "error",
                            "message": f"Cannot place MARKET order for {symbol} - unable to fetch current price. Please try again later or use LIMIT order with a specific price.",
                            "mode": "analyze",
                        },
                        400,
                    )

            elif price_type == "LIMIT":
                # For LIMIT orders, use the limit price for margin calculation
                margin_calculation_price = price
                logger.debug(f"Using LIMIT price {margin_calculation_price} for margin calculation")

                # Fetch current LTP to check if this LIMIT order is marketable
                # Marketable = can be executed immediately at market price
                # Use pre-fetched quote if available, otherwise REST API with retry
                marketability_checked = False

                if prefetched_quote and prefetched_quote.get("ltp"):
                    try:
                        current_ltp = Decimal(str(prefetched_quote["ltp"]))
                        if current_ltp > 0:
                            if (action == "BUY" and current_ltp <= price) or (
                                action == "SELL" and current_ltp >= price
                            ):
                                cached_quote = prefetched_quote
                                logger.info(
                                    f"LIMIT order is marketable (pre-fetched): {action} limit={price}, LTP={current_ltp}"
                                )
                            marketability_checked = True
                    except Exception as e:
                        logger.debug(f"Pre-fetched marketability check failed: {e}")

                if not marketability_checked:
                    for attempt in range(3):
                        try:
                            from sandbox.execution_engine import ExecutionEngine

                            engine = ExecutionEngine()
                            quote = engine._fetch_quote(symbol, exchange)
                            if quote and quote.get("ltp") and Decimal(str(quote["ltp"])) > 0:
                                current_ltp = Decimal(str(quote["ltp"]))
                                if (action == "BUY" and current_ltp <= price) or (
                                    action == "SELL" and current_ltp >= price
                                ):
                                    cached_quote = quote
                                    logger.info(
                                        f"LIMIT order is marketable: {action} limit={price}, LTP={current_ltp}"
                                    )
                                break
                        except Exception as e:
                            logger.debug(f"Marketability check attempt {attempt + 1} failed: {e}")

                        if attempt < 2:
                            time.sleep(0.3 * (attempt + 1))

            elif price_type in ["SL", "SL-M"]:
                # For SL/SL-M orders, use trigger price for margin calculation
                # This represents the worst-case price at which order will be triggered
                margin_calculation_price = trigger_price
                logger.debug(
                    f"Using trigger price {margin_calculation_price} for {price_type} order margin calculation"
                )

                # Fetch current LTP to check if trigger is already met
                # If so, execute immediately instead of waiting for next tick
                # Use pre-fetched quote if available, otherwise REST API with retry
                #
                # trigger_price_met is tracked separately from cached_quote: on a
                # real exchange an SL/SL-M order rests in a distinct Stop-Loss
                # order book until the trigger price is touched, reported back as
                # order_status "trigger pending" (not "open" - that's reserved for
                # an order actually resting in the regular/normal book). cached_quote
                # only gets set when the order is immediately fillable (SL-M: trigger
                # met; SL: trigger AND limit both met) - trigger_price_met also
                # covers the case where the trigger fired but the limit didn't, which
                # should start the order as "open" (live in the book, unfilled)
                # rather than "trigger pending" (not in the book at all yet).
                trigger_checked = False
                trigger_price_met = False

                if prefetched_quote and prefetched_quote.get("ltp"):
                    try:
                        current_ltp = Decimal(str(prefetched_quote["ltp"]))
                        if current_ltp > 0:
                            trigger_met = False
                            if action == "BUY" and current_ltp >= trigger_price:
                                trigger_met = True
                            elif action == "SELL" and current_ltp <= trigger_price:
                                trigger_met = True

                            if trigger_met:
                                trigger_price_met = True
                                if price_type == "SL-M":
                                    cached_quote = prefetched_quote
                                    logger.info(
                                        f"SL-M trigger already met (pre-fetched): {action} trigger={trigger_price}, LTP={current_ltp}"
                                    )
                                elif price_type == "SL":
                                    if (action == "BUY" and current_ltp <= price) or (
                                        action == "SELL" and current_ltp >= price
                                    ):
                                        cached_quote = prefetched_quote
                                        logger.info(
                                            f"SL trigger+limit already met (pre-fetched): {action} trigger={trigger_price}, limit={price}, LTP={current_ltp}"
                                        )
                            trigger_checked = True
                    except Exception as e:
                        logger.debug(f"Pre-fetched SL trigger check failed: {e}")

                if not trigger_checked:
                    for attempt in range(3):
                        try:
                            from sandbox.execution_engine import ExecutionEngine

                            engine = ExecutionEngine()
                            quote = engine._fetch_quote(symbol, exchange)
                            if quote and quote.get("ltp") and Decimal(str(quote["ltp"])) > 0:
                                current_ltp = Decimal(str(quote["ltp"]))
                                trigger_met = False

                                if action == "BUY" and current_ltp >= trigger_price:
                                    trigger_met = True
                                elif action == "SELL" and current_ltp <= trigger_price:
                                    trigger_met = True

                                if trigger_met:
                                    trigger_price_met = True
                                    if price_type == "SL-M":
                                        cached_quote = quote
                                        logger.info(
                                            f"SL-M order trigger already met: {action} trigger={trigger_price}, LTP={current_ltp}"
                                        )
                                    elif price_type == "SL":
                                        if (action == "BUY" and current_ltp <= price) or (
                                            action == "SELL" and current_ltp >= price
                                        ):
                                            cached_quote = quote
                                            logger.info(
                                                f"SL order trigger+limit already met: {action} trigger={trigger_price}, limit={price}, LTP={current_ltp}"
                                            )
                                break
                        except Exception as e:
                            logger.debug(f"SL trigger check attempt {attempt + 1} failed: {e}")

                        if attempt < 2:
                            time.sleep(0.3 * (attempt + 1))

            # Validate that we have a valid price for margin calculation
            if not margin_calculation_price or margin_calculation_price <= 0:
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Invalid price for margin calculation. Please provide valid price/trigger_price for {price_type} order",
                        "mode": "analyze",
                    },
                    400,
                )

            # Calculate required margin using the appropriate price
            margin_required, margin_msg = self.fund_manager.calculate_margin_required(
                symbol, exchange, product, quantity, margin_calculation_price, action
            )

            if margin_required is None:
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Unable to calculate margin: {margin_msg}",
                        "mode": "analyze",
                    },
                    400,
                )

            # Check if this order will close/reduce/reverse an existing position
            existing_position = SandboxPositions.query.filter_by(
                user_id=self.user_id, symbol=symbol, exchange=exchange, product=product
            ).first()

            # Calculate margin to block based on position impact
            actual_margin_to_block = margin_required

            if existing_position and existing_position.quantity != 0:
                # Check if order is opposite to position direction
                if (existing_position.quantity > 0 and action == "SELL") or (
                    existing_position.quantity < 0 and action == "BUY"
                ):
                    # Opposite direction - will reduce or reverse position
                    existing_qty = abs(existing_position.quantity)
                    order_qty = quantity

                    if order_qty <= existing_qty:
                        # Order will only reduce/close position - no new margin needed
                        actual_margin_to_block = Decimal("0")
                        logger.info("Order will reduce position - no margin required")
                    else:
                        # Order will reverse position - only block margin for excess quantity
                        excess_qty = order_qty - existing_qty
                        actual_margin_to_block, _ = self.fund_manager.calculate_margin_required(
                            symbol, exchange, product, excess_qty, margin_calculation_price, action
                        )
                        logger.info(
                            f"Order will reverse position - margin for {excess_qty} shares: ₹{actual_margin_to_block}"
                        )

            # The Sandbox ledger persists eight fractional places. Round a
            # positive reservation upward once here, then use this identical
            # amount for the funds debit and the order's cancellation record.
            actual_margin_to_block = quantize_margin_reservation(actual_margin_to_block)

            # Check margin availability and block margin if needed
            # Margin is required for:
            # - All BUY orders (long positions)
            # - SELL orders for options (selling options requires margin)
            # - SELL orders for futures (short selling futures requires margin)
            # - SELL orders for equity in MIS (intraday short selling requires margin)
            # - SELL orders for equity in NRML (if short selling is allowed)
            # Note: SELL orders for equity in CNC don't need margin blocking (selling owned shares)
            should_block_margin = False

            if action == "BUY":
                # All BUY orders require margin
                should_block_margin = True
            elif action == "SELL":
                if is_option(symbol, exchange):
                    # Selling options requires margin
                    should_block_margin = True
                elif is_future(symbol, exchange):
                    # Short selling futures requires margin
                    should_block_margin = True
                elif product in ["MIS", "NRML"]:
                    # Intraday/margin short selling of equity requires margin
                    should_block_margin = True
                # CNC SELL doesn't need margin (selling owned shares)

            if should_block_margin:
                if actual_margin_to_block > 0:
                    # Check and block margin only for new exposure
                    can_trade, margin_check_msg = self.fund_manager.check_margin_available(
                        actual_margin_to_block
                    )
                    if not can_trade:
                        return (
                            False,
                            {"status": "error", "message": margin_check_msg, "mode": "analyze"},
                            400,
                        )

                    # Staged, not committed: the margin lands in the order's own
                    # commit below, or not at all. block_margin committed here,
                    # so anything failing before the order row was written (an
                    # id clash on the insert, a database error) was rolled back
                    # by the handler while the margin stayed blocked, with no
                    # order to release it. The GTT paths stage the same way.
                    success, block_msg = self.fund_manager.stage_margin_delta(
                        actual_margin_to_block,
                        f"Order: {symbol} {action} {quantity}",
                    )
                    if not success:
                        db_session.rollback()
                        return (
                            False,
                            {"status": "error", "message": block_msg, "mode": "analyze"},
                            400,
                        )
                    logger.info(
                        f"Blocked margin ₹{actual_margin_to_block} for {symbol} {action} {quantity} order"
                    )
                else:
                    logger.info(
                        f"No margin to block for {symbol} {action} - will reduce existing position"
                    )
            else:
                logger.info(
                    f"No margin blocking required for {symbol} {action} {product} (CNC SELL of owned shares)"
                )
                # Nothing was blocked, so the order must not claim otherwise.
                # actual_margin_to_block is computed above for every order, but
                # it is only ever debited when should_block_margin is true.
                # Recording the notional here would let _update_position copy it
                # onto the resulting position and later "release" margin that was
                # never taken -- inventing cash. Harmless while a CNC sell never
                # created a position; real once one does.
                actual_margin_to_block = Decimal("0")

            # Generate unique order ID
            orderid = self._generate_order_id()

            # Check if order should be rejected (CNC SELL validation failed)
            if cnc_sell_rejection_reason:
                # Create rejected order for audit trail
                # For MARKET orders, store the LTP we used for margin calculation as reference price
                order_price_to_store = margin_calculation_price if price_type == "MARKET" else price

                order = SandboxOrders(
                    orderid=orderid,
                    user_id=self.user_id,
                    strategy=strategy,
                    symbol=symbol,
                    exchange=exchange,
                    action=action,
                    quantity=quantity,
                    price=order_price_to_store,
                    trigger_price=trigger_price,
                    price_type=price_type,
                    product=product,
                    order_status="rejected",
                    average_price=None,
                    filled_quantity=0,
                    pending_quantity=0,
                    rejection_reason=cnc_sell_rejection_reason,
                    margin_blocked=Decimal("0"),  # Rejected orders never release margin
                    # Deliberately NOT correlated to the GTT leg. The column is
                    # unique and recovery reads it as proof the GTT fired, so a
                    # rejected attempt claiming it would both mark the GTT
                    # triggered and permanently block that leg from ever
                    # ordering again. Rejections are audited via the order's own
                    # strategy/rejection_reason instead.
                    order_timestamp=datetime.now(pytz.timezone("Asia/Kolkata")),
                )

                db_session.add(order)
                db_session.commit()

                logger.info(
                    f"Order rejected: {orderid} - {symbol} {action} {quantity} - Reason: {cnc_sell_rejection_reason}"
                )

                self._publish_order_update_event(
                    order, order_status="rejected", rejection_reason=cnc_sell_rejection_reason
                )

                return (
                    False,
                    {
                        "status": "error",
                        "orderid": orderid,
                        "message": cnc_sell_rejection_reason,
                        "mode": "analyze",
                    },
                    400,
                )

            # Create order record (for accepted orders)
            # For MARKET orders, store the LTP we used for margin calculation as reference price
            order_price_to_store = margin_calculation_price if price_type == "MARKET" else price

            # SQLite retains the original Decimal bind value despite the ORM's
            # two-decimal result mapping. Fixed-scale databases must have enough
            # physical scale or reject the order rather than silently alter its
            # reference/trigger price.
            ensure_decimal_precision_supported(
                SandboxOrders,
                {
                    "price": Decimal(str(order_price_to_store))
                    if order_price_to_store is not None
                    else None,
                    "trigger_price": Decimal(str(trigger_price))
                    if trigger_price is not None
                    else None,
                },
            )

            # SL/SL-M orders whose trigger hasn't fired yet start life resting in
            # the exchange's Stop-Loss order book, not the regular order book -
            # mirrored here as "trigger pending" rather than "open" (matches the
            # live broker vocabulary in broker/zerodha/streaming/
            # zerodha_order_adapter.py's _STATUS_MAP and docs/api/
            # websocket-streaming/order-updates.md). An SL/SL-M order whose
            # trigger was already met at placement time (trigger_price_met) skips
            # this state entirely, exactly like a real exchange releasing it from
            # the SL book immediately - it starts "open" same as today.
            initial_order_status = "open"
            if price_type in ("SL", "SL-M") and not trigger_price_met:
                initial_order_status = "trigger pending"

            order = SandboxOrders(
                orderid=orderid,
                user_id=self.user_id,
                strategy=strategy,
                symbol=symbol,
                exchange=exchange,
                action=action,
                quantity=quantity,
                price=order_price_to_store,
                trigger_price=trigger_price,
                price_type=price_type,
                product=product,
                order_status=initial_order_status,
                average_price=None,
                filled_quantity=0,
                pending_quantity=quantity,
                rejection_reason=None,
                # NULL is an explicit zero reservation; migrated legacy rows
                # have 0.00 and still use the recalculation fallback.
                # Use SQL NULL explicitly so the mapped Python default does not
                # replace the zero-reservation sentinel with 0.00.
                # Write the precise reservation separately after INSERT. The
                # mapped DECIMAL(10,2) type would otherwise quantize it.
                margin_blocked=null(),
                gtt_leg_id=order_data.get("gtt_leg_id"),
                order_timestamp=datetime.now(pytz.timezone("Asia/Kolkata")),
            )

            db_session.add(order)
            db_session.flush()

            _persist_order_decimal_fields(
                order,
                {
                    "margin_blocked": actual_margin_to_block
                    if actual_margin_to_block > 0
                    else None,
                },
            )
            db_session.commit()

            logger.info(f"Order placed: {orderid} - {symbol} {action} {quantity} @ {price_type}")

            # Announce the accepted order on the real-time order-update stream,
            # matching live-broker behaviour — brokers push an "open" (or
            # "trigger pending" for SL/SL-M) event when an order enters their
            # OMS. MARKET / marketable orders will follow up with "complete"
            # moments later, exactly like a live feed does.
            self._publish_order_update_event(order, order_status=initial_order_status)

            # Execute orders immediately when conditions are already met
            # MARKET: always immediate, LIMIT: if marketable, SL/SL-M: if trigger already met
            # This must happen BEFORE notifying the WebSocket engine to prevent
            # duplicate execution (WebSocket tick arriving before immediate execution completes)
            if price_type == "MARKET" or (cached_quote and price_type in ["LIMIT", "SL", "SL-M"]):
                try:
                    from sandbox.execution_engine import ExecutionEngine, quote_looks_stale

                    exec_engine = ExecutionEngine()

                    # Stale-quote guard (issue #1638): if the quote's LTP
                    # contradicts its own day OHLC, skip the immediate fill and
                    # leave the order open -- the WebSocket/polling engines will
                    # fill it once a coherent quote arrives. MARKET orders get
                    # the same guard inside _process_order; this covers the
                    # marketable LIMIT / SL / SL-M branches below, which call
                    # _execute_order directly.
                    if cached_quote and quote_looks_stale(cached_quote):
                        logger.warning(
                            f"Deferring immediate execution of {orderid} ({symbol}): quote LTP "
                            f"{cached_quote.get('ltp')} is outside its own day range "
                            f"[{cached_quote.get('low')}, {cached_quote.get('high')}] "
                            f"-- treating as stale (see issue #1638)"
                        )
                        cached_quote = None

                    # Use cached quote from earlier check (already fetched above)
                    if cached_quote:
                        ltp = Decimal(str(cached_quote.get("ltp", 0)))

                        if price_type == "LIMIT":
                            # Marketable LIMIT: fill at LTP (market price), not limit price
                            # In real exchanges, a marketable limit order gets price improvement
                            # e.g., BUY LIMIT 1500, LTP 1417 → fills at 1417
                            if ltp > 0:
                                exec_engine._execute_order(order, ltp)
                                logger.info(
                                    f"Marketable limit order {orderid} executed at LTP {ltp} (limit was {price})"
                                )
                            else:
                                logger.warning(
                                    f"Invalid LTP in cached quote for {symbol}, order remains open"
                                )
                        elif price_type in ["SL", "SL-M"]:
                            # SL/SL-M with trigger already met: execute at LTP
                            if ltp > 0:
                                exec_engine._execute_order(order, ltp)
                                logger.info(
                                    f"{price_type} order {orderid} executed at LTP {ltp} (trigger already met)"
                                )
                            else:
                                logger.warning(
                                    f"Invalid LTP in cached quote for {symbol}, order remains open"
                                )
                        else:
                            # MARKET order: process normally (fills at bid/ask or LTP)
                            exec_engine._process_order(order, cached_quote)
                            logger.info(f"Market order {orderid} executed immediately")
                    else:
                        logger.warning(
                            f"Could not fetch quote for {symbol} on {exchange}, order remains open"
                        )
                except Exception as e:
                    logger.exception(f"Error executing order immediately: {e}")
                    # Order remains in 'open' status if execution fails

            # Only notify WebSocket execution engine for orders that are STILL
            # pending (open or trigger pending - not already executed
            # immediately above). This prevents the WebSocket engine from
            # re-executing an already completed order, while still tick-monitoring
            # trigger-pending SL/SL-M orders for their trigger price.
            db_session.refresh(order)
            if order.order_status in ("open", "trigger pending"):
                try:
                    from sandbox.websocket_execution_engine import (
                        is_websocket_execution_engine_running,
                        peek_websocket_execution_engine,
                    )

                    if is_websocket_execution_engine_running():
                        # peek: an engine stopped since the check is not
                        # recreated just to be told about this order.
                        ws_engine = peek_websocket_execution_engine()
                        if ws_engine is not None:
                            ws_engine.notify_order_placed(order)
                except Exception as e:
                    logger.debug(f"WebSocket execution engine notification skipped: {e}")

            return True, {"status": "success", "orderid": orderid, "mode": "analyze"}, 200

        except Exception as e:
            db_session.rollback()
            logger.exception(f"Error placing order: {e}")
            return (
                False,
                {"status": "error", "message": f"Error placing order: {str(e)}", "mode": "analyze"},
                500,
            )

    def modify_order(self, orderid, new_data):
        """
        Modify an existing open order

        Args:
            orderid: str - Order ID to modify
            new_data: dict - New order parameters (quantity, price, trigger_price)

        Returns:
            tuple: (success: bool, response: dict, status_code: int)
        """
        try:
            # Get existing order
            order = SandboxOrders.query.filter_by(orderid=orderid, user_id=self.user_id).first()

            if not order:
                return (
                    False,
                    {"status": "error", "message": f"Order {orderid} not found", "mode": "analyze"},
                    404,
                )

            # Orders resting in the exchange's regular book (open) or its
            # Stop-Loss book (trigger pending) can both be modified on a real
            # exchange - only a terminal status (complete/cancelled/rejected)
            # blocks it.
            if order.order_status not in ("open", "trigger pending"):
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Cannot modify order in {order.order_status} status",
                        "mode": "analyze",
                    },
                    400,
                )

            # Work out the new parameters. Nothing is written until all of them
            # are valid, and then only while the order is still pending.
            changes = {}
            if "quantity" in new_data:
                new_quantity = int(new_data["quantity"])
                # Validate lot size (from cache)
                symbol_obj = get_symbol_info(order.symbol, order.exchange)
                if symbol_obj and order.exchange in [
                    "NFO",
                    "BFO",
                    "CDS",
                    "BCD",
                    "MCX",
                    "NCDEX",
                    "CRYPTO",
                ]:
                    lot_size = symbol_obj.lotsize or 1
                    if new_quantity % lot_size != 0:
                        return (
                            False,
                            {
                                "status": "error",
                                "message": f"Quantity must be in multiples of lot size {lot_size}",
                                "mode": "analyze",
                            },
                            400,
                        )
                changes["quantity"] = new_quantity
                changes["pending_quantity"] = new_quantity

            # Only accept the fields that apply to this order's price_type:
            #   MARKET -> none, LIMIT -> price, SL -> price+trigger, SL-M -> trigger
            allows_price = order.price_type in ("LIMIT", "SL")
            allows_trigger = order.price_type in ("SL", "SL-M")

            if "price" in new_data and new_data["price"]:
                if not allows_price:
                    return (
                        False,
                        {
                            "status": "error",
                            "message": f"{order.price_type} orders do not accept a price",
                            "mode": "analyze",
                        },
                        400,
                    )
                changes["price"] = Decimal(str(new_data["price"]))

            if "trigger_price" in new_data and new_data["trigger_price"]:
                if not allows_trigger:
                    return (
                        False,
                        {
                            "status": "error",
                            "message": f"{order.price_type} orders do not accept a trigger_price",
                            "mode": "analyze",
                        },
                        400,
                    )
                changes["trigger_price"] = Decimal(str(new_data["trigger_price"]))

            # Write only what actually changes, as the ORM's flush did, and only
            # while the order still rests: a fill or cancel that landed since it
            # was read wins, instead of this write quietly changing the terms of
            # an order that has already left the book.
            values = {
                name: value for name, value in changes.items() if value != getattr(order, name)
            }
            values["update_timestamp"] = datetime.now(pytz.timezone("Asia/Kolkata"))
            modified = db_session.execute(
                update(SandboxOrders)
                .where(
                    SandboxOrders.id == order.id,
                    SandboxOrders.order_status.in_(_PENDING_STATUSES),
                )
                .values(**values),
                execution_options={"synchronize_session": False},
            )
            if modified.rowcount != 1:
                db_session.rollback()
                db_session.refresh(order)
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Cannot modify order in {order.order_status} status",
                        "mode": "analyze",
                    },
                    400,
                )

            db_session.commit()

            logger.info(f"Order modified: {orderid}")

            return (
                True,
                {
                    "status": "success",
                    "orderid": orderid,
                    "message": "Order modified successfully",
                    "mode": "analyze",
                },
                200,
            )

        except Exception as e:
            db_session.rollback()
            logger.exception(f"Error modifying order {orderid}: {e}")
            return (
                False,
                {
                    "status": "error",
                    "message": f"Error modifying order: {str(e)}",
                    "mode": "analyze",
                },
                500,
            )

    def cancel_order(self, orderid):
        """
        Cancel an existing open order

        Args:
            orderid: str - Order ID to cancel

        Returns:
            tuple: (success: bool, response: dict, status_code: int)
        """
        try:
            # Get existing order
            order = SandboxOrders.query.filter_by(orderid=orderid, user_id=self.user_id).first()

            if not order:
                return (
                    False,
                    {"status": "error", "message": f"Order {orderid} not found", "mode": "analyze"},
                    404,
                )

            # Orders resting in the exchange's regular book (open) or its
            # Stop-Loss book (trigger pending) can both be cancelled on a real
            # exchange - only a terminal status (complete/cancelled/rejected)
            # blocks it.
            if order.order_status not in ("open", "trigger pending"):
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Cannot cancel order in {order.order_status} status",
                        "mode": "analyze",
                    },
                    400,
                )

            # What to release is worked out before the status changes: the
            # fallback below can fetch a quote, and the cancel itself holds the
            # database's write lock until it commits.
            release_amount = None
            release_note = None

            # Read reservation and fallback price with a high-precision result
            # type. ORM attributes use the model's two-decimal display scale.
            precision_row = db_session.execute(
                select(
                    type_coerce(SandboxOrders.margin_blocked, LEDGER_NUMERIC).label(
                        "margin_blocked"
                    ),
                    type_coerce(SandboxOrders.price, LEDGER_NUMERIC).label("price"),
                ).where(SandboxOrders.id == order.id)
            ).first()
            recorded_amount = precision_row.margin_blocked if precision_row else None
            recorded_order_price = precision_row.price if precision_row else None

            # New zero reservations are stored as NULL; old migrations used
            # zero as the column default, so those rows still need fallback.
            has_recorded_margin = recorded_amount is None or recorded_amount > 0

            # Rows created before the NULL sentinel can still be recognized as
            # no-margin closes while their position is open. Other legacy zeros
            # use the recalculation fallback.
            if not has_recorded_margin and recorded_amount == 0:
                position = SandboxPositions.query.filter_by(
                    user_id=self.user_id,
                    symbol=order.symbol,
                    exchange=order.exchange,
                    product=order.product,
                ).first()
                has_recorded_margin = bool(
                    position
                    and position.quantity != 0
                    and order.quantity <= abs(position.quantity)
                    and (
                        (position.quantity > 0 and order.action == "SELL")
                        or (position.quantity < 0 and order.action == "BUY")
                    )
                )

            if has_recorded_margin:
                if recorded_amount and recorded_amount > 0:
                    release_amount = recorded_amount
                    release_note = (
                        f"Released margin ₹{recorded_amount} for cancelled order {orderid}"
                    )
                else:
                    release_note = f"No margin to release for cancelled order {orderid}"
            else:
                # Fallback for old orders without margin_blocked field
                # Need to recalculate margin that was blocked based on order parameters
                # Get symbol info to determine if margin was blocked for this order (from cache)
                symbol_obj = get_symbol_info(order.symbol, order.exchange)

                if symbol_obj:
                    # Determine if this order would have had margin blocked
                    should_release_margin = False

                    if order.action == "BUY":
                        should_release_margin = True
                    elif order.action == "SELL":
                        if is_option(order.symbol, order.exchange) or is_future(
                            order.symbol, order.exchange
                        ):
                            should_release_margin = True
                        elif order.product in ["MIS", "NRML"]:
                            should_release_margin = True

                    if should_release_margin:
                        # Get price for margin calculation
                        if not order.price:
                            # If price is not set (old MARKET orders), fetch current LTP
                            try:
                                from sandbox.execution_engine import ExecutionEngine

                                engine = ExecutionEngine()
                                quote = engine._fetch_quote(order.symbol, order.exchange)
                                if quote and quote.get("ltp"):
                                    order_price = Decimal(str(quote["ltp"]))
                                else:
                                    logger.error(
                                        f"Cannot fetch LTP for {order.symbol} to calculate margin release"
                                    )
                                    order_price = Decimal("0")
                            except Exception as e:
                                logger.exception(f"Error fetching quote for margin release: {e}")
                                order_price = Decimal("0")
                        else:
                            order_price = recorded_order_price

                        # Calculate margin that was blocked
                        if order_price > 0:
                            margin_blocked, _ = self.fund_manager.calculate_margin_required(
                                order.symbol,
                                order.exchange,
                                order.product,
                                order.quantity,
                                order_price,
                                order.action,
                            )
                            if margin_blocked:
                                release_amount = quantize_margin_reservation(margin_blocked)
                                release_note = f"Released calculated margin ₹{release_amount} for cancelled order {orderid}"
                    else:
                        release_note = f"No margin to release for cancelled order {orderid} ({order.action} {order.product})"

            # The cancel is one conditional UPDATE: it happens only if the order
            # still rests. Cancelling from a copy let two cancels (the user and
            # the square-off job, cancel-all and a single cancel) both release
            # the margin, and a cancel racing a fill release margin the new
            # position still held.
            cancelled = db_session.execute(
                update(SandboxOrders)
                .where(
                    SandboxOrders.id == order.id,
                    SandboxOrders.order_status.in_(_PENDING_STATUSES),
                )
                .values(
                    order_status="cancelled",
                    update_timestamp=datetime.now(pytz.timezone("Asia/Kolkata")),
                ),
                execution_options={"synchronize_session": False},
            )
            if cancelled.rowcount != 1:
                db_session.rollback()
                db_session.refresh(order)
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Cannot cancel order in {order.order_status} status",
                        "mode": "analyze",
                    },
                    400,
                )

            # Stage the release in the same transaction as the cancel claim.
            # release_margin() commits or rolls back on its own, so calling it
            # here could undo the claim and still let this method report 200.
            if release_amount is not None:
                released, reason = self.fund_manager.stage_release_margin(
                    release_amount,
                    0,
                    f"Order cancelled: {orderid}",
                    log=False,
                )
                if not released:
                    db_session.rollback()
                    return (
                        False,
                        {
                            "status": "error",
                            "message": (
                                f"Cannot cancel order: {reason}. The order remains open; "
                                "check its status before trying again."
                            ),
                            "mode": "analyze",
                        },
                        409,
                    )

            db_session.commit()

            if release_note:
                logger.info(release_note)

            logger.info(f"Order cancelled: {orderid}")

            self._publish_order_update_event(order, order_status="cancelled")

            return (
                True,
                {
                    "status": "success",
                    "orderid": orderid,
                    "message": "Order cancelled successfully",
                    "mode": "analyze",
                },
                200,
            )

        except Exception as e:
            db_session.rollback()
            logger.exception(f"Error cancelling order {orderid}: {e}")
            return (
                False,
                {
                    "status": "error",
                    "message": f"Error cancelling order: {str(e)}",
                    "mode": "analyze",
                },
                500,
            )

    def _publish_order_update_event(self, order, order_status, rejection_reason=""):
        """Publish OrderUpdateEvent for a sandbox order transition (rejection
        at placement, cancellation) so the real-time order-update channel
        (socketio + websocket_proxy relay, see subscribers/wsproxy_subscriber.py)
        picks it up. Error-isolated — never let event-bus failures break order
        placement/cancellation.
        """
        try:
            from events import OrderUpdateEvent
            from utils.event_bus import bus

            bus.publish(
                OrderUpdateEvent(
                    mode="analyze",
                    api_type="sandbox.order_update",
                    request_data={"user_id": self.user_id} if self.user_id else {},
                    broker="sandbox",
                    orderid=order.orderid,
                    symbol=order.symbol,
                    exchange=order.exchange,
                    action=order.action,
                    quantity=int(order.quantity),
                    price=float(order.price or 0),
                    pricetype=order.price_type or "",
                    trigger_price=float(order.trigger_price or 0),
                    product=order.product,
                    order_status=order_status,
                    rejection_reason=rejection_reason,
                )
            )
        except Exception as pub_err:
            logger.debug(f"Failed to publish OrderUpdateEvent for {order.orderid}: {pub_err}")

    def get_orderbook(self):
        """Get all orders for the user for current session only"""
        try:
            import os
            from datetime import datetime, timedelta
            from datetime import time as dt_time

            # Get session expiry time from config (e.g., '03:00')
            session_expiry_str = os.getenv("SESSION_EXPIRY_TIME", "03:00")
            expiry_hour, expiry_minute = map(int, session_expiry_str.split(":"))

            # Get current time
            now = datetime.now()
            today = now.date()

            # Calculate session start time
            # If current time is before session expiry (e.g., before 3 AM),
            # session started yesterday at expiry time
            session_expiry_time = dt_time(expiry_hour, expiry_minute)

            if now.time() < session_expiry_time:
                # We're in the early morning before session expiry
                # Session started yesterday at expiry time
                session_start = datetime.combine(today - timedelta(days=1), session_expiry_time)
            else:
                # We're after session expiry time
                # Session started today at expiry time
                session_start = datetime.combine(today, session_expiry_time)

            orders = (
                SandboxOrders.query.filter(
                    SandboxOrders.user_id == self.user_id,
                    SandboxOrders.order_timestamp >= session_start,
                )
                .order_by(SandboxOrders.order_timestamp.desc())
                .all()
            )

            orderbook = []
            for order in orders:
                orderbook.append(
                    {
                        "orderid": order.orderid,
                        "symbol": order.symbol,
                        "exchange": order.exchange,
                        "action": order.action,
                        "quantity": order.quantity,
                        "price": float(order.price) if order.price else 0.0,
                        "trigger_price": float(order.trigger_price) if order.trigger_price else 0.0,
                        "pricetype": order.price_type,  # Match broker API format
                        "product": order.product,
                        "order_status": api_order_status(order.order_status),
                        "average_price": float(order.average_price) if order.average_price else 0.0,
                        "filled_quantity": order.filled_quantity,
                        "pending_quantity": order.pending_quantity,
                        "rejection_reason": order.rejection_reason
                        or "",  # Include rejection reason
                        "timestamp": order.order_timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                        "strategy": order.strategy or "",
                    }
                )

            # Calculate statistics
            statistics = self._calculate_order_statistics(orders)

            return (
                True,
                {
                    "status": "success",
                    "data": {"orders": orderbook, "statistics": statistics},
                    "mode": "analyze",
                },
                200,
            )

        except Exception as e:
            logger.exception(f"Error getting orderbook: {e}")
            return (
                False,
                {
                    "status": "error",
                    "message": f"Error getting orderbook: {str(e)}",
                    "mode": "analyze",
                },
                500,
            )

    def get_order_status(self, orderid):
        """Get status of a specific order"""
        try:
            order = SandboxOrders.query.filter_by(orderid=orderid, user_id=self.user_id).first()

            if not order:
                return (
                    False,
                    {"status": "error", "message": f"Order {orderid} not found", "mode": "analyze"},
                    404,
                )

            return (
                True,
                {
                    "status": "success",
                    "data": {
                        "orderid": order.orderid,
                        "symbol": order.symbol,
                        "exchange": order.exchange,
                        "action": order.action,
                        "quantity": order.quantity,
                        "price": float(order.price) if order.price else 0.0,
                        "trigger_price": float(order.trigger_price) if order.trigger_price else 0.0,
                        "price_type": order.price_type,
                        "product": order.product,
                        "order_status": api_order_status(order.order_status),
                        "average_price": float(order.average_price) if order.average_price else 0.0,
                        "filled_quantity": order.filled_quantity,
                        "pending_quantity": order.pending_quantity,
                        "timestamp": order.order_timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                        "strategy": order.strategy or "",
                    },
                    "mode": "analyze",
                },
                200,
            )

        except Exception as e:
            logger.exception(f"Error getting order status: {e}")
            return (
                False,
                {
                    "status": "error",
                    "message": f"Error getting order status: {str(e)}",
                    "mode": "analyze",
                },
                500,
            )

    def _validate_order(self, order_data):
        """Validate order parameters"""
        required_fields = ["symbol", "exchange", "action", "quantity", "price_type", "product"]

        for field in required_fields:
            if field not in order_data or not order_data[field]:
                return False, f"Missing required field: {field}"

        # Validate action
        if order_data["action"].upper() not in ["BUY", "SELL"]:
            return False, "Invalid action. Must be BUY or SELL"

        # Validate price_type
        if order_data["price_type"].upper() not in ["MARKET", "LIMIT", "SL", "SL-M"]:
            return False, "Invalid price_type. Must be MARKET, LIMIT, SL, or SL-M"

        # Validate product
        if order_data["product"].upper() not in ["CNC", "NRML", "MIS"]:
            return False, "Invalid product. Must be CNC, NRML, or MIS"

        # Validate product-exchange compatibility
        exchange = order_data["exchange"].upper()
        product = order_data["product"].upper()

        # Equity exchanges (NSE/BSE cash segment): Only CNC and MIS allowed
        if exchange in ["NSE", "BSE"]:
            if product == "NRML":
                return (
                    False,
                    f"NRML product not allowed for {exchange} equity segment. Use CNC for delivery or MIS for intraday.",
                )

        # Derivatives exchanges (F&O, Commodity, Currency): Only NRML and MIS allowed
        if exchange in ["NFO", "BFO", "MCX", "CDS", "BCD", "NCDEX", "CRYPTO"]:
            if product == "CNC":
                return (
                    False,
                    f"CNC product not allowed for {exchange} derivatives segment. Use NRML for carryforward or MIS for intraday.",
                )

        # Validate quantity
        try:
            quantity = int(order_data["quantity"])
            if quantity <= 0:
                return False, "Quantity must be positive"
        except (ValueError, TypeError):
            return False, "Invalid quantity"

        # Validate price for LIMIT and SL orders
        if order_data["price_type"].upper() in ["LIMIT", "SL"]:
            if "price" not in order_data or not order_data["price"]:
                return False, f"{order_data['price_type']} orders require price"
            try:
                price = float(order_data["price"])
                if price <= 0:
                    return False, "Price must be positive"
            except (ValueError, TypeError):
                return False, "Invalid price"

        # Validate trigger_price for SL and SL-M orders
        if order_data["price_type"].upper() in ["SL", "SL-M"]:
            if "trigger_price" not in order_data or not order_data["trigger_price"]:
                return False, f"{order_data['price_type']} orders require trigger_price"
            try:
                trigger_price = float(order_data["trigger_price"])
                if trigger_price <= 0:
                    return False, "Trigger price must be positive"
            except (ValueError, TypeError):
                return False, "Invalid trigger_price"

        # Validate exchange — use the central VALID_EXCHANGES so adding a new
        # exchange (NCO, GLOBAL_INDEX, ...) is a one-place change in
        # utils/constants.py.
        if order_data["exchange"].upper() not in VALID_EXCHANGES:
            return False, f"Invalid exchange. Must be one of {', '.join(VALID_EXCHANGES)}"

        return True, "Validation passed"

    def _generate_order_id(self):
        """
        Generate unique order ID in format: YYMMDD + 8-digit sequence
        Example: 26101250400000 (Year 2026, Oct 12th, 14:00:00.000 IST)

        The sequence is the millisecond of the IST day (at most 86,399,999, so
        it fits in eight digits), raised to one past the last id this process
        issued, so two orders in the same millisecond still differ. An id
        already stored is skipped, which covers a restart and the random ids
        the previous scheme issued earlier the same day.

        The previous scheme combined the microsecond field with a random number
        from 0 to 99. The hour, minute and second never reached the id, so every
        order on a day drew from the same hundred million values, and a clash
        failed the insert after the order's margin was already blocked.
        """
        global _last_order_day, _last_order_seq

        now = datetime.now(pytz.timezone("Asia/Kolkata"))
        date_prefix = now.strftime("%y%m%d")  # YYMMDD format
        ms_of_day = (
            now.hour * 3600 + now.minute * 60 + now.second
        ) * 1000 + now.microsecond // 1000

        while True:
            with _order_id_lock:
                if _last_order_day != date_prefix:
                    _last_order_day = date_prefix
                    _last_order_seq = -1
                _last_order_seq = max(ms_of_day, _last_order_seq + 1)
                orderid = f"{date_prefix}{_last_order_seq:08d}"

            # Outside the lock: no other thread can be handed this id, and the
            # lookup is the only I/O. The orderid column is uniquely indexed.
            taken = (
                db_session.query(SandboxOrders.id).filter(SandboxOrders.orderid == orderid).first()
            )
            if taken is None:
                return orderid

    def _calculate_order_statistics(self, orders):
        """Calculate order statistics matching broker API format"""
        # Count orders by action
        total_buy_orders = sum(1 for o in orders if o.action == "BUY")
        total_sell_orders = sum(1 for o in orders if o.action == "SELL")

        # Count orders by the status the order book reports, so an SL or SL-M
        # order waiting for its trigger counts as open, as it reads in the book.
        statuses = [api_order_status(o.order_status) for o in orders]
        total_completed_orders = statuses.count("complete")
        total_open_orders = statuses.count("open")
        total_rejected_orders = statuses.count("rejected")

        return {
            "total_buy_orders": total_buy_orders,
            "total_sell_orders": total_sell_orders,
            "total_completed_orders": total_completed_orders,
            "total_open_orders": total_open_orders,
            "total_rejected_orders": total_rejected_orders,
        }
