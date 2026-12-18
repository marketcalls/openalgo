"""Prices a bot watches for in a chat, checked by plain code with no model running.

An order watch shares the table, the limits and the prompt section, but the
order's own update fires it, not the clock.

Each tick of the agent clock reads the price of every watch still watching,
one quote call per trader, and fires the ones whose condition holds: the watch
ends and a check-back due at once brings the bot back to its chat, so the turn
starts, retries and fails the way a check-back's does.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta

from database import agent_db
from services.agent import check_backs, events, prompts
from utils.logging import get_logger

logger = get_logger(__name__)

TOOLKIT = "watch"
TOOL = "watch_price"
ORIGIN = check_backs.WATCH_ORIGIN
NOTE_CHARS = 500
DEFAULT_DAYS = 7
MAX_DAYS = 30
SECTION_KEY = "watches"
PAUSED_MARK = " (paused by the trader: not checked until they resume it)"

Pair = tuple[str, str]
#: Reads ``(symbol, exchange)`` prices for a trader; a pair it could not price is left out.
PriceReader = Callable[[str, Sequence[Pair]], Mapping[Pair, float]]


class WatchRefusal(ValueError):
    """The watch cannot be set as asked; the message says why."""


_WHEN = re.compile(r"^(above|below)\s+([0-9][0-9,]*(?:\.[0-9]+)?)$", re.IGNORECASE)


def condition_of(when: str) -> tuple[str, float]:
    """``("above", 24450.0)`` from ``above 24,450``, or ``below`` likewise.

    Raises:
        WatchRefusal: Not ``above`` or ``below`` and a price above zero.
    """
    match = _WHEN.match(" ".join(str(when or "").split()))
    if not match:
        raise WatchRefusal('Say when as "above <price>" or "below <price>".')
    level = float(match[2].replace(",", ""))
    if not math.isfinite(level) or level <= 0:
        raise WatchRefusal("The level must be a price above zero.")
    return match[1].lower(), level


def met(condition: str, level: float, price: float) -> bool:
    return price >= level if condition == "above" else price <= level


def price_text(value: float) -> str:
    return f"{value:,.2f}"


def describe(condition: str, level: float) -> str:
    """``at or above 24,450.00``."""
    return f"at or {condition} {price_text(level)}"


def fire_words(watch: agent_db.ActiveWatch, price: float) -> str:
    """What the watch saw, which its turn's opening puts before the trader's note."""
    return (
        f"{watch.symbol} ({watch.exchange}) is at {price_text(price)}, "
        f"{describe(watch.condition, watch.level)} as you watched for"
    )


def expiry(days: int, now_utc: datetime) -> datetime:
    """When a watch set now for ``days`` days ends (0 for the default).

    Raises:
        WatchRefusal: Out of range.
    """
    span = int(days or DEFAULT_DAYS)
    if not 1 <= span <= MAX_DAYS:
        raise WatchRefusal(f"A watch lasts 1 to {MAX_DAYS} days.")
    return now_utc + timedelta(days=span)


def checked_note(note: str) -> str:
    text = " ".join(str(note or "").split())
    if not text:
        raise WatchRefusal("Say what to do when the price gets there.")
    if len(text) > NOTE_CHARS:
        raise WatchRefusal(f"The note is at most {NOTE_CHARS} characters.")
    return text


def section(conversation_id: int | None, user_id: str | None) -> prompts.PromptSection | None:
    """The chat's watches still on, a paused one marked, so the bot knows what it already set."""
    if conversation_id is None or not user_id:
        return None
    rows = agent_db.watches_of(conversation_id, user_id) or []
    watching = [row for row in rows if row["status"] in agent_db.WATCH_ACTIVE]
    if not watching:
        return None
    return prompts.PromptSection(
        key=SECTION_KEY,
        title="WATCHES YOU SET IN THIS CHAT",
        body="\n".join(
            [
                *(_line(row) for row in watching),
                "Plain code checks a price every 15 seconds, and an order's own update ends "
                "its watch; either brings you back to this chat. A watch places no order. To "
                "drop one, call watch_price with its number as cancel.",
            ]
        ),
        order=996,
        toolkits=frozenset({TOOLKIT}),
    )


def _line(row: Mapping[str, object]) -> str:
    until = check_backs.label(check_backs.stored_time(str(row["expires_at"])))
    if row["status"] == "paused":
        until += PAUSED_MARK
    if row["orderid"]:
        text = f"- #{row['id']} order {row['orderid']} ({row['symbol']}, {row['exchange']})"
        return f"{text}, until it ends or {until}: {row['note']}"
    level = float(str(row["level"]))
    seen = row["last_price"]
    text = f"- #{row['id']} {row['symbol']} ({row['exchange']})"
    text += f" {describe(str(row['condition']), level)}"
    if seen is not None:
        text += f", last seen {price_text(float(str(seen)))}"
    return f"{text}, until {until}: {row['note']}"


def _fire(watch: agent_db.ActiveWatch, price: float, now: datetime) -> bool:
    if agent_db.fire_watch(watch.id, price, now, fire_words(watch, price)) is None:
        return False
    events.watches_changed(watch.conversation_id)
    events.check_backs_changed(watch.conversation_id)
    return True


def check(read_prices: PriceReader, now_utc: datetime | None = None) -> int:
    """End the watches past their time, then fire the ones met; how many fired."""
    now = now_utc or check_backs.utcnow()
    for conversation_id in agent_db.expire_watches(now):
        events.watches_changed(conversation_id)
    by_trader: dict[str, list[agent_db.ActiveWatch]] = defaultdict(list)
    for watch in agent_db.active_watches(now):
        by_trader[watch.user_id].append(watch)
    fired = 0
    moved: set[int] = set()
    for user_id, watches in by_trader.items():
        pairs = sorted({(watch.symbol, watch.exchange) for watch in watches})
        try:
            prices = read_prices(user_id, pairs)
        except Exception:
            logger.exception("Could not read the watched prices of one trader")
            continue
        for watch in watches:
            price = prices.get((watch.symbol, watch.exchange))
            if price is None or not math.isfinite(price) or price <= 0:
                continue
            if met(watch.condition, watch.level, price):
                fired += _fire(watch, price, now)
            elif price != watch.last_price:
                agent_db.record_watch_price(watch.id, price, now)
                moved.add(watch.conversation_id)
    for conversation_id in moved:
        events.watches_changed(conversation_id)
    return fired


def prices_of(response: object) -> dict[Pair, float]:
    """The last traded price of each pair a batched quote answered."""
    from services.quotes_service import quote_rows

    found: dict[Pair, float] = {}
    for pair, data in quote_rows(response).items():
        raw = data.get("ltp")
        if raw is None:
            continue
        try:
            price = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(price) and price > 0:
            found[pair] = price
    return found


def read_prices(user_id: str, pairs: Sequence[Pair]) -> dict[Pair, float]:
    """The trader's broker's last traded prices of ``pairs``; empty when it cannot answer."""
    from database.auth_db import get_api_key_for_tradingview
    from services.quotes_service import get_multiquotes

    api_key = get_api_key_for_tradingview(user_id)
    if not api_key:
        return {}
    ok, response, _status = get_multiquotes(
        symbols=[{"symbol": symbol, "exchange": exchange} for symbol, exchange in pairs],
        api_key=api_key,
    )
    return prices_of(response) if ok else {}
