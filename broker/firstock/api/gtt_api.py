"""Firstock OCO orders behind OpenAlgo's GTT endpoints.

Endpoints, all POST with the credentials in the body::

    /placeOcoOrder    -> data.OCOid
    /modifyOcoOrder   takes OCOid and both legs again
    /cancelOcoOrder   takes OCOid

Firstock publishes no endpoint that lists OCO orders, so ``get_gtt_book``
answers with an error. An empty list would tell the trader nothing is active.

A request that was sent and not clearly answered may have reached Firstock, so
none is ever sent again from here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx

from broker.firstock.mapping.gtt_data import GttRefused, build_oco_order
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

BASE_URL = "https://api.firstock.in/V1"

NO_ANSWER = (
    "Firstock did not give a clear answer, so the OCO order may or may not have been {done}. "
    "Check it in the Firstock app before trying again."
)
NO_BOOK = (
    "Firstock does not share its list of OCO orders. See them in the Firstock app. "
    "To change or cancel one from OpenAlgo, use the trigger ID returned when it was placed."
)


@dataclass(frozen=True)
class GttAnswer:
    """The response object the GTT service reads ``status`` from."""

    status: int


def _error(message: str) -> dict[str, Any]:
    return {"status": "error", "message": message}


def _send(
    endpoint: str, body: dict[str, Any], auth: str, done: str
) -> tuple[dict[str, Any] | None, dict[str, Any], int]:
    """POST one OCO request.

    Returns:
        ``(data, {}, 200)`` when Firstock accepted it, else
        ``(None, error reply, status)``.
    """
    user_id = os.getenv("BROKER_API_KEY", "")[:-4]
    unclear = _error(NO_ANSWER.format(done=done))
    try:
        response = get_httpx_client().request(
            "POST",
            f"{BASE_URL}{endpoint}",
            json={"userId": user_id, "jKey": auth, **body},
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        reply = response.json()
    except (httpx.HTTPError, ValueError):
        logger.exception(f"Firstock {endpoint}: no usable answer")
        return None, unclear, 502

    if not isinstance(reply, dict):
        logger.error(f"Firstock {endpoint}: unexpected reply of type {type(reply).__name__}")
        return None, unclear, 502

    if reply.get("status") == "success":
        data = reply.get("data")
        return (data if isinstance(data, dict) else {}), {}, 200

    error = reply.get("error")
    reason = error.get("message") if isinstance(error, dict) else error
    logger.error(f"Firstock {endpoint} refused: HTTP {response.status_code}, {reason!r}")
    if response.status_code >= 500:
        return None, unclear, 502
    message = f"Firstock refused the OCO order: {reason or 'no reason was given'}"
    return None, _error(message), response.status_code if response.status_code >= 400 else 400


def place_gtt_order(
    data: dict[str, Any], auth: str
) -> tuple[GttAnswer, dict[str, Any], str | None]:
    """Place an OCO order. Returns (response, reply, trigger_id)."""
    try:
        body = build_oco_order(data)
    except GttRefused as refusal:
        return GttAnswer(400), _error(str(refusal)), None

    accepted, failure, status = _send("/placeOcoOrder", body, auth, "placed")
    if accepted is None:
        return GttAnswer(status), failure, None

    trigger_id = str(accepted.get("OCOid") or "")
    if not trigger_id:
        logger.error("Firstock accepted an OCO order without returning its OCOid")
        return GttAnswer(502), _error(NO_ANSWER.format(done="placed")), None
    return GttAnswer(200), {"status": "success", "trigger_id": trigger_id}, trigger_id


def modify_gtt_order(data: dict[str, Any], auth: str) -> tuple[dict[str, Any], int]:
    """Replace both legs of an OCO order. Returns (reply, status code)."""
    trigger_id = str(data["trigger_id"])
    try:
        body = build_oco_order(data)
    except GttRefused as refusal:
        return _error(str(refusal)), 400

    accepted, failure, status = _send(
        "/modifyOcoOrder", {"OCOid": trigger_id, **body}, auth, "changed"
    )
    if accepted is None:
        return failure, status
    return {"status": "success", "trigger_id": str(accepted.get("OCOid") or trigger_id)}, 200


def cancel_gtt_order(trigger_id: str, auth: str) -> tuple[dict[str, Any], int]:
    """Cancel both legs of an OCO order. Returns (reply, status code).

    Firstock's field table also lists the exchange and symbol, but its curl
    sample and all three SDK samples send the OCOid alone.
    """
    accepted, failure, status = _send(
        "/cancelOcoOrder", {"OCOid": str(trigger_id)}, auth, "cancelled"
    )
    if accepted is None:
        return failure, status
    return {"status": "success", "trigger_id": str(accepted.get("OCOid") or trigger_id)}, 200


def get_gtt_book(auth: str, include_history: bool = False) -> tuple[dict[str, Any], int]:
    """Firstock has no OCO list to read, so this always says so."""
    return _error(NO_BOOK), 501
