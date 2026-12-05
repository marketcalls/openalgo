"""
Backtest Archive Blueprint.

Provides persistent storage and filtered querying (by security/underlying,
strategy, profit/loss, interval, search text, favorites, and sorting) for
OpenScript backtest runs across both /trading and /backtest-archive.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from database.backtest_archive_db import (
    clear_runs,
    deduplicate_runs,
    delete_run,
    get_run,
    list_runs,
    save_run,
    update_run,
)
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

backtest_archive_bp = Blueprint(
    "backtest_archive_bp",
    __name__,
    url_prefix="/backtest-archive",
)


def _opt_float(raw: str | None) -> float | None:
    if raw is None or raw.strip() == "":
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _opt_int(raw: str | None) -> int | None:
    if raw is None or raw.strip() == "":
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


@backtest_archive_bp.route("/api/runs", methods=["GET"])
@check_session_validity
def api_list_runs():
    """List archived backtest runs matching filters, with aggregates and facets."""
    try:
        result = list_runs(
            security=request.args.get("security", ""),
            strategy=request.args.get("strategy", ""),
            pnl=request.args.get("pnl", "all"),
            interval=request.args.get("interval", ""),
            exchange=request.args.get("exchange", ""),
            query=request.args.get("q", ""),
            min_pnl=_opt_float(request.args.get("min_pnl")),
            max_pnl=_opt_float(request.args.get("max_pnl")),
            min_win_rate=_opt_float(request.args.get("min_win_rate")),
            min_trades=_opt_int(request.args.get("min_trades")),
            favorites_only=request.args.get("favorites", "").lower() in ("1", "true", "yes"),
            sort_by=request.args.get("sort_by", "createdAt"),
            sort_dir=request.args.get("sort_dir", "desc"),
            limit=_opt_int(request.args.get("limit")) or 200,
            offset=_opt_int(request.args.get("offset")) or 0,
        )
        return jsonify({"status": "success", **result}), 200
    except Exception as exc:
        logger.exception(f"Error listing backtest archive runs: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@backtest_archive_bp.route("/api/runs", methods=["POST"])
@check_session_validity
def api_save_run():
    """Save a completed OpenScript backtest run into db/backtest_archive.db."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Invalid JSON body"}), 400
    try:
        saved = save_run(payload)
        return jsonify({"status": "success", "run": saved}), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception as exc:
        logger.exception(f"Error saving backtest run: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@backtest_archive_bp.route("/api/runs/<run_id>", methods=["GET"])
@check_session_validity
def api_get_run(run_id: str):
    """Fetch full details (trades, equity curve, inputs, settings) for one run."""
    try:
        run = get_run(run_id)
        if run is None:
            return jsonify({"status": "error", "message": "Archived run not found"}), 404
        return jsonify({"status": "success", "run": run}), 200
    except Exception as exc:
        logger.exception(f"Error loading backtest archive run {run_id}: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@backtest_archive_bp.route("/api/runs/<run_id>", methods=["PATCH"])
@check_session_validity
def api_update_run(run_id: str):
    """Update notes, tags, or favorite flag for an archived run."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Invalid JSON body"}), 400
    try:
        updated = update_run(run_id, payload)
        if updated is None:
            return jsonify({"status": "error", "message": "Archived run not found"}), 404
        return jsonify({"status": "success", "run": updated}), 200
    except Exception as exc:
        logger.exception(f"Error updating backtest archive run {run_id}: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@backtest_archive_bp.route("/api/runs/<run_id>", methods=["DELETE"])
@check_session_validity
def api_delete_run(run_id: str):
    """Delete one archived backtest run."""
    try:
        deleted = delete_run(run_id)
        if not deleted:
            return jsonify({"status": "error", "message": "Archived run not found"}), 404
        return jsonify({"status": "success"}), 200
    except Exception as exc:
        logger.exception(f"Error deleting backtest archive run {run_id}: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@backtest_archive_bp.route("/api/runs", methods=["DELETE"])
@check_session_validity
def api_clear_runs():
    """Delete all archived backtest runs."""
    try:
        count = clear_runs()
        return jsonify({"status": "success", "deleted": count}), 200
    except Exception as exc:
        logger.exception(f"Error clearing backtest archive: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@backtest_archive_bp.route("/api/deduplicate", methods=["POST"])
@check_session_validity
def api_deduplicate_runs():
    """Remove any existing exact duplicate backtest runs from the archive."""
    try:
        removed = deduplicate_runs()
        return jsonify({"status": "success", "removed": removed}), 200
    except Exception as exc:
        logger.exception(f"Error deduplicating backtest archive: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500
