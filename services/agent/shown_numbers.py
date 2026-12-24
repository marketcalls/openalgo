"""Numbers of a dashboard as text, written the way the dashboard draws them.

The rules are those of ``shared/format`` in ``@openuidev/dashboard-library``
1.1.1: a format decides the unit, the decimals and the scale, so 0.245 with
the ``ratio`` format reads 24.5% in a report as it does on the screen. Whole
numbers and rupees keep the Indian grouping every other text of the agent has.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from decimal import ROUND_HALF_UP, Context, Decimal
from typing import Any

__all__ = ["NOTHING", "is_rate", "shown", "shown_changes", "shown_list"]

#: What stands for a value that is not there.
NOTHING = "-"

_RUPEES = "INR"
_SYMBOLS = {
    "AUD": "A$",
    "BRL": "R$",
    "CAD": "CA$",
    "CNY": "CN\u00a5",
    "EUR": "\u20ac",
    "GBP": "\u00a3",
    "HKD": "HK$",
    _RUPEES: "\u20b9",
    "JPY": "\u00a5",
    "KRW": "\u20a9",
    "MXN": "MX$",
    "NZD": "NZ$",
    "USD": "$",
}
_WITHOUT_CENTS = frozenset({"JPY", "KRW"})
_SCALES = ("", "K", "M", "B", "T")
_MOST_DECIMALS = 20
#: Digits enough for the largest number the browser can hold, with its decimals.
_EXACT = Context(prec=400)
_NUMBER_PARTS = re.compile(r"[^\d]*[\d,]+(?:\.(\d+))?(.*)")
_FIRST_NUMBER = re.compile(r"^([^\d]*[\d,]+)(?:\.(\d+))?")

Format = str | Mapping[str, Any] | None


def _parts(fmt: Format) -> Mapping[str, Any]:
    if isinstance(fmt, Mapping):
        return fmt
    return {"type": fmt or "number"}


def _decimals(fmt: Mapping[str, Any]) -> int | None:
    given = fmt.get("decimals")
    if isinstance(given, bool) or not isinstance(given, (int, float)):
        return None
    return min(_MOST_DECIMALS, max(0, int(given)))


def _rounded(value: Decimal, decimals: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP, _EXACT)


def _grouped(whole: str, indian: bool) -> str:
    size = 2 if indian else 3
    head, tail = whole[:-3], whole[-3:]
    groups = [tail]
    while head:
        groups.insert(0, head[-size:])
        head = head[:-size]
    return ",".join(groups)


def _digits(value: Decimal, most: int, least: int = 0, *, indian: bool = True) -> str:
    """``value`` without its sign, with at least ``least`` and at most ``most`` decimals."""
    whole, _, fraction = f"{_rounded(abs(value), most):f}".partition(".")
    fraction = fraction.rstrip("0").ljust(least, "0")
    return _grouped(whole, indian) + (f".{fraction}" if fraction else "")


def _signed(value: Decimal, text: str) -> str:
    return f"-{text}" if value < 0 and re.search(r"[1-9]", text) else text


def _plain(value: Decimal, most: int, least: int = 0) -> str:
    return _signed(value, _digits(value, most, least))


def _scaled(value: Decimal, decimals: int | None) -> str:
    """``value`` without its sign, in thousands, millions, billions or trillions."""
    size = abs(value)
    if decimals is None:
        in_millions = 10**6 <= size < 10**7 or 10**9 <= size < 10**10
        decimals = 2 if in_millions else int(size >= 1000)
    scale = 0
    while scale < len(_SCALES) - 1 and _rounded(size.scaleb(-3 * scale), decimals) >= 1000:
        scale += 1
    return _digits(size.scaleb(-3 * scale), decimals) + _SCALES[scale]


def _money(value: Decimal, fmt: Mapping[str, Any]) -> str:
    currency = str(fmt.get("currency") or "USD").upper()
    kind, decimals = fmt.get("type"), _decimals(fmt)
    if kind == "currency-compact":
        digits = _scaled(value, decimals)
    else:
        most = decimals if decimals is not None else (2 if kind == "currency-precise" else 0)
        cents = 0 if currency in _WITHOUT_CENTS else 2
        least = most if kind == "currency-precise" else min(cents, most)
        digits = _digits(value, most, least, indian=currency == _RUPEES)
    return _signed(value, _SYMBOLS.get(currency, f"{currency} ") + digits)


def _compact(value: Decimal, fmt: Mapping[str, Any]) -> str:
    return _signed(value, _scaled(value, _decimals(fmt)))


def _percent(value: Decimal, fmt: Mapping[str, Any]) -> str:
    size, decimals = abs(value), _decimals(fmt)
    if decimals is None:
        if size and size < Decimal("0.05"):
            return "-<0.1%" if value < 0 else "<0.1%"
        near_whole = Decimal("99.95") <= size < 100
        decimals = 0 if size >= 1000 else 3 if near_whole else 1
    return f"{_plain(value, decimals)}%"


def _ratio(value: Decimal, fmt: Mapping[str, Any]) -> str:
    return _percent(value * 100, fmt)


def _multiplier(value: Decimal, fmt: Mapping[str, Any]) -> str:
    given = _decimals(fmt)
    decimals = 1 if given is None else given
    return f"{_plain(value, decimals, decimals)}x"


def _days(value: Decimal, fmt: Mapping[str, Any]) -> str:
    given = _decimals(fmt)
    return f"{_plain(value, 1 if given is None else given)}d"


def _duration(value: Decimal, _fmt: Mapping[str, Any]) -> str:
    sign, size = "-" if value < 0 else "", abs(value)
    if 0 < size < Decimal("0.1"):
        return f"{sign}{_rounded(size * 1000, 0)}ms"
    if _rounded(size, 1) < 10:
        return f"{sign}{_digits(size, 1)}s"
    seconds = int(_rounded(size, 0))
    if seconds < 60:
        return f"{sign}{seconds}s"
    if seconds >= 2 * 86_400:
        days, hours = divmod(int(_rounded(Decimal(seconds) / 3600, 0)), 24)
        return f"{sign}{days}d" + (f" {hours}h" if hours else "")
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{sign}{hours}h" + (f" {minutes}m" if minutes else "")
    return f"{sign}{minutes}m" + (f" {seconds}s" if seconds else "")


def _milliseconds(value: Decimal, _fmt: Mapping[str, Any]) -> str:
    if abs(value) >= 1000:
        return f"{_plain(value / 1000, 2)} s"
    return f"{_plain(value, 0)} ms"


def _number(value: Decimal, fmt: Mapping[str, Any]) -> str:
    given = _decimals(fmt)
    most = 2 if given is None else given
    smallest = Decimal(1).scaleb(-most)
    if value and abs(value) < smallest / 2:
        return f"<{_digits(smallest, most)}"
    return _plain(value, most)


_KINDS: dict[str, Callable[[Decimal, Mapping[str, Any]], str]] = {
    "compact": _compact,
    "currency": _money,
    "currency-compact": _money,
    "currency-precise": _money,
    "days": _days,
    "duration": _duration,
    "ms": _milliseconds,
    "multiplier": _multiplier,
    "percent": _percent,
    "ratio": _ratio,
}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def shown(value: Any, fmt: Format = None) -> str:
    """One value as the dashboard draws it with ``fmt``: a preset's name or a format object."""
    if value is None or value == "":
        return NOTHING
    if isinstance(value, bool):
        return "true" if value else "false"
    if not _is_number(value):
        return str(value)
    try:
        number = Decimal(repr(float(value)))
    except OverflowError:
        return NOTHING
    if not number.is_finite():
        return NOTHING
    parts = _parts(fmt)
    text = _KINDS.get(str(parts.get("type")), _number)(number, parts)
    return f"{parts.get('prefix') or ''}{text}{parts.get('suffix') or ''}"


