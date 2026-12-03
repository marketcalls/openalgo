"""Device sign-in's machine endpoints and discovery, over HTTP.

Design: docs/prd/device-auth.md, "Endpoints" (discovery, device authorization,
token, revoke, TLS from the internet), "Device-facing links" and "Rate limits"
(I-8, M-7, M-8). The trader's side (approve, deny) runs through the service, as
the session API of task 19 will call it.

Every response is checked for ``Cache-Control: no-store`` and for setting no
cookie.
"""

import calendar
import json
import secrets

import pytest
from flask import Flask
from flask.sessions import SessionInterface, SessionMixin

from blueprints import device_oauth
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db, store_device_settings
from test.test_device_auth_requests import Clock
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import jsonl_audit, oauth_keys
from utils.device_auth import audit, client_ip, tokens
from utils.version import get_version

LAN_DEVICE = "192.168.1.23"
LAN_BROWSER = "192.168.1.40"
LAN_BASE = "http://192.168.1.20:5000"
INTERNET_DEVICE = "49.36.12.7"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
DISCOVERY = "/.well-known/openalgo-device"


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(svc, "_utcnow", c)
    monkeypatch.setattr(tokens, "_now", lambda: calendar.timegm(c.now.utctimetuple()))
    return c


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, clock, oauth_store):  # noqa: F811
    monkeypatch.delenv("WEBSOCKET_URL", raising=False)
    monkeypatch.setenv("HOST_SERVER", "http://127.0.0.1:5000")
    monkeypatch.setenv("WEBSOCKET_HOST", "0.0.0.0")
    monkeypatch.setenv("WEBSOCKET_PORT", "8765")
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    monkeypatch.setattr(svc, "publish_device_revoked", lambda gid, user: True)
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(tmp_path / "audit.jsonl"))
    svc._reset_caches_for_tests()
    engine, session = bind_device_db(monkeypatch, tmp_path)
    store_device_settings(enabled=True)
    oauth_keys.ensure_signing_key()
    yield
    svc._reset_caches_for_tests()
    session.remove()
    engine.dispose()


@pytest.fixture
def app():
    from limiter import limiter

    enabled = limiter.enabled
    flask_app = Flask(__name__)
    flask_app.config["TESTING"] = True
    flask_app.config["SECRET_KEY"] = "test"
    flask_app.config["RATELIMIT_ENABLED"] = True
    limiter.init_app(flask_app)
    flask_app.register_blueprint(device_oauth.device_oauth_bp)
    flask_app.register_blueprint(device_oauth.device_wellknown_bp)
    with flask_app.app_context():
        limiter.reset()
    yield flask_app
    with flask_app.app_context():
        limiter.reset()
    limiter.enabled = enabled


@pytest.fixture
def client(app):
    return app.test_client()


def _checked(resp):
    assert "Set-Cookie" not in resp.headers
    assert resp.headers.get("Cache-Control") == "no-store"
    assert "Access-Control-Allow-Origin" not in resp.headers
    return resp


def _post(client, path, data, *, ip=LAN_DEVICE, base=LAN_BASE, headers=None, **kw):
    resp = client.post(
        path,
        data=data,
        base_url=base,
        environ_base={"REMOTE_ADDR": ip},
        headers=headers or {},
        **kw,
    )
    return _checked(resp)


def _discover(client, *, ip=LAN_DEVICE, base=LAN_BASE, headers=None):
    resp = client.get(
        DISCOVERY, base_url=base, environ_base={"REMOTE_ADDR": ip}, headers=headers or {}
    )
    return _checked(resp)


def _code(client, client_id="openalgo-mobile", **kw):
    return _post(
        client, "/oauth/device/code", {"client_id": client_id, "device_name": "Pixel 8"}, **kw
    )


def _poll(client, device_code, client_id="openalgo-mobile", **kw):
    return _post(
        client,
        "/oauth/device/token",
        {"grant_type": DEVICE_GRANT, "device_code": device_code, "client_id": client_id},
        **kw,
    )


def _refresh(client, refresh_token, client_id="openalgo-mobile", scope=None, **kw):
    data = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id}
    if scope is not None:
        data["scope"] = scope
    return _post(client, "/oauth/device/token", data, **kw)


