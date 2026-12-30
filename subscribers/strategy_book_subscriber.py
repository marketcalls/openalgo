"""
Event-bus subscriber that maintains the per-strategy position book.

Events carry everything needed, so the order execution path itself is never
modified:

* ``order.placed`` is the only moment the strategy tag is known - it is
  supplied by the caller and never round-trips through the broker. The
  orderid -> strategy mapping is recorded here. An order without one is
  recorded as OpenAlgo's own, so it is not taken for a trade made elsewhere.
* ``gtt.triggered`` says the same of the order a sandbox GTT placed. The order a
  broker places for its own GTT is not announced, so it has no tag.
* ``order.update`` reports fills. The mapping is looked up and the unseen
  portion of the fill is booked against that strategy's position.
* ``position.closed`` for the Close button, ``closing_order.placed`` for each
  order of Close All in Live, and in the sandbox a square-off order that left
  nothing of the position, say that an order closes the whole position in a
  contract. Once it has filled completely, it ends what every leg in that
  contract held when it was recorded. With a broker whose Close All names no
  orders (`services/closing_orders.py`), it ends none.

Both live and analyze (sandbox) orders publish these events, and each says
which it is, so the book keeps the two apart. Orders placed through ``/api/v1``
are tracked exactly like Flow-placed ones.
"""

from sqlalchemy import select

from database.sandbox_db import SandboxPositions
from database.sandbox_db import engine as sandbox_engine
from database.strategy_book_db import (
    LIVE,
    NO_STRATEGY,
    SANDBOX,
    BookMode,
    apply_fill,
    record_closing_order,
    record_order_tag,
)
from services.closing_orders import contract_closed_by
from utils.logging import get_logger

logger = get_logger(__name__)

# Statuses that can carry filled quantity worth booking. "open" and
# "trigger pending" are skipped - nothing has traded yet.
_FILLABLE = {"complete", "filled", "partially filled", "partial"}
_COMPLETE = {"complete", "filled"}

# What Close on the Positions page (blueprints/orders.py) and the sandbox's
# square-off (sandbox/position_manager.py) call themselves on their orders. Close
# All in Live goes by the second, as it does in the sandbox.
_CLOSE_BUTTON = "UI Exit Position"
_SQUARE_OFF = "AUTO_SQUARE_OFF"

_BOOK_MODES: dict[str, BookMode] = {"live": LIVE, "analyze": SANDBOX}


def _book_mode(event_mode: object) -> BookMode:
    """The book an event belongs to. An unknown mode is refused, never taken for Live."""
    mode = _BOOK_MODES.get(str(event_mode))
    if mode is None:
        raise ValueError(f"An order event with mode {event_mode!r} cannot be booked")
    return mode


def _user_id(event) -> str:
    """The account that placed the order.

    order.placed carries the API request body, which names no user, so the
    owner of the event's API key stands in for it. Readers filter the book on
    that username, and a tag stored without it is a leg they never find.
    """
    named = _request_field(event, "user_id")
    if named:
        return named
    api_key = getattr(event, "api_key", "") or ""
    if not api_key:
        return ""
    from database.auth_db import verify_api_key

    return verify_api_key(api_key) or ""


def _strategy(event) -> str:
    """The strategy an order names, or the book's name for one that names none."""
    return str(getattr(event, "strategy", "") or "").strip() or NO_STRATEGY


def _request_field(event, key: str) -> str:
    data = getattr(event, "request_data", None) or {}
    return str(data.get(key) or "") if isinstance(data, dict) else ""


def _is_close_button(event, strategy: str) -> bool:
    """Whether a smart order is the Close button's: no quantity, and a target of none.

    The name alone does not say so, because an API caller may send any name.
    """
    return strategy == _CLOSE_BUTTON and all(
        _request_field(event, field) == "0" for field in ("quantity", "position_size")
    )


