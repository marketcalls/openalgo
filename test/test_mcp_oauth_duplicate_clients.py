"""A hosted app that registers more than once leaves one client behind.

Claude registers a new OAuth client on every fresh connection (Anthropic,
"Authentication for connectors", DCR and CIMD details), and a connection can
register twice and sign in with the second registration only. These tests run
that flow against the real endpoints: register, open the consent page, approve
with the 2FA code, exchange the code at /oauth/token.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from flask import Flask
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

from database import oauth_db
from utils import oauth_keys

PUBLIC_URL = "https://openalgo.example.com"
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
CHATGPT_CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"
SCOPE = "read:market read:account write:orders"
GOOD_CODE = "424242"
CSRF_FIELD = re.compile(r'name="csrf_token" value="([^"]+)"')


@dataclass
class _Trader:
    id: int = 1
    username: str = "trader"

    def is_totp_required_for(self, purpose: str) -> bool:
        return purpose == "mcp"

    def verify_totp(self, code: str) -> bool:
        return code == GOOD_CODE


@dataclass(frozen=True)
class _Registration:
    client_id: str
    secret: str


class _App:
    def __init__(self, client: FlaskClient) -> None:
        self.client = client

    def register(self, name: str = "Claude", callback: str = CLAUDE_CALLBACK) -> _Registration:
        reply = self.client.post(
            f"{PUBLIC_URL}/oauth/register",
            json={"client_name": name, "redirect_uris": [callback], "scope": SCOPE},
        )
        assert reply.status_code == 201, reply.get_data(as_text=True)
        body = reply.get_json()
        return _Registration(body["client_id"], body["client_secret"])

    def approve(
        self, registration: _Registration, callback: str = CLAUDE_CALLBACK
    ) -> tuple[str, str]:
        """Open the consent page and click Approve with the code; returns (code, verifier)."""
        verifier = secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        params = {
            "response_type": "code",
            "client_id": registration.client_id,
            "redirect_uri": callback,
            "scope": SCOPE,
            "state": secrets.token_urlsafe(16),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        url = f"{PUBLIC_URL}/oauth/authorize?{urlencode(params)}"
        page = self.client.get(url)
        assert page.status_code == 200, page.get_data(as_text=True)
        csrf = CSRF_FIELD.search(page.get_data(as_text=True))
        assert csrf is not None
        form = {
            **params,
            "csrf_token": csrf.group(1),
            "totp_code": GOOD_CODE,
            "decision": "approve",
        }
        reply = self.client.post(
            f"{PUBLIC_URL}/oauth/authorize", data=form, headers={"Referer": url}
        )
        assert reply.status_code == 302, reply.get_data(as_text=True)
        query = parse_qs(urlparse(reply.headers["Location"]).query)
        assert "code" in query, query
        return query["code"][0], verifier

    def exchange(
        self,
        registration: _Registration,
        code: str,
        verifier: str,
        callback: str = CLAUDE_CALLBACK,
        browser: FlaskClient | None = None,
    ) -> TestResponse:
        return (browser or self.client).post(
            f"{PUBLIC_URL}/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": callback,
                "code_verifier": verifier,
            },
            auth=(registration.client_id, registration.secret),
        )

    def sign_in(
        self, registration: _Registration, callback: str = CLAUDE_CALLBACK
    ) -> dict[str, str]:
        code, verifier = self.approve(registration, callback)
        reply = self.exchange(registration, code, verifier, callback)
        assert reply.status_code == 200, reply.get_data(as_text=True)
        tokens: dict[str, str] = reply.get_json()
        return tokens


def _listed() -> list[str]:
    """The clients /admin/remote-mcp lists: every row of the table."""
    oauth_db.db_session.remove()
    return [row.client_id for row in oauth_db.OAuthClient.query.order_by(oauth_db.OAuthClient.id)]


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[_App]:
    from flask_wtf.csrf import CSRFProtect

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

    flask_app = Flask(__name__)
    flask_app.secret_key = secrets.token_hex(32)
    flask_app.config.update(TESTING=True, RATELIMIT_ENABLED=False)
    csrf = CSRFProtect(flask_app)
    limiter.init_app(flask_app)
    flask_app.register_blueprint(mcp_oauth.mcp_oauth_bp)
    flask_app.register_blueprint(mcp_oauth.mcp_wellknown_bp)
    for endpoint in ("token_endpoint", "revoke_endpoint", "register_client"):
        csrf.exempt(flask_app.view_functions[f"mcp_oauth_bp.{endpoint}"])

    client = flask_app.test_client()
    with client.session_transaction(base_url=PUBLIC_URL) as signed_in:
        signed_in["user"] = trader.username
    yield _App(client)
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=original_bind)
    engine.dispose()


def test_a_connection_that_registers_twice_leaves_one_client(app: _App) -> None:
    abandoned = app.register()
    used = app.register()

    app.sign_in(used)

    assert _listed() == [used.client_id]
    assert oauth_db.get_client(abandoned.client_id) is None


def test_the_client_that_signed_in_keeps_its_tokens(app: _App) -> None:
    app.register()
    used = app.register()
    tokens = app.sign_in(used)

    refreshed = app.client.post(
        f"{PUBLIC_URL}/oauth/token",
        data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]},
        auth=(used.client_id, used.secret),
    )

    assert refreshed.status_code == 200, refreshed.get_data(as_text=True)


def test_every_earlier_unused_twin_goes(app: _App) -> None:
    earlier = [app.register() for _ in range(3)]
    used = app.register()

    app.sign_in(used)

    assert _listed() == [used.client_id]
    assert all(oauth_db.get_client(r.client_id) is None for r in earlier)


def test_another_app_is_left_alone(app: _App) -> None:
    other_name = app.register(name="ChatGPT")
    other_callback = app.register(callback=CHATGPT_CALLBACK)
    used = app.register()

    app.sign_in(used)

    assert _listed() == [other_name.client_id, other_callback.client_id, used.client_id]


def test_a_registration_made_after_the_one_that_signs_in_is_left_alone(app: _App) -> None:
    used = app.register()
    newer = app.register()

    app.sign_in(used)

    assert _listed() == [used.client_id, newer.client_id]


def test_a_twin_holding_an_unredeemed_code_is_left_alone(app: _App) -> None:
    in_flight = app.register()
    app.approve(in_flight)
    used = app.register()

    app.sign_in(used)

    assert _listed() == [in_flight.client_id, used.client_id]


def test_a_twin_that_signed_in_before_is_left_alone(app: _App) -> None:
    yesterday = app.register()
    app.sign_in(yesterday)
    today = app.register()

    app.sign_in(today)

    assert _listed() == [yesterday.client_id, today.client_id]


def test_a_revoked_twin_is_left_alone(app: _App) -> None:
    revoked = app.register()
    oauth_db.revoke_client(revoked.client_id, "admin_revoke")
    used = app.register()

    app.sign_in(used)

    assert _listed() == [revoked.client_id, used.client_id]


def test_an_unapproved_twin_goes_too(app: _App, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_OAUTH_REQUIRE_APPROVAL", "True")
    pending = app.register()
    used = app.register()
    oauth_db.OAuthClient.query.filter_by(client_id=used.client_id).update({"approved": True})
    oauth_db.db_session.commit()

    app.sign_in(used)

    assert _listed() == [used.client_id]
    assert oauth_db.get_client(pending.client_id) is None


def test_a_failed_cleanup_still_hands_out_the_tokens(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    import blueprints.mcp_oauth as mcp_oauth

    def locked(*args: object, **kwargs: object) -> list[str]:
        raise OperationalError("DELETE FROM oauth_clients", {}, Exception("database is locked"))

    monkeypatch.setattr(mcp_oauth, "forget_unused_twins", locked)
    abandoned = app.register()
    used = app.register()

    tokens = app.sign_in(used)

    assert tokens["access_token"]
    assert _listed() == [abandoned.client_id, used.client_id]


@pytest.mark.parametrize(
    ("step", "newer_runs"),
    [
        ("consume_code", "before"),
        ("consume_code", "after"),
        ("issue_initial_refresh_token", "after"),
    ],
)
def test_a_twin_mid_exchange_keeps_its_client_and_tokens(
    app: _App, monkeypatch: pytest.MonkeyPatch, step: str, newer_runs: str
) -> None:
    """The newer twin signs in, and cleans up, at ``step`` of the older twin's exchange."""
    import blueprints.mcp_oauth as mcp_oauth

    older = app.register()
    newer = app.register()
    older_code, older_verifier = app.approve(older)
    newer_code, newer_verifier = app.approve(newer)
    newer_replies: list[TestResponse] = []
    interleaved = threading.Event()

    def newer_signs_in() -> None:
        browser = app.client.application.test_client()
        newer_replies.append(app.exchange(newer, newer_code, newer_verifier, browser=browser))

    def run_newer_to_completion() -> None:
        worker = threading.Thread(target=newer_signs_in)
        worker.start()
        worker.join(timeout=60)
        assert not worker.is_alive()

    real_step: Callable[..., object] = getattr(mcp_oauth, step)

    def step_with_newer_sign_in(*args: object, **kwargs: object) -> object:
        if interleaved.is_set():
            return real_step(*args, **kwargs)
        interleaved.set()
        if newer_runs == "before":
            run_newer_to_completion()
        result = real_step(*args, **kwargs)
        if newer_runs == "after":
            run_newer_to_completion()
        return result

    monkeypatch.setattr(mcp_oauth, step, step_with_newer_sign_in)

    older_reply = app.exchange(older, older_code, older_verifier)

    assert older_reply.status_code == 200, older_reply.get_data(as_text=True)
    assert [r.status_code for r in newer_replies] == [200]
    assert _listed() == [older.client_id, newer.client_id]
    token_owners = {row.client_id for row in oauth_db.OAuthRefreshToken.query}
    assert token_owners == {older.client_id, newer.client_id}


def test_a_twin_holding_a_refresh_token_is_left_alone(app: _App) -> None:
    from utils.oauth_tokens import issue_initial_refresh_token

    holder = app.register()
    issue_initial_refresh_token(client_id=holder.client_id, scope=SCOPE)
    used = app.register()

    app.sign_in(used)

    assert _listed() == [holder.client_id, used.client_id]
