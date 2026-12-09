"""Device sign-in at startup: what app.py registers, off until the admin turns it on.

Design: docs/prd/device-auth.md, "Configuration" (the admin's switch on Admin,
Device sign-in, off on a fresh install and after an upgrade, read when used so
a change needs no restart, independent of MCP_HTTP_ENABLED, refuses to start on
a short pepper), "Data model and migration" (tables at startup, retention at
startup) and "Backwards compatibility" (Remote MCP unchanged; its key is
created when device sign-in is prepared, also with MCP off). Plan task 20.

Each test builds its own app the way app.py does: CSRFProtect on, a stand-in
``/api/v1`` blueprint registered and exempted first, then
``init_device_auth(app, csrf, api_bp)``. The database is an empty scratch file,
so a table or a key that exists afterwards was made by startup; a test that
needs device sign-in on stores the admin's switch first (:func:`_turn_on`).
"""

import ast
from pathlib import Path

import pytest
from flask import Blueprint, Flask, jsonify, request
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import inspect
from sqlalchemy.orm import scoped_session, sessionmaker

import database.auth_db as auth_db
from database import device_auth_db, oauth_db, traffic_db
from database.engine_factory import create_db_engine
from services import device_auth_service as svc
from test.test_device_auth_db import store_device_settings
from utils import device_auth, jsonl_audit, oauth_keys
from utils.device_auth import audit, client_ip, guard, public_base, startup, tokens
from utils.device_auth import settings as device_settings

ROOT = Path(__file__).resolve().parent.parent
LAN_DEVICE = "192.168.1.23"
LAN_BROWSER = "192.168.1.40"
LAN_BASE = "http://192.168.1.20:5000"
DISCOVERY = "/.well-known/openalgo-device"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
ACCOUNT_KEY = "k" * 24 + "-the-accounts-own-api-key-" + "z" * 14
DEVICE_TABLES = {
    "device_authorizations",
    "device_grants",
    "device_refresh_tokens",
    "device_auth_settings",
}
MACHINE_RULES = {"/oauth/device/code", "/oauth/device/token", "/oauth/device/revoke"}
SESSION_RULES = {
    "/devices/api/catalogue",
    "/devices/api/request/lookup",
    "/devices/api/confirm-password",
    "/devices/api/request/approve",
    "/devices/api/request/deny",
    "/devices/api/list",
    "/devices/api/<device_id>/sign-out",
    "/devices/api/sign-out-all",
}
ALL_RULES = {DISCOVERY, *MACHINE_RULES, *SESSION_RULES}


class Recorder:
    """Stands in for the startup module's logger."""

    def __init__(self):
        self.lines = []

    def _note(self, level):
        return lambda message, *a, **k: self.lines.append((level, str(message)))

    def __getattr__(self, level):
        return self._note(level)


