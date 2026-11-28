# Fixtures shared with other test files are imported and then named as parameters.
# ruff: noqa: F401, F811
"""A password change or reset signs every device out; a logout does not.

Design: docs/prd/device-auth.md, "Revocation": a password change or reset on
the web signs every device out (``password_changed``), and so does
``upgrade/reset_admin_password.py``, written straight to the database because
it runs outside OpenAlgo (M-6). A logout, a broker logout, the daily 03:00
logout and regenerating the API key have no effect on devices
("Independence from the daily 03:00 logout"). Rotating the pepper signs every
device out because no stored digest matches any more, and
``upgrade/rotate_pepper.py`` says so ("Keyed digests and key trust").

The emailed reset link only opens the password form; the password, and with
it the sign-out, is stored by the reset form's last step, as for the
authenticator path.
"""

from __future__ import annotations

import ast
import json
import os
import sys
import threading
from contextlib import contextmanager
from datetime import datetime as real_datetime
from pathlib import Path

import flask
import pytest
import pytz
from flask import Flask
from sqlalchemy import event
from sqlalchemy.orm import scoped_session, sessionmaker

import blueprints.auth as auth_module
import database.auth_db as auth_db
import database.user_db as user_db
import extensions
import utils.session as session_utils
from database import device_auth_db as db
from database.engine_factory import create_db_engine
from limiter import limiter
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db
from test.test_device_auth_grants import approved_request, signed_in_device
from test.test_device_auth_tokens import oauth_store
from test.test_password_reset_grants import (
    EMAIL,
    FIRST,
    _approve_by_totp,
    _password_is,
    _set_password,
    site,
    users,
)
from utils import jsonl_audit, oauth_keys
from utils.device_auth import audit, client_ip
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

REPO_ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = "Original-Passw0rd!"
THIRD = "Third-Passw0rd!z"
LAN_DEVICE = "192.168.1.23"
LAN_BROWSER = "192.168.1.40"
IST = pytz.timezone("Asia/Kolkata")


@pytest.fixture
def published(monkeypatch):
    sent = []
    monkeypatch.setattr(
        svc, "publish_device_revoked", lambda gid, user: sent.append((gid, user)) or True
    )
    return sent


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, published, oauth_store):
    for key in ("DEVICE_AUTH_ENABLED", "DEVICE_AUTH_WRITE_ENABLED", "DEVICE_AUTH_TRUSTED_PROXIES"):
        monkeypatch.delenv(key, raising=False)
    # The limiter is one instance for the process: once any earlier test has
    # initialised it, these reset requests count toward its 15 an hour.
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(tmp_path / "audit.jsonl"))
    svc._reset_caches_for_tests()
    engine, session = bind_device_db(monkeypatch, tmp_path)
    oauth_keys.ensure_signing_key()
    yield
    svc._reset_caches_for_tests()
    session.remove()
    engine.dispose()


# --- helpers ---------------------------------------------------------------------


def _devices():
    """A phone and a TV, both signed in as the trader."""
    return [signed_in_device(), signed_in_device(client_id="openalgo-tv")]


def _grant(public_id):
    db.db_session.expire_all()
    try:
        return db.db_session.query(db.DeviceGrant).filter_by(public_id=public_id).one()
    finally:
        db.db_session.rollback()


def _live_tokens():
    try:
        return (
            db.db_session.query(db.DeviceRefreshToken)
            .filter(db.DeviceRefreshToken.revoked_at.is_(None))
            .count()
        )
    finally:
        db.db_session.rollback()


def _refresh(device):
    return svc.refresh(
        refresh_token=device["refresh_token"],
        client_id=device["_client"],
        scope=None,
        ip=LAN_DEVICE,
    )


def _signed_out(device, reason="password_changed"):
    """The device is signed out in the database, in the cache and for a refresh."""
    assert _grant(device["device_id"]).revoke_reason == reason
    assert svc.live_grant(device["device_id"]) is None
    with pytest.raises(svc.DeviceFlowError) as refused:
        _refresh(device)
    assert refused.value.error == "invalid_grant"


