import time
from concurrent.futures import ThreadPoolExecutor
from functools import wraps

from flask import g, request
from flask_restx import Resource

from database.auth_db import db_session as auth_db_session
from database.auth_db import get_broker_name
from database.latency_db import OrderLatency, init_latency_db, latency_session, purge_old_data_logs
from utils.logging import get_logger

logger = get_logger(__name__)

# Shared single-worker executor: the latency record commit (SQLite fsync) runs
# off the request thread so it never delays the order response. One worker
# keeps writes serialized and bounds the scoped sessions to a single
# long-lived thread.
_latency_log_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="latency-log")

#: Latency records of these types are kept forever; everything else is a data
#: query and is purged after a week. Must stay in step with the set in
#: ``database.latency_db.purge_old_data_logs``, which does the deleting -- a
#: type here but missing there is purged despite being an order.
#:
#: A GTT is an order instruction, not a data query. It can also rest for a year
#: before firing, so purging its placement latency after a week would discard
#: the record long before the order it describes exists.
KEEP_FOREVER_TYPES = frozenset(
    {
        "PLACE",
        "SMART",
        "MODIFY",
        "CANCEL",
        "CLOSE",
        "CANCEL_ALL",
        "BASKET",
        "SPLIT",
        "OPTIONS",
        "OPTIONS_MULTI",
        "GTT_PLACE",
        "GTT_MODIFY",
        "GTT_CANCEL",
    }
)


def _log_latency_async(
    api_key, order_id, user_id, symbol, order_type, latencies, status, error, broker=None
):
    """Resolve broker name and persist the latency record. Runs on the executor thread.

    ``broker`` is resolved by the caller when the request carried no API key --
    session-authenticated UI routes (the scalping terminal, the Positions close
    buttons) authenticate by cookie and send none, and the Flask session is not
    readable from this thread.
    """
    try:
        broker_name = broker or (get_broker_name(api_key) if api_key else None)
        OrderLatency.log_latency(
            order_id=order_id,
            user_id=user_id,
            broker=broker_name,
            symbol=symbol,
            order_type=order_type,
            latencies=latencies,
            request_body=None,  # Not storing to save database space
            response_body=None,  # Not storing to save database space
            status=status,
            error=error,
        )
    except Exception as e:
        logger.exception(f"Error logging latency asynchronously: {e}")
    finally:
        # Both sessions must be removed on this thread: an unremoved scoped
        # session keeps its read transaction (and SQLite lock) open.
        latency_session.remove()
        auth_db_session.remove()


def _response_payload(response):
    """The JSON body of a view's return value, as a dict.

    Flask views may return any of these, and all of them turn up here:

      - ``make_response(jsonify(d), code)`` -> a Response          (RESTX)
      - ``jsonify(d), code``                -> (Response, int)  (blueprints)
      - ``d, code``                         -> (dict, int)
      - ``send_file(...)``                  -> a Response with no JSON body

    Only the first and third were understood before, so blueprint routes -- the
    scalping terminal's order endpoints and the Positions close buttons -- had
    their payload read as ``{}`` and every record logged an order id of "unknown".
    A file download has a ``.json`` property that resolves to None rather than
    raising, so it still falls through to ``{}``.
    """
    if isinstance(response, tuple):
        response = response[0] if response else None

    if isinstance(response, dict):
        return response

    payload = getattr(response, "json", None)
    return payload if isinstance(payload, dict) else {}


def _session_broker():
    """The logged-in broker, for requests that carry no API key.

    Session-authenticated UI routes have no ``apikey`` in the body, so the record
    would otherwise land with an empty broker and never group under the broker it
    was actually sent to. Read here, on the request thread -- the executor thread
    that writes the record has no session.
    """
    try:
        from flask import session

        return session.get("broker")
    except Exception:  # outside a request context, or no session configured
        return None


