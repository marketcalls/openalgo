"""MCP registries under real threads: OpenAlgo's own server and the agent's connectors.

mcp/mcpserver.py is executed once, however many first MCP requests arrive together.

The loaded module was cached on a function attribute with no lock, so two
concurrent first requests (initialize and tools/list) each executed the file,
replacing sys.modules["openalgo_mcp_server"] under the first and building
duplicate SDK clients and tool registrations. Under eventlet the load did not
yield, so they could not overlap.

The agent's connector registry (services/agent/mcp/registry.py) reads the
connector rows and modules at most once per 30 s. Under gthread its first
misses arrive on real threads together, and a write can land while a read is in
progress: the misses share one read, and a read that a write overtook is never
cached or handed to a caller that arrived after the write.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

import utils.mcp_tool_registry as registry


@pytest.fixture
def cold_registry(monkeypatch):
    monkeypatch.delattr(registry._load_mcpserver_module, "_module", raising=False)
    yield registry
    try:
        del registry._load_mcpserver_module._module
    except AttributeError:
        pass


def test_simultaneous_first_loads_execute_the_file_once(cold_registry, monkeypatch):
    import importlib.util

    executions = []
    real_module_from_spec = importlib.util.module_from_spec

    class SlowLoader:
        def exec_module(self, module):
            executions.append(1)
            time.sleep(0.05)
            module.ACTIVE_TOOL_NAMES = ["get_quote"]

    def fake_spec(name, location):
        return types.SimpleNamespace(loader=SlowLoader(), name=name)

    monkeypatch.setattr(importlib.util, "spec_from_file_location", fake_spec)
    monkeypatch.setattr(
        importlib.util, "module_from_spec", lambda spec: types.ModuleType(spec.name)
    )
    barrier = threading.Barrier(8)
    modules = []

    def first_request():
        barrier.wait()
        modules.append(registry._load_mcpserver_module())

    threads = [threading.Thread(target=first_request) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert executions == [1]
    assert len({id(m) for m in modules}) == 1
    assert registry.active_tool_names() == {"get_quote"}
    assert real_module_from_spec is not None


@pytest.fixture
def connector_registry(monkeypatch):
    from services.agent.mcp import registry as connector_registry

    connector_registry.invalidate()
    yield connector_registry
    connector_registry.invalidate()


def _counting_load(monkeypatch, connector_registry, *, gate=None, readable=True):
    loads = []

    def load():
        loads.append(1)
        number = len(loads)
        if gate is not None:
            gate.wait(10)
        return (("connectors", number),), readable

    monkeypatch.setattr(connector_registry, "_load_connectors", load)
    return loads


def test_connector_misses_together_share_one_load(connector_registry, monkeypatch):
    release = threading.Event()
    loads = _counting_load(monkeypatch, connector_registry, gate=release)
    barrier = threading.Barrier(8)
    results = []

    def miss():
        barrier.wait()
        results.append(connector_registry.connectors())

    threads = [threading.Thread(target=miss) for _ in range(8)]
    for thread in threads:
        thread.start()
    time.sleep(0.2)
    release.set()
    for thread in threads:
        thread.join(30)

    assert loads == [1]
    assert len({id(result) for result in results}) == 1
    assert connector_registry.connectors() is results[0]


def test_a_write_during_a_load_is_never_answered_from_it(connector_registry, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    loads = []

    def load():
        loads.append(1)
        number = len(loads)
        if number == 1:
            started.set()
            release.wait(10)
        return (("connectors", number),), True

    monkeypatch.setattr(connector_registry, "_load_connectors", load)
    first = []
    reader = threading.Thread(target=lambda: first.append(connector_registry.connectors()))
    reader.start()
    assert started.wait(10)

    connector_registry.invalidate()
    after_write = connector_registry.connectors()
    release.set()
    reader.join(30)

    assert first == [(("connectors", 1),)]
    assert after_write == (("connectors", 2),)
    assert connector_registry.connectors() == (("connectors", 2),)
    assert len(loads) == 2


def test_invalidate_drops_the_cached_connectors(connector_registry, monkeypatch):
    loads = _counting_load(monkeypatch, connector_registry)

    connector_registry.connectors()
    connector_registry.connectors()
    connector_registry.invalidate()
    connector_registry.connectors()

    assert loads == [1, 1]


def test_an_unreadable_store_is_not_cached(connector_registry, monkeypatch):
    loads = _counting_load(monkeypatch, connector_registry, readable=False)

    connector_registry.connectors()
    connector_registry.connectors()

    assert loads == [1, 1]


_EVENTLET_MISSES = """
import eventlet
eventlet.monkey_patch()

import sys

sys.path.insert(0, sys.argv[1])
from services.agent.mcp import registry

loads = []


def load():
    loads.append(1)
    eventlet.sleep(0.1)
    return (("connectors", len(loads)),), True


registry._load_connectors = load
pool = eventlet.GreenPool(20)
results = list(pool.imap(lambda _i: registry.connectors(), range(20)))
assert loads == [1], loads
assert all(result is results[0] for result in results)
print("ok")
"""


def test_greenlet_misses_share_one_load_under_eventlet(tmp_path):
    pytest.importorskip("eventlet", reason="eventlet is installed by the production installer")
    script = tmp_path / "connector_misses_under_eventlet.py"
    script.write_text(_EVENTLET_MISSES, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(script), str(Path(__file__).resolve().parents[1])],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0 and done.stdout.strip().endswith("ok"), done.stderr[-2000:]
