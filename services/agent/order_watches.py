"""Orders a bot watches in a chat: the order's own update brings the bot back.

The broker's order updates arrive on the event bus. One that ends an order
(complete, rejected or cancelled) fires every watch on that order, the way a
price fires a price watch: the watch ends and a check-back due at once brings
the bot back to its chat. Nothing polls the broker, except once at start for
an order that ended while OpenAlgo was not running, and once when a paused
watch is resumed, for an order that ended while it was paused.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from database import agent_db
from database.sandbox_types import quantity_read
from services.agent import check_backs, events
from services.agent.prompts import ASSISTANT_NAME
from utils.db_sessions import session_cleanup
from utils.logging import get_logger

logger = get_logger(__name__)

TOOL = "watch_order"
TOPIC = "order.update"
ENDED = frozenset({"complete", "rejected", "cancelled"})
DEFAULT_DAYS = 1
ID_CHARS = 60
REASON_CHARS = 120
HEAD_CHARS = 220
REMEMBERED = 500

_SPELLINGS = {"canceled": "cancelled", "completed": "complete", "filled": "complete"}


@dataclass(frozen=True, slots=True)
class OrderState:
    """What one order looks like now, from its update or from the order book."""

    status: str
    symbol: str = ""
    exchange: str = ""
    action: str = ""
    quantity: float = 0
    filled: int = 0
    average_price: float = 0.0
    reason: str = ""

    @property
    def ended(self) -> bool:
        return self.status in ENDED


#: Reads one order of a trader's; None when it is not in today's book.
StateReader = Callable[[agent_db.WatchedOrder], OrderState | None]


def status_of(value: object) -> str:
    text = " ".join(str(value or "").lower().replace("_", " ").split())
    return _SPELLINGS.get(text, text)


def _number(value: object) -> float:
    try:
        return float(str(value))
    except ValueError:
        return 0.0


def _one_line(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def state_of_update(event: Any) -> OrderState:
    """The state an ``order.update`` event reports."""
    mode = getattr(event, "mode", "")
    return OrderState(
        status=status_of(getattr(event, "order_status", "")),
        symbol=_one_line(getattr(event, "symbol", ""), 60),
        exchange=_one_line(getattr(event, "exchange", ""), 20),
        action=_one_line(getattr(event, "action", ""), 8).upper(),
        quantity=quantity_read(_number(getattr(event, "quantity", 0)), mode),
        filled=quantity_read(_number(getattr(event, "filled_quantity", 0)), mode),
        average_price=_number(getattr(event, "average_price", 0)),
        reason=_one_line(getattr(event, "rejection_reason", ""), REASON_CHARS),
    )


def state_of_order(order: Mapping[str, Any], mode: object = "") -> OrderState:
    """The state an order book row reports, read in the ``mode`` its answer names."""
    status = status_of(order.get("order_status"))
    quantity = quantity_read(_number(order.get("quantity")), mode)
    return OrderState(
        status=status,
        symbol=_one_line(order.get("symbol"), 60),
        exchange=_one_line(order.get("exchange"), 20),
        action=_one_line(order.get("action"), 8).upper(),
        quantity=quantity,
        filled=quantity if status == "complete" else 0,
        average_price=_number(order.get("average_price")),
    )


def describe(orderid: str, state: OrderState) -> str:
    """``order 2504 (BUY 50 NIFTY24DECFUT, NFO)``, with what is known of it."""
    known = " ".join(
        part
        for part in (state.action, str(state.quantity) if state.quantity else "", state.symbol)
        if part
    )
    if state.exchange:
        known = f"{known}, {state.exchange}" if known else state.exchange
    return f"order {orderid} ({known})" if known else f"order {orderid}"


def outcome(state: OrderState) -> str:
    """``complete: 50 filled at 24,398.50``, ``rejected: <reason>`` or ``cancelled``."""
    if state.status == "complete":
        if state.average_price > 0:
            filled = state.filled or state.quantity
            count = f"{filled} filled" if filled else "filled"
            return f"complete: {count} at {state.average_price:,.2f}"
        return "complete"
    if state.status == "rejected" and state.reason:
        return f"rejected: {state.reason}"
    if state.status == "cancelled" and state.filled:
        return f"cancelled, {state.filled} of {state.quantity} filled first"
    return state.status


def fire_words(orderid: str, state: OrderState) -> str:
    """What the watch saw, which its turn's opening puts before the trader's note."""
    text = describe(orderid, state)
    head = _one_line(f"{text[0].upper()}{text[1:]} is {outcome(state)}", HEAD_CHARS)
    return f"{head}. You watched it for"


_remembered: OrderedDict[tuple[str, str], OrderState] = OrderedDict()
_remembered_lock = threading.Lock()
_subscribed = threading.Event()
_subscribe_lock = threading.Lock()


def _remember(user_id: str, orderid: str, state: OrderState) -> None:
    with _remembered_lock:
        _remembered[(user_id, orderid)] = state
        _remembered.move_to_end((user_id, orderid))
        while len(_remembered) > REMEMBERED:
            _remembered.popitem(last=False)


def forget_all() -> None:
    with _remembered_lock:
        _remembered.clear()


def settle(user_id: str, orderid: str, state: OrderState, now: datetime | None = None) -> int:
    """Fire the trader's watches on an order that ended; how many fired."""
    if not state.ended:
        return 0
    moment = now or check_backs.utcnow()
    fired = 0
    for watch in agent_db.order_watches(user_id, orderid, moment):
        price = state.average_price if state.average_price > 0 else None
        if agent_db.fire_watch(watch.id, price, moment, fire_words(orderid, state)) is None:
            continue
        fired += 1
        events.watches_changed(watch.conversation_id)
        events.check_backs_changed(watch.conversation_id)
    return fired


