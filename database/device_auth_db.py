"""Persistence for device sign-in: pending requests, devices and refresh tokens.

Three tables in ``db/openalgo.db``. Codes and tokens are stored only as keyed
digests (``utils.device_auth.codes.digest``), never in the clear. Remote MCP's
tables (``database/oauth_db.py``) are separate and untouched: a device refresh
is one indexed lookup instead of MCP's Argon2 walk, and MCP's kill switch does
not sign phones out.

Claims are compare-and-set ``UPDATE``s (:func:`claim`, :func:`claim_in`), so two
threads polling or refreshing at once cannot both win under the gthread worker.

Design: docs/prd/device-auth.md, "Data model and migration".
"""

from __future__ import annotations

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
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


TABLES = (
    DeviceGrant.__table__,
    DeviceAuthorization.__table__,
    DeviceRefreshToken.__table__,
)


def init_db() -> None:
    """Create the three device sign-in tables and their indexes. Idempotent."""
    Base.metadata.create_all(bind=engine, tables=list(TABLES), checkfirst=True)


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
    "TABLES",
    "DeviceAuthorization",
    "DeviceGrant",
    "DeviceRefreshToken",
    "claim",
    "claim_in",
    "db_session",
    "engine",
    "init_db",
]