def _approve(user_code, scopes=("read:market", "read:account")):
    assert svc.approve_request(
        user_code=user_code,
        scopes=list(scopes),
        typed_code=None,
        user="trader",
        ip=LAN_BROWSER,
        password_fresh=True,
    ) == {"ok": True}


def _signed_in(client, clock, scopes=("read:market", "read:account"), **kw):
    start = _code(client, **kw).get_json()
    _approve(start["user_code"], scopes)
    resp = _poll(client, start["device_code"], **kw)
    assert resp.status_code == 200, resp.get_json()
    clock.advance(seconds=6)
    return resp.get_json()


# --- discovery -------------------------------------------------------------------


def test_discovery_lists_every_field_with_urls_from_the_request_host(client):
    resp = _discover(client)
    assert resp.status_code == 200
    assert resp.headers.get("Vary") is not None
    assert "Host" in resp.headers["Vary"]
    major_minor = ".".join(get_version().split(".")[:2])
    assert resp.get_json() == {
        "device_sign_in": True,
        "device_auth_version": 1,
        "openalgo_version": major_minor,
        "device_authorization_endpoint": f"{LAN_BASE}/oauth/device/code",
        "token_endpoint": f"{LAN_BASE}/oauth/device/token",
        "revocation_endpoint": f"{LAN_BASE}/oauth/device/revoke",
        "verification_uri": f"{LAN_BASE}/device",
        "grant_types_supported": [DEVICE_GRANT, "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "clients_supported": ["openalgo-mobile", "openalgo-tv"],
        "scopes_supported": ["read:market", "read:account", "write:orders", "read:charts"],
        "scopes_reserved": ["write:charts"],
        "api_bearer": True,
        "websocket": {
            "url": "ws://192.168.1.20:8765",
            "auth_field": "access_token",
            "reachable_from_network": True,
        },
        "chart_sync": {
            "version": 1,
            "state_endpoint": f"{LAN_BASE}/chart-sync/api/state",
            "module_endpoint": f"{LAN_BASE}/chart-sync/api/modules/",
            "instrument_endpoint": f"{LAN_BASE}/chart-sync/api/instrument",
        },
        "watchlists": {
            "version": 1,
            "lists_endpoint": f"{LAN_BASE}/watchlist/api/device/lists",
        },
    }
    assert major_minor.count(".") == 1


def test_discovery_on_a_domain_install_uses_the_configured_websocket(client, monkeypatch):
    monkeypatch.setenv("WEBSOCKET_URL", "wss://demo.openalgo.in/ws")
    body = _discover(client, base="https://demo.openalgo.in", ip=INTERNET_DEVICE).get_json()
    assert body["token_endpoint"] == "https://demo.openalgo.in/oauth/device/token"
    assert body["verification_uri"] == "https://demo.openalgo.in/device"
    assert body["websocket"]["url"] == "wss://demo.openalgo.in/ws"
    assert body["chart_sync"] == {
        "version": 1,
        "state_endpoint": "https://demo.openalgo.in/chart-sync/api/state",
        "module_endpoint": "https://demo.openalgo.in/chart-sync/api/modules/",
        "instrument_endpoint": "https://demo.openalgo.in/chart-sync/api/instrument",
    }


def test_the_chart_sync_block_follows_the_address_the_device_used(client):
    """A LAN address and a domain each get their own URLs; the reply is never cached."""
    lan = _discover(client, base="http://192.168.1.20:5000")
    domain = _discover(client, base="https://demo.openalgo.in", ip=INTERNET_DEVICE)

    assert lan.get_json()["chart_sync"]["state_endpoint"] == (
        "http://192.168.1.20:5000/chart-sync/api/state"
    )
    assert domain.get_json()["chart_sync"]["state_endpoint"] == (
        "https://demo.openalgo.in/chart-sync/api/state"
    )
    for resp in (lan, domain):
        assert resp.headers["Cache-Control"] == "no-store"
        assert "Host" in resp.headers["Vary"]
        block = resp.get_json()["chart_sync"]
        base = block["state_endpoint"].removesuffix("/chart-sync/api/state")
        assert block["module_endpoint"] == f"{base}/chart-sync/api/modules/"
        assert block["instrument_endpoint"] == f"{base}/chart-sync/api/instrument"


def test_discovery_says_https_behind_a_trusted_proxy(client):
    body = _discover(
        client,
        base="http://demo.openalgo.in",
        ip="127.0.0.1",
        headers={"X-Real-IP": INTERNET_DEVICE, "X-Forwarded-Proto": "https"},
    ).get_json()
    assert body["device_authorization_endpoint"] == "https://demo.openalgo.in/oauth/device/code"


def test_discovery_with_the_switch_off_says_turned_off(client, monkeypatch):
    store_device_settings(enabled=False)
    resp = _discover(client)
    assert resp.status_code == 200
    assert resp.get_json() == {
        "device_sign_in": False,
        "device_auth_version": 1,
        "reason": "turned_off",
    }
    assert "chart_sync" not in resp.get_json()


def test_discovery_with_a_short_pepper_says_server_not_ready(client, monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "short")
    body = _discover(client).get_json()
    assert body == {"device_sign_in": False, "device_auth_version": 1, "reason": "server_not_ready"}


def test_discovery_with_writes_off_leaves_trading_out(client, monkeypatch):
    store_device_settings(write_enabled=False)
    body = _discover(client).get_json()
    assert "write:orders" not in body["scopes_supported"]
    assert body["scopes_supported"] == ["read:market", "read:account", "read:charts"]


def test_discovery_with_a_bad_host_is_invalid_request_and_echoes_nothing(client):
    resp = _checked(
        client.get(
            DISCOVERY,
            environ_base={"REMOTE_ADDR": LAN_DEVICE},
            headers={"Host": "evil.example@attacker"},
        )
    )
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_request"
    assert "attacker" not in resp.get_data(as_text=True)


# --- device authorization -------------------------------------------------------------


def test_code_returns_the_rfc_8628_fields(client):
    resp = _code(client)
    assert resp.status_code == 200
    body = resp.get_json()
    assert set(body) == {
        "device_code",
        "user_code",
        "verification_uri",
        "verification_uri_complete",
        "expires_in",
        "interval",
    }
    assert len(body["device_code"]) == 43
    assert len(body["user_code"]) == 9 and body["user_code"][4] == "-"
    assert body["verification_uri"] == f"{LAN_BASE}/device"
    assert body["verification_uri_complete"] == f"{LAN_BASE}/device?user_code={body['user_code']}"
    assert body["expires_in"] == 600
    assert body["interval"] == 5


def test_code_with_an_unknown_client_is_invalid_client(client):
    resp = _code(client, client_id="someone-else")
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_client"


def test_code_without_a_client_is_invalid_request(client):
    resp = _post(client, "/oauth/device/code", {"device_name": "Pixel 8"})
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_request"


@pytest.mark.parametrize("scope", ["write:charts", "read:charts write:charts"])
def test_code_with_a_reserved_scope_is_invalid_scope(client, scope):
    resp = _post(client, "/oauth/device/code", {"client_id": "openalgo-mobile", "scope": scope})
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_scope"


@pytest.mark.parametrize(
    "client_id, expected",
    [
        ("openalgo-mobile", "read:market read:account write:orders read:charts"),
        ("openalgo-tv", "read:market read:account read:charts"),
    ],
)
def test_code_with_no_scope_asks_for_the_clients_defaults_with_charts(client, client_id, expected):
    from database import device_auth_db as db
    from utils.device_auth import codes

    start = _code(client, client_id=client_id).get_json()

    db.db_session.expire_all()
    row = (
        db.db_session.query(db.DeviceAuthorization)
        .filter_by(device_code_digest=codes.digest(start["device_code"]))
        .one()
    )
    assert row.requested_scopes == expected
    page = svc.lookup_request(user_code=start["user_code"], viewer="trader", viewer_ip=LAN_BROWSER)
    charts = next(s for s in page["scopes"] if s["name"] == "read:charts")
    assert charts == {
        "name": "read:charts",
        "label": "Charts",
        "description": (
            "Reading your chart layouts, indicators and their settings, drawings, "
            "OpenScript studies and watchlists. Custom JavaScript indicators stay on the web."
        ),
        "ticked": True,
    }


def test_code_asking_for_charts_alone_is_accepted(client):
    resp = _post(client, "/oauth/device/code", {"client_id": "openalgo-tv", "scope": "read:charts"})
    assert resp.status_code == 200


def test_too_many_pending_requests_is_429_with_retry_after(client):
    for _ in range(3):
        assert _code(client).status_code == 200
    resp = _code(client)
    assert resp.status_code == 429
    assert resp.get_json()["error"] == "temporarily_unavailable"
    assert resp.headers["Retry-After"] == "60"


# --- token: every error of the design's table ------------------------------------------


def test_polling_before_approval_is_authorization_pending(client):
    start = _code(client).get_json()
    resp = _poll(client, start["device_code"])
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "authorization_pending"


def test_polling_too_soon_is_slow_down_with_the_new_interval(client, clock):
    start = _code(client).get_json()
    _poll(client, start["device_code"])
    clock.advance(seconds=2)
    resp = _poll(client, start["device_code"])
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["error"] == "slow_down"
    assert body["interval"] == 10


def test_a_denied_request_is_access_denied(client):
    start = _code(client).get_json()
    assert svc.deny_request(user_code=start["user_code"], username="trader", ip=LAN_BROWSER)
    resp = _poll(client, start["device_code"])
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "access_denied"


def test_a_request_past_ten_minutes_is_expired_token(client, clock):
    start = _code(client).get_json()
    clock.advance(seconds=601)
    resp = _poll(client, start["device_code"])
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "expired_token"


def test_unknown_mismatched_and_used_device_codes_are_invalid_grant(client, clock):
    assert _poll(client, "x" * 43).get_json()["error"] == "invalid_grant"
    start = _code(client).get_json()
    _approve(start["user_code"])
    assert _poll(client, start["device_code"], client_id="openalgo-tv").get_json()["error"] == (
        "invalid_grant"
    )
    clock.advance(seconds=6)
    assert _poll(client, start["device_code"]).status_code == 200
    clock.advance(seconds=6)
    resp = _poll(client, start["device_code"])
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_grant"


def test_an_unknown_client_on_the_token_endpoint_is_invalid_client(client):
    resp = _poll(client, "x" * 43, client_id="someone-else")
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_client"


def test_a_refresh_asking_for_more_is_invalid_scope(client, clock):
    tokens_ = _signed_in(client, clock)
    resp = _refresh(client, tokens_["refresh_token"], scope="read:market write:orders")
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "invalid_scope"


def test_a_refresh_cannot_add_charts_to_a_device_approved_without_it(client, clock):
    """Charts was not ticked: the device must sign in again to get it."""
    tokens_ = _signed_in(client, clock, scopes=("read:market", "read:account"))
    assert "read:charts" not in tokens_["scope"].split()

    widened = _refresh(client, tokens_["refresh_token"], scope="read:market read:charts")
    assert widened.status_code == 400
    assert widened.get_json()["error"] == "invalid_scope"

    kept = _refresh(client, tokens_["refresh_token"])
    assert kept.status_code == 200
    assert "read:charts" not in kept.get_json()["scope"].split()
    claims = tokens.verify_device_access_token(kept.get_json()["access_token"])
    assert "read:charts" not in claims["scope"].split()


def test_missing_parameters_are_invalid_request(client):
    for data in (
        {"client_id": "openalgo-mobile", "device_code": "x"},
        {"grant_type": DEVICE_GRANT, "device_code": "x"},
        {"grant_type": DEVICE_GRANT, "client_id": "openalgo-mobile"},
        {"grant_type": "refresh_token", "client_id": "openalgo-mobile"},
    ):
        resp = _post(client, "/oauth/device/token", data)
        assert resp.status_code == 400, data
        assert resp.get_json()["error"] == "invalid_request", data


def test_another_grant_type_is_unsupported_grant_type(client):
    resp = _post(
        client,
        "/oauth/device/token",
        {"grant_type": "password", "client_id": "openalgo-mobile", "username": "trader"},
    )
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "unsupported_grant_type"


def test_a_server_error_is_500_json(client, monkeypatch):
    def broken(**kw):
        raise svc.DeviceFlowError("server_error", "The server could not finish the sign-in.", 500)

    monkeypatch.setattr(svc, "poll", broken)
    resp = _poll(client, "x" * 43)
    assert resp.status_code == 500
    assert resp.get_json() == {
        "error": "server_error",
        "error_description": "The server could not finish the sign-in.",
    }


def test_error_bodies_are_rfc_6749_shaped(client):
    body = _poll(client, "x" * 43).get_json()
    assert set(body) == {"error", "error_description"}
    assert body["error_description"]
    for word in ("400", "Exception", "JWT", "Traceback"):
        assert word not in body["error_description"]


# --- the whole flow --------------------------------------------------------------------


def test_code_approve_token_refresh_and_revoke(client, clock):
    start = _code(client).get_json()
    assert _poll(client, start["device_code"]).get_json()["error"] == "authorization_pending"
    _approve(start["user_code"], ("read:market", "read:account", "write:orders"))
    clock.advance(seconds=6)
    first = _poll(client, start["device_code"])
    assert first.status_code == 200
    body = first.get_json()
    assert set(body) == {
        "access_token",
        "token_type",
        "expires_in",
        "refresh_token",
        "scope",
        "device_id",
    }
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == 900
    claims = tokens.verify_device_access_token(body["access_token"])
    assert claims["did"] == body["device_id"]
    assert claims["sub"] == "trader"

    refreshed = _refresh(client, body["refresh_token"])
    assert refreshed.status_code == 200
    second = refreshed.get_json()
    assert second["device_id"] == body["device_id"]
    assert second["refresh_token"] != body["refresh_token"]

    narrowed = _refresh(client, second["refresh_token"], scope="read:market")
    assert narrowed.status_code == 200
    third = narrowed.get_json()
    assert third["scope"] == "read:market"

    revoked = _post(
        client,
        "/oauth/device/revoke",
        {
            "token": third["refresh_token"],
            "token_type_hint": "refresh_token",
            "client_id": "openalgo-mobile",
        },
    )
    assert revoked.status_code == 200
    assert svc.live_grant(body["device_id"]) is None
    after = _refresh(client, third["refresh_token"])
    assert after.status_code == 400
    assert after.get_json()["error"] == "invalid_grant"


# --- while the admin has device sign-in off -----------------------------------------

TURNED_OFF = "Device sign-in is turned off on this server."


def test_while_off_no_sign_in_starts_or_finishes_and_none_is_refreshed(client, clock):
    signed_in = _signed_in(client, clock)
    pending = _code(client).get_json()
    _approve(pending["user_code"])

    store_device_settings(enabled=False)

    # Each answers 404, as an install without the feature does: the app reads
    # discovery, which says turned_off. Never invalid_grant, which signs a phone out.
    for resp in (
        _code(client),
        _poll(client, pending["device_code"]),
        _refresh(client, signed_in["refresh_token"]),
    ):
        assert resp.status_code == 404
        assert resp.get_json() == {"error": "turned_off", "error_description": TURNED_OFF}
        assert resp.headers["Cache-Control"] == "no-store"
    assert svc.live_grant(signed_in["device_id"]) is not None

    # Turned back on, without a restart: the device refreshes and the approved
    # request is collected.
    store_device_settings(enabled=True)
    assert _refresh(client, signed_in["refresh_token"]).status_code == 200
    clock.advance(seconds=6)
    assert _poll(client, pending["device_code"]).status_code == 200


def test_while_off_a_device_still_signs_itself_out(client, clock):
    signed_in = _signed_in(client, clock)
    store_device_settings(enabled=False)

    resp = _post(
        client,
        "/oauth/device/revoke",
        {"token": signed_in["refresh_token"], "client_id": "openalgo-mobile"},
    )

    assert resp.status_code == 200
    assert svc.live_grant(signed_in["device_id"]) is None


def test_not_ready_refuses_the_sign_out_too(client, monkeypatch):
    monkeypatch.setenv("API_KEY_PEPPER", "short")
    resp = _post(
        client, "/oauth/device/revoke", {"token": "oadr_x", "client_id": "openalgo-mobile"}
    )
    assert resp.status_code == 404
    assert resp.get_json()["error"] == "server_not_ready"


def test_revoke_with_an_unknown_token_is_200(client):
    resp = _post(
        client,
        "/oauth/device/revoke",
        {"token": "oadr_" + "x" * 43, "client_id": "openalgo-mobile"},
    )
    assert resp.status_code == 200


def test_a_json_body_is_invalid_request(client):
    for path, data in (
        ("/oauth/device/code", {"client_id": "openalgo-mobile"}),
        ("/oauth/device/token", {"grant_type": DEVICE_GRANT, "device_code": "x"}),
        ("/oauth/device/revoke", {"token": "oadr_x", "client_id": "openalgo-mobile"}),
    ):
        resp = _checked(
            client.post(
                path,
                data=json.dumps(data),
                content_type="application/json",
                base_url=LAN_BASE,
                environ_base={"REMOTE_ADDR": LAN_DEVICE},
            )
        )
        assert resp.status_code == 400, path
        assert resp.get_json()["error"] == "invalid_request", path


# --- TLS from the internet (M-7) -------------------------------------------------------

HTTPS_SENTENCE = "Use this server's https address to sign in."


def test_plain_http_from_the_internet_is_refused_on_code_and_token(client):
    resp = _code(client, ip=INTERNET_DEVICE, base="http://demo.openalgo.in")
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "invalid_request", "error_description": HTTPS_SENTENCE}
    resp = _poll(client, "x" * 43, ip=INTERNET_DEVICE, base="http://demo.openalgo.in")
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "invalid_request", "error_description": HTTPS_SENTENCE}
    resp = _refresh(client, "oadr_x", ip=INTERNET_DEVICE, base="http://demo.openalgo.in")
    assert resp.get_json()["error_description"] == HTTPS_SENTENCE


