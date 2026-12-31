"""The monthly limit on what API models billed per token may spend.

Checked before a turn starts, against the usage ledger. Only metered spend
counts: a ChatGPT plan model and an engine are paid for by a subscription the
limit cannot save money on, so they still answer once the limit is reached. A
turn already running is never stopped, and nor is a run resumed after an
approval or a summary of the chat, because each finishes work the operator has
already started.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from services.agent import chatgpt_oauth, usage_ledger
from services.agent import settings as agent_settings

logger = logging.getLogger(__name__)

WARN_FRACTION = Decimal("0.8")

UNREADABLE = (
    "The monthly spend limit could not be checked, because this month's usage could not be "
    "read. Try again in a moment, or set the limit to 0 in Agent settings to stop checking."
)

_warned_months: set[str] = set()
_warned_lock = threading.Lock()


@dataclass(frozen=True, slots=True)
class Verdict:
    """What the limit says about a turn about to start.

    Attributes:
        refusal: Why the turn may not start, or None when it may.
        notice: A warning to show with the turn, or None.
    """

    refusal: str | None = None
    notice: str | None = None


def limited() -> bool:
    """Whether the operator has set a limit, so a turn's model is worth resolving."""
    return bool(agent_settings.get_monthly_spend_limit())


def check(model_id: str | None, *, now: datetime | None = None) -> Verdict:
    """Whether a turn on ``model_id`` may start under this month's limit.

    The 80% warning is given once a month for each run of the app.

    Args:
        model_id: The LiteLLM id the turn resolves to.
        now: An aware moment; the current one when omitted.
    """
    limit = agent_settings.get_monthly_spend_limit()
    if not limit or chatgpt_oauth.billing_mode(model_id) != chatgpt_oauth.BILLING_METERED:
        return Verdict()
    moment = now or datetime.now(UTC)
    month = usage_ledger.this_month(moment)
    if month is None:
        logger.error("The usage ledger could not be read; refusing a metered turn")
        return Verdict(refusal=UNREADABLE)
    spent = Decimal(str(month.spent_usd))
    if spent >= limit:
        return Verdict(
            refusal=(
                f"This month's API model spend, {_dollars(spent)}, has reached your "
                f"{_dollars(limit)} monthly limit. Raise the limit in Agent settings, or ask "
                f"with a ChatGPT plan model or an engine. The limit resets on "
                f"{_next_month(moment)}."
            )
        )
    if spent >= limit * WARN_FRACTION and _first_warning(month.month):
        return Verdict(
            notice=(
                f"This month's API model spend is {_dollars(spent)} of your {_dollars(limit)} "
                f"monthly limit. New messages to API models stop at the limit."
            )
        )
    return Verdict()


def _first_warning(month: str) -> bool:
    with _warned_lock:
        if month in _warned_months:
            return False
        _warned_months.add(month)
        return True


def _dollars(amount: Decimal) -> str:
    return f"${amount:,.2f}"


def _next_month(moment: datetime) -> str:
    local = moment.astimezone(usage_ledger.MONTH_ZONE)
    year, month = (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
    return f"1 {datetime(year, month, 1).strftime('%B')}"


def _reset_for_tests() -> None:
    with _warned_lock:
        _warned_months.clear()
