"""What the agent's answers and summaries cost, kept by month.

Every streamed answer books one row in ``ag_usage`` when its stream ends,
every summary of a chat's earlier turns books one when it is written, and every
engine safety Test books one when its turn ends, through :func:`book`. The row
outlives its chat, so deleting or editing a conversation leaves the month's
total as it was.

A month is the calendar month in IST, the month a trader in India counts in.

Only ``metered`` usage is money the operator pays per token. A ChatGPT plan
turn (``subscription``) and an engine CLI on its own sign-in (``engine``) are
booked with their tokens and no cost.

Every row names its source, who or what started the work (:func:`source_of`):
the trader (the Agent page and the trading panel), a routine, a chat app, or
another bot. Work that continues other work names :data:`FOLLOW` instead: a
summary takes the chat's latest answer's source and a resumed run its first
part's. A row whose source is None is not recorded. An engine's safety Test is
the trader's: it runs because they turned the engine on.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

from database import agent_db, agent_usage_db
from services.agent import catalog, chatgpt_oauth
from services.agent.chatgpt_oauth import BILLING_METERED, BILLING_SUBSCRIPTION
from services.agent.frames import BILLING_ENGINE
from utils.logging import get_logger

logger = get_logger(__name__)

MONTH_ZONE = ZoneInfo("Asia/Kolkata")
BILLINGS = (BILLING_METERED, BILLING_SUBSCRIPTION, BILLING_ENGINE)
TURN = "turn"
COMPACTION = "compaction"
MEMORY = "memory"
SAFETY_TEST = "safety_test"

SOURCE_YOU = "you"
SOURCE_ROUTINE = "routine"
SOURCE_CHAT_APP = "chat_app"
SOURCE_BOT = "bot"
SOURCES = agent_db.USAGE_SOURCES
#: The source of a turn the server started, by the origin of the message that opens it.
ORIGIN_SOURCES: Mapping[str, str] = {
    agent_db.ROUTINE_ORIGIN: SOURCE_ROUTINE,
    agent_db.CODE_RUN_ORIGIN: SOURCE_ROUTINE,
    "check_back": SOURCE_ROUTINE,
    "watch": SOURCE_ROUTINE,
}

_TOKEN_FIELDS = ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens")


class Follow(Enum):
    """A row's source is the source of the work it continues."""

    WORK = "follow"


#: Book under the run's first part's source, else the chat's latest answer's.
FOLLOW = Follow.WORK


def source_of(origin: str | None, *, chat_app: bool) -> str | None:
    """Who started a turn: a server turn's message ``origin``, else a chat app or the trader.

    None for an origin with no source, which books the turn as not recorded.
    """
    if origin is not None:
        source = ORIGIN_SOURCES.get(origin)
        if source is None:
            logger.warning("A turn of origin %r has no usage source", origin)
        return source
    return SOURCE_CHAT_APP if chat_app else SOURCE_YOU


def book(
    usage: Mapping[str, Any] | None,
    *,
    kind: str,
    conversation_id: int | None,
    source: str | Follow | None,
    run_id: str | None = None,
) -> bool:
    """Book what one usage frame reports; whether a row was written.

    A frame that reports nothing books nothing. A billing kind this module does
    not know is booked as ``metered``, so its cost counts as money spent.

    Args:
        usage: A ``usage`` frame as it went out on the wire, or None.
        kind: :data:`TURN`, :data:`COMPACTION`, :data:`MEMORY` or :data:`SAFETY_TEST`.
        conversation_id: The chat it was spent in; None for a safety Test.
        source: One of :data:`SOURCES`; :data:`FOLLOW` takes the run's first part's,
            else the chat's latest answer's; None books it as not recorded.
        run_id: Agno's run id, when there was one.
    """
    if not usage:
        return False
    tokens = {name: _count(usage.get(name)) for name in _TOKEN_FIELDS}
    cost = _cost(usage.get("cost_usd"))
    if not any(tokens.values()) and not cost:
        return False
    billing = str(usage.get("billing") or "")
    if billing not in BILLINGS:
        billing = BILLING_METERED
    model = str(usage.get("model") or "") or None
    if isinstance(source, Follow):
        source = agent_usage_db.followed_source(conversation_id, run_id)
    return agent_db.record_usage(
        agent_db.UsageRow(
            kind=kind,
            billing=billing,
            model=model,
            conversation_id=conversation_id,
            run_id=run_id or None,
            cost_usd=cost,
            source=source,
            **tokens,
        )
    )