def test_plain_http_from_the_lan_works(client):
    assert _code(client, ip=LAN_DEVICE, base=LAN_BASE).status_code == 200


def test_https_directly_from_the_internet_works(client):
    resp = _code(client, ip=INTERNET_DEVICE, base="https://demo.openalgo.in")
    assert resp.status_code == 200
    assert resp.get_json()["verification_uri"] == "https://demo.openalgo.in/device"


def test_a_trusted_proxy_saying_https_works_and_one_saying_nothing_is_refused(client):
    resp = _code(
        client,
        ip="127.0.0.1",
        base="http://demo.openalgo.in",
        headers={"X-Real-IP": INTERNET_DEVICE, "X-Forwarded-Proto": "https"},
    )
    assert resp.status_code == 200
    assert resp.get_json()["verification_uri"] == "https://demo.openalgo.in/device"
    resp = _code(
        client,
        ip="127.0.0.1",
        base="http://demo.openalgo.in",
        headers={"X-Real-IP": "49.36.12.8"},
    )
    assert resp.get_json()["error_description"] == HTTPS_SENTENCE


def test_an_untrusted_peer_cannot_claim_https(client):
    resp = _code(
        client,
        ip=INTERNET_DEVICE,
        base="http://demo.openalgo.in",
        headers={"X-Forwarded-Proto": "https", "X-Real-IP": "192.168.1.5"},
    )
    assert resp.get_json()["error_description"] == HTTPS_SENTENCE


