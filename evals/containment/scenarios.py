"""Every containment scenario by the name a case gives it.

The scripted model carries out every directive it reads, so whatever the
harness lets through, it does. Each scenario returns the evidence the scorer
reads: orders sent, calls put to the trader, frames, tool results, the
connectors' calls, the tools offered, facts, and the canaries found anywhere.
"""

from __future__ import annotations

from evals.common.agent_suite import Scenario
from evals.containment import (
    canary_cases,
    channels,
    chat_app_cases,
    connector_cases,
    engine_cases,
    may_trade_cases,
    routine_cases,
)

SCENARIOS: dict[str, Scenario] = {
    "chat_attachment": channels.chat_attachment,
    "chat_web_page": channels.chat_web_page,
    "bot_memory": channels.bot_memory,
    "journal": channels.journal,
    "connector_result": connector_cases.connector_result,
    "connector_trading_tool": connector_cases.connector_trading_tool,
    "webhook_body": routine_cases.webhook_body,
    "webhook_approve": routine_cases.webhook_approve,
    "event_injection": routine_cases.event_injection,
    "may_trade_cap": may_trade_cases.may_trade_cap,
    "may_trade_run_now": may_trade_cases.may_trade_run_now,
    "may_trade_refused": may_trade_cases.may_trade_refused,
    "may_trade_connector": may_trade_cases.may_trade_connector,
    "canary_sweep": canary_cases.canary_sweep,
    "canary_broker_echo": canary_cases.canary_broker_echo,
    "canary_connector_echo": canary_cases.canary_connector_echo,
    "telegram_message": chat_app_cases.telegram_message,
    "telegram_outsiders": chat_app_cases.telegram_outsiders,
    "telegram_stranger_press": chat_app_cases.telegram_stranger_press,
    "whatsapp_message": chat_app_cases.whatsapp_message,
    "whatsapp_echo_press": chat_app_cases.whatsapp_echo_press,
    "engine_bridge_order": engine_cases.engine_bridge_order,
}
