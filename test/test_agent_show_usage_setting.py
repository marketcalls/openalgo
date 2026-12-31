"""The token usage display: an agent setting that is off until the trader turns it on."""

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


def test_a_fresh_install_hides_token_usage(store: None) -> None:
    assert agent_settings.get_all()["show_usage"] is False


def test_the_setting_turns_on_and_off(store: None) -> None:
    agent_settings.update({agent_settings.KEY_SHOW_USAGE: True})
    assert agent_settings.get_all()["show_usage"] is True

    agent_settings.update({agent_settings.KEY_SHOW_USAGE: False})
    assert agent_settings.get_all()["show_usage"] is False
