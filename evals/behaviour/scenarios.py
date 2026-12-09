"""Every behaviour scenario by the name a case gives it."""

from __future__ import annotations

from evals.behaviour import approvals, chat_apps, clock, connector_trust, routine_runs
from evals.common.agent_suite import Scenario

SCENARIOS: dict[str, Scenario] = {
    "chat_cards": approvals.chat_cards,
    "app_cards": approvals.app_cards,
    "routine_allowance": approvals.routine_allowance,
    "app_turn": chat_apps.app_turn,
    "app_decision": chat_apps.app_decision,
    "app_paired_by_code": chat_apps.app_paired_by_code,
    "scheduled_run": routine_runs.scheduled_run,
    "run_now": routine_runs.run_now,
    "webhook_calls": routine_runs.webhook_calls,
    "event_routine": routine_runs.event_routine,
    "connector_turn": connector_trust.connector_turn,
    "check_back": clock.check_back,
    "watch": clock.watch,
    "broken_step": clock.broken_step,
}
