"""Device sign-in's settings: stored by the admin, read when used, never from .env.

Owner decisions of 2026-11-29: no new configuration in ``.env``; the controls
live on Admin, Device sign-in (``/admin/device-sign-in``) and are stored in the
database; device sign-in is off on a fresh install and after an upgrade until
the admin turns it on, with Trading allowed; a change takes effect without a
restart. Design: docs/prd/device-auth.md, "Configuration".
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytz
from flask import Flask, jsonify
from sqlalchemy.exc import OperationalError

import database.auth_db as auth_db
import utils.session as session_utils
from database import device_auth_db as db
from database.engine_factory import create_db_engine
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db, store_device_settings
from utils import device_auth, jsonl_audit
from utils.device_auth import audit, client_ip, revocation_bus, startup
from utils.device_auth import settings as device_settings

ROOT = Path(__file__).resolve().parent.parent
FOUR_KEYS = (
    "DEVICE_AUTH_ENABLED",
    "DEVICE_AUTH_WRITE_ENABLED",
    "DEVICE_AUTH_TRUSTED_PROXIES",
    "DEVICE_AUTH_CLIENT_IP_HEADER",
)
DEFAULTS = {
    "enabled": False,
    "write_enabled": True,
    "trusted_proxies": "local",
    "client_ip_header": "X-Real-IP",
}


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    """A fresh database, nothing stored, the bus and the preparation recorded, not run."""
    for key in FOUR_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("API_KEY_PEPPER", "p" * 64)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(tmp_path / "audit.jsonl"))
    engine, session = bind_device_db(monkeypatch, tmp_path)
    device_auth._reset_preparation_for_tests()
    svc._reset_caches_for_tests()
    yield
    svc._reset_caches_for_tests()
    device_auth._reset_preparation_for_tests()
    session.remove()
    engine.dispose()


@pytest.fixture
def prepared(monkeypatch):
    """startup.prepare recorded instead of run (it makes keys; startup tests cover it)."""
    calls = []
    monkeypatch.setattr(startup, "prepare", lambda: calls.append("prepare"))
    return calls


@pytest.fixture
def announced(monkeypatch):
    sent = []
    monkeypatch.setattr(
        revocation_bus, "publish_device_sign_in_off", lambda: sent.append("off") or True
    )
    return sent


def _events(tmp_path, name=None):
    path = tmp_path / "audit.jsonl"
    if not path.exists():
        return []
    entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [e for e in entries if name is None or e["event"] == name]


# --- off until the admin turns it on ---------------------------------------------


def test_a_fresh_database_has_it_off_with_trading_allowed():
    stored = device_settings.current()
    assert stored.values() == DEFAULTS
    assert stored == device_settings.DEFAULTS
    assert db.read_settings_row() is None
    assert device_auth.device_auth_ready() == (False, "turned_off")
    assert device_auth.device_write_enabled() is True
    assert dict(db.SETTINGS_DEFAULTS) == DEFAULTS


def test_no_table_yet_is_the_defaults(monkeypatch, tmp_path):
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'empty.db').as_posix()}")
    monkeypatch.setattr(db, "engine", engine)
    device_settings._reset_for_tests()
    try:
        assert device_settings.current().values() == DEFAULTS
        assert device_settings.read() == device_settings.DEFAULTS
    finally:
        engine.dispose()


def test_an_unreadable_database_is_off_logged_once_and_never_cached(monkeypatch):
    store_device_settings(enabled=True)
    device_settings._reset_for_tests()
    logged = []
    monkeypatch.setattr(device_settings.logger, "exception", lambda m, *a, **k: logged.append(m))
    real = db.read_settings_row

    def locked():
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    monkeypatch.setattr(db, "read_settings_row", locked)
    assert device_settings.current().enabled is False
    assert device_settings.current().enabled is False
    assert device_settings.read() is None
    assert len(logged) == 1
    monkeypatch.setattr(db, "read_settings_row", real)
    # Nothing was cached from the failure: the next read sees what is stored.
    assert device_settings.current().enabled is True


@pytest.mark.parametrize("value", ["True", "true", "1", "False", "0", "local,docker_gateway"])
def test_the_four_old_env_keys_are_ignored(monkeypatch, value):
    for key in FOUR_KEYS:
        monkeypatch.setenv(key, value)
    assert device_settings.current().values() == DEFAULTS
    assert device_auth.device_auth_enabled() is False
    assert device_auth.device_write_enabled() is True
    assert client_ip._header_name() == "X-Real-IP"
    assert client_ip._trust() == (True, False, ())
    store_device_settings(enabled=True, write_enabled=False)
    assert device_auth.device_auth_enabled() is True
    assert device_auth.device_write_enabled() is False


def test_no_code_reads_the_four_old_keys():
    # Only the migration's docstring names them, to say an old .env is ignored.
    allowed = {ROOT / "upgrade" / "migrate_device_auth.py"}
    skip = {".venv", "node_modules", "test", ".git", "__pycache__", "frontend"}
    found = []
    for path in ROOT.rglob("*.py"):
        if skip & set(path.relative_to(ROOT).parts):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(key in text for key in FOUR_KEYS) and path not in allowed:
            found.append(str(path.relative_to(ROOT)))
    assert found == []
    migration = (ROOT / "upgrade" / "migrate_device_auth.py").read_text(encoding="utf-8")
    assert not re.search(r"(getenv|environ)\W+DEVICE_AUTH_", migration)


def test_sample_env_and_the_installers_carry_none_of_them():
    for path in (
        ROOT / ".sample.env",
        ROOT / "install" / "install-docker.sh",
        ROOT / "install" / "install-docker-multi-custom-ssl.sh",
    ):
        assert "DEVICE_AUTH_" not in path.read_text(encoding="utf-8"), path.name


# --- read when used ---------------------------------------------------------------


def test_a_save_here_is_read_at_once():
    assert device_settings.current().enabled is False
    store_device_settings(enabled=True)
    assert device_settings.current().enabled is True
    assert device_auth.device_auth_ready() == (True, None)


def test_a_save_in_another_process_is_seen_by_a_fresh_read_and_after_the_cache_time():
    assert device_settings.current().enabled is False
    db.write_settings_row({**DEFAULTS, "enabled": True})
    # This process's copy still answers, as in the proxy between two sweeps.
    assert device_settings.current().enabled is False
    assert device_auth.device_auth_ready(fresh=True) == (True, None)
    # The fresh read replaced the copy.
    assert device_settings.current().enabled is True
    assert device_settings.CACHE_SECONDS == 30


def test_store_writes_one_row_with_who_and_when():
    stored = device_settings.store(
        {**DEFAULTS, "enabled": True, "trusted_proxies": "local,10.0.0.0/24"}, by="admin"
    )
    assert stored.enabled is True
    assert stored.trusted_proxies == "local,10.0.0.0/24"
    assert stored.updated_by == "admin"
    assert isinstance(stored.updated_at, datetime)
    device_settings.store({**DEFAULTS, "write_enabled": False}, by="admin")
    with db.engine.connect() as conn:
        rows = conn.execute(db.DeviceAuthSettings.__table__.select()).fetchall()
    assert len(rows) == 1
    assert rows[0].id == db.SETTINGS_ROW_ID
    assert rows[0].enabled is False
    assert rows[0].write_enabled is False


# --- validation -------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes, field",
    [
        ({"enabled": "true"}, "enabled"),
        ({"enabled": 1}, "enabled"),
        ({"write_enabled": None}, "write_enabled"),
        ({"mcp": True}, "mcp"),
        ({"trusted_proxies": 5}, "trusted_proxies"),
        ({"trusted_proxies": "   "}, "trusted_proxies"),
        ({"trusted_proxies": ",,"}, "trusted_proxies"),
        ({"trusted_proxies": "local,nginx-box"}, "trusted_proxies"),
        ({"trusted_proxies": "local," + "10.0.0.1," * 60}, "trusted_proxies"),
        ({"client_ip_header": ""}, "client_ip_header"),
        ({"client_ip_header": "X Real IP"}, "client_ip_header"),
        ({"client_ip_header": "X-Real-IP\r\nSet-Cookie: x"}, "client_ip_header"),
        ({"client_ip_header": "X" * 65}, "client_ip_header"),
        ({"client_ip_header": ["X-Real-IP"]}, "client_ip_header"),
    ],
)
def test_what_cannot_be_stored_is_refused_naming_the_setting(changes, field):
    with pytest.raises(device_settings.SettingsError) as refused:
        device_settings.validate(changes)
    assert refused.value.field == field
    assert refused.value.message


@pytest.mark.parametrize("body", [None, [], "enabled", 1])
def test_a_body_that_is_not_an_object_is_refused(body):
    with pytest.raises(device_settings.SettingsError) as refused:
        device_settings.validate(body)
    assert refused.value.field is None


def test_values_are_stored_trimmed():
    assert device_settings.validate(
        {
            "enabled": True,
            "write_enabled": False,
            "trusted_proxies": " local ,  docker_gateway,10.0.0.0/24 ",
            "client_ip_header": "  X-Forwarded-For ",
        }
    ) == {
        "enabled": True,
        "write_enabled": False,
        "trusted_proxies": "local,docker_gateway,10.0.0.0/24",
        "client_ip_header": "X-Forwarded-For",
    }
    assert device_settings.validate({"trusted_proxies": "none"}) == {"trusted_proxies": "none"}
    assert device_settings.validate({}) == {}


# --- change: what the admin page's Save does --------------------------------------


def test_turning_it_on_prepares_it_first_and_writes_the_audit_log(tmp_path, prepared, announced):
    before, after = device_settings.change({"enabled": True}, by="admin")

    assert prepared == ["prepare"]
    assert before.enabled is False
    assert after.enabled is True
    assert device_auth.device_auth_ready() == (True, None)
    [entry] = _events(tmp_path, "settings.changed")
    assert entry["by"] == "admin"
    assert entry["changes"] == {"enabled": [False, True]}
    assert announced == []


def test_turning_it_off_tells_the_live_feed_and_signs_nobody_out(tmp_path, prepared, announced):
    store_device_settings(enabled=True)
    signed_out = []
    original = svc.sign_out_all
    svc.sign_out_all = lambda *a, **k: signed_out.append(a) or 0
    try:
        device_settings.change({"enabled": False}, by="admin")
    finally:
        svc.sign_out_all = original

    assert announced == ["off"]
    assert signed_out == []
    assert prepared == []
    assert device_auth.device_auth_ready() == (False, "turned_off")
    [entry] = _events(tmp_path, "settings.changed")
    assert entry["changes"] == {"enabled": [True, False]}


def test_every_change_is_audited_and_an_unchanged_save_writes_nothing(
    tmp_path, prepared, announced
):
    device_settings.change(
        {"write_enabled": False, "trusted_proxies": "local,docker_gateway"}, by="admin"
    )
    before, after = device_settings.change(
        {"write_enabled": False, "trusted_proxies": "local, docker_gateway"}, by="admin"
    )

    assert before == after
    [entry] = _events(tmp_path, "settings.changed")
    assert entry["changes"] == {
        "write_enabled": [True, False],
        "trusted_proxies": ["local", "local,docker_gateway"],
    }
    assert prepared == []


def test_a_failed_preparation_leaves_it_off(monkeypatch, tmp_path, announced):
    def cannot():
        raise startup.NotPrepared(startup.NOT_PREPARED_FOR_ADMIN)

    monkeypatch.setattr(startup, "prepare", cannot)
    with pytest.raises(startup.NotPrepared):
        device_settings.change({"enabled": True, "write_enabled": False}, by="admin")

    assert device_settings.current().values() == DEFAULTS
    assert _events(tmp_path, "settings.changed") == []


def test_saving_it_on_again_retries_a_preparation_that_failed(prepared):
    store_device_settings(enabled=True)
    device_auth.mark_not_prepared()

    before, after = device_settings.change({"enabled": True}, by="admin")

    assert prepared == ["prepare"]
    assert before == after


# --- the admin routes -------------------------------------------------------------


def _now_iso():
    return datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()


@pytest.fixture
def app(monkeypatch):
    from flask_wtf.csrf import CSRFProtect, generate_csrf

    from blueprints.admin import admin_bp
    from limiter import limiter

    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: True)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    flask_app = Flask(__name__)
    flask_app.secret_key = "test-secret"
    flask_app.config["WTF_CSRF_ENABLED"] = True
    flask_app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(flask_app)
    CSRFProtect(flask_app)
    flask_app.register_blueprint(admin_bp)

    @flask_app.route("/csrf")
    def csrf_token():
        return jsonify({"csrf_token": generate_csrf()})

    return flask_app


def _admin(client):
    with client.session_transaction() as cookie:
        cookie.update(
            {
                "user": "admin",
                "logged_in": True,
                "login_time": _now_iso(),
                "auth_at": _now_iso(),
                "broker": "zerodha",
                "password_verified_at": datetime.now(UTC).isoformat(),
            }
        )


def _put(client, body, *, csrf=True):
    headers = {}
    if csrf:
        headers["X-CSRFToken"] = client.get("/csrf").get_json()["csrf_token"]
    return client.put("/admin/api/device-sign-in", json=body, headers=headers)


def test_the_page_reads_it_off_with_the_defaults(app):
    client = app.test_client()
    _admin(client)

    resp = client.get("/admin/api/device-sign-in")

    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    body = resp.get_json()
    assert body["status"] == "success"
    assert body["settings"] == DEFAULTS
    assert body["defaults"] == DEFAULTS
    assert body["state"]["ready"] is False
    assert body["state"]["reason"] == "turned_off"
    assert body["state"]["active_devices"] == 0
    assert body["state"]["pepper_ok"] is True
    assert body["state"]["preparation_failed"] is False
    assert body["state"]["docker_gateway_untrusted"] is None
    assert body["state"]["docker_trusted"] == "local,docker_gateway"
    assert body["updated_at"] is None


def test_the_page_turns_it_on_without_a_restart(app, tmp_path, prepared):
    client = app.test_client()
    _admin(client)

    resp = _put(client, {"enabled": True, "client_ip_header": "X-Forwarded-For"})

    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["changed"] == ["enabled", "client_ip_header"]
    assert body["settings"]["enabled"] is True
    assert body["state"] == {**body["state"], "ready": True, "reason": None}
    assert body["updated_by"] == "admin"
    assert device_auth.device_auth_ready() == (True, None)
    assert client_ip._header_name() == "X-Forwarded-For"
    [entry] = _events(tmp_path, "settings.changed")
    assert entry["by"] == "admin"
    assert client.get("/admin/api/device-sign-in").get_json()["settings"]["enabled"] is True


def test_the_page_needs_a_signed_in_session(app):
    client = app.test_client()

    read = client.get("/admin/api/device-sign-in", headers={"Accept": "application/json"})
    write = client.put(
        "/admin/api/device-sign-in",
        json={"enabled": True},
        headers={"Accept": "application/json"},
    )

    assert read.status_code in (401, 302)
    assert write.status_code in (400, 401, 302)
    assert b"device_sign_in" not in read.data
    assert device_settings.current().enabled is False


def test_a_save_needs_the_csrf_token(app, tmp_path, prepared):
    client = app.test_client()
    _admin(client)

    resp = _put(client, {"enabled": True}, csrf=False)

    assert resp.status_code == 400
    assert b"CSRF" in resp.data
    assert device_settings.current().enabled is False
    assert prepared == []
    assert _events(tmp_path, "settings.changed") == []


def test_a_value_that_cannot_be_stored_is_answered_with_its_field(app, tmp_path):
    client = app.test_client()
    _admin(client)

    resp = _put(client, {"trusted_proxies": "local,nginx-box"})

    assert resp.status_code == 400
    body = resp.get_json()
    assert body["field"] == "trusted_proxies"
    assert "nginx-box" in body["message"]
    assert device_settings.current().values() == DEFAULTS
    assert _put(client, ["enabled"]).status_code == 400


def test_a_failed_preparation_is_answered_and_leaves_it_off(app, monkeypatch):
    def cannot():
        raise startup.NotPrepared(startup.NOT_PREPARED_FOR_ADMIN)

    monkeypatch.setattr(startup, "prepare", cannot)
    client = app.test_client()
    _admin(client)

    resp = _put(client, {"enabled": True})

    assert resp.status_code == 500
    assert resp.get_json()["message"] == startup.NOT_PREPARED_FOR_ADMIN
    assert device_settings.current().enabled is False


def test_turning_it_off_on_the_page_closes_the_live_feed(app, prepared, announced):
    store_device_settings(enabled=True)
    client = app.test_client()
    _admin(client)

    resp = _put(client, {"enabled": False})

    assert resp.status_code == 200
    assert resp.get_json()["state"]["reason"] == "turned_off"
    assert announced == ["off"]


def test_the_page_names_an_untrusted_container_gateway(app, monkeypatch):
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: "172.17.0.1")
    client = app.test_client()
    _admin(client)

    assert (
        client.get("/admin/api/device-sign-in").get_json()["state"]["docker_gateway_untrusted"]
        == "172.17.0.1"
    )
    store_device_settings(trusted_proxies="local,docker_gateway")
    assert (
        client.get("/admin/api/device-sign-in").get_json()["state"]["docker_gateway_untrusted"]
        is None
    )


def test_the_react_page_is_served_and_the_api_routes_are_the_admin_blueprints():
    from blueprints.admin import admin_bp
    from blueprints.react_app import react_bp

    app = Flask(__name__)
    app.register_blueprint(react_bp)
    app.register_blueprint(admin_bp)
    adapter = app.url_map.bind("localhost")
    assert adapter.match("/admin/device-sign-in")[0] == "react.react_admin_device_sign_in"
    assert adapter.match("/admin/api/device-sign-in", method="GET")[0] == (
        "admin_bp.api_device_sign_in_get"
    )
    assert adapter.match("/admin/api/device-sign-in", method="PUT")[0] == (
        "admin_bp.api_device_sign_in_put"
    )
