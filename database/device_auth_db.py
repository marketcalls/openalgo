"""Persistence for device sign-in: pending requests, devices, refresh tokens, settings.

Four tables in ``db/openalgo.db``. Codes and tokens are stored only as keyed
digests (``utils.device_auth.codes.digest``), never in the clear. Remote MCP's
tables (``database/oauth_db.py``) are separate and untouched: a device refresh
is one indexed lookup instead of MCP's Argon2 walk, and MCP's kill switch does
not sign phones out.

``device_auth_settings`` holds the switches the admin sets on Admin, Device
sign-in (one row, ``id`` 1). No row means the defaults: device sign-in off,
Trading allowed, ``local`` proxies, ``X-Real-IP``. It is read and written
through a connection of its own (:func:`read_settings_row`,
:func:`write_settings_row`), never this module's scoped session, because the
WebSocket proxy reads it too.

Claims are compare-and-set ``UPDATE``s (:func:`claim`, :func:`claim_in`), so two
threads polling or refreshing at once cannot both win under the gthread worker.

Design: docs/prd/device-auth.md, "Data model and migration".
"""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from database.engine_factory import create_db_engine
from utils.logging import get_logger

logger = get_logger(__name__)

engine = create_db_engine()
db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()

#: The partial unique index that keeps a user code unique among pending requests.
PENDING_USER_CODE_INDEX = "uq_device_authorizations_pending_user_code"

#: Request states.
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DENIED = "denied"
STATUS_CONSUMED = "consumed"
STATUS_EXPIRED = "expired"


class DeviceAuthorization(Base):
    """A sign-in a device started and the trader has not finished yet."""

    __tablename__ = "device_authorizations"

    id = Column(Integer, primary_key=True)
    device_code_digest = Column(String(64), unique=True, nullable=False)
    user_code_digest = Column(String(64), nullable=False, index=True)
    client_id = Column(String(32), nullable=False)
    device_name = Column(String(64), nullable=False)
    requested_scopes = Column(String(255), nullable=False)
    granted_scopes = Column(String(255), nullable=True)
    status = Column(String(16), nullable=False, default=STATUS_PENDING)
    deny_reason = Column(String(32), nullable=True)
    interval_seconds = Column(Integer, nullable=False, default=5)
    last_poll_at = Column(DateTime, nullable=True)
    request_ip = Column(String(45), nullable=True)
    request_network = Column(String(16), nullable=True)
    request_host = Column(String(255), nullable=True)
    user_agent = Column(String(200), nullable=True)
    code_mismatches = Column(Integer, nullable=False, default=0)
    approved_by = Column(String(255), nullable=True)
    approver_ip = Column(String(45), nullable=True)
    approver_network = Column(String(16), nullable=True)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    decided_at = Column(DateTime, nullable=True)
    consumed_at = Column(DateTime, nullable=True)
    grant_id = Column(Integer, ForeignKey("device_grants.id"), nullable=True)

    __table_args__ = (
        Index(
            PENDING_USER_CODE_INDEX,
            "user_code_digest",
            unique=True,
            sqlite_where=text("status = 'pending'"),
            postgresql_where=text("status = 'pending'"),
        ),
        Index("idx_device_authorizations_status_ip", "status", "request_ip"),
        Index("idx_device_authorizations_created", "created_at"),
    )


class DeviceGrant(Base):
    """One signed-in device."""

    __tablename__ = "device_grants"

    id = Column(Integer, primary_key=True)
    public_id = Column(String(32), unique=True, nullable=False)
    username = Column(String(255), nullable=False, index=True)
    client_id = Column(String(32), nullable=False)
    device_name = Column(String(64), nullable=False)
    scopes = Column(String(255), nullable=False)
    created_at = Column(DateTime, nullable=False)
    approved_ip = Column(String(45), nullable=True)
    approved_network = Column(String(16), nullable=True)
    requested_ip = Column(String(45), nullable=True)
    requested_network = Column(String(16), nullable=True)
    absolute_expires_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    last_used_ip = Column(String(45), nullable=True)
    last_used_via = Column(String(8), nullable=True)
    last_refresh_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True, index=True)
    revoke_reason = Column(String(32), nullable=True)


class DeviceRefreshToken(Base):
    """One refresh token of a device; every rotation keeps its predecessor."""

    __tablename__ = "device_refresh_tokens"

    id = Column(Integer, primary_key=True)
    grant_id = Column(Integer, ForeignKey("device_grants.id"), nullable=False, index=True)
    token_digest = Column(String(64), unique=True, nullable=False)
    parent_id = Column(Integer, ForeignKey("device_refresh_tokens.id"), nullable=True)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    grace_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    revoke_reason = Column(String(32), nullable=True)


