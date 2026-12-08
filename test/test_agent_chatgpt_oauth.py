"""Sign in with ChatGPT, against a synthetic issuer on 127.0.0.1.

Nothing here talks to OpenAI. ``chatgpt_siwc_fakes.SyntheticIssuer`` signs its
own ID tokens with its own keys and plays the trader's browser on the authorize
page; the module is pointed at it with ``use_test_issuer``, which accepts only
a 127.0.0.1 origin. The record lives in a ``MemoryStore`` except in the one
case that checks the real encrypted ``ag_secret`` row in the test database.

The eventlet cases run in a subprocess, because ``monkey_patch()`` cannot be
undone; run them with ``uv run --with eventlet==0.41.2 pytest``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import sys
import textwrap
import threading
import time
from datetime import UTC, datetime
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest
from chatgpt_siwc_fakes import (
    ALL_SCOPES,
    DIRECT,
    ISSUED_CLIENT_ID,
    MemoryStore,
    SyntheticIssuer,
    browser_get,
)
from flask import Flask
from werkzeug.datastructures import Headers

import blueprints.agent as agent_routes
from limiter import limiter
from services.agent import chatgpt_oauth as oauth

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HOST_ID_PATTERN = re.compile(r"urn:uuid:[0-9a-f-]{36}")
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
WITHOUT_DIRECT = [scope for scope in ALL_SCOPES if scope != DIRECT]


@pytest.fixture
def store(monkeypatch):
    memory = MemoryStore()
    monkeypatch.setattr(oauth, "_store", memory)
    oauth._reset_for_tests()
    yield memory
    oauth._reset_for_tests()


@pytest.fixture
def issuer(store):
    server = SyntheticIssuer()
    oauth.use_test_issuer(server.origin)
    yield server
    oauth.use_test_issuer(None)
    server.close()


def query(url: str) -> dict[str, str]:
    return dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))


def callback_port(snapshot: oauth.LoginStatus) -> int:
    return urlsplit(query(snapshot.authorization_url)["redirect_uri"]).port


def wait_until_done(timeout: float = 15.0) -> oauth.LoginStatus:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = oauth.login_status()
        if snapshot.state in oauth.TERMINAL_LOGIN_STATES:
            return snapshot
        time.sleep(0.02)
    raise AssertionError(f"the sign-in stayed {oauth.login_status().state}")


def sign_in(issuer: SyntheticIssuer, **approve) -> tuple[oauth.LoginStatus, str]:
    snapshot = oauth.start_login()
    callback = issuer.approve(snapshot.authorization_url, **approve)
    status, _page = browser_get(callback)
    assert status == 200
    return wait_until_done(), callback


def seed(store: MemoryStore, record: dict) -> dict:
    store.put(record)
    store.settings[oauth.SETTING_HOST_ID] = record["host_id"]
    oauth._reset_for_tests()
    return record


def raw_request(port: int, data: bytes) -> tuple[int, bytes]:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(data)
        chunks = []
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
    reply = b"".join(chunks)
    return int(reply.split(b" ", 2)[1]), reply


def get_request(port: int, target: str, host: str | None = None, method: str = "GET") -> bytes:
    host = host if host is not None else f"127.0.0.1:{port}"
    return f"{method} {target} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode()


def connection_refused(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            return False
    except OSError:
        return True


def sign_in_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "chatgpt-sign-in" and t.is_alive()]


def wait_for_no_sign_in_thread(timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while sign_in_threads() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not sign_in_threads()


def test_first_registration_sends_every_documented_parameter(issuer, store):
    snapshot = oauth.start_login()
    url = snapshot.authorization_url
    params = query(url)
    port = callback_port(snapshot)

    assert url.startswith(f"{issuer.origin}/api/accounts/authorize?")
    assert set(params) == {
        "client_id",
        "ext_agent_host_id",
        "agent_name_hint",
        "response_type",
        "redirect_uri",
        "scope",
        "resource",
        "state",
        "nonce",
        "code_challenge_method",
        "code_challenge",
    }
    assert params["client_id"] == "dynamic_agent_client"
    assert params["agent_name_hint"] == "openalgo"
    assert HOST_ID_PATTERN.fullmatch(params["ext_agent_host_id"])
    assert params["ext_agent_host_id"] == store.settings[oauth.SETTING_HOST_ID]
    assert params["response_type"] == "code"
    assert params["redirect_uri"] == f"http://127.0.0.1:{port}/auth/callback"
    assert params["scope"] == SCOPE
    assert params["resource"] == f"{issuer.origin}/v1"
    assert len(params["state"]) >= 43 and len(params["nonce"]) >= 43
    assert params["state"] != params["nonce"]
    assert params["code_challenge_method"] == "S256"
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", params["code_challenge"])
    assert "localhost" not in url
    assert snapshot.state == oauth.LOGIN_PENDING
    assert snapshot.expires_at - snapshot.started_at == pytest.approx(900)


def test_the_real_endpoints_are_openais_documented_ones(store):
    oauth.use_test_issuer(None)
    snapshot = oauth.start_login()
    try:
        params = query(snapshot.authorization_url)
        assert snapshot.authorization_url.startswith(
            "https://auth.openai.com/api/accounts/authorize?"
        )
        assert params["resource"] == "https://api.openai.com/v1"
        assert oauth._token_url() == "https://auth.openai.com/api/accounts/oauth/token"
    finally:
        oauth.cancel_login()


def test_a_reauthorization_uses_the_issued_client_and_hints_the_account(issuer, store):
    record = seed(store, issuer.stored_record())

    params = query(oauth.start_login().authorization_url)

    assert params["client_id"] == ISSUED_CLIENT_ID
    assert "agent_name_hint" not in params
    assert "id_token_hint" not in params
    assert "prompt" not in params
    assert params["login_hint"] == "trader@example.com"
    assert params["ext_agent_host_id"] == record["host_id"]


def test_the_host_id_is_created_once_and_kept(issuer, store):
    first = query(oauth.start_login().authorization_url)["ext_agent_host_id"]
    second = query(oauth.start_login(force=True).authorization_url)["ext_agent_host_id"]
    oauth.forget(forget_account=True)
    third = query(oauth.start_login().authorization_url)["ext_agent_host_id"]

    assert first == second == third


def test_use_test_issuer_accepts_only_this_machine():
    for origin in (
        "https://auth.example.com",
        "http://localhost:9999",
        "http://127.0.0.1",
        "http://127.0.0.1:9999/path",
        "http://user@127.0.0.1:9999",
        "https://127.0.0.1:9999",
    ):
        with pytest.raises(ValueError):
            oauth.use_test_issuer(origin)
    assert oauth._issuer == oauth.ISSUER


def test_a_full_sign_in_stores_the_verified_account_and_tokens(issuer, store):
    store.legacy = True
    store.settings[oauth.SETTING_RECONNECT_REQUIRED] = "true"
    assert oauth.status()["reconnect_required"] is True

    snapshot = oauth.start_login()
    params = query(snapshot.authorization_url)
    callback = issuer.approve(snapshot.authorization_url)
    status, page = browser_get(callback)
    done = wait_until_done()

    assert status == 200
    assert "You can close this tab" in page
    assert "<script" not in page and "<img" not in page
    assert done.state == oauth.LOGIN_AUTHORISED, done.message

    exchange = issuer.token_posts("authorization_code")
    assert len(exchange) == 1
    assert set(exchange[0]) == {
        "grant_type",
        "client_id",
        "code",
        "code_verifier",
        "redirect_uri",
        "resource",
    }
    assert exchange[0]["client_id"] == ISSUED_CLIENT_ID
    assert exchange[0]["redirect_uri"] == params["redirect_uri"]
    assert exchange[0]["resource"] == f"{issuer.origin}/v1"
    assert oauth._challenge(exchange[0]["code_verifier"]) == params["code_challenge"]

    record = store.record()
    assert set(record) == {"client_id", "subject", "email", "host_id", "tokens"}
    assert record["client_id"] == ISSUED_CLIENT_ID
    assert record["subject"] == "user-1"
    assert record["email"] == "trader@example.com"
    assert record["host_id"] == params["ext_agent_host_id"]
    tokens = record["tokens"]
    assert set(tokens) == {"access", "refresh", "id", "scopes", "expires_at"}
    assert tokens["scopes"] == ALL_SCOPES
    assert tokens["expires_at"] == pytest.approx(time.time() + 3600, abs=30)

    shown = oauth.status()
    assert shown["authorised"] is True
    assert shown["signed_in"] is True
    assert shown["plan_usage_allowed"] is True
    assert shown["email"] == "trader@example.com"
    assert shown["transferred"] is False
    assert shown["reconnect_required"] is False
    assert store.legacy is False
    assert oauth.SETTING_RECONNECT_REQUIRED not in store.settings
    assert oauth.ensure_ready() == (True, None)
    assert oauth.access_token() == tokens["access"]
    wait_for_no_sign_in_thread()


def test_the_callback_page_is_plain_and_kept_out_of_caches(issuer, store):
    snapshot = oauth.start_login()
    callback = issuer.approve(snapshot.authorization_url)
    target = callback.split(f"127.0.0.1:{callback_port(snapshot)}", 1)[1]

    status, reply = raw_request(
        callback_port(snapshot), get_request(callback_port(snapshot), target)
    )
    head = reply.split(b"\r\n\r\n", 1)[0].decode().lower()

    assert status == 200
    assert "content-type: text/html; charset=utf-8" in head
    assert "cache-control: no-store" in head
    assert "referrer-policy: no-referrer" in head
    assert "content-security-policy: default-src 'none'" in head
    assert wait_until_done().state == oauth.LOGIN_AUTHORISED


def test_an_es256_id_token_is_accepted(issuer, store):
    issuer.knobs.exchange_key = "ec"

    done, _callback = sign_in(issuer)

    assert done.state == oauth.LOGIN_AUTHORISED, done.message


def test_a_reauthorization_without_a_client_id_uses_the_stored_one(issuer, store):
    seed(store, issuer.stored_record())

    done, _callback = sign_in(issuer, callback_client_id=None)

    assert done.state == oauth.LOGIN_AUTHORISED, done.message
    assert issuer.token_posts("authorization_code")[0]["client_id"] == ISSUED_CLIENT_ID


def test_a_wrong_state_is_refused_and_the_sign_in_keeps_waiting(issuer, store):
    snapshot = oauth.start_login()
    forged = issuer.approve(snapshot.authorization_url, state="not-the-state")

    status, page = browser_get(forged)

    assert status == 400
    assert "not valid" in page
    assert oauth.login_status().state == oauth.LOGIN_PENDING
    assert issuer.token_posts("authorization_code") == []

    status, _page = browser_get(issuer.approve(snapshot.authorization_url))
    assert status == 200
    assert wait_until_done().state == oauth.LOGIN_AUTHORISED


@pytest.mark.parametrize("duplicate", ["state", "code", "client_id"])
def test_a_repeated_parameter_is_refused(issuer, store, duplicate):
    snapshot = oauth.start_login()
    callback = issuer.approve(snapshot.authorization_url)
    value = query(callback)[duplicate]

    status, _page = browser_get(f"{callback}&{urlencode({duplicate: value})}")

    assert status == 400
    assert oauth.login_status().state == oauth.LOGIN_PENDING
    assert issuer.token_posts("authorization_code") == []


@pytest.mark.parametrize("host", ["localhost:{port}", "evil.example", "127.0.0.1", "127.0.0.1:1"])
def test_a_wrong_host_header_is_refused(issuer, store, host):
    snapshot = oauth.start_login()
    port = callback_port(snapshot)
    callback = issuer.approve(snapshot.authorization_url)
    target = callback.split(f"127.0.0.1:{port}", 1)[1]

    status, _reply = raw_request(port, get_request(port, target, host=host.format(port=port)))

    assert status == 400
    assert oauth.login_status().state == oauth.LOGIN_PENDING


def test_two_host_headers_are_refused(issuer, store):
    snapshot = oauth.start_login()
    port = callback_port(snapshot)
    target = issuer.approve(snapshot.authorization_url).split(f"127.0.0.1:{port}", 1)[1]
    request = (
        f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nHost: 127.0.0.1:{port}\r\n\r\n"
    ).encode()

    status, _reply = raw_request(port, request)

    assert status == 400
    assert oauth.login_status().state == oauth.LOGIN_PENDING


def test_only_get_on_the_callback_path_is_answered(issuer, store):
    snapshot = oauth.start_login()
    port = callback_port(snapshot)
    target = issuer.approve(snapshot.authorization_url).split(f"127.0.0.1:{port}", 1)[1]

    assert raw_request(port, get_request(port, target, method="POST"))[0] == 405
    assert raw_request(port, get_request(port, "/"))[0] == 404
    assert raw_request(port, get_request(port, "/auth/callback/more"))[0] == 404
    assert raw_request(port, get_request(port, "/auth/callback"))[0] == 400
    assert raw_request(port, b"garbage\r\n\r\n")[0] == 400
    assert oauth.login_status().state == oauth.LOGIN_PENDING

    assert raw_request(port, get_request(port, target))[0] == 200
    assert wait_until_done().state == oauth.LOGIN_AUTHORISED


def test_the_listener_takes_one_valid_callback_and_closes(issuer, store):
    snapshot = oauth.start_login()
    port = callback_port(snapshot)
    callback = issuer.approve(snapshot.authorization_url)

    assert browser_get(callback)[0] == 200
    assert wait_until_done().state == oauth.LOGIN_AUTHORISED
    wait_for_no_sign_in_thread()

    assert connection_refused(port)
    assert len(issuer.token_posts("authorization_code")) == 1


def test_a_denied_consent_stops_without_an_exchange(issuer, store):
    snapshot = oauth.start_login()

    status, page = browser_get(issuer.approve(snapshot.authorization_url, deny=True))
    done = wait_until_done()

    assert status == 200
    assert "not approved" in page
    assert done.state == oauth.LOGIN_FAILED
    assert "not approved" in done.message
    assert issuer.token_posts("authorization_code") == []
    assert store.record() is None
    assert query(oauth.start_login(force=True).authorization_url)["client_id"] == ISSUED_CLIENT_ID


def test_a_sign_in_without_plan_usage_fails_and_asks_for_consent_next_time(issuer, store):
    done, _callback = sign_in(issuer, scopes=WITHOUT_DIRECT)

    assert done.state == oauth.LOGIN_FAILED
    assert done.message == oauth.CONSENT_SENTENCE
    assert DIRECT not in store.record()["tokens"]["scopes"]
    assert oauth.ensure_ready() == (False, oauth.CONSENT_SENTENCE)
    shown = oauth.status()
    assert shown["signed_in"] is True
    assert shown["plan_usage_allowed"] is False
    assert shown["authorised"] is False
    with pytest.raises(oauth.ChatGptOAuthError, match="not allowed"):
        oauth.access_token()

    params = query(oauth.start_login().authorization_url)
    assert params["prompt"] == "consent"
    assert params["client_id"] == ISSUED_CLIENT_ID


def test_the_token_response_scope_decides_plan_usage(issuer, store):
    issuer.knobs.exchange_scope = " ".join(WITHOUT_DIRECT)

    done, _callback = sign_in(issuer)

    assert done.message == oauth.CONSENT_SENTENCE


def test_a_different_account_is_refused_on_reauthorization(issuer, store):
    record = seed(store, issuer.stored_record())

    done, _callback = sign_in(issuer, subject="user-2")

    assert done.state == oauth.LOGIN_FAILED
    assert "different account" in done.message
    assert store.record() == record


@pytest.mark.parametrize("returned", [None, "dynamic_agent_client", "bad id with spaces"])
def test_a_first_registration_needs_an_issued_client_id(issuer, store, returned):
    done, _callback = sign_in(issuer, callback_client_id=returned)

    assert done.state == oauth.LOGIN_FAILED
    assert "registering" in done.message
    assert issuer.token_posts("authorization_code") == []
    assert store.record() is None
    assert query(oauth.start_login().authorization_url)["client_id"] == "dynamic_agent_client"


def test_a_different_client_id_on_reauthorization_is_refused(issuer, store):
    record = seed(store, issuer.stored_record())

    done, _callback = sign_in(issuer, callback_client_id="app_someone_else")

    assert done.state == oauth.LOGIN_FAILED
    assert "different OpenAlgo registration" in done.message
    assert issuer.token_posts("authorization_code") == []
    assert store.record() == record


@pytest.mark.parametrize(
    "knob, value",
    [
        ("exchange_key", "rogue"),
        ("exchange_key", "none"),
        ("exchange_nonce", "not-the-nonce"),
        ("exchange_audience", "app_someone_else"),
    ],
)
def test_an_id_token_that_does_not_verify_is_refused(issuer, store, knob, value):
    setattr(issuer.knobs, knob, value)

    done, _callback = sign_in(issuer)

    assert done.state == oauth.LOGIN_FAILED
    assert "could not be verified" in done.message
    assert store.record() is None


def test_an_exchange_without_an_id_token_is_refused(issuer, store, monkeypatch):
    real = issuer._exchange

    def without_id(form):
        status, body = real(form)
        body.pop("id_token", None)
        return status, body

    monkeypatch.setattr(issuer, "_exchange", without_id)

    done, _callback = sign_in(issuer)

    assert done.state == oauth.LOGIN_FAILED
    assert store.record() is None


def test_a_failed_exchange_keeps_the_issued_client_for_the_retry(issuer, store):
    issuer.knobs.exchange_status = 400

    done, _callback = sign_in(issuer)

    assert done.state == oauth.LOGIN_FAILED
    assert store.record() is None
    params = query(oauth.start_login().authorization_url)
    assert params["client_id"] == ISSUED_CLIENT_ID
    assert "agent_name_hint" not in params

    issuer.knobs.exchange_status = None
    oauth.cancel_login()
    done, _callback = sign_in(issuer)
    assert done.state == oauth.LOGIN_AUTHORISED, done.message
    assert store.record()["client_id"] == ISSUED_CLIENT_ID
    assert {form["client_id"] for form in issuer.token_posts("authorization_code")} == {
        ISSUED_CLIENT_ID
    }


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_the_documented_callback_port_and_host():
    assert oauth.CALLBACK_HOST == "127.0.0.1"
    assert oauth.CALLBACK_PORT == 1455
    assert oauth.CALLBACK_PATH == "/auth/callback"


def test_the_listener_binds_127_0_0_1_on_the_preferred_port(issuer, store, monkeypatch):
    preferred = _free_port()
    monkeypatch.setattr(oauth, "CALLBACK_PORT", preferred)

    snapshot = oauth.start_login()

    assert callback_port(snapshot) == preferred
    assert oauth._flow.sock.getsockname() == ("127.0.0.1", preferred)


def test_the_listener_falls_back_to_a_free_port_when_the_preferred_one_is_taken(
    issuer, store, monkeypatch
):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        preferred = taken.getsockname()[1]
        monkeypatch.setattr(oauth, "CALLBACK_PORT", preferred)

        snapshot = oauth.start_login()
        port = callback_port(snapshot)

        assert port not in (preferred, 0)
        assert oauth._flow.sock.getsockname() == ("127.0.0.1", port)
        assert query(snapshot.authorization_url)["redirect_uri"] == (
            f"http://127.0.0.1:{port}/auth/callback"
        )
        assert browser_get(issuer.approve(snapshot.authorization_url))[0] == 200
        assert wait_until_done().state == oauth.LOGIN_AUTHORISED


def test_an_unanswered_sign_in_expires_and_closes_the_listener(issuer, store, monkeypatch):
    monkeypatch.setattr(oauth, "LOGIN_LIFETIME_SECONDS", 0.6)
    snapshot = oauth.start_login()

    done = wait_until_done()

    assert done.state == oauth.LOGIN_EXPIRED
    wait_for_no_sign_in_thread()
    assert connection_refused(callback_port(snapshot))


def test_cancel_closes_the_listener(issuer, store):
    snapshot = oauth.start_login()

    assert oauth.cancel_login() is True
    assert oauth.login_status().state == oauth.LOGIN_CANCELLED
    assert oauth.login_status().authorization_url == ""
    assert not sign_in_threads()
    assert connection_refused(callback_port(snapshot))
    assert oauth.cancel_login() is False


def test_a_second_start_reuses_the_pending_sign_in_and_force_replaces_it(issuer, store):
    first = oauth.start_login()
    again = oauth.start_login()
    forced = oauth.start_login(force=True)

    assert again.flow_id == first.flow_id
    assert again.authorization_url == first.authorization_url
    assert forced.flow_id != first.flow_id
    assert query(forced.authorization_url)["state"] != query(first.authorization_url)["state"]
    assert len(sign_in_threads()) == 1

    stale = issuer.approve(first.authorization_url)
    assert connection_refused(callback_port(first)) or browser_get(stale)[0] == 400
    assert oauth.login_status().state == oauth.LOGIN_PENDING


def test_concurrent_starts_open_one_listener(issuer, store, monkeypatch):
    binds = []
    real_bind = oauth._bind_listener

    def slow_bind():
        binds.append(1)
        time.sleep(0.1)
        return real_bind()

    monkeypatch.setattr(oauth, "_bind_listener", slow_bind)
    barrier = threading.Barrier(6)
    snapshots = []

    def start():
        barrier.wait()
        snapshots.append(oauth.start_login())

    threads = [threading.Thread(target=start) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert len(binds) == 1
    assert len(sign_in_threads()) == 1
    assert {s.flow_id for s in snapshots if s.flow_id} == {oauth.login_status().flow_id}


def test_a_fresh_access_token_needs_no_refresh(issuer, store):
    record = seed(store, issuer.stored_record())

    assert oauth.access_token() == record["tokens"]["access"]
    assert issuer.token_posts("refresh_token") == []


def test_an_expiring_token_is_refreshed_on_the_refresh_thread(issuer, store, monkeypatch):
    record = seed(store, issuer.stored_record(expires_in=30))
    threads = []
    real_refresh = oauth._HANDLERS["refresh"]

    def recording(client, payload):
        threads.append(threading.current_thread().name)
        return real_refresh(client, payload)

    monkeypatch.setitem(oauth._HANDLERS, "refresh", recording)

    token = oauth.access_token()

    saved = store.record()
    assert threads == ["chatgpt-refresh"]
    assert token != record["tokens"]["access"]
    assert token == saved["tokens"]["access"]
    assert saved["tokens"]["refresh"] != record["tokens"]["refresh"]
    assert saved["tokens"]["expires_at"] == pytest.approx(time.time() + 3600, abs=30)
    assert {key: saved[key] for key in ("client_id", "subject", "email", "host_id")} == {
        key: record[key] for key in ("client_id", "subject", "email", "host_id")
    }
    posts = issuer.token_posts("refresh_token")
    assert len(posts) == 1
    assert set(posts[0]) == {"grant_type", "client_id", "refresh_token", "resource"}
    assert posts[0]["client_id"] == ISSUED_CLIENT_ID
    assert posts[0]["resource"] == f"{issuer.origin}/v1"
    assert oauth.access_token() == token
    assert len(issuer.token_posts("refresh_token")) == 1


def test_concurrent_callers_share_one_refresh(issuer, store):
    record = seed(store, issuer.stored_record(expires_in=5))
    issuer.knobs.refresh_delay = 0.4
    barrier = threading.Barrier(8)
    results = []

    def call():
        barrier.wait()
        results.append(oauth.access_token())

    threads = [threading.Thread(target=call) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert len(results) == 8
    assert len(set(results)) == 1
    assert issuer.refresh_presented == [record["tokens"]["refresh"]]
    assert oauth._refresh_job is None


@pytest.mark.parametrize("code", sorted(oauth.TERMINAL_REFRESH_ERRORS))
def test_a_terminal_refresh_error_clears_the_tokens(issuer, store, code):
    record = seed(store, issuer.stored_record(expires_in=-10))
    issuer.knobs.refresh_status = 400
    issuer.knobs.refresh_error = code

    with pytest.raises(oauth.ChatGptOAuthError) as caught:
        oauth.access_token()

    assert str(caught.value) == oauth.SIGN_IN_AGAIN_SENTENCE
    saved = store.record()
    assert "tokens" not in saved
    assert saved == {key: record[key] for key in ("client_id", "subject", "email", "host_id")}
    assert oauth.ensure_ready() == (False, oauth.SIGN_IN_SENTENCE)
    assert oauth.status()["signed_in"] is False


@pytest.mark.parametrize("status, code", [(503, "server_error"), (500, "x"), (429, "slow_down")])
def test_a_transient_refresh_failure_keeps_the_tokens(issuer, store, status, code):
    record = seed(store, issuer.stored_record(expires_in=-10))
    issuer.knobs.refresh_status = status
    issuer.knobs.refresh_error = code

    with pytest.raises(oauth.ChatGptOAuthError, match="kept"):
        oauth.access_token()

    assert store.record() == record


def test_an_unreachable_issuer_keeps_the_tokens(issuer, store):
    record = seed(store, issuer.stored_record(expires_in=-10))
    issuer.close()

    with pytest.raises(oauth.ChatGptOAuthError, match="kept"):
        oauth.access_token()

    assert store.record() == record


def test_an_invalid_client_keeps_the_tokens_and_says_what_to_do(issuer, store):
    record = seed(store, issuer.stored_record(expires_in=-10))
    issuer.knobs.refresh_status = 401
    issuer.knobs.refresh_error = "invalid_client"

    with pytest.raises(oauth.ChatGptOAuthError, match="registration"):
        oauth.access_token()

    assert store.record() == record


@pytest.mark.parametrize(
    "knob, value",
    [("refresh_key", "rogue"), ("refresh_subject", "user-2"), ("refresh_key", "none")],
)
def test_an_unverifiable_successor_clears_the_tokens(issuer, store, knob, value):
    seed(store, issuer.stored_record(expires_in=-10))
    setattr(issuer.knobs, knob, value)

    with pytest.raises(oauth.ChatGptOAuthError, match="could not be verified"):
        oauth.access_token()

    assert "tokens" not in store.record()


def test_an_incomplete_successor_clears_the_tokens(issuer, store, monkeypatch):
    seed(store, issuer.stored_record(expires_in=-10))
    real = issuer._refresh

    def no_refresh_token(form):
        status, body = real(form)
        body.pop("refresh_token", None)
        return status, body

    monkeypatch.setattr(issuer, "_refresh", no_refresh_token)

    with pytest.raises(oauth.ChatGptOAuthError):
        oauth.access_token()

    assert "tokens" not in store.record()


def test_a_successor_without_an_id_token_keeps_the_verified_one(issuer, store):
    record = seed(store, issuer.stored_record(expires_in=-10))
    issuer.knobs.refresh_omit_id_token = True

    token = oauth.access_token()

    saved = store.record()["tokens"]
    assert saved["access"] == token
    assert saved["id"] == record["tokens"]["id"]


def test_earliest_refresh_at_is_honoured(issuer, store):
    later = time.time() + 300
    record = issuer.stored_record(expires_in=30)
    record["tokens"]["earliest_refresh_at"] = later
    seed(store, record)

    assert oauth.access_token() == record["tokens"]["access"]
    assert issuer.token_posts("refresh_token") == []

    expired = issuer.stored_record(expires_in=-5)
    expired["tokens"]["earliest_refresh_at"] = later
    seed(store, expired)
    with pytest.raises(oauth.ChatGptOAuthError, match="not ready"):
        oauth.access_token()
    assert issuer.token_posts("refresh_token") == []
    assert store.record() == expired


def test_earliest_refresh_at_from_the_issuer_is_kept(issuer, store):
    seed(store, issuer.stored_record(expires_in=-5))
    issuer.knobs.refresh_earliest_refresh_at = time.time() + 120

    oauth.access_token()

    assert store.record()["tokens"]["earliest_refresh_at"] == pytest.approx(
        issuer.knobs.refresh_earliest_refresh_at
    )


def test_a_refresh_that_cannot_be_saved_never_presents_the_spent_token_again(issuer, store):
    record = seed(store, issuer.stored_record(expires_in=-5))
    store.save_ok = False

    first = oauth.access_token()
    second = oauth.access_token()

    assert first == second
    assert issuer.refresh_presented == [record["tokens"]["refresh"]]


def test_no_sign_in_and_an_unreadable_record_say_so(store):
    with pytest.raises(oauth.ChatGptOAuthError) as caught:
        oauth.access_token()
    assert str(caught.value) == oauth.SIGN_IN_SENTENCE

    store.secret = "{not json"
    oauth._reset_for_tests()
    with pytest.raises(oauth.ChatGptOAuthError) as caught:
        oauth.access_token()
    assert str(caught.value) == oauth.UNREADABLE_SENTENCE
    assert oauth.ensure_ready() == (False, oauth.UNREADABLE_SENTENCE)

    store.put({"client_id": "dynamic_agent_client", "subject": "s", "host_id": "h"})
    oauth._reset_for_tests()
    assert oauth.ensure_ready() == (False, oauth.UNREADABLE_SENTENCE)


def test_disconnect_revokes_the_refresh_token(issuer, store):
    record = seed(store, issuer.stored_record())

    result = oauth.forget()

    assert result.removed is True and result.revoked is True and result.transferred is False
    assert issuer.revoked == [
        {
            "token": record["tokens"]["refresh"],
            "token_type_hint": "refresh_token",
            "client_id": ISSUED_CLIENT_ID,
        }
    ]
    assert store.record() == {
        key: record[key] for key in ("client_id", "subject", "email", "host_id")
    }
    assert oauth.status()["signed_in"] is False
    assert oauth.login_status().state == oauth.LOGIN_IDLE
    assert query(oauth.start_login().authorization_url)["client_id"] == ISSUED_CLIENT_ID


@pytest.mark.parametrize(
    "answers, revoked, posts",
    [([503, 503], False, 2), ([503, 200], True, 2), ([400], False, 1), ([200], True, 1)],
)
def test_revocation_is_tried_twice_and_the_tokens_go_either_way(
    issuer, store, answers, revoked, posts
):
    seed(store, issuer.stored_record())
    issuer.knobs.revoke_statuses = list(answers)

    result = oauth.forget()

    assert result.revoked is revoked
    assert len(issuer.revoked) == posts
    assert "tokens" not in store.record()
    if not revoked:
        assert "ChatGPT Settings" in result.message


@pytest.mark.parametrize(
    "endpoint",
    ["https://evil.example/oauth/revoke", "http://127.0.0.2:{port}/oauth/revoke", "/relative"],
)
def test_a_revocation_endpoint_on_another_origin_is_not_used(issuer, store, endpoint):
    seed(store, issuer.stored_record())
    issuer.knobs.revocation_endpoint = endpoint.format(port=issuer.port)

    result = oauth.forget()

    assert result.revoked is False
    assert issuer.revoked == []
    assert "tokens" not in store.record()


def test_forget_account_removes_the_registration_and_keeps_the_host_id(issuer, store):
    record = seed(store, issuer.stored_record())

    result = oauth.forget(forget_account=True)

    assert result.removed is True and result.revoked is True
    assert store.record() is None
    params = query(oauth.start_login().authorization_url)
    assert params["client_id"] == "dynamic_agent_client"
    assert params["ext_agent_host_id"] == record["host_id"]


def test_a_transferred_sign_in_is_cleared_without_a_remote_revocation(issuer, store):
    seed(store, issuer.stored_record(transferred=True))
    before = len(issuer.requests)

    result = oauth.forget()

    assert result.removed is True
    assert result.revoked is False
    assert result.transferred is True
    assert "ChatGPT Settings" in result.message
    assert len(issuer.requests) == before
    assert "tokens" not in store.record()


def test_disconnecting_nothing_is_harmless(issuer, store):
    result = oauth.forget()

    assert result.removed is False
    assert issuer.requests == []


def test_disconnect_stops_a_pending_sign_in(issuer, store):
    snapshot = oauth.start_login()

    oauth.forget()

    assert oauth.login_status().state == oauth.LOGIN_IDLE
    assert not sign_in_threads()
    assert connection_refused(callback_port(snapshot))


def test_a_transferred_record_is_verified_and_stored_with_this_servers_host_id(issuer, store):
    store.settings[oauth.SETTING_HOST_ID] = "urn:uuid:11111111-1111-4111-8111-111111111111"
    credential = issuer.credential_file()
    credential["ext_agent_host_id"] = "urn:uuid:22222222-2222-4222-8222-222222222222"

    summary = oauth.verify_and_store_record(credential)

    assert summary == {"email": "trader@example.com", "plan_usage_allowed": True}
    record = store.record()
    assert record["transferred"] is True
    assert record["host_id"] == "urn:uuid:11111111-1111-4111-8111-111111111111"
    assert record["subject"] == "user-1"
    assert record["tokens"]["refresh"] == credential["refresh_token"]
    assert oauth.status()["transferred"] is True
    assert oauth.access_token() == credential["access_token"]


def test_a_transferred_record_with_expires_in_and_saved_at_is_accepted(issuer, store):
    credential = issuer.credential_file()
    del credential["expires_at"]
    credential["expires_in"] = 3600
    credential["saved_at"] = datetime.now(UTC).isoformat()
    credential["scope"] = " ".join(credential.pop("scopes"))

    oauth.verify_and_store_record(credential)

    assert store.record()["tokens"]["expires_at"] == pytest.approx(time.time() + 3600, abs=30)


def _bad_credentials(issuer: SyntheticIssuer):
    def changed(**changes):
        credential = issuer.credential_file()
        for key, value in changes.items():
            if value is None:
                credential.pop(key, None)
            else:
                credential[key] = value
        return credential

    return {
        "dynamic client": changed(client_id="dynamic_agent_client"),
        "no refresh token": changed(refresh_token=None),
        "no id token": changed(id_token=None),
        "another issuer": changed(issuer="https://auth.example.com"),
        "not bearer": changed(token_type="mac"),
        "no plan usage": issuer.credential_file(scopes=WITHOUT_DIRECT),
        "forged signature": issuer.credential_file(key="rogue"),
        "another audience": issuer.credential_file(audience="app_someone_else"),
        "subject mismatch": changed(subject="user-9"),
    }


def test_a_transferred_record_that_does_not_verify_is_refused(issuer, store):
    for name, credential in _bad_credentials(issuer).items():
        with pytest.raises(oauth.ChatGptOAuthError) as caught:
            oauth.verify_and_store_record(credential)
        assert store.record() is None, name
        for value in credential.values():
            if isinstance(value, str) and len(value) > 20:
                assert value not in str(caught.value), name

    with pytest.raises(oauth.ChatGptOAuthError):
        oauth.verify_and_store_record(["not", "a", "record"])


def test_a_transferred_record_for_another_account_is_refused(issuer, store):
    record = seed(store, issuer.stored_record(subject="user-1"))

    with pytest.raises(oauth.ChatGptOAuthError, match="different account"):
        oauth.verify_and_store_record(issuer.credential_file(subject="user-2"))

    assert store.record() == record


def rotated_elsewhere(issuer: SyntheticIssuer, record: dict, *, expires_in: float) -> dict:
    """The row as another process leaves it after renewing ``record``: its token spent."""
    issuer.grants[record["tokens"]["refresh"]].used = True
    renewed = issuer.stored_record(
        client_id=record["client_id"],
        subject=record["subject"],
        email=record.get("email"),
        host_id=record["host_id"],
        expires_in=expires_in,
    )
    return {**record, "tokens": renewed["tokens"]}


def test_a_refresh_spends_the_token_another_process_saved_not_the_cached_one(issuer, store):
    record = seed(store, issuer.stored_record(expires_in=-10))
    assert oauth.ensure_ready()[0] is True
    elsewhere = rotated_elsewhere(issuer, record, expires_in=-10)
    store.put(elsewhere)

    token = oauth.access_token()

    assert issuer.refresh_presented == [elsewhere["tokens"]["refresh"]]
    saved = store.record()
    assert saved["tokens"]["access"] == token
    assert saved["tokens"]["refresh"] not in {
        record["tokens"]["refresh"],
        elsewhere["tokens"]["refresh"],
    }


def test_a_renewal_another_process_saved_is_used_without_renewing_again(issuer, store):
    record = seed(store, issuer.stored_record(expires_in=-10))
    assert oauth.ensure_ready()[0] is True
    elsewhere = rotated_elsewhere(issuer, record, expires_in=3600)
    store.put(elsewhere)

    assert oauth.access_token() == elsewhere["tokens"]["access"]
    assert issuer.refresh_presented == []
    assert store.record() == elsewhere


def test_a_spent_token_does_not_clear_a_renewal_saved_meanwhile(issuer, store, monkeypatch):
    record = seed(store, issuer.stored_record(expires_in=-10))
    elsewhere = rotated_elsewhere(issuer, record, expires_in=3600)
    real_grant = oauth._refresh_grant

    def raced(client, client_id, refresh_token):
        answer = real_grant(client, client_id, refresh_token)
        store.put(elsewhere)
        return answer

    monkeypatch.setattr(oauth, "_refresh_grant", raced)

    assert oauth.access_token() == elsewhere["tokens"]["access"]
    assert issuer.refresh_presented == [record["tokens"]["refresh"]]
    assert store.record() == elsewhere
    assert oauth.status()["signed_in"] is True


def test_a_spent_token_with_no_newer_renewal_still_clears_the_tokens(issuer, store):
    record = seed(store, issuer.stored_record(expires_in=-10))
    issuer.grants[record["tokens"]["refresh"]].used = True

    with pytest.raises(oauth.ChatGptOAuthError) as caught:
        oauth.access_token()

    assert str(caught.value) == oauth.SIGN_IN_AGAIN_SENTENCE
    assert "tokens" not in store.record()


def test_disconnect_revokes_the_token_another_process_saved(issuer, store):
    record = seed(store, issuer.stored_record())
    assert oauth.ensure_ready()[0] is True
    elsewhere = rotated_elsewhere(issuer, record, expires_in=3600)
    store.put(elsewhere)

    result = oauth.forget()

    assert result.revoked is True
    assert [form["token"] for form in issuer.revoked] == [elsewhere["tokens"]["refresh"]]
    assert "tokens" not in store.record()


def test_a_refresh_that_cannot_be_queued_fails_at_once_and_the_next_one_runs(
    issuer, store, monkeypatch
):
    record = seed(store, issuer.stored_record(expires_in=-10))
    monkeypatch.setattr(oauth, "REFRESH_WAIT_SECONDS", 2.0)
    real_enqueue = oauth._enqueue

    def refuse(job):
        raise oauth.ChatGptOAuthError(oauth._UNEXPECTED)

    monkeypatch.setattr(oauth, "_enqueue", refuse)
    started = time.monotonic()
    with pytest.raises(oauth.ChatGptOAuthError):
        oauth.access_token()
    assert time.monotonic() - started < 1.0
    assert oauth._refresh_job is None

    monkeypatch.setattr(oauth, "_enqueue", real_enqueue)
    token = oauth.access_token()

    assert token == store.record()["tokens"]["access"]
    assert issuer.refresh_presented == [record["tokens"]["refresh"]]


def test_removing_the_account_reports_a_row_that_could_not_be_deleted(issuer, store):
    record = seed(store, issuer.stored_record())
    store.delete_ok = False

    with pytest.raises(oauth.ChatGptOAuthError) as caught:
        oauth.forget(forget_account=True)

    assert str(caught.value) == oauth._SAVE_FAILED
    assert store.record() == record
    assert oauth.status()["account_saved"] is True

    store.secret = "{not json"
    oauth._reset_for_tests()
    with pytest.raises(oauth.ChatGptOAuthError) as caught:
        oauth.forget(forget_account=True)
    assert str(caught.value) == oauth._SAVE_FAILED

    store.delete_ok = True
    assert oauth.forget(forget_account=True).removed is True
    assert store.record() is None


def test_status_says_whether_an_account_is_saved(issuer, store):
    assert oauth.status()["account_saved"] is False
    seed(store, issuer.stored_record())
    assert oauth.status()["account_saved"] is True

    oauth.forget()
    shown = oauth.status()
    assert shown["signed_in"] is False
    assert shown["account_saved"] is True

    assert oauth.forget(forget_account=True).message == oauth._ACCOUNT_REMOVED_MESSAGE
    assert oauth.status()["account_saved"] is False


def test_after_removing_the_account_another_account_can_sign_in(issuer, store):
    record = seed(store, issuer.stored_record(subject="user-1"))
    oauth.forget()
    refused, _callback = sign_in(issuer, subject="user-2", email="other@example.com")
    assert refused.state == oauth.LOGIN_FAILED
    assert "remove the saved account" in refused.message
    assert store.record()["subject"] == "user-1"

    oauth.forget(forget_account=True)
    snapshot = oauth.start_login()
    params = query(snapshot.authorization_url)
    assert params["client_id"] == "dynamic_agent_client"
    assert params["ext_agent_host_id"] == record["host_id"]
    callback = issuer.approve(
        snapshot.authorization_url,
        subject="user-2",
        email="other@example.com",
        issue_client_id="app_issued_openalgo_2",
    )
    assert browser_get(callback)[0] == 200
    done = wait_until_done()

    assert done.state == oauth.LOGIN_AUTHORISED, done.message
    saved = store.record()
    assert saved["subject"] == "user-2"
    assert saved["client_id"] == "app_issued_openalgo_2"
    assert oauth.status()["email"] == "other@example.com"


def test_after_removing_the_account_another_account_can_be_transferred(issuer, store):
    seed(store, issuer.stored_record(subject="user-1"))
    oauth.forget(forget_account=True)

    oauth.verify_and_store_record(issuer.credential_file(subject="user-2"))

    assert store.record()["subject"] == "user-2"


def test_removing_the_account_drops_a_failed_sign_ins_issued_client(issuer, store):
    issuer.knobs.exchange_status = 400
    failed, _callback = sign_in(issuer)
    assert failed.state == oauth.LOGIN_FAILED
    oauth.cancel_login()

    oauth.forget(forget_account=True)

    assert query(oauth.start_login().authorization_url)["client_id"] == "dynamic_agent_client"


def test_a_record_uploaded_after_its_id_token_expired_is_renewed_and_kept(issuer, store):
    credential = issuer.credential_file(saved_ago=2 * 3600)

    summary = oauth.verify_and_store_record(credential)

    assert summary == {"email": "trader@example.com", "plan_usage_allowed": True}
    assert issuer.refresh_presented == [credential["refresh_token"]]
    saved = store.record()
    assert saved["transferred"] is True
    assert saved["subject"] == "user-1"
    assert saved["tokens"]["refresh"] != credential["refresh_token"]
    assert saved["tokens"]["id"] != credential["id_token"]
    assert saved["tokens"]["expires_at"] == pytest.approx(time.time() + 3600, abs=30)
    assert oauth.access_token() == saved["tokens"]["access"]
    assert len(issuer.refresh_presented) == 1


def test_a_record_with_a_live_id_token_is_kept_without_renewing(issuer, store):
    credential = issuer.credential_file(saved_ago=600)

    oauth.verify_and_store_record(credential)

    assert issuer.refresh_presented == []
    assert store.record()["tokens"]["refresh"] == credential["refresh_token"]


def test_a_record_older_than_a_refresh_token_lives_is_refused_untouched(issuer, store):
    credential = issuer.credential_file(saved_ago=oauth.REFRESH_TOKEN_LIFETIME_SECONDS + 3600)

    with pytest.raises(oauth.ChatGptOAuthError) as caught:
        oauth.verify_and_store_record(credential)

    assert str(caught.value) == oauth._IMPORT_ENDED
    assert caught.value.transient is False
    assert issuer.refresh_presented == []
    assert store.record() is None


@pytest.mark.parametrize(
    "knobs, sentence, transient",
    [
        ({"refresh_status": 400, "refresh_error": "invalid_grant"}, oauth._IMPORT_ENDED, False),
        (
            {"refresh_status": 400, "refresh_error": "refresh_token_reused"},
            oauth._IMPORT_ENDED,
            False,
        ),
        ({"refresh_status": 401, "refresh_error": "invalid_client"}, oauth._IMPORT_ENDED, False),
        ({"refresh_status": 503, "refresh_error": "server_error"}, oauth._IMPORT_CHECK_LATER, True),
        ({"refresh_subject": "user-2"}, oauth._UNVERIFIED, False),
        ({"refresh_key": "rogue"}, oauth._UNVERIFIED, False),
        ({"refresh_scope": " ".join(WITHOUT_DIRECT)}, oauth._IMPORT_NO_PLAN, False),
    ],
)
def test_a_late_record_whose_renewal_fails_is_refused(issuer, store, knobs, sentence, transient):
    credential = issuer.credential_file(saved_ago=2 * 3600)
    for name, value in knobs.items():
        setattr(issuer.knobs, name, value)

    with pytest.raises(oauth.ChatGptOAuthError) as caught:
        oauth.verify_and_store_record(credential)

    assert str(caught.value) == sentence
    assert caught.value.transient is transient
    assert store.record() is None
    for value in credential.values():
        if isinstance(value, str) and len(value) > 20:
            assert value not in str(caught.value)


def test_transient_failures_are_the_ones_worth_trying_again():
    for sentence in (oauth._RENEW_LATER, oauth._KEYS_UNAVAILABLE, oauth._IMPORT_SLOW):
        assert oauth.ChatGptOAuthError(sentence).transient is True
    for sentence in (oauth.SIGN_IN_AGAIN_SENTENCE, oauth._UNVERIFIED, oauth._IMPORT_INVALID):
        assert oauth.ChatGptOAuthError(sentence).transient is False


@pytest.mark.parametrize("peer", ["127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"])
def test_a_loopback_peer_with_no_forwarding_header_may_start(peer):
    assert oauth.direct_sign_in_refusal(peer, Headers()) is None


@pytest.mark.parametrize(
    "peer", ["192.168.1.5", "10.0.0.1", "203.0.113.9", "::ffff:10.0.0.1", "", None, "x"]
)
def test_a_remote_peer_may_not_start(peer):
    assert oauth.direct_sign_in_refusal(peer, Headers()) == oauth.LOOPBACK_ONLY_SENTENCE


@pytest.mark.parametrize("header", oauth.FORWARDING_HEADERS)
def test_any_forwarding_header_means_a_proxy(header):
    for value in ("203.0.113.9", "127.0.0.1", ""):
        refusal = oauth.direct_sign_in_refusal("127.0.0.1", Headers({header.lower(): value}))
        assert refusal == oauth.LOOPBACK_ONLY_SENTENCE


def test_the_refusal_points_at_the_transfer():
    sentence = oauth.LOOPBACK_ONLY_SENTENCE
    assert "transfer" in sentence
    assert "your own computer" in sentence


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    application = Flask(__name__)
    application.config.update(TESTING=True, SECRET_KEY="chatgpt-oauth-tests")
    application.register_blueprint(agent_routes.agent_bp)
    test_client = application.test_client()
    with test_client.session_transaction() as flask_session:
        flask_session["logged_in"] = True
        flask_session["user"] = "chatgpt-oauth-tests"
        flask_session["login_time"] = datetime.now(UTC).isoformat()
    return test_client


@pytest.mark.parametrize(
    "kwargs",
    [
        {"headers": {"X-Forwarded-For": "203.0.113.9"}},
        {"headers": {"X-Real-IP": "203.0.113.9"}},
        {"headers": {"Forwarded": "for=203.0.113.9"}},
        {"headers": {"CF-Connecting-IP": "203.0.113.9"}},
        {"environ_base": {"REMOTE_ADDR": "203.0.113.9"}},
    ],
)
def test_the_start_route_refuses_a_remote_or_proxied_browser(issuer, store, client, kwargs):
    response = client.post("/agent/api/chatgpt/login", json={}, **kwargs)

    assert response.status_code == 403
    body = response.get_json()
    assert body["message"] == oauth.LOOPBACK_ONLY_SENTENCE
    assert "authorization_url" not in body
    assert not sign_in_threads()
    assert oauth.login_status().state == oauth.LOGIN_IDLE


def test_the_routes_drive_a_whole_sign_in_and_return_no_secret(issuer, store, client):
    started = client.post("/agent/api/chatgpt/login", json={})
    body = started.get_json()
    assert started.status_code == 200
    url = body["authorization_url"]
    assert url.startswith(f"{issuer.origin}/api/accounts/authorize?")
    assert body["flow_id"] == body["data"]["flow_id"]
    assert body["expires_at"] == body["data"]["expires_at"]
    assert body["reused"] is False
    assert client.post("/agent/api/chatgpt/login", json={}).get_json()["reused"] is True

    params = query(url)
    callback = issuer.approve(url)
    assert browser_get(callback)[0] == 200
    assert wait_until_done().state == oauth.LOGIN_AUTHORISED
    record = store.record()
    secrets_shown = [
        params["state"],
        params["nonce"],
        params["code_challenge"],
        query(callback)["code"],
        issuer.token_posts("authorization_code")[0]["code_verifier"],
        record["tokens"]["access"],
        record["tokens"]["refresh"],
        record["tokens"]["id"],
    ]

    status = client.get("/agent/api/chatgpt/status")
    cancel = client.post("/agent/api/chatgpt/cancel")
    forget = client.delete("/agent/api/chatgpt/session", json={})

    assert status.get_json()["data"]["authorised"] is True
    assert status.get_json()["data"]["email"] == "trader@example.com"
    assert cancel.get_json()["stopped"] is False
    signed_out = forget.get_json()
    assert set(signed_out) == {"status", "removed", "revoked", "transferred", "message"}
    assert signed_out["removed"] is True
    assert signed_out["revoked"] is True
    assert signed_out["transferred"] is False
    for response in (status, cancel, forget):
        text = response.get_data(as_text=True)
        assert "authorize?" not in text
        for secret in secrets_shown:
            assert secret not in text


def test_the_forget_route_can_remove_the_account(issuer, store, client):
    seed(store, issuer.stored_record())

    response = client.delete("/agent/api/chatgpt/session", json={"forget_account": True})

    assert response.status_code == 200
    assert response.get_json()["removed"] is True
    assert store.record() is None


def test_a_start_that_cannot_open_a_port_is_a_500_with_the_sentence(store, client, monkeypatch):
    def refuse():
        raise oauth.ChatGptOAuthError("OpenAlgo could not open a local port. Try again.")

    monkeypatch.setattr(oauth, "_bind_listener", refuse)

    response = client.post("/agent/api/chatgpt/login", json={})

    assert response.status_code == 500
    assert response.get_json()["message"] == "OpenAlgo could not open a local port. Try again."
    assert response.get_json()["data"]["state"] == oauth.LOGIN_FAILED


def test_no_secret_reaches_a_log_a_status_or_a_repr(issuer, store, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    snapshot = oauth.start_login()
    params = query(snapshot.authorization_url)
    callback = issuer.approve(snapshot.authorization_url)
    browser_get(callback)
    assert wait_until_done().state == oauth.LOGIN_AUTHORISED
    signed_in = store.record()["tokens"]

    monkeypatch.setattr(oauth, "ACCESS_TOKEN_MARGIN_SECONDS", 7200)
    refreshed_access = oauth.access_token()
    monkeypatch.setattr(oauth, "ACCESS_TOKEN_MARGIN_SECONDS", 60)
    refreshed = store.record()["tokens"]
    shown = json.dumps(oauth.status())
    snapshot_repr = repr(oauth.login_status())
    signed_out = oauth.forget()

    secrets_seen = {
        params["state"],
        params["nonce"],
        params["code_challenge"],
        query(callback)["code"],
        issuer.token_posts("authorization_code")[0]["code_verifier"],
        signed_in["access"],
        signed_in["refresh"],
        signed_in["id"],
        refreshed["access"],
        refreshed["refresh"],
        refreshed["id"],
        refreshed_access,
    }
    surfaces = {
        "logs": caplog.text,
        "status": shown,
        "status after": json.dumps(oauth.status()),
        "snapshot repr": snapshot_repr,
        "start snapshot repr": repr(snapshot),
        "snapshot dict": json.dumps(snapshot.as_dict()),
        "sign-out": repr(signed_out) + json.dumps(signed_out.as_dict()),
        "job repr": repr(oauth._Job("refresh", refreshed)),
        "flow repr": repr(oauth._Flow(flow_id="f", state=params["state"], verifier="v" * 43)),
    }
    for name, text in surfaces.items():
        for secret in secrets_seen:
            assert secret not in text, f"a secret reached the {name}"
    assert "authorization_url" not in json.dumps(snapshot.as_dict())


def test_the_module_does_not_print():
    source = Path(oauth.__file__).read_text(encoding="utf-8")

    assert re.search(r"(?<![A-Za-z0-9_.])print\s*\(", source) is None


BORROWED = (
    "app_EMoamEEZ73f0CkXaXp7hrann",
    "codex_cli_rs",
    "chatgpt.com/backend-api",
    "backend-api",
    "litellm.llms.chatgpt",
    "deviceauth",
    "CHATGPT_TOKEN_DIR",
    ".codex/auth.json",
)
SCANNED = ("services", "blueprints", "frontend/src")
SKIPPED_DIRS = {"node_modules", "__pycache__", "dist", "build", ".vite"}
TEXT_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".css", ".html", ".md", ".txt"}


def test_nothing_of_the_borrowed_device_flow_remains():
    found = []
    for top in SCANNED:
        for directory, dirs, files in os.walk(PROJECT_ROOT / top):
            dirs[:] = [name for name in dirs if name not in SKIPPED_DIRS]
            for name in files:
                path = Path(directory) / name
                if path.suffix not in TEXT_SUFFIXES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                found.extend(
                    f"{path.relative_to(PROJECT_ROOT)}: {needle}"
                    for needle in BORROWED
                    if needle in text
                )
    assert found == []


def test_no_cli_credential_file_or_environment_token_is_used():
    source = Path(oauth.__file__).read_text(encoding="utf-8")

    for needle in ("auth.json", ".codex", "expanduser", "os.environ", "getenv", "open("):
        assert needle not in source, needle


def test_ensure_ready_and_status_do_no_network_work(issuer, store, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a readiness check reached the network")

    monkeypatch.setattr(oauth, "_new_client", forbidden)
    monkeypatch.setattr(oauth, "_request", forbidden)

    assert oauth.ensure_ready() == (False, oauth.SIGN_IN_SENTENCE)
    seed(store, issuer.stored_record(expires_in=-100))
    assert oauth.ensure_ready() == (True, None)
    assert oauth.is_authorised() is True
    assert oauth.status()["access_token_expired"] is True
    oauth.start_login()
    oauth.cancel_login()


def test_status_describes_the_sign_in_and_shows_none_of_it(issuer, store):
    record = seed(store, issuer.stored_record())

    shown = oauth.status()

    assert set(shown) == {
        "provider",
        "authorised",
        "signed_in",
        "account_saved",
        "plan_usage_allowed",
        "email",
        "fingerprint",
        "transferred",
        "access_token_expires_at",
        "access_token_expired",
        "reconnect_required",
        "message",
        "login",
    }
    assert shown["fingerprint"].startswith("...")
    assert record["client_id"] not in json.dumps(shown)
    for value in record["tokens"].values():
        if isinstance(value, str):
            assert value not in json.dumps(shown)


def test_the_record_is_encrypted_in_the_agent_database(issuer, monkeypatch):
    from database import agent_db

    agent_db.init_db()
    previous_host = agent_db.get_setting(oauth.SETTING_HOST_ID)
    agent_db.delete_secret(oauth.SECRET_NAME)
    monkeypatch.setattr(oauth, "_store", oauth._AgentDbStore())
    oauth._reset_for_tests()
    try:
        done, _callback = sign_in(issuer)
        assert done.state == oauth.LOGIN_AUTHORISED, done.message

        row = agent_db.db_session.query(agent_db.AgSecret).filter_by(name=oauth.SECRET_NAME).one()
        record = json.loads(agent_db.get_secret(oauth.SECRET_NAME))
        assert record["tokens"]["refresh"] not in row.ciphertext
        assert "client_id" not in row.ciphertext
        assert record["client_id"] == ISSUED_CLIENT_ID
        assert record["host_id"] == agent_db.get_setting(oauth.SETTING_HOST_ID)

        assert oauth.forget(forget_account=True).removed is True
        assert agent_db.get_secret(oauth.SECRET_NAME) is None
    finally:
        oauth._reset_for_tests()
        agent_db.delete_secret(oauth.SECRET_NAME)
        if previous_host is None:
            agent_db.delete_setting(oauth.SETTING_HOST_ID)
        agent_db.db_session.remove()


def test_the_prefix_alone_separates_a_plan_turn_from_a_metered_one():
    assert oauth.is_subscription_model("chatgpt/gpt-5.4") is True
    assert oauth.is_subscription_model("openai/gpt-5.4") is False
    assert oauth.is_subscription_model("") is False
    assert oauth.is_subscription_model(None) is False
    assert oauth.billing_mode("chatgpt/gpt-5.4") == oauth.BILLING_SUBSCRIPTION
    assert oauth.billing_mode("openai/gpt-5.4") == oauth.BILLING_METERED


def test_a_plan_turn_is_never_reported_as_free_or_priced():
    assert oauth.apply_billing("chatgpt/gpt-5.4", 0.0) == (oauth.BILLING_SUBSCRIPTION, None)
    assert oauth.apply_billing("chatgpt/gpt-5.4", 0.0123) == (oauth.BILLING_SUBSCRIPTION, None)
    assert oauth.apply_billing("ollama/llama3", 0.0) == (oauth.BILLING_METERED, 0.0)
    assert oauth.apply_billing("openai/gpt-5.4", 0.01) == (oauth.BILLING_METERED, 0.01)


def test_the_resolved_model_name_keeps_a_plan_turn_on_the_plan():
    assert oauth.is_subscription_turn("gpt-5.4", "chatgpt/gpt-5.4") is True
    assert oauth.is_subscription_turn("gpt-5.4", "openai/gpt-5.4") is False
    assert oauth.apply_billing("gpt-5.4", 0.01, resolved_model_id="chatgpt/gpt-5.4") == (
        oauth.BILLING_SUBSCRIPTION,
        None,
    )
    assert oauth.apply_billing("gpt-5.4", 0.01, resolved_model_id="openai/gpt-5.4") == (
        oauth.BILLING_METERED,
        0.01,
    )


requires_eventlet = pytest.mark.skipif(
    find_spec("eventlet") is None,
    reason="eventlet is installed by the production installer, not by pyproject",
)

PREAMBLE = """
import eventlet
eventlet.monkey_patch()