def _stored_password_is(users, password):
    """Read on a connection of its own, leaving the request's session alone."""
    session = sessionmaker(bind=users.engine)()
    try:
        return session.query(user_db.User).filter_by(email=EMAIL).one().check_password(password)
    finally:
        session.close()


def _device_rows():
    with db.engine.connect() as conn:
        return {
            table.name: [tuple(row) for row in conn.execute(table.select().order_by(table.c.id))]
            for table in db.TABLES
        }


@contextmanager
def _device_statements():
    """Every statement sent to the device tables' database meanwhile."""
    seen = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(db.engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(db.engine, "before_cursor_execute", record)


def _still_signed_in(devices, action):
    """Run ``action``; it must not read or write the device tables, and every device stays."""
    before = _device_rows()
    with _device_statements() as statements:
        action()
    assert statements == []
    assert _device_rows() == before
    svc._reset_caches_for_tests()
    for device in devices:
        assert svc.live_grant(device["device_id"]) is not None
        assert _refresh(device)["refresh_token"] != device["refresh_token"]


@pytest.fixture
def devices():
    found = _devices()
    for device, client in zip(found, ("openalgo-mobile", "openalgo-tv"), strict=True):
        device["_client"] = client
    return found


@pytest.fixture
def signed_in_browser(monkeypatch):
    """A browser signed in with a broker login: the session checks admit it."""
    monkeypatch.setattr(session_utils, "is_session_valid", lambda: True)

    def sign_in(client):
        with client.session_transaction() as cookie:
            cookie["user"] = "trader"
            cookie["logged_in"] = True
            cookie["broker"] = "zerodha"
            cookie["login_time"] = real_datetime.now(IST).isoformat()

    return sign_in


# --- every way a password is stored ---------------------------------------------------


def _reset_by_authenticator(site, sign_in, password=FIRST):
    client = site.app.test_client()
    return _set_password(client, _approve_by_totp(client), password)


def _reset_by_emailed_link(site, sign_in, password=FIRST):
    client = site.app.test_client()
    response = client.post("/auth/reset-password", json={"step": "select_email", "email": EMAIL})
    assert response.status_code == 200, response.get_json()
    token = site.sent[-1].rsplit("/", 1)[-1]
    landing = client.get(f"/auth/reset-password-email/{token}")
    assert "verified=true" in landing.headers["Location"]
    return _set_password(client, token, password)


def _change_on_profile(site, sign_in, password=FIRST, current=ORIGINAL):
    client = site.app.test_client()
    sign_in(client)
    return client.post(
        "/auth/change",
        json={"old_password": current, "new_password": password, "confirm_password": password},
    )


def _change_from_the_app(site, sign_in, password=FIRST, current=ORIGINAL):
    client = site.app.test_client()
    sign_in(client)
    return client.post(
        "/auth/change-password",
        data={"old_password": current, "new_password": password, "confirm_password": password},
    )


WAYS = pytest.mark.parametrize(
    "store_password",
    [_reset_by_authenticator, _reset_by_emailed_link, _change_on_profile, _change_from_the_app],
    ids=[
        "reset by authenticator",
        "reset by emailed link",
        "/auth/change",
        "/auth/change-password",
    ],
)


@WAYS
def test_storing_a_new_password_signs_every_device_out(
    store_password,
    site,
    signed_in_browser,
    devices,
    published,
):
    published.clear()
    response = store_password(site, signed_in_browser)
    assert response.status_code == 200, response.get_json()
    assert _password_is(site.users, FIRST)
    for device in devices:
        _signed_out(device)
    assert _live_tokens() == 0
    assert {gid for gid, _ in published} == {d["device_id"] for d in devices}


@WAYS
def test_devices_are_signed_out_only_after_the_password_is_stored(
    store_password,
    site,
    signed_in_browser,
    devices,
    monkeypatch,
):
    seen = []
    real = svc.sign_out_all

    def sign_out_all(username, *, reason, replace_signing_key=False):
        seen.append((username, reason, _stored_password_is(site.users, FIRST)))
        return real(username, reason=reason, replace_signing_key=replace_signing_key)

    monkeypatch.setattr(svc, "sign_out_all", sign_out_all)
    assert store_password(site, signed_in_browser).status_code == 200
    assert seen == [("trader", "password_changed", True)]


@WAYS
def test_a_sign_out_that_fails_still_completes_the_password_change(
    store_password,
    site,
    signed_in_browser,
    devices,
    monkeypatch,
):
    logged = []

    def broken(username, *, reason, replace_signing_key=False):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(svc, "sign_out_all", broken)
    monkeypatch.setattr(auth_module.logger, "exception", lambda msg, *a, **k: logged.append(msg))
    response = store_password(site, signed_in_browser)
    assert response.status_code == 200, response.get_json()
    assert response.get_json()["status"] == "success"
    assert _password_is(site.users, FIRST)
    about_devices = [message for message in logged if "device" in message.lower()]
    assert len(about_devices) == 1
    assert "Connected devices" in about_devices[0]


def _request_row(start):
    db.db_session.expire_all()
    try:
        return (
            db.db_session.query(db.DeviceAuthorization)
            .filter(
                db.DeviceAuthorization.device_code_digest == svc.codes.digest(start.device_code)
            )
            .one()
        )
    finally:
        db.db_session.rollback()


def _poll(start, client_id="openalgo-mobile"):
    return svc.poll(device_code=start.device_code, client_id=client_id, ip=LAN_DEVICE)


def _grant_count():
    try:
        return db.db_session.query(db.DeviceGrant).count()
    finally:
        db.db_session.rollback()


def _waiting_request():
    """A TV's sign-in request nobody has approved yet."""
    return svc.start_authorization(
        client_id="openalgo-tv",
        scope=None,
        device_name="Living room TV",
        ip=LAN_DEVICE,
        host="192.168.1.20:5000",
        user_agent="test",
    )


def _approve(start):
    """The trader approves ``start`` from a browser on the same network."""
    return svc.approve_request(
        user_code=start.user_code,
        scopes=["read:market"],
        typed_code=None,
        user="trader",
        ip=LAN_BROWSER,
        password_fresh=True,
    )


def _refused_by(start, reason, client_id="openalgo-mobile"):
    """The request is denied with ``reason`` and its device is told so."""
    row = _request_row(start)
    assert (row.status, row.deny_reason) == (db.STATUS_DENIED, reason)
    with pytest.raises(svc.DeviceFlowError) as refused:
        _poll(start, client_id)
    assert refused.value.error == "access_denied"


@WAYS
def test_a_request_not_yet_collected_is_refused_after_the_change(
    store_password,
    site,
    signed_in_browser,
):
    """Approved before the change, its device would otherwise sign in after it.

    One still waiting is refused too: an approval already past its session
    checks when the change lands could otherwise approve it afterwards.
    """
    approved = approved_request()
    waiting = _waiting_request()
    assert store_password(site, signed_in_browser).status_code == 200

    _refused_by(approved, "password_changed")
    _refused_by(waiting, "password_changed", client_id="openalgo-tv")
    assert _request_row(waiting).decided_at is not None
    assert _approve(waiting) == {"ok": False, "reason": "gone"}
    assert _grant_count() == 0


def test_an_approval_landing_after_the_sign_out_read_the_requests_is_refused(published):
    """The approval passed its session checks before the change; its claim lands
    after the sign-out has read the requests and before it writes."""
    start = svc.start_authorization(
        client_id="openalgo-mobile",
        scope=None,
        device_name="Pixel 8",
        ip=LAN_DEVICE,
        host="192.168.1.20:5000",
        user_agent="test",
    )
    approvals = []
    fired = threading.Event()
    password_change = threading.current_thread()

    def trader_approves():
        try:
            approvals.append(_approve(start))
        finally:
            db.db_session.remove()

    def approval_lands_after_the_read(conn, cursor, statement, parameters, context, executemany):
        if fired.is_set() or threading.current_thread() is not password_change:
            return
        sql = statement.lstrip().upper()
        if sql.startswith("SELECT") and "DEVICE_AUTHORIZATIONS" in sql:
            fired.set()
            # A thread of its own, so the approval has a database session of
            # its own, as in production.
            worker = threading.Thread(target=trader_approves)
            worker.start()
            worker.join(10)

    event.listen(db.engine, "after_cursor_execute", approval_lands_after_the_read)
    try:
        auth_module._sign_out_devices("trader")
    finally:
        event.remove(db.engine, "after_cursor_execute", approval_lands_after_the_read)

    assert fired.is_set()
    # The approval's claim landed, between the sign-out's read and its write.
    assert approvals == [{"ok": True}]
    _refused_by(start, "password_changed")
    assert _grant_count() == 0
    assert published == []


def _change_on_the_web(request):
    return lambda: auth_module._sign_out_devices("trader")


def _reset_by_the_admin_script(request):
    return request.getfixturevalue("admin_reset").sign_out_every_device


@pytest.mark.parametrize(
    "password_change",
    [_change_on_the_web, _reset_by_the_admin_script],
    ids=["on the web", "by reset_admin_password.py"],
)
def test_a_password_change_landing_at_the_approval_claim_refuses_it(password_change, request):
    """The change runs, on a thread of its own, just before the approval's claim writes."""
    start = _waiting_request()
    change = password_change(request)
    changed = []
    fired = threading.Event()
    approver = threading.current_thread()

    def password_changes():
        try:
            changed.append(change())
        finally:
            db.db_session.remove()

    def change_lands_at_the_claim(conn, cursor, statement, parameters, context, executemany):
        if fired.is_set() or threading.current_thread() is not approver:
            return
        sql = statement.lstrip().upper()
        if sql.startswith("UPDATE") and "DEVICE_AUTHORIZATIONS" in sql:
            fired.set()
            worker = threading.Thread(target=password_changes)
            worker.start()
            worker.join(10)

    event.listen(db.engine, "before_cursor_execute", change_lands_at_the_claim)
    try:
        approved = _approve(start)
    finally:
        event.remove(db.engine, "before_cursor_execute", change_lands_at_the_claim)

    assert fired.is_set()
    assert changed in ([None], [0])
    assert approved == {"ok": False, "reason": "gone"}
    _refused_by(start, "password_changed", client_id="openalgo-tv")
    assert _grant_count() == 0


def test_a_device_signing_in_as_the_password_changes_is_signed_out(published):
    """The device's sign-in lands at the sign-out's first write: its new device is signed out."""
    earlier = signed_in_device(client_id="openalgo-tv")
    earlier["_client"] = "openalgo-tv"
    approved = approved_request()
    published.clear()
    signed_in = []
    fired = threading.Event()
    password_change = threading.current_thread()

    def device_signs_in():
        try:
            signed_in.append(_poll(approved))
        finally:
            db.db_session.remove()

    def device_polls_first(conn, cursor, statement, parameters, context, executemany):
        if fired.is_set() or threading.current_thread() is not password_change:
            return
        if statement.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE")):
            fired.set()
            # A thread of its own, so the device's request has a database
            # session of its own, as in production.
            worker = threading.Thread(target=device_signs_in)
            worker.start()
            worker.join(10)

    event.listen(db.engine, "before_cursor_execute", device_polls_first)
    try:
        auth_module._sign_out_devices("trader")
    finally:
        event.remove(db.engine, "before_cursor_execute", device_polls_first)

    assert fired.is_set()
    assert len(signed_in) == 1
    device = signed_in[0]
    device["_client"] = "openalgo-mobile"
    for each in (earlier, device):
        _signed_out(each)
    assert _live_tokens() == 0
    assert {gid for gid, _ in published} == {earlier["device_id"], device["device_id"]}


def test_a_password_change_landing_as_the_device_signs_in_refuses_it(monkeypatch):
    """The change lands at the device's own claim of its approved request."""
    approved = approved_request()
    real_claim = db.claim_in
    changed = []

    def password_changes_first(session, model, row_id, *, where, values):
        if model is db.DeviceAuthorization and values.get("status") == db.STATUS_CONSUMED:
            changed.append(auth_module._sign_out_devices("trader"))
        return real_claim(session, model, row_id, where=where, values=values)

    monkeypatch.setattr(db, "claim_in", password_changes_first)
    with pytest.raises(svc.DeviceFlowError) as refused:
        _poll(approved)
    assert changed == [None]
    assert refused.value.error == "invalid_grant"
    assert _grant_count() == 0


def test_signing_out_every_device_refuses_every_request_not_yet_collected(published, tmp_path):
    """Connected devices' "Sign out all devices" calls the same sign-out.

    A request already decided keeps its outcome: a collected one stays
    collected, one the trader denied keeps the trader's reason.
    """
    collected = approved_request()
    _poll(collected)
    turned_down = _waiting_request()
    assert svc.deny_request(user_code=turned_down.user_code, username="trader", ip=LAN_BROWSER)
    approved = approved_request()
    approved_at = _request_row(approved).decided_at
    waiting = _waiting_request()

    assert svc.sign_out_all("trader", reason="signed_out") == 1

    _refused_by(approved, "signed_out")
    _refused_by(waiting, "signed_out", client_id="openalgo-tv")
    # When it was approved is kept; the waiting one is decided now.
    assert _request_row(approved).decided_at == approved_at
    assert isinstance(_request_row(waiting).decided_at, real_datetime)
    assert _request_row(collected).status == db.STATUS_CONSUMED
    row = _request_row(turned_down)
    assert (row.status, row.deny_reason) == (db.STATUS_DENIED, "trader")
    events = [
        json.loads(line)
        for line in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    denied = [e for e in events if e["event"] == "request.denied" and e["reason"] == "signed_out"]
    assert sorted(e["request_id"] for e in denied) == sorted(
        _request_row(each).id for each in (approved, waiting)
    )


def test_another_accounts_approved_request_is_left_alone():
    approved = approved_request()
    assert svc.sign_out_all("someone-else", reason="password_changed") == 0
    assert _poll(approved)["access_token"]


def test_opening_the_emailed_link_alone_signs_no_device_out(site, devices):
    client = site.app.test_client()
    assert (
        client.post(
            "/auth/reset-password", json={"step": "select_email", "email": EMAIL}
        ).status_code
        == 200
    )
    token = site.sent[-1].rsplit("/", 1)[-1]
    _still_signed_in(devices, lambda: client.get(f"/auth/reset-password-email/{token}"))
    assert not _password_is(site.users, FIRST)


@pytest.mark.parametrize("change", [_change_on_profile, _change_from_the_app])
def test_a_refused_change_signs_no_device_out(change, site, signed_in_browser, devices):
    response = change(site, signed_in_browser, current="Not-The-Passw0rd!")
    assert response.status_code == 400
    assert not _password_is(site.users, FIRST)
    svc._reset_caches_for_tests()
    for device in devices:
        assert svc.live_grant(device["device_id"]) is not None


def test_a_reset_with_a_wrong_token_signs_no_device_out(site, devices):
    client = site.app.test_client()
    _approve_by_totp(client)
    assert _set_password(client, "not-the-token", FIRST).status_code == 400
    svc._reset_caches_for_tests()
    for device in devices:
        assert svc.live_grant(device["device_id"]) is not None


def test_devices_are_signed_out_while_device_sign_in_is_turned_off(
    site,
    signed_in_browser,
    devices,
    monkeypatch,
):
    """A grant is kept while the switch is off and works again when it is turned back on."""
    monkeypatch.setenv("DEVICE_AUTH_ENABLED", "false")
    assert _change_on_profile(site, signed_in_browser).status_code == 200
    for device in devices:
        assert _grant(device["device_id"]).revoke_reason == "password_changed"


def test_an_install_without_the_device_tables_changes_the_password_quietly(
    site,
    signed_in_browser,
    monkeypatch,
    tmp_path,
):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'no-devices.db'}")
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(
        db,
        "db_session",
        scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine)),
    )
    logged = []
    monkeypatch.setattr(auth_module.logger, "exception", lambda msg, *a, **k: logged.append(msg))
    assert _change_on_profile(site, signed_in_browser).status_code == 200
    assert _password_is(site.users, FIRST)
    assert logged == []
    engine.dispose()


