"""Signing in to MCP servers whose authorization server is built on the MCP Python SDK.

Offline. :class:`FakeOAuthServer` with ``sdk_server`` on is shaped like such a
server as one publishes it: MCP at the origin's root, the issuer and resource
listed with a trailing slash, no scopes, ``client_secret_post`` and
``client_secret_basic`` but not ``none``, and a token endpoint that refuses a
request without ``client_id`` in its form.

Also pinned: a sign-in that fails says which step failed, in the log and to
the trader, without the server's words, a code, a token or a secret.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import pytz
from flask import Blueprint, Flask

import blueprints.agent as agent_routes
from limiter import limiter
from services.agent.mcp import modules as mcp_modules
from services.agent.mcp import oauth, oauth_store

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

ROOT = Path(__file__).resolve().parents[1]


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

KEY = harness.KEY
ORIGIN = harness.ORIGIN
MCP = "/agent/api/mcp"
ALICE = "owner-alice-0123456789"
SECRET_WORDS = "client sk-live-4417 is unknown"


@pytest.fixture
def db(monkeypatch, tmp_path) -> Iterator[Any]:
    monkeypatch.setattr(mcp_modules, "loaded_modules", lambda: ())
    monkeypatch.setenv("HOST_SERVER", ORIGIN)
    with harness.scratch_db(monkeypatch, tmp_path) as engine:
        yield engine


@pytest.fixture
def browser(monkeypatch, db) -> Any:
    monkeypatch.setattr(limiter, "enabled", False)
    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="mcp-oauth-sdk-tests", PROPAGATE_EXCEPTIONS=True)
    app.register_blueprint(agent_routes.agent_bp)
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    app.register_blueprint(auth_stub)
    client = app.test_client()
    with client.session_transaction() as cookie:
        cookie["logged_in"] = True
        cookie["user"] = "mcp-oauth-sdk-tests"
        cookie["login_time"] = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    return client


@pytest.fixture
def logged(caplog) -> Any:
    caplog.set_level(logging.INFO, logger=oauth.logger.name)
    return caplog


def ask(browser: Any, method: str, path: str, body: Any = None) -> tuple[int, dict[str, Any]]:
    response = browser.open(path, method=method, json=body, headers={"Origin": ORIGIN})
    text = response.get_data(as_text=True)
    return response.status_code, (json.loads(text) if text else {})


def add(browser: Any, url: str) -> None:
    status, body = ask(
        browser, "POST", f"{MCP}/servers", {"key": KEY, "title": "Fal", "url": url, "headers": {}}
    )
    assert status == 201, body


def run_check(browser: Any) -> dict[str, Any]:
    status, body = ask(browser, "POST", f"{MCP}/test", {"server": KEY})
    assert status == 200, body
    return body["results"][0]


def sign_in_page(browser: Any, fake: Any) -> tuple[str, Any]:
    """Sign in through the settings page and press Connect; the flow id and the last page."""
    status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
    assert status == 200, body
    started = body["data"]
    location = fake.authorize(started["authorization_url"])
    assert location.startswith(f"{ORIGIN}{oauth.CALLBACK_PATH}?")
    back = browser.get(location[len(ORIGIN) :])
    assert back.status_code == 303, back.get_data(as_text=True)
    check = back.headers["Location"]
    assert browser.get(check).status_code == 200
    return started["flow_id"], browser.post(check)


def start(server: Any) -> dict[str, Any]:
    return oauth.start(KEY, server.url, owner=ALICE, origin=ORIGIN, title="Fal")


def finish(server: Any, started: dict[str, Any]) -> tuple[int, str]:
    returned = oauth.callback(
        ALICE, harness.query_of(server.authorize(started["authorization_url"]))
    )
    if not returned.flow_id:
        return returned.status, returned.text
    return oauth.confirm(ALICE, returned.flow_id)


def test_signs_in_to_an_sdk_server_at_its_root_and_lists_its_tools(browser) -> None:
    with fakes.FakeOAuthServer(sdk_server=True, jwt_tokens=True, return_iss=True) as fake:
        add(browser, fake.url)
        assert run_check(browser)["ok"] is False

        flow_id, page = sign_in_page(browser, fake)

        assert page.status_code == 200, page.get_data(as_text=True)
        assert oauth.SIGNED_IN_PAGE in page.get_data(as_text=True)
        status, body = ask(browser, "GET", f"{MCP}/servers/{KEY}/sign-in/{flow_id}")
        assert status == 200 and body["data"]["state"] == "succeeded"
        result = run_check(browser)
        assert result["ok"] is True and result["tool_count"] == 2
        assert fake.bearers_seen[-1] in fake.live_access_tokens()
        assert fake.bearers_seen[-1].count(".") == 2


def test_registers_to_send_its_secret_in_the_form_with_its_client_id(db) -> None:
    with fakes.FakeOAuthServer(sdk_server=True) as fake:
        harness.add_connector(fake.url)
        assert finish(fake, start(fake)) == (200, oauth.SIGNED_IN_PAGE)

        assert fake.registrations[0]["token_endpoint_auth_method"] == "client_secret_post"
        record = oauth_store.load(KEY, fake.url)
        assert record is not None and record.token_auth == "client_secret_post"
        form = fake.token_forms[0]
        assert form["client_id"] == record.client_id
        assert form["client_secret"] == record.client_secret
        assert form["resource"] == fake.url
        assert "scope" not in form and "scope" not in fake.last_authorize
        assert fake.client_auths == ["client_secret_post"]
        assert not [value for value in fake.authorization_headers() if value.startswith("Basic ")]


def test_renews_at_an_sdk_server_with_its_client_id_in_the_form(db, monkeypatch) -> None:
    with fakes.FakeOAuthServer(sdk_server=True, expires_in=60) as fake:
        harness.add_connector(fake.url)
        assert finish(fake, start(fake)) == (200, oauth.SIGNED_IN_PAGE)
        first = oauth_store.load(KEY, fake.url)
        assert first is not None and first.tokens is not None

        token = oauth.access_token(KEY, fake.url)

        assert fake.counts["refresh"] == 1
        assert token in fake.live_access_tokens() and token != first.tokens.access
        assert fake.token_forms[-1]["grant_type"] == "refresh_token"
        assert fake.token_forms[-1]["client_id"] == first.client_id


def test_signs_in_to_an_sdk_server_that_takes_only_basic(db) -> None:
    methods = ["client_secret_basic"]
    with fakes.FakeOAuthServer(sdk_server=True, token_auth_methods=methods, expires_in=60) as fake:
        harness.add_connector(fake.url)
        assert finish(fake, start(fake)) == (200, oauth.SIGNED_IN_PAGE)
        record = oauth_store.load(KEY, fake.url)
        assert record is not None and record.token_auth == "client_secret_basic"

        token = oauth.access_token(KEY, fake.url)

        assert token in fake.live_access_tokens()
        assert fake.client_auths == ["client_secret_basic"] * 2
        for form in fake.token_forms:
            assert form["client_id"] == record.client_id
            assert "client_secret" not in form


def test_proves_a_client_saved_for_basic_before_this_fix_with_its_client_id(db) -> None:
    methods = ["client_secret_basic"]
    with fakes.FakeOAuthServer(sdk_server=True, token_auth_methods=methods, expires_in=60) as fake:
        harness.add_connector(fake.url)
        assert finish(fake, start(fake)) == (200, oauth.SIGNED_IN_PAGE)
        fake.token_auth_methods = ["client_secret_post", "client_secret_basic"]

        assert oauth.access_token(KEY, fake.url) in fake.live_access_tokens()
        assert fake.token_forms[-1]["grant_type"] == "refresh_token"
        assert fake.client_auths[-1] == "client_secret_basic"


def test_uses_the_method_it_asked_for_when_registration_does_not_name_one(db) -> None:
    with fakes.FakeOAuthServer(sdk_server=True, registration_names_method=False) as fake:
        harness.add_connector(fake.url)
        assert finish(fake, start(fake)) == (200, oauth.SIGNED_IN_PAGE)

        record = oauth_store.load(KEY, fake.url)
        assert record is not None and record.token_auth == "client_secret_post"
        assert fake.client_auths == ["client_secret_post"]


@pytest.mark.parametrize(
    ("methods", "asked"),
    [
        (["client_secret_post", "client_secret_basic"], "client_secret_post"),
        (["client_secret_basic", "client_secret_post"], "client_secret_post"),
        (["client_secret_basic"], "client_secret_basic"),
        (["client_secret_post"], "client_secret_post"),
        (["private_key_jwt"], "client_secret_basic"),
        (["client_secret_basic", "none"], "none"),
        (None, "none"),
    ],
)
def test_asks_to_register_for_the_form_where_the_server_takes_it(
    methods: list[str] | None, asked: str
) -> None:
    listed = tuple(methods) if methods is not None else None
    assert oauth._registration_auth_method(listed) == asked


def test_a_refused_token_request_names_the_step_and_its_error_code(db, logged) -> None:
    refusal = {"error": "invalid_client", "error_description": SECRET_WORDS}
    with fakes.FakeOAuthServer(sdk_server=True, token_status=401, token_error=refusal) as fake:
        harness.add_connector(fake.url)
        started = start(fake)

        status, text = finish(fake, started)

        assert status == 400
        assert text == (
            "Fal refused the token request (HTTP 401, invalid_client). Start again. "
            "You can close this tab."
        )
        assert oauth.status(KEY, started["flow_id"], ALICE)["message"] == (
            "Fal refused the token request (HTTP 401, invalid_client). Start again."
        )
        line = next(r.getMessage() for r in logged.records if "failed" in r.getMessage())
        assert line == (
            f"MCP sign-in for {KEY} failed at the token exchange: HTTP 401, error invalid_client"
        )
        record = fake.token_forms[0]
        for secret in (SECRET_WORDS, record["code"], record["client_secret"]):
            assert secret not in logged.text and secret not in text


def test_an_error_code_that_is_not_a_plain_code_is_left_out(db, logged) -> None:
    refusal = {"error": "<b>bad</b> sk-live-4417"}
    with fakes.FakeOAuthServer(sdk_server=True, token_status=400, token_error=refusal) as fake:
        harness.add_connector(fake.url)
        status, text = finish(fake, start(fake))

        assert (status, text) == (
            400,
            "Fal refused the token request (HTTP 400, the request was not valid). Start again. "
            "You can close this tab.",
        )
        assert "sk-live" not in logged.text
        assert f"MCP sign-in for {KEY} failed at the token exchange: HTTP 400" in logged.text


@pytest.mark.parametrize(
    ("status", "hint"),
    [
        (401, "OpenAlgo's client was not accepted"),
        (403, "it was forbidden"),
        (404, "the token endpoint was not found"),
        (429, "too many requests"),
        (503, "a server error"),
        (418, None),
    ],
)
def test_a_refusal_without_a_code_is_explained_in_plain_words(
    db, status: int, hint: str | None
) -> None:
    refusal = {"error": "Invalid_Client"}
    with fakes.FakeOAuthServer(sdk_server=True, token_status=status, token_error=refusal) as fake:
        harness.add_connector(fake.url)
        _, text = finish(fake, start(fake))

        said = f"HTTP {status}, {hint}" if hint else f"HTTP {status}"
        assert text.startswith(f"Fal refused the token request ({said}). Start again.")


def test_auto_connect_logs_the_step_that_refused_it(db, logged) -> None:
    with fakes.FakeOAuthServer(client_credentials=True, client_credentials_status=401) as fake:
        with pytest.raises(oauth.SignInError):
            oauth.fetch_client_access(fake.url, oauth.OwnClient(id="own", secret=SECRET_WORDS))

        assert (
            "MCP sign-in for 127.0.0.1 failed at the token exchange: HTTP 401, error "
            "invalid_client" in logged.text
        )
        assert SECRET_WORDS not in logged.text


@pytest.mark.parametrize(
    "body",
    [
        {"token_type": "Bearer"},
        {"access_token": "", "token_type": "Bearer"},
        {"access_token": "tok en\u00e9", "token_type": "Bearer"},
    ],
)
def test_a_token_reply_without_a_usable_access_token_names_the_token_check(
    db, logged, body: dict[str, Any]
) -> None:
    with fakes.FakeOAuthServer(sdk_server=True, token_body=body) as fake:
        harness.add_connector(fake.url)
        status, text = finish(fake, start(fake))

        assert (status, text) == (
            400,
            "Fal answered the token request without an access token OpenAlgo can use. "
            "Start again. You can close this tab.",
        )
        assert (
            f"MCP sign-in for {KEY} failed at the token check: HTTP 200, no usable access token"
            in logged.text
        )
        assert "tok en" not in logged.text
        assert oauth.auth_state(KEY, fake.url) == oauth.STATE_NONE


def test_a_denied_sign_in_logs_the_authorize_callback_and_its_code(db, logged) -> None:
    with fakes.FakeOAuthServer(sdk_server=True, deny=True) as fake:
        harness.add_connector(fake.url)
        status, text = finish(fake, start(fake))

        assert (status, text) == (400, "Sign-in was not approved. You can close this tab.")
        assert (
            f"MCP sign-in for {KEY} failed at the authorize callback: error access_denied"
            in logged.text
        )
        assert fake.counts["token"] == 0


def test_a_refused_registration_logs_its_step_status_and_code(db, logged) -> None:
    with fakes.FakeOAuthServer(sdk_server=True, register_refusal=(400, SECRET_WORDS, None)) as fake:
        harness.add_connector(fake.url)
        with pytest.raises(oauth.SignInError):
            start(fake)

        assert (
            f"MCP sign-in for {KEY} failed at registration: HTTP 400, error "
            "invalid_client_metadata" in logged.text
        )
        assert SECRET_WORDS not in logged.text


def test_a_server_without_oauth_logs_the_discovery_step(db, logged) -> None:
    with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
        harness.add_connector(fake.url)
        with pytest.raises(oauth.SignInError) as refused:
            start(fake)

        assert str(refused.value) == oauth.NOT_OAUTH
        assert f"MCP sign-in for {KEY} failed at discovery" in logged.text