def _shared_decimals(texts: Sequence[str]) -> int:
    """The decimals that line a list up: the most any has, when all share a unit."""
    found = [match for match in map(_NUMBER_PARTS.fullmatch, texts) if match]
    if len(found) < 2 or len({match[2] for match in found}) > 1:
        return 0
    return max(len(match[1] or "") for match in found)


def _padded(text: str, decimals: int) -> str:
    if not decimals:
        return text
    return _FIRST_NUMBER.sub(
        lambda match: f"{match[1]}.{(match[2] or '').ljust(decimals, '0')}", text, count=1
    )


def shown_list(values: Sequence[Any], fmt: Format = None) -> list[str]:
    """The values of one column or list, their numbers with one number of decimals."""
    decimals = _shared_decimals([shown(abs(value), fmt) for value in values if _is_number(value)])
    return [
        _padded(shown(value, fmt), decimals) if _is_number(value) else shown(value)
        for value in values
    ]


def is_rate(fmt: Format) -> bool:
    """Whether ``fmt`` measures a rate, whose change reads in points."""
    parts = _parts(fmt)
    kind, suffix = parts.get("type"), str(parts.get("suffix") or "")
    return kind in ("percent", "ratio") or (kind == "number" and suffix.strip() == "%")


def shown_changes(values: Sequence[Any], fmt: Format = None) -> list[str]:
    """The values of a table's column of changes: ``+11.4%``, or ``+0.4 pts`` for a rate."""
    rate = is_rate(fmt)
    plain: Format = {"type": "number", "decimals": 1} if rate else fmt or "percent"
    decimals = _shared_decimals([shown(abs(value), plain) for value in values if _is_number(value)])
    small: Format = {"type": "number" if rate else "percent", "decimals": 2}
    texts = []
    for value in values:
        if not _is_number(value):
            texts.append(shown(value))
            continue
        tiny = 0 < abs(value) < 0.1
        text = shown(value, small) if tiny else _padded(shown(value, plain), decimals)
        texts.append(("+" if value > 0 else "") + text + (" pts" if rate else ""))
    return texts
