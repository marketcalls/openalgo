import os
import secrets
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from flask import (
    Blueprint,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask.typing import ResponseReturnValue

from database.auth_db import (
    get_api_key,
    get_api_key_for_tradingview,
    get_order_mode,
    update_order_mode,
    upsert_api_key,
    verify_api_key,
)
from database.order_mode import OrderMode
from utils.logging import get_logger
from utils.session import check_session_validity

# Path to React frontend
FRONTEND_DIST = Path(__file__).parent.parent / "frontend" / "dist"

logger = get_logger(__name__)

api_key_bp = Blueprint("api_key_bp", __name__, url_prefix="/")

# Initialize Argon2 hasher
ph = PasswordHasher()


def generate_api_key():
    """Generate a secure random API key"""
    # Generate 32 bytes of random data and encode as hex
    return secrets.token_hex(32)


class RequestRefused(Exception):
    """A POST refused before anything is changed, with the sentence the trader reads."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def _names_another_account(body: dict[str, Any], account: str) -> bool:
    return "user_id" in body and body["user_id"] != account


def _account_and_body() -> tuple[str, dict[str, Any]]:
    """The signed-in account and the JSON object a POST to this page carries.

    Security: the account changed is always the session's, never one the
    request names. Pages from releases that sent ``user_id`` send the signed-in
    account's own name, so that value is accepted and ignored; any other value
    is refused.

    Raises:
        RequestRefused: No account is signed in, the body is not a JSON object,
            or the body names another account.
    """
    account = session.get("user")
    if not isinstance(account, str) or not account:
        raise RequestRefused("Your sign-in has ended. Sign in again, then retry.", 401)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise RequestRefused("The request could not be read. Reload the page and try again.", 400)
    if _names_another_account(body, account):
        raise RequestRefused(
            "This request names an account other than the one signed in. "
            "Reload the page and try again.",
            403,
        )
    return account, body


def _refusal(refused: RequestRefused) -> ResponseReturnValue:
    return jsonify({"error": refused.message}), refused.status


@api_key_bp.route("/apikey", methods=["GET", "POST"])
@check_session_validity
def manage_api_key() -> ResponseReturnValue:
    if request.method == "GET":
        login_username = session["user"]
        # Get the decrypted API key if it exists
        api_key = get_api_key_for_tradingview(login_username)
        has_api_key = api_key is not None
        mode = get_order_mode(login_username) if has_api_key else OrderMode.UNKNOWN
        # None when there is no key or its mode could not be read, never a guessed mode.
        order_mode = None if mode is OrderMode.UNKNOWN else mode.value
        logger.info(f"Checking API key status for user: {login_username}, order_mode: {order_mode}")

        # Return JSON if Accept header requests it (for React frontend)
        if request.headers.get("Accept") == "application/json":
            resp = jsonify(
                {
                    "login_username": login_username,
                    "has_api_key": has_api_key,
                    "api_key": api_key,
                    "order_mode": order_mode,
                }
            )
            resp.headers["Cache-Control"] = "no-store, max-age=0"
            resp.headers["Pragma"] = "no-cache"
            return resp

        # Serve React app for browser navigation
        index_path = FRONTEND_DIST / "index.html"
        if index_path.exists():
            return send_file(index_path, mimetype="text/html")

        # Fallback to old template if React build not available
        return render_template(
            "apikey.html",
            login_username=login_username,
            has_api_key=has_api_key,
            api_key=api_key,
            order_mode=order_mode,
        )
    else:
        try:
            user_id, _ = _account_and_body()
        except RequestRefused as refused:
            logger.warning(f"API key regeneration refused: {refused.message}")
            return _refusal(refused)

        # Generate new API key
        api_key = generate_api_key()

        # Store the API key (auth_db will handle both hashing and encryption)
        key_id = upsert_api_key(user_id, api_key)

        if key_id is not None:
            logger.info(f"API key updated successfully for user: {user_id}")
            resp = jsonify(
                {"message": "API key updated successfully.", "api_key": api_key, "key_id": key_id}
            )
            resp.headers["Cache-Control"] = "no-store, max-age=0"
            resp.headers["Pragma"] = "no-cache"
            return resp
        else:
            logger.error(f"Failed to update API key for user: {user_id}")
            return jsonify({"error": "Failed to update API key"}), 500


@api_key_bp.route("/apikey/mode", methods=["POST"])
@check_session_validity
def update_api_key_mode() -> ResponseReturnValue:
    """Switch the signed-in account between auto and semi_auto order mode."""
    try:
        user_id, body = _account_and_body()
    except RequestRefused as refused:
        logger.warning(f"Order mode change refused: {refused.message}")
        return _refusal(refused)

    mode = body.get("mode")
    if not isinstance(mode, str) or mode not in ("auto", "semi_auto"):
        logger.warning(f"Order mode change refused: invalid mode {mode!r}")
        return jsonify({"error": 'Invalid mode. Must be "auto" or "semi_auto"'}), 400

    try:
        # Update the order mode
        success = update_order_mode(user_id, mode)

        if success:
            logger.info(f"Order mode updated successfully for user: {user_id}, new mode: {mode}")
            return jsonify({"message": f"Order mode updated to {mode}", "mode": mode})
        else:
            logger.error(f"Failed to update order mode for user: {user_id}")
            return jsonify({"error": "Failed to update order mode"}), 500

    except Exception as e:
        logger.exception(f"Error updating order mode: {e}")
        return jsonify({"error": "An error occurred while updating order mode"}), 500
