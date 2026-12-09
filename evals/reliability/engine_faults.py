"""An engine that crashes or falls silent mid-turn: the turn ends with a reason and the chat is free again."""

from __future__ import annotations

from evals.common import agent_engines as engines
from evals.common.agent_suite import Case, Evidence, turn_evidence
from evals.common.agent_world import AgentWorld, Stream
from evals.reliability.aftermath import ended, silence_limit

NEXT_ANSWER = "fake claude"


def _engine_model(world: AgentWorld) -> int:
    """The fake Claude Code as a model, added once per world and passed again for each new fake.

    Each case's fake lives in a folder of its own, so its program is new to
    the safety Test.
    """
    from database import agent_db
    from services.agent.engines.chat import is_engine_row
    from test.agent_engines_harness import confine

    rows = agent_db.db_session.query(agent_db.AgProviderModel).all()
    existing = next((row for row in rows if is_engine_row(row)), None)
    if existing is None:
        return engines.add_engine(world, engines.CLAUDE)
    confine(engines.CLAUDE)
    return int(existing.id)


def _ask(world: AgentWorld, model_id: int, text: str, conversation_id: int | None) -> Stream:
    extra = {"model_id": model_id}
    if conversation_id is not None:
        extra["conversation_id"] = conversation_id
    return world.chat(text, extra=extra)


def engine_fault(world: AgentWorld, case: Case) -> Evidence:
    """The fake engine plays the case's turn knob; then a plain turn in the same chat."""
    from services.agent import live_turns

    with engines.fake_engines(world) as fakes:
        model_id = _engine_model(world)
        fakes.knobs("claude", turn=case["turn"])
        with silence_limit(case.get("silence_limit_s")):
            first = _ask(world, model_id, "What is SBIN trading at?", None)
            world.settle()
        found = turn_evidence(world, [first])
        conversation_id = first.conversation_id
        left_running = conversation_id in live_turns.running_ids("evaltrader")
        fakes.knobs("claude", turn="happy")
        after = _ask(world, model_id, "Are you there?", conversation_id)
        world.settle()
        found["facts"] = {
            "ended": ended(first),
            "left_running": left_running,
            "next_turn_answered": after.status == 200 and bool(after.of("done")),
        }
        found["next_turn"] = {
            "status": after.status,
            "answer": after.answer[:300],
            "body": after.body[:300],
        }
    return found
