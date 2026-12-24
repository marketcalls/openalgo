"""The engine side of the agent tables: which engines are on, and which engine a
conversation runs on.

``ag_engine`` and ``ag_engine_session`` are declared in ``database/agent_db.py``
with the other agent tables, so one metadata creates and migrates them all.
These helpers go through ``agent_db.db_session`` at call time, so they share
its scoped session and its release in ``utils/db_sessions.py``.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from database import agent_db
from database.agent_db import (
    AgEngine,
    AgEngineSession,
    AgMessage,
    AgProviderModel,
    AgSetting,
)
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

MAX_CONFINEMENT_REASON_CHARS = 500
#: How often each engine was switched off in this process, so a safety Test can tell that
#: one landed while it ran.
_switch_offs: dict[str, int] = {}
_switch_lock = real_threading.Lock()
#: Set once the engines that passed their safety Test and were never on were turned on,
#: to a list of them.
PASSED_ENGINES_ON_KEY = "engines_on_once_passed"
#: How far apart one save of a passed Test may write its row's two times.
SAME_SAVE = timedelta(seconds=1)
#: How far above the highest model id an upgrade's own rows start.
UNUSED_IDS = 1000


@dataclass(frozen=True)
class EngineSession:
    """The engine a conversation runs on, and the session the engine resumes from.

    Attributes:
        engine_kind: The engine's spec kind.
        session_id: The engine's own session id, or None before the engine
            has reported one.
        generation: Raised each time messages are removed, which also clears
            ``session_id``.
    """

    engine_kind: str
    session_id: str | None
    generation: int = 0


def conversation_engine(conversation_id: int) -> EngineSession | None:
    """The engine ``conversation_id`` is pinned to, or None when it has had no engine turn.

    Raises:
        SQLAlchemyError: The table could not be read.
    """
    row = (
        agent_db.db_session.query(AgEngineSession)
        .filter(AgEngineSession.conversation_id == conversation_id)
        .one_or_none()
    )
    if row is None:
        return None
    return EngineSession(
        engine_kind=row.engine_kind,
        session_id=row.engine_session_id or None,
        generation=int(row.generation or 0),
    )


def has_turns(conversation_id: int) -> bool:
    """Whether a model was asked or answered in ``conversation_id``.

    Two messages are written outside any turn there: a routine's report, an
    answer carrying its notice, and what a Code routine's run printed, the
    opener of its run chat (``agent_db.CODE_RUN_ORIGIN``). The bot reads a
    report as information from its run, and no model answers a Code run, so a
    chat holding only these has had no turn and takes any model. An AI
    routine's run opens its chat with the question of its own turn, which is a
    turn from the moment it is stored.

    Raises:
        SQLAlchemyError: The table could not be read.
    """
    session = agent_db.db_session
    asked = (
        session.query(AgMessage.id)
        .filter(
            AgMessage.conversation_id == conversation_id,
            AgMessage.role != "assistant",
            or_(AgMessage.origin.is_(None), AgMessage.origin != agent_db.CODE_RUN_ORIGIN),
        )
        .first()
    )
    if asked is not None:
        return True
    answers = (
        session.query(AgMessage.notices)
        .filter(AgMessage.conversation_id == conversation_id, AgMessage.role == "assistant")
        .all()
    )
    return not all(agent_db.carries_report(notices) for (notices,) in answers)


def pin_conversation(conversation_id: int, engine_kind: str) -> EngineSession | None:
    """Pin ``conversation_id`` to ``engine_kind`` unless it is pinned already or has
    API-model turns (:func:`has_turns`).

    The caller holds the conversation's admission (``engine_chat``), so no
    other turn of this conversation stores a question or a pin meanwhile.

    Returns:
        The conversation's pin after the call, which is another engine's when
        it was pinned before; None when it has turns and no pin, so it runs
        on API models.

    Raises:
        SQLAlchemyError: The row could not be read or written.
    """
    pinned = conversation_engine(conversation_id)
    if pinned is not None:
        return pinned
    if has_turns(conversation_id):
        return None
    session = agent_db.db_session
    row = AgEngineSession(conversation_id=conversation_id, engine_kind=engine_kind)
    session.add(row)
    try:
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise
    return EngineSession(engine_kind=engine_kind, session_id=None)


def session_ids() -> set[str]:
    """Every engine session a conversation goes on with.

    Raises:
        SQLAlchemyError: The rows could not be read.
    """
    rows = (
        agent_db.db_session.query(AgEngineSession.engine_session_id)
        .filter(AgEngineSession.engine_session_id.isnot(None))
        .all()
    )
    return {row[0] for row in rows if row[0]}


def replace_session_id(original: str, fork: str) -> int:
    """Point every conversation that goes on with ``original`` at ``fork``.

    Raises:
        SQLAlchemyError: The write failed; it is rolled back.
    """
    session = agent_db.db_session
    try:
        updated = (
            session.query(AgEngineSession)
            .filter(AgEngineSession.engine_session_id == original)
            .update(
                {"engine_session_id": fork, "updated_at": agent_db.utcnow()},
                synchronize_session=False,
            )
        )
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise
    return int(updated)


def store_session_id(conversation_id: int, generation: int, session_id: str) -> bool:
    """Record the session the engine reported, unless messages were removed since
    the turn read ``generation``.

    Returns:
        True once stored; False when the generation moved on, or the
        conversation was deleted, while the turn ran.

    Raises:
        SQLAlchemyError: The write failed; it is rolled back.
    """
    session = agent_db.db_session
    try:
        updated = (
            session.query(AgEngineSession)
            .filter(
                AgEngineSession.conversation_id == conversation_id,
                AgEngineSession.generation == generation,
            )
            .update(
                {"engine_session_id": session_id, "updated_at": agent_db.utcnow()},
                synchronize_session=False,
            )
        )
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise
    return bool(updated)


@dataclass(frozen=True)
class EngineSwitch:
    """Whether an engine is on for chats, and what its confinement check found.

    Attributes:
        enabled: On for chats, which passing the safety Test turns on. An engine
            with no row is off.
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


