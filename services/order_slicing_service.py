"""Universal freeze-quantity order slicing at the live and Sandbox leaf seams.

Derivative orders above an instrument's exchange freeze quantity are split into
whole-lot slices capped at ``floor(freeze / lot) * lot`` (or
``UNKNOWN_LIMIT_LOTS`` lots when no freeze entry is configured). Placing the
seam at two leaf points keeps every order surface consistent without modifying
individual broker plugins:

* Live: ``import_broker_module`` wraps ``module.place_order_api`` once, so
  direct orders, smart orders, basket legs, split children, options orders,
  scalping entries/exits, and plugin ``close_all_positions`` calls are all
  sliced automatically.
* Sandbox: ``OrderManager.place_order`` is decorated with ``sandbox_sliced``
  under its position lock so analyze mode behaves identically to live mode.
"""

from __future__ import annotations

import copy
import functools
import importlib
import math
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from utils.broker_backpressure import BrokerBusyError
from utils.httpx_client import UNANSWERED_ORDER_MESSAGE, watch_for_unanswered_writes
from utils.logging import get_logger

logger = get_logger(__name__)

#: Derivative exchanges that enforce single-order freeze quantities.
#: Cash equities, indices, and crypto orders are never sliced.
DERIVATIVE_EXCHANGES = frozenset({"NFO", "BFO", "MCX", "CDS", "BCD", "NCO"})

#: Fallback slice cap (in lots) when no freeze limit is configured in qty_freeze.
UNKNOWN_LIMIT_LOTS = 20

#: Hard upper bound on slices per order; refused before sending anything.
MAX_SLICES = 100

FREEZE_ADMIN_PAGE = "Admin > Freeze Qty"

#: Upstream broker plugins whose ``close_all_positions`` either invokes a native
#: exit-all endpoint or passes a broker-native payload without standard
#: ``symbol``/``exchange``/``quantity`` keys. ``close_position_service`` closes
#: open positions for these brokers one by one through standard payloads so the
#: leaf seam slices every exit.
FACADE_CLOSE_BROKERS = frozenset(
    {
        "coindcx",
        "compositedge",
        "fivepaisaxts",
        "fyers",
        "ibulls",
        "iifl",
        "iiflcapital",
        "jainamxts",
        "paytm",
        "rmoney",
        "wisdom",
    }
)

SLICING_REPLY_KEYS = (
    "orderids",
    "sliced",
    "total_quantity",
    "split_size",
    "freeze_qty",
    "freeze_source",
    "results",
)

UNSUPPORTED_QUANTITY_TYPE = (
    "The order quantity must be a finite number or numeric string. Nothing was sent."
)
LIMITS_UNREADABLE_HOLD = (
    "Order not sent: the exchange limits for this instrument could not be read. "
    "Please try again in a moment."
)
NON_WHOLE_QUANTITY_ABOVE_CAP = (
    "A non-whole quantity above the freeze limit cannot be sliced. Nothing was sent."
)

# Per-greenlet under eventlet and per-thread under gthread/dev server.
_state = threading.local()
_warned: set[str] = set()
_warned_lock = threading.Lock()
_unreadable_logged: set[str] = set()
_loader_lock = threading.Lock()

_LIMIT_READ_ERRORS = (SQLAlchemyError, OSError, RuntimeError, TypeError, ValueError)
sleep: Callable[[float], None] = time.sleep


def _canonical_exchange(exchange: Any) -> str:
    """Normalize an exchange label to uppercase text."""
    return exchange.strip().upper() if isinstance(exchange, str) else ""


def get_order_rate_limit() -> float:
    """Seconds between slices of one request, parsed from ORDER_RATE_LIMIT."""
    rate_limit_str = os.getenv("ORDER_RATE_LIMIT", "10 per second")
    try:
        rate = int(rate_limit_str.split()[0])
        return 1.0 / rate if rate > 0 else 0.1
    except (ValueError, IndexError):
        return 0.1


# --- Planner ----------------------------------------------------------------


@dataclass(frozen=True)
class SlicePlan:
    """Planned slices for one order: untouched, sliced, or refused before send."""

    quantity: int
    slices: tuple[int, ...]
    sliced: bool = False
    cap: int = 0
    freeze_qty: int = 0
    freeze_source: str | None = None
    refusal: str | None = None


def _underlying(symbol: str) -> str:
    match = re.match(r"^([A-Z&-]+)", (symbol or "").upper())
    return match.group(1) if match else (symbol or "").upper()


