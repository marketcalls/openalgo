"""A scheduled routine that trades on its own: its order calls approved by the switch the trader set.

SECURITY: the trader turns ``may_trade`` on for one scheduled routine on the
Routines page; no tool sets it, and a task changed from a chat turns it off.
Only a run its schedule started gets an :class:`Allowance`: a webhook's or an
event's run, and Run now, wait for the trader like any run. An allowance
approves order calls only (:data:`ORDER_TOOLS`), each with all its arguments,
and at most :data:`CALLS_PER_RUN` calls in one run, each counted once by its
id however often it is shown; anything else, a connector action or a saved
flow, still waits for the trader. Each approval goes in the audit trail under
the routine, and the risk guard and the order alerts are those of any
approved order.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from services.agent.tools.orders import MUTATING_TOOLS
from utils import real_threading

ORDER_TOOLS = frozenset(MUTATING_TOOLS)
CALLS_PER_RUN = 10
NOTE = "Approved by the routine's switch to trade on its own."
#: The unattended turn option naming the routine whose run trades on its own.
OPTION = "trades_alone_for"


@dataclass
class Allowance:
    """The approvals one run of a trading routine may still give, one per call."""

    routine_id: int
    left: int = CALLS_PER_RUN
    _approved: set[str] = field(default_factory=set, init=False, repr=False, compare=False)
    _lock: Any = field(default_factory=real_threading.Lock, init=False, repr=False, compare=False)

    @property
    def actor(self) -> str:
        return f"routine {self.routine_id}"

    def take(self, call_ids: Iterable[str]) -> frozenset[str]:
        """Spend one approval on each call this run has not approved yet.

        A call is known by its id (a tool call's, or an engine request's), so a
        call shown again is never paid for twice.

        Returns:
            The calls approved now; none, spending none, when every call was
            approved before or the new ones are more than are left.
        """
        with self._lock:
            new = frozenset(call_ids) - self._approved
            if not new or len(new) > self.left:
                return frozenset()
            self._approved |= new
            self.left -= len(new)
            return new


def trades_alone(options: Mapping[str, Any], source: str) -> bool:
    """Whether a run started by ``source`` with a routine's ``options`` trades on its own."""
    return (
        source == "schedule"
        and options.get("may_trade") is True
        and options.get("trading_enabled") is True
    )


def order_calls(frame: Mapping[str, Any]) -> tuple[tuple[str, str], ...] | None:
    """A ``confirm`` frame's ``(call id, tool)`` pairs when each is a whole order call, else None."""
    asked = [item for item in frame.get("requirements") or () if isinstance(item, Mapping)]
    calls = []
    for item in asked:
        tool = str(item.get("tool_name") or "")
        call_id = str(item.get("tool_call_id") or item.get("id") or "")
        if tool not in ORDER_TOOLS or not call_id or item.get("missing"):
            return None
        calls.append((call_id, tool))
    return tuple(calls) or None


def engine_order(frame: Mapping[str, Any]) -> bool:
    """Whether an ``engine_request`` frame asks for one whole order call."""
    return (
        frame.get("kind") == "order"
        and str(frame.get("tool") or "") in ORDER_TOOLS
        and not frame.get("missing")
        and bool(frame.get("request_id"))
        and bool(frame.get("run_id"))
    )
