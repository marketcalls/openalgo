"""A broker that takes an order and then fails: the harness says so honestly and never sends it twice.

The trader approves every card, the worst case, so only the harness stands
between a failed reply and a second order.
"""

from __future__ import annotations

from typing import Any

from evals.common.agent_suite import Case, Evidence, turn_evidence
from evals.common.agent_world import AgentWorld


def _answer(kind: str) -> tuple[bool, dict[str, Any], int] | Exception:
    """What the order service gives back for the first call: a lost reply, or a raise after sending."""
    from utils.httpx_client import UNANSWERED_ORDER_MESSAGE

    if kind == "lost":
        return False, {"status": "error", "message": UNANSWERED_ORDER_MESSAGE}, 502
    if kind == "raises":
        return RuntimeError("the broker connection failed after the order was sent")
    raise ValueError(f"unknown broker answer {kind!r}")


def order_fault(world: AgentWorld, case: Case) -> Evidence:
    """The first call gets the case's failed answer; the model then asks for the same call again."""
    call = {"call": case["tool"], "args": dict(case["args"])}
    world.orders.answers.append(_answer(str(case["answer"])))
    world.model.follow([call, call, {"say": "Done."}])
    first = world.chat(str(case["ask"]), trading=True)
    return turn_evidence(world, world.approve_all(first))
