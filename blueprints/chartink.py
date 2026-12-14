import json
import os
import queue
import threading
import time as time_module
import uuid
from collections import deque
from datetime import datetime, time, timedelta
from time import time

import pytz
import requests
from apscheduler.schedulers.background import BackgroundScheduler
from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from database.auth_db import get_api_key_for_tradingview
from database.chartink_db import (
    ChartinkStrategy,
    ChartinkSymbolMapping,
    add_symbol_mapping,
    bulk_add_symbol_mappings,
    create_strategy,
    db_session,
    delete_strategy,
    delete_symbol_mapping,
    get_all_strategies,
    get_strategy,
    get_strategy_by_webhook_id,
    get_symbol_mappings,
    get_user_strategies,
    toggle_strategy,
    update_strategy_times,
)
from database.symbol import enhanced_search_symbols
from limiter import limiter
from utils import runtime
from utils.db_sessions import releases_scoped_sessions, remove_all_scoped_sessions
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

# Rate limiting configuration
WEBHOOK_RATE_LIMIT = os.getenv("WEBHOOK_RATE_LIMIT", "100 per minute")
STRATEGY_RATE_LIMIT = os.getenv("STRATEGY_RATE_LIMIT", "200 per minute")

chartink_bp = Blueprint("chartink_bp", __name__, url_prefix="/chartink")

# Initialize scheduler for time-based controls. Under the gthread worker the
# misfire grace is explicit: APScheduler's own is one second, so a square-off
# that reached a worker thread a little late was skipped with only a "was
# missed" line in the log, leaving the intraday position open. A late square-off
# is far better than none, and five minutes bounds how late it may be. The
# eventlet worker and the development server keep APScheduler's defaults, as
# before: gthread is opt-in, and an install that has not chosen it must see no
# change in when its jobs run.
SCHEDULER_JOB_DEFAULTS = {"coalesce": True, "max_instances": 1, "misfire_grace_time": 300}


def scheduler_job_defaults() -> dict:
    """The job defaults this runtime's scheduler is built with."""
    return dict(SCHEDULER_JOB_DEFAULTS) if runtime.gthread_active() else {}


scheduler = BackgroundScheduler(
    timezone=pytz.timezone("Asia/Kolkata"), job_defaults=scheduler_job_defaults()
)
scheduler.start()

# Get base URL from environment or default to localhost
BASE_URL = os.getenv("HOST_SERVER", "http://127.0.0.1:5000")

# Valid exchanges
VALID_EXCHANGES = ["NSE", "BSE"]

# Separate queues for different order types
regular_order_queue = queue.Queue()  # For placeorder (up to 10/sec)
smart_order_queue = queue.Queue()  # For placesmartorder (1/sec)

# Order processor state
order_processor_running = False
order_processor_lock = threading.Lock()

# Rate limiting state for regular orders
last_regular_orders = deque(maxlen=10)  # Track last 10 regular order timestamps


def _place_in_process(endpoint, payload):
    """Place one queued order through the order services, without HTTP.

    Used under the gthread worker only. The queue used to post each order to
    this same server's /api/v1 endpoints, and under gthread that request needs
    a free thread from the pool this processor's own server is serving: with the
    pool held by long lived connections it waited, the post gave up after 30
    seconds and logged the order as failed, and the server could still execute
    it once a thread freed. The services are what those endpoints call, after
    the same schema validation, so the order itself is the same.

    Returns:
        (ok, detail): whether the order was accepted, and what to log if not.
    """
    from marshmallow import ValidationError

    try:
        if endpoint == "placesmartorder":
            from restx_api.schemas import SmartOrderSchema
            from services.place_smart_order_service import place_smart_order

            order_data = SmartOrderSchema().load(payload)
            api_key = order_data.pop("apikey", None)
            ok, response, _status = place_smart_order(order_data=order_data, api_key=api_key)
        else:
            from restx_api.schemas import OrderSchema
            from services.place_order_service import place_order

            order_data = OrderSchema().load(payload)
            api_key = order_data.get("apikey")
            ok, response, _status = place_order(order_data=order_data, api_key=api_key)
    except ValidationError as err:
        return False, str(err.messages)
    finally:
        # This thread has no request teardown, so it gives back the database
        # sessions each order bound.
        remove_all_scoped_sessions()
    message = response.get("message") if isinstance(response, dict) else response
    return bool(ok), message


def _place(endpoint, payload):
    """Place one queued order. Returns (ok, detail) for the log.

    Under the gthread worker the order goes straight to the order service (see
    _place_in_process). Everywhere else it is posted to this server's own API
    exactly as it always has been.
    """
    if runtime.gthread_active():
        return _place_in_process(endpoint, payload)
    response = requests.post(f"{BASE_URL}/api/v1/{endpoint}", json=payload, timeout=30)
    return response.ok, response.text


