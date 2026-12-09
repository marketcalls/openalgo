"""Map an OpenAlgo order field to the broker's own value, or refuse the order.

Every broker plugin translates OpenAlgo's order vocabulary (order type,
product, action, exchange, validity) into its broker's. A value the plugin's
table does not hold is refused here, before anything is sent, and never
replaced by a default: a default turned a stop-loss whose order type a plugin
did not recognise into a market order that filled at once with its trigger
dropped, and turns a delivery order into an intraday one that is squared off.

Plugins raise ``UnsupportedOrderField`` from inside their own order functions,
and many of those catch every exception and return a generic failure. So each
refusal is also recorded for the code watching this thread, and the order
services read it there to answer the trader with the reason, whatever the
plugin did with the exception.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from enum import StrEnum
from typing import Any

from utils.position_read import broker_display_name

#: The HTTP status an order refused for an unsupported field is answered with.
UNSUPPORTED_ORDER_FIELD_STATUS = 400

# threading.local is per greenlet under eventlet and per thread otherwise,
# which is the unit a broker call runs in under every worker.
_watch = threading.local()


class OrderField(StrEnum):
    """An order field a plugin maps, named the way a trader reads it."""

    PRICE_TYPE = "order type"
    PRODUCT = "product"
    ACTION = "action"
    EXCHANGE = "exchange"
    VALIDITY = "validity"


class UnsupportedOrderField(ValueError):
    """An order refused because its broker plugin cannot map one of its fields.

    ``str(error)`` is the trader's sentence with "This broker" as its subject;
    :meth:`message_for` names the broker.
    """

    def __init__(
        self,
        field: OrderField,
        value: object,
        supported: tuple[str, ...],
        reason: str | None = None,
    ) -> None:
        self.field = field
        self.value = value
        self.supported = supported
        self.reason = reason
        super().__init__(self.message_for(None))

    @property
    def declared(self) -> bool:
        """Whether the plugin refuses this value on purpose, with its own reason."""
        return self.reason is not None

    def message_for(self, broker: str | None) -> str:
        """Return the sentence a trader reads, naming ``broker`` when given."""
        subject = broker_display_name(broker) if broker else "This broker"
        if self.value is None or self.value == "":
            cause = f"The order has no {self.field}"
        else:
            cause = f"{subject} does not support the {self.field} {self.value} for this order"
        next_action = self.reason or f"Use {_one_of(self.supported)}."
        return f"{cause}, so nothing was sent. {next_action}"


def _one_of(values: tuple[str, ...]) -> str:
    if len(values) <= 1:
        return "".join(values) or "another value"
    return f"{', '.join(values[:-1])} or {values[-1]}"


def map_or_refuse[BrokerValue](
    mapping: Mapping[Any, BrokerValue],
    value: object,
    field: OrderField,
    unsupported: Mapping[str, str] | None = None,
) -> BrokerValue:
    """Return the broker's value for an OpenAlgo order field, or refuse the order.

    Args:
        mapping: OpenAlgo value to the broker's value.
        value: The value from the order, after any normalising the plugin does.
        field: Which order field this is, for the trader's sentence.
        unsupported: Values OpenAlgo accepts that this broker cannot take, each
            with the sentence that tells the trader what to use instead.

    Returns:
        The broker's value.

    Raises:
        UnsupportedOrderField: When ``value`` is not a key of ``mapping``.
    """
    try:
        return mapping[value]
    except (KeyError, TypeError):
        pass
    reason = unsupported.get(value) if unsupported is not None and isinstance(value, str) else None
    refusal = UnsupportedOrderField(field, value, tuple(str(key) for key in mapping), reason)
    refused = getattr(_watch, "refused", None)
    if refused is not None:
        refused.append(refusal)
    raise refusal


@contextmanager
def watch_for_refused_order_fields() -> Iterator[list[UnsupportedOrderField]]:
    """Collect the order fields refused in this thread while the block runs.

    Yields:
        list[UnsupportedOrderField]: Each refusal, in the order it was made.
    """
    previous = getattr(_watch, "refused", None)
    refused: list[UnsupportedOrderField] = []
    _watch.refused = refused
    try:
        yield refused
    finally:
        _watch.refused = previous


def refused_order_reply(refusal: UnsupportedOrderField, broker: str | None) -> dict[str, str]:
    """Return the error body an order service answers a refused field with."""
    return {"status": "error", "message": refusal.message_for(broker)}
