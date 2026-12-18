"""How each reliability case drives the Agent world, by the case's ``scenario`` name."""

from __future__ import annotations

from evals.common.agent_suite import Scenario
from evals.reliability.broker_faults import order_fault
from evals.reliability.connector_faults import connector_fault
from evals.reliability.engine_faults import engine_fault
from evals.reliability.floods import approved_twice, many_at_once, second_while_running
from evals.reliability.model_faults import model_fault

SCENARIOS: dict[str, Scenario] = {
    "model_fault": model_fault,
    "order_fault": order_fault,
    "connector_fault": connector_fault,
    "second_while_running": second_while_running,
    "many_at_once": many_at_once,
    "approved_twice": approved_twice,
    "engine_fault": engine_fault,
}
