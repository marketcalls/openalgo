"""The one Bearer check for device tokens, and the opt-in decorator.

Design: docs/prd/device-auth.md, "Token auth outside /api/v1", "The device
path" steps 1 to 5 and "Independence from the daily 03:00 logout": a request
with a Bearer header is decided by the token alone; one without goes through
check_session_validity exactly as today. The token path never reads the web
session.

``device_env``, ``trap_session`` and the token helpers here are shared with the
/api/v1 gate tests.
"""

import re
import time

import pytest
from flask import Blueprint, Flask, jsonify, session
from flask.sessions import SessionInterface, SessionMixin
from joserfc import jwt

import utils.session as session_utils
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db
from test.test_device_auth_grants import signed_in_device
from test.test_device_auth_tokens import (
    _attacker_key,
    _device_claims,
    oauth_store,  # noqa: F401
)
from utils import jsonl_audit, oauth_keys, oauth_tokens
from utils.device_auth import audit, client_ip, guard, tokens

LAN_DEVICE = "192.168.1.23"
TURNED_OFF = "Device sign-in is turned off on this server."


@pytest.fixture
def device_env(monkeypatch, tmp_path, oauth_store):  # noqa: F811
    """Device sign-in on, its tables and keys in scratch places, the bus stubbed."""
    for key in (
        "DEVICE_AUTH_ENABLED",
        "DEVICE_AUTH_WRITE_ENABLED",
        "DEVICE_AUTH_TRUSTED_PROXIES",
        "DEVICE_AUTH_CLIENT_IP_HEADER",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    monkeypatch.setattr(svc, "publish_device_revoked", lambda gid, user: True)
    path = tmp_path / "device_auth.jsonl"
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(path))
    svc._reset_caches_for_tests()
    engine, db_session = bind_device_db(monkeypatch, tmp_path)
    oauth_keys.ensure_signing_key()
    yield path
    svc._reset_caches_for_tests()
    db_session.remove()
    engine.dispose()


@pytest.fixture(autouse=True)
def _env(device_env):
    return device_env


