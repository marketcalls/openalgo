"""A backtest's tearsheet and trades file, served to the trader who ran it.

``GET /agent/api/backtests/<run id>/tearsheet`` answers with the run's HTML
tearsheet and ``GET /agent/api/backtests/<run id>/trades`` with its trades as
CSV, both kept by :mod:`services.agent.backtest.store`.

Security invariants
-------------------

* **Only the run's owner.** A run is looked up under the signed-in user's own
  folder; somebody else's run answers 404 exactly like a missing one.
* **The path is never built from the request alone.** The run id must match
  the store's pattern and the file is one of two fixed names before any path
  is made (:func:`services.agent.backtest.store.find`).
* **The tearsheet cannot reach this origin.** It is the SDK's own page, with
  its charts' scripts inline, and it carries the strategy's own text, so it is
  sent with ``Content-Security-Policy: sandbox allow-scripts`` and no
  ``allow-same-origin``: its scripts run in an opaque origin, with no cookie,
  no storage and no request to anywhere (``default-src 'none'``).
* **No other origin embeds them.** ``Cross-Origin-Resource-Policy:
  same-origin`` and ``nosniff`` on both.
"""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, send_file, session
from flask.typing import ResponseReturnValue

from limiter import limiter
from services.agent.backtest import card, store
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

__all__ = ["BACKTEST_RATE_LIMIT", "agent_backtests_bp"]

agent_backtests_bp = Blueprint("agent_backtests_bp", __name__, url_prefix=card.ROUTE)

BACKTEST_RATE_LIMIT = "120 per minute"
NOT_FOUND = "That backtest is not one of yours."
TEARSHEET_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data: blob:; font-src data:; sandbox allow-scripts"
)

_backtest_limit = limiter.shared_limit(BACKTEST_RATE_LIMIT, scope="agent_backtests")


def _not_found() -> tuple[Response, int]:
    return jsonify({"status": "error", "message": NOT_FOUND}), 404


def _send(run_id: str, name: str, mimetype: str, *, attachment: bool) -> ResponseReturnValue:
    username = session.get("user")
    path = store.find(str(username), run_id, name) if username else None
    if path is None:
        return _not_found()
    try:
        response = send_file(
            path,
            mimetype=mimetype,
            as_attachment=attachment,
            download_name=f"backtest-{run_id}-{name}",
            conditional=True,
            max_age=0,
        )
    except OSError:
        logger.warning("A kept backtest file %s of run %s could not be read", name, run_id)
        return _not_found()
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "private, no-store"
    return response


@agent_backtests_bp.route("/<run_id>/tearsheet", methods=["GET"])
@check_session_validity
@_backtest_limit
def get_tearsheet(run_id: str) -> ResponseReturnValue:
    """The run's tearsheet, as a page of its own."""
    response = _send(run_id, store.TEARSHEET_FILE, "text/html", attachment=False)
    if isinstance(response, Response):
        response.headers["Content-Security-Policy"] = TEARSHEET_POLICY
    return response


@agent_backtests_bp.route("/<run_id>/trades", methods=["GET"])
@check_session_validity
@_backtest_limit
def get_trades(run_id: str) -> ResponseReturnValue:
    """The run's trades, as a CSV download."""
    response = _send(run_id, store.TRADES_FILE, "text/csv", attachment=True)
    if isinstance(response, Response):
        response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response