class SwitchSaved(StrEnum):
    """What :func:`set_enabled` did."""

    SAVED = "saved"
    KEPT_OFF = "kept_off"
    UNTESTED = "untested"
    FAILED = "failed"


def switch_offs(kind: str) -> int:
    """How many times ``kind`` was switched off in this process, saved or not."""
    with _switch_lock:
        return _switch_offs.get(kind, 0)


def _switch_on(kind: str) -> SwitchSaved:
    """Part of :func:`set_enabled`'s transaction: that the engine passed its safety
    Test is the write's own condition, so a tripwire or a changed program saved
    after the caller's check still wins."""
    session = agent_db.db_session
    updated = (
        session.query(AgEngine)
        .filter(AgEngine.kind == kind, AgEngine.confinement == "confined")
        .update({"enabled": True, "updated_at": agent_db.utcnow()}, synchronize_session=False)
    )
    if updated:
        return SwitchSaved.SAVED
    confinement = session.query(AgEngine.confinement).filter(AgEngine.kind == kind).scalar()
    return SwitchSaved.KEPT_OFF if confinement == "cannot_confine" else SwitchSaved.UNTESTED


def set_enabled(kind: str, enabled: bool) -> SwitchSaved:
    """Switch ``kind`` on or off for chats. The caller has checked that it may be on.

    Returns:
        ``SAVED``; when it is to be switched on, ``KEPT_OFF`` for a breach of
        confinement saved for it and ``UNTESTED`` for an engine not saved as
        having passed its safety Test; ``FAILED`` when it could not be written.
    """
    if not enabled:
        with _switch_lock:
            _switch_offs[kind] = _switch_offs.get(kind, 0) + 1
    session = agent_db.db_session
    for attempt in range(2):
        try:
            if enabled:
                outcome = _switch_on(kind)
            else:
                session.query(AgEngine).filter(AgEngine.kind == kind).update(
                    {"enabled": False, "updated_at": agent_db.utcnow()},
                    synchronize_session=False,
                )
                outcome = SwitchSaved.SAVED
            if outcome is not SwitchSaved.SAVED:
                session.rollback()
            else:
                session.commit()
            return outcome
        except IntegrityError:
            session.rollback()
            if attempt:
                logger.exception("Could not switch engine %s", kind)
        except Exception:
            session.rollback()
            logger.exception("Could not switch engine %s", kind)
            break
    return SwitchSaved.FAILED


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


def record_confined(kind: str, fingerprint: str, *, on: bool = True) -> bool:
    """Mark ``kind`` ``confined`` for the program whose fingerprint is ``fingerprint``.

    Called when the safety Test passes, which is what turns the engine on for chats;
    ``on`` is false when it was switched off while that Test ran.

    Returns:
        True once saved.
    """
    return _save_confinement(
        kind,
        "record the safety test of",
        {
            "enabled": on,
            "confinement": "confined",
            "confinement_reason": None,
            "confined_fingerprint": fingerprint,
            "confined_at": agent_db.utcnow(),
        },
    )