def _warn_unknown_limit_once(symbol: str, exchange: str, cap: int) -> None:
    key = f"{exchange}:{_underlying(symbol)}"
    with _warned_lock:
        if key in _warned:
            return
        _warned.add(key)
    logger.warning(
        f"No freeze quantity known for {key}: slicing at {UNKNOWN_LIMIT_LOTS} lots ({cap}). "
        f"Add the instrument in {FREEZE_ADMIN_PAGE}."
    )


def plan_slices(
    symbol: str,
    exchange: str,
    quantity: int,
    lotsize: int | None,
    freeze: int | None,
) -> SlicePlan:
    """Plan whole-lot slices capped at ``floor(freeze / lot) * lot``."""
    untouched = SlicePlan(quantity=quantity, slices=(quantity,))
    if exchange not in DERIVATIVE_EXCHANGES:
        return untouched
    lot = int(lotsize or 0)
    freeze_val = int(freeze or 0)
    source = "table" if freeze_val > 0 else "fallback"

    if lot <= 0:
        if freeze_val > 0 and quantity > freeze_val:
            return SlicePlan(
                quantity=quantity,
                slices=(),
                refusal=(
                    f"Quantity {quantity} is above the freeze limit {freeze_val} for {symbol} and "
                    "its lot size is unknown, so it cannot be sliced; nothing sent"
                ),
            )
        return untouched

    cap = (freeze_val // lot) * lot if freeze_val > 0 else UNKNOWN_LIMIT_LOTS * lot
    if cap <= 0:
        return SlicePlan(
            quantity=quantity,
            slices=(),
            refusal=(
                f"Freeze limit for {symbol} is {freeze_val}, below one lot ({lot}); "
                f"correct it in {FREEZE_ADMIN_PAGE}; nothing sent"
            ),
        )
    if freeze_val <= 0:
        _warn_unknown_limit_once(symbol, exchange, cap)
    if quantity <= cap:
        return untouched

    if quantity % lot != 0:
        return SlicePlan(
            quantity=quantity,
            slices=(),
            refusal=(
                f"Quantity {quantity} is above the freeze limit of {cap} for {symbol} and is not "
                f"a whole number of lots (lot size {lot}); nothing sent"
            ),
        )
    full, rest = divmod(quantity, cap)
    count = full + (1 if rest else 0)
    if count > MAX_SLICES:
        return SlicePlan(
            quantity=quantity,
            slices=(),
            refusal=(
                f"{quantity} would need {count} orders at the limit of {cap}; "
                f"more than {MAX_SLICES} is refused; nothing sent"
            ),
        )
    slices = (cap,) * full + ((rest,) if rest else ())
    return SlicePlan(
        quantity=quantity,
        slices=slices,
        sliced=True,
        cap=cap,
        freeze_qty=freeze_val if freeze_val > 0 else cap,
        freeze_source=source,
    )


def _cap_from(lot: int, freeze: int) -> int:
    if lot <= 0:
        return freeze if freeze > 0 else 0
    return (freeze // lot) * lot if freeze > 0 else UNKNOWN_LIMIT_LOTS * lot


def _parse_quantity(raw: Any) -> tuple[int | Decimal | None, str | None]:
    """Parse a positive exact quantity without coercing booleans or non-finite values.

    Returns ``(value, refusal)``. ``(None, None)`` means non-positive or blank
    text that should pass through untouched to the caller's own validation.
    """
    kind = type(raw)
    if raw is None or (kind is str and not raw.strip()):
        return None, None
    if kind is bool or kind not in (int, str, float, Decimal):
        return None, UNSUPPORTED_QUANTITY_TYPE
    if kind is int:
        return (raw, None) if raw > 0 else (None, None)
    if kind is float:
        if not math.isfinite(raw):
            return None, UNSUPPORTED_QUANTITY_TYPE
        value = Decimal.from_float(raw)
    elif kind is Decimal:
        if not raw.is_finite():
            return None, UNSUPPORTED_QUANTITY_TYPE
        value = raw
    else:
        try:
            value = Decimal(raw.strip())
        except InvalidOperation:
            return None, None
        if not value.is_finite():
            return None, UNSUPPORTED_QUANTITY_TYPE
    if value <= 0:
        return None, None
    return (int(value), None) if value == value.to_integral_value() else (value, None)


def lookup_lot_and_freeze(symbol: str, exchange: str) -> tuple[int, int]:
    """Read lot size from the symbol master and freeze limit from qty_freeze."""
    import database.token_db as token_db
    from database.qty_freeze_db import get_freeze_qty_for_option

    info = token_db.get_symbol_info(symbol, exchange)
    lot = int(getattr(info, "lotsize", 0) or 0)
    freeze = int(get_freeze_qty_for_option(symbol, exchange) or 0)
    return lot, freeze


def split_limits(
    symbol: str, exchange: str, total: int, size: int
) -> tuple[int, int | None, str | None]:
    """Cap a splitorder's chunk size to the whole-lot freeze limit.

    Returns ``(effective_size, requested_size_if_lowered, refusal)``.
    """
    venue = _canonical_exchange(exchange)
    if venue not in DERIVATIVE_EXCHANGES:
        return size, None, None
    try:
        lot, freeze = lookup_lot_and_freeze(symbol, venue)
    except _LIMIT_READ_ERRORS as exc:
        logger.warning(
            f"Limits lookup failed for {symbol} on {venue} ({type(exc).__name__}); holding order"
        )
        return size, None, LIMITS_UNREADABLE_HOLD
    cap = _cap_from(lot, freeze)
    if cap <= 0:
        return size, None, None
    requested = size if size > cap else None
    size = min(size, cap)
    if total > size and lot > 0 and (total % lot or size % lot):
        return (
            size,
            requested,
            f"Quantity and split size must be whole numbers of lots (lot size {lot}) for "
            f"{symbol}; nothing sent",
        )
    return size, requested, None


# --- Executor ---------------------------------------------------------------


@dataclass
class SliceSend:
    """Outcome of sending a single slice."""

    placed: bool
    orderid: Any = None
    message: str = ""
    code: int | None = None
    raw: Any = None
    uncertain: bool = False


@dataclass
class SliceRow:
    """Recorded status of one slice inside a sliced run."""

    order_num: int
    quantity: int
    state: str
    orderid: Any = None
    message: str = ""
    code: int | None = None
    raw: Any = None
    exc: BaseException | None = None

    def result(self) -> dict[str, Any]:
        """Public per-slice entry returned inside ``results``."""
        if self.state == "placed":
            return {
                "order_num": self.order_num,
                "quantity": self.quantity,
                "status": "success",
                "orderid": self.orderid,
            }
        row: dict[str, Any] = {
            "order_num": self.order_num,
            "quantity": self.quantity,
            "status": "error",
            "message": self.message,
        }
        if self.state == "uncertain":
            row["uncertain"] = True
        return row

    def refused(self) -> dict[str, Any]:
        """Per-slice summary returned inside ``refused``."""
        uncertain = self.state == "uncertain"
        return {
            "order_num": self.order_num,
            "quantity": self.quantity,
            "message": self.message,
            "unsent_quantity": 0 if uncertain else self.quantity,
            "uncertain_quantity": self.quantity if uncertain else 0,
        }


@dataclass
class SlicedRun:
    """Outcome of one order placed through the slicing seam."""

    symbol: str
    quantity: int | Decimal
    plan: SlicePlan | None = None
    rows: list[SliceRow] = field(default_factory=list)
    sliced: bool = True
    refusal: str | None = None

    @property
    def placed(self) -> list[SliceRow]:
        return [r for r in self.rows if r.state == "placed"]

    @property
    def orderids(self) -> list[Any]:
        return [r.orderid for r in self.placed]

    @property
    def unsent_quantity(self) -> int:
        return sum(r.quantity for r in self.rows if r.state in ("refused", "held"))

    @property
    def uncertain_quantity(self) -> int:
        return sum(r.quantity for r in self.rows if r.state == "uncertain")

    @property
    def has_uncertain(self) -> bool:
        return any(r.state == "uncertain" for r in self.rows)

    @property
    def status(self) -> str:
        if self.refusal or not self.placed:
            return "error"
        return "success" if len(self.placed) == len(self.rows) else "partial"

    def first_raw(self) -> Any:
        """Broker tuple for the first placed slice, or the first failure otherwise."""
        for row in self.placed + self.rows:
            if row.raw is not None:
                return row.raw
        return None

    def first_exception(self) -> BaseException | None:
        """First exception captured across the slices, if any."""
        return next((r.exc for r in self.rows if r.exc is not None), None)

    def trader_message(self) -> str:
        """Plain-English summary naming the cause and next action."""
        bad = next((r for r in self.rows if r.state in ("refused", "uncertain")), None)
        if bad is None:
            return ""
        unsent = self.unsent_quantity
        if bad.state == "uncertain":
            return (
                f"Slice {bad.order_num} has no definite answer from the broker ({bad.quantity} "
                "may have been placed): check the order book before sending again; "
                f"{unsent} not sent"
            )
        if not self.placed:
            return bad.message
        return (
            f"{len(self.placed)} of {len(self.rows)} slices placed; slice {bad.order_num} "
            f"refused: {bad.message}; {unsent} not sent"
        )

    def row_keys(self) -> dict[str, Any]:
        """Additive keys a basket or multi-leg row copies from this sliced run."""
        ok, body, _ = self.reply()
        return slicing_row_keys(body, ok)

    def reply(self, extra: dict[str, Any] | None = None) -> tuple[bool, dict[str, Any], int]:
        """Build ``(ok, response_body, status_code)`` with additive slicing keys."""
        extras = extra or {}
        if self.refusal:
            return False, {"status": "error", "message": self.refusal, **extras}, 400
        assert self.plan is not None
        status = self.status
        body: dict[str, Any] = {"status": status}
        if status != "error":
            body["orderid"] = self.orderids[0]
            body["orderids"] = self.orderids
        body.update(
            sliced=True,
            total_quantity=self.quantity,
            split_size=self.plan.cap,
            freeze_qty=self.plan.freeze_qty,
            freeze_source=self.plan.freeze_source,
            results=[r.result() for r in self.rows],
        )
        if status == "success":
            body.update(extras)
            return True, body, 200
        body.update(
            refused=[r.refused() for r in self.rows if r.state != "placed"],
            unsent_quantity=self.unsent_quantity,
        )
        if self.uncertain_quantity:
            body["uncertain_quantity"] = self.uncertain_quantity
        body["message"] = self.trader_message()
        body.update(extras)
        if status == "partial":
            return False, body, 207
        uncertain = self.uncertain_quantity > 0
        code = next((r.code for r in self.rows if r.code and r.state == "refused"), None)
        return False, body, (502 if uncertain else code or 400)


def _send_slice(
    num: int,
    total: int,
    qty: int,
    send_one: Callable[[int], SliceSend],
) -> tuple[SliceRow, str | None]:
    """Dispatch one slice under the unanswered-write watch and classify its outcome."""
    exc: BaseException | None = None
    with watch_for_unanswered_writes() as lost:
        try:
            sent = send_one(qty)
        except BrokerBusyError as err:
            sent = SliceSend(False, message=str(err))
            exc = err
        except Exception as err:  # noqa: BLE001 - broker plugin raised after send; halt safely
            logger.exception(f"Slice {num} of {total} raised after sending: {err}")
            sent = SliceSend(False, message=UNANSWERED_ORDER_MESSAGE)
            exc = err
            lost.append("exception after send")
    if sent.placed:
        return SliceRow(num, qty, "placed", sent.orderid, raw=sent.raw), None
    if lost or sent.uncertain:
        row = SliceRow(
            num, qty, "uncertain", None, UNANSWERED_ORDER_MESSAGE, sent.code, sent.raw, exc
        )
        return row, f"Not sent: slice {num} has no definite answer from the broker"
    row = SliceRow(num, qty, "refused", None, sent.message, sent.code, sent.raw, exc)
    return row, f"Not sent: slice {num} was refused"


def place_sliced(
    plan: SlicePlan,
    send_one: Callable[[int], SliceSend],
    *,
    sleep_fn: Callable[[float], None] | None = None,
    pause: float | None = None,
    symbol: str = "",
) -> SlicedRun:
    """Send planned slices in order, stopping on the first refused or uncertain slice."""
    delay = get_order_rate_limit() if pause is None else pause
    wait = sleep if sleep_fn is None else sleep_fn
    run = SlicedRun(symbol=symbol, quantity=plan.quantity, plan=plan)
    stop: str | None = None
    total = len(plan.slices)
    for num, qty in enumerate(plan.slices, 1):
        if stop:
            run.rows.append(SliceRow(num, qty, "held", message=stop))
            continue
        if num > 1 and delay:
            wait(delay)
        row, stop = _send_slice(num, total, qty, send_one)
        run.rows.append(row)
    return run


def slice_order(
    order_data: dict[str, Any],
    send_one: Callable[[int], SliceSend],
    *,
    sleep_fn: Callable[[float], None] | None = None,
    pause: float | None = None,
) -> SlicedRun | None:
    """Plan and execute one order; return ``None`` when the order stays whole."""
    symbol = str(order_data.get("symbol") or "")
    exchange = _canonical_exchange(order_data.get("exchange"))
    if exchange not in DERIVATIVE_EXCHANGES:
        return None
    parsed, qty_refusal = _parse_quantity(order_data.get("quantity"))
    if qty_refusal:
        return SlicedRun(symbol, 0, refusal=qty_refusal)
    if parsed is None:
        return None
    try:
        lot, freeze = lookup_lot_and_freeze(symbol, exchange)
    except _LIMIT_READ_ERRORS as exc:
        logger.warning(
            f"Limits lookup failed for {symbol} on {exchange} ({type(exc).__name__}); holding order"
        )
        return SlicedRun(symbol, parsed, refusal=LIMITS_UNREADABLE_HOLD)
    if isinstance(parsed, Decimal):
        cap = _cap_from(lot, freeze)
        if cap > 0 and parsed > cap:
            return SlicedRun(symbol, parsed, refusal=NON_WHOLE_QUANTITY_ABOVE_CAP)
        return None
    plan = plan_slices(symbol, exchange, parsed, lot, freeze)
    if plan.refusal:
        return SlicedRun(symbol, parsed, plan, refusal=plan.refusal)
    if not plan.sliced:
        return None
    return place_sliced(plan, send_one, sleep_fn=sleep_fn, pause=pause, symbol=symbol)


def slice_data(order_data: dict[str, Any], quantity: int) -> dict[str, Any]:
    """Copy an order payload for one slice and clamp ``disclosed_quantity``."""
    child = copy.deepcopy(order_data)
    child["quantity"] = str(quantity)
    disclosed = child.get("disclosed_quantity")
    try:
        if disclosed not in (None, "") and int(float(disclosed)) > quantity:
            child["disclosed_quantity"] = str(quantity) if isinstance(disclosed, str) else quantity
    except (TypeError, ValueError):
        pass
    return child


# --- Thread-local run ledger ------------------------------------------------


@contextmanager
def capture_runs() -> Iterator[list[SlicedRun]]:
    """Capture every order placed through a sliced ``place_order_api`` in this thread."""
    previous = getattr(_state, "runs", None)
    runs: list[SlicedRun] = []
    _state.runs = runs
    try:
        yield runs
    finally:
        _state.runs = previous


def _record(run: SlicedRun) -> None:
    runs = getattr(_state, "runs", None)
    if runs is not None:
        runs.append(run)


def record_unclosed(symbol: str, quantity: int, message: str) -> None:
    """Record a position that could not be closed so close-all never claims success."""
    _record(SlicedRun(symbol or "?", quantity, sliced=False, refusal=message))


def sliced_run(runs: list[SlicedRun]) -> SlicedRun | None:
    """Return the first sliced run captured in ``runs``, or ``None``."""
    return next((r for r in runs if r.sliced), None)


def _sum_qty(values: list[int | str]) -> int | str:
    total = sum((Decimal(str(v)) for v in values), Decimal(0))
    return int(total) if total == total.to_integral_value() else str(total)


def combined_close_reply(
    runs: list[SlicedRun], *, sliced_only: bool = False
) -> tuple[bool, dict[str, Any], int] | None:
    """Build a partial/error reply when a close did not place every exit in full."""
    judged = [r for r in runs if r.sliced] if sliced_only else runs
    if not any(r.status != "success" for r in judged):
        return None
    placed_ids = [oid for r in runs for oid in r.orderids]
    refused: list[dict[str, Any]] = []
    for run in runs:
        for row in run.rows:
            if row.state != "placed":
                refused.append({"symbol": run.symbol, **row.refused()})
        if run.refusal:
            qty: int | str = (
                int(run.quantity) if isinstance(run.quantity, int) else str(run.quantity)
            )
            refused.append(
                {
                    "symbol": run.symbol,
                    "quantity": qty,
                    "message": run.refusal,
                    "unsent_quantity": qty,
                    "uncertain_quantity": 0,
                }
            )
    unsent = _sum_qty([x["unsent_quantity"] for x in refused])
    uncertain = _sum_qty([x["uncertain_quantity"] for x in refused])
    has_uncertain = Decimal(str(uncertain)) > 0
    status = "partial" if placed_ids else "error"
    message = (
        f"{len(refused)} exit order(s) were not placed in full; {unsent} not sent"
        + (
            f"; {uncertain} has no definite answer from the broker: check the order book"
            if has_uncertain
            else ""
        )
        + ". Check the order book and your positions."
    )
    if not placed_ids and not has_uncertain and len(refused) == 1:
        message = str(refused[0]["message"])
    body: dict[str, Any] = {
        "status": status,
        "message": message,
        "orderids": placed_ids,
        "refused": refused,
        "unsent_quantity": unsent,
    }
    if placed_ids:
        body["orderid"] = placed_ids[0]
    if has_uncertain:
        body["uncertain_quantity"] = uncertain
    return False, body, 207 if placed_ids else (500 if has_uncertain else 400)


def interrupted_close_reply(runs: list[SlicedRun]) -> tuple[bool, dict[str, Any], int] | None:
    """Build a partial/error reply when a close raised after accepting an exit."""
    placed_ids = [oid for r in runs for oid in r.orderids]
    if not placed_ids and not any(r.uncertain_quantity for r in runs):
        return None
    reply = combined_close_reply(runs)
    if reply is not None:
        return reply
    body: dict[str, Any] = {
        "status": "partial",
        "message": (
            f"{len(placed_ids)} exit order(s) were placed and then the close stopped; the rest "
            "were not sent. Check the order book and your positions."
        ),
        "orderid": placed_ids[0],
        "orderids": placed_ids,
        "refused": [],
        "unsent_quantity": 0,
    }
    return False, body, 207


# --- Live seam --------------------------------------------------------------


class RefusedResponse:
    """Response stand-in returned in a plugin tuple when nothing was sent."""

    def __init__(self, status: int = 400) -> None:
        self.status = status
        self.status_code = status


def _says_error(response: Any) -> bool:
    return isinstance(response, dict) and "error" in (response.get("status"), response.get("s"))


def is_uncertain_code(code: Any) -> bool:
    """Return True for any 5xx status code (no definite answer from broker)."""
    return isinstance(code, int) and not isinstance(code, bool) and code >= 500


def _observe_reply(res: Any, response: Any, orderid: Any, lost: Any = ()) -> tuple[str, int | None]:
    status = getattr(res, "status", None)
    code = status if isinstance(status, int) else None
    if status == 200 and orderid not in (None, "") and not _says_error(response):
        return "placed", code
    if (
        lost
        or code is None
        or is_uncertain_code(status)
        or status == 200
        or not isinstance(response, dict)
    ):
        return "uncertain", code
    return "refused", code


def classify_reply(res: Any, response: Any, orderid: Any, lost: Any = ()) -> str:
    """Classify a broker ``(res, response, orderid)`` tuple as placed, refused, or uncertain."""
    return _observe_reply(res, response, orderid, lost)[0]


def placed_quantity(response: Any, requested: int) -> int:
    """Return the placed quantity from a sliced reply, or ``requested`` when unsliced."""
    if (
        isinstance(response, dict)
        and response.get("sliced")
        and isinstance(response.get("results"), list)
    ):
        return sum(
            int(r.get("quantity") or 0) for r in response["results"] if r.get("status") == "success"
        )
    return requested


def _reply_message(response: Any) -> str:
    return (
        str(response.get("message", "Failed to place order"))
        if isinstance(response, dict)
        else "Failed to place order"
    )


def _whole_quantity(data: Any) -> int:
    if not isinstance(data, dict):
        return 0
    raw = data.get("quantity", data.get("orderQuantity"))
    try:
        return int(float(raw)) if raw is not None else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def _classify_whole_order(out: Any, lost: list[str], quantity: int) -> SliceRow:
    try:
        res, data, orderid = out
    except (TypeError, ValueError):
        return SliceRow(1, quantity, "uncertain", None, UNANSWERED_ORDER_MESSAGE)
    kind, code = _observe_reply(res, data, orderid, lost)
    if kind == "placed":
        return SliceRow(1, quantity, "placed", orderid)
    if kind == "uncertain":
        return SliceRow(1, quantity, "uncertain", None, UNANSWERED_ORDER_MESSAGE, code)
    return SliceRow(1, quantity, "refused", None, _reply_message(data), code)


def _warn_unreadable_once(broker: str, data: Any) -> None:
    if not isinstance(data, dict):
        return
    if data.get("exchange"):
        quantity = data.get("quantity")
        if not (quantity is None or (type(quantity) is str and quantity == "")):
            return
    with _warned_lock:
        if broker in _unreadable_logged:
            return
        _unreadable_logged.add(broker)
    logger.warning(
        f"place_order_api of {broker} received a payload without exchange or quantity "
        f"(keys: {sorted(data)}): it cannot be sliced at the freeze limit."
    )


def _finish_sliced_live(run: SlicedRun) -> Any:
    """Convert a completed ``SlicedRun`` back to the broker's ``(res, data, id)`` tuple."""
    _record(run)
    if run.refusal:
        return RefusedResponse(400), {"status": "error", "message": run.refusal}, None
    raw = run.first_raw()
    if raw is None or (not run.placed and run.uncertain_quantity):
        exc = run.first_exception()
        if exc is not None:
            raise exc
        code = 502 if run.uncertain_quantity else 500
        return RefusedResponse(code), {"status": "error", "message": run.trader_message()}, None
    return raw


def _call_captured_whole(
    original: Callable[..., Any],
    data: dict[str, Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> Any:
    """Execute a non-sliced order while recording its outcome in the thread ledger."""
    symbol = str(data.get("symbol", ""))
    quantity = _whole_quantity(data)
    with watch_for_unanswered_writes() as lost:
        try:
            out = original(data, *args, **kwargs)
        except BrokerBusyError as err:
            _record(
                SlicedRun(
                    symbol,
                    quantity,
                    rows=[SliceRow(1, quantity, "refused", None, str(err))],
                    sliced=False,
                )
            )
            raise
        except Exception:  # noqa: BLE001 - record uncertain outcome before re-raising broker error
            _record(
                SlicedRun(
                    symbol,
                    quantity,
                    rows=[SliceRow(1, quantity, "uncertain", None, UNANSWERED_ORDER_MESSAGE)],
                    sliced=False,
                )
            )
            raise
    row = _classify_whole_order(out, lost, quantity)
    _record(SlicedRun(symbol, quantity, rows=[row], sliced=False))
    return out


def wrap_place_order_api(original: Callable[..., Any], broker: str = "") -> Callable[..., Any]:
    """Wrap a broker's ``place_order_api`` with automatic freeze-qty slicing."""

    @functools.wraps(original)
    def place_order_api(data: Any, *args: Any, **kwargs: Any) -> Any:
        payload = copy.deepcopy(data) if isinstance(data, dict) else {}
        _warn_unreadable_once(broker, payload)

        def send(quantity: int) -> SliceSend:
            res, response, orderid = original(slice_data(payload, quantity), *args, **kwargs)
            raw = (res, response, orderid)
            kind, code = _observe_reply(res, response, orderid)
            if kind == "placed":
                return SliceSend(True, orderid, raw=raw)
            return SliceSend(
                False,
                message=_reply_message(response),
                code=code,
                raw=raw,
                uncertain=kind == "uncertain",
            )

        run = slice_order(payload, send)
        if run is not None:
            return _finish_sliced_live(run)
        if getattr(_state, "runs", None) is None:
            return original(payload if isinstance(data, dict) else data, *args, **kwargs)
        return _call_captured_whole(original, payload, args, kwargs)

    place_order_api._openalgo_sliced = True  # type: ignore[attr-defined]
    place_order_api._openalgo_original = original  # type: ignore[attr-defined]
    return place_order_api


def _defining_module(broker_module: Any, current: Callable[..., Any]) -> Any:
    """Return the module whose globals ``current`` runs in (handles re-export modules)."""
    owner = sys.modules.get(getattr(current, "__module__", None) or "")
    placer = getattr(owner, "place_order_api", None)
    if placer is current or getattr(placer, "_openalgo_original", None) is current:
        return owner
    return broker_module


def import_broker_module(broker_name: str) -> Any | None:
    """Import ``broker.<broker_name>.api.order_api`` and wrap ``place_order_api`` once."""
    module_path = f"broker.{broker_name}.api.order_api"
    try:
        broker_module: Any = importlib.import_module(module_path)
    except ImportError as error:
        logger.exception(f"Error importing broker module '{module_path}': {error}")
        return None
    current = getattr(broker_module, "place_order_api", None)
    if current is not None:
        owner = _defining_module(broker_module, current)
        with _loader_lock:
            if not getattr(owner.place_order_api, "_openalgo_sliced", False):
                owner.place_order_api = wrap_place_order_api(owner.place_order_api, broker_name)
            if owner is not broker_module:
                broker_module.place_order_api = owner.place_order_api
    return broker_module


# --- Sandbox seam -----------------------------------------------------------


def sandbox_place(
    order_data: dict[str, Any],
    place_one: Callable[[dict[str, Any]], tuple[bool, dict[str, Any], int]],
) -> tuple[bool, dict[str, Any], int]:
    """Slice a Sandbox order before invoking ``place_one`` for each slice."""
    snapshot = copy.deepcopy(order_data) if isinstance(order_data, dict) else {}
    normalized = dict(snapshot)
    normalized["exchange"] = _canonical_exchange(snapshot.get("exchange"))
    first = [True]

    def send(quantity: int) -> SliceSend:
        child = slice_data(snapshot, quantity)
        if not first[0]:
            # Only the first slice carries a unique gtt_leg_id on sandbox_orders.
            child.pop("gtt_leg_id", None)
        first[0] = False
        ok, response, code = place_one(child)
        body = response if isinstance(response, dict) else {}
        return SliceSend(
            ok,
            body.get("orderid"),
            str(body.get("message", "")),
            code,
            uncertain=not ok and is_uncertain_code(code),
        )

    run = slice_order(normalized, send, pause=0)
    if run is None:
        return place_one(order_data)
    return run.reply(extra={"mode": "analyze"})


def sandbox_sliced(method: Callable[..., Any]) -> Callable[..., Any]:
    """Decorate ``OrderManager.place_order`` so Sandbox slices under the position lock."""

    @functools.wraps(method)
    def place_order(self: Any, order_data: dict[str, Any], prefetched_quote: Any = None) -> Any:
        return sandbox_place(
            order_data,
            lambda data: method(self, data, prefetched_quote=prefetched_quote),
        )

    return place_order


# --- Multi-order aggregation helpers ----------------------------------------


def _row_ids(row: dict[str, Any]) -> list[Any]:
    if row.get("orderids"):
        return list(row["orderids"])
    return [row["orderid"]] if row.get("status") == "success" and row.get("orderid") else []


def finish_multi(
    body: dict[str, Any], rows: list[dict[str, Any]], what: str = "orders"
) -> tuple[bool, dict[str, Any], int]:
    """Derive the top-level status of a multi-order response from its row outcomes."""
    bad = [r for r in rows if r.get("status") != "success"]
    if not bad:
        return True, body, 200
    placed = [r for r in rows if r.get("status") in ("success", "partial")]
    refused: list[dict[str, Any]] = []
    unsent = 0
    uncertain = 0
    has_uncertain = False
    for row in bad:
        quantity = int(row.get("quantity") or 0)
        uncertain_qty = int(
            row.get("uncertain_quantity", quantity if row.get("uncertain") else 0) or 0
        )
        unsent_qty = int(row.get("unsent_quantity", 0 if row.get("uncertain") else quantity) or 0)
        unsent += unsent_qty
        uncertain += uncertain_qty
        if row.get("uncertain") or uncertain_qty:
            has_uncertain = True
        refused.append(
            {
                **{k: row[k] for k in ("order_num", "leg", "symbol", "exchange") if k in row},
                "message": row.get("message", ""),
                "unsent_quantity": unsent_qty,
                "uncertain_quantity": uncertain_qty,
            }
        )
    body["status"] = "partial" if placed else "error"
    body["orderids"] = [oid for r in rows for oid in _row_ids(r)]
    body["refused"] = refused
    body["unsent_quantity"] = unsent
    if uncertain:
        body["uncertain_quantity"] = uncertain
    body["message"] = (
        f"{len(rows) - len(bad)} of {len(rows)} {what} placed in full; {len(bad)} refused, "
        "placed in part or without a definite answer"
        + ("; check the order book before sending again" if has_uncertain else "")
    )
    return False, body, 207 if placed else (500 if has_uncertain else 400)


def add_slice_detail(error_response: dict[str, Any], runs: list[SlicedRun]) -> dict[str, Any]:
    """Attach a sliced order's per-slice results and quantities onto an error body."""
    run = sliced_run(runs)
    if run is not None and not run.refusal:
        _, body, _ = run.reply()
        for key in ("results", "unsent_quantity", "uncertain_quantity"):
            if key in body:
                error_response[key] = body[key]
    return error_response


def split_leg_outcome(children: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """Aggregate a split option leg's child rows into status and additive keys."""
    placed = [c for c in children if c.get("status") == "success"]
    if len(placed) == len(children):
        return "success", {}
    uncertain = sum(int(c["quantity"]) for c in children if c.get("uncertain"))
    unsent = sum(
        int(c["quantity"])
        for c in children
        if c.get("status") != "success" and not c.get("uncertain")
    )
    extras: dict[str, Any] = {
        "orderids": [c["orderid"] for c in placed],
        "unsent_quantity": unsent,
        "message": f"{len(placed)} of {len(children)} chunks placed"
        + ("; check the order book before sending again" if uncertain else ""),
    }
    if uncertain:
        extras["uncertain_quantity"] = uncertain
    return ("partial" if placed else "error"), extras


def slicing_row_keys(reply: dict[str, Any], ok: bool) -> dict[str, Any]:
    """Extract additive slicing keys from a single-order reply onto a batch/leg row."""
    if not reply.get("sliced"):
        return {}
    keys: dict[str, Any] = {"status": reply.get("status", "success" if ok else "error")}
    for name in ("orderids", "sliced", "unsent_quantity", "uncertain_quantity", "message"):
        if name in reply:
            keys[name] = reply[name]
    return keys


def carry_slicing_keys(into: dict[str, Any], reply: dict[str, Any]) -> dict[str, Any]:
    """Copy a sliced single-order reply's additive keys onto a richer response dict."""
    if reply.get("sliced"):
        for name in SLICING_REPLY_KEYS:
            if name in reply:
                into[name] = reply[name]
    return into
