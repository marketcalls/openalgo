"""
Stress & Sweep Archive Blueprint.

Provides persistent storage for Robustness scorecards and Parameter Sweep grids,
plus incremental collation endpoints keyed by `(contextKey, comboKey)` so
multi-batch sweeps accumulate without re-simulating previously tested points.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from database.stress_archive_db import (
    clear_collated_cells,
    delete_stress_run,
    get_collated_cells,
    get_stress_run,
    list_stress_runs,
    save_stress_run,
    update_stress_run,
)
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

stress_archive_bp = Blueprint(
    "stress_archive_bp",
    __name__,
    url_prefix="/stress-archive",
)


def _opt_int(raw: str | None) -> int | None:
    if raw is None or raw.strip() == "":
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


@stress_archive_bp.route("/api/runs", methods=["GET"])
@check_session_validity
def api_list_stress_runs():
    try:
        result = list_stress_runs(
            kind=request.args.get("kind", "all"),
            security=request.args.get("security", ""),
            strategy=request.args.get("strategy", ""),
            interval=request.args.get("interval", ""),
            grade=request.args.get("grade", ""),
            query=request.args.get("q", ""),
            favorites_only=request.args.get("favorites", "").lower() in ("1", "true", "yes"),
            sort_by=request.args.get("sort_by", "createdAt"),
            sort_dir=request.args.get("sort_dir", "desc"),
            limit=_opt_int(request.args.get("limit")) or 200,
            offset=_opt_int(request.args.get("offset")) or 0,
        )
        return jsonify({"status": "success", **result}), 200
    except Exception as exc:
        logger.exception(f"Error listing stress archive runs: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@stress_archive_bp.route("/api/runs", methods=["POST"])
@check_session_validity
def api_save_stress_run():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Invalid JSON body"}), 400
    try:
        saved = save_stress_run(payload)
        return jsonify({"status": "success", "run": saved}), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception as exc:
        logger.exception(f"Error saving stress archive run: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@stress_archive_bp.route("/api/runs/<run_id>", methods=["GET"])
@check_session_validity
def api_get_stress_run(run_id: str):
    run = get_stress_run(run_id)
    if not run:
        return jsonify({"status": "error", "message": "Run not found"}), 404
    return jsonify({"status": "success", "run": run}), 200


@stress_archive_bp.route("/api/runs/<run_id>", methods=["PATCH"])
@check_session_validity
def api_update_stress_run(run_id: str):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Invalid JSON body"}), 400
    updated = update_stress_run(run_id, payload)
    if not updated:
        return jsonify({"status": "error", "message": "Run not found"}), 404
    return jsonify({"status": "success", "run": updated}), 200


@stress_archive_bp.route("/api/runs/<run_id>", methods=["DELETE"])
@check_session_validity
def api_delete_stress_run(run_id: str):
    if not delete_stress_run(run_id):
        return jsonify({"status": "error", "message": "Run not found"}), 404
    return jsonify({"status": "success"}), 200


@stress_archive_bp.route("/api/sweep/collated", methods=["POST"])
@check_session_validity
def api_get_collated_cells():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Invalid JSON body"}), 400
    context_key = str(payload.get("contextKey") or "").strip()
    if not context_key:
        return jsonify({"status": "error", "message": "contextKey is required"}), 400
    cells = get_collated_cells(context_key)
    return jsonify({"status": "success", "cells": cells, "count": len(cells)}), 200


@stress_archive_bp.route("/api/sweep/clear-context", methods=["POST"])
@check_session_validity
def api_clear_collated_context():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"status": "error", "message": "Invalid JSON body"}), 400
    context_key = str(payload.get("contextKey") or "").strip()
    if not context_key:
        return jsonify({"status": "error", "message": "contextKey is required"}), 400
    deleted = clear_collated_cells(context_key)
    return jsonify({"status": "success", "deleted": deleted}), 200
