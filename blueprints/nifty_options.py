"""Flask Blueprint for the Nifty Two Options (/nifty-options) workbench."""

from __future__ import annotations

from flask import Blueprint, jsonify, request, session

from services.nifty_options_backtest import run_backtest
from services.nifty_options_config import read_config, write_config
from services.nifty_options_service import (
    list_oscript_strategies,
    pause,
    read_log_file,
    squareoff_only,
    start,
    status,
    stop_and_close,
)
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

nifty_options_bp = Blueprint(
    "nifty_options_bp",
    __name__,
    url_prefix="/nifty-options",
)


@nifty_options_bp.route("/api/status", methods=["GET"])
@check_session_validity
def api_status():
    return jsonify({"status": "success", **status()}), 200


@nifty_options_bp.route("/api/scripts", methods=["GET"])
@check_session_validity
def api_scripts():
    return jsonify({"status": "success", "scripts": list_oscript_strategies()}), 200


@nifty_options_bp.route("/api/config", methods=["GET"])
@check_session_validity
def api_get_config():
    return jsonify({"status": "success", "config": read_config()}), 200


@nifty_options_bp.route("/api/config", methods=["PUT"])
@check_session_validity
def api_put_config():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Invalid JSON body."}), 400
    user_id = session.get("user")
    cfg, err = write_config(payload, user_id=user_id, require_script_program=True)
    if err or cfg is None:
        return jsonify({"status": "error", "message": err or "Invalid configuration."}), 400
    return jsonify({"status": "success", "config": cfg}), 200


@nifty_options_bp.route("/api/start", methods=["POST"])
@check_session_validity
def api_start():
    user_id = session.get("user")
    if not user_id:
        return jsonify({"status": "error", "message": "Session expired."}), 401
    _ok, body, code = start(user_id)
    return jsonify(body), code


@nifty_options_bp.route("/api/pause", methods=["POST"])
@check_session_validity
def api_pause():
    _ok, body, code = pause()
    return jsonify(body), code


@nifty_options_bp.route("/api/stop", methods=["POST"])
@check_session_validity
def api_stop():
    _ok, body, code = stop_and_close()
    return jsonify(body), code


@nifty_options_bp.route("/api/squareoff", methods=["POST"])
@check_session_validity
def api_squareoff():
    _ok, body, code = squareoff_only()
    return jsonify(body), code


@nifty_options_bp.route("/api/logs/<filename>", methods=["GET"])
@check_session_validity
def api_log_content(filename: str):
    content, err = read_log_file(filename)
    if err is not None:
        code = 404 if "not found" in err.lower() else 400
        return jsonify({"status": "error", "message": err}), code
    return jsonify({"status": "success", "name": filename, "content": content}), 200


@nifty_options_bp.route("/api/backtest", methods=["POST"])
@check_session_validity
def api_backtest():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Invalid JSON body."}), 400
    try:
        result = run_backtest(payload)
        return jsonify({"status": "success", **result}), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("Error in Nifty Two Options backtest: %s", exc)
        return jsonify({"status": "error", "message": str(exc)}), 500