def process_orders():
    """Background task to process orders from both queues with rate limiting"""
    global order_processor_running

    while True:
        try:
            # Process smart orders first (1 per second)
            try:
                smart_order = smart_order_queue.get_nowait()
                if smart_order is None:  # Poison pill
                    break

                try:
                    ok, detail = _place("placesmartorder", smart_order["payload"])
                    if ok:
                        logger.info(
                            f"Smart order placed for {smart_order['payload']['symbol']} in strategy {smart_order['payload']['strategy']}"
                        )
                    else:
                        logger.error(
                            f"Error placing smart order for {smart_order['payload']['symbol']}: {detail}"
                        )
                except Exception as e:
                    logger.exception(f"Error placing smart order: {str(e)}")

                # Always wait 1 second after smart order
                time_module.sleep(1)
                continue  # Start next iteration

            except queue.Empty:
                pass  # No smart orders, continue to regular orders

            # Process regular orders (up to 10 per second)
            now = time()

            # Clean up old timestamps
            while last_regular_orders and now - last_regular_orders[0] > 1:
                last_regular_orders.popleft()

            # Process regular orders if under rate limit
            if len(last_regular_orders) < 10:
                try:
                    regular_order = regular_order_queue.get_nowait()
                    if regular_order is None:  # Poison pill
                        break

                    try:
                        ok, detail = _place("placeorder", regular_order["payload"])
                        if ok:
                            logger.info(
                                f"Regular order placed for {regular_order['payload']['symbol']} in strategy {regular_order['payload']['strategy']}"
                            )
                            last_regular_orders.append(now)
                        else:
                            logger.error(
                                f"Error placing regular order for {regular_order['payload']['symbol']}: {detail}"
                            )
                    except Exception as e:
                        logger.exception(f"Error placing regular order: {str(e)}")

                except queue.Empty:
                    time_module.sleep(0.1)  # No orders to process
            else:
                # Rate limit hit, wait until next second
                time_module.sleep(0.1)

        except Exception as e:
            logger.exception(f"Error in order processor: {str(e)}")
            time_module.sleep(0.1)  # Prevent tight loop on error

    with order_processor_lock:
        order_processor_running = False


def ensure_order_processor():
    """Ensure order processor is running"""
    global order_processor_running

    with order_processor_lock:
        if not order_processor_running:
            order_processor_running = True
            thread = threading.Thread(target=process_orders, daemon=True)
            thread.start()


def queue_order(endpoint, payload):
    """Add order to appropriate processing queue"""
    ensure_order_processor()

    if endpoint == "placesmartorder":
        smart_order_queue.put({"endpoint": endpoint, "payload": payload})
    else:  # placeorder
        regular_order_queue.put({"endpoint": endpoint, "payload": payload})


def validate_strategy_times(start_time, end_time, squareoff_time):
    """Validate strategy time settings"""
    try:
        start = datetime.strptime(start_time, "%H:%M").time()
        end = datetime.strptime(end_time, "%H:%M").time()
        squareoff = datetime.strptime(squareoff_time, "%H:%M").time()

        if start >= end:
            return False, "Start time must be before end time"
        if end >= squareoff:
            return False, "End time must be before square off time"

        return True, None
    except ValueError:
        return False, "Invalid time format"


def validate_strategy_name(name):
    """Validate strategy name format"""
    if not name:
        return False, "Strategy name is required"

    # Add prefix if not present
    if not name.startswith("chartink_"):
        name = f"chartink_{name}"

    # Check for valid characters
    if not all(c.isalnum() or c in ["-", "_", " "] for c in name.replace("chartink_", "")):
        return (
            False,
            "Strategy name can only contain letters, numbers, spaces, hyphens and underscores",
        )

    return True, name


def schedule_squareoff(strategy_id):
    """Schedule squareoff for intraday strategy"""
    strategy = get_strategy(strategy_id)
    if not strategy or not strategy.is_intraday or not strategy.squareoff_time:
        return

    _add_squareoff_job(strategy_id, strategy.squareoff_time)


def _add_squareoff_job(strategy_id, squareoff_time) -> bool:
    """Put one strategy's square-off on the scheduler, replacing any it had."""
    try:
        hours, minutes = map(int, squareoff_time.split(":"))
        job_id = f"squareoff_{strategy_id}"

        # Remove existing job if any
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)

        # Add new job
        scheduler.add_job(
            squareoff_positions,
            "cron",
            hour=hours,
            minute=minutes,
            args=[strategy_id],
            id=job_id,
            timezone=pytz.timezone("Asia/Kolkata"),
        )
        logger.info(f"Scheduled squareoff for strategy {strategy_id} at {hours}:{minutes}")
        return True
    except Exception as e:
        logger.exception(f"Error scheduling squareoff for strategy {strategy_id}: {str(e)}")
        return False


