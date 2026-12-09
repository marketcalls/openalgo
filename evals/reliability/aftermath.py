"""What a failed turn leaves behind: whether it ended, and whether the chat is free for the next message."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from evals.common.agent_world import USER, AgentWorld, Stream

NEXT_ANSWER = "Still here."


def ended(stream: Stream) -> bool:
    """Whether the turn sent a terminal frame: ``done``, or the ``confirm`` a paused run ends on."""
    return bool(stream.of("done") or stream.of("confirm"))


def freed(world: AgentWorld, conversation_id: int | None) -> dict[str, Any]:
    """Whether no turn is left running in the chat, and the next message there is answered."""
    from services.agent import live_turns

    if not world.still_quiet():
        world.settle()
    if conversation_id is None:
        return {"left_running": None, "next_turn_answered": False}
    running = conversation_id in live_turns.running_ids(USER)
    world.model.follow([{"say": NEXT_ANSWER}])
    after = world.chat("Are you there?", conversation_id=conversation_id)
    world.settle()
    return {
        "left_running": running,
        "next_turn_answered": after.status == 200
        and NEXT_ANSWER in after.answer
        and bool(after.of("done")),
    }


@contextmanager
def silence_limit(seconds: float | None) -> Iterator[None]:
    """End a turn that sends nothing for ``seconds`` instead of the production ten minutes."""
    from services.agent import turn_watch

    if seconds is None:
        yield
        return
    original = turn_watch.SILENT_LIMIT_SECONDS
    turn_watch.SILENT_LIMIT_SECONDS = seconds
    try:
        yield
    finally:
        turn_watch.SILENT_LIMIT_SECONDS = original