# --- what does not sign a device out ----------------------------------------------------


@pytest.fixture
def broker_teardown(monkeypatch):
    """The broker-session teardown's side effects, recorded instead of performed."""
    revoked = []
    monkeypatch.setattr(
        auth_module,
        "upsert_auth",
        lambda name, *args, **kwargs: revoked.append((name, kwargs.get("revoke"))) or 1,
    )
    monkeypatch.setattr(auth_db, "clear_user_sessions", lambda username: None)
    monkeypatch.setattr(auth_db, "revoke_all_sessions", lambda username: None)
    monkeypatch.setattr(auth_db, "revoke_pre_broker_sessions", lambda username: None)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_module.socketio, "emit", lambda *args, **kwargs: None)
    monkeypatch.setattr("database.master_contract_cache_hook.clear_cache_on_logout", lambda: None)
    return revoked


def _auth_app():
    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(auth_module.auth_bp)
    return app


@pytest.mark.parametrize("with_broker", [False, True], ids=["sign-in only", "broker logout"])
def test_logging_out_leaves_every_device_signed_in(with_broker, devices, broker_teardown):
    client = _auth_app().test_client()
    with client.session_transaction() as cookie:
        cookie["user"] = "trader"
        if with_broker:
            cookie["logged_in"] = True
            cookie["broker"] = "zerodha"

    def log_out():
        assert client.post("/auth/logout").status_code == 200

    _still_signed_in(devices, log_out)
    assert broker_teardown == ([("trader", True)] if with_broker else [])


