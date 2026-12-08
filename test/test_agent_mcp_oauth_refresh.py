"""Renewing an MCP connector's OAuth token when the sign-in changes under it.

A token endpoint on 127.0.0.1 holds every request until the test answers it,
so a sign-out, a new sign-in or a restart can land while a renewal waits. The
rules pinned here: an answer for a sign-in that was replaced is ignored, a
refresh token that may have reached the server is never sent again (a
rotating server revokes the whole grant when it sees one twice), and one that
provably did not is sent again.
"""

from __future__ import annotations

import importlib.util
import json
import queue
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest

from services.agent.mcp import oauth, oauth_store
from services.agent.mcp.oauth_store import Record, Tokens

ROOT = Path(__file__).resolve().parents[1]
KEY = "docs"
RESOURCE = "https://docs.example.test/mcp"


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


@dataclass
class Pending:
    path: str
    form: dict[str, str]
    answer: queue.Queue = field(default_factory=lambda: queue.Queue(maxsize=1))

    def reply(self, status: int, body: dict[str, Any] | bytes) -> None:
        self.answer.put((status, body))

    def drop(self) -> None:
        self.answer.put(None)


class HeldEndpoint:
    """A token and revocation endpoint whose every request waits for the test's answer."""

    def __init__(self) -> None:
        self.requests: queue.Queue[Pending] = queue.Queue()
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: Any) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8")
                pending = Pending(self.path, {k: v[0] for k, v in parse_qs(body).items()})
                endpoint.requests.put(pending)
                answer = pending.answer.get(timeout=20)
                if answer is None:
                    self.close_connection = True
                    self.connection.close()
                    return
                status, payload = answer
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request: Any, client_address: Any) -> None:
                pass

        self.server = Server(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def next(self, timeout: float = 10.0) -> Pending:
        return self.requests.get(timeout=timeout)

    def idle(self) -> bool:
        return self.requests.empty()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def db(monkeypatch, tmp_path) -> Iterator[Any]:
    harness.resolve_as(
        monkeypatch, {"docs.example.test": ["127.0.0.1"], "other.example.test": ["127.0.0.1"]}
    )
    with harness.scratch_db(monkeypatch, tmp_path) as engine:
        yield engine


@pytest.fixture
def endpoint(db) -> Iterator[HeldEndpoint]:
    held = HeldEndpoint()
    try:
        yield held
    finally:
        held.close()


@pytest.fixture
def outcomes(monkeypatch) -> list[str]:
    """How each renewal ended, one entry per request to the token endpoint's flight."""
    seen: list[str] = []
    real = oauth._refresh

    def refresh(key: str, record: Record, forced: bool) -> tuple[str | None, str | None]:
        token, outcome = real(key, record, forced)
        if outcome is not None:
            seen.append(outcome)
        return token, outcome

    monkeypatch.setattr(oauth, "_refresh", refresh)
    return seen


def record(
    endpoint: HeldEndpoint, label: str, *, expires_at: float | None = None, url: str = RESOURCE
) -> Record:
    return Record(
        url=url,
        state=oauth_store.SIGNED_IN,
        client_id="fixture-client",
        token_endpoint=f"{endpoint.base}/token",
        revocation_endpoint=f"{endpoint.base}/revoke",
        tokens=Tokens(
            access=f"{label}-access",
            refresh=f"{label}-refresh",
            expires_at=time.time() - 1 if expires_at is None else expires_at,
        ),
    )


class Call:
    """``fn()`` on another thread, as the agent's call would run."""

    def __init__(self, fn: Callable[[], Any]) -> None:
        self.value: Any = None
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, args=(fn,), daemon=True)
        self.thread.start()

    def _run(self, fn: Callable[[], Any]) -> None:
        try:
            self.value = fn()
        except BaseException as exc:  # noqa: BLE001 - handed to the test
            self.error = exc

    def result(self) -> Any:
        self.thread.join(15)
        assert not self.thread.is_alive(), "the call never finished"
        if self.error is not None:
            raise self.error
        return self.value


def token_now(url: str = RESOURCE) -> Call:
    return Call(lambda: oauth.access_token(KEY, url))


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (
            200,
            {"access_token": "stale-access", "refresh_token": "stale-refresh", "expires_in": 3600},
        ),
        (400, {"error": "invalid_grant"}),
        (429, {"error": "slow_down"}),
    ],
)
def test_ignores_an_answer_after_a_new_sign_in_replaced_the_grant(
    endpoint, outcomes, status: int, body: dict[str, Any]
) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    pending = token_now()
    request = endpoint.next()
    assert request.form["refresh_token"] == "old-refresh"
    replacement = record(endpoint, "new", expires_at=time.time() + 3600)
    oauth_store.put(KEY, replacement, fresh=True)
    request.reply(status, body)
    assert pending.result() == "new-access"
    assert oauth_store.load(KEY, RESOURCE) == replacement
    assert outcomes == []


