"""Device sign-in: the four tables, the claim helper and session hygiene.

Design: docs/prd/device-auth.md, "Data model and migration".

``bind_device_db`` is shared with the other device sign-in test files: it points
the module's engine and session at a file under ``tmp_path``, never at a shared
database.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

from database import device_auth_db as db
from database.engine_factory import create_db_engine


def bind_device_db(monkeypatch, tmp_path, name="device.db"):
    """Point database.device_auth_db at a fresh SQLite file and create its tables.

    Device sign-in is off there, as on a fresh install: a test that needs it on
    stores the setting (:func:`store_device_settings`).
    """
    url = f"sqlite:///{tmp_path / name}"
    engine = create_db_engine(url)
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db, "db_session", session)
    db.init_db()
    from utils.device_auth import settings

    settings._reset_for_tests()
    return engine, session


def store_device_settings(**values):
    """Store the admin's device sign-in settings, as Save on Admin, Device sign-in does.

    Only the settings named change; the others keep what is stored. Needs a
    bound device database (:func:`bind_device_db`).
    """
    from utils.device_auth import settings

    unknown = set(values) - set(settings.FIELDS)
    assert not unknown, unknown
    stored = settings.current(fresh=True).values()
    return settings.store({**stored, **values}, by="test")


@pytest.fixture
def device_db(monkeypatch, tmp_path):
    engine, session = bind_device_db(monkeypatch, tmp_path)
    yield engine, session
    session.remove()
    engine.dispose()


def _request(session, **overrides):
    now = datetime.utcnow()
    values = {
        "device_code_digest": "d" * 64,
        "user_code_digest": "u" * 64,
        "client_id": "openalgo-mobile",
        "device_name": "Pixel 8",
        "requested_scopes": "read:market",
        "status": "pending",
        "request_ip": "192.168.1.23",
        "request_network": "local network",
        "request_host": "192.168.1.20:5000",
        "user_agent": "test",
        "created_at": now,
        "expires_at": now + timedelta(minutes=10),
    }
    values.update(overrides)
    row = db.DeviceAuthorization(**values)
    session.add(row)
    session.commit()
    return row


def test_init_db_creates_the_four_tables(device_db):
    engine, _ = device_db
    names = set(inspect(engine).get_table_names())
    assert {
        "device_authorizations",
        "device_grants",
        "device_refresh_tokens",
        "device_auth_settings",
    } <= names
    # Only these four: Remote MCP's tables are not created by this module.
    assert "oauth_signing_keys" not in names
    assert "users" not in names


def test_columns_of_the_design(device_db):
    engine, _ = device_db
    insp = inspect(engine)
    req = {c["name"] for c in insp.get_columns("device_authorizations")}
    assert {
        "device_code_digest",
        "user_code_digest",
        "client_id",
        "device_name",
        "requested_scopes",
        "granted_scopes",
        "status",
        "deny_reason",
        "interval_seconds",
        "last_poll_at",
        "request_ip",
        "request_network",
        "request_host",
        "user_agent",
        "code_mismatches",
        "approved_by",
        "approver_ip",
        "approver_network",
        "created_at",
        "expires_at",
        "decided_at",
        "consumed_at",
        "grant_id",
    } <= req
    grant = {c["name"] for c in insp.get_columns("device_grants")}
    assert {
        "public_id",
        "username",
        "client_id",
        "device_name",
        "scopes",
        "created_at",
        "approved_ip",
        "approved_network",
        "requested_ip",
        "requested_network",
        "absolute_expires_at",
        "last_used_at",
        "last_used_ip",
        "last_used_via",
        "last_refresh_at",
        "expires_at",
        "revoked_at",
        "revoke_reason",
    } <= grant
    token = {c["name"] for c in insp.get_columns("device_refresh_tokens")}
    assert {
        "grant_id",
        "token_digest",
        "parent_id",
        "created_at",
        "expires_at",
        "used_at",
        "grace_used_at",
        "revoked_at",
        "revoke_reason",
    } <= token


def test_partial_unique_index_on_pending_user_codes(device_db):
    engine, session = device_db
    with engine.connect() as conn:
        sql = conn.execute(
            text("SELECT sql FROM sqlite_master WHERE type='index' AND name=:n"),
            {"n": db.PENDING_USER_CODE_INDEX},
        ).scalar()
    assert sql is not None
    assert "UNIQUE" in sql.upper()
    assert "status = 'pending'" in sql
    _request(session)
    with pytest.raises(IntegrityError):
        _request(session, device_code_digest="e" * 64)
    session.rollback()
    # A decided request with the same code does not block a new pending one.
    session.query(db.DeviceAuthorization).update({"status": "denied"})
    session.commit()
    _request(session, device_code_digest="f" * 64)


def test_unique_digests(device_db):
    engine, _ = device_db
    insp = inspect(engine)

    def unique_cols(table):
        cols = set()
        for uc in insp.get_unique_constraints(table):
            cols.update(uc["column_names"])
        for ix in insp.get_indexes(table):
            partial = ix.get("dialect_options", {}).get("sqlite_where") is not None
            if ix.get("unique") and not partial:
                cols.update(ix["column_names"])
        return cols

    assert "device_code_digest" in unique_cols("device_authorizations")
    assert "public_id" in unique_cols("device_grants")
    assert "token_digest" in unique_cols("device_refresh_tokens")


def test_claim_wins_once(device_db):
    _, session = device_db
    row = _request(session)
    assert db.claim(
        db.DeviceAuthorization,
        row.id,
        where={"status": "pending"},
        values={"status": "approved"},
    )
    assert not db.claim(
        db.DeviceAuthorization,
        row.id,
        where={"status": "pending"},
        values={"status": "denied"},
    )
    session.expire_all()
    assert session.get(db.DeviceAuthorization, row.id).status == "approved"


def test_claim_where_none_means_is_null(device_db):
    _, session = device_db
    row = _request(session)
    assert db.claim(
        db.DeviceAuthorization,
        row.id,
        where={"decided_at": None},
        values={"decided_at": datetime.utcnow()},
    )
    assert not db.claim(
        db.DeviceAuthorization,
        row.id,
        where={"decided_at": None},
        values={"decided_at": datetime.utcnow()},
    )


def test_claim_in_does_not_commit(device_db):
    _, session = device_db
    row = _request(session)
    assert db.claim_in(
        session,
        db.DeviceAuthorization,
        row.id,
        where={"status": "pending"},
        values={"status": "approved"},
    )
    session.rollback()
    session.expire_all()
    assert session.get(db.DeviceAuthorization, row.id).status == "pending"


def test_engine_is_nullpool():
    assert isinstance(db.engine.pool, NullPool)
    text_src = open(db.__file__, encoding="utf-8").read()
    assert "create_db_engine" in text_src
    assert "StaticPool" not in text_src


def test_module_is_in_the_session_registry():
    from utils import db_sessions

    assert ("database.device_auth_db", "db_session") in db_sessions.SCOPED_SESSION_MODULES


def test_remove_all_scoped_sessions_releases_it(device_db, monkeypatch):
    from utils import db_sessions

    _, session = device_db
    _request(session)
    assert session.registry.has()
    db_sessions.remove_all_scoped_sessions()
    assert not session.registry.has()
