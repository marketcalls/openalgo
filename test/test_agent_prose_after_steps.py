"""The answer reads as sentences where the model wrote around a tool call.

A model may end a sentence, call a tool, and start the next sentence with no
space. The stored answer, its copy and a chat app's message put a paragraph
break there; prose that already has a space or a break is kept as it came.
"""

from __future__ import annotations

from blueprints.agent import _TurnRecorder
from services.agent import chat_bridge

BEFORE = "Let me verify the NSE specifics first, so the drawing isn't built on guesses."
AFTER = "I've drawn the NSE HFT ecosystem in Excalidraw."


def frames(first: str = BEFORE, then: str = AFTER) -> list[dict]:
    return [
        {"type": "token", "delta": first},
        {"type": "tool_start", "id": "t1", "name": "web_search", "args": {}},
        {"type": "tool_end", "id": "t1", "name": "web_search", "ok": True},
        {"type": "tool_start", "id": "t2", "name": "call_mcp_tool", "args": {}},
        {"type": "tool_end", "id": "t2", "name": "call_mcp_tool", "ok": True},
        {"type": "token", "delta": then[:4]},
        {"type": "token", "delta": then[4:]},
    ]


def recorded(sent: list[dict]) -> _TurnRecorder:
    turn = _TurnRecorder()
    for frame in sent:
        turn.observe(frame)
    return turn


class TestStoredAnswer:
    def test_prose_on_either_side_of_a_step_is_two_paragraphs(self):
        turn = recorded(frames())

        assert turn.content() == f"{BEFORE}\n\n{AFTER}"
        assert [tool["at"] for tool in turn.tools] == [len(BEFORE), len(BEFORE)]

    def test_prose_that_already_has_a_space_or_a_break_is_kept(self):
        assert recorded(frames(then=" " + AFTER)).content() == f"{BEFORE} {AFTER}"
        assert recorded(frames(first=BEFORE + "\n")).content() == f"{BEFORE}\n{AFTER}"

    def test_a_turn_that_opens_with_a_step_has_no_break_before_its_prose(self):
        assert recorded(frames()[1:]).content() == AFTER

    def test_prose_with_no_step_between_is_joined_as_it_came(self):
        turn = recorded([{"type": "token", "delta": "guesses."}, {"type": "token", "delta": "I"}])

        assert turn.content() == "guesses.I"


class TestChatApps:
    def test_a_chat_app_reads_the_same_paragraphs(self):
        class Quiet:
            def say(self, text: str) -> None:
                raise AssertionError(text)

        turn = chat_bridge.Turn(user_id="u", conversation_id=1, trading=False)

        reading = chat_bridge.read(frames(), Quiet(), turn)  # type: ignore[arg-type]

        assert reading.answer() == f"{BEFORE}\n\n{AFTER}"


def test_the_join_rule():
    from services.agent.frames import prose_after_step

    assert prose_after_step("guesses.", "I've") == "\n\nI've"
    assert prose_after_step("", "I've") == "I've"
    assert prose_after_step("guesses.", " I've") == " I've"