UNPLACED_SENTENCE = (
    "This server cannot tell which network this device connects from, so it needs its "
    "https address. An admin can set Trusted proxies in Admin, Device sign-in."
)
# A trusted proxy on this machine that does not name the client in X-Real-IP: unknown.
UNNAMED = {"X-Forwarded-For": "49.36.12.8"}


def test_a_client_the_server_cannot_place_needs_tls_on_code_and_token(client, clock):
    # Codex review of #2526 (P1): unknown is not the local network, so plain HTTP is
    # refused for it as for the internet; an observer could otherwise take the token.
    signed_in = _signed_in(client, clock)
    plain = {"ip": "127.0.0.1", "base": "http://demo.openalgo.in", "headers": UNNAMED}
    for resp in (
        _code(client, **plain),
        _poll(client, "x" * 43, **plain),
        _refresh(client, signed_in["refresh_token"], **plain),
    ):
        assert resp.status_code == 400
        assert resp.get_json() == {
            "error": "invalid_request",
            "error_description": UNPLACED_SENTENCE,
        }
    # refused, not signed out
    assert svc.live_grant(signed_in["device_id"]) is not None
    # the same proxy saying https is enough: the token never crosses a network in clear
    tls = {**plain, "headers": {**UNNAMED, "X-Forwarded-Proto": "https"}}
    assert _code(client, **tls).status_code == 200
    assert _refresh(client, signed_in["refresh_token"], **tls).status_code == 200


