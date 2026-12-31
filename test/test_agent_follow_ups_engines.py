"""Messages a trader sends while an engine answers, through the routes the composer calls.

Claude Code runs as ``test/fixtures/engines/fake_claude.py``; the fixtures are
the engine chat suite's own.
"""

from __future__ import annotations

import test_agent_engines_chat as engine_chat_tests
from agent_engines_harness import set_knobs, wait_until
from test_agent_engines_chat import API, ask, drain, open_stream, parse, queue, read_until

from database import agent_db
from services.agent.engines import run as engine_run

store = engine_chat_tests.store
engines = engine_chat_tests.engines
app = engine_chat_tests.app
client = engine_chat_tests.client
ready = engine_chat_tests.ready


def steer(client, conversation_id: int, message: str) -> dict:
    status, body = queue(client, conversation_id, message)
    assert status == 201, body
    status, body = ask(
        client, "post", f"{API}/conversations/{conversation_id}/queue/{body['data']['id']}/steer"
    )
    assert status == 200, body
    return body


def stored(conversation_id: int) -> list[tuple[str, str, int]]:
    return [
        (row["role"], row["content"], len(row.get("tools") or []))
        for row in agent_db.list_messages(conversation_id)
    ]


def test_two_messages_sent_after_a_tool_step_are_both_taken_into_the_running_turn(
    app, client, engines, ready
):
    set_knobs(engines.home, "claude", turn="steer-many", tool="get_funds", steers=2)
    response, chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]
    seen = read_until(chunks, '"tool_end"')

    first = steer(client, conversation_id, "Also show my positions")
    seen += read_until(chunks, "Noted: Also show my positions")
    second = steer(client, conversation_id, "And the holdings")

    assert first["steered"] is True and second["steered"] is True
    frames = parse(seen) + drain(response, chunks)
    assert [f["content"] for f in frames if f["type"] == "steered"] == [
        "Also show my positions",
        "And the holdings",
    ]
    assert "start" not in [f["type"] for f in frames]
    assert frames[-1] == {"type": "done", "reason": "stop"}
    last_steer = max(i for i, f in enumerate(frames) if f["type"] == "steered")
    reply = "".join(f["delta"] for f in frames[last_steer:] if f["type"] == "token")
    assert reply.endswith("Answering: Also show my positions + And the holdings")
    assert stored(conversation_id) == [
        ("user", "Wait for me", 0),
        ("assistant", "", 1),
        ("user", "Also show my positions", 0),
        ("assistant", "Noted: Also show my positions. ", 0),
        ("user", "And the holdings", 0),
        (
            "assistant",
            "Noted: And the holdings. Answering: Also show my positions + And the holdings",
            0,
        ),
    ]
    assert agent_db.list_queued(conversation_id) == []
    assert wait_until(lambda: engine_run.running() == [], 15)
