"""The usage ledger's source column and its reads: the rows in a window, as the Usage
page and its report add them up, and the source a continuing row follows.

``ag_usage`` rows are written by :func:`database.agent_db.record_usage`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from database import agent_db
from database.agent_db import AgUsage
from utils.logging import get_logger

logger = get_logger(__name__)

#: Earlier usage rows whose source is certain: an engine's safety Test is the trader's.
#: Every other earlier row stays NULL, which the Usage page reads as not recorded.
EARLIER_SAFETY_TESTS = (
    "UPDATE ag_usage SET source = 'you' WHERE source IS NULL AND kind = 'safety_test'"
)
#: ``AgUsage.source`` as a ledger from before sources gains it.
ADD_SOURCE_COLUMN = "ALTER TABLE ag_usage ADD COLUMN source VARCHAR(16)"


def settle_source_column(engine: Engine) -> bool:
    """Give a ledger from before sources its ``source`` column, its earlier safety Tests
    their source, and the indexes a source lookup reads; whether the column was added.

    Run at startup, because ``install.sh`` and a plain ``git pull`` and restart do not
    run ``upgrade/migrate_agent.py``, and without the column every booking fails.
    """
    table = AgUsage.__table__
    added = "source" not in {column["name"] for column in inspect(engine).get_columns(table.name)}
    if added:
        with engine.begin() as connection:
            connection.exec_driver_sql(ADD_SOURCE_COLUMN)
            connection.exec_driver_sql(EARLIER_SAFETY_TESTS)
    for index in table.indexes:
        index.create(engine, checkfirst=True)
    return added


def followed_source(conversation_id: int | None, run_id: str | None) -> str | None:
    """The source of the run's first booked part, else of the chat's latest answer; None
    when neither is booked or the ledger cannot be read, since the row is written either way."""
    session = agent_db.db_session
    try:
        if run_id:
            first = (
                session.query(AgUsage.source)
                .filter(AgUsage.run_id == run_id[:120], AgUsage.source.is_not(None))
                .order_by(AgUsage.id)
                .first()
            )
            if first is not None:
                return first[0]
        if conversation_id is None:
            return None
        latest = (
            session.query(AgUsage.source)
            .filter(
                AgUsage.conversation_id == conversation_id,
                AgUsage.kind == "turn",
                AgUsage.source.is_not(None),
            )
            .order_by(AgUsage.id.desc())
            .first()
        )
    except Exception:
        session.rollback()
        logger.exception("Could not read the source of conversation %s", conversation_id)
        return None
    return latest[0] if latest is not None else None


@dataclass(frozen=True, slots=True)
class LedgerRow:
    """One ``ag_usage`` row, cut to what a week's figures read.

    Attributes:
        ts: When it was booked, naive UTC.
        tokens: Input plus output tokens; input includes the cached ones.
        cost_usd: None when the row has no per-token price.
    """

    ts: datetime
    kind: str
    billing: str
    source: str | None
    bot_id: int | None
    run_id: str | None
    tokens: int
    cost_usd: float | None


def rows_between(start: datetime, end: datetime) -> list[LedgerRow] | None:
    """Every row booked in ``[start, end)`` (naive UTC), oldest first; None when the ledger
    cannot be read.

    Every owner's rows are read: one trader runs an install, and an engine
    safety Test belongs to no chat.
    """
    try:
        found = (
            agent_db.db_session.query(
                AgUsage.ts,
                AgUsage.kind,
                AgUsage.billing,
                AgUsage.source,
                AgUsage.bot_id,
                AgUsage.run_id,
                AgUsage.input_tokens,
                AgUsage.output_tokens,
                AgUsage.cost_usd,
            )
            .filter(AgUsage.ts >= start, AgUsage.ts < end)
            .order_by(AgUsage.ts, AgUsage.id)
            .all()
        )
    except Exception:
        agent_db.db_session.rollback()
        logger.exception("Could not read the agent usage ledger from %s", start)
        return None
    return [
        LedgerRow(
            ts=ts,
            kind=kind,
            billing=billing,
            source=source,
            bot_id=bot_id,
            run_id=run_id,
            tokens=int(input_tokens or 0) + int(output_tokens or 0),
            cost_usd=cost_usd,
        )
        for ts, kind, billing, source, bot_id, run_id, input_tokens, output_tokens, cost_usd in found
    ]
