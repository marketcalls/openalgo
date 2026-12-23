"""Ceilings on what every request carries: the system prompt and the tool definitions.

Each ceiling is the size measured when it was set, in characters, plus 3 to 7
percent, rounded up to a multiple of 500; the Claude Code listing's is its size
plus 3 percent exactly. A change that crosses one either earns its place, with
its measured cost in the pull request and a raised ceiling, or finds the room
elsewhere.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db

from services.agent import builder, prompts, switches, tool_directory
from services.agent import settings as agent_settings
from services.agent import tools as agent_tools
from services.agent.engines import bridge_host, bridge_tools
from services.agent.engines.claude import SPEC as CLAUDE_SPEC
from services.agent.tools import ToolContext
from services.agent.web_prompt import web_prompt_section

#: Raised by the view core every surface carries (``prompts.OPENUI_CORE``, about
#: 2,300 characters with its routing lines): a first view is drawn right without
#: a guide, and a dashboard is the root it reaches for.
PROMPT_CEILINGS = {"chat": 20_000, "chart": 22_000, "voice": 21_000}
#: A run with every switch its surface can have off at once names each one: on the
#: chat surface, a chat app's turn of a bot with its orders, account tools and
#: connectors off while the platform's trading and connectors are off too.
EVERY_SWITCH_OFF_CEILINGS = {"chat": 20_500, "chart": 22_000, "voice": 21_000}
ENGINE_PROMPT_CEILINGS = {"chat": 21_000, "chart": 23_000}
ENGINE_PROMPT_WITHOUT_TOOLS_CEILING = 14_500
TOOL_CEILINGS = {"chat": 72_500, "chart": 80_500, "voice": 82_500}
#: The Claude Code listing measures 224 characters more on Python 3.12 and 3.13 than
#: on 3.14 (the same tools, their schemas built by agno from each signature), so
#: its ceilings are set from the larger size.
CLAUDE_CODE_TOOLS_CEILING = 35_042
CODEX_TOOLS_CEILING = 92_000
CLAUDE_CODE_TOOLS_CEILINGS = {"chat": CLAUDE_CODE_TOOLS_CEILING, "chart": 31_964}
CODEX_TOOLS_CEILINGS = {"chat": CODEX_TOOLS_CEILING, "chart": 102_500}
#: The view guide ``read_ui_guide`` answers, read only before a view is drawn.
OPENUI_GUIDE_CEILING = 44_000


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def chars(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False))


def over(size: int, ceiling: int) -> str:
    return f"{size} characters, over the ceiling of {ceiling} by {size - ceiling}"


#: Every switch that can be off on a surface at once: a chat app's own on the chat
#: surface, where its turns run, the voice one on voice, where no command runs, and
#: on the chart the platform's and the built-in bot's commands, because the /trading
#: panel always runs the built-in bot. A bot's commands are off by one switch at a
#: time: their switch or, in a container, the chat's own level or the bot's; the
#: chat's is the longest to name.
SWITCHES_OFF = {
    "chat": frozenset(switches.Switch)
    - {
        switches.Switch.VOICE_TRADING,
        switches.Switch.BOT_COMMANDS,
        switches.Switch.BOT_COMMAND_LEVEL,
    },
    "chart": frozenset(
        {switches.Switch.TRADING, switches.Switch.CONNECTORS, switches.Switch.BOT_COMMANDS}
    ),
    "voice": frozenset(switches.Switch)
    - {switches.Switch.CHAT_APP_TRADING, *switches.COMMAND_SWITCHES},
}
#: What a run has off by default: the platform's trading, and its bot's commands
#: where commands run.
DEFAULT_OFF = {
    "chat": {switches.Switch.TRADING, switches.Switch.BOT_COMMANDS},
    "chart": {switches.Switch.TRADING, switches.Switch.BOT_COMMANDS},
    "voice": {switches.Switch.TRADING},
}


def switches_off(surface: str, every: bool) -> dict[str, Any]:
    """A run told which switches are off: the platform's trading and its bot's commands, as
    runs are by default, or every switch the surface can have off at once."""
    off = SWITCHES_OFF[surface] if every else DEFAULT_OFF[surface]
    ordered = [switch for switch in switches.Switch if switch in off]
    lines = switches.prompt_lines(ordered, 7, card=surface != "voice")
    return {"trading_enabled": False, "switch_lines": lines, "orders_named": True}


@pytest.mark.parametrize("surface", sorted(PROMPT_CEILINGS))
def test_the_system_prompt_of_each_surface_stays_under_its_ceiling(surface: str) -> None:
    variants: list[dict[str, Any]] = [{"trading_enabled": t} for t in (False, True)]
    variants.append(switches_off(surface, every=False))
    size = max(
        len(prompts.build_system_prompt(surface=surface, analyzer_mode=a, **variant))
        for variant, a in itertools.product(variants, (False, True))
    )
    every_off = max(
        len(prompts.build_system_prompt(surface=surface, analyzer_mode=a, **variant))
        for variant, a in itertools.product([switches_off(surface, every=True)], (False, True))
    )

    assert size <= PROMPT_CEILINGS[surface], over(size, PROMPT_CEILINGS[surface])
    assert every_off <= EVERY_SWITCH_OFF_CEILINGS[surface], over(
        every_off, EVERY_SWITCH_OFF_CEILINGS[surface]
    )


@pytest.mark.parametrize("surface", sorted(ENGINE_PROMPT_CEILINGS))
def test_the_engine_prompt_stays_under_its_ceiling(surface: str) -> None:
    variants: list[dict[str, Any]] = [{"order_tools": True}, {"order_tools": False}]
    for every in (False, True):
        told = switches_off(surface, every)
        told.pop("trading_enabled")
        variants.append(told)
    missing = CLAUDE_SPEC.confinement.missing_tools
    assert missing is not None
    prefixes = ("", missing.prefix.format(server=bridge_host.bridge_name(1)))
    own_web = web_prompt_section(
        agent_settings.DEFAULT_WEBSEARCH_PREFERRED_SOURCES, own_web_tools=True
    )
    assert own_web is not None
    size = max(
        len(
            prompts.build_engine_system_prompt(
                surface=surface,
                read_tools=True,
                analyzer_mode=analyzer,
                web=web,
                tool_prefix=prefix,
                extra_sections=(own_web,) if web else (),
                **variant,
            )
        )
        for variant, analyzer, web, prefix in itertools.product(
            variants, (False, True), (False, True), prefixes
        )
    )
    without_tools = len(prompts.build_engine_system_prompt())

    assert size <= ENGINE_PROMPT_CEILINGS[surface], over(size, ENGINE_PROMPT_CEILINGS[surface])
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
    toolkits = agent_tools.build_toolkits(context)
    guide = bridge_tools.guide_toolkit(context, toolkits)
    sent = tool_directory.as_sent(surface, [*toolkits, guide] if guide is not None else toolkits)
    functions, _gated = bridge_tools.prepared_functions(sent, approvals=True)
    size = chars([function.to_dict() for function in functions.values()])

    assert size <= TOOL_CEILINGS[surface], over(size, TOOL_CEILINGS[surface])


#: Sentences a tool's description keeps however it is trimmed: each is what
#: stops the model claiming a save ran, or drawing what never traded.
SAFETY_SENTENCES = {
    "save_python_strategy": ("This tool WRITES A FILE AND STOPS. It does not start the strategy",),
    "save_openscript": (
        "nothing compiles it here",
        "Never say it compiled or is running.",
    ),
    "save_flow": ("this tool cannot activate a workflow and cannot execute one.",),
    "plot_combined_premium": ("never ask for or describe a combined candle.",),
    "plot_payoff": (
        "Every number on the curve is fetched here; you supply only which contracts, which "
        "side and how many.",
    ),
    "routine_code": (
        "The trader approves this call with the code shown before anything is saved.",
    ),
}
#: The same promises in the toolkit descriptions the bot setup lists.
SPEC_SENTENCES = {
    "strategy_gen": "Never starts it.",
    "openscript_gen": "Never compiles or runs it.",
    "flow_gen": "import a valid one as an inactive workflow.",
    "backtest": "Never places an order.",
}


@pytest.mark.usefixtures("store")
def test_the_safety_sentences_stay_in_the_tool_descriptions() -> None:
    """Every tool whole, as it is listed or as describe_tools answers it."""
    context = ToolContext(
        api_key="k", conversation_id=7, trading_enabled=True, web_search_enabled=True
    )
    functions, _gated = bridge_tools.prepared_functions(
        agent_tools.build_toolkits(context), approvals=True
    )
    engine = bridge_tools.tools_of(
        agent_tools.build_toolkits(context, only=agent_tools.engine_keys()), approvals=True
    ).listing(defer=False)
    described = {
        "api": {name: function.to_dict()["description"] for name, function in functions.items()},
        "engine": {entry["name"]: entry["description"] for entry in engine},
    }

    for where, descriptions in described.items():
        for tool, sentences in SAFETY_SENTENCES.items():
            text = " ".join(descriptions[tool].split())
            for sentence in sentences:
                assert sentence in text, f"{where} {tool} lost: {sentence}"
    specs = {spec.key: spec.description for spec in agent_tools.TOOLKITS}
    for key, sentence in SPEC_SENTENCES.items():
        assert sentence in " ".join(specs[key].split()), f"{key} lost: {sentence}"


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("surface", sorted(CLAUDE_CODE_TOOLS_CEILINGS))
def test_the_bridge_tools_an_engine_is_sent_stay_under_their_ceilings(surface: str) -> None:
    context = ToolContext(
        api_key="k",
        conversation_id=7,
        surface=surface,
        trading_enabled=True,
        web_search_enabled=False,
        mcp_enabled=False,
    )
    toolkits = agent_tools.build_toolkits(context, only=agent_tools.engine_keys())
    tools = bridge_tools.tools_of(toolkits, approvals=True)
    deferred = tools.listing(defer=True, surface=surface)
    claude_code = chars(
        [entry for entry in deferred if "_meta" not in entry]
        + [entry["name"] for entry in deferred if "_meta" in entry]
    )
    codex = chars(tools.listing(defer=False))

    claude_code_ceiling = CLAUDE_CODE_TOOLS_CEILINGS[surface]
    assert claude_code <= claude_code_ceiling, over(claude_code, claude_code_ceiling)
    assert codex <= CODEX_TOOLS_CEILINGS[surface], over(codex, CODEX_TOOLS_CEILINGS[surface])


def test_the_view_guide_stays_under_its_ceiling_and_out_of_every_prompt() -> None:
    guide = prompts.UI_GUIDES["openui"]

    assert len(guide) <= OPENUI_GUIDE_CEILING, over(len(guide), OPENUI_GUIDE_CEILING)
    for surface in PROMPT_CEILINGS:
        assert "## Component Signatures" not in prompts.build_system_prompt(surface=surface)
    assert "## Component Signatures" not in prompts.build_engine_system_prompt(read_tools=True)


#: The view core every prompt carries in place of a pointer to the guide: the
#: roots, the signatures a first view needs, the chooser rules and one example.
OPENUI_CORE_CEILING = 3_500
#: Budgets the core must survive: the default and one too small for the rest.
TRIMMED_BUDGETS = (builder.DEFAULT_MAX_PROMPT_CHARS, 2_000)


@pytest.mark.parametrize("surface", ["chat", "chart", "voice"])
def test_the_view_core_is_in_every_api_and_voice_prompt_and_survives_the_trim(
    surface: str,
) -> None:
    core = prompts.OPENUI_CORE

    assert 2_000 < len(core) <= OPENUI_CORE_CEILING, over(len(core), OPENUI_CORE_CEILING)
    assert core in prompts.build_system_prompt(surface=surface)
    for budget in TRIMMED_BUDGETS:
        assert core in prompts.build_system_prompt(surface=surface, max_chars=budget), budget


@pytest.mark.parametrize("surface", ["chat", "chart"])
def test_the_view_core_is_in_every_engine_prompt(surface: str) -> None:
    missing = CLAUDE_SPEC.confinement.missing_tools
    assert missing is not None
    prefix = missing.prefix.format(server=bridge_host.bridge_name(1))

    for tool_prefix in ("", prefix):
        prompt = prompts.build_engine_system_prompt(
            surface=surface, read_tools=True, tool_prefix=tool_prefix
        )
        assert prompts.tools_in_full(prompts.OPENUI_CORE, tool_prefix) in prompt


#: The dashboard guide ``read_ui_guide`` answers for topic dashboard: the 45
#: dashboard components' signatures and chooser notes, read only before a
#: dashboard is drawn.
DASHBOARD_GUIDE_CEILING = 48_000


def test_the_dashboard_guide_stays_under_its_ceiling_and_out_of_every_prompt() -> None:
    guide = prompts.UI_GUIDES["dashboard"]

    assert "## Component Signatures" in guide
    assert len(guide) <= DASHBOARD_GUIDE_CEILING, over(len(guide), DASHBOARD_GUIDE_CEILING)
    for surface in PROMPT_CEILINGS:
        assert "Cohorts(cohorts: string[]" not in prompts.build_system_prompt(surface=surface)
    assert "Cohorts(cohorts: string[]" not in prompts.build_engine_system_prompt(read_tools=True)
