"""The SDK guide is read when code is written, not carried by every prompt."""

from __future__ import annotations

import pytest

pytest.importorskip("agno.tools", reason="the agent module needs agno")

from services.agent import builder, prompts  # noqa: E402
from services.agent.tools import (  # noqa: E402
    SURFACE_CHART,
    SURFACE_CHAT,
    SURFACE_VOICE,
    ToolContext,
    build_toolkits,
)
from services.agent.tools.sdk_guide import SdkGuideToolkit  # noqa: E402

REFERENCE_LINE = "from openalgo import ta"


def _tool_names(context: ToolContext, **kwargs) -> set[str]:
    return {
        getattr(tool, "__name__", "")
        for kit in build_toolkits(context, **kwargs)
        for tool in getattr(kit, "tools", ())
    }


@pytest.mark.parametrize("surface", [SURFACE_CHAT, SURFACE_CHART])
def test_a_typed_surface_names_the_guide_tool_and_offers_it(surface):
    prompt = prompts.build_system_prompt(surface=surface)

    assert f"Call `{prompts.SDK_GUIDE_TOOL}`" in prompt
    assert REFERENCE_LINE not in prompt
    assert prompts.SDK_GUIDE_TOOL in _tool_names(ToolContext(api_key="k", surface=surface))


def test_voice_is_neither_taught_the_sdk_nor_offered_its_guide():
    prompt = prompts.build_system_prompt(surface=SURFACE_VOICE)

    assert prompts.OPENALGO_SDK_SECTION.title not in prompt
    assert prompts.SDK_GUIDE_TOOL not in prompt
    assert prompts.SDK_GUIDE_TOOL not in _tool_names(
        ToolContext(api_key="k", surface=SURFACE_VOICE)
    )


def test_an_engine_turn_with_tools_is_offered_the_guide():
    names = _tool_names(
        ToolContext(api_key="k", surface=SURFACE_CHAT), only=builder.ENGINE_TOOLKITS
    )

    assert prompts.SDK_GUIDE_TOOL in names


def test_an_engine_turn_without_tools_carries_the_guide_in_its_prompt():
    prompt = prompts.build_engine_system_prompt()

    assert REFERENCE_LINE in prompt
    assert prompts.SDK_GUIDE_TOOL not in prompt


def test_the_tool_returns_the_whole_guide_as_written():
    guide = SdkGuideToolkit(ToolContext(api_key="k", surface=SURFACE_CHAT)).read_sdk_guide()

    assert guide == prompts.SDK_GUIDE
    assert REFERENCE_LINE in guide and "OPENALGO_API_KEY" in guide
    assert not guide.startswith("<")