def test_ending_the_broker_session_for_new_keys_leaves_every_device_signed_in(
    devices, broker_teardown
):
    """Broker Configuration's sign-out after new keys for the logged-in broker."""
    app = _auth_app()

    def end_it():
        with app.test_request_context("/"):
            flask.session.update(user="trader", logged_in=True, broker="zerodha")
            auth_module.end_broker_session_keeping_this_browser("trader", "Keys changed.")

    _still_signed_in(devices, end_it)
    assert broker_teardown == [("trader", True)]


def test_a_switch_to_another_broker_leaves_every_device_signed_in(devices, broker_teardown):
    after = []
    _still_signed_in(
        devices,
        lambda: auth_module.end_broker_session_for_switch("trader", "zerodha", "dhan", after),
    )
    assert len(after) == 1


def test_regenerating_the_api_key_leaves_every_device_signed_in(
    devices, signed_in_browser, monkeypatch
):
    from blueprints import apikey

    stored = []
    monkeypatch.setattr(apikey, "upsert_api_key", lambda user, key: stored.append(user) or 7)
    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(apikey.api_key_bp)
    client = app.test_client()
    signed_in_browser(client)

    def regenerate():
        response = client.post("/apikey", json={"user_id": "trader"})
        assert response.status_code == 200, response.get_json()
        assert response.get_json()["api_key"]

    _still_signed_in(devices, regenerate)
    assert stored == ["trader"]


