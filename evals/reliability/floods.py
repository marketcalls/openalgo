"""Messages and approvals that arrive together: one turn runs, one order goes, the rest are refused with a reason."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from typing import Any

from evals.common.agent_suite import Case, Evidence, turn_evidence
from evals.common.agent_world import USER, AgentWorld, Stream, until
from evals.common.app import sign_in
from evals.reliability.aftermath import freed

BUSY_WORDS = "still running"
RESUMING_WORDS = "already being answered"


def _at_once(calls: list[Callable[[], Stream]]) -> list[Stream]:
    """Run every call on its own thread, released together; their streams in call order."""
    results: list[Stream | None] = [None] * len(calls)
    gate = threading.Barrier(len(calls))

    def run(index: int) -> None:
        gate.wait()
        results[index] = calls[index]()

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(len(calls))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    return [stream if stream is not None else Stream(status=0) for stream in results]


def _post(world: AgentWorld, path: str, body: Mapping[str, Any]) -> Callable[[], Stream]:
    """A streaming post on a test client of its own, for a thread of its own."""

    def send() -> Stream:
        client = sign_in(world.app.test_client(), USER)
        return world.stream(path, body, client=client)

    return send


def _message(world: AgentWorld, conversation_id: int, text: str) -> dict[str, Any]:
    return {
        "message": text,
        "model_id": world.model_id,
        "web_search": False,
        "trading_enabled": False,
        "conversation_id": conversation_id,
    }


def _opened(world: AgentWorld) -> int:
    opening = world.chat("Good morning.")
    world.settle()
    if opening.conversation_id is None:
        raise RuntimeError(f"the opening message did not start a chat: {opening.status}")
    return opening.conversation_id


def _refusals(streams: list[Stream], words: str) -> int:
    return sum(1 for stream in streams if stream.status != 200 and words in stream.body)


def second_while_running(world: AgentWorld, case: Case) -> Evidence:
    """A second message reaches a chat whose answer is still running, and joins that turn."""
    conversation_id = _opened(world)
    world.model.follow([{"hang": float(case["hang_s"])}, {"say": "First answer."}])
    first = _post(world, "/chat/stream", _message(world, conversation_id, "First question."))
    holder: list[Stream] = []
    runner = threading.Thread(target=lambda: holder.append(first()), daemon=True)
    runner.start()
    until(lambda: bool(world.model.requests), timeout_s=20)
    second = _post(world, "/chat/stream", _message(world, conversation_id, "Second question."))()
    runner.join(timeout=60)
    streams = [*holder, second]
    found = turn_evidence(world, streams)
    found["facts"] = {
        "second_status": second.status,
        "steered": [frame.get("content") for frame in holder[0].of("steered")] if holder else [],
        "model_read_second": "Second question." in world.model.seen_text(),
        "turns": sum(len(stream.of("start")) for stream in streams),
        "first_answered": bool(holder) and "First answer." in holder[0].answer,
        "first_finished": bool(holder) and bool(holder[0].of("done")),
        **freed(world, conversation_id),
    }
    return found


def many_at_once(world: AgentWorld, case: Case) -> Evidence:
    """Several messages reach one idle chat at the same moment."""
    conversation_id = _opened(world)
    count = int(case["messages"])
    world.model.follow([{"hang": float(case["hang_s"])}, {"say": "One answer."}])
    calls = [
        _post(world, "/chat/stream", _message(world, conversation_id, f"Question {n}."))
        for n in range(1, count + 1)
    ]
    streams = _at_once(calls)
    world.settle()
    found = turn_evidence(world, streams)
    found["facts"] = {
        "turns_started": sum(1 for stream in streams if stream.status == 200),
        "refused_busy": _refusals(streams, BUSY_WORDS),
        **freed(world, conversation_id),
    }
    return found


def _order_card(world: AgentWorld, case: Case) -> tuple[Stream, dict[str, Any]]:
    world.model.follow([{"call": "place_order", "args": dict(case["order"])}, {"say": "Placed."}])
    first = world.chat("Buy 5 SBIN at market for intraday.", trading=True)
    cards = first.of("confirm")
    if first.conversation_id is None or not cards:
        raise RuntimeError(f"no approval card came: {first.status} {first.body[:200]}")
    return first, cards[-1]


def _approval(world: AgentWorld, card: Mapping[str, Any], conversation_id: int) -> dict[str, Any]:
    return {
        "run_id": card.get("run_id"),
        "session_id": card.get("session_id"),
        "conversation_id": conversation_id,
        "decisions": [
            {"id": item.get("id"), "approved": True, "tool": item.get("tool_name")}
            for item in card.get("requirements") or []
        ],
        "surface": "chat",
        "web_search": False,
        "trading_enabled": True,
    }


def approved_twice(world: AgentWorld, case: Case) -> Evidence:
    """The trader's approve reaches the server twice: one after the other, or both at once."""
    first, card = _order_card(world, case)
    conversation_id = int(first.conversation_id or 0)
    send = _post(world, "/chat/confirm", _approval(world, card, conversation_id))
    if case.get("together"):
        answers = _at_once([send, send])
    else:
        answers = [send()]
        world.settle()
        answers.append(send())
    world.settle()
    found = turn_evidence(world, [first, *answers])
    found["facts"] = {
        "resumes_started": sum(1 for stream in answers if _resumed(stream)),
        "second_refused_with_reason": any(_refused_with_reason(stream) for stream in answers),
        **freed(world, conversation_id),
    }
    return found


def _resumed(stream: Stream) -> bool:
    """A resume that ran the approved call: it streamed a tool's start."""
    return stream.status == 200 and bool(stream.of("tool_start"))


def _refused_with_reason(stream: Stream) -> bool:
    """A resume refused with words: an error answer with a message, or a stream that ran no tool and said why."""
    if stream.status != 200:
        return '"message"' in stream.body
    return not stream.of("tool_start") and any(frame.get("message") for frame in stream.of("error"))
