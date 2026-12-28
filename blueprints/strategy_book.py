"""HTTP blueprint for Strategy Book — strategy-wise positions, orders, trades, and Live/Sandbox deployment."""

import os

from flask import Blueprint, jsonify, request, session
from flask.typing import ResponseReturnValue

from database.auth_db import get_api_key_for_tradingview, get_auth_token
from limiter import limiter
from services.strategy_book_service import (
    cancel_strategy_orders,
    close_strategy_positions,
    get_strategy_book_snapshot,
    remove_strategy,
    update_strategy_deployment,
)
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

API_RATE_LIMIT = os.getenv("API_RATE_LIMIT", "50 per second")

strategy_book_bp = Blueprint("strategy_book_bp", __name__, url_prefix="/api/strategy-book")


@strategy_book_bp.errorhandler(429)
def ratelimit_handler(_e: object) -> ResponseReturnValue:
    return (
        jsonify(
            {"status": "error", "message": "Rate limit exceeded. Wait a moment and try again."}
        ),
        429,
    )


def _session_credentials() -> tuple[str, str | None, str | None, str | None]:
    user_id = session.get("user", "")
    broker = session.get("broker")
    auth_token = get_auth_token(user_id) if user_id else None
    api_key = get_api_key_for_tradingview(user_id) if user_id else None
    return user_id, auth_token, broker, api_key


@strategy_book_bp.route("/data", methods=["GET"])
@check_session_validity
@limiter.limit(API_RATE_LIMIT)
def strategy_book_data() -> ResponseReturnValue:
    """Return strategy-wise summary, positions, orders, and trades."""
    user_id, auth_token, broker, api_key = _session_credentials()
    view_mode = request.args.get("mode", "all")
    strategy_filter = request.args.get("strategy")

    if not isinstance(view_mode, str) or view_mode not in ("all", "live", "sandbox", "current"):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Invalid view mode. Choose all, live, sandbox, or current.",
                }
            ),
            400,
        )

    snapshot = get_strategy_book_snapshot(
        user_id=user_id,
        auth_token=auth_token,
        broker=broker,
        api_key=api_key,
        view_mode=view_mode,
        strategy_filter=strategy_filter,
    )
    status_code = 200 if snapshot.get("status") == "success" else 400
    return jsonify(snapshot), status_code


@strategy_book_bp.route("/deployment", methods=["POST"])
@check_session_validity
@limiter.limit(API_RATE_LIMIT)
def set_deployment() -> ResponseReturnValue:
    """Set per-strategy deployment mode ('live', 'sandbox', or 'default') and optional metadata."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Send a JSON object with strategy and mode fields.",
                }
            ),
            400,
        )

    strategy = payload.get("strategy")
    mode = payload.get("mode")
    if not isinstance(strategy, str) or not isinstance(mode, str):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Both strategy and mode must be text values.",
                }
            ),
            400,
        )

    capital = payload.get("capital")
    if capital is not None and (isinstance(capital, bool) or not isinstance(capital, (int, float))):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Capital must be a number or omitted.",
                }
            ),
            400,
        )

    multiplier = payload.get("multiplier")
    if multiplier is not None and (isinstance(multiplier, bool) or not isinstance(multiplier, int)):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Multiplier must be a whole number.",
                }
            ),
            400,
        )

    order_tag = payload.get("order_tag")
    if order_tag is not None and not isinstance(order_tag, str):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Order tag must be a text value.",
                }
            ),
            400,
        )

    update_metadata = payload.get("update_metadata", False)
    if not isinstance(update_metadata, bool):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "update_metadata must be true or false.",
                }
            ),
            400,
        )

    user_id = session.get("user", "")
    _ok, resp, status_code = update_strategy_deployment(
        user_id=user_id,
        strategy=strategy,
        mode=mode,
        metadata={
            "capital": float(capital) if capital is not None else None,
            "multiplier": multiplier,
            "order_tag": order_tag,
            "update_metadata": update_metadata,
        },
    )
    return jsonify(resp), status_code


@strategy_book_bp.route("/delete", methods=["POST"])
@check_session_validity
@limiter.limit(API_RATE_LIMIT)
def delete_strategy() -> ResponseReturnValue:
    """Remove a strategy's deployment override and flat book entries."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Send a JSON object with a strategy field.",
                }
            ),
            400,
        )

    strategy = payload.get("strategy")
    if not isinstance(strategy, str):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Strategy name must be a text value.",
                }
            ),
            400,
        )

    user_id, auth_token, broker, api_key = _session_credentials()
    _ok, resp, status_code = remove_strategy(
        user_id=user_id,
        auth_token=auth_token,
        broker=broker,
        api_key=api_key,
        strategy=strategy,
    )
    return jsonify(resp), status_code


@strategy_book_bp.route("/close-positions", methods=["POST"])
@check_session_validity
@limiter.limit(API_RATE_LIMIT)
def close_positions() -> ResponseReturnValue:
    """Close all open positions belonging to one strategy in the requested mode."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Send a JSON object with strategy and mode fields.",
                }
            ),
            400,
        )

    strategy = payload.get("strategy")
    mode = payload.get("mode")
    if not isinstance(strategy, str) or not isinstance(mode, str):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Both strategy and mode must be text values.",
                }
            ),
            400,
        )

    user_id, auth_token, broker, api_key = _session_credentials()
    _ok, resp, status_code = close_strategy_positions(
        user_id=user_id,
        auth_token=auth_token,
        broker=broker,
        api_key=api_key,
        strategy=strategy,
        target_mode=mode,
    )
    return jsonify(resp), status_code


@strategy_book_bp.route("/cancel-orders", methods=["POST"])
@check_session_validity
@limiter.limit(API_RATE_LIMIT)
def cancel_orders() -> ResponseReturnValue:
    """Cancel all open orders belonging to one strategy in the requested mode."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Send a JSON object with strategy and mode fields.",
                }
            ),
            400,
        )

    strategy = payload.get("strategy")
    mode = payload.get("mode")
    if not isinstance(strategy, str) or not isinstance(mode, str):
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Both strategy and mode must be text values.",
                }
            ),
            400,
        )

    user_id, auth_token, broker, api_key = _session_credentials()
    _ok, resp, status_code = cancel_strategy_orders(
        user_id=user_id,
        auth_token=auth_token,
        broker=broker,
        api_key=api_key,
        strategy=strategy,
        target_mode=mode,
    )
    return jsonify(resp), status_code