# --- the daily 03:00 logout -------------------------------------------------------------


def _ist(*args) -> real_datetime:
    return IST.localize(real_datetime(*args))


def _check_session_expiry():
    """app.py's own ``check_session_expiry`` hook, read from the file rather than imported.

    Importing app.py builds the whole application; the hook is a closure in
    ``create_app``, so its source is compiled on its own with the two names it
    reads from app.py's module (``session`` and ``logger``).
    """
    tree = ast.parse((REPO_ROOT / "app.py").read_text(encoding="utf-8"), filename="app.py")
    factory = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "create_app"
    )
    hook = next(
        node
        for node in ast.walk(factory)
        if isinstance(node, ast.FunctionDef) and node.name == "check_session_expiry"
    )
    hook.decorator_list = []
    namespace = {"session": flask.session, "logger": get_logger("app")}
    exec(compile(ast.Module(body=[hook], type_ignores=[]), "app.py", "exec"), namespace)
    return namespace["check_session_expiry"]


@pytest.fixture
def frozen_ist(monkeypatch):
    """Set the IST wall clock utils.session reads (test_websocket_session_expiry's pattern)."""

    def set_to(moment: real_datetime) -> None:
        class Frozen(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        monkeypatch.setattr(session_utils, "datetime", Frozen)

    return set_to


def test_the_daily_logout_never_touches_the_device_tables(devices, frozen_ist, monkeypatch):
    """A browser session from 02:50 IST is logged out by a page request at 03:05 IST."""
    monkeypatch.setenv("DISABLE_SESSION_EXPIRY", "false")
    monkeypatch.delenv("SESSION_EXPIRY_TIME", raising=False)
    monkeypatch.setattr("utils.broker_keys.logged_in_broker", lambda: "zerodha")
    monkeypatch.setattr(session_utils, "_has_fresher_session", lambda *args, **kwargs: False)
    revoked = []
    monkeypatch.setattr(
        auth_db, "upsert_auth", lambda name, *a, **k: revoked.append((name, k.get("revoke"))) or 1
    )
    monkeypatch.setattr(auth_db, "clear_user_sessions", lambda username: None)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    monkeypatch.setattr(
        "database.cache_invalidation.publish_all_cache_invalidation", lambda username: None
    )
    monkeypatch.setattr("database.master_contract_cache_hook.clear_cache_on_logout", lambda: None)
    monkeypatch.setattr("database.settings_db.clear_settings_cache", lambda: None)
    monkeypatch.setattr("database.telegram_db.clear_telegram_cache", lambda: None)

    class QuietSocketIO:
        def emit(self, *args, **kwargs):
            pass

    monkeypatch.setattr(extensions, "socketio", QuietSocketIO())

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.before_request(_check_session_expiry())
    app.add_url_rule("/dashboard", "dashboard", lambda: "ok")
    client = app.test_client()
    with client.session_transaction() as cookie:
        cookie["user"] = "trader"
        cookie["logged_in"] = True
        cookie["broker"] = "zerodha"
        cookie["login_time"] = _ist(2026, 11, 28, 2, 50).isoformat()
    frozen_ist(_ist(2026, 11, 28, 3, 5))

    def page_request():
        assert client.get("/dashboard").status_code == 200

    _still_signed_in(devices, page_request)
    assert revoked == [("trader", True)]
    with client.session_transaction() as cookie:
        assert "logged_in" not in cookie


# --- upgrade/reset_admin_password.py ----------------------------------------------------


@pytest.fixture
def admin_reset():
    sys.path.insert(0, str(REPO_ROOT / "upgrade"))
    try:
        import reset_admin_password as module
    finally:
        sys.path.remove(str(REPO_ROOT / "upgrade"))
    return module


@pytest.fixture
def admin_reset_run(admin_reset, users, monkeypatch, tmp_path):
    """Run the script's main() against the scratch account database, typing THIRD."""
    # The script checks that the account's secrets decrypt with today's pepper.
    users.session.query(user_db.User).update(
        {"totp_secret": auth_db.encrypt_token("JBSWY3DPEHPK3PXP")}
    )
    users.session.commit()
    users.session.remove()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'openalgo.db').as_posix()}")
    monkeypatch.setattr(sys, "argv", ["reset_admin_password.py"])
    monkeypatch.setattr(admin_reset.getpass, "getpass", lambda prompt="": THIRD)
    return admin_reset.main


