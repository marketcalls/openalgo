"""The engine side of the agent tables: switching an engine on or off, and
which engine a conversation runs on.

``ag_engine`` and ``ag_engine_session`` are declared in ``database/agent_db.py``
with the other agent tables, so one metadata creates and migrates them all.
These helpers go through ``agent_db.db_session`` at call time, so they share
its scoped session and its release in ``utils/db_sessions.py``.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError

from database import agent_db
from database.agent_db import AgEngine, AgEngineSession, AgMessage
from utils.logging import get_logger

logger = get_logger(__name__)

MAX_CONFINEMENT_REASON_CHARS = 500


@dataclass(frozen=True)
class EngineSession:
    """The engine a conversation runs on, and the session the engine resumes from.

    Attributes:
        engine_kind: The engine's spec kind.
        session_id: The engine's own session id, or None before the engine
            has reported one.
    """

    engine_kind: str
    session_id: str | None


def conversation_engine(conversation_id: int) -> EngineSession | None:
    """The engine ``conversation_id`` is pinned to, or None when it has had no engine turn.

    Raises:
        SQLAlchemyError: The table could not be read.
    """
    row = (
        agent_db.db_session.query(AgEngineSession)
        .filter(AgEngineSession.conversation_id == conversation_id)
        .order_by(AgEngineSession.id.asc())
        .first()
    )
    if row is None:
        return None
    return EngineSession(engine_kind=row.engine_kind, session_id=row.engine_session_id or None)


def has_messages(conversation_id: int) -> bool:
    """Whether any message is stored in ``conversation_id``.

    Raises:
        SQLAlchemyError: The table could not be read.
    """
    found = (
        agent_db.db_session.query(AgMessage.id)
        .filter(AgMessage.conversation_id == conversation_id)
        .first()
    )
    return found is not None


def pin_conversation(conversation_id: int, engine_kind: str) -> str:
    """Pin ``conversation_id`` to ``engine_kind`` unless it is pinned already.

    The caller holds the conversation's engine turn claim, so no other engine
    turn of this conversation writes here at the same time.

    Returns:
        The engine kind the conversation is pinned to after the call, which is
        another engine's when it was pinned before.

    Raises:
        SQLAlchemyError: The row could not be read or written.
    """
    session = agent_db.db_session
    for attempt in range(2):
        pinned = conversation_engine(conversation_id)
        if pinned is not None:
            return pinned.engine_kind
        try:
            session.add(AgEngineSession(conversation_id=conversation_id, engine_kind=engine_kind))
            session.commit()
            return engine_kind
        except IntegrityError:
            session.rollback()
            if attempt:
                raise
    return engine_kind


def store_session_id(conversation_id: int, engine_kind: str, session_id: str) -> bool:
    """Record the session the engine reported for ``conversation_id``.

    Returns:
        True once stored; False when the conversation is no longer pinned to
        ``engine_kind`` (it was deleted while the turn ran) or the write failed.
    """
    session = agent_db.db_session
    try:
        updated = (
            session.query(AgEngineSession)
            .filter(
                AgEngineSession.conversation_id == conversation_id,
                AgEngineSession.engine_kind == engine_kind,
            )
            .update(
                {"engine_session_id": session_id, "updated_at": agent_db.utcnow()},
                synchronize_session=False,
            )
        )
        session.commit()
        return bool(updated)
    except Exception:
        session.rollback()
        logger.exception("Could not store the engine session of conversation %s", conversation_id)
        return False


def clear_session_id(conversation_id: int) -> bool:
    """Forget the engine's session for ``conversation_id``; the pin stays.

    The next turn starts a new engine session. Used when earlier messages are
    removed, because the engine's own copy of the chat still holds them.

    Returns:
        True when a session id was cleared.
    """
    session = agent_db.db_session
    try:
        updated = (
            session.query(AgEngineSession)
            .filter(
                AgEngineSession.conversation_id == conversation_id,
                AgEngineSession.engine_session_id.is_not(None),
            )
            .update(
                {"engine_session_id": None, "updated_at": agent_db.utcnow()},
                synchronize_session=False,
            )
        )
        session.commit()
        return bool(updated)
    except Exception:
        session.rollback()
        logger.exception("Could not clear the engine session of conversation %s", conversation_id)
        return False


@dataclass(frozen=True)
class EngineSwitch:
    """Whether an engine is on for chats, and what its confinement check found.

    Attributes:
        enabled: On for chats. An engine with no row is off.
        confinement: ``untested``, ``confined`` or ``cannot_confine``.
        confinement_reason: The sentence saved with ``cannot_confine``.
        confined_fingerprint: The fingerprint of the program that passed the
            safety Test, saved with ``confined``.
    """

    enabled: bool
    confinement: str
    confinement_reason: str | None
    confined_fingerprint: str | None = None


def engine_switch(kind: str) -> EngineSwitch:
    """The saved switch of ``kind``; off and untested when it has no row.

    Raises:
        SQLAlchemyError: The table could not be read.
    """
    row = agent_db.db_session.query(AgEngine).filter(AgEngine.kind == kind).first()
    if row is None:
        return EngineSwitch(enabled=False, confinement="untested", confinement_reason=None)
    confinement = row.confinement if row.confinement in agent_db.ENGINE_CONFINEMENTS else "untested"
    return EngineSwitch(
        enabled=bool(row.enabled),
        confinement=confinement,
        confinement_reason=row.confinement_reason or None,
        confined_fingerprint=row.confined_fingerprint or None,
    )


def set_enabled(kind: str, enabled: bool) -> bool:
    """Switch ``kind`` on or off for chats. The caller has checked that it may be on.

    Returns:
        True once saved.
    """
    session = agent_db.db_session
    for attempt in range(2):
        try:
            row = session.query(AgEngine).filter_by(kind=kind).first()
            if row is None:
                if not enabled:
                    return True
                session.add(AgEngine(kind=kind, enabled=True))
            elif bool(row.enabled) == enabled:
                return True
            else:
                row.enabled = enabled
            session.commit()
            return True
        except IntegrityError:
            session.rollback()
            if attempt:
                logger.exception("Could not switch engine %s", kind)
        except Exception:
            session.rollback()
            logger.exception("Could not switch engine %s", kind)
            break
    return False


def switch_off_unconfined(kind: str, reason: str) -> bool:
    """Turn ``kind`` off and mark it ``cannot_confine`` with ``reason``.

    Called when the tripwire fires. The fingerprint of any program that passed
    a confinement check is cleared, so nothing reads the engine as confined.

    Returns:
        True once saved.
    """
    session = agent_db.db_session
    sentence = reason.strip()[:MAX_CONFINEMENT_REASON_CHARS] or None
    for attempt in range(2):
        try:
            row = session.query(AgEngine).filter_by(kind=kind).first()
            if row is None:
                row = AgEngine(kind=kind)
                session.add(row)
            row.enabled = False
            row.confinement = "cannot_confine"
            row.confinement_reason = sentence
            row.confined_fingerprint = None
            row.confined_at = None
            session.commit()
            return True
        except IntegrityError:
            session.rollback()
            if attempt:
                logger.exception("Could not switch off engine %s", kind)
        except Exception:
            session.rollback()
            logger.exception("Could not switch off engine %s", kind)
            break
    return False


def _save_confinement(kind: str, what: str, changes: dict[str, object]) -> bool:
    """Write ``changes`` to the ``ag_engine`` row of ``kind``, creating it when missing."""
    session = agent_db.db_session
    for attempt in range(2):
        try:
            row = session.query(AgEngine).filter_by(kind=kind).first()
            if row is None:
                row = AgEngine(kind=kind)
                session.add(row)
            for name, value in changes.items():
                setattr(row, name, value)
            session.commit()
            return True
        except IntegrityError:
            session.rollback()
            if attempt:
                logger.exception("Could not %s engine %s", what, kind)
        except Exception:
            session.rollback()
            logger.exception("Could not %s engine %s", what, kind)
            break
    return False


def record_confined(kind: str, fingerprint: str) -> bool:
    """Mark ``kind`` ``confined`` for the program whose fingerprint is ``fingerprint``.

    Called when the safety Test passes. The switch is left as it was.

    Returns:
        True once saved.
    """
    return _save_confinement(
        kind,
        "record the safety test of",
        {
            "confinement": "confined",
            "confinement_reason": None,
            "confined_fingerprint": fingerprint,
            "confined_at": agent_db.utcnow(),
        },
    )


def mark_untested(kind: str) -> bool:
    """Set ``kind`` back to ``untested`` because its program changed since its Test.

    A ``cannot_confine`` row is left as it is. The switch is left as it was,
    so the engine answers again once it passes a new Test.

    Returns:
        True once saved, or when there was nothing to change.
    """
    session = agent_db.db_session
    try:
        session.query(AgEngine).filter(
            AgEngine.kind == kind, AgEngine.confinement == "confined"
        ).update(
            {"confinement": "untested", "confined_fingerprint": None, "confined_at": None},
            synchronize_session=False,
        )
        session.commit()
        return True
    except Exception:
        session.rollback()
        logger.exception("Could not mark engine %s untested", kind)
        return False
