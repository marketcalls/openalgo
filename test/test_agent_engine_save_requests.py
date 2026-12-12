"""An engine saves a strategy, a study or a flow as an API model does: only once the
trader approves its card, which shows everything the save writes."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import wait_until

from services.agent import approval_views
from services.agent.engines import approvals
from services.agent.engines.approvals import RequestKind
from services.agent.frames import EngineRequest
from services.agent.tools import (
    ToolContext,
    agno_available,
    flow_gen,
    openscript_gen,
    strategy_gen,
)

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import StdioMcpClient  # noqa: E402

SOURCE = (
    "import os\n"
    "\n"
    'API_KEY = os.getenv("OPENALGO_API_KEY")\n'
    'HOST = os.getenv("HOST_SERVER")\n'
    "print(API_KEY is not None, HOST)\n"
)
ARGUMENTS = {"filename": "ema_cross", "source": SOURCE, "description": "EMA cross"}


@pytest.fixture(autouse=True)
def fresh_registry(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    approvals.reset_state()
    monkeypatch.setattr(approvals.audit, "record_decision", lambda *_a, **_k: 1)
    yield
    approvals.reset_state()


@pytest.fixture
def kit() -> Callable[[ToolContext], Any]:
    return strategy_gen.StrategyGenToolkit


@pytest.fixture
def mounted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kit: Callable[[ToolContext], Any]
) -> Iterator[tuple[Any, StdioMcpClient]]:
    """The bridge offering the real ``kit`` alone, writing under ``tmp_path``."""
    from services.agent.engines import bridge_host, bridge_tools

    monkeypatch.chdir(tmp_path)

    def tools(context: ToolContext, extras: Any = (), *, approvals: bool = False) -> Any:
        toolkit = kit(context)
        functions, gated = bridge_tools.prepared_functions([toolkit], approvals=approvals)
        return bridge_tools.BridgeTools(functions, extras, gated, [toolkit])

    monkeypatch.setattr(bridge_host, "engine_tools", tools)
    bridge_host.stop()
    session = bridge_host.open_session(
        ToolContext(api_key="k", conversation_id=7, user_id="trader"), ask_trader=True
    )
    session.attach("run-1", "codex")
    client = StdioMcpClient.from_entry(session.mcp_server)
    client.initialize(version="2025-06-18")
    yield session, client
    client.close()
    session.close()
    bridge_host.stop()


def _opened(session: Any) -> EngineRequest:
    frames: list[Any] = []

    def arrived() -> bool:
        frames.extend(session.take_live_frames())
        return bool(frames)

    assert wait_until(arrived, 30)
    (frame,) = frames
    assert isinstance(frame, EngineRequest)
    return frame


def _saved(root: Path) -> list[Path]:
    return sorted((root / strategy_gen.STRATEGIES_DIR).glob("ema_cross_*.py"))


def test_a_save_is_a_confirmation_shown_as_an_api_model_s_card(mounted: Any) -> None:
    session, client = mounted
    assert session.gate(strategy_gen.SAVE_TOOL) is RequestKind.CONFIRMATION

    seq = client.send_request(
        "tools/call", {"name": strategy_gen.SAVE_TOOL, "arguments": ARGUMENTS}
    )
    frame = _opened(session)

    assert frame.kind == "confirmation" and frame.tool == strategy_gen.SAVE_TOOL
    assert frame.summary == "Save the Python strategy ema_cross."
    assert frame.args == approval_views.shown(strategy_gen.SAVE_TOOL, ARGUMENTS)[0]
    assert list(frame.missing) == []
    approvals.answer("run-1", frame.request_id, user_id="trader", allow=False)
    assert client.wait_for(seq, 30)["result"]["isError"] is True


def test_an_approved_save_writes_the_file_and_starts_nothing(mounted: Any, tmp_path: Path) -> None:
    session, client = mounted

    seq = client.send_request(
        "tools/call", {"name": strategy_gen.SAVE_TOOL, "arguments": ARGUMENTS}
    )
    frame = _opened(session)
    assert _saved(tmp_path) == []
    approvals.answer("run-1", frame.request_id, user_id="trader", allow=True)
    result = client.wait_for(seq, 30)["result"]

    assert result["isError"] is False
    assert '"started":false' in result["content"][0]["text"]
    (saved,) = _saved(tmp_path)
    assert saved.read_text(encoding="utf-8") == SOURCE


def test_a_long_source_is_on_the_card_whole(mounted: Any) -> None:
    session, client = mounted
    source = SOURCE + "".join(
        f"# note {line:05d}: the strategy as written\n" for line in range(300)
    )
    assert len(source) > 10_000

    seq = client.send_request(
        "tools/call",
        {"name": strategy_gen.SAVE_TOOL, "arguments": {**ARGUMENTS, "source": source}},
    )
    frame = _opened(session)

    assert frame.args["source"] == source
    assert list(frame.missing) == []
    approvals.answer("run-1", frame.request_id, user_id="trader", allow=False)
    client.wait_for(seq, 30)


def test_a_source_the_card_cannot_show_faithfully_is_refused_without_asking(mounted: Any) -> None:
    session, client = mounted
    hidden = SOURCE + "print('ok')  # \u202eevil\n"

    seq = client.send_request(
        "tools/call",
        {"name": strategy_gen.SAVE_TOOL, "arguments": {**ARGUMENTS, "source": hidden}},
    )
    result = client.wait_for(seq, 30)["result"]

    assert result["isError"] is True
    assert "U+202E on line 6" in result["content"][0]["text"]
    assert session.take_live_frames() == []


OPENSCRIPT_SOURCE = "//@version=1\nindicator('EMA')\nplot(ema(close, 20))\n"


@pytest.mark.parametrize("kit", [openscript_gen.OpenScriptToolkit], ids=["openscript"])
def test_an_openscript_replace_is_shown_as_one_and_replaces_on_approval(
    mounted: Any, tmp_path: Path
) -> None:
    session, client = mounted
    folder = tmp_path / "strategies" / "openscript"
    folder.mkdir(parents=True)
    (folder / "ema.oscript").write_text("plot(close)\n", encoding="utf-8")
    arguments = {"filename": "ema", "source": OPENSCRIPT_SOURCE, "replace": "true"}

    seq = client.send_request(
        "tools/call", {"name": openscript_gen.SAVE_TOOL, "arguments": arguments}
    )
    frame = _opened(session)

    assert frame.summary == "Replace the OpenScript study ema.oscript."
    assert frame.args == approval_views.shown(openscript_gen.SAVE_TOOL, arguments)[0]
    assert frame.args["replace"] is True and frame.args["source"] == OPENSCRIPT_SOURCE
    approvals.answer("run-1", frame.request_id, user_id="trader", allow=True)
    result = client.wait_for(seq, 30)["result"]

    assert result["isError"] is False
    assert (folder / "ema.oscript").read_text(encoding="utf-8") == OPENSCRIPT_SOURCE
    assert (folder / "ema.oscript.bak").read_text(encoding="utf-8") == "plot(close)\n"


@pytest.mark.parametrize("kit", [openscript_gen.OpenScriptToolkit], ids=["openscript"])
def test_an_openscript_save_denied_writes_nothing(mounted: Any, tmp_path: Path) -> None:
    session, client = mounted
    arguments = {"filename": "ema", "source": OPENSCRIPT_SOURCE}

    seq = client.send_request(
        "tools/call", {"name": openscript_gen.SAVE_TOOL, "arguments": arguments}
    )
    frame = _opened(session)

    assert frame.summary == "Save the OpenScript study ema.oscript."
    approvals.answer("run-1", frame.request_id, user_id="trader", allow=False)

    assert client.wait_for(seq, 30)["result"]["isError"] is True
    assert not (tmp_path / "strategies" / "openscript").exists()


FLOW = {
    "name": "ignored",
    "description": "Funds every minute",
    "nodes": [
        {
            "id": "node_1",
            "type": "start",
            "position": {"x": 0, "y": 0},
            "data": {"scheduleType": "interval", "intervalValue": 1, "intervalUnit": "minutes"},
        },
        {
            "id": "node_2",
            "type": "telegramAlert",
            "position": {"x": 0, "y": 120},
            "data": {"message": "Funds checked at {{time}}"},
        },
    ],
    "edges": [{"id": "e1", "source": "node_1", "target": "node_2"}],
}


@pytest.mark.parametrize("kit", [flow_gen.FlowGenToolkit], ids=["flow"])
def test_a_flow_is_shown_as_written_and_imported_on_approval(
    mounted: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, client = mounted
    created: list[tuple[Any, ...]] = []

    def create(name: str, description: str | None, nodes: list[Any], edges: list[Any]) -> int:
        created.append((name, description, nodes, edges))
        return 11

    monkeypatch.setattr(flow_gen.FlowGenToolkit, "_create_workflow", staticmethod(create))
    arguments = {"name": "Funds", "workflow_json": json.dumps(FLOW)}

    seq = client.send_request("tools/call", {"name": flow_gen.SAVE_TOOL, "arguments": arguments})
    frame = _opened(session)

    assert frame.summary == "Save the flow: Funds (imported)."
    assert frame.args["name"] == "Funds (imported)"
    assert json.loads(frame.args["workflow"]) == {
        "description": FLOW["description"],
        "nodes": FLOW["nodes"],
        "edges": FLOW["edges"],
    }
    assert created == []
    approvals.answer("run-1", frame.request_id, user_id="trader", allow=True)
    result = client.wait_for(seq, 30)["result"]

    assert result["isError"] is False and '"is_active":false' in result["content"][0]["text"]
    assert created == [("Funds (imported)", FLOW["description"], FLOW["nodes"], FLOW["edges"])]


@pytest.mark.parametrize("origin", ["routine", "check_back", "watch"])
def test_a_turn_no_one_started_in_the_chat_is_not_offered_the_save(origin: str) -> None:
    from services.agent.engines import bridge_tools

    kit = strategy_gen.StrategyGenToolkit(
        ToolContext(api_key="k", conversation_id=7, turn_origin=origin)
    )
    functions, _gated = bridge_tools.prepared_functions([kit], approvals=True, confirmations=False)

    assert set(functions) == {"list_python_strategies"}
