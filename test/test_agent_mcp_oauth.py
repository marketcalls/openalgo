"""OAuth sign-in for custom MCP connectors: the flow, the tokens, and the callback's checks.

Offline. A fake MCP server with its own authorization server runs on
127.0.0.1 (``test/fixtures/mcp/fake_oauth_server.py``); the tests act as the
browser by fetching its authorize page and handing the redirect back to
:func:`services.agent.mcp.oauth.callback`. The sign-in is kept in a scratch
SQLite file per test.
"""

from __future__ import annotations

import importlib.util
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from services.agent.mcp import oauth, oauth_store
from services.agent.mcp.oauth import CALLBACK_PATH, SignInError, SignInNeeded

ROOT = Path(__file__).resolve().parents[1]


def finish(owner: str | None, args: Any) -> tuple[int, str]:
    """Come back with ``args``, and confirm on the check page when it is shown."""
    returned = oauth.callback(owner, args)
    if not returned.flow_id:
        return returned.status, returned.text
    try:
        return oauth.confirm(owner, returned.flow_id)
    except oauth.SignInError as ended:
        return ended.status, str(ended)


def _load(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


fakes = _load("fake_oauth_server", ROOT / "test" / "fixtures" / "mcp" / "fake_oauth_server.py")
harness = _load("oauth_harness", ROOT / "test" / "fixtures" / "mcp" / "oauth_harness.py")

ORIGIN = harness.ORIGIN
KEY = harness.KEY
ALICE = "owner-alice-0123456789"
BOB = "owner-bob-9876543210"


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def db(monkeypatch, tmp_path) -> Iterator[Any]:
    with harness.scratch_db(monkeypatch, tmp_path) as engine:
        yield engine


@pytest.fixture
def clock(monkeypatch) -> Clock:
    import time

    fake = Clock(time.time())
    monkeypatch.setattr(oauth, "_now", fake)
    return fake


def serve(**knobs: Any) -> Any:
    return fakes.FakeOAuthServer(**knobs)


@pytest.fixture
def fake(db) -> Iterator[Any]:
    with serve() as server:
        harness.add_connector(server.url)
        yield server


def start(server: Any, owner: str = ALICE) -> dict[str, Any]:
    return oauth.start(KEY, server.url, owner=owner, origin=ORIGIN)


def approve(server: Any, started: dict[str, Any]) -> dict[str, list[str]]:
    return harness.query_of(server.authorize(started["authorization_url"]))


def signed_in(server: Any, owner: str = ALICE) -> dict[str, Any]:
    started = start(server, owner)
    status, text = finish(owner, approve(server, started))
    assert (status, text) == (200, oauth.SIGNED_IN_PAGE)
    return started


def saved_tokens(server: Any) -> oauth_store.Tokens:
    record = oauth_store.load(KEY, server.url)
    assert record is not None and record.tokens is not None
    return record.tokens


def flow_state(started: dict[str, Any], owner: str = ALICE) -> str:
    return oauth.status(KEY, started["flow_id"], owner)["state"]


def test_signs_in_through_the_browser_and_returns_a_working_token(fake) -> None:
    started = start(fake)
    assert started["state"] == "waiting"
    params = {k: v[0] for k, v in parse_qs(urlsplit(started["authorization_url"]).query).items()}
    assert params["redirect_uri"] == f"{ORIGIN}{CALLBACK_PATH}"
    assert params["code_challenge_method"] == "S256"
    assert params["resource"] == fake.url
    assert params["scope"] == "mcp:tools offline_access"
    assert "code_verifier" not in params
    assert fake.registrations[0]["client_name"] == "OpenAlgo"
    assert fake.registrations[0]["redirect_uris"] == [f"{ORIGIN}{CALLBACK_PATH}"]
    assert fake.registrations[0]["token_endpoint_auth_method"] == "none"

    assert finish(ALICE, approve(fake, started)) == (200, oauth.SIGNED_IN_PAGE)
    assert flow_state(started) == "succeeded"
    assert oauth.auth_state(KEY, fake.url) == oauth.STATE_SIGNED_IN
    token = oauth.access_token(KEY, fake.url)
    assert token in fake.live_access_tokens()
    assert fake.token_forms[0]["resource"] == fake.url
    assert harness.sign_in_rows() == [
        "mcp:fal:oauth",
        "mcp:fal:oauth:access",
        "mcp:fal:oauth:refresh",
    ]


def test_reuses_the_waiting_flow_when_the_same_browser_starts_twice(fake) -> None:
    first = start(fake)
    again = start(fake)
    assert again["flow_id"] == first["flow_id"]
    assert fake.counts["register"] == 1


def test_isolates_start_status_cancel_and_callback_by_browser_session(fake) -> None:
    started = start(fake, ALICE)
    with pytest.raises(SignInError) as refused:
        start(fake, BOB)
    assert refused.value.status == 409
    args = approve(fake, started)
    with pytest.raises(SignInError) as hidden:
        oauth.status(KEY, started["flow_id"], BOB)
    assert hidden.value.status == 404
    with pytest.raises(SignInError):
        oauth.cancel(KEY, started["flow_id"], BOB)
    assert finish(BOB, args) == (400, oauth.INVALID_CALLBACK)
    assert finish(None, args) == (400, oauth.INVALID_CALLBACK)
    assert fake.counts["token"] == 0
    assert finish(ALICE, args)[0] == 200


def test_a_wrong_state_keeps_the_sign_in_waiting(fake) -> None:
    started = start(fake)
    args = approve(fake, started)
    assert finish(ALICE, {**args, "state": ["wrong"]}) == (400, oauth.INVALID_CALLBACK)
    assert flow_state(started) == "waiting"
    assert fake.counts["token"] == 0


def test_expires_a_sign_in_nobody_finishes(fake, clock) -> None:
    started = start(fake)
    args = approve(fake, started)
    clock.now += oauth.FLOW_LIFETIME_S + 1
    assert flow_state(started) == "expired"
    assert finish(ALICE, args)[0] in (400, 409)
    assert fake.counts["token"] == 0
    assert oauth.auth_state(KEY, fake.url) == oauth.STATE_NONE


def test_does_not_expire_a_sign_in_whose_code_is_being_spent(db, clock) -> None:
    gate = threading.Event()
    with serve(before_token=gate) as server:
        harness.add_connector(server.url)
        started = start(server)
        args = approve(server, started)
        answer: list[tuple[int, str]] = []
        worker = threading.Thread(target=lambda: answer.append(finish(ALICE, args)))
        worker.start()
        _wait_for(lambda: server.token_forms)
        clock.now += oauth.FLOW_LIFETIME_S + 1
        assert flow_state(started) == "waiting"
        gate.set()
        worker.join(10)
        assert answer == [(200, oauth.SIGNED_IN_PAGE)]


def test_reports_a_denied_sign_in_without_the_servers_words(db) -> None:
    with serve(deny=True) as server:
        harness.add_connector(server.url)
        started = start(server)
        args = approve(server, started)
        args["error_description"] = ["private reason"]
        status, text = finish(ALICE, args)
        assert status == 400
        assert text == "Sign-in was not approved. You can close this tab."
        assert "private" not in str(oauth.status(KEY, started["flow_id"], ALICE))
        assert server.counts["token"] == 0


def test_explains_a_server_that_registers_no_apps(db) -> None:
    with serve(no_registration=True) as server:
        harness.add_connector(server.url)
        with pytest.raises(SignInError) as refused:
            start(server)
        assert str(refused.value) == oauth.NO_REGISTRATION


def test_explains_a_server_that_signs_in_apps_by_a_metadata_document(db) -> None:
    with serve(no_registration=True, client_id_metadata_document=True) as server:
        harness.add_connector(server.url)
        with pytest.raises(SignInError) as refused:
            start(server)
        assert str(refused.value) == oauth.NO_REGISTRATION_CIMD


def test_shows_the_servers_reason_when_it_refuses_to_register(db) -> None:
    with serve(register_refusal=(429, "Too  many\nregistrations.", "3600")) as server:
        harness.add_connector(server.url)
        with pytest.raises(SignInError) as refused:
            start(server)
        assert str(refused.value) == (
            "This server would not register OpenAlgo for sign-in (HTTP 429): Too many "
            "registrations. It asked to wait: Retry-After 3600 seconds. Try again later."
        )


def test_keeps_the_plain_refusal_when_the_server_gives_no_reason(db) -> None:
    with serve(register_refusal=(400, None, None)) as server:
        harness.add_connector(server.url)
        with pytest.raises(SignInError) as refused:
            start(server)
        assert str(refused.value) == (
            "This server would not register OpenAlgo for sign-in. Try again later."
        )


def test_refuses_a_server_that_does_not_use_oauth(db) -> None:
    with serve(oauth=False, metadata=False) as server:
        harness.add_connector(server.url)
        with pytest.raises(SignInError) as refused:
            start(server)
        assert str(refused.value) == oauth.NOT_OAUTH
        assert oauth.auth_state(KEY, server.url) == oauth.STATE_NONE


def test_registers_a_fresh_client_for_every_sign_in(fake) -> None:
    signed_in(fake)
    oauth.sign_out(KEY, fake.url)
    signed_in(fake)
    assert fake.counts["register"] == 2
    ids = {form["client_id"] for form in fake.token_forms}
    assert len(ids) == 2


def test_accepts_an_iss_listed_with_a_trailing_slash(db) -> None:
    with serve(list_issuer_with_slash=True, return_iss=True) as server:
        harness.add_connector(server.url)
        signed_in(server)
        assert oauth.auth_state(KEY, server.url) == oauth.STATE_SIGNED_IN


def test_refuses_an_iss_that_names_another_issuer(db) -> None:
    with serve(claim_issuer="https://attacker.example") as server:
        harness.add_connector(server.url)
        started = start(server)
        status, text = finish(ALICE, approve(server, started))
        assert (status, text) == (400, oauth.INVALID_OR_EXPIRED)
        assert flow_state(started) == "waiting"
        assert server.counts["token"] == 0


def test_rejects_malformed_callbacks_without_spending_the_flow(fake) -> None:
    started = start(fake)
    args = approve(fake, started)
    variants = [
        {**args, "code": [args["code"][0], "duplicate"]},
        {**args, "state": [args["state"][0], args["state"][0]]},
        {**args, "error": ["access_denied"]},
        {**args, "iss": ["https://wrong.example"]},
        {**args, "code": ["x" * (oauth.MAX_CODE_CHARS + 1)]},
        {"state": args["state"]},
    ]
    for invalid in variants:
        status, text = finish(ALICE, invalid)
        assert status == 400, invalid.keys()
        assert text == oauth.INVALID_OR_EXPIRED
        assert flow_state(started) == "waiting"
    assert fake.counts["token"] == 0
    assert finish(ALICE, args) == (200, oauth.SIGNED_IN_PAGE)


@pytest.mark.parametrize("action", ["cancel", "forget", "replace"])
def test_rejects_a_callback_after_the_sign_in_ended(fake, action: str) -> None:
    started = start(fake)
    args = approve(fake, started)
    if action == "cancel":
        oauth.cancel(KEY, started["flow_id"], ALICE)
    elif action == "forget":
        oauth.forget(KEY)
    else:
        oauth.sign_out(KEY, fake.url)
    assert finish(ALICE, args)[0] in (400, 409)
    assert fake.counts["token"] == 0
    assert oauth.auth_state(KEY, fake.url) != oauth.STATE_SIGNED_IN


def test_an_unexpected_failure_while_completing_ends_the_sign_in(fake, monkeypatch) -> None:
    started = start(fake)
    args = approve(fake, started)
    real = oauth._complete

    def broken(flow: Any, answer: Any) -> Any:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(oauth, "_complete", broken)
    with pytest.raises(RuntimeError):
        finish(ALICE, args)
    assert oauth.status(KEY, started["flow_id"], ALICE) | {"expires_at": ""} == {
        "flow_id": started["flow_id"],
        "state": "failed",
        "authorization_url": None,
        "expires_at": "",
        "message": oauth.NOT_COMPLETED,
    }
    monkeypatch.setattr(oauth, "_complete", real)
    again = start(fake, BOB)
    assert again["flow_id"] != started["flow_id"]
    assert again["state"] == "waiting"


def test_spends_one_code_once(fake) -> None:
    started = start(fake)
    args = approve(fake, started)
    assert finish(ALICE, args)[0] == 200
    assert finish(ALICE, args) == (409, oauth.INVALID_OR_EXPIRED)
    assert fake.counts["token"] == 1


@pytest.mark.parametrize("ending", ["forget", "sign_out", "cancel"])
def test_keeps_no_tokens_when_the_sign_in_ends_while_its_code_is_spent(db, ending: str) -> None:
    gate = threading.Event()
    with serve(before_token=gate) as server:
        harness.add_connector(server.url)
        started = start(server)
        args = approve(server, started)
        answer: list[tuple[int, str]] = []
        worker = threading.Thread(target=lambda: answer.append(finish(ALICE, args)))
        worker.start()
        _wait_for(lambda: server.token_forms)
        if ending == "forget":
            oauth.forget(KEY)
        elif ending == "sign_out":
            oauth.sign_out(KEY, server.url)
        else:
            oauth.cancel(KEY, started["flow_id"], ALICE)
        gate.set()
        worker.join(10)
        assert answer == [(404, oauth.INVALID_OR_EXPIRED)]
        assert server.counts["token"] == 1
        assert oauth.auth_state(KEY, server.url) != oauth.STATE_SIGNED_IN
        _wait_for(lambda: server.counts["revoke"] == 1)


def test_a_second_start_while_one_is_starting_is_refused(db, monkeypatch) -> None:
    with serve() as server:
        harness.add_connector(server.url)
        entered = threading.Event()
        release = threading.Event()
        real = oauth._register

        def slow_register(meta, redirect_uri):
            entered.set()
            release.wait(10)
            return real(meta, redirect_uri)

        monkeypatch.setattr(oauth, "_register", slow_register)
        results: list[Any] = []

        def first() -> None:
            try:
                results.append(start(server))
            except SignInError as exc:
                results.append(exc)

        worker = threading.Thread(target=first)
        worker.start()
        assert entered.wait(10)
        with pytest.raises(SignInError) as refused:
            start(server, BOB)
        assert refused.value.status == 409
        oauth.forget(KEY)
        release.set()
        worker.join(10)
        assert len(results) == 1 and isinstance(results[0], SignInError)
        assert results[0].status == 409
        assert oauth.auth_state(KEY, server.url) == oauth.STATE_NONE


def _wait_for(condition: Any, seconds: float = 10.0) -> None:
    import time

    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "condition never held"
        time.sleep(0.01)


def test_keeps_an_issued_secret_and_proves_it_with_basic_everywhere(db, clock) -> None:
    with serve(register_confidential=True, expires_in=60) as server:
        harness.add_connector(server.url)
        signed_in(server)
        record = oauth_store.load(KEY, server.url)
        assert record is not None and record.token_auth == "client_secret_basic"
        assert "mcp:fal:oauth:client_secret" in harness.sign_in_rows()
        oauth.access_token(KEY, server.url)
        oauth.sign_out(KEY, server.url)
        assert server.client_auths == ["client_secret_basic"] * 3
        assert server.counts == {**server.counts, "token": 1, "refresh": 1, "revoke": 1}
        assert "mcp:fal:oauth:client_secret" not in harness.sign_in_rows()


def test_sends_an_issued_secret_in_the_form_when_the_server_only_takes_that(db) -> None:
    with serve(register_confidential=True, token_auth_methods=["client_secret_post"]) as server:
        harness.add_connector(server.url)
        signed_in(server)
        assert server.registrations[0]["token_endpoint_auth_method"] == "client_secret_post"
        assert server.client_auths == ["client_secret_post"]


def test_asks_to_be_confidential_when_the_servers_methods_leave_out_none(db) -> None:
    with serve(token_auth_methods=["client_secret_basic"]) as server:
        harness.add_connector(server.url)
        signed_in(server)
        assert server.registrations[0]["token_endpoint_auth_method"] == "client_secret_basic"
        assert server.client_auths == ["client_secret_basic"]


@pytest.mark.parametrize(
    "methods", [["none", "client_secret_basic"], ["client_secret_post", "none"]]
)
def test_asks_to_be_public_when_the_server_lists_none(db, methods: list[str]) -> None:
    with serve(token_auth_methods=methods) as server:
        harness.add_connector(server.url)
        signed_in(server)
        assert server.registrations[0]["token_endpoint_auth_method"] == "none"
        assert server.client_auths == ["none"]


def test_refreshes_a_token_about_to_expire(db, clock) -> None:
    with serve(expires_in=60) as server:
        harness.add_connector(server.url)
        signed_in(server)
        first = saved_tokens(server).access
        renewed = oauth.access_token(KEY, server.url)
        assert renewed != first
        assert renewed in server.live_access_tokens()
        assert server.counts["refresh"] == 1
        assert server.token_forms[-1]["resource"] == server.url


def test_refreshes_once_for_concurrent_callers(db, clock) -> None:
    gate = threading.Event()
    with serve(expires_in=60) as server:
        harness.add_connector(server.url)
        signed_in(server)
        server.before_token = gate
        tokens: list[str | None] = []
        workers = [
            threading.Thread(target=lambda: tokens.append(oauth.access_token(KEY, server.url)))
            for _ in range(3)
        ]
        for worker in workers:
            worker.start()
        _wait_for(lambda: server.counts["refresh"] == 0 and len(server.token_forms) == 2)
        gate.set()
        for worker in workers:
            worker.join(10)
        assert server.counts["refresh"] == 1
        assert len(set(tokens)) == 1 and tokens[0] in server.live_access_tokens()


def test_does_not_refresh_a_token_with_time_left(fake, clock) -> None:
    signed_in(fake)
    oauth.access_token(KEY, fake.url)
    oauth.access_token(KEY, fake.url)
    assert fake.counts["refresh"] == 0


def test_needs_a_sign_in_when_the_refresh_is_refused(db, clock) -> None:
    with serve(expires_in=60, refresh_status=400, refresh_error="invalid_grant") as server:
        harness.add_connector(server.url)
        signed_in(server)
        with pytest.raises(SignInNeeded):
            oauth.access_token(KEY, server.url)
        assert oauth.auth_state(KEY, server.url) == oauth.STATE_EXPIRED
        assert harness.sign_in_rows() == ["mcp:fal:oauth", "mcp:fal:oauth:spent"]


def test_stays_signed_in_when_a_refresh_fails_for_another_reason(db, clock) -> None:
    with serve(expires_in=60, refresh_status=429) as server:
        harness.add_connector(server.url)
        signed_in(server)
        first = saved_tokens(server).access
        assert oauth.access_token(KEY, server.url) == first
        assert oauth.auth_state(KEY, server.url) == oauth.STATE_SIGNED_IN
        clock.now += 120
        with pytest.raises(oauth.RenewUnavailable):
            oauth.access_token(KEY, server.url)
        assert oauth.auth_state(KEY, server.url) == oauth.STATE_SIGNED_IN


def test_needs_a_sign_in_when_an_expired_token_has_nothing_to_refresh_it(db, clock) -> None:
    with serve(expires_in=60, issue_refresh=False) as server:
        harness.add_connector(server.url)
        signed_in(server)
        first = saved_tokens(server).access
        assert oauth.access_token(KEY, server.url) == first
        clock.now += 61
        with pytest.raises(SignInNeeded):
            oauth.access_token(KEY, server.url)
        assert oauth.auth_state(KEY, server.url) == oauth.STATE_EXPIRED


def test_never_hands_a_token_to_a_different_url(fake) -> None:
    signed_in(fake)
    other = fake.url.replace("/mcp", "/other")
    assert oauth.access_token(KEY, other) is None
    assert oauth.auth_state(KEY, other) == oauth.STATE_NONE


def test_signs_out_revoking_the_refresh_token_and_forgetting_both(fake) -> None:
    signed_in(fake)
    refresh = saved_tokens(fake).refresh
    oauth.sign_out(KEY, fake.url)
    assert fake.revoked == [refresh]
    assert oauth.auth_state(KEY, fake.url) == oauth.STATE_NEEDS_SIGN_IN
    assert harness.sign_in_rows() == ["mcp:fal:oauth"]
    with pytest.raises(SignInNeeded):
        oauth.access_token(KEY, fake.url)


def test_records_that_a_sign_in_is_required(fake) -> None:
    oauth.require_sign_in(KEY, fake.url)
    assert oauth.auth_state(KEY, fake.url) == oauth.STATE_NEEDS_SIGN_IN
    oauth.require_sign_in(KEY, fake.url)
    assert harness.sign_in_rows() == ["mcp:fal:oauth"]


def test_a_required_sign_in_never_touches_one_that_is_held(fake) -> None:
    signed_in(fake)
    oauth.require_sign_in(KEY, fake.url)
    assert oauth.auth_state(KEY, fake.url) == oauth.STATE_SIGNED_IN
    assert fake.counts["revoke"] == 0


def test_token_refused_renews_once_then_ends_the_sign_in(fake) -> None:
    signed_in(fake)
    sent = saved_tokens(fake).access
    assert oauth.token_refused(KEY, fake.url, sent) == "refreshed"
    renewed = saved_tokens(fake).access
    assert renewed != sent
    assert oauth.token_refused(KEY, fake.url, renewed) == "ended"
    assert fake.counts["refresh"] == 1
    assert oauth.auth_state(KEY, fake.url) == oauth.STATE_EXPIRED
    assert fake.counts["revoke"] == 1


def test_a_refused_renewed_token_ends_only_the_sign_in_that_holds_it(fake) -> None:
    signed_in(fake)
    oauth.renewed_token_refused(KEY, fake.url, "at-some-older-token")
    assert oauth.auth_state(KEY, fake.url) == oauth.STATE_SIGNED_IN
    oauth.renewed_token_refused(KEY, fake.url, saved_tokens(fake).access)
    assert oauth.auth_state(KEY, fake.url) == oauth.STATE_EXPIRED
    assert harness.sign_in_rows() == ["mcp:fal:oauth"]


def test_token_refused_with_a_token_already_replaced_sends_the_new_one(fake) -> None:
    signed_in(fake)
    assert oauth.token_refused(KEY, fake.url, "at-an-older-token") == "refreshed"
    assert fake.counts["refresh"] == 0


def test_token_refused_after_the_sign_in_ended(fake) -> None:
    oauth.require_sign_in(KEY, fake.url)
    assert oauth.token_refused(KEY, fake.url, "anything") == "ended"


def test_callback_origin_uses_the_browsers_when_none_or_it_is_configured() -> None:
    assert oauth.callback_origin("https://me.example", None) == "https://me.example"
    assert (
        oauth.callback_origin("https://me.example", "https://me.example/") == "https://me.example"
    )
    assert oauth.callback_origin("http://127.0.0.1:5000", "http://127.0.0.1:5000") == (
        "http://127.0.0.1:5000"
    )


def test_callback_origin_prefers_the_configured_over_one_nobody_vouched_for() -> None:
    assert oauth.callback_origin("https://elsewhere.example", "https://me.example") == (
        "https://me.example"
    )
    assert oauth.callback_origin(None, "https://me.example/") == "https://me.example"


@pytest.mark.parametrize(
    "configured",
    [
        "http://192.168.1.5:5000",
        "http://me.example",
        "https://me.example/openalgo",
        "https://user:pw@me.example",
        "not a url",
        None,
    ],
)
def test_callback_origin_refuses_plain_http_off_this_computer_a_path_or_credentials(
    configured: str | None,
) -> None:
    assert oauth.callback_origin(None, configured) is None
    assert oauth.callback_origin(configured, None) is None