def test_does_not_recreate_a_forgotten_sign_in_when_its_refresh_is_refused(
    endpoint, outcomes
) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    pending = token_now()
    request = endpoint.next()
    oauth_store.delete(KEY)
    request.reply(400, {"error": "invalid_grant"})
    assert pending.result() is None
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_NONE
    assert harness.sign_in_rows(KEY) == []
    assert outcomes == []


def test_refreshes_a_replacement_grant_without_joining_the_previous_request(
    endpoint, outcomes
) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    old = token_now()
    old_request = endpoint.next()
    oauth_store.put(KEY, record(endpoint, "new"), fresh=True)
    new = token_now()
    new_request = endpoint.next()
    assert new_request.form["refresh_token"] == "new-refresh"
    old_request.reply(200, {"access_token": "stale-access", "expires_in": 3600})
    new_request.reply(
        200, {"access_token": "new-refreshed", "refresh_token": "new-rotated", "expires_in": 3600}
    )
    assert new.result() == "new-refreshed"
    assert old.result() == "new-refreshed"
    assert endpoint.idle()
    assert outcomes == ["refreshed"]


def test_never_shares_an_old_refresh_with_a_sign_in_at_another_address(endpoint) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    old = token_now()
    old_request = endpoint.next()
    other = "https://other.example.test/mcp"
    oauth_store.put(KEY, record(endpoint, "other", url=other), fresh=True)
    following = token_now(other)
    next_request = endpoint.next()
    assert next_request.form["resource"] == other
    assert next_request.form["refresh_token"] == "other-refresh"
    old_request.reply(200, {"access_token": "old-resource-access", "expires_in": 3600})
    assert old.result() is None
    next_request.reply(200, {"access_token": "other-access", "expires_in": 3600})
    assert following.result() == "other-access"


def test_never_presents_a_refresh_token_it_already_sent(endpoint) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    first = token_now()
    request = endpoint.next()
    assert request.form["refresh_token"] == "old-refresh"
    request.drop()
    with pytest.raises(oauth.RenewUnavailable):
        first.result()
    with pytest.raises(oauth.SignInNeeded):
        token_now().result()
    assert endpoint.idle()
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_NEEDS_SIGN_IN


def test_does_not_present_a_spent_refresh_token_after_a_restart(endpoint) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    first = token_now()
    endpoint.next().drop()
    with pytest.raises(oauth.RenewUnavailable):
        first.result()
    oauth.reset()
    with pytest.raises(oauth.SignInNeeded):
        token_now().result()
    assert endpoint.idle()
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_NEEDS_SIGN_IN


def test_presents_the_refresh_token_again_when_nothing_reached_the_server(db, outcomes) -> None:
    closed = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = closed.server_address[1]
    closed.server_close()
    dead = Record(
        url=RESOURCE,
        state=oauth_store.SIGNED_IN,
        client_id="fixture-client",
        token_endpoint=f"http://127.0.0.1:{port}/token",
        tokens=Tokens(access="old-access", refresh="old-refresh", expires_at=time.time() - 1),
    )
    oauth_store.put(KEY, dead, fresh=True)
    for _ in range(2):
        with pytest.raises(oauth.RenewUnavailable):
            oauth.access_token(KEY, RESOURCE)
    assert outcomes == ["unreachable", "unreachable"]
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_SIGNED_IN
    assert "mcp:docs:oauth:spent" not in harness.sign_in_rows(KEY)


def test_presents_the_refresh_token_again_after_an_answer_without_a_token(endpoint) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    first = token_now()
    endpoint.next().reply(503, {"error": "temporarily_unavailable"})
    with pytest.raises(oauth.RenewUnavailable):
        first.result()
    second = token_now()
    again = endpoint.next()
    assert again.form["refresh_token"] == "old-refresh"
    again.reply(200, {"access_token": "fresh-access", "refresh_token": "new-refresh"})
    assert second.result() == "fresh-access"


