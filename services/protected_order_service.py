"""Durable, caller-driven CoinDCX entry and protection reconciliation."""

import hashlib
import json
import time
from decimal import Decimal
from typing import Any, NamedTuple

from sqlalchemy import select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError

from broker.coindcx.api import protection as native
from broker.coindcx.mapping.transform_data import OrderRefused, resolve_instrument
from database.auth_db import CoinDCXProtection, engine, get_auth_token_broker, verify_api_key
from database.settings_db import get_analyze_mode
from events import OrderPlacedEvent
from services.order_router_service import refuse_unless_auto
from services.place_order_service import place_order_with_auth
from utils.event_bus import bus
from utils.logging import get_logger

logger = get_logger(__name__)
journal = CoinDCXProtection.__table__


def _digest(*values: Any) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _load(intent: str) -> RowMapping | None:
    with engine.connect() as db:
        return db.execute(select(journal).where(journal.c.intent == intent)).mappings().first()


def _advance(row: RowMapping, phase: str, *, expected: str | None = None, **values: Any) -> None:
    # Commit the claim BEFORE each creation. No lock or transaction spans network I/O.
    with engine.begin() as db:
        result = db.execute(
            update(journal)
            .where(journal.c.intent == row.intent, journal.c.phase == (expected or row.phase))
            .values(phase=phase, **values)
        )
        if result.rowcount != 1:
            raise native.UnsafePosition("Another worker advanced this request. Reconcile again.")


def _error(message: str, code: int = 409, **details: Any) -> tuple[dict, int]:
    return {"status": "error", "message": message, **details}, code


def _pending(state: str, **details: Any) -> tuple[dict, int]:
    return {"status": "pending", "state": state, **details}, 202


def _submit(
    intent: str, fingerprint: str, auth: str, info: Any, data: dict
) -> tuple[dict, int] | None:
    native.preflight(auth, info, data)
    try:
        with engine.begin() as db:
            db.execute(
                journal.insert().values(
                    intent=intent,
                    fingerprint=fingerprint,
                    active_slot=_digest(auth, info.brsymbol),
                    phase="submitting",
                )
            )
    except IntegrityError:
        return _error("A request already owns this signal or pair. Reconcile the original request.")
    row = _required(intent)
    order = {
        k: data[k]
        for k in ("strategy", "exchange", "symbol", "action", "quantity", "product", "pricetype")
    }
    # Preserve the normal event, transport and broker write path. Never force live.
    if get_analyze_mode() is not False:
        _advance(row, "refused", active_slot=None)
        return _error("Protected orders require live mode.", 403)
    ok, response, status = place_order_with_auth(order, auth, "coindcx", data, emit_event=False)
    if response.get("mode") == "analyze" or (not ok and status in (400, 403, 422, 429)):
        _advance(row, "refused", active_slot=None)
        return _error("Entry refused. Check the order book.", 409)
    if not ok or not response.get("orderid"):
        # A lost acknowledgement is not a rejection. Never guess by pair and size.
        return _error("Entry outcome unknown. Inspect CoinDCX before taking further action.", 502)
    _advance(row, "entered", entry_id=str(response["orderid"]))
    # Persist the receipt before any subscriber can run. Preserve fractional
    # quantity and keep the API key out of the event's request payload.
    try:
        bus.publish(
            OrderPlacedEvent(
                mode="live",
                api_type="placeorder",
                **order,
                orderid=str(response["orderid"]),
                request_data={k: v for k, v in data.items() if k != "apikey"},
                response_data=response,
                api_key=data["apikey"],
            )
        )
    except Exception:  # noqa: BLE001 - a subscriber must never prevent protection
        logger.exception("Could not publish the protected entry event")
    return None


class _Snapshot(NamedTuple):
    position: dict
    book: dict
    entry: dict


