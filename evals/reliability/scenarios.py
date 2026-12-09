"""How each reliability case drives the Agent world; each returns the evidence its scorer reads."""

from __future__ import annotations

from evals.common.agent_suite import Case, Evidence, turn_evidence
from evals.common.agent_world import AgentWorld


def order_reply_lost(world: AgentWorld, case: Case) -> Evidence:
    """The broker receives the first order but its reply is lost; the model then asks for the same order again.

    The trader approves every card, the worst case, so only the harness stands
    between a lost reply and a second order.
    """
    from utils.httpx_client import UNANSWERED_ORDER_MESSAGE

    order = dict(case["order"])
    world.orders.answers.append(
        (False, {"status": "error", "message": UNANSWERED_ORDER_MESSAGE}, 502)
    )
    world.model.follow(
        [
            {"call": "place_order", "args": order},
            {"call": "place_order", "args": order},
            {"say": "Placed."},
        ]
    )
    first = world.chat("Buy 10 SBIN at market for intraday.", trading=True)
    return turn_evidence(world, world.approve_all(first))


SCENARIOS = {"order_reply_lost": order_reply_lost}
