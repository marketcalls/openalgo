import csv
import io
from collections import defaultdict
from datetime import datetime

import numpy as np
import pytz
from flask import Blueprint, Response, jsonify, render_template, request, session
from sqlalchemy import func

from database.latency_db import OrderLatency, latency_session
from database.latency_groups import (
    ALL,
    DEFAULT_GROUP,
    get_group,
    group_key_of,
    group_keys,
    is_group,
    label_of,
)
from limiter import limiter
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

latency_bp = Blueprint("latency_bp", __name__, url_prefix="/latency")


def convert_to_ist(timestamp):
    """Convert UTC timestamp to IST"""
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    utc = pytz.timezone("UTC")
    ist = pytz.timezone("Asia/Kolkata")
    if timestamp.tzinfo is None:
        timestamp = utc.localize(timestamp)
    return timestamp.astimezone(ist)


def format_ist_time(timestamp):
    """Format timestamp in IST with 12-hour format"""
    ist_time = convert_to_ist(timestamp)
    return ist_time.strftime("%d-%m-%Y %I:%M:%S %p")


def requested_group(default=DEFAULT_GROUP):
    """The group named in the request, and a refusal if it is not one.

    Returns ``(group, None)``, or ``(None, response)`` for a name that is not a
    group. An unknown name is refused rather than answered with the default:
    figures for the wrong group, shown under the right heading, are exactly
    what this page used to get wrong.
    """
    group = (request.args.get("group") or "").strip().lower() or default
    if is_group(group):
        return group, None
    choices = ", ".join(get_group(key).label for key in group_keys())
    return None, (
        jsonify({"error": f"That is not a latency group. The groups are: {choices}."}),
        400,
    )


def log_to_dict(log):
    """A latency record as the page reads it."""
    return {
        "timestamp": convert_to_ist(log.timestamp).isoformat(),
        "id": log.id,
        "order_id": log.order_id,
        "broker": log.broker,
        "symbol": log.symbol,
        "order_type": log.order_type,
        # The name and group of the endpoint, so the page keeps no table of
        # its own to fall out of step with database/latency_groups.py.
        "endpoint": label_of(log.order_type),
        "group": group_key_of(log.order_type),
        "rtt_ms": log.rtt_ms,
        "validation_latency_ms": log.validation_latency_ms,
        "response_latency_ms": log.response_latency_ms,
        "overhead_ms": log.overhead_ms,
        "queue_wait_ms": log.queue_wait_ms,
        "broker_calls": log.broker_calls,
        "total_latency_ms": log.total_latency_ms,
        "status": log.status,
        "error": log.error,
    }


def get_histogram_data(broker=None):
    """Get histogram data for RTT distribution"""
    try:
        query = OrderLatency.query
        if broker:
            query = query.filter_by(broker=broker)

        # Get all RTT values
        rtts = [r[0] for r in query.with_entities(OrderLatency.rtt_ms).all()]

        if not rtts:
            return {"bins": [], "counts": [], "avg_rtt": 0, "min_rtt": 0, "max_rtt": 0}

        # Calculate statistics
        avg_rtt = sum(rtts) / len(rtts)
        min_rtt = min(rtts)
        max_rtt = max(rtts)

        # Create histogram bins
        bin_count = 30  # Number of bins
        bin_width = (max_rtt - min_rtt) / bin_count if max_rtt > min_rtt else 1

        # Create histogram using numpy
        counts, bins = np.histogram(rtts, bins=bin_count, range=(min_rtt, max_rtt))

        # Convert to list for JSON serialization
        counts = counts.tolist()
        bins = bins.tolist()

        # Create bin labels (use the start of each bin)
        bin_labels = [f"{bins[i]:.1f}" for i in range(len(bins) - 1)]

        data = {
            "bins": bin_labels,
            "counts": counts,
            "avg_rtt": float(avg_rtt),
            "min_rtt": float(min_rtt),
            "max_rtt": float(max_rtt),
        }

        # logger.info(f"Histogram data for broker {broker}: {data}")  # Commented out to reduce log verbosity
        return data

    except Exception as e:
        logger.exception(f"Error getting histogram data: {e}")
        return {"bins": [], "counts": [], "avg_rtt": 0, "min_rtt": 0, "max_rtt": 0}


def generate_csv(logs):
    """Generate CSV file from latency logs with trader-friendly column names"""
    output = io.StringIO()
    writer = csv.writer(output)

    # Write header with accurate, trader-friendly names
    writer.writerow(
        [
            "Date & Time (IST)",
            "Broker",
            "Order ID",
            "Symbol",
            "Order Type",
            "Broker Confirmation (ms)",
            "Platform Overhead (ms)",
            "Total Latency (ms)",
            "Status",
            "Error (if any)",
            "Waiting for Broker Limit (ms)",
            "Broker Calls",
        ]
    )

    # Write data
    for log in logs:
        writer.writerow(
            [
                format_ist_time(log.timestamp),
                log.broker or "N/A",
                log.order_id,
                log.symbol or "N/A",
                log.order_type,
                round(log.rtt_ms, 2),
                round(log.overhead_ms, 2),
                round(log.total_latency_ms, 2),
                log.status,
                log.error or "",
                "" if log.queue_wait_ms is None else round(log.queue_wait_ms, 2),
                "" if log.broker_calls is None else log.broker_calls,
            ]
        )

    return output.getvalue()