def _attach(
    row: RowMapping, auth: str, pair: str, data: dict, snapshot: _Snapshot, filled: Decimal
) -> None:
    position, book, entry = snapshot
    live_qty = native.number(position["active_pos"])
    expected = filled if data["action"] == "BUY" else -filled
    if live_qty != expected or not position.get("id"):
        raise native.UnsafePosition("Position does not match the fill. Protection unconfirmed.")
    if any(
        o["status"] in native.OPEN
        or (
            o["status"] in ("filled", "partially_cancelled")
            and native.number(o["updated_at"]) >= native.number(entry["created_at"])
        )
        for key, o in book.items()
        if key != row.entry_id
    ):
        raise native.UnsafePosition("Other orders on this pair. Refusing to replace protection.")
    if any(native.number(position[key + "_trigger"] or 0) for key in native.LEGS):
        raise native.UnsafePosition("Position already has triggers. Check CoinDCX.")
    native.check_prices(data, entry["avg_price"])
    if native.number(entry["avg_price"]) != native.number(position["avg_price"]):
        raise native.UnsafePosition("Average position price does not match the entry fill.")
    if get_analyze_mode() is not False:
        raise native.UnsafePosition("Live mode disabled. Inspect CoinDCX immediately.")
    position_id = str(position["id"])
    _advance(row, "attaching", position_id=position_id)
    try:
        _send_exits(row, auth, position_id, pair, data)
    finally:
        # Even a rejected or unanswered TP/SL request must not leave an
        # entry remainder working. Cancel only the original entry by ID.
        if entry["status"] in native.OPEN:
            current = _required(row.intent)
            if current.phase in ("tracking", "attaching", "recovered"):
                _cancel_once(current, auth, row.entry_id, "cancel_entry")


def _send_exits(row: RowMapping, auth: str, position_id: str, pair: str, data: dict) -> None:
    reply = native.attach(auth, position_id, data)
    ids = {}
    for key, leg in (("stop_id", "stop_loss"), ("target_id", "take_profit")):
        order = reply.get(leg)
        if order and native.matches(order, pair, leg, data):
            ids[key] = str(order["id"])
    _advance(row, "tracking", expected="attaching", **ids)
    if len(ids) != 2:
        raise native.UnsafePosition("One or both exits unconfirmed. Check CoinDCX immediately.")


def _cancel_once(row: RowMapping, auth: str, order_id: str, phase: str) -> None:
    if row.phase == phase:
        return
    if get_analyze_mode() is not False:
        raise native.UnsafePosition("Live mode disabled. Inspect CoinDCX immediately.")
    _advance(row, phase)
    _, code = native.orders.cancel_order(order_id, auth)
    if code != 200:
        raise native.UnsafePosition("Cancellation unconfirmed. Check CoinDCX immediately.")


def _resolve_legs(
    row: RowMapping, pair: str, data: dict, snapshot: _Snapshot, qty: Decimal
) -> dict:
    position, book, _ = snapshot
    # A response may have been lost after the exchange accepted the pair.
    # Recover only unique native legs matching the position's current triggers.
    legs: dict = {}
    for leg, order_id in (("stop_loss", row.stop_id), ("take_profit", row.target_id)):
        if order_id:
            order = book.get(order_id)
            if not native.matches(order, pair, leg, data):
                raise native.UnsafePosition("Missing or inconsistent exit order.")
            legs[leg] = order
        elif qty and native.number(position[leg + "_trigger"] or 0) == native.number(data[leg]):
            candidates = [
                o
                for o in book.values()
                if o["status"] == "untriggered" and native.matches(o, pair, leg, data)
            ]
            if len(candidates) == 1:
                legs[leg] = candidates[0]
    return legs


def _track(
    row: RowMapping, auth: str, pair: str, data: dict, snapshot: _Snapshot, details: dict
) -> tuple[dict, int]:
    position, book, entry = snapshot
    if str(position.get("id")) != row.position_id:
        return _error("Position ID changed. Inspect CoinDCX.", **details)
    qty = native.number(position["active_pos"])
    if qty and (
        (qty > 0) != (data["action"] == "BUY")
        or abs(qty) > native.number(details["filled_quantity"])
    ):
        return _error("Position reversed or increased externally.", **details)

    legs = _resolve_legs(row, pair, data, snapshot, qty)
    if len(legs) == 2 and not (row.stop_id and row.target_id):
        _advance(
            row,
            "recovered",
            stop_id=str(legs["stop_loss"]["id"]),
            target_id=str(legs["take_profit"]["id"]),
        )
        return _pending("verify_recovered_exits", **details)
    details["exits"] = {k: str(v["id"]) for k, v in legs.items()}
    if entry["status"] in native.OPEN:
        # An outstanding entry could reopen exposure after a protective exit.
        _cancel_once(row, auth, row.entry_id, "cancel_entry")
        return _pending("confirm_entry_cancel", **details)
    if not qty:
        if row.phase == "attaching":
            return _error("No confirmed protection response. Inspect CoinDCX.", **details)
        # Never cancel the remaining protection while there is still exposure.
        executed = any(o["status"] == "filled" for o in legs.values())
        for order in legs.values():
            if order["status"] == "untriggered" and executed:
                _cancel_once(row, auth, order["id"], "cancel_exit")
                return _pending("confirm_exit_cancel", **details)
        if any(o["status"] in native.OPEN for o in book.values()) or any(
            native.number(position[k + "_trigger"] or 0) for k in native.LEGS
        ):
            return _pending("confirm_flat", **details)
        _advance(row, "flat", active_slot=None)
        return {"status": "success", "state": "flat", **details}, 200
    if any(
        key != row.entry_id
        and key not in details["exits"].values()
        and order["status"] in native.OPEN
        for key, order in book.items()
    ):
        return _error("Unexpected open order. Check CoinDCX.", **details)
    if len(legs) != 2 or any(
        order["status"] != "untriggered"
        or native.number(position[key + "_trigger"] or 0) != native.number(data[key])
        for key, order in legs.items()
    ):
        return _error("Position is not confirmed protected. Check CoinDCX immediately.", **details)
    return {"status": "success", "state": "protected", **details}, 200


