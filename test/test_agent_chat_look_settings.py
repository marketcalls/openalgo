"""How a chat looks: tool calls hidden and the trader's bubbles in the bot's colour, by default."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from agent_engines_harness import scratch_agent_db

from services.agent import settings as agent_settings


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    agent_settings._settings_cache.clear()
    yield
    agent_settings._settings_cache.clear()
    cleanup()


def test_a_fresh_install_hides_tool_calls_and_colours_the_trader_s_bubbles(store: None) -> None:
    values = agent_settings.get_all()

    assert values["show_tool_calls"] is False
    assert values["color_user_bubbles"] is True


@pytest.mark.parametrize(
    "key", [agent_settings.KEY_SHOW_TOOL_CALLS, agent_settings.KEY_COLOR_USER_BUBBLES]
)
def test_each_switch_turns_on_and_off(store: None, key: str) -> None:
    agent_settings.update({key: True})
    assert agent_settings.get_all()[key] is True

    agent_settings.update({key: False})
    assert agent_settings.get_all()[key] is False


def test_a_switch_that_is_not_on_or_off_is_refused(store: None) -> None:
    with pytest.raises(ValueError):
        agent_settings.update({agent_settings.KEY_SHOW_TOOL_CALLS: "sometimes"})

    assert agent_settings.get_all()["show_tool_calls"] is False