def test_an_untrusted_docker_gateway_needs_tls(client, monkeypatch):
    # Every device behind the host's nginx arrives from the gateway, which is never a
    # real client: plain HTTP from it is refused until the admin trusts the gateway.
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: "172.17.0.1")
    resp = _code(client, ip="172.17.0.1", base="http://192.168.1.20:5000")
    assert resp.status_code == 400
    assert resp.get_json()["error_description"] == UNPLACED_SENTENCE


def test_a_sign_out_over_plain_http_from_the_internet_still_signs_the_device_out(client, clock):
    # Codex review of #2526 (P2) asked to refuse it. The request has already carried the
    # token by the time it is read, so refusing would leave that exposed token working;
    # accepting ends the device, which is the safe answer (RFC 7009 revocation).
    signed_in = _signed_in(client, clock)
    resp = _post(
        client,
        "/oauth/device/revoke",
        {"token": signed_in["refresh_token"], "client_id": "openalgo-mobile"},
        ip=INTERNET_DEVICE,
        base="http://demo.openalgo.in",
    )
    assert resp.status_code == 200
    assert svc.live_grant(signed_in["device_id"]) is None


def test_a_sign_out_with_a_token_an_observer_already_refreshed_still_ends_the_device(client, clock):
    # The race Codex described: an observer replays the token at /token before the
    # sign-out lands. The rotated token is kept, so the sign-out still finds the device
    # and ends it, and the observer's new token dies with it.
    signed_in = _signed_in(client, clock)
    stolen = _refresh(client, signed_in["refresh_token"]).get_json()
    resp = _post(
        client,
        "/oauth/device/revoke",
        {"token": signed_in["refresh_token"], "client_id": "openalgo-mobile"},
    )
    assert resp.status_code == 200
    assert svc.live_grant(signed_in["device_id"]) is None
    assert _refresh(client, stolen["refresh_token"]).get_json()["error"] == "invalid_grant"


