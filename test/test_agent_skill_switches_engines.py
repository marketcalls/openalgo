"""An off skill through Claude Code and Codex: the engine calls the card, the chat shows it.

The fake engines from test/fixtures/engines call the mounted bridge as a real
engine does, so this is the path a trader's Claude Code or Codex chat takes
when it is asked for a skill that is off for its bot.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import test_agent_engines_codex as codex_turns
import test_agent_engines_turns as claude_turns
from agent_engines_harness import scratch_agent_db, set_knobs

pytest.importorskip("agno.tools", reason="the agent module needs agno")

from services.agent import bots, viz_sink  # noqa: E402
from services.agent.engines import bridge_host  # noqa: E402
from services.agent.skills import registry  # noqa: E402
from services.agent.tools import ToolContext  # noqa: E402
from services.agent.tools.skill_card import SETTING_CARD, TOOL  # noqa: E402

engines = claude_turns.engines
codex_engines = codex_turns.engines


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    folder = tmp_path / "db"
    folder.mkdir()
    _session, cleanup = scratch_agent_db(monkeypatch, folder)
    yield
    cleanup()


def session_of(skills: tuple[str, ...]) -> Any:
    """A bridge session for a built-in bot run with ``skills`` on."""
    asked = ToolContext(
        api_key="k",
        conversation_id=1,
        user_id="skills-tests",
        web_search_enabled=False,
        extras={viz_sink.SINK_KEY: viz_sink.new_sink()},
    )
    scoped = bots.scoped(asked, bots.Bot(id=None, name="OpenAlgo", skills=frozenset(skills)))
    bridge_host.stop()
    return bridge_host.open_session(scoped)


def card_frames(frames: list[dict]) -> list[dict]:
    return [frame for frame in frames if frame["type"] == "viz" and frame["kind"] == SETTING_CARD]


def tool_names(frames: list[dict]) -> list[str]:
    return [frame["name"] for frame in frames if frame["type"] == "tool_end"]


@pytest.mark.usefixtures("store")
class TestClaudeCode:
    def test_asking_an_off_skill_shows_the_card_and_turns_nothing_on(self, engines: Any) -> None:
        session = session_of(())
        try:
            set_knobs(
                engines.home,
                "claude",
                turn="bridge-call",
                tool=TOOL,
                args={"skill_name": "openscript"},
            )

            frames, _run = claude_turns.play(claude_turns.request(bridge=session))
        finally:
            session.close()
            bridge_host.stop()

        assert tool_names(frames) == [TOOL]
        (card,) = card_frames(frames)
        assert card["spec"]["path"] == "/agent?settings=skills"
        assert card["spec"]["ability"] == "The OpenScript skill"
        assert bots.builtin().skills == frozenset()

    def test_with_the_skill_on_it_reads_the_skill_and_there_is_no_card_tool(
        self, engines: Any
    ) -> None:
        session = session_of(tuple(sorted(registry.builtin_names())))
        try:
            assert TOOL not in json.dumps(session.allowed_tools)
            set_knobs(
                engines.home,
                "claude",
                turn="bridge-call",
                tool="get_skill_instructions",
                args={"skill_name": "openscript"},
            )

            frames, _run = claude_turns.play(claude_turns.request(bridge=session))
        finally:
            session.close()
            bridge_host.stop()

        (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
        assert end["name"] == "get_skill_instructions" and end["ok"] is True
        assert card_frames(frames) == []


@pytest.mark.usefixtures("store")
class TestCodex:
    def test_asking_an_off_skill_shows_the_card(self, codex_engines: Any) -> None:
        session = session_of(("flow-builder",))
        try:
            set_knobs(
                codex_engines.home,
                "codex",
                turn="bridge-call",
                tool=TOOL,
                args={"skill_name": "openscript"},
            )

            frames, _run = codex_turns.play(codex_turns.request(bridge=session))
        finally:
            session.close()
            bridge_host.stop()

        assert tool_names(frames) == [TOOL]
        (card,) = card_frames(frames)
        assert card["spec"]["name"] == "OpenScript"