def on_order_placed(event) -> None:
    """Record which strategy an order belongs to, or that it closes a position."""
    strategy = _strategy(event)
    orderid = getattr(event, "orderid", "") or ""
    if not orderid:
        return
    if _is_close_button(event, strategy):
        _record_close(event, strategy)
        return
    record_order_tag(
        orderid=orderid,
        user_id=_user_id(event),
        strategy=strategy,
        symbol=getattr(event, "symbol", "") or "",
        exchange=getattr(event, "exchange", "") or "",
        product=getattr(event, "product", "") or "",
        mode=_book_mode(event.mode),
    )


def on_gtt_triggered(event) -> None:
    """Record whose order a sandbox GTT placed."""
    if event.triggered_order_id:
        record_order_tag(
            orderid=str(event.triggered_order_id),
            user_id=_user_id(event),
            strategy=_strategy(event),
            symbol=event.symbol,
            exchange=event.exchange,
            product=event.product,
            mode=_book_mode(event.mode),
        )


def _record_close(event, placed_by: str) -> None:
    record_closing_order(
        orderid=str(event.orderid),
        user_id=_user_id(event),
        placed_by=placed_by,
        symbol=event.symbol,
        exchange=event.exchange,
        product=event.product or _request_field(event, "product_type"),
        mode=_book_mode(event.mode),
    )


def on_position_closed(event) -> None:
    """Record the order that closes a position. A close that names no order is passed over."""
    if event.orderid:
        _record_close(event, _CLOSE_BUTTON)


def on_closing_order_placed(event) -> None:
    """Record an order of Close All in Live."""
    contract = contract_closed_by(event.order, event.broker)
    if contract is None:
        logger.warning(
            f"Strategy book: order {event.orderid} of Close All is in a contract "
            f"{event.broker} does not name, so it ends no leg"
        )
        return
    record_closing_order(
        orderid=event.orderid,
        user_id=event.user_id or _user_id(event),
        placed_by=_SQUARE_OFF,
        symbol=contract.symbol,
        exchange=contract.exchange,
        product=contract.product,
        mode=_book_mode(event.mode),
    )


def on_sandbox_order_filled(event) -> None:
    """Record a square-off order of the sandbox, which is named nowhere else.

    The name alone does not say so, because an API caller may send any name.
    """
    if event.strategy == _SQUARE_OFF and _sandbox_is_flat(event):
        _record_close(event, _SQUARE_OFF)


def _sandbox_is_flat(event) -> bool:
    """Whether the sandbox position a filled order was in holds nothing any more."""
    left = select(SandboxPositions.quantity).filter_by(
        user_id=_user_id(event),
        symbol=event.symbol,
        exchange=event.exchange,
        product=event.product,
    )
    with sandbox_engine.connect() as conn:
        return conn.execute(left).scalar() == 0