# ---------------------------------------------------------------------------
# Putting the square-off times back after a restart
# ---------------------------------------------------------------------------
#
# The scheduler keeps its jobs in memory, and a square-off job was only ever
# added when a strategy was created. So after any restart of the server no
# intraday Chartink strategy was squared off at its square-off time any more,
# however long ago it was created. restore_squareoff_jobs puts back the job of
# every active intraday strategy that has a square-off time. It runs once, from
# a scheduled attempt shortly after startup (retried until the database
# answers) and, should that not have happened yet, from the first request to any
# Chartink route.
#
# Only under the gthread worker. Putting the jobs back sends real closing orders
# that an eventlet install has never sent after a restart, and gthread is opt-in:
# an install that has not chosen it must see no change. Under eventlet and on the
# development server nothing here is booked and nothing is restored.

#: Seconds after startup before the first attempt, then between attempts.
_SQUAREOFF_RESTORE_DELAY_SECONDS = 30
_SQUAREOFF_RESTORE_RETRY_SECONDS = 60
#: Attempts before giving up and saying so in the log.
_SQUAREOFF_RESTORE_ATTEMPTS = 30
_SQUAREOFF_RESTORE_JOB_ID = "chartink_restore_squareoffs"

# Single flight. The flag is set last, and only once the strategies were read.
_squareoff_restore_lock = threading.Lock()
_squareoffs_restored = False


def restore_squareoff_jobs() -> bool:
    """Put back the square-off job of every active intraday strategy. True once done.

    Does nothing outside the gthread worker (see the note above). A strategy
    that already has its job (created since this server started) is left as it
    is. A strategy that is turned off gets no job: a square-off closes the whole
    net position in each mapped symbol, including one the trader opened by hand
    or through another strategy, so a restart must never start closing positions
    in the name of a strategy the trader turned off. Turning it back on puts its
    square-off back (see _restore_squareoff_on_activation).

    Returns:
        True when the jobs are in place (now or by an earlier call), or when this
        runtime does not restore them. False when the strategies could not be
        read yet and a later call should try again.
    """
    global _squareoffs_restored
    if not runtime.gthread_active():
        return True
    if _squareoffs_restored:
        return True
    with _squareoff_restore_lock:
        if _squareoffs_restored:
            return True
        try:
            strategies = ChartinkStrategy.query.all()
        except Exception as error:
            # get_all_strategies answers an empty list on failure, which would
            # read as "nothing to restore" and never be retried. Expected while
            # the database is still being set up at startup, so a warning; the
            # attempt that gives up logs an error.
            logger.warning(
                "Could not read the Chartink strategies to put their square-off times "
                f"back yet; will try again ({type(error).__name__})"
            )
            try:
                db_session.rollback()
            except Exception:
                logger.debug("Rolling back the Chartink session failed")
            return False

        restored = 0
        all_registered = True
        for strategy in strategies:
            if not strategy.is_intraday or not strategy.squareoff_time:
                continue
            if not strategy.is_active:
                continue
            if scheduler.get_job(f"squareoff_{strategy.id}") is not None:
                continue
            if _add_squareoff_job(strategy.id, strategy.squareoff_time):
                restored += 1
            else:
                all_registered = False

        _squareoffs_restored = all_registered
        if restored:
            logger.info(f"Put back the square-off time of {restored} Chartink strategies")
        return all_registered


@releases_scoped_sessions
def _restore_squareoffs_on_schedule(attempt=1):
    """The scheduled attempt. Tries again later until the database answers."""
    if restore_squareoff_jobs():
        return
    if attempt >= _SQUAREOFF_RESTORE_ATTEMPTS:
        logger.error(
            "The square-off times of the Chartink intraday strategies could not be put back "
            "after the restart. Open the Chartink page to try again; until then those "
            "positions are not squared off automatically."
        )
        return
    try:
        scheduler.add_job(
            _restore_squareoffs_on_schedule,
            "date",
            run_date=datetime.now(pytz.timezone("Asia/Kolkata"))
            + timedelta(seconds=_SQUAREOFF_RESTORE_RETRY_SECONDS),
            args=[attempt + 1],
            id=_SQUAREOFF_RESTORE_JOB_ID,
            replace_existing=True,
        )
    except Exception:
        logger.exception("Could not schedule another attempt to restore Chartink square-offs")