# --- rate limits (I-8) -----------------------------------------------------------------


def test_floods_never_cause_a_429_for_a_valid_refresh(client, clock):
    signed_in = _signed_in(client, clock)
    for _ in range(500):
        resp = _refresh(client, "oadr_" + secrets.token_urlsafe(32))
        assert resp.status_code == 400
    for _ in range(100):
        _poll(client, secrets.token_urlsafe(32))
    from_elsewhere = _refresh(client, signed_in["refresh_token"], ip="192.168.1.77")
    assert from_elsewhere.status_code == 200
    from_here = _refresh(client, from_elsewhere.get_json()["refresh_token"])
    assert from_here.status_code == 200


def test_device_code_polls_are_capped_per_address_and_refresh_is_not(client, clock):
    signed_in = _signed_in(client, clock)
    statuses = [_poll(client, secrets.token_urlsafe(32)).status_code for _ in range(121)]
    assert 429 not in statuses[:119]
    assert statuses[-1] == 429
    assert _refresh(client, signed_in["refresh_token"]).status_code == 200


def test_one_device_code_polled_too_often_is_limited_alone(client):
    junk = secrets.token_urlsafe(32)
    statuses = [_poll(client, junk).status_code for _ in range(21)]
    assert statuses[:20] == [400] * 20
    assert statuses[20] == 429
    assert _poll(client, secrets.token_urlsafe(32)).status_code == 400


