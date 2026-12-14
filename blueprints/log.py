# blueprints/log.py

import csv
import io
import json

from datetime import datetime

import pytz
from flask import Blueprint, Response, jsonify, redirect, render_template, request, session, url_for
from sqlalchemy import func

from database.apilog_db import OrderLog
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

log_bp = Blueprint("log_bp", __name__, url_prefix="/logs")


def sanitize_request_data(data):
    """Remove sensitive information from request data"""
    try:
        if isinstance(data, str):
            data = json.loads(data)
        if isinstance(data, dict):
            # Create a copy to avoid modifying the original
            sanitized = data.copy()
            # Remove apikey if present
            sanitized.pop("apikey", None)
            return sanitized
    except json.JSONDecodeError:
        logger.error(f"Error decoding JSON: {data}")
        return {}
    except Exception as e:
        logger.exception(f"Error sanitizing data: {str(e)}")
        return {}
    return data


def format_log_entry(log, ist):
    """Format a single log entry"""
    try:
        request_data = sanitize_request_data(log.request_data)
        try:
            response_data = json.loads(log.response_data) if log.response_data else {}
        except json.JSONDecodeError:
            logger.error(f"Error decoding response JSON for log {log.id}")
            response_data = {}
        except Exception as e:
            logger.exception(f"Error processing response data for log {log.id}: {str(e)}")
            response_data = {}

        # Extract strategy from request data
        strategy = (
            request_data.get("strategy", "Unknown") if isinstance(request_data, dict) else "Unknown"
        )

        return {
            "id": log.id,
            "api_type": log.api_type,
            "request_data": request_data,
            "response_data": response_data,
            "strategy": strategy,
            "created_at": log.created_at.astimezone(ist).strftime("%Y-%m-%d %I:%M:%S %p"),
        }
    except Exception as e:
        logger.exception(f"Error formatting log {log.id}: {str(e)}")
        return {
            "id": log.id,
            "api_type": log.api_type,
            "request_data": {},
            "response_data": {},
            "strategy": "Unknown",
            "created_at": log.created_at.astimezone(ist).strftime("%Y-%m-%d %I:%M:%S %p"),
        }