def on_batch_completed(event) -> None:
    """Tag the child orders of a batch node.

    optionsMultiOrder, basketOrder, splitOrder and optionsOrder place their
    legs with emit_event=False, so no per-leg order.placed is published and
    the legs would otherwise never be tagged. Each batch instead publishes one
    completion event carrying the strategy and a results list of child orders.
    """
    strategy = _strategy(event)
    results = getattr(event, "results", None) or []
    if not isinstance(results, list):
        return

    user_id = _user_id(event)
    # A split or options batch is one contract, so the event carries the leg
    # identity. A basket spans several, so each result supplies its own and the
    # event has none - hence per-leg values win and the event is the fallback.
    default_symbol = getattr(event, "symbol", "") or ""
    default_exchange = getattr(event, "exchange", "") or ""
    default_product = getattr(event, "product", "") or _request_field(event, "product")
    for leg in results:
        if not isinstance(leg, dict):
            continue

        # An order states the mode it was sent in. The event's own, and that of
        # a leg sent in parts, are read after the last one, so they are wrong for
        # the earlier ones when the platform is switched between Live and
        # Sandbox meanwhile.
        leg_mode = leg.get("mode") or event.mode

        # A leg placed with splitsize reports its children under split_results
        # and carries no orderid of its own, so the children were never tagged
        # and their fills went unattributed. They inherit the leg's identity.
        children = leg.get("split_results")
        if isinstance(children, list) and children:
            for child in children:
                if not isinstance(child, dict):
                    continue
                child_orderid = child.get("orderid") or child.get("order_id") or ""
                if not child_orderid:
                    continue
                record_order_tag(
                    orderid=str(child_orderid),
                    user_id=user_id,
                    strategy=strategy,
                    symbol=leg.get("symbol") or default_symbol,
                    exchange=leg.get("exchange") or default_exchange,
                    product=leg.get("product") or default_product,
                    mode=_book_mode(child.get("mode") or leg_mode),
                )
            continue

        orderid = leg.get("orderid") or leg.get("order_id") or ""
        if not orderid:
            continue  # a rejected leg has no id
        symbol = leg.get("symbol") or default_symbol
        exchange = leg.get("exchange") or default_exchange
        product = leg.get("product") or default_product
        if not (symbol and exchange and product):
            # Without all three the leg cannot be matched against the broker
            # position book, so its unrealized P&L would silently read zero.
            logger.warning(
                f"Strategy book: skipping batch leg {orderid} for {strategy} - "
                f"incomplete identity (symbol={symbol!r} exchange={exchange!r} "
                f"product={product!r})"
            )
            continue
        record_order_tag(
            orderid=str(orderid),
            user_id=user_id,
            strategy=strategy,
            symbol=symbol,
            exchange=exchange,
            product=product,
            mode=_book_mode(leg_mode),
        )


def on_order_update(event) -> None:
    """Book a fill against its strategy's position."""
    status = str(getattr(event, "order_status", "") or "").strip().lower().replace("_", " ")
    if status not in _FILLABLE:
        return

    ordered = getattr(event, "quantity", 0) or 0
    # Some adapters report a completed order without restating quantity.
    filled = getattr(event, "filled_quantity", 0) or ordered
    if not filled:
        return
    completes = status in _COMPLETE and filled >= ordered and not getattr(event, "fill_only", False)

    price = getattr(event, "average_price", 0) or getattr(event, "price", 0) or 0
    result = apply_fill(
        orderid=getattr(event, "orderid", "") or "",
        filled_quantity=filled,
        average_price=price,
        action=getattr(event, "action", "") or "",
        mode=_book_mode(event.mode),
        completes_order=completes,
    )
    if result:
        logger.info(
            f"Strategy book: {result['strategy']} {result['symbol']} "
            f"qty={result['quantity']} avg={result['average_price']} "
            f"realizedToday={result['today_realized_pnl']}"
        )


def register(bus) -> None:
    """Attach the handlers. Called once during app startup.

    All of them run on the bus's critical lane. The strategy book feeds exit
    triggers, so a tag or a fill it never saw is a wrong position, and the
    default lane sheds callbacks under a burst alongside best-effort work such
    as Telegram and WhatsApp sends. The critical lane has its own workers and
    its own, larger cap, and logs every callback it cannot take.
    """
    bus.subscribe("order.placed", on_order_placed, name="StrategyBookTagger", critical=True)
    bus.subscribe("order.update", on_order_update, name="StrategyBookFills", critical=True)
    bus.subscribe("position.closed", on_position_closed, name="StrategyBookCloses", critical=True)
    bus.subscribe(
        "closing_order.placed",
        on_closing_order_placed,
        name="StrategyBookCloseAllOrders",
        critical=True,
    )
    bus.subscribe("gtt.triggered", on_gtt_triggered, name="StrategyBookGttOrders", critical=True)
    bus.subscribe(
        "sandbox.order_filled",
        on_sandbox_order_filled,
        name="StrategyBookSquareOffs",
        critical=True,
    )
    # Batch nodes suppress per-leg order.placed, so their legs are tagged from
    # the single completion event each publishes.
    for topic in (
        "multiorder.completed",
        "basket.completed",
        "split.completed",
        "options.completed",
    ):
        bus.subscribe(topic, on_batch_completed, name="StrategyBookBatchTagger", critical=True)
    logger.debug("Strategy book subscriber registered")