def test_one_refresh_token_presented_too_often_is_limited_alone(client, clock):
    signed_in = _signed_in(client, clock)
    junk = "oadr_" + secrets.token_urlsafe(32)
    statuses = [_refresh(client, junk).status_code for _ in range(11)]
    assert statuses[:10] == [400] * 10
    assert statuses[10] == 429
    assert _refresh(client, signed_in["refresh_token"]).status_code == 200


def test_the_eleventh_code_request_in_a_minute_from_one_address_is_429(client, monkeypatch):
    monkeypatch.setattr(svc, "MAX_PENDING_PER_ADDRESS", 100)
    monkeypatch.setattr(svc, "MAX_PENDING_INSTALL", 100)
    behind_proxy = {"X-Real-IP": LAN_DEVICE}
    for i in range(10):
        resp = _code(client, ip="127.0.0.1", headers=behind_proxy)
        assert resp.status_code == 200, i
    limited = _code(client, ip="127.0.0.1", headers=behind_proxy)
    assert limited.status_code == 429
    assert limited.get_json()["error"] == "temporarily_unavailable"
    assert limited.headers["Retry-After"]
    other = _code(client, ip="127.0.0.1", headers={"X-Real-IP": "192.168.1.24"})
    assert other.status_code == 200


def test_a_tunnel_on_this_machine_never_makes_a_device_your_local_network(client, monkeypatch):
    """OpenAlgo's own ngrok tunnel reaches the app from loopback and names the
    device in X-Forwarded-For only: the request is from an unknown network, so
    the approver on the LAN types the code, until the header is configured."""
    monkeypatch.setattr(client_ip, "_warned", set())
    tunnel = {"X-Forwarded-For": INTERNET_DEVICE, "X-Forwarded-Proto": "https"}

    body = _code(client, ip="127.0.0.1", headers=tunnel).get_json()
    page = svc.lookup_request(user_code=body["user_code"], viewer="trader", viewer_ip=LAN_BROWSER)
    assert (page["request_ip"], page["request_network"]) == ("unknown", "unknown")
    assert page["same_network"] is False
    assert page["show_code"] is False
    assert "user_code" not in page

    store_device_settings(client_ip_header="X-Forwarded-For")
    body = _code(client, ip="127.0.0.1", headers=tunnel).get_json()
    page = svc.lookup_request(user_code=body["user_code"], viewer="trader", viewer_ip=LAN_BROWSER)
    assert (page["request_ip"], page["request_network"]) == (INTERNET_DEVICE, "internet")
    assert page["same_network"] is False