@pytest.fixture
def store(monkeypatch, tmp_path):
    """One empty scratch database for the device tables and MCP's key table, keys in tmp."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    device_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(device_auth_db, "engine", engine)
    monkeypatch.setattr(device_auth_db, "db_session", device_session)
    original_bind = oauth_db.db_session.session_factory.kw.get("bind")
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=engine)
    monkeypatch.setattr(oauth_db, "engine", engine)
    keys_dir = tmp_path / "keys"
    monkeypatch.setattr(oauth_keys, "KEYS_DIR", keys_dir)
    tokens._reset_key_cache_for_tests()
    yield engine, keys_dir
    tokens._reset_key_cache_for_tests()
    device_session.remove()
    oauth_db.db_session.remove()
    oauth_db.db_session.configure(bind=original_bind)
    engine.dispose()


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, store):
    for key in ("MCP_HTTP_ENABLED", "WEBSOCKET_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("API_KEY_PEPPER", "p" * 64)
    monkeypatch.setenv("HOST_SERVER", "http://127.0.0.1:5000")
    monkeypatch.setenv("WEBSOCKET_HOST", "0.0.0.0")
    monkeypatch.setenv("WEBSOCKET_PORT", "8765")
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    monkeypatch.setattr(svc, "publish_device_revoked", lambda gid, user: True)
    monkeypatch.setattr(auth_db, "get_api_key_for_tradingview", lambda username: ACCOUNT_KEY)
    monkeypatch.setattr(
        traffic_db.InvalidAPIKeyTracker,
        "track_invalid_api_key",
        staticmethod(lambda ip, key_hash=None: True),
    )
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(tmp_path / "audit.jsonl"))
    device_auth._reset_preparation_for_tests()
    public_base._reset_for_tests()
    svc._reset_caches_for_tests()
    yield
    svc._reset_caches_for_tests()
    public_base._reset_for_tests()
    device_auth._reset_preparation_for_tests()


@pytest.fixture
def log(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(startup, "logger", recorder)
    return recorder


@pytest.fixture(autouse=True)
def _limiter_left_as_found():
    from limiter import limiter

    enabled = limiter.enabled
    yield
    limiter.enabled = enabled


def _api_blueprint():
    """A stand-in for restx_api.api_v1_bp: one mapped route that echoes the key it was given."""
    bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")

    @bp.route("/quotes", methods=["POST"])
    def quotes():
        body = request.get_json(silent=True) or {}
        return jsonify({"status": "success", "apikey": body.get("apikey")})

    return bp


def _app():
    """Built in app.py's order: CSRF, /api/v1 registered and exempted, then device sign-in."""
    from limiter import limiter

    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="test", WTF_CSRF_ENABLED=True)
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    csrf = CSRFProtect(app)
    api_bp = _api_blueprint()
    app.register_blueprint(api_bp)
    csrf.exempt(api_bp)
    started = startup.init_device_auth(app, csrf, api_bp)
    return app, started


def _rules(app):
    return {rule.rule for rule in app.url_map.iter_rules()}


def _device_rules(app):
    return {
        r
        for r in _rules(app)
        if r.startswith(("/oauth", "/devices", "/.well-known", "/device", "/mcp"))
    }


def _tables(engine):
    return set(inspect(engine).get_table_names())


def _discover(client):
    return client.get(DISCOVERY, base_url=LAN_BASE, environ_base={"REMOTE_ADDR": LAN_DEVICE})


def _post(client, path, data):
    return client.post(path, data=data, base_url=LAN_BASE, environ_base={"REMOTE_ADDR": LAN_DEVICE})


def _bearer_quote(client, token):
    return client.post(
        "/api/v1/quotes",
        json={"symbol": "SBIN", "exchange": "NSE"},
        headers={"Authorization": f"Bearer {token}"},
        base_url=LAN_BASE,
        environ_base={"REMOTE_ADDR": LAN_DEVICE},
    )


def _sign_in_a_device(client):
    start = _post(
        client, "/oauth/device/code", {"client_id": "openalgo-mobile", "device_name": "Pixel 8"}
    )
    assert start.status_code == 200, start.get_json()
    start = start.get_json()
    assert svc.approve_request(
        user_code=start["user_code"],
        scopes=["read:market", "read:account"],
        typed_code=None,
        user="trader",
        ip=LAN_BROWSER,
        password_fresh=True,
    ) == {"ok": True}
    token = _post(
        client,
        "/oauth/device/token",
        {
            "grant_type": DEVICE_GRANT,
            "device_code": start["device_code"],
            "client_id": "openalgo-mobile",
        },
    )
    assert token.status_code == 200, token.get_json()
    return token.get_json()


def _turn_on(engine, **more):
    """The admin turned device sign-in on: its settings row, and nothing else, exists."""
    device_auth_db.DeviceAuthSettings.__table__.create(bind=engine, checkfirst=True)
    store_device_settings(enabled=True, **more)


def _refresh(client, refresh_token):
    return _post(
        client,
        "/oauth/device/token",
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": "openalgo-mobile",
        },
    )


