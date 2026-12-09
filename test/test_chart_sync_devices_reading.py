"""Whether a device reads this trader's charts: ``chart_sync_service.devices_reading``.

True when any live device grant of the user (not signed out, within its
lifetime) holds ``read:charts``, read through device sign-in's own grant
readers. The list of the user's devices holding Charts is trusted for 30
seconds; each one is then checked through device sign-in's live grant, whose
cache every sign-out invalidates at once, so a signed-out device stops counting
immediately. The web shows chart sync's notices and "Send this browser's charts
to your devices" only while it is true, from the summary and every save reply.

Design: docs/prd/chart-sync.md, "Deferred until device sign-in merges" (D3);
chart-sync-plan.md, task D3.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import pytz
from flask import Flask
from sqlalchemy.orm import scoped_session, sessionmaker

import database.alert_channels_db as alert_channels_db
import database.auth_db as auth_db
import database.broker_keys_db as broker_keys_db
import database.telegram_db as telegram_db
import utils.session as session_utils
from database.engine_factory import create_db_engine
from services import device_auth_service as svc
from test.test_device_auth_db import store_device_settings
from test.test_device_auth_guard import device_env, device_token  # noqa: F401
from test.test_device_auth_tokens import oauth_store  # noqa: F401

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "chart_sync"
USER = "trader"
LAN_DEVICE = "192.168.1.23"
LAN_BROWSER = "192.168.1.40"


@pytest.fixture(autouse=True)
def _env(device_env):  # noqa: F811
    return device_env


@pytest.fixture(autouse=True)
def service():
    from services import chart_sync_service

    chart_sync_service._reading_devices.clear()
    chart_sync_service._devices_reading_log.clear()
    yield chart_sync_service
    chart_sync_service._reading_devices.clear()
    chart_sync_service._devices_reading_log.clear()


def _signed_in(scopes, user=USER):
    """A device of ``user`` signed in with ``scopes``: (device id, refresh token)."""
    start = svc.start_authorization(
        client_id="openalgo-mobile",
        scope=None,
        device_name="Pixel 8",
        ip=LAN_DEVICE,
        host="192.168.1.20:5000",
        user_agent="test",
    )
    assert svc.approve_request(
        user_code=start.user_code,
        scopes=list(scopes),
        typed_code=None,
        user=user,
        ip=LAN_BROWSER,
        password_fresh=True,
    ) == {"ok": True}
    body = svc.poll(device_code=start.device_code, client_id="openalgo-mobile", ip=LAN_DEVICE)
    return body["device_id"], body["refresh_token"]


# --- the answer ------------------------------------------------------------------


def test_no_device_is_false(service):
    assert service.devices_reading(USER) is False


def test_a_device_without_charts_is_false(service):
    _signed_in(("read:market", "read:account"))
    assert service.devices_reading(USER) is False


def test_a_device_with_charts_is_true(service):
    _signed_in(("read:market", "read:charts"))
    assert service.devices_reading(USER) is True


def test_another_accounts_device_does_not_count(service):
    _signed_in(("read:charts",), user="someone-else")
    assert service.devices_reading(USER) is False
    assert service.devices_reading("someone-else") is True


def test_after_its_sign_out_it_is_false_at_once(service):
    device_id, _ = _signed_in(("read:charts",))
    assert service.devices_reading(USER) is True

    assert svc.sign_out(device_id, reason="test")

    assert service.devices_reading(USER) is False


def test_after_signing_every_device_out_it_is_false_at_once(service):
    _signed_in(("read:charts",))
    _signed_in(("read:market", "read:charts"))
    assert service.devices_reading(USER) is True

    assert svc.sign_out_all(USER, reason="password_changed") == 2

    assert service.devices_reading(USER) is False


def test_one_device_signed_out_of_two_leaves_it_true(service):
    first, _ = _signed_in(("read:charts",))
    _signed_in(("read:charts",))
    assert svc.sign_out(first, reason="test")
    assert service.devices_reading(USER) is True


def test_a_refresh_that_drops_charts_is_false_at_once(service):
    _device_id, refresh_token = _signed_in(("read:market", "read:charts"))
    assert service.devices_reading(USER) is True

    svc.refresh(
        refresh_token=refresh_token, client_id="openalgo-mobile", scope="read:market", ip=LAN_DEVICE
    )

    assert service.devices_reading(USER) is False


def test_a_lapsed_device_is_false(service, monkeypatch):
    _signed_in(("read:charts",))
    assert service.devices_reading(USER) is True
    later = datetime.utcnow() + timedelta(days=31)

    monkeypatch.setattr(svc, "_utcnow", lambda: later)

    assert service.devices_reading(USER) is False


def test_device_sign_in_off_is_false_without_a_read(service, monkeypatch):
    _signed_in(("read:charts",))
    store_device_settings(enabled=False)
    monkeypatch.setattr(
        svc, "list_devices", lambda *a, **k: pytest.fail("devices were read with sign-in off")
    )

    assert service.devices_reading(USER) is False


def test_a_failed_read_is_false_and_logged_once(service, monkeypatch):
    logged: list[str] = []
    monkeypatch.setattr(service.logger, "exception", lambda message, *a: logged.append(message))

    def broken(username):
        raise RuntimeError("device tables locked")

    monkeypatch.setattr(svc, "list_devices", broken)

    assert service.devices_reading(USER) is False
    assert service.devices_reading(USER) is False
    assert len(logged) == 1
    assert "device tables locked" not in logged[0]


def test_no_device_tables_yet_is_false_and_quiet(service, monkeypatch):
    from sqlalchemy.exc import OperationalError

    logged: list[str] = []
    monkeypatch.setattr(service.logger, "exception", lambda message, *a: logged.append(message))

    def missing(username):
        raise OperationalError("SELECT ...", {}, Exception("no such table: device_grants"))

    monkeypatch.setattr(svc, "list_devices", missing)

    assert service.devices_reading(USER) is False
    assert logged == []


# --- the cost ----------------------------------------------------------------------


def test_the_devices_are_read_once_per_30_seconds(service, monkeypatch):
    _signed_in(("read:charts",))
    real = svc.list_devices
    reads: list[str] = []

    def counted(username):
        reads.append(username)
        return real(username)

    monkeypatch.setattr(svc, "list_devices", counted)

    assert [service.devices_reading(USER) for _ in range(5)] == [True] * 5
    assert reads == [USER]
    assert service.DEVICES_READING_SECONDS == 30
    assert service._reading_devices.ttl == 30


# --- the web sees it ---------------------------------------------------------------


@pytest.fixture
def store(tmp_path, monkeypatch):
    from database import chart_sync_db
    from services import chart_sync_service

    engine = create_db_engine(f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(chart_sync_db, "engine", engine)
    monkeypatch.setattr(chart_sync_db, "db_session", session)
    chart_sync_service._unavailable_log.clear()
    chart_sync_db.init_db()
    for module in (auth_db, broker_keys_db, telegram_db, alert_channels_db):
        monkeypatch.setattr(module, "engine", engine)
    auth_db.ApiKeys.__table__.create(engine)
    auth_db.Auth.__table__.create(engine)
    broker_keys_db.BrokerKey.__table__.create(engine)
    telegram_db.BotConfig.__table__.create(engine)
    alert_channels_db.AlertChannelRow.__table__.create(engine)
    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: True)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    yield chart_sync_db
    session.remove()
    engine.dispose()


def _browser():
    from blueprints.chart_sync import chart_sync_bp
    from limiter import limiter

    app = Flask(__name__)
    app.secret_key = "devices-reading-tests"
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(chart_sync_bp)
    client = app.test_client()
    stamp = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    with client.session_transaction() as cookie:
        cookie.update({"user": USER, "logged_in": True, "login_time": stamp, "auth_at": stamp})
    return client


def _put(client):
    body = (FIXTURES / "put_first_run.json").read_bytes()
    return client.put(
        "/chart-sync/api/state", data=body, headers={"Content-Type": "application/json"}
    )


def _summary(client):
    return client.get("/chart-sync/api/summary", headers={"Accept": "application/json"})


def test_the_summary_and_the_save_reply_carry_it(store, service):
    client = _browser()
    assert _summary(client).get_json()["data"]["devices_reading"] is False

    device_id, _ = _signed_in(("read:market", "read:charts"))
    service._reading_devices.clear()  # past the 30 seconds

    saved = _put(client)
    assert saved.status_code == 200, saved.get_json()
    assert saved.get_json()["data"]["devices_reading"] is True
    assert _summary(client).get_json()["data"]["devices_reading"] is True

    assert svc.sign_out(device_id, reason="test")

    assert _summary(client).get_json()["data"]["devices_reading"] is False
    again = json.loads(_put(client).get_data())
    assert again["data"]["devices_reading"] is False
