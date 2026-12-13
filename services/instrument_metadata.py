"""Small adapter from the existing instrument master to book-row metadata."""

import math

from database.token_db import get_symbol_info
from utils.logging import get_logger

logger = get_logger(__name__)


def attach_tick_size(rows):
    """Add authoritative token-master tick_size without changing any price values."""
    if not isinstance(rows, list):
        return rows

    cache = {}
    for row in rows:
        if not isinstance(row, dict):
            continue

        key = (row.get("symbol"), row.get("exchange"))
        if key not in cache:
            try:
                info = get_symbol_info(*key) if all(key) else None
                cache[key] = getattr(info, "tick_size", None) if info else None
            except Exception:
                # A failed lookup for one instrument must not block other rows.
                logger.exception(
                    "Error retrieving tick size for symbol=%s exchange=%s",
                    key[0],
                    key[1],
                )
                cache[key] = None

        tick = cache[key]
        if tick is None:
            continue

        try:
            tick_value = float(tick)
        except (TypeError, ValueError):
            continue

        if math.isfinite(tick_value) and tick_value > 0:
            row["tick_size"] = tick_value

    return rows