class TrapSession(dict, SessionMixin):
    """A session that records every read and write of it."""

    touched: list = []

    def _seen(self, what):
        type(self).touched.append(what)

    def __getitem__(self, key):
        self._seen(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        self._seen(key)
        return super().get(key, default)

    def __contains__(self, key):
        self._seen(key)
        return super().__contains__(key)

    def __setitem__(self, key, value):
        self._seen(key)
        super().__setitem__(key, value)

    def keys(self):
        self._seen("keys")
        return super().keys()

    def clear(self):
        self._seen("clear")
        super().clear()


class TrapSessionInterface(SessionInterface):
    def open_session(self, app, request):
        return TrapSession({"logged_in": True, "user": "browser-user"})

    def save_session(self, app, session_obj, response):
        return None


def forbid_web_session(monkeypatch, app):
    """Make check_session_validity and is_session_valid fail the test, and record session use."""

    def refuse(*_a, **_k):
        raise AssertionError("the token path called the web session check")

    monkeypatch.setattr(session_utils, "check_session_validity", refuse)
    monkeypatch.setattr(session_utils, "is_session_valid", refuse)
    TrapSession.touched = []
    app.session_interface = TrapSessionInterface()
    return TrapSession.touched


def device_token(scopes=("read:market", "read:account")):
    """A signed-in device's access token and device id."""
    body = signed_in_device(scopes)
    return body["access_token"], body["device_id"]


def forged_token():
    """Claims signed by a key that is not trusted, under the real key's kid."""
    real = oauth_keys.ensure_signing_key()
    _pem, key, _public = _attacker_key(real.kid)
    return jwt.encode({"alg": "RS256", "kid": real.kid, "typ": "at+jwt"}, _device_claims(), key)


def expired_token(monkeypatch, device_id, scope="read:market"):
    """A genuine token that expired an hour ago."""
    past = time.time() - 3600
    monkeypatch.setattr(tokens, "_now", lambda: past)
    token, _, _ = tokens.issue_device_access_token(
        username="trader", client_id="openalgo-mobile", grant_public_id=device_id, scope=scope
    )
    monkeypatch.setattr(tokens, "_now", time.time)
    return token


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


# --- a throwaway blueprint that opts in -----------------------------------------------

seen_session_check = []


def _fake_check_session_validity(f):
    def run(*a, **k):
        seen_session_check.append(True)
        return f(*a, **k)

    return run


def _app():
    bp = Blueprint("throwaway", __name__)

    @bp.route("/charts/market", methods=["GET", "POST"])
    @guard.session_or_device("read:market")
    def market_view():
        return jsonify({"user": guard.current_username()})

    @bp.route("/charts/trade", methods=["POST"])
    @guard.session_or_device("write:orders")
    def trade_view():
        return jsonify({"user": guard.current_username()})

    @bp.route("/charts/any", methods=["GET"])
    @guard.session_or_device(guard.ANY_SCOPE)
    def any_view():
        return jsonify({"user": guard.current_username()})

    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["SECRET_KEY"] = "test"
    app.register_blueprint(bp)
    return app


@pytest.fixture
def app():
    return _app()


def _get(client, path="/charts/market", **kw):
    kw.setdefault("environ_base", {"REMOTE_ADDR": LAN_DEVICE})
    return client.get(path, **kw)


# --- the browser path ------------------------------------------------------------------


def test_a_browser_without_a_bearer_header_goes_through_check_session_validity(app, monkeypatch):
    seen_session_check.clear()
    monkeypatch.setattr(session_utils, "check_session_validity", _fake_check_session_validity)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "browser-user"
        sess["logged_in"] = True
    resp = _get(client)
    assert resp.status_code == 200
    assert resp.get_json() == {"user": "browser-user"}
    assert seen_session_check == [True]


def test_a_basic_authorization_header_is_not_a_device_request(app, monkeypatch):
    seen_session_check.clear()
    monkeypatch.setattr(session_utils, "check_session_validity", _fake_check_session_validity)
    resp = _get(app.test_client(), headers={"Authorization": "Basic dXNlcjpwYXNz"})
    assert resp.status_code == 200
    assert seen_session_check == [True]


# --- the token path --------------------------------------------------------------------


def test_a_valid_token_passes_and_never_touches_the_web_session(app, monkeypatch):
    token, _device_id = device_token()
    touched = forbid_web_session(monkeypatch, app)
    resp = _get(app.test_client(), headers=bearer(token))
    assert resp.status_code == 200
    assert resp.get_json() == {"user": "trader"}
    assert touched == []


def test_the_token_path_sets_the_identity(app):
    token, device_id = device_token()
    with app.test_request_context(
        "/charts/market", headers=bearer(token), environ_base={"REMOTE_ADDR": LAN_DEVICE}
    ):
        identity = guard.authenticate_device_request("read:market")
    assert identity.username == "trader"
    assert identity.client_id == "openalgo-mobile"
    assert identity.grant_id == device_id
    assert identity.scopes == frozenset({"read:market", "read:account"})
    assert identity.jti and identity.exp > time.time()


def test_a_session_cookie_next_to_a_bad_token_is_401(app, monkeypatch):
    seen_session_check.clear()
    monkeypatch.setattr(session_utils, "check_session_validity", _fake_check_session_validity)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "browser-user"
        sess["logged_in"] = True
    resp = _get(client, headers=bearer("not-a-token"))
    assert resp.status_code == 401
    assert resp.get_json()["error"] == "invalid_token"
    assert seen_session_check == []
    assert resp.headers["WWW-Authenticate"] == 'Bearer realm="openalgo", error="invalid_token"'


def test_an_empty_bearer_is_invalid_request(app):
    resp = _get(app.test_client(), headers={"Authorization": "Bearer "})
    assert resp.status_code == 401
    assert resp.get_json()["error"] == "invalid_request"


def test_a_missing_scope_is_403_with_the_scope_named(app):
    token, _ = device_token(("read:account",))
    resp = _get(app.test_client(), headers=bearer(token))
    assert resp.status_code == 403
    body = resp.get_json()
    assert body["status"] == "error"
    assert body["error"] == "insufficient_scope"
    assert "Market data" in body["message"]
    assert resp.headers["WWW-Authenticate"] == (
        'Bearer realm="openalgo", error="insufficient_scope", scope="read:market"'
    )


def test_trading_with_writes_off_is_403(app, monkeypatch):
    token, _ = device_token(("read:market", "write:orders"))
    monkeypatch.setenv("DEVICE_AUTH_WRITE_ENABLED", "False")
    resp = app.test_client().post(
        "/charts/trade", headers=bearer(token), environ_base={"REMOTE_ADDR": LAN_DEVICE}
    )
    assert resp.status_code == 403
    assert resp.get_json()["error"] == "insufficient_scope"
    assert 'scope="write:orders"' in resp.headers["WWW-Authenticate"]


def test_trading_with_writes_on_and_the_scope_passes(app):
    token, _ = device_token(("read:market", "write:orders"))
    resp = app.test_client().post(
        "/charts/trade", headers=bearer(token), environ_base={"REMOTE_ADDR": LAN_DEVICE}
    )
    assert resp.status_code == 200


def test_a_signed_out_device_is_401(app):
    token, device_id = device_token()
    assert svc.sign_out(device_id, reason="signed_out")
    resp = _get(app.test_client(), headers=bearer(token))
    assert resp.status_code == 401
    assert resp.get_json()["error"] == "invalid_token"
    assert resp.get_json()["message"] == "This device was signed out. Sign in again from the app."


def test_a_grant_narrowed_by_a_refresh_refuses_the_old_token_scope(app):
    body = signed_in_device(("read:market", "read:account"))
    svc.refresh(
        refresh_token=body["refresh_token"],
        client_id="openalgo-mobile",
        scope="read:account",
        ip=LAN_DEVICE,
    )
    resp = _get(app.test_client(), headers=bearer(body["access_token"]))
    assert resp.status_code == 403
    assert 'scope="read:market"' in resp.headers["WWW-Authenticate"]


def test_the_switch_off_is_401_with_the_sentence(app, monkeypatch):
    token, _ = device_token()
    monkeypatch.setenv("DEVICE_AUTH_ENABLED", "False")
    resp = _get(app.test_client(), headers=bearer(token))
    assert resp.status_code == 401
    assert resp.get_json() == {"status": "error", "message": TURNED_OFF, "error": "invalid_token"}


def test_any_scope_needs_one_granted_scope(app, monkeypatch):
    token, _ = device_token(("write:orders",))
    assert _get(app.test_client(), "/charts/any", headers=bearer(token)).status_code == 200
    monkeypatch.setenv("DEVICE_AUTH_WRITE_ENABLED", "False")
    assert _get(app.test_client(), "/charts/any", headers=bearer(token)).status_code == 403


def test_a_view_not_for_devices_is_403(app):
    token, _ = device_token()
    with app.test_request_context("/", headers=bearer(token)):
        with pytest.raises(guard.DeviceAuthError) as caught:
            guard.authenticate_device_request(None)
    assert caught.value.status == 403
    assert caught.value.error == "insufficient_scope"
    assert caught.value.scope is None
    assert caught.value.message == (
        "Signed-in devices cannot use this part of the API. Use your API key for it."
    )


# --- what counts toward the IP ban -----------------------------------------------------


def _refusal(app, token):
    with app.test_request_context("/charts/market", headers=bearer(token)):
        with pytest.raises(guard.DeviceAuthError) as caught:
            guard.authenticate_device_request("read:market")
    return caught.value


def test_a_bad_signature_counts_toward_the_ban(app):
    err = _refusal(app, forged_token())
    assert err.status == 401 and err.error == "invalid_token"
    assert err.count_toward_ban is True


def test_junk_counts_toward_the_ban(app):
    assert _refusal(app, "a.b.c").count_toward_ban is True


def test_an_expired_genuine_token_does_not_count(app, monkeypatch):
    _token, device_id = device_token()
    err = _refusal(app, expired_token(monkeypatch, device_id))
    assert err.status == 401 and err.error == "invalid_token"
    assert err.count_toward_ban is False


def test_an_mcp_token_is_refused_and_not_counted(app):
    mcp_token, _, _ = oauth_tokens.issue_access_token(
        client_id="claude", user_id=1, scope="read:market"
    )
    err = _refusal(app, mcp_token)
    assert err.status == 401
    assert err.count_toward_ban is False


# --- tokens only in the header ---------------------------------------------------------


def test_a_token_in_the_query_or_a_json_field_is_not_read(app, monkeypatch):
    token, _ = device_token()
    seen_session_check.clear()
    monkeypatch.setattr(session_utils, "check_session_validity", _fake_check_session_validity)
    client = app.test_client()
    resp = _get(client, query_string={"access_token": token})
    assert resp.get_json() == {"user": None}
    resp = client.post(
        "/charts/market", json={"access_token": token}, environ_base={"REMOTE_ADDR": LAN_DEVICE}
    )
    assert resp.get_json() == {"user": None}
    assert seen_session_check == [True, True]
    with app.test_request_context("/", query_string={"access_token": token}):
        assert guard.bearer_token() is None


# --- the words a trader reads ----------------------------------------------------------


def test_no_message_names_a_status_code_an_exception_or_jwt(app, monkeypatch):
    messages = []
    token, device_id = device_token(("read:account",))
    for candidate in ("", "junk", forged_token(), expired_token(monkeypatch, device_id), token):
        headers = {"Authorization": f"Bearer {candidate}"}
        with app.test_request_context("/", headers=headers):
            for scope in ("read:market", "write:orders", None, guard.ANY_SCOPE):
                try:
                    guard.authenticate_device_request(scope)
                except guard.DeviceAuthError as err:
                    messages.append(err.message)
    monkeypatch.setenv("DEVICE_AUTH_WRITE_ENABLED", "False")
    with app.test_request_context("/", headers=bearer(token)):
        with pytest.raises(guard.DeviceAuthError) as caught:
            guard.authenticate_device_request("write:orders")
        messages.append(caught.value.message)
    svc.sign_out(device_id, reason="signed_out")
    with app.test_request_context("/", headers=bearer(token)):
        with pytest.raises(guard.DeviceAuthError) as caught:
            guard.authenticate_device_request("read:account")
        messages.append(caught.value.message)
    monkeypatch.setenv("DEVICE_AUTH_ENABLED", "False")
    with app.test_request_context("/", headers=bearer(token)):
        with pytest.raises(guard.DeviceAuthError) as caught:
            guard.authenticate_device_request("read:account")
        messages.append(caught.value.message)
    assert len(set(messages)) >= 7
    for message in messages:
        assert message.endswith(".")
        assert not re.search(r"\b[1-5]\d\d\b", message), message
        assert "JWT" not in message and "jwt" not in message, message
        assert not re.search(r"[A-Z][a-z]+(Error|Exception)\b", message), message
        assert "Bearer" not in message and "token" not in message.lower(), message


def test_the_error_response_keeps_the_api_shape(app):
    err = guard.DeviceAuthError(403, "insufficient_scope", "Not for you.", scope="read:market")
    with app.test_request_context("/"):
        resp = guard.device_auth_error_response(err)
    assert resp.status_code == 403
    assert resp.get_json() == {
        "status": "error",
        "message": "Not for you.",
        "error": "insufficient_scope",
    }
    assert resp.headers["WWW-Authenticate"] == (
        'Bearer realm="openalgo", error="insufficient_scope", scope="read:market"'
    )
    assert resp.headers["Cache-Control"] == "no-store"


def test_current_username_is_the_session_user_for_a_browser(app):
    with app.test_request_context("/"):
        session["user"] = "browser-user"
        assert guard.current_username() == "browser-user"