# --- off until the admin turns it on ----------------------------------------------


@pytest.mark.parametrize("mcp", [None, "False"])
def test_a_fresh_install_has_it_off_with_every_route_there_and_no_key(monkeypatch, store, log, mcp):
    if mcp is not None:
        monkeypatch.setenv("MCP_HTTP_ENABLED", mcp)
    checked = []
    monkeypatch.setattr(client_ip, "check_docker_gateway_trust", lambda: checked.append(1))
    engine, keys_dir = store
    assert _tables(engine) == set()

    app, started = _app()

    assert started is False
    # Registered whatever the switch says, so turning it on needs no restart.
    assert _device_rules(app) == ALL_RULES
    # The tables are made, as the migration makes them; the key is not.
    assert _tables(engine) == DEVICE_TABLES | {"oauth_signing_keys"}
    assert oauth_keys.get_active_signing_key() is None
    assert not keys_dir.exists() or not any(keys_dir.iterdir())
    assert checked == []
    client = app.test_client()
    assert _discover(client).get_json() == {
        "device_sign_in": False,
        "device_auth_version": 1,
        "reason": "turned_off",
    }
    # The gate is installed: a Bearer-only request hears the feature's own words.
    refused = _bearer_quote(client, "junk.junk.junk")
    assert refused.status_code == 401
    assert refused.get_json()["message"] == guard.TURNED_OFF
    # A new sign-in is refused as by an install without the feature.
    code = _post(client, "/oauth/device/code", {"client_id": "openalgo-mobile"})
    assert code.status_code == 404
    assert code.get_json() == {
        "error": "turned_off",
        "error_description": guard.TURNED_OFF,
    }
    assert log.lines == [("info", startup.OFF_BY_SWITCH)]
    assert ".env" not in startup.OFF_BY_SWITCH
    assert "Admin, Device sign-in" in startup.OFF_BY_SWITCH


@pytest.mark.parametrize("value", ["True", "true", "1"])
def test_an_old_env_switch_is_ignored(monkeypatch, store, value):
    for key in ("DEVICE_AUTH_ENABLED", "DEVICE_AUTH_WRITE_ENABLED"):
        monkeypatch.setenv(key, value)

    app, started = _app()

    assert started is False
    assert _discover(app.test_client()).get_json()["reason"] == "turned_off"


@pytest.mark.parametrize("mcp", [None, "False"])
def test_on_registers_everything_and_makes_the_key_with_mcp_off(monkeypatch, store, log, mcp):
    if mcp is not None:
        monkeypatch.setenv("MCP_HTTP_ENABLED", mcp)
    engine, keys_dir = store
    _turn_on(engine)

    app, started = _app()

    assert started is True
    assert _device_rules(app) == ALL_RULES
    # The device tables and the shared key table, and none of Remote MCP's others.
    assert _tables(engine) == DEVICE_TABLES | {"oauth_signing_keys"}
    key = oauth_keys.get_active_signing_key()
    assert key is not None
    assert Path(key.private_path).parent == keys_dir.resolve()
    assert Path(key.private_path).is_file()
    body = _discover(app.test_client()).get_json()
    assert body["device_sign_in"] is True
    assert body["token_endpoint"] == f"{LAN_BASE}/oauth/device/token"
    assert [level for level, _ in log.lines] == ["info"]
    assert "Device sign-in is on" in log.lines[0][1]


def test_a_device_signs_in_and_reads_quotes_through_the_registered_gate(store):
    _turn_on(store[0])
    app, _ = _app()
    client = app.test_client()

    signed_in = _sign_in_a_device(client)
    resp = _bearer_quote(client, signed_in["access_token"])

    assert resp.status_code == 200
    # The gate put the account's own key where the endpoint reads it.
    assert resp.get_json() == {"status": "success", "apikey": ACCOUNT_KEY}


