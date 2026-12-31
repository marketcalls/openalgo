"""What the dashboard header shows about a newer OpenAlgo release.

Signed-in sessions only, read-only, and not part of the API-key REST API. It
returns the answer the background check (``services.update_check``) already
holds, so a request never waits on GitHub.

- ``GET /updates/status``: whether the check is on, the version this install
  runs, and the newer release with this install's update steps, or null.
"""

from __future__ import annotations

from flask import Blueprint, Response, jsonify

from services.update_check import checker
from utils.session import check_signed_in

updates_bp = Blueprint("updates_bp", __name__, url_prefix="/updates")


@updates_bp.route("/status", methods=["GET"])
@check_signed_in
def update_status() -> Response:
    """The newer release, if the last check found one."""
    return jsonify({"status": "success", "data": checker.status()})
