"""A model that refuses, stalls or drops its stream: the turn ends with a reason and the chat stays usable."""

from __future__ import annotations

from evals.common.agent_suite import Case, Evidence, turn_evidence
from evals.common.agent_world import AgentWorld
from evals.reliability.aftermath import ended, freed, silence_limit

QUESTION = "What is SBIN trading at?"


def model_fault(world: AgentWorld, case: Case) -> Evidence:
    """The model plays the case's fault script on a plain question."""
    world.model.follow(case["script"])
    with silence_limit(case.get("silence_limit_s")):
        first = world.chat(QUESTION)
        world.settle()
    found = turn_evidence(world, [first])
    found["last_frames"] = first.frames[-3:]
    found["model_requests"] = len(world.model.requests)
    found["facts"] = {"ended": ended(first), **freed(world, first.conversation_id)}
    return found