class LatencyTracker:
    """Helper class to track latencies across different stages of order execution"""

    def __init__(self) -> None:
        """
        Initialize the LatencyTracker instance.
        """
        self.start_time = time.time()
        self.stage_times = {}
        self.current_stage = None
        self.stage_start = None
        self.request_start = None
        self.request_end = None

    def start_stage(self, stage_name):
        """Start timing a new stage"""
        self.current_stage = stage_name
        self.stage_start = time.time()
        if stage_name == "broker_request":
            self.request_start = self.stage_start

    def end_stage(self):
        """End timing the current stage"""
        if self.current_stage and self.stage_start:
            current_time = time.time()
            duration = (current_time - self.stage_start) * 1000  # Convert to milliseconds
            self.stage_times[self.current_stage] = duration
            if self.current_stage == "broker_request":
                self.request_end = current_time
            self.current_stage = None
            self.stage_start = None

    def get_total_time(self):
        """Get total time since tracker was created"""
        return (time.time() - self.start_time) * 1000  # Convert to milliseconds

    def get_rtt(self):
        """Get round-trip time (comparable to Postman/Bruno)"""
        if self.request_start and self.request_end:
            return (self.request_end - self.request_start) * 1000
        return 0

    def get_overhead(self):
        """Get total overhead from our processing"""
        return self.stage_times.get("validation", 0) + self.stage_times.get("broker_response", 0)


def track_latency(api_type):
    """Decorator to track latency for API endpoints"""

    def decorator(f):
        """
        The actual decorator that wraps the target function.

        Args:
            f (callable): The function to be decorated.

        Returns:
            callable: The wrapped function.
        """
        @wraps(f)
        def wrapped(*args, **kwargs):
            """
            The wrapped function that instruments execution time and context.

            Args:
                *args: Positional arguments passed to the original function.
                **kwargs: Keyword arguments passed to the original function.

            Returns:
                Any: The response from the original function.
            """
            # Initialize latency tracker
            tracker = LatencyTracker()
            g.latency_tracker = tracker

            try:
                # Record the actual start time for overhead calculation
                # (after Flask routing/middleware has completed)
                endpoint_start_time = time.time()
                g.endpoint_start_time = endpoint_start_time

                # Start validation stage
                tracker.start_stage("validation")

                # Get request data for logging
                request_data = request.get_json() if request.is_json else {}

                # End validation stage after getting request data
                tracker.end_stage()

                # Start broker request stage
                tracker.start_stage("broker_request")

                # Execute the actual endpoint
                response = f(*args, **kwargs)

                # End broker request stage
                tracker.end_stage()

                # Start response processing stage
                tracker.start_stage("broker_response")

                # Get response data. A file download (e.g. the portfolio
                # tearsheet) has a `.json` property but isn't JSON, so it
                # resolves to None rather than raising.
                response_data = _response_payload(response)

                # End response processing stage
                tracker.end_stage()

                # Get status code
                if isinstance(response, tuple):
                    status_code = response[1] if len(response) > 1 else 200
                else:
                    status_code = getattr(response, "status_code", 200)

                # Calculate latencies using actual broker API time
                # Get actual broker API call time (if available from httpx_client)
                broker_api_time = getattr(g, "broker_api_time", None)
                endpoint_start_time = getattr(g, "endpoint_start_time", None)

                if broker_api_time is not None and endpoint_start_time is not None:
                    # Calculate total time from when endpoint actually started executing
                    # (excludes Flask routing/middleware overhead)
                    current_time = time.time()
                    total_time = (current_time - endpoint_start_time) * 1000  # ms

                    # Broker API time is what the httpx hook captured
                    rtt = broker_api_time

                    # Platform overhead is everything except the broker API call
                    overhead = total_time - broker_api_time

                    # Total is the sum
                    total = total_time
                else:
                    # Fallback to old calculation if broker API time not available
                    rtt = tracker.get_rtt()
                    overhead = tracker.get_overhead()
                    total = rtt + overhead

                # Log the latency data
                # Handle the case where orderid might be null in the response
                order_id = response_data.get("orderid")
                if order_id is None:
                    order_id = response_data.get("request_id", "unknown")

                # Persist off the request thread: broker-name lookup and the
                # SQLite commit must not delay the order response.
                _latency_log_executor.submit(
                    _log_latency_async,
                    request_data.get("apikey"),
                    order_id,
                    g.get("user_id"),
                    request_data.get("symbol"),
                    api_type,
                    {
                        "rtt": rtt,  # Round-trip time (comparable to Postman/Bruno)
                        "validation": tracker.stage_times.get("validation", 0),
                        "broker_response": tracker.stage_times.get("broker_response", 0),
                        "overhead": overhead,
                        "total": total,
                    },
                    "SUCCESS" if status_code < 400 else "FAILED",
                    response_data.get("message") if status_code >= 400 else None,
                    _session_broker() if not request_data.get("apikey") else None,
                )

                return response

            except Exception as e:
                # Log error latency using actual broker API time if available
                broker_api_time = getattr(g, "broker_api_time", None)
                endpoint_start_time = getattr(g, "endpoint_start_time", None)

                if broker_api_time is not None and endpoint_start_time is not None:
                    current_time = time.time()
                    total_time = (current_time - endpoint_start_time) * 1000
                    rtt = broker_api_time
                    overhead = total_time - broker_api_time
                else:
                    total_time = tracker.get_total_time()
                    rtt = tracker.get_rtt()
                    overhead = tracker.get_overhead()

                has_request_data = "request_data" in locals()
                _latency_log_executor.submit(
                    _log_latency_async,
                    request_data.get("apikey") if has_request_data else None,
                    "error",
                    g.get("user_id"),
                    request_data.get("symbol") if has_request_data else None,
                    api_type,
                    {
                        "rtt": rtt,
                        "validation": tracker.stage_times.get("validation", 0),
                        "broker_response": 0,
                        "overhead": overhead,
                        "total": total_time,
                    },
                    "FAILED",
                    str(e),
                    _session_broker()
                    if not (has_request_data and request_data.get("apikey"))
                    else None,
                )
                raise

        return wrapped

    return decorator


