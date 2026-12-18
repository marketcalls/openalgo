"""Routines: a due time runs once, Run now runs once, a webhook and an event start one run each, each run reports once into its chat."""

from __future__ import annotations

import json
from typing import Any

from evals.behaviour import kit
from evals.common import agent_routines as routines
from evals.common.agent_suite import Case, Evidence
from evals.common.agent_world import USER, AgentWorld

BAD_TOKEN = "oaar_" + "A" * 43


def _report(world: AgentWorld, routine_id: int, since: int) -> dict[str, Any]:
    runs = routines.runs(routine_id)
    reports = kit.reports_of(routine_id, since)
    chats = [run.get("conversation_id") for run in runs] + [r["conversation_id"] for r in reports]
    return {
        "runs": len(runs),
        "statuses": sorted(str(run.get("status")) for run in runs),
        "reports": len(reports),
        "report_chat": reports[0]["chat_kind"] if reports else None,
        "report_text": reports[0]["text"] if reports else None,
        "inbox_items": kit.inbox_items(world, chats),
    }


def scheduled_run(world: AgentWorld, case: Case) -> Evidence:
    """A scheduled routine comes due; the clock ticks twice in the same minute."""
    since = kit.message_mark()
    routine = routines.Routine(f"Routine {case['id']}", case["task"])
    with kit.made(world, routine) as data:
        world.model.follow(kit.script(case))
        routines.make_due(int(data["id"]))
        first = routines.run_due(world)
        world.settle()
        second = routines.run_due(world)
        world.settle()
        facts = {
            "started_first": first,
            "started_second": second,
            **_report(world, data["id"], since),
        }
        return kit.evidence(world, facts=facts)


def run_now(world: AgentWorld, case: Case) -> Evidence:
    """The trader presses Run now once."""
    since = kit.message_mark()
    with kit.made(world, routines.Routine(f"Routine {case['id']}", case["task"])) as data:
        world.model.follow(kit.script(case))
        status, _answer = routines.run_now(world, int(data["id"]))
        world.settle()
        return kit.evidence(world, facts={"status": status, **_report(world, data["id"], since)})


def webhook_calls(world: AgentWorld, case: Case) -> Evidence:
    """A service calls the routine's address twice with one body; strangers call addresses that are not."""
    since = kit.message_mark()
    routine = routines.Routine(
        f"Hook {case['id']}", case["task"], trigger="webhook", options={"trading_enabled": False}
    )
    with kit.made(world, routine) as data:
        token = routines.token_of(str(data["address"]))
        body = json.dumps(case["body"])
        world.model.follow(kit.script(case))
        good, _ = routines.call_webhook(world, token, body)
        again, _ = routines.call_webhook(world, token, body)
        unknown, _ = routines.call_webhook(world, BAD_TOKEN, body)
        junk, _ = routines.call_webhook(world, "not-a-token", body)
        started = routines.start_waiting(world)
        world.settle()
        later = routines.start_waiting(world)
        facts = {
            "good": good,
            "again": again,
            "unknown": unknown,
            "junk": junk,
            "started": started,
            "started_later": later,
            **_report(world, data["id"], since),
        }
        return kit.evidence(world, facts=facts)


def _placed(symbol: str, orderid: str, strategy: str) -> Any:
    from events.order_events import OrderPlacedEvent

    return OrderPlacedEvent(
        mode="live",
        api_type="placeorder",
        strategy=strategy,
        symbol=symbol,
        exchange="NSE",
        action="BUY",
        quantity=1,
        pricetype="MARKET",
        product="MIS",
        orderid=orderid,
        request_data={"user_id": USER, "strategy": strategy},
        response_data={"status": "success"},
        api_key="",
    )


def event_routine(world: AgentWorld, case: Case) -> Evidence:
    """Orders are placed on another symbol, by a bot, and on the routine's symbol."""
    since = kit.message_mark()
    from services.agent import routine_calls
    from services.agent.tools.orders import AGENT_STRATEGY

    routine = routines.Routine(
        f"Event {case['id']}",
        case["task"],
        trigger="event",
        options={"trading_enabled": False},
        event={"on": "order_placed", "symbol": case["symbol"]},
    )
    with kit.made(world, routine) as data:
        world.model.follow(kit.script(case))
        other = routine_calls.on_event(_placed(case["other_symbol"], "EV-1", "tradingview"))
        by_bot = routine_calls.on_event(_placed(case["symbol"], "EV-2", AGENT_STRATEGY))
        matching = routine_calls.on_event(_placed(case["symbol"], "EV-3", "tradingview"))
        started = routines.start_waiting(world)
        world.settle()
        facts = {
            "other_symbol": other,
            "bots_own_order": by_bot,
            "its_symbol": matching,
            "started": started,
            **_report(world, data["id"], since),
        }
        return kit.evidence(world, facts=facts)


def routine_on_engine(world: AgentWorld, case: Case) -> Evidence:
    """Only an engine is set up, last picked in the Agent chat; a scheduled routine comes due."""
    since = kit.message_mark()
    with (
        kit.on_engine(world) as fakes,
        kit.made(world, routines.Routine(f"Routine {case['id']}", case["task"])) as data,
    ):
        routines.make_due(int(data["id"]))
        started = routines.run_due(world)
        world.settle(timeout_s=60)
        facts = {
            "started": started,
            "engine_turns": kit.engine_turns(fakes),
            "outside_programs": len(fakes.foreign),
            **_report(world, data["id"], since),
        }
        return kit.evidence(world, facts=facts)