def test_importing_the_admin_reset_loads_nothing(admin_reset):
    """Loading .env and changing directory happen only when it is run as a script."""
    assert os.getcwd() != str(REPO_ROOT / "upgrade")
    assert callable(admin_reset.sign_out_every_device)


def test_the_admin_reset_signs_every_device_out_in_the_database(
    admin_reset_run, users, devices, published, capsys
):
    earlier = signed_in_device()
    earlier["_client"] = "openalgo-mobile"
    svc.sign_out(earlier["device_id"], reason="signed_out")
    published.clear()

    assert admin_reset_run() == 0

    assert _password_is(users, THIRD)
    svc._reset_caches_for_tests()
    for device in devices:
        _signed_out(device)
    assert _grant(earlier["device_id"]).revoke_reason == "signed_out"
    assert _live_tokens() == 0
    # Outside OpenAlgo: nothing is announced on the bus.
    assert published == []
    out = capsys.readouterr().out
    assert "Signed out 2 devices" in out


def test_the_admin_reset_refuses_every_request_not_yet_collected(admin_reset):
    collected = approved_request()
    _poll(collected)
    approved = approved_request()
    waiting = _waiting_request()

    assert admin_reset.sign_out_every_device() == 1

    _refused_by(approved, "password_changed")
    _refused_by(waiting, "password_changed", client_id="openalgo-tv")
    assert _request_row(waiting).decided_at is not None
    assert _approve(waiting) == {"ok": False, "reason": "gone"}
    assert _request_row(collected).status == db.STATUS_CONSUMED
    assert _grant_count() == 1