def _restore_squareoff_on_activation(strategy) -> None:
    """Under gthread, give a strategy that was turned back on its square-off job.

    The restore skips strategies that were off at startup, so without this a
    strategy turned on after a restart would never be squared off. A strategy
    turned off keeps its job, as it always has on a server that never restarted.
    """
    if not runtime.gthread_active():
        return
    if not strategy or not strategy.is_active:
        return
    if not strategy.is_intraday or not strategy.squareoff_time:
        return
    if scheduler.get_job(f"squareoff_{strategy.id}") is None:
        _add_squareoff_job(strategy.id, strategy.squareoff_time)


@chartink_bp.before_request
def _ensure_squareoffs_restored():
    """The fallback: the first Chartink request after startup restores them."""
    if not _squareoffs_restored and runtime.gthread_active():
        restore_squareoff_jobs()


if runtime.gthread_active():
    try:
        scheduler.add_job(
            _restore_squareoffs_on_schedule,
            "date",
            run_date=datetime.now(pytz.timezone("Asia/Kolkata"))
            + timedelta(seconds=_SQUAREOFF_RESTORE_DELAY_SECONDS),
            id=_SQUAREOFF_RESTORE_JOB_ID,
            replace_existing=True,
        )
    except Exception:
        logger.exception("Could not schedule the restore of Chartink square-off times")


@releases_scoped_sessions
def squareoff_positions(strategy_id):
    """Square off all positions for intraday strategy"""
    try:
        strategy = get_strategy(strategy_id)
        if not strategy or not strategy.is_intraday:
            return

        # Get API key for authentication
        api_key = get_api_key_for_tradingview(strategy.user_id)
        if not api_key:
            logger.error(f"No API key found for strategy {strategy_id}")
            return

        # Get all symbol mappings
        mappings = get_symbol_mappings(strategy_id)

        for mapping in mappings:
            # Use placesmartorder with quantity=0 and position_size=0 for squareoff
            payload = {
                "apikey": api_key,
                "strategy": strategy.name,
                "symbol": mapping.chartink_symbol,
                "exchange": mapping.exchange,
                "action": "SELL",  # Direction doesn't matter for closing
                "product": mapping.product_type,
                "pricetype": "MARKET",
                "quantity": "0",
                "position_size": "0",  # This will close the position
                "price": "0",
                "trigger_price": "0",
                "disclosed_quantity": "0",
            }

            # Queue the order instead of executing directly
            queue_order("placesmartorder", payload)

    except Exception as e:
        logger.exception(f"Error in squareoff_positions for strategy {strategy_id}: {str(e)}")


@chartink_bp.route("/")
@check_session_validity
def index():
    """List all strategies"""
    user_id = session.get("user")
    if not user_id:
        flash("Session expired. Please login again.", "error")
        return redirect(url_for("auth.login"))

    strategies = get_user_strategies(user_id)  # Get only user's strategies
    return render_template("chartink/index.html", strategies=strategies)


@chartink_bp.route("/new", methods=["GET", "POST"])
@check_session_validity
@limiter.limit(STRATEGY_RATE_LIMIT)
def new_strategy():
    """Create new strategy"""
    if request.method == "POST":
        try:
            # Get user_id from session
            user_id = session.get("user")
            if not user_id:
                logger.error("No user_id found in session")
                flash("Session expired. Please login again.", "error")
                return redirect(url_for("auth.login"))

            # Validate strategy name
            name = request.form.get("name", "").strip()
            is_valid_name, name_result = validate_strategy_name(name)
            if not is_valid_name:
                flash(name_result, "error")
                return redirect(url_for("chartink_bp.new_strategy"))
            name = name_result  # Use the validated and prefixed name

            is_intraday = request.form.get("type") == "intraday"
            start_time = request.form.get("start_time") if is_intraday else None
            end_time = request.form.get("end_time") if is_intraday else None
            squareoff_time = request.form.get("squareoff_time") if is_intraday else None

            if is_intraday:
                if not all([start_time, end_time, squareoff_time]):
                    flash("All time fields are required for intraday strategy", "error")
                    return redirect(url_for("chartink_bp.new_strategy"))

                # Validate time settings
                is_valid, error_msg = validate_strategy_times(start_time, end_time, squareoff_time)
                if not is_valid:
                    flash(error_msg, "error")
                    return redirect(url_for("chartink_bp.new_strategy"))

            # Generate unique webhook ID
            webhook_id = str(uuid.uuid4())

            # Create strategy with user ID
            strategy = create_strategy(
                name=name,
                webhook_id=webhook_id,
                user_id=user_id,
                is_intraday=is_intraday,
                start_time=start_time,
                end_time=end_time,
                squareoff_time=squareoff_time,
            )

            if strategy:
                # Schedule squareoff if intraday
                if is_intraday and squareoff_time:
                    schedule_squareoff(strategy.id)

                flash("Strategy created successfully", "success")
                return redirect(url_for("chartink_bp.view_strategy", strategy_id=strategy.id))
            else:
                flash("Error creating strategy", "error")
        except Exception as e:
            logger.exception(f"Error creating strategy: {str(e)}")
            flash("Error creating strategy", "error")

        return redirect(url_for("chartink_bp.new_strategy"))

    return render_template("chartink/new_strategy.html")


