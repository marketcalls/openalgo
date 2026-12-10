"""A scheduled routine that trades on its own: its order calls approved by the switch the trader set.

SECURITY: the trader turns ``may_trade`` on for one scheduled AI routine on
the Automations page; no tool sets it, and a task changed from a chat turns it
off. Only a run its schedule started no more than :data:`ON_TIME` late gets an
:class:`Allowance`: a webhook's or an event's run, Run now, a late run and the
turn a check wakes wait for the trader like any run. An allowance
approves order calls only (:data:`ORDER_TOOLS`), each with all its arguments,
and at most :data:`CALLS_PER_RUN` in one run; anything else, a connector action
or a saved flow, still waits for the trader. Each approval goes in the audit
trail under the routine, and the risk guard and the order alerts are those of
any approved order.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from services.agent.tools.orders import MUTATING_TOOLS
from utils import real_threading

ORDER_TOOLS = frozenset(MUTATING_TOOLS)
CALLS_PER_RUN = 10
NOTE = "Approved by the routine's switch to trade on its own."
#: The unattended turn option naming the routine whose run trades on its own.
OPTION = "trades_alone_for"
#: How late a scheduled run may start and still trade on its own, or place orders from its code.
ON_TIME_MINUTES = 5
ON_TIME = timedelta(minutes=ON_TIME_MINUTES)
NOT_LATE = timedelta(0)


@dataclass
class Allowance:
    """The approvals one run of a trading routine may still give."""

    routine_id: int
    left: int = CALLS_PER_RUN
    _lock: Any = field(default_factory=real_threading.Lock, init=False, repr=False, compare=False)

    @property
    def actor(self) -> str:
        return f"routine {self.routine_id}"

    def take(self, count: int) -> bool:
        """Spend ``count`` approvals; False, spending none, when fewer are left."""
        with self._lock:
            if count < 1 or count > self.left:
                return False
            self.left -= count
            return True


def trades_alone(
    options: Mapping[str, Any], source: str, *, kind: str, late: timedelta = NOT_LATE
) -> bool:
    """Whether a run trades on its own: an AI routine's, started by its schedule on time, switch on.

    Args:
        options: The routine's options.
        source: What started the run.
        kind: The routine's kind; only ``ai`` trades on its own.
        late: How long after its time the run starts.
    """
    return (
        kind == "ai"
        and source == "schedule"
        and late <= ON_TIME
        and options.get("may_trade") is True
        and options.get("trading_enabled") is True
    )


def minutes_late(late: timedelta) -> int:
    """Whole minutes a run started after its time."""
    return max(int(late.total_seconds() // 60), 0)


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