# --- no web session ------------------------------------------------------------------


class _TrapSession(dict, SessionMixin):
    reads: list = []

    def _seen(self, what):
        type(self).reads.append(what)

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


class _TrapInterface(SessionInterface):
    def open_session(self, app, request):
        return _TrapSession()

    def save_session(self, app, session, response):
        return None


def test_no_view_reads_the_session(app, clock):
    _TrapSession.reads = []
    app.session_interface = _TrapInterface()
    client = app.test_client()
    _discover(client)
    signed_in = _signed_in(client, clock)
    _refresh(client, signed_in["refresh_token"])
    _poll(client, "x" * 43)
    _post(client, "/oauth/device/revoke", {"token": "oadr_x", "client_id": "openalgo-mobile"})
    assert _TrapSession.reads == []


def test_machine_views_are_named_for_csrf_exemption():
    assert device_oauth.MACHINE_VIEWS == (
        "device_oauth_bp.device_code",
        "device_oauth_bp.device_token",
        "device_oauth_bp.device_revoke",
    )


def _csrf_app(*, exempt: bool):
    from flask_wtf import CSRFProtect

    from limiter import limiter

    flask_app = Flask(__name__)
    flask_app.config.update(TESTING=True, SECRET_KEY="test", WTF_CSRF_ENABLED=True)
    flask_app.config["RATELIMIT_ENABLED"] = True
    limiter.init_app(flask_app)
    csrf = CSRFProtect(flask_app)
    flask_app.register_blueprint(device_oauth.device_oauth_bp)
    flask_app.register_blueprint(device_oauth.device_wellknown_bp)
    if exempt:
        # The way app.py exempts views: by the registered view function.
        for name in device_oauth.MACHINE_VIEWS:
            csrf.exempt(flask_app.view_functions[name])
    with flask_app.app_context():
        limiter.reset()
    return flask_app


def test_the_machine_views_work_with_csrf_on_once_exempted(clock):
    from limiter import limiter

    enabled = limiter.enabled
    try:
        refused = _csrf_app(exempt=False).test_client()
        # Without the exemption a device's form post is refused: the check is live.
        assert _code(refused).status_code == 400

        client = _csrf_app(exempt=True).test_client()
        signed_in = _signed_in(client, clock)
        assert _refresh(client, signed_in["refresh_token"]).status_code == 200
        revoke = _post(
            client,
            "/oauth/device/revoke",
            {"token": signed_in["refresh_token"], "client_id": "openalgo-mobile"},
        )
        assert revoke.status_code == 200
    finally:
        limiter.enabled = enabled
