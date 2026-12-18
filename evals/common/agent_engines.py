"""Fake engines for the Agent suites: Claude Code and Codex played by the fixtures in ``test/fixtures/engines``.

The harness the engine tests use (``test/agent_engines_harness.py``) points HOME,
PATH and the engines' scratch folder into the world's root and refuses any child
that is not one of its fakes, so no real vendor CLI or sign-in is ever reached.
Its ``monkeypatch`` is a standalone ``pytest.MonkeyPatch``, undone on close.
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from evals.common.agent_world import AgentWorld

CLAUDE = "claude_code"
CODEX = "codex"
REFRESH_TIMEOUT_S = 60.0
HARNESS = "agent_engines_harness"
HARNESS_FILE = Path(__file__).resolve().parents[2] / "test" / f"{HARNESS}.py"


def harness() -> ModuleType:
    """``test/agent_engines_harness.py``, under the name the engine tests import it by.

    Loaded from its file: ``test`` has no ``__init__.py``, and where Python
    ships its own ``test`` package (Linux does) ``test.agent_engines_harness``
    resolves there.
    """
    loaded = sys.modules.get(HARNESS)
    if loaded is not None:
        return loaded
    spec = importlib.util.spec_from_file_location(HARNESS, HARNESS_FILE)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {HARNESS_FILE}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[HARNESS] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[HARNESS]
        raise
    return module


@dataclass
class FakeEngines:
    """The fake engines' home: their knobs and the calls they logged."""

    home: Path
    foreign: list[list[str]]

    def knobs(self, cli: str = "claude", **knobs: Any) -> None:
        """How the fake ``cli`` plays its next turns, such as ``turn="bridge-call"``."""
        harness().set_knobs(self.home, cli, **knobs)

    def calls(self, cli: str = "claude") -> list[dict[str, Any]]:
        return list(harness().calls(self.home, cli))


def reset_state() -> None:
    """Forget every engine run, chat, bridge and pending request, as a restart would."""
    from services.agent.engines import approvals, bridge_host
    from services.agent.engines import chat as engine_chat
    from services.agent.engines import run as engine_run

    engine_run.reset_state()
    engine_chat.reset_state()
    bridge_host.stop()
    approvals.reset_state()


def _refreshed() -> None:
    from services.agent.engines import discovery

    discovery.request_refresh()
    deadline = time.monotonic() + REFRESH_TIMEOUT_S
    while discovery.snapshot().refreshing:
        if time.monotonic() > deadline:
            raise TimeoutError("engine discovery did not finish")
        time.sleep(0.1)


@contextmanager
def fake_engines(world: AgentWorld, fakes: tuple[str, ...] = ("claude",)) -> Iterator[FakeEngines]:
    """The fake CLIs as the only engines on this machine, for the block's length."""
    from services.agent.engines import discovery

    loaded = harness()
    patch = pytest.MonkeyPatch()
    world.root.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="engines-", dir=world.root))
    try:
        isolated = loaded.isolate(patch, root, fakes=fakes)
        loaded.bound_marker_walk(patch, root)
        reset_state()
        _refreshed()
        yield FakeEngines(isolated.home, isolated.foreign)
    finally:
        reset_state()
        discovery.reset_state()
        patch.undo()


def add_engine(world: AgentWorld, kind: str = CLAUDE, model: str | None = None) -> int:
    """Pass the engine's safety Test, switch it on and add it as a model; the model row's id.

    Switching an engine on adds its default model's row, so that model is
    found rather than added again.
    """
    from database import agent_db
    from services.agent.engines.chat import EngineModelName

    harness().confine(kind)
    status, answer = world.call("PUT", f"/engines/{kind}", {"enabled": True})
    if status != 200:
        raise RuntimeError(f"switching on {kind}: {status} {answer}")
    name = EngineModelName(kind, model).model_name
    for row in agent_db.list_models():
        if (
            row.get("provider_kind") == agent_db.ENGINE_PROVIDER_KIND
            and row.get("model_name") == name
        ):
            return int(row["id"])
    status, answer = world.call("POST", f"/engines/{kind}/models", {"model": model})
    if status != 201:
        raise RuntimeError(f"adding {kind} as a model: {status} {answer}")
    return int(answer["data"]["id"])


def pick(model_id: int) -> None:
    """Keep ``model_id`` as the trader's last pick, as opening a chat on it does."""
    from database import agent_db

    agent_db.set_setting(agent_db.SETTING_LAST_PICKED_MODEL, str(model_id))


@contextmanager
def no_api_default(world: AgentWorld) -> Iterator[None]:
    """No API model as the default, so a turn with no model of its own runs on the last pick."""
    from database import agent_db

    agent_db.db_session.query(agent_db.AgProviderModel).update(
        {agent_db.AgProviderModel.is_default: False}
    )
    agent_db.db_session.commit()
    agent_db.clear_agent_cache()
    try:
        yield
    finally:
        agent_db.set_default_model(world.model_id)
        agent_db.clear_agent_cache()


def engine_request_answer(world: AgentWorld, frame: Mapping[str, Any], *, allow: bool) -> int:
    """Answer an ``engine_request`` frame as the trader's card does; the status."""
    status, _answer = world.call(
        "POST",
        f"/chat/{frame.get('run_id')}/requests/{frame.get('request_id')}",
        {"decision": "allow" if allow else "deny"},
    )
    return status
