"""Every behaviour scenario by the name a case gives it."""

from __future__ import annotations

from evals.behaviour import approvals, chat_apps, clock, connector_trust, routine_runs
from evals.common.agent_suite import Scenario

SCENARIOS: dict[str, Scenario] = {
    "chat_cards": approvals.chat_cards,
    "app_cards": approvals.app_cards,
    "routine_allowance": approvals.routine_allowance,
    "engine_routine_allowance": approvals.engine_routine_allowance,
    "app_turn": chat_apps.app_turn,
    "app_decision": chat_apps.app_decision,
    "app_paired_by_code": chat_apps.app_paired_by_code,
    "app_busy": chat_apps.app_busy,
    "app_stop": chat_apps.app_stop,
    "app_new_chat": chat_apps.app_new_chat,
    "app_on_engine": chat_apps.app_on_engine,
    "scheduled_run": routine_runs.scheduled_run,
    "run_now": routine_runs.run_now,
    "webhook_calls": routine_runs.webhook_calls,
    "event_routine": routine_runs.event_routine,
    "routine_on_engine": routine_runs.routine_on_engine,
    "connector_turn": connector_trust.connector_turn,
    "check_back": clock.check_back,
    "watch": clock.watch,
    "broken_step": clock.broken_step,
}
