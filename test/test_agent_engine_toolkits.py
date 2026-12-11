"""Engines get a toolkit by its spec's own decision, and every spec decides."""

from __future__ import annotations

import pytest

from services.agent.tools import TOOLKITS, NotForEngines, ToolkitSpec, engine_keys

#: The toolkits engines are not offered today, with the reason each spec gives.
#: A change here changes what Claude Code and Codex can do in OpenAlgo.
NOT_FOR_ENGINES = {
    "chart": (
        "Engine turns run only in the chat (engines/chat.py refuses another surface), "
        "and these tools read and draw on the chart panel's own chart."
    ),
    "ask": (
        "ask_trader ends the turn with the call (agno's stop_after_tool_call). An engine's "
        "CLI goes on after a tool result and the bridge has no step that ends the "
        "engine's turn there, so it would answer before the trader picks."
    ),
}


def test_every_toolkit_says_whether_engines_get_it() -> None:
    assert [spec.key for spec in TOOLKITS if spec.engines is None] == []


def test_the_toolkits_engines_are_not_offered_say_why() -> None:
    excluded = {
        spec.key: spec.engines.reason
        for spec in TOOLKITS
        if isinstance(spec.engines, NotForEngines)
    }

    assert excluded == NOT_FOR_ENGINES


def test_engines_are_offered_every_other_toolkit() -> None:
    assert engine_keys() == {spec.key for spec in TOOLKITS} - set(NOT_FOR_ENGINES)


def test_an_exclusion_names_its_reason() -> None:
    with pytest.raises(ValueError, match="reason"):
        NotForEngines("  ")


def test_a_toolkit_registered_without_an_engine_decision_is_refused() -> None:
    from services.agent.tools import add_spec, register

    class Probe:
        """A stand-in toolkit."""

    with pytest.raises(TypeError, match="engines"):
        register(Probe, key="probe_undecided")  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="must say whether engines get it"):
        add_spec(ToolkitSpec(key="probe_undecided", module="m", attr="Probe"))
    assert "probe_undecided" not in {spec.key for spec in TOOLKITS}

    register(Probe, key="probe_decided", engines=NotForEngines("A stand-in for this test."))
    try:
        assert "probe_decided" not in engine_keys()
    finally:
        TOOLKITS[:] = [spec for spec in TOOLKITS if spec.key != "probe_decided"]


def test_a_decision_is_true_or_an_exclusion() -> None:
    with pytest.raises(ValueError, match="True or NotForEngines"):
        ToolkitSpec(key="x", module="m", attr="A", engines=False)  # type: ignore[arg-type]
