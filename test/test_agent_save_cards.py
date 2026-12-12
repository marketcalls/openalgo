"""A save's card shows everything the save writes, whole, on an API turn.

What a card cannot show faithfully it names in its own words and lists as
missing, which keeps Approve off; and the saves refuse what a card cannot show.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from services.agent import approval_views, stream
from services.agent.tools import ToolContext, agno_available

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

LONG_SOURCE = "".join(
    f"value_{line} = {line}  # line {line:05d} of the source\n" for line in range(260)
)
#: A right-to-left override, which shows the text after it reversed.
RLO = "\u202e"


def card(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """The confirm frame's entry for one paused call of ``tool`` on an API turn."""
    execution = SimpleNamespace(
        tool_name=tool, tool_args=args, tool_call_id="call-1", requires_confirmation=True
    )
    event = SimpleNamespace(requirements=[SimpleNamespace(id="req-1", tool_execution=execution)])
    (payload,) = stream._requirement_payloads(event)
    return payload


def flow_json(message: str = "Funds checked", **data: Any) -> str:
    return json.dumps(
        {
            "name": "ignored",
            "nodes": [
                {
                    "id": "node_1",
                    "type": "start",
                    "position": {"x": 0, "y": 0},
                    "data": {
                        "scheduleType": "interval",
                        "intervalValue": 1,
                        "intervalUnit": "minutes",
                    },
                },
                {
                    "id": "node_2",
                    "type": "telegramAlert",
                    "position": {"x": 0, "y": 120},
                    "data": {"message": message, **data},
                },
            ],
            "edges": [{"id": "e1", "source": "node_1", "target": "node_2"}],
        }
    )


class TestTheCard:
    def test_a_long_strategy_source_is_shown_whole(self) -> None:
        assert len(LONG_SOURCE) > 10_000

        shown = card(
            "save_python_strategy",
            {"filename": "ema_cross", "source": LONG_SOURCE, "description": "EMA cross"},
        )

        assert shown["args"]["source"] == LONG_SOURCE
        assert shown["args"]["hidden"] == [] and shown["missing"] == []

    def test_a_long_openscript_source_is_shown_whole_as_it_is_written(self) -> None:
        from services.agent.tools.openscript_gen import written_source

        sent = f"```\n{LONG_SOURCE}```"

        shown = card("save_openscript", {"filename": "ema", "source": sent})

        assert shown["args"]["source"] == written_source(sent) == LONG_SOURCE.rstrip("\n")
        assert shown["args"]["filename"] == "ema.oscript"
        assert shown["missing"] == []

    def test_a_long_flow_is_shown_whole_as_it_is_written(self) -> None:
        shown = card("save_flow", {"name": "Funds", "workflow_json": flow_json(LONG_SOURCE)})

        written = json.loads(shown["args"]["workflow"])
        assert shown["args"]["name"] == "Funds (imported)"
        assert written["nodes"][1]["data"]["message"] == LONG_SOURCE
        assert shown["missing"] == []

    def test_a_key_shaped_value_in_a_strategy_is_shown_as_written(self) -> None:
        source = 'KEY = "sk-abcdefghijklmnopqrstuvwxyz"\n'

        shown = card("save_python_strategy", {"filename": "x", "source": source})

        assert shown["args"]["source"] == source

    @pytest.mark.parametrize("tool", ["save_python_strategy", "save_openscript"])
    def test_a_reordering_character_is_written_out_named_and_keeps_approve_off(
        self, tool: str
    ) -> None:
        shown = card(tool, {"filename": "x", "source": f"a = 1\nb = 2 {RLO}# hidden\n"})

        assert shown["args"]["source"] == "a = 1\nb = 2 <U+202E># hidden\n"
        assert shown["missing"] == ["source"]
        (sentence,) = shown["args"]["hidden"]
        assert "U+202E on line 2" in sentence and "refuses" in sentence

    def test_a_source_past_what_a_save_takes_is_not_shown_and_keeps_approve_off(self) -> None:
        shown = card("save_python_strategy", {"filename": "x", "source": "#" * 200_001})

        assert shown["args"]["source"] == ""
        assert shown["missing"] == ["source"]
        assert "200,001 characters, over the 200,000" in shown["args"]["hidden"][0]

    @pytest.mark.parametrize(
        ("sent", "replace"), [(True, True), ("true", True), ("yes", True), (1, True), ("no", False)]
    )
    def test_replace_is_read_as_the_tool_reads_it(self, sent: Any, replace: bool) -> None:
        shown = card(
            "save_openscript", {"filename": "x", "source": "plot(close)\n", "replace": sent}
        )

        assert shown["args"]["replace"] is replace and shown["missing"] == []

    def test_a_replace_the_tool_cannot_read_keeps_approve_off(self) -> None:
        shown = card(
            "save_openscript", {"filename": "x", "source": "plot(close)\n", "replace": "maybe"}
        )

        assert shown["missing"] == ["replace"]

    def test_a_flow_that_writes_out_a_credential_keeps_approve_off(self) -> None:
        headers = json.dumps({"Authorization": "Basic dXNlcjpwYXNz"})

        shown = card("save_flow", {"name": "Hook", "workflow_json": flow_json(headers=headers)})

        assert shown["missing"] == ["workflow"]
        assert "nodes[1].data.headers.Authorization" in shown["args"]["hidden"][0]
        assert "Basic dXNlcjpwYXNz" in shown["args"]["workflow"]

    def test_a_flow_with_a_placeholder_for_its_credential_can_be_approved(self) -> None:
        headers = json.dumps({"Authorization": "Bearer {{api_token}}"})

        shown = card("save_flow", {"name": "Hook", "workflow_json": flow_json(headers=headers)})

        assert shown["missing"] == [] and shown["args"]["hidden"] == []

    def test_a_flow_that_is_not_a_json_object_is_shown_as_sent(self) -> None:
        shown = card("save_flow", {"name": "Hook", "workflow_json": "[1, 2]"})

        assert shown["args"]["workflow"] == "[1, 2]"
        assert shown["missing"] == ["workflow"]


