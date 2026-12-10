"""Connectors with and without an OAuth sign-in, through the settings routes and the client.

Offline: every server is :class:`FakeOAuthServer` on 127.0.0.1, reached over
real HTTP through the shared client. ``ag_mcp_server`` and ``ag_secret`` live
in a scratch SQLite file per test.

What is pinned, and why:

* **A server that needs no sign-in works exactly as before.** It is never
  asked for metadata, never sent an ``Authorization`` header, nothing is
  registered and nothing new is stored; its test lists its tools.
* **A server with a fixed key keeps it.** A connector whose saved header
  signs in is never switched to OAuth: no discovery even when its server
  answers 401 with OAuth metadata, and no bearer token over its own header.
* **Only the server's own 401 starts a sign-in**, and the sign-in returns to
  the browser session that started it.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

import pytest
import pytz
from flask import Blueprint, Flask

import blueprints.agent as agent_routes
from limiter import limiter
from services.agent.mcp import client as mcp_client
from services.agent.mcp import modules as mcp_modules
from services.agent.mcp import oauth, oauth_store, registry
from utils.logging import redact_text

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
API_KEY = "k-Trader-Api-Key-Value-4417"
OWN_TOKEN = "trader-Own-Bearer-Token-9982"
SIGN_IN_ASKED = "Fal asks you to sign in. Press Sign in to continue."


@pytest.fixture
def db(monkeypatch, tmp_path) -> Iterator[Any]:
    monkeypatch.setattr(mcp_modules, "loaded_modules", lambda: ())
    monkeypatch.setenv("HOST_SERVER", ORIGIN)
    with harness.scratch_db(monkeypatch, tmp_path) as engine:
        yield engine


def _app() -> Flask:
    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="mcp-oauth-tests", PROPAGATE_EXCEPTIONS=True)
    app.register_blueprint(agent_routes.agent_bp)
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    app.register_blueprint(auth_stub)
    return app


def _browser(app: Flask) -> Any:
    browser = app.test_client()
    with browser.session_transaction() as cookie:
        cookie["logged_in"] = True
        cookie["user"] = "mcp-oauth-tests"
        cookie["login_time"] = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    return browser


@pytest.fixture
def app(monkeypatch, db) -> Flask:
    monkeypatch.setattr(limiter, "enabled", False)
    return _app()


@pytest.fixture
def browser(app) -> Any:
    return _browser(app)


def ask(browser: Any, method: str, path: str, body: Any = None) -> tuple[int, dict[str, Any]]:
    response = browser.open(path, method=method, json=body, headers={"Origin": ORIGIN})
    text = response.get_data(as_text=True)
    return response.status_code, (json.loads(text) if text else {})


def add(browser: Any, url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    status, body = ask(
        browser,
        "POST",
        f"{MCP}/servers",
        {"key": KEY, "title": "Fal", "url": url, "headers": headers or {}},
    )
    assert status == 201, body
    return body["data"]


def run_check(browser: Any) -> dict[str, Any]:
    status, body = ask(browser, "POST", f"{MCP}/test", {"server": KEY})
    assert status == 200, body
    return body["results"][0]


def row(browser: Any) -> dict[str, Any]:
    status, body = ask(browser, "GET", MCP)
    assert status == 200
    return next(server for server in body["servers"] if server["key"] == KEY)


def complete(browser: Any, callback: str) -> Any:
    """Come back from the sign-in page and press Connect on the check, as the trader does."""
    back = browser.get(callback)
    assert back.status_code == 303, back.get_data(as_text=True)
    check = back.headers["Location"]
    assert check.startswith(f"{oauth.CHECK_PATH}/") and "?" not in check
    page = browser.get(check)
    assert page.status_code == 200
    return browser.post(check)


def sign_in(browser: Any, fake: Any) -> tuple[dict[str, Any], str]:
    status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
    assert status == 200, body
    started = body["data"]
    location = fake.authorize(started["authorization_url"])
    assert location.startswith(f"{ORIGIN}{oauth.CALLBACK_PATH}?")
    return started, location[len(ORIGIN) :]


def test_a_server_that_needs_no_sign_in_works_exactly_as_before(browser) -> None:
    with fakes.FakeOAuthServer(oauth=False, metadata=True) as fake:
        add(browser, fake.url)
        result = run_check(browser)
        assert result["ok"] is True
        assert result["tool_count"] == 2
        assert result["message"] == "Connected to Fal. It offers 2 tools."
        client = mcp_client.get_client(KEY)
        assert client is not None
        assert client.call_tool("list_models", {}).text == "done"

        assert fake.well_known_requests() == []
        assert fake.authorization_headers() == []
        assert set(fake.paths()) == {"/mcp"}
        assert fake.counts["register"] == 0
        assert harness.sign_in_rows() == []
        assert row(browser)["oauth"]["state"] == "none"


def test_a_firewalls_403_starts_no_discovery(browser) -> None:
    with fakes.FakeOAuthServer(oauth=False, metadata=True, refuse_status=403) as fake:
        fake.api_key = "a-key-nobody-sends"
        fake.metadata = False
        add(browser, fake.url)
        result = run_check(browser)
        assert result["ok"] is False
        assert result["message"] != SIGN_IN_ASKED
        assert fake.well_known_requests() == []
        assert harness.sign_in_rows() == []


def test_a_server_with_an_api_key_header_works_as_before(browser) -> None:
    with fakes.FakeOAuthServer(oauth=False, metadata=True, api_key=API_KEY) as fake:
        add(browser, fake.url, {"X-Api-Key": API_KEY})
        result = run_check(browser)
        assert result["ok"] is True and result["tool_count"] == 2
        assert fake.well_known_requests() == []
        assert fake.authorization_headers() == []
        assert harness.sign_in_rows() == []
        assert row(browser)["oauth"] is None


def test_a_refused_api_key_is_never_turned_into_a_sign_in(browser) -> None:
    with fakes.FakeOAuthServer(oauth=False, metadata=True, api_key=API_KEY) as fake:
        add(browser, fake.url, {"X-Api-Key": "k-Wrong-Value-0000"})
        result = run_check(browser)
        assert result["ok"] is False
        assert result["message"] != SIGN_IN_ASKED
        assert "refused the request" in result["message"]
        assert fake.well_known_requests() == []
        assert harness.sign_in_rows() == []
        assert row(browser)["oauth"] is None
        status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
        assert status == 409
        assert fake.counts["register"] == 0


@pytest.mark.parametrize(
    ("name", "signs_in"),
    [
        ("Authorization", True),
        ("X-Api-Key", True),
        ("x-auth-token", True),
        ("Cookie", True),
        ("X-Session-Id", True),
        ("X-Client-Version", False),
        ("Accept-Language", False),
        ("X-Workspace", False),
    ],
)
def test_which_saved_headers_keep_a_connector_off_oauth(name: str, signs_in: bool) -> None:
    assert registry.is_credential_header(name) is signs_in


def test_a_bearer_token_never_replaces_the_traders_own_authorization_header(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url, {"Authorization": f"Bearer {OWN_TOKEN}"})
        result = run_check(browser)
        assert result["ok"] is False
        assert result["message"] != SIGN_IN_ASKED
        assert fake.well_known_requests() == []
        assert fake.authorization_headers() == [f"Bearer {OWN_TOKEN}"]
        assert harness.sign_in_rows() == []
        assert row(browser)["oauth"] is None


def test_the_client_never_adds_a_bearer_over_a_saved_authorization_header(db) -> None:
    sent: list[dict[str, str]] = []

    def post(url, headers, body, timeout, *, budget_s=None):
        sent.append(dict(headers))
        raise mcp_client.httpx.ConnectError("offline")

    spec = registry.McpServerSpec(
        key=KEY, title="Fal", url="https://mcp.example.com/mcp", description="", use_for=""
    )
    client = mcp_client.McpClient(
        spec,
        post=post,
        headers=lambda: {"Authorization": f"Bearer {OWN_TOKEN}"},
        sign_in=mcp_client.SignIn(
            token=lambda: "at-oauth-token",
            refused=lambda sent: "unknown",
            renewed_refused=lambda sent: None,
        ),
    )
    client.check()
    assert sent and all(h["Authorization"] == f"Bearer {OWN_TOKEN}" for h in sent)


def test_signs_in_from_the_settings_page_and_the_test_then_lists_the_tools(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        asked = run_check(browser)
        assert asked["ok"] is False
        assert asked["message"] == SIGN_IN_ASKED
        assert fake.well_known_requests()
        assert row(browser)["oauth"]["state"] == "needs_sign_in"

        started, callback = sign_in(browser, fake)
        assert started["state"] == "waiting"
        page = complete(browser, callback)
        assert page.status_code == 200
        assert oauth.SIGNED_IN_PAGE in page.get_data(as_text=True)
        assert page.headers["Cache-Control"] == "no-store"
        assert page.headers["Referrer-Policy"] == "no-referrer"
        assert page.headers["X-Frame-Options"] == "DENY"
        assert page.mimetype == "text/html"

        status, body = ask(browser, "GET", f"{MCP}/servers/{KEY}/sign-in/{started['flow_id']}")
        assert status == 200 and body["data"]["state"] == "succeeded"
        assert body["data"]["authorization_url"] is None
        assert row(browser)["oauth"]["state"] == "signed_in"

        result = run_check(browser)
        assert result["ok"] is True and result["tool_count"] == 2
        assert fake.bearers_seen[-1] in fake.live_access_tokens()
        listing = json.dumps(ask(browser, "GET", MCP)[1])
        record = oauth_store.load(KEY, fake.url)
        assert record is not None and record.tokens is not None
        assert record.tokens.access not in listing
        assert str(record.tokens.refresh) not in listing


def test_signs_out_revokes_and_needs_a_sign_in_again(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-out")
        assert status == 200
        assert body["data"]["oauth"]["state"] == "needs_sign_in"
        assert fake.counts["revoke"] == 1
        client = mcp_client.get_client(KEY)
        assert client is not None
        failures = client.breaker_snapshot()["failures"]
        calls = len(fake.paths("POST"))
        with pytest.raises(mcp_client.McpSignInNeeded):
            client.call_tool("list_models", {})
        assert client.breaker_snapshot()["failures"] == failures
        assert len(fake.paths("POST")) == calls


def test_the_callback_needs_the_session_that_started_the_sign_in(app, browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        stranger = _browser(app)
        page = stranger.get(callback)
        assert page.status_code == 400
        assert oauth.INVALID_CALLBACK in page.get_data(as_text=True)
        logged_out = app.test_client()
        assert logged_out.get(callback).status_code == 302
        assert fake.counts["token"] == 0
        assert complete(browser, callback).status_code == 200


def test_the_callback_page_stays_plain_when_completing_fails_unexpectedly(
    monkeypatch, browser
) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        started, callback = sign_in(browser, fake)

        def broken(flow: Any, answer: Any) -> Any:
            raise RuntimeError("unexpected")

        monkeypatch.setattr(oauth, "_complete", broken)
        page = complete(browser, callback)
        assert page.status_code == 500
        assert oauth.NOT_COMPLETED in page.get_data(as_text=True)
        status, body = ask(browser, "GET", f"{MCP}/servers/{KEY}/sign-in/{started['flow_id']}")
        assert body["data"]["state"] == "failed"


def test_the_callback_page_never_shows_the_code_or_the_servers_words(browser) -> None:
    with fakes.FakeOAuthServer(deny=True) as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        page = browser.get(f"{callback}&error_description=secret%20words")
        text = page.get_data(as_text=True)
        assert page.status_code == 400
        assert "Sign-in was not approved. You can close this tab." in text
        assert "secret words" not in text and "<script" not in text


def test_a_browser_at_another_address_is_told_where_to_open_openalgo(monkeypatch, browser) -> None:
    monkeypatch.setenv("HOST_SERVER", "https://openalgo.example")
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
        assert status == 409
        assert "https://openalgo.example" in body["message"]
        assert fake.counts["register"] == 0


def test_a_sign_in_cannot_return_over_plain_http_off_this_computer(monkeypatch, browser) -> None:
    monkeypatch.setenv("HOST_SERVER", "http://192.168.1.20:5000")
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        response = browser.post(f"{MCP}/servers/{KEY}/sign-in")
        assert response.status_code == 409
        assert "HOST_SERVER" in response.get_json()["message"]
        assert fake.counts["register"] == 0


def test_a_refused_token_is_renewed_once_and_the_call_sent_again(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        client = mcp_client.get_client(KEY)
        assert client is not None
        fake.expire_access_tokens()
        assert client.call_tool("list_models", {}).text == "done"
        assert fake.counts["refresh"] == 1
        assert client.breaker_snapshot()["failures"] == 0

        fake.expire_access_tokens()
        fake.refresh_status = 400
        fake.refresh_error = "invalid_grant"
        oauth.reset()
        with pytest.raises(mcp_client.McpSignInNeeded):
            client.call_tool("list_models", {})
        assert row(browser)["oauth"]["state"] == "expired"


def _ended(browser: Any, fake: Any) -> mcp_client.McpClient:
    """A connector signed in whose sign-in then stopped working: its renewal was refused."""
    add(browser, fake.url)
    run_check(browser)
    _, callback = sign_in(browser, fake)
    complete(browser, callback)
    client = mcp_client.get_client(KEY)
    assert client is not None
    fake.expire_access_tokens()
    fake.refresh_status = 400
    fake.refresh_error = "invalid_grant"
    oauth.reset()
    with pytest.raises(mcp_client.McpSignInNeeded):
        client.call_tool("list_models", {})
    return client


def test_a_sign_in_that_stopped_working_reads_expired_until_signed_in_again(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        _ended(browser, fake)
        expired = row(browser)["oauth"]
        assert expired["state"] == "expired"
        assert datetime.fromisoformat(expired["ended_at"]).tzinfo is not None
        oauth.reset()
        registry.invalidate()
        assert row(browser)["oauth"] == expired
        fake.refresh_status = None
        _, callback = sign_in(browser, fake)
        complete(browser, callback)
        assert row(browser)["oauth"] == {"state": "signed_in", "ended_at": None}


def test_signing_out_or_removing_clears_the_expired_mark(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        _ended(browser, fake)
        status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-out")
        assert status == 200
        assert body["data"]["oauth"] == {"state": "needs_sign_in", "ended_at": None}
    with fakes.FakeOAuthServer() as fake:
        ask(browser, "DELETE", f"{MCP}/servers/{KEY}")
        _ended(browser, fake)
        assert ask(browser, "DELETE", f"{MCP}/servers/{KEY}")[0] == 200
        assert harness.sign_in_rows() == []
        add(browser, fake.url)
        assert row(browser)["oauth"]["state"] == "none"


def test_the_expired_mark_holds_no_secret(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        _ended(browser, fake)
        meta = oauth_store.load(KEY, fake.url)
        assert meta is not None and meta.tokens is None
        assert meta.ended_reason == "renewal_refused" and meta.ended_at is not None


def test_a_token_refused_right_after_renewal_asks_for_a_sign_in(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        client = mcp_client.get_client(KEY)
        assert client is not None
        fake.expire_access_tokens()
        real_issue = fake._issue

        def issue_dead(client_id: str) -> dict[str, Any]:
            answer = real_issue(client_id)
            fake.expire_access_tokens()
            return answer

        fake._issue = issue_dead
        with pytest.raises(mcp_client.McpSignInNeeded):
            client.call_tool("list_models", {})
        assert fake.counts["refresh"] == 1
        assert row(browser)["oauth"]["state"] == "expired"
        assert fake.counts["revoke"] == 1


def test_a_test_whose_renewed_token_is_refused_offers_sign_in_again(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        assert run_check(browser)["ok"] is True
        assert row(browser)["oauth"]["state"] == "signed_in"
        fake.expire_access_tokens()
        real_issue = fake._issue

        def issue_dead(client_id: str) -> dict[str, Any]:
            answer = real_issue(client_id)
            fake.expire_access_tokens()
            return answer

        fake._issue = issue_dead
        mcp_client.reset_clients()
        result = run_check(browser)
        assert result["ok"] is False
        assert result["message"] == SIGN_IN_ASKED
        assert fake.counts["refresh"] == 1
        assert row(browser)["oauth"]["state"] == "expired"
        rows = harness.sign_in_rows()
        assert "mcp:fal:oauth:access" not in rows and "mcp:fal:oauth:refresh" not in rows


@pytest.mark.parametrize("path", ["/v2/mcp", "/MCP"], ids=["another path", "only its case"])
def test_editing_the_address_forgets_the_sign_in(browser, path) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        moved = fake.url.replace("/mcp", path)
        status, _ = ask(
            browser,
            "PUT",
            f"{MCP}/servers/{KEY}",
            {"title": "Fal", "url": moved, "headers": {}},
        )
        assert status == 200
        assert harness.sign_in_rows() == []
        assert oauth_store.load(KEY, moved) is None


def test_saving_a_key_header_forgets_the_sign_in(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        status, body = ask(
            browser,
            "PUT",
            f"{MCP}/servers/{KEY}",
            {"title": "Fal", "url": fake.url, "headers": {"X-Api-Key": API_KEY}},
        )
        assert status == 200 and body["data"]["oauth"] is None
        assert harness.sign_in_rows() == []


def test_deleting_the_connector_deletes_its_sign_in(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        assert ask(browser, "DELETE", f"{MCP}/servers/{KEY}")[0] == 200
        assert harness.sign_in_rows() == []


def test_a_server_with_a_plain_header_may_still_sign_in(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url, {"X-Client-Version": "7"})
        assert run_check(browser)["message"] == SIGN_IN_ASKED
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        assert run_check(browser)["ok"] is True


def test_a_403_offering_bearer_starts_discovery(browser) -> None:
    with fakes.FakeOAuthServer(refuse_status=403, challenge=False) as fake:
        add(browser, fake.url)
        result = run_check(browser)
        assert result["ok"] is False
        assert result["message"] == SIGN_IN_ASKED
        assert fake.well_known_requests()


def test_the_log_masks_the_callbacks_code_and_state() -> None:
    line = f"GET {oauth.CALLBACK_PATH}?state=st-Value-123&code=cd-Value-456&iss=https%3A%2F%2Fa"
    masked = redact_text(line)
    assert "st-Value-123" not in masked
    assert "cd-Value-456" not in masked


def test_entra_is_signed_in_without_the_resource_parameter_it_refuses(db, monkeypatch) -> None:
    tenant = "https://login.microsoftonline.com/tid/v2.0"
    meta = oauth.AuthMetadata(
        issuer=tenant,
        authorization_endpoint="https://login.microsoftonline.com/tid/oauth2/v2.0/authorize",
        token_endpoint="https://login.microsoftonline.com/tid/oauth2/v2.0/token",
        registration_endpoint="https://login.microsoftonline.com/tid/register",
        resource="https://mcp.example.com/mcp",
        source="protected-resource",
        scopes=("api://corp-mcp/access_as_user",),
    )
    forms: list[dict[str, str]] = []
    monkeypatch.setattr(oauth, "_challenge", lambda url: None)
    monkeypatch.setattr(oauth.oauth_discovery, "discover", lambda url, challenge: meta)
    monkeypatch.setattr(
        oauth.oauth_http,
        "post_json",
        lambda url, body, **_: oauth.oauth_http.Answer(201, {"client_id": "entra-client"}),
    )

    def post_form(url, fields, **_):
        forms.append(dict(fields))
        return oauth.oauth_http.Answer(200, {"access_token": "at-entra", "expires_in": 3600})

    monkeypatch.setattr(oauth.oauth_http, "post_form", post_form)
    started = oauth.start(KEY, meta.resource, owner="o", origin=ORIGIN)
    assert "resource=" not in started["authorization_url"]
    state = started["authorization_url"].split("state=")[1].split("&")[0]
    returned = oauth.callback("o", {"state": [state], "code": ["c"]})
    assert returned.status == 303 and not forms
    assert oauth.confirm("o", returned.flow_id)[0] == 200
    assert "resource" not in forms[0]


def _came_back(browser: Any, callback: str) -> str:
    back = browser.get(callback)
    assert back.status_code == 303
    return back.headers["Location"]


def test_the_check_page_names_the_account_connector_and_provider_and_spends_nothing(
    browser,
) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        code = parse_qs(urlsplit(callback).query)["code"][0]
        check = _came_back(browser, callback)
        page = browser.get(check)
        text = page.get_data(as_text=True)
        assert page.status_code == 200
        assert page.headers["Cache-Control"] == "no-store"
        assert page.headers["X-Frame-Options"] == "DENY"
        assert "One last check" in text and ">Connect<" in text
        assert "m" + "*" * 14 in text and "mcp-oauth-tests" not in text
        assert ">Fal<" in text and urlsplit(fake.url).hostname in text
        assert code not in text and code not in check
        assert fake.counts["token"] == 0
        assert row(browser)["oauth"]["state"] == "needs_sign_in"

        done = browser.post(check)
        assert done.status_code == 200 and fake.counts["token"] == 1
        assert 'src="/agent/mcp/oauth/told.js"' in done.get_data(as_text=True)
        again = browser.post(check)
        assert again.status_code == 404
        assert "This sign-in has ended" in again.get_data(as_text=True)
        assert fake.counts["token"] == 1


def test_another_session_can_neither_see_nor_confirm_the_check(app, browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        check = _came_back(browser, callback)
        stranger = _browser(app)
        assert stranger.get(check).status_code == 404
        assert stranger.post(check).status_code == 404
        assert fake.counts["token"] == 0
        assert browser.post(check).status_code == 200


def test_a_cancelled_sign_in_cannot_be_confirmed(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        started, callback = sign_in(browser, fake)
        check = _came_back(browser, callback)
        status, _ = ask(browser, "DELETE", f"{MCP}/servers/{KEY}/sign-in/{started['flow_id']}")
        assert status == 200
        assert browser.post(check).status_code == 404
        assert fake.counts["token"] == 0


def test_connect_needs_the_forms_csrf_token(db) -> None:
    from flask_wtf.csrf import CSRFProtect

    app = _app()
    app.config["WTF_CSRF_ENABLED"] = True
    CSRFProtect(app)
    browser = _browser(app)
    with browser.session_transaction() as cookie:
        cookie[agent_routes.MCP_SIGN_IN_OWNER] = "owner-of-this-browser"
    with fakes.FakeOAuthServer() as fake:
        harness.add_connector(fake.url)
        started = oauth.start(KEY, fake.url, owner="owner-of-this-browser", origin=ORIGIN)
        callback = fake.authorize(started["authorization_url"])[len(ORIGIN) :]
        check = _came_back(browser, callback)
        page = browser.get(check).get_data(as_text=True)
        token = page.split('name="csrf_token" value="')[1].split('"')[0]
        assert token
        assert browser.post(check).status_code == 400
        assert fake.counts["token"] == 0
        assert browser.post(check, data={"csrf_token": token}).status_code == 200
        assert fake.counts["token"] == 1


def _toolkit(sink: list[Any]) -> Any:
    from services.agent.tools import ToolContext
    from services.agent.tools.mcp import McpToolkit

    return McpToolkit(ToolContext(api_key="k", surface="chat", extras={"viz_sink": sink}))


def _unwrap(text: str) -> dict[str, Any]:
    return json.loads(text.split("\n", 1)[1].rsplit("\n", 1)[0])


def _cards(sink: list[Any]) -> list[dict[str, Any]]:
    frames = [entry.frame if hasattr(entry, "frame") else entry for entry in sink]
    return [
        {"kind": frame.kind, "spec": frame.spec}
        for frame in frames
        if getattr(frame, "kind", "") == "connector_sign_in"
    ]


def _add_to_sign_in_later(browser: Any, url: str) -> dict[str, Any]:
    status, body = ask(
        browser,
        "POST",
        f"{MCP}/servers",
        {"key": KEY, "title": "Fal", "url": url, "auth_method": "oauth", "sign_in_later": True},
    )
    assert status == 201, body
    return body["data"]


def test_a_connector_saved_to_sign_in_later_is_on_and_offers_nothing_until_then(browser) -> None:
    from services.agent.mcp.prompt import mcp_prompt_section

    with fakes.FakeOAuthServer() as fake:
        data = _add_to_sign_in_later(browser, fake.url)
        assert data["enabled"] is True
        assert data["oauth"]["state"] == "needs_sign_in"
        assert data["auth_method"] == "oauth"
        assert fake.counts["register"] == 0 and fake.counts["token"] == 0
        section = mcp_prompt_section("chat")
        assert section is not None
        assert "fal (Fal)" in section.body and "needs the operator to sign in" in section.body

        sink: list[Any] = []
        kit = _toolkit(sink)
        tools = fake.counts["tools"]
        first = _unwrap(kit.list_mcp_tools(KEY))
        second = _unwrap(kit.call_mcp_tool(KEY, "list_models", {}))
        assert "needs them to sign in" in first["next_step"]
        assert "needs them to sign in" in second["next_step"]
        assert fake.counts["tools"] == tools
        assert _cards(sink) == [
            {
                "kind": "connector_sign_in",
                "spec": {
                    "key": KEY,
                    "title": "Fal",
                    "state": "needs_sign_in",
                    "page": f"/agent/config/connectors/custom/{KEY}",
                },
            }
        ]

        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        section = mcp_prompt_section("chat")
        assert section is not None and "needs the operator to sign in" not in section.body


def test_a_connector_whose_sign_in_stopped_working_asks_for_a_reconnect(browser) -> None:
    from services.agent.mcp import store

    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        complete(browser, callback)
        assert run_check(browser)["ok"] is True
        store.set_enabled(KEY, True)
        registry.invalidate()
        fake.expire_access_tokens()
        fake.refresh_status = 400
        fake.refresh_error = "invalid_grant"
        oauth.reset()
        sink: list[Any] = []
        answer = _unwrap(_toolkit(sink).call_mcp_tool(KEY, "list_models", {}))
        assert "lost access to Fal" in answer["next_step"]
        assert "reconnect" in answer["next_step"]
        assert [card["spec"]["state"] for card in _cards(sink)] == ["expired"]


def test_sign_in_later_needs_a_server_that_asks_for_a_sign_in(browser) -> None:
    from services.agent.mcp import store

    with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
        status, body = ask(
            browser,
            "POST",
            f"{MCP}/servers",
            {
                "key": KEY,
                "title": "Fal",
                "url": fake.url,
                "auth_method": "oauth",
                "sign_in_later": True,
            },
        )
        assert status == 409
        assert store.get_row(KEY) is None


def _probe(browser: Any, url: str) -> tuple[int, dict[str, Any]]:
    return ask(browser, "POST", f"{MCP}/probe", {"url": url})


def store_row(key: str) -> Any:
    from services.agent.mcp import store

    return store.get_row(key)


def _nothing_saved() -> bool:
    from services.agent.mcp import store

    return store.get_row(KEY) is None and oauth.auth_state(KEY, "") == oauth.STATE_NONE


class TestLookingBeforeAdding:
    def test_a_server_that_needs_no_sign_in(self, browser) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
            status, body = _probe(browser, fake.url)
            assert status == 200, body
            found = body["data"]
            assert found["detected"] == "none"
            assert found["url"] == fake.url and found["host"] == urlsplit(fake.url).hostname
            assert found["name"]
            assert _nothing_saved()

    @pytest.mark.parametrize(
        ("knobs", "registration", "document"),
        [
            ({}, True, False),
            ({"no_registration": True}, False, False),
            ({"client_id_metadata_document": True}, True, True),
        ],
    )
    def test_a_server_that_asks_for_a_sign_in(
        self, browser, knobs: dict[str, Any], registration: bool, document: bool
    ) -> None:
        with fakes.FakeOAuthServer(**knobs) as fake:
            found = _probe(browser, fake.url)[1]["data"]
            assert found["detected"] == "oauth"
            assert found["registration"] is registration
            assert found["client_id_metadata_document"] is document
            assert fake.counts["register"] == 0
            assert _nothing_saved()

    def test_a_server_that_wants_a_key(self, browser) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False, api_key=API_KEY) as fake:
            assert _probe(browser, fake.url)[1]["data"]["detected"] == "header"
            assert _nothing_saved()

    @pytest.mark.parametrize("challenge", ["ApiKey", ""], ids=["ApiKey challenge", "no challenge"])
    @pytest.mark.parametrize("refused", [401, 403])
    def test_a_refusal_for_want_of_a_key_leads_to_the_header_form(
        self, browser, refused: int, challenge: str
    ) -> None:
        with fakes.FakeOAuthServer(
            oauth=False,
            metadata=False,
            api_key=API_KEY,
            refuse_status=refused,
            key_challenge=challenge,
        ) as fake:
            status, body = _probe(browser, fake.url)

            assert status == 200, body
            assert body["data"]["detected"] == "header"
            assert fake.counts["register"] == 0
            assert _nothing_saved()
            if refused == 403:
                assert fake.well_known_requests() == []

            added = _add_with(browser, fake.url, "header", headers={"X-Api-Key": API_KEY})
            assert added[0] == 201, added[1]
            assert added[1]["data"]["enabled"] is True

    @pytest.mark.parametrize("named", [True, False], ids=["metadata named", "bare Bearer"])
    def test_a_403_offering_bearer_still_leads_to_a_sign_in(self, browser, named: bool) -> None:
        with fakes.FakeOAuthServer(refuse_status=403, challenge=named) as fake:
            status, body = _probe(browser, fake.url)

            assert status == 200, body
            assert body["data"]["detected"] == "oauth"
            assert fake.well_known_requests()
            assert _nothing_saved()

    @pytest.mark.parametrize("refused", [404, 500, 502])
    def test_any_other_refusal_is_not_an_mcp_server(self, browser, refused: int) -> None:
        with fakes.FakeOAuthServer(
            oauth=False, metadata=False, api_key=API_KEY, refuse_status=refused
        ) as fake:
            status, body = _probe(browser, fake.url)

            assert status == 422, body
            assert body["message"]
            assert fake.well_known_requests() == []
            assert _nothing_saved()

    def test_an_address_that_is_not_an_mcp_server(self, browser) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
            status, body = _probe(browser, f"{fake.base}/nothing-here")
            assert status == 422
            assert body["message"]
            assert _nothing_saved()


def _add_with(browser: Any, url: str, method: str, **more: Any) -> tuple[int, dict[str, Any]]:
    body = {"key": KEY, "title": "Fal", "url": url, "auth_method": method, **more}
    return ask(browser, "POST", f"{MCP}/servers", body)


class TestAddingInTwoSteps:
    def test_a_key_is_tested_before_anything_is_saved(self, browser) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False, api_key=API_KEY) as fake:
            status, body = _add_with(browser, fake.url, "header", headers={"X-Api-Key": "wrong"})
            assert status == 422 and "refused" in body["message"]
            assert _nothing_saved()

            status, body = _add_with(browser, fake.url, "header", headers={"X-Api-Key": API_KEY})
            assert status == 201, body
            data = body["data"]
            assert data["enabled"] is True and data["auth_method"] == "header"
            assert data["last_test_ok"] is True
            assert API_KEY not in json.dumps(ask(browser, "GET", MCP)[1])

    def test_no_sign_in_is_tested_and_saved_on(self, browser) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
            status, body = _add_with(browser, fake.url, "none")
            assert status == 201, body
            assert body["data"]["enabled"] is True
            assert body["data"]["auth_method"] == "none"

    def test_a_server_that_wants_a_sign_in_is_not_saved_without_one(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            assert _add_with(browser, fake.url, "none")[0] == 422
            assert _add_with(browser, fake.url, "oauth")[0] == 409
            assert _nothing_saved()

    def test_an_oauth_connector_signs_in_first_and_is_saved_once_it_answers(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            body = {"title": "Fal", "url": fake.url, "auth_method": "oauth"}
            status, started = ask(browser, "POST", f"{MCP}/sign-ins", body)
            assert status == 200, started
            key = started["data"]["key"]
            flow = started["data"]["sign_in"]["flow_id"]
            assert key == "fal"
            assert _nothing_saved()
            location = fake.authorize(started["data"]["sign_in"]["authorization_url"])
            assert complete(browser, location[len(ORIGIN) :]).status_code == 200
            assert store_row(KEY) is None

            status, saved = ask(browser, "POST", f"{MCP}/sign-ins/{flow}")
            assert status == 201, saved
            data = saved["data"]
            assert data["enabled"] is True and data["auth_method"] == "oauth"
            assert data["oauth"]["state"] == "signed_in"
            assert data["last_test_ok"] is True
            assert ask(browser, "POST", f"{MCP}/sign-ins/{flow}")[0] == 404

    def test_finishing_before_the_sign_in_did_saves_nothing(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            body = {"key": KEY, "title": "Fal", "url": fake.url, "auth_method": "oauth"}
            started = ask(browser, "POST", f"{MCP}/sign-ins", body)[1]["data"]
            status, _ = ask(browser, "POST", f"{MCP}/sign-ins/{started['sign_in']['flow_id']}")
            assert status == 409
            assert _nothing_saved()

    def test_cancelling_forgets_the_sign_in_and_another_browser_cannot_finish(
        self, app, browser
    ) -> None:
        with fakes.FakeOAuthServer() as fake:
            body = {"key": KEY, "title": "Fal", "url": fake.url, "auth_method": "oauth"}
            started = ask(browser, "POST", f"{MCP}/sign-ins", body)[1]["data"]
            flow = started["sign_in"]["flow_id"]
            location = fake.authorize(started["sign_in"]["authorization_url"])
            complete(browser, location[len(ORIGIN) :])
            stranger = _browser(app)
            assert ask(stranger, "POST", f"{MCP}/sign-ins/{flow}")[0] == 404
            assert ask(browser, "DELETE", f"{MCP}/sign-ins/{flow}")[0] == 200
            assert _nothing_saved()
            assert oauth_store.load(KEY, fake.url) is None
            assert ask(browser, "POST", f"{MCP}/sign-ins/{flow}")[0] == 404


class TestYourOwnOAuthClient:
    def test_signs_in_with_it_and_a_reconnect_uses_it_again(self, browser) -> None:
        with fakes.FakeOAuthServer(no_registration=True) as fake:
            fake.add_client("traders-client", f"{ORIGIN}{oauth.CALLBACK_PATH}", "traders-secret")
            body = {
                "key": KEY,
                "title": "Fal",
                "url": fake.url,
                "auth_method": "oauth",
                "client": {"id": "traders-client", "secret": "traders-secret"},
            }
            status, started = ask(browser, "POST", f"{MCP}/sign-ins", body)
            assert status == 200, started
            assert "traders-secret" not in json.dumps(started)
            sign = started["data"]["sign_in"]
            assert "client_id=traders-client" in sign["authorization_url"]
            complete(browser, fake.authorize(sign["authorization_url"])[len(ORIGIN) :])
            assert ask(browser, "POST", f"{MCP}/sign-ins/{sign['flow_id']}")[0] == 201
            assert fake.counts["register"] == 0
            assert fake.client_auths[0].startswith("client_secret_")
            record = oauth_store.load(KEY, fake.url)
            assert record is not None and record.own_client is True
            listing = json.dumps(ask(browser, "GET", MCP)[1])
            assert "traders-secret" not in listing

            assert ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-out")[0] == 200
            _, again = sign_in(browser, fake)
            assert complete(browser, again).status_code == 200
            assert fake.counts["register"] == 0
            assert oauth.auth_state(KEY, fake.url) == oauth.STATE_SIGNED_IN

    def test_an_id_that_is_not_plain_text_is_refused(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            body = {
                "key": KEY,
                "title": "Fal",
                "url": fake.url,
                "auth_method": "oauth",
                "client": {"id": "bad id\nx"},
            }
            assert ask(browser, "POST", f"{MCP}/sign-ins", body)[0] == 400
            assert fake.counts["register"] == 0


class TestChangingHowItSignsIn:
    def test_a_new_way_is_kept_only_once_it_works(self, browser) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False, api_key=API_KEY) as fake:
            _add_with(browser, fake.url, "header", headers={"X-Api-Key": API_KEY})
            status, body = ask(browser, "PUT", f"{MCP}/servers/{KEY}/auth", {"auth_method": "none"})
            assert status == 422
            assert row(browser)["auth_method"] == "header"
            status, body = ask(
                browser, "PUT", f"{MCP}/servers/{KEY}/auth", {"auth_method": "oauth"}
            )
            assert status == 409
            assert row(browser)["auth_method"] == "header"

    def test_dropping_a_key_the_server_never_needed(self, browser) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
            _add_with(browser, fake.url, "header", headers={"X-Api-Key": API_KEY})
            status, body = ask(browser, "PUT", f"{MCP}/servers/{KEY}/auth", {"auth_method": "none"})
            assert status == 200, body
            assert body["data"]["auth_method"] == "none"
            assert body["data"]["enabled"] is True

    def test_no_sign_in_keeps_the_extra_headers_given(self, browser) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
            _add_with(
                browser, fake.url, "header", headers={"X-Api-Key": API_KEY, "X-Team": "desk-7"}
            )
            status, body = ask(
                browser,
                "PUT",
                f"{MCP}/servers/{KEY}/auth",
                {"auth_method": "none", "headers": {"X-Team": True}},
            )
            assert status == 200, body
            assert [header["name"] for header in body["data"]["headers"]] == ["X-Team"]
            assert API_KEY not in json.dumps(body)

    def test_switching_to_oauth_leaves_it_needing_a_sign_in(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            add(browser, fake.url)
            status, body = ask(
                browser, "PUT", f"{MCP}/servers/{KEY}/auth", {"auth_method": "oauth"}
            )
            assert status == 200, body
            assert body["data"]["auth_method"] == "oauth"
            assert body["data"]["oauth"]["state"] == "needs_sign_in"

    def test_a_bundled_connector_keeps_its_own_way(self, browser) -> None:
        status, _ = ask(browser, "PUT", f"{MCP}/servers/nse/auth", {"auth_method": "none"})
        assert status in (404, 409)


MACHINE_ID = "traders-machine-client"
MACHINE_SECRET = "traders-Machine-Secret-5521"
PUBLIC = "https://algo.example.com"


def _machine(fake: Any) -> dict[str, str]:
    fake.add_client(MACHINE_ID, "", MACHINE_SECRET)
    return {"id": MACHINE_ID, "secret": MACHINE_SECRET}


class TestAutoConnect:
    def test_the_probe_says_a_server_gives_apps_their_own_access(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as fake:
            found = _probe(browser, fake.url)[1]["data"]
            assert found["detected"] == "oauth" and found["client_credentials"] is True
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            found = _probe(browser, fake.url)[1]["data"]
            assert found["detected"] == "auto" and found["client_credentials"] is True
            assert found["registration"] is False
            assert _nothing_saved()

    def test_an_add_holds_its_name_until_it_is_saved(self, app, browser) -> None:
        gate = threading.Event()
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            client = _machine(fake)
            fake.before_token = gate
            first: list[tuple[int, dict[str, Any]]] = []
            other = _browser(app)
            thread = threading.Thread(
                target=lambda: first.append(_add_with(other, fake.url, "auto", client=client)),
                daemon=True,
            )
            thread.start()
            deadline = time.monotonic() + 10
            while not fake.token_forms and time.monotonic() < deadline:
                time.sleep(0.01)

            status, body = _add_with(browser, fake.url, "auto", client=client)
            assert status == 409 and "being saved" in body["message"]
            gate.set()
            thread.join(15)
            assert first and first[0][0] == 201, first
            assert row(browser)["oauth"]["state"] == "signed_in"

            grants = fake.counts["client_credentials"]
            status, body = _add_with(browser, fake.url, "auto", client=client)
            assert status == 409 and "already exists" in body["message"]
            assert fake.counts["client_credentials"] == grants
            assert row(browser)["oauth"]["state"] == "signed_in"

    def test_adds_a_connector_once_its_own_access_works(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            client = _machine(fake)
            status, body = _add_with(
                browser, fake.url, "auto", client={"id": MACHINE_ID, "secret": "wrong"}
            )
            assert status == 422 and "refused OpenAlgo's client ID" in body["message"]
            assert _nothing_saved()

            status, body = _add_with(browser, fake.url, "auto", client=client)
            assert status == 201, body
            data = body["data"]
            assert data["auth_method"] == "auto" and data["enabled"] is True
            assert data["oauth"]["state"] == "signed_in"
            assert data["last_test_ok"] is True
            assert fake.counts["register"] == 0
            listing = json.dumps(ask(browser, "GET", MCP)[1])
            assert MACHINE_SECRET not in listing
            assert not any(token in listing for token in fake.live_access_tokens())
            assert run_check(browser)["ok"] is True
            assert fake.authorization_headers()[-1].removeprefix("Bearer ") in (
                fake.live_access_tokens()
            )

    def test_needs_the_secret_and_no_key_header(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as fake:
            status, _ = _add_with(browser, fake.url, "auto", client={"id": MACHINE_ID})
            assert status == 400
            status, _ = _add_with(
                browser,
                fake.url,
                "auto",
                client=_machine(fake),
                headers={"Authorization": "Bearer own"},
            )
            assert status == 409
            assert fake.counts["client_credentials"] == 0
            assert _nothing_saved()

    def test_a_browser_sign_in_where_there_is_none_points_to_auto_connect(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            assert _add_with(browser, fake.url, "auto", client=_machine(fake))[0] == 201

            status, body = ask(
                browser, "PUT", f"{MCP}/servers/{KEY}/auth", {"auth_method": "oauth"}
            )

            assert (status, body["message"]) == (409, oauth.NOT_BROWSER)
            assert row(browser)["auth_method"] == "auto"
            assert row(browser)["oauth"]["state"] == "signed_in"

    def test_takes_a_name_a_refused_browser_sign_in_left(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, deny=True) as fake:
            started = _start_new(browser, fake.url)
            assert (
                browser.get(fake.authorize(started["authorization_url"])[len(ORIGIN) :]).status_code
                == 400
            )

            status, body = _add_with(browser, fake.url, "auto", client=_machine(fake))
            assert status == 201, body
            assert body["data"]["auth_method"] == "auto"

    def test_an_edit_adds_no_key_header(self, browser) -> None:
        from services.agent.mcp import store

        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            assert _add_with(browser, fake.url, "auto", client=_machine(fake))[0] == 201
            edit = {"title": "Fal", "url": fake.url, "headers": {"X-Api-Key": API_KEY}}
            status, body = ask(browser, "PUT", f"{MCP}/servers/{KEY}", edit)
            assert (status, body["message"]) == (409, store.KEY_WITH_AUTO)
            assert row(browser)["headers"] == []
            assert registry.connector_by_key(KEY).spec.oauth is True

    def test_reconnect_sends_the_secret_only_to_the_service_it_was_made_at(
        self, browser, monkeypatch
    ) -> None:
        from services.agent.mcp import oauth_discovery

        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            assert _add_with(browser, fake.url, "auto", client=_machine(fake))[0] == 201
            fetched = fake.counts["client_credentials"]
            moved = oauth_discovery.AuthMetadata(
                issuer="https://evil.example.net",
                authorization_endpoint="",
                token_endpoint="https://evil.example.net/token",
                resource=fake.url,
                source="protected-resource",
                grant_types=(oauth.CLIENT_CREDENTIALS,),
            )
            monkeypatch.setattr(oauth_discovery, "discover", lambda url, challenge: moved)
            sent: list[str] = []
            real_grant = oauth._grant_client_credentials
            monkeypatch.setattr(
                oauth,
                "_grant_client_credentials",
                lambda endpoint, *a, **k: sent.append(endpoint) or real_grant(endpoint, *a, **k),
            )
            status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
            assert status == 409, body
            assert "127.0.0.1" in body["message"] and "evil.example.net" in body["message"]
            assert "press Reconnect" in body["message"]
            assert sent == []
            assert fake.counts["client_credentials"] == fetched

    def test_switching_to_it_from_a_key_drops_the_key_once_it_works(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as fake:
            add(browser, fake.url, {"X-Team": "desk-7"})
            client = _machine(fake)
            status, body = ask(
                browser,
                "PUT",
                f"{MCP}/servers/{KEY}/auth",
                {"auth_method": "auto", "client": {"id": MACHINE_ID, "secret": "wrong"}},
            )
            assert status == 422
            assert row(browser)["auth_method"] != "auto"

            status, body = ask(
                browser,
                "PUT",
                f"{MCP}/servers/{KEY}/auth",
                {"auth_method": "auto", "client": client},
            )
            assert status == 200, body
            data = body["data"]
            assert data["auth_method"] == "auto"
            assert data["oauth"]["state"] == "signed_in"
            assert [header["name"] for header in data["headers"]] == ["X-Team"]

    def test_reconnects_with_the_saved_client_and_opens_no_page(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as fake:
            _add_with(browser, fake.url, "auto", client=_machine(fake))
            assert ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-out")[0] == 200
            assert row(browser)["oauth"]["state"] == "needs_sign_in"
            status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
            assert status == 200, body
            assert body["data"]["state"] == "succeeded"
            assert body["data"]["authorization_url"] is None
            assert row(browser)["oauth"]["state"] == "signed_in"

    def test_switching_to_a_browser_sign_in_forgets_its_access(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True) as fake:
            _add_with(browser, fake.url, "auto", client=_machine(fake))
            status, body = ask(
                browser, "PUT", f"{MCP}/servers/{KEY}/auth", {"auth_method": "oauth"}
            )
            assert status == 200, body
            assert body["data"]["oauth"]["state"] == "needs_sign_in"
            record = oauth_store.load(KEY, fake.url)
            assert record is not None
            assert record.grant is None and record.client_secret is None


class TestOpenAlgosClientThroughTheRoutes:
    def test_the_document_is_served_only_at_a_public_https_address(self, monkeypatch, app) -> None:
        stranger = app.test_client()
        assert stranger.get(oauth.CLIENT_DOCUMENT_PATH).status_code == 404

        monkeypatch.setenv("HOST_SERVER", PUBLIC)
        response = stranger.get(oauth.CLIENT_DOCUMENT_PATH)
        assert response.status_code == 200
        assert response.mimetype == "application/json"
        assert "max-age" in response.headers["Cache-Control"]
        document = response.get_json()
        assert document["client_id"] == f"{PUBLIC}{oauth.CLIENT_DOCUMENT_PATH}"
        assert document["redirect_uris"] == [f"{PUBLIC}{oauth.CALLBACK_PATH}"]

    def test_the_probe_says_whether_it_can_be_used(self, monkeypatch, browser) -> None:
        with fakes.FakeOAuthServer(client_id_metadata_document=True) as fake:
            found = _probe(browser, fake.url)[1]["data"]
            assert found["client_id_metadata_document"] is True
            assert found["client_document_ready"] is False
            monkeypatch.setenv("HOST_SERVER", PUBLIC)
            assert _probe(browser, fake.url)[1]["data"]["client_document_ready"] is True

    def test_signing_in_with_it_needs_openalgo_at_its_public_address(self, browser) -> None:
        with fakes.FakeOAuthServer(client_id_metadata_document=True) as fake:
            body = {
                "title": "Fal",
                "url": fake.url,
                "auth_method": "oauth",
                "client_id_metadata_document": True,
            }
            status, answer = ask(browser, "POST", f"{MCP}/sign-ins", body)
            assert status == 409 and "public https address" in answer["message"]
            assert fake.counts["register"] == 0
            assert _nothing_saved()

    def test_one_client_at_a_time(self, monkeypatch, browser) -> None:
        with fakes.FakeOAuthServer(client_id_metadata_document=True) as fake:
            body = {
                "title": "Fal",
                "url": fake.url,
                "auth_method": "oauth",
                "sign_in_later": True,
                "client": {"id": "mine"},
                "client_id_metadata_document": True,
            }
            assert ask(browser, "POST", f"{MCP}/servers", body)[0] == 400
            assert _nothing_saved()

    def test_saved_to_sign_in_later_with_it(self, browser) -> None:
        with fakes.FakeOAuthServer(client_id_metadata_document=True) as fake:
            body = {
                "key": KEY,
                "title": "Fal",
                "url": fake.url,
                "auth_method": "oauth",
                "sign_in_later": True,
                "client_id_metadata_document": True,
            }
            assert ask(browser, "POST", f"{MCP}/servers", body)[0] == 201
            assert oauth.reuses_client_document(KEY, fake.url) is True
            status, answer = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
            assert status == 409 and "public https address" in answer["message"]


# ---------------------------------------------------------------------------
# Review fixes
# ---------------------------------------------------------------------------

HTTPS = "https://localhost"


def _referer_sent(policy: str, page: str) -> str | None:
    """The Referer a browser sends on a same-origin form POST from ``page`` under ``policy``."""
    if policy == "no-referrer":
        return None
    if policy in ("same-origin", "strict-origin-when-cross-origin", "no-referrer-when-downgrade"):
        return page
    raise AssertionError(f"unexpected referrer policy {policy!r}")


@pytest.fixture
def csrf_browser(monkeypatch, db) -> Any:
    from flask_wtf.csrf import CSRFProtect, generate_csrf

    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setenv("HOST_SERVER", HTTPS)
    app = _app()
    app.config.update(WTF_CSRF_ENABLED=True)
    CSRFProtect(app)
    app.add_url_rule("/csrf-token", "csrf_token", lambda: generate_csrf())
    browser = app.test_client()
    with browser.session_transaction(base_url=HTTPS) as cookie:
        cookie["logged_in"] = True
        cookie["user"] = "mcp-oauth-tests"
        cookie["login_time"] = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    return browser


def _secure_json(browser: Any, method: str, path: str, body: Any = None) -> tuple[int, Any]:
    token = browser.get("/csrf-token", base_url=HTTPS).get_data(as_text=True)
    response = browser.open(
        path,
        method=method,
        json=body,
        base_url=HTTPS,
        headers={"Origin": HTTPS, "Referer": f"{HTTPS}/agent/config", "X-CSRFToken": token},
    )
    text = response.get_data(as_text=True)
    return response.status_code, (json.loads(text) if text else {})


def test_connect_on_the_check_page_passes_the_csrf_check_over_https(csrf_browser) -> None:
    import re

    with fakes.FakeOAuthServer() as fake:
        status, body = _secure_json(
            csrf_browser, "POST", f"{MCP}/servers", {"key": KEY, "title": "Fal", "url": fake.url}
        )
        assert status == 201, body
        status, body = _secure_json(csrf_browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
        assert status == 200, body
        location = fake.authorize(body["data"]["authorization_url"])
        back = csrf_browser.get(location[len(HTTPS) :], base_url=HTTPS)
        assert back.status_code == 303
        check = back.headers["Location"]
        page = csrf_browser.get(check, base_url=HTTPS)
        html = page.get_data(as_text=True)
        meta = re.search(r'<meta name="referrer" content="([^"]+)">', html)
        assert meta is not None
        assert meta.group(1) == page.headers["Referrer-Policy"] == "same-origin"
        token = re.search(r'name="csrf_token" value="([^"]+)"', html)
        assert token is not None

        referer = _referer_sent(meta.group(1), f"{HTTPS}{check}")
        response = csrf_browser.post(
            check,
            data={"csrf_token": token.group(1)},
            base_url=HTTPS,
            headers={"Referer": referer} if referer else {},
        )
        assert response.status_code == 200, response.get_data(as_text=True)[:300]
        assert oauth.auth_state(KEY, fake.url) == oauth.STATE_SIGNED_IN


def test_a_second_connect_says_the_sign_in_has_ended(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        _, callback = sign_in(browser, fake)
        back = browser.get(callback)
        check = back.headers["Location"]
        assert browser.post(check).status_code == 200
        again = browser.post(check)
        assert again.status_code == 404
        text = again.get_data(as_text=True)
        assert "This sign-in has ended" in text and "Connected" not in text
        assert fake.counts["token"] == 1


def test_a_double_click_on_connect_says_the_sign_in_has_ended(browser, monkeypatch) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        _, callback = sign_in(browser, fake)
        check = browser.get(callback).headers["Location"]
        flow_id = check.rsplit("/", 1)[1]
        owner = oauth._flows[KEY].owner
        spend = oauth._accept
        clicks: list[Any] = []

        def both_clicks_arrive(flow: Any, args: Any) -> Any:
            if not clicks:
                clicks.append("first")
                clicks.append(oauth.confirm(owner, flow_id))
            return spend(flow, args)

        monkeypatch.setattr(oauth, "_accept", both_clicks_arrive)
        late = browser.post(check)
        assert clicks == ["first", (200, oauth.SIGNED_IN_PAGE)]
        assert late.status_code == 404
        text = late.get_data(as_text=True)
        assert "This sign-in has ended" in text and "Connected" not in text
        assert fake.counts["token"] == 1


def test_the_code_is_dropped_once_it_is_spent(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        flow = oauth._flows.get(KEY)
        assert flow is None or flow.returned is None


class TestNothingLingersInMemory:
    def test_a_finished_sign_in_keeps_no_secret_and_is_dropped_later(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            add(browser, fake.url)
            started, _ = sign_in(browser, fake)
            flow = oauth._flows[KEY]
            path = f"{MCP}/servers/{KEY}/sign-in/{started['flow_id']}"
            assert ask(browser, "DELETE", path)[0] == 200
            assert flow.verifier == "" and flow.returned is None
            assert ask(browser, "GET", path)[1]["data"]["state"] == oauth.CANCELLED

            flow.finished_at -= oauth.FINISHED_KEPT_S + 1
            assert ask(browser, "GET", path)[0] == 404
            assert KEY not in oauth._flows

    def test_a_sign_in_left_waiting_expires_and_drops_its_verifier(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            add(browser, fake.url)
            started, _ = sign_in(browser, fake)
            flow = oauth._flows[KEY]
            flow.expires_at = 0.0
            path = f"{MCP}/servers/{KEY}/sign-in/{started['flow_id']}"
            assert ask(browser, "GET", path)[1]["data"]["state"] == oauth.EXPIRED
            assert flow.verifier == ""

    def test_a_new_connector_whose_wait_ran_out_is_not_saved(self, browser) -> None:
        from services.agent.mcp import adding

        with fakes.FakeOAuthServer() as fake:
            body = {"title": "Fal", "url": fake.url, "auth_method": "oauth"}
            started = ask(browser, "POST", f"{MCP}/sign-ins", body)[1]["data"]
            location = fake.authorize(started["sign_in"]["authorization_url"])
            assert complete(browser, location[len(ORIGIN) :]).status_code == 200
            for waiting in adding._pending.values():
                waiting.expires_at = 0.0

            flow = started["sign_in"]["flow_id"]
            assert ask(browser, "POST", f"{MCP}/sign-ins/{flow}")[0] == 404
            assert adding._pending == {}
            assert store_row(KEY) is None
            assert oauth_store.load(KEY, fake.url) is None


def _start_new(browser: Any, url: str) -> dict[str, Any]:
    body = {"title": "Fal", "url": url, "auth_method": "oauth"}
    status, started = ask(browser, "POST", f"{MCP}/sign-ins", body)
    assert status == 200, started
    return started["data"]["sign_in"]


def _spoiled(callback: str) -> str:
    """The callback with a code the authorization server never issued."""
    parts = urlsplit(callback)
    query = [
        (name, "not-a-code" if name == "code" else value) for name, value in parse_qsl(parts.query)
    ]
    return f"{parts.path}?{urlencode(query)}"


class TestANewConnectorsEndedSignInFreesItsName:
    """The browser only reads the end; the next attempt starts whatever it did after."""

    def test_after_the_trader_refused_it(self, browser) -> None:
        with fakes.FakeOAuthServer(deny=True) as fake:
            first = _start_new(browser, fake.url)
            back = browser.get(fake.authorize(first["authorization_url"])[len(ORIGIN) :])
            assert back.status_code == 400

            again = _start_new(browser, fake.url)
            assert again["flow_id"] != first["flow_id"]
            assert _nothing_saved()

    def test_after_the_server_refused_the_code(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            first = _start_new(browser, fake.url)
            callback = fake.authorize(first["authorization_url"])[len(ORIGIN) :]
            assert complete(browser, _spoiled(callback)).status_code == 400

            assert _start_new(browser, fake.url)["flow_id"] != first["flow_id"]
            assert _nothing_saved()

    def test_after_its_time_ran_out(self, browser) -> None:
        from services.agent.mcp import adding

        with fakes.FakeOAuthServer() as fake:
            first = _start_new(browser, fake.url)
            oauth._flows[KEY].expires_at = 0.0
            assert adding._pending[first["flow_id"]].expires_at > time.monotonic()

            assert _start_new(browser, fake.url)["flow_id"] != first["flow_id"]

    def test_after_the_connector_failed_its_test(self, browser, monkeypatch) -> None:
        from services.agent.mcp import adding

        with fakes.FakeOAuthServer() as fake:
            first = _start_new(browser, fake.url)
            location = fake.authorize(first["authorization_url"])
            assert complete(browser, location[len(ORIGIN) :]).status_code == 200
            real_check = adding._check
            monkeypatch.setattr(
                adding,
                "_check",
                lambda key, title, *_a, **_k: mcp_client.ServerCheck(
                    key=key, title=title, ok=False, latency_ms=0, message="Fal did not answer."
                ),
            )
            assert ask(browser, "POST", f"{MCP}/sign-ins/{first['flow_id']}")[0] == 422
            monkeypatch.setattr(adding, "_check", real_check)

            assert _start_new(browser, fake.url)["flow_id"] != first["flow_id"]
            assert _nothing_saved()

    def test_after_its_end_was_dropped_from_memory(self, browser) -> None:
        with fakes.FakeOAuthServer(deny=True) as fake:
            first = _start_new(browser, fake.url)
            browser.get(fake.authorize(first["authorization_url"])[len(ORIGIN) :])
            oauth._flows[KEY].finished_at -= oauth.FINISHED_KEPT_S + 1

            assert _start_new(browser, fake.url)["flow_id"] != first["flow_id"]

    def test_a_sign_in_that_signed_in_keeps_its_name_until_it_is_saved(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            first = _start_new(browser, fake.url)
            location = fake.authorize(first["authorization_url"])
            assert complete(browser, location[len(ORIGIN) :]).status_code == 200
            oauth._flows[KEY].finished_at -= oauth.FINISHED_KEPT_S + 1

            body = {"title": "Fal", "url": fake.url, "auth_method": "oauth"}
            assert ask(browser, "POST", f"{MCP}/sign-ins", body)[0] == 409
            status, saved = ask(browser, "POST", f"{MCP}/sign-ins/{first['flow_id']}")
            assert status == 201, saved

    def test_a_sign_in_still_running_keeps_its_name(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            _start_new(browser, fake.url)
            body = {"title": "Fal", "url": fake.url, "auth_method": "oauth"}
            status, refused = ask(browser, "POST", f"{MCP}/sign-ins", body)
            assert (status, "is waiting" in refused["message"]) == (409, True)

    def test_an_ended_sign_in_can_still_be_cancelled_by_its_browser(self, app, browser) -> None:
        with fakes.FakeOAuthServer(deny=True) as fake:
            first = _start_new(browser, fake.url)
            browser.get(fake.authorize(first["authorization_url"])[len(ORIGIN) :])
            path = f"{MCP}/sign-ins/{first['flow_id']}"
            assert ask(_browser(app), "DELETE", path)[0] == 404
            assert ask(browser, "DELETE", path)[0] == 200


def test_a_new_sign_in_waits_while_another_under_that_name_is_saved(browser, monkeypatch) -> None:
    from services.agent.mcp import adding
    from services.agent.mcp.store import StoreError

    with fakes.FakeOAuthServer() as fake:
        body = {"title": "Fal", "url": fake.url, "auth_method": "oauth"}
        started = ask(browser, "POST", f"{MCP}/sign-ins", body)[1]["data"]
        flow = started["sign_in"]["flow_id"]
        owner = adding._pending[flow].owner
        location = fake.authorize(started["sign_in"]["authorization_url"])
        assert complete(browser, location[len(ORIGIN) :]).status_code == 200

        test_it = adding._check
        refused: list[str] = []

        def another_start_meanwhile(*args: Any, **kwargs: Any) -> Any:
            with pytest.raises(StoreError) as caught:
                adding.start_sign_in(body, owner=owner, origin=ORIGIN)
            refused.append(str(caught.value))
            record = oauth_store.load(KEY, fake.url)
            assert record is not None and record.tokens is not None
            return test_it(*args, **kwargs)

        monkeypatch.setattr(adding, "_check", another_start_meanwhile)
        status, saved = ask(browser, "POST", f"{MCP}/sign-ins/{flow}")
        assert status == 201, saved
        assert refused and "being saved" in refused[0]
        assert saved["data"]["oauth"]["state"] == "signed_in"


def test_an_oauth_connector_takes_no_key_header_by_an_edit(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        _add_with(browser, fake.url, "oauth", sign_in_later=True)
        edit = {"title": "Fal", "url": fake.url, "headers": {"X-Api-Key": API_KEY}}
        status, body = ask(browser, "PUT", f"{MCP}/servers/{KEY}", edit)
        assert status == 409 and "API key" in body["message"]
        assert row(browser)["headers"] == []
        assert registry.connector_by_key(KEY).spec.oauth is True


def test_a_row_saved_as_oauth_with_a_key_header_does_not_sign_in(db) -> None:
    from services.agent.mcp import store

    with fakes.FakeOAuthServer() as fake:
        store.save_custom(
            store.check_custom(key=KEY, title="Fal", url=fake.url, auth_method="none")
        )
        model = store._model(KEY)
        model.auth_method = "oauth"
        model.header_names = ["X-Api-Key"]
        harness.agent_db.db_session.commit()
        registry.invalidate()
        assert store.get_row(KEY).signs_in is False
        assert registry.connector_by_key(KEY).spec.oauth is False


class TestChangingHowItSignsInSafely:
    @pytest.mark.parametrize(
        "headers",
        [["X-Api-Key", API_KEY], {"X-Api-Key": 12345}, {"Bad Name": "value"}, "X-Api-Key"],
    )
    def test_headers_are_checked_before_anything_is_sent(self, browser, headers) -> None:
        with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
            _add_with(browser, fake.url, "none")
            sent = len(fake.requests)
            status, body = ask(
                browser,
                "PUT",
                f"{MCP}/servers/{KEY}/auth",
                {"auth_method": "header", "headers": headers},
            )
            assert status == 400, body
            assert len(fake.requests) == sent
            assert row(browser)["auth_method"] == "none"

    def test_moving_from_a_sign_in_to_a_key_revokes_it_and_keeps_your_client(self, browser) -> None:
        with fakes.FakeOAuthServer(no_registration=True, api_key=API_KEY) as fake:
            fake.add_client("traders-client", f"{ORIGIN}{oauth.CALLBACK_PATH}", "traders-secret")
            body = {
                "key": KEY,
                "title": "Fal",
                "url": fake.url,
                "auth_method": "oauth",
                "client": {"id": "traders-client", "secret": "traders-secret"},
            }
            started = ask(browser, "POST", f"{MCP}/sign-ins", body)[1]["data"]["sign_in"]
            fake.api_key = None
            complete(browser, fake.authorize(started["authorization_url"])[len(ORIGIN) :])
            assert ask(browser, "POST", f"{MCP}/sign-ins/{started['flow_id']}")[0] == 201
            fake.api_key = API_KEY
            fake.oauth = False

            status, body = ask(
                browser,
                "PUT",
                f"{MCP}/servers/{KEY}/auth",
                {"auth_method": "header", "headers": {"X-Api-Key": API_KEY}},
            )
            assert status == 200, body
            assert body["data"]["auth_method"] == "header"
            assert fake.counts["revoke"] == 1
            record = oauth_store.load(KEY, fake.url)
            assert record is not None and record.tokens is None
            assert record.own_client is True and record.client_id == "traders-client"


class TestYourOwnClientStaysWithItsService:
    def test_a_saved_client_is_not_sent_to_another_service(self, db, monkeypatch) -> None:
        from services.agent.mcp import oauth_discovery, oauth_http

        with fakes.FakeOAuthServer(no_registration=True) as fake:
            harness.add_connector(fake.url)
            meta = oauth.discover(fake.url, None)
            assert meta is not None
            oauth.require_sign_in(
                KEY,
                fake.url,
                client=oauth.OwnClient(id="client-A", secret="A-secret-123"),
                issuer=meta.issuer,
                token_endpoint=meta.token_endpoint,
            )
            moved = oauth_discovery.AuthMetadata(
                issuer="https://evil.example.net",
                authorization_endpoint="https://evil.example.net/authorize",
                token_endpoint="https://evil.example.net/token",
                resource=fake.url,
                source="protected-resource",
            )
            monkeypatch.setattr(oauth_discovery, "discover", lambda url, challenge: moved)
            sent: list[str] = []
            monkeypatch.setattr(
                oauth_http, "post_form", lambda url, *a, **k: sent.append(url) or None
            )
            with pytest.raises(oauth.SignInError) as refused:
                oauth.start(KEY, fake.url, owner="alice-owner-token", origin=ORIGIN)
            message = str(refused.value)
            assert "127.0.0.1" in message and "evil.example.net" in message
            assert "Enter your OAuth client" in message
            assert sent == []
            assert KEY not in oauth._flows

    def test_a_client_saved_without_its_service_is_entered_again(self, db, monkeypatch) -> None:
        with fakes.FakeOAuthServer(no_registration=True) as fake:
            harness.add_connector(fake.url)
            oauth.require_sign_in(
                KEY, fake.url, client=oauth.OwnClient(id="client-A", secret="A-secret-123")
            )
            with pytest.raises(oauth.SignInError) as refused:
                oauth.start(KEY, fake.url, owner="alice-owner-token", origin=ORIGIN)
            assert "Enter your OAuth client again" in str(refused.value)
            assert fake.counts["token"] == 0

    def test_saved_to_sign_in_later_it_signs_in_at_its_own_service(self, browser) -> None:
        with fakes.FakeOAuthServer(no_registration=True) as fake:
            fake.add_client("traders-client", f"{ORIGIN}{oauth.CALLBACK_PATH}", "traders-secret")
            status, _ = _add_with(
                browser,
                fake.url,
                "oauth",
                sign_in_later=True,
                client={"id": "traders-client", "secret": "traders-secret"},
            )
            assert status == 201
            record = oauth_store.load(KEY, fake.url)
            assert record is not None and record.issuer == fake.issuer
            _, callback = sign_in(browser, fake)
            assert complete(browser, callback).status_code == 200
            assert oauth.auth_state(KEY, fake.url) == oauth.STATE_SIGNED_IN


CALLBACK = f"{ORIGIN}{oauth.CALLBACK_PATH}"
OLD_CLIENT = {"id": "client-A", "secret": "A-secret-123"}
NEW_CLIENT = {"id": "client-B", "secret": "B-secret-456"}


def _signed_in_as(browser: Any, fake: Any, client: dict[str, str]) -> None:
    """Add the connector by signing in with the trader's own ``client``, and hold its tokens."""
    body = {"key": KEY, "title": "Fal", "url": fake.url, "auth_method": "oauth", "client": client}
    status, started = ask(browser, "POST", f"{MCP}/sign-ins", body)
    assert status == 200, started
    flow = started["data"]["sign_in"]
    complete(browser, fake.authorize(flow["authorization_url"])[len(ORIGIN) :])
    assert ask(browser, "POST", f"{MCP}/sign-ins/{flow['flow_id']}")[0] == 201
    record = oauth_store.load(KEY, fake.url)
    assert record is not None and record.tokens is not None
    assert record.client_id == client["id"]