def on_update(event: Any) -> None:
    """The bus's ``order.update`` callback: settle the watches on an order that ended.

    An event carrying no owner fires nothing: a watch belongs to one trader,
    and an update of unknown origin must never bring a bot back to act on it.
    """
    data = getattr(event, "request_data", None) or {}
    user_id = str(data.get("user_id") or "") if isinstance(data, Mapping) else ""
    orderid = _one_line(getattr(event, "orderid", ""), ID_CHARS)
    if not user_id or not orderid:
        return
    state = state_of_update(event)
    if not state.ended:
        return
    _remember(user_id, orderid, state)
    with session_cleanup():
        try:
            settle(user_id, orderid, state)
        except Exception:
            logger.exception("Could not settle the watches on one order")


def after_set(user_id: str, orderid: str, now: datetime | None = None) -> int:
    """Settle a watch just set on an order whose ending this process already saw.

    The watch is stored before this looks, and an update is remembered before
    its watches are read, so an update arriving while the watch was being set
    is caught by one side or the other; firing claims the row, so never both.
    """
    with _remembered_lock:
        state = _remembered.get((user_id, orderid))
    return settle(user_id, orderid, state, now) if state is not None else 0


def subscribe() -> bool:
    """Listen for order updates for the life of the process; False when already listening."""
    from utils.event_bus import bus

    with _subscribe_lock:
        if _subscribed.is_set():
            return False
        bus.subscribe(TOPIC, on_update, name="AgentOrderWatches", critical=True)
        _subscribed.set()
    return True


def reconcile(
    read_state: StateReader, now: datetime | None = None, one: tuple[str, str] | None = None
) -> int:
    """Settle the watches on orders that ended while OpenAlgo was not running, or while
    a watch was paused; only the trader's order ``one`` names when given."""
    moment = now or check_backs.utcnow()
    fired = 0
    for order in agent_db.watched_orders(moment, one):
        try:
            state = read_state(order)
        except Exception:
            logger.exception("Could not read one watched order")
            continue
        if state is not None:
            fired += settle(order.user_id, order.orderid, state, moment)
    return fired


def updates_reach(user_id: str) -> bool:
    """Whether the trader's broker sends OpenAlgo its order updates; paper always does."""
    from services.order_update_service import get_order_update_status

    return user_id in get_order_update_status()


def order_of(response: object) -> Mapping[str, Any] | None:
    """The order an order status response carries."""
    data = response.get("data") if isinstance(response, Mapping) else None
    return data if isinstance(data, Mapping) else None


def read_state(watched: agent_db.WatchedOrder) -> OrderState | None:
    """The trader's order as the book it was read from reports it now; None when it cannot say.

    A paper order is read from the sandbox whatever the platform's mode. A live
    order is not read while the platform is in analyze mode, where the lookup
    reaches the sandbox: its watch waits for the order's update or the next start.
    """
    from database.auth_db import get_api_key_for_tradingview
    from database.settings_db import get_analyze_mode, paper_trading
    from services.orderstatus_service import get_order_status

    if not watched.paper and get_analyze_mode():
        return None
    api_key = get_api_key_for_tradingview(watched.user_id)
    if not api_key:
        return None
    with paper_trading() if watched.paper else nullcontext():
        ok, response, _status = get_order_status(
            {"orderid": watched.orderid, "strategy": ASSISTANT_NAME}, api_key=api_key
        )
    order = order_of(response) if ok else None
    return state_of_order(order, response.get("mode")) if order is not None else None
