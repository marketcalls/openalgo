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
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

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


def test_editing_the_address_forgets_the_sign_in(browser) -> None:
    with fakes.FakeOAuthServer() as fake:
        add(browser, fake.url)
        run_check(browser)
        _, callback = sign_in(browser, fake)
        assert complete(browser, callback).status_code == 200
        status, _ = ask(
            browser,
            "PUT",
            f"{MCP}/servers/{KEY}",
            {"title": "Fal", "url": fake.url.replace("/mcp", "/v2/mcp"), "headers": {}},
        )
        assert status == 200
        assert harness.sign_in_rows() == []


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
            assert status == 400
            assert fake.counts["client_credentials"] == 0
            assert _nothing_saved()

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