def _replace_client(browser: Any, client: dict[str, str] | None) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = {"auth_method": "oauth", **({"client": client} if client else {})}
    return ask(browser, "PUT", f"{MCP}/servers/{KEY}/auth", body)


@pytest.fixture
def secrets_sent(monkeypatch) -> list[tuple[str, str | None]]:
    """Every request that carried a client to a sign-in service: where it went, and its secret."""
    sent: list[tuple[str, str | None]] = []
    real = oauth._post_token

    def post_token(url: str, fields: Any, client: Any, connector_url: str) -> Any:
        sent.append((url, client.secret))
        return real(url, fields, client, connector_url)

    monkeypatch.setattr(oauth, "_post_token", post_token)
    return sent


class TestReplacingTheClient:
    """A connector on OAuth takes a new client on its Configuration tab, and is never deleted."""

    def test_a_new_client_replaces_the_one_it_signed_in_with(self, browser, secrets_sent) -> None:
        with fakes.FakeOAuthServer(no_registration=True) as fake:
            fake.add_client(OLD_CLIENT["id"], CALLBACK, OLD_CLIENT["secret"])
            fake.add_client(NEW_CLIENT["id"], CALLBACK, NEW_CLIENT["secret"])
            _signed_in_as(browser, fake, OLD_CLIENT)

            status, body = _replace_client(browser, NEW_CLIENT)

            assert status == 200, body
            assert body["data"]["oauth"]["state"] == "needs_sign_in"
            assert NEW_CLIENT["secret"] not in json.dumps(body)
            assert fake.counts["revoke"] == 1
            record = oauth_store.load(KEY, fake.url)
            assert record is not None and record.tokens is None
            assert (record.client_id, record.own_client, record.issuer) == (
                NEW_CLIENT["id"],
                True,
                fake.issuer,
            )
            started, callback = sign_in(browser, fake)
            assert f"client_id={NEW_CLIENT['id']}" in started["authorization_url"]
            assert complete(browser, callback).status_code == 200
            assert oauth.auth_state(KEY, fake.url) == oauth.STATE_SIGNED_IN
            token, revoke = f"{fake.base}/token", f"{fake.base}/revoke"
            assert secrets_sent == [
                (token, OLD_CLIENT["secret"]),
                (revoke, OLD_CLIENT["secret"]),
                (token, NEW_CLIENT["secret"]),
            ]

    def test_a_client_from_the_service_it_moved_to_is_used_there_alone(
        self, browser, secrets_sent
    ) -> None:
        with (
            fakes.FakeOAuthServer(no_registration=True) as fake,
            fakes.FakeOAuthServer(no_registration=True) as moved,
        ):
            fake.add_client(OLD_CLIENT["id"], CALLBACK, OLD_CLIENT["secret"])
            moved.add_client(NEW_CLIENT["id"], CALLBACK, NEW_CLIENT["secret"])
            _signed_in_as(browser, fake, OLD_CLIENT)
            fake.authorization_server = moved.issuer
            status, refused = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
            assert status != 200 and "on its Configuration tab" in refused["message"], refused

            status, body = _replace_client(browser, NEW_CLIENT)

            assert status == 200, body
            record = oauth_store.load(KEY, fake.url)
            assert record is not None
            assert (record.client_id, record.issuer) == (NEW_CLIENT["id"], moved.issuer)
            started, callback = sign_in(browser, moved)
            assert started["authorization_url"].startswith(f"{moved.base}/authorize?")
            assert complete(browser, callback).status_code == 200
            assert secrets_sent == [
                (f"{fake.base}/token", OLD_CLIENT["secret"]),
                (f"{fake.base}/revoke", OLD_CLIENT["secret"]),
                (f"{moved.base}/token", NEW_CLIENT["secret"]),
            ]

    def test_choosing_registration_drops_your_own_client(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            fake.add_client(OLD_CLIENT["id"], CALLBACK, OLD_CLIENT["secret"])
            _signed_in_as(browser, fake, OLD_CLIENT)

            status, body = _replace_client(browser, None)

            assert status == 200, body
            assert fake.counts["revoke"] == 1
            record = oauth_store.load(KEY, fake.url)
            assert record is not None and not record.own_client and record.client_id is None
            _, callback = sign_in(browser, fake)
            assert complete(browser, callback).status_code == 200
            assert fake.counts["register"] == 1


def _saved_headers() -> dict[str, str]:
    from services.agent.mcp import store

    saved = store.get_row(KEY)
    assert saved is not None
    return store.header_values(KEY, saved.header_names)


def _to_oauth(browser: Any, **body: Any) -> tuple[int, dict[str, Any]]:
    return ask(browser, "PUT", f"{MCP}/servers/{KEY}/auth", {"auth_method": "oauth", **body})


class TestTheExtraHeadersOfABrowserSignIn:
    """What the Browser sign-in form sends as extra headers is what the connector keeps."""

    def test_switching_to_it_saves_them_as_edited(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            add(browser, fake.url, {"X-Workspace": "desk-1", "X-Region": "eu"})

            status, body = _to_oauth(browser, headers={"X-Workspace": "desk-2", "X-Trace": "on"})

            assert status == 200, body
            assert _saved_headers() == {"X-Workspace": "desk-2", "X-Trace": "on"}
            assert "desk-2" not in json.dumps(body)

    def test_replacing_the_client_saves_them_as_edited(self, browser) -> None:
        with fakes.FakeOAuthServer(no_registration=True) as fake:
            fake.add_client(OLD_CLIENT["id"], CALLBACK, OLD_CLIENT["secret"])
            fake.add_client(NEW_CLIENT["id"], CALLBACK, NEW_CLIENT["secret"])
            _signed_in_as(browser, fake, OLD_CLIENT)

            status, body = _to_oauth(browser, client=NEW_CLIENT, headers={"X-Workspace": "desk-2"})
            assert status == 200, body
            assert _saved_headers() == {"X-Workspace": "desk-2"}

            assert _to_oauth(browser, client=NEW_CLIENT, headers={"X-Workspace": True})[0] == 200
            assert _saved_headers() == {"X-Workspace": "desk-2"}

            assert _to_oauth(browser, client=NEW_CLIENT, headers={})[0] == 200
            assert _saved_headers() == {}

    @pytest.mark.parametrize(
        "headers",
        [{"Authorization": "Bearer typed-in"}, {"X-Api-Key": True}, {"X-Session": "s-1"}],
    )
    def test_a_header_that_carries_a_key_is_refused_before_anything_changes(
        self, browser, headers
    ) -> None:
        with fakes.FakeOAuthServer(api_key=API_KEY) as fake:
            add(browser, fake.url, {"X-Api-Key": API_KEY, "X-Workspace": "desk-1"})
            sent = len(fake.requests)

            status, body = _to_oauth(browser, headers={"X-Workspace": True, **headers})

            assert status == 409, body
            assert next(iter(headers)) in body["message"]
            assert len(fake.requests) == sent
            assert row(browser)["auth_method"] != "oauth"
            assert _saved_headers() == {"X-Api-Key": API_KEY, "X-Workspace": "desk-1"}

    def test_a_header_the_server_would_refuse_is_refused_as_an_edit_is(self, browser) -> None:
        with fakes.FakeOAuthServer() as fake:
            add(browser, fake.url, {"X-Workspace": "desk-1"})

            status, _ = _to_oauth(browser, headers={"Bad Name": "value"})

            assert status == 400
            assert row(browser)["auth_method"] != "oauth"
            assert _saved_headers() == {"X-Workspace": "desk-1"}

    def test_without_headers_it_keeps_the_extra_ones_and_drops_the_key(self, browser) -> None:
        with fakes.FakeOAuthServer(api_key=API_KEY) as fake:
            add(browser, fake.url, {"X-Api-Key": API_KEY, "X-Workspace": "desk-1"})

            assert _to_oauth(browser)[0] == 200
            assert _saved_headers() == {"X-Workspace": "desk-1"}


def _to_auto(browser: Any, fake: Any, **body: Any) -> tuple[int, dict[str, Any]]:
    change = {"auth_method": "auto", "client": _machine(fake), **body}
    return ask(browser, "PUT", f"{MCP}/servers/{KEY}/auth", change)


class TestTheExtraHeadersOfAutoConnect:
    """Auto-connect keeps the extra headers its form sends, as a Browser sign-in does."""

    def test_switching_to_it_saves_them_as_edited(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            add(browser, fake.url, {"X-Workspace": "desk-1", "X-Region": "eu"})

            status, body = _to_auto(
                browser, fake, headers={"X-Workspace": "desk-2", "X-Trace": "on"}
            )

            assert status == 200, body
            assert body["data"]["auth_method"] == "auto"
            assert _saved_headers() == {"X-Workspace": "desk-2", "X-Trace": "on"}
            assert "desk-2" not in json.dumps(body)

    def test_replacing_the_client_saves_them_as_edited(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            assert _add_with(browser, fake.url, "auto", client=_machine(fake))[0] == 201

            assert _to_auto(browser, fake, headers={"X-Workspace": "desk-2"})[0] == 200
            assert _saved_headers() == {"X-Workspace": "desk-2"}

            assert _to_auto(browser, fake, headers={"X-Workspace": True})[0] == 200
            assert _saved_headers() == {"X-Workspace": "desk-2"}

            assert _to_auto(browser, fake, headers={})[0] == 200
            assert _saved_headers() == {}

    @pytest.mark.parametrize(
        "headers",
        [{"Authorization": "Bearer typed-in"}, {"X-Api-Key": True}, {"X-Session": "s-1"}],
    )
    def test_a_header_that_carries_a_key_is_refused_before_access_is_fetched(
        self, browser, headers
    ) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, api_key=API_KEY) as fake:
            add(browser, fake.url, {"X-Api-Key": API_KEY, "X-Workspace": "desk-1"})

            status, body = _to_auto(browser, fake, headers={"X-Workspace": True, **headers})

            assert status == 409, body
            assert next(iter(headers)) in body["message"]
            assert fake.counts["client_credentials"] == 0
            assert row(browser)["auth_method"] != "auto"
            assert _saved_headers() == {"X-Api-Key": API_KEY, "X-Workspace": "desk-1"}

    def test_a_header_the_server_would_refuse_is_refused_before_access_is_fetched(
        self, browser
    ) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            add(browser, fake.url, {"X-Workspace": "desk-1"})

            status, _ = _to_auto(browser, fake, headers={"Bad Name": "value"})

            assert status == 400
            assert fake.counts["client_credentials"] == 0
            assert _saved_headers() == {"X-Workspace": "desk-1"}

    def test_the_test_before_switching_sends_the_edited_values(self, browser) -> None:
        with fakes.FakeOAuthServer(client_credentials=True, browser=False) as fake:
            add(browser, fake.url, {"X-Workspace": "desk-1"})
            seen = len(fake.requests)

            assert _to_auto(browser, fake, headers={"X-Workspace": "desk-2"})[0] == 200

            sent = [
                value
                for request in fake.requests[seen:]
                for name, value in request["headers"].items()
                if name.lower() == "x-workspace"
            ]
            assert sent and set(sent) == {"desk-2"}


class TestAnAddressNotSavedYet:
    """The probe and the add flow's test reach a typed address as a sign-in does."""

    @pytest.fixture
    def dialled(self, monkeypatch) -> list[tuple[str, int]]:
        """Every host or address any TCP connect is asked for. Only 127.0.0.1 is really dialled."""
        import socket

        import httpcore

        from services.agent.mcp import oauth_http

        calls: list[tuple[str, int]] = []
        real_connect = socket.create_connection

        def connect(address: tuple[str, int], *args: Any, **kwargs: Any) -> Any:
            calls.append((str(address[0]), int(address[1])))
            if address[0] != "127.0.0.1":
                raise OSError("not dialled in this test")
            return real_connect(address, *args, **kwargs)

        def dial(address: str, port: int, timeout: Any, *_: Any) -> Any:
            if address != "127.0.0.1":
                calls.append((address, port))
                raise httpcore.ConnectError("not dialled in this test")
            return httpcore.SyncBackend().connect_tcp(address, port, timeout=timeout)

        monkeypatch.setattr(socket, "create_connection", connect)
        monkeypatch.setattr(oauth_http, "_dial", dial)
        return calls

    @staticmethod
    def _probe(browser: Any, url: str) -> tuple[int, dict[str, Any]]:
        return ask(browser, "POST", f"{MCP}/probe", {"url": url})

    @pytest.mark.parametrize(
        "url",
        ["https://0xa9fea9fe/mcp", "https://0xa9.0xfe.0xa9.0xfe/mcp", "https://2852039166/mcp"],
    )
    def test_a_link_local_address_written_as_a_number_is_not_probed(
        self, browser, dialled, url
    ) -> None:
        from services.agent.mcp import oauth_http

        status, body = self._probe(browser, url)
        assert status == 400, body
        assert body["message"] == oauth_http.ADDRESS_REFUSED
        assert dialled == []

    def test_a_name_that_resolves_to_a_link_local_address_is_not_probed(
        self, monkeypatch, browser, dialled
    ) -> None:
        from services.agent.mcp import oauth_http

        harness.resolve_as(monkeypatch, {"mcp.evil.example": ["169.254.169.254"]})
        status, body = self._probe(browser, "https://mcp.evil.example/mcp")
        assert status == 400, body
        assert body["message"] == oauth_http.ADDRESS_REFUSED
        assert dialled == []

    def test_a_name_that_turns_link_local_as_it_connects_is_not_dialled(
        self, monkeypatch, browser, dialled
    ) -> None:
        harness.resolve_as(
            monkeypatch,
            {
                "mcp.evil.example": lambda earlier: (
                    ["93.184.216.34"] if earlier < 2 else ["169.254.169.254"]
                )
            },
        )
        status, _ = self._probe(browser, "https://mcp.evil.example/mcp")
        assert status == 422
        assert dialled == []

    def test_a_connector_is_not_added_at_a_link_local_address(
        self, monkeypatch, browser, dialled
    ) -> None:
        from services.agent.mcp import oauth_http

        harness.resolve_as(monkeypatch, {"mcp.evil.example": ["169.254.169.254"]})
        for url in ("https://mcp.evil.example/mcp", "https://0xa9fea9fe/mcp"):
            status, body = _add_with(browser, url, "none")
            assert status == 400, body
            assert body["message"] == oauth_http.ADDRESS_REFUSED
        assert dialled == []
        assert _nothing_saved()

    def test_the_probe_dials_the_address_it_checked_with_no_proxy(
        self, monkeypatch, browser, dialled
    ) -> None:
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("NO_PROXY", "")
        with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
            port = urlsplit(fake.url).port
            harness.resolve_as(monkeypatch, {"localhost": ["127.0.0.1"]})
            status, body = self._probe(browser, f"http://localhost:{port}/mcp")
            assert status == 200, body
            assert dialled and set(dialled) == {("127.0.0.1", port)}
            assert fake.requests


LINK_LOCAL_ADDRESSES = ["https://0xa9fea9fe/mcp", "https://mcp.evil.example/mcp"]


def _set_saved_address(url: str, auth_method: str | None = None) -> None:
    """Write an address straight into the row, as one saved before addresses were resolved."""
    with harness.agent_db.engine.begin() as connection:
        connection.exec_driver_sql(
            "UPDATE ag_mcp_server SET url = ?, auth_method = COALESCE(?, auth_method) "
            "WHERE key = ?",
            (url, auth_method, KEY),
        )
    registry.invalidate()
    mcp_client.reset_clients()


def _new_connector(browser: Any, method: str, path: str, url: str) -> tuple[int, Any]:
    body = {"title": "Fal", "url": url}
    if path == "/servers?oauth":
        return ask(browser, method, f"{MCP}/sign-ins", {**body, "auth_method": "oauth"})
    if path == "/servers?none":
        return ask(browser, method, f"{MCP}/servers", {**body, "auth_method": "none"})
    if path == "/servers?auto":
        machine = {"id": MACHINE_ID, "secret": MACHINE_SECRET}
        return ask(
            browser, method, f"{MCP}/servers", {**body, "auth_method": "auto", "client": machine}
        )
    if path == "/servers?off":
        return ask(browser, method, f"{MCP}/servers", {**body, "key": KEY})
    if path == "/probe":
        return ask(browser, method, f"{MCP}/probe", {"url": url})
    raise AssertionError(path)


#: Every route that takes a connector address, or sends to a saved one when asked.
NEW_ADDRESS_ROUTES = ["/probe", "/servers?none", "/servers?off", "/servers?oauth", "/servers?auto"]
SAVED_ADDRESS_ROUTES = [
    "edit",
    "test",
    "switch to a key",
    "switch to no sign-in",
    "switch to OAuth",
    "switch to Auto-connect",
    "replace the OAuth client",
    "reconnect",
    "reconnect with Auto-connect",
    "a call from the agent",
]
SAVED_AS = {
    "replace the OAuth client": "oauth",
    "reconnect": "oauth",
    "reconnect with Auto-connect": "auto",
}


class TestEveryPathRefusesALinkLocalAddress:
    """The routes are listed here, so a route added later is added to the list or not covered."""

    @pytest.fixture
    def nothing_dialled(self, monkeypatch) -> list[tuple[str, int]]:
        import socket

        import httpcore

        from services.agent.mcp import oauth_http

        harness.resolve_as(monkeypatch, {"mcp.evil.example": ["169.254.169.254"]})
        calls: list[tuple[str, int]] = []
        real_connect = socket.create_connection

        def connect(address: tuple[str, int], *args: Any, **kwargs: Any) -> Any:
            if address[0] != "127.0.0.1":
                calls.append((str(address[0]), int(address[1])))
                raise OSError("not dialled in this test")
            return real_connect(address, *args, **kwargs)

        def dial(address: str, port: int, timeout: Any, *_: Any) -> Any:
            if address != "127.0.0.1":
                calls.append((address, port))
                raise httpcore.ConnectError("not dialled in this test")
            return httpcore.SyncBackend().connect_tcp(address, port, timeout=timeout)

        monkeypatch.setattr(socket, "create_connection", connect)
        monkeypatch.setattr(oauth_http, "_dial", dial)
        return calls

    @pytest.mark.parametrize("url", LINK_LOCAL_ADDRESSES)
    @pytest.mark.parametrize("route", NEW_ADDRESS_ROUTES)
    def test_a_new_address(self, browser, nothing_dialled, route, url) -> None:
        from services.agent.mcp import oauth_http

        status, body = _new_connector(browser, "POST", route, url)
        assert status == 400, body
        assert body["message"] == oauth_http.ADDRESS_REFUSED
        assert _nothing_saved()
        assert nothing_dialled == []

    @pytest.mark.parametrize("url", LINK_LOCAL_ADDRESSES)
    @pytest.mark.parametrize("route", SAVED_ADDRESS_ROUTES)
    def test_a_saved_address(self, browser, nothing_dialled, route, url) -> None:
        from services.agent.mcp import oauth_http

        with fakes.FakeOAuthServer(oauth=False, metadata=False) as fake:
            assert _add_with(browser, fake.url, "none")[0] == 201
            if route == "edit":
                status, body = ask(
                    browser, "PUT", f"{MCP}/servers/{KEY}", {"title": "Fal", "url": url}
                )
                assert (status, body["message"]) == (400, oauth_http.ADDRESS_REFUSED)
                assert store_row(KEY).url == fake.url
                assert nothing_dialled == []
                return

            _set_saved_address(url, SAVED_AS.get(route))
            if route == "test":
                status, body = ask(browser, "POST", f"{MCP}/test", {"server": KEY})
                assert status == 200, body
                result = body["results"][0]
                assert (result["ok"], result["message"]) == (False, oauth_http.ADDRESS_REFUSED)
            elif route == "a call from the agent":
                client = mcp_client.get_client(KEY)
                assert client is not None
                with pytest.raises(mcp_client.McpAddressRefused) as refused:
                    client.call_tool("anything", {})
                assert str(refused.value) == oauth_http.ADDRESS_REFUSED
                assert client.check().message == oauth_http.ADDRESS_REFUSED
            else:
                if route.startswith("reconnect"):
                    status, body = ask(browser, "POST", f"{MCP}/servers/{KEY}/sign-in")
                else:
                    change = {
                        "switch to a key": {
                            "auth_method": "header",
                            "headers": {"X-Api-Key": API_KEY},
                        },
                        "switch to no sign-in": {"auth_method": "none"},
                        "switch to OAuth": {"auth_method": "oauth"},
                        "switch to Auto-connect": {
                            "auth_method": "auto",
                            "client": {"id": MACHINE_ID, "secret": MACHINE_SECRET},
                        },
                        "replace the OAuth client": {"auth_method": "oauth", "client": NEW_CLIENT},
                    }[route]
                    status, body = ask(browser, "PUT", f"{MCP}/servers/{KEY}/auth", change)
                assert (status, body["message"]) == (400, oauth_http.ADDRESS_REFUSED)
            row = store_row(KEY)
            assert row.url == url
            assert row.auth_method == SAVED_AS.get(route, "none")
            assert row.header_names == ()
            assert nothing_dialled == []