def strategy_kit() -> Any:
    from services.agent.tools.strategy_gen import StrategyGenToolkit

    return StrategyGenToolkit(ToolContext(api_key="k", conversation_id=0))


def openscript_kit() -> Any:
    from services.agent.tools.openscript_gen import OpenScriptToolkit

    return OpenScriptToolkit(ToolContext(api_key="k", conversation_id=0))


def flow_kit() -> Any:
    from services.agent.tools.flow_gen import FlowGenToolkit

    return FlowGenToolkit(ToolContext(api_key="k", conversation_id=0))


class TestTheSaves:
    def test_a_strategy_with_a_reordering_character_is_refused(self) -> None:
        from agno.exceptions import RetryAgentRun

        with pytest.raises(RetryAgentRun, match="reorders how text reads \\(U\\+202E on line 1\\)"):
            strategy_kit().save_python_strategy("x", f"import os{RLO}\n")

    def test_an_openscript_source_with_a_reordering_character_is_refused(self) -> None:
        from agno.exceptions import RetryAgentRun

        with pytest.raises(RetryAgentRun, match="reorders how text reads"):
            openscript_kit().save_openscript("x", f"plot(close){RLO}\n")

    @pytest.mark.parametrize("where", ["name", "workflow"])
    def test_a_flow_with_a_reordering_character_is_refused(self, where: str) -> None:
        from agno.exceptions import RetryAgentRun

        name = f"Funds{RLO}" if where == "name" else "Funds"
        workflow = flow_json(f"Funds {RLO}checked" if where == "workflow" else "Funds checked")

        with pytest.raises(RetryAgentRun, match="reorders how text reads"):
            flow_kit().save_flow(name, workflow)

    @pytest.mark.parametrize(
        "data",
        [
            {"headers": json.dumps({"Authorization": "Basic dXNlcjpwYXNz"})},
            {"headers": json.dumps({"X-Api-Key": "abc123"})},
            {"body": "token sk-abcdefghijklmnopqrstuvwx"},
        ],
        ids=["authorization", "api-key-header", "key-shaped"],
    )
    def test_a_flow_that_writes_out_a_credential_is_refused(self, data: dict[str, str]) -> None:
        from agno.exceptions import RetryAgentRun

        with pytest.raises(RetryAgentRun, match="writes out a password, key or token"):
            flow_kit().save_flow("Hook", flow_json(**data))

    def test_a_flow_sent_as_an_object_past_the_cap_is_refused(self) -> None:
        from agno.exceptions import RetryAgentRun

        from services.agent.tools import flow_gen

        workflow = json.loads(flow_json("x" * (flow_gen.MAX_JSON_CHARS + 1)))

        with pytest.raises(RetryAgentRun, match="over the 400000 limit"):
            flow_kit().save_flow("Funds", workflow)

    def test_the_card_and_the_save_agree_on_what_a_flow_writes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent.tools import flow_gen

        written: list[dict[str, Any]] = []

        def create(name: str, description: str | None, nodes: list[Any], edges: list[Any]) -> int:
            written.append(
                {"name": name, "description": description, "nodes": nodes, "edges": edges}
            )
            return 7

        monkeypatch.setattr(flow_gen.FlowGenToolkit, "_create_workflow", staticmethod(create))
        monkeypatch.setattr(flow_gen.FlowGenToolkit, "audited", _no_audit, raising=True)
        args = {"name": "Funds", "workflow_json": flow_json()}
        shown, missing = approval_views.shown("save_flow", args)

        flow_kit().save_flow(**args)

        (row,) = written
        assert missing == [] and shown["name"] == row["name"]
        assert json.loads(shown["workflow"]) == {
            "description": row["description"],
            "nodes": row["nodes"],
            "edges": row["edges"],
        }


class _Audit:
    def record(self, **_row: Any) -> None:
        return None


def _no_audit(_self: Any, _tool: str, _args: Any) -> Any:
    from contextlib import nullcontext

    return nullcontext(_Audit())
