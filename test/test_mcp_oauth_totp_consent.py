"""The Remote MCP consent page when it asks for the authenticator code.

With the code field on the page a browser can send the form without a click on
either button: Return in the field, or a password manager that fills the code
and submits. HTML's implicit submission then clicks the form's default button,
the first submit button in tree order (WHATWG HTML, "Implicit submission";
WebKit ``HTMLFormElement::submitImplicitly``). These tests read the rendered
page, post every field it holds, and pick the button a browser would.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from flask import Flask
from flask.testing import FlaskClient
from flask_wtf.csrf import CSRFProtect
from werkzeug.test import TestResponse

from database import oauth_db
from utils import oauth_keys

PUBLIC_URL = "https://openalgo.example.com"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
SCOPE = "read:market read:account write:orders"
GOOD_CODE = "424242"
WRONG_CODE = "131313"


@dataclass
class _Trader:
    id: int = 1
    username: str = "trader"

    def is_totp_required_for(self, purpose: str) -> bool:
        return purpose == "mcp"

    def verify_totp(self, code: str) -> bool:
        return code == GOOD_CODE


@dataclass(frozen=True)
class _Control:
    tag: str
    attrs: dict[str, str]

    @property
    def name(self) -> str:
        return self.attrs.get("name", "")

    @property
    def value(self) -> str:
        return self.attrs.get("value", "")

    @property
    def is_submit_button(self) -> bool:
        return self.tag == "button" and self.attrs.get("type", "submit") == "submit"


class _FormReader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.controls: list[_Control] = []
        self._in_form = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "form":
            self._in_form = True
        elif self._in_form and tag in ("input", "button"):
            self.controls.append(_Control(tag, {key: value or "" for key, value in attrs}))

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._in_form = False


@dataclass(frozen=True)
class _Consent:
    url: str
    controls: list[_Control]

    def fields(self) -> dict[str, str]:
        return {
            c.name: c.value
            for c in self.controls
            if c.tag == "input" and c.attrs.get("type") == "hidden"
        }

    def default_button(self) -> _Control:
        return next(c for c in self.controls if c.is_submit_button)

    def button(self, value: str) -> _Control:
        return next(c for c in self.controls if c.is_submit_button and c.value == value)


class _Flow:
    def __init__(self, client: FlaskClient) -> None:
        self.client = client
        self.verifier = secrets.token_urlsafe(48)
        self.state = secrets.token_urlsafe(16)
        reply = client.post(
            f"{PUBLIC_URL}/oauth/register",
            json={"client_name": "Claude", "redirect_uris": [CALLBACK], "scope": SCOPE},
        )
        assert reply.status_code == 201, reply.get_data(as_text=True)
        self.client_id: str = reply.get_json()["client_id"]
        self.client_secret: str = reply.get_json()["client_secret"]

    def open_consent(self) -> _Consent:
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": CALLBACK,
                "scope": SCOPE,
                "state": self.state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        url = f"{PUBLIC_URL}/oauth/authorize?{query}"
        page = self.client.get(url)
        assert page.status_code == 200, page.get_data(as_text=True)
        return _Consent(url, _read_form(page.get_data(as_text=True)))

    def submit(self, consent: _Consent, data: dict[str, str]) -> TestResponse:
        return self.client.post(
            f"{PUBLIC_URL}/oauth/authorize", data=data, headers={"Referer": consent.url}
        )

    def exchange(self, code: str) -> TestResponse:
        return self.client.post(
            f"{PUBLIC_URL}/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CALLBACK,
                "code_verifier": self.verifier,
            },
            auth=(self.client_id, self.client_secret),
        )


def _read_form(html: str) -> list[_Control]:
    reader = _FormReader()
    reader.feed(html)
    return reader.controls


def _callback_params(reply: TestResponse) -> dict[str, list[str]]:
    assert reply.status_code == 302, reply.get_data(as_text=True)
    location = urlparse(reply.headers["Location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == CALLBACK
    return parse_qs(location.query)


@pytest.fixture
def flow(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[_Flow]:
    import blueprints.mcp_oauth as mcp_oauth
    import utils.session as session_utils
    from database.engine_factory import create_db_engine
    from limiter import limiter

    engine = create_db_engine(f"sqlite:///{tmp_path / 'oauth.db'}")
    original_bind = oauth_db.db_session.session_factory.kw.get("bind")
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=engine)
    oauth_db.Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(oauth_keys, "KEYS_DIR", tmp_path / "keys")
    monkeypatch.setenv("MCP_PUBLIC_URL", PUBLIC_URL)
    monkeypatch.setenv("MCP_OAUTH_WRITE_SCOPE_ENABLED", "True")
    monkeypatch.setenv("MCP_OAUTH_REQUIRE_APPROVAL", "False")
    monkeypatch.setattr(session_utils, "is_session_valid", lambda: True)
    trader = _Trader()
    monkeypatch.setattr(
        mcp_oauth,
        "find_user_by_exact_username",
        lambda username: trader if username == trader.username else None,
    )

    app = Flask(__name__)
    app.secret_key = secrets.token_hex(32)
    app.config.update(TESTING=True, RATELIMIT_ENABLED=False)
    csrf = CSRFProtect(app)
    limiter.init_app(app)
    app.register_blueprint(mcp_oauth.mcp_oauth_bp)
    app.register_blueprint(mcp_oauth.mcp_wellknown_bp)
    for endpoint in ("token_endpoint", "revoke_endpoint", "register_client"):
        csrf.exempt(app.view_functions[f"mcp_oauth_bp.{endpoint}"])

    client = app.test_client()
    with client.session_transaction(base_url=PUBLIC_URL) as signed_in:
        signed_in["user"] = trader.username
    yield _Flow(client)
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=original_bind)
    engine.dispose()


def test_return_in_the_code_field_approves_and_the_code_buys_a_token(flow: _Flow) -> None:
    consent = flow.open_consent()
    button = consent.default_button()

    reply = flow.submit(
        consent, {**consent.fields(), "totp_code": GOOD_CODE, button.name: button.value}
    )

    params = _callback_params(reply)
    assert "error" not in params, params
    assert params["state"] == [flow.state]
    token = flow.exchange(params["code"][0])
    assert token.status_code == 200, token.get_data(as_text=True)
    assert token.get_json()["scope"] == SCOPE


def test_return_with_a_wrong_code_grants_nothing(flow: _Flow) -> None:
    consent = flow.open_consent()
    button = consent.default_button()

    reply = flow.submit(
        consent, {**consent.fields(), "totp_code": WRONG_CODE, button.name: button.value}
    )

    assert reply.status_code == 200
    assert "Invalid TOTP code" in reply.get_data(as_text=True)
    assert _read_form(reply.get_data(as_text=True)), "the consent form is shown again"


def test_deny_is_sent_without_a_code(flow: _Flow) -> None:
    consent = flow.open_consent()
    deny = consent.button("deny")

    assert "formnovalidate" in deny.attrs, "the required code field would block Deny in the browser"
    reply = flow.submit(consent, {**consent.fields(), deny.name: deny.value})

    params = _callback_params(reply)
    assert params["error"] == ["access_denied"]
    assert "code" not in params


def test_a_form_sent_without_a_button_asks_again_and_grants_nothing(flow: _Flow) -> None:
    consent = flow.open_consent()

    reply = flow.submit(consent, {**consent.fields(), "totp_code": GOOD_CODE})

    assert reply.status_code == 200, reply.headers.get("Location")
    page = _read_form(reply.get_data(as_text=True))
    assert any(c.is_submit_button and c.value == "approve" for c in page)


def test_clicking_approve_with_the_code_still_approves(flow: _Flow) -> None:
    consent = flow.open_consent()
    approve = consent.button("approve")

    reply = flow.submit(
        consent, {**consent.fields(), "totp_code": GOOD_CODE, approve.name: approve.value}
    )

    params = _callback_params(reply)
    assert "code" in params
    assert params["state"] == [flow.state]


def test_clicking_approve_without_the_code_grants_nothing(flow: _Flow) -> None:
    consent = flow.open_consent()
    approve = consent.button("approve")

    reply = flow.submit(consent, {**consent.fields(), approve.name: approve.value})

    assert reply.status_code == 200
    assert "Invalid TOTP code" in reply.get_data(as_text=True)