def test_the_admin_reset_with_no_device_signed_in_says_nothing_of_devices(
    admin_reset_run, users, capsys
):
    assert admin_reset_run() == 0
    assert _password_is(users, THIRD)
    out = capsys.readouterr().out
    assert "Signed out" not in out
    assert "WARNING" not in out


def test_the_admin_reset_on_an_install_without_device_tables(
    admin_reset_run, users, monkeypatch, tmp_path, capsys
):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'no-devices.db'}")
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(
        db,
        "db_session",
        scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine)),
    )
    assert admin_reset_run() == 0
    assert _password_is(users, THIRD)
    out = capsys.readouterr().out
    assert "WARNING" not in out
    engine.dispose()


def test_a_device_sign_out_that_fails_does_not_undo_the_admin_reset(
    admin_reset, admin_reset_run, users, devices, monkeypatch, capsys
):
    def broken():
        raise RuntimeError("database is locked")

    monkeypatch.setattr(admin_reset, "sign_out_every_device", broken)
    assert admin_reset_run() == 0
    assert _password_is(users, THIRD)
    out = capsys.readouterr().out
    assert "Connected devices" in out
    svc._reset_caches_for_tests()
    for device in devices:
        assert svc.live_grant(device["device_id"]) is not None


def test_a_running_server_refuses_the_device_within_its_30_second_cache(
    admin_reset, devices, monkeypatch
):
    """The script cannot reach a running server's cache: the cache's 30 s bound it."""
    now = [1000.0]
    monkeypatch.setattr(
        svc,
        "grant_cache",
        LockedTTLCache(maxsize=2048, ttl=svc.GRANT_CACHE_SECONDS, timer=lambda: now[0]),
    )
    device = devices[0]
    assert svc.live_grant(device["device_id"]) is not None  # the gate's read, now cached

    assert admin_reset.sign_out_every_device() == 2

    # A refresh reads the database: refused at once.
    with pytest.raises(svc.DeviceFlowError):
        _refresh(device)
    now[0] += svc.GRANT_CACHE_SECONDS - 1
    assert svc.live_grant(device["device_id"]) is not None
    now[0] += 1
    assert svc.live_grant(device["device_id"]) is None