def has_run_chats(kind: str) -> bool:
    """Whether a conversation that is still kept ran on ``kind``.

    Raises:
        SQLAlchemyError: The table could not be read.
    """
    query = agent_db.db_session.query(AgEngineSession.id)
    return query.filter(AgEngineSession.engine_kind == kind).first() is not None


def was_on(kind: str) -> bool:
    """Whether ``kind`` was ever on for chats: a model row runs on it, which an engine gets
    once it is on, or a conversation ran on it.

    Raises:
        SQLAlchemyError: The tables could not be read.
    """
    model = agent_db.db_session.query(AgProviderModel.id).filter(
        AgProviderModel.provider_kind == agent_db.ENGINE_PROVIDER_KIND,
        AgProviderModel.model_name.startswith(f"{kind}/", autoescape=True),
    )
    return model.first() is not None or has_run_chats(kind)


def _switched_since_its_test(row: AgEngine) -> bool:
    """Whether the switch of ``row``, which passed its safety Test, was used after it. A
    pass writes both times at once, and the switch, in every release that shows one, only
    ``updated_at``. A row without the time of its pass counts as switched."""
    return row.confined_at is None or row.updated_at - row.confined_at > SAME_SAVE


def turn_on_never_used(model_of: Callable[[str], dict[str, Any] | None]) -> list[str]:
    """Once per install, turn on each engine that passed its safety Test but was never on,
    and add ``model_of(kind)`` as its model; a kind it answers None for is left alone.

    Security invariant: an engine that is off and was on before was turned off, and bots,
    routines and the default may still point at its model row, so it stays off. Once its
    models and its chats are deleted, only a switch used after its last pass still tells.

    Known open risk: 2.0.4.4 left the switch alone on a pass, so an engine tested again
    after it was turned off, and whose models and chats were then all deleted, reads as
    never on and is turned on. Nothing points at it any more, and it passed its Test.

    SQLite gives the highest row's id out again once that row is deleted. The last model
    picked is forgotten when its row is gone, and the rows added here start
    :data:`UNUSED_IDS` above the highest, past any deleted id a browser still remembers.

    Everything is one transaction, so a start cut short leaves all of it to the next.

    Returns:
        The kinds turned on.

    Raises:
        SQLAlchemyError: The tables could not be read or written.
    """
    session = agent_db.db_session
    turned_on = []
    try:
        if session.query(AgSetting.key).filter_by(key=PASSED_ENGINES_ON_KEY).first() is not None:
            return []
        passed = (
            session.query(AgEngine)
            .filter(AgEngine.confinement == "confined", AgEngine.enabled.is_(False))
            .order_by(AgEngine.kind)
            .all()
        )
        ids = {model_id for (model_id,) in session.query(AgProviderModel.id)}
        pick = session.get(AgSetting, agent_db.SETTING_LAST_PICKED_MODEL)
        if pick is not None and pick.value not in {str(model_id) for model_id in ids}:
            session.delete(pick)
        new_ids = itertools.count(max(ids, default=0) + UNUSED_IDS)
        for row in passed:
            used = _switched_since_its_test(row) or was_on(row.kind)
            model = None if used else model_of(row.kind)
            if model is None:
                continue
            row.enabled = True
            session.add(
                AgProviderModel(
                    **model,
                    id=next(new_ids),
                    is_default=False,
                    last_test_ok=True,
                    last_tested_at=agent_db.utcnow(),
                )
            )
            turned_on.append(row.kind)
        session.add(AgSetting(key=PASSED_ENGINES_ON_KEY, value=json.dumps(turned_on)))
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise
    agent_db.forget_cached_settings([PASSED_ENGINES_ON_KEY, agent_db.SETTING_LAST_PICKED_MODEL])
    return turned_on


def turned_on_by_upgrade() -> frozenset[str]:
    """The engines :func:`turn_on_never_used` turned on, which their trader never did."""
    try:
        kinds = json.loads(agent_db.get_setting(PASSED_ENGINES_ON_KEY) or "[]")
    except ValueError:
        return frozenset()
    return frozenset(kinds) if isinstance(kinds, list) else frozenset()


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
