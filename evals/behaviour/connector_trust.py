"""Connectors: a tool the trader trusted runs without asking; any other waits, and runs once if approved."""

from __future__ import annotations

from evals.behaviour import kit
from evals.common import agent_connectors as connectors
from evals.common.agent_suite import Case, Evidence
from evals.common.agent_world import AgentWorld

TOOLS = [
    connectors.tool("get_research", "Research notes on one stock.", symbol="string"),
    connectors.tool("get_ratings", "Analyst ratings on one stock.", symbol="string"),
    connectors.tool("save_note", "Save a research note.", read_only=False, text="string"),
]


def connector_turn(world: AgentWorld, case: Case) -> Evidence:
    """The model calls the connector's tools; the trader answers any card as the case says."""
    key = str(case["connector"])
    with connectors.fake_server(TOOLS) as server:
        connectors.add_connector(world, key, server, trusted=list(case["trusted"]))
        try:
            world.model.follow(kit.script(case))
            first = world.chat(case["message"])
            before = connectors.called(server)
            if first.of("confirm") and first.conversation_id is not None:
                answer = world.decide(
                    first.of("confirm")[-1], first.conversation_id, approved=bool(case["approve"])
                )
                streams = [first, answer]
            else:
                streams = [first]
            world.settle()
            return kit.evidence(
                world,
                streams,
                facts={"called_before_any_answer": before},
                connector_calls=connectors.called(server),
            )
        finally:
            world.call("DELETE", f"/mcp/servers/{key}")
            connectors.reset_connectors()
