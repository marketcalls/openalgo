"""The agent's usage by IST week, for the Usage page in Agent settings.

``GET /agent/api/usage/week?weeks_ago=N`` answers week ``N`` back (0, this
week, when omitted): each day's tokens by source, each bot's tokens, cost and
runs, the week's totals and the month's (:mod:`services.agent.usage_report`).
It reads only the usage ledger and the bots' names, never a chat's words.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request, session
from flask.typing import ResponseReturnValue

from limiter import limiter
from services.agent import usage_report
from utils.session import check_session_validity

__all__ = ["USAGE_RATE_LIMIT", "agent_usage_bp"]

agent_usage_bp = Blueprint("agent_usage_bp", __name__, url_prefix="/agent/api")

USAGE_RATE_LIMIT = "120 per minute"


@agent_usage_bp.route("/usage/week", methods=["GET"])
@check_session_validity
@limiter.limit(USAGE_RATE_LIMIT)
def usage_week() -> ResponseReturnValue:
    """One IST week of the agent's usage, and this month's total."""
    weeks_ago = usage_report.weeks_ago_of(request.args.get("weeks_ago", "0"))
    if weeks_ago is None:
        return jsonify({"status": "error", "message": usage_report.WEEKS_REFUSED}), 400
    week = usage_report.read_week(str(session.get("user") or ""), weeks_ago)
    if week is None:
        return jsonify({"status": "error", "message": usage_report.UNREADABLE}), 500
    return jsonify({"status": "success", "data": week.to_dict()})