import json
import os
import sys
import time

sys.path[:0] = [os.environ["OA_TEST_REPO"], os.environ["OA_TEST_DIR"]]

from utils import real_threading

real_threading.start_hub_worker()

from chatgpt_siwc_fakes import MemoryStore
from services.agent import chatgpt_oauth as oauth

store = MemoryStore()
oauth._store = store
oauth.use_test_issuer(os.environ["OA_TEST_ISSUER"])

TICK = 0.02


def hub_ticker():
    ticks = []

    def loop():
        while True:
            ticks.append(time.monotonic())
            eventlet.sleep(TICK)

    return eventlet.spawn(loop), ticks


def longest_gap(ticks, start, end):
    inside = [start] + [t for t in ticks if start <= t <= end] + [end]
    return max(b - a for a, b in zip(inside, inside[1:]))
"""


def run_case(
    issuer: SyntheticIssuer, tmp_path: Path, body: str, **env
) -> subprocess.CompletedProcess:
    environment = dict(os.environ)
    environment.update(
        OA_TEST_REPO=str(PROJECT_ROOT),
        OA_TEST_DIR=str(PROJECT_ROOT / "test"),
        OA_TEST_ISSUER=issuer.origin,
        LOG_TO_FILE="False",
        LOG_DIR=str(tmp_path / "log"),
        **env,
    )
    return subprocess.run(
        [sys.executable, "-c", PREAMBLE + textwrap.dedent(body)],
        capture_output=True,
        text=True,
        timeout=180,
        env=environment,
        cwd=str(PROJECT_ROOT),
    )


def assert_ok(result: subprocess.CompletedProcess) -> None:
    assert "OK" in result.stdout, result.stdout[-3000:] + result.stderr[-3000:]


@pytest.fixture
def parent_issuer():
    server = SyntheticIssuer()
    yield server
    server.close()


@requires_eventlet
def test_a_real_wait_on_the_hub_freezes_every_greenlet(parent_issuer, tmp_path):
    """The defect, so the cases below cannot pass vacuously."""
    result = run_case(
        parent_issuer,
        tmp_path,
        """
        g, ticks = hub_ticker()
        eventlet.sleep(0.1)
        done = real_threading.Event()
        start = time.monotonic()
        done.wait(0.5)
        end = time.monotonic()
        g.kill()
        gap = longest_gap(ticks, start, end)
        assert gap >= 0.45, f"a real wait on the hub should freeze it, longest gap {gap:.2f}s"
        print("OK")
        """,
    )
    assert_ok(result)


@requires_eventlet
def test_starting_and_cancelling_a_sign_in_keeps_the_hub_ticking(parent_issuer, tmp_path):
    result = run_case(
        parent_issuer,
        tmp_path,
        """
        g, ticks = hub_ticker()
        eventlet.sleep(0.1)

        start = time.monotonic()
        snapshot = oauth.start_login()
        elapsed = time.monotonic() - start
        assert elapsed < 0.5, elapsed
        assert snapshot.authorization_url.startswith(
            os.environ["OA_TEST_ISSUER"] + "/api/accounts/authorize?"
        )
        flow = oauth._flow
        assert type(flow.sock).__module__ == "socket", type(flow.sock)
        assert flow.thread.name == "chatgpt-sign-in"

        eventlet.sleep(0.6)
        assert oauth.cancel_login() is True
        eventlet.sleep(0.05)
        end = time.monotonic()
        g.kill()

        assert not flow.thread.is_alive()
        gap = longest_gap(ticks, start, end)
        assert gap < 0.2, f"the hub stalled for {gap:.2f}s"
        print("OK")
        """,
    )
    assert_ok(result)


@requires_eventlet
def test_two_greenlets_needing_a_refresh_make_one_while_the_hub_ticks(parent_issuer, tmp_path):
    record = parent_issuer.stored_record(expires_in=5)
    parent_issuer.knobs.refresh_delay = 0.6
    result = run_case(
        parent_issuer,
        tmp_path,
        """
        record = json.loads(os.environ["OA_TEST_RECORD"])
        store.put(record)

        g, ticks = hub_ticker()
        eventlet.sleep(0.1)
        results = []

        def call():
            results.append(oauth.access_token())

        start = time.monotonic()
        workers = [eventlet.spawn(call) for _ in range(2)]
        for worker in workers:
            worker.wait()
        end = time.monotonic()
        g.kill()

        assert len(results) == 2 and results[0] == results[1]
        assert results[0] != record["tokens"]["access"]
        assert store.record()["tokens"]["access"] == results[0]
        assert end - start >= 0.55, end - start
        gap = longest_gap(ticks, start, end)
        assert gap < 0.2, f"the hub stalled for {gap:.2f}s"
        print("OK")
        """,
        OA_TEST_RECORD=json.dumps(record),
    )
    assert_ok(result)
    assert parent_issuer.refresh_presented == [record["tokens"]["refresh"]]
