"""No test reaches a running OpenAlgo on this computer: its ports are refused, by socket, HTTP client or ZeroMQ."""

from __future__ import annotations

import contextlib
import http.server
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import live_app_guard
import pytest
from live_app_guard import RunningAppRefused, is_this_computer, named_ports, zmq_endpoint

ROOT = Path(__file__).resolve().parents[1]
PROBE = "OPENALGO_GUARD_PROBE"

probe_only = pytest.mark.skipif(
    PROBE not in os.environ,
    reason="a probe the session test below runs in a pytest session of its own",
)


@pytest.fixture
def guard():
    assert live_app_guard.GUARD is not None, "test/conftest.py installed no guard"
    return live_app_guard.GUARD


def guarded_before_connecting(connect, port):
    """Stop unless the guard wraps ``connect`` and refuses ``port``, so a missing one never reaches the app."""
    guard = live_app_guard.GUARD
    if (
        connect.__module__ != "live_app_guard"
        or guard is None
        or not guard.refuses("127.0.0.1", port)
    ):
        pytest.fail(f"no guard refuses {port}; not connecting to it")


@contextlib.contextmanager
def refused(match=None):
    """Expect a refusal, and take it off the guard's list, since this test asked for it."""
    try:
        with pytest.raises(RunningAppRefused, match=match) as caught:
            yield caught
    finally:
        if live_app_guard.GUARD is not None:
            live_app_guard.GUARD.take_unreported()


def treat_as_the_apps(port, monkeypatch):
    """Have the guard, when there is one, refuse ``port`` as one of the app's own."""
    guard = live_app_guard.GUARD
    if guard is not None:
        monkeypatch.setattr(guard, "always", guard.always | {port})


@pytest.fixture
def stand_in_app(monkeypatch):
    """An HTTP server on a free port the guard treats as one of the app's own.

    It stands in for a running OpenAlgo, so a check that fails reaches it rather
    than the developer's app.
    """
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    treat_as_the_apps(port, monkeypatch)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield port, hits
    finally:
        server.shutdown()
        server.server_close()


class TestTheAppsOwnPorts:
    def test_a_socket_connect_to_the_app_on_5000_is_refused_with_the_test_and_port(self):
        guarded_before_connecting(socket.socket.connect, 5000)
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with refused() as caught:
                probe.connect(("127.0.0.1", 5000))
        finally:
            probe.close()
        assert str(caught.value).startswith(
            "test/test_live_app_guard.py::TestTheAppsOwnPorts::"
            "test_a_socket_connect_to_the_app_on_5000_is_refused_with_the_test_and_port "
            "tried to connect to 127.0.0.1:5000 (socket). Tests never connect to a running "
            "OpenAlgo at 127.0.0.1:5000; start an isolated app on a free port instead."
        )

    def test_a_zmq_connect_to_the_bus_on_5555_is_refused(self):
        import zmq

        guarded_before_connecting(zmq.Socket.connect, 5555)
        context = zmq.Context()
        publisher = context.socket(zmq.PUB)
        publisher.setsockopt(zmq.LINGER, 0)
        try:
            with refused(r"127\.0\.0\.1:5555 \(zmq\)"):
                publisher.connect("tcp://127.0.0.1:5555")
        finally:
            publisher.close()
            context.term()

    def test_every_default_port_of_the_app_is_refused_on_every_local_address(self, guard):
        for port in (5000, 8765, 5555, 5655):
            for host in ("127.0.0.1", "localhost", "::1", "0.0.0.0", "127.0.0.2"):
                assert guard.refuses(host, port), (host, port)
        assert not guard.refuses("192.0.2.10", 5000)