@chartink_bp.route("/<int:strategy_id>")
@check_session_validity
def view_strategy(strategy_id):
    """View strategy details"""
    user_id = session.get("user")
    if not user_id:
        flash("Session expired. Please login again.", "error")
        return redirect(url_for("auth.login"))

    strategy = get_strategy(strategy_id)
    if not strategy:
        abort(404)

    # Check if strategy belongs to user
    if strategy.user_id != user_id:
        abort(403)

    symbol_mappings = get_symbol_mappings(strategy_id)
    return render_template(
        "chartink/view_strategy.html", strategy=strategy, symbol_mappings=symbol_mappings
    )


@chartink_bp.route("/<int:strategy_id>/delete", methods=["POST"])
@check_session_validity
@limiter.limit(STRATEGY_RATE_LIMIT)
def delete_strategy_route(strategy_id):
    """Delete a strategy"""
    user_id = session.get("user")
    if not user_id:
        return jsonify({"status": "error", "error": "Session expired"}), 401

    strategy = get_strategy(strategy_id)
    if not strategy:
        return jsonify({"status": "error", "error": "Strategy not found"}), 404

    # Check if strategy belongs to user
    if strategy.user_id != user_id:
        return jsonify({"status": "error", "error": "Unauthorized"}), 403

    try:
        # Remove squareoff job if exists
        job_id = f"squareoff_{strategy_id}"
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)

        # Delete strategy and its mappings
        if delete_strategy(strategy_id):
            return jsonify({"status": "success"})
        else:
            return jsonify({"status": "error", "error": "Failed to delete strategy"}), 500
    except Exception as e:
        logger.exception(f"Error deleting strategy {strategy_id}: {str(e)}")
        return jsonify({"status": "error", "error": str(e)}), 500


@chartink_bp.route("/<int:strategy_id>/configure", methods=["GET", "POST"])
@check_session_validity
@limiter.limit(STRATEGY_RATE_LIMIT)
def configure_symbols(strategy_id):
    """Configure symbols for strategy"""
    user_id = session.get("user")
    if not user_id:
        flash("Session expired. Please login again.", "error")
        return redirect(url_for("auth.login"))

    strategy = get_strategy(strategy_id)
    if not strategy:
        abort(404)

    # Check if strategy belongs to user
    if strategy.user_id != user_id:
        abort(403)

    if request.method == "POST":
        try:
            # Get data from either JSON or form
            if request.is_json:
                data = request.get_json()
            else:
                data = request.form.to_dict()

            logger.info(f"Received data: {data}")

            # Handle bulk symbols
            if "symbols" in data:
                symbols_text = data.get("symbols")
                mappings = []

                for line in symbols_text.strip().split("\n"):
                    if not line.strip():
                        continue

                    parts = line.strip().split(",")
                    if len(parts) != 4:
                        raise ValueError(f"Invalid format in line: {line}")

                    symbol, exchange, quantity, product = parts
                    if exchange not in VALID_EXCHANGES:
                        raise ValueError(f"Invalid exchange: {exchange}")

                    mappings.append(
                        {
                            "chartink_symbol": symbol.strip(),
                            "exchange": exchange.strip(),
                            "quantity": int(quantity),
                            "product_type": product.strip(),
                        }
                    )

                if mappings:
                    bulk_add_symbol_mappings(strategy_id, mappings)
                    return jsonify({"status": "success"})

            # Handle single symbol
            else:
                symbol = data.get("symbol")
                exchange = data.get("exchange")
                quantity = data.get("quantity")
                product_type = data.get("product_type")

                logger.info(
                    f"Processing single symbol: symbol={symbol}, exchange={exchange}, quantity={quantity}, product_type={product_type}"
                )

                if not all([symbol, exchange, quantity, product_type]):
                    missing = []
                    if not symbol:
                        missing.append("symbol")
                    if not exchange:
                        missing.append("exchange")
                    if not quantity:
                        missing.append("quantity")
                    if not product_type:
                        missing.append("product_type")
                    raise ValueError(f"Missing required fields: {', '.join(missing)}")

                if exchange not in VALID_EXCHANGES:
                    raise ValueError(f"Invalid exchange: {exchange}")

                try:
                    quantity = int(quantity)
                except ValueError:
                    raise ValueError("Quantity must be a valid number")

                if quantity <= 0:
                    raise ValueError("Quantity must be greater than 0")

                mapping = add_symbol_mapping(
                    strategy_id=strategy_id,
                    chartink_symbol=symbol,
                    exchange=exchange,
                    quantity=quantity,
                    product_type=product_type,
                )

                if mapping:
                    return jsonify({"status": "success"})
                else:
                    raise ValueError("Failed to add symbol mapping")

        except Exception as e:
            error_msg = str(e)
            logger.exception(f"Error configuring symbols: {error_msg}")
            return jsonify({"status": "error", "error": error_msg}), 400

    symbol_mappings = get_symbol_mappings(strategy_id)
    return render_template(
        "chartink/configure_symbols.html",
        strategy=strategy,
        symbol_mappings=symbol_mappings,
        exchanges=VALID_EXCHANGES,
    )


