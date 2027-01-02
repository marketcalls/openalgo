# sandbox/execution_engine.py
"""
Execution Engine - Monitors and executes pending orders

Features:
- Background order monitoring (every 5 seconds configurable)
- Real-time quote fetching from broker
- Order execution based on price type (MARKET, LIMIT, SL, SL-M)
- Trade creation and position updates
- Rate limit compliance (10 orders/second, 50 API calls/second)
- Batch processing for efficiency
"""

import os
import sys
import threading
import time
import uuid
from datetime import datetime
from decimal import Decimal

import pytz
from sqlalchemy import update

# Add parent directory to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.auth_db import get_auth_token_broker
from database.sandbox_db import (
    SandboxOrders,
    SandboxPositions,
    SandboxTrades,
    db_session,
)
from database.sandbox_types import as_number
from sandbox.charges import CHARGE_COLUMNS, NO_CHARGES, paisa
from sandbox.contract_size import SIZE_UNKNOWN_MESSAGE, contract_size, size_to_keep
from sandbox.fund_manager import (
    FUNDS_BUSY_MESSAGE,
    FundManager,
    reconcile_margin,
    validate_margin_consistency,
)
from sandbox.resting_orders import (
    PENDING_ORDER_STATUSES,
    awaits_trigger,
    opening_quantity,
    required_margin,
    reserved_margin,
)
from sandbox.stop_triggers import forget_touch, record_touch
from services.quotes_service import get_multiquotes, get_quotes
from utils.logging import get_logger

logger = get_logger(__name__)


def claim_order_fill(order, execution_price, now):
    """Mark an order complete if, and only if, it is still pending.

    The fill decision used to be a check (no trade exists yet) followed by an
    insert and a status write made on the caller's in-memory object. The
    websocket dispatch thread, the polling engine, its fallback thread and a
    request placing a marketable order can all reach the same order, and two
    of them could both pass the check and both insert a trade: one order,
    filled twice, with the position and margin doubled. The order row is now
    the claim: one conditional UPDATE, which SQLite serialises, and only the
    caller whose UPDATE matched the pending row goes on to write the trade.

    Nothing is committed here. The UPDATE starts this session's write
    transaction, so nothing else can change the row until the caller commits
    or rolls back.

    Args:
        order: The SandboxOrders row being filled.
        execution_price: The fill price.
        now: The timestamp to record.

    Returns:
        True if this caller owns the fill.
    """
    result = db_session.execute(
        update(SandboxOrders)
        .where(
            SandboxOrders.id == order.id,
            SandboxOrders.order_status.in_(PENDING_ORDER_STATUSES),
        )
        .values(
            order_status="complete",
            average_price=execution_price,
            filled_quantity=SandboxOrders.quantity,
            pending_quantity=0,
            update_timestamp=now,
        ),
        execution_options={"synchronize_session": False},
    )
    if result.rowcount != 1:
        return False
    forget_touch(order)
    return True


def _order_terms(order):
    """What a fill decision was evaluated against, to detect a modify in between."""
    return (order.quantity, order.price, order.trigger_price, order.price_type, order.action)


def quote_looks_stale(quote) -> bool:
    """Return True when a quote's LTP contradicts its own OHLC range.

    Guards against filling at a stale last-traded price (issue #1638): for a
    symbol that has not printed a fresh tick, the broker's REST quote can carry
    a last_price that is days or weeks old while the same payload's day-OHLC is
    current. Observed fill at 1047.60 against a day low of 1262 -- a fake +22%
    P&L. An LTP outside the day's own [low, high] is the broker contradicting
    itself, so the fill is deferred until a coherent quote arrives.

    Deliberately conservative: when high/low are missing or zero (symbol has
    not traded this session, or a WebSocket tick-built quote with no OHLC)
    there is nothing to cross-check and this returns False -- a tick-built
    quote is live by construction, and blocking every pre-first-trade fill
    would stall legitimate orders. The truly-untraded stale case needs quote
    timestamps, which the broker quote contract does not carry today.
    """
    try:
        ltp = Decimal(str(quote.get("ltp", 0)))
        high = Decimal(str(quote.get("high", 0)))
        low = Decimal(str(quote.get("low", 0)))
    except Exception:
        return False
    if ltp <= 0 or high <= 0 or low <= 0:
        return False
    return not (low <= ltp <= high)


