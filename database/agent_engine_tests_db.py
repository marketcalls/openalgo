"""What OpenAlgo keeps about each engine's safety Test: the trader's request for an
automatic one, and how the last one ended.

Both are rows of ``ag_setting``, so an install that upgrades has neither until
its trader signs an engine in or tests one. A request is changed only by a write
conditional on the row it was read from, so two threads cannot both start it.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from database.agent_db import AgSetting
from utils.logging import get_logger

logger = get_logger(__name__)

_REQUEST = "engine_test_request:"
_LAST = "engine_test_last:"


@dataclass(frozen=True)
class AutomaticTest:
    """One automatic Test the trader's sign-in asked for.

    Attributes:
        id: Tells two requests made in the same moment apart.
        at: When it was made, or once ``started`` when its Test began, in Unix seconds.
        started: Its Test began, which spends it whatever becomes of that Test.
    """

    id: str
    at: float
    started: bool = False


@dataclass(frozen=True)
class LastTest:
    """How an engine's last safety Test ended.

    Attributes:
        result: ``pass``, ``fail`` or ``inconclusive``.
        message: What the trader reads.
        at: When it ended, in Unix seconds.
        automatic: OpenAlgo started it, not the Test button.
        began: When it began, in Unix seconds.
        version: The program's version, when it was known.
        fingerprint: The program it ran on; None when that is not known.
        refused: It could not start, so it sent nothing; ``message`` is why.
    """

    result: str
    message: str
    at: float
    automatic: bool
    began: float = 0.0
    version: str | None = None
    fingerprint: str | None = None
    refused: bool = False


def _dump(value: AutomaticTest | LastTest) -> str:
    return json.dumps(asdict(value), sort_keys=True)


def _load[Row: (AutomaticTest, LastTest)](
    make: Callable[..., Row], key: str, text: str | None
) -> Row | None:
    if not text:
        return None
    try:
        return make(**json.loads(text))
    except (TypeError, ValueError):
        logger.warning("Agent setting %s is not readable", key)
        return None


def _stored(key: str) -> str | None:
    """The row's text, read past the settings cache; None when missing or unreadable."""
    try:
        value = agent_db.db_session.query(AgSetting.value).filter(AgSetting.key == key).scalar()
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        logger.exception("Could not read agent setting %s", key)
        return None
    return value if isinstance(value, str) else None


def request_test(kind: str, at: float | None = None) -> bool:
    """Record that the trader's own act ``at`` (now by default) asks for one automatic
    Test of ``kind``.

    Returns:
        True once saved.
    """
    asked = AutomaticTest(uuid.uuid4().hex, time.time() if at is None else at)
    return bool(agent_db.set_setting(_REQUEST + kind, _dump(asked)))


def kept_request(kind: str) -> AutomaticTest | None:
    """The request kept for ``kind``, started or not; None also when it cannot be read."""
    key = _REQUEST + kind
    return _load(AutomaticTest, key, _stored(key))


def _change(kind: str, was: AutomaticTest, now: AutomaticTest | None) -> bool:
    session, key = agent_db.db_session, _REQUEST + kind
    row = session.query(AgSetting).filter(AgSetting.key == key, AgSetting.value == _dump(was))
    try:
        if now is None:
            changed = row.delete(synchronize_session=False)
        else:
            changed = row.update({"value": _dump(now)}, synchronize_session=False)
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        logger.exception("Could not change the safety test asked for %s", kind)
        return False
    agent_db.forget_cached_settings([key])
    return bool(changed)


def start_request(kind: str, asked: AutomaticTest) -> AutomaticTest | None:
    """Spend ``asked``. The one caller that gets the started request may run its Test."""
    started = AutomaticTest(asked.id, time.time(), started=True)
    return started if _change(kind, asked, started) else None


def hand_back(kind: str, started: AutomaticTest, asked: AutomaticTest) -> None:
    """Put ``asked`` back after its Test was refused before it sent anything."""
    _change(kind, started, asked)


def withdraw_request(kind: str, asked: AutomaticTest | None = None) -> None:
    """Drop a request not started yet, as when the trader signs the engine out: ``asked``, and
    none made since it was read, or without it whatever is kept."""
    asked = asked or kept_request(kind)
    if asked is not None and not asked.started:
        _change(kind, asked, None)


def record_last(kind: str, last: LastTest) -> None:
    """Keep how a Test of ``kind`` ended, and drop the request it answers: any made before
    the Test began or started by it. One made during it stands."""
    agent_db.set_setting(_LAST + kind, _dump(last))
    asked = kept_request(kind)
    if asked is not None and (asked.started or asked.at <= last.began):
        _change(kind, asked, None)


def last_result(kind: str) -> LastTest | None:
    """How the last Test of ``kind`` ended, or None when none is kept."""
    key = _LAST + kind
    return _load(LastTest, key, _stored(key))