@dataclass(slots=True)
class Tokens:
    """Token counts added up over a summary's model calls."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0

    def add(
        self,
        *,
        input_tokens: Any = 0,
        output_tokens: Any = 0,
        cached_tokens: Any = 0,
        reasoning_tokens: Any = 0,
    ) -> None:
        """Add one model call's counts, as agno reports them (possibly None)."""
        self.input_tokens += _count(input_tokens)
        self.output_tokens += _count(output_tokens)
        self.cached_tokens += _count(cached_tokens)
        self.reasoning_tokens += _count(reasoning_tokens)


def book_summary(
    model_id: str | None,
    tokens: Tokens,
    *,
    conversation_id: int,
    source: str | Follow | None,
    kind: str = COMPACTION,
) -> bool:
    """Book a model call made for a chat outside its turns, such as a summary of its earlier
    turns, priced and billed as an answer on ``model_id`` is, from ``source`` (:func:`book`)."""
    billing, cost = chatgpt_oauth.apply_billing(model_id, _price(model_id, tokens))
    return book(
        {
            "input_tokens": tokens.input_tokens,
            "output_tokens": tokens.output_tokens,
            "cached_tokens": tokens.cached_tokens,
            "reasoning_tokens": tokens.reasoning_tokens,
            "cost_usd": cost,
            "billing": billing,
            "model": model_id,
        },
        kind=kind,
        conversation_id=conversation_id,
        source=source,
    )


@dataclass(frozen=True, slots=True)
class Month:
    """One IST calendar month of the ledger.

    Attributes:
        month: ``YYYY-MM``.
        spent_usd: What metered answers and summaries cost: the money spent.
        unpriced: Metered answers and summaries whose model has no price, so
            are missing from ``spent_usd``.
        by_billing: Every billing kind's totals, keyed by kind.
    """

    month: str
    spent_usd: float
    unpriced: int
    by_billing: Mapping[str, agent_db.UsageTotals] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """The month as the API returns it."""
        return {
            "month": self.month,
            "spent_usd": self.spent_usd,
            "unpriced": self.unpriced,
            "by_billing": {
                billing: {
                    "rows": totals.rows,
                    "unpriced": totals.unpriced,
                    "input_tokens": totals.input_tokens,
                    "output_tokens": totals.output_tokens,
                    "cost_usd": totals.cost_usd,
                }
                for billing, totals in self.by_billing.items()
            },
        }


def month_start(now: datetime) -> datetime:
    """The first instant of ``now``'s IST month, as naive UTC like the ledger's ``ts``.

    Args:
        now: An aware moment.
    """
    local = now.astimezone(MONTH_ZONE)
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(UTC).replace(tzinfo=None)


def this_month(now: datetime | None = None) -> Month | None:
    """The ledger for the IST month ``now`` falls in; None when it cannot be read.

    Args:
        now: An aware moment; the current one when omitted.
    """
    moment = now or datetime.now(UTC)
    totals = agent_db.usage_since(month_start(moment))
    if totals is None:
        return None
    metered = totals.get(BILLING_METERED)
    return Month(
        month=moment.astimezone(MONTH_ZONE).strftime("%Y-%m"),
        spent_usd=metered.cost_usd if metered else 0.0,
        unpriced=metered.unpriced if metered else 0,
        by_billing=totals,
    )


def _price(model_id: str | None, tokens: Tokens) -> float | None:
    if not model_id or not (tokens.input_tokens or tokens.output_tokens):
        return None
    try:
        return catalog.estimate_cost(
            model_id,
            input_tokens=tokens.input_tokens,
            output_tokens=tokens.output_tokens,
            cached_tokens=tokens.cached_tokens,
        )
    except Exception:
        logger.exception("Could not price a summary on %s", model_id)
        return None


def _count(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return max(number, 0)


def _cost(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None