#: The one row of ``device_auth_settings``.
SETTINGS_ROW_ID = 1

#: Stored setting -> its value when nothing is stored (owner decision 2026-11-29:
#: off on a fresh install and after an upgrade, until the admin turns it on).
SETTINGS_DEFAULTS = {
    "enabled": False,
    "write_enabled": True,
    "trusted_proxies": "local",
    "client_ip_header": "X-Real-IP",
}


class DeviceAuthSettings(Base):
    """The switches of Admin, Device sign-in. One row; none means the defaults."""

    __tablename__ = "device_auth_settings"

    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    write_enabled = Column(Boolean, nullable=False, default=True)
    trusted_proxies = Column(String(512), nullable=False, default="local")
    client_ip_header = Column(String(64), nullable=False, default="X-Real-IP")
    updated_at = Column(DateTime, nullable=True)
    updated_by = Column(String(255), nullable=True)


TABLES = (
    DeviceGrant.__table__,
    DeviceAuthorization.__table__,
    DeviceRefreshToken.__table__,
    DeviceAuthSettings.__table__,
)


def init_db() -> None:
    """Create the four device sign-in tables and their indexes. Idempotent."""
    Base.metadata.create_all(bind=engine, tables=list(TABLES), checkfirst=True)


_SETTINGS = DeviceAuthSettings.__table__
_SETTINGS_COLUMNS = (*SETTINGS_DEFAULTS, "updated_at", "updated_by")


def read_settings_row() -> dict | None:
    """The stored settings row as a dict, or None when nothing is stored.

    Through a connection of its own, closed on return (NullPool), so neither
    the web process nor the WebSocket proxy keeps a session open for it.

    Raises:
        sqlalchemy.exc.SQLAlchemyError: The database could not be read, the
            table missing included; the caller decides what that means.
    """
    columns = [_SETTINGS.c[name] for name in _SETTINGS_COLUMNS]
    with engine.connect() as conn:
        row = conn.execute(select(*columns).where(_SETTINGS.c.id == SETTINGS_ROW_ID)).first()
    return dict(row._mapping) if row is not None else None


def write_settings_row(values: dict) -> None:
    """Store the whole settings row (every key of :data:`SETTINGS_DEFAULTS`), in one commit.

    An update of row 1, or its insert when there is none; an insert that lost
    a race to another writer's insert is retried as the update.
    """
    row = {name: values[name] for name in _SETTINGS_COLUMNS if name in values}
    for _attempt in range(2):
        try:
            with engine.begin() as conn:
                changed = conn.execute(
                    update(_SETTINGS).where(_SETTINGS.c.id == SETTINGS_ROW_ID).values(**row)
                ).rowcount
                if not changed:
                    conn.execute(insert(_SETTINGS).values(id=SETTINGS_ROW_ID, **row))
            return
        except IntegrityError:
            continue
    raise RuntimeError("The device sign-in settings could not be stored")


def claim_in(session, model, row_id: int, *, where: dict, values: dict) -> bool:
    """Compare-and-set one row inside the caller's transaction, without committing.

    ``UPDATE model SET values WHERE id = row_id AND <where>``; a ``None`` in
    ``where`` means ``IS NULL``. Only one of two racing callers changes the row.

    Returns:
        True when exactly one row changed.
    """
    query = session.query(model).filter(model.id == row_id)
    for column, expected in where.items():
        col = getattr(model, column)
        query = query.filter(col.is_(None) if expected is None else col == expected)
    return query.update(values, synchronize_session=False) == 1


def claim(model, row_id: int, *, where: dict, values: dict) -> bool:
    """:func:`claim_in` on this module's session, committed (rolled back on a loss)."""
    session = db_session
    try:
        won = claim_in(session, model, row_id, where=where, values=values)
        if won:
            session.commit()
        else:
            session.rollback()
        return won
    except Exception:
        session.rollback()
        raise


__all__ = [
    "PENDING_USER_CODE_INDEX",
    "STATUS_APPROVED",
    "STATUS_CONSUMED",
    "STATUS_DENIED",
    "STATUS_EXPIRED",
    "STATUS_PENDING",
    "SETTINGS_DEFAULTS",
    "SETTINGS_ROW_ID",
    "TABLES",
    "DeviceAuthSettings",
    "DeviceAuthorization",
    "DeviceGrant",
    "DeviceRefreshToken",
    "claim",
    "claim_in",
    "db_session",
    "engine",
    "init_db",
    "read_settings_row",
    "write_settings_row",
]
