"""Where backtesting is offered: its toolkit, its skill, its reference pages, and a chat app's line for its card."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from services.agent import bots, builder, chat_bridge, tool_directory
from services.agent.backtest import card
from services.agent.engines import bridge_tools
from services.agent.skills import loader, registry
from services.agent.tools import (
    SURFACE_CHART,
    SURFACE_CHAT,
    SURFACE_VOICE,
    TOOLKITS,
    ToolContext,
    agno_available,
    engine_keys,
)

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / ".claude" / "skills" / "backtesting"
TOOLS = {"run_backtest", "indicator_help"}
INDICATOR_PAGES = {
    "introduction.md": "openalgo indicators - introduction.md",
    "trend.md": "trend - openalgo indicators.md",
    "momentum.md": "momentum - openalgo indicators.md",
    "volatility.md": "volatility - openalgo indicators.md",
    "volume.md": "volume - openalgo indicators.md",
    "statistical.md": "statistical - openalgo indicators.md",
    "hybrid.md": "hybrid - openalgo indicators.md",
    "utility.md": "utility - openalgo indicators.md",
}

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")


def spec_of(key: str) -> Any:
    return next(spec for spec in TOOLKITS if spec.key == key)


def test_the_toolkit_is_offered_to_engines_in_the_chat_and_on_the_chart_but_not_by_voice() -> None:
    spec = spec_of("backtest")

    assert spec.engines is True and "backtest" in engine_keys()
    assert {SURFACE_CHAT, SURFACE_CHART} <= set(spec.surfaces)
    assert SURFACE_VOICE not in spec.surfaces


def test_both_tools_are_sent_whole_to_every_model_kind() -> None:
    assert TOOLS <= bridge_tools.ALWAYS_LOADED


def scoped_for(
    surface: str,
    skills: frozenset[str],
    toolkits: frozenset[str] | None = None,
    *,
    trades_alone: bool = False,
) -> ToolContext:
    return bots.scoped(
        ToolContext(api_key="k", user_id="u", surface=surface, web_search_enabled=False),
        bots.Bot(id=None, name="OpenAlgo", skills=skills, toolkits=toolkits),
        trades_alone=trades_alone,
    )


def listed_for(
    surface: str,
    skills: frozenset[str],
    toolkits: frozenset[str] | None = None,
    *,
    trades_alone: bool = False,
) -> set[str]:
    scoped = scoped_for(surface, skills, toolkits, trades_alone=trades_alone)
    sent = tool_directory.as_sent(surface, builder.run_toolkits(scoped))
    return {name for kit in sent for name in kit.functions}


def offered_to(
    kind: str,
    surface: str,
    skills: frozenset[str],
    toolkits: frozenset[str] | None,
    *,
    trades_alone: bool = False,
) -> set[str]:
    """The tools one model kind is offered: an API model's list, or the bridge's listing an engine reads."""
    if kind == "api":
        return listed_for(surface, skills, toolkits, trades_alone=trades_alone)
    scoped = scoped_for(surface, skills, toolkits, trades_alone=trades_alone)
    tools = bridge_tools.engine_tools(scoped, (), approvals=True)
    return {entry["name"] for entry in tools.listing(defer=kind == "claude_code")}


@requires_agno
@pytest.mark.parametrize("surface", [SURFACE_CHAT, SURFACE_CHART])
def test_an_api_model_gets_both_tools_listed_on_the_chat_and_the_chart(
    monkeypatch: pytest.MonkeyPatch, surface: str
) -> None:
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)

    assert listed_for(surface, frozenset({"backtesting"})) >= TOOLS
    assert not listed_for(surface, frozenset()) & TOOLS


def test_the_tools_page_never_offers_a_toolkit_a_skill_brings() -> None:
    assert "backtest" not in bots.toolkit_choices()
    assert registry.brought_toolkits() <= bots.NOT_CHOSEN


@requires_agno
@pytest.mark.parametrize("surface", [SURFACE_CHAT, SURFACE_CHART])
@pytest.mark.parametrize("kind", ["api", "claude_code", "codex"])
def test_a_tool_list_naming_backtest_never_brings_it_without_the_skill(
    monkeypatch: pytest.MonkeyPatch, kind: str, surface: str
) -> None:
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)

    assert not offered_to(kind, surface, frozenset(), frozenset({"backtest"})) & TOOLS
    assert not offered_to(kind, surface, frozenset(), None) & TOOLS
    assert offered_to(kind, surface, frozenset({"backtesting"}), frozenset()) >= TOOLS


@requires_agno
@pytest.mark.parametrize("surface", [SURFACE_CHAT, SURFACE_CHART])
@pytest.mark.parametrize("kind", ["api", "claude_code", "codex"])
def test_a_run_that_trades_alone_never_gets_the_code_runner(
    monkeypatch: pytest.MonkeyPatch, kind: str, surface: str
) -> None:
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    skills = frozenset({"backtesting"})

    assert offered_to(kind, surface, skills, None) >= TOOLS
    assert not offered_to(kind, surface, skills, None, trades_alone=True) & TOOLS
    scoped = scoped_for(surface, skills, trades_alone=True)
    assert scoped.skills == frozenset() and scoped.skill_toolkits == frozenset()


@requires_agno
def test_the_run_never_asks_the_trader_first() -> None:
    from services.agent.tools.backtest import BacktestToolkit

    kit = BacktestToolkit(ToolContext(api_key="k", user_id="u"))

    assert not any(bridge_tools.asks_a_person(kit.functions[name]) for name in TOOLS)


def test_the_skill_brings_the_backtest_toolkit_on_the_chat_and_the_chart() -> None:
    spec = registry.find_skill("backtesting", SURFACE_CHAT)

    assert spec is not None and spec.toolkits == ("backtest",)
    assert registry.find_skill("backtesting", SURFACE_CHART) is not None
    assert "run_backtest" in spec.agent_notes and "indicator_help" in spec.agent_notes


def test_the_skill_loads_with_its_reference_pages_and_examples() -> None:
    spec = registry.find_skill("backtesting", SURFACE_CHAT)
    assert spec is not None
    skill = loader.load_skill(spec)

    assert skill is not None and skill.description
    assert {
        "reference/sdk/writing-strategies.md",
        "reference/sdk/orders-and-risk.md",
        "reference/indicators/trend.md",
        "examples/supertrend_long.py",
        "examples/ema_crossover_stop.py",
        "examples/rsi_mean_reversion.py",
        "examples/opening_range_breakout.py",
        "examples/donchian_percent_size.py",
    } <= set(skill.references)
    assert "class SupertrendLong(bt.Strategy)" in loader.read_reference(
        skill, "examples/supertrend_long.py"
    )


def test_the_skill_text_names_its_name_and_never_a_reference_that_is_missing() -> None:
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")

    assert text.startswith("---\nname: backtesting\ndescription: ")
    for line in text.splitlines():
        for word in line.replace("`", " ").split():
            if word.startswith(("reference/", "examples/")):
                assert (SKILL / word.rstrip(".,):")).exists(), word


@pytest.mark.parametrize(("copy", "original"), sorted(INDICATOR_PAGES.items()))
def test_each_indicator_page_is_the_docs_page_unchanged(copy: str, original: str) -> None:
    kept = (SKILL / "reference" / "indicators" / copy).read_bytes()

    assert kept == (ROOT / "docs" / "prompt" / "indicators" / original).read_bytes()


@requires_agno
def test_indicator_help_reads_the_installed_library() -> None:
    from openalgo import ta

    from services.agent.tools.backtest import BacktestToolkit

    kit = BacktestToolkit(ToolContext(api_key="k", user_id="u"))

    found = kit.indicator_help("supertrend, supertrnd")

    assert found.startswith(f"ta.supertrend{__import__('inspect').signature(ta.supertrend)}")
    assert "supertrnd: not found. Similar names: supertrend" in found
    assert kit.indicator_help("").startswith("Available openalgo.ta indicators: ")


class Silent:
    def send(self, *_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("nothing is sent while the turn is read")


def test_a_chat_app_gets_the_card_as_two_lines_and_the_tearsheet_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOST_SERVER", "https://algo.example.in")
    shown = {
        "strategy": "SupertrendLong",
        "symbol": "SBIN",
        "exchange": "NSE",
        "interval": "D",
        "period": {"start": "2021-01-01", "end": "2025-12-31"},
        "capital": 1000000,
        "metrics": {"net_profit": 106069.4, "total_return_pct": 10.61, "trades": 9},
        "tearsheet_url": card.url("20261211-101010-000001-abcdef", "tearsheet"),
    }
    frames = [
        {"type": "token", "delta": "It made money."},
        {"type": "viz", "kind": card.KIND, "spec": shown, "title": "Backtest", "source": ""},
        {"type": "done"},
    ]

    reading = chat_bridge.read(frames, Silent(), None)  # type: ignore[arg-type]

    said = reading.answer()
    assert said is not None
    first, second = said.split("\n\n")
    assert first == "It made money."
    assert second.startswith(
        "Backtest of SupertrendLong on NSE:SBIN, D, 2021-01-01 to 2025-12-31, capital Rs 10,00,000."
    )
    assert "Net profit Rs 1,06,069 (10.61%)" in second
    assert second.endswith(
        "Tearsheet: https://algo.example.in/agent/api/backtests/20261211-101010-000001-abcdef/tearsheet"
    )