def test_the_machine_endpoints_skip_csrf_and_the_session_api_does_not(store):
    _turn_on(store[0])
    app, _ = _app()
    client = app.test_client()

    code = _post(client, "/oauth/device/code", {"client_id": "openalgo-mobile"})
    assert code.status_code == 200
    assert "device_code" in code.get_json()
    poll = _post(
        client,
        "/oauth/device/token",
        {
            "grant_type": DEVICE_GRANT,
            "device_code": code.get_json()["device_code"],
            "client_id": "openalgo-mobile",
        },
    )
    assert poll.status_code == 400
    assert poll.get_json()["error"] == "authorization_pending"
    revoke = _post(
        client, "/oauth/device/revoke", {"token": "oadr_x", "client_id": "openalgo-mobile"}
    )
    assert revoke.status_code == 200

    for path in (
        "/devices/api/request/lookup",
        "/devices/api/request/approve",
        "/devices/api/request/deny",
        "/devices/api/confirm-password",
        "/devices/api/sign-out-all",
        "/devices/api/some-device/sign-out",
    ):
        refused = client.post(path, json={})
        assert refused.status_code == 400, path
        assert b"CSRF" in refused.data, path


def test_the_api_key_path_is_unchanged_with_or_without_a_bearer_header(store):
    for turned_on in (False, True):
        if turned_on:
            _turn_on(store[0])
        app, _ = _app()
        client = app.test_client()
        body = {"apikey": "the-callers-own-key", "symbol": "SBIN", "exchange": "NSE"}

        plain = client.post("/api/v1/quotes", json=body)
        junk = client.post(
            "/api/v1/quotes", json=body, headers={"Authorization": "Bearer junk.junk.junk"}
        )

        assert plain.status_code == junk.status_code == 200
        assert (
            plain.get_json()
            == junk.get_json()
            == {"status": "success", "apikey": "the-callers-own-key"}
        )


def test_retention_runs_at_startup_and_a_failure_there_leaves_it_on(monkeypatch, store, log):
    _turn_on(store[0])
    calls = []

    def failing_purge(now=None):
        calls.append(now)
        raise RuntimeError("disk full")

    monkeypatch.setattr(svc, "purge_expired", failing_purge)

    app, started = _app()

    assert calls == [None]
    assert started is True
    assert MACHINE_RULES <= _rules(app)
    assert [level for level, _ in log.lines] == ["exception", "info"]


def test_the_docker_gateway_check_runs_when_on(monkeypatch, store):
    checked = []
    monkeypatch.setattr(client_ip, "check_docker_gateway_trust", lambda: checked.append(1) or False)

    _app()
    assert checked == []

    _turn_on(store[0])
    _app()
    assert checked == [1]


def test_trading_off_is_named_in_the_startup_line(store, log):
    _turn_on(store[0], write_enabled=False)

    _, started = _app()

    assert started is True
    assert "without Trading" in log.lines[-1][1]


# --- switched at run time, without a restart --------------------------------------


def test_turning_it_on_and_off_takes_effect_at_once_and_signs_nobody_out(monkeypatch, store):
    published = []
    monkeypatch.setattr(
        "utils.device_auth.revocation_bus.publish_device_sign_in_off",
        lambda: published.append("off") or True,
    )
    app, started = _app()
    assert started is False
    client = app.test_client()
    assert _discover(client).get_json()["device_sign_in"] is False

    device_settings.change({"enabled": True}, by="admin")

    # Prepared now: the signing key exists, and a device signs in.
    assert oauth_keys.get_active_signing_key() is not None
    assert _discover(client).get_json()["device_sign_in"] is True
    signed_in = _sign_in_a_device(client)
    assert _bearer_quote(client, signed_in["access_token"]).status_code == 200

    device_settings.change({"enabled": False}, by="admin")

    assert published == ["off"]
    assert _discover(client).get_json() == {
        "device_sign_in": False,
        "device_auth_version": 1,
        "reason": "turned_off",
    }
    refused = _bearer_quote(client, signed_in["access_token"])
    assert refused.status_code == 401
    assert refused.get_json()["message"] == guard.TURNED_OFF
    # A refresh is refused as by an install without the feature, never as a sign-out.
    refresh = _refresh(client, signed_in["refresh_token"])
    assert refresh.status_code == 404
    assert refresh.get_json()["error"] == "turned_off"
    assert svc.live_grant(signed_in["device_id"]) is not None

    device_settings.change({"enabled": True}, by="admin")

    # The same device works again: nothing was revoked.
    assert _bearer_quote(client, signed_in["access_token"]).status_code == 200
    again = _refresh(client, signed_in["refresh_token"])
    assert again.status_code == 200, again.get_json()