class TestAStandInApp:
    def test_a_socket_connect_is_refused_and_never_arrives(self, stand_in_app):
        port, hits = stand_in_app
        with refused():
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
        assert hits == []

    def test_requests_and_httpx_are_refused_and_never_arrive(self, stand_in_app):
        import httpx
        import requests

        port, hits = stand_in_app
        with refused():
            requests.get(f"http://127.0.0.1:{port}/requests", timeout=2)
        with refused():
            httpx.get(f"http://localhost:{port}/httpx", timeout=2)
        assert hits == []

    def test_a_zmq_publish_is_refused_and_never_arrives(self, monkeypatch):
        import zmq

        context = zmq.Context()
        listener = context.socket(zmq.SUB)
        listener.setsockopt(zmq.LINGER, 0)
        listener.setsockopt(zmq.SUBSCRIBE, b"")
        port = listener.bind_to_random_port("tcp://127.0.0.1")
        treat_as_the_apps(port, monkeypatch)
        publisher = context.socket(zmq.PUB)
        publisher.setsockopt(zmq.LINGER, 0)
        try:
            with refused():
                publisher.connect(f"tcp://127.0.0.1:{port}")
            for _ in range(10):
                publisher.send_multipart([b"CACHE_INVALIDATE_AUTH_x", b"{}"])
            assert listener.poll(300) == 0
        finally:
            publisher.close()
            listener.close()
            context.term()


class TestATestsOwnServer:
    def test_a_connect_to_an_ephemeral_port_goes_through(self):
        server = socket.create_server(("127.0.0.1", 0))
        try:
            socket.create_connection(server.getsockname(), timeout=2).close()
        finally:
            server.close()

    def test_a_port_the_environment_named_is_open_to_this_process_s_own_server(
        self, guard, monkeypatch
    ):
        server = socket.create_server(("127.0.0.1", 0))
        port = server.getsockname()[1]
        monkeypatch.setattr(guard, "named", guard.named | {port})
        try:
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
        finally:
            server.close()
        monkeypatch.setattr(guard, "bound", guard.bound - {port})
        assert guard.refuses("127.0.0.1", port)


class TestReading:
    def test_the_environment_names_the_ports_of_the_app_beyond_its_defaults(self):
        environ = {
            "FLASK_PORT": "5001",
            "PORT": "'5002'",
            "WEBSOCKET_PORT": "8765",
            "HOST_SERVER": "http://localhost:5003",
            "WEBSOCKET_URL": "wss://broker.example.com:9443/ws",
            "OPENALGO_HOST": "http://[::1:5004",
            "MCP_LOOPBACK_URL": "http://user@[::1]:5005/mcp",
        }
        assert named_ports(environ) == {5001, 5002, 5003, 5005}

    def test_a_zmq_endpoint_is_read_past_its_source(self):
        assert zmq_endpoint("tcp://127.0.0.1:5555") == ("127.0.0.1", 5555)
        assert zmq_endpoint("tcp://10.0.0.1:0;localhost:5555") == ("localhost", 5555)
        assert zmq_endpoint("tcp://[::1]:5555") == ("[::1]", 5555)
        assert zmq_endpoint("ipc:///tmp/bus") is None

    def test_this_computer_is_loopback_unspecified_or_localhost(self):
        for host in ("127.0.0.1", "::1", "[::1]", "0.0.0.0", "::", "localhost", "::ffff:127.0.0.1"):
            assert is_this_computer(host), host
        for host in ("192.0.2.10", "example.com", "::ffff:192.0.2.10"):
            assert not is_this_computer(host), host


@probe_only
def test_probe_swallows_a_refusal():
    with contextlib.suppress(RunningAppRefused):
        socket.create_connection(("127.0.0.1", int(os.environ[PROBE])), timeout=2).close()


class TestARefusalATestCatches:
    def test_still_fails_the_test_and_is_listed_at_the_end(self, tmp_path):
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        env = {**os.environ, "FLASK_PORT": str(port), PROBE: str(port)}
        env.pop("PYTEST_CURRENT_TEST", None)
        try:
            finished = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "test/test_live_app_guard.py::test_probe_swallows_a_refusal",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "-o",
                    "addopts=",
                    "--basetemp",
                    str(tmp_path / "session"),
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        finally:
            listener.close()
        output = finished.stdout + finished.stderr
        assert finished.returncode == 1, output[-3000:]
        assert "1 failed" in output, output[-3000:]
        assert "connections refused to a running OpenAlgo" in output, output[-3000:]
        assert (
            "test/test_live_app_guard.py::test_probe_swallows_a_refusal tried to connect to "
            f"127.0.0.1:{port} (socket)"
        ) in output