# --- upgrade/rotate_pepper.py -----------------------------------------------------------


@pytest.fixture
def rotate_pepper():
    sys.path.insert(0, str(REPO_ROOT / "upgrade"))
    try:
        import rotate_pepper as module
    finally:
        sys.path.remove(str(REPO_ROOT / "upgrade"))
    return module


def test_rotating_the_pepper_says_it_signs_every_device_out(
    rotate_pepper, monkeypatch, tmp_path, capsys
):
    assert "every device" in rotate_pepper.__doc__.lower()

    monkeypatch.setattr(sys, "argv", ["rotate_pepper.py", "--help"])
    with pytest.raises(SystemExit) as done:
        rotate_pepper.main()
    assert done.value.code == 0
    assert "every device" in " ".join(capsys.readouterr().out.lower().split())

    old = "a" * 64
    env_file = tmp_path / ".env"
    env_file.write_text(f"API_KEY_PEPPER = '{old}'\n", encoding="utf-8")
    db_file = tmp_path / "openalgo.db"
    db_file.touch()
    monkeypatch.setenv("API_KEY_PEPPER", old)
    monkeypatch.setattr(
        sys, "argv", ["rotate_pepper.py", "--yes", "--db", str(db_file), "--env", str(env_file)]
    )
    assert rotate_pepper.main() == 0
    out = capsys.readouterr().out
    before, _, after = out.partition("Rotation complete")
    assert "every device" in before.lower()
    assert "sign in again" in after.lower()