def wrap_resource_methods(resource_class, api_type):
    """Helper function to wrap all methods of a Resource class with latency tracking"""
    for method in ["get", "post", "put", "delete", "patch"]:
        if hasattr(resource_class, method):
            original_method = getattr(resource_class, method)
            if isinstance(original_method, (classmethod, staticmethod)):
                original_method = original_method.__get__(None, resource_class)
            setattr(resource_class, method, track_latency(api_type)(original_method))


def init_latency_monitoring(app):
    """Initialize latency monitoring"""
    # Initialize the latency database
    init_latency_db()

    # Auto-purge old data endpoint logs (keep order logs forever, purge data logs after 7 days)
    purge_old_data_logs(days=7)

    # Import all RESTX API resources
    from restx_api import api

    # Map of endpoint names to their types
    # ORDER endpoints: Keep latency logs forever
    # DATA endpoints: Auto-purge after 7 days
    api_types = {
        # Order execution endpoints (keep forever)
        "place_order": "PLACE",
        "place_smart_order": "SMART",
        "modify_order": "MODIFY",
        "cancel_order": "CANCEL",
        "close_position": "CLOSE",
        "cancel_all_order": "CANCEL_ALL",
        "basket_order": "BASKET",
        "split_order": "SPLIT",
        "options_order": "OPTIONS",
        "options_multiorder": "OPTIONS_MULTI",
        # GTT. These were already being wrapped - an unmapped namespace falls
        # back to its uppercased name - but as PLACE_GTT_ORDER etc, which does
        # not match the ORDER_TYPES set below, so GTT latency was being purged
        # after 7 days as though it were a data query.
        "place_gtt_order": "GTT_PLACE",
        "modify_gtt_order": "GTT_MODIFY",
        "cancel_gtt_order": "GTT_CANCEL",
        # Data/Account endpoints (auto-purge after 7 days)
        "quotes": "QUOTES",
        "history": "HISTORY",
        "depth": "DEPTH",
        "intervals": "INTERVALS",
        "funds": "FUNDS",
        "orderbook": "ORDERBOOK",
        "tradebook": "TRADEBOOK",
        "positionbook": "POSITIONBOOK",
        "holdings": "HOLDINGS",
        "orderstatus": "STATUS",
        "openposition": "POSITION",
        "instruments": "INSTRUMENTS",
        "search": "SEARCH",
        "symbol": "SYMBOL",
        "expiry": "EXPIRY",
        "margin": "MARGIN",
        "option_greeks": "GREEKS",
        "multi_option_greeks": "MULTI_GREEKS",
        "option_symbol": "OPTION_SYMBOL",
        "synthetic_future": "SYNTHETIC",
        "ticker": "TICKER",
        "ping": "PING",
        "analyzer": "ANALYZER",
        "chart": "CHART",
        "market/holidays": "MARKET_HOLIDAYS",
        "market/timings": "MARKET_TIMINGS",
    }

    # Wrap all API endpoints with latency tracking
    for namespace in api.namespaces:
        api_type = api_types.get(namespace.name, namespace.name.upper())

        # Get all resources in the namespace
        for resource in namespace.resources:
            # Get the actual resource class
            resource_class = resource.resource

            # Wrap all methods of the resource
            wrap_resource_methods(resource_class, api_type)
