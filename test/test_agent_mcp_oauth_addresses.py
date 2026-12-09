"""Which addresses an MCP sign-in may reach, decided when each request connects.

Offline. Name lookups are answered from a table (``oauth_harness.resolve_as``),
and the function that opens the TCP connection is replaced, so a test sees
every address OpenAlgo would have dialled. Where a request must complete, the
replacement dials a small HTTP server on 127.0.0.1 instead.

What is pinned: a host named by a remote document is checked by the
addresses it resolves to, not by its name; it is dialled by the address that
was checked, so a second lookup cannot swap it; and TLS still checks the name.
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpcore
import pytest

from services.agent.mcp import oauth, oauth_discovery, oauth_http, oauth_store
from services.agent.mcp.oauth_discovery import AuthMetadata
from services.agent.mcp.oauth_http import NotSent
from services.agent.mcp.oauth_store import Record, Tokens

ROOT = Path(__file__).resolve().parents[1]
CONNECTOR = "https://mcp.example.com/mcp"
CONNECTOR_ADDRESS = "93.184.216.35"
PUBLIC = "93.184.216.34"


def _load(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


harness = _load("oauth_harness", ROOT / "test" / "fixtures" / "mcp" / "oauth_harness.py")


class Echo:
    """An HTTP server on 127.0.0.1 that answers every request with a small JSON object."""

    def __init__(self) -> None:
        self.hosts: list[str] = []
        echo = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: Any) -> None:
                pass

            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                echo.hosts.append(str(self.headers.get("Host")))
                data = json.dumps({"issuer": "x", "client_id": "c1"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = _answer
            do_POST = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = int(self.server.server_address[1])
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@dataclass
class Dialler:
    """Stands in for the TCP connect: records the address, then reaches ``echo`` or nothing."""

    echo: Echo | None = None
    dialled: list[tuple[str, int]] = field(default_factory=list)

    def __call__(
        self,
        address: str,
        port: int,
        timeout: float | None,
        local_address: str | None,
        socket_options: Any,
    ) -> httpcore.NetworkStream:
        self.dialled.append((address, port))
        if self.echo is None:
            raise httpcore.ConnectError("not dialled in this test")
        return httpcore.SyncBackend().connect_tcp("127.0.0.1", self.echo.port, timeout=timeout)

    def addresses(self) -> list[str]:
        return [address for address, _ in self.dialled]


@pytest.fixture
def echo() -> Iterator[Echo]:
    server = Echo()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def dialler(monkeypatch) -> Dialler:
    fake = Dialler()
    monkeypatch.setattr(oauth_http, "_dial", fake)
    return fake


def names(monkeypatch, table: dict[str, Any]) -> Any:
    return harness.resolve_as(monkeypatch, {"mcp.example.com": [CONNECTOR_ADDRESS], **table})


def every_request(url: str) -> list[Any]:
    """The three kinds of sign-in request to ``url``, each as it fails or answers."""
    outcomes: list[Any] = [oauth_http.get_json(url, connector_url=CONNECTOR)]
    for send in (
        lambda: oauth_http.post_form(url, {"grant_type": "x"}, connector_url=CONNECTOR),
        lambda: oauth_http.post_json(url, {"client_name": "x"}, connector_url=CONNECTOR),
    ):
        try:
            outcomes.append(send())
        except NotSent:
            outcomes.append("not sent")
    return outcomes


@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["10.0.0.5"],
        ["192.168.1.20"],
        ["169.254.169.254"],
        ["::1"],
        ["::ffff:127.0.0.1"],
        ["0.0.0.0"],
        [PUBLIC, "10.0.0.5"],
    ],
)
def test_a_name_a_public_server_names_is_refused_when_it_resolves_to_a_non_public_address(
    monkeypatch, dialler, addresses: list[str]
) -> None:
    names(monkeypatch, {"auth.example.com": addresses})
    assert every_request("https://auth.example.com/token") == [None, "not sent", "not sent"]
    assert dialler.dialled == []


@pytest.mark.parametrize("host", ["127.1", "0x7f.1", "2130706433", "0177.0.0.1"])
def test_a_host_written_as_an_odd_number_is_taken_as_the_address_it_means(
    monkeypatch, dialler, host: str
) -> None:
    names(monkeypatch, {})
    assert every_request(f"https://{host}/token") == [None, "not sent", "not sent"]
    assert dialler.dialled == []
    assert not oauth_discovery.is_allowed_discovery_url(
        f"https://{host}/token", "https://mcp.example.com"
    )


def test_a_number_host_is_dialled_as_the_address_it_means(dialler, echo) -> None:
    dialler.echo = echo
    own = f"http://127.0.0.1:{echo.port}/mcp"
    answer = oauth_http.get_json(f"http://127.1:{echo.port}/meta", connector_url=own)
    assert answer == {"issuer": "x", "client_id": "c1"}
    assert dialler.addresses() == ["127.0.0.1"]


def test_a_public_address_is_reached_by_the_address_that_was_checked(
    monkeypatch, dialler, echo
) -> None:
    dialler.echo = echo
    names(monkeypatch, {"auth.example.com": [PUBLIC]})
    answer = oauth_http.post_form(
        f"http://auth.example.com:{echo.port}/token", {"grant_type": "x"}, connector_url=CONNECTOR
    )
    assert answer.status == 200
    assert dialler.dialled == [(PUBLIC, echo.port)]
    assert echo.hosts == [f"auth.example.com:{echo.port}"]


def test_a_name_that_changes_its_answer_cannot_reach_the_second_address(
    monkeypatch, dialler, echo
) -> None:
    dialler.echo = echo
    resolver = names(
        monkeypatch,
        {"auth.example.com": lambda earlier: [PUBLIC] if earlier == 0 else ["10.0.0.5"]},
    )
    url = f"http://auth.example.com:{echo.port}/token"
    assert oauth_http.post_form(url, {"grant_type": "x"}, connector_url=CONNECTOR).status == 200
    assert resolver.lookups.count("auth.example.com") == 1
    with pytest.raises(NotSent):
        oauth_http.post_form(url, {"grant_type": "x"}, connector_url=CONNECTOR)
    assert dialler.addresses() == [PUBLIC]


def test_tls_checks_the_name_while_the_checked_address_is_dialled(monkeypatch) -> None:
    names(monkeypatch, {"auth.example.com": [PUBLIC]})
    seen: dict[str, Any] = {}

    class Stream(httpcore.NetworkStream):
        def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            return b""

        def write(self, buffer: bytes, timeout: float | None = None) -> None:
            pass

        def close(self) -> None:
            pass

        def start_tls(
            self, ssl_context: Any, server_hostname: str | None = None, timeout: float | None = None
        ) -> httpcore.NetworkStream:
            seen["server_hostname"] = server_hostname
            seen["checks_hostname"] = ssl_context.check_hostname
            raise httpcore.ConnectError("stopped after the handshake began")

        def get_extra_info(self, info: str) -> Any:
            return None

    def dial(address: str, port: int, *_args: Any) -> httpcore.NetworkStream:
        seen["address"] = (address, port)
        return Stream()

    monkeypatch.setattr(oauth_http, "_dial", dial)
    with pytest.raises(NotSent):
        oauth_http.post_form(
            "https://auth.example.com/token", {"grant_type": "x"}, connector_url=CONNECTOR
        )
    assert seen == {
        "address": (PUBLIC, 443),
        "server_hostname": "auth.example.com",
        "checks_hostname": True,
    }


def test_the_connectors_own_host_may_be_any_address_but_link_local(
    monkeypatch, dialler, echo
) -> None:
    dialler.echo = echo
    harness.resolve_as(monkeypatch, {"mcp.corp.example": ["10.0.0.9"]})
    own = f"http://mcp.corp.example:{echo.port}/mcp"
    answer = oauth_http.post_json(own, {"jsonrpc": "2.0"}, connector_url=own)
    assert answer.status == 200
    assert dialler.addresses() == ["10.0.0.9"]

    for metadata in ("https://169.254.169.254/mcp", "https://0xa9fea9fe/mcp"):
        with pytest.raises(NotSent):
            oauth_http.post_json(metadata, {"jsonrpc": "2.0"}, connector_url=metadata)
    assert dialler.addresses() == ["10.0.0.9"]


def _ips(*values: str) -> list[Any]:
    return [ipaddress.ip_address(value) for value in values]


@pytest.mark.parametrize(
    ("target", "connector", "allowed"),
    [
        (["93.184.216.34"], ["93.184.216.35"], True),
        (["10.0.0.5"], ["93.184.216.35"], False),
        (["127.0.0.1"], ["93.184.216.35"], False),
        (["10.0.0.5"], ["10.0.0.9"], True),
        (["93.184.216.34"], ["10.0.0.9"], True),
        (["127.0.0.1"], ["10.0.0.9"], False),
        (["127.0.0.1"], ["127.0.0.1"], True),
        (["10.0.0.5"], ["127.0.0.1"], True),
        (["169.254.169.254"], ["10.0.0.9"], False),
        (["169.254.169.254"], ["127.0.0.1"], False),
        (["224.0.0.1"], ["10.0.0.9"], False),
        (["10.0.0.5"], ["93.184.216.35", "10.0.0.9"], True),
        (["93.184.216.34"], [], False),
        ([], ["93.184.216.35"], False),
    ],
)
def test_who_may_reach_what(target: list[str], connector: list[str], allowed: bool) -> None:
    assert oauth_http.may_reach(_ips(*target), _ips(*connector)) is allowed


@pytest.fixture
def db(monkeypatch, tmp_path) -> Iterator[Any]:
    with harness.scratch_db(monkeypatch, tmp_path) as engine:
        yield engine


def test_a_token_endpoint_on_a_private_address_is_never_sent_a_refresh_token(
    monkeypatch, db, dialler
) -> None:
    names(monkeypatch, {"token.example.com": ["10.0.0.5"]})
    record = Record(
        url=CONNECTOR,
        state=oauth_store.SIGNED_IN,
        client_id="c1",
        token_endpoint="https://token.example.com/token",
        revocation_endpoint="https://token.example.com/revoke",
        tokens=Tokens(access="at-old", refresh="rt-old", expires_at=time.time() - 1),
    )
    oauth_store.put("fal", record, fresh=True)
    with pytest.raises(oauth.RenewUnavailable):
        oauth.access_token("fal", CONNECTOR)
    oauth.sign_out("fal", CONNECTOR)
    assert dialler.dialled == []


def test_a_registration_endpoint_on_this_computer_is_never_asked(monkeypatch, db, dialler) -> None:
    names(monkeypatch, {"auth.example.com": ["127.0.0.1"]})
    meta = AuthMetadata(
        issuer="https://auth.example.com",
        authorization_endpoint="https://auth.example.com/authorize",
        token_endpoint="https://auth.example.com/token",
        registration_endpoint="https://auth.example.com/register",
        resource=CONNECTOR,
        source="protected-resource",
    )
    monkeypatch.setattr(oauth, "_challenge", lambda url: None)
    monkeypatch.setattr(oauth_discovery, "discover", lambda url, challenge: meta)
    with pytest.raises(oauth.SignInError) as refused:
        oauth.start("fal", CONNECTOR, owner="o", origin=harness.ORIGIN)
    assert refused.value.status == 502
    assert dialler.dialled == []


def test_discovery_never_fetches_a_hint_that_resolves_to_this_computer(
    monkeypatch, dialler
) -> None:
    names(monkeypatch, {"meta.example.com": ["127.0.0.1"]})
    challenge = (
        'Bearer resource_metadata="https://meta.example.com/.well-known/oauth-protected-resource"'
    )
    assert oauth_discovery.discover(CONNECTOR, challenge) is None
    assert dialler.dialled
    assert set(dialler.addresses()) == {CONNECTOR_ADDRESS}
