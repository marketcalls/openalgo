"""``ask_trader``: questions shown as a card, ending the turn."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest

from services.agent import viz_sink
from services.agent.engines import bridge_tools
from services.agent.frames import Question
from services.agent.tools import (
    SURFACE_CHART,
    SURFACE_CHAT,
    SURFACE_VOICE,
    ToolContext,
    agno_available,
    select_specs,
)
from services.agent.tools.ask import (
    ASK_TOOL,
    ASKED,
    MAX_LABEL_CHARS,
    MAX_OPTIONS,
    MAX_QUESTIONS,
    QUESTION_ID_PREFIX,
    parse_questions,
)

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")


def question(text: str = "Which expiry?", **fields: Any) -> dict[str, Any]:
    return {"question": text, **fields}


class TestParse:
    def test_options_keep_their_descriptions_and_a_bare_string_is_a_label(self):
        parsed = parse_questions(
            [
                question(
                    header="Expiry",
                    options=["Weekly", {"label": "Monthly", "description": "The last Thursday"}],
                )
            ]
        )

        assert parsed == [
            {
                "question": "Which expiry?",
                "header": "Expiry",
                "options": [
                    {"label": "Weekly"},
                    {"label": "Monthly", "description": "The last Thursday"},
                ],
            }
        ]

    def test_a_repeated_label_or_an_option_without_one_is_dropped(self):
        parsed = parse_questions(
            [question(options=["Weekly", "Weekly", {"description": "no label"}, 3, " "])]
        )

        assert parsed[0]["options"] == [{"label": "Weekly"}]

    def test_several_picks_are_asked_for_in_either_spelling(self):
        camel, snake = parse_questions(
            [question(multiSelect=True, options=["A"]), question("Size?", multi_select=True)]
        )

        assert camel["multiSelect"] is True and snake["multiSelect"] is True
        assert "multiSelect" not in parse_questions([question(multiSelect="yes")])[0]

    def test_questions_options_and_labels_are_capped(self):
        many = [question(f"Q{index}?", options=[f"O{n}" for n in range(20)]) for index in range(9)]
        many[0]["options"][0] = "x" * (MAX_LABEL_CHARS + 50)

        parsed = parse_questions(many)

        assert len(parsed) == MAX_QUESTIONS
        assert len(parsed[0]["options"]) == MAX_OPTIONS
        assert len(parsed[0]["options"][0]["label"]) == MAX_LABEL_CHARS

    def test_the_list_may_arrive_as_json_or_wrapped_in_its_argument(self):
        listed = [question(options=["Weekly"])]

        assert parse_questions(json.dumps(listed)) == parse_questions(listed)
        assert parse_questions({"questions": listed}) == parse_questions(listed)

    def test_nothing_answerable_parses_to_nothing(self):
        assert parse_questions([question("  "), {"header": "x"}, "Which?"]) == []
        assert parse_questions("not json") == []
        assert parse_questions(None) == []


class TestOffered:
    def test_the_typed_chats_are_offered_the_toolkit_and_voice_is_not(self):
        def keys(surface: str) -> set[str]:
            return {spec.key for spec in select_specs(ToolContext(api_key="k", surface=surface))}

        assert "ask" in keys(SURFACE_CHAT)
        assert "ask" in keys(SURFACE_CHART)
        assert "ask" not in keys(SURFACE_VOICE)

    def test_an_engine_is_sent_it_whole(self):
        assert ASK_TOOL in bridge_tools.ALWAYS_LOADED


def toolkit(sink: list | None):
    from services.agent.tools.ask import AskToolkit

    extras = {} if sink is None else {viz_sink.SINK_KEY: sink}
    return AskToolkit(ToolContext(api_key="k", surface=SURFACE_CHAT, extras=extras))


@requires_agno
class TestTool:
    def test_it_is_not_named_ask_user_which_agno_pauses_for_its_own_tool(self):
        assert ASK_TOOL != "ask_user"
        assert list(toolkit(viz_sink.new_sink()).functions) == [ASK_TOOL]

    def test_the_turn_stops_after_the_call_and_the_schema_is_given_whole(self):
        function = toolkit(viz_sink.new_sink()).functions[ASK_TOOL]

        assert function.stop_after_tool_call is True
        items = function.parameters["properties"]["questions"]["items"]
        assert items["required"] == ["question"]
        assert items["properties"]["options"]["items"]["required"] == ["label"]

    def test_the_questions_go_to_the_page_and_the_model_is_told_to_stop(self):
        sink = viz_sink.new_sink()

        result = toolkit(sink).ask_trader([question(options=["Weekly", "Monthly"])])

        assert ASKED in result
        (frame,) = viz_sink.drain(sink)
        assert isinstance(frame, Question)
        assert frame.id.startswith(QUESTION_ID_PREFIX)
        assert frame.to_dict()["questions"] == (
            {"question": "Which expiry?", "options": [{"label": "Weekly"}, {"label": "Monthly"}]},
        )

    def test_a_call_with_no_question_is_refused_and_shows_nothing(self):
        from agno.exceptions import RetryAgentRun

        sink = viz_sink.new_sink()

        with pytest.raises(RetryAgentRun, match="questions"):
            toolkit(sink).ask_trader([{"header": "Expiry"}])
        assert viz_sink.drain(sink) == []

    def test_without_a_sink_the_model_is_told_nothing_was_shown(self):
        assert ASKED not in toolkit(None).ask_trader([question()])


def scripted_model(calls: list[str]):
    from agno.models.base import Model
    from agno.models.response import ModelResponse

    asked = {
        "id": "call_1",
        "type": "function",
        "function": {
            "name": ASK_TOOL,
            "arguments": json.dumps({"questions": [question(options=["Weekly"])]}),
        },
    }

    @dataclass
    class Scripted(Model):
        id: str = "scripted"
        name: str = "Scripted"
        provider: str = "Scripted"

        def reply(self) -> Any:
            calls.append("request")
            if len(calls) == 1:
                return ModelResponse(role="assistant", tool_calls=[asked])
            return ModelResponse(role="assistant", content="written after the question")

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


@requires_agno
def test_a_run_ends_with_the_question_and_asks_the_model_nothing_more():
    from agno.agent import Agent

    calls: list[str] = []
    sink = viz_sink.new_sink()
    agent = Agent(model=scripted_model(calls), tools=[toolkit(sink)])

    events = [
        type(event).__name__
        for event in agent.run("Sell my straddle", stream=True, stream_events=True)
    ]

    assert calls == ["request"]
    assert "RunPausedEvent" not in events and events[-1] == "RunCompletedEvent"
    assert [frame.FRAME_TYPE for frame in viz_sink.drain(sink)] == [Question.FRAME_TYPE]


def test_a_reloaded_answer_keeps_its_questions():
    import blueprints.agent as agent_routes

    recorder = agent_routes._TurnRecorder()
    asked = Question(id="q_1", questions=({"question": "Which expiry?", "options": []},)).to_dict()

    recorder.observe({"type": "token", "delta": "Before I place it:"})
    recorder.observe(asked)

    assert asked in recorder.sidecar()
    assert recorder.has_content()