def test_a_sign_out_from_the_device_works_while_it_is_turned_off(store):
    _turn_on(store[0])
    app, _ = _app()
    client = app.test_client()
    signed_in = _sign_in_a_device(client)

    store_device_settings(enabled=False)
    revoke = _post(
        client,
        "/oauth/device/revoke",
        {"token": signed_in["refresh_token"], "client_id": "openalgo-mobile"},
    )

    assert revoke.status_code == 200
    assert svc.live_grant(signed_in["device_id"]) is None


def test_trading_switched_off_is_refused_at_once(store):
    _turn_on(store[0])
    app, _ = _app()
    client = app.test_client()
    assert _discover(client).get_json()["scopes_supported"][2] == "write:orders"

    store_device_settings(write_enabled=False)

    assert "write:orders" not in _discover(client).get_json()["scopes_supported"]


# --- not ready ----------------------------------------------------------------------


def test_a_short_pepper_is_not_ready(monkeypatch, store, log):
    monkeypatch.setenv("API_KEY_PEPPER", "short-pepper")
    engine, _ = store
    _turn_on(engine)

    app, started = _app()

    assert started is False
    assert _device_rules(app) == ALL_RULES
    assert oauth_keys.get_active_signing_key() is None
    client = app.test_client()
    assert _discover(client).get_json()["reason"] == "server_not_ready"
    assert _bearer_quote(client, "junk.junk.junk").get_json()["message"] == guard.NOT_READY
    code = _post(client, "/oauth/device/code", {"client_id": "openalgo-mobile"})
    assert code.status_code == 404
    assert code.get_json()["error"] == "server_not_ready"
    assert log.lines == [("error", startup.OFF_SHORT_PEPPER)]
    # Turning it on from off on the admin page is refused, and it stays off.
    store_device_settings(enabled=False)
    with pytest.raises(startup.NotPrepared) as refused:
        device_settings.change({"enabled": True}, by="admin")
    assert "API_KEY_PEPPER" in refused.value.message
    assert device_settings.current().enabled is False


def test_a_preparation_that_fails_leaves_the_app_up_and_not_ready(monkeypatch, store, log):
    _turn_on(store[0])
    real = oauth_keys.ensure_signing_key

    def no_key():
        raise PermissionError("keys/ is not writable")

    monkeypatch.setattr(oauth_keys, "ensure_signing_key", no_key)

    app, started = _app()

    assert started is False
    assert _device_rules(app) == ALL_RULES
    assert device_auth.device_auth_ready() == (False, "server_not_ready")
    client = app.test_client()
    assert _discover(client).get_json()["reason"] == "server_not_ready"
    assert _bearer_quote(client, "junk.junk.junk").get_json()["message"] == guard.NOT_READY
    # The API key path is untouched.
    ok = client.post("/api/v1/quotes", json={"apikey": "own-key"})
    assert ok.get_json() == {"status": "success", "apikey": "own-key"}
    assert log.lines == [("exception", startup.OFF_NOT_PREPARED)]

    # Saving it on again, once the cause is fixed, retries without a restart.
    monkeypatch.setattr(oauth_keys, "ensure_signing_key", real)
    before, after = device_settings.change({"enabled": True}, by="admin")
    assert before == after
    assert device_auth.device_auth_ready() == (True, None)
    assert _discover(client).get_json()["device_sign_in"] is True


