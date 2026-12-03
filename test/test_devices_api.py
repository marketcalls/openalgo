"""Device sign-in: the session API behind the approval and Connected devices pages.

Every route needs an OpenAlgo sign-in (``check_signed_in``), not a broker
login; every POST is CSRF-checked by the app; the limits are keyed on the
session's user. Design: docs/prd/device-auth.md, "Session JSON API", "Rate
limits" and "Connected devices page".
"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytz
from flask import Flask

import database.auth_db as auth_db
import utils.session as session_utils
from database import device_auth_db as db
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db, store_device_settings
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import jsonl_audit, oauth_keys
from utils.device_auth import audit, client_ip, freshness, tokens

LAN_DEVICE = "192.168.1.23"
INTERNET_DEVICE = "49.36.12.7"
# The test client's peer is 127.0.0.1: a "local network" browser.

ROUTES = [
    ("GET", "/devices/api/catalogue"),
    ("POST", "/devices/api/request/lookup"),
    ("POST", "/devices/api/confirm-password"),
    ("POST", "/devices/api/request/approve"),
    ("POST", "/devices/api/request/deny"),
    ("GET", "/devices/api/list"),
    ("POST", "/devices/api/some-device/sign-out"),
    ("POST", "/devices/api/sign-out-all"),
]


@pytest.fixture(autouse=True)
def _limiter_left_as_found():
    from limiter import limiter

    enabled = limiter.enabled
    yield
    limiter.enabled = enabled


@pytest.fixture
def published(monkeypatch):
    sent = []
    monkeypatch.setattr(
        svc, "publish_device_revoked", lambda gid, user: sent.append((gid, user)) or True
    )
    return sent


@pytest.fixture
def audit_path(monkeypatch, tmp_path):
    path = tmp_path / "device_auth.jsonl"
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(path))
    return path


class Keys:
    """Which accounts have an API key."""

    def __init__(self):
        self.users = {"trader", "other"}


@pytest.fixture
def api_keys(monkeypatch):
    keys = Keys()
    monkeypatch.setattr(svc, "_has_api_key", lambda username: username in keys.users)
    return keys


class Users:
    """The accounts, with the password each one confirms with."""

    def __init__(self):
        self.totp_for_login = False

    def find(self, username):
        if username not in ("trader", "other"):
            return None
        return SimpleNamespace(
            username=username,
            is_totp_required_for=lambda purpose: self.totp_for_login and purpose == "login",
            verify_totp=lambda token: token == "123456",
        )


@pytest.fixture
def users(monkeypatch):
    u = Users()
    import blueprints.devices as devices_module

    monkeypatch.setattr(devices_module, "_find_user", u.find)
    monkeypatch.setattr(
        freshness, "_authenticate", lambda username, password: password == "correct-horse"
    )
    return u


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, audit_path, published, api_keys, users, oauth_store):  # noqa: F811
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: True)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    svc._reset_caches_for_tests()
    freshness._reset_for_tests()
    engine, session = bind_device_db(monkeypatch, tmp_path)
    store_device_settings(enabled=True)
    oauth_keys.ensure_signing_key()
    yield
    svc._reset_caches_for_tests()
    freshness._reset_for_tests()
    session.remove()
    engine.dispose()


def _app(*, csrf=False, limits=False):
    from blueprints.devices import devices_bp
    from limiter import limiter

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.config["WTF_CSRF_ENABLED"] = csrf
    app.config["RATELIMIT_ENABLED"] = limits
    limiter.init_app(app)
    if limits:
        limiter.reset()
    if csrf:
        from flask_wtf.csrf import CSRFProtect

        CSRFProtect(app)
    app.register_blueprint(devices_bp)
    return app


def _now_iso():
    return datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()


def _sign_in(client, user="trader", *, broker=False, fresh=True):
    with client.session_transaction() as cookie:
        cookie.clear()
        cookie.update({"user": user, "auth_at": _now_iso()})
        if broker:
            cookie.update({"logged_in": True, "login_time": _now_iso(), "broker": "zerodha"})
        if fresh:
            cookie["password_verified_at"] = datetime.now(UTC).isoformat()


@pytest.fixture
def app():
    return _app()


@pytest.fixture
def client(app):
    c = app.test_client()
    _sign_in(c)
    return c


def _start(ip=LAN_DEVICE, scope=None, name="Pixel 8"):
    return svc.start_authorization(
        client_id="openalgo-mobile",
        scope=scope,
        device_name=name,
        ip=ip,
        host="192.168.1.20:5000",
        user_agent="OpenAlgoMobile/0.3.0",
    )


def _status(start):
    db.db_session.expire_all()
    from utils.device_auth import codes

    row = (
        db.db_session.query(db.DeviceAuthorization)
        .filter_by(device_code_digest=codes.digest(start.device_code))
        .one()
    )
    status = row.status
    db.db_session.rollback()
    return status


def _signed_in_device(user="trader", scopes=("read:market", "read:account")):
    start = _start()
    assert svc.approve_request(
        user_code=start.user_code,
        scopes=list(scopes),
        typed_code=None,
        user=user,
        ip="192.168.1.40",
        password_fresh=True,
    ) == {"ok": True}
    body = svc.poll(device_code=start.device_code, client_id="openalgo-mobile", ip=LAN_DEVICE)
    return tokens.verify_device_access_token(body["access_token"])["did"], body


def _grant(public_id):
    db.db_session.expire_all()
    row = db.db_session.query(db.DeviceGrant).filter_by(public_id=public_id).one()
    db.db_session.rollback()
    return row


def _events(path, name=None):
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if name is None or r["event"] == name]


def _send(client, method, path, body=None):
    if method == "GET":
        return client.get(path, headers={"Accept": "application/json"})
    return client.post(path, json=body or {}, headers={"Accept": "application/json"})


# --- sign-in -----------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_route_needs_a_sign_in(app, method, path):
    response = _send(app.test_client(), method, path)
    assert response.status_code == 401
    assert response.get_json()["error"] == "session_expired"


def test_the_blueprint_has_exactly_the_eight_routes():
    app = _app()
    rules = {
        (method, rule.rule)
        for rule in app.url_map.iter_rules()
        if rule.endpoint.startswith("devices.")
        for method in rule.methods - {"HEAD", "OPTIONS"}
    }
    assert rules == {
        ("GET", "/devices/api/catalogue"),
        ("POST", "/devices/api/request/lookup"),
        ("POST", "/devices/api/confirm-password"),
        ("POST", "/devices/api/request/approve"),
        ("POST", "/devices/api/request/deny"),
        ("GET", "/devices/api/list"),
        ("POST", "/devices/api/<device_id>/sign-out"),
        ("POST", "/devices/api/sign-out-all"),
    }


def test_a_sign_in_without_a_broker_login_can_look_up_confirm_and_approve(app):
    client = app.test_client()
    _sign_in(client, fresh=False)
    start = _start()

    looked = _send(client, "POST", "/devices/api/request/lookup", {"user_code": start.user_code})
    assert looked.status_code == 200
    assert looked.get_json()["request"]["device_name"] == "Pixel 8"

    confirmed = _send(
        client, "POST", "/devices/api/confirm-password", {"password": "correct-horse"}
    )
    assert confirmed.status_code == 200
    assert confirmed.get_json() == {"status": "success", "password_fresh": True}

    approved = _send(
        client,
        "POST",
        "/devices/api/request/approve",
        {"user_code": start.user_code, "scopes": ["read:market"]},
    )
    assert approved.status_code == 200, approved.get_json()
    assert approved.get_json()["status"] == "success"
    assert _status(start) == "approved"


def test_a_broker_session_works_too(app):
    client = app.test_client()
    _sign_in(client, broker=True)
    assert _send(client, "GET", "/devices/api/list").status_code == 200


def test_every_answer_is_not_stored(client):
    response = _send(client, "GET", "/devices/api/catalogue")
    assert response.headers["Cache-Control"] == "no-store"
    response = _send(client, "POST", "/devices/api/request/lookup", {"user_code": "nothing"})
    assert response.headers["Cache-Control"] == "no-store"


# --- CSRF (I-9) -----------------------------------------------------------------------


def test_writes_without_a_csrf_token_are_refused_and_change_nothing(published):
    app = _app(csrf=True)
    client = app.test_client()
    _sign_in(client, fresh=False)
    start = _start()
    other = _start(name="Pixel 9")
    device_id, _ = _signed_in_device()

    for path, body in (
        ("/devices/api/request/approve", {"user_code": start.user_code, "scopes": ["read:market"]}),
        ("/devices/api/request/deny", {"user_code": other.user_code}),
        ("/devices/api/confirm-password", {"password": "correct-horse"}),
        (f"/devices/api/{device_id}/sign-out", {}),
        ("/devices/api/sign-out-all", {"replace_signing_key": True}),
    ):
        response = client.post(path, json=body)
        assert response.status_code == 400, path

    assert _status(start) == "pending"
    assert _status(other) == "pending"
    assert _grant(device_id).revoked_at is None
    assert published == []
    with client.session_transaction() as cookie:
        assert "password_verified_at" not in cookie


def test_lookup_is_a_post_and_a_get_with_the_code_is_refused(client):
    start = _start()
    response = client.get(
        f"/devices/api/request/lookup?user_code={start.user_code}",
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 405


# --- catalogue -----------------------------------------------------------------------


def test_the_catalogue_lists_the_scopes_with_labels_and_default_ticks(client):
    body = _send(client, "GET", "/devices/api/catalogue").get_json()
    assert body["status"] == "success"
    by_name = {s["name"]: s for s in body["scopes"]}
    assert by_name["read:market"]["label"] == "Market data"
    assert by_name["read:market"]["default_ticked"] is True
    assert by_name["read:market"]["grantable"] is True
    assert by_name["write:orders"]["label"] == "Trading"
    assert by_name["write:orders"]["default_ticked"] is False
    assert by_name["write:orders"]["grantable"] is True
    assert by_name["read:charts"]["label"] == "Charts"
    assert by_name["read:charts"]["grantable"] is True
    assert by_name["read:charts"]["default_ticked"] is True
    assert by_name["write:charts"]["grantable"] is False
    assert all(s["description"] for s in body["scopes"])
    assert body["device_auth_enabled"] is True
    assert body["write_enabled"] is True
    assert body["has_api_key"] is True
    assert body["password_fresh"] is True
    assert body["password_needs_totp"] is False
    assert body["approvals_locked"] is False


def test_the_catalogue_reports_both_switches_off(client, monkeypatch):
    store_device_settings(enabled=False)
    store_device_settings(write_enabled=False)
    body = _send(client, "GET", "/devices/api/catalogue").get_json()
    assert body["device_auth_enabled"] is False
    assert body["write_enabled"] is False
    trading = next(s for s in body["scopes"] if s["name"] == "write:orders")
    assert trading["grantable"] is False


def test_the_catalogue_says_when_there_is_no_api_key_or_the_check_is_stale(app, api_keys, users):
    client = app.test_client()
    _sign_in(client, fresh=False)
    api_keys.users = set()
    users.totp_for_login = True
    body = _send(client, "GET", "/devices/api/catalogue").get_json()
    assert body["has_api_key"] is False
    assert body["password_fresh"] is False
    assert body["password_needs_totp"] is True


# --- lookup -------------------------------------------------------------------------------


def test_lookup_on_the_same_network_shows_the_code(client, audit_path):
    start = _start()
    body = _send(
        client, "POST", "/devices/api/request/lookup", {"user_code": start.user_code}
    ).get_json()
    request = body["request"]
    assert request["same_network"] is True
    assert request["user_code"] == start.user_code
    assert request["client_name"] == "OpenAlgo Mobile"
    assert [s["name"] for s in request["scopes"]] == [
        "read:market",
        "read:account",
        "write:orders",
        "read:charts",
    ]
    viewed = _events(audit_path, "request.viewed")
    assert viewed[0]["viewer"] == "trader"


def test_lookup_on_a_different_network_leaves_the_code_out(client):
    start = _start(ip=INTERNET_DEVICE)
    response = _send(client, "POST", "/devices/api/request/lookup", {"user_code": start.user_code})
    body = response.get_json()
    assert body["request"]["same_network"] is False
    assert "user_code" not in body["request"]
    assert start.user_code not in response.get_data(as_text=True)
    assert start.user_code.replace("-", "") not in response.get_data(as_text=True)


@pytest.mark.parametrize("code", ["", "nothing", "BCDF-GHJK", None, 12])
def test_lookup_of_an_unknown_code_says_it_has_expired(client, code):
    response = _send(client, "POST", "/devices/api/request/lookup", {"user_code": code})
    assert response.status_code == 404
    assert response.get_json() == {
        "status": "error",
        "reason": "gone",
        "message": "This code has expired or was already used. "
        "Start the sign-in again on your device.",
    }


def test_lookup_with_a_list_body_is_refused(client):
    response = client.post(
        "/devices/api/request/lookup", json=["x"], headers={"Accept": "application/json"}
    )
    assert response.status_code == 404


# --- confirm-password ---------------------------------------------------------------------


def test_a_wrong_password_is_refused_with_a_sentence(app):
    client = app.test_client()
    _sign_in(client, fresh=False)
    response = _send(client, "POST", "/devices/api/confirm-password", {"password": "nope"})
    assert response.status_code == 400
    assert response.get_json()["reason"] == "wrong"
    assert response.get_json()["message"] == "That password is not right. Try again."


def test_the_authenticator_code_is_asked_when_two_factor_is_on(app, users):
    users.totp_for_login = True
    client = app.test_client()
    _sign_in(client, fresh=False)
    response = _send(client, "POST", "/devices/api/confirm-password", {"password": "correct-horse"})
    assert response.status_code == 400
    assert response.get_json()["reason"] == "totp_required"
    response = _send(
        client,
        "POST",
        "/devices/api/confirm-password",
        {"password": "correct-horse", "totp_code": "000000"},
    )
    assert response.get_json()["message"] == (
        "That password or authenticator code is not right. Try again."
    )
    response = _send(
        client,
        "POST",
        "/devices/api/confirm-password",
        {"password": "correct-horse", "totp_code": "123456"},
    )
    assert response.status_code == 200


def test_five_wrong_passwords_lock_approvals(app):
    client = app.test_client()
    _sign_in(client, fresh=False)
    for _ in range(4):
        _send(client, "POST", "/devices/api/confirm-password", {"password": "nope"})
    response = _send(client, "POST", "/devices/api/confirm-password", {"password": "nope"})
    assert response.status_code == 403
    assert response.get_json()["reason"] == "locked"
    assert response.get_json()["message"] == freshness_sentence("locked")
    response = _send(client, "POST", "/devices/api/confirm-password", {"password": "correct-horse"})
    assert response.get_json()["reason"] == "locked"


def freshness_sentence(reason):
    from blueprints.devices import SENTENCES

    return SENTENCES[reason]


# --- approve ---------------------------------------------------------------------------------


def _approve(client, start, scopes=("read:market",), typed=None):
    body = {"user_code": start.user_code, "scopes": list(scopes)}
    if typed is not None:
        body["typed_code"] = typed
    return _send(client, "POST", "/devices/api/request/approve", body)


def test_approve(client, audit_path):
    start = _start()
    response = _approve(client, start, scopes=("read:market", "write:orders"))
    assert response.status_code == 200
    assert response.get_json() == {
        "status": "success",
        "message": "Done. Go back to your device; it signs in within a few seconds.",
    }
    approved = _events(audit_path, "request.approved")
    assert approved[0]["approved_by"] == "trader"
    assert approved[0]["scopes"] == ["read:market", "write:orders"]


def _expect(response, status, reason):
    body = response.get_json()
    assert response.status_code == status, body
    assert body["status"] == "error"
    assert body["reason"] == reason
    assert body["message"] == freshness_sentence(reason)
    for word in ("JWT", "40", "50", "Error", "invalid_"):
        assert word not in body["message"]


def test_while_off_no_request_is_looked_up_or_approved(client):
    start = _start()
    store_device_settings(enabled=False)

    _expect(
        _send(client, "POST", "/devices/api/request/lookup", {"user_code": start.user_code}),
        403,
        "turned_off",
    )
    _expect(_approve(client, start), 403, "turned_off")
    assert _status(start) == "pending"
    assert "Admin, Device sign-in" in freshness_sentence("turned_off")
    assert ".env" not in freshness_sentence("turned_off")

    # Turned back on, without a restart.
    store_device_settings(enabled=True)
    assert _approve(client, start).status_code == 200


def test_not_ready_refuses_an_approval_too(client, monkeypatch):
    start = _start()
    monkeypatch.setenv("API_KEY_PEPPER", "short")
    _expect(_approve(client, start), 503, "server_not_ready")


def test_while_off_the_devices_are_listed_and_signed_out(client):
    device_id, _ = _signed_in_device()
    other, _ = _signed_in_device()
    store_device_settings(enabled=False)

    listed = _send(client, "GET", "/devices/api/list").get_json()
    assert {d["device_id"] for d in listed["active"]} == {device_id, other}
    assert _send(client, "POST", f"/devices/api/{device_id}/sign-out").status_code == 200
    assert svc.live_grant(device_id) is None
    everyone = _send(client, "POST", "/devices/api/sign-out-all")
    assert everyone.get_json()["signed_out"] == 1
    assert svc.live_grant(other) is None


def test_approve_refusals_each_have_their_sentence(app, api_keys):
    client = app.test_client()
    _sign_in(client)

    _expect(_approve(client, SimpleNamespace(user_code="BCDF-GHJK")), 404, "gone")

    start = _start()
    _expect(_approve(client, start, scopes=()), 400, "invalid_scope")
    _expect(_approve(client, start, scopes=("write:charts",)), 400, "invalid_scope")

    api_keys.users = set()
    _expect(_approve(client, start), 409, "no_api_key")
    api_keys.users = {"trader"}

    stale = app.test_client()
    _sign_in(stale, fresh=False)
    _expect(_approve(stale, start), 403, "not_fresh")

    far = _start(ip=INTERNET_DEVICE)
    _expect(_approve(client, far), 400, "code_required")
    _expect(_approve(client, far, typed="BCDF-GHJK"), 400, "code_mismatch")
    _expect(_approve(client, far, typed="BCDF-GHJL"), 400, "code_mismatch")
    _expect(_approve(client, far, typed="BCDF-GHJM"), 410, "denied")
    assert _status(far) == "denied"

    assert _status(start) == "pending"


def test_a_typed_code_from_another_network_approves(client):
    far = _start(ip=INTERNET_DEVICE)
    response = _approve(client, far, typed=far.user_code.lower().replace("-", " "))
    assert response.status_code == 200
    assert _status(far) == "approved"


def test_a_locked_account_cannot_approve_even_with_a_fresh_check(app):
    client = app.test_client()
    _sign_in(client)
    start = _start()
    for _ in range(5):
        _send(client, "POST", "/devices/api/confirm-password", {"password": "nope"})
    _sign_in(client)
    _expect(_approve(client, start), 403, "locked")
    assert _status(start) == "pending"


@pytest.mark.parametrize("body", [["x"], {"user_code": 1, "scopes": "read:market"}, {}])
def test_approve_with_a_malformed_body_changes_nothing(client, body):
    start = _start()
    response = client.post(
        "/devices/api/request/approve", json=body, headers={"Accept": "application/json"}
    )
    assert response.status_code in (400, 404)
    assert response.get_json()["status"] == "error"
    assert _status(start) == "pending"


# --- deny --------------------------------------------------------------------------------------


def test_deny(client, audit_path):
    start = _start()
    response = _send(client, "POST", "/devices/api/request/deny", {"user_code": start.user_code})
    assert response.status_code == 200
    assert response.get_json()["status"] == "success"
    assert _status(start) == "denied"
    assert _events(audit_path, "request.denied")[0]["reason"] == "trader"


def test_deny_of_an_unknown_code_says_it_has_expired(client):
    response = _send(client, "POST", "/devices/api/request/deny", {"user_code": "BCDF-GHJK"})
    assert response.status_code == 404
    assert response.get_json()["reason"] == "gone"


# --- list and sign-out ---------------------------------------------------------------------------


def test_the_list_shows_only_this_users_devices(client):
    mine, _ = _signed_in_device("trader")
    theirs, _ = _signed_in_device("other")
    body = _send(client, "GET", "/devices/api/list").get_json()
    assert body["status"] == "success"
    assert [d["device_id"] for d in body["active"]] == [mine]
    assert theirs not in json.dumps(body)
    assert body["recent"] == []
    row = body["active"][0]
    assert row["device_name"] == "Pixel 8"
    assert row["client_name"] == "OpenAlgo Mobile"
    assert row["scope_labels"] == ["Market data", "Account"]
    assert row["new"] is True


def test_signing_out_an_unknown_device_is_404(client, published):
    response = _send(client, "POST", "/devices/api/no-such-device/sign-out")
    assert response.status_code == 404
    assert response.get_json()["status"] == "error"
    assert response.get_json()["message"] == "This device is not signed in any more."
    assert published == []


def test_signing_out_another_users_device_is_404(client, published):
    theirs, _ = _signed_in_device("other")
    response = _send(client, "POST", f"/devices/api/{theirs}/sign-out")
    assert response.status_code == 404
    assert _grant(theirs).revoked_at is None
    assert published == []


def test_signing_out_a_device_revokes_it_and_tells_the_feed(client, published):
    device_id, body = _signed_in_device()
    response = _send(client, "POST", f"/devices/api/{device_id}/sign-out")
    assert response.status_code == 200
    assert response.get_json()["status"] == "success"
    grant = _grant(device_id)
    assert grant.revoked_at is not None
    assert grant.revoke_reason == "signed_out"
    assert published == [(device_id, "trader")]
    assert svc.live_grant(device_id) is None
    listed = _send(client, "GET", "/devices/api/list").get_json()
    assert listed["active"] == []
    assert [(d["device_id"], d["reason"]) for d in listed["recent"]] == [(device_id, "signed_out")]


def test_sign_out_all(client, published):
    first, _ = _signed_in_device()
    second, _ = _signed_in_device()
    theirs, _ = _signed_in_device("other")
    kid = oauth_keys.ensure_signing_key().kid
    response = _send(client, "POST", "/devices/api/sign-out-all", {})
    assert response.get_json() == {
        "status": "success",
        "signed_out": 2,
        "signing_key_replaced": False,
    }
    assert {gid for gid, _ in published} == {first, second}
    assert _grant(theirs).revoked_at is None
    assert oauth_keys.ensure_signing_key().kid == kid


def test_sign_out_all_can_replace_the_signing_key(client, published, audit_path):
    _, body = _signed_in_device()
    kid = oauth_keys.ensure_signing_key().kid
    response = _send(client, "POST", "/devices/api/sign-out-all", {"replace_signing_key": True})
    assert response.get_json()["signing_key_replaced"] is True
    assert oauth_keys.ensure_signing_key().kid != kid
    with pytest.raises(tokens.DeviceTokenError):
        tokens.verify_device_access_token(body["access_token"])
    assert _events(audit_path, "signing_key.replaced")[0]["by"] == "trader"


@pytest.mark.parametrize("flag", ["true", 1, "yes", None])
def test_only_a_true_flag_replaces_the_signing_key(client, flag):
    kid = oauth_keys.ensure_signing_key().kid
    response = _send(client, "POST", "/devices/api/sign-out-all", {"replace_signing_key": flag})
    assert response.get_json()["signing_key_replaced"] is False
    assert oauth_keys.ensure_signing_key().kid == kid


# --- limits keyed on the user ----------------------------------------------------------------------


def test_two_sessions_of_one_user_share_the_lookup_limit():
    app = _app(limits=True)
    first, second, stranger = app.test_client(), app.test_client(), app.test_client()
    _sign_in(first)
    _sign_in(second)
    _sign_in(stranger, "other")
    for _ in range(10):
        assert (
            _send(first, "POST", "/devices/api/request/lookup", {"user_code": "x"}).status_code
            == 404
        )
    refused = _send(second, "POST", "/devices/api/request/lookup", {"user_code": "x"})
    assert refused.status_code == 429
    assert refused.get_json()["status"] == "error"
    assert "429" not in refused.get_json()["message"]
    assert (
        _send(stranger, "POST", "/devices/api/request/lookup", {"user_code": "x"}).status_code
        == 404
    )


def test_the_confirmation_limit_is_five_a_minute():
    app = _app(limits=True)
    client = app.test_client()
    _sign_in(client, fresh=False)
    for _ in range(5):
        _send(client, "POST", "/devices/api/confirm-password", {"password": "correct-horse"})
    assert (
        _send(
            client, "POST", "/devices/api/confirm-password", {"password": "correct-horse"}
        ).status_code
        == 429
    )


def test_the_list_and_sign_out_limit_is_thirty_a_minute():
    app = _app(limits=True)
    client = app.test_client()
    _sign_in(client)
    for _ in range(30):
        assert _send(client, "GET", "/devices/api/list").status_code == 200
    assert _send(client, "POST", "/devices/api/sign-out-all", {}).status_code == 429


def test_password_freshness_window_is_ten_minutes(app, monkeypatch):
    client = app.test_client()
    _sign_in(client, fresh=False)
    with client.session_transaction() as cookie:
        cookie["password_verified_at"] = (datetime.now(UTC) - timedelta(minutes=11)).isoformat()
    assert _send(client, "GET", "/devices/api/catalogue").get_json()["password_fresh"] is False
