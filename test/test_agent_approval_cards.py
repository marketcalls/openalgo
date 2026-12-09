"""An approval card asks about the calls still waiting, never about one already decided.

A real agno agent runs on a scripted model whose order calls pause for approval,
and the server's own stream resumes it card by card, as the chat page, a chat
app and a routine's run do. The order tool is a stand-in that records what it
placed.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from services.agent import stream as agent_stream
from services.agent.tools import agno_available

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

ORDER = {"exchange": "NSE", "action": "BUY", "quantity": 1, "product": "MIS"}
SESSION = "session-1"
USER = "cards-user"
CHAT = 1


def scripted_model(rounds: list[list[str]]) -> Any:
    """A model that asks for one order per call id, a round of them per reply, then answers."""
    from agno.models.base import Model
    from agno.models.response import ModelResponse

    def order(call_id: str) -> dict[str, Any]:
        return {
            "id": call_id,
            "type": "function",
            "function": {
                "name": "place_order",
                "arguments": json.dumps({**ORDER, "symbol": call_id}),
            },
        }

    @dataclass
    class Scripted(Model):
        id: str = "scripted"
        name: str = "Scripted"
        provider: str = "Scripted"
        replies: int = 0

        def reply(self) -> Any:
            asked = self.replies
            self.replies += 1
            if asked < len(rounds):
                return ModelResponse(
                    role="assistant", tool_calls=[order(call_id) for call_id in rounds[asked]]
                )
            return ModelResponse(role="assistant", content="Every order is in.")

        def invoke(self, *args: Any, **kwargs: Any) -> Any:
            return self.reply()

        async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
            return self.reply()

        def invoke_stream(self, *args: Any, **kwargs: Any) -> Any:
            yield self.reply()

        async def ainvoke_stream(self, *args: Any, **kwargs: Any) -> Any:
            yield self.reply()

        def _parse_provider_response(self, response: Any, **kwargs: Any) -> Any:
            return response

        def _parse_provider_response_delta(self, response: Any) -> Any:
            return response

    return Scripted()


class Orders:
    """An agent whose model asks for orders in ``rounds``; the symbols its tool placed.

    Each order's symbol is its call id, so ``placed`` names the calls that ran.
    """

    def __init__(self, rounds: list[list[str]], tmp_path: Path) -> None:
        from agno.db.sqlite import SqliteDb
        from agno.tools import tool

        self.placed: list[str] = []
        self.model = scripted_model(rounds)
        self.db = SqliteDb(db_file=str(tmp_path / "agno-sessions.db"))

        @tool(requires_confirmation=True)
        def place_order(
            symbol: str, exchange: str, action: str, quantity: int, product: str
        ) -> str:
            """Place an order."""
            self.placed.append(symbol)
            return f"Placed {action} {quantity} {symbol}."

        self.tool = place_order

    def agent(self) -> Any:
        """A new agent on the same model and session store, as each request builds one."""
        from agno.agent import Agent

        return Agent(model=self.model, tools=[self.tool], db=self.db)


def frames(chunks: Iterable[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for chunk in chunks:
        out.extend(
            json.loads(line[len("data: ") :])
            for line in chunk.splitlines()
            if line.startswith("data: ")
        )
    return out


def card_of(turn: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((frame for frame in turn if frame.get("type") == "confirm"), None)


def started(orders: Orders) -> list[dict[str, Any]]:
    return frames(
        agent_stream.stream_run(
            orders.agent(), "Buy them", conversation_id=CHAT, session_id=SESSION, user_id=USER
        )
    )


def answered(
    orders: Orders, card: dict[str, Any], decisions: dict[str, bool]
) -> list[dict[str, Any]]:
    return frames(
        agent_stream.stream_continue(
            orders.agent(),
            run_id=card["run_id"],
            session_id=SESSION,
            conversation_id=CHAT,
            decisions=decisions,
            user_id=USER,
        )
    )


def calls_on(card: dict[str, Any]) -> list[str]:
    return [asked["tool_call_id"] for asked in card["requirements"]]


def answer_every_card(orders: Orders, approve: Callable[[str], bool]) -> list[list[str]]:
    """Run the turn to its end, answering each card whole; the calls each card carried."""
    cards: list[list[str]] = []
    card = card_of(started(orders))
    while card is not None:
        assert len(cards) < 20, "the run never stopped asking"
        cards.append(calls_on(card))
        card = card_of(answered(orders, card, {call: approve(call) for call in calls_on(card)}))
    return cards


def test_each_card_carries_only_the_calls_still_waiting(tmp_path: Path) -> None:
    orders = Orders([["c1"], ["c2"], ["c3", "c4"], ["c5"]], tmp_path)

    cards = answer_every_card(orders, approve=lambda _call: True)

    assert cards == [["c1"], ["c2"], ["c3", "c4"], ["c5"]]
    assert orders.placed == ["c1", "c2", "c3", "c4", "c5"]


def test_a_rejected_call_is_not_asked_about_again(tmp_path: Path) -> None:
    orders = Orders([["c1"], ["c2"], ["c3"]], tmp_path)

    cards = answer_every_card(orders, approve=lambda call: call != "c1")

    assert cards == [["c1"], ["c2"], ["c3"]]
    assert orders.placed == ["c2", "c3"]


def test_approving_a_decided_call_again_never_places_it_twice(tmp_path: Path) -> None:
    orders = Orders([["c1"], ["c2"]], tmp_path)
    first = card_of(started(orders))
    assert first is not None
    second = card_of(answered(orders, first, {"c1": True}))
    assert second is not None

    finished = answered(orders, second, {"c1": True, "c2": True})
    again = answered(orders, first, {"c1": True})

    assert card_of(finished) is None
    assert [frame["kind"] for frame in again if frame.get("type") == "error"] == ["input"]
    assert orders.placed == ["c1", "c2"]