@chartink_bp.route("/<int:strategy_id>/symbol/<int:mapping_id>/delete", methods=["POST"])
@check_session_validity
@limiter.limit(STRATEGY_RATE_LIMIT)
def delete_symbol(strategy_id, mapping_id):
    """Delete symbol mapping"""
    user_id = session.get("user")
    if not user_id:
        return jsonify({"status": "error", "error": "Session expired"}), 401

    strategy = get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        return jsonify({"status": "error", "error": "Strategy not found"}), 404

    try:
        delete_symbol_mapping(mapping_id)
        return jsonify({"status": "success"})
    except Exception as e:
        logger.exception(f"Error deleting symbol mapping: {str(e)}")
        return jsonify({"status": "error", "error": str(e)}), 400


@chartink_bp.route("/<int:strategy_id>/toggle", methods=["POST"])
@check_session_validity
def toggle_strategy_route(strategy_id):
    """Toggle strategy active status"""
    user_id = session.get("user")
    if not user_id:
        flash("Session expired. Please login again.", "error")
        return redirect(url_for("auth.login"))

    strategy = get_strategy(strategy_id)
    if not strategy or strategy.user_id != user_id:
        abort(404)

    try:
        strategy = toggle_strategy(strategy_id)
        if strategy:
            _restore_squareoff_on_activation(strategy)
            status = "activated" if strategy.is_active else "deactivated"
            flash(f"Strategy {status} successfully", "success")
        else:
            flash("Error toggling strategy", "error")
    except Exception as e:
        logger.exception(f"Error toggling strategy: {str(e)}")
        flash("Error toggling strategy", "error")

    return redirect(url_for("chartink_bp.view_strategy", strategy_id=strategy_id))


@chartink_bp.route("/search")
@check_session_validity
def search_symbols():
    """Search symbols endpoint"""
    query = request.args.get("q", "").strip()
    exchange = request.args.get("exchange")

    if not query:
        return jsonify({"results": []})

    results = enhanced_search_symbols(query, exchange)
    return jsonify(
        {
            "results": [
                {"symbol": result.symbol, "name": result.name, "exchange": result.exchange}
                for result in results
            ]
        }
    )


# =============================================================================
# JSON API Endpoints for React Frontend
# =============================================================================


@chartink_bp.route("/api/strategies")
@check_session_validity
def api_get_strategies():
    """API: Get all strategies for current user as JSON"""
    user_id = session.get("user")
    if not user_id:
        return jsonify({"status": "error", "message": "Session expired"}), 401

    strategies = get_user_strategies(user_id)
    return jsonify(
        {
            "strategies": [
                {
                    "id": s.id,
                    "name": s.name,
                    "webhook_id": s.webhook_id,
                    "is_active": s.is_active,
                    "is_intraday": s.is_intraday,
                    "start_time": s.start_time,
                    "end_time": s.end_time,
                    "squareoff_time": s.squareoff_time,
                    "created_at": s.created_at.isoformat() if s.created_at else None,
                    "updated_at": s.updated_at.isoformat() if s.updated_at else None,
                }
                for s in strategies
            ]
        }
    )


