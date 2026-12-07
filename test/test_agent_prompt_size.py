"""Ceilings on what every request carries: the system prompt and the tool definitions.

Each ceiling is the size measured when it was set, in characters, plus 3 to 7
percent, rounded up to a multiple of 500. A change that crosses one either earns
its place, with its measured cost in the pull request and a raised ceiling, or
finds the room elsewhere.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db

from services.agent import builder, prompts, tool_directory
from services.agent import tools as agent_tools
from services.agent.engines import bridge_tools
from services.agent.tools import ToolContext

PROMPT_CEILINGS = {"chat": 26_000, "chart": 19_000, "voice": 27_000}
ENGINE_PROMPT_CEILING = 17_000
ENGINE_PROMPT_WITHOUT_TOOLS_CEILING = 14_500
TOOL_CEILINGS = {"chat": 62_500, "chart": 93_000, "voice": 82_500}
CLAUDE_CODE_TOOLS_CEILING = 20_000
CODEX_TOOLS_CEILING = 58_500


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def chars(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False))


def over(size: int, ceiling: int) -> str:
    return f"{size} characters, over the ceiling of {ceiling} by {size - ceiling}"


@pytest.mark.parametrize("surface", sorted(PROMPT_CEILINGS))
def test_the_system_prompt_of_each_surface_stays_under_its_ceiling(surface: str) -> None:
    size = max(
        len(prompts.build_system_prompt(surface=surface, trading_enabled=t, analyzer_mode=a))
        for t, a in itertools.product((False, True), repeat=2)
    )

    assert size <= PROMPT_CEILINGS[surface], over(size, PROMPT_CEILINGS[surface])


def test_the_engine_prompt_stays_under_its_ceiling() -> None:
    size = max(
        len(
            prompts.build_engine_system_prompt(
                read_tools=True, order_tools=orders, analyzer_mode=analyzer, web=web
            )
        )
        for orders, analyzer, web in itertools.product((False, True), repeat=3)
    )
    without_tools = len(prompts.build_engine_system_prompt())

    assert size <= ENGINE_PROMPT_CEILING, over(size, ENGINE_PROMPT_CEILING)
    assert without_tools <= ENGINE_PROMPT_WITHOUT_TOOLS_CEILING, over(
        without_tools, ENGINE_PROMPT_WITHOUT_TOOLS_CEILING
    )


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("surface", sorted(TOOL_CEILINGS))
def test_the_tool_definitions_of_each_surface_stay_under_their_ceiling(surface: str) -> None:
    context = ToolContext(
        api_key="k",
        conversation_id=7,
        surface=surface,
        trading_enabled=True,
        web_search_enabled=True,
        mcp_enabled=False,
    )
    sent = tool_directory.as_sent(surface, agent_tools.build_toolkits(context))
    functions, _gated = bridge_tools.prepared_functions(sent, approvals=True)
    size = chars([function.to_dict() for function in functions.values()])

    assert size <= TOOL_CEILINGS[surface], over(size, TOOL_CEILINGS[surface])


@pytest.mark.usefixtures("store")
def test_the_bridge_tools_an_engine_is_sent_stay_under_their_ceilings() -> None:
    context = ToolContext(
        api_key="k",
        conversation_id=7,
        trading_enabled=True,
        web_search_enabled=False,
        mcp_enabled=False,
    )
    toolkits = agent_tools.build_toolkits(context, only=builder.ENGINE_TOOLKITS)
    functions, gated = bridge_tools.prepared_functions(toolkits, approvals=True)
    tools = bridge_tools.BridgeTools(functions, (), gated, toolkits)
    deferred = tools.listing(defer=True)
    claude_code = chars(
        [entry for entry in deferred if "_meta" not in entry]
        + [entry["name"] for entry in deferred if "_meta" in entry]
    )
    codex = chars(tools.listing(defer=False))

    assert claude_code <= CLAUDE_CODE_TOOLS_CEILING, over(claude_code, CLAUDE_CODE_TOOLS_CEILING)
    assert codex <= CODEX_TOOLS_CEILING, over(codex, CODEX_TOOLS_CEILING)
