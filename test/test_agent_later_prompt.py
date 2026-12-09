"""The chat is told it can act later: routines, price watches and check-backs, with their real limits."""

from __future__ import annotations

import itertools
from collections.abc import Iterator
from pathlib import Path

import pytest
from agent_engines_harness import scratch_agent_db

from services.agent import builder, later_prompt, prompts, routine_schedule
from services.agent.tools import SURFACE_CHART, SURFACE_CHAT, SURFACE_VOICE, ToolContext

pytest.importorskip("agno")


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def taught(surface: str = SURFACE_CHAT, toolkits: frozenset[str] | None = None) -> str:
    """The later section a run on ``surface`` is taught, or an empty string."""
    context = ToolContext(api_key="k", conversation_id=7, surface=surface, toolkits=toolkits)
    sections = builder.tool_prompt_sections(context)
    found = [section for section in sections if section.key == later_prompt.SECTION_KEY]
    return found[0].render() if found else ""


@pytest.mark.usefixtures("store")
class TestTheSection:
    def test_the_chat_is_told_each_way_to_act_later(self):
        text = taught()

        assert "routine_manage" in text
        assert "watch_price" in text
        assert "check_back" in text

    def test_it_states_the_schedule_limits_the_code_enforces(self):
        text = taught()
        low, high = routine_schedule.MIN_EVERY, routine_schedule.MAX_EVERY

        assert f"every {low} to {high} minutes" in text
        assert f"every {low} minutes" in text.replace(f"every {low} to", "")

    def test_the_limits_follow_the_constants(self, monkeypatch):
        monkeypatch.setattr(routine_schedule, "MIN_EVERY", 10)
        monkeypatch.setattr(routine_schedule, "MAX_EVERY", 600)

        assert "every 10 to 600 minutes" in taught()

    def test_it_reads_a_repeated_request_as_a_schedule_and_asks_below_the_minimum(self):
        text = taught()

        assert "not a candle interval" in text
        assert "shortest" in text and "offer" in text

    def test_it_is_pinned_so_no_budget_drops_it(self):
        context = ToolContext(api_key="k", conversation_id=7, surface=SURFACE_CHAT)
        sections = builder.tool_prompt_sections(context)

        (section,) = [s for s in sections if s.key == later_prompt.SECTION_KEY]
        assert section.pinned
        tight = prompts.build_system_prompt(
            surface=SURFACE_CHAT, extra_sections=sections, max_chars=2_000
        )
        assert section.render() in tight

    @pytest.mark.parametrize("surface", [SURFACE_CHART, SURFACE_VOICE])
    def test_a_surface_without_the_tools_is_not_told(self, surface):
        assert taught(surface) == ""

    def test_a_bot_is_told_only_of_the_tools_it_may_use(self):
        text = taught(toolkits=frozenset({"watch", "market"}))

        assert "watch_price" in text
        assert "routine_manage" not in text and "check_back" not in text
        assert taught(toolkits=frozenset({"market"})) == ""

    def test_an_engine_turn_is_told_too(self):
        context = ToolContext(api_key="k", conversation_id=7, surface=SURFACE_CHAT)
        section = next(
            s for s in builder.tool_prompt_sections(context) if s.key == later_prompt.SECTION_KEY
        )

        for orders, web in itertools.product((False, True), repeat=2):
            text = prompts.build_engine_system_prompt(
                read_tools=True, order_tools=orders, web=web, extra_sections=(section,)
            )
            assert section.render() in text