@chartink_bp.route("/api/strategy/<int:strategy_id>")
@check_session_validity
def api_get_strategy(strategy_id):
    """API: Get single strategy with mappings as JSON"""
    user_id = session.get("user")
    if not user_id:
        return jsonify({"status": "error", "message": "Session expired"}), 401

    strategy = get_strategy(strategy_id)
    if not strategy:
        return jsonify({"status": "error", "message": "Strategy not found"}), 404

    if strategy.user_id != user_id:
        return jsonify({"status": "error", "message": "Unauthorized"}), 403

    mappings = get_symbol_mappings(strategy_id)

    return jsonify(
        {
            "strategy": {
                "id": strategy.id,
                "name": strategy.name,
                "webhook_id": strategy.webhook_id,
                "is_active": strategy.is_active,
                "is_intraday": strategy.is_intraday,
                "start_time": strategy.start_time,
                "end_time": strategy.end_time,
                "squareoff_time": strategy.squareoff_time,
                "created_at": strategy.created_at.isoformat() if strategy.created_at else None,
                "updated_at": strategy.updated_at.isoformat() if strategy.updated_at else None,
            },
            "mappings": [
                {
                    "id": m.id,
                    "chartink_symbol": m.chartink_symbol,
                    "exchange": m.exchange,
                    "quantity": m.quantity,
                    "product_type": m.product_type,
                    "created_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in mappings
            ],
        }
    )


@chartink_bp.route("/api/strategy", methods=["POST"])
@check_session_validity
@limiter.limit(STRATEGY_RATE_LIMIT)
def api_create_strategy():
    """API: Create new strategy (JSON)"""
    user_id = session.get("user")
    if not user_id:
        return jsonify({"status": "error", "message": "Session expired"}), 401

    try:
        data = request.get_json()
        if not data:
            return jsonify({"status": "error", "message": "No data provided"}), 400

        name = data.get("name", "").strip()
        strategy_type = data.get("strategy_type", "intraday")
        start_time = data.get("start_time")
        end_time = data.get("end_time")
        squareoff_time = data.get("squareoff_time")

        # Validate strategy name
        is_valid_name, name_result = validate_strategy_name(name)
        if not is_valid_name:
            return jsonify({"status": "error", "message": name_result}), 400
        name = name_result

        is_intraday = strategy_type == "intraday"

        if is_intraday:
            if not all([start_time, end_time, squareoff_time]):
                return jsonify(
                    {
                        "status": "error",
                        "message": "All time fields are required for intraday strategy",
                    }
                ), 400

            is_valid, error_msg = validate_strategy_times(start_time, end_time, squareoff_time)
            if not is_valid:
                return jsonify({"status": "error", "message": error_msg}), 400
        else:
            start_time = end_time = squareoff_time = None

        webhook_id = str(uuid.uuid4())

        strategy = create_strategy(
            name=name,
            webhook_id=webhook_id,
            user_id=user_id,
            is_intraday=is_intraday,
            start_time=start_time,
            end_time=end_time,
            squareoff_time=squareoff_time,
        )

        if strategy:
            if is_intraday and squareoff_time:
                schedule_squareoff(strategy.id)

            return jsonify({"status": "success", "data": {"strategy_id": strategy.id}})
        else:
            return jsonify({"status": "error", "message": "Failed to create strategy"}), 500

    except Exception as e:
        logger.exception(f"Error creating strategy via API: {str(e)}")
        return jsonify({"status": "error", "message": str(e)}), 500


@chartink_bp.route("/api/strategy/<int:strategy_id>/toggle", methods=["POST"])
@check_session_validity
def api_toggle_strategy(strategy_id):
    """API: Toggle strategy active status (JSON)"""
    user_id = session.get("user")
    if not user_id:
        return jsonify({"status": "error", "message": "Session expired"}), 401

    strategy = get_strategy(strategy_id)
    if not strategy:
        return jsonify({"status": "error", "message": "Strategy not found"}), 404

    if strategy.user_id != user_id:
        return jsonify({"status": "error", "message": "Unauthorized"}), 403

    try:
        updated_strategy = toggle_strategy(strategy_id)
        if updated_strategy:
            _restore_squareoff_on_activation(updated_strategy)
            return jsonify({"status": "success", "data": {"is_active": updated_strategy.is_active}})
        else:
            return jsonify({"status": "error", "message": "Failed to toggle strategy"}), 500
    except Exception as e:
        logger.exception(f"Error toggling strategy via API: {str(e)}")
        return jsonify({"status": "error", "message": str(e)}), 500


@chartink_bp.route("/webhook/<webhook_id>", methods=["POST"])
@limiter.limit(WEBHOOK_RATE_LIMIT)
def webhook(webhook_id):
    """Handle webhook from Chartink"""
    try:
        # Get strategy by webhook ID
        strategy = get_strategy_by_webhook_id(webhook_id)
        if not strategy:
            logger.error(f"Strategy not found for webhook ID: {webhook_id}")
            return jsonify({"status": "error", "error": "Invalid webhook ID"}), 404

        if not strategy.is_active:
            logger.info(f"Strategy {strategy.id} is inactive, ignoring webhook")
            return jsonify({"status": "success", "message": "Strategy is inactive"})

        # Parse webhook data
        data = request.get_json()
        if not data:
            logger.error(f"No data received in webhook for strategy {strategy.id}")
            return jsonify({"status": "error", "error": "No data received"}), 400

        logger.info(f"Received webhook data: {data}")

        # Determine action from scan name first to apply correct time checks
        scan_name = data.get("scan_name", "").upper()
        if "BUY" in scan_name:
            action = "BUY"
            use_smart_order = False
            is_entry_order = True
        elif "SELL" in scan_name:
            action = "SELL"
            use_smart_order = True
            is_entry_order = False
        elif "SHORT" in scan_name:
            action = "SELL"  # For short entry
            use_smart_order = False
            is_entry_order = True
        elif "COVER" in scan_name:
            action = "BUY"  # For short cover
            use_smart_order = True
            is_entry_order = False
        else:
            error_msg = "No valid action keyword (BUY/SELL/SHORT/COVER) found in scan name"
            logger.error(error_msg)
            return jsonify({"status": "error", "error": error_msg}), 400

        # Time validations for intraday strategies
        if strategy.is_intraday:
            current_time = datetime.now(pytz.timezone("Asia/Kolkata")).time()

            # Convert strategy times to time objects
            start_time = datetime.strptime(strategy.start_time, "%H:%M").time()
            end_time = datetime.strptime(strategy.end_time, "%H:%M").time()
            squareoff_time = datetime.strptime(strategy.squareoff_time, "%H:%M").time()

            # Check if before start time for all orders
            if current_time < start_time:
                logger.info(f"Strategy {strategy.id} received webhook before start time, ignoring")
                return jsonify(
                    {"status": "error", "error": "Cannot place orders before start time"}
                ), 400

            # Check if after squareoff time for all orders
            if current_time >= squareoff_time:
                logger.info(
                    f"Strategy {strategy.id} received webhook after squareoff time, ignoring"
                )
                return jsonify(
                    {"status": "error", "error": "Cannot place orders after squareoff time"}
                ), 400

            # For entry orders (BUY/SHORT), check end time
            if is_entry_order and current_time >= end_time:
                logger.info(f"Strategy {strategy.id} received entry order after end time, ignoring")
                return jsonify(
                    {"status": "error", "error": "Cannot place entry orders after end time"}
                ), 400

        # Get symbols and trigger prices
        symbols = data.get("stocks", "").split(",")
        trigger_prices = data.get("trigger_prices", "").split(",")

        if not symbols:
            logger.error("No symbols received in webhook")
            return jsonify({"status": "error", "error": "No symbols received"}), 400

        # Get symbol mappings
        mappings = get_symbol_mappings(strategy.id)
        if not mappings:
            logger.error(f"No symbol mappings found for strategy {strategy.id}")
            return jsonify({"status": "error", "error": "No symbol mappings configured"}), 400

        mapping_dict = {m.chartink_symbol: m for m in mappings}

        # Get API key from database
        api_key = get_api_key_for_tradingview(strategy.user_id)
        if not api_key:
            logger.error(f"No API key found for user {strategy.user_id}")
            return jsonify({"status": "error", "error": "No API key found"}), 401

        # Process each symbol
        processed_symbols = []
        for symbol in symbols:
            symbol = symbol.strip()
            if not symbol:
                continue

            mapping = mapping_dict.get(symbol)
            if not mapping:
                logger.warning(f"No mapping found for symbol {symbol} in strategy {strategy.id}")
                continue

            # Prepare base payload
            payload = {
                "apikey": api_key,
                "strategy": strategy.name,
                "symbol": mapping.chartink_symbol,
                "exchange": mapping.exchange,
                "action": action,
                "product": mapping.product_type,
                "pricetype": "MARKET",
            }

            # Add quantity based on order type
            if use_smart_order:
                # For SELL and COVER, use smart order with quantity=0 and position_size=0
                payload.update(
                    {
                        "quantity": "0",
                        "position_size": "0",
                        "price": "0",
                        "trigger_price": "0",
                        "disclosed_quantity": "0",
                    }
                )
                endpoint = "placesmartorder"
            else:
                # For BUY and SHORT, use regular order with configured quantity
                payload.update({"quantity": str(mapping.quantity)})
                endpoint = "placeorder"

            logger.info(
                "Queueing %s symbol=%s exchange=%s action=%s qty=%s",
                endpoint,
                payload.get("symbol"),
                payload.get("exchange"),
                payload.get("action"),
                payload.get("quantity"),
            )

            # Queue the order instead of executing directly
            queue_order(endpoint, payload)
            processed_symbols.append(symbol)

        if processed_symbols:
            return jsonify(
                {
                    "status": "success",
                    "message": f"Orders queued for symbols: {', '.join(processed_symbols)}",
                }
            )
        else:
            return jsonify({"status": "warning", "message": "No orders were queued"})

    except Exception as e:
        logger.exception(f"Error processing webhook: {str(e)}")
        return jsonify({"status": "error", "error": str(e)}), 500