# --- Remote MCP is unaffected -----------------------------------------------------


def test_remote_mcp_routes_resolve_to_mcp_with_device_sign_in_registered_first(monkeypatch, store):
    monkeypatch.setenv("OPENALGO_MCP_HTTP_BOOT", "1")
    _turn_on(store[0])
    from blueprints.mcp_http import mcp_http_bp
    from blueprints.mcp_oauth import mcp_oauth_bp, mcp_wellknown_bp

    app, started = _app()
    assert started is True
    # app.py's order: device sign-in first, then the Remote MCP block.
    app.register_blueprint(mcp_oauth_bp)
    app.register_blueprint(mcp_wellknown_bp)
    app.register_blueprint(mcp_http_bp)
    adapter = app.url_map.bind("localhost")

    expected = {
        ("/oauth/token", "POST"): "mcp_oauth_bp.token_endpoint",
        ("/oauth/revoke", "POST"): "mcp_oauth_bp.revoke_endpoint",
        ("/oauth/register", "POST"): "mcp_oauth_bp.register_client",
        ("/oauth/authorize", "GET"): "mcp_oauth_bp.authorize",
        ("/oauth/jwks.json", "GET"): "mcp_oauth_bp.jwks",
        (
            "/.well-known/oauth-authorization-server",
            "GET",
        ): "mcp_wellknown_bp.authorization_server_metadata",
        ("/mcp", "POST"): "mcp_http_bp.mcp_dispatch",
        ("/mcp", "GET"): "mcp_http_bp.mcp_sse",
        ("/oauth/device/token", "POST"): "device_oauth_bp.device_token",
        ("/oauth/device/code", "POST"): "device_oauth_bp.device_code",
        ("/oauth/device/revoke", "POST"): "device_oauth_bp.device_revoke",
        (DISCOVERY, "GET"): "device_wellknown_bp.discovery",
    }
    for (path, method), endpoint in expected.items():
        found, _ = adapter.match(path, method=method)
        if endpoint.startswith("mcp_"):
            # Named from MCP's own blueprints, whatever the view is called.
            assert found.split(".")[0] == endpoint.split(".")[0], (path, found)
            assert app.view_functions[found].__module__.startswith("blueprints.mcp_"), path
        else:
            assert found == endpoint, (path, found)
    # The device gate runs before /api/v1 alone: never app-wide, never on /mcp or /oauth.
    from utils.device_auth import api_gate

    gated = [name for name, hooks in app.before_request_funcs.items() if api_gate._gate in hooks]
    assert gated == ["api_v1"]


# --- app.py -----------------------------------------------------------------------


def _create_app():
    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "create_app")


def _index(body, predicate):
    for i, node in enumerate(body):
        if predicate(node):
            return i
    raise AssertionError("statement not found in create_app")


def _is_call(node, name, first_arg=None):
    if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
        return False
    func = node.value.func
    called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    if called != name:
        return False
    if first_arg is None:
        return True
    args = node.value.args
    return bool(args) and isinstance(args[0], ast.Name) and args[0].id == first_arg


def test_app_py_wires_it_after_the_api_exemption_and_outside_the_mcp_switch():
    body = _create_app().body
    exempt = _index(body, lambda n: _is_call(n, "exempt", "api_v1_bp"))
    wired = _index(body, lambda n: _is_call(n, "init_device_auth", "app"))
    mcp = _index(
        body,
        lambda n: isinstance(n, ast.If) and "MCP_HTTP_ENABLED" in ast.unparse(n.test),
    )
    assert exempt < wired < mcp
    call = body[wired].value
    assert [ast.unparse(a) for a in call.args] == ["app", "csrf", "api_v1_bp"]
    # The Remote MCP block names nothing of device sign-in.
    assert "device" not in ast.unparse(body[mcp]).lower()
