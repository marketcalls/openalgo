"""An engine saves a strategy as an API model does: only once the trader approves its card."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import wait_until

from services.agent import approval_views
from services.agent.engines import approvals
from services.agent.engines.approvals import RequestKind
from services.agent.frames import EngineRequest
from services.agent.tools import ToolContext, agno_available, strategy_gen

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
def mounted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[tuple[Any, StdioMcpClient]]:
    """The bridge offering the real strategy toolkit alone, writing under ``tmp_path``."""
    from services.agent.engines import bridge_host, bridge_tools

    monkeypatch.chdir(tmp_path)

    def tools(context: ToolContext, extras: Any = (), *, approvals: bool = False) -> Any:
        kit = strategy_gen.StrategyGenToolkit(context)
        functions, gated = bridge_tools.prepared_functions([kit], approvals=approvals)
        return bridge_tools.BridgeTools(functions, extras, gated, [kit])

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


@pytest.mark.parametrize("origin", ["routine", "check_back", "watch"])
def test_a_turn_no_one_started_in_the_chat_is_not_offered_the_save(origin: str) -> None:
    from services.agent.engines import bridge_tools

    kit = strategy_gen.StrategyGenToolkit(
        ToolContext(api_key="k", conversation_id=7, turn_origin=origin)
    )
    functions, _gated = bridge_tools.prepared_functions([kit], approvals=True, confirmations=False)

    assert set(functions) == {"list_python_strategies"}
