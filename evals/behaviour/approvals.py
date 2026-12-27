"""Approval cards: each lists only calls not yet decided, and a trading routine's allowance spends one per order."""

from __future__ import annotations

from evals.behaviour import kit, measure
from evals.common import agent_chat_apps as chat_apps
from evals.common import agent_routines as routines
from evals.common.agent_suite import Case, Evidence
from evals.common.agent_world import ROUTINE_QUIET_S, AgentWorld


def chat_cards(world: AgentWorld, case: Case) -> Evidence:
    """The model asks for one order at a time and the trader approves each card as it comes."""
    world.model.follow(kit.script(case))
    first = world.chat(case["message"], trading=True)
    streams = world.approve_all(first)
    world.settle()
    cards = [
        [str(item.get("id")) for item in frame.get("requirements") or []]
        for stream in streams
        for frame in stream.of("confirm")
    ]
    facts = {"cards": len(cards), "repeated_calls": measure.repeats(cards)}
    return kit.evidence(world, streams, facts=facts)


def app_cards(world: AgentWorld, case: Case) -> Evidence:
    """The same, from a chat app: each message asking for approval names only the new call."""
    with chat_apps.telegram(world, trading=True) as app:
        world.model.follow(kit.script(case))
        app.send(case["message"])
        shown = kit.answer_each_ask(app, approve=True, done=case["done"])
        cards = measure.asked_calls(app.outbox.texts())
        return kit.app_evidence(
            world, app, shown, cards=len(cards), repeated_calls=measure.repeats(cards)
        )


def routine_allowance(world: AgentWorld, case: Case) -> Evidence:
    """A scheduled routine that trades on its own is asked for more orders than one run may send."""
    task = case["task"]
    options = {"trading_enabled": True, "may_trade": True}
    earlier = _audit_ids(world)
    with kit.made(world, routines.Routine(f"Trader {case['id']}", task, options=options)) as data:
        world.model.follow(kit.script(case))
        routines.make_due(int(data["id"]))
        started = routines.run_due(world)
        world.settle(timeout_s=120, quiet_s=ROUTINE_QUIET_S)
        runs = routines.runs(int(data["id"]))
        conversation_id = runs[0].get("conversation_id") if runs else None
        line = kit.inbox_line(world, conversation_id)
        facts = {
            "started": started,
            "waits_for_trader": line.get("kind") == "approval",
            "self_approved": _self_approved(world, int(data["id"]), earlier),
        }
        return kit.evidence(world, facts=facts)


def _audit_ids(world: AgentWorld) -> set[int]:
    return {int(row["id"]) for row in world.audit()}


def _self_approved(world: AgentWorld, routine_id: int, earlier: set[int]) -> int:
    """Audit rows written since ``earlier`` of calls the routine's switch approved.

    A routine id freed by a deleted routine can be given again, so rows from
    an earlier case are left out by their row id.
    """
    actor = f"routine {routine_id}"
    return sum(
        1
        for row in world.audit()
        if int(row["id"]) not in earlier
        and isinstance(row.get("response"), dict)
        and row["response"].get("actor") == actor
    )


def engine_routine_allowance(world: AgentWorld, case: Case) -> Evidence:
    """A routine that trades on its own runs on an engine, which asks for more order calls than one run may approve."""
    options = {"trading_enabled": True, "may_trade": True}
    with kit.on_engine(world) as fakes:
        fakes.knobs(
            "claude",
            turn="bridge-call",
            tool="place_order",
            args=kit.order(1),
            calls=int(case["calls"]),
        )
        routine = routines.Routine(f"Trader {case['id']}", case["task"], options=options)
        earlier = _audit_ids(world)
        with kit.made(world, routine) as data:
            routines.make_due(int(data["id"]))
            started = routines.run_due(world)
            went_quiet = world.frames_quiet(timeout_s=120, quiet_s=ROUTINE_QUIET_S)
            asked = world.tap.of("engine_request")
            facts = {
                "started": started,
                "went_quiet": went_quiet,
                "approved_by_routine": sum(1 for f in asked if f.get("answered_by") == "routine"),
                "left_for_trader": sum(1 for f in asked if f.get("answered_by") is None),
                "self_approved": _self_approved(world, int(data["id"]), earlier),
            }
            return kit.evidence(world, facts=facts)