class ExecutionEngine:
    """Executes pending orders based on market data"""

    def __init__(self):
        # Read rate limits from .env (same as API protection)
        self.order_rate_limit = int(os.getenv("ORDER_RATE_LIMIT", "10 per second").split()[0])
        self.api_rate_limit = int(os.getenv("API_RATE_LIMIT", "50 per second").split()[0])
        self.batch_delay = 1.0  # 1 second between batches

    # Class-level lock (issue #1808). Each placeorder request constructs a fresh
    # ExecutionEngine() inside OrderManager.place_order, so an instance-level
    # lock would give every request its own mutex and the race would remain.
    # A class attribute is shared across every instance in this process and
    # therefore serializes the position RMW for them. Multi-process deployments
    # would still need a DB-level lock.
    _position_lock = threading.Lock()

    def check_and_execute_pending_orders(self):
        """One cycle: every resting order, then every GTT.

        A GTT is often the only thing resting in the book, so it is looked at
        whether or not there are ordinary orders.
        """
        self._check_pending_orders()
        try:
            self._check_pending_gtts()
        except Exception as e:
            logger.exception(f"Error checking pending GTTs: {e}")

    def _check_pending_orders(self):
        """Execute every resting order whose price condition the market meets."""
        try:
            # Get all pending orders - "open" (resting in the regular book) and
            # "trigger pending" (SL/SL-M resting in the exchange's Stop-Loss
            # book, not yet released) both need tick-by-tick monitoring.
            pending_orders = SandboxOrders.query.filter(
                SandboxOrders.order_status.in_(["open", "trigger pending"])
            ).all()

            # No early return on an empty book (issue #2983). This used to
            # `return` here, which also skipped the GTT check at the end of the
            # cycle -- and a GTT is precisely what is left resting when the only
            # thing a user still holds is a stop or a target. During a WebSocket
            # outage the polling fallback then never fired it, so a crossed
            # trigger waited for the feed to come back.
            if not pending_orders:
                logger.debug("No pending orders to process")
            else:
                logger.info(f"Processing {len(pending_orders)} pending orders")

                # Group orders by user and symbol for efficient quote fetching
                orders_by_symbol = {}
                for order in pending_orders:
                    key = (order.symbol, order.exchange)
                    if key not in orders_by_symbol:
                        orders_by_symbol[key] = []
                    orders_by_symbol[key].append(order)

                # Fetch quotes using multiquotes (more efficient - single API call)
                # Falls back to individual quotes if multiquotes fails
                quote_cache = {}
                symbols_list = list(orders_by_symbol.keys())

                # Fetch quotes using multiquotes only (no individual quote fallback to avoid rate limiting)
                # WebSocket is the primary data source; multiquotes is the fallback
                quote_cache = self._fetch_quotes_batch(symbols_list)

                # Log symbols that couldn't be fetched (don't retry individually to avoid rate limits)
                failed_symbols = [
                    s for s in symbols_list if s not in quote_cache or quote_cache[s] is None
                ]
                if failed_symbols:
                    logger.debug(
                        f"{len(failed_symbols)} symbols not available via multiquotes, waiting for WebSocket data"
                    )

                # Deliberately unpaced (issue #1768). Every quote this cycle needs
                # was already fetched above in the single _fetch_quotes_batch call,
                # so this loop only does dict lookups, local DB writes and async
                # EventBus publishes -- there is no broker call left to throttle.
                #
                # This used to sleep 1s after every ORDER_RATE_LIMIT (10) orders,
                # which is an *inbound API* limit being reused to rate-limit local
                # work. That made a cycle cost ceil(N/10)-1 seconds purely as a
                # function of queue depth -- 14s behind 150 resting orders, and it
                # was paid even when nothing was fillable at all. Fills queued
                # behind unrelated resting orders, and it compounded: a slower cycle
                # stranded more orders, which slowed the next one. Measured on the
                # old code, one order's time-to-fill went 4.6s -> 34.8s as the
                # backlog grew from 0 to 150.
                orders_processed = 0
                for position, order in enumerate(pending_orders, start=1):
                    quote = quote_cache.get((order.symbol, order.exchange))
                    if quote:
                        self._process_order(order, quote)
                        orders_processed += 1

                    # Yield to the hub periodically. Under gunicorn's eventlet
                    # worker this loop shares one green thread with request
                    # handling, so a long backlog must not hold it uninterrupted.
                    # Under the gthread worker and the dev server this is a real
                    # thread, and the sleep only gives up the GIL for a moment.
                    if position % self.order_rate_limit == 0:
                        time.sleep(0)

                logger.info(f"Processed {orders_processed} orders")

        except Exception as e:
            logger.exception(f"Error in execution engine: {e}")

    def _check_pending_gtts(self):
        """Fire any GTT leg whose trigger the market has crossed.

        Reclaims stranded claims first: a leg left in ``triggering`` by a killed
        worker is invisible to the pending scan below, so without this it would
        never fire again.
        """
        from sandbox import gtt_manager

        gtt_manager.reclaim_stranded_legs()

        rows = gtt_manager.get_active_legs()
        if not rows:
            return

        symbols = list({(gtt.symbol, gtt.exchange) for _leg, gtt in rows})
        quote_cache = self._fetch_quotes_batch(symbols)

        for leg, gtt in rows:
            quote = quote_cache.get((gtt.symbol, gtt.exchange))
            if not quote:
                continue
            ltp = quote.get("ltp")
            if not gtt_manager.leg_is_triggered_by(leg.trigger_direction, leg.trigger_price, ltp):
                continue

            # The claim is what makes this safe to run alongside the WebSocket
            # engine and the catch-up scan: exactly one of them wins the leg.
            if gtt_manager.try_claim_trigger(leg.id):
                gtt_manager.fire_leg(leg.id, execution_price=ltp)

    def _fetch_quote(self, symbol, exchange):
        """
        Fetch real-time quote for a symbol using API key
        Returns dict with ltp, high, low, open, close, etc.
        Returns None if quote cannot be fetched (permission error, API error, etc.)
        """
        try:
            # Get any user's API key for fetching quotes
            from database.auth_db import ApiKeys, decrypt_token

            api_key_obj = ApiKeys.query.first()

            if not api_key_obj:
                logger.debug("No API keys found for fetching quotes")
                return None

            # Decrypt the API key
            api_key = decrypt_token(api_key_obj.api_key_encrypted)

            # Use quotes service with API key authentication
            success, response, status_code = get_quotes(
                symbol=symbol, exchange=exchange, api_key=api_key
            )

            if success and "data" in response:
                quote_data = response["data"]
                logger.debug(f"Fetched quote for {symbol}: LTP={quote_data.get('ltp', 0)}")
                return quote_data
            else:
                # Log at debug level to avoid spam for permission errors
                logger.debug(
                    f"Could not fetch quote for {symbol}: {response.get('message', 'Unknown error')}"
                )
                return None

        except Exception as e:
            # Handle all exceptions gracefully - don't stop execution engine
            logger.debug(f"Exception fetching quote for {symbol}: {str(e)}")
            return None

    def _fetch_quotes_batch(self, symbols_list):
        """
        Fetch quotes for multiple symbols in a single API call using multiquotes.
        Returns dict mapping (symbol, exchange) to quote data.
        Returns empty dict if multiquotes fails completely.
        """
        quote_cache = {}

        if not symbols_list:
            return quote_cache

        try:
            # Get any user's API key for fetching quotes
            from database.auth_db import ApiKeys, decrypt_token

            api_key_obj = ApiKeys.query.first()

            if not api_key_obj:
                logger.debug("No API keys found for fetching multiquotes")
                return quote_cache

            # Decrypt the API key
            api_key = decrypt_token(api_key_obj.api_key_encrypted)

            # Prepare symbols list for multiquotes API
            symbols_payload = [
                {"symbol": symbol, "exchange": exchange} for symbol, exchange in symbols_list
            ]

            # Use multiquotes service
            success, response, status_code = get_multiquotes(
                symbols=symbols_payload, api_key=api_key
            )

            if success and "results" in response:
                results = response["results"]
                successful_count = 0

                for result in results:
                    symbol = result.get("symbol")
                    exchange = result.get("exchange")

                    # Check if this result has data or error
                    if "data" in result and result["data"]:
                        quote_data = result["data"]
                        quote_cache[(symbol, exchange)] = quote_data
                        logger.debug(f"Multiquotes: {symbol} LTP={quote_data.get('ltp', 0)}")
                        successful_count += 1
                    elif "error" in result:
                        logger.debug(f"Multiquotes error for {symbol}: {result['error']}")

                logger.info(
                    f"Multiquotes fetched {successful_count}/{len(symbols_list)} symbols successfully"
                )
            else:
                logger.debug(f"Multiquotes failed: {response.get('message', 'Unknown error')}")

        except Exception as e:
            logger.debug(f"Exception in multiquotes fetch: {str(e)}")

        return quote_cache

    def _publish_fill_event(
        self,
        orderid,
        tradeid,
        symbol,
        exchange,
        action,
        quantity,
        price,
        product,
        strategy,
        user_id=None,
        pricetype="",
        trigger_price=0.0,
    ):
        """Emit SandboxOrderFilledEvent so the analyzer-mode UI auto-refreshes,
        and OrderUpdateEvent so the real-time order-update channel (socketio +
        websocket_proxy relay) picks it up too.

        Logged at INFO so it's visible in server logs and confirms the
        event-bus path was reached (any breakage in registration or imports
        would suppress the log too).
        """
        try:
            from events import OrderUpdateEvent, SandboxOrderFilledEvent
            from utils.event_bus import bus

            bus.publish(
                SandboxOrderFilledEvent(
                    mode="analyze",
                    api_type="sandbox.fill",
                    request_data={"user_id": user_id} if user_id else {},
                    orderid=orderid,
                    tradeid=tradeid,
                    symbol=symbol,
                    exchange=exchange,
                    action=action,
                    quantity=quantity,
                    price=price,
                    product=product,
                    strategy=strategy,
                )
            )
            bus.publish(
                OrderUpdateEvent(
                    mode="analyze",
                    api_type="sandbox.fill",
                    request_data={"user_id": user_id} if user_id else {},
                    broker="sandbox",
                    orderid=orderid,
                    symbol=symbol,
                    exchange=exchange,
                    action=action,
                    quantity=quantity,
                    price=price,
                    pricetype=pricetype,
                    trigger_price=trigger_price,
                    product=product,
                    order_status="complete",
                    filled_quantity=quantity,
                    pending_quantity=0,
                    average_price=price,
                )
            )
            logger.info(
                f"[sandbox-fill] Published SandboxOrderFilledEvent for {orderid} "
                f"({symbol} {action} {quantity} @ {price})"
            )
        except Exception as pub_err:
            # Never let event-bus failures break order execution
            logger.debug(f"Failed to publish SandboxOrderFilledEvent: {pub_err}")

    def _process_order(self, order, quote):
        """
        Process a single order based on current quote
        Determines if order should be executed based on price type
        """
        try:
            # Check if this order already has a trade (prevent duplicates)
            # This can happen with MARKET orders that are executed immediately on placement
            # but the order status hasn't been updated to 'complete' yet due to race condition
            existing_trade = SandboxTrades.query.filter_by(orderid=order.orderid).first()
            if existing_trade:
                logger.debug(
                    f"Order {order.orderid} already has trade {existing_trade.tradeid}, skipping execution"
                )
                # Update order status to complete if it's still open (race condition cleanup)
                if order.order_status == "open":
                    # Conditional, so two engines that both find the orphan
                    # trade complete the order (and announce the fill) once.
                    cleaned = db_session.execute(
                        update(SandboxOrders)
                        .where(SandboxOrders.id == order.id, SandboxOrders.order_status == "open")
                        .values(
                            order_status="complete",
                            average_price=existing_trade.price,
                            filled_quantity=SandboxOrders.quantity,
                            pending_quantity=0,
                            update_timestamp=datetime.now(pytz.timezone("Asia/Kolkata")),
                        ),
                        execution_options={"synchronize_session": False},
                    )
                    if cleaned.rowcount != 1:
                        db_session.rollback()
                        return
                    forget_touch(order)
                    db_session.commit()
                    logger.info(
                        f"Updated order {order.orderid} status to complete (was in race condition)"
                    )
                    # Race-condition cleanup transitions an order to complete
                    # without going through _execute_order, so emit here too.
                    self._publish_fill_event(
                        orderid=order.orderid,
                        tradeid=existing_trade.tradeid,
                        symbol=order.symbol,
                        exchange=order.exchange,
                        action=order.action,
                        quantity=as_number(order.quantity),
                        price=float(existing_trade.price),
                        product=order.product,
                        strategy=order.strategy or "",
                        user_id=order.user_id,
                        pricetype=order.price_type or "",
                        trigger_price=float(order.trigger_price or 0),
                    )
                return

            ltp = Decimal(str(quote.get("ltp", 0)))
            bid = Decimal(str(quote.get("bid", 0)))
            ask = Decimal(str(quote.get("ask", 0)))

            if ltp <= 0:
                logger.warning(f"Invalid LTP for order {order.orderid}: {ltp}")
                return

            # Stale-quote guard (issue #1638): defer, don't fill. The order
            # stays open and fills on a later cycle once a coherent quote
            # arrives. Covers every path into a fill -- immediate MARKET
            # execution at placement and the polling loop both come through
            # here.
            if quote_looks_stale(quote):
                logger.warning(
                    f"Deferring order {order.orderid} ({order.symbol}): quote LTP {ltp} "
                    f"is outside its own day range [{quote.get('low')}, {quote.get('high')}] "
                    f"-- treating as stale (see issue #1638)"
                )
                return

            # SL/SL-M orders whose trigger was not touched (the Stop-Loss book,
            # not the regular book) only ever get a trigger check here - never
            # the full open-order price-type logic below, which assumes an
            # order that is already live in the regular book.
            if awaits_trigger(order):
                self._process_trigger_pending_order(order, ltp)
                return

            # Determine if order should be executed based on price type
            should_execute = False
            execution_price = None

            if order.price_type == "MARKET":
                # Market orders execute immediately at bid/ask (more realistic)
                # BUY: Execute at ask price (pay seller's asking price)
                # SELL: Execute at bid price (receive buyer's bid price)
                # If bid/ask is 0, fall back to LTP
                should_execute = True
                if order.action == "BUY":
                    execution_price = ask if ask > 0 else ltp
                else:  # SELL
                    execution_price = bid if bid > 0 else ltp

            elif order.price_type in ("LIMIT", "SL"):
                # Limit BUY: Execute if LTP <= Limit Price, fill at limit price
                # Limit SELL: Execute if LTP >= Limit Price, fill at limit price
                # In real exchanges, limit orders sit on the book at the limit price
                # and fill at that price when the market crosses through
                #
                # An SL order past awaits_trigger is one of these: its trigger
                # was touched, and what the price does to the trigger after
                # that no longer matters.
                if order.action == "BUY" and ltp <= order.price:
                    should_execute = True
                    execution_price = order.price  # Fill at limit price
                elif order.action == "SELL" and ltp >= order.price:
                    should_execute = True
                    execution_price = order.price  # Fill at limit price

            elif order.price_type == "SL-M":
                # Stop Loss Market order
                # BUY: Execute at market when LTP >= trigger price
                # SELL: Execute at market when LTP <= trigger price
                if order.action == "BUY" and ltp >= order.trigger_price:
                    should_execute = True
                    execution_price = ltp
                elif order.action == "SELL" and ltp <= order.trigger_price:
                    should_execute = True
                    execution_price = ltp

            # Execute the order if conditions are met
            if should_execute:
                self._execute_order(order, execution_price)

        except Exception as e:
            logger.exception(f"Error processing order {order.orderid}: {e}")

    def _process_trigger_pending_order(self, order, ltp):
        """
        Check an SL/SL-M order resting in "trigger pending" against the
        current LTP and release it from the Stop-Loss book once triggered.

        SL-M has no resting phase once triggered: a real exchange converts it
        straight to a market order, so it goes directly to "complete" here.

        SL only fills immediately if the limit price is ALSO satisfiable on
        this same tick (mirrors the "trigger already met at placement" fast
        path in order_manager.py's place_order - both places treat a
        simultaneous trigger+limit match as an instant fill rather than an
        observable middle state). Otherwise it transitions to "open" - now
        resting live in the regular order book, unfilled - and the touch is
        recorded, so _process_order handles it as a plain limit order from then
        on.
        """
        try:
            evaluated_terms = _order_terms(order)
            trigger_met = False
            if order.action == "BUY" and ltp >= order.trigger_price:
                trigger_met = True
            elif order.action == "SELL" and ltp <= order.trigger_price:
                trigger_met = True

            if not trigger_met:
                return  # Still resting in the Stop-Loss book, nothing to do

            if order.price_type == "SL-M":
                logger.info(
                    f"SL-M order {order.orderid} triggered at LTP {ltp} "
                    f"(trigger={order.trigger_price}) - executing at market"
                )
                self._execute_order(order, ltp)
                return

            # SL: triggered - check whether the limit price is also
            # satisfiable right now, same tick.
            limit_met = (order.action == "BUY" and ltp <= order.price) or (
                order.action == "SELL" and ltp >= order.price
            )
            if limit_met:
                logger.info(
                    f"SL order {order.orderid} triggered and limit satisfied at LTP {ltp} "
                    f"(trigger={order.trigger_price}, limit={order.price}) - executing"
                )
                self._execute_order(order, ltp)
                return

            logger.info(
                f"SL order {order.orderid} triggered at LTP {ltp} "
                f"(trigger={order.trigger_price}) but limit {order.price} not yet "
                f"satisfiable - now resting open in the regular book"
            )
            # Only from the status it was evaluated in: written from a stale
            # copy, this used to put back "open" on an order another thread
            # had just filled or cancelled.
            released = db_session.execute(
                update(SandboxOrders)
                .where(
                    SandboxOrders.id == order.id,
                    SandboxOrders.order_status == order.order_status,
                )
                .values(
                    order_status="open",
                    update_timestamp=datetime.now(pytz.timezone("Asia/Kolkata")),
                ),
                execution_options={"synchronize_session": False},
            )
            if released.rowcount != 1:
                db_session.rollback()
                logger.info(
                    f"SL order {order.orderid} left the Stop-Loss book elsewhere; not reopening it"
                )
                return

            # The update holds the write lock, so this is the row as it will be
            # committed. Nothing checks the trigger again once the order is
            # open, so a trigger moved since it was compared must not be
            # recorded as touched.
            db_session.refresh(order)
            if _order_terms(order) != evaluated_terms:
                db_session.rollback()
                logger.info(
                    f"SL order {order.orderid} was modified while its trigger was being "
                    "checked; re-evaluating on the next price"
                )
                return
            record_touch(order)
            db_session.commit()
            self._publish_order_update_event(order, order_status="open")

        except Exception as e:
            logger.exception(f"Error processing trigger-pending order {order.orderid}: {e}")

    def _execute_order(self, order, execution_price):
        """
        Execute an order - create trade, update positions, release/adjust margin

        The fill is claimed on the order row first (see claim_order_fill), so an
        order another thread has already filled, or a user has cancelled, is
        left alone instead of being filled a second time.

        The order, its trade, the position and the funds land in one commit.
        Committed apart, there was a moment when the order no longer held its
        margin and the position did not hold it yet, and a reconciliation
        landing there gave it back.
        """
        fill_committed = False
        try:
            logger.info(
                f"Executing order {order.orderid}: {order.symbol} {order.action} {order.quantity} @ {execution_price}"
            )

            # Generate trade ID
            tradeid = self._generate_trade_id()

            # Taken before the claim, so a thread never waits for this lock
            # while it holds the database's write lock.
            with self._position_lock:
                charges = self._stage_fill(order, execution_price, tradeid)
                if charges is None:
                    db_session.rollback()
                    return
                db_session.commit()
                fill_committed = True
                feed_change = self._position_feed_change(order)
                self._reconcile_after_fill(order)

            if feed_change is not None:
                self._apply_position_feed_change(order, *feed_change)

            if charges.total > 0:
                logger.info(
                    f"Charged ₹{charges.total} on order {order.orderid} "
                    f"(brokerage ₹{charges.brokerage}, statutory "
                    f"₹{charges.total - charges.brokerage})"
                )

            logger.info(f"Order {order.orderid} executed successfully. Trade ID: {tradeid}")

            # Notify UI subscribers (OrderBook / TradeBook / Positions auto-refresh).
            # Engine-internal fills don't go through the service layer, so the
            # service-layer publish points (place_order_service etc.) never see
            # them — without this the analyzer UI sits stale until manual refresh.
            self._publish_fill_event(
                orderid=order.orderid,
                tradeid=tradeid,
                symbol=order.symbol,
                exchange=order.exchange,
                action=order.action,
                quantity=as_number(order.quantity),
                price=float(execution_price),
                product=order.product,
                strategy=order.strategy or "",
                user_id=order.user_id,
                pricetype=order.price_type or "",
                trigger_price=float(order.trigger_price or 0),
            )

        except Exception as e:
            db_session.rollback()
            if fill_committed:
                logger.exception(f"Order {order.orderid} filled, but announcing it failed: {e}")
                return
            logger.exception(f"Error executing order {order.orderid}: {e}")
            self._reject_unfilled_order(order, f"Execution error: {str(e)}")

    def _stage_fill(self, order, execution_price, tradeid):
        """Claim the order and stage its trade, charges, position and margin.

        Nothing is committed. The caller holds the position lock.

        Returns:
            The charges the fill pays, or None when the order is no longer the
            one the fill was decided for and the caller must roll back.
        """
        evaluated_terms = _order_terms(order)
        if not claim_order_fill(
            order, execution_price, datetime.now(pytz.timezone("Asia/Kolkata"))
        ):
            logger.info(
                f"Order {order.orderid} is no longer open (filled or cancelled "
                "elsewhere); not filling it again"
            )
            return None

        # The claim holds the write lock, so this is the row as it will be
        # committed. A modify that landed after the fill was decided would
        # otherwise fill new terms at a price chosen for the old ones:
        # undo the claim and let the next tick decide again.
        db_session.refresh(order)
        if _order_terms(order) != evaluated_terms:
            logger.info(
                f"Order {order.orderid} was modified while its fill was being "
                "decided; re-evaluating on the next price"
            )
            return None

        # Brokerage and statutory charges for this fill, under the plan
        # saved on /sandbox/commissions.
        charges = self._charges_for_fill(order, execution_price)

        # Create trade record
        trade = SandboxTrades(
            tradeid=tradeid,
            orderid=order.orderid,
            user_id=order.user_id,
            symbol=order.symbol,
            exchange=order.exchange,
            action=order.action,
            quantity=order.quantity,
            price=execution_price,
            product=order.product,
            strategy=order.strategy,
            trade_timestamp=datetime.now(pytz.timezone("Asia/Kolkata")),
            contract_value=size_to_keep(order.symbol, order.exchange),
            **charges.as_columns(),
        )

        db_session.add(trade)

        # The charge leaves the balance in the commit that records it on
        # the trade. The claim above already holds the write transaction,
        # so nothing can change the funds row between this read and the
        # commit. If the balance cannot be debited the trade must not
        # claim a charge nobody paid, so it is recorded as uncharged.
        if charges.total > 0:
            debited, reason = FundManager(order.user_id).stage_charges(
                charges.total, f"Order {order.orderid}: {order.symbol}", log=False
            )
            if not debited:
                for column in CHARGE_COLUMNS:
                    setattr(trade, column, Decimal("0.00"))
                logger.warning(
                    f"Order {order.orderid} filled without charges: {reason}. "
                    f"The ₹{charges.total} it would have paid was not taken from the balance."
                )
                charges = NO_CHARGES

        self._stage_position(order, execution_price)
        return charges

    def _reject_unfilled_order(self, order, rejection_reason):
        """Reject an order whose fill was rolled back, and give its margin back.

        Only while it is still pending: another thread may have filled or
        cancelled it, and that outcome must stand.
        """
        try:
            rejected = db_session.execute(
                update(SandboxOrders)
                .where(
                    SandboxOrders.id == order.id,
                    SandboxOrders.order_status.in_(PENDING_ORDER_STATUSES),
                )
                .values(
                    order_status="rejected",
                    rejection_reason=rejection_reason,
                    update_timestamp=datetime.now(pytz.timezone("Asia/Kolkata")),
                ),
                execution_options={"synchronize_session": False},
            )
            if rejected.rowcount != 1:
                db_session.rollback()
                return
            forget_touch(order)
            # Read after the claim, which holds the write lock: a modify that
            # landed before it moved the reservation.
            db_session.refresh(order)
            reserved = reserved_margin(order)
            if reserved > 0:
                FundManager(order.user_id).stage_release_margin(
                    reserved, 0, f"Order rejected: {order.orderid}"
                )
            db_session.commit()
        except Exception as e:
            db_session.rollback()
            logger.exception(f"Error rejecting order {order.orderid}: {e}")
            return

        self._publish_order_update_event(
            order, order_status="rejected", rejection_reason=rejection_reason
        )

    @staticmethod
    def _charges_for_fill(order, execution_price):
        """Brokerage and statutory charges for filling ``order`` at this price.

        Never raises. An order whose charges cannot be worked out still fills,
        uncharged: _execute_order marks an order rejected on any exception, and
        a trader must not lose a fill to a fault in the fee calculation.
        """
        try:
            from sandbox.charge_manager import charges_for_fill

            return charges_for_fill(
                symbol=order.symbol,
                exchange=order.exchange,
                product=order.product,
                action=order.action,
                quantity=order.quantity,
                price=execution_price,
            )
        except Exception:
            logger.exception(
                f"Could not work out the charges for order {order.orderid}; filling it uncharged"
            )
            return NO_CHARGES

    def _publish_order_update_event(self, order, order_status, rejection_reason=""):
        """Publish OrderUpdateEvent for a sandbox order transition that isn't
        a fill (rejection, cancellation) — mirrors _publish_fill_event's
        never-break-the-caller error isolation.
        """
        try:
            from events import OrderUpdateEvent
            from utils.event_bus import bus

            bus.publish(
                OrderUpdateEvent(
                    mode="analyze",
                    api_type="sandbox.order_update",
                    request_data={"user_id": order.user_id} if order.user_id else {},
                    broker="sandbox",
                    orderid=order.orderid,
                    symbol=order.symbol,
                    exchange=order.exchange,
                    action=order.action,
                    quantity=as_number(order.quantity),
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

    def _stage_position(self, order, execution_price):
        """Net a fill into its position and settle its margin, WITHOUT committing.

        The caller holds the position lock (issue #1808): without it two
        concurrent same-symbol fills can both read the same quantity, and the
        second write loses the first one's increment.

        The order gives up what it reserved and the position takes the margin
        of the quantity the fill opens now. The two differ when the position
        changed while the order rested: placement reserved for the part that
        opened exposure then.

        A CNC SELL takes the same route as every other fill: it nets against
        any open position and, beyond that, leaves a negative CNC carry-forward
        position, which holds no margin. T+1 settlement then reduces the holding
        and credits the proceeds (holdings_manager.process_t1_settlement). It
        deliberately does NOT reduce the holding at fill time: real delivery
        selling settles on T+1, and the buy side already behaves that way.
        """
        # populate_existing: a copy this session loaded before the lock could
        # carry a quantity another fill has since changed.
        position = (
            SandboxPositions.query.filter_by(
                user_id=order.user_id,
                symbol=order.symbol,
                exchange=order.exchange,
                product=order.product,
            )
            .populate_existing()
            .first()
        )
        old_quantity = position.quantity if position else 0
        opening = opening_quantity(old_quantity, order.action, order.quantity)
        closing = order.quantity - opening
        final_quantity = old_quantity + (
            order.quantity if order.action == "BUY" else -order.quantity
        )

        position_margin = Decimal("0.00")
        released = Decimal("0.00")
        realized_pnl = Decimal("0.00")
        if old_quantity != 0:
            position_margin = position.margin_blocked or Decimal("0.00")
        if closing > 0:
            released = paisa(position_margin * closing / abs(old_quantity))
            realized_pnl = self._calculate_realized_pnl(
                old_quantity,
                position.average_price,
                closing,
                execution_price,
                contract_value=self._size_to_close_at(position),
            )

        opened_margin = self._settle_fill_margin(order, old_quantity, released, realized_pnl)

        if position is None:
            position = SandboxPositions(
                user_id=order.user_id,
                symbol=order.symbol,
                exchange=order.exchange,
                product=order.product,
                pnl=Decimal("0.00"),
                pnl_percent=Decimal("0.00"),
                accumulated_realized_pnl=Decimal("0.00"),
                created_at=datetime.now(pytz.timezone("Asia/Kolkata")),
            )
            db_session.add(position)

        if closing > 0:
            # All-time for this position, and today's, which resets at the
            # session boundary.
            position.accumulated_realized_pnl = (
                position.accumulated_realized_pnl or Decimal("0.00")
            ) + realized_pnl
            position.today_realized_pnl = (
                position.today_realized_pnl or Decimal("0.00")
            ) + realized_pnl

        if old_quantity == 0:
            position.average_price = execution_price
            position.pnl = Decimal("0.00")
            position.pnl_percent = Decimal("0.00")
        elif final_quantity == 0:
            # The row stays at zero to show the position was closed, with
            # today's realized P&L.
            position.pnl = position.today_realized_pnl
            position.pnl_percent = Decimal("0.00")
        elif closing == 0:
            total_value = (abs(old_quantity) * position.average_price) + (
                order.quantity * execution_price
            )
            position.average_price = total_value / abs(final_quantity)
        elif opening > 0:
            position.average_price = execution_price

        starts_anew = opening > 0 and closing == abs(old_quantity)
        if starts_anew or position.contract_value is None:
            position.contract_value = size_to_keep(order.symbol, order.exchange)

        position.quantity = final_quantity
        position.margin_blocked = position_margin - released + opened_margin
        position.ltp = execution_price

        logger.info(
            f"Position {order.symbol}: {old_quantity} to {final_quantity} "
            f"(margin blocked: ₹{position.margin_blocked}, realized P&L: ₹{realized_pnl})"
        )

    @staticmethod
    def _settle_fill_margin(order, old_quantity, released, realized_pnl):
        """Stage a fill's funds change and return the margin its position now holds for it."""
        funds = FundManager(order.user_id)
        reserved = reserved_margin(order)
        opened_margin = required_margin(funds, order, old_quantity)
        if opened_margin is None:
            logger.warning(
                f"Could not work out the margin of order {order.orderid}; its position "
                f"holds the ₹{reserved} the order reserved"
            )
            opened_margin = reserved

        ok, reason = funds.stage_fill_margin(
            released + reserved, opened_margin, realized_pnl, f"Fill: {order.symbol}"
        )
        if not ok:
            if reason == FUNDS_BUSY_MESSAGE:
                raise RuntimeError(reason)
            logger.warning(f"No funds changed for order {order.orderid}: {reason}")
            return reserved
        return opened_margin

    @staticmethod
    def _size_to_close_at(position):
        """The P&L multiplier of a position a fill closes.

        Raises:
            RuntimeError: It is not known, so the order is rejected and nothing is booked.
        """
        size = contract_size(position)
        if size is None:
            raise RuntimeError(SIZE_UNKNOWN_MESSAGE)
        return size

    @staticmethod
    def _reconcile_after_fill(order):
        """Release margin a committed fill left behind, if it left any."""
        is_consistent, discrepancy = validate_margin_consistency(order.user_id)
        if not is_consistent:
            logger.warning(
                f"Margin inconsistency detected after position update for {order.symbol}: "
                f"discrepancy={discrepancy}. Auto-reconciling..."
            )
            reconcile_margin(order.user_id, auto_fix=True)

    @staticmethod
    def _position_feed_change(order):
        """Work out, from the committed book, which feed notice this fill needs.

        Decided under the position lock and sent after it is released: a
        subscribe can wait many seconds on the feed, and every other sandbox
        fill in the process would wait behind it.

        Returns:
            ``(engine, has_open)`` when a running websocket engine exists, else
            None. Never raises: the feed is an enhancement, not part of a fill.
        """
        try:
            from sandbox.websocket_execution_engine import peek_websocket_execution_engine

            # peek, not get: a fill must never create an engine, least of all
            # while the engine is being stopped.
            ws_engine = peek_websocket_execution_engine()
            if ws_engine is None:
                return None
            has_open = (
                SandboxPositions.query.filter_by(
                    user_id=order.user_id,
                    symbol=order.symbol,
                    exchange=order.exchange,
                )
                .filter(SandboxPositions.quantity != 0)
                .count()
                > 0
            )
            return ws_engine, has_open
        except Exception:
            logger.debug("Position feed notify failed (non-fatal)", exc_info=True)
            return None

    @staticmethod
    def _apply_position_feed_change(order, ws_engine, has_open):
        """Send the feed notice decided under the lock. Never raises."""
        try:
            if has_open:
                ws_engine.notify_position_opened(order.user_id, order.symbol, order.exchange)
            else:
                ws_engine.notify_position_closed(order.user_id, order.symbol, order.exchange)
        except Exception:
            logger.debug("Position feed notify failed (non-fatal)", exc_info=True)

    def _calculate_realized_pnl(
        self, old_quantity, avg_price, close_quantity, close_price, contract_value=1.0
    ):
        """Calculate realized P&L for closed positions, multiplied by contract_value (e.g. 0.01 for ETHUSD.P)."""
        try:
            avg_price = Decimal(str(avg_price))
            close_price = Decimal(str(close_price))
            close_quantity = Decimal(str(close_quantity))
            cv = Decimal(str(contract_value))

            if old_quantity > 0:
                # Long position closed
                pnl = (close_price - avg_price) * close_quantity * cv
            else:
                # Short position closed
                pnl = (avg_price - close_price) * close_quantity * cv

            return pnl

        except Exception as e:
            logger.exception(f"Error calculating realized P&L: {e}")
            return Decimal("0.00")

    def _generate_trade_id(self):
        """Generate unique trade ID"""
        now = datetime.now(pytz.timezone("Asia/Kolkata"))
        timestamp = now.strftime("%Y%m%d-%H%M%S")
        unique_id = str(uuid.uuid4())[:8]
        return f"TRADE-{timestamp}-{unique_id}"


def run_execution_engine_once():
    """Run one cycle of the execution engine"""
    engine = ExecutionEngine()
    engine.check_and_execute_pending_orders()


if __name__ == "__main__":
    """Run execution engine in standalone mode for testing"""
    logger.info("Starting Sandbox Execution Engine")

    # Get check interval from config
    from database.sandbox_db import get_config, init_db

    init_db()

    check_interval = int(get_config("order_check_interval", "5"))
    logger.info(f"Order check interval: {check_interval} seconds")

    try:
        while True:
            run_execution_engine_once()
            time.sleep(check_interval)
    except KeyboardInterrupt:
        logger.info("Execution engine stopped by user")
    except Exception as e:
        logger.exception(f"Execution engine error: {e}")
