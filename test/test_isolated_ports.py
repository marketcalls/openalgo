"""A test session never meets an OpenAlgo running on the same computer: every port and bus address is its own."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from utils import isolated_ports
from utils.isolated_ports import CLEARED, DEFAULT_PORTS, HOST_VARIABLES, free_ports

ROOT = Path(__file__).resolve().parents[1]
PROBE = "OPENALGO_PORT_PROBE"
ADDRESSES = (
    *DEFAULT_PORTS,
    *HOST_VARIABLES,
    "HOST_SERVER",
    "OPENALGO_HOST",
    "WEBSOCKET_URL",
    *CLEARED,
)
OPERATOR_DEFAULTS = {
    "ZMQ_PORT": "5555",
    "WEBSOCKET_PORT": "8765",
    "FLATTRADE_ORDER_RELAY_PORT": "5655",
    "FLASK_PORT": "5000",
    "ZMQ_HOST": "0.0.0.0",
    "WEBSOCKET_HOST": "0.0.0.0",
    "FLASK_HOST_IP": "0.0.0.0",
    "HOST_SERVER": "http://127.0.0.1:5000",
    "OPENALGO_HOST": "http://127.0.0.1:5000",
    "WEBSOCKET_URL": "ws://127.0.0.1:8765",
    "MCP_LOOPBACK_URL": "http://127.0.0.1:5000",
}
HEARD_WITHIN_S = 5.0

probe_only = pytest.mark.skipif(
    PROBE not in os.environ,
    reason="a probe the session tests below run in a pytest session of its own",
)


def assert_isolated(addresses):
    ports = [int(addresses[name]) for name in DEFAULT_PORTS]
    assert len(set(ports)) == len(ports), addresses
    assert not set(ports) & {5555, 8765, 5655, 5000}, addresses
    assert all(addresses[name] == "127.0.0.1" for name in HOST_VARIABLES), addresses
    app = f"http://127.0.0.1:{addresses['FLASK_PORT']}"
    assert addresses["HOST_SERVER"] == addresses["OPENALGO_HOST"] == app
    assert addresses["WEBSOCKET_URL"] == f"ws://127.0.0.1:{addresses['WEBSOCKET_PORT']}"
    assert addresses.get("MCP_LOOPBACK_URL") is None


def start_session(probe, tmp_path, env) -> subprocess.Popen:
    """A pytest session of its own, started with ``env`` as a developer's shell would, running one probe."""
    session_env = {**os.environ, **env, PROBE: str(tmp_path / "probe.json")}
    with (tmp_path / "session-output.txt").open("wb") as output:
        return subprocess.Popen(
            [
                sys.executable,
                "-m",
                "pytest",
                f"test/test_isolated_ports.py::{probe}",
                "-q",
                "-p",
                "no:cacheprovider",
                "-o",
                "addopts=",
                "--basetemp",
                str(tmp_path / "session"),
            ],
            cwd=ROOT,
            env=session_env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )


def probe_result(tmp_path, session) -> dict:
    session.wait(timeout=300)
    output = (tmp_path / "session-output.txt").read_text(encoding="utf-8", errors="replace")
    assert session.returncode == 0, output[-3000:]
    return json.loads((tmp_path / "probe.json").read_text(encoding="utf-8"))


@probe_only
def test_probe_session_addresses():
    addresses = {name: os.environ.get(name) for name in ADDRESSES}
    Path(os.environ[PROBE]).write_text(json.dumps(addresses), encoding="utf-8")


@probe_only
def test_probe_publishes_until_its_own_bus_hears():
    import zmq

    from database.cache_invalidation import publish_auth_cache_invalidation

    port = int(os.environ["ZMQ_PORT"])
    context = zmq.Context()
    own_bus = context.socket(zmq.SUB)
    own_bus.setsockopt(zmq.LINGER, 0)
    own_bus.setsockopt(zmq.SUBSCRIBE, b"CACHE_INVALIDATE")
    try:
        own_bus.bind(f"tcp://127.0.0.1:{port}")
        bound = True
    except zmq.ZMQError:
        bound = False
    heard, deadline = False, time.monotonic() + HEARD_WITHIN_S
    try:
        while not heard and time.monotonic() < deadline:
            publish_auth_cache_invalidation("test-session-user")
            heard = own_bus.poll(100) != 0
    finally:
        own_bus.close()
        context.term()
    report = {"zmq_port": port, "bound": bound, "heard": heard}
    Path(os.environ[PROBE]).write_text(json.dumps(report), encoding="utf-8")


class TestThisSession:
    def test_every_port_and_bus_address_is_a_fresh_loopback_one(self):
        assert_isolated(dict(os.environ))


class TestASessionStartedOnTheDefaults:
    def test_it_moves_every_port_and_bus_address_to_loopback_ports_of_its_own(self, tmp_path):
        session = start_session("test_probe_session_addresses", tmp_path, OPERATOR_DEFAULTS)
        assert_isolated(probe_result(tmp_path, session))

    def test_its_publishes_never_reach_the_bus_its_environment_named(self, tmp_path):
        import zmq

        (live_port,) = free_ports(1)
        context = zmq.Context()
        live_bus = context.socket(zmq.SUB)
        live_bus.setsockopt(zmq.LINGER, 0)
        live_bus.setsockopt(zmq.SUBSCRIBE, b"")
        live_bus.bind(f"tcp://127.0.0.1:{live_port}")
        stray = []
        try:
            session = start_session(
                "test_probe_publishes_until_its_own_bus_hears",
                tmp_path,
                {"ZMQ_HOST": "127.0.0.1", "ZMQ_PORT": str(live_port)},
            )
            while session.poll() is None or live_bus.poll(200):
                if live_bus.poll(100):
                    stray.append(live_bus.recv_multipart())
            probe = probe_result(tmp_path, session)
        finally:
            live_bus.close()
            context.term()
        assert stray == [], "a publish from the session reached the bus its environment named"
        assert probe["heard"], (
            f"the session's own bus heard nothing, so nothing was proved: {probe}"
        )
        assert probe["zmq_port"] != live_port


class TestFreePorts:
    def test_a_default_port_or_one_handed_out_before_is_never_handed_out(self, monkeypatch):
        offered = iter([5555, 40001, 40002, 40001, 8765, 40003])

        class Probe:
            def __init__(self, family, kind):
                self.port = next(offered)

            def bind(self, address):
                assert address == ("127.0.0.1", 0)

            def getsockname(self):
                return ("127.0.0.1", self.port)

            def close(self):
                pass

        fake_socket = SimpleNamespace(
            socket=Probe, AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM
        )
        monkeypatch.setattr(isolated_ports, "socket", fake_socket)
        monkeypatch.setattr(isolated_ports, "_handed_out", set())
        assert free_ports(2) == [40001, 40002]
        assert free_ports(1) == [40003]

    def test_callers_at_the_same_moment_never_share_a_port(self):
        callers = 8
        start = threading.Barrier(callers)
        found: list[list[int]] = []
        found_lock = threading.Lock()

        def take():
            start.wait(timeout=10)
            ports = free_ports(len(DEFAULT_PORTS))
            with found_lock:
                found.append(ports)

        threads = [threading.Thread(target=take) for _ in range(callers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        every = [port for ports in found for port in ports]
        assert len(found) == callers
        assert len(every) == len(set(every)) == callers * len(DEFAULT_PORTS)