def get_filtered_logs(start_date=None, end_date=None, search_query=None, page=None, per_page=None):
    """Get filtered logs with pagination"""
    ist = pytz.timezone("Asia/Kolkata")
    query = OrderLog.query

    try:
        # Apply date filters if provided
        if start_date:
            if isinstance(start_date, str):
                start_date = datetime.strptime(start_date, "%Y-%m-%d").date()
            query = query.filter(func.date(OrderLog.created_at) >= start_date)
        if end_date:
            if isinstance(end_date, str):
                end_date = datetime.strptime(end_date, "%Y-%m-%d").date()
            query = query.filter(func.date(OrderLog.created_at) <= end_date)

        # If no dates provided, default to today
        if not start_date and not end_date:
            today_ist = datetime.now(ist).date()
            query = query.filter(func.date(OrderLog.created_at) == today_ist)

        # Apply search filter if provided
        if search_query:
            search = f"%{search_query}%"
            query = query.filter(
                (OrderLog.api_type.ilike(search))
                | (OrderLog.request_data.ilike(search))
                | (OrderLog.response_data.ilike(search))
            )

        # Get total count
        total_logs = query.count()

        # Calculate total pages only if pagination is enabled
        if page is not None and per_page is not None:
            total_pages = (total_logs + per_page - 1) // per_page
            # Apply pagination
            query = (
                query.order_by(OrderLog.created_at.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
            )
        else:
            total_pages = 1
            query = query.order_by(OrderLog.created_at.desc())

        # Format logs
        logs = [format_log_entry(log, ist) for log in query.all()]
        logger.info(f"Retrieved {len(logs)} logs")

        return logs, total_pages, total_logs

    except Exception as e:
        logger.exception(f"Error in get_filtered_logs: {str(e)}")
        return [], 1, 0


def generate_csv(logs):
    """Generate CSV file from logs"""
    try:
        si = io.StringIO()
        writer = csv.writer(si)

        # Write headers - include all possible fields from all request types
        headers = [
            "ID",
            "Timestamp",
            "API Type",
            "Strategy",
            "Exchange",
            "Symbol",
            "Action",
            "Product",
            "Price Type",
            "Quantity",
            "Position Size",  # For placesmartorder
            "Price",
            "Trigger Price",
            "Disclosed Quantity",
            "Order ID",  # For modifyorder, cancelorder
            "Response",
        ]
        writer.writerow(headers)

        # Write data
        for log in logs:
            try:
                request_data = log["request_data"]
                if not isinstance(request_data, dict):
                    request_data = {}

                # Format response data for CSV
                response_data = log["response_data"]
                if isinstance(response_data, dict):
                    response_str = json.dumps(response_data)
                else:
                    response_str = str(response_data)

                # Build row with all possible fields
                row = [
                    log["id"],
                    log["created_at"],
                    log["api_type"],
                    log["strategy"],
                    request_data.get("exchange", ""),
                    request_data.get("symbol", ""),
                    request_data.get("action", ""),
                    request_data.get("product", ""),
                    request_data.get("pricetype", ""),
                    request_data.get("quantity", ""),
                    request_data.get("position_size", ""),  # Only for placesmartorder
                    request_data.get("price", ""),
                    request_data.get("trigger_price", ""),
                    request_data.get("disclosed_quantity", ""),
                    request_data.get("orderid", ""),  # For modifyorder, cancelorder
                    response_str,
                ]
                writer.writerow(row)
                logger.debug(f"Wrote row: {row}")
            except Exception as e:
                logger.exception(f"Error writing row for log {log.get('id')}: {str(e)}")
                continue

        return si.getvalue()

    except Exception as e:
        logger.exception(f"Error generating CSV: {str(e)}")
        raise


@log_bp.route("/")
@check_session_validity
def view_logs():
    try:
        # Get parameters
        start_date = request.args.get("start_date")
        end_date = request.args.get("end_date")
        search_query = request.args.get("search", "").strip()
        page = int(request.args.get("page", 1))
        per_page = 20

        # Get filtered logs
        logs, total_pages, _ = get_filtered_logs(
            start_date=start_date,
            end_date=end_date,
            search_query=search_query,
            page=page,
            per_page=per_page,
        )

        # If AJAX request, return JSON
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"logs": logs, "total_pages": total_pages, "current_page": page})

        logger.info(f"Found {len(logs)} log entries")
        return render_template(
            "logs.html",
            logs=logs,
            total_pages=total_pages,
            current_page=page,
            search_query=search_query,
            start_date=start_date,
            end_date=end_date,
        )

    except Exception as e:
        logger.exception(f"Error in view_logs: {str(e)}")
        return render_template(
            "logs.html",
            logs=[],
            total_pages=1,
            current_page=1,
            search_query="",
            start_date=None,
            end_date=None,
        )


@log_bp.route("/export")
@check_session_validity
def export_logs():
    try:
        logger.info("Starting log export")

        # Get parameters
        start_date = request.args.get("start_date")
        end_date = request.args.get("end_date")
        search_query = request.args.get("search", "").strip()

        logger.info(
            f"Export parameters - start_date: {start_date}, end_date: {end_date}, search: {search_query}"
        )

        # Get all logs without pagination
        logs, _, total = get_filtered_logs(
            start_date=start_date,
            end_date=end_date,
            search_query=search_query,
            page=None,
            per_page=None,
        )

        logger.info(f"Retrieved {total} logs for export")

        # Generate CSV content
        csv_output = generate_csv(logs)

        # Generate filename with timestamp
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"openalgo_logs_{timestamp}.csv"

        logger.info(f"Generated CSV file: {filename}")

        return Response(
            csv_output,
            mimetype="text/csv",
            headers={
                "Content-Disposition": f"attachment; filename={filename}",
                "Content-Type": "text/csv",
            },
        )

    except Exception as e:
        logger.exception(f"Error exporting logs: {e}")
        return jsonify({"error": "An error occurred while exporting logs"}), 500
