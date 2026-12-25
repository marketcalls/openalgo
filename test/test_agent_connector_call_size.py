"""How large a connector call may be, and what an earlier large call costs later turns.

A diagram connector draws from one argument holding every element. Excalidraw's
own examples run to about 190 characters an element, so a whole diagram is tens
of thousands of characters: it goes in one call, and a later turn replays the
call with a note in place of the drawing.
"""

from __future__ import annotations

import json

import pytest

from services.agent import litellm_model
from services.agent.mcp import apps
from services.agent.tools import mcp

ELEMENT = {
    "type": "rectangle",
    "id": "box",
    "x": 230,
    "y": 480,
    "width": 200,
    "height": 70,
    "roundness": {"type": 3},
    "backgroundColor": "#fff3bf",
    "label": {"text": "Time Sync\nPTP / GPS clock", "fontSize": 16},
}


def diagram(chars: int) -> dict[str, str]:
    """A ``create_view`` call's arguments of about ``chars`` characters."""
    elements: list[dict] = []
    while len(json.dumps({"elements": json.dumps(elements)})) < chars:
        elements.append({**ELEMENT, "id": f"box{len(elements)}"})
    return {"elements": json.dumps(elements)}


class TestArgumentSize:
    def test_a_30_kb_diagram_goes_in_one_call(self):
        arguments = diagram(30_000)

        assert mcp.parse_arguments(arguments) == arguments
        assert mcp.parse_arguments(json.dumps(arguments)) == arguments

    def test_a_call_past_the_limit_is_told_the_limit_and_how_to_send_it(self):
        arguments = diagram(mcp.MAX_ARGUMENT_CHARS + 1)
        size = len(json.dumps(arguments, ensure_ascii=False))

        with pytest.raises(mcp.ArgumentsRefused) as refused:
            mcp.parse_arguments(arguments)

        assert refused.value.reason == (
            f"they are {size:,} characters, and one call may send at most 200,000."
        )
        assert refused.value.fix == (
            "Send the work in parts the tool can take one at a time, each under the limit."
        )

    def test_any_call_that_is_sent_fits_in_the_view_kept_for_it(self):
        assert mcp.MAX_ARGUMENT_CHARS * 4 < apps.MAX_VIEW_DATA_BYTES

    def test_an_approval_card_shows_a_bounded_part_of_arguments_it_cannot_send(self):
        raw = "{" + "x" * (mcp.MAX_ARGUMENT_CHARS + 10)

        shown, missing = mcp.approval_arguments({"server": "s", "tool": "t", "arguments": raw})

        assert missing == ["arguments"]
        assert shown["arguments"] == raw[: mcp.MAX_REFUSED_SHOWN_CHARS]


class TestReplayedCalls:
    def messages(self, arguments: str):
        from agno.models.message import Message

        call = {
            "id": "call_1",
            "type": "function",
            "function": {"name": "call_mcp_tool", "arguments": arguments},
        }
        return [
            Message(role="assistant", content="", tool_calls=[call], from_history=True),
            Message(role="assistant", content="", tool_calls=[call]),
        ]

    def test_an_earlier_long_call_is_replayed_with_a_note_in_place_of_its_arguments(self):
        arguments = json.dumps({"server": "excalidraw", "arguments": diagram(30_000)})
        earlier, now = self.messages(arguments)

        replayed, current = litellm_model.without_long_earlier_arguments([earlier, now])

        assert json.loads(replayed.tool_calls[0]["function"]["arguments"]) == {
            "note": f"This earlier call sent {len(arguments):,} characters of arguments, "
            "not repeated here. Its result says what it did."
        }
        assert replayed.tool_calls[0]["id"] == "call_1"
        assert current is now
        assert earlier.tool_calls[0]["function"]["arguments"] == arguments

    def test_an_earlier_short_call_is_replayed_as_it_was(self):
        earlier, _now = self.messages(json.dumps({"server": "excalidraw", "tool": "read_me"}))

        assert litellm_model.without_long_earlier_arguments([earlier]) == [earlier]

    def test_the_provider_is_sent_the_note_not_the_drawing(self):
        arguments = json.dumps({"arguments": diagram(30_000)})
        model = litellm_model.model_class()(id="gpt-4o-mini")

        formatted = json.dumps(model._format_messages(self.messages(arguments)))

        assert formatted.count("This earlier call sent") == 1
        assert len(formatted) < 2 * len(arguments)