def test_presents_the_refresh_token_again_when_the_server_kept_it(endpoint) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    first = token_now()
    request = endpoint.next()
    assert request.form["refresh_token"] == "old-refresh"
    request.reply(200, {"access_token": "first-access"})
    assert first.result() == "first-access"

    refused = Call(lambda: oauth.token_refused(KEY, RESOURCE, "first-access"))
    again = endpoint.next()
    assert again.form["refresh_token"] == "old-refresh"
    again.reply(200, {"access_token": "second-access"})
    assert refused.result() == "refreshed"


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (
            200,
            json.dumps(
                {"access_token": "new-access", "refresh_token": "new-refresh", "pad": "x" * 70_000}
            ).encode(),
        ),
        (200, b"{not json"),
        (200, {"refresh_token": "new-refresh"}),
        (200, {"access_token": ""}),
        (400, {"error": "invalid_request"}),
        (403, {}),
    ],
    ids=["oversized", "not-json", "no-access-token", "empty-access-token", "400", "403"],
)
def test_an_answer_that_may_have_spent_the_token_never_lets_it_be_sent_again(
    endpoint, status: int, body: dict[str, Any] | bytes
) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    first = token_now()
    request = endpoint.next()
    assert request.form["refresh_token"] == "old-refresh"
    request.reply(status, body)
    with pytest.raises(oauth.SignInNeeded):
        first.result()
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_NEEDS_SIGN_IN
    assert oauth_store.is_spent(KEY, "old-refresh")
    oauth.reset()
    with pytest.raises(oauth.SignInNeeded):
        token_now().result()
    assert endpoint.idle()


@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_busy_or_failing_server_leaves_the_token_to_be_sent_again(endpoint, status: int) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    first = token_now()
    endpoint.next().reply(status, {"error": "temporarily_unavailable"})
    with pytest.raises(oauth.RenewUnavailable):
        first.result()
    assert not oauth_store.is_spent(KEY, "old-refresh")
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_SIGNED_IN


def test_signs_out_at_once_and_keeps_a_later_sign_in_when_revocation_completes(endpoint) -> None:
    oauth_store.put(KEY, record(endpoint, "old"), fresh=True)
    signing_out = Call(lambda: oauth.sign_out(KEY, RESOURCE))
    revocation = endpoint.next()
    assert revocation.path == "/revoke"
    assert revocation.form["token"] == "old-refresh"
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_NEEDS_SIGN_IN
    oauth_store.put(KEY, record(endpoint, "replacement", expires_at=time.time() + 3600), fresh=True)
    revocation.reply(200, {})
    signing_out.result()
    assert oauth.access_token(KEY, RESOURCE) == "replacement-access"


def refused(token: str = "old-access") -> Call:
    return Call(lambda: oauth.token_refused(KEY, RESOURCE, token))


RENEWED = {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600}


def test_two_refusals_of_one_token_share_one_renewal_and_keep_the_sign_in(
    endpoint, outcomes
) -> None:
    oauth_store.put(KEY, record(endpoint, "old", expires_at=time.time() + 3600), fresh=True)
    first = refused()
    request = endpoint.next()
    assert request.form["refresh_token"] == "old-refresh"
    second = refused()
    second.thread.join(0.5)
    request.reply(200, RENEWED)
    assert first.result() == "refreshed"
    assert second.result() == "refreshed"
    assert endpoint.idle()
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_SIGNED_IN
    assert oauth.access_token(KEY, RESOURCE) == "new-access"
    assert outcomes == [oauth.REFRESHED]


@pytest.mark.parametrize("status", [429, 503])
def test_a_refusal_after_a_renewal_that_failed_for_now_renews_again(
    endpoint, outcomes, status: int
) -> None:
    oauth_store.put(KEY, record(endpoint, "old", expires_at=time.time() + 3600), fresh=True)
    first = refused()
    endpoint.next().reply(status, {"error": "temporarily_unavailable"})
    assert first.result() == "unknown"
    second = refused()
    request = endpoint.next()
    assert request.path == "/token"
    assert request.form["refresh_token"] == "old-refresh"
    request.reply(200, RENEWED)
    assert second.result() == "refreshed"
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_SIGNED_IN
    assert outcomes == [oauth.UNREACHABLE, oauth.REFRESHED]


def test_a_refusal_of_the_token_a_renewal_just_issued_ends_the_sign_in(endpoint) -> None:
    oauth_store.put(KEY, record(endpoint, "old", expires_at=time.time() + 3600), fresh=True)
    first = refused()
    endpoint.next().reply(200, RENEWED)
    assert first.result() == "refreshed"
    again = refused("new-access")
    revocation = endpoint.next()
    assert revocation.path == "/revoke"
    revocation.reply(200, {})
    assert again.result() == "ended"
    assert oauth.auth_state(KEY, RESOURCE) == oauth.STATE_NEEDS_SIGN_IN