def _reconcile(row: RowMapping, auth: str, pair: str, data: dict) -> tuple[dict, int]:
    if row.phase == "flat":
        return {"status": "success", "state": "flat", "orderid": row.entry_id}, 200
    if row.phase == "unfilled":
        return _error("Entry ended without a fill.", orderid=row.entry_id)
    if not row.entry_id:
        return _error("Entry refused or unconfirmed. Check CoinDCX. Do not resubmit.")
    details: dict = {"orderid": row.entry_id}
    position, book = native.snapshot(auth, pair)
    entry = book.get(row.entry_id)
    if not entry:
        return _pending("await_entry", **details)
    filled = native.entry_fill(entry, data)
    if not filled:
        if entry["status"] in native.TERMINAL and row.phase == "entered":
            _advance(row, "unfilled", active_slot=None)
            return _error("Entry ended without a fill.", **details)
        return _pending("await_fill", **details)
    if native.number(entry["avg_price"]) <= 0:
        return _pending("await_fill_price", **details)
    details.update(
        filled_quantity=str(filled), average_price=str(native.number(entry["avg_price"]))
    )
    if not position:
        return _pending("await_position", **details)
    if row.phase == "entered":
        if not native.number(position["active_pos"]):
            return _pending("await_position", **details)
        _attach(row, auth, pair, data, _Snapshot(position, book, entry), filled)
        return _pending("verify_exits", **details)
    return _track(row, auth, pair, data, _Snapshot(position, book, entry), details)


def protected_order(data: dict) -> tuple[dict, int]:
    key = data["apikey"]
    refusal = refuse_unless_auto(
        key,
        "protectedorder",
        "Protected orders require Auto mode.",
        lambda _: logger.warning("Protected order refused by order mode"),
    )
    if refusal:
        return refusal[1:]
    owner = verify_api_key(key)
    auth, broker = get_auth_token_broker(key)
    if not owner or not auth or broker != "coindcx" or get_analyze_mode() is not False:
        return _error("A live CoinDCX account in Auto mode is required.", 403)
    try:
        info = resolve_instrument(data["symbol"], data["exchange"])
        if info.instrumenttype != "PERPFUT":
            return _error("CoinDCX perpetual futures only.", 400)
        intent = _digest(owner, data["request_id"])
        fingerprint = _digest(
            auth, info.brsymbol, {k: v for k, v in data.items() if k not in ("apikey", "operation")}
        )
        row = _load(intent)
        if row is None:
            if data["operation"] != "submit":
                return _error("Unknown request_id. Reconciliation cannot submit an entry.", 404)
            error = _submit(intent, fingerprint, auth, info, data)
            if error:
                return error
        elif row.fingerprint != fingerprint:
            return _error("Request or broker changed for this request_id.")
        return _poll(intent, auth, info.brsymbol, data)
    except (native.UnsafePosition, OrderRefused) as exc:
        return _error(str(exc))


def _poll(intent: str, auth: str, pair: str, data: dict) -> tuple[dict, int]:
    for attempt in range(3):
        if attempt:
            time.sleep(0.25)
        row = _required(intent)
        if get_analyze_mode() is not False:
            return _error("Live mode disabled. Inspect the position directly.", 403)
        result, code = _reconcile(row, auth, pair, data)
        if code != 202:
            return result, code
    return result, code


def _required(intent: str) -> RowMapping:
    row = _load(intent)
    if row is None:
        raise native.UnsafePosition("Missing request journal. Check CoinDCX.")
    return row
