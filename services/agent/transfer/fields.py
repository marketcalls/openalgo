"""Reading one field of a file: its exact JSON type, its size, and a sentence when it is wrong.

Each reader names where the field sits (``bot 2, skill 3``), so a refusal tells
the trader which part of the file is at fault. A value of another type is
refused, never converted.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

from services.agent.transfer.package import FileRefused, masked


def refused(where: str, what: str) -> FileRefused:
    return FileRefused(f"The file's {where} {what}, so nothing was imported.")


def mapping(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise refused(where, "is not a set of named fields")
    return value


def items(value: Any, where: str, most: int) -> list[Any]:
    """A list of at most ``most`` items; None is an empty list."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise refused(where, "is not a list")
    if len(value) > most:
        raise refused(where, f"holds {len(value):,} items, and at most {most:,} are allowed")
    return value


def text(value: Any, where: str, limit: int, *, required: bool = False) -> str:
    """Text of at most ``limit`` characters, masked; None is empty."""
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise refused(where, "is not text")
    if required and not value.strip():
        raise refused(where, "is empty")
    if len(value) > limit:
        raise refused(where, f"is longer than {limit:,} characters")
    return masked(value)


def optional_text(value: Any, where: str, limit: int) -> str | None:
    return None if value is None else text(value, where, limit)


def flag(value: Any, where: str, *, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise refused(where, "is not true or false")
    return value


def optional_flag(value: Any, where: str) -> bool | None:
    return None if value is None else flag(value, where)


def names(value: Any, where: str, most: int) -> list[str] | None:
    """A list of names, or None, which a file uses for all of them."""
    if value is None:
        return None
    listed = items(value, where, most)
    if not all(isinstance(name, str) and 0 < len(name) <= 120 for name in listed):
        raise refused(where, "is not a list of names")
    return listed


def number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise refused(where, "is not a number")
    return float(value)


def whole(value: Any, where: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise refused(where, f"is not a whole number from {low} to {high}")
    return value


def moment(value: Any, where: str) -> datetime:
    """An ISO time, as naive UTC like the tables keep it; a time with no zone is UTC."""
    if not isinstance(value, str) or len(value) > 40:
        raise refused(where, "is not a time")
    try:
        found = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise refused(where, "is not a time") from None
    if found.tzinfo is not None:
        found = found.astimezone(UTC).replace(tzinfo=None)
    return found


def iso(at: datetime) -> str:
    """A naive UTC time as the file writes it."""
    return at.replace(tzinfo=UTC).isoformat()