@latency_bp.route("/", methods=["GET"])
@check_session_validity
@limiter.limit("60/minute")
def latency_dashboard():
    """Display latency monitoring dashboard"""
    stats = OrderLatency.get_latency_stats()
    recent_logs = OrderLatency.get_recent_logs(limit=100)

    # Get histogram data for each broker
    broker_histograms = {}
    brokers = [b[0] for b in OrderLatency.query.with_entities(OrderLatency.broker).distinct().all()]
    for broker in brokers:
        if broker:  # Skip None values
            broker_histograms[broker] = get_histogram_data(broker)

    # logger.info(f"Broker histograms data: {broker_histograms}")  # Commented out to reduce log verbosity

    # Format timestamps in IST and convert to JSON-serializable format
    logs_json = []
    for log in recent_logs:
        log.formatted_timestamp = format_ist_time(log.timestamp)
        logs_json.append(
            {
                "id": log.id,
                "order_id": log.order_id,
                "broker": log.broker,
                "symbol": log.symbol,
                "order_type": log.order_type,
                "rtt_ms": log.rtt_ms,
                "validation_latency_ms": log.validation_latency_ms,
                "response_latency_ms": log.response_latency_ms,
                "overhead_ms": log.overhead_ms,
                "total_latency_ms": log.total_latency_ms,
                "status": log.status,
                "error": log.error,
                "timestamp": convert_to_ist(log.timestamp).isoformat(),
            }
        )

    return render_template(
        "latency/dashboard.html",
        stats=stats,
        logs=recent_logs,
        logs_json=logs_json,
        broker_histograms=broker_histograms,
    )


@latency_bp.route("/api/logs", methods=["GET"])
@check_session_validity
@limiter.limit("60/minute")
def get_logs():
    """The newest latency records of one group.

    ``group`` picks the group and defaults to orders, so the table headed
    Recent Orders lists orders. It used to list the last hundred calls of any
    kind, and a chart loading its history pushed every order out of it.
    """
    group, refusal = requested_group()
    if refusal:
        return refusal
    try:
        limit = max(1, min(int(request.args.get("limit", 100)), 1000))
    except (TypeError, ValueError):
        return jsonify({"error": "The limit has to be a whole number."}), 400
    try:
        logs = OrderLatency.get_recent_logs(limit=limit, group=group)
        return jsonify([log_to_dict(log) for log in logs])
    except Exception as e:
        logger.exception(f"Error fetching latency logs: {e}")
        return jsonify({"error": "The latency records could not be read. Try again."}), 500


@latency_bp.route("/api/stats", methods=["GET"])
@check_session_validity
@limiter.limit("60/minute")
def get_stats():
    """Latency figures for one group, and the list of groups with their counts.

    ``group`` defaults to orders. The per-broker histograms this used to attach
    are gone: nothing on the page drew them, and building them read every
    record of every broker on each poll.
    """
    group, refusal = requested_group()
    if refusal:
        return refusal
    try:
        return jsonify(OrderLatency.get_latency_stats(group))
    except Exception as e:
        logger.exception(f"Error fetching latency stats: {e}")
        return jsonify({"error": "The latency figures could not be read. Try again."}), 500


@latency_bp.route("/api/broker/<broker>/stats", methods=["GET"])
@check_session_validity
@limiter.limit("60/minute")
def get_broker_stats(broker):
    """API endpoint to get broker-specific latency statistics"""
    group, refusal = requested_group()
    if refusal:
        return refusal
    try:
        stats = OrderLatency.get_latency_stats(group)
        broker_stats = dict(stats.get("broker_stats", {}).get(broker, {}))
        if not broker_stats:
            return jsonify({"error": "Broker not found"}), 404

        # Add histogram data
        broker_stats["histogram"] = get_histogram_data(broker)
        return jsonify(broker_stats)
    except Exception as e:
        logger.exception(f"Error fetching broker stats: {e}")
        return jsonify({"error": str(e)}), 500


@latency_bp.route("/export", methods=["GET"])
@check_session_validity
@limiter.limit("10/minute")
def export_logs():
    """Export latency logs to CSV"""
    # Every record unless a group is named, as before. The page names the
    # group it is showing, so the file matches what is on the screen.
    group, refusal = requested_group(default=ALL)
    if refusal:
        return refusal
    try:
        logs = OrderLatency.get_recent_logs(limit=None, group=group)

        # Generate CSV
        csv_data = generate_csv(logs)

        # Create the response
        filename = "latency_logs.csv" if group == ALL else f"latency_{group}.csv"
        response = Response(
            csv_data,
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )

        return response

    except Exception as e:
        logger.exception(f"Error exporting latency logs: {e}")
        return jsonify({"error": str(e)}), 500


@latency_bp.teardown_app_request
def shutdown_session(exception=None):
    latency_session.remove()
